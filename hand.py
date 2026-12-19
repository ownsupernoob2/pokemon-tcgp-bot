"""Read the fanned hand from one screenshot.

Each card of our deck is described by SIFT features of its card image.  Even the thin visible
sliver of a fanned card matches them, wherever it sits and however it leans, so no card has to be
held.  Holding one (which shows it enlarged) is only the fallback for a part of the fan nothing
explains - a card that is not in the deck list; it is then added to the list.
"""
import os

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DECK_FILE = os.path.join(HERE, "deck.txt")          # one card name per line
TAP_Y = 2110
X0, Y0, X1, Y1 = 200, 1960, 920, 2340               # screen region holding the hand
MIN_MATCHES = 12                                    # true cards score 30+, false hits under 10
DECK = ["Entei ex", "Torchic", "Combusken", "Mega Blaziken ex", "Torkoal", "Magby", "Rare Candy",
        "Flame Patch", "Poké Ball", "Professor's Research", "Leaf", "Cyrus", "Sabrina", "Lillie", "May"]


class HandReader:
    def __init__(self):
        self.sift = cv2.SIFT_create(contrastThreshold=0.02)
        self.refs = None                             # [(card, keypoints, descriptors)]
        self.prints = {}                             # name -> image of the print this deck uses
        self.last = None                             # (hand picture, result)
        self.names = list(DECK)
        if os.path.exists(DECK_FILE):
            with open(DECK_FILE, encoding="utf-8") as f:
                self.names = [n.strip() for n in f if n.strip()]

    def _add(self, card):
        path = os.path.join(HERE, "card_images", card["image"].split("/")[-1])
        im = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        if im is None:
            return
        kp, des = self.sift.detectAndCompute(cv2.resize(im, (245, 342), interpolation=cv2.INTER_AREA), None)
        if des is not None:
            self.refs.append((card, kp, des))

    def find(self, frame, db):
        """[(x of the card's left edge, matches, card)] for the deck cards visible in the hand."""
        if self.refs is None:
            self.refs = []
            for c in db.cards:
                if c["name"] in self.names:
                    self._add(c)
        gray = cv2.cvtColor(frame[Y0:Y1, X0:X1], cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (144, 76), interpolation=cv2.INTER_AREA)
        if self.last is not None and float(cv2.absdiff(small, self.last[0]).mean()) < 1.0:
            return self.last[1]
        kp, des = self.sift.detectAndCompute(gray, None)
        if des is None or len(kp) < 2:
            return []
        matcher, found = cv2.BFMatcher(), []
        for card, rkp, rdes in self.refs:
            if self.prints.get(card["name"], card["image"]) != card["image"]:
                continue
            good = [a for a, b in matcher.knnMatch(des, rdes, k=2) if a.distance < 0.8 * b.distance]
            while len(good) >= MIN_MATCHES:          # one pass per copy of the card in the hand
                src = np.float32([rkp[a.trainIdx].pt for a in good])
                dst = np.float32([kp[a.queryIdx].pt for a in good])
                M, inl = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=3)
                if M is None or inl.sum() < MIN_MATCHES:
                    break
                scale, angle = np.hypot(M[0, 0], M[0, 1]), np.degrees(np.arctan2(M[1, 0], M[0, 0]))
                if 0.9 < scale < 1.2 and abs(angle) < 15:
                    found.append((int(M[0, 2]) + X0, int(inl.sum()), card))
                good = [a for a, used in zip(good, inl.ravel()) if not used]
        kept = []
        for f in sorted(found, key=lambda f: -f[1]):    # prints of one card overlap: keep the best
            if all(abs(f[0] - q[0]) > 28 for q in kept):
                kept.append(f)
        for _, inliers, card in kept:
            if inliers >= 60:                        # unmistakable: stop comparing the other prints
                self.prints.setdefault(card["name"], card["image"])
        kept = sorted(kept, key=lambda f: f[0])
        self.last = (small, kept)
        return kept

    def _peek(self, act, perc, x):
        tap = (x, TAP_Y)
        f = act.peek(tap)
        card, score = perc.read_enlarged(f, tap) if f is not None else (None, 0.0)
        act.log(f"  held the card at {x}: {card['name'] if card else '?'} ({score:.2f})")
        if card is None or score < 0.8:
            return None
        if card["name"] not in self.names and self.refs is not None:
            self.names.append(card["name"])
            self._add(card)
            with open(DECK_FILE, "w", encoding="utf-8") as fh:
                fh.write("\n".join(self.names))
        return card

    def read(self, act, perc, frame):
        """[{name, card, score, tap, index}] left to right; neighbouring copies are listed once."""
        if frame[2300:2380, 240:840].std() < 8:
            return []                                # no hand on screen
        found = self.find(frame, perc.db)
        spots = [(x, c) for x, _, c in found]
        if not found:
            card = self._peek(act, perc, 540)
            spots = [(450, card)] if card else []
        elif found[0][0] > 345:                      # something unexplained left of the first card
            card = self._peek(act, perc, found[0][0] - 60)
            if card:
                spots.insert(0, (found[0][0] - 74, card))
        out = []
        for k, (x, card) in enumerate(spots):
            tap = (x + (90 if k == len(spots) - 1 else 18), TAP_Y)
            if out and out[-1]["name"] == card["name"]:
                out[-1]["tap"] = tap
                continue
            out.append({"name": card["name"], "card": card, "score": 0.99, "tap": tap})
        for i, h in enumerate(out):
            h["index"] = i
        return out
