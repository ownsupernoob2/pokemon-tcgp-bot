"""
web_preview.py  —  Live annotated-frame preview via browser (MJPEG stream).

Usage:
    from web_preview import WebPreview
    wp = WebPreview(port=8080)
    wp.start()          # background thread; opens browser automatically
    wp.push(bgr_frame)  # call every time you have a new annotated frame
    wp.stop()

Then visit http://localhost:8080 in any browser.
"""

import io
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import cv2
import numpy as np

# ------------------------------------------------------------------ #
# Module-level shared state (one server per process)                  #
# ------------------------------------------------------------------ #

_lock = threading.Lock()
_latest_jpeg: bytes = b""
_frame_event = threading.Event()   # set whenever a new frame arrives


def _encode_jpeg(bgr_frame: np.ndarray, quality: int = 75) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr_frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


# ------------------------------------------------------------------ #
# HTTP handler                                                         #
# ------------------------------------------------------------------ #

class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass   # silence request logs

    def do_GET(self):
        if self.path == "/":
            self._serve_index()
        elif self.path == "/stream":
            self._serve_mjpeg()
        elif self.path == "/snapshot":
            self._serve_snapshot()
        else:
            self.send_error(404)

    # ---- HTML page -----------------------------------------------
    def _serve_index(self):
        html = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>PTCGP Live Preview</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    background: #0d0d0d;
    color: #e0e0e0;
    font-family: 'Segoe UI', system-ui, sans-serif;
    display: flex;
    flex-direction: column;
    align-items: center;
    min-height: 100vh;
    padding: 20px;
    gap: 16px;
  }
  h1 {
    font-size: 1.3rem;
    font-weight: 600;
    color: #60d394;
    letter-spacing: 0.04em;
    margin-top: 8px;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: #1a1a2e;
    border: 1px solid #2a2a4a;
    border-radius: 20px;
    padding: 4px 14px;
    font-size: 0.78rem;
    color: #888;
  }
  .dot {
    width: 8px; height: 8px;
    border-radius: 50%;
    background: #60d394;
    animation: pulse 1.4s ease-in-out infinite;
  }
  @keyframes pulse {
    0%,100% { opacity: 1; transform: scale(1); }
    50%      { opacity: 0.5; transform: scale(0.75); }
  }
  img#feed {
    max-width: 100%;
    max-height: calc(100vh - 140px);
    border-radius: 12px;
    box-shadow: 0 0 40px rgba(96,211,148,0.15), 0 4px 24px rgba(0,0,0,0.6);
    border: 1px solid #1e3a2a;
  }
  .hint {
    font-size: 0.72rem;
    color: #555;
    margin-bottom: 8px;
  }
</style>
</head>
<body>
  <h1>🎴 PTCGP Live Recognition Preview</h1>
  <div class="badge"><div class="dot"></div> LIVE · MJPEG stream</div>
  <img id="feed" src="/stream" alt="live frame">
  <p class="hint">Frames update automatically · refresh the page if stream stalls</p>
</body>
</html>"""
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---- MJPEG stream --------------------------------------------
    def _serve_mjpeg(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            while True:
                _frame_event.wait(timeout=2.0)
                _frame_event.clear()
                with _lock:
                    jpeg = _latest_jpeg
                if not jpeg:
                    continue
                try:
                    self.wfile.write(
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
        except Exception:
            pass

    # ---- Single JPEG snapshot ------------------------------------
    def _serve_snapshot(self):
        with _lock:
            jpeg = _latest_jpeg
        if not jpeg:
            self.send_error(503, "No frame yet")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpeg)))
        self.end_headers()
        self.wfile.write(jpeg)


# ------------------------------------------------------------------ #
# Public API                                                           #
# ------------------------------------------------------------------ #

class WebPreview:
    """
    Lightweight MJPEG streaming server for headless environments.

    Example
    -------
    wp = WebPreview(port=8080)
    wp.start()
    while running:
        annotated = draw_overlays(frame, ...)
        wp.push(annotated)
    wp.stop()
    """

    def __init__(self, port: int = 8080, open_browser: bool = True):
        self.port = port
        self.open_browser = open_browser
        self._server: HTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self):
        """Start the HTTP server in a daemon thread."""
        self._server = HTTPServer(("0.0.0.0", self.port), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        url = f"http://localhost:{self.port}"
        print(f"[WebPreview] Live preview available at: {url}")
        if self.open_browser:
            time.sleep(0.3)  # tiny pause so server is ready
            webbrowser.open(url)

    def push(self, bgr_frame: np.ndarray):
        """Push a new BGR frame into the stream."""
        jpeg = _encode_jpeg(bgr_frame)
        with _lock:
            global _latest_jpeg
            _latest_jpeg = jpeg
        _frame_event.set()

    def stop(self):
        if self._server:
            self._server.shutdown()


# ------------------------------------------------------------------ #
# Standalone test                                                      #
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    wp = WebPreview(port=8080)
    wp.start()
    print("Serving a test gradient. Press Ctrl+C to stop.")
    t = 0
    try:
        while True:
            img = np.zeros((540, 360, 3), dtype=np.uint8)
            hue = int(t % 180)
            img[:] = cv2.cvtColor(
                np.full((1, 1, 3), (hue, 200, 200), dtype=np.uint8),
                cv2.COLOR_HSV2BGR,
            )[0, 0]
            cv2.putText(img, f"Frame {t}", (40, 280),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 2)
            wp.push(img)
            t += 1
            time.sleep(0.05)
    except KeyboardInterrupt:
        wp.stop()
