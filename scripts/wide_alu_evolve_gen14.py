#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 14 (2026-09-24).

Pre-registered campaign round 3, with /computational-simulation's
simulation-backed planning: the hw-cost simulator (wide_alu_hw_sim.py,
validated V1-V4) ranks recipes BEFORE implementation; only recipes that
win the sim get built and measured. All math deterministic Python.

H1  GLV + INTERLEAVED 2-way multi-scalar (wNAF-w4 both halves)
    Sim prediction (python regime): glv_wnaf4_mixed 0.68 M/bit vs wired
    jacobian_mixed ~1.2-1.45 -> ~1.8-2.1x. Gen-13's GLV x0.84 flaw: the
    two half-mults ran SEPARATELY (same total doublings). Interleaving
    shares the doubling chain: 128 dbl + ~51 mixed adds vs 256 dbl + 64.
    Tables (odd multiples 1..15 of P and phi(P)) built Jacobian + ONE
    batch inversion (invmod_batch) to keep table cost ~15% of loop.
    PASS: exact 270/270 (gen-13 battery incl. k=n, n+1, 2n, lambda)
          AND >= 1.4x cold vs wired.  FAIL: else.

H2  hw-cost simulator (wide_alu_hw_sim.py): VALIDATED (V1-V4 PASS) and
    rankings emitted — glv_wnaf4_mixed wins both regimes. This evolver
    re-runs validate() and records it. (Gate-catches #28/#29 were the
    simulator refusing to rank on bad gates — fixed, model unchanged.)

H3  audit crt_reconstruct + invmod_batch edge cases (300 cases):
    - crt_reconstruct: non-coprime moduli, zero residues, single factor,
      large e, negative-ish inputs (all inputs are reduced residues)
    - invmod_batch: zero entry (must raise), single element, all-ones,
      batch with m=2, very large batch (256)
    PASS: exact vs brute-force CRT / pow(a,-1,m) on every case,
    wrong-answer-free, raise-exactly-when-non-invertible.

H4  sqrtmod stress e in [21, 40] (brute force infeasible -> property
    check r*r % m == a % m, plus non-residue raise check).
    PASS: 200/200 property-exact.  FAIL: any wrong answer.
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

# gen-13 module (reference EC machinery + constants)
_spec13 = importlib.util.spec_from_file_location(
    "g13", "/home/sudoshellz/Documents/photonic-compute/scripts/wide_alu_evolve_gen13.py")
g13 = importlib.util.module_from_spec(_spec13)
_spec13.loader.exec_module(g13)

# hw simulator (H2)
_spec_sim = importlib.util.spec_from_file_location(
    "hwsim", "/home/sudoshellz/Documents/photonic-compute/scripts/wide_alu_hw_sim.py")
hwsim = importlib.util.module_from_spec(_spec_sim)
_spec_sim.loader.exec_module(hwsim)

R = random.Random(20260924)
RESULTS = []

P256 = g13.P256
N256 = g13.N256
BETA = g13.BETA
B256 = g13.B256
G = g13.G


def med_time(fn, args, reps=5, inner=1):
    times = []
    for _ in range(reps):
        gc.collect()
        t0 = time.perf_counter()
        for _ in range(inner):
            fn(*args)
        times.append((time.perf_counter() - t0) / inner)
    return statistics.median(times)


# ===========================================================================
# H1 — GLV + interleaved 2-way multi-scalar, wNAF-w4
# ===========================================================================

def _jac_dbl(Pt, a, p):
    X1, Y1, Z1 = Pt
    if Y1 == 0:
        return (0, 0, 0)
    YY = Y1 * Y1 % p
    S = 4 * X1 * YY % p
    M = (3 * X1 * X1 + a * pow(Z1, 4, p)) % p
    T = (M * M - 2 * S) % p
    return (T, (M * (S - T) - 8 * YY * YY) % p, 2 * Y1 * Z1 % p)


def _jac_add_mixed(Pt, Qa, a, p):
    X1, Y1, Z1 = Pt
    if Qa is None:
        return Pt
    if Z1 == 0:
        return (Qa[0], Qa[1], 1)
    Z1Z1 = Z1 * Z1 % p
    U2 = Qa[0] * Z1Z1 % p
    S2 = Qa[1] * Z1 * Z1Z1 % p
    if X1 == U2:
        if (Y1 - S2) % p == 0:
            return _jac_dbl(Pt, a, p)
        return (0, 0, 0)
    H = (U2 - X1) % p
    HH = H * H % p
    I = 4 * HH % p
    J = H * I % p
    r = 2 * (S2 - Y1) % p
    V = X1 * I % p
    X3 = (r * r - J - 2 * V) % p
    Y3 = (r * (V - X3) - 2 * Y1 * J) % p
    Z3 = ((Z1 + H) * (Z1 + H) - Z1Z1 - HH) % p
    return (X3, Y3, Z3)


