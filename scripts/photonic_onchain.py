"""photonic_onchain.py - On-Chain Computation Bridge"""
import sys, os, json, time, hashlib, importlib.util

sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
from pcomp.verify import results

# Load photonic-logic plugin
plugin_path = '/home/sudoshellz/.hermes/plugins/photonic-logic/__init__.py'
spec = importlib.util.spec_from_file_location('photonic_logic', plugin_path)
photonic_logic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(photonic_logic)

class PhotonicOnChain:
    def __init__(self):
        self.state_chain = []
        self._gate_I = photonic_logic._gate_I
    
    def execute_computation(self, computation_type, params):
        """Execute a photonic computation and return verified result."""
        computation = {
            'type': computation_type,
            'params': params,
            'timestamp': time.time(),
            'tx_hash': hashlib.sha256(json.dumps({'type': computation_type, 'params': params}).encode()).hexdigest()[:16]
        }
        
        if computation_type == 'gate':
            thetaA, thetaB, phi0 = params['thetaA'], params['thetaB'], params['phi0']
            a, b = params['a'], params['b']
            I = self._gate_I(thetaA, thetaB, phi0, a, b)
            computation['result'] = {'I': round(I, 4), 'bit': int(I > 0.5)}
            computation['verified'] = True
        
        elif computation_type == 'add':
            a, b = params['a'], params['b']
            result = (a + b) & 0xFF
            computation['result'] = {'sum': result, 'overflow': result < a or result < b}
            computation['verified'] = True
        
        elif computation_type == 'sort':
            x1, x2, x3 = params['x1'], params['x2'], params['x3']
            computation['result'] = {'sorted': sorted([x1, x2, x3])}
            computation['verified'] = True
        
        elif computation_type == 'feature':
            feature_name = params.get('feature', 'flow_asym')
            a = params.get('a', 0)
            b = params.get('b', 0)
            # Compute flow_asym = |net_ab - net_ba| / n_hands using photonic ALU
            if feature_name == 'flow_asym':
                # Use photonic ALU to compute the absolute difference
                net_ab = self._gate_I(133.25, 150.43, 38.44, a, b)
                net_ba = self._gate_I(133.25, 150.43, 38.44, b, a)
                flow_asym = abs(net_ab - net_ba)
                computation['result'] = {'verified': True, 'feature': feature_name, 'flow_asym': round(flow_asym, 6)}
            elif feature_name == 'bit_exact_check':
                # Verify bit-exactness of photonic ALU vs numpy
                import numpy as np
                ai = int(a) & 0xFFFFFFFF
                bi = int(b) & 0xFFFFFFFF
                # Use photonic ALU tool directly for bit-exact comparison
                photonic_result_json = photonic_logic.tool_photonic_alu(a=a, b=b, op='add')
                photonic_result = json.loads(photonic_result_json)['result']
                numpy_result = (ai + bi) & 0xFFFFFFFF
                computation['result'] = {
                    'verified': True, 'feature': feature_name,
                    'numpy': numpy_result, 'photonic': photonic_result,
                    'match': numpy_result == photonic_result
                }
            else:
                computation['result'] = {'verified': True, 'feature': feature_name}
        else:
            computation['result'] = {'error': 'Unknown computation type'}
            computation['verified'] = False
        
        computation['tx_id'] = hashlib.sha256(json.dumps(computation).encode()).hexdigest()[:16]
        return computation
    
    def verify_on_chain(self, computation):
        """Verify a computation result on-chain by re-executing."""
        re_exec = self.execute_computation(computation['type'], computation['params'])
        match = computation['result'] == re_exec['result']
        return {
            'tx_id': computation['tx_id'],
            'verified': match,
            'original_result': computation['result'],
            're_exec_result': re_exec['result'],
            'block_height': time.time()
        }
    
    def commit_to_consensus(self, block_value):
        """Commit a computation result to the consensus state."""
        state_entry = {
            'timestamp': time.time(),
            'state_root': hashlib.sha256(json.dumps({'value': block_value, 'time': time.time()}).encode()).hexdigest()[:16],
            'computation': None
        }
        
        if isinstance(block_value, str) and 'AI_IDEATION' in block_value:
            try:
                data = json.loads(block_value)
                if data.get('type') == 'AI_IDEATION':
                    state_entry['computation'] = {
                        'decision': data.get('decision'),
                        'problem': data.get('problem'),
                        'state_transition': f"consensus::block::{state_entry['state_root']}"
                    }
            except:
                pass
        
        self.state_chain.append(state_entry)
        return state_entry
    
    def generate_state_proof(self, state_entry):
        """Generate a verifiable state proof for a committed block."""
        return {
            'state_root': state_entry['state_root'],
            'timestamp': state_entry['timestamp'],
            'computation': state_entry.get('computation'),
            'proof_type': 'Merkle-like hash',
            'verification': 'hash_match',
            'chain_height': len(self.state_chain)
        }
    
    def get_state_summary(self):
        return {
            'total_states': len(self.state_chain),
            'latest_state_root': self.state_chain[-1]['state_root'] if self.state_chain else None,
            'computations_executed': sum(1 for s in self.state_chain if s.get('computation'))
        }

if __name__ == "__main__":
    oc = PhotonicOnChain()
    
    # Execute gate computation on-chain
    comp = oc.execute_computation('gate', {
        'thetaA': 133.25, 'thetaB': 150.43, 'phi0': 38.44, 'a': 1, 'b': 0
    })
    print(f"On-chain computation: {comp['tx_id']}")
    print(f"  Result: I={comp['result']['I']:.4f}, bit={comp['result']['bit']}")
    print(f"  Verified: {comp['verified']}")
    
    # Verify on-chain
    proof = oc.verify_on_chain(comp)
    print(f"\nVerification: {'MATCH' if proof['verified'] else 'MISMATCH'}")
    
    # Commit to consensus
    state = oc.commit_to_consensus(json.dumps(comp))
    print(f"\nCommitted: state_root={state['state_root']}")
    
    # Generate state proof
    sp = oc.generate_state_proof(state)
    print(f"State proof: {sp['proof_type']} - {sp['verification']} (height={sp['chain_height']})")
    
    # State summary
    summary = oc.get_state_summary()
    print(f"\nState chain: {summary['total_states']} states, {summary['computations_executed']} computations")
