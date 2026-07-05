import cv2
import numpy as np

class LivePreview:
    def __init__(self, display_height=900):
        self.display_h = display_height
        self.window_name = "PTCGP Live Recognition Preview"
        
    def draw_overlays(self, frame, regions, results, scale=None):
        """Draws bounding boxes and labels on the frame based on recognition results."""
        annotated = frame.copy()
        h, w = frame.shape[:2]
        
        if scale is None:
            scale_factor = 1.0
        else:
            scale_factor = scale
            
        def draw_box(key, bbox, color, label=None, val_label=None, thick=2):
            y, x, bh, bw = bbox
            sy = int(y * scale_factor)
            sx = int(x * scale_factor)
            sbh = int(bh * scale_factor)
            sbw = int(bw * scale_factor)
            
            cv2.rectangle(annotated, (sx, sy), (sx + sbw, sy + sbh), color, thick)
            
            text_y = sy - 8
            if text_y < 10:
                text_y = sy + 15
                
            if label:
                cv2.putText(
                    annotated, 
                    label, 
                    (sx, text_y), 
                    cv2.FONT_HERSHEY_SIMPLEX, 
                    0.38, 
                    color, 
                    1, 
                    cv2.LINE_AA
                )
            if val_label:
                cv2.putText(
                    annotated, 
                    val_label, 
                    (sx, sy + sbh - 8), 
                    cv2.FONT_HERSHEY_SIMPLEX, 
                    0.35, 
                    (255, 255, 255), 
                    1, 
                    cv2.LINE_AA
                )

        if self.display_h:
            target_scale = self.display_h / h
            target_w = int(w * target_scale)
            annotated = cv2.resize(annotated, (target_w, self.display_h))
            scale_factor = target_scale

        # Colors (BGR)
        PLAYER_COLOR = (0, 220, 0)      # Green
        OPPONENT_COLOR = (0, 0, 220)    # Red
        STAT_COLOR = (0, 220, 255)      # Yellow/Orange
        INFO_COLOR = (255, 255, 255)    # White
        HAND_COLOR = (255, 191, 0)      # Light Blue/Cyan
        ENLARGED_COLOR = (255, 0, 255)  # Magenta

        # Draw Player Active
        if "player_active" in regions:
            card = results["player"]["active"]
            lbl = f"Player Active: {card['name']} ({card['confidence']*100:.0f}%)" if card else "Player Active: Empty"
            draw_box("player_active", regions["player_active"], PLAYER_COLOR, lbl)
            
        # Draw Player Bench
        for i in range(3):
            key = f"player_bench_{i}"
            if key in regions:
                card = results["player"]["bench"][i]
                lbl = f"Bench {i}: {card['name']} ({card['confidence']*100:.0f}%)" if card else f"Bench {i}: Empty"
                draw_box(key, regions[key], PLAYER_COLOR, lbl)

        # Draw Opponent Active
        if "opponent_active" in regions:
            card = results["opponent"]["active"]
            lbl = f"Opp Active: {card['name']} ({card['confidence']*100:.0f}%)" if card else "Opp Active: Empty"
            draw_box("opponent_active", regions["opponent_active"], OPPONENT_COLOR, lbl)

        # Draw Opponent Bench
        for i in range(3):
            key = f"opponent_bench_{i}"
            if key in regions:
                card = results["opponent"]["bench"][i]
                lbl = f"Opp Bench {i}: {card['name']} ({card['confidence']*100:.0f}%)" if card else f"Opp Bench {i}: Empty"
                draw_box(key, regions[key], OPPONENT_COLOR, lbl)

        # Draw Hand Zone
        if "player_hand_zone" in regions:
            lbl = "Player Hand Zone (Swipe Area)"
            draw_box("player_hand_zone", regions["player_hand_zone"], HAND_COLOR, lbl, thick=1)

        # Draw Enlarged View Bounding Box
        if "enlarged_card_view" in regions:
            lbl = "Enlarged Card Target View"
            draw_box("enlarged_card_view", regions["enlarged_card_view"], ENLARGED_COLOR, lbl, thick=1)

        # Draw points and turn
        if "player_points" in regions:
            pts = results.get("player", {}).get("points", 0)
            draw_box("player_points", regions["player_points"], STAT_COLOR, f"P Points: {pts}")
            
        if "opponent_points" in regions:
            pts = results.get("opponent", {}).get("points", 0)
            draw_box("opponent_points", regions["opponent_points"], STAT_COLOR, f"O Points: {pts}")
            
        if "turn_indicator" in regions:
            turn = results.get("turn", "unknown")
            draw_box("turn_indicator", regions["turn_indicator"], INFO_COLOR, f"Turn: {turn}")

        # Draw Energy Queues
        for player, color in [("player", PLAYER_COLOR), ("opponent", OPPONENT_COLOR)]:
            queue = results[player].get("energy_queue", [])
            for idx, seq in enumerate(["active", "next", "next_next"]):
                key = f"{player}_energy_{seq}"
                if key in regions:
                    val = queue[idx] if idx < len(queue) else "None"
                    draw_box(key, regions[key], color, f"{player.capitalize()} Energy {seq.capitalize()}: {val}", thick=1)

        return annotated

    def show(self, frame, regions, results):
        annotated = self.draw_overlays(frame, regions, results)
        cv2.imshow(self.window_name, annotated)
        return (cv2.waitKey(1) & 0xFF) == ord('q')

    def close(self):
        cv2.destroyWindow(self.window_name)

if __name__ == "__main__":
    print("Testing LivePreview...")
    preview = LivePreview()
    dummy_frame = np.zeros((2412, 1080, 3), dtype=np.uint8)
    from regions import RegionManager
    regions = RegionManager().get_regions()
    
    results = {
        "player": {
            "active": {"name": "Charizard ex", "confidence": 0.95},
            "bench": [None, None, None],
            "hand": [],
            "energy_queue": ["fire", "water"]
        },
        "opponent": {
            "active": None,
            "bench": [None, None, None],
            "hand_count": 5,
            "energy_queue": ["psychic"]
        },
        "turn": "player"
    }
    
    annotated = preview.draw_overlays(dummy_frame, regions, results)
    print(f"Generated annotated frame of shape {annotated.shape}")
    cv2.imwrite("test_preview_output.png", annotated)
    print("Saved preview to test_preview_output.png")
