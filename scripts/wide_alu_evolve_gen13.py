#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 13 (2026-09-24).

Second pre-registered hypothesis campaign (/hypothesis-testing). Bars fixed
before measurement; null results recorded; candidates verified HERE before
any wiring (gen-12 lesson: no large hand-typed patches into wide_alu.py).

H1' cgemm mul, RECTANGULAR Toeplitz matvec (revision of gen-12 H1)
    Gen-12's H1 was falsified with a SQUARE Toeplitz construction (LxL
    diagonal A @ LxL B = O(L^3) flops) — the cubic collapse was the matrix
    shape, not the algorithm. Correct shape: a as 1xL row @ Lx(2L-1)
    Toeplitz = O(L^2) flops, ONE cgemm call (P1 photonic component).
    Column sums < L*2^32 <= 2^44 for L<=2^12 — exact in float64.
    PASS: 0/400 exactness failures AND max |c-round(c)| < 0.25 AND
          >= 2x vs _mul_schoolbook at >= 1024b AND speedup non-decreasing
          from 1024b to 8192b.  FAIL: anything else.

H2  GLV endomorphism on secp256k1 (cold path)
    a=0, p = 1 mod 3: lambda^3 = 1 mod n, phi(x,y) = (lambda*x mod p, y).
    Balanced split of k into k1 + k2*lambda (mod n) via Gauss reduction of
    the 2D lattice {(u,v): u + v*lambda = 0 mod n}; both halves ~sqrt(n).
    kP = k1*P + k2*phi(P) — two ~128-bit scalar mults vs one 256-bit.
    Dispatch: named-curve table only ((a, p) == (0, p256) AND P on curve
    y^2 = x^3 + 7 AND bl(k) > 192 to prevent GLV re-entry).
    PASS: exact on 250 cases (incl. k = 0, 1, n-1, n, n+1, 2n, lambda,
    2^128) AND >= 1.5x cold vs wired cold path.  FAIL: else.

H3  wNAF-w5 and window-w6 cold EC (cheap null-result candidate)
    Adds drop ~60 -> ~43 but 256 doublings dominate: predicted ~1.08x,
    below bar. Tested to record the null.
    PASS: >= 1.15x cold.  FAIL: else (expected).

H4  audit sqrtmod_composite with p=2 factors
    Tonelli-Shanks requires an odd prime; the 2-adic Hensel lift is
    singular (derivative 2x = 0 mod 2). Expect latent break on even
    moduli m = 2^k * m'.
    PASS: exact vs brute force on 200 cases (k <= 12). FAIL: any mismatch
    (then: root cause, fix, re-verify — systematic-debugging).

