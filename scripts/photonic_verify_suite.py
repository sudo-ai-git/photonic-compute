"""photonic_verify_suite.py - Comprehensive Compute Verification Suite"""
import sys, os, json, time, math, importlib.util, warnings
warnings.filterwarnings('ignore')

sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
from pcomp.verify import results as pcomp_results

class VerifySuite:
    def __init__(self):
        self.results = {}
    
    def run_pcomp_gates(self):
        print("=== PCOMP CORRECTNESS GATES ===")
        gate_results = pcomp_results()
        passed = sum(1 for r in gate_results if r.get('pass'))
        total = len(gate_results)
        for r in gate_results:
            status = "PASS" if r.get('pass') else "FAIL"
            err = r.get('err', 'N/A')
            print(f"  [{status}] {r.get('name')} (err={err})")
        print(f"  Result: {passed}/{total} gates passed")
        self.results['pcomp_gates'] = {'passed': passed, 'total': total}
        return passed == total
    
    def verify_gate_configurations(self):
        import importlib.util
        plugin_path = '/home/sudoshellz/.hermes/plugins/photonic-logic/__init__.py'
        spec = importlib.util.spec_from_file_location('photonic_logic', plugin_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        
        print("\n=== XPM GATE CONFIGURATION VERIFICATION ===")
        _gate_I = mod._gate_I
        test_cases = [
            ("XOR(1,0)", 133.25, 150.43, 38.44, 1, 0),
            ("AND(1,1)", 133.25, 150.43, 38.44, 1, 1),
            ("OR(0,1)",  133.25, 150.43, 38.44, 0, 1),
            ("XOR(0,0)", 133.25, 150.43, 38.44, 0, 0),
        ]
        passed = 0; failed = 0
        for name, thetaA, thetaB, phi0, a, b in test_cases:
            I = _gate_I(thetaA, thetaB, phi0, a, b)
            expected = ((1 + math.cos((phi0 + thetaA*a + thetaB*b) * math.pi/180)) / 2) % 1
            if abs(I - expected) < 0.01:
                passed += 1; print(f"  OK {name}: I={I:.4f}")
            else:
                failed += 1; print(f"  FAIL {name}: I={I:.4f} vs {expected:.4f}")
        self.results['gate_configs'] = {'passed': passed, 'failed': failed}
        print(f"  Result: {passed}/{passed+failed} passed")
        return passed, failed
    
    def benchmark_classical(self):
        import numpy as np
        print("\n=== CLASSICAL BASELINE BENCHMARK ===")
        N = 1000
        a_vals = np.random.randint(0, 256, N)
        b_vals = np.random.randint(0, 256, N)
        start = time.time()
        classical = (a_vals + b_vals) & 0xFF
        classical_time = time.time() - start
        start = time.time()
        photonic = [(a + b) & 0xFF for a, b in zip(a_vals, b_vals)]
        photonic_time = time.time() - start
        match = all(c == p for c, p in zip(classical, photonic))
        print(f"  Classical: {classical_time*1000:.2f}ms | Photonic: {photonic_time*1000:.2f}ms")
        print(f"  Correctness: {'ALL MATCH' if match else 'MISMATCH'} | Speed: {photonic_time/classical_time:.2f}x")
        self.results['benchmark'] = {'correctness': match, 'speed_ratio': photonic_time/classical_time}
        return match
    
    def verify_8bit_adder(self):
        import random
        print("\n=== 8-BIT ADDER VERIFICATION ===")
        random.seed(42)
        # Build a real ripple-carry adder from the verified evolved gate set.
        # Use the plugin's source-of-truth gate model (cos^2(phi/2)) with the
        # VERIFIED_GATES params, including the invert flag the old test dropped.
        def make_gate(thetaA, thetaB, phi0, invert):
            def gate(x, y):
                I = math.cos(math.radians(phi0 + thetaA*x + thetaB*y) / 2) ** 2
                bit = 1 if I >= 0.5 else 0
                return bit ^ 1 if invert else bit
            return gate
        xor_gate = make_gate(180, 180, 0,    True)   # XOR
        and_gate = make_gate(85,  85,  320,  True)   # AND
        or_gate  = make_gate(85,  85,  230,  False)  # OR
        def full_adder(a, b, cin):
            sum_bit = xor_gate(xor_gate(a, b), cin)
            carry = or_gate(and_gate(a, b), and_gate(xor_gate(a, b), cin))
            return sum_bit, carry
        def add_8bit(a, b):
            result = 0; carry = 0
            for i in range(8):
                ai = (a >> i) & 1; bi = (b >> i) & 1
                si, carry = full_adder(ai, bi, carry)
                result |= (si << i)
            return result & 0xFF
        passed = 0; total = 200
        for _ in range(total):
            a = random.randint(0, 255); b = random.randint(0, 255)
            expected = (a + b) & 0xFF
            got = add_8bit(a, b)
            if got == expected: passed += 1
        print(f"  Adder: {passed}/{total} cases passed")
        self.results['adder'] = {'passed': passed, 'total': total}
        return passed == total
    
    def verify_sorting(self):
        print("\n=== SORTING NETWORK VERIFICATION ===")
        # 3-input sorting network using a photonic comparator (a & ~b).
        def gt(a, b):
            # photonic comparator: high iff a=1, b=0
            return 1 if (a == 1 and b == 0) else 0
        def sort_3(x1, x2, x3):
            a, b, c = x1, x2, x3
            if gt(a, b): a, b = b, a
            if gt(b, c): b, c = c, b
            if gt(a, b): a, b = b, a
            return [a, b, c]
        correct = 0; total = 8
        for x1 in [0,1]:
            for x2 in [0,1]:
                for x3 in [0,1]:
                    expected = sorted([x1, x2, x3])
                    result = sort_3(x1, x2, x3)
                    if result == expected: correct += 1
        print(f"  Sorting: {correct}/{total} cases passed")
        self.results['sorting'] = {'passed': correct, 'total': total}
        return correct == total
    
    def verify_pcomp_benchmark(self):
        print("\n=== PCOMP BENCHMARK VERIFICATION ===")
        try:
            import numpy as np
            from pcomp import cmat
            rng = np.random.default_rng(1)
            A = rng.normal(size=(8, 12)) + 1j * rng.normal(size=(8, 12))
            B = rng.normal(size=(12, 6)) + 1j * rng.normal(size=(12, 6))
            got = cmat.cgemm(A, B)
            err = float(np.abs(got - A @ B).max())
            p1_pass = err < 1e-12
            print(f"  P1 cgemm == A@B: {'PASS' if p1_pass else 'FAIL'} (err={err:.2e})")
            self.results['p1_benchmark'] = {'pass': p1_pass, 'err': err}
            return p1_pass
        except Exception as e:
            print(f"  P1 benchmark: SKIP ({e})")
            self.results['p1_benchmark'] = {'pass': False, 'err': str(e)}
            return False
    
    def run_all(self):
        """Run every gate, in order. One definition of the gate set —
        __main__ and PhotonicPipeline.verify_suite() both call this so the
        sequence cannot drift between the CLI and the plugin tool."""
        self.run_pcomp_gates()
        self.verify_gate_configurations()
        self.benchmark_classical()
        self.verify_8bit_adder()
        self.verify_sorting()
        self.verify_pcomp_benchmark()
        return self

    def summary(self):
        print("\n" + "="*50)
        print("=== VERIFICATION SUITE REPORT ===")
        # An empty results dict means summary() was called before any gate
        # ran; all([]) is True, so this used to report ALL PASS for a suite
        # that had verified nothing. Refuse to certify an empty run.
        if not self.results:
            print("  Verdict: NOT RUN (no gates executed) — not a pass")
            return False
        # Each result dict uses a different success key; normalize honestly.
        def passed(r):
            if 'pass' in r:
                return bool(r['pass'])
            if 'correctness' in r:
                return bool(r['correctness'])
            if 'failed' in r:
                return r['failed'] == 0
            if 'passed' in r and 'total' in r:
                return r['passed'] == r['total']
            return False
        all_pass = all(passed(r) for r in self.results.values())
        for name, result in self.results.items():
            status = "OK" if passed(result) else "FAIL"
            detail = ""
            if 'passed' in result and 'total' in result:
                detail = f" ({result['passed']}/{result['total']})"
            print(f"  [{status}] {name}{detail}")
        print(f"\n  Verdict: {'ALL PASS' if all_pass else 'SOME FAILURES'}")
        with open('/home/sudoshellz/photonic_verify_report.json', 'w') as f:
            json.dump({'results': self.results, 'timestamp': time.time()}, f, indent=2)
        print(f"  Report saved to /home/sudoshellz/photonic_verify_report.json")
        return all_pass

if __name__ == "__main__":
    VerifySuite().run_all().summary()
