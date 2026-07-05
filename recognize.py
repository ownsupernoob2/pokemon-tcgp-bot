import cv2
import numpy as np
import os
import sys
import json
from PIL import Image
from card_index import CardIndexBuilder
from regions import RegionManager

class CardRecognizer:
    def __init__(self, index_builder=None, regions_manager=None):
        self.index = index_builder if index_builder else CardIndexBuilder()
        self.regions_manager = regions_manager if regions_manager else RegionManager()
        
        # Load index cache if available
        if not self.index.index:
            self.index.load_cache()
            
    def is_slot_empty(self, crop, variance_threshold=150.0, black_threshold=15):
        """Checks if a cropped card slot is empty by analyzing variance and mean color."""
        if crop is None or crop.size == 0:
            return True
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        var = gray.var()
        mean = gray.mean()
        
        # Empty slots in PTCGP are typically dark with very low variance (solid gray)
        if var < variance_threshold and mean < black_threshold:
            return True
        if var < 50.0: # Very flat color
            return True
        return False

    def recognize_card_in_crop(self, crop, threshold=14):
        """Recognizes the card in the cropped image using pHash.
        Returns a dict describing the result or None if empty."""
        if self.is_slot_empty(crop):
            return None
            
        card_id, card_data, dist = self.index.find_best_match(crop, threshold=threshold)
        
        if card_id is not None:
            return {
                "card_id": card_data.get("id"),
                "name": card_data.get("name"),
                "card_type": card_data.get("card_type"),
                "confidence": max(0.0, 1.0 - (dist / threshold)),
                "distance": dist
            }
        else:
            # Check if it looks like a card back
            # In a real game, we could match against a pre-hashed card back.
            # Here we just mark it as unknown but occupied.
            return {
                "card_id": "unknown",
                "name": "Unknown Card",
                "confidence": 0.0,
                "distance": dist
            }

    def classify_energy_color(self, crop):
        """Analyzes a cropped energy slot and classifies the energy type based on color range."""
        if crop is None or crop.size == 0:
            return None
            
        # If it's too dark or near-solid gray, it's empty
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if gray.var() < 100 or gray.mean() < 30:
            return "empty"
            
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        
        # Calculate mean HSV values
        mean_h = np.mean(hsv[:, :, 0])
        mean_s = np.mean(hsv[:, :, 1])
        mean_v = np.mean(hsv[:, :, 2])
        
        # Heuristics based on typical Pokemon Pocket energy colors
        if mean_s < 40: # Low saturation
            if mean_v > 180:
                return "colorless"
            elif mean_v > 80:
                return "metal"
            else:
                return "darkness"
                
        # Classify by Hue
        if mean_h < 10 or mean_h > 165:
            return "fire"
        elif 10 <= mean_h < 22:
            return "fighting"
        elif 22 <= mean_h < 38:
            return "lightning"
        elif 38 <= mean_h < 85:
            return "grass"
        elif 85 <= mean_h < 135:
            return "water"
        elif 135 <= mean_h <= 165:
            return "psychic"
            
        return "unknown"

    def detect_turn(self, frame, resolution="1080x2412"):
        """Detects active turn (player vs opponent) using background color of turn indicator region."""
        regions = self.regions_manager.get_regions(resolution)
        if "turn_indicator" not in regions:
            return "unknown"
            
        y, x, h, w = regions["turn_indicator"]
        crop = frame[y:y+h, x:x+w]
        
        if crop is None or crop.size == 0:
            return "unknown"
            
        # Convert to HSV to analyze background color
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mean_h = np.mean(hsv[:, :, 0])
        mean_s = np.mean(hsv[:, :, 1])
        mean_v = np.mean(hsv[:, :, 2])
        
        # Red hue (opponent) vs Blue/Gray hue (player)
        if (mean_h < 15 or mean_h > 160) and mean_s > 50:
            return "opponent"
        elif 80 <= mean_h <= 140 and mean_s > 30:
            return "player"
        else:
            if mean_s < 50 and mean_v > 120:
                return "player"
            return "opponent"

    def scan_hand_cards(self, capturer, resolution="1080x2412"):
        """Performs a slow swipe across the fanned hand region while capturing frames 
        to identify all cards appearing in the enlarged card view."""
        import time
        regions = self.regions_manager.get_regions(resolution)
        if "player_hand_zone" not in regions or "enlarged_card_view" not in regions:
            print("Error: player_hand_zone or enlarged_card_view not calibrated.")
            return []
            
        y, x, h, w = regions["player_hand_zone"]
        
        # Calculate swipe points (swipe slowly from right to left across hand area)
        y_swipe = y + h // 2
        x_start = x + w - 100
        x_end = x + 100
        
        duration_ms = 2500
        print(f"Triggering hand swipe from ({x_start}, {y_swipe}) to ({x_end}, {y_swipe})...")
        
        # Start async swipe
        capturer.swipe_async(x_start, y_swipe, x_end, y_swipe, duration_ms=duration_ms)
        
        detected_cards = {}
        start_time = time.time()
        
        # Poll frames during the swipe to capture enlarged card views
        while time.time() - start_time < (duration_ms / 1000.0) + 0.5:
            frame = capturer.capture()
            if frame is None:
                continue
                
            ey, ex, eh, ew = regions["enlarged_card_view"]
            crop = frame[ey:ey+eh, ex:ex+ew]
            
            # Match enlarged card view
            card = self.recognize_card_in_crop(crop, threshold=15)
            if card and card.get("card_id") != "unknown":
                card_id = card["card_id"]
                detected_cards[card_id] = card
                print(f"Detected card in hand: {card['name']} (ID: {card_id})")
                
            time.sleep(0.1) # capture every ~100ms
            
        # Tap neutral area (top middle) to dismiss detail popups
        print("Tapping neutral area to dismiss detail popups...")
        capturer.tap(540, 200)
        
        return list(detected_cards.values())

    def read_number(self, crop):
        """Reads a number (HP, Points) from a crop."""
        if crop is None or crop.size == 0:
            return None
        # Simple placeholder for OCR/template matching
        return None

    def recognize_screen(self, frame, resolution="1080x2412"):
        """Performs full screen recognition on a captured frame."""
        regions = self.regions_manager.get_regions(resolution)
        results = {
            "player": {
                "active": None,
                "bench": [None, None, None],
                "hand": [],
                "energy_queue": []
            },
            "opponent": {
                "active": None,
                "bench": [None, None, None],
                "hand_count": 0,
                "energy_queue": []
            },
            "turn": "unknown"
        }
        
        # 1. Turn Detection
        results["turn"] = self.detect_turn(frame, resolution)
        
        # 2. Recognize Player Active
        if "player_active" in regions:
            y, x, h, w = regions["player_active"]
            crop = frame[y:y+h, x:x+w]
            results["player"]["active"] = self.recognize_card_in_crop(crop)
            
        # 3. Recognize Player Bench
        for i in range(3):
            key = f"player_bench_{i}"
            if key in regions:
                y, x, h, w = regions[key]
                crop = frame[y:y+h, x:x+w]
                results["player"]["bench"][i] = self.recognize_card_in_crop(crop)

        # 4. Recognize Opponent Active
        if "opponent_active" in regions:
            y, x, h, w = regions["opponent_active"]
            crop = frame[y:y+h, x:x+w]
            results["opponent"]["active"] = self.recognize_card_in_crop(crop)

        # 5. Recognize Opponent Bench
        for i in range(3):
            key = f"opponent_bench_{i}"
            if key in regions:
                y, x, h, w = regions[key]
                crop = frame[y:y+h, x:x+w]
                results["opponent"]["bench"][i] = self.recognize_card_in_crop(crop)

        # 6. Read Energy Queues
        for player in ["player", "opponent"]:
            for seq in ["active", "next", "next_next"]:
                key = f"{player}_energy_{seq}"
                if key in regions:
                    y, x, h, w = regions[key]
                    crop = frame[y:y+h, x:x+w]
                    en_color = self.classify_energy_color(crop)
                    if en_color and en_color != "empty":
                        results[player]["energy_queue"].append(en_color)

        return results

if __name__ == "__main__":
    print("Testing CardRecognizer...")
    builder = CardIndexBuilder()
    builder.build(limit=10)
    
    recognizer = CardRecognizer(builder)
    dummy_frame = np.zeros((2412, 1080, 3), dtype=np.uint8)
    res = recognizer.recognize_screen(dummy_frame)
    print("Dummy frame recognition result:")
    print(json.dumps(res, indent=2))
