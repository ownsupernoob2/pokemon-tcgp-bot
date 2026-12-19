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

    def recognize_card_in_crop(self, crop, threshold=14, allowed_types=None):
        """Recognizes the card in the cropped image using pHash.
        Returns a dict describing the result or None if empty."""
        if self.is_slot_empty(crop):
            return None
            
        card_id, card_data, dist = self.index.find_best_match(crop, threshold=threshold, allowed_types=allowed_types)
        
        if card_id is not None:
            return {
                "card_id": card_data.get("id"),
                "name": card_data.get("name"),
                "card_type": card_data.get("card_type"),
                "confidence": max(0.0, 1.0 - (dist / threshold)),
                "distance": dist,
                "_card_data": card_data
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
            
        # Convert to gray and HSV
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        
        mean_h = np.mean(hsv[:, :, 0])
        mean_s = np.mean(hsv[:, :, 1])
        mean_v = np.mean(hsv[:, :, 2])
        var_g = gray.var()
        mean_g = gray.mean()

        # If it is solid white/gray or very dark or low variance:
        if var_g < 10 or mean_g < 30 or mean_g > 248:
            return "empty"
            
        # Low saturation check
        if mean_s < 55:
            # Colorless energy has higher variance due to the black star icon
            if mean_v > 180 and var_g > 150:
                return "colorless"
            elif mean_v > 80:
                return "metal"
            else:
                return "darkness"
                
        # Classify by Hue (only if saturation is high enough)
        if mean_h < 10 or mean_h > 165:
            return "fire"
        elif 10 <= mean_h < 22:
            return "fighting"
        elif 22 <= mean_h < 38:
            return "lightning"
        elif 38 <= mean_h < 85:
            return "grass"
        elif 85 <= mean_h < 135:
            # Water must be saturated
            if mean_s > 90:
                return "water"
            else:
                return "empty"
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
        return None

    def read_hp_ocr(self, crop, hp_max):
        """Runs EasyOCR on the right half of the card slot crop to find remaining HP.
        If no number is found or OCR fails, returns hp_max.
        """
        if crop is None or crop.size == 0:
            return hp_max
        if not hasattr(self, 'ocr_reader'):
            import easyocr
            self.ocr_reader = easyocr.Reader(['en'], gpu=False, verbose=False)
            
        h, w, _ = crop.shape
        right_half = crop[0:h, int(w*0.5):w]
        
        try:
            results = self.ocr_reader.readtext(right_half)
        except Exception as e:
            print(f"OCR Error reading HP: {e}")
            return hp_max
            
        candidates = []
        for bbox, text, prob in results:
            if prob < 0.2:
                continue
            digits = "".join(c for c in text if c.isdigit())
            if digits:
                val = int(digits)
                if 10 <= val <= (hp_max + 100):
                    candidates.append((val, prob))
                    
        if candidates:
            div_10 = [c for c in candidates if c[0] % 10 == 0]
            if div_10:
                div_10.sort(key=lambda x: x[1], reverse=True)
                return div_10[0][0]
            candidates.sort(key=lambda x: x[1], reverse=True)
            return candidates[0][0]
            
        return hp_max

    def detect_attached_energies(self, slot_crop):
        """Finds attached energy circles in the slot crop and returns a list of energy types.
        Scans using color ranges for each energy type.
        """
        if slot_crop is None or slot_crop.size == 0:
            return []
            
        hsv = cv2.cvtColor(slot_crop, cv2.COLOR_BGR2HSV)
        h, w = slot_crop.shape[:2]
        
        search_region = hsv[int(h*0.3):h, :]
        
        color_ranges = {
            "fire": [((0, 100, 100), (10, 255, 255)), ((165, 100, 100), (180, 255, 255))],
            "fighting": [((10, 80, 80), (22, 255, 255))],
            "lightning": [((22, 100, 100), (38, 255, 255))],
            "grass": [((38, 80, 80), (85, 255, 255))],
            "water": [((85, 100, 100), (135, 255, 255))],
            "psychic": [((135, 100, 100), (165, 255, 255))],
        }
        
        detected = []
        
        for etype, ranges in color_ranges.items():
            mask = np.zeros(search_region.shape[:2], dtype=np.uint8)
            for r_min, r_max in ranges:
                m = cv2.inRange(search_region, r_min, r_max)
                mask = cv2.bitwise_or(mask, m)
                
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if 50 <= area <= 1000:
                    perimeter = cv2.arcLength(cnt, True)
                    if perimeter == 0:
                        continue
                    circularity = 4 * np.pi * area / (perimeter * perimeter)
                    if circularity > 0.5:
                        detected.append(etype)
                        
        neutral_mask = cv2.inRange(search_region, (0, 0, 150), (180, 50, 255))
        contours, _ = cv2.findContours(neutral_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if 60 <= area <= 1000:
                perimeter = cv2.arcLength(cnt, True)
                if perimeter == 0:
                    continue
                circularity = 4 * np.pi * area / (perimeter * perimeter)
                if circularity > 0.5:
                    detected.append("colorless")
                    
        return detected

    def detect_points(self, crop):
        """Detects the number of yellow point circles (0 to 3) in the crop."""
        if crop is None or crop.size == 0:
            return 0
            
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        yellow_mask = cv2.inRange(hsv, (15, 80, 100), (35, 255, 255))
        
        h, w = crop.shape[:2]
        col_w = w // 3
        points = 0
        
        for i in range(3):
            col_crop = yellow_mask[0:h, i*col_w : (i+1)*col_w]
            yellow_pixels = cv2.countNonZero(col_crop)
            col_area = h * col_w
            if yellow_pixels > (col_area * 0.02):
                points += 1
                
        return points

    def _enrich_card_result(self, card_dict, crop):
        if card_dict is None:
            return None
            
        card_data = card_dict.get("_card_data")
        hp_max = 0
        if card_data and isinstance(card_data, dict):
            hp_max = card_data.get("hp") or 0
            
        if hp_max > 0:
            hp_current = self.read_hp_ocr(crop, hp_max)
            energy = self.detect_attached_energies(crop)
        else:
            hp_current = 0
            energy = []
            
        card_dict["hp_max"] = hp_max
        card_dict["hp_current"] = hp_current
        card_dict["energy"] = energy
        return card_dict

    def recognize_screen(self, frame, resolution="1080x2412"):
        """Performs full screen recognition on a captured frame."""
        regions = self.regions_manager.get_regions(resolution)
        results = {
            "player": {
                "active": None,
                "bench": [None, None, None],
                "hand": [],
                "energy_queue": [],
                "points": 0
            },
            "opponent": {
                "active": None,
                "bench": [None, None, None],
                "hand_count": 0,
                "energy_queue": [],
                "points": 0
            },
            "turn": "unknown"
        }
        
        # 1. Turn Detection
        results["turn"] = self.detect_turn(frame, resolution)
        
        # 2. Points Detection
        for side in ["player", "opponent"]:
            key = f"{side}_points"
            if key in regions:
                y, x, h, w = regions[key]
                crop = frame[y:y+h, x:x+w]
                results[side]["points"] = self.detect_points(crop)
        
        # 3. Recognize Player Active
        if "player_active" in regions:
            y, x, h, w = regions["player_active"]
            crop = frame[y:y+h, x:x+w]
            raw_card = self.recognize_card_in_crop(crop, allowed_types="Pokémon")
            results["player"]["active"] = self._enrich_card_result(raw_card, crop)
            
        # 4. Recognize Player Bench
        for i in range(3):
            key = f"player_bench_{i}"
            if key in regions:
                y, x, h, w = regions[key]
                crop = frame[y:y+h, x:x+w]
                raw_card = self.recognize_card_in_crop(crop, allowed_types="Pokémon")
                results["player"]["bench"][i] = self._enrich_card_result(raw_card, crop)

        # 5. Recognize Opponent Active
        if "opponent_active" in regions:
            y, x, h, w = regions["opponent_active"]
            crop = frame[y:y+h, x:x+w]
            raw_card = self.recognize_card_in_crop(crop, allowed_types="Pokémon")
            results["opponent"]["active"] = self._enrich_card_result(raw_card, crop)

        # 6. Recognize Opponent Bench
        for i in range(3):
            key = f"opponent_bench_{i}"
            if key in regions:
                y, x, h, w = regions[key]
                crop = frame[y:y+h, x:x+w]
                raw_card = self.recognize_card_in_crop(crop, allowed_types="Pokémon")
                results["opponent"]["bench"][i] = self._enrich_card_result(raw_card, crop)

        # 7. Read Energy Queues
        for player in ["player", "opponent"]:
            for seq in ["active", "next"]:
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
