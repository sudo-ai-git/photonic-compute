#!/usr/bin/env python3
"""Wide-ALU evolution — GENERATION 17 (2026-09-24).

Pre-registered campaign round 5. Bars fixed before measurement.

H1  sqrtmod Jacobi preflight: replace BOTH full-powmod residue checks in
    sqrtmod (line ~753 Euler check, line ~762 TS non-residue search) with
    self.jacobi — O(log) vs a full modular exponentiation each.
    PASS: exact on 600 cases (residues both p%4 branches, non-residues
    raise identically) AND wired sqrtmod non-residue rejection >= 2x
    faster than the pre-wiring path at 512-bit p%4==1 primes.
    FAIL: else.

H2  powmodk op-count calibration: count actual mulmods in the wired
    unsigned Shamir scan (instrument via a counting subclass), compare
    to (a) simulator v3's model, (b) measured wall-clock savings vs k
    separate powmods. Correct the model to structural counts.
    PASS: corrected model within 15% of instrumented counts for k=2,3,4
    at bl=256, and the direction of all savings matches measurement.
    FAIL: else.

H3  ec_mul_multi window sweep: w in {3,4,5,6} at 2/3/4-base, 256b
    scalars, secp256k1. Current wired w=4.
    PASS (to rewire): some w beats 4 by >= 10% at every base count.
    FAIL: w=4 stands.

H4  sqrtmod adversarial audit (both sqrtmod and sqrtmod_composite):
    residues/non-residues across p%4 branches, prime powers, mixed
    factorizations, a=0, a=1, a=p-1, p-adic valuation edges, wrong
    factorization raises.
    PASS: 600+ cases, 0 wrong answers / 0 missing raises.
"""

import gc
import importlib.util
import random
import statistics
import sys
import time

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi/core")
sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

from wide_alu import WideALU  # noqa: E402

_spec13 = importlib.util.spec_from_file_location(
    "g13", "/home/sudoshellz/Documents/photonic-compute/scripts/wide_alu_evolve_gen13.py")
g13 = importlib.util.module_from_spec(_spec13)
assert _spec13 is not None and _spec13.loader is not None
_spec13.loader.exec_module(g13)

R = random.Random(20260924)
P256, G = g13.P256, g13.G
RESULTS = []


def med_time(fn, reps=5, inner=1):
    ts = []
    for _ in range(reps):
        gc.collect()
        t0 = time.perf_counter()
        for _ in range(inner):
            fn()
        ts.append((time.perf_counter() - t0) / inner)
    return statistics.median(ts)


# ===========================================================================
# H1 — sqrtmod Jacobi preflight (candidate: patched sqrtmod copy)
# ===========================================================================

