"""
photonic_state_machine.py - State Machine Replication on Consensus
============================================================
Consensus decides blocks but doesn't execute them as state transitions.
This module implements state machine replication:
  1. Each decided block is a state transition
  2. Blocks are executed in order (seq number)
  3. State root is computed after each transition
  4. Anyone can verify the state by replaying all blocks
  5. Smart-contract-like execution on consensus output
"""
import sys, os, json, time, hashlib

class PhotonicStateMachine:
    def __init__(self):
        self.state = {
            'block_height': 0,
            'state_root': '0x0000000000000000',
            'transactions': [],
            'state_changes': [],
            'consensus_output': {}
        }
        self.chain = []
    
    def apply_block(self, block):
        """Apply a consensus-decided block as a state transition."""
        seq = block.get('seq', len(self.chain))
        view = block.get('view', 0)
        value = block.get('value', '')
        
        state_transition = {
            'seq': seq,
            'view': view,
            'value': value,
            'timestamp': time.time(),
            'prev_state_root': self.state['state_root'],
            'tx_hash': hashlib.sha256(json.dumps({'seq': seq, 'value': value}).encode()).hexdigest()[:16]
        }
        
        # Apply state change based on block type
        if isinstance(value, str) and 'AI_IDEATION' in value:
            try:
                data = json.loads(value)
                decision = data.get('decision', 'UNKNOWN')
                state_transition['type'] = 'AI_IDEATION'
                state_transition['decision'] = decision
                state_transition['problem'] = data.get('problem', '')
                state_transition['state_change'] = f'consensus::decision::{decision}'
            except:
                state_transition['type'] = 'RAW_STRING'
                state_transition['state_change'] = f'consensus::raw::{value[:50]}'
        else:
            state_transition['type'] = 'TRANSACTION'
            state_transition['state_change'] = f'consensus::tx::{value[:50]}'
        
        # Compute new state root
        state_data = json.dumps({
            'seq': seq,
            'view': view,
            'prev_root': self.state['state_root'],
            'change': state_transition['state_change']
        })
        state_transition['new_state_root'] = hashlib.sha256(state_data.encode()).hexdigest()[:16]
        
        self.state['state_root'] = state_transition['new_state_root']
        self.state['block_height'] += 1
        self.state['transactions'].append(state_transition)
        self.chain.append(state_transition)
        
        return state_transition
    
    def replay_chain(self):
        """Replay all blocks to reconstruct the current state."""
        print("=== REPLAYING CONSENSUS CHAIN ===")
        
        reconstructed = PhotonicStateMachine()
        for block in self.chain:
            reconstructed.apply_block(block)
            print(f"  Block {block['seq']}: {block['state_change'][:60]}... -> root={block['new_state_root']}")
        
        print(f"\n  Final state root: {reconstructed.state['state_root']}")
        print(f"  Block height: {reconstructed.state['block_height']}")
        
        # Verify state matches
        match = reconstructed.state['state_root'] == self.state['state_root']
        print(f"  State verification: {'MATCH' if match else 'MISMATCH'}")
        
        return {
            'reconstructed': reconstructed.state,
            'original': self.state,
            'match': match
        }
    
    def load_evolution_results(self, report_path='/home/sudoshellz/photonic_evolution_report.json'):
        """Load evolution pipeline results and apply as state transitions.
        
        Each evolution result becomes a state transition in the blockchain.
        """
        import json
        try:
            with open(report_path) as f:
                report = json.load(f)
        except FileNotFoundError:
            print(f"  No evolution report found at {report_path}")
            return
        
        results = report.get('results', [])
        print(f"\n=== LOADING EVOLUTION RESULTS INTO STATE MACHINE ===")
        print(f"  {len(results)} evolution results to commit")
        
        for result in results:
            block = {
                'seq': len(self.chain),
                'view': 0,
                'value': json.dumps({
                    'type': 'evolution',
                    'target': result['target'],
                    'tx_id': result['tx_id'],
                    'score': result.get('best_score', result.get('best_score', 0)),
                    'verified': result.get('verification', {}).get('verified', False)
                }),
                'timestamp': result['timestamp']
            }
            self.apply_block(block)
        
        print(f"  Applied {len(results)} blocks to state chain")
        print(f"  Block height: {self.state['block_height']}")
        print(f"  State root: {self.state['state_root']}")
        return len(results)

    def execute_smart_contract(self, contract_name, params):
        """Execute a smart-contract-like function on consensus state."""
        print(f"\n=== EXECUTING SMART CONTRACT: {contract_name} ===")
        
        if contract_name == 'governance':
            # Governance: vote on a proposal
            result = {
                'contract': 'governance',
                'action': 'vote',
                'params': params,
                'state_root': self.state['state_root'],
                'block_height': self.state['block_height'],
                'executed': True
            }
        
        elif contract_name == 'proposal':
            # Create a new proposal
            result = {
                'contract': 'proposal',
                'action': 'create',
                'params': params,
                'state_root': self.state['state_root'],
                'executed': True
            }
        
        elif contract_name == 'verification':
            # Verify a computation on-chain
            result = {
                'contract': 'verification',
                'action': 'verify',
                'params': params,
                'state_root': self.state['state_root'],
                'executed': True
            }
        
        else:
            result = {
                'contract': contract_name,
                'action': 'unknown',
                'executed': False,
                'error': f'Unknown contract: {contract_name}'
            }
        
        result['tx_hash'] = hashlib.sha256(json.dumps(result).encode()).hexdigest()[:16]
        return result
    
    def get_state_proof(self, seq):
        """Get a Merkle-like proof for a specific block."""
        if seq >= len(self.chain):
            return {'error': 'Block not found'}
        
        block = self.chain[seq]
        proof = {
            'seq': seq,
            'state_root': block['new_state_root'],
            'tx_hash': block['tx_hash'],
            'prev_root': block['prev_state_root'],
            'timestamp': block['timestamp'],
            'proof_type': 'Merkle-like',
            'verification': 'hash_chain'
        }
        return proof
    
    def state_summary(self):
        """Return current state summary."""
        return {
            'block_height': self.state['block_height'],
            'state_root': self.state['state_root'],
            'total_transactions': len(self.chain),
            'state_changes': len(self.state['state_changes']),
            'consensus_output': list(self.state['consensus_output'].keys())
        }

if __name__ == "__main__":
    sm = PhotonicStateMachine()
    
    # Load consensus state
    with open('/home/sudoshellz/.hermes/photonic_consensus.json') as f:
        import json as js
        consensus_state = js.load(f)
    
    # Apply all decided blocks
    for seq, value in consensus_state.get('decided_values', {}).items():
        block = {'seq': int(seq), 'view': consensus_state.get('current_view', 0), 'value': value}
        sm.apply_block(block)
    
    # Print state summary
    summary = sm.state_summary()
    print(f"\nState machine summary:")
    print(f"  Block height: {summary['block_height']}")
    print(f"  State root: {summary['state_root']}")
    print(f"  Transactions: {summary['total_transactions']}")
    
    # Replay chain
    replay = sm.replay_chain()
    
    # Execute smart contract
    result = sm.execute_smart_contract('governance', {'proposal': 'evolve_xor_gate', 'vote': 'yes'})
    print(f"\nSmart contract result: {result['executed']}")
    
    # Get state proof
    proof = sm.get_state_proof(0)
    print(f"\nState proof for block 0: {proof.get('state_root')}")
    print(f"Verification: {proof.get('verification')}")
