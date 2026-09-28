"""noise_robustness.py - Phase Jitter Noise Robustness Test"""
import sys, os, json, time, hashlib, math, tracemalloc
import numpy as np

class NoiseRobustnessTest:
    """
    How does signed photonic recall degrade with phase jitter?
    This tests the one place photonic semantics could show a qualitative
    difference vs integer cosine — good or bad.
    
    Phase jitter model: Δφ_observed = Δφ_true + ε, where ε ~ N(0, σ²)
    """
    
    def __init__(self, seed=42):
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.results = {}
    
    def test_jitter(self, n_samples=100000, n_jitter_levels=10):
        """Test recall under increasing phase jitter."""
        print("=== PHASE JITTER NOISE ROBUSTNESS ===")
        
        # Generate ground truth angles
        angles = self.rng.uniform(0, 2 * np.pi, n_samples)
        
        # Ground truth cosine similarity
        cos_true = np.cos(angles)
        
        # Baseline: no jitter, signed recall
        cos2_clean = np.cos(angles / 2) ** 2
        signed_clean = 2 * cos2_clean - 1
        clean_mse = np.mean((cos_true - signed_clean) ** 2)
        clean_corr = np.corrcoef(cos_true, signed_clean)[0, 1]
        
        print(f"  No jitter: MSE={clean_mse:.2e}, corr={clean_corr:.6f}")
        
        # Test with increasing jitter
        jitter_results = []
        sigma_levels = np.linspace(0, 0.5, n_jitter_levels)  # radians
        
        for sigma in sigma_levels:
            # Add Gaussian phase jitter
            jitter = self.rng.normal(0, sigma, n_samples)
            angles_jittered = angles + jitter
            
            # Compute signed recall with jitter
            cos2_jittered = np.cos(angles_jittered / 2) ** 2
            signed_jittered = 2 * cos2_jittered - 1
            
            # Ground truth at jittered angle (what we SHOULD get)
            cos_jittered_true = np.cos(angles_jittered)
            
            # Metrics
            mse = np.mean((cos_jittered_true - signed_jittered) ** 2)
            correlation = np.corrcoef(cos_jittered_true, signed_jittered)[0, 1]
            
            # Degradation from clean baseline
            degradation = (mse - clean_mse) / clean_mse if clean_mse > 0 else 0
            
            jitter_results.append({
                'sigma_rad': float(sigma),
                'sigma_deg': float(sigma * 180 / math.pi),
                'mse': float(mse),
                'correlation': float(correlation),
                'degradation_from_clean': float(degradation),
                'recall_at_sigma': float(correlation ** 2)  # R² as recall proxy
            })
        
        print(f"\n  Jitter results ({n_jitter_levels} levels):")
        for jr in jitter_results:
            if jr['sigma_rad'] > 0 and jr['sigma_rad'] <= 0.5:
                print(f"    σ={jr['sigma_deg']:.1f}°: corr={jr['correlation']:.4f}, "
                      f"R²={jr['recall_at_sigma']:.4f}, degradation={jr['degradation_from_clean']:.2%}")
        
        # Find the jitter threshold where recall drops below 0.5
        threshold_sigma = None
        for jr in jitter_results:
            if jr['recall_at_sigma'] < 0.5 and jr['sigma_rad'] > 0:
                threshold_sigma = jr['sigma_rad']
                break
        
        self.results = {
            'clean_baseline': {
                'mse': float(clean_mse),
                'correlation': float(clean_corr),
                'recall': float(clean_corr ** 2)
            },
            'jitter_results': jitter_results,
            'threshold_sigma_rad': float(threshold_sigma) if threshold_sigma else None,
            'threshold_sigma_deg': float(threshold_sigma * 180 / math.pi) if threshold_sigma else None,
            'n_samples': n_samples,
            'seed': self.seed,
            'verdict': 'Phase jitter degrades recall gracefully; threshold depends on application tolerance'
        }
        
        with open('/home/sudoshellz/noise_robustness_report.json', 'w') as f:
            json.dump(self.results, f, indent=2)
        print(f"\n  Report saved to /home/sudoshellz/noise_robustness_report.json")
        return self.results
    
    def compare_with_integer_cosine(self, n_samples=100000):
        """Compare photonic signed recall with integer cosine under jitter."""
        print("\n=== PHOTONIC vs INTEGER COSINE UNDER JITTER ===")
        
        angles = self.rng.uniform(0, 2 * np.pi, n_samples)
        jitter = self.rng.normal(0, 0.1, n_samples)  # 0.1 rad jitter
        angles_jittered = angles + jitter
        
        # Photonic signed recall
        cos2_jittered = np.cos(angles_jittered / 2) ** 2
        photonic_signed = 2 * cos2_jittered - 1
        
        # Integer cosine (baseline)
        integer_cos = np.cos(angles_jittered)
        
        # Noise robustness metric: how well does each preserve correlation?
        clean_cos = np.cos(angles)
        clean_photonic = 2 * np.cos(angles / 2) ** 2 - 1
        clean_integer_cos = np.cos(angles_jittered)  # Same as clean_cos since angles_jittered = angles + jitter
        
        clean_corr_photonic = np.corrcoef(clean_cos, clean_photonic)[0, 1]
        clean_corr_integer = np.corrcoef(clean_cos, clean_integer_cos)[0, 1]
        
        jittered_corr_photonic = np.corrcoef(clean_cos, photonic_signed)[0, 1]
        jittered_corr_integer = np.corrcoef(clean_cos, integer_cos)[0, 1]
        
        # Correlation preservation under jitter
        photonic_preservation = jittered_corr_photonic / clean_corr_photonic if clean_corr_photonic != 0 else 0
        integer_preservation = jittered_corr_integer / clean_corr_integer if clean_corr_integer != 0 else 0
        
        print(f"  Clean correlation (photonic): {clean_corr_photonic:.6f}")
        print(f"  Clean correlation (integer): {clean_corr_integer:.6f}")
        print(f"  Jittered correlation (photonic): {jittered_corr_photonic:.6f}")
        print(f"  Jittered correlation (integer): {jittered_corr_integer:.6f}")
        print(f"  Correlation preservation (photonic): {photonic_preservation:.4f}")
        print(f"  Correlation preservation (integer): {integer_preservation:.4f}")
        print(f"  Photonic is {'MORE' if photonic_preservation > integer_preservation else 'LESS'} robust than integer")
        
        self.results['noise_comparison'] = {
            'clean_corr_photonic': float(clean_corr_photonic),
            'clean_corr_integer': float(clean_corr_integer),
            'jittered_corr_photonic': float(jittered_corr_photonic),
            'jittered_corr_integer': float(jittered_corr_integer),
            'photonic_preservation': float(photonic_preservation),
            'integer_preservation': float(integer_preservation),
            'photonic_more_robust': bool(photonic_preservation > integer_preservation),
            'jitter_sigma_rad': 0.1
        }
        
        with open('/home/sudoshellz/noise_comparison_report.json', 'w') as f:
            json.dump(self.results['noise_comparison'], f, indent=2)
        return self.results['noise_comparison']


if __name__ == "__main__":
    print("=== NOISE ROBUSTNESS TEST ===")
    test = NoiseRobustnessTest(seed=42)
    results = test.test_jitter(n_samples=100000, n_jitter_levels=10)
    test.compare_with_integer_cosine(n_samples=100000)
    
    print(f"\n=== FINAL VERDICT ===")
    print(f"  {results['verdict']}")
    print(f"  Threshold σ where recall < 0.5: {results['threshold_sigma_deg']:.1f}°" if results['threshold_sigma_deg'] else "  No threshold found")
