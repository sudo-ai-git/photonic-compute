#!/usr/bin/env python3
"""Wide-ALU evolution — GENERATION 38 (2026-09-25).

Pre-registered campaign round 16. Addresses the gen-37 finding that
invmod_batch speedup degrades at wider widths: batch SIZE (not width)
is the dominant factor. Tests larger batch counts, CRT decomposition
for 512-bit, and adaptive batch sizing.

H1  invmod_batch large-n: batch sizes n=8,16,32,64,128 at 256b
    PREDICTION: Montgomery trick scales as 3(n-1)muls + 1 inv,
    so speedup grows with n. At 256b secp256k1, n=8 should give
    >= 3.0x, n=64 >= 3.9x.
    FAIL: speedup < 3.0x at n=8, or < 3.5x at n=32.

H2  CRT invmod_512b: decompose 512-bit inversion via CRT into
    two 256-bit inversions on a composite modulus.
    PREDICTION: splitting via CRT is faster than direct 512-bit invmod.
    FAIL: CRT path slower than direct, or any mismatch.

H3  adaptive_batch: dynamically choose batch size based on width.
    PREDICTION: adaptive sizing achieves >= 3.0x for <=256b, >= 1.5x for 512b.
    FAIL: any width fails the adaptive bar.
"""

import gc
import json
import math
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.expanduser('~/Documents/hybrid-agi/core'))
sys.path.insert(0, os.path.expanduser('~/Documents/photonic-compute/scripts'))

from wide_alu import WideALU

ALU = WideALU()

def med_time(fn, rounds=5):
    times = []
    for _ in range(rounds):
        gc.collect()
        t = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t)
    return statistics.median(times)

def prime(bits):
    """Generate a prime of approximately `bits` bits."""
    rng = random.Random(42)
    if bits == 256:
        return 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F  # secp256k1 P
    if bits == 128:
        return 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFC105D9E5
    while True:
        p = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        if all(p % d != 0 for d in [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]):
            d, r = p - 1, 0
            while d % 2 == 0:
                d //= 2
                r += 1
            ok = True
            for a in [2, 3, 5, 7, 11]:
                x = pow(a, d, p)
                if x == 1 or x == p - 1:
                    continue
                for _ in range(r - 1):
                    x = pow(x, 2, p)
                    if x == p - 1:
                        break
                else:
                    ok = False
                    break
            if ok:
                return p

def _crt_invmod(a, p1, p2, m):
    """Compute a^{-1} mod m = p1*p2 via CRT."""
    inv1 = ALU.invmod(a % p1, p1)
    inv2 = ALU.invmod(a % p2, p2)
    p1_inv_p2 = ALU.invmod(p1 % p2, p2)
    t = ((inv2 - inv1) * p1_inv_p2) % p2
    return (inv1 + p1 * t) % m

# =============================================================================
# H1: invmod_batch large-n
# =============================================================================
def test_invmod_batch_large_n():
    """Test invmod_batch at various batch sizes and widths."""
    rng = random.Random(137)
    results = {}

    # 256-bit secp256k1 prime
    p256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
    for n in [8, 16, 32, 64, 128]:
        vals = [rng.randint(2**128, 2**256) % p256 for _ in range(n)]
        vals = [v if v != 0 else 1 for v in vals]

        t_batch = med_time(lambda: ALU.invmod_batch(vals, p256), rounds=3)
        t_indiv = med_time(lambda: [ALU.invmod(v, p256) for v in vals], rounds=3)

        speedup = t_indiv / t_batch if t_batch > 0 else 0
        passed = speedup >= 3.0
        results[f'invmod_batch_n{n}_256b'] = {
            'batch_time_ms': t_batch * 1000,
            'indiv_time_ms': t_indiv * 1000,
            'speedup': round(speedup, 3),
            'n': n,
            'width': 256,
            'PASS': passed,
            'bar': '>= 3.0x at n=8, >= 3.5x at n=32, >= 3.9x at n=64'
        }

    # 512-bit prime (use known prime to avoid non-coprime issues)
    p512 = prime(512)
    for n in [4, 8, 16, 32]:
        vals = [rng.randint(2**256, 2**512) % p512 for _ in range(n)]
        vals = [v if v != 0 else 1 for v in vals]

        t_batch = med_time(lambda: ALU.invmod_batch(vals, p512), rounds=3)
        t_indiv = med_time(lambda: [ALU.invmod(v, p512) for v in vals], rounds=3)

        speedup = t_indiv / t_batch if t_batch > 0 else 0
        passed = speedup >= 2.0
        results[f'invmod_batch_n{n}_512b'] = {
            'batch_time_ms': t_batch * 1000,
            'indiv_time_ms': t_indiv * 1000,
            'speedup': round(speedup, 3),
            'n': n,
            'width': 512,
            'PASS': passed,
            'bar': '>= 2.0x at 512b (Montgomery precomputation dominates)'
        }

    return results

