"""Add card sets that pokemon_cards.json lacks, from pocket.limitlesstcg.com.

    python update_cards.py            # adds every missing set, downloads its images, rebuilds the art index
"""
import html
import json
import os
import re
import shutil
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "pokemon_cards.json")
SITE = "https://pocket.limitlesstcg.com"
CDN = "https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com/pocket/"
ENERGY = dict(G="Grass", R="Fire", W="Water", L="Lightning", P="Psychic", F="Fighting", D="Darkness",
              M="Metal", C="Colorless", N="Dragon", Y="Fairy")
S = requests.Session()
S.headers["User-Agent"] = "card-db-updater"


def get(url):
    r = S.get(url, timeout=30)
    r.raise_for_status()
    time.sleep(0.15)                                  # be gentle with the site
    return r


def text(fragment):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def parse(page, set_code, number):
    body = page[page.index('class="card-text"'):page.index('class="card-prints"')]
    title = text(re.search(r'card-text-title">(.*?)</p>', body, re.S).group(1))
    name = text(re.search(r'card-text-name">(.*?)</span>', body, re.S).group(1))
    hp = re.search(r"(\d+) HP", title)
    energy = re.search(r"- (Grass|Fire|Water|Lightning|Psychic|Fighting|Darkness|Metal|Dragon|Colorless) -", title)
    kind = text(re.search(r'card-text-type">(.*?)</p>', body, re.S).group(1))
    attacks = []
    for info, effect in re.findall(r'card-text-attack-info">(.*?)</p>\s*<p class="card-text-attack-effect">(.*?)</p>', body, re.S):
        cost = text(re.search(r'ptcg-symbol">(.*?)</span>', info, re.S).group(1)) if "ptcg-symbol" in info else ""
        rest = text(re.sub(r'<span class="ptcg-symbol">.*?</span>', "", info, flags=re.S))
        m = re.match(r"(.*?)\s*(\d+[+x×]?)?$", rest)
        attacks.append({"cost": [ENERGY.get(ch, "Colorless") for ch in cost if ch.isalpha()], "name": m.group(1),
                        "damage": m.group(2) or "", "effect": text(effect).replace("[", "[")})
    wrr = text(" ".join(re.findall(r'card-text-wrr">(.*?)</p>', body, re.S)))
    weak = re.search(r"Weakness: (\w+)", wrr)
    retreat = re.search(r"Retreat: (\d+)", wrr)
    return {"name": name, "hp": int(hp.group(1)) if hp else None, "type": energy.group(1) if energy else "Unknown Type",
            "card_type": kind, "evolution_type": kind.split(" - ")[1] if " - " in kind else "",
            "image": f"{CDN}{set_code}/{set_code}_{number:03d}_EN_SM.webp", "attacks": attacks, "ability": None,
            "weakness": weak.group(1) if weak else "N/A", "retreat": retreat.group(1) if retreat else "N/A",
            "ex": name.endswith(" ex"), "set_details": set_code}


def main():
    with open(DB, encoding="utf-8") as f:
        cards = json.load(f)
    have = {c["image"].split("/")[-2] for c in cards if c.get("image")}
    index = get(SITE + "/cards").text
    new_sets = sorted(set(re.findall(r'href="/cards/([A-Za-z0-9-]+)"', index)) - have)
    print("missing sets:", new_sets or "none")
    added = []
    next_id = max(c["id"] for c in cards) + 1
    for code in new_sets:
        nums = sorted({int(n) for n in re.findall(rf'href="/cards/{code}/(\d+)"', get(f"{SITE}/cards/{code}").text)})
        print(code, len(nums), "cards", flush=True)
        for n in nums:
            try:
                c = parse(get(f"{SITE}/cards/{code}/{n}").text, code, n)
                path = os.path.join(HERE, "card_images", c["image"].split("/")[-1])
                if not os.path.exists(path):
                    data = get(c["image"]).content
                    with open(path, "wb") as f:
                        f.write(data)
                c["id"], next_id = next_id, next_id + 1
                added.append(c)
            except Exception as e:  # skip a broken card, keep the rest
                print("  skipped", code, n, e)
    if added:
        shutil.copy(DB, DB + ".bak")
        with open(DB, "w", encoding="utf-8") as f:
            json.dump(cards + added, f, indent=2, ensure_ascii=False)
        from cards import CardDB
        CardDB()                                       # indexes the new images
    print(f"added {len(added)} cards")


if __name__ == "__main__":
    main()
