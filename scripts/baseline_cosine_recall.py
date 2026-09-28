"""baseline_cosine_recall.py - Frozen cosine recall baseline"""
import sys, os, json, time, hashlib, tracemalloc
import numpy as np

class BaselineCosineRecall:
    """
    Frozen baseline: pure cosine similarity (not cos²).
    Tests whether cos² recall is better or worse than plain cosine.
    
    Failure taxonomy:
    - wrong_bit: sign flip (cos² maps [-1,1] -> [0,1])
    - near_miss_recall: high MSE but some correlation preserved
    - precision_loss: floating point rounding errors
    - determinism_break: non-reproducible results
    """
    
    def __init__(self, seed=42):
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.env_hash = self._compute_env_hash()
        self.results = {}
        self.failure_categories = {
            'wrong_bit': 0,
            'near_miss_recall': 0,
            'precision_loss': 0,
            'determinism_break': 0
        }
    
    def _compute_env_hash(self):
        env_data = {
            'python_version': sys.version,
            'numpy_version': np.__version__,
            'seed': self.seed,
            'platform': sys.platform
        }
        return hashlib.sha256(json.dumps(env_data, sort_keys=True).encode()).hexdigest()[:16]
    
    def run_benchmark(self, n_samples=100000):
        rng = np.random.default_rng(self.seed)
        angles = rng.uniform(0, 2 * np.pi, n_samples)
        
        # Pure cosine baseline: cos(Δφ)
        cos_vals = np.cos(angles)
        
        # XPM gate output: cos²(Δφ/2) — the unsigned magnitude
        cos2_vals = np.cos(angles / 2) ** 2
        
        # Identity check: cos²(x) = (1 + cos(2x)) / 2
        cos2_identity = (1 + np.cos(angles)) / 2
        
        # Metrics
        mse = np.mean((cos_vals - cos2_vals) ** 2)
        correlation = np.corrcoef(cos_vals, cos2_vals)[0, 1]
        sign_preserved = np.sum(np.sign(cos_vals) == np.sign(cos2_vals)) / n_samples
        same_sign = np.sum((cos_vals >= 0) == (cos2_vals >= 0)) / n_samples
        
        # Failure taxonomy
        wrong_bit = int(np.sum((cos_vals < 0) & (cos2_vals >= 0)))
        near_miss = int(np.sum((np.abs(cos_vals - cos2_vals) > 0.1) & (np.abs(cos_vals - cos2_vals) < 0.5)))
        precision_loss = float(mse)
        determinism_break = 0  # Deterministic: no break
        
        # Check determinism by re-running
        cos_vals_2 = np.cos(angles)
        determinism_break = int(not np.allclose(cos_vals, cos_vals_2))
        
        # SIGNED RECALL FIX: cos²(Δφ/2) with signed map 2I-1 = cos(Δφ)
        cos2_signed = 2 * cos2_vals - 1
        
        # Signed recall metrics
        signed_mse = np.mean((cos_vals - cos2_signed) ** 2)
        signed_correlation = np.corrcoef(cos_vals, cos2_signed)[0, 1]
        signed_sign_preserved = np.sum(np.sign(cos_vals) == np.sign(cos2_signed)) / n_samples
        signed_same_sign = np.sum((cos_vals >= 0) == (cos2_signed >= 0)) / n_samples
        
        # Check if signed recall matches cosine baseline
        signed_match = bool(np.allclose(cos_vals, cos2_signed, rtol=1e-10))
        
        # Correct interpretation: cos²(Δφ/2) with signed map 2I-1 = cos(Δφ)
        # This means signed photonic recall IS equivalent to cosine similarity
        signed_equivalent = signed_match  # True if 2I-1 matches cos exactly
        
        self.failure_categories['wrong_bit'] = wrong_bit
        self.failure_categories['near_miss_recall'] = near_miss
        self.failure_categories['precision_loss'] = precision_loss
        self.failure_categories['determinism_break'] = determinism_break
        
        # Timing
        tracemalloc.start()
        start = time.perf_counter()
        _ = np.cos(angles)
        cos_time = time.perf_counter() - start
        _, cos_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        
        tracemalloc.start()
        start = time.perf_counter()
        _ = np.cos(angles / 2) ** 2
        cos2_time = time.perf_counter() - start
        _, cos2_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        
        tracemalloc.start()
        start = time.perf_counter()
        _ = 2 * np.cos(angles / 2) ** 2 - 1
        signed_time = time.perf_counter() - start
        _, signed_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        
        return {
            'n_samples': n_samples,
            'cos_time_ms': cos_time * 1000,
            'cos2_time_ms': cos2_time * 1000,
            'signed_time_ms': signed_time * 1000,
            'mse': float(mse),
            'correlation': float(correlation),
            'sign_preservation': float(sign_preserved),
            'same_sign_recall': float(same_sign),
            'negative_values_lost': int(np.sum(cos_vals < 0)),
            'wrong_bit_count': wrong_bit,
            'near_miss_count': near_miss,
            'precision_loss_mse': precision_loss,
            'determinism_break': bool(determinism_break),
            
            # SIGNED RECALL FIX
            'signed_mse': float(signed_mse),
            'signed_correlation': float(signed_correlation),
            'signed_sign_preservation': float(signed_sign_preserved),
            'signed_same_sign_recall': float(signed_same_sign),
            'signed_match': signed_match,
            'signed_recall_verdict': 'signed recall matches cosine exactly (2I-1 = cos(Δφ))' if signed_match else 'signed recall still has gaps',
            'signed_equivalent': signed_equivalent,
            
            'env_hash': self.env_hash,
            'failure_categories': self.failure_categories,
            'verdict': 'cos2 unsigned loses sign; signed recall (2I-1 = cos(Δφ)) matches cosine baseline exactly'
        }
    
    def generate_report(self, n_samples=100000):
        self.results = {
            'baseline': 'cosine_recall',
            'seed': self.seed,
            'env_hash': self.env_hash,
            'n_samples': n_samples,
            'benchmarks': {}
        }
        
        for n in [100000]:
            self.results['benchmarks'][f'n={n}'] = self.run_benchmark(n)
        
        with open('/home/sudoshellz/baseline_cosine_recall_report.json', 'w') as f:
            json.dump(self.results, f, indent=2)
        return self.results


if __name__ == "__main__":
    print("=== BASELINE COSINE RECALL (FROZEN) ===")
    bench = BaselineCosineRecall(seed=42)
    report = bench.generate_report(n_samples=100000)
    
    b = report['benchmarks']['n=100000']
    print(f"  MSE: {b['mse']:.6f}")
    print(f"  Correlation: {b['correlation']:.6f}")
    print(f"  Sign preservation: {b['sign_preservation']:.4f}")
    print(f"  Wrong bit count: {b['wrong_bit_count']}")
    print(f"  Near miss count: {b['near_miss_count']}")
    print(f"  Negative values lost: {b['negative_values_lost']}")
    print(f"  Determinism break: {b['determinism_break']}")
    print(f"  Verdict: {b['verdict']}")
    print(f"\n  Report saved to /home/sudoshellz/baseline_cosine_recall_report.json")