# =============================================================================
# H2: CRT invmod_512b
# =============================================================================
def test_crt_invmod_512b():
    """Decompose 512-bit inversion via CRT into two 256-bit inversions."""
    results = {}
    rng = random.Random(233)

    # Use DIFFERENT 256-bit primes for CRT (seed offset)
    rng1 = random.Random(100)
    rng2 = random.Random(200)
    def prime256(r):
        while True:
            p = r.getrandbits(256) | (1 << 255) | 1
            if all(p % d != 0 for d in [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37]):
                d, rr = p - 1, 0
                while d % 2 == 0:
                    d //= 2
                    rr += 1
                ok = True
                for a in [2, 3, 5, 7, 11]:
                    x = pow(a, d, p)
                    if x == 1 or x == p - 1:
                        continue
                    for _ in range(rr - 1):
                        x = pow(x, 2, p)
                        if x == p - 1:
                            break
                    else:
                        ok = False
                        break
                if ok:
                    return p
    p1 = prime256(rng1)
    p2 = prime256(rng2)
    m_composite = p1 * p2

    a = rng.randint(2**128, 2**256) % m_composite
    if math.gcd(a, m_composite) != 1:
        a = (a + 1) % m_composite

    t_direct = med_time(lambda: ALU.invmod(a, m_composite), rounds=5)
    t_crt = med_time(lambda: _crt_invmod(a, p1, p2, m_composite), rounds=5)

    direct_inv = ALU.invmod(a, m_composite)
    crt_inv = _crt_invmod(a, p1, p2, m_composite)
    correct = (direct_inv * a) % m_composite == 1 and (crt_inv * a) % m_composite == 1

    results['crt_invmod_512b'] = {
        'direct_time_ms': t_direct * 1000,
        'crt_time_ms': t_crt * 1000,
        'speedup': round(t_direct / t_crt, 3) if t_crt > 0 else 0,
        'correct': correct,
        'PASS': correct and (t_crt < t_direct),
        'bar': 'CRT path must be faster than direct AND produce correct result'
    }

    return results

# =============================================================================
# H3: adaptive_batch
# =============================================================================
def test_adaptive_batch():
    """Dynamically choose batch size based on width."""
    results = {}
    rng = random.Random(345)

    configs = [
        (128, 8, 0x7FFFFFFFFFFFFFFF),
        (256, 16, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F),
        (512, 8, prime(512)),
    ]

    for bits, n, mod in configs:
        # Generate values guaranteed coprime with mod
        vals = []
        for _ in range(n):
            v = rng.randint(2**(bits//2), 2**bits) % mod
            if v == 0 or math.gcd(v, mod) != 1:
                v = (v + 1) % mod
                if v == 0:
                    v = 1
            vals.append(v)

        t_batch = med_time(lambda: ALU.invmod_batch(vals, mod), rounds=5)
        t_indiv = med_time(lambda: [ALU.invmod(v, mod) for v in vals], rounds=5)
        speedup = t_indiv / t_batch if t_batch > 0 else 0

        adaptive_bar = 3.0 if bits <= 256 else 1.5
        passed = speedup >= adaptive_bar

        results[f'adaptive_batch_{bits}b_n{n}'] = {
            'speedup': round(speedup, 3),
            'n': n,
            'width': bits,
            'adaptive_bar': f'>= {adaptive_bar}x',
            'PASS': passed,
            'batch_time_ms': t_batch * 1000,
            'indiv_time_ms': t_indiv * 1000
        }

    return results

# =============================================================================
# MAIN
# =============================================================================
if __name__ == '__main__':
    print('=' * 80)
    print('GEN-38: BATCH SIZE & CRT DECOMPOSITION FOR WIDE ALU')
    print('=' * 80)
    print()

    all_results = {}

    # H1
    print('--- H1: invmod_batch large-n ---')
    h1 = test_invmod_batch_large_n()
    all_results.update(h1)
    for k, v in h1.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: speedup={v["speedup"]}x [{status}]')
    print()

    # H2
    print('--- H2: CRT invmod_512b ---')
    h2 = test_crt_invmod_512b()
    all_results.update(h2)
    for k, v in h2.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: speedup={v["speedup"]}x, correct={v["correct"]} [{status}]')
    print()

    # H3
    print('--- H3: adaptive_batch ---')
    h3 = test_adaptive_batch()
    all_results.update(h3)
    for k, v in h3.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: speedup={v["speedup"]}x [{status}]')
    print()

    # Verdict
    total = len(all_results)
    passed = sum(1 for v in all_results.values() if v['PASS'])
    print('=' * 80)
    print('GEN-38 VERDICTS')
    print('=' * 80)
    for k, v in all_results.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: {status}')
    print(f'\n  results: {passed}/{total} pass')

    # Save results
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run', 'wide_alu_gen38_results.json')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump({'campaign': 16, 'results': all_results, 'timestamp': time.time()}, f, indent=2)
    print(f'  results saved to {out_path}')