All math deterministic Python. Photonic surface: pcomp.cmat.cgemm (P1).
"""

import gc
import math
import random
import statistics
import sys
import time

import numpy as np

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi/core")
sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute")

from wide_alu import WideALU  # noqa: E402
from pcomp import cmat  # noqa: E402

R = random.Random(20260924)
RESULTS = []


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
# H1' — cgemm mul, rectangular Toeplitz matvec
# ===========================================================================

def mul_cgemm2(a: int, b: int):
    """Full product a*b via ONE rectangular Toeplitz cgemm (O(L^2) flops).

    Returns (product, margin) where margin = max |c_j - round(c_j)|.
    """
    if a == 0 or b == 0:
        return 0, 0.0
    La = (a.bit_length() + 15) // 16
    Lb = (b.bit_length() + 15) // 16
    av = np.frombuffer(a.to_bytes(La * 2, "little"), dtype="<u2").astype(np.int64)
    bv = np.frombuffer(b.to_bytes(Lb * 2, "little"), dtype="<u2").astype(np.int64)
    Lc = La + Lb - 1
    # Toeplitz B: B[i, j] = bv[j - i] for 0 <= j - i < Lb
    # shape (La, Lc): row i holds b shifted left by i
    K = np.arange(Lc)[None, :] - np.arange(La)[:, None]   # (La, Lc)
    mask = (K >= 0) & (K < Lb)
    Bm = np.where(mask, bv[np.clip(K, 0, Lb - 1)], 0).astype(complex)
    c = cmat.cgemm(av[None, :].astype(complex), Bm)[0, :]  # 1xLa @ LaxLc
    cv = np.real(c)
    margin = float(np.max(np.abs(cv - np.rint(cv)))) if Lc else 0.0
    ci = np.rint(cv).astype(np.int64)
    out = 0
    carry = 0
    for j in range(Lc):
        v = int(ci[j]) + carry
        out |= (v & 0xFFFF) << (16 * j)
        carry = v >> 16
    if carry:
        out |= carry << (16 * Lc)
    return out, margin


# ===========================================================================
# EC reference + GLV machinery (H2)
# ===========================================================================

P256 = 2**256 - 2**32 - 977
N256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
LAMBDA = 0x5363AD4CC05C30E0A5261C028812645A122E22EA20816678DF02967C1B23BD72
# beta: cube root of unity mod p (NOT lambda — lambda is the eigenvalue mod
# n; phi(P) = (beta*x mod p, y). Gate-caught gen-13: lambda*x is OFF-curve.)
BETA = 0x7ae96a2b657c07106e64479eac3434e99cf0497512f58995c1396c28719501ee
B256 = 7
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _aff_add(P1, P2, a, p):
    if P1 is None:
        return P2
    if P2 is None:
        return P1
    x1, y1 = P1
    x2, y2 = P2
    if x1 == x2:
        if (y1 + y2) % p == 0:
            return None
        lam = (3 * x1 * x1 + a) * pow(2 * y1, -1, p) % p
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, p) % p
    x3 = (lam * lam - x1 - x2) % p
    y3 = (lam * (x1 - x3) - y1) % p
    return (x3, y3)


def _aff_dbl(P, a, p):
    if P is None:
        return None
    x, y = P
    if y == 0:
        return None
    lam = (3 * x * x + a) * pow(2 * y, -1, p) % p
    x3 = (lam * lam - 2 * x) % p
    y3 = (lam * (x - x3) - y) % p
    return (x3, y3)


def ec_ref_mul(P, k, a, p):
    if P is None or k == 0:
        return None
    Q = None
    R_ = P
    while k:
        if k & 1:
            Q = _aff_add(Q, R_, a, p)
        R_ = _aff_dbl(R_, a, p)
        k >>= 1
    return Q


def _idiv_round(num: int, den: int) -> int:
    """round(num/den) for den > 0, exact integer arithmetic."""
    return (2 * num + den) // (2 * den)


def _dot(u, v):
    return u[0] * v[0] + u[1] * v[1]


def gauss_reduce_2d(b1, b2):
    """Gauss reduction of a 2D integer lattice basis (exact ints)."""
    while True:
        if _dot(b2, b2) < _dot(b1, b1):
            b1, b2 = b2, b1
        mu = _idiv_round(_dot(b1, b2), _dot(b1, b1))
        if mu == 0:
            return b1, b2
        b2 = (b2[0] - mu * b1[0], b2[1] - mu * b1[1])


def babai_reduce(v, b1, b2):
    """Reduce v by the lattice generated by (b1, b2) (Babai, iterative)."""
    while True:
        changed = False
        for b in (b1, b2):
            mu = _idiv_round(_dot(v, b), _dot(b, b))
            if mu != 0:
                v = (v[0] - mu * b[0], v[1] - mu * b[1])
                changed = True
        if not changed:
            return v


def glv_split(k: int):
    """Split k into (k1, k2) with k1 + k2*LAMBDA = k (mod N256),
    |k1|, |k2| ~ sqrt(N256), via Gauss-reduced lattice + Babai."""
    kp = k % N256
    # lattice L = {(u, v): u + v*lambda = 0 mod n} generated by (n,0), (-lambda,1)
    b1, b2 = gauss_reduce_2d((N256, 0), ((-LAMBDA) % N256, 1))
    k1, k2 = babai_reduce((kp, 0), b1, b2)
    # sanity: congruence must hold
    assert (k1 + k2 * LAMBDA - kp) % N256 == 0
    return k1, k2


def ec_mul_glv(alu, k, P, a, p):
    """GLV scalar mult on secp256k1 (candidate; P on y^2 = x^3 + 7)."""
    if k < 0:
        raise ValueError("negative scalar")
    if k == 0 or P is None:
        return None
    x, y = P
    # GLV only valid on the named curve (cofactor 1 -> order n)
    if a != 0 or p != P256 or (y * y - (x ** 3 + B256)) % p != 0:
        return alu.ec_mul(k, P, a, p)
    k1, k2 = glv_split(k)
    # phi(P) = (beta * x mod p, y)  — beta, NOT lambda (gen-13 gate-catch)
    phiP = (BETA * x % p, y)
    # negate points for negative half-scalars
    P1 = P if k1 >= 0 else (x, (p - y) % p)
    P2 = phiP if k2 >= 0 else (BETA * x % p, (p - y) % p)
    S1 = alu.ec_mul(abs(k1), P1, 0, p) if k1 != 0 else None
    S2 = alu.ec_mul(abs(k2), P2, 0, p) if k2 != 0 else None
    return _aff_add(S1, S2, 0, p)


# ===========================================================================
# H3 — wNAF-w5 and window-w6 candidates (cold path)
# ===========================================================================

def wnavf(k: int, w: int):
    """wNAF representation of k (list of digits, LSB first)."""
    digits = []
    k = k
    while k > 0:
        if k & 1:
            d = k % (1 << (w + 1))
            if d >= (1 << w):
                d -= (1 << (w + 1))
            digits.append(d)
            k -= d
        else:
            digits.append(0)
        k >>= 1
    return digits


def build_odd_table(alu, P, a, p, w):
    """Table of odd multiples 1P, 3P, ..., (2^w - 1)P (affine)."""
    tbl = {1: P}
    cur = P
    twoP = _aff_dbl(P, a, p)
    for i in range(3, 1 << w, 2):
        cur = _aff_add(cur, twoP, a, p)
        tbl[i] = cur
    return tbl


def ec_mul_wnaf(alu, k, P, a, p, w=5):
    """wNAF scalar mult: 1 dbl per bit, ~1/(w+1) adds (mixed)."""
    if k == 0 or P is None:
        return None
    tbl = build_odd_table(alu, P, a, p, w)
    digits = wnavf(k, w)
    # Jacobian accumulator
    def to_jac(Pt):
        return (Pt[0], Pt[1], 1)

    def dbl(Pt):
        X1, Y1, Z1 = Pt
        if Y1 == 0:
            return (0, 0, 0)
        YY = Y1 * Y1 % p
        S = 4 * X1 * YY % p
        M = (3 * X1 * X1 + a * pow(Z1, 4, p)) % p
        T = (M * M - 2 * S) % p
        return (T, (M * (S - T) - 8 * YY * YY) % p, 2 * Y1 * Z1 % p)

    def add_mixed(Pt, Qa):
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
                return dbl(Pt)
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

    Q = None  # affine None -> (0,0,0) Jacobian infinity
    Qj = (0, 0, 0)
    # MSB-first scan (dbl-then-add semantics REQUIRE reversed iteration over
    # the LSB-first digit list — gen-13 gate-catch: LSB-first + dbl-then-add
    # silently reverses the scalar; the 0/40 red battery caught the wrong
    # first fix too (double-added top digit))
    for d in reversed(digits):
        Qj = dbl(Qj)
        if d != 0:
            e = tbl[abs(d)]
            if d < 0:
                e = (e[0], (p - e[1]) % p)
            if Qj[2] == 0:
                Qj = to_jac(e)
            else:
                Qj = add_mixed(Qj, e)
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
    print("GEN-13: PRE-REGISTERED HYPOTHESIS CAMPAIGN (round 2)")
    print("  H1' cgemm matvec mul  bar: exact 0/400, margin<0.25, >=2x @1024b+,")
    print("                          non-decreasing speedup to 8192b")
    print("  H2  GLV secp256k1     bar: exact 250 cases, >=1.5x cold")
    print("  H3  wNAF-w5 / win-w6  bar: >=1.15x cold (predicted FAIL ~1.08x)")
    print("  H4  sqrtmod p=2 audit bar: exact vs brute force 200 cases")
    print("=" * 78)
    alu = WideALU(bits=8192)

    # ---- H1' ---------------------------------------------------------------
    print("\n[H1'] cgemm mul, rectangular Toeplitz matvec")
    h1_bad = 0
    max_margin = 0.0
    trials = 0
    for _ in range(400):
        w = R.choice([16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192])
        a = R.getrandbits(w) | (1 << (w - 1))
        b = R.getrandbits(w) | (1 << (w - 1))
        got, margin = mul_cgemm2(a, b)
        trials += 1
        max_margin = max(max_margin, margin)
        if got != a * b:
            h1_bad += 1
            if h1_bad <= 3:
                print(f"    MISMATCH w={w}")
    for a, b in [(0, 5), (5, 0), (1, 1), (0xFFFF, 0xFFFF), (1 << 64, 3),
                 (2**1000 - 1, 2**1000 - 1)]:
        got, _ = mul_cgemm2(a, b)
        trials += 1
        if got != a * b:
            h1_bad += 1
            print(f"    EDGE MISMATCH ({a}, {b})")
    print(f"    exactness: {trials - h1_bad}/{trials}, max margin {max_margin:.4f}")
    h1_exact = h1_bad == 0 and max_margin < 0.25
    speedups = {}
    if h1_exact:
        for w in [256, 512, 1024, 2048, 4096, 8192]:
            a = R.getrandbits(w) | (1 << (w - 1))
            b = R.getrandbits(w) | (1 << (w - 1))
            inner = 5 if w <= 1024 else 3
            t_alu = med_time(alu._mul_schoolbook, (a, b), inner=inner)
            t_cg = med_time(lambda x, y: mul_cgemm2(x, y)[0], (a, b), inner=inner)
            speedups[w] = t_alu / t_cg
            print(f"    {w:5d}b  school {t_alu*1e6:9.2f}us  cgemm {t_cg*1e6:9.2f}us"
                  f"  speedup {speedups[w]:6.2f}x")
        ok = (speedups.get(1024, 0) >= 2.0
              and all(speedups[w] >= 2.0 for w in (2048, 4096, 8192) if w in speedups)
              and speedups.get(8192, 0) >= speedups.get(1024, 0))
        RESULTS.append(("H1'", "CONFIRMED" if ok else "FALSIFIED",
                        f"exact {trials-h1_bad}/{trials} margin {max_margin:.3f}; "
                        f"speedups " + " ".join(f"{w}b:{s:.1f}x" for w, s in speedups.items())))
    else:
        RESULTS.append(("H1'", "FALSIFIED",
                        f"{h1_bad} mismatches / margin {max_margin:.3f}"))

    # ---- H2: GLV ------------------------------------------------------------
    print("\n[H2] GLV endomorphism on secp256k1")
    # quick sanity of the split machinery first (tight loop)
    try:
        k1, k2 = glv_split(R.getrandbits(256))
        assert abs(k1) < 2**130 and abs(k2) < 2**130, (k1.bit_length(), k2.bit_length())
        print(f"    split sanity: |k1|={k1.bit_length()}b |k2|={k2.bit_length()}b (target ~128)")
    except AssertionError as ex:
        RESULTS.append(("H2", "FALSIFIED", f"split sanity: {ex}"))
        k1 = k2 = None
    h2_bad = 0
    h2_n = 0
    if k1 is not None:
        edge_ks = [0, 1, 2, 3, N256 - 1, N256, N256 + 1, 2 * N256,
                   LAMBDA, LAMBDA + 1, 2**128, 2**128 + 1, 2**255,
                   0xDEADBEEF, 2**256 - 1]
        test_ks = edge_ks + [R.getrandbits(256) for _ in range(235)]
        for k in test_ks:
            want = ec_ref_mul(G, k % N256, 0, P256) if k % N256 else None
            # reference: kP for k >= n equals (k mod n)P
            got = ec_mul_glv(alu, k, G, 0, P256)
            h2_n += 1
            if got != want:
                h2_bad += 1
                if h2_bad <= 3:
                    print(f"    MISMATCH k={k}")
        # random points on curve (not just G)
        for _ in range(20):
            kP = ec_ref_mul(G, R.getrandbits(250) + 1, 0, P256)
            k = R.getrandbits(256) | (1 << 255)
            want = ec_ref_mul(kP, k % N256, 0, P256) if k % N256 else None
            got = ec_mul_glv(alu, k, kP, 0, P256)
            h2_n += 1
            if got != want:
                h2_bad += 1
                print(f"    MISMATCH (random point)")
        print(f"    exactness: {h2_n - h2_bad}/{h2_n}")
    if h2_bad == 0 and k1 is not None:
        # timing: cold (cache cleared) GLV vs wired cold
        k = R.getrandbits(256) | (1 << 255)
        def cold_wired():
            WideALU._ec_comb_cache.clear()
            return alu.ec_mul(k, G, 0, P256)
        def cold_glv():
            WideALU._ec_comb_cache.clear()
            return ec_mul_glv(alu, k, G, 0, P256)
        t_wired = med_time(lambda: cold_wired(), (), reps=5, inner=1)
        t_glv = med_time(lambda: cold_glv(), (), reps=5, inner=1)
        sp = t_wired / t_glv
        print(f"    cold wired {t_wired*1e3:.3f} ms  GLV {t_glv*1e3:.3f} ms"
              f"  speedup {sp:.2f}x  [bar 1.5x -> {'PASS' if sp >= 1.5 else 'FAIL'}]")
        RESULTS.append(("H2", "CONFIRMED" if sp >= 1.5 else "FALSIFIED",
                        f"exact {h2_n}/{h2_n}, x{sp:.2f} cold (bar 1.5)"))
    elif k1 is not None:
        RESULTS.append(("H2", "FALSIFIED", f"{h2_bad}/{h2_n} mismatches"))

    # ---- H3: wNAF-w5 / window-w6 -------------------------------------------
    print("\n[H3] cold-path variants (wNAF-w5) vs wired")
    h3_bad = 0
    for _ in range(40):
        k = R.getrandbits(256) | (1 << 255)
        want = ec_ref_mul(G, k, 0, P256)
        if ec_mul_wnaf(alu, k, G, 0, P256, w=5) != want:
            h3_bad += 1
    print(f"    wNAF-w5 exactness: {40 - h3_bad}/40")
    if h3_bad == 0:
        k = R.getrandbits(256) | (1 << 255)
        def cold_wired():
            WideALU._ec_comb_cache.clear()
            return alu.ec_mul(k, G, 0, P256)
        def cold_wnaf():
            WideALU._ec_comb_cache.clear()
            return ec_mul_wnaf(alu, k, G, 0, P256, w=5)
        t_wired = med_time(lambda: cold_wired(), (), reps=5, inner=1)
        t_wnaf = med_time(lambda: cold_wnaf(), (), reps=5, inner=1)
        sp = t_wired / t_wnaf
        print(f"    cold wired {t_wired*1e3:.3f} ms  wNAF-w5 {t_wnaf*1e3:.3f} ms"
              f"  speedup {sp:.2f}x  [bar 1.15x -> {'PASS' if sp >= 1.15 else 'FAIL'}]")
        RESULTS.append(("H3", "CONFIRMED" if sp >= 1.15 else "FALSIFIED",
                        f"x{sp:.2f} (bar 1.15; predicted ~1.08 FAIL)"))
    else:
        RESULTS.append(("H3", "FALSIFIED", f"{h3_bad}/40 exactness failures"))

    # ---- H4: sqrtmod_composite p=2 audit ------------------------------------
    print("\n[H4] audit sqrtmod_composite with p=2 factors (even moduli)")
    h4_bad = 0
    h4_n = 0
    h4_err = None
    for _ in range(200):
        k = R.randint(1, 12)
        mp = R.choice([3, 5, 7, 11, 13, 17])
        m = (2 ** k) * mp
        # pick a random square mod m
        x = R.randrange(m)
        a = (x * x) % m
        # reference: any root r with r*r % m == a (brute force for small m)
        roots = [r for r in range(m) if (r * r) % m == a]
        try:
            got = alu.sqrtmod_composite(a, m, [(2, k), (mp, 1)])
            h4_n += 1
            if not any(got == r for r in roots):
                h4_bad += 1
                if h4_bad <= 3:
                    print(f"    WRONG ROOT a={a} m={m} got={got} roots={roots[:4]}")
        except Exception as ex:
            h4_n += 1
            h4_bad += 1
            if h4_err is None:
                h4_err = f"{type(ex).__name__}: {ex}"
                print(f"    RAISED on m={m} a={a}: {h4_err}")
    print(f"    audit: {h4_n - h4_bad}/{h4_n} pass"
          + (f"  (first error: {h4_err})" if h4_err else ""))
    RESULTS.append(("H4", "PASS" if h4_bad == 0 else "BUG FOUND",
                    f"{h4_n - h4_bad}/{h4_n} brute-force cases"
                    + (f"; {h4_err}" if h4_err else "")))

    # ---- verdicts ------------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-13 VERDICTS (pre-registered bars)")
    print("=" * 78)
    for hid, verdict, detail in RESULTS:
        print(f"  {hid:4s} {verdict:12s} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
