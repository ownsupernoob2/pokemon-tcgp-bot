"""Perception: frame -> structured game state.  Geometry is for 1080x2412 (the phone).

Calibrated from real frames of the in-game board (all boxes are x0,y0,x1,y1 in pixels).
"""
import difflib
import os
import re

import cv2
import numpy as np

import energy
from cards import CardDB

HERE = os.path.dirname(os.path.abspath(__file__))

# ----------------------------------------------------------------------------- layout
BOARD = {
    "opp_active": (388, 705, 698, 1090),
    "opp_bench": [(222, 447, 418, 675), (442, 447, 636, 675), (660, 447, 862, 675)],
    "me_active": (372, 1148, 715, 1595),
    "me_bench": [(165, 1635, 395, 1945), (430, 1635, 655, 1945), (688, 1620, 925, 1950)],
}
HAND_BOX = (230, 1960, 860, 2380)
HAND_CW, HAND_CH, HAND_TOP = 245, 345, 1985
BTN_BOX = (770, 1118, 1040, 1208)          # End Turn / Start Battle share this spot
TURN_PATCH = (880, 500, 980, 560)          # board background tint: red = opponent's turn
ME_POINTS = [(320, 2375), (378, 2375), (435, 2375)]
OPP_POINTS = [(645, 175), (700, 175), (760, 175)]
ENERGY_ZONE_ME = (1012, 2075)              # circle showing the energy you can attach this turn
ENERGY_ZONE_OPP = (150, 418)
ENERGY_ZONE_ME_BIG = (965, 2035)           # centre of the lit disc
ENLARGED_BOX = (88, 590, 992, 1855)        # card shown while a hand card is held
ME_DECK_TAP = (960, 2050)

ENERGY_TYPES = ["grass", "fire", "water", "lightning", "psychic", "fighting", "darkness", "metal", "dragon", "colorless"]


def _tm(frame, tpl_name, box, thresh=0.75):
    tpl = _TPL.get(tpl_name)
    if tpl is None:
        p = os.path.join(HERE, "templates", tpl_name + ".png")
        tpl = cv2.imread(p) if os.path.exists(p) else None
        _TPL[tpl_name] = tpl
    if tpl is None:
        return 0.0
    x0, y0, x1, y1 = box
    roi = frame[y0:y1, x0:x1]
    if roi.shape[0] < tpl.shape[0] or roi.shape[1] < tpl.shape[1]:
        return 0.0
    r = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
    return float(r.max())


_TPL = {}


