"""Rule-based policy.  next_action(state, hand, mem) -> one action dict, or end_turn.

Actions: {"op": "bench"|"evolve"|"attach"|"trainer"|"attack"|"end_turn", ...}
`mem` is the bot's own memory of what it did (energy attached per Pokémon, per-turn limits) because
reading attached energy from pixels is the least reliable part of perception.
"""
import re

import strategy

ENERGY = ["Grass", "Fire", "Water", "Lightning", "Psychic", "Fighting", "Darkness", "Metal"]

# Trainers whose effect needs no targeting/decision -> safe to just play.
SAFE_TRAINERS = {
    # only cards that resolve with no on-screen choice (May/Communication/Irida etc. open a picker)
    "Poké Ball", "Pokégear 3.0", "Professor's Research", "Copycat", "Youngster", "Red", "Leaf",
    "Flame Patch",      # no choice; the game refuses it (card returns to hand) if not playable
}


_BYNAME = None


def card_by_name(name):
    global _BYNAME
    if _BYNAME is None:
        import json, os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pokemon_cards.json"), encoding="utf-8") as f:
            _BYNAME = {}
            for c in json.load(f):
                _BYNAME.setdefault(c["name"], c)
    return _BYNAME.get(name)


def stage2_base(card):
    """Basic name a Stage 2 card ultimately evolves from (None if not a Stage 2)."""
    if "Stage 2" not in card.get("card_type", ""):
        return None
    s1 = card_by_name(evolves_from(card) or "")
    return evolves_from(s1) if s1 else None


class Memory:
    def __init__(self):
        self.reset_game()

    def reset_game(self):
        self.seen = set()           # names of my own cards seen so far (= what my deck can evolve into)
        self.energy = {}            # slot -> {"name":str,"types":[...]}
        self.discarded = False      # may there be Fire energy in my discard pile (for Flame Patch)
        self.opp_points = 0
        self.turn_no = 0
        self.new_turn()

    def new_turn(self):
        self.attached = False
        self.supporter = False
        self.retreated = False
        self.attacked = False
        self.played = set()         # slot keys of Pokémon placed/evolved this turn
        self.tried = {}             # action signature -> attempts
        self.thoughts = []          # plain-language reasoning for the live viewer
        self.turn_no += 1

    def energy_of(self, slot, name):
        e = self.energy.get(slot)
        if not e or e["name"] != name:
            e = {"name": name, "types": []}
            self.energy[slot] = e
        return e["types"]


def tried_before(mem, key):
    return mem.tried.get(key, 0) > 0


def card_kind(card):
    t = card.get("card_type", "")
    if t.startswith("Trainer"):
        return t.split(" - ")[-1]       # Item / Supporter / Tool / Stadium
    return "Pokémon"


def evolves_from(card):
    m = re.search(r"Evolves from (.+)$", card.get("card_type", ""))
    return m.group(1).strip() if m else None


def is_basic(card):
    return card.get("card_type", "").endswith("Basic") and card.get("card_type", "").startswith("Pok")


def attack_damage(atk):
    m = re.match(r"\d+", str(atk.get("damage") or "0"))
    return int(m.group()) if m else 0


def can_pay(cost, have):
    """cost: ['Fire','Colorless'...]; have: list of energy names (capitalised)."""
    have = list(have)
    need_c = 0
    for c in cost:
        if c == "Colorless":
            need_c += 1
        elif c in have:
            have.remove(c)
        else:
            return False
    return len(have) >= need_c


def best_attack(card, have):
    best = None
    for i, a in enumerate(card.get("attacks") or []):
        if can_pay(a.get("cost", []), have):
            d = attack_damage(a)
            if best is None or d >= best[1]:
                best = (i, d, a)
    return best


def plan_card(card, seen):
    """The strongest form this Pokémon can grow into, using only cards seen in my deck."""
    frontier, best = [card["name"]], card
    for _ in range(2):
        nxt = [c for c in map(card_by_name, seen) if c and evolves_from(c) in frontier]
        frontier = [c["name"] for c in nxt]
        for c in nxt:
            if max_damage(c) > max_damage(best):
                best = c
    return best


