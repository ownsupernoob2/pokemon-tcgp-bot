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
        self.events = []
        self.history = {} # slot_key -> list of recent raw dicts

    def _get_current_slot_state(self, slot_key):
        if slot_key == "player_active":
            return self.state["player"]["active"]
        elif slot_key.startswith("player_bench_"):
            idx = int(slot_key.split("_")[-1])
            return self.state["player"]["bench"][idx]
        elif slot_key == "opponent_active":
            return self.state["opponent"]["active"]
        elif slot_key.startswith("opponent_bench_"):
            idx = int(slot_key.split("_")[-1])
            return self.state["opponent"]["bench"][idx]
        return None

    def _get_stable_state(self, slot_key, current_rec):
        history = self.history.setdefault(slot_key, [])
        history.append(current_rec)
        if len(history) > 3:
            history.pop(0)
            
        # Majority vote on card_id
        ids = [c.get("card_id") if c else None for c in history]
        from collections import Counter
        count = Counter(ids)
        most_common_id, freq = count.most_common(1)[0]
        
        if freq >= 2:
            # Find the actual record corresponding to most_common_id in history
            for c in history:
                if (c.get("card_id") if c else None) == most_common_id:
                    return c
        return self._get_current_slot_state(slot_key)

    def update_from_recognition(self, rec_results):
        """Merges frame recognition results into the structured game state
        and generates chronological events based on state changes.
        """
        # Helper to map card recognition result to target schema
        def map_card(rec_card):
            if not rec_card or rec_card.get("card_id") == "unknown":
                return None
            return {
                "card_id": str(rec_card.get("card_id")),
                "name": rec_card.get("name"),
                "hp_current": rec_card.get("hp_current", 0),
                "hp_max": rec_card.get("hp_max", 0),
                "energy": rec_card.get("energy", []),
                "card_type": rec_card.get("card_type", ""),
                "_card_data": rec_card.get("_card_data")
            }

        # 1. Update Turn and Turn Number
        old_turn = self.state["turn"]
        new_turn = rec_results.get("turn", "unknown")
        if new_turn != "unknown" and old_turn != new_turn:
            self.state["turn"] = new_turn
            self.state["turn_number"] += 1
            self.events.append({
                "type": "turn_changed",
                "turn_number": self.state["turn_number"],
                "from": old_turn,
                "to": new_turn
            })

        # 2. Update Points
        for side in ["player", "opponent"]:
            old_pts = self.state[side]["points"]
            new_pts = rec_results[side].get("points", 0)
            if new_pts > old_pts:
                self.state[side]["points"] = new_pts
                self.events.append({
                    "type": "point_scored",
                    "side": side,
                    "points_added": new_pts - old_pts,
                    "total": new_pts
                })
                if new_pts >= 3:
                    self.events.append({
                        "type": "game_over",
                        "winner": side
                    })

        # 3. Debounce and Update Slots (Active/Bench)
        slots = [
            "player_active", "player_bench_0", "player_bench_1", "player_bench_2",
            "opponent_active", "opponent_bench_0", "opponent_bench_1", "opponent_bench_2"
        ]
        
        raw_mapped = {}
        # Pre-map all incoming raw cards
        raw_mapped["player_active"] = map_card(rec_results["player"]["active"])
        for i in range(3):
            raw_mapped[f"player_bench_{i}"] = map_card(rec_results["player"]["bench"][i])
        raw_mapped["opponent_active"] = map_card(rec_results["opponent"]["active"])
        for i in range(3):
            raw_mapped[f"opponent_bench_{i}"] = map_card(rec_results["opponent"]["bench"][i])

        new_stable = {}
        for s in slots:
            new_stable[s] = self._get_stable_state(s, raw_mapped[s])

        # Generate board change events
        for s in slots:
            old_card = self._get_current_slot_state(s)
            new_card = new_stable[s]
            
            if old_card is not None and new_card is not None:
                if old_card["card_id"] != new_card["card_id"]:
                    # Check for Evolution
                    new_type = new_card.get("card_type", "")
                    if f"Evolves from {old_card['name']}" in new_type:
                        self.events.append({
                            "type": "evolution",
                            "slot": s,
                            "from": old_card["name"],
                            "to": new_card["name"]
                        })
                    else:
                        # Check for retreat / swap (look for old card on the same side's slots)
                        side = s.split("_")[0]
                        found_elsewhere = False
                        for os_key in slots:
                            if os_key.startswith(side) and os_key != s:
                                if new_stable[os_key] and new_stable[os_key]["card_id"] == old_card["card_id"]:
                                    found_elsewhere = True
                                    break
                        if found_elsewhere:
                            self.events.append({
                                "type": "retreat",
                                "side": side,
                                "from": old_card["name"],
                                "to": new_card["name"]
                            })
                        else:
                            self.events.append({
                                "type": "knockout",
                                "slot": s,
                                "card_name": old_card["name"]
                            })
            elif old_card is not None and new_card is None:
                # Card disappeared from slot. Check if it swapped/retreated elsewhere
                side = s.split("_")[0]
                found_elsewhere = False
                for os_key in slots:
                    if os_key.startswith(side) and os_key != s:
                        if new_stable[os_key] and new_stable[os_key]["card_id"] == old_card["card_id"]:
                            found_elsewhere = True
                            break
                if not found_elsewhere:
                    self.events.append({
                        "type": "knockout",
                        "slot": s,
                        "card_name": old_card["name"]
                    })
            elif old_card is None and new_card is not None:
                self.events.append({
                    "type": "card_played",
                    "slot": s,
                    "card_name": new_card["name"]
                })

        # Write stable slots back into main state dictionary
        self.state["player"]["active"] = new_stable["player_active"]
        for i in range(3):
            self.state["player"]["bench"][i] = new_stable[f"player_bench_{i}"]
        self.state["opponent"]["active"] = new_stable["opponent_active"]
        for i in range(3):
            self.state["opponent"]["bench"][i] = new_stable[f"opponent_bench_{i}"]

        # 4. Update opponent hand count
        self.state["opponent"]["hand_count"] = rec_results["opponent"].get("hand_count", 0)

        # 5. Update energy queues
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
        """Prints the structured JSON state and chronological event log when it changes."""
        # Create a display copy of state excluding private fields
        clean_state = copy.deepcopy(self.state)
        
        def clean_card(card):
            if card and "_card_data" in card:
                card.pop("_card_data")
                
        clean_card(clean_state["player"]["active"])
        for i in range(3):
            clean_card(clean_state["player"]["bench"][i])
        clean_card(clean_state["opponent"]["active"])
        for i in range(3):
            clean_card(clean_state["opponent"]["bench"][i])

        state_dict = {
            "state": clean_state,
            "events": self.events
        }
        
        cur_json = json.dumps(state_dict, sort_keys=True)
        if cur_json != self.last_json:
            print("\n--- Game State Updated ---")
            print(json.dumps(state_dict, indent=2))
            try:
                import os
                out_path = os.path.join(os.path.dirname(__file__), "live_state.json")
                with open(out_path, "w") as f:
                    json.dump(state_dict, f, indent=2)
            except Exception as e:
                pass
            self.last_json = cur_json
            return True
        return False
