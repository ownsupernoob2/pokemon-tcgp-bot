"""Daily chores that read the screen instead of replaying taps.

    python chores.py missions            # claim every finished mission in every category
    python chores.py packs               # open the free packs that are waiting
    python chores.py check               # what is waiting?

Nothing here spends Poke Gold or hourglasses: a screen offering to do so ends the job.
"""
import json
import os
import re
import sys
import time

import cv2
import numpy as np

import publish
import rarity
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
MISSIONS_BUTTON, LIST_BUTTON, CLOSE = (963, 2151), (130, 2305), (540, 2305)
SKIP = (950, 2320)
HOME_ICON = (137, 2343)
_SKIP_ICON = cv2.imread(os.path.join(HERE, "templates", "skip.png"), 0)


def skip_button(frame):
    """Is the reveal's skip button on screen?  Its corner holds the menu icon on other screens."""
    gray = cv2.cvtColor(frame[2240:2380, 880:1060], cv2.COLOR_BGR2GRAY)
    return float(cv2.matchTemplate(gray, _SKIP_ICON, cv2.TM_CCOEFF_NORMED).max()) > 0.75


def status(text):
    """What the bot is doing, for the viewer."""
    print(f"STATUS {text}", flush=True)
    publish.log(f"STATUS {text}")
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    with open(os.path.join(HERE, "logs", "status.json"), "w", encoding="utf-8") as f:
        json.dump({"doing": text, "time": time.time()}, f)


class Phone:
    def __init__(self, serial):
        from adb_capture import ADBCapturer
        from perception import Perception
        self.cap, self.perc = ADBCapturer(serial=serial), Perception()
        self.frame = None

    def look(self, pause=0.0):
        """Screenshot and its words: [(text, x, y)]."""
        if os.path.exists(os.path.join(HERE, "STOP")):
            raise SystemExit("stopped")
        time.sleep(pause)
        self.frame = self.cap.capture()
        publish.frame(self.frame)
        return [(t.lower().strip(), int(sum(q[0] for q in b) / 4), int(sum(q[1] for q in b) / 4))
                for b, t, p in self.perc.ocr(self.frame) if p > 0.3]

    def hold(self, x, y, ms, why=""):
        print(f"hold ({x}, {y}) {ms} ms {why}", flush=True)
        publish.log(f"hold ({x}, {y}) {why}")
        self.cap.swipe(x, y, x, y, ms)

    def tap(self, x, y, why=""):
        print(f"tap ({x}, {y}) {why}", flush=True)
        publish.log(f"tap ({x}, {y}) {why}")
        self.cap.tap(x, y)


def word(seen, exact):
    return next(((x, y) for t, x, y in seen if t == exact), None)


def has(seen, part):
    return any(part in t for t, _, _ in seen)


def at_home(seen):
    return has(seen, settings.ui()["words"]["home"])


def cost_box(seen):
    """The "Use items ...?" box: its OK spends hourglasses."""
    return any(has(seen, w) for w in settings.ui()["words"]["cost_box"])


def go_home(ph, tries=20):
    w = settings.ui()["words"]
    unknown = 0
    for _ in range(tries):
        seen = ph.look(1.5)
        if at_home(seen):
            return seen
        if cost_box(seen):
            ph.tap(*CLOSE, "close without spending")
        elif word(seen, "cancel"):                              # never say yes to a question on the way home
            ph.tap(*word(seen, "cancel"), "cancel")
        elif any(has(seen, bad) for bad in w["never_touch"]):
            ph.tap(*CLOSE, "close")
        elif has(seen, "tap to start") or has(seen, "support id"):
            ph.tap(540, 2135, "title screen")
        elif word(seen, "ok") or word(seen, "next") or word(seen, "tap to proceed") or word(seen, "proceed"):
            ph.tap(*(word(seen, "ok") or word(seen, "next") or word(seen, "tap to proceed") or word(seen, "proceed")), "continue")
        elif has(seen, "mission") or has(seen, "themed") or has(seen, "battle rules") or has(seen, "win streak"):
            ph.tap(*CLOSE, "close")
        else:
            unknown += 1                                        # a panel with an X hides the home button
            ph.tap(*(HOME_ICON if unknown % 3 else CLOSE), "home" if unknown % 3 else "close")
        time.sleep(3)
    raise SystemExit("could not reach the home screen - open it and try again")


