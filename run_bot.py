"""Run the bot against the phone.

    python run_bot.py                 # play live
    python run_bot.py --dry-run       # read the live screen, print what it WOULD do, send nothing
    python run_bot.py --image f.png   # decide on a saved screenshot (no phone needed)

Create a file called STOP next to this script to halt after the current action.
Every decision (frame + state + action) is logged under logs/ for later review or training.
"""
import argparse
import json
import os
import sys
import time

import cv2
import numpy as np

import publish
import route
from actions import Actuator, BOARD, center
from adb_capture import ADBCapturer
from bot import Memory, next_action, is_basic
from hand import HandReader
import stats
import strategy
from perception import Perception, summarize, ENERGY_ZONE_ME, _classify_energy

HERE = os.path.dirname(os.path.abspath(__file__))
if sys.platform.startswith("win"):
    sys.stdout.reconfigure(encoding="utf-8")

MAX_ACTIONS_PER_TURN = 14
ROUTE = route.load()                 # menu taps learned from the player (route.py record)
_LAST_RESULT = [0.0]
ROWS_FILE = os.path.join(HERE, "attack_rows.json")
_ROWS = json.load(open(ROWS_FILE, encoding="utf-8")) if os.path.exists(ROWS_FILE) else {}


def slot_box(key):
    if key == "active":
        return BOARD["me_active"]
    return BOARD["me_bench"][int(key.replace("bench", ""))]


HANDS = HandReader()


def get_hand(act: Actuator, perc: Perception, mem: Memory, frame):
    """The hand as seen now.  Cards already identified are recognised from the frame alone."""
    mem.hand = HANDS.read(act, perc, frame)
    return mem.hand


def energy_in_zone(frame):
    import numpy as np
    x, y = ENERGY_ZONE_ME
    hsv = cv2.cvtColor(frame[y - 40:y + 40, x - 40:x + 40], cv2.COLOR_BGR2HSV)
    return (_classify_energy(hsv, 40, 40, 34) or "colorless").capitalize()


def attack_via_menu(act: Actuator, perc: Perception, state):
    """Open the active Pokémon's menu, read each attack row, tap the best one whose cost icons are all lit."""
    import difflib
    card = state["me"]["active"]["card"]
    act.open_pokemon_menu(BOARD["me_active"])
    if act.dry:
        return True
    frame = act.frame()
    # attack rows sit at a fixed height per card: read them with OCR once, then remember
    known = _ROWS.get(card["name"])
    hits = None if known else perc.ocr(frame[1500:2100])
    rows = []
    for ai, atk in enumerate(card.get("attacks") or []):
        tgt = atk["name"].lower()
        best = None
        for box, text, p in hits or []:
            sim = difflib.SequenceMatcher(None, tgt, text.lower()).ratio()
            if sim > 0.7 and (best is None or sim > best[0]):
                best = (sim, int(sum(q[1] for q in box) / 4) + 1500)
        if known and atk["name"] in known:
            best = (1.0, known[atk["name"]])
        if not best:
            continue
        y = best[1]
        hsv = cv2.cvtColor(frame[y - 30:y + 30, 195:600], cv2.COLOR_BGR2HSV)
        # one cost icon every ~45 px starting at x~225; a spent/unpaid icon is a dark disc (no saturation)
        unpaid = 0
        n_icons = max(1, len(atk.get("cost") or []))
        for i in range(n_icons):
            cx = 30 + 45 * i
            w = hsv[:, max(0, cx - 20):cx + 20]
            if float(((w[..., 1] > 120) & (w[..., 2] > 100)).mean()) < 0.06:
                unpaid += 1
        dark = unpaid / n_icons
        dmg = 0
        import re as _re
        m = _re.match(r"\d+", str(atk.get("damage") or "0"))
        dmg = int(m.group()) if m else 0
        rows.append({"name": atk["name"], "y": y, "dark": dark, "dmg": dmg, "payable": unpaid == 0})
        act.log(f"  attack row '{atk['name']}' y={y} dark={dark:.2f} payable={unpaid == 0} (unpaid icons: {unpaid}/{n_icons})")
    if rows and not known:
        _ROWS[card["name"]] = {r["name"]: r["y"] for r in rows}
        with open(ROWS_FILE, "w", encoding="utf-8") as f:
            json.dump(_ROWS, f, indent=1)
    ok = [r for r in rows if r["payable"]]
    if ok:
        r = max(ok, key=lambda r: r["dmg"])
        act.tap((600, r["y"]), f"attack '{r['name']}'")
        act.settle()
        after = act.frame()
        # if the attack menu is still showing unchanged, the attack was refused (Asleep/Paralyzed, etc.)
        diff = float(cv2.absdiff(frame[1700:1930, 170:1030], after[1700:1930, 170:1030]).mean())
        if diff < 4.0:
            act.log(f"  attack refused (menu unchanged, diff={diff:.1f}) -> closing menu (asleep/paralyzed?)")
            act.tap((100, 1300), "close menu")
            act.tap((60, 2150), "close menu (evolved cards page on the first spot)")
            act.settle()
            return False
        return True
    act.log("  no payable attack; closing menu")
    act.tap((100, 1300), "close menu")
    act.tap((60, 2150), "close menu (evolved cards page on the first spot)")
    act.settle()
    return False


