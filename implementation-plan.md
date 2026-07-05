
## Project Goal

Build a Python application that connects to an Android device/emulator via **ADB**, continuously captures the Pokémon TCG Pocket (PTCGP) game screen, and produces a **structured, real-time understanding of the game state**:

- Whose turn it is
- What cards are in each player's hand (mine only — opponent's hand is hidden by the game, so just detect count/back-of-card)
- What card is in each active/bench slot, for both players
- Current HP of each Pokémon in play
- Energy attached to each Pokémon (count + type if visible)
- Prize/point counters for both players
- Turn timer / phase (my turn vs opponent's turn vs animation/transition)

This is a **perception-only** system for now — no decision-making, no automated play. The deliverable is:
1. A background process that polls the screen via ADB.
2. A recognition pipeline that identifies cards and reads game state.
3. A **live preview window** showing the raw screen capture with detected regions overlaid (bounding boxes + labels) so I can visually verify what the software thinks it's seeing.
4. A structured game-state object (Python dict / JSON) printed or logged each time it updates, e.g.:

```json
{
  "turn": "player",
  "turn_number": 4,
  "player": {
    "active": {"card_id": "A1-033", "name": "Charizard ex", "hp_current": 180, "hp_max": 330, "energy": ["fire", "fire", "colorless"]},
    "bench": [
      {"card_id": "A1-004", "name": "Charmander", "hp_current": 60, "hp_max": 60, "energy": []},
      null,
      null
    ],
    "hand_count": 4,
    "points": 1
  },
  "opponent": {
    "active": {"card_id": "A1-115", "name": "Mewtwo ex", "hp_current": 90, "hp_max": 150, "energy": ["psychic"]},
    "bench": [null, null, null],
    "hand_count": 5,
    "points": 0
  }
}
```

---

## Inputs I Already Have

**Card database**: hosted JSON file at
`https://raw.githubusercontent.com/LucachuTW/CARDS-PokemonPocket-scrapper/refs/heads/main/pokemon_cards.json`

Download this once at setup and cache it locally (don't fetch it live on every run) — treat it as the source of truth and re-download manually when a new set drops. Confirmed schema:

```json
{
  "id": 1,
  "name": "Surskit",
  "hp": 60,
  "type": "Grass",
  "card_type": "Pokémon - Basic",
  "evolution_type": "Basic",
  "image": "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/pocket/B3a/B3a_001_EN_SM.webp",
  "attacks": [
    {"cost": ["Colorless"], "name": "Ram", "damage": "10", "effect": ""}
  ],
  "ability": {"name": "No ability", "effect": "N/A"},
  "weakness": "Fire",
  "retreat": 1,
  "rarity": "◊",
  "fullart": false,
  "shiny": false,
  "ex": false,
  "set_details": "Paradox Drive (B3a)",
  "pack": "Every pack",
  "alternate_versions": [],
  "artist": "Yoriyuki Ikegami",
  "flavorText": "...",
  "probabilities": {"1-3 card": 1, "4 card": 0, "5 card": 0},
  "crafting_cost": 35
}
```

Key points for the AI assistant:
- `id` is a usable unique key directly — no need to build a composite key this time. Use `id` as the index into the card reference database everywhere internally.
- `image` is a **full remote URL** (hosted on a DigitalOcean CDN), not a local filename this time. Download each card's image once during index-building and cache it to a local `card_images/` folder (named by `id`), so recognition never depends on network access at runtime. Handle download failures gracefully (retry, then skip + log) since this will be a one-time batch of a couple thousand HTTP requests.
- Images are `.webp` — same note as before: confirm Pillow/OpenCV can decode `.webp` before building the hash index.
- `card_type` (e.g. `"Pokémon - Basic"`, `"Pokémon - Stage 1 - Evolves from Surskit"`) is a free-text field — trainer/item/supporter cards will use a different `card_type` string (not `"pokemon"` in a separate `type` field like before). Scan the full JSON for distinct `card_type` prefixes to find all non-Pokémon categories before writing filtering logic, rather than assuming.
- `attacks` is now present with `name`, `cost` (list of energy types), `damage`, and `effect` text — this is the data that was missing before. `ability` is always present as an object, using `{"name": "No ability", "effect": "N/A"}` as the explicit "none" sentinel rather than omitting the field — check for that sentinel rather than just checking if the key exists.
- `rarity` uses diamond/star symbols (`◊`, etc.) — make sure these are handled as UTF-8 correctly when loading/printing, in case of encoding issues on Windows console output.
- This attack/ability data isn't needed for the recognition system being built right now, but store it as part of each card's record anyway (load the whole object, not just the fields needed for hashing) since it'll be used later once this moves to decision-making.

**Device**: I'm running Pokémon TCG Pocket on my **phone**, connected via ADB (not an emulator). Confirmed: `adb devices` shows the phone connected, and `adb shell wm size` reports **Physical size: 1080x2412**. Use this resolution as the baseline for region calibration — no need to re-detect it, but keep the `regions.json` keyed by resolution anyway in case this ever runs on a different device.

## Capture Method

- Use **ADB** (`adb exec-out screencap -p` or `adb shell screencap` + pull) to grab screenshots from my phone (physical device, connected via USB/wireless ADB — already confirmed, not an emulator).
- Poll on an interval (start with ~2 frames/second — PTCGP is turn-based, no need for high FPS) or, better, only re-run recognition when the frame changes meaningfully (hash the frame, skip processing if near-identical to last frame, to save compute).
- Make the ADB device serial configurable (support both physical device and emulator, e.g. BlueStacks/LDPlayer ADB ports).

## Card Recognition Approach

Cards in PTCGP are static, known images — **do not train a classifier**. Instead:

1. **Build a reference index at startup**: for every card in my database, load its artwork image, compute a **perceptual hash (pHash)** and/or **ORB keypoint descriptors**, and store these in an in-memory index (card_id → hash/descriptors). Cache this index to disk so it doesn't rebuild every run.
2. **At runtime**, crop the screen regions where cards appear (see "Screen Regions" below), preprocess the crop (perspective correction if the card is at an angle, resize, normalize lighting), compute its hash/descriptors, and find the nearest match in the reference index (Hamming distance for pHash, or descriptor matching for ORB — use pHash first since it's simpler and faster; only fall back to ORB matching if pHash accuracy is too low on rotated/scaled cards).
3. Set a confidence/distance threshold — if no reference card is close enough, mark the slot as `"unknown"` rather than guessing wrong.
4. Handle the card back (face-down / opponent's hand) as its own special case — detect "a card exists here" without trying to identify it.

## Screen Regions (Layout Detection)

PTCGP has a fixed UI layout per device resolution/aspect ratio — it does not need a trained object detector like Clash Royale did.

1. Capture one clean reference screenshot for each relevant game phase (my turn, opponent's turn, card detail popup, etc.).
2. Manually (or via a small helper tool this project should build) define bounding box coordinates for each functional zone:
   - My active Pokémon slot
   - My bench slots (up to 3)
   - My hand card slots (variable count)
   - Opponent's active Pokémon slot
   - Opponent's bench slots
   - Opponent's hand (count only)
   - HP number overlays (usually rendered near/on each Pokémon)
   - Energy icons attached per Pokémon
   - Points/prize counters for both sides
   - Turn indicator / timer region
3. Store these as a config file (e.g. `regions.json`) keyed by resolution/aspect ratio, in case the phone's resolution ever needs to be re-detected (e.g. app running in a different display mode), rather than hardcoding coordinates that only work for one resolution.
4. **Build a small interactive calibration tool** as part of this project: display a captured screenshot, let me click-drag to draw each region once, and save it to `regions.json`. This avoids hardcoding pixel coordinates by hand.

## Hand Card Recognition (Fanned/Overlapping Cards)

Unlike the active/bench slots, hand cards are **fanned out and overlap each other** on screen — a direct crop-and-hash of each hand card position will not work reliably, since a card that's mostly covered by its neighbor won't hash-match cleanly against a reference image.

Instead of passively reading the hand from a static screenshot, **interact with the phone to reveal each card cleanly**:

- Simulate a **tap+hold and slow slide from right to left** along the bottom of the screen (where the hand fan sits) via ADB (`adb shell input swipe x1 y1 x2 y2 duration_ms`), which should cycle through the fanned cards and bring each one into an enlarged/clear view one at a time as it's dragged over.
- Alternatively, a plain **tap** on each hand card's approximate position (`adb shell input tap x y`) may bring up an enlarged single-card view directly — test both approaches once the game is on screen and use whichever the game actually responds to.
- Implement this as its own function, e.g. `capture_hand_card(index)`, which: sends the appropriate ADB input, waits briefly for the UI animation to settle, captures a screenshot, crops the now-clean enlarged card region, hashes/matches it, then handles backing out of the enlarged view (tap elsewhere / swipe back / whatever dismiss gesture the game uses) before the next card can be checked.
- This means hand-card recognition is **on-demand/interactive** rather than continuously passive like the rest of the board — it takes real time (animation + settle delay) per card, so don't call it on every polling cycle; call it when the hand is expected to have changed (e.g. after a draw) or on an explicit request.
- Note this is a small step beyond pure passive observation, since it involves sending real input to the phone — still not playing the game, but flag this distinction if it matters for how the project is scoped.
- The exact swipe/tap coordinates and the enlarge/dismiss gestures need to be discovered empirically against the real game — build this as a quick manual test script first (send one swipe, screenshot the result, look at it) before wiring it into the full `capture_hand_card` function.



- Crop the relevant region, run OCR (use **PaddleOCR** or **EasyOCR** — both handle stylized game fonts better than Tesseract) to read HP and point numbers.
- If OCR proves unreliable on the game font, fall back to a simple approach: crop each digit, use template matching against the ~10 digit glyphs captured directly from the game (should be very reliable since the font never changes).
- Energy icons: identify by color/icon shape template matching (there are only ~10 energy types, so template matching per icon is more reliable than OCR).

## Turn Detection

- Identify a clear visual signal the game shows for whose turn it is (e.g. a banner, glow, or button state) and detect that via template matching or color-region checking rather than OCR if possible — should be simple and different from ambiguous states.

## Live Preview Requirement

- Build a simple **OpenCV window** (`cv2.imshow`) or a lightweight local web UI (Flask/FastAPI + a live-refreshing `<img>` tag) that shows:
  - The raw captured frame
  - All detected region boxes drawn on top, each labeled with what was recognized in it (card name + confidence, or HP value, etc.)
  - This should update continuously as new frames are processed, so I can visually confirm accuracy while I use the app normally.

## Project Structure (suggested)

```
ptcgp-vision/
  adb_capture.py        # screen capture via ADB
  card_index.py         # builds/loads the pHash reference index from my card DB
  regions.py            # loads/saves regions.json, calibration tool
  recognize.py          # crops regions, matches cards, reads numbers/energy
  game_state.py         # assembles the structured state dict, tracks turn/history
  preview.py            # live overlay preview window
  main.py               # ties it all together, runs the polling loop
  regions.json          # per-resolution calibrated zone coordinates (generated)
  card_index_cache.pkl  # cached reference hashes (generated)
```

## Build Order (do this incrementally, test at each step)

1. ADB capture working — pull a screenshot on demand, save to disk, confirm it looks right.
2. Card database loader — load my JSON, print a sample card's fields to confirm schema understanding.
3. Reference index builder — hash all card art, verify by re-hashing a cropped card from a real screenshot and confirming it matches the correct card_id.
4. Calibration tool — let me draw regions once on a sample screenshot, save `regions.json`.
5. Recognition loop — apply regions to a live/captured frame, identify cards in each slot, print results to console.
6. HP/points/energy reading — add OCR/template matching for numeric and icon regions.
7. Hand card recognition — build the interactive swipe/tap-and-capture approach for fanned hand cards (test gestures manually first, then wire into `capture_hand_card`).
8. Turn detection — add whose-turn-is-it signal.
9. Live preview overlay — visualize everything above in real time.
10. Assemble into the final structured game-state JSON output.

## Notes for the AI Assistant Writing This

- The card DB schema, download URL, and image handling are specified above — use them directly, but still scan the full JSON file once (distinct `card_type` prefixes, total card count, confirm `id` values are actually unique) before writing matching logic.
- ADB connection and screen resolution are already confirmed (see Device section above) — no need to re-verify, just use them.
- Attack/ability data is now included in the source JSON — carry it through into whatever internal card record structure is built, even though it isn't used by the recognition system yet.
- Keep dependencies to well-maintained libraries: `opencv-python`, `imagehash` or custom pHash, `pytesseract`/`paddleocr`/`easyocr`, `numpy`, `Pillow`, `flask` (only if doing the web preview route).
- Write small test scripts at each build-order step so I can verify accuracy before moving to the next step — don't build the whole pipeline before testing card recognition works.
- Log recognition confidence scores so we can tune thresholds together once real data comes in.