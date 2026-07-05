import json
import copy

class GameStateManager:
    def __init__(self):
        self.reset()
        
    def reset(self):
        self.state = {
            "turn": "unknown",
            "turn_number": 0,
            "player": {
                "active": None,
                "bench": [None, None, None],
                "hand": [],
                "hand_count": 0,
                "points": 0,
                "energy_queue": []
            },
            "opponent": {
                "active": None,
                "bench": [None, None, None],
                "hand_count": 0,
                "points": 0,
                "energy_queue": []
            }
        }
        self.last_json = None

    def update_from_recognition(self, rec_results):
        """Merges frame recognition results into the structured game state."""
        # 1. Update Turn
        self.state["turn"] = rec_results.get("turn", "unknown")
        
        # Helper to map card recognition result to target schema
        def map_card(rec_card):
            if not rec_card or rec_card.get("card_id") == "unknown":
                return None
            return {
                "card_id": str(rec_card.get("card_id")),
                "name": rec_card.get("name"),
                "hp_current": 0, # placeholder, populated by OCR/HP read if available
                "hp_max": 0,     # placeholder
                "energy": []     # placeholder
            }

        # 2. Update player active
        player_active_rec = rec_results["player"]["active"]
        self.state["player"]["active"] = map_card(player_active_rec)

        # 3. Update player bench
        for i in range(3):
            bench_rec = rec_results["player"]["bench"][i]
            self.state["player"]["bench"][i] = map_card(bench_rec)

        # 4. Update opponent active
        opp_active_rec = rec_results["opponent"]["active"]
        self.state["opponent"]["active"] = map_card(opp_active_rec)

        # 5. Update opponent bench
        for i in range(3):
            bench_rec = rec_results["opponent"]["bench"][i]
            self.state["opponent"]["bench"][i] = map_card(bench_rec)

        # 6. Update opponent hand count
        self.state["opponent"]["hand_count"] = rec_results["opponent"].get("hand_count", 0)

        # 7. Update points
        self.state["player"]["points"] = rec_results.get("player_points", 0)
        self.state["opponent"]["points"] = rec_results.get("opponent_points", 0)

        # 8. Update energy queues
        self.state["player"]["energy_queue"] = rec_results["player"].get("energy_queue", [])
        self.state["opponent"]["energy_queue"] = rec_results["opponent"].get("energy_queue", [])

    def update_hand(self, hand_cards):
        """Sets the player hand list and updates the hand count."""
        self.state["player"]["hand"] = [
            {
                "card_id": str(c.get("card_id")),
                "name": c.get("name")
            }
            for c in hand_cards
        ]
        self.state["player"]["hand_count"] = len(hand_cards)

    def print_if_changed(self):
        """Prints the structured JSON state only when it changes."""
        cur_json = json.dumps(self.state, sort_keys=True)
        if cur_json != self.last_json:
            print("\n--- Game State Updated ---")
            print(json.dumps(self.state, indent=2))
            self.last_json = cur_json
            return True
        return False
