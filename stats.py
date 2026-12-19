"""One line per finished game in logs/games.csv; `python stats.py` prints the win rate per policy version."""
import collections
import csv
import os
import time

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "games.csv")
VERSION = "strategy-1"              # bump when the policy changes, so results can be compared
FIELDS = ["time", "version", "result", "my_turns", "minutes", "my_points", "opp_points"]
GAME = {}                           # what the main loop has seen of the current game
FINISHED = 0                        # games finished since this run started


def record(result):
    global FINISHED
    FINISHED += 1
    if result == "victory" and "ko" in GAME:
        GAME["me"] = min(3, (GAME.get("me") or 0) + GAME["ko"])
    new = not os.path.exists(PATH)
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    row = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "version": VERSION, "result": result,
           "my_turns": GAME.get("turns", ""), "my_points": GAME.get("me", ""), "opp_points": GAME.get("opp", ""),
           "minutes": round((time.time() - GAME["start"]) / 60, 1) if "start" in GAME else ""}
    with open(PATH, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    GAME.clear()


def summary():
    if not os.path.exists(PATH):
        return "no finished games recorded yet"
    tally = collections.defaultdict(collections.Counter)
    with open(PATH, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tally[r["version"]][r["result"]] += 1
    return "; ".join(f"{v}: {c['victory']} won, {c['defeat']} lost" for v, c in tally.items())


if __name__ == "__main__":
    print(summary())
