# Watched game, 18 Dec 2026, 19:26–19:32

Result: **won 2–1** in 6.5 minutes. No crashes or errors, and no stuck screens.
Log: `logs/game_watch.log`. Screens at each decision: `logs/20261218_192544/`.

## Issues

| # | Issue | Evidence (seconds into the log) | Cost | Likely fix |
|---|-------|---------------------------------|------|------------|
| 1 | Flame Patch is dragged out even when the game refuses it (nothing to recover) | turns 2 and 3 (53.8, 89.9) | about 8 s each time | Track discarded Fire energy; play it only when there is some |
| 2 | Moves are slow | 6–20 s between actions; turn 6 had used 51 s of 90 before attacking | risk of running out of time on a long turn | Time each wait; act as soon as the board is ready |
| 3 | Retreat and attack-menu steps are the slowest | retreat 312 → 332, Rare Candy 145 → 160 | 15–20 s | Replace fixed pauses with "wait until the screen changes" |
| 4 | Opponent card sometimes can't be read when held | `scout opp_active: could not read it` (132.8, 250.5) | threat estimate falls back to a guess | Retry once when the board is still |
| 5 | Impossible HP on an opponent card: Pidgey 100/60 | 82.0 | could mislead knockout maths | Not diagnosed; check the saved frame, or reject HP above the card's maximum |
| 6 | Title screen was not recognised after the game app restarted (before this game) | earlier run | bot would sit there | Fixed in code ("Tap to Start" + your recorded route), **not yet tested on the phone** |

## Worked

- Retreated Magby for Mega Blaziken ex to take a knockout (312).
- Attached the last energy needed, then took the winning knockout (388–400).
- Rare Candy Torchic → Mega Blaziken ex.
- Stopped by itself after one game.

## Not exercised this game

Sabrina, Cyrus (no damaged benched target seen), May's card picker, and the recorded menu route.

## Second game, after the fixes (19:47, from the title screen)

Won (4th in a row on strategy-1). The recorded route worked from the title screen to the battle.

**Open, most important:** the bot sat at the opening setup ("You are going first", no Pokémon placed)
from about 170 s to 820 s into the run, roughly 10 minutes of the 20-minute limit. It did not place its
first Active Pokémon. Frames: `logs/20261218_194738/stuck_*.png`. Cause not diagnosed; suspect the
`setup` condition in `run_bot.py` rejecting that screen.

Also open:
- Retreat (11 s) and some attacks (13-15 s, includes waiting for the turn to pass) are still slow.
- Opponent cards still sometimes unreadable when held, and some HP values show as "?".
- Two other emulators were running and loading the CPU during these tests.

## 19 Dec: opening-setup freeze

The saved frames are read correctly offline, so the cause lived in the running session and is **not
identified**.  Added a fallback: a battle board still for 15 s gets its state logged and a basic Pokémon
placed.  Not yet exercised in a game.
