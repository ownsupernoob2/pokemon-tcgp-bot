"""Count the energy discs under a Pokémon by matching the disc emblem (only types with a template
in templates/energy_<type>.png are counted; the current deck is all Fire)."""
import glob
import os

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_TPL = {os.path.basename(p)[7:-4]: cv2.imread(p)
        for p in glob.glob(os.path.join(HERE, "templates", "energy_*.png"))}


def count(frame, box, active, read_digit=None):
    """List of energy type names on the card in `box` (empty list if none)."""
    x0, y0, x1, y1 = box
    top = y1 - (65 if active else 55)
    left, bottom = max(0, x0 - 25), y1 + 45     # discs overhang the card's corner
    strip = frame[top:bottom, left:x1]
    scales = (0.95, 1.0, 1.05) if active else (0.65, 0.7, 0.75, 0.8, 0.85)
    found = []                                    # (score, x, width, type)
    for name, tpl in _TPL.items():
        for s in scales:
            t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            if t.shape[0] > strip.shape[0] or t.shape[1] > strip.shape[1]:
                continue
            r = cv2.matchTemplate(strip, t, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(r > 0.62)
            found += [(float(r[y, x]), x + t.shape[1] / 2, t.shape[1], name, top + y + t.shape[0] // 2)
                      for y, x in zip(ys, xs)]
    out = []
    ys_of = {}
    for sc, cx, w, name, cy in sorted(found, reverse=True):
        if all(abs(cx - ox) > w * 0.75 for _, ox, _ in out):
            out.append((sc, cx, name))
            ys_of[cx] = cy
    if len(out) == 1 and read_digit:
        # from 5 energy on, the game draws one disc with the number beside it
        _, cx, name = out[0]
        k = 1.0 if active else 0.75
        xa, ya = left + int(cx + 8 * k), top
        cy = ys_of[cx]
        crop = frame[cy - int(12 * k):cy + int(28 * k), xa:xa + int(28 * k)]
        n = read_digit(crop)
        if n and n >= 5:                # fewer than 5 are drawn as separate discs
            return [name] * n
    return [n for _, _, n in sorted(out, key=lambda o: o[1])]
