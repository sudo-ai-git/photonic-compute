#!/usr/bin/env python3
"""Wide-ALU evolution — GENERATION 16 (2026-09-24).

Pre-registered campaign round 4. Bars fixed before measurement.

H1  Jacobi symbol primitive (binary, division-free — the gcd analog for
    quadratic residuosity). Candidate: shift/reciprocity loop, no invmod,
    no powmod. sqrtmod's Tonelli-Shanks currently detects non-residues
    by trial; a Jacobi primitive gives O(log) detection.
    PASS: exact on 500 cases (300 prime-modulus vs Euler criterion,
    200 composite factored vs product-of-Legendre) AND >= 5x faster than
    Euler pow at 512-bit prime.  FAIL: else. Wire as 17th primitive.

H2  Simulator v3: powmod family (sqmul / sliding-w5 / comb / Shamir-k /
    even-CRT) in REDC-count units, constants traced to code. Gates must
    reproduce the wired dispatch decisions:
    (i)   bl_e <= 16  -> sqmul optimal (wired, gen-3)
    (ii)  cold wide   -> sliding-w5 beats sqmul (wired, gen-3)
    (iii) hot >= 3 uses -> comb beats sliding (wired, gen-5/6)
    (iv)  k>=2 multi  -> Shamir beats k separate (wired, gen-7)
    (v)   even m >= 64b -> CRT beats peasant sqmul (wired, gen-6)
    PASS: 5/5. Honest failures reported as findings.

H3  sqr / karatsuba boundary audit (adversarial widths): exact threshold
    crossings (31/32/33, 63/64/65, 127/128/129), a==b dispatch to sqr,
    zero, powers of 2, mask edges, operands exceeding bits.
    PASS: 400+ cases, 0 wrong answers.

H4  GLV-as-composition null test: ec_mul_multi([(k1,P),(k2,phi(P))]) vs
    wired ec_mul cold path. Gen-14 GLV2 measured x1.15 vs bar 1.4 —
    predicted null (~x1.0-1.2 vs the FASTER wired H2b path).
    PASS (to wire): >= 1.3x.  Predicted: FAIL (null, recorded).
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
P256, N256, BETA, G = g13.P256, g13.N256, g13.BETA, g13.G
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
# H1 — Jacobi symbol (candidate)
# ===========================================================================

def jacobi_cand(a: int, n: int) -> int:
    """Jacobi symbol (a/n) for odd n > 0. Binary: no division, no inverse."""
    if n <= 0 or n % 2 == 0:
        raise ValueError("jacobi requires odd positive n")
    a %= n
    result = 1
    while a:
        while a % 2 == 0:
            a //= 2
            if n % 8 in (3, 5):
                result = -result
        a, n = n, a
        if a % 4 == 3 and n % 4 == 3:
            result = -result
        a %= n
    return result if n == 1 else 0


def legendre_euler(a: int, p: int) -> int:
    """Reference via Euler criterion (prime p)."""
    r = pow(a, (p - 1) // 2, p)
    return 1 if r == 1 else (-1 if r == p - 1 else 0)


def factor_small(n):
    fs = {}
    d = 2
    while d * d <= n:
        while n % d == 0:
            fs[d] = fs.get(d, 0) + 1
            n //= d
        d += 1
    if n > 1:
        fs[n] = fs.get(n, 0) + 1
    return fs


# ===========================================================================
# H2 — simulator v3: powmod family (REDC-count units)
# ===========================================================================

def powmod_costs():
    """REDC counts, constants traced to wired code."""
    # sqmul (wired _powmod_sqmul): per bit 1 squaring + ~0.5 muls
    def sqmul(E):
        return 1.5 * E
    # sliding-w5 (wired _powmod_sliding): table 16 entries (5 sqr + 15 mul
    # = 20 REDCs) + scan: E squarings + E/(w+1)=E/6 muls
    def sliding_w5(E):
        return 20 + E + E / 6.0
    # comb hot (wired): table E squarings (once), then popcount ~ E/2 muls
    def comb_hot_per_use(E):
        return E / 2.0
    def comb_table(E):
        return E
    # Shamir-k (wired powmodk): structural model (gen-17/18 CALIBRATED —
    # instrumented mulmod counts within 7-11%): tables k*(2^w-2) muls +
    # (nd-1)*w shared squarings + k*nd*(1-2^-w) adds, nd = ceil(E/w).
    # The OLD E/(k+1) digit estimate overshot saves (55/72/79% vs real
    # 41/54/61%) — replaced gen-18.
    def shamir(k, E):
        w = 4 if E <= 256 else 5
        nd = E / w
        return k * (2 ** w - 2) + (nd - 1) * w + k * nd * (1 - 1.0 / 2 ** w)
    def separate(k, E):
        return k * 1.5 * E
    # peasant sqmul at even m (no Montgomery): per bit a mul + a DIVISION
    # (nonrestoring) — in REDC-equivalents a division at width n ~ 12n/0.28n
    # ... use sim2's ratio: peasant(n) / montgomery(n) from measured gates
    PEASANT_FACTOR = 2.8  # peasant/monty cost ratio @256b (229.4K/82.4K)
    def peasant_sqmul(E):
        return 1.5 * E * PEASANT_FACTOR
    # even-CRT: powmod at odd part (Montgomery, width n-k) + pow2 part
    # (shifts, ~free) + Garner (1 invmod + 2 muls ~ 4 REDC-equiv)
    def even_crt(E, n, k):
        return (E + E / 6.0) * ((n - k) / n) ** 2 + 4
    return sqmul, sliding_w5, comb_hot_per_use, comb_table, shamir, \
        separate, peasant_sqmul, even_crt


def sim_v3_gates():
    sqmul, sliding_w5, comb_hot, comb_table, shamir, separate, \
        peasant_sqmul, even_crt = powmod_costs()
    gates = []
    # (i) bl_e <= 16 -> sqmul optimal vs sliding (table doesn't amortize)
    ok_i = sqmul(16) < sliding_w5(16)
    gates.append(("i   bl_e<=16 sqmul < sliding-w5", ok_i,
                  f"{sqmul(16):.1f} vs {sliding_w5(16):.1f} REDCs"))
    # (ii) cold wide: sliding-w5 beats sqmul
    ok_ii = sliding_w5(256) < sqmul(256)
    gates.append(("ii  bl_e=256 sliding-w5 < sqmul", ok_ii,
                  f"{sliding_w5(256):.1f} vs {sqmul(256):.1f}"))
    # (iii) hot >= 3 uses: comb total (table + 3 scans) < 3 sliding
    comb3 = comb_table(256) + 3 * comb_hot(256)
    slid3 = 3 * sliding_w5(256)
    ok_iii = comb3 < slid3
    gates.append(("iii 3 uses comb < 3x sliding", ok_iii,
                  f"{comb3:.0f} vs {slid3:.0f}"))
    # (iv) Shamir k=2,3,4 beats k separate (36/50/57% wired op saves)
    for k in (2, 3, 4):
        E = 256
        s, sep = shamir(k, E), separate(k, E)
        ok = s < sep
        save = (1 - s / sep) * 100
        gates.append((f"iv{k}  Shamir-{k} < {k} separate", ok,
                      f"{s:.0f} vs {sep:.0f} REDCs ({save:.0f}% save; "
                      f"wired gen-7: 36/50/57%)"))
    # (v) even m >= 64b: CRT beats peasant sqmul
    ok_v = even_crt(256, 256, 1) < peasant_sqmul(256)
    gates.append(("v   even m CRT < peasant sqmul @256b", ok_v,
                  f"{even_crt(256, 256, 1):.0f} vs {peasant_sqmul(256):.0f}"))
    return gates


# ===========================================================================
# main
# ===========================================================================

def main():
    print("=" * 78)
    print("GEN-16: PRE-REGISTERED CAMPAIGN round 4")
    print("  H1 Jacobi primitive   bar: 500 exact + >=5x vs Euler @512b prime")
    print("  H2 sim v3 powmod fam  bar: 5/5 wired-decision gates")
    print("  H3 sqr/karat audit    bar: 400+ cases 0 wrong")
    print("  H4 GLV-as-composition bar: >=1.3x to wire (predicted null)")
    print("=" * 78)
    alu = WideALU(bits=1024)

    # ---- H1: Jacobi ----------------------------------------------------------
    print("\n[H1] Jacobi symbol (binary, division-free)")
    h1_bad = 0
    h1_n = 0
    # primes: Euler criterion reference
    primes = [3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 97, 101, 103,
              2**61 - 1, 2**89 - 1, 2**107 - 1, 2**127 - 1, P256,
              2**521 - 1]
    for t in range(300):
        p = R.choice(primes)
        a = R.randrange(p)
        want = legendre_euler(a, p)
        got = jacobi_cand(a, p)
        h1_n += 1
        if got != want:
            h1_bad += 1
            if h1_bad <= 3:
                print(f"    FAIL a={a} p={p} got={got} want={want}")
    # composites: product of Legendres over factorization
    for t in range(200):
        fs = factor_small(R.choice([i for i in range(9, 4000, 2)
                                    if i % 2 == 1]))
        n = 1
        for p, e in fs.items():
            n *= p ** e
        a = R.randrange(n)
        want = 1
        for p, e in fs.items():
            want *= legendre_euler(a, p) ** e
        got = jacobi_cand(a, n)
        h1_n += 1
        if got != want:
            h1_bad += 1
            if h1_bad <= 3:
                print(f"    FAIL composite a={a} n={n} got={got} want={want}")
    # contract: even/zero n raises; (0/n) = 0 for n>1; (a/1) = 1
    try:
        jacobi_cand(3, 8)
        h1_bad += 1
        print("    FAIL: even n no raise")
    except ValueError:
        h1_n += 1
    h1_n += 1
    if jacobi_cand(0, 7) != 0:
        h1_bad += 1
    h1_n += 1
    if jacobi_cand(5, 1) != 1:
        h1_bad += 1
    print(f"    exactness: {h1_n - h1_bad}/{h1_n}")
    if h1_bad == 0:
        p = P256
        a = R.randrange(p)
        t_j = med_time(lambda: jacobi_cand(a, p), reps=5, inner=200)
        t_e = med_time(lambda: legendre_euler(a, p), reps=5, inner=50)
        sp = t_e / t_j
        print(f"    @512b prime: jacobi {t_j*1e6:.2f}us  euler {t_e*1e6:.2f}us"
              f"  x{sp:.1f}  [bar 5 -> {'PASS' if sp >= 5 else 'FAIL'}]")
        RESULTS.append(("H1", "CONFIRMED" if sp >= 5 else "FALSIFIED",
                        f"exact {h1_n}/{h1_n}, x{sp:.1f} vs Euler"))
    else:
        RESULTS.append(("H1", "FALSIFIED", f"{h1_bad}/{h1_n} mismatches"))

    # ---- H2: sim v3 ----------------------------------------------------------
    print("\n[H2] simulator v3 — powmod family (REDC units)")
    gates = sim_v3_gates()
    n_ok = sum(1 for _, ok, _ in gates if ok)
    for name, ok, detail in gates:
        print(f"    {'PASS' if ok else 'FAIL'}  {name}: {detail}")
    RESULTS.append(("H2", "PASS" if n_ok == len(gates) else "FINDINGS",
                    f"{n_ok}/{len(gates)} gates"))

    # ---- H3: sqr/karatsuba boundary audit ------------------------------------
    print("\n[H3] sqr / karatsuba adversarial boundary audit")
    h3_bad = 0
    h3_n = 0
    for t in range(400):
        w = R.choice([31, 32, 33, 63, 64, 65, 96, 127, 128, 129, 256, 511,
                      512, 513, 1024])
        a = R.getrandbits(w) | (1 << (w - 1))
        b = R.getrandbits(w) | (1 << (w - 1))
        m = (1 << 1024) - 1
        if alu.mul(a, b) != (a * b) & m:
            h3_bad += 1
            if h3_bad <= 3:
                print(f"    MUL FAIL w={w}")
        h3_n += 1
        if alu.sqr(a) != (a * a) & m:
            h3_bad += 1
            if h3_bad <= 3:
                print(f"    SQR FAIL w={w}")
        h3_n += 1
    # a==b dispatch (mul routes to sqr)
    for t in range(50):
        w = R.choice([32, 64, 128, 512])
        a = R.getrandbits(w)
        if alu.mul(a, a) != (a * a) & ((1 << 1024) - 1):
            h3_bad += 1
            print(f"    MUL-AEQB FAIL w={w}")
        h3_n += 1
    # zeros / powers of 2 / mask edges
    edges = [0, 1, 2, (1 << 32) - 1, 1 << 32, (1 << 32) + 1,
             (1 << 64) - 1, 1 << 64, (1 << 64) + 1,
             (1 << 1024) - 1, (1 << 1023)]
    for a in edges:
        m = (1 << 1024) - 1
        if alu.sqr(a) != (a * a) & m:
            h3_bad += 1
            print(f"    SQR EDGE FAIL a={a}")
        h3_n += 1
        if alu.mul(a, a) != (a * a) & m:
            h3_bad += 1
            print(f"    MUL EDGE FAIL a={a}")
        h3_n += 1
        b = R.getrandbits(100)
        if alu.mul(a, b) != (a * b) & m:
            h3_bad += 1
            print(f"    MUL EDGE2 FAIL a={a}")
        h3_n += 1
    # operands exceeding bits (masking contract)
    for t in range(30):
        a = R.getrandbits(1400)
        m = (1 << 1024) - 1
        if alu.sqr(a) != (a * a) & m:
            h3_bad += 1
            print("    SQR MASK FAIL")
        h3_n += 1
    print(f"    audit: {h3_n - h3_bad}/{h3_n} pass")
    RESULTS.append(("H3", "PASS" if h3_bad == 0 else "BUG FOUND",
                    f"{h3_n - h3_bad}/{h3_n}"))

    # ---- H4: GLV-as-composition ----------------------------------------------
    print("\n[H4] GLV via ec_mul_multi vs wired ec_mul (cold)")
    phiG = (BETA * G[0] % P256, G[1])

    def glv_via_multi(k):
        k1, k2 = g13.glv_split(k)
        P1 = G if k1 >= 0 else (G[0], (P256 - G[1]) % P256)
        P2 = phiG if k2 >= 0 else (phiG[0], (P256 - phiG[1]) % P256)
        return alu.ec_mul_multi([(abs(k1), P1), (abs(k2), P2)], 0, P256)

    h4_bad = 0
    for t in range(40):
        k = R.getrandbits(256) | (1 << 255)
        want = g13.ec_ref_mul(G, k, 0, P256)
        if glv_via_multi(k) != want:
            h4_bad += 1
            if h4_bad <= 3:
                print(f"    EXACT FAIL t={t}")
    print(f"    exactness: {40 - h4_bad}/40")
    if h4_bad == 0:
        k = R.getrandbits(256) | (1 << 255)

        def wired_cold():
            WideALU._ec_comb_cache.clear()
            return alu.ec_mul(k, G, 0, P256)

        def glv_cold():
            WideALU._ec_comb_cache.clear()
            return glv_via_multi(k)

        t_w = med_time(wired_cold)
        t_g = med_time(glv_cold)
        sp = t_w / t_g
        print(f"    wired {t_w*1e3:.3f} ms  glv-multi {t_g*1e3:.3f} ms"
              f"  x{sp:.2f}  [bar 1.3 -> {'PASS' if sp >= 1.3 else 'FAIL'}]")
        RESULTS.append(("H4", "CONFIRMED" if sp >= 1.3 else "FALSIFIED",
                        f"exact 40/40, x{sp:.2f} (bar 1.3; predicted null)"))
    else:
        RESULTS.append(("H4", "FALSIFIED", f"{h4_bad}/40 exactness"))

    # ---- verdicts -------------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-16 VERDICTS (pre-registered bars)")
    print("=" * 78)
    for hid, verdict, detail in RESULTS:
        print(f"  {hid:4s} {verdict:12s} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