def max_damage(card):
    best = 0
    for a in card.get("attacks") or []:
        m = re.search(r"does (\d+) more damage", str(a.get("effect") or ""))
        bonus = int(m.group(1)) if m and "extra" in str(a.get("effect")) else 0
        best = max(best, attack_damage(a) + bonus)
    return best


def energy_wanted(card):
    """(energy for the cheapest attack, energy that is still useful)."""
    costs, most = [], 0
    for a in card.get("attacks") or []:
        n = len(a.get("cost") or [])
        costs.append(n)
        m = re.search(r"at least (\d+) extra", str(a.get("effect") or a.get("description") or ""))
        most = max(most, n + (int(m.group(1)) if m else 0))
    return (min(costs) if costs else 0), most


def energy_target(me, seen, foe=None):
    """Which of my Pokémon should get this turn's energy."""
    best = None
    act = me["active"]
    if strategy.knocks_out(act, foe, "Fire") and not strategy.knocks_out(act, foe):
        return "active"                  # this energy turns the attack into a knockout
    slots = [("active", act)] + [(f"bench{i}", b) for i, b in enumerate(me["bench"])]
    if strategy.doomed(act, foe) and not strategy.my_hit(act, foe, "Fire") and any(me["bench"]):
        slots = slots[1:]                # it will be knocked out before it ever attacks
    for key, p in slots:
        if not p or not p.get("card"):
            continue
        card, have = p["card"], len(p.get("energy") or [])
        final = plan_card(card, seen)
        cheapest, most = energy_wanted(final)
        most = max(most, energy_wanted(card)[1])
        if have >= most:
            continue
        score = max(max_damage(final), 10) + (p.get("hp") or 0) / 10
        if key == "active":
            score *= 1.4
            if have < energy_wanted(card)[0] <= have + 1:
                score += 60          # this attachment switches the attack on right now
        elif have:
            score += 15              # finish one attacker rather than spreading
        if best is None or score > best[0]:
            best = (score, key)
    return best[1] if best else "active"


def my_damage(me, seen):
    a = me["active"]
    if not a or not a.get("card"):
        return 0
    b = best_attack(a["card"], [e.capitalize() for e in a.get("energy") or []])
    return b[1] if b else 0


def ready_damage(p):
    """What this Pokémon could hit for right now with its attached energy."""
    b = best_attack(p["card"], [e.capitalize() for e in p.get("energy") or []])
    if not b:
        return 0
    extra = len(p.get("energy") or []) - len(b[2].get("cost") or [])
    return max_damage(p["card"]) if extra >= 2 else b[1]


def retreat_cost(card):
    r = card.get("retreat")
    if isinstance(r, list):
        return len(r)
    m = re.match(r"\d+", str(r or ""))
    return int(m.group()) if m else 0


def targeted_trainer(name, state, mem):
    """(target or None, reason) if a supporter that needs a condition is worth playing now."""
    me = state["me"]
    if name == "Lillie":
        for key, p in [("active", me["active"])] + [(f"bench{i}", b) for i, b in enumerate(me["bench"])]:
            if p and p.get("card") and "Stage 2" in p["card"].get("card_type", "") and p.get("hp_max", 0) - p.get("hp", 0) >= 40:
                return ("me", key), "heal a damaged Stage 2"
    if name == "May" and mem.turn_no > 1 and sum(b is None for b in me["bench"]) >= 2:
        return (None, None), "search for Pokémon"
    return None, None




