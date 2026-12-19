"""Auto mode: do the chosen steps in order, sleep until tomorrow, do them again.

    python auto.py --serial X            # run now, then daily at the time set in user.json
    python auto.py --serial X --once     # one pass only

Every pass starts by opening the game.  Which steps run, in what order, how many games and at what time are
set in the window (or "auto" in user.json).
"""
import ctypes
import datetime
import os
import re
import subprocess
import sys
import time

import chores
import publish
import settings

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = "jp.pokemon.pokemontcgp"
NAMES = {"missions": "Claim missions", "daily": "Do the daily battle missions", "packs": "Open packs",
         "games": "Play extra games"}


def stopped():
    return os.path.exists(os.path.join(HERE, "STOP"))


def adb(ph, *args):
    cmd = [ph.cap.adb_path] + (["-s", SERIAL] if SERIAL else []) + ["shell", *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout


def open_app(ph):
    chores.status("Opening the game")
    adb(ph, "input", "keyevent", "224")                         # screen on
    if "deviceLocked=1" in adb(ph, "dumpsys", "trust"):
        raise SystemExit("the phone is locked - unlock it so the bot can use it")
    adb(ph, "monkey", "-p", PACKAGE, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(8)
    chores.go_home(ph, tries=40)                                # title screen, login bonus, news


def battles_wanted(seen):
    """How many more battles the open daily-mission rows ask for."""
    need = 0
    for text, _, y in seen:
        m = re.search(r"participate in (\S+) batt", text)
        if not m:
            continue
        n = int(m[1]) if m[1].isdigit() else 1                  # "1" is often read as a letter
        done = 0
        for other, _, oy in seen:
            p = re.fullmatch(r"(\d)\s*/\s*(\d)", other)
            if p and 0 < oy - y < 250 and int(p[2]) == n:
                done = int(p[1])
        need = max(need, n - done)
    return need


def daily_battles(ph):
    """Open the daily missions and see how many battles are still asked for."""
    chores.status("Reading today's daily missions")
    chores.go_home(ph)
    ph.tap(*settings.ui()["missions_button"], "missions")
    seen = ph.look(4)
    if not chores.has(seen, "daily missions"):
        ph.tap(*settings.ui()["mission_list"], "mission list")
        seen = ph.look(3)
        card = next(((x, y) for t, x, y in seen if t.startswith("daily") and y < 2100), None)
        if not card:
            raise SystemExit("could not find the daily missions")
        ph.tap(*card, "daily")
        seen = ph.look(3)
    need = battles_wanted(seen)
    ph.cap.swipe(540, 1800, 540, 1100, 600)                     # rows below the fold
    need = max(need, battles_wanted(ph.look(2)))
    ph.tap(*settings.ui()["close"], "close missions")
    return need


def play(ph, games):
    chores.status(f"Playing {games} game(s)")
    chores.go_home(ph)
    args = [sys.executable, "-u", os.path.join(HERE, "run_bot.py"), "--games", str(games)]
    try:
        subprocess.run(args + (["--serial", SERIAL] if SERIAL else []), cwd=HERE, timeout=25 * 60 * games,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        chores.status("The games took too long - moving on")
    if stopped():
        raise SystemExit("stopped")
    chores.go_home(ph, tries=40)                                # through the result screens


def run_once(ph):
    cfg = settings.user()["auto"]
    open_app(ph)
    unclaimed, problems = False, []
    for step, on in cfg["order"]:
        if not on:
            continue
        if stopped():
            raise SystemExit("stopped")
        try:
            if step == "missions":
                chores.missions(ph)
                unclaimed = False
            elif step == "daily":
                need = daily_battles(ph)
                if need:
                    chores.status(f"Daily missions want {need} more battle(s)")
                    play(ph, need)
                    chores.missions(ph)
                else:
                    chores.status("No daily battle missions left")
            elif step == "packs":
                chores.packs(ph)
                unclaimed = True
            elif step == "games":
                play(ph, int(cfg["games"]))
                unclaimed = True
        except SystemExit as e:                                 # one step failing must not lose the others
            if stopped():
                raise
            problems.append(f"{NAMES.get(step, step)}: {e}")
            chores.status(problems[-1])
            chores.go_home(ph, tries=40)
    if unclaimed and ["missions", True] in cfg["order"]:
        chores.missions(ph)                                     # packs and games finish more missions
    return problems


def next_run(clock, now=None):
    """The next time the clock says `clock` ("HH:MM") that is at least six hours away."""
    now = now or datetime.datetime.now()
    try:
        hour, minute = (int(v) for v in clock.split(":"))
        when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        when = now.replace(hour=9, minute=0, second=0, microsecond=0)
    while when - now < datetime.timedelta(hours=6):
        when += datetime.timedelta(days=1)
    return when


def main():
    if hasattr(ctypes, "windll"):
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)      # the PC stays awake while this runs
    publish.INFO["job"] = "Auto mode"
    ph = chores.Phone(SERIAL)
    while True:
        try:
            problems = run_once(ph)
            summary = "Today's run is done" if not problems else f"Done, with a problem - {problems[0]}"
        except SystemExit as e:
            if stopped():
                chores.status("Auto mode stopped")
                return
            summary = f"Today's run stopped: {e}"
        except Exception as e:                                          # try again tomorrow rather than die
            summary = f"Today's run failed: {type(e).__name__}: {e}"
        if "--once" in sys.argv:
            chores.status(summary)
            return
        when = next_run(settings.user()["auto"]["time"])
        chores.status(f"{summary}. Sleeping until {when:%a %H:%M}")
        while datetime.datetime.now() < when:
            if stopped():
                chores.status("Auto mode stopped")
                return
            publish.flush()                                             # tells the window we are alive
            time.sleep(5)


SERIAL = sys.argv[sys.argv.index("--serial") + 1] if "--serial" in sys.argv else None

if __name__ == "__main__":
    main()
