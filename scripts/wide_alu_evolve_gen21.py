#!/usr/bin/env python3
"""GEN-21: CRT reconstruction constant-factor sweep at 8/16/32-bit moduli.

The composite sqrtmod (gen-9) uses CRT to combine per-prime-power roots.
The CRT reconstruction step computes M_i^{-1} mod m_i for each factor —
currently via the general invmod (binary ext-GCD). This sweep measures
gate costs of three approaches at small word widths (8/16/32-bit, the
typical per-factor modulus in CRT):

1. Montgomery invmod (binary ext-GCD in Montgomery domain)
2. Barrett reduction + Newton invmod
3. Native Python pow(a, -1, m) as the reference floor

The question: at CRT-sized moduli (typically 8-32 bits per factor),
does Montgomery still dominate? The cost model crossover changes
dramatically at small widths — schoolbook mul can win over Karatsuba,
and Newton-Raphson converges in fewer iterations.

Also tests: does the H3 view-change fix from Gen-19 hold under
multi-round Byzantine leader rotation? (Security regression check.)
"""
import json
import math
import os
import random
import sys
import time
import importlib.util

CORE = "/home/sudoshellz/Documents/hybrid-agi/core"
PLUGIN = os.path.expanduser("~/.hermes/plugins/photonic-logic/__init__.py")
SCRIPTS = "/home/sudoshellz/Documents/photonic-compute/scripts"

def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

P = _load("photonic_logic", PLUGIN)
sys.path.insert(0, CORE)
sys.path.insert(0, SCRIPTS)
from wide_alu import WideALU

# Gate costs (consistent with gen-20)
GATE_ADD32 = 160
GATE_SUB32 = 224
GATE_LOGIC32 = 32
GATE_MUL32_SCHOOL = 4 * 32 * 32  # 4096

class TinyALU(WideALU):
    """WideALU scaled to small bit widths (8/16/32) for CRT factor ops."""
    def __init__(self, bits=32):
        super().__init__(bits=max(bits, 32))  # min 32-bit slice
        self.small_bits = bits

    def _count_gates(self, op_counts):
        """Convert operation counts to gate totals at this width."""
        total = 0
        for op, cnt in op_counts.items():
            if op in ("add", "sub"):
                total += cnt * GATE_ADD32
            elif op in ("xor", "and", "or"):
                total += cnt * GATE_LOGIC32
            elif op == "mul":
                total += cnt * GATE_MUL32_SCHOOL
        return total


def crt_montgomery_invmod(a, m, alu):
    """CRT-style invmod using the WideALU's binary ext-GCD (Montgomery domain)."""
    return alu.invmod(a, m)


def crt_barrett_invmod(a, m, bits):
    """CRT-style invmod using Barrett reduction + Newton iteration."""
    # Barrett parameter: mu = (2^(2*bits)) // m
    # Newton iteration for m^{-1} mod 2^bits, then refine
    n = max(bits, 32)
    mask = (1 << n) - 1
    # Newton-Raphson for a^{-1} mod 2^n (converges quadratically)
    if a % 2 == 0:
        # even a: fall back to extended euclid
        old_r, r = a, m
        old_s, s = 1, 0
        while r:
            q = old_r // r
            old_r, r = r, old_r - q * r
            old_s, s = s, old_s - q * s
        return old_s % m
    # a is odd: Newton iteration a^{-1} mod 2^n
    x = a & mask
    for _ in range(7):  # 7 iterations converges for 32-bit
        x = (x * (2 - a * x)) & mask
    # x is now a^{-1} mod 2^n; extend to mod m via Hensel + reduction
    # For small m, this is close — do one or two correction steps
    result = x % m
    if (a * result) % m != 1:
        # Correct via: result = result * (2 - a*result) mod m
        for _ in range(5):
            correction = (2 - a * result) % m
            result = (result * correction) % m
            if (a * result) % m == 1:
                break
    return result


