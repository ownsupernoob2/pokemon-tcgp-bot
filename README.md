# PTCGP bot: recognize -> interact -> play

Phone connected over USB with ADB debugging, **screen kept awake and unlocked**
(`adb shell svc power stayon usb` keeps it awake while plugged in).

```
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Card database (the cause of "new cards aren't recognised")
Cards come from https://github.com/LucachuTW/CARDS-PokemonPocket-scrapper (`pokemon_cards.json`).
When a new set drops:
```
venv\Scripts\python.exe download_cards.py      # refresh the JSON
venv\Scripts\python.exe -c "from card_index import CardIndexBuilder as B; B().download_all_images()"
venv\Scripts\python.exe cards.py               # (re)builds art_index.npz, only new images are hashed
```
Cards the matcher can't identify are saved in `unknown_cards/` so you can see what's missing.

## Modules
| file | role |
|---|---|
| `cards.py` | card DB + artwork-window matcher (replaces whole-card pHash in `card_index.py`/`recognize.py`) |
| `perception.py` | frame -> state: both boards, HP, turn, buttons, points, fanned hand |
| `actions.py` | drag/tap gestures + wait-until-settled |
| `bot.py` | rule-based policy (one action at a time) |
| `run_bot.py` | main loop, logging to `logs/` |

```
venv\Scripts\python.exe run_bot.py --image some_screenshot.png   # decide on a saved frame
venv\Scripts\python.exe run_bot.py --dry-run                     # read live screen, send nothing
venv\Scripts\python.exe run_bot.py                               # play (create a file named STOP to halt)
```
Legacy (superseded): `recognize.py`, `card_index.py` (still used for image download), `main.py`, `preview.py`, `web_preview.py`, `regions.*`.

`live_view.py` opens a window showing what the computer sees (boxes, card names, HP, turn, hand).

## What the game needs (learned on a real device, 1080x2412)
- **Drags must lift first**: plain `input swipe` scrolls the hand fan. `Actuator.hold_drag` sends raw
  `input motionevent` DOWN -> lift -> glide -> UP; use it for bench, evolve, trainers and energy.
- **Items/Supporters** are dropped anywhere in the highlighted play zone (not on a Pokémon). May/Cyrus/etc. then open a picker.
- **Rare Candy**: drop in play zone -> game says "choose a Pokémon to evolve" -> tap the Basic -> drag the Stage 2 card onto it
  (`Actuator.rare_candy`; `bot.py` picks it when a Stage 2 in hand matches a Basic in play).
- **Peeking a hand card** (touch, lift, hold) enlarges it; used to read cards that are hidden behind others.
- **Attack**: tap the active Pokémon -> menu; cost icons are dark discs when unpaid (checked per icon in `attack_via_menu`).
  If the menu is unchanged after tapping the attack, it was refused (Asleep/Paralyzed) and the bot ends the turn.
- **End Turn** shows an "End your turn?" dialog while energy/supporter is still usable; the bot confirms it.
- **Coin flips** (Pokémon Checkup, coin attacks) wait for an upward flick on the coin (`Perception.coin_waiting`).
- Attached energy cannot be read reliably from pixels; the bot tracks it itself and uses the menu's cost icons.

- Asleep/Paralyzed (blue badge on the active) blocks both attack and retreat in this game; `Perception.active_status` detects it and the bot skips the attack menu and ends the turn.

## Not done yet
Promoting after a KO, points verification, Supporters that need a target (Cyrus, Sabrina, May),
low-score hand reads (e.g. a 0.28 match is shown but not trusted), and a smarter policy
(`logs/<stamp>/decisions.jsonl` + frames are meant as training data).

## Running on an emulator instead of the phone
An Android Studio emulator lives outside the repo: SDK `E:\Android\Sdk`, AVD `E:\Android\avd` (name `ptcgp`,
Pixel 6 Play Store image, API 34, set to **1080x2412** so all coordinates match the phone).
```
$env:ANDROID_AVD_HOME='E:\Android\avd'; E:\Android\Sdk\emulator\emulator.exe -avd ptcgp
venv\Scripts\python.exe run_bot.py --serial emulator-5554
venv\Scripts\python.exe live_view.py --serial emulator-5554
```
With the phone also plugged in, `--serial` is required (adb refuses to guess between two devices).
Sign in to Google Play and install/log in to Pokémon TCG Pocket by hand in the emulator window.

## Session notes (Dec 18)

- **First full win on the phone**: Random Battle (Beginner), 3-0 against the AI deck.
- Attacking ends the turn and the game asks "End your turn? A Supporter card can be used" - the main loop now taps OK whenever that dialog is on screen.
- Hand size detection (`Perception._hand_count`) was fooled by the cyan "playable" glow (a 9-card fan read as 3). It now re-scores on a saturation profile and `get_hand` retries smaller counts when a peek gives 3+ copies of one card (decks hold at most 2). After a play, the expected size (old size - 1) is tried first.
- `menu_step` in `run_bot.py` walks the post-game screens ("Tap to Proceed" -> Random Battles list -> Beginner -> Battle!) and the "choose a Basic Pokémon to attach an Energy to" / promote prompts by OCR, so several games can run back to back.
- Setup phase (empty board, no button) now places the first Active.
- `keepalive.py` sends a Shift keypress every 10 s so the phone screen does not time out (a WAKEUP keypress does NOT count as activity on an already-awake screen).
- **Emulator**: the AVD images (Android 14 and 16, x86_64 Play Store) crash Pokémon TCG Pocket within ~15 s with `ndk_translation: Undefined instruction 0xd50320bf` (ARM `SEVL`, unsupported by the bundled ARM-to-x86 translator). RAM/CPU do not matter. Use the real phone until a newer translator is available.
- Phone note: when the screen locks (keyguard) the bot cannot continue; unlock the phone and start `run_bot.py --serial <serial>` and `keepalive.py --serial <serial>` again.

### Session notes (Dec 18, evening)
- Time limits: 90 s per turn, 20 min per battle. After 45 s into a turn the bot skips optional plays; after 70 s it ends the turn.
- `hand.py`: reads the hand from card edges and remembers what each visible strip looks like (no card counting).
- `energy.py`: counts Energy discs (Fire template only), including the "one disc + number" form at 5 or more.
- New handling: May's "shuffle into deck" picker, knockout replacement, retreat (not yet seen live), result screens.
- Speed: compressed raw screenshots, cached card/HP reads, one adb call per gesture. The video stream idea
  does not work on this phone (`screenrecord` is blocked).
- Finished games are appended to `logs/results.txt`. Create a `STOP` file to halt the bot.
- Open: card database has no sets after B4b (opponent bench cards from them show as unknown); Cyrus, Lillie and
  retreat are untested live; only tried against Random Battle (Beginner).

## Running the bot

    venv\Scripts\python.exe run_bot.py --serial <adb serial>   # create a file named STOP to halt it
    venv\Scripts\python.exe live_view.py                       # what it sees and why (q closes)
    venv\Scripts\python.exe stats.py                           # wins and losses per policy version
    venv\Scripts\python.exe test_bot.py                        # battle-rule scenarios, no phone needed

- `video.py` streams the screen with scrcpy's server (`vendor/scrcpy`, v5.1, official release) and
  needs `av`; without them the bot falls back to screenshots.
- `strategy.py` holds the battle maths (knockouts, weakness, points, threats); `bot.py` the move order.
- Bump `VERSION` in `stats.py` when the policy changes, so results stay comparable.

## The bot window

`venv\Scripts\pythonw.exe live_view.py --serial <serial>` shows the phone, what the bot is doing, and:

- **Auto** (`auto.py`): opens the game, then runs your chosen steps in order (claim missions, daily battle
  missions, packs, extra games) and repeats daily at the time you set. Ten or more packs use *Open 10 Packs*.
- **Open packs**: booster, how many, whether hourglasses may be spent (and the limit), and which rarities to
  screenshot. Matches are saved in `found/` and announced in the window.
- **Play & missions**: battles, mission claiming, and a check of free packs and hourglasses.
- **Details**: the raw log.

Poke Gold is never used. Hourglasses are only spent with the switch on.

### After a game update

Button positions and the words the bot looks for are in `ui.json` (created on first run). When the bot
reports a screen it does not recognise, the picture is in `logs/stopped.png`. Rarity icons are matched by
shape and colour inside `rarity_band`; `python test_rarity.py` checks them.

## License and credit

[MIT](LICENSE). If you use or share this code, keep the copyright notice, and please credit **ownsupernoob2** with a link to https://github.com/ownsupernoob2/pokemon-tcgp-bot.

`vendor/scrcpy` is from the scrcpy project (Apache 2.0). Pokémon names, card art and game screenshots belong to their owners and are not covered by this license.
