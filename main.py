import cv2
import numpy as np
import time
import os
import sys
from PIL import Image
import imagehash

from adb_capture import ADBCapturer
from card_index import CardIndexBuilder
from regions import RegionManager
from recognize import CardRecognizer
from game_state import GameStateManager
from preview import LivePreview

def main():
    print("====================================================")
    print("   Pokémon TCG Pocket Screen-State Reader (Vision)   ")
    print("====================================================")

    # 1. Initialize regions and layout config
    print("\n[1/5] Loading regions config...")
    regions_mgr = RegionManager()
    regions = regions_mgr.get_regions()
    
    # 2. Build or load full card database index
    print("\n[2/5] Initializing card database & reference index...")
    index_builder = CardIndexBuilder()
    # Build full index. If local cache contains fewer than the database count,
    # it will download the images and build the cache index.
    index_builder.build()

    # 3. Setup ADB capturing
    print("\n[3/5] Connecting to ADB device...")
    capturer = ADBCapturer()
    try:
        # Dry-run capture to confirm device is responsive
        test_frame = capturer.capture()
        if test_frame is None:
            raise RuntimeError("Capture returned None")
        print(f"ADB connection verified. Native resolution: {test_frame.shape[1]}x{test_frame.shape[0]}")
    except Exception as e:
        print(f"Warning: ADB capture test failed: {e}")
        print("Please ensure your phone is connected and ADB debugging is enabled.")
        sys.exit(1)

    # 4. Setup recognizer, state manager, and live preview
    print("\n[4/5] Initializing recognition and preview modules...")
    recognizer = CardRecognizer(index_builder, regions_mgr)
    state_mgr = GameStateManager()
    preview = LivePreview()

    # 5. Polling Loop
    print("\n[5/5] Starting polling loop...")
    print("Controls in Live Preview:")
    print("  [h] - Scan player hand cards (runs swipes)")
    print("  [q] - Quit reader")
    
    prev_frame_hash = None
    last_poll_time = 0
    poll_interval = 0.5 # ~2 frames per second
    
    last_turn = "unknown"
    scanned_hand = []
    
    try:
        while True:
            now = time.time()
            if now - last_poll_time < poll_interval:
                time.sleep(0.05)
                continue
                
            last_poll_time = now
            
            # Capture frame
            frame = capturer.capture()
            if frame is None:
                continue
                
            # Perform frame similarity check to save compute
            gray_small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (128, 128))
            pil_small = Image.fromarray(gray_small)
            curr_hash = imagehash.phash(pil_small)
            
            if prev_frame_hash is not None:
                hash_dist = curr_hash - prev_frame_hash
                if hash_dist <= 2:
                    # Maintain preview window interactivity
                    key = cv2.waitKey(20) & 0xFF
                    if key == ord('q'):
                        break
                    elif key == ord('h'):
                        print("\n[Manual Trigger] Scanning hand cards...")
                        scanned_hand = recognizer.scan_hand_cards(capturer)
                        state_mgr.update_hand(scanned_hand)
                        state_mgr.print_if_changed()
                    continue
            
            prev_frame_hash = curr_hash
            
            # Run recognition pipeline
            rec_results = recognizer.recognize_screen(frame)
            current_turn = rec_results["turn"]
            
            # Automatic hand scan on turn transition: opponent/unknown -> player
            if current_turn == "player" and last_turn != "player":
                print("\n[Auto Trigger] Turn transitioned to Player. Scanning hand cards...")
                # Brief sleep to allow animation to settle
                time.sleep(0.5)
                scanned_hand = recognizer.scan_hand_cards(capturer)
                
            last_turn = current_turn
            
            # Update state manager
            state_mgr.update_from_recognition(rec_results)
            state_mgr.update_hand(scanned_hand)
            state_mgr.print_if_changed()
            
            # Draw overlay and display preview
            # Combine rec_results and scanned hand list for overlay drawing
            draw_results = rec_results.copy()
            draw_results["player"]["hand"] = scanned_hand
            
            annotated = preview.draw_overlays(frame, regions, draw_results)
            cv2.imshow(preview.window_name, annotated)
            
            key = cv2.waitKey(20) & 0xFF
            if key == ord('q'):
                break
            elif key == ord('h'):
                print("\n[Manual Trigger] Scanning hand cards...")
                scanned_hand = recognizer.scan_hand_cards(capturer)
                state_mgr.update_hand(scanned_hand)
                state_mgr.print_if_changed()
                
    except KeyboardInterrupt:
        print("\nExiting peacefully via user interrupt.")
    finally:
        preview.close()
        print("Shutdown complete.")

if __name__ == "__main__":
    main()