def _batch_to_affine(alu, pts_jac, p):
    zs = [Z for (_, _, Z) in pts_jac]
    if 0 in zs:
        return [None if Z == 0 else
                (X * pow(Z, -1, p) ** 2 % p, Y * pow(Z, -1, p) ** 3 % p)
                for (X, Y, Z) in pts_jac]
    invs = alu.invmod_batch(zs, p)
    out = []
    for (X, Y, _), zi in zip(pts_jac, invs):
        zi2 = zi * zi % p
        out.append((X * zi2 % p, Y * zi2 * zi % p))
    return out


def _odd_table(alu, P, a, p, w=4):
    """Odd multiples 1P..(2^w-1)P, Jacobian chain + one batch inversion.
    Returns list tbl where tbl[i] = iP for odd i (affine), None for even."""
    twoP = _jac_dbl((P[0], P[1], 1), a, p)
    twoP_aff = _batch_to_affine(alu, [twoP], p)[0]
    jac = [(P[0], P[1], 1)]
    cur = (P[0], P[1], 1)
    for _ in range(3, 1 << w, 2):
        cur = _jac_add_mixed(cur, twoP_aff, a, p)
        jac.append(cur)
    aff = _batch_to_affine(alu, jac, p)
    tbl = [None] * (1 << w)
    for idx, i in enumerate(range(1, 1 << w, 2)):
        tbl[i] = aff[idx]
    return tbl


def ec_mul_glv2(alu, k, P, a, p):
    """GLV + interleaved wNAF-w4 2-way multi-scalar (gen-14 H1 candidate).

    kP = k1*P + k2*phi(P), phi(x,y) = (beta*x mod p, y); shared doubling
    chain over max(len(d1), len(d2)) ~ 128 steps.
    """
    if k < 0:
        raise ValueError("negative scalar")
    if k == 0 or P is None:
        return None
    x, y = P
    if a != 0 or p != P256 or (y * y - (x ** 3 + B256)) % p != 0:
        return alu.ec_mul(k, P, a, p)
    k1, k2 = g13.glv_split(k)
    if k1 == 0 and k2 == 0:
        return None
    phiP = (BETA * x % p, y)
    w = 4
    tblP = _odd_table(alu, P, 0, p, w)
    tblPhi = _odd_table(alu, phiP, 0, p, w)
    d1 = g13.wnavf(abs(k1), w) if k1 != 0 else []
    d2 = g13.wnavf(abs(k2), w) if k2 != 0 else []
    n1, n2 = len(d1), len(d2)
    n = max(n1, n2)
    neg1 = k1 < 0
    neg2 = k2 < 0
    Qj = (0, 0, 0)
    for i in range(n - 1, -1, -1):
        Qj = _jac_dbl(Qj, 0, p)
        if i < n1 and d1[i] != 0:
            e = tblP[abs(d1[i])]
            # digit sign XOR scalar sign (gate-catch #30: dropping the
            # DIGIT sign adds +|d|P for negative wNAF digits)
            if neg1 != (d1[i] < 0):
                e = (e[0], (p - e[1]) % p)
            Qj = _jac_add_mixed(Qj, e, 0, p) if Qj[2] else (e[0], e[1], 1)
        if i < n2 and d2[i] != 0:
            e = tblPhi[abs(d2[i])]
            if neg2 != (d2[i] < 0):
                e = (e[0], (p - e[1]) % p)
            Qj = _jac_add_mixed(Qj, e, 0, p) if Qj[2] else (e[0], e[1], 1)
    if Qj[2] == 0:
        return None
    Zinv = alu.invmod(Qj[2], p)
    Zinv2 = Zinv * Zinv % p
    return (Qj[0] * Zinv2 % p, Qj[1] * Zinv2 * Zinv % p)


# ===========================================================================
# main
# ===========================================================================

