"""Learn the way through the menus by watching the player, then repeat it from any screen on the way.

    python route.py record --serial X      # tap your way to the battle, then create a file named STOP_REC
    python route.py test                   # which recorded step does the current screen match?

Each step keeps a picture of what was around the finger.  Replaying looks for those pictures, the step
nearest the goal first, so it does not matter which screen the bot starts on.
"""
import json
import os
import re
import subprocess
import sys
import time

import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(HERE, "route")
W, H, HALF_W, HALF_H, SEARCH = 1080, 2412, 150, 60, 40


def patch_box(x, y, grow=0):
    return max(0, x - HALF_W - grow), max(0, y - HALF_H - grow), min(W, x + HALF_W + grow), min(H, y + HALF_H + grow)


def load():
    try:
        with open(os.path.join(FOLDER, "route.json"), encoding="utf-8") as f:
            steps = json.load(f)
    except OSError:
        return []
    for s in steps:
        s["patch"] = cv2.imread(os.path.join(FOLDER, s["image"]), cv2.IMREAD_GRAYSCALE)
    return [s for s in steps if s["patch"] is not None and s["patch"].std() > 8]


def find(frame, steps, threshold=0.82):
    """(step number, step, score) for the furthest recorded step visible on `frame`, or None."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    for i in range(len(steps) - 1, -1, -1):
        s = steps[i]
        x0, y0, x1, y1 = patch_box(*s["at"], grow=SEARCH)
        area = gray[y0:y1, x0:x1]
        if area.shape[0] < s["patch"].shape[0] or area.shape[1] < s["patch"].shape[1]:
            continue
        score = float(cv2.matchTemplate(area, s["patch"], cv2.TM_CCOEFF_NORMED).max())
        if score >= threshold:
            return i, s, score
    return None


def replay(frame, cap, steps):
    """Do the recorded tap (or swipe) for this screen.  Text describing it, or None."""
    hit = find(frame, steps)
    if not hit:
        return None
    i, s, score = hit
    (x, y), (x2, y2) = s["at"], s["to"]
    if abs(x2 - x) + abs(y2 - y) > 60:
        cap.script([f"input swipe {x} {y} {x2} {y2} {max(100, s['ms'])}"])
    else:
        cap.tap(x, y)
    return f"recorded step {i + 1}/{len(steps)} ({score:.2f})"


def touches(lines, max_x, max_y):
    """Turn `getevent -lt` lines into ("down", x, y) and ("up", x, y) events in screen pixels."""
    x = y = None
    down = pending = False
    for line in lines:
        m = re.search(r"(ABS_MT_TRACKING_ID|ABS_MT_POSITION_X|ABS_MT_POSITION_Y|SYN_REPORT|BTN_TOUCH)\s+(\S+)", line)
        if not m:
            continue
        code, value = m.groups()
        if code == "ABS_MT_POSITION_X":
            x = round(int(value, 16) * (W - 1) / max_x)
        elif code == "ABS_MT_POSITION_Y":
            y = round(int(value, 16) * (H - 1) / max_y)
        elif (code == "BTN_TOUCH" and value == "DOWN") or (code == "ABS_MT_TRACKING_ID" and value != "ffffffff"):
            pending = not down
        elif (code == "BTN_TOUCH" and value == "UP") or (code == "ABS_MT_TRACKING_ID" and value == "ffffffff"):
            if down:
                yield "up", x, y
            down = pending = False
        elif code == "SYN_REPORT" and pending and x is not None and y is not None:
            down, pending = True, False
            yield "down", x, y


def record(serial, folder=FOLDER):
    import publish
    from adb_capture import ADBCapturer
    cap = ADBCapturer(serial=serial)
    if os.path.exists(os.path.join(HERE, "STOP_REC")):
        os.remove(os.path.join(HERE, "STOP_REC"))
    if not cap.start_video():
        raise SystemExit("need the video stream to record")
    publish.follow(lambda: cap.video)               # the live viewer shows the screen meanwhile
    adb = [cap.adb_path] + (["-s", serial] if serial else [])
    info = subprocess.run(adb + ["shell", "getevent", "-pl"], capture_output=True, text=True, timeout=20).stdout
    for block in info.split("add device")[1:]:
        if "ABS_MT_POSITION_X" in block:
            device = re.search(r"(/dev/input/event\d+)", block).group(1)
            max_x = int(re.search(r"ABS_MT_POSITION_X.*?max (\d+)", block).group(1))
            max_y = int(re.search(r"ABS_MT_POSITION_Y.*?max (\d+)", block).group(1))
            break
    else:
        raise SystemExit("no touch screen found")
    os.makedirs(folder, exist_ok=True)
    stop = os.path.join(HERE, "STOP_REC")
    proc = subprocess.Popen(adb + ["shell", "-t", "-t", "getevent", "-lt", device], stdout=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, errors="replace")
    import threading

    def watch():
        end = time.time() + 900
        while not os.path.exists(stop) and time.time() < end:
            time.sleep(0.3)
        proc.kill()
    threading.Thread(target=watch, daemon=True).start()
    print(f"recording taps from {device} ({max_x}x{max_y})", flush=True)
    steps, begun, ended = [], None, time.time()
    for kind, x, y in touches(proc.stdout, max_x, max_y):
        if kind == "down":
            begun = (x, y, time.time(), cap.video.latest())       # the screen as it was when touched
        elif begun:
            x0, y0, t0, frame = begun
            n = len(steps) + 1
            bx0, by0, bx1, by1 = patch_box(x0, y0)
            cv2.imwrite(os.path.join(folder, f"step{n:02d}.png"), frame[by0:by1, bx0:bx1])
            cv2.imwrite(os.path.join(folder, f"screen{n:02d}.jpg"), cv2.resize(frame, (540, 1206)))
            steps.append({"at": [x0, y0], "to": [x, y], "ms": int((time.time() - t0) * 1000), "wait": round(t0 - ended, 1), "image": f"step{n:02d}.png"})
            with open(os.path.join(folder, "route.json"), "w", encoding="utf-8") as f:
                json.dump(steps, f, indent=1)
            print(f"step {n}: ({x0}, {y0}) -> ({x}, {y})", flush=True)
            begun, ended = None, time.time()
    cap.video.stop()
    print(f"saved {len(steps)} steps")


if __name__ == "__main__":
    serial = sys.argv[sys.argv.index("--serial") + 1] if "--serial" in sys.argv else None
    if "record" in sys.argv:
        record(serial)
    else:
        from adb_capture import ADBCapturer
        hit = find(ADBCapturer(serial=serial).capture(), load())
        print(hit and (hit[0] + 1, round(hit[2], 2)))