def tap_first_bench(perc, cap, frame, why):
    for i, b in enumerate(BOARD["me_bench"]):
        if perc.read_slot(frame, b, f"me_b{i}"):
            x, y = center(b)
            cap.tap(int(x), int(y))
            return why + f" -> bench{i}"
    x, y = center(BOARD["me_active"])
    cap.tap(int(x), int(y))
    return why + " -> active"


def menu_step(perc: Perception, cap, frame, prompt_only=False):
    """Not on the battle board: click through result screens and start the next Random Battle (Beginner).
    Returns True if it tapped something."""
    if not prompt_only:                      # a screen the player showed us: no need to read any text
        hit = route.find(frame, ROUTE)
        if hit:
            r = route.replay(frame, cap, ROUTE)
            return "battle!" if hit[0] == len(ROUTE) - 1 else r
    if prompt_only:                          # in a battle the prompts sit in the upper part: read just that
        hits = [([[x, y + 200] for x, y in b], t, p) for b, t, p in perc.ocr(frame[200:1000], 0.4)]
    else:
        hits = perc.ocr(frame)
    texts = [(t.lower().strip(), int(sum(q[0] for q in b) / 4), int(sum(q[1] for q in b) / 4)) for b, t, p in hits if p > 0.3]
    def find(sub):
        for t, x, y in texts:
            if sub in t:
                return x, y
        return None
    for word in ("victory", "defeat"):
        if find(word) and time.time() - _LAST_RESULT[0] > 90:     # one line per game, not per screen
            _LAST_RESULT[0] = time.time()
            with open(os.path.join(HERE, "logs", "results.txt"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {word}\n")
            stats.record(word)
            print(f"game over: {word}  ({stats.summary()})")
    if find("put a pok") and find("in play"):
        for i, b in enumerate(BOARD["me_bench"]):
            if not perc.read_slot(frame, b, f"me_b{i}") or perc._textured(frame, b) < 20:
                cap.tap(*center(b))
                return f"place held card -> bench{i}"
    if find("tap to start") or find("support id"):     # the faint "Tap to Start" is often unreadable
        cap.tap(540, 2135); return "tap to start"
    if find("shuffle into deck"):
        # one Pokémon per pass: the hand re-fans after each, and OK stays grey until the slots are full
        hand = HANDS.find(frame, perc.db)
        pokes = [(x, c) for x, _, c in hand if c.get("card_type", "").startswith("Pok")]
        if pokes:
            x, card = pokes[-1]
            x += 90 if x == hand[-1][0] else 18
            cap.script([f"input swipe {x} 2100 600 1350 600"])
            time.sleep(0.8)
        cap.tap(540, 1680)
        return f"shuffle back {pokes[-1][1]['name'] if pokes else '(no Pokémon found)'}"
    if find("proceed"):
        cap.tap(540, 2290); return "proceed"
    if find("battle rules"):                 # popup with the Battle! button (OCR mangles the "!")
        cap.tap(540, 2130); return "battle!"
    ex = lambda w: next(((x, y) for t, x, y in texts if t == w), None)
    p = ex("next") or ex("ok")          # first: result summaries also mention "Random Battle (Beginner)"
    if p:
        cap.tap(p[0], p[1]); return "ok/next"
    if find("random battles") or find("random battle (beginner)"):
        p = find("random battle (beginner)")
        cap.tap(540, p[1] if p else 1060); return "pick beginner"
    if find("choose a basic") and find("attach") or find("choose a pok") and find("energy"):
        return tap_first_bench(perc, cap, frame, "attach-energy prompt")
    if find("new active") or find("choose a pok") and find("switch"):
        return tap_first_bench(perc, cap, frame, "promote prompt")
    p = ex("close")
    if p:
        cap.tap(p[0], p[1]); return "ok/next"
    return None


def log_decision(logdir, n, frame, state, action):
    os.makedirs(logdir, exist_ok=True)
    cv2.imwrite(os.path.join(logdir, f"{n:04d}.jpg"), cv2.resize(frame, (540, 1206)), [cv2.IMWRITE_JPEG_QUALITY, 80])

    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if k not in ("card",)}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    with open(os.path.join(logdir, "decisions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"n": n, "state": clean(state), "action": clean(action)}, default=str) + "\n")


def retreat(act, perc, target_box):
    """Active's menu -> "retreat" -> tap the Pokémon to bring up (and confirm if the game asks)."""
    act.open_pokemon_menu(BOARD["me_active"])
    if act.dry:
        return
    frame = act.frame()
    hit = next((b for b, t, p in perc.ocr(frame[1500:2200]) if "retreat" in t.lower() and p > 0.5), None)
    if not hit:
        act.tap((100, 1300), "close menu (no retreat button)")
        return
    act.tap((600, int(sum(q[1] for q in hit) / 4) + 1500), "retreat")
    act.settle()
    act.tap(center(target_box), "bring up")
    act.settle()
    frame = act.frame()
    ok = next((b for b, t, p in perc.ocr(frame) if t.strip().lower() == "ok" and p > 0.3), None)
    if ok:
        act.tap((int(sum(q[0] for q in ok) / 4), int(sum(q[1] for q in ok) / 4)), "confirm retreat")
        act.settle()
    cv2.imwrite(os.path.join(HERE, "logs", "after_retreat.png"), act.frame())


def note_energy(perc, st):
    """Add the energy counted while scouting to the opponent's Pokémon."""
    for s in [st["opp"]["active"]] + st["opp"]["bench"]:
        if s and s["name"] in perc.opp_energy:
            s["energy_n"] = perc.opp_energy[s["name"]]


def hold_card(act, x, y):
    """Screenshot a board card while holding it (enlarged), then make sure the view is closed.  The hold
    is one swipe command: a release sent separately is sometimes ignored and the card stays open."""
    p = f"{int(x)} {int(y)}"
    shot = act.cap.capture_raw(f"(input swipe {p} {p} 1300 >/dev/null 2>&1 &); sleep 0.8", "sleep 0.7; input tap 60 2150")
    return shot


def identify_unknown(act, perc, st, tried):
    """Hold one unrecognised opponent card to see it enlarged.  True if it was learned."""
    slots = [("opp_active", st["opp"]["active"], BOARD["opp_active"])]
    slots += [(f"opp_b{i}", b, BOARD["opp_bench"][i]) for i, b in enumerate(st["opp"]["bench"])]
    for tag, s, box in slots:
        if not s or s["name"] != "unknown":
            continue
        sig = perc._last_sig.get(tag)
        if sig is None or any(float(cv2.absdiff(t, sig).mean()) < 8 for t in tried):
            continue
        tried.append(sig)
        del tried[:-30]
        x, y = center(box)
        shot = hold_card(act, x, y)
        card = perc.learn_enlarged(tag, shot)
        print(f"held {tag}: {card['name'] if card else 'still unknown'}")
        time.sleep(0.3)
        return card is not None
    return False


def scout(act, perc, st, done, intel):
    """Opponent's turn: hold one of their cards not yet read this turn and note what it can do."""
    slots = [("opp_active", st["opp"]["active"], BOARD["opp_active"])]
    slots += [(f"opp_b{i}", b, BOARD["opp_bench"][i]) for i, b in enumerate(st["opp"]["bench"])]
    for tag, s, box in slots:
        if not s:
            intel.pop(tag, None)
            continue
        if tag in done:
            continue
        x, y = center(box)
        shot = hold_card(act, x, y)
        card = perc.learn_enlarged(tag, shot)
        if card is None:
            done.add(tag if f"{tag}?" in done else f"{tag}?")     # second failure: leave it
            print(f"scout {tag}: could not read it")
            return
        done.add(tag)
        energy = perc.enlarged_energy(shot)
        perc.opp_energy[card["name"]] = energy
        attacks = ", ".join(f"{a['name']} {a.get('damage') or '-'} ({len(a.get('cost') or [])})"
                            for a in card.get("attacks") or [])
        intel[tag] = (f"{'ACTIVE' if tag == 'opp_active' else 'bench'} {card['name']} "
                      f"{s.get('hp', '?')}/{card.get('hp')} energy {energy}: {attacks}")
        print("scout " + intel[tag])
        publish.update(intel=list(intel.values()))
        return


def wait_turn_change(act, perc, timeout=12):
    """Wait until the board stops showing my turn, so the next End Turn button means a new turn."""
    if act.dry:
        return
    t0 = time.time()
    while time.time() - t0 < timeout:
        f = act.frame()
        if perc.end_dialog(f):
            act.tap((772, 1560), "confirm end turn")
        elif perc.turn(f) != "me":
            return
        time.sleep(0.4)


def execute(action, act: Actuator, perc: Perception, mem: Memory, frame, state):
    op = action["op"]
    if op in ("bench", "evolve"):
        box = slot_box(action["slot"])
        act.place_hand_card(action["hand"], box, action["why"])
        mem.played.add(action["slot"])
        if action["slot"] == "active" and op == "evolve":
            pass
    elif op == "candy":
        def find_evo():
            seen = HANDS.read(act, perc, act.frame())
            return next((h for h in seen if h["name"] == action["evo"]["name"]), None)
        act.rare_candy(action["hand"], find_evo, slot_box(action["slot"]))
        mem.played.add(action["slot"])
    elif op == "trainer":
        act.play_trainer(action["hand"])
        side, key = action.get("target") or (None, None)
        if side and not act.dry:
            box = slot_box(key) if side == "me" else BOARD["opp_bench"][int(key[5:])]
            time.sleep(1.0)
            act.tap(center(box), f"target for {action['hand']['name']}")
            act.settle()
        if action["kind"] == "Supporter":
            mem.supporter = True
    elif op == "attach":
        etype = energy_in_zone(frame)
        act.attach_energy(slot_box(action["slot"]))
        if state["me"]["active"]:
            mem.energy_of("active", state["me"]["active"]["name"]).append(etype)
        mem.attached = True
    elif op == "promote":
        act.tap(center(slot_box(action["slot"])), "promote to active")
        act.settle()
    elif op == "retreat":
        retreat(act, perc, slot_box(action["slot"]))
        mem.retreated = mem.discarded = True
    elif op == "attack":
        pass
    elif op == "attack_menu":
        mine, foe = state["me"]["active"], state["opp"]["active"]
        ok = attack_via_menu(act, perc, state)
        mem.attacked = True
        if ok:
            if any("discard" in str(a.get("effect") or "").lower() for a in mine["card"].get("attacks") or []):
                mem.discarded = True
            if strategy.knocks_out(mine, foe):                  # the result screen may come before the points do
                stats.GAME["ko"] = strategy.points(foe["card"])
            mem.turn_over = True
            wait_turn_change(act, perc)
            mem.ended = True
    elif op == "end_turn":
        act.end_turn()
        if not act.dry:
            time.sleep(0.6)
            if perc.end_dialog(act.frame()):
                act.tap((772, 1560), "confirm end turn")
                time.sleep(1.0)
            wait_turn_change(act, perc)
            mem.ended = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--image")
    ap.add_argument("--serial")
    ap.add_argument("--max-turns", type=int, default=999)
    ap.add_argument("--games", type=int, default=0, help="stop after this many finished games")
    args = ap.parse_args()
    publish.INFO["job"] = "Battle"

    import builtins
    echo, t_start = builtins.print, time.time()

    def say(*a, **k):
        line = f"{time.time() - t_start:7.1f} " + " ".join(str(x) for x in a)
        echo(line, **k)
        publish.log(line)
    builtins.print = say
    perc = Perception()
    blank = np.zeros((2412, 1080, 3), np.uint8)
    perc.ocr(blank[:60, :200], 2.0)
    perc.ocr(blank[:200, :600])                     # load the text reader and deck images now, not on the clock
    HANDS.find(blank, perc.db)
    mem = Memory()

    if args.image:
        frame = cv2.imread(args.image)
        st = perc.read(frame)
        hand = perc.read_hand(frame)
        print(summarize(st))
        print("  hand:", [(h["name"], round(h["score"], 2)) for h in hand])
        print("  ->", {k: (v if k != "hand" else v["name"]) for k, v in next_action(st, hand, mem).items()})
        return

    cap = ADBCapturer(serial=args.serial)
    grab = cap.capture_raw

    def grab_and_publish(*a, **k):
        img = grab(*a, **k)
        publish.frame(img)
        return img
    cap.capture_raw = grab_and_publish
    if cap.start_video():
        print("live video stream running")
    publish.follow(lambda: cap.video)
    act = Actuator(cap, dry_run=args.dry_run, log=print)
    if not args.dry_run:
        cap.touch("UP", 240, 2110)      # a previous run killed mid-peek can leave a card held
    stamp = time.strftime("%Y%m%d_%H%M%S")
    logdir = os.path.join(HERE, "logs", stamp)
    stop = os.path.join(HERE, "STOP")
    n, last_turn, acts_this_turn, my_turns = 0, "unknown", 0, 0
    last_menu, held, last_rescue = 0.0, [], 0.0
    scouted, intel = set(), {}
    turn_start = game_start = time.time()
    print("bot running" + (" (DRY RUN - nothing is sent)" if args.dry_run else "") + f"; logs in {logdir}")

    last_change, last_small, errors = time.time(), None, 0
    while not os.path.exists(stop):
        try:
            t0 = time.time()
            frame = cap.capture()
            t_cap = time.time() - t0
        except Exception as e:
            errors += 1
            print(f"capture failed ({errors}): {e}")
            time.sleep(min(30, 2 * errors))
            continue
        errors = 0
        small = cv2.resize(frame, (54, 120)).astype("int16")
        if last_small is None or abs(small - last_small).mean() > 3:
            last_change, last_small = time.time(), small
        elif time.time() - last_change > 45:
            # nothing moved for a long time: keep the frame so the unhandled screen can be taught
            os.makedirs(logdir, exist_ok=True)
            cv2.imwrite(os.path.join(logdir, f"stuck_{int(time.time())}.png"), frame)
            print("screen unchanged for 45 s - saved a stuck_ frame")
            cap.tap(60, 2150)                   # closes a card or menu left open; harmless otherwise
            last_change = time.time()
        if frame.mean() < 3:
            print("screen is black (phone asleep/locked?) - waiting")
            time.sleep(3)
            continue
        if perc.coin_waiting(frame):
            print("coin flip -> flick")
            cap.swipe(540, 1840, 540, 1200, 150)
            time.sleep(3.5)
            continue
        if perc.end_dialog(frame):
            print("'End your turn?' dialog -> OK")
            cap.tap(772, 1560)
            time.sleep(1.5)
            mem.ended = True
            continue
        t0 = time.time()
        st = perc.read(frame)
        t_read = time.time() - t0
        publish.update(state=st)

        # no big button: maybe a result screen or a menu (their colours can look like a turn tint)
        # reading the whole screen is slow: skip it while the board just animates (dark menu button
        # showing, no white prompt banner, and something moved recently)
        animating = (frame[1870:1925, 55:115].mean() < 170 and frame[385:405, 200:880].mean() < 225
                     and time.time() - last_change < 8)
        if st["button"] is None and not animating and time.time() - last_menu > 4:
            last_menu = time.time()
            battle = frame[1870:1925, 55:115].mean() < 170 and time.time() - last_change < 6
            r = menu_step(perc, cap, frame, prompt_only=battle)
            if time.time() - last_menu > 1:
                print(f"  read {'prompts' if battle else 'screen'} in {time.time() - last_menu:.1f} s")
            if r:
                print(f"menu: {r}")
            if args.games and stats.FINISHED >= args.games:
                print(f"{stats.FINISHED} game(s) finished - stopping as asked")
                break
            if r:
                if r == "battle!":
                    mem.reset_game()
                    game_start = time.time()
                    last_turn = "unknown"
                time.sleep(2.0)
                continue

        setup = (st["button"] is None and st["turn"] in ("me", "unknown") and not st["me"]["active"]
                 and not any(st["me"]["bench"])                    # a dimmed mid-game board still shows a bench
                 and frame[2300:2380, 240:840].std() > 8
                 and frame[1870:1925, 55:115].mean() < 170)     # the dark menu button: really a battle board
        if setup:
            # my active was knocked out: the game asks to pick a replacement from the bench
            banner = " ".join(t for _, t, p in perc.ocr(frame[350:580]) if p > 0.3).lower()
            if "switch in" in banner or "new active" in banner:
                best, bx = None, None
                bench = [perc.read_slot(frame, b, f"me_b{i}") for i, b in enumerate(BOARD["me_bench"])]
                note_energy(perc, st)
                bx = strategy.choose_promote(bench, st["opp"]["active"])
                best = bench[bx].get("hp") if bx is not None else None
                i = bx if bx is not None else 0
                x, y = center(BOARD["me_bench"][i])
                print(f"promote prompt -> bench{i} (hp {best})")
                cap.tap(int(x), int(y))
                time.sleep(2.5)
                continue
        # fallback: a battle board that has sat still with no button may be the opening setup, misread
        if (st["button"] is None and st["turn"] != "opponent" and not act.dry and time.time() - last_change > 15
                and time.time() - last_rescue > 20 and frame[1870:1925, 55:115].mean() < 170):
            last_rescue = time.time()
            print(f"board still for 15 s (turn {st['turn']}, setup={setup})\n{summarize(st)}")
            basic = next((h for h in get_hand(act, perc, mem, frame) if is_basic(h["card"])), None)
            if basic and not st["me"]["active"]:
                print("ACTION bench", basic["name"], "- rescue: nothing placed yet")
                act.place_hand_card(basic, BOARD["me_active"], "opening Pokemon")
                continue
        if st["button"] == "start_battle" or setup:
            hand = get_hand(act, perc, mem, frame)
            a = next_action(st, hand, mem)
            if a["op"] == "bench" and a["slot"] == "active":
                n += 1; log_decision(logdir, n, frame, st, a)
                print(summarize(st)); print("ACTION", a["op"], a["hand"]["name"], "-", a["why"])
                execute(a, act, perc, mem, frame, st)
            elif st["button"] == "start_battle":
                act.start_battle()
            time.sleep(1.0)
            continue

        if st["turn"] != "me" or st["button"] != "end_turn":
            # only a real opponent turn ends mine: a card in mid-animation also reads as "not my turn"
            if st["turn"] == "opponent" or getattr(mem, "ended", False):
                if last_turn != "opponent":
                    scouted.clear()
                last_turn = "opponent"
            if st["turn"] == "opponent" and not act.dry and frame[1870:1925, 55:115].mean() < 170:
                scout(act, perc, st, scouted, intel)
            time.sleep(0.2)
            continue

        # ---- my turn, board interactive
        if last_turn != "me" or getattr(mem, "ended", False):
            mem.ended = False
            turn_start = time.time()
            mem.new_turn(); mem.turn_over = False; acts_this_turn = 0; my_turns += 1
            if mem.turn_no <= 2:
                stats.GAME.setdefault("start", turn_start)
            stats.GAME["turns"] = mem.turn_no
            stats.GAME.pop("ko", None)
            print(f"\n=== my turn #{mem.turn_no} ===")
            if my_turns > args.max_turns:
                break
        last_turn = "me"
        if time.time() - turn_start < 25 and not act.dry and identify_unknown(act, perc, st, held):
            continue                            # read the board again with the new knowledge
        st["energy_ready"] = perc.energy_available(frame)
        st["me_status"] = perc.active_status(frame)
        note_energy(perc, st)
        stats.GAME.update(me=st["me"]["points"], opp=st["opp"]["points"])
        if st["opp"]["points"] > mem.opp_points:            # one of mine was knocked out, with its energy
            mem.discarded, mem.opp_points = True, st["opp"]["points"]
        st["elapsed"] = time.time() - turn_start
        t0 = time.time()
        hand = get_hand(act, perc, mem, frame) if st["elapsed"] < 45 else []
        t_hand = time.time() - t0
        st["elapsed"] = time.time() - turn_start
        a = next_action(st, hand, mem)
        if st["elapsed"] > 70:
            a = {"op": "end_turn", "why": "90 s turn clock nearly out"}
        print(f"clock: {st['elapsed']:.0f} s into turn {mem.turn_no}, {(time.time() - game_start) / 60:.1f} min into game")
        n += 1; acts_this_turn += 1
        publish.update(state=st, clock=f"{st['elapsed']:.0f}s of 90", hand=[h["name"] for h in hand], hand_x=[h["tap"][0] for h in hand],
                       thoughts=mem.thoughts[-7:],
                       action=f"{a['op']} {(a.get('hand') or {}).get('name', '')} - {a['why']}")
        log_decision(logdir, n, frame, st, a)
        print(summarize(st))
        print("  hand:", [(h["name"], round(h["score"], 2)) for h in hand])
        print("ACTION", a["op"], a.get("name") or (a.get("hand") or {}).get("name", ""), "-", a["why"])
        if acts_this_turn > MAX_ACTIONS_PER_TURN:
            a = {"op": "end_turn", "why": "action budget exceeded"}
        t0 = time.time()
        execute(a, act, perc, mem, frame, st)
        print(f"timing: screenshot {t_cap:.1f}  board {t_read:.1f}  hand {t_hand:.1f}  {a['op']} {time.time() - t0:.1f} s")
        last_change = time.time()
        time.sleep(0.2)
    print("stopped")


if __name__ == "__main__":
    main()
