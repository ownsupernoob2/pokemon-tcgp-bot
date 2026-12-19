import cv2
import numpy as np
import time
import sys
import threading
from PIL import Image
import imagehash

from adb_capture import ADBCapturer
from card_index import CardIndexBuilder
from regions import RegionManager
from recognize import CardRecognizer
from game_state import GameStateManager
from preview import LivePreview


# ─────────────────────────────────────────────────────────────────────────────
# Background recognition worker
# Runs recognize_screen() on whatever the latest frame is, without blocking
# the preview thread. The main thread always has the most recent annotated
# result to draw — even if recognition is still mid-run on an older frame.
# ─────────────────────────────────────────────────────────────────────────────

class RecognitionWorker:
    def __init__(self, recognizer: CardRecognizer, state_mgr: GameStateManager,
                 capturer: ADBCapturer):
        self._recognizer = recognizer
        self._state_mgr  = state_mgr
        self._capturer   = capturer

        # Shared state (lock-protected)
        self._lock        = threading.Lock()
        self._pending     = None          # next frame queued for recognition
        self._results     = _empty_results()
        self._scanned_hand = []
        self._last_turn   = "unknown"
        self._busy        = False

        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread   = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ── public API ──────────────────────────────────────────────────────────

    def submit(self, frame: np.ndarray):
        """Queue a new frame for recognition (replaces any un-processed frame)."""
        with self._lock:
            if self._busy:
                # Drop the old pending frame; keep only the newest
                self._pending = frame
            else:
                self._pending = frame
        self._wake_evt.set()

    def get_results(self):
        """Return (results_dict, scanned_hand) — always non-blocking."""
        with self._lock:
            return self._results, list(self._scanned_hand)

    def is_busy(self) -> bool:
        with self._lock:
            return self._busy

    def request_hand_scan(self):
        """Trigger a hand scan on the next idle cycle (non-blocking)."""
        self._hand_scan_requested = True

    def stop(self):
        self._stop_evt.set()
        self._wake_evt.set()
        self._thread.join(timeout=3)

    # ── background thread ───────────────────────────────────────────────────

    _hand_scan_requested = False

    def _run(self):
        while not self._stop_evt.is_set():
            self._wake_evt.wait()
            self._wake_evt.clear()
            if self._stop_evt.is_set():
                break

            with self._lock:
                frame = self._pending
                self._pending = None
                if frame is None:
                    continue
                self._busy = True

            try:
                rec = self._recognizer.recognize_screen(frame)
                current_turn = rec["turn"]

                hand = self._scanned_hand  # keep last known

                # Auto hand-scan on turn transition → player
                with self._lock:
                    prev_turn = self._last_turn
                if (current_turn == "player" and prev_turn != "player") \
                        or self._hand_scan_requested:
                    if current_turn == "player" and prev_turn != "player":
                        print("\n[Auto Trigger] Turn transitioned to Player. Scanning hand cards...")
                        time.sleep(0.5)
                    else:
                        print("\n[Manual Trigger] Scanning hand cards...")
                    self._hand_scan_requested = False
                    hand = self._recognizer.scan_hand_cards(self._capturer)
                    self._state_mgr.update_hand(hand)

                self._state_mgr.update_from_recognition(rec)
                self._state_mgr.update_hand(hand)
                self._state_mgr.print_if_changed()

                with self._lock:
                    self._results       = rec
                    self._scanned_hand  = hand
                    self._last_turn     = current_turn
            except Exception as e:
                print(f"[RecognitionWorker] Error: {e}")
            finally:
                with self._lock:
                    self._busy = False


def _empty_results():
    return {
        "player":   {"active": None, "bench": [None, None, None],
                     "hand": [], "points": 0, "energy_queue": []},
        "opponent": {"active": None, "bench": [None, None, None],
                     "hand_count": 0, "points": 0, "energy_queue": []},
        "turn": "unknown",
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main():
    print("====================================================")
    print("   Pokémon TCG Pocket Screen-State Reader (Vision)   ")
    print("====================================================")

    print("\n[1/5] Loading regions config...")
    regions_mgr = RegionManager()
    regions = regions_mgr.get_regions()

    print("\n[2/5] Initializing card database & reference index...")
    index_builder = CardIndexBuilder()
    index_builder.build()

    print("\n[3/5] Connecting to ADB device...")
    capturer = ADBCapturer()
    try:
        test_frame = capturer.capture()
        if test_frame is None:
            raise RuntimeError("Capture returned None")
        print(f"ADB connection verified. "
              f"Native resolution: {test_frame.shape[1]}x{test_frame.shape[0]}")
    except Exception as e:
        print(f"ADB capture test failed: {e}")
        print("Ensure your phone is connected with ADB debugging enabled.")
        sys.exit(1)

    print("\n[4/5] Initializing recognition and preview modules...")
    recognizer  = CardRecognizer(index_builder, regions_mgr)
    state_mgr   = GameStateManager()
    preview     = LivePreview()
    worker      = RecognitionWorker(recognizer, state_mgr, capturer)

    print("\n[5/5] Starting polling loop...")
    print("Controls in Live Preview window:")
    print("  [h] - Scan player hand cards")
    print("  [q] - Quit reader")

    prev_hash   = None
    last_cap    = 0
    cap_interval = 0.08   # ~12 captures/sec — ADB is the real bottleneck

    last_frame  = test_frame   # show something immediately

    try:
        while True:
            # ── key input ─────────────────────────────────────────────────
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            elif key == ord("h"):
                worker.request_hand_scan()

            # ── capture (rate-limited) ────────────────────────────────────
            now = time.time()
            if now - last_cap >= cap_interval:
                frame = capturer.capture()
                if frame is not None:
                    last_frame = frame
                    last_cap = now

                    # Cheap frame-diff: only send to worker when scene changes
                    gray  = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                                       (64, 64))
                    h     = imagehash.phash(Image.fromarray(gray))
                    if prev_hash is None or (h - prev_hash) > 2:
                        prev_hash = h
                        worker.submit(frame)

            # ── draw latest results at full speed ─────────────────────────
            results, hand = worker.get_results()
            draw_results  = results.copy()
            draw_results["player"] = dict(results["player"])
            draw_results["player"]["hand"] = hand

            annotated = preview.draw_overlays(last_frame, regions, draw_results)

            # Overlay a small "ANALYZING…" badge when worker is busy
            if worker.is_busy():
                h_a, w_a = annotated.shape[:2]
                cv2.rectangle(annotated, (w_a - 130, 4), (w_a - 4, 24),
                              (30, 30, 30), -1)
                cv2.putText(annotated, "ANALYZING...", (w_a - 126, 18),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.38,
                            (0, 200, 255), 1, cv2.LINE_AA)

            cv2.imshow(preview.window_name, annotated)

    except KeyboardInterrupt:
        print("\nExiting peacefully via user interrupt.")
    finally:
        worker.stop()
        preview.close()
        print("Shutdown complete.")


if __name__ == "__main__":
    main()
