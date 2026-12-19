"""Which rarity a revealed card is, from the icons under it.

The icons are black-outlined shapes on a plain background: grey diamonds, gold stars, a wide orange
crown, rainbow "shiny" bursts.  Shape and colour are enough, so a redrawn screen keeps working as long
as the icons stay in the band set in ui.json.
"""
import cv2
import numpy as np

import settings

NAMES = {("diamond", 1): "Common", ("diamond", 2): "Uncommon", ("diamond", 3): "Rare",
         ("diamond", 4): "Double Rare", ("star", 1): "Art Rare", ("star", 2): "Super / Special Art Rare",
         ("star", 3): "Immersive Rare", ("shiny", 1): "Shiny", ("shiny", 2): "Shiny Super Rare",
         ("crown", 1): "Crown Rare"}
KEYS = [f"{k}{n}" for k, n in NAMES]


def label(key):
    return NAMES[(key[:-1], int(key[-1]))]


def _kind(hsv, mask, w, h):
    """What one icon is, from the colours inside its outline."""
    inside = hsv[(mask > 0) & (hsv[..., 2] > 90)]
    if len(inside) < 200:
        return None
    vivid = inside[inside[:, 1] > 110]
    if len(vivid) < 0.2 * len(inside):
        return "diamond" if h > 1.15 * w else None
    hues = vivid[:, 0]
    warm = float(((hues >= 8) & (hues <= 38)).mean())
    if warm < 0.7:
        return "shiny"
    return "crown" if w > 1.25 * h else "star"


def detect(frame):
    """'diamond2', 'star1', ... for the card on screen, or None."""
    x0, y0, x1, y1 = settings.ui()["rarity_band"]
    band = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    dark = (hsv[..., 2] < 80).astype(np.uint8) * 255
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    icons = []
    for c in cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if not (65 <= w <= 200 and 80 <= h <= 160):
            continue
        mask = np.zeros(dark.shape, np.uint8)
        cv2.drawContours(mask, [c], -1, 255, -1)
        mask[dark > 0] = 0
        kind = _kind(hsv, mask, w, h)
        if kind:
            icons.append((x, y + h // 2, kind))
    if not icons:
        return None
    icons.sort()
    kind, mid = icons[0][2], icons[0][1]
    n = sum(1 for _, cy, k in icons if k == kind and abs(cy - mid) < 30)
    key = f"{kind}{n}"
    return key if n == len(icons) and key in KEYS else None