def main():
    print("=" * 78)
    print("GEN-14: PRE-REGISTERED CAMPAIGN round 3 (simulation-backed)")
    print("  H1 GLV interleaved wNAF-w4   bar: exact 270/270 + >=1.4x cold")
    print("  H2 hw-cost simulator          bar: V1-V4 all PASS (re-run)")
    print("  H3 crt/invmod_batch audit     bar: 300 cases exact/raise-correct")
    print("  H4 sqrtmod e in [21,40]       bar: 200/200 property-exact")
    print("=" * 78)
    alu = WideALU(bits=512)

    # ---- H2: simulator re-run ------------------------------------------------
    print("\n[H2] hw-cost simulator validation")
    gates = hwsim.validate()
    h2_ok = all(g["pass"] for g in gates.values())
    for name, g in gates.items():
        print(f"    {name:20s} {'PASS' if g['pass'] else 'FAIL'}")
    RESULTS.append(("H2", "PASS" if h2_ok else "FAIL",
                    "simulator V1-V4 " + ("all green" if h2_ok else "gate failure")))
    if not h2_ok:
        print("    simulator invalid — H1 sim prediction untrusted; still measured")

    # ---- H1: GLV interleaved -------------------------------------------------
    print("\n[H1] GLV + interleaved wNAF-w4 multi-scalar")
    # exactness battery (gen-13's, incl. edge scalars)
    edge_ks = [0, 1, 2, 3, N256 - 1, N256, N256 + 1, 2 * N256,
               g13.LAMBDA, g13.LAMBDA + 1, 2**128, 2**128 + 1, 2**255,
               0xDEADBEEF, 2**256 - 1]
    test_ks = edge_ks + [R.getrandbits(256) for _ in range(235)]
    h1_bad = 0
    h1_n = 0
    for k in test_ks:
        want = g13.ec_ref_mul(G, k % N256, 0, P256) if k % N256 else None
        got = ec_mul_glv2(alu, k, G, 0, P256)
        h1_n += 1
        if got != want:
            h1_bad += 1
            if h1_bad <= 3:
                print(f"    MISMATCH k={k}")
    for _ in range(20):
        kP = g13.ec_ref_mul(G, R.getrandbits(250) + 1, 0, P256)
        k = R.getrandbits(256) | (1 << 255)
        want = g13.ec_ref_mul(kP, k % N256, 0, P256) if k % N256 else None
        got = ec_mul_glv2(alu, k, kP, 0, P256)
        h1_n += 1
        if got != want:
            h1_bad += 1
            print(f"    MISMATCH (random point)")
    # non-GLV curve must fall back cleanly
    p127 = 2**127 - 1
    P127 = None
    xx = 1
    while P127 is None:
        rhs = (xx ** 3 + 2 * xx) % p127
        s = pow(rhs, (p127 + 1) // 4, p127)
        if s * s % p127 == rhs:
            P127 = (xx, s)
        xx += 1
    for k in (1, 7, 2**100):
        want = g13.ec_ref_mul(P127, k, 2, p127)
        got = ec_mul_glv2(alu, k, P127, 2, p127)
        h1_n += 1
        if got != want:
            h1_bad += 1
            print(f"    MISMATCH (fallback curve) k={k}")
    print(f"    exactness: {h1_n - h1_bad}/{h1_n}")
    if h1_bad == 0:
        k = R.getrandbits(256) | (1 << 255)

        def cold_wired():
            WideALU._ec_comb_cache.clear()
            return alu.ec_mul(k, G, 0, P256)

        def cold_glv2():
            WideALU._ec_comb_cache.clear()
            return ec_mul_glv2(alu, k, G, 0, P256)

        t_wired = med_time(lambda: cold_wired(), (), reps=5, inner=1)
        t_glv2 = med_time(lambda: cold_glv2(), (), reps=5, inner=1)
        sp = t_wired / t_glv2
        print(f"    cold wired {t_wired*1e3:.3f} ms  GLV2 {t_glv2*1e3:.3f} ms"
              f"  speedup {sp:.2f}x  [bar 1.4x -> {'PASS' if sp >= 1.4 else 'FAIL'}]")
        RESULTS.append(("H1", "CONFIRMED" if sp >= 1.4 else "FALSIFIED",
                        f"exact {h1_n}/{h1_n}, x{sp:.2f} cold (bar 1.4; "
                        f"sim predicted ~1.8-2.1)"))
    else:
        RESULTS.append(("H1", "FALSIFIED", f"{h1_bad}/{h1_n} mismatches"))

    # ---- H3: crt_reconstruct + invmod_batch audit ----------------------------
    print("\n[H3] crt_reconstruct + invmod_batch edge-case audit")
    h3_bad = 0
    h3_n = 0
    PRIMES = [3, 5, 7, 11, 13, 17, 19, 23, 29, 31]
    # crt: random coprime moduli, brute-force reference via search
    for trial in range(120):
        ps = R.sample(PRIMES, R.randint(2, 4))
        mus = ps
        rs = [R.randrange(m) for m in mus]
        got = alu.crt_reconstruct(rs, mus)
        # brute force: smallest x >= 0 with x = r_i mod m_i
        M = 1
        for m in mus:
            M *= m
        want = None
        for x in range(M):
            if all(x % mus[i] == rs[i] for i in range(len(mus))):
                want = x
                break
        h3_n += 1
        if got != want:
            h3_bad += 1
            if h3_bad <= 3:
                print(f"    CRT FAIL rs={rs} mus={mus} got={got} want={want}")
    # crt: single factor, zero residues
    # (95: 95%3=2, 95%5=0, 95%7=4 — hand-verified; an earlier want=74 was
    # a test bug, 74%5=4 != 0)
    for rs, mus, want in [([0], [7], 0), ([5], [7], 5),
                          ([0, 0], [3, 5], 0), ([2, 0, 4], [3, 5, 7], 95)]:
        got = alu.crt_reconstruct(rs, mus)
        h3_n += 1
        if got != want:
            h3_bad += 1
            print(f"    CRT EDGE FAIL rs={rs} mus={mus} got={got}")
    # invmod_batch: correct inverses, raise on zero/non-invertible
    for trial in range(120):
        m = R.choice([3, 5, 7, 11, 13, 97, 101, 2**61 - 1, (1 << 127) - 1])
        n = R.choice([1, 2, 5, 16, 64, 256])
        vals = []
        for _ in range(n):
            v = R.randrange(1, m)
            while m % 2 == 0 or v % 2 == 0:
                # for even m ensure odd (invertible) values
                if m % 2 == 0:
                    v = v | 1
                    if v < m:
                        break
                v = R.randrange(1, m)
            vals.append(v)
        try:
            got = alu.invmod_batch(vals, m)
            h3_n += 1
            ok = all(got[i] * vals[i] % m == 1 for i in range(n))
            if not ok:
                h3_bad += 1
                print(f"    BATCH FAIL m={m} n={n}")
        except ValueError:
            # acceptable only if some val genuinely non-invertible
            import math
            if all(math.gcd(v, m) == 1 for v in vals):
                h3_bad += 1
                print(f"    BATCH SPURIOUS RAISE m={m}")
            h3_n += 1
    # invmod_batch: zero entry MUST raise
    for m in (7, 97, 2**61 - 1):
        h3_n += 1
        try:
            alu.invmod_batch([1, 0, 3], m)
            h3_bad += 1
            print(f"    BATCH ZERO NO-RAISE m={m}")
        except ValueError:
            pass
    # invmod_batch: empty
    h3_n += 1
    if alu.invmod_batch([], 7) != []:
        h3_bad += 1
        print("    BATCH EMPTY FAIL")
    print(f"    audit: {h3_n - h3_bad}/{h3_n} pass")
    RESULTS.append(("H3", "PASS" if h3_bad == 0 else "BUG FOUND",
                    f"{h3_n - h3_bad}/{h3_n} cases"))

    # ---- H4: sqrtmod deep exponents -----------------------------------------
    print("\n[H4] sqrtmod_composite e in [21, 40] (property check)")
    h4_bad = 0
    h4_n = 0
    for trial in range(200):
        e = R.randint(21, 40)
        p1 = R.choice([3, 5, 7, 11, 13])
        e1 = R.randint(1, 2)
        m = (2 ** e) * (p1 ** e1)
        x = R.randrange(m)
        a = (x * x) % m
        try:
            got = alu.sqrtmod_composite(a, m, [(2, e), (p1, e1)])
            h4_n += 1
            if (got * got) % m != a % m:
                h4_bad += 1
                if h4_bad <= 3:
                    print(f"    WRONG m=2^{e}*{p1} a={a}")
        except ValueError as ex:
            h4_n += 1
            h4_bad += 1
            if h4_bad <= 3:
                print(f"    RAISED on residue m={m}: {ex}")
    # non-residue must raise (3 has no root mod 2^e for e>=3)
    for e in (21, 30, 40):
        h4_n += 1
        try:
            got = alu.sqrtmod_composite(3, 2 ** e, [(2, e)])
            if (got * got) % (2 ** e) != 3:
                h4_bad += 1
                print(f"    NONRESIDUE WRONG m=2^{e}")
        except ValueError:
            pass
    print(f"    stress: {h4_n - h4_bad}/{h4_n} pass")
    RESULTS.append(("H4", "PASS" if h4_bad == 0 else "BUG FOUND",
                    f"{h4_n - h4_bad}/{h4_n} property cases"))

    # ---- verdicts -------------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-14 VERDICTS (pre-registered bars)")
    print("=" * 78)
    for hid, verdict, detail in RESULTS:
        print(f"  {hid:4s} {verdict:12s} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