class Perception:
    def __init__(self, db: CardDB = None, use_ocr=True):
        self.db = db or CardDB()
        self.use_ocr = use_ocr
        self._ocr = None
        os.makedirs(os.path.join(HERE, "unknown_cards"), exist_ok=True)
        self._unk_n = 0
        self._match_cache, self._hp_cache = {}, {}
        self._last_hp = {}
        self.opp_energy = {}              # card name -> energy discs, counted while scouting
        self._last_sig = {}
        self.learned = []                  # (slot thumbnail, card) learned by holding a card

    def _cached(self, cache, key, sig, limit, compute, retry_none=False):
        """compute() unless the pixels behind `key` are unchanged since last time."""
        old = cache.get(key)
        if old is not None and old[0].shape == sig.shape and float(cv2.absdiff(old[0], sig).mean()) < limit:
            return old[1]
        val = compute()
        if val is not None or not retry_none:    # a failed HP read is tried again
            cache[key] = (sig, val)
        return val

    # ------------------------------------------------------------------ small helpers
    def turn(self, frame):
        x0, y0, x1, y1 = TURN_PATCH
        r, g, b = frame[y0:y1, x0:x1].reshape(-1, 3).mean(0)[::-1]
        if r - g > 45:
            return "opponent"
        if b - g > 15:
            return "me"
        return "unknown"

    def buttons(self, frame):
        """Which big button is on screen: end_turn | start_battle | None."""
        out = {}
        for n in ("end_turn", "start_battle"):
            out[n] = _tm(frame, n, (700, 1080, 1080, 1250))
        best = max(out, key=out.get)
        return best if out[best] > 0.7 else None

    @staticmethod
    def active_status(frame):
        """True when a blue status badge (Asleep/Paralyzed icon) sits on my active Pokémon."""
        h = cv2.cvtColor(frame[1250:1300, 650:710], cv2.COLOR_BGR2HSV).reshape(-1, 3)
        return float(((h[:, 0] > 90) & (h[:, 0] < 125) & (h[:, 1] > 90)).mean()) > 0.4

    def coin_waiting(self, frame):
        """A coin is on screen waiting to be flicked (Pokémon Checkup / coin-flip attacks)."""
        return _tm(frame, "coin", (330, 1640, 750, 2040)) > 0.8

    def end_dialog(self, frame):
        """'End your turn?' confirmation (shown when something is still usable)."""
        return _tm(frame, "end_dialog_title", (250, 790, 830, 1010)) > 0.8

    def points(self, frame):
        """(mine, opponent) prize points: a scored circle is yellow (the digit in its middle is blue, so
        count yellow *pixels* in a 44px box rather than averaging)."""
        def count(spots):
            n = 0
            for x, y in spots:
                h = cv2.cvtColor(frame[y - 22:y + 22, x - 22:x + 22], cv2.COLOR_BGR2HSV)
                m = (h[..., 0] > 15) & (h[..., 0] < 40) & (h[..., 1] > 100) & (h[..., 2] > 180)
                if float(m.mean()) > 0.25:
                    n += 1
            return n
        return count(ME_POINTS), count(OPP_POINTS)

    # ------------------------------------------------------------------ slots
    @staticmethod
    def _textured(frame, box):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        roi = frame[y0 + h // 5:y1 - h // 5, x0 + w // 5:x1 - w // 5]
        g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        return float(g.std())

    def read_slot(self, frame, box, tag=""):
        """Returns None if empty else dict(card, score, box, hp)."""
        tex = self._textured(frame, box)
        x0, y0, x1, y1 = box
        sig = cv2.resize(cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY), (32, 44), interpolation=cv2.INTER_AREA)
        score, res, bb = self._cached(self._match_cache, tag, sig, 4.0,
                                      lambda: self.db.locate_and_match(frame, box))
        if res is None:
            return None
        if tex < 14 and score < 0.65:
            return None  # empty slot: flat background
        self._last_sig[tag] = sig
        # a card we have held and read beats a guess from the small board image
        card = next((c for s, c in reversed(self.learned) if float(cv2.absdiff(s, sig).mean()) < 8), None)
        if card:
            score = 0.99
        if score < 0.62 and tag.startswith("opp") and tex >= 14:
            # a print newer than the card database: read the name printed on it instead
            card = self._cached(self._match_cache, "name_" + tag, sig, 4.0, lambda: self._card_by_title(frame, box))
            if card:
                score = 0.62
        if score < 0.62:
            # something is there but we do not know it -> save for labelling/learning
            self._save_unknown(frame, bb, tag, score, res)
            return {"card": None, "name": "unknown", "score": score, "box": bb, "alts": [c["name"] for _, c in res]}
        card = card or res[0][1]
        slot = {"card": card, "name": card["name"], "score": score, "box": bb,
                "hp_max": card.get("hp") or 0, "alts": [c["name"] for _, c in res]}
        hp = self.read_hp(frame, bb, slot["hp_max"])
        slot["hp_sure"] = hp is not None
        if hp is None:                           # unreadable (animation): keep what we last saw
            hp = self._last_hp.get((tag, card["name"]), slot["hp_max"])
        self._last_hp[(tag, card["name"])] = slot["hp"] = hp
        slot["energy"] = energy.count(frame, box, tag == "me_active", self.read_digit) if tag.startswith("me") else []
        return slot

    def learn_enlarged(self, tag, frame):
        """`frame` shows the card of slot `tag` enlarged (it is being held): identify and remember it."""
        score, res, _ = self.db.locate_and_match(frame, ENLARGED_BOX, margin=0.04)
        card = res[0][1] if res and score >= 0.8 else self._card_by_title(frame, (110, 640, 850, 1700))
        sig = self._last_sig.get(tag)
        if card is not None and sig is not None:
            self.learned.append((sig, card))
            del self.learned[:-60]
        return card

    @staticmethod
    def enlarged_energy(frame):
        """Number of energy discs under a held (enlarged) card; any type."""
        g = cv2.cvtColor(frame[1730:1870, 80:920], cv2.COLOR_BGR2GRAY)
        c = cv2.HoughCircles(cv2.medianBlur(g, 3), cv2.HOUGH_GRADIENT, 1.2, 80, param1=110, param2=32,
                             minRadius=40, maxRadius=60)
        return 0 if c is None else c.shape[1]

    def _card_by_title(self, frame, box):
        """The card whose name is printed at the top of this board slot, or None."""
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        title = frame[max(0, y0 - 8):y0 + int(h * 0.13), x0 + int(w * 0.12):x0 + int(w * 0.8)]
        text = " ".join(t for _, t, p in self.ocr(title, 2.0) if p > 0.4).strip()
        if len(text) < 3:
            return None
        if not hasattr(self, "_names"):
            self._names = {}
            for c in self.db.cards:
                if c.get("hp") and c["name"] not in self._names or int(c.get("hp") or 0) > int(self._names.get(c["name"], {}).get("hp") or 0):
                    self._names[c["name"]] = c
        hit = difflib.get_close_matches(text, list(self._names), n=1, cutoff=0.75)
        return self._names[hit[0]] if hit else None

    def _save_unknown(self, frame, bb, tag, score, res):
        self._unk_n += 1
        if self._unk_n > 60:
            return
        x0, y0, x1, y1 = bb
        fn = os.path.join(HERE, "unknown_cards", f"{tag}_{self._unk_n}_{res[0][1]['name'].replace(' ', '_')}_{score:.2f}.png")
        cv2.imwrite(fn, frame[y0:y1, x0:x1])

    def read_digit(self, crop):
        """A single white digit with a dark outline, or None."""
        if crop.size == 0:
            return None
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        light = (cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[..., 1] < 50) & (g > 120)
        if light.mean() < 0.08:
            return None                        # no digit drawn: skip the slow OCR
        big = cv2.resize(g, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        for _, text, p in self._reader().recognize(big, allowlist="0123456789", detail=1):
            if text.isdigit() and len(text) == 1 and text != "0" and p > 0.35:
                return int(text)
        return None

    # ------------------------------------------------------------------ HP
    def _reader(self):
        if self._ocr is None:
            import easyocr
            import torch
            torch.set_num_threads(max(4, (os.cpu_count() or 8) // 2))
            self._ocr = easyocr.Reader(["en"], gpu=False, verbose=False)
        return self._ocr

    def ocr(self, img, scale=0.5):
        """readtext on a downscaled image (several times faster); boxes returned in the input's pixels."""
        small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        return [([[px / scale, py / scale] for px, py in box], text, p)
                for box, text, p in self._reader().readtext(small, detail=1, paragraph=False)]

    def read_hp(self, frame, bb, hp_max):
        if not self.use_ocr:
            return hp_max
        x0, y0, x1, y1 = bb
        H, W = frame.shape[:2]
        crop = frame[max(0, y0 - 55):y0 + 25, max(0, x1 - 130):min(W, x1 + 12)]
        if crop.size == 0:
            return hp_max
        # the number is white: compare only the white pixels so board glow does not force a re-read
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        sig = (((hsv[..., 1] < 60) & (hsv[..., 2] > 200)).astype(np.uint8) * 255)
        return self._cached(self._hp_cache, (x1 // 40, y0 // 40, hp_max), sig, 0.6,
                            lambda: self._ocr_hp(crop, hp_max), retry_none=True)

    def _ocr_hp(self, crop, hp_max):
        crop = cv2.resize(crop, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        try:
            res = self._reader().readtext(crop, allowlist="0123456789", detail=1)
        except Exception:
            return None
        best = None
        for _, text, p in res:
            if text.isdigit():
                v = int(text)
                if v % 10 == 0 and 0 < v <= max(hp_max, 10) + 30 and (best is None or p > best[1]):
                    best = (v, p)
        return best[0] if best else None

    # ------------------------------------------------------------------ energy attached
    def read_energy(self, frame, bb):
        """Attached-energy discs overlap the bottom-left corner of the card.  bb must be the slot's
        fixed card box (the localiser may shrink the height)."""
        # DISABLED: Hough/colour detection hallucinated badges on card art.  Only the fire badge has
        # been sampled so far.  The bot tracks attached energy in its own memory instead (bot.Memory).
        # To re-enable: collect frames with each energy type attached (run_bot logs frames to logs/)
        # and build per-type templates.
        return []
        x0, y0, x1, y1 = bb
        w = x1 - x0
        rmin, rmax = int(0.055 * w), int(0.10 * w)
        ys0, ys1 = y1 - int(0.20 * (y1 - y0)), y1 + 12
        xs0, xs1 = x0 - 12, x0 + int(w * 0.95)
        strip = frame[ys0:ys1, max(0, xs0):xs1]
        if strip.size == 0:
            return []
        gray = cv2.GaussianBlur(cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=int(rmin * 1.4),
                                   param1=100, param2=22, minRadius=rmin, maxRadius=rmax)
        out = []
        hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
        if circles is not None:
            for cx, cy, r in sorted(circles[0].tolist(), key=lambda c: c[0]):
                out.append(_classify_energy(hsv, int(cx), int(cy), int(r)))
        return [e for e in out if e]

    # ------------------------------------------------------------------ energy zone / enlarged card
    @staticmethod
    def energy_available(frame):
        """The disc at the bottom-right glows with this turn's energy until it is used: a big saturated
        emblem (>=15% of the area) when lit, ~4% (small badge only) when spent."""
        hsv = cv2.cvtColor(frame[1960:2110, 890:1040], cv2.COLOR_BGR2HSV)
        return float(((hsv[..., 1] > 150) & (hsv[..., 2] > 150)).mean()) > 0.10

    def read_enlarged(self, frame, tap=None, lift=130):
        """Read the card shown while a hand card is held.  Unplayable cards get the huge preview
        (ENLARGED_BOX); playable ones are drawn medium-size just above the finger."""
        best = (None, 0.0)
        x0, y0, x1, y1 = ENLARGED_BOX
        res = self.db.match(frame[y0:y1, x0:x1], topk=3)
        if res:
            best = (res[0][1], res[0][0])
        if best[1] < 0.85 and tap is not None:
            tx, ty = tap
            cy = ty - lift - 10
            box = (tx - 137, cy - 190, tx + 138, cy + 190)
            sc, res2, _ = self.db.locate_and_match(frame, box, margin=0.10)
            if res2 and sc > best[1]:
                best = (res2[0][1], sc)
        return best

    # ------------------------------------------------------------------ hand
    def _hand_card(self, frame, n, i, search=True):
        from cards import AX0, AX1, TW
        left = 240 + (i * 355 / (n - 1) if n > 1 else 0)
        last = i == n - 1
        if last:
            cols = None
        else:
            vis = 355 / (n - 1) / HAND_CW
            cols = (0, max(6, min(int(max(0.12, (vis - 0.04 - AX0) / (AX1 - AX0)) * TW), TW)))
        best = (-1, None, None)
        offs = range(-30, 31, 10) if search else (0,)
        for dy in offs:
            for dx in offs:
                x0, y0 = int(left + dx), HAND_TOP + dy
                crop = frame[y0:y0 + HAND_CH, x0:min(x0 + HAND_CW, 1080)]
                if crop.shape[1] < 60:
                    continue
                r = self.db.match(crop, topk=12, cols=cols)
                if r[0][0] > best[0]:
                    best = (r[0][0], r, (x0, y0))
        return best

    def _refine_title(self, frame, n, i, card):
        """Disambiguate a hand card by reading its visible title text (crisp even when the art strip is thin)."""
        sc, res, pos = card
        if res is None or (sc >= 0.88 and False):
            return card
        import difflib
        vis_w = int(355 / (n - 1)) if (n > 1 and i < n - 1) else 200
        x0 = max(0, pos[0] + 4)
        strip = frame[1988:2052, x0:min(1080, pos[0] + vis_w + 4)]
        if strip.shape[1] < 30:
            return card
        strip = cv2.resize(strip, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
        try:
            words = self._reader().readtext(strip, detail=1, paragraph=False)
        except Exception:
            return card
        text = " ".join(t for _, t, p in words if p > 0.2).lower().strip()
        text = "".join(ch for ch in text if ch.isalnum() or ch in " '-é")
        if len(text) < 3:
            return card
        best = None
        for s_art, c in res:
            nm = c["name"].lower()
            sim = max(difflib.SequenceMatcher(None, text, nm[:max(len(text), 3)]).ratio(),
                      max((difflib.SequenceMatcher(None, w, nm.split()[0] if nm.split() else nm).ratio() for w in text.split()), default=0))
            tot = s_art + 0.6 * sim
            if best is None or tot > best[0]:
                best = (tot, s_art, c)
        _, s_art, c = best
        new_res = [(s_art, c)] + [(a, b) for a, b in res if b is not c]
        return (s_art, new_res, pos)

    @staticmethod
    def hand_count_fast(frame):
        return Perception._hand_count(frame)

    @staticmethod
    def hand_count_alts(frame, max_n=10):
        """Candidate hand sizes, most likely first (used to retry when a read gives >2 copies of a card)."""
        first = Perception._hand_count(frame, max_n)
        out = [first]
        for n in range(first - 1, 1, -1):
            out.append(n)
        return out

    @staticmethod
    def _hand_count(frame, max_n=10):
        """Card count from the fan's tall vertical edges: for each n, the fan predicts where the left
        border of every card sits; pick the n whose predicted borders are strongest vs the gaps."""
        g = cv2.cvtColor(frame[2040:2230, 200:900], cv2.COLOR_BGR2GRAY).astype(np.float32)
        gx = np.abs(cv2.Sobel(cv2.GaussianBlur(g, (3, 3), 0), cv2.CV_32F, 1, 0, ksize=3)).mean(0)
        prof = np.convolve(gx, np.ones(5) / 5, "same")
        best, best_n = -1, 1
        for n in range(2, max_n + 1):
            L = [243 + i * 342 / (n - 1) + 8 for i in range(n - 1)]
            e = np.mean([prof[max(0, int(x) - 200 - 9):int(x) - 200 + 10].max() for x in L])
            mids = [(L[i] + L[i + 1]) / 2 for i in range(len(L) - 1)]
            m = np.mean([prof[int(x) - 200] for x in mids]) if mids else prof.mean()
            r = e / (m + 1e-3)
            if r > best:
                best, best_n = r, n
        n_old = best_n if best > 1.8 else 1
        Perception._last_old = n_old
        # A glowing (playable) hand can make a sub-multiple of the true count look best (3 or 5 for a
        # 9-card fan, whose edges are a subset).  Re-score on a glow-insensitive saturation profile and
        # prefer the larger count when the old answer is a sub-multiple of it.
        r = frame[2180:2330, 200:900]
        sat = cv2.cvtColor(r, cv2.COLOR_BGR2HSV)[..., 1].astype(np.float32)
        sx = np.abs(cv2.Sobel(cv2.GaussianBlur(sat, (3, 3), 0), cv2.CV_32F, 1, 0, ksize=3)).mean(0)
        sp = np.convolve(sx, np.ones(3) / 3, "same")
        base = np.median(sp) + 1e-3
        sc = {}
        for n in range(2, max_n + 1):
            L = [243 + i * 342 / (n - 1) + 8 for i in range(n - 1)]
            sc[n] = float(np.mean([sp[max(0, int(x) - 206):int(x) - 193].max() for x in L]) / base)
        top = max(sc.values())
        n_new = max(n for n, v in sc.items() if v >= 0.5 * top)
        if n_new != n_old and n_old >= 3 and (n_new - 1) % (n_old - 1) == 0:
            step = (n_new - 1) // (n_old - 1)
            Ln = [243 + i * 342 / (n_new - 1) + 8 for i in range(n_new - 1)]
            vals = [sp[max(0, int(x) - 206):int(x) - 193].max() for x in Ln]
            shared = [v for i, v in enumerate(vals) if (i + 1) % step == 0 or False]
            extra = [v for i, v in enumerate(vals) if i % step != 0]
            # the in-between edges only exist if the hand really has n_new cards
            if extra and np.mean(extra) >= 0.5 * max(np.mean(vals), 1e-3) and np.mean(extra) / base > 3.0:
                return n_new
        return n_old

    def read_hand(self, frame, max_n=9):
        """Fanned hand: each card is mostly covered by its right-hand neighbour, so match only the
        visible left part of each card's art (offset search per card)."""
        if frame[2300:2380, 240:840].std() < 8:      # no hand on screen
            return []
        n = self._hand_count(frame, max_n)
        cards = [self._hand_card(frame, n, i) for i in range(n)]
        hand = []
        for i, (sc, res, pos) in enumerate(cards):
            if res is None:
                continue
            card = res[0][1]
            hand.append({"index": i, "name": card["name"], "card": card, "score": sc,
                         "alts": [c["name"] for _, c in res], "pos": pos,
                         "tap": (pos[0] + (60 if i < n - 1 else 120), pos[1] + 120)})
        return hand

    # ------------------------------------------------------------------ full read
    def read(self, frame):
        me_pts, opp_pts = self.points(frame)
        s = {
            "turn": self.turn(frame),
            "button": self.buttons(frame),
            "me": {"active": self.read_slot(frame, BOARD["me_active"], "me_active"),
                   "bench": [self.read_slot(frame, b, f"me_b{i}") for i, b in enumerate(BOARD["me_bench"])],
                   "points": me_pts},
            "opp": {"active": self.read_slot(frame, BOARD["opp_active"], "opp_active"),
                    "bench": [self.read_slot(frame, b, f"opp_b{i}") for i, b in enumerate(BOARD["opp_bench"])],
                    "points": opp_pts},
        }
        return s


def _classify_energy(hsv, cx, cy, r):
    m = np.zeros(hsv.shape[:2], np.uint8)
    cv2.circle(m, (cx, cy), max(int(r * 0.85), 3), 255, -1)
    px = hsv[m > 0]
    px = px[px[:, 2] > 120]                      # drop the dark symbol/outline
    if len(px) < 10:
        return None
    h, s, v = np.median(px[:, 0]), np.median(px[:, 1]), np.median(px[:, 2])
    if s < 35:
        return "colorless" if v > 170 else "metal"
    if h < 10 or h > 168:
        return "fire"
    if h < 22:
        return "fighting"
    if h < 38:
        return "lightning"
    if h < 85:
        return "grass"
    if h < 135:
        return "water"
    return "psychic"


def summarize(state):
    def sl(s):
        if not s:
            return "-"
        e = ",".join(s.get("energy", []))
        return f"{s['name']}({s.get('hp','?')}/{s.get('hp_max','?')}{' E:' + e if e else ''} {s['score']:.2f})"
    out = [f"turn={state['turn']} button={state['button']} pts me={state['me']['points']} opp={state['opp']['points']}"]
    for side in ("opp", "me"):
        out.append(f"  {side} active: {sl(state[side]['active'])}")
        out.append(f"  {side} bench : " + " | ".join(sl(b) for b in state[side]["bench"]))
    return "\n".join(out)


if __name__ == "__main__":
    import sys
    p = Perception()
    for fn in sys.argv[1:]:
        print(fn)
        print(summarize(p.read(cv2.imread(fn))))
