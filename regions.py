import json
import os
import cv2
import numpy as np

REGIONS_FILE = "regions.json"

DEFAULT_LAYOUT = {
    "1080x2412": {
        "player_active": [1200, 440, 300, 200],  # [y, x, h, w]
        "player_bench_0": [1550, 200, 250, 160],
        "player_bench_1": [1550, 460, 250, 160],
        "player_bench_2": [1550, 720, 250, 160],
        "opponent_active": [700, 440, 300, 200],
        "opponent_bench_0": [400, 200, 250, 160],
        "opponent_bench_1": [400, 460, 250, 160],
        "opponent_bench_2": [400, 720, 250, 160],
        "player_hand_zone": [2000, 100, 300, 880],
        "enlarged_card_view": [500, 240, 1100, 600],
        "player_points": [1100, 50, 80, 80],
        "opponent_points": [800, 50, 80, 80],
        "turn_indicator": [1150, 850, 80, 180],
        "player_energy_active": [1950, 850, 100, 100],
        "player_energy_next": [1980, 960, 60, 60],
        "player_energy_next_next": [2000, 1030, 40, 40],
        "opponent_energy_active": [350, 100, 100, 100],
        "opponent_energy_next": [320, 40, 60, 60],
        "opponent_energy_next_next": [300, 10, 40, 40]
    }
}

class RegionManager:
    def __init__(self, filepath=REGIONS_FILE):
        self.filepath = filepath
        self.regions = {}
        self.load()
        
    def load(self):
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, "r") as f:
                    self.regions = json.load(f)
                # Merge any missing default keys without overwriting calibrated ones
                defaults = DEFAULT_LAYOUT.get("1080x2412", {})
                r = self.regions.setdefault("1080x2412", {})
                added = []
                for k, v in defaults.items():
                    if k not in r:
                        r[k] = v
                        added.append(k)
                if added:
                    print(f"Merged {len(added)} new default region keys: {added}")
                    self.save()
                print(f"Loaded regions config from {self.filepath}")
            except Exception as e:
                print(f"Error loading {self.filepath}: {e}, using default layout.")
                self.regions = DEFAULT_LAYOUT.copy()
        else:
            self.regions = DEFAULT_LAYOUT.copy()
            self.save()
            
    def save(self):
        with open(self.filepath, "w") as f:
            json.dump(self.regions, f, indent=2)
        print(f"Saved regions config to {self.filepath}")
        
    def get_regions(self, resolution="1080x2412"):
        if resolution not in self.regions:
            # Fallback to default if not found
            if "1080x2412" in self.regions:
                return self.regions["1080x2412"]
            return DEFAULT_LAYOUT["1080x2412"]
        return self.regions[resolution]

    def set_region(self, resolution, key, bbox):
        if resolution not in self.regions:
            self.regions[resolution] = {}
        self.regions[resolution][key] = list(bbox)
        self.save()