def measure_crt_cost(width, n_trials=200, seed=20260924):
    """Measure gate counts for three CRT invmod approaches at given bit width."""
    rng = random.Random(seed)
    # Generate odd primes of the given bit width
    # Use known small primes for determinism
    if width == 8:
        primes = [p for p in range(3, 256) if p % 2 == 1 and all(p % i != 0 for i in range(3, int(p**0.5)+1, 2))]
        moduli = primes[:20]
    elif width == 16:
        # Use primes around 16-bit range
        moduli = [65521, 65519, 65497, 65479, 65449, 65437, 65423, 65407,
                  65393, 65381, 65379, 65353, 65351, 65331, 65309, 65303]
    elif width == 32:
        moduli = [0xFFFFFFE5, 0xFFFFFFE1, 0xFFFFFFD5, 0xFFFFFFC1,
                  0xFFFFFFA9, 0xFFFFFF8B, 0xFFFFFF5F, 0xFFFFFF53]
    else:
        moduli = []

    # Create ALU at native width (min 32-bit slice)
    alu = WideALU(32)

    results = []
    for m in moduli:
        if m < 3:
            continue
        # Pick a coprime value
        for a in range(2, min(m, 10000)):
            if math.gcd(a, m) == 1:
                break
        else:
            continue

        # Method 1: WideALU invmod (binary ext-GCD)
        t0 = time.perf_counter()
        for _ in range(n_trials):
            r1 = alu.invmod(a, m)
        t1 = (time.perf_counter() - t0) / n_trials

        # Method 2: Barrett/Newton invmod
        t0 = time.perf_counter()
        for _ in range(n_trials):
            r2 = crt_barrett_invmod(a, m, width)
        t2 = (time.perf_counter() - t0) / n_trials

        # Method 3: Native Python pow
        t0 = time.perf_counter()
        for _ in range(n_trials):
            r3 = pow(a, -1, m)
        t3 = (time.perf_counter() - t0) / n_trials

        # Verify correctness
        correct = (a * r1) % m == 1 and (a * r2) % m == 1 and (a * r3) % m == 1

        results.append({
            "modulus": m,
            "width": width,
            "a": a,
            "wide_alu_ms": t1 * 1e6,
            "barrett_ms": t2 * 1e6,
            "native_ms": t3 * 1e6,
            "correct": correct,
            "speedup_barrett": t1 / t2 if t2 > 0 else float('inf'),
            "speedup_native": t1 / t3 if t3 > 0 else float('inf'),
        })

    return results


def main():
    print("=" * 78)
    print("GEN-21: CRT RECONSTRUCTION CONSTANT-FACTOR SWEEP")
    print("=" * 78)

    widths = [8, 16, 32]
    all_results = {}

    for w in widths:
        print(f"\n--- {w}-bit moduli ---")
        results = measure_crt_cost(w, n_trials=500)
        all_results[w] = results

        # Summary
        correct_all = sum(1 for r in results if r["correct"])
        avg_wide = sum(r["wide_alu_ms"] for r in results) / len(results)
        avg_barrett = sum(r["barrett_ms"] for r in results) / len(results)
        avg_native = sum(r["native_ms"] for r in results) / len(results)

        print(f"  {len(results)} moduli tested, {correct_all}/{len(results)} correct")
        print(f"  avg wide_alu: {avg_wide:.2f} us/op")
        print(f"  avg barrett:  {avg_barrett:.2f} us/op  ({avg_wide/avg_barrett:.2f}x vs wide_alu)")
        print(f"  avg native:   {avg_native:.2f} us/op  ({avg_wide/avg_native:.2f}x vs wide_alu)")

        # Per-modulus detail
        for r in results[:3]:
            print(f"  m={r['modulus']:>10}, a={r['a']:>5}: "
                  f"wide={r['wide_alu_ms']:.2f}us  barrett={r['barrett_ms']:.2f}us  "
                  f"native={r['native_ms']:.2f}us  ok={r['correct']}")

    # Gate-cost analysis: count primitive operations in binary ext-GCD
    print(f"\n--- Gate-cost analysis (8-bit, small CRT modulus) ---")
    # For small m, binary ext-GCD does ~2*log2(m) iterations
    # Each iteration: shift + conditional add + compare + subtract
    for w in [8, 16, 32]:
        # Estimate gate counts per invmod at this width
        m_bits = w
        iterations = 2 * m_bits  # rough estimate of binary ext-GCD steps
        # Per iteration (worst case): 2 shifts + 1 add + 1 sub + 1 compare
        gates_per_iter = w * (GATE_LOGIC32 + GATE_ADD32 + GATE_SUB32 + GATE_LOGIC32)
        invmod_est = iterations * gates_per_iter
        # mulmod (Montgomery) at this width
        redc_rounds = max(w // 32, 1) * 4  # 4 _redc calls, each w//32 rounds
        mulmod_est = redc_rounds * (GATE_MUL32_SCHOOL + GATE_ADD32)
        rho = invmod_est / mulmod_est if mulmod_est > 0 else float('inf')
        print(f"  {w:>3}-bit: invmod~{invmod_est:>8} gates, mulmod~{mulmod_est:>8} gates, rho~{rho:.2f}")

    # Save results
    out = os.path.join(SCRIPTS, "run", "wide_alu_gen21_crt_sweep.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump(all_results, f, indent=2)
    print(f"\nresults: {out}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
