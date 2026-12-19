"""Battle maths: who can knock out whom, what it is worth, and which targets to go after.

A "slot" is what perception returns for a Pokémon: {card, name, hp, hp_max, energy?, energy_n?}.
"""
import re

WIN_POINTS = 3


def points(card):
    """Points the other player gets for knocking this out."""
    name = (card or {}).get("name", "")
    if name.endswith(" ex") or (card or {}).get("ex"):
        return 3 if name.startswith("Mega ") else 2
    return 1


def _payable(cost, have):
    have = list(have)
    anything = 0
    for c in cost:
        if c == "Colorless":
            anything += 1
        elif c in have:
            have.remove(c)
        else:
            return False
    return len(have) >= anything


def attack_hit(atk, attacker, n_energy, target):
    """Damage one attack does to `target`: printed number, extra-energy bonus, +20 weakness."""
    m = re.match(r"\d+", str(atk.get("damage") or "0"))
    d = int(m.group()) if m else 0
    effect = str(atk.get("effect") or "")
    need, more = re.search(r"at least (\d+) extra", effect), re.search(r"does (\d+) more damage", effect)
    if need and more and n_energy - len(atk.get("cost") or []) >= int(need.group(1)):
        d += int(more.group(1))
    if d and target and target.get("weakness") == attacker.get("type"):
        d += 20
    return d


def my_hit(slot, foe, extra=None):
    """Best damage my Pokémon can do to `foe` now (or with one more energy of type `extra`)."""
    if not slot or not slot.get("card"):
        return 0
    have = [e.capitalize() for e in slot.get("energy") or []] + ([extra] if extra else [])
    target = (foe or {}).get("card")
    return max((attack_hit(a, slot["card"], len(have), target)
                for a in slot["card"].get("attacks") or [] if _payable(a.get("cost") or [], have)), default=0)


def knocks_out(slot, foe, extra=None):
    return bool(foe and foe.get("card") and foe.get("hp") and my_hit(slot, foe, extra) >= foe["hp"])


def wins_game(foe, my_points, bench_left):
    """Would knocking `foe` out end the game in my favour?"""
    return my_points + points(foe.get("card")) >= WIN_POINTS or not bench_left


def threat(foe, card):
    """Most damage their Pokémon could do to my `card` on their next turn (they attach one energy)."""
    if not foe or not foe.get("card") or not card:
        return 0
    n = foe.get("energy_n")
    n = 2 if n is None else n + 1                    # not read yet: assume a cheap attack is ready
    return max((attack_hit(a, foe["card"], n, card)
                for a in foe["card"].get("attacks") or [] if len(a.get("cost") or []) <= n), default=0)


def doomed(slot, foe):
    return bool(slot and slot.get("card") and threat(foe, slot["card"]) >= (slot.get("hp") or 0) > 0)


def choose_promote(bench, foe):
    """Index of the benched Pokémon to send to the Active Spot, or None."""
    def score(i):
        b = bench[i]
        card = b.get("card")
        lives = not doomed(b, foe)
        return (knocks_out(b, foe), lives, 0 if lives else -points(card), my_hit(b, foe), b.get("hp") or 0)
    ready = [i for i, b in enumerate(bench) if b]
    return max(ready, key=score) if ready else None


def supporter_play(name, state, extra):
    """(target or None, reason) if Cyrus or Sabrina wins something right now, else (None, None)."""
    me, opp = state["me"], state["opp"]
    act, foe = me["active"], opp["active"]
    if not act or not act.get("card") or not foe:
        return None, None
    bench = [(i, b) for i, b in enumerate(opp["bench"]) if b and b.get("card") and b.get("hp")]
    ko_now = knocks_out(act, foe, extra)
    if name == "Cyrus":                              # only Pokémon that already have damage
        targets = [(points(b["card"]), i, b) for i, b in bench
                   if b["hp"] < b.get("hp_max", 0) and knocks_out(act, b, extra)]
        if targets:
            worth, i, b = max(targets, key=lambda t: (t[0], -t[1]))
            if not ko_now or worth > points(foe.get("card")):
                return ("opp", f"bench{i}"), f"pull up damaged {b['name']} and knock it out"
    if name == "Sabrina" and bench and not ko_now:   # the opponent picks which one comes up
        all_bench = [b for b in opp["bench"] if b]
        if len(bench) == len(all_bench) and all(knocks_out(act, b, extra) for _, b in bench):
            return (None, None), "anything they switch in can be knocked out"
        if points(act["card"]) >= 2 and doomed(act, foe) and all(b.get("energy_n") == 0 for b in all_bench):
            return (None, None), f"force their attacker out to protect {act['name']}"
    return None, None
