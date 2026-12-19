"""Live video from the phone through scrcpy's server: the newest screen is always in memory, so a
'screenshot' costs a few milliseconds instead of more than a second.

The server file (vendor/scrcpy, official release) is pushed to /data/local/tmp and runs only while we
are connected; nothing is installed on the phone.
"""
import os
import random
import socket
import subprocess
import threading
import time

import av
import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "5.1"
SERVER = os.path.join(HERE, "vendor", "scrcpy", f"scrcpy-server-v{VERSION}")
CONFIG, FLAGS = 1 << 62, 3 << 62                     # packet header flag bits


class VideoStream:
    def __init__(self, adb, serial=None, max_fps=15, bit_rate=12_000_000):
        self.adb = [adb] + (["-s", serial] if serial else [])
        self.args = f"max_size=0 max_fps={max_fps} video_bit_rate={bit_rate}"
        self.frame, self.stamp, self.alive = None, 0.0, False
        self._img, self._img_of = None, None
        self._lock, self._convert = threading.Lock(), threading.Lock()
        self.proc = self.sock = None

    def _adb(self, *args):
        return subprocess.run(self.adb + list(args), capture_output=True, timeout=20, check=True).stdout

    def start(self, timeout=8.0):
        scid = f"{random.randrange(1, 0x7fffffff):08x}"
        self._adb("push", SERVER, "/data/local/tmp/scrcpy-server.jar")
        self.port = 27611                             # fixed, so a killed run leaves no pile of forwards
        self._adb("forward", f"tcp:{self.port}", f"localabstract:scrcpy_{scid}")
        cmd = (f"CLASSPATH=/data/local/tmp/scrcpy-server.jar app_process / com.genymobile.scrcpy.Server {VERSION} "
               f"scid={scid} log_level=warn tunnel_forward=true audio=false control=false cleanup=false "
               f"send_device_meta=false send_stream_meta=false send_frame_meta=true {self.args}")
        self.proc = subprocess.Popen(self.adb + ["shell", cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        end = time.time() + timeout
        while time.time() < end and self.proc.poll() is None:
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
                if s.recv(1):                        # the server's "I am here" byte
                    self.sock = s
                    break
                s.close()
            except OSError:
                pass
            time.sleep(0.15)
        if self.sock is None:
            self.stop()
            raise RuntimeError("video server did not answer")
        self.sock.settimeout(None)                   # a still screen sends nothing for a long time
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()
        while self.frame is None and time.time() < end:
            time.sleep(0.05)
        if self.frame is None:
            self.stop()
            raise RuntimeError("video server sent no picture")
        return self

    def _read(self, n):
        buf = bytearray()
        while len(buf) < n:
            part = self.sock.recv(n - len(buf))
            if not part:
                raise ConnectionError("video stream closed")
            buf += part
        return bytes(buf)

    def _run(self):
        codec = av.CodecContext.create("h264", "r")
        codec.thread_count = 1                       # frame threading would hold pictures back
        config = b""
        try:
            while self.alive:
                head = self._read(12)
                flags, size = int.from_bytes(head[:8], "big"), int.from_bytes(head[8:], "big")
                data = self._read(size)
                if flags & CONFIG:
                    config = data
                    continue
                for f in codec.decode(av.Packet(config + data)):
                    with self._lock:
                        self.frame, self.stamp = f, time.time()
                config = b""
        except Exception:
            pass
        self.alive = False

    def latest(self, size=(1080, 2412)):
        """The newest picture as a BGR image of the phone's screen size, or None."""
        with self._lock:
            f = self.frame
        if f is None:
            return None
        with self._convert:
            if f is not self._img_of:
                img = f.to_ndarray(format="bgr24")
                if (img.shape[1], img.shape[0]) != size:      # encoders round to multiples of 8
                    img = cv2.resize(img, size, interpolation=cv2.INTER_LINEAR)
                self._img, self._img_of = img, f
            return self._img.copy()

    def stop(self):
        self.alive = False
        for close in (lambda: self.sock.close(), lambda: self.proc.kill(),
                      lambda: self._adb("forward", "--remove", f"tcp:{self.port}")):
            try:
                close()
            except Exception:
                pass