def next_action(state, hand, mem, my_turn_first=False):
    me = state["me"]
    elapsed = state.get("elapsed", 0)      # seconds since my turn began
    hurry = elapsed > 45                   # no more trainers, evolutions or retreats
    if hurry:
        hand = [h for h in hand or [] if state["me"]["active"] is None]
    act = me["active"]
    hand = hand or []

    mem.thoughts = []
    if hurry:
        mem.thoughts.append(f"{elapsed:.0f}s into the turn: skipping optional plays")
    mem.seen.update(h["name"] for h in hand if h.get("card"))
    mem.seen.update(p["name"] for p in [act] + list(me["bench"]) if p and p.get("card"))

    def tried(sig, limit=2):
        mem.tried[sig] = mem.tried.get(sig, 0) + 1
        return mem.tried[sig] > limit

    foe = state["opp"]["active"]
    may_attach = not mem.attached and state.get("energy_ready", True)
    extra = "Fire" if may_attach else None          # my deck only makes Fire energy

    # 1. no active Pokémon -> promote / place a basic
    if act is None:
        i = strategy.choose_promote(me["bench"], foe)
        if i is not None and me["bench"][i].get("card"):
            return {"op": "promote", "slot": f"bench{i}", "why": "active empty"}
        for h in hand:
            if is_basic(h["card"]) and not tried(("setup", h["name"])):
                return {"op": "bench", "hand": h, "slot": "active", "why": "no active pokémon"}

    # 1b. a knockout that wins the game comes before everything else
    if act is not None and foe and foe.get("card") and mem.turn_no > 1 and not mem.attacked and not state.get("me_status"):
        if strategy.wins_game(foe, me.get("points", 0), any(state["opp"]["bench"])):
            if strategy.knocks_out(act, foe):
                mem.thoughts.append(f"knocking out {foe['name']} wins the game")
                if not tried(("attack_menu",), limit=1):
                    return {"op": "attack_menu", "why": "this knockout wins the game"}
            elif strategy.knocks_out(act, foe, extra) and not tried(("attach", "active")):
                return {"op": "attach", "slot": "active", "why": "one energy away from winning"}

    # 1c. Cyrus / Sabrina when they set up a knockout: before another supporter uses up the turn's one
    if not mem.supporter and act is not None:
        for h in hand:
            if h["name"] in ("Cyrus", "Sabrina"):
                target, why = strategy.supporter_play(h["name"], state, extra)
                if why and not tried(("trainer", h["name"]), limit=1):
                    mem.thoughts.append(f"{h['name']}: {why}")
                    return {"op": "trainer", "hand": h, "kind": "Supporter", "target": target, "why": why}

    # 2. bench basics
    free = [i for i, b in enumerate(me["bench"]) if b is None]
    if free:
        basics = [h for h in hand if is_basic(h["card"])]
        basics.sort(key=lambda h: -(h["card"].get("hp") or 0))
        for h in basics:
            sig = ("bench", h["name"], free[0])
            if not tried(sig):
                return {"op": "bench", "hand": h, "slot": f"bench{free[0]}", "why": "develop bench"}

    # 2b. Rare Candy: Basic in play (not placed this turn) -> Stage 2 in hand
    if mem.turn_no > 2:
        candy = next((h for h in hand if h["name"] == "Rare Candy"), None)
        if candy:
            slots = [("active", act)] + [(f"bench{i}", b) for i, b in enumerate(me["bench"])]
            for h in hand:
                base = stage2_base(h["card"])
                if not base:
                    continue
                for key, p in slots:
                    if p and p.get("name") == base and key not in mem.played:
                        sig = ("candy", h["name"], key)
                        if not tried(sig):
                            return {"op": "candy", "hand": candy, "evo": h, "slot": key, "n": len(hand),
                                    "why": f"Rare Candy {base} -> {h['name']}"}

    # 3. evolve (not on the turn the pokémon was played, never on turn 1)
    if mem.turn_no > 2:
        slots = [("active", act)] + [(f"bench{i}", b) for i, b in enumerate(me["bench"])]
        for h in hand:
            base = evolves_from(h["card"])
            if not base:
                continue
            for key, p in slots:
                if p and p.get("name") == base and key not in mem.played:
                    sig = ("evolve", h["name"], key)
                    if not tried(sig):
                        return {"op": "evolve", "hand": h, "slot": key, "why": f"{base} -> {h['name']}"}

    # 4. safe trainers
    for h in hand:
        k = card_kind(h["card"])
        if h["name"] == "Flame Patch":
            if tried_before(mem, ("trainer", "Flame Patch")):
                mem.discarded = False               # still in the hand after playing it: the game refused
            if not mem.discarded:
                continue
        if k == "Supporter" and mem.supporter:
            continue
        if k in ("Item", "Supporter") and h["name"] in SAFE_TRAINERS and not tried(("trainer", h["name"]), limit=1 if h["name"] == "Flame Patch" else 2):
            return {"op": "trainer", "hand": h, "kind": k, "why": "safe draw/search"}

    # 5. attach energy where it does the most
    if not mem.attached and act is not None and state.get("energy_ready", True):
        key = energy_target(me, mem.seen, foe)
        who = act if key == "active" else me["bench"][int(key[5:])]
        if who and who.get("card"):
            goal = plan_card(who["card"], mem.seen)
            mem.thoughts.append(f"energy: {who['name']} gains most (building to {goal['name']}, "
                                f"{max_damage(goal)} dmg, has {len(who.get('energy') or [])})")
        if not tried(("attach", key)):
            return {"op": "attach", "slot": key, "why": f"attach energy to {key}"}

    # 5b. supporters that only make sense in some positions (after energy, so damage is known)
    if not mem.supporter and act is not None:
        for h in hand:
            if card_kind(h["card"]) == "Supporter":
                target, why = targeted_trainer(h["name"], state, mem)
                if why and not tried(("trainer", h["name"]), limit=1):
                    return {"op": "trainer", "hand": h, "kind": "Supporter", "target": target, "why": why}

    # 5c. retreat: to take a knockout, to save an ex, or for a much harder hitter
    if not hurry and act is not None and act.get("card") and not mem.retreated and not state.get("me_status"):
        cost = retreat_cost(act["card"])
        have = len(act.get("energy") or [])
        now = strategy.my_hit(act, foe)
        danger = strategy.threat(foe, act["card"])
        mem.thoughts.append(f"{act['name']} hits for {now}; they can do {danger} back to its {act.get('hp', '?')} HP")
        ready = [i for i, b in enumerate(me["bench"]) if b and b.get("card")]
        if ready and have >= cost and not strategy.knocks_out(act, foe):
            pick = why = None
            killers = [i for i in ready if strategy.knocks_out(me["bench"][i], foe)]
            savers = [i for i in ready if not strategy.doomed(me["bench"][i], foe)
                      and strategy.points(me["bench"][i]["card"]) < strategy.points(act["card"])]
            if killers:
                pick = max(killers, key=lambda i: -strategy.points(me["bench"][i]["card"]))
                why = f"{me['bench'][pick]['name']} can knock out {foe['name']}"
            elif strategy.points(act["card"]) >= 2 and strategy.doomed(act, foe) and savers:
                pick = max(savers, key=lambda i: (strategy.my_hit(me["bench"][i], foe), me["bench"][i].get("hp") or 0))
                why = f"save {act['name']}: it would be knocked out ({strategy.points(act['card'])} points)"
            else:
                i = max(ready, key=lambda i: strategy.my_hit(me["bench"][i], foe))
                dmg = strategy.my_hit(me["bench"][i], foe)
                if dmg >= now + 30 and not strategy.doomed(me["bench"][i], foe):
                    pick, why = i, f"bench attacker hits {dmg} vs {now}"
            if pick is not None and not tried(("retreat",), limit=1):
                mem.thoughts.append(why)
                return {"op": "retreat", "slot": f"bench{pick}", "why": why}

    # 6. attack: the game's own attack menu tells us what is affordable (cost icons go dark when unpaid)
    if foe and act is not None:
        mem.thoughts.append(f"opponent active: {foe['name']} {foe.get('hp', '?')} HP")
    if state.get("me_status"):
        mem.thoughts.append("asleep or paralyzed: cannot attack")
        pass        # Asleep/Paralyzed: cannot attack or retreat -> skip the slow menu, just end turn
    elif act is not None and not mem.attacked and act.get("card") and (act["card"].get("attacks")):
        if not tried(("attack_menu",), limit=1):
            return {"op": "attack_menu", "why": "try best affordable attack"}

    return {"op": "end_turn", "why": "nothing left to do"}
