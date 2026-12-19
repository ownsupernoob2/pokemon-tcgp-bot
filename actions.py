"""Actuator: turns intents ("bench the card at hand slot 2") into ADB gestures, then waits for the
screen to settle so the next perception read sees the result.

VERIFIED on the phone: dragging a hand card onto a slot places it (setup + bench); tapping the big
button at BTN starts the battle.  UNVERIFIED (need one calibration run with the phone unlocked,
see explore.py): energy drag, attack menu, retreat.  Those coordinates live in GESTURES so they can
be corrected in one place.
"""
import time

import cv2
import numpy as np

from perception import BOARD, ENERGY_ZONE_ME

BTN = (900, 1163)          # End Turn / Start Battle / Reset live around here
CENTER_DROP = (540, 1370)  # where trainer cards are dropped (middle of the board)

GESTURES = {
    "energy_src": ENERGY_ZONE_ME,   # drag from here onto a Pokémon
    "attack_tap": (540, 1370),      # tap own active to open its menu   (UNVERIFIED)
    "attack_btn_x": 540,            # attack rows are stacked vertically (UNVERIFIED)
}


def center(box):
    return ((box[0] + box[2]) // 2, (box[1] + box[3]) // 2)


class Actuator:
    def __init__(self, capturer, dry_run=False, log=print):
        self.cap = capturer
        self.dry = dry_run
        self.log = log

    # ------------------------------------------------------------------ primitives
    def frame(self):
        return self.cap.capture()

    def settle(self, pause=0.45):
        """Give the card animation time to finish (the next board read takes its own screenshot)."""
        time.sleep(pause)

    def tap(self, xy, why=""):
        self.log(f"  tap {xy} {why}")
        if not self.dry:
            self.cap.tap(int(xy[0]), int(xy[1]))
            time.sleep(0.4)

    def drag(self, src, dst, why="", ms=700):
        self.log(f"  drag {src} -> {dst} {why}")
        if not self.dry:
            self.cap.swipe(int(src[0]), int(src[1]), int(dst[0]), int(dst[1]), ms)
            time.sleep(0.5)

    def hold_drag(self, src, dst, why="", lift=120):
        """Reliable card drag: press, lift straight up (so the game grabs the card instead of
        scrolling the fan), glide to the target, pause, release."""
        self.log(f"  hold-drag {src} -> {dst} {why}")
        if self.dry:
            return
        sx, sy = int(src[0]), int(src[1])
        dx, dy = int(dst[0]), int(dst[1])
        ly = sy - lift
        ev = "input motionevent"
        cmds = [f"{ev} DOWN {sx} {sy}", f"{ev} MOVE {sx} {int(sy - lift / 2)}", f"{ev} MOVE {sx} {ly}", "sleep 0.1",
                f"{ev} MOVE {(sx + dx) // 2} {(ly + dy) // 2}", f"{ev} MOVE {dx} {dy}", "sleep 0.2",
                f"{ev} UP {dx} {dy}"]
        self.cap.script(cmds)

    def peek(self, xy, lift=130, hold=0.2):
        """Hold a hand card and lift it a little: the game shows it enlarged.  We return the frame and
        drop the card back where it started, so nothing is played."""
        x, y = int(xy[0]), int(xy[1])
        if self.dry:
            return None
        ev = "input motionevent"
        before = f"{ev} DOWN {x} {y}; {ev} MOVE {x} {y - lift // 2}; {ev} MOVE {x} {y - lift}; sleep {hold}"
        after = f"{ev} MOVE {x} {y - lift // 2}; {ev} MOVE {x} {y}; {ev} UP {x} {y}"
        try:
            f = self.cap.capture_raw(before, after)
        except Exception:
            self.cap.touch("UP", x, y)          # never leave a card held
            raise
        time.sleep(0.2)
        return f

    # ------------------------------------------------------------------ intents
    def start_battle(self):
        self.tap(BTN, "start battle")

    def end_turn(self):
        self.tap(BTN, "end turn")
        if not self.dry:
            time.sleep(0.8)

    def place_hand_card(self, hand_card, slot_box, why=""):
        """Drag a card from the hand onto a board slot (active, bench or a Pokémon to evolve)."""
        self.hold_drag(hand_card["tap"], center(slot_box), why or f"play {hand_card['name']}")
        if not self.dry:
            self.settle()

    def play_trainer(self, hand_card):
        self.hold_drag(hand_card["tap"], CENTER_DROP, f"trainer {hand_card['name']}")
        if not self.dry:
            self.settle()

    def rare_candy(self, candy, find_evo, target_box):
        """Rare Candy: drop the item in the play zone, tap the Basic to evolve, then drag the Stage 2 card
        (located afresh, since the fan re-arranges) onto that Basic."""
        self.hold_drag(candy["tap"], (540, 1250), "rare candy -> play zone")
        if self.dry:
            return
        time.sleep(1.2)
        self.tap(center(target_box), "choose pokémon to evolve")
        time.sleep(1.0)
        evo = find_evo()
        if evo is None:
            self.log("  stage 2 card not found in hand")
            return
        self.hold_drag(evo["tap"], center(target_box), f"{evo['name']} onto target")
        self.settle()

    def attach_energy(self, slot_box):
        self.hold_drag(GESTURES["energy_src"], center(slot_box), "attach energy", lift=0)
        if not self.dry:
            self.settle()

    def open_pokemon_menu(self, slot_box):
        self.tap(center(slot_box), "open pokémon menu")
        if not self.dry:
            self.settle()
