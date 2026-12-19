# Game State Understanding (Beyond Raw Detection)

## How Pokémon TCG Pocket Actually Works (context for the rules below)

Knowing the actual game rules matters here because the event/state logic above needs to model real game mechanics, not just guess at patterns from pixels. Key rules:

- **Decks are 20 cards** (much smaller than the physical TCG's 60), so games are fast — typically only a handful of turns.
- **Win condition: first to 3 points wins** (some cards, like ex Pokémon, award 2 points when knocked out instead of 1) — matches the 3-yellow-circle detection described below. A player can also win if the opponent has no cards left to draw, or has no Pokémon left in play.
- **Going first vs second**: the player who goes first does **not** draw a card on their first turn, and does **not** get an Energy generated on their first turn either. The player who goes second draws normally and gets Energy on turn 1. This is a deliberate balance mechanic — going second has a slight advantage because of this. Worth encoding: turn 1 behaves differently depending on which side went first, so don't assume identical logic for both players' opening turns.
- **Energy generation is automatic**, not drawn from the deck — each player generates one Energy of a semi-random type each turn (biased toward the types in their deck) and can attach it to one Pokémon. This is different from the physical game's Energy cards. This is why `energy_queue` exists as its own tracked thing separate from hand cards.
- **One Active Spot, up to 3 Bench slots** per side — matches the existing region layout (`_active`, `_bench_0/1/2`).
- **Retreating** costs Energy (the `retreat` field in the card DB) and swaps the Active Pokémon with a benched one — this is a distinct event from a knockout, and both result in "the active slot's occupant changed," so the event log needs to be able to tell these apart (a retreat means the old active Pokémon is now on the bench somewhere, not gone; a knockout means it's gone and a point was likely scored).
- **Evolution**: a Pokémon can evolve mid-game (Stage 1/Stage 2), which changes its identity and usually its max HP while keeping its position on the board — this looks like "the card in this slot changed" but isn't a knockout or a new card being played, it's a transformation of the same board position. Worth distinguishing from a knockout/replacement in the event log, similar to the evolution_type/evolvesFrom-style fields in the card database.
- **A knockout awards points to whoever scored it**, tied to the point-circle mechanic already described.

## Turn tracking, board changes, points, events

Right now `GameStateManager` just overwrites fields with whatever the latest recognition says — no memory of what happened between polls, no sense of events. This is the next layer: still perception-only, no interaction beyond what already exists (hand swipe, tap-to-enlarge), just turning "what's on screen right now" into "what happened," using the actual rules above to interpret changes correctly (e.g. telling a retreat apart from a knockout, or an evolution apart from a new card being played).


**Turn tracking**: track `last_turn` vs `current_turn` explicitly and increment `turn_number` correctly when a new player-turn actually starts. Currently `turn_number` stays at `0` in real output — confirm whether it's being incremented anywhere and fix it.

**Board change detection**: when a slot's occupant changes, figure out *which* of the three real causes it is — knockout (Pokémon is gone, point likely scored), retreat (old occupant should now appear on the bench instead, not vanish), or evolution (same board position, new card identity, likely higher max HP, matches an `evolvesFrom` relationship in the card DB). Use the debounce logic from the recognition fixes so a single bad frame doesn't get misread as any of these.

**Point tracking as events**: each side has 3 point circles that turn yellow one at a time as points are scored; 3 yellow = game over. Track the yellow-circle count as a discrete number per side, and treat an increase as a scoring event (not just a silently overwritten number). Detect all-3-yellow as a game-over state.

**Event log**: emit these as a simple list (e.g. `state_mgr.events`) of structured entries like `{"type": "knockout", "target": "opponent_bench_1"}` or `{"type": "point_scored", "side": "opponent", "total": 2}` or `{"type": "game_over", "winner": "player"}`, alongside the regular state snapshot — so it's possible to reason about what happened, not just what's currently visible.