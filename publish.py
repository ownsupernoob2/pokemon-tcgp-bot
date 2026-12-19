"""Writes the latest screenshot and the bot's state/reasoning for live_view.py."""
import collections
import json
import os
import threading
import time

import cv2

LOGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
INFO = {"log": collections.deque(maxlen=60)}


_LOCK = threading.RLock()


def _write(name, data):
    with _LOCK:
        _replace(name, data)


def _replace(name, data):
    tmp = os.path.join(LOGS, name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        os.replace(tmp, os.path.join(LOGS, name))
    except OSError:
        pass                                   # viewer has it open: next write will do


def flush():
    INFO["time"], INFO["pid"] = time.time(), os.getpid()
    os.makedirs(LOGS, exist_ok=True)
    _write("live.json", json.dumps(dict(INFO, log=list(INFO["log"])), default=str).encode())


def frame(img):
    os.makedirs(LOGS, exist_ok=True)
    _write("live.jpg", cv2.imencode(".jpg", cv2.resize(img, (540, 1206), interpolation=cv2.INTER_AREA))[1].tobytes())
    flush()


def follow(video, fps=10):
    """Keep live.jpg current from the video stream, on a background thread."""
    def run():
        last = 0.0
        while True:
            time.sleep(1 / fps)
            v = video()
            if v is not None and v.stamp != last:
                last = v.stamp
                img = v.latest()
                if img is not None:
                    frame(img)
    threading.Thread(target=run, daemon=True).start()


def update(**kw):
    if kw.get("state"):
        keep = lambda s: s and {k: s[k] for k in ("name", "hp", "hp_max", "energy", "box", "hp_sure") if k in s}
        st = kw["state"]
        kw["state"] = {"turn": st["turn"], **{side: {"active": keep(st[side]["active"]),
                       "bench": [keep(b) for b in st[side]["bench"]], "points": st[side]["points"]}
                       for side in ("me", "opp")}}
    INFO.update(kw)
    flush()


def log(line):
    INFO["log"].append(line.strip("\n"))
    flush()
