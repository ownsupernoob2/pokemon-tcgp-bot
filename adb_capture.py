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
                check=True
            )
            return result.stdout
        except subprocess.CalledProcessError as e:
            err_msg = e.stderr.decode('utf-8', errors='ignore')
            raise RuntimeError(f"ADB command failed: {full_cmd}. Error: {err_msg}")

    def capture_exec_out(self):
        """Captures screenshot using exec-out screencap in raw RGBA format (no PNG compression overhead)."""
        raw_bytes = self._run_adb_cmd(["exec-out", "screencap"])
        
        if len(raw_bytes) < 16:
            raise ValueError("Invalid screencap data: too short")
            
        header = raw_bytes[:16]
        width = int.from_bytes(header[0:4], byteorder='little')
        height = int.from_bytes(header[4:8], byteorder='little')
        
        expected_len = 16 + width * height * 4
        if len(raw_bytes) < expected_len:
            raise ValueError(f"Incomplete raw screencap: got {len(raw_bytes)} bytes, expected {expected_len}")
            
        pixel_data = raw_bytes[16:expected_len]
        nparr = np.frombuffer(pixel_data, dtype=np.uint8).reshape((height, width, 4))
        
        # Convert RGBA to BGR for OpenCV
        img = cv2.cvtColor(nparr, cv2.COLOR_RGBA2BGR)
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

    def capture(self):
        """Attempts fast capture first, falls back to temp pull on failure/corruption."""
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
