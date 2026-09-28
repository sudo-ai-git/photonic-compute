"""photonic_player_mapping.py - Cross-Period Player Mapping Bridge (fixed).

Fix: Evidence hand_ids use a different encoding than eval pair hand_ids.
Evidence pair_ids match development_labels pair_ids (not eval pair_ids).
Mapping chain: evidence pair_id → dev_labels → players → eval_pairs (by player).
"""
import sys, os, json, time, pickle, warnings
warnings.filterwarnings('ignore')

import pandas as pd

class PlayerMappingBridge:
    def __init__(self):
        self.player_to_pairs = {}
        self.player_to_hands = {}
        self.evidence_pair_map = {}
        self.proxy_targets = []

    def build_eval_player_pairs(self, eval_pairs_path):
        """Build player → eval_pair_id mapping from eval_pairs_shared.csv."""
        ev = pd.read_csv(eval_pairs_path)
        print(f"=== BUILDING EVAL PLAYER-PAIR MAPPING ===")
        print(f"  Loaded {len(ev)} eval pairs")
        for _, row in ev.iterrows():
            for p in [row.player_1, row.player_2]:
                self.player_to_pairs.setdefault(p, set()).add(row.pair_id)
        print(f"  Unique players: {len(self.player_to_pairs)}")
        return len(self.player_to_pairs)

    def build_hand_to_pair(self, shared_idx_path):
        """Load shared_index_eval.pkl (pair_id → list of hand_ids)."""
        import pickle
        print("\n=== LOADING SHARED INDEX ===")
        shared_index = pickle.load(open(shared_idx_path, 'rb'))
        print(f"  Loaded {len(shared_index)} pair_id → hand_ids entries")
        self.shared_index = shared_index
        return len(shared_index)

    def build_player_mapping(self, dev_labels_path):
        """Build evidence pair_id → player → eval pair_id bridge."""
        print("\n=== BUILDING PLAYER BRIDGE ===")
        dl = pd.read_csv(dev_labels_path)
        print(f"  Loaded {len(dl)} dev label pairs")
        
        # Build: pair_id → (player_1, player_2, label, behavior_family)
        self.dev_labels = {}
        for _, row in dl.iterrows():
            self.dev_labels[row.pair_id] = {
                'player_1': row.player_1,
                'player_2': row.player_2,
                'label': row.label,
                'label_status': row.label_status,
                'behavior_family': row.behavior_family
            }
        
        # Build: (player_1, player_2) → eval pair_ids (for cross-period matching)
        self.player_to_eval_pairs = {}
        ev_pairs = pd.read_csv('/home/sudoshellz/poker/data/eval_pairs_shared.csv')
        for _, row in ev_pairs.iterrows():
            key = (row.player_1, row.player_2)
            self.player_to_eval_pairs.setdefault(key, set()).add(row.pair_id)
        
        print(f"  Player-to-eval-pair entries: {len(self.player_to_eval_pairs)}")
        return len(self.player_to_eval_pairs)

    def map_evidence_to_eval(self, evidence_path, hand_to_pair=None):
        """Map evidence to eval pairs using player bridging.
        
        Chain: evidence pair_id → dev_labels → players → eval pair_ids
        """
        print("\n=== MAPPING EVIDENCE TO EVAL PAIRS ===")
        de = pd.read_csv(evidence_path)
        print(f"  Loaded {len(de)} evidence rows ({de['pair_id'].nunique()} unique pair_ids)")
        
        mapped = 0
        unmapped = 0
        self.evidence_pair_map = {}
        self.evidence_player_map = {}  # pair_id → player info from dev_labels
        
        for _, row in de.iterrows():
            evidence_pair_id = row['pair_id']
            hand_id = row['hand_id']
            behavior = row['behavior_family']
            evidence_rank = row['evidence_rank']
            
            # Step 1: Check if evidence pair_id exists in dev_labels
            if evidence_pair_id in self.dev_labels:
                dl_info = self.dev_labels[evidence_pair_id]
                players = (dl_info['player_1'], dl_info['player_2'])
                
                # Store the player bridge info
                self.evidence_player_map[evidence_pair_id] = {
                    'player_1': dl_info['player_1'],
                    'player_2': dl_info['player_2'],
                    'label': dl_info['label'],
                    'behavior_family': dl_info['behavior_family'],
                    'hand_id': hand_id,
                    'evidence_rank': int(evidence_rank)
                }
                
                # Step 2: Find eval pair_ids with same players
                if players in self.player_to_eval_pairs:
                    eval_pair_ids = self.player_to_eval_pairs[players]
                    for eval_pid in eval_pair_ids:
                        self.evidence_pair_map.setdefault(eval_pid, {})[hand_id] = behavior
                        mapped += 1
                else:
                    # Players found in dev_labels but not in eval pairs
                    unmapped += 1
            else:
                # Evidence pair_id not in dev_labels at all
                unmapped += 1
        
        print(f"  Mapped: {mapped} evidence hand_ids to eval pairs")
        print(f"  Unmapped: {unmapped}")
        print(f"  Evidence pairs with eval mapping: {len(self.evidence_pair_map)}")
        
        with open('/home/sudoshellz/evidence_pair_map.pkl', 'wb') as f:
            pickle.dump(self.evidence_pair_map, f)
        print(f"  Saved evidence_pair_map.pkl ({len(self.evidence_pair_map)} entries)")
        return len(self.evidence_pair_map)

    def fill_submission_evidence(self, submission_path, output_path):
        """Fill evidence_hand_1..5 in submission CSV from evidence_pair_map.
        
        For each pair_id in the submission, look up evidence hands.
        Evidence ranks 1-5 map to evidence_hand_1..5.
        """
        import numpy as np
        print("\n=== FILLING SUBMISSION EVIDENCE ===")
        
        sub = pd.read_csv(submission_path)
        print(f"  Loaded {len(sub)} submission rows")
        
        # Build: pair_id → {evidence_rank: hand_id} from evidence_player_map
        evidence_by_pair = {}
        for eval_pid, hands in self.evidence_pair_map.items():
            # Find the original evidence pair_id that led to this eval pair
            # We need to reverse-engineer: evidence_pair_id → eval_pid
            # But we stored evidence_pair_map[eval_pid][hand_id] = behavior
            # We need the evidence_rank for each hand_id
            pass
        
        # Better approach: use evidence_player_map which has the full info
        # evidence_player_map[evidence_pair_id] has hand_id, evidence_rank
        # We need to map evidence_pair_id → eval pair_ids (same as map_evidence_to_eval)
        
        # Rebuild the mapping with rank info
        pair_to_evidence_hands = {}  # eval_pair_id → {rank: hand_id}
        for _, row in pd.read_csv('/home/sudoshellz/poker/data/development_evidence.csv').iterrows():
            evidence_pair_id = row['pair_id']
            hand_id = row['hand_id']
            rank = int(row['evidence_rank'])
            behavior = row['behavior_family']
            
            if evidence_pair_id in self.dev_labels:
                dl_info = self.dev_labels[evidence_pair_id]
                players = (dl_info['player_1'], dl_info['player_2'])
                
                if players in self.player_to_eval_pairs:
                    for eval_pid in self.player_to_eval_pairs[players]:
                        pair_to_evidence_hands.setdefault(eval_pid, {})[rank] = hand_id
        
        # Fill evidence columns
        filled = 0
        for idx, row in sub.iterrows():
            pair_id = row['pair_id']
            if pair_id in pair_to_evidence_hands:
                hands_dict = pair_to_evidence_hands[pair_id]
                for rank in range(1, 6):
                    col = f'evidence_hand_{rank}'
                    if rank in hands_dict:
                        sub.at[idx, col] = hands_dict[rank]
                        filled += 1
        
        print(f"  Filled {filled} evidence hand slots")
        
        # Count how many rows now have evidence
        has_evidence = sub[[f'evidence_hand_{i}' for i in range(1,6)]].apply(
            lambda r: any(v != 'NO_EVIDENCE' for v in r), axis=1
        ).sum()
        print(f"  Rows with at least one evidence hand: {has_evidence}/{len(sub)}")
        
        sub.to_csv(output_path, index=False)
        print(f"  Saved {output_path}")
        return has_evidence

    def build_submission_v6(self, submission_v5_path, output_path):
        """Build v6 submission with evidence hands filled."""
        print("\n=== BUILDING V6 SUBMISSION ===")
        self.fill_submission_evidence(submission_v5_path, output_path)
        
        # Load risk_scores.npy if available
        import numpy as np
        if os.path.exists('/home/sudoshellz/poker/v5/risk_scores.npy'):
            risk_scores = np.load('/home/sudoshellz/poker/v5/risk_scores.npy')
            sub = pd.read_csv(output_path)
            if len(risk_scores) == len(sub):
                sub['risk_score'] = risk_scores
                print(f"  Applied {len(risk_scores)} risk scores")
        
        sub.to_csv(output_path, index=False)
        
        report = {
            'timestamp': time.time(),
            'submission_path': output_path,
            'evidence_mapped': len(self.evidence_pair_map),
            'total_rows': len(pd.read_csv(output_path))
        }
        with open('/home/sudoshellz/player_mapping_report.json', 'w') as f:
            json.dump(report, f, indent=2)
        print(f"  Report saved to /home/sudoshellz/player_mapping_report.json")
        return report

    def report(self):
        report = {
            'timestamp': time.time(),
            'unique_players': len(self.player_to_pairs),
            'evidence_pairs': len(self.evidence_pair_map),
            'proxy_targets': len(self.proxy_targets),
            'player_to_eval_pairs': len(self.player_to_eval_pairs),
            'mapping': 'player_id bridging key via dev_labels → players → eval_pairs'
        }
        with open('/home/sudoshellz/player_mapping_report.json', 'w') as f:
            json.dump(report, f, indent=2)
        print(f"\n  Report saved to /home/sudoshellz/player_mapping_report.json")
        return report


if __name__ == "__main__":
    bridge = PlayerMappingBridge()
    bridge.build_eval_player_pairs('/home/sudoshellz/poker/data/eval_pairs_shared.csv')
    bridge.build_hand_to_pair('/home/sudoshellz/poker/shared_index_eval.pkl')
    bridge.build_player_mapping('/home/sudoshellz/poker/data/development_labels.csv')
    bridge.map_evidence_to_eval('/home/sudoshellz/poker/data/development_evidence.csv')
    bridge.build_submission_v6('/home/sudoshellz/poker/v5/submission_v5.csv', '/home/sudoshellz/poker/v5/submission_v6.csv')
    bridge.report()
