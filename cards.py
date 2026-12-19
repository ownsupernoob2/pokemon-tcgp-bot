"""Card database + artwork-window matcher.

Why artwork instead of whole-card pHash: on the board, the card is overlaid by an
HP number, glow, energy badges and drawn in perspective.  The illustration window is
the one region that is identical between the in-game card and the reference image.

Index = LAB thumbnail (32x48) of the art window of every reference image, cached in
art_index.npz.  Adding a new set = update pokemon_cards.json, download images, run
`python cards.py` (only new images are hashed).
"""
import json
import os
import sys

import cv2
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(HERE, "pokemon_cards.json")
IMAGE_DIR = os.path.join(HERE, "card_images")
INDEX_FILE = os.path.join(HERE, "art_index.npz")

# Art window as a fraction of the (tight) card box.
AX0, AX1, AY0, AY1 = 0.07, 0.93, 0.115, 0.47
TW, TH = 48, 32  # thumbnail size


def url_key(url):
    return os.path.splitext(url.rstrip("/").split("/")[-1])[0]


def _thumb(img_bgr, fx0=AX0, fx1=AX1, fy0=AY0, fy1=AY1):
    h, w = img_bgr.shape[:2]
    a = img_bgr[int(h * fy0):max(int(h * fy1), int(h * fy0) + 2),
                int(w * fx0):max(int(w * fx1), int(w * fx0) + 2)]
    a = cv2.resize(a, (TW, TH), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(a, cv2.COLOR_BGR2LAB)


def _norm(v):
    """v: (..., D) float32 -> zero-mean, unit-norm along last axis (per-channel mean removed
    is done by caller reshaping (-1,3))."""
    v = v - v.mean(axis=-1, keepdims=True)
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-6)


def _desc(lab, cols=None):
    """lab: (TH,TW,3) uint8 -> normalized descriptor.  cols=(c0,c1) restricts to thumbnail columns."""
    x = lab.astype(np.float32)
    if cols:
        x = x[:, cols[0]:cols[1]]
    x = x - x.reshape(-1, 3).mean(0)
    x = x.reshape(-1)
    return x / (np.linalg.norm(x) + 1e-6)


class CardDB:
    def __init__(self):
        with open(DB_FILE, "r", encoding="utf-8") as f:
            self.cards = json.load(f)
        self.by_key = {}
        for c in self.cards:
            if c.get("image"):
                self.by_key[url_key(c["image"])] = c
        self.keys = []
        self.labs = None   # (N,TH,TW,3) uint8
        self.R = None      # (N, TH*TW*3) normalized
        self.load_or_build()

    # ------------------------------------------------------------------ index
    def load_or_build(self):
        have = {}
        if os.path.exists(INDEX_FILE):
            z = np.load(INDEX_FILE, allow_pickle=False)
            for k, l in zip(z["keys"], z["labs"]):
                have[str(k)] = l
        added = 0
        for k, c in self.by_key.items():
            if k in have:
                continue
            p = os.path.join(IMAGE_DIR, k + ".webp")
            if not os.path.exists(p):
                continue
            try:
                im = np.array(Image.open(p).convert("RGB"))[:, :, ::-1]
                have[k] = _thumb(np.ascontiguousarray(im))
                added += 1
            except Exception as e:  # noqa
                print("bad image", p, e)
        if added or not os.path.exists(INDEX_FILE):
            keys = sorted(have)
            np.savez_compressed(INDEX_FILE, keys=np.array(keys), labs=np.stack([have[k] for k in keys]))
            print(f"art index saved: {len(keys)} cards (+{added})")
        self.keys = [k for k in sorted(have) if k in self.by_key]
        self.labs = np.stack([have[k] for k in self.keys])
        self.R = np.stack([_desc(l) for l in self.labs])
        # coarse 12x8 descriptors for fast localisation
        small = np.stack([cv2.resize(l, (12, 8), interpolation=cv2.INTER_AREA) for l in self.labs])
        self.Rs = np.stack([_desc_small(s) for s in small])

    # ------------------------------------------------------------------ matching
    def _sub(self, cols):
        cols = tuple(cols)
        if not hasattr(self, "_subcache"):
            self._subcache = {}
        m = self._subcache.get(cols)
        if m is None:
            c0, c1 = cols
            sub = self.labs[:, :, c0:c1].astype(np.float32)
            sub = sub - sub.reshape(len(sub), -1, 3).mean(1)[:, None, None, :]
            sub = sub.reshape(len(sub), -1)
            m = sub / (np.linalg.norm(sub, axis=1, keepdims=True) + 1e-6)
            self._subcache[cols] = m
        return m

    def match(self, crop_bgr, topk=3, cols=None):
        """Match a tight card crop. Returns list of (score, card_dict)."""
        lab = _thumb(crop_bgr)
        if cols is None:
            s = self.R @ _desc(lab)
        else:
            # partially visible card (fanned hand): compare only visible columns
            s = self._sub(cols) @ _desc(lab, cols)
        order = np.argsort(-s)[:topk * 4]
        out, seen = [], set()
        for i in order:
            c = self.by_key[self.keys[i]]
            sig = (c["name"], c.get("hp"))
            if sig in seen:
                continue
            seen.add(sig)
            out.append((float(s[i]), c))
            if len(out) >= topk:
                break
        return out

    def locate_and_match(self, frame, box, margin=0.18, topk=3):
        """box=(x0,y0,x1,y1) loose/expected card box. Searches shifted/scaled boxes
        (coarse descriptors first, then refine) and returns (score, card, box) of the best."""
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        H, W = frame.shape[:2]
        cands = []
        for sy in (0.88, 0.96, 1.0, 1.08):
            for sx in (0.92, 1.0, 1.08):
                for dy in (-margin, -margin / 2, 0, margin / 2, margin):
                    for dx in (-margin / 2, 0, margin / 2):
                        cw, ch = w * sx, h * sy
                        cx0 = x0 + dx * w - (cw - w) / 2
                        cy0 = y0 + dy * h * 0.5 - (ch - h) / 2
                        b = (int(cx0), int(cy0), int(cx0 + cw), int(cy0 + ch))
                        if b[0] < 0 or b[1] < 0 or b[2] > W or b[3] > H or b[2] - b[0] < 40 or b[3] - b[1] < 40:
                            continue
                        cands.append(b)
        if not cands:
            return 0.0, None, box
        qs = []
        for b in cands:
            lab = _thumb(frame[b[1]:b[3], b[0]:b[2]])
            qs.append(_desc_small(cv2.resize(lab, (12, 8), interpolation=cv2.INTER_AREA)))
        sc = np.stack(qs) @ self.Rs.T          # (ncand, N)
        best_per = sc.max(1)
        top_idx = np.argsort(-best_per)[:6]
        best = (-1.0, None, box)
        for ci in top_idx:
            b = cands[ci]
            res = self.match(frame[b[1]:b[3], b[0]:b[2]], topk=topk)
            if res and res[0][0] > best[0]:
                best = (res[0][0], res, b)
        return best


def _desc_small(lab):
    x = lab.astype(np.float32)
    x = x - x.reshape(-1, 3).mean(0)
    x = x.reshape(-1)
    return x / (np.linalg.norm(x) + 1e-6)


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        sys.stdout.reconfigure(encoding="utf-8")
    db = CardDB()
    print(f"{len(db.keys)} indexed of {len(db.cards)} cards in DB")
