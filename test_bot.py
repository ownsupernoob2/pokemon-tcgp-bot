"""Scenario checks for the battle maths and the policy (no phone needed):  python test_bot.py"""
import strategy
from bot import Memory, card_by_name, next_action


def mon(name, hp=None, energy=0, energy_n=None):
    c = card_by_name(name)
    s = {"card": c, "name": name, "hp": hp or c["hp"], "hp_max": c["hp"], "energy": ["fire"] * energy}
    if energy_n is not None:
        s["energy_n"] = energy_n
    return s


def state(active, bench, foe, foe_bench=(), points=0):
    pad = lambda x: list(x) + [None] * (3 - len(x))
    return {"me": {"active": active, "bench": pad(bench), "points": points},
            "opp": {"active": foe, "bench": pad(foe_bench), "points": 0}, "energy_ready": True, "elapsed": 1}


def play(st, hand=(), turn=4, **flags):
    mem = Memory()
    mem.turn_no = turn
    for k, v in flags.items():
        setattr(mem, k, v)
    return next_action(st, [{"name": n, "card": card_by_name(n), "tap": (300, 2110), "index": i}
                            for i, n in enumerate(hand)], mem)


# weakness: Fire into a Fire-weak Pokémon does +20
weak = next(c for n in ("Bulbasaur", "Oddish", "Caterpie") for c in [card_by_name(n)] if c["weakness"] == "Fire")
assert strategy.my_hit(mon("Torkoal", energy=2), {"card": weak}) == 90
# points
assert [strategy.points(card_by_name(n)) for n in ("Torkoal", "Entei ex", "Mega Blaziken ex")] == [1, 2, 3]
# winning knockout one energy away: attach to the Active before anything else
a = play(state(mon("Entei ex", energy=1), [mon("Torchic")], mon("Larvesta", hp=60), points=2), ["Professor's Research"])
assert (a["op"], a["slot"]) == ("attach", "active"), a
# winning knockout ready: attack at once
a = play(state(mon("Entei ex", energy=2), [], mon("Larvesta", hp=60), points=2), ["Professor's Research"])
assert a["op"] == "attack_menu", a
# Cyrus on a damaged benched Pokémon we can finish, ahead of a draw supporter
a = play(state(mon("Torkoal", energy=2), [], mon("Volcarona"), [mon("Larvesta", hp=30)]), ["Professor's Research", "Cyrus"])
assert a["op"] == "trainer" and a["hand"]["name"] == "Cyrus" and a["target"] == ("opp", "bench0"), a
# Sabrina only when whatever they switch in dies
st = state(mon("Torkoal", energy=2), [], mon("Volcarona"), [mon("Larvesta", hp=60), mon("Fennekin")])
assert play(st, ["Sabrina"])["hand"]["name"] == "Sabrina"
st["opp"]["bench"][1] = mon("Volcarona")
assert play(st, ["Sabrina"], attached=True)["op"] != "trainer"
# a doomed ex retreats behind a one-point Pokémon
st = state(mon("Mega Blaziken ex", hp=20, energy=1), [mon("Torkoal")], mon("Entei ex", energy_n=2))
a = play(st, attached=True)
assert (a["op"], a.get("slot")) == ("retreat", "bench0"), a
# energy goes elsewhere when the Active will die before attacking
st = state(mon("Mega Blaziken ex", hp=20), [mon("Entei ex")], mon("Entei ex", energy_n=2))
a = play(st, retreated=True)
assert (a["op"], a["slot"]) == ("attach", "bench0"), a
# promotion: take the Pokémon that can knock out, else one that survives
assert strategy.choose_promote([mon("Entei ex"), mon("Torkoal", energy=2), None], mon("Larvesta")) == 1
assert strategy.choose_promote([mon("Mega Blaziken ex", hp=20), mon("Torkoal")], mon("Entei ex", energy_n=2)) == 1
print("all scenarios pass")
