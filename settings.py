"""What the user chose (user.json) and where things are in the game's UI (ui.json).

A game update that moves a button or rewords it is fixed by editing ui.json, not the code.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
UI_FILE, USER_FILE = os.path.join(HERE, "ui.json"), os.path.join(HERE, "user.json")

UI = {
    "missions_button": [963, 2151], "mission_list": [130, 2305], "close": [540, 2305], "home": [137, 2343],
    "pack_cost": 12, "skip": [950, 2320], "pack": [540, 1445], "carousel": [540, 1078],
    "home_boosters": [[235, 1050], [540, 1050], [845, 1050]],
    "tear": [60, 1357, 1040, 1357],
    "rarity_band": [100, 1760, 1000, 2080],
    "pack_slot": [422, 1412, 446, 1442],
    "words": {"home": "wonder", "pack_screen": "offering", "tear": "trace line", "hold": "and hold",
              "weekly": "special pack stamina", "cost_box": ["use items to reduce", "use items to recover", "time until you can open"],
              "choose_items": "use items to open", "never_touch": ["purchase", "gold", "buy"]},
}

USER = {"auto": {"order": [["missions", True], ["daily", True], ["packs", True], ["games", False]], "games": 3, "time": "09:00"},
        "booster": "middle", "packs": 1, "use_hourglasses": False, "max_hourglasses": 24,
        "watch": ["star1", "star2", "star3", "shiny1", "shiny2", "crown1"]}


def _load(path, base):
    out = json.loads(json.dumps(base))
    try:
        with open(path, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                if isinstance(v, dict) and isinstance(out.get(k), dict):
                    out[k].update(v)
                else:
                    out[k] = v
    except (OSError, ValueError):
        pass
    return out


def ui():
    if not os.path.exists(UI_FILE):
        with open(UI_FILE, "w", encoding="utf-8") as f:
            json.dump(UI, f, indent=1)
    return _load(UI_FILE, UI)


def user():
    return _load(USER_FILE, USER)


def save_user(values):
    with open(USER_FILE, "w", encoding="utf-8") as f:
        json.dump(values, f, indent=1)