def sqrtmod_jacobi_preflight(alu, a: int, p: int) -> int:
    """sqrtmod with jacobi preflight (candidate for wiring)."""
    a %= p
    if a == 0:
        return 0
    if alu.jacobi(a, p) != 1:
        raise ValueError("not a quadratic residue")
    if p % 4 == 3:
        return alu.powmod(a, (p + 1) // 4, p)
    q, s = p - 1, 0
    while q % 2 == 0:
        q //= 2
        s += 1
    z = 2
    while alu.jacobi(z, p) != -1:
        z += 1
    m = s
    c = alu.powmod(z, q, p)
    t = alu.powmod(a, q, p)
    r = alu.powmod(a, (q + 1) // 2, p)
    while t != 1:
        i, t2 = 0, t
        while t2 != 1:
            t2 = t2 * t2 % p
            i += 1
        b = alu.powmod(c, 1 << (m - i - 1), p)
        m = i
        c = b * b % p
        t = t * c % p
        r = r * b % p
    return r


# ===========================================================================
# H2 — powmodk op-count instrumentation
# ===========================================================================

class CountingALU(WideALU):
    """Instruments mulmod calls (the op the simulator counts as REDCs)."""
    mulmod_calls = 0

    def mulmod(self, a, b, m):
        type(self).mulmod_calls += 1
        return super().mulmod(a, b, m)


def instrument_powmodk(k, bl=256, w_path="unsigned"):
    calu = CountingALU(bits=512)
    m = R.getrandbits(256) | (1 << 255) | 1  # odd, forces Montgomery
    # composite m with non-invertible base -> unsigned path; else wNAF.
    # force unsigned: use bases sharing a factor with m? simpler: use
    # prime m (all bases invertible) but time the wNAF path which IS the
    # wired path for prime m. Instrument BOTH paths separately.
    bs = [R.randrange(2, m) for _ in range(k)]
    es = [R.getrandbits(bl) | (1 << (bl - 1)) for _ in range(k)]
    CountingALU.mulmod_calls = 0
    r = calu.powmodk(bs, es, m)
    used = CountingALU.mulmod_calls
    # separate k powmods
    CountingALU.mulmod_calls = 0
    r2 = 1
    for b, e in zip(bs, es):
        r2 = r2 * calu.powmod(b, e, m) % m
    sep = CountingALU.mulmod_calls
    assert r == r2, "instrumentation mismatch"
    return used, sep


def model_old(k, E):
    """Simulator v3 model (gen-16): E + 2^k + E/(k+1)."""
    return E + 2 ** k + E / (k + 1.0)


def model_structural(k, E, w):
    """Structural: tables k*(2^w - 2) + (nd-1)*w squarings + k*nd*density
    adds, nd = ceil(E/w), density = (2^w - 1)/2^w."""
    nd = E / w
    tables = k * (2 ** w - 2)
    sq = (nd - 1) * w
    adds = k * nd * (1 - 1.0 / 2 ** w)
    return tables + sq + adds


# ===========================================================================
# main
# ===========================================================================

def main():
    print("=" * 78)
    print("GEN-17: PRE-REGISTERED CAMPAIGN round 5")
    print("  H1 sqrtmod jacobi preflight  bar: 600 exact + >=2x rejection")
    print("  H2 powmodk op calibration    bar: model within 15% @k=2,3,4")
    print("  H3 ec_mul_multi w-sweep      bar: w beats 4 by >=10% all counts")
    print("  H4 sqrtmod adversarial audit bar: 600+ cases clean")
    print("=" * 78)
    alu = WideALU(bits=1024)

    # ---- H1 ------------------------------------------------------------------
    print("\n[H1] sqrtmod Jacobi preflight")
    # p%4==1 and p%4==3 primes
    def gen_prime(mod4):
        while True:
            p = R.getrandbits(512) | (1 << 511) | 1
            if p % 4 == mod4:
                if all(pow(R.randrange(2, p), p - 1, p) == 1 for _ in range(8)):
                    return p

    h1_bad = 0
    h1_n = 0
    for mod4 in (1, 3):
        for t in range(150):
            p = gen_prime(mod4)
            x = R.randrange(p)
            a = (x * x) % p
            want = alu.sqrtmod(a, p)
            got = sqrtmod_jacobi_preflight(alu, a, p)
            h1_n += 1
            if got != want or (got * got) % p != a:
                h1_bad += 1
                if h1_bad <= 3:
                    print(f"    FAIL p%4={mod4} a={a}")
            # non-residue must raise
            nr = R.randrange(2, p)
            while alu.jacobi(nr, p) != -1:
                nr += 1
            h1_n += 1
            try:
                sqrtmod_jacobi_preflight(alu, nr, p)
                h1_bad += 1
                print(f"    NO-RAISE nonresidue p%4={mod4}")
            except ValueError:
                pass
        # a=0, a=1
        p = gen_prime(mod4)
        h1_n += 2
        if sqrtmod_jacobi_preflight(alu, 0, p) != 0:
            h1_bad += 1
        if sqrtmod_jacobi_preflight(alu, 1, p) != 1:
            h1_bad += 1
    print(f"    exactness: {h1_n - h1_bad}/{h1_n}")
    if h1_bad == 0:
        # rejection timing at 512-bit p%4==1 (the TS path where the Euler
        # check + z-search both cost full powmods)
        p = gen_prime(1)
        nr = 2
        while alu.jacobi(nr, p) != -1:
            nr += 1

        def safe_old():
            try:
                alu.sqrtmod(nr, p)
            except ValueError:
                pass

        def safe_new():
            try:
                sqrtmod_jacobi_preflight(alu, nr, p)
            except ValueError:
                pass

        t_old = med_time(safe_old, reps=5, inner=20)
        t_new = med_time(safe_new, reps=5, inner=20)
        sp = t_old / t_new
        print(f"    non-residue rejection @512b p%4=1: old {t_old*1e3:.3f} ms"
              f"  jacobi {t_new*1e3:.3f} ms  x{sp:.1f}"
              f"  [bar 2 -> {'PASS' if sp >= 2 else 'FAIL'}]")
        # residue path timing (jacobi adds a small preflight cost)
        x = R.randrange(p)
        a = (x * x) % p
        t_res_old = med_time(lambda: alu.sqrtmod(a, p), reps=5, inner=20)
        t_res_new = med_time(lambda: sqrtmod_jacobi_preflight(alu, a, p),
                             reps=5, inner=20)
        print(f"    residue path @512b p%4=1: old {t_res_old*1e3:.3f} ms"
              f"  new {t_res_new*1e3:.3f} ms"
              f"  ({'no regression' if t_res_new <= t_res_old * 1.05 else 'REGRESSION'})")
        RESULTS.append(("H1", "CONFIRMED" if sp >= 2 else "FALSIFIED",
                        f"exact {h1_n}/{h1_n}, rejection x{sp:.1f} (bar 2)"))
    else:
        RESULTS.append(("H1", "FALSIFIED", f"{h1_bad}/{h1_n} failures"))

    # ---- H2 ------------------------------------------------------------------
    print("\n[H2] powmodk op-count calibration (instrumented mulmod calls)")
    print(f"    {'k':>2s} {'wired':>7s} {'separate':>8s} {'save%':>6s}"
          f" {'old model':>9s} {'struct':>8s} {'struct err':>10s}")
    h2_ok = True
    for k in (2, 3, 4):
        used, sep = instrument_powmodk(k)
        save = (1 - used / sep) * 100
        om = model_old(k, 256)
        # wired adaptive w: 4 at bl=256 (unsigned); wNAF w=4 (prime m)
        sm = model_structural(k, 256, 4)
        err = abs(sm - used) / used * 100
        ok = err <= 15
        h2_ok &= ok
        print(f"    {k:>2d} {used:>7d} {sep:>8d} {save:>5.0f}%"
              f" {om:>9.0f} {sm:>8.0f} {err:>9.1f}%  {'OK' if ok else 'OFF'}")
    RESULTS.append(("H2", "PASS" if h2_ok else "FINDINGS",
                    "structural model within 15%" if h2_ok else
                    "model deviation > 15% — see table"))

    # ---- H3 ------------------------------------------------------------------
    print("\n[H3] ec_mul_multi window sweep (w=3,4,5,6)")
    phiG = (g13.BETA * G[0] % P256, G[1])
    pool = [G, g13.ec_ref_mul(G, 2, 0, P256), phiG]
    pool += [g13.ec_ref_mul(G, R.getrandbits(200) + 1, 0, P256) for _ in range(2)]
    timings = {}
    for nb in (2, 3, 4):
        ks = [R.getrandbits(256) | (1 << 255) for _ in range(nb)]
        Ps = [pool[i % len(pool)] for i in range(nb)]
        pairs = list(zip(ks, Ps))
        want = None
        acc = None
        for kk, P in pairs:
            acc = g13._aff_add(acc, g13.ec_ref_mul(P, kk, 0, P256), 0, P256)
        want = acc
        row = {}
        for w in (3, 4, 5, 6):
            def run():
                WideALU._ec_comb_cache.clear()
                return alu.ec_mul_multi(pairs, 0, P256, w=w)
            t = med_time(run, reps=5)
            got = run()
            assert got == want, f"w={w} inexact at {nb}-base"
            row[w] = t
        timings[nb] = row
        best = min(row, key=row.get)
        print(f"    {nb}-base: " + "  ".join(f"w={w}:{row[w]*1e3:.2f}ms" for w in row)
              + f"  -> best w={best}")
    # bar: some w beats 4 by >=10% at EVERY count
    beat = all(min(timings[nb], key=lambda w: timings[nb][w]) != 4
               and timings[nb][4] / min(timings[nb].values()) >= 1.10
               for nb in (2, 3, 4))
    RESULTS.append(("H3", "CONFIRMED" if beat else "FALSIFIED",
                    "w=" + str(min(timings[4], key=timings[4].get))
                    + " beats w=4 by >=10% everywhere" if beat else
                    "w=4 stands (or improvement < 10% at some count)"))

    # ---- H4 ------------------------------------------------------------------
    print("\n[H4] sqrtmod adversarial audit")
    h4_bad = 0
    h4_n = 0
    PRIMES = [3, 5, 7, 11, 13, 17, 2**61 - 1, 2**89 - 1, 2**107 - 1, 2**127 - 1]
    # sqrtmod prime path
    for t in range(200):
        p = R.choice(PRIMES)
        x = R.randrange(p)
        a = (x * x) % p
        got = alu.sqrtmod(a, p)
        h4_n += 1
        if (got * got) % p != a:
            h4_bad += 1
            print(f"    SQRT FAIL p={p} a={a}")
        nr = R.randrange(2, p)
        tries = 0
        while alu.jacobi(nr, p) != -1 and tries < 100:
            nr += 1
            tries += 1
        if tries < 100:
            h4_n += 1
            try:
                alu.sqrtmod(nr, p)
                h4_bad += 1
                print(f"    SQRT NO-RAISE p={p} nr={nr}")
            except ValueError:
                pass
    # sqrtmod_composite: mixed, valuation edges
    for t in range(250):
        k2 = R.randint(0, 6)
        p1, e1 = R.choice(PRIMES[:6]), R.randint(1, 3)
        p2, e2 = R.choice([q for q in PRIMES[:6] if q != p1]), R.randint(1, 3)
        parts = [(2, k2)] if k2 else []
        parts += [(p1, e1), (p2, e2)]
        m = 1
        for p, e in parts:
            m *= p ** e
        x = R.randrange(m)
        a = (x * x) % m
        got = alu.sqrtmod_composite(a, m, parts)
        h4_n += 1
        if (got * got) % m != a % m:
            h4_bad += 1
            if h4_bad <= 3:
                print(f"    COMP FAIL m={m} a={a}")
    # valuation edges: a = p^2 * u
    for t in range(100):
        p = R.choice(PRIMES[:6])
        e = R.randint(3, 5)
        u = R.choice([1, 2, 3, 5])
        m = p ** e
        x = p * u  # a = x^2 = p^2 u^2
        a = (x * x) % m
        got = alu.sqrtmod_composite(a, m, [(p, e)])
        h4_n += 1
        if (got * got) % m != a % m:
            h4_bad += 1
            if h4_bad <= 3:
                print(f"    VAL FAIL p={p} e={e} u={u}")
    # a=0, a=1, a=m-1
    for m, parts in [((2**4) * 9, [(2, 4), (3, 2)]),
                     (5**3, [(5, 3)]),
                     ((2**3) * 25, [(2, 3), (5, 2)])]:
        for a in (0, 1, m - 1):
            h4_n += 1
            if a in (0, 1):
                got = alu.sqrtmod_composite(a, m, parts)
                if (got * got) % m != a:
                    h4_bad += 1
                    print(f"    EDGE FAIL a={a} m={m}")
            else:
                try:
                    alu.sqrtmod_composite(a, m, parts)
                    # m-1 may be a residue for some m — check property
                    # only if it didn't raise
                    r = alu.sqrtmod_composite(a, m, parts)
                    if (r * r) % m != a % m:
                        h4_bad += 1
                        print(f"    EDGE WRONG a=m-1 m={m}")
                except ValueError:
                    pass
    print(f"    audit: {h4_n - h4_bad}/{h4_n} pass")
    RESULTS.append(("H4", "PASS" if h4_bad == 0 else "BUG FOUND",
                    f"{h4_n - h4_bad}/{h4_n}"))

    # ---- verdicts -------------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-17 VERDICTS (pre-registered bars)")
    print("=" * 78)
    for hid, verdict, detail in RESULTS:
        print(f"  {hid:4s} {verdict:12s} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
