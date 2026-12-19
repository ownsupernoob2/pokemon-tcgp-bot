import json
import os
import sys
import pickle
import requests
import cv2
import numpy as np
from PIL import Image
import imagehash
from concurrent.futures import ThreadPoolExecutor, as_completed
import time

# Reconfigure stdout to use UTF-8 on Windows
if sys.platform.startswith("win"):
    sys.stdout.reconfigure(encoding="utf-8")

DB_FILE = "pokemon_cards.json"
IMAGE_DIR = "card_images"
CACHE_FILE = "card_index_cache.pkl"

def url_to_key(image_url):
    """Derives a unique string key from the image URL's filename stem.
    e.g. '.../pocket/A1/A1_001_EN_SM.webp' -> 'A1_001_EN_SM'
    """
    basename = image_url.rstrip("/").split("/")[-1]
    return os.path.splitext(basename)[0]

class CardIndexBuilder:
    def __init__(self, db_path=DB_FILE, image_dir=IMAGE_DIR, cache_path=CACHE_FILE):
        self.db_path = db_path
        self.image_dir = image_dir
        self.cache_path = cache_path
        self.cards = []
        # index: url_key -> { 'card': card_data, 'hash': imagehash.ImageHash }
        self.index = {}

        if not os.path.exists(self.image_dir):
            os.makedirs(self.image_dir)

        self.load_database()

    def load_database(self):
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(
                f"Database file {self.db_path} not found. Run download_cards.py first."
            )
        with open(self.db_path, "r", encoding="utf-8") as f:
            self.cards = json.load(f)
        print(f"Loaded {len(self.cards)} card records from database.")

    def download_image(self, card, retries=3):
        img_url = card.get("image")
        if not img_url:
            return None, None, "No URL"

        key = url_to_key(img_url)
        local_path = os.path.join(self.image_dir, f"{key}.webp")

        if os.path.exists(local_path):
            # Quick validation with load(), NOT verify() — verify() exhausts the PIL stream
            try:
                with Image.open(local_path) as img:
                    img.load()
                return key, local_path, "Cached"
            except Exception:
                os.remove(local_path)  # corrupted, will re-download

        # Download
        for attempt in range(retries):
            try:
                res = requests.get(img_url, timeout=10)
                res.raise_for_status()
                with open(local_path, "wb") as f:
                    f.write(res.content)
                with Image.open(local_path) as img:
                    img.load()
                return key, local_path, "Downloaded"
            except Exception as e:
                if attempt == retries - 1:
                    return key, None, f"Failed after {retries} attempts: {e}"
                time.sleep(0.5)

    def download_all_images(self, max_workers=10, limit=None):
        cards_to_process = self.cards[:limit] if limit else self.cards
        if limit:
            print(f"Limiting download to first {limit} cards.")

        print(f"Downloading/verifying {len(cards_to_process)} card images using {max_workers} threads...")
        download_results = {}

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(self.download_image, card): card for card in cards_to_process}
            for i, future in enumerate(as_completed(futures)):
                key, local_path, status = future.result()
                if key:
                    download_results[key] = local_path
                if i > 0 and i % 200 == 0:
                    print(f"  Processed {i}/{len(cards_to_process)} images...")

        success_count = sum(1 for p in download_results.values() if p is not None)
        print(f"Image sync finished: {success_count}/{len(cards_to_process)} OK.")
        return download_results

    def compute_hashes_from_disk(self):
        """Scans card_images/ for all .webp files and hashes every card found.
        Uses URL-derived filename keys, so every card across all sets is unique.
        """
        print("Computing perceptual hashes from disk...")
        self.index = {}

        # Build lookup: url_key -> card record
        key_map = {}
        for card in self.cards:
            img_url = card.get("image")
            if img_url:
                key_map[url_to_key(img_url)] = card

        local_files = [f for f in os.listdir(self.image_dir) if f.endswith(".webp")]
        print(f"Found {len(local_files)} local image files to hash.")

        for i, fname in enumerate(local_files):
            key = os.path.splitext(fname)[0]
            if key not in key_map:
                continue
            img_path = os.path.join(self.image_dir, fname)
            try:
                with Image.open(img_path) as pil_img:
                    pil_img.load()
                    phash = imagehash.phash(pil_img)
                self.index[key] = {
                    "card": key_map[key],
                    "hash": phash
                }
            except Exception as e:
                print(f"Error hashing {fname}: {e}")
            if (i + 1) % 500 == 0:
                print(f"  Hashed {i+1}/{len(local_files)}...")

        print(f"Generated hashes for {len(self.index)} cards.")

    def save_cache(self):
        with open(self.cache_path, "wb") as f:
            pickle.dump(self.index, f)
        print(f"Saved index cache to {self.cache_path} ({len(self.index)} entries).")

    def load_cache(self):
        if os.path.exists(self.cache_path):
            with open(self.cache_path, "rb") as f:
                self.index = pickle.load(f)
            print(f"Loaded index cache from {self.cache_path} ({len(self.index)} entries).")
            return True
        return False

    def build(self, limit=None):
        expected_len = limit if limit is not None else len(self.cards)
        if self.load_cache() and len(self.index) >= expected_len:
            print("Cache is valid. Skipping rebuild.")
            return

        # Download all images (skip if already on disk)
        self.download_all_images(limit=limit)
        # Hash everything on disk (including previously cached files)
        self.compute_hashes_from_disk()
        self.save_cache()

    def find_best_match(self, crop_img, threshold=12, allowed_types=None):
        """Matches a cropped card image against the index using pHash Hamming distance.
        Supports filtering by allowed_types (e.g. 'Pokémon' or 'Trainer').
        Returns (url_key, card_data, distance) or (None, None, distance).
        """
        if not self.index:
            print("Index is empty. Run build() first.")
            return None, None, 999

        try:
            if crop_img is None or crop_img.shape[0] == 0 or crop_img.shape[1] == 0:
                return None, None, 999
            crop_rgb = cv2.cvtColor(crop_img, cv2.COLOR_BGR2RGB)
            crop_hash = imagehash.phash(Image.fromarray(crop_rgb))
        except Exception:
            return None, None, 999

        best_key = None
        best_card = None
        min_dist = 999

        for key, data in self.index.items():
            card = data["card"]
            card_type = card.get("card_type", "")
            if allowed_types:
                if allowed_types == "Pokémon" and "Pokémon" not in card_type:
                    continue
                elif allowed_types == "Trainer" and "Pokémon" in card_type:
                    continue
            dist = crop_hash - data["hash"]
            if dist < min_dist:
                min_dist = dist
                best_key = key
                best_card = card

        if min_dist <= threshold:
            return best_key, best_card, min_dist

        return None, None, min_dist


if __name__ == "__main__":
    print("=== CardIndexBuilder self-test ===")
    builder = CardIndexBuilder()

    # Test with first 10 unique cards (by URL key)
    builder.build(limit=10)

    if builder.index:
        first_key = list(builder.index.keys())[0]
        first_card = builder.index[first_key]["card"]
        img_path = os.path.join(IMAGE_DIR, f"{first_key}.webp")
        print(f"\nSelf-match test for '{first_card['name']}' ({first_key}):")
        test_img = cv2.imread(img_path)
        best_key, best_card, dist = builder.find_best_match(test_img)
        print(f"  Matched: key={best_key}, name={best_card['name'] if best_card else None}, dist={dist}")
