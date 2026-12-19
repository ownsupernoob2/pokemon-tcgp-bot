"""Daily-mission reading on your own recording, the schedule, and the pieces of auto mode that need no phone."""
import datetime

import cv2

import auto
from perception import Perception

assert auto.battles_wanted([("participate in 2 battles", 300, 900), ("1/2", 700, 1070)]) == 1
assert auto.battles_wanted([("participate in l battle", 300, 900)]) == 1
assert auto.battles_wanted([("you completed today's daily missions.", 540, 1500)]) == 0
now = datetime.datetime(2026, 12, 19, 8, 0)
assert auto.next_run("09:00", now) == datetime.datetime(2026, 12, 20, 9, 0)
assert auto.next_run("20:00", now) == datetime.datetime(2026, 12, 19, 20, 0)

perc = Perception()


def read(n):
    frame = cv2.resize(cv2.imread(f"route_missions/screen{n:02d}.jpg"), (1080, 2412), interpolation=cv2.INTER_CUBIC)
    return [(t.lower().strip(), int(sum(q[0] for q in b) / 4), int(sum(q[1] for q in b) / 4)) for b, t, p in perc.ocr(frame) if p > 0.3]


assert auto.battles_wanted(read(8)) >= 1          # "Participate in 1 / 2 battles" still listed
assert auto.battles_wanted(read(14)) == 0         # all done
print("auto mode checks pass")
