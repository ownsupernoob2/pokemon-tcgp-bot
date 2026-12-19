import gzip
import subprocess
import cv2
import numpy as np
import os
import time

# Default ADB path found on this system
DEFAULT_ADB_PATH = r"C:\Users\ahmed\AppData\Local\Android\Sdk\platform-tools\adb.exe"

class ADBCapturer:
    def __init__(self, adb_path=DEFAULT_ADB_PATH, serial=None):
        self.adb_path = adb_path
        self.serial = serial
        
        # Verify adb exists
        if not os.path.exists(self.adb_path):
            # Fallback to PATH lookup
            self.adb_path = "adb"
            
    def _run_adb_cmd(self, cmd_list, binary=False):
        base_cmd = [self.adb_path]
        if self.serial:
            base_cmd.extend(["-s", self.serial])
        
        full_cmd = base_cmd + cmd_list
        
        # On Windows, need to handle stdout carefully for binary data
        try:
            result = subprocess.run(
                full_cmd, 
                stdout=subprocess.PIPE, 
                stderr=subprocess.PIPE,
                check=True,
                timeout=20
            )
            return result.stdout
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ADB command timed out: {full_cmd}")
        except subprocess.CalledProcessError as e:
            err_msg = e.stderr.decode('utf-8', errors='ignore')
            raise RuntimeError(f"ADB command failed: {full_cmd}. Error: {err_msg}")

    def capture_exec_out(self):
        """Captures screenshot using exec-out screencap -p (PNG format) decoded in memory."""
        raw_bytes = self._run_adb_cmd(["exec-out", "screencap", "-p"])
        if len(raw_bytes) < 10:
            raise ValueError("Invalid screencap data: too short")
        nparr = np.frombuffer(raw_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Failed to decode image from screencap PNG stream")
        return img

    def capture_temp_pull(self):
        """Fallback method: Saves to /sdcard/temp_screencap.png and pulls it."""
        temp_device_path = "/sdcard/temp_screencap.png"
        temp_local_path = "temp_capture.png"
        
        try:
            self._run_adb_cmd(["shell", "screencap", "-p", temp_device_path])
            self._run_adb_cmd(["pull", temp_device_path, temp_local_path])
            
            img = cv2.imread(temp_local_path, cv2.IMREAD_COLOR)
            
            # Clean up
            self._run_adb_cmd(["shell", "rm", temp_device_path])
            if os.path.exists(temp_local_path):
                os.remove(temp_local_path)
                
            return img
        except Exception as e:
            raise RuntimeError(f"Temp pull capture failed: {e}")

    video, _video_tried = None, 0.0

    def start_video(self):
        """Stream the screen (see video.py).  False if it cannot, and screenshots are used instead."""
        from video import VideoStream
        self._video_tried = time.time()
        try:
            self.video = VideoStream(self.adb_path, self.serial).start()
            return True
        except Exception as e:
            print(f"video stream unavailable, using screenshots: {e}")
            self.video = None
            return False

    def _live_video(self):
        if self.video is not None and not self.video.alive:
            self.video.stop()
            if time.time() - self._video_tried > 20:     # it dropped: try again now and then
                self.start_video()
        return self.video if self.video is not None and self.video.alive else None

    def capture_raw(self, before="", after=""):
        """Raw framebuffer, gzipped on the device: skips the slow PNG encoder (about 40% faster).
        `before`/`after` are shell commands run around the capture in the same adb call."""
        video = self._live_video()
        if video is not None:
            if before:
                self._run_adb_cmd(["shell", before])
            time.sleep(0.12)                             # let the newest picture arrive
            img = video.latest()
            if after:
                self._run_adb_cmd(["shell", after])
            if img is not None:
                return img
        script = "; ".join(c for c in (before, "screencap | gzip -1", after) if c)
        data = gzip.decompress(self._run_adb_cmd(["exec-out", script]))
        w, h = int.from_bytes(data[0:4], "little"), int.from_bytes(data[4:8], "little")
        head = len(data) - w * h * 4                      # 12 or 16 byte header, by Android version
        if head not in (12, 16):
            raise ValueError("unexpected raw screencap size")
        rgba = np.frombuffer(data, np.uint8, offset=head).reshape(h, w, 4)
        return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)

    def capture(self):
        """Attempts fast capture first, falls back to temp pull on failure/corruption."""
        try:
            return self.capture_raw()
        except Exception:
            pass
        try:
            img = self.capture_exec_out()
            if img is not None and img.shape[0] > 0 and img.shape[1] > 0:
                return img
        except Exception as e:
            # Log error internally and proceed to fallback
            pass
            
        # Fallback
        return self.capture_temp_pull()

    def tap(self, x, y):
        """Simulates a tap at (x, y)."""
        self._run_adb_cmd(["shell", "input", "tap", str(x), str(y)])

    def swipe(self, x1, y1, x2, y2, duration_ms=500):
        """Simulates a swipe from (x1, y1) to (x2, y2) over duration_ms."""
        self._run_adb_cmd(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)])

    def touch(self, action, x, y):
        """Raw touch event (DOWN / MOVE / UP) - lets us hold a drag, e.g. to preview a hand card."""
        self._run_adb_cmd(["shell", "input", "motionevent", action, str(int(x)), str(int(y))])

    def script(self, cmds):
        """Run several shell commands on the device in one call."""
        self._run_adb_cmd(["shell", "; ".join(cmds)])

    def swipe_async(self, x1, y1, x2, y2, duration_ms=2000):
        """Runs swipe in a background thread."""
        import threading
        thread = threading.Thread(target=self.swipe, args=(x1, y1, x2, y2, duration_ms))
        thread.start()
        return thread

if __name__ == "__main__":
    print("Testing ADBCapturer...")
    capturer = ADBCapturer()
    
    start_time = time.time()
    img = capturer.capture()
    elapsed = time.time() - start_time
    
    if img is not None:
        print(f"Capture successful! Dimensions: {img.shape}, Time taken: {elapsed:.2f}s")
        # Save output to confirm it works
        cv2.imwrite("test_capture_class.png", img)
        print("Saved capture to test_capture_class.png")
    else:
        print("Capture failed.")
