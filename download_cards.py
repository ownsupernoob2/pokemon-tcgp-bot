import requests
import json
import os
import sys

# Reconfigure stdout to use UTF-8 on Windows terminal
if sys.platform.startswith("win"):
    sys.stdout.reconfigure(encoding="utf-8")

URL = "https://raw.githubusercontent.com/LucachuTW/CARDS-PokemonPocket-scrapper/refs/heads/main/pokemon_cards.json"
OUTPUT_FILE = "pokemon_cards.json"

def download_and_inspect():
    print(f"Downloading card database from {URL}...")
    response = requests.get(URL)
    response.raise_for_status()
    cards = response.json()
    
    print(f"Successfully downloaded. Total cards in database: {len(cards)}")
    
    # Save the file
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(cards, f, indent=2, ensure_ascii=False)
    print(f"Saved database to {OUTPUT_FILE}")
    
    # Inspect schema of first card
    if len(cards) > 0:
        first_card = cards[0]
        print("\nFirst card sample schema:")
        print(json.dumps(first_card, indent=2, ensure_ascii=False))
        
        # Analyze unique card types
        card_types = set()
        for card in cards:
            c_type = card.get("card_type")
            if c_type:
                card_types.add(c_type)
        print("\nDistinct card_type values in database:")
        for ct in sorted(card_types):
            print(f"- {ct}")

if __name__ == "__main__":
    download_and_inspect()
