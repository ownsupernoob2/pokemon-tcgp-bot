"""Rarity detection on the real reveal screen we recorded, and on every icon pasted onto a reveal background."""
import cv2
import numpy as np

import rarity

real = cv2.resize(cv2.imread("route_packs/screen05.jpg"), (1080, 2412), interpolation=cv2.INTER_CUBIC)
assert rarity.detect(real) == "diamond2", rarity.detect(real)

for kind, counts in (("diamond", (1, 2, 3, 4)), ("star", (1, 2, 3)), ("shiny", (1, 2)), ("crown", (1,))):
    icon = cv2.imread(f"templates/rarity/{kind}.png", cv2.IMREAD_UNCHANGED)
    s = 125 / icon.shape[0]                  # your crops differ in size; in game the icons are about 125 px tall
    icon = cv2.resize(icon, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    for n in counts:
        frame = np.full((2412, 1080, 3), (225, 192, 162), np.uint8)
        for i in range(n):
            x, y, (h, w) = 200 + i * (icon.shape[1] + 15), 1810, icon.shape[:2]
            a = icon[..., 3:] / 255.0
            frame[y:y + h, x:x + w] = (icon[..., :3] * a + frame[y:y + h, x:x + w] * (1 - a)).astype(np.uint8)
        assert rarity.detect(frame) == f"{kind}{n}", (kind, n, rarity.detect(frame))
assert rarity.detect(np.full((2412, 1080, 3), 200, np.uint8)) is None
print("all rarities recognised")