def badges(frame):
    """Centres of the pink "!" badges: something is waiting there."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    mask = (((hsv[..., 0] > 160) | (hsv[..., 0] < 4)) & (hsv[..., 1] > 110) & (hsv[..., 2] > 200)).astype(np.uint8)
    n, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    return [(int(centres[i][0]), int(centres[i][1])) for i in range(1, n)
            if 34 <= stats[i][2] <= 60 and 34 <= stats[i][3] <= 60 and 800 <= stats[i][4] <= 2400]


def lit(frame, x, y):
    """A button that can be pressed is coloured; a greyed one is not."""
    patch = cv2.cvtColor(frame[y - 45:y + 45, max(0, x - 190):x + 190], cv2.COLOR_BGR2HSV)
    return float((patch[..., 1] > 90).mean()) > 0.2


def claim_page(ph):
    """Press everything that hands over a reward on the open mission page."""
    quiet, taps = 0, 0
    while quiet < 2 and taps < 60:
        seen = ph.look(1.2)
        everything = next(((x, y) for t, x, y in seen if t.startswith("complete a")), None)     # "All" is often read "AlI"
        if has(seen, "purchase") or word(seen, "buy"):
            raise SystemExit("this screen offers a purchase - stopping")
        hit = word(seen, "ok") or word(seen, "next")
        if not hit and has(seen, "mission details"):
            hit = word(seen, "complete") or CLOSE
        if not hit and everything and lit(ph.frame, *everything):
            hit = everything
        if not hit:                                                             # a page without "Complete All"
            hit = next(((x, y) for t, x, y in seen if t == "complete" and x > 700 and y < 2000), None)
        if not hit:
            hit = next(((x, y) for t, x, y in seen if t == "claim" and y < 1000), None)     # daily progress gifts
        if not hit:
            hit = word(seen, "tap to proceed")
        if hit:
            quiet, taps = 0, taps + 1
            ph.tap(*hit, "claim")
        else:
            # a reward reveal (new card, pack): no mission bar at the bottom.  Its skip button must be held.
            if not (skip_button(ph.frame) or has(seen, "and hold")):
                quiet += 1
            else:
                taps += 1
                ph.hold(*SKIP, 4000, "skip the reveal")
    return taps


def missions(ph):
    status("Claiming finished missions")
    go_home(ph)
    ph.tap(*MISSIONS_BUTTON, "missions")
    ph.look(4)
    ph.tap(*LIST_BUTTON, "mission list")
    visited, total, scrolls, previous = set(), 0, 0, None
    while scrolls < 4:
        seen = ph.look(2.5)
        for _ in range(4):
            if has(seen, "mission list"):
                break
            if has(seen, "themed collections") and not has(seen, "daily"):
                ph.tap(*CLOSE, "back out of themed collections")        # its back arrow sits where X does
            else:
                ph.tap(*LIST_BUTTON, "back to the list")
            seen = ph.look(2.5)
        if not has(seen, "mission list"):
            raise SystemExit("lost the mission list - stopping")
        todo = None
        for bx, by in badges(ph.frame):
            if by > 2000:                                       # the bottom bar's own dots
                continue
            name = " ".join(t for t, x, y in seen if bx - 460 < x < bx and by + 30 < y < by + 220)
            if name and name not in visited and "premium" not in name:
                todo = (bx, by, name)
                break
        if todo:
            bx, by, name = todo
            visited.add(name)
            status(f"Claiming: {name.title()}")
            ph.tap(bx - 230, by + 180, name)
            total += claim_page(ph)
            ph.tap(*LIST_BUTTON, "back to the list")
            continue
        small = cv2.resize(ph.frame[300:2000], (54, 96)).astype("int16")
        if previous is not None and abs(small - previous).mean() < 2:
            break                                               # the list does not move any further
        previous, scrolls = small, scrolls + 1
        ph.cap.swipe(540, 1800, 540, 700, 600)
    seen = ph.look(1.0)
    if any(by > 2150 and bx > 950 for bx, by in badges(ph.frame)):
        print("== themed collections", flush=True)
        ph.tap(850, 2300, "themed collections")
        visited.add("themed collections")
        total += claim_page(ph)
    ph.tap(*CLOSE, "close missions")
    status(f"Finished: opened {len(visited)} mission categories, pressed {total} buttons")


def gauge(ph, seen):
    """What the pack gauge on the home screen says: (free packs, hourglasses)."""
    count = next((t for t, x, y in seen if 690 < x < 880 and 1400 < y < 1480 and t.rstrip("+").isdigit()), None)
    if any(t == "max" and 1400 < y < 1500 for t, _, y in seen):
        return 2, count
    x0, y0, x1, y1 = settings.ui()["pack_slot"]
    slot = cv2.cvtColor(ph.frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    return (1 if float((slot[..., 1] > 30).mean()) > 0.4 else 0), count    # below the Pikachu, above the timer


class Stop(SystemExit):
    """End the job with a reason the user can read."""


def stop(ph, why):
    cv2.imwrite(os.path.join(HERE, "logs", "stopped.png"), ph.frame)       # what the bot saw, for fixing ui.json
    status(why)
    raise Stop(why)


def keep_card(ph, key):
    """Save a revealed card of a rarity the user asked to be told about."""
    folder = os.path.join(HERE, "found")
    os.makedirs(folder, exist_ok=True)
    name = f"{time.strftime('%Y%m%d_%H%M%S')}_{key}.png"
    cv2.imwrite(os.path.join(folder, name), ph.frame)
    with open(os.path.join(folder, "found.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"file": name, "rarity": key, "label": rarity.label(key), "time": time.strftime("%d %b %H:%M")}) + "\n")
    status(f"Found a {rarity.label(key)} card - screenshot saved")


def number_at(seen, y0, y1):
    """The first whole number read between two heights."""
    return next((int(t) for t, _, y in seen if y0 < y < y1 and t.isdigit()), None)


def hours_left(seen):
    """Hours on the countdown, rounded up: what the pack should cost in hourglasses."""
    for t, _, _ in seen:
        m = re.search(r"(\d+)\s*hr(?:\s*(\d+))?", t)
        if m:
            return int(m[1]) + bool(int(m[2] or 0))
        m = re.fullmatch(r"\D{0,3}(\d+)\s*min", t)
        if m:
            return 1
    return None


def open_one(ph, booster=1, budget=0, watch=(), ten=False):
    """Open one pack, or ten.  `budget` = hourglasses it may spend (0: free stamina only).  Returns how many it spent."""
    ui = settings.ui()
    w = ui["words"]
    if at_home(ph.look()):
        ph.tap(*ui["home_boosters"][booster], "pick the booster")
    stage, idle, held, spent, last_card, same = "choose", 0, 0, 0, None, 0
    for _ in range(400 if ten else 90):
        seen = ph.look(1.3)
        revealing = has(seen, w["hold"]) or skip_button(ph.frame)
        if not revealing and any(word_ in t for word_ in w["never_touch"] for t, _, _ in seen):
            stop(ph, "This screen offers a purchase - stopped without touching it")
        if stage == "done" and (at_home(seen) or has(seen, w["pack_screen"])):
            return spent
        if has(seen, w["weekly"]) and word(seen, "ok"):                      # the free weekly pack
            ph.tap(*word(seen, "ok"), "open the free weekly pack")
            stage = "choose"
        elif has(seen, w["tear"]):
            status("Tearing the pack open")
            ph.cap.swipe(*ui["tear"], 500)
            stage = "cards"
        elif cost_box(seen):
            cost = number_at(seen, 2050, 2200)
            due = hours_left(seen)
            if spent or not due or not cost or cost < due or cost > min(budget, ui["pack_cost"] * (10 if ten else 1)) or ten != has(seen, "10 packs") or not word(seen, "ok"):    # cost < due: misread
                ph.tap(*ui["close"], "close without spending")
                stop(ph, "Stopped before spending hourglasses: " + (f"this pack costs {cost}, you allow {budget}" if cost else "the cost was unreadable"))
            status(f"Using {cost} hourglasses, as you allowed")
            ph.tap(*word(seen, "ok"), f"spend {cost} hourglasses")
            spent, stage = cost, "tear"
            time.sleep(4)
            after = ph.look()
            if not word(after, "open") and not has(after, w["tear"]):
                ph.tap(*ui["carousel"], "take this pack")
        elif has(seen, w["choose_items"]) or has(seen, "10 packs"):       # "Open 10 Packs" | "Open a Pack"
            if not budget or spent:
                stop(ph, "No free pack here and hourglasses are switched off")
            # "Open 10 Packs" is on the left, "Open a Pack" on the right: only ever press the one asked for
            hit = next(((x, y) for t, x, y in seen if y > 1700 and (
                (ten and x < 540 and (t == "open" or "10 pack" in t)) or
                (not ten and x > 540 and "10" not in t and (t == "open" or t.endswith("a pack"))))), None)
            if not hit:
                stop(ph, "Could not tell the pack buttons apart - stopped")
            ph.tap(*hit, "open 10 packs using items" if ten else "open a single pack using items")
        elif word(seen, "open"):
            ph.tap(*word(seen, "open"), "open")
            time.sleep(4)
            ph.tap(*ui["carousel"], "take this pack")
            stage = "tear"
        elif stage in ("choose", "tear") and has(seen, w["pack_screen"]):
            ph.tap(*ui["pack"], "this booster")
        elif (word(seen, "next") or word(seen, "ok")) and not word(seen, "cancel"):
            ph.tap(*(word(seen, "next") or word(seen, "ok")), "continue")
            stage = "done"
            idle = 0
        elif revealing and held < (300 if ten else 40):
            held += 1
            if not watch:
                status("Fast-forwarding the cards")
                ph.hold(*ui["skip"], 5000, "tap and hold")
                continue
            status("Looking at each card for the rarities you chose")
            key = rarity.detect(ph.frame)
            card = cv2.resize(cv2.cvtColor(ph.frame[600:1800, 150:930], cv2.COLOR_BGR2GRAY), (40, 60)).astype("int16")
            same = same + 1 if last_card is not None and abs(card - last_card).mean() < 6 else 0
            if key in watch and same == 0:
                keep_card(ph, key)
            last_card = card
            if same >= 3:
                ph.hold(*ui["skip"], 3000, "card did not move on: fast-forward")
            else:
                ph.tap(540, 1200, "next card")
        elif has(seen, "swipe up"):
            key = rarity.detect(ph.frame)
            if key in watch:
                keep_card(ph, key)
            ph.cap.swipe(540, 1500, 540, 500, 300)
        else:
            idle += 1
            if idle > 10:
                stop(ph, "I don't recognise this screen - the game may have changed (see logs/stopped.png)")
    stop(ph, "The pack did not finish - stopped")


def packs(ph):
    u, ui = settings.user(), settings.ui()
    booster = ["left", "middle", "right"].index(u["booster"])
    watch, left = set(u["watch"]), int(u["max_hourglasses"]) if u["use_hourglasses"] else 0
    opened, want = 0, int(u["packs"])
    while opened < want:
        status(f"Going home to open pack {opened + 1} of {want}")
        seen = go_home(ph)
        free, glasses = gauge(ph, seen)
        print(f"free packs: {free}   hourglasses: {glasses}", flush=True)
        if not free and not left:
            status("No free pack left" + ("" if u["use_hourglasses"] else " (hourglasses are switched off)"))
            break
        ten = not free and want - opened >= 10 and left >= 10 * ui["pack_cost"]
        status(f"Opening 10 packs at once" if ten else f"Opening pack {opened + 1} of {want}")
        left -= open_one(ph, booster, 0 if free else left, watch, ten)
        opened += 10 if ten else 1
    go_home(ph)
    ph.tap(*ui["home_boosters"][booster], "look for the weekly special pack")
    if has(ph.look(4), ui["words"]["weekly"]):
        status("Opening the free weekly special pack")
        open_one(ph, booster, 0, watch)
        opened += 1
    go_home(ph)
    status(f"Finished: opened {opened} pack(s)")


def main():
    publish.INFO["job"] = "Chores"
    serial = sys.argv[sys.argv.index("--serial") + 1] if "--serial" in sys.argv else None
    job = sys.argv[1]
    ph = Phone(serial)
    if job == "missions":
        missions(ph)
    elif job == "packs":
        packs(ph)
    else:
        status("Checking what is waiting")
        seen = go_home(ph)
        free, glasses = gauge(ph, seen)
        names = []                                   # booster titles as written on the home screen
        for x, _ in settings.ui()["home_boosters"]:
            names.append(" ".join(t for t, tx, ty in seen if abs(tx - x) < 150 and 1150 < ty < 1300).title())
        u = settings.user()
        u["booster_names"] = names
        settings.save_user(u)
        status(f"{free} free pack(s) waiting, {glasses or '?'} hourglasses")


if __name__ == "__main__":
    main()
