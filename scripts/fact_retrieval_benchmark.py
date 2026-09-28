"""fact_retrieval_benchmark.py - Real Workload Benchmark"""
import sys, os, json, time, hashlib, math, tracemalloc
import numpy as np

class FactRetrievalBenchmark:
    """
    Real workload: fact retrieval at 1k/10k/100k facts.
    Measures latency + accuracy curves, not unit identities.
    
    Simulates retrieval: given a query embedding, find top-k
    most similar facts from a database of n_facts.
    """
    
    def __init__(self, seed=42):
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.results = {}
        self.env_hash = self._compute_env_hash()
        # XPM gate parameters
        self.phi0 = 38.44
        self.thetaA = 133.25
        self.thetaB = 150.43
    
    def _compute_env_hash(self):
        env_data = {
            'python_version': sys.version,
            'numpy_version': np.__version__,
            'seed': self.seed,
            'platform': sys.platform
        }
        return hashlib.sha256(json.dumps(env_data, sort_keys=True).encode()).hexdigest()[:16]
    
    def generate_fact_database(self, n_facts, dim=128):
        """Generate random fact embeddings."""
        return self.rng.standard_normal((n_facts, dim)).astype(np.float32)
    
    def generate_queries(self, n_queries, dim=128):
        """Generate random query embeddings."""
        return self.rng.standard_normal((n_queries, dim)).astype(np.float32)
    
    def cosine_similarity(self, query, facts):
        """Compute cosine similarity between query and all facts."""
        norms = np.linalg.norm(facts, axis=1)
        norms = np.where(norms == 0, 1e-10, norms)
        dots = facts @ query
        return dots / norms
    
    def photonic_signed_recall(self, query, facts):
        """Simulate photonic signed recall using XPM gate parameters."""
        n_facts = len(facts)
        # Use class-level XPM parameters
        phase = (self.phi0 + self.thetaA * query[0] + 
                 self.thetaB * facts[0][0])
        similarities = np.zeros(n_facts, dtype=np.float32)
        for i in range(n_facts):
            arg = (self.phi0 + self.thetaA * query[0] + 
                   self.thetaB * facts[i][0]) * math.pi / 180
            I = np.cos(arg / 2) ** 2
            similarities[i] = 2 * I - 1
        return similarities
    
    def run_benchmark(self, n_facts_list=[1000, 10000, 100000], n_queries=100, dim=128):
        """Run fact retrieval benchmark at multiple scales."""
        print("=== FACT RETRIEVAL BENCHMARK ===")
        print(f"  Database sizes: {n_facts_list}")
        print(f"  Queries per run: {n_queries}")
        print(f"  Embedding dim: {dim}")
        
        self.results = {
            'benchmark': 'fact_retrieval',
            'env_hash': self.env_hash,
            'n_queries': n_queries,
            'dim': dim,
            'results': {}
        }
        
        for n_facts in n_facts_list:
            print(f"\n  --- n_facts={n_facts} ---")
            
            # Generate database and queries
            facts = self.generate_fact_database(n_facts, dim)
            queries = self.generate_queries(n_queries, dim)
            
            # Baseline: NumPy cosine similarity (vectorized)
            tracemalloc.start()
            start = time.perf_counter()
            norms = np.linalg.norm(facts, axis=1, keepdims=True)
            norms = np.where(norms == 0, 1e-10, norms)
            baseline_similarities = (facts @ queries.T) / norms  # (n_facts, n_queries)
            baseline_time = time.perf_counter() - start
            _, baseline_mem = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            
            # Photonic signed recall simulation (vectorized using XPM gate)
            tracemalloc.start()
            start = time.perf_counter()
            # Simulate: phase = phi0 + thetaA*query + thetaB*fact
            # Use first dimension of query and fact embeddings
            query_val = queries[:, 0].reshape(1, -1)  # (1, n_queries)
            fact_val = facts[:, 0].reshape(-1, 1)     # (n_facts, 1)
            phase = (self.phi0 + self.thetaA * query_val + 
                     self.thetaB * fact_val)  # (n_facts, n_queries)
            cos2_vals = np.cos(phase * math.pi / 360) ** 2  # /2 converts degrees to rad/2
            photonic_similarities = 2 * cos2_vals - 1  # Signed recall
            photonic_time = time.perf_counter() - start
            _, photonic_mem = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            
            # Accuracy: compare top-k rankings
            k = min(10, n_facts - 1)
            baseline_topk = np.argsort(-baseline_similarities, axis=0)[:k, :]
            photonic_topk = np.argsort(-photonic_similarities, axis=0)[:k, :]
            
            # Recall@k: fraction of queries where photonic top-k matches baseline top-k
            recall_at_k = np.mean([
                len(set(baseline_topk[:, q]) & set(photonic_topk[:, q])) / k
                for q in range(n_queries)
            ])
            
            # Latency per query
            baseline_latency = baseline_time / n_queries * 1000  # ms
            photonic_latency = photonic_time / n_queries * 1000  # ms
            
            # Overhead
            overhead = photonic_time / baseline_time if baseline_time > 0 else 0
            
            # Energy proxy
            energy_baseline = baseline_time * 0.0001 / 3600  # Wh
            energy_photonic = photonic_time * 0.0001 / 3600  # Wh
            
            metrics = {
                'n_facts': n_facts,
                'n_queries': n_queries,
                'baseline_time_ms': baseline_time * 1000,
                'photonic_time_ms': photonic_time * 1000,
                'baseline_latency_ms': baseline_latency,
                'photonic_latency_ms': photonic_latency,
                'overhead_x': overhead,
                'recall_at_k': float(recall_at_k),
                'baseline_mem_kb': baseline_mem / 1024,
                'photonic_mem_kb': photonic_mem / 1024,
                'energy_baseline_wh': energy_baseline,
                'energy_photonic_wh': energy_photonic,
                'latency_per_fact_us': (photonic_time / n_facts) * 1e6,
                'correctness': bool(recall_at_k > 0.9)
            }
            
            self.results['results'][f'n_facts={n_facts}'] = metrics
            
            print(f"    Baseline: {baseline_time*1000:.1f}ms, {baseline_latency:.2f}ms/query")
            print(f"    Photonic: {photonic_time*1000:.1f}ms, {photonic_latency:.2f}ms/query")
            print(f"    Overhead: {overhead:.1f}x")
            print(f"    Recall@{k}: {recall_at_k:.4f}")
        
        # Summary
        self.results['summary'] = {
            'total_fact_sizes': len(n_facts_list),
            'avg_overhead': float(np.mean([
                v['overhead_x'] for v in self.results['results'].values()
            ])),
            'avg_recall_at_k': float(np.mean([
                v['recall_at_k'] for v in self.results['results'].values()
            ])),
            'env_hash': self.env_hash
        }
        
        with open('/home/sudoshellz/fact_retrieval_report.json', 'w') as f:
            json.dump(self.results, f, indent=2)
        print(f"\n  Report saved to /home/sudoshellz/fact_retrieval_report.json")
        return self.results


if __name__ == "__main__":
    print("=== FACT RETRIEVAL BENCHMARK ===")
    bench = FactRetrievalBenchmark(seed=42)
    results = bench.run_benchmark(
        n_facts_list=[1000, 10000, 100000],
        n_queries=100,
        dim=128
    )
    
    print(f"\n=== SUMMARY ===")
    print(f"  Average overhead: {results['summary']['avg_overhead']:.1f}x")
    print(f"  Average recall@10: {results['summary']['avg_recall_at_k']:.4f}")
    print(f"  Env hash: {results['summary']['env_hash']}")