# Calibration GUI using OpenCV
class Calibrator:
    def __init__(self, image_path, resolution="1080x2412"):
        self.image_path = image_path
        self.resolution = resolution
        self.manager = RegionManager()
        self.raw_img = cv2.imread(image_path)
        
        if self.raw_img is None:
            raise FileNotFoundError(f"Image {image_path} not found to calibrate on.")
            
        # Target scale to display (e.g. height 900)
        self.display_h = 900
        self.scale = self.display_h / self.raw_img.shape[0]
        self.display_w = int(self.raw_img.shape[1] * self.scale)
        
        self.calib_img = cv2.resize(self.raw_img, (self.display_w, self.display_h))
        
        # Load existing region coordinates, scaled for display
        self.original_regions = self.manager.get_regions(self.resolution)
        self.scaled_regions = {}
        for k, v in self.original_regions.items():
            y, x, h, w = v
            self.scaled_regions[k] = [
                int(y * self.scale),
                int(x * self.scale),
                int(h * self.scale),
                int(w * self.scale)
            ]
            
        self.keys = list(DEFAULT_LAYOUT["1080x2412"].keys())
            
        self.current_key_idx = 0
        self.drawing = False
        self.ix, self.iy = -1, -1
        self.cx, self.cy = -1, -1

    def run(self):
        cv2.namedWindow("PTCGP Calibration Tool")
        cv2.setMouseCallback("PTCGP Calibration Tool", self.draw_rect)
        
        print("\n=== PTCGP Region Calibration GUI ===")
        print("Click and drag to draw a bounding box for the current target zone.")
        print("Keys:")
        print("  [n] - Next region")
        print("  [p] - Previous region")
        print("  [s] - Save to file")
        print("  [q] - Quit calibration")
        
        while True:
            img_copy = self.calib_img.copy()
            cur_key = self.keys[self.current_key_idx]
            
            # Draw existing regions in green
            for k, bbox in self.scaled_regions.items():
                if k != cur_key:
                    sy, sx, sh, sw = bbox
                    cv2.rectangle(img_copy, (sx, sy), (sx+sw, sy+sh), (0, 255, 0), 1)
                    cv2.putText(img_copy, k, (sx, sy-5), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 255, 0), 1)
            
            # Highlight current region in blue/red
            if cur_key in self.scaled_regions:
                sy, sx, sh, sw = self.scaled_regions[cur_key]
                cv2.rectangle(img_copy, (sx, sy), (sx+sw, sy+sh), (255, 0, 0), 2)
                cv2.putText(img_copy, f"* ACTIVE: {cur_key} *", (sx, sy-7), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 0, 0), 1)
            
            # Draw active drawing rect
            if self.drawing:
                cv2.rectangle(img_copy, (self.ix, self.iy), (self.cx, self.cy), (0, 0, 255), 1)
                
            # Render instructions header
            cv2.rectangle(img_copy, (0, 0), (self.display_w, 40), (40, 40, 40), -1)
            cv2.putText(
                img_copy, 
                f"Target: {cur_key} ({self.current_key_idx+1}/{len(self.keys)}) - 'n':Next, 'p':Prev, 's':Save, 'q':Exit", 
                (10, 25), 
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1
            )
            
            cv2.imshow("PTCGP Calibration Tool", img_copy)
            key = cv2.waitKey(20) & 0xFF
            
            if key == ord('q'):
                break
            elif key == ord('n'):
                self.current_key_idx = (self.current_key_idx + 1) % len(self.keys)
            elif key == ord('p'):
                self.current_key_idx = (self.current_key_idx - 1) % len(self.keys)
            elif key == ord('s'):
                self.save_original_coordinates()
                
        cv2.destroyAllWindows()

    def draw_rect(self, event, x, y, flags, param):
        cur_key = self.keys[self.current_key_idx]
        
        if event == cv2.EVENT_LBUTTONDOWN:
            self.drawing = True
            self.ix, self.iy = x, y
            self.cx, self.cy = x, y
            
        elif event == cv2.EVENT_MOUSEMOVE:
            if self.drawing:
                self.cx, self.cy = x, y
                
        elif event == cv2.EVENT_LBUTTONUP:
            self.drawing = False
            self.cx, self.cy = x, y
            
            # Map top-left and width/height
            x_min = min(self.ix, self.cx)
            y_min = min(self.iy, self.cy)
            w = abs(self.ix - self.cx)
            h = abs(self.iy - self.cy)
            
            if w > 5 and h > 5:
                self.scaled_regions[cur_key] = [y_min, x_min, h, w]
                print(f"Drew region for '{cur_key}': Display rect [y={y_min}, x={x_min}, h={h}, w={w}]")

    def save_original_coordinates(self):
        print("\nSaving coordinates back to scale...")
        for k, bbox in self.scaled_regions.items():
            sy, sx, sh, sw = bbox
            # Map back to full size
            y = int(sy / self.scale)
            x = int(sx / self.scale)
            h = int(sh / self.scale)
            w = int(sw / self.scale)
            self.manager.set_region(self.resolution, k, [y, x, h, w])
        self.manager.save()

if __name__ == "__main__":
    # Test loading and default generation
    print("Testing RegionManager...")
    rm = RegionManager()
    print("Default regions loaded:")
    for k, v in rm.get_regions().items():
        print(f"  {k}: {v}")
        
    print("\nTo launch calibration, pass a screenshot path, e.g.:")
    print("python regions.py test_capture_class.png")
    
    # Run GUI if screenshot is given as arg or if test_capture_class.png exists
    import sys
    calib_target = "test_capture_class.png"
    if len(sys.argv) > 1:
        calib_target = sys.argv[1]
        
    if os.path.exists(calib_target):
        print(f"Launching calibration tool on {calib_target}...")
        calibrator = Calibrator(calib_target)
        calibrator.run()
    else:
        print(f"No calibration target found (looked for {calib_target}). Skipping GUI launch.")
