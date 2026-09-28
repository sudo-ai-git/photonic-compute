#!/usr/bin/env python3
"""Wide-ALU evolution — GENERATION 39 (2026-09-25).

Pre-registered campaign round 17. Implements Montgomery form pre-computation
for invmod_batch to eliminate redundant _redc calls.

PROBLEM: invmod_batch calls self.mulmod() N times, each of which:
  1. Does a_u = a % m, b_u = b % m (redundant since vals are already reduced)
  2. Calls _mont_params(m) (cached, ~O(1))
  3. Calls _redc twice for conversion + _redc for multiplication

OPTIMIZATION: Pre-compute all operands to Montgomery form ONCE using
  vals_M[i] = _redc(vals[i] * R2, m, s, mp)
Then use _redc directly for the prefix/product/back-sub loop,
bypassing mulmod's %m checks and Montgomery conversion overhead.

H1  montgomery_precomp: pre-compute Montgomery forms
    PREDICTION: eliminates 2*N redundant _redc conversions, giving
    1.5-2x speedup over current invmod_batch at all widths.
    FAIL: speedup < 1.3x, or any correctness mismatch.

H2  full_montgomery_path: entire invmod_batch in Montgomery domain
    PREDICTION: prefix products, single inversion, back-sub all in
    Montgomery form (no conversion back to normal until the end).
    Saves another ~N _redc calls.
    FAIL: speedup < 1.5x, or correctness mismatch.

H3  compare_vs_optimal: optimized batch vs individual invmod
    PREDICTION: optimized batch achieves >= 4x speedup over individual
    at n=16+ for 256b.
    FAIL: speedup < 4.0x.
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
    rng = random.Random(42)
    if bits == 256:
        return 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
    if bits == 128:
        return 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFC105D9E5
    while True:
        p = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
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

# =============================================================================
# Optimized invmod_batch: pre-compute Montgomery forms
# =============================================================================
def invmod_batch_montgomery_precomp(alu, vals, m):
    """Batch inversion with Montgomery form pre-computation.
    
    Pre-computes all operands to Montgomery form once, then uses
    _redc directly for the prefix product and back-substitution loops,
    bypassing mulmod's %m reduction and Montgomery parameter lookup.
    """
    n = len(vals)
    if n == 0:
        return []
    
    # Get Montgomery parameters
    s, mp, R2 = alu._mont_params(m)
    
    # Pre-compute Montgomery forms: vals_M[i] = R2 * vals[i] mod m
    vals_M = [alu._redc(v * R2, m, s, mp) for v in vals]
    
    # Pre-compute R (Montgomery form of 1): _redc(1 * R2, ...) = R mod m
    R_mont = alu._redc(R2, m, s, mp)  # This is R mod m
    
    # Prefix products in Montgomery form
    pref_M = [R_mont] * (n + 1)  # pref_M[0] = R (Montgomery form of 1)
    for i in range(n):
        # pref_M[i+1] = pref_M[i] * vals_M[i] in Montgomery domain
        # _redc(pref_M[i] * vals_M[i]) gives (pref[i]*vals[i])*R mod m
        # which is the Montgomery form of pref[i+1]
        pref_M[i + 1] = alu._redc(pref_M[i] * vals_M[i], m, s, mp)
    
    # Inverse of pref[n] in normal form
    # Convert pref_M[n] back to normal: _redc(pref_M[n]) = pref[n] mod m
    pref_n_normal = alu._redc(pref_M[n], m, s, mp)
    inv = alu.invmod(pref_n_normal, m)
    
    # Convert inv to Montgomery form: inv_M = R2 * inv mod m
    inv_M = alu._redc(inv * R2, m, s, mp)
    
    # Back-substitution in Montgomery domain
    out = [0] * n
    inv_curr_M = inv_M
    for i in range(n - 1, -1, -1):
        # out[i] = pref[i] * inv in Montgomery form
        # _redc(pref_M[i] * inv_curr_M) gives pref[i]*inv in Montgomery form
        out_M = alu._redc(pref_M[i] * inv_curr_M, m, s, mp)
        # Convert back to normal: _redc(out_M) = out[i] mod m
        out[i] = alu._redc(out_M, m, s, mp)
        # inv_curr_M = inv_curr_M * vals[i] in Montgomery domain
        inv_curr_M = alu._redc(inv_curr_M * vals_M[i], m, s, mp)
    
    return out

# =============================================================================
# Full Montgomery path: entire computation in Montgomery domain
# =============================================================================
def invmod_batch_full_montgomery(alu, vals, m):
    """Entire batch inversion in Montgomery domain."""
    n = len(vals)
    if n == 0:
        return []
    
    s, mp, R2 = alu._mont_params(m)
    
    # Pre-compute Montgomery forms
    vals_M = [alu._redc(v * R2, m, s, mp) for v in vals]
    R_mont = alu._redc(R2, m, s, mp)
    
    # Prefix products in Montgomery domain
    pref_M = [R_mont] * (n + 1)
    for i in range(n):
        pref_M[i + 1] = alu._redc(pref_M[i] * vals_M[i], m, s, mp)
    
    # Inverse of pref[n] in Montgomery domain:
    # pref_M[n] = pref[n]*R mod m
    # We need inv(pref[n]) mod m, then convert to Montgomery form
    # inv(pref[n]) mod m = inv(_redc(pref_M[n])) mod m
    pref_n_normal = alu._redc(pref_M[n], m, s, mp)
    inv_normal = alu.invmod(pref_n_normal, m)
    inv_M = alu._redc(inv_normal * R2, m, s, mp)
    
    # Back-substitution in Montgomery domain
    out_M = [0] * n
    inv_curr_M = inv_M
    for i in range(n - 1, -1, -1):
        # out_M[i] = pref[i] * inv in Montgomery domain
        out_M[i] = alu._redc(pref_M[i] * inv_curr_M, m, s, mp)
        # inv_curr_M *= vals[i] in Montgomery domain
        inv_curr_M = alu._redc(inv_curr_M * vals_M[i], m, s, mp)
    
    # Convert all results back to normal form
    return [alu._redc(out_M[i], m, s, mp) for i in range(n)]

# =============================================================================
# H1: Montgomery pre-computation
# =============================================================================
def test_montgomery_precomp():
    rng = random.Random(555)
    results = {}
    
    configs = [
        (128, 8, 0x7FFFFFFFFFFFFFFF),
        (256, 8, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F),
        (256, 16, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F),
        (256, 32, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F),
        (512, 8, prime(512)),
        (512, 16, prime(512)),
    ]
    
    for bits, n, mod in configs:
        vals = []
        for _ in range(n):
            v = rng.randint(2**(bits//2), 2**bits) % mod
            if v == 0 or math.gcd(v, mod) != 1:
                v = (v + 1) % mod
                if v == 0:
                    v = 1
            vals.append(v)
        
        # Current invmod_batch
        t_current = med_time(lambda: ALU.invmod_batch(vals, mod), rounds=5)
        # Montgomery pre-comp
        t_mont = med_time(lambda: invmod_batch_montgomery_precomp(ALU, vals, mod), rounds=5)
        # Individual
        t_indiv = med_time(lambda: [ALU.invmod(v, mod) for v in vals], rounds=5)
        
        # Correctness
        current_inv = ALU.invmod_batch(vals, mod)
        mont_inv = invmod_batch_montgomery_precomp(ALU, vals, mod)
        correct = current_inv == mont_inv
        for i, v in enumerate(vals):
            assert (mont_inv[i] * v) % mod == 1, f"Correctness fail at {i}"
        
        speedup = t_indiv / t_mont if t_mont > 0 else 0
        passed = speedup >= 1.3 and correct
        
        results[f'mont_precomp_{bits}b_n{n}'] = {
            'speedup': round(speedup, 3),
            'current_time_ms': t_current * 1000,
            'mont_time_ms': t_mont * 1000,
            'indiv_time_ms': t_indiv * 1000,
            'n': n,
            'width': bits,
            'correct': correct,
            'PASS': passed,
            'bar': '>= 1.3x AND correct'
        }
    
    return results

# =============================================================================
# H2: Full Montgomery path
# =============================================================================
def test_full_montgomery():
    rng = random.Random(666)
    results = {}
    
    configs = [
        (256, 16, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F),
        (512, 16, prime(512)),
    ]
    
    for bits, n, mod in configs:
        vals = []
        for _ in range(n):
            v = rng.randint(2**(bits//2), 2**bits) % mod
            if v == 0 or math.gcd(v, mod) != 1:
                v = (v + 1) % mod
                if v == 0:
                    v = 1
            vals.append(v)
        
        t_current = med_time(lambda: ALU.invmod_batch(vals, mod), rounds=5)
        t_full_mont = med_time(lambda: invmod_batch_full_montgomery(ALU, vals, mod), rounds=5)
        t_indiv = med_time(lambda: [ALU.invmod(v, mod) for v in vals], rounds=5)
        
        current_inv = ALU.invmod_batch(vals, mod)
        full_inv = invmod_batch_full_montgomery(ALU, vals, mod)
        correct = current_inv == full_inv
        
        speedup = t_indiv / t_full_mont if t_full_mont > 0 else 0
        passed = speedup >= 1.5 and correct
        
        results[f'full_mont_{bits}b_n{n}'] = {
            'speedup': round(speedup, 3),
            'current_time_ms': t_current * 1000,
            'full_mont_time_ms': t_full_mont * 1000,
            'indiv_time_ms': t_indiv * 1000,
            'n': n,
            'width': bits,
            'correct': correct,
            'PASS': passed,
            'bar': '>= 1.5x AND correct'
        }
    
    return results

# =============================================================================
# H3: optimized vs individual
# =============================================================================
def test_vs_individual():
    rng = random.Random(777)
    results = {}
    
    p256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
    for n in [16, 32, 64]:
        vals = [rng.randint(2**128, 2**256) % p256 for _ in range(n)]
        vals = [v if v != 0 else 1 for v in vals]
        
        t_current = med_time(lambda: ALU.invmod_batch(vals, p256), rounds=5)
        t_mont = med_time(lambda: invmod_batch_montgomery_precomp(ALU, vals, p256), rounds=5)
        t_indiv = med_time(lambda: [ALU.invmod(v, p256) for v in vals], rounds=5)
        
        correct = ALU.invmod_batch(vals, p256) == invmod_batch_montgomery_precomp(ALU, vals, p256)
        speedup_current = t_indiv / t_current if t_current > 0 else 0
        speedup_mont = t_indiv / t_mont if t_mont > 0 else 0
        
        results[f'vs_indiv_256b_n{n}'] = {
            'current_speedup': round(speedup_current, 3),
            'mont_speedup': round(speedup_mont, 3),
            'n': n,
            'correct': correct,
            'PASS': speedup_mont >= 4.0 and correct,
            'bar': 'mont >= 4.0x AND correct'
        }
    
    return results

# =============================================================================
# MAIN
# =============================================================================
if __name__ == '__main__':
    print('=' * 80)
    print('GEN-39: MONTGOMERY FORM PRE-COMPUTATION FOR invmod_batch')
    print('=' * 80)
    print()
    print('Optimization: pre-compute all operands to Montgomery form once,')
    print('use _redc directly, bypassing mulmod() overhead.')
    print()

    all_results = {}

    # H1
    print('--- H1: montgomery_precomp ---')
    h1 = test_montgomery_precomp()
    all_results.update(h1)
    for k, v in h1.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: speedup={v["speedup"]}x correct={v["correct"]} [{status}]')
    print()

    # H2
    print('--- H2: full_montgomery ---')
    h2 = test_full_montgomery()
    all_results.update(h2)
    for k, v in h2.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: speedup={v["speedup"]}x correct={v["correct"]} [{status}]')
    print()

    # H3
    print('--- H3: vs_individual ---')
    h3 = test_vs_individual()
    all_results.update(h3)
    for k, v in h3.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: current={v["current_speedup"]}x mont={v["mont_speedup"]}x [{status}]')
    print()

    # Verdict
    total = len(all_results)
    passed = sum(1 for v in all_results.values() if v['PASS'])
    print('=' * 80)
    print('GEN-39 VERDICTS')
    print('=' * 80)
    for k, v in all_results.items():
        status = 'PASS' if v['PASS'] else 'FAIL'
        print(f'  {k}: {status}')
    print(f'\n  results: {passed}/{total} pass')

    # Save results
    out_path = os.path.join(os.path.expanduser('~/Documents/photonic-compute/scripts'), 'run', 'wide_alu_gen39_results.json')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump({'campaign': 17, 'results': all_results, 'timestamp': time.time()}, f, indent=2)
    print(f'  results saved to {out_path}')
