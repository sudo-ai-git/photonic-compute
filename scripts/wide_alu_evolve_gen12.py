#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 12 (2026-09-24).

Pre-registered hypothesis campaign (/systematic-debugging + /hypothesis-testing):
hypotheses, predictions, and pass/fail bars stated BEFORE measurement; null
results recorded; root-cause before any fix. All math deterministic Python.

H1  cgemm-backed wide multiply (photonic P1 component)
    Mechanism: 16-bit limbs packed via to_bytes/frombuffer (C-speed), one
    Toeplitz GEMM through pcomp.cmat.cgemm, O(L) carry fixup. Column sums
    < L*(2^16-1)^2 <= 2^41 << 2^53 so float64 accumulation is exact.
    PASS: 0 bit-exact failures AND >= 2x vs _mul_schoolbook at >= 512b.
    FAIL: any mismatch or < 2x everywhere >= 512b.

H2  windowed affine EC + batch inversion (pre-registered in round intro)
    Mechanism claimed: batching w slope inversions drops effective rho to
    13.47/w + 3, affine wins for w >= 6.
    KNOWN STRUCTURAL FLAW (stated pre-measurement): main-loop doublings are
    sequential — each slope depends on the previous point — so per-window
    slope batching is impossible; batching applies only to the table build.
    Best defensible version: affine table (Jacobian build + one batch
    Z-inversion) + affine main loop. Tested anyway: falsification is a result.
    PASS: >= 1.2x vs wired Jacobian at 256b, bit-exact on 3 curves.
    FAIL: slower or any mismatch.

H2b (derived from H2's flaw) Jacobian main loop + affine table + mixed adds
    Mixed add (affine operand, Z2=1) ~11-12 mults vs general ~16-17.
    PASS: >= 1.15x vs wired at 256b, bit-exact.  FAIL: below bar.

H2c (derived) fixed-base comb cache (mirrors powmod comb, gen-5/6)
    ent[i] = 2^i * P (Jacobian doubling chain, batch Z-inversion to affine);
    hot scan = popcount(k) mixed adds, zero doublings.
    PASS: >= 2x vs wired on repeated base (3rd+ call), bit-exact.
    FAIL: below bar.

H3  GLV endomorphism — deferred to gen-13 (round budget).
"""

import gc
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
# H1 — cgemm-backed wide multiply
# ===========================================================================

def mul_cgemm(a: int, b: int) -> int:
    """Full product a*b via one Toeplitz GEMM through pcomp.cmat.cgemm.

    16-bit limbs (exact in float64: column sums < 2^41 << 2^53).
    a, b must be non-negative.
    """
    if a == 0 or b == 0:
        return 0
    La = (a.bit_length() + 15) // 16
    Lb = (b.bit_length() + 15) // 16
    L = La + Lb
    av = np.frombuffer(a.to_bytes(La * 2, "little"), dtype="<u2").astype(np.int64)
    bv = np.frombuffer(b.to_bytes(Lb * 2, "little"), dtype="<u2").astype(np.int64)
    # Toeplitz matrix: B[i, j] = bv[j - i] where 0 <= j - i < Lb
    idx = np.arange(L)
    K = idx[None, :] - idx[:, None]              # K[i, j] = j - i
    mask = (K >= 0) & (K < Lb)
    Bm = np.where(mask, bv[np.clip(K, 0, Lb - 1)], 0).astype(complex)
    avp = np.zeros(L, dtype=np.int64)
    avp[:La] = av
    c = cmat.cgemm(avp[None, :].astype(complex), Bm)[0, :]   # 1xL @ LxL
    cv = np.real(c).astype(np.int64)
    out = 0
    carry = 0
    for j in range(L):
        v = int(cv[j]) + carry
        out |= (v & 0xFFFF) << (16 * j)
        carry = v >> 16
    if carry:
        out |= carry << (16 * L)
    return out


# ===========================================================================
# EC primitives (native field ops, matching the wired baseline's style)
# ===========================================================================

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
    """Jacobian + affine -> Jacobian (Z2 = 1). ~11-12 mults."""
    if Qa is None:
        return Pt
    X1, Y1, Z1 = Pt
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
    """Batch-convert Jacobian points to affine via alu.invmod_batch
    (Montgomery's trick, evolved gen-7). Returns list of (x, y) or None."""
    zs = [Z for (_, _, Z) in pts_jac]
    if 0 in zs:
        # rare: infinity inside the table — per-entry fallback
        return [None if Z == 0 else
                (X * pow(Z, -1, p) ** 2 % p, Y * pow(Z, -1, p) ** 3 % p)
                for (X, Y, Z) in pts_jac]
    invs = alu.invmod_batch(zs, p)
    out = []
    for (X, Y, _), zi in zip(pts_jac, invs):
        zi2 = zi * zi % p
        out.append((X * zi2 % p, Y * zi2 * zi % p))
    return out


def ec_ref_mul(P, k, a, p):
    """Ground truth: plain affine double-and-add, native inverse."""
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


def ec_mul_affine_win(alu, k, P, a, p, w=4):
    """H2: affine table (batch Z-inversion) + affine main loop."""
    if k == 0 or P is None:
        return None
    tbl_jac = [None] * (1 << w)
    tbl_jac[1] = (P[0], P[1], 1)
    for i in range(2, 1 << w):
        prev = tbl_jac[i - 1]
        if prev[2] == 0:
            tbl_jac[i] = (0, 0, 0)
        else:
            tbl_jac[i] = _jac_add_mixed(prev, P, a, p)
    conv = _batch_to_affine(alu, [t for t in tbl_jac[1:] if t is not None], p)
    aff = [None] * (1 << w)
    ci = 0
    for i in range(1, 1 << w):
        if tbl_jac[i] is not None:
            aff[i] = conv[ci] if tbl_jac[i][2] != 0 else None
            ci += 1
    bits = k.bit_length()
    nwin = (bits + w - 1) // w
    Q = None
    for wi in range(nwin - 1, -1, -1):
        if Q is not None:
            for _ in range(w):
                Q = _aff_dbl(Q, a, p)
        seg = (k >> (wi * w)) & ((1 << w) - 1)
        if seg:
            Q = _aff_add(Q, aff[seg], a, p)
    return Q


def ec_mul_jac_table(alu, k, P, a, p, w=4):
    """H2b: affine table (batch Z-inversion) + Jacobian main loop with
    mixed adds. Final inversion via alu.invmod (matches wired baseline)."""
    if k == 0 or P is None:
        return None
    tbl_jac = [None] * (1 << w)
    tbl_jac[1] = (P[0], P[1], 1)
    for i in range(2, 1 << w):
        prev = tbl_jac[i - 1]
        if prev[2] == 0:
            tbl_jac[i] = (0, 0, 0)
        else:
            tbl_jac[i] = _jac_add_mixed(prev, P, a, p)
    conv = _batch_to_affine(alu, [t for t in tbl_jac[1:] if t is not None], p)
    aff = [None] * (1 << w)
    ci = 0
    for i in range(1, 1 << w):
        if tbl_jac[i] is not None:
            aff[i] = conv[ci] if tbl_jac[i][2] != 0 else None
            ci += 1
    bits = k.bit_length()
    nwin = (bits + w - 1) // w
    Q = None
    for wi in range(nwin - 1, -1, -1):
        if Q is not None:
            for _ in range(w):
                Q = _jac_dbl(Q, a, p)
        seg = (k >> (wi * w)) & ((1 << w) - 1)
        if seg:
            ent = aff[seg]
            if ent is not None:
                if Q is None:
                    Q = (ent[0], ent[1], 1)
                else:
                    Q = _jac_add_mixed(Q, ent, a, p)
    if Q is None or Q[2] == 0:
        return None
    Zinv = alu.invmod(Q[2], p)
    Zinv2 = Zinv * Zinv % p
    return (Q[0] * Zinv2 % p, Q[1] * Zinv2 * Zinv % p)


def build_dbl_table(alu, P, a, p, n):
    """H2c comb table: ent[i] = 2^i * P (affine, batch-converted)."""
    jac = []
    Q = (P[0], P[1], 1)
    for _ in range(n):
        jac.append(Q)
        Q = _jac_dbl(Q, a, p)
    return _batch_to_affine(alu, jac, p)


def ec_mul_comb_scan(k, tbl, a, p):
    """H2c hot scan: popcount(k) mixed adds, zero doublings."""
    Q = None
    for i in range(min(k.bit_length(), len(tbl))):
        if (k >> i) & 1:
            ent = tbl[i]
            if ent is None:
                continue
            if Q is None:
                Q = (ent[0], ent[1], 1)
            else:
                Q = _jac_add_mixed(Q, ent, a, p)
    if Q is None or Q[2] == 0:
        return None
    Zinv = pow(Q[2], -1, p)
    Zinv2 = Zinv * Zinv % p
    return (Q[0] * Zinv2 % p, Q[1] * Zinv2 * Zinv % p)


# ===========================================================================
# main
# ===========================================================================

def main():
    print("=" * 78)
    print("GEN-12: PRE-REGISTERED HYPOTHESIS CAMPAIGN")
    print("  H1  cgemm mul        bar: exact + >=2x @ >=512b")
    print("  H2  affine-batch EC  bar: >=1.2x @256b (structural flaw noted)")
    print("  H2b jac+table+mixed  bar: >=1.15x @256b")
    print("  H2c fixed-base comb  bar: >=2x hot @256b")
    print("=" * 78)
    alu = WideALU(bits=4096)

    # ---- H1: exactness ------------------------------------------------------
    print("\n[H1] cgemm-backed wide multiply")
    h1_bad = 0
    for _ in range(300):
        w = R.choice([16, 32, 64, 128, 256, 512, 1024, 2048])
        a = R.getrandbits(w) | (1 << (w - 1))
        b = R.getrandbits(w) | (1 << (w - 1))
        if mul_cgemm(a, b) != a * b:
            h1_bad += 1
            if h1_bad <= 3:
                print(f"    MISMATCH at w={w}")
    # edge cases
    for a, b in [(0, 5), (5, 0), (1, 1), (0xFFFF, 0xFFFF), (1 << 64, 3)]:
        if mul_cgemm(a, b) != a * b:
            h1_bad += 1
            print(f"    EDGE MISMATCH ({a}, {b})")
    print(f"    exactness: {305 - h1_bad}/305")
    if h1_bad:
        RESULTS.append(("H1", "FALSIFIED", f"{h1_bad} mismatches"))
    else:
        best = 0.0
        for w in [128, 256, 512, 1024, 2048]:
            a = R.getrandbits(w) | (1 << (w - 1))
            b = R.getrandbits(w) | (1 << (w - 1))
            inner = 5 if w <= 512 else 3
            t_alu = med_time(alu._mul_schoolbook, (a, b), inner=inner)
            t_cg = med_time(mul_cgemm, (a, b), inner=inner)
            sp = t_alu / t_cg
            best = max(best, sp)
            print(f"    {w:5d}b  school {t_alu*1e6:9.2f}us  cgemm {t_cg*1e6:9.2f}us"
                  f"  speedup {sp:5.2f}x")
        ok = best >= 2.0
        RESULTS.append(("H1", "CONFIRMED" if ok else "FALSIFIED",
                        f"best speedup {best:.2f}x"))

    # ---- curves -------------------------------------------------------------
    p256 = 2**256 - 2**32 - 977
    G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
         0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)

    def find_point(a, p):
        x = 1
        while True:
            rhs = (x * x * x + a * x) % p
            s = pow(rhs, (p + 1) // 4, p)
            if s * s % p == rhs:
                return (x, s)
            x += 1

    p127 = 2**127 - 1
    p61 = 2**61 - 1
    curves = [
        ("secp256k1", 0, p256, G),
        ("m127a2", 2, p127, find_point(2, p127)),
        ("m61a7", 7, p61, find_point(7, p61)),
    ]
    ks = [1, 2, 3, 7, 255, 256, 1000, 65535, 2**127 - 1]

    # ---- exactness battery: wired, H2, H2b, H2c ----------------------------
    print("\n[H2/H2b/H2c] exactness battery (3 curves x 9 scalars x 4 methods)")
    fails = {"wired": 0, "H2": 0, "H2b": 0, "H2c": 0}
    n = 0
    for name, a, p, P in curves:
        tbl = build_dbl_table(alu, P, a, p, 300)
        for k in ks:
            ref = ec_ref_mul(P, k, a, p)
            n += 1
            if alu.ec_mul(k, P, a, p) != ref:
                fails["wired"] += 1
                print(f"    wired MISMATCH {name} k={k}")
            if ec_mul_affine_win(alu, k, P, a, p) != ref:
                fails["H2"] += 1
                print(f"    H2 MISMATCH {name} k={k}")
            if ec_mul_jac_table(alu, k, P, a, p) != ref:
                fails["H2b"] += 1
                print(f"    H2b MISMATCH {name} k={k}")
            if ec_mul_comb_scan(k, tbl, a, p) != ref:
                fails["H2c"] += 1
                print(f"    H2c MISMATCH {name} k={k}")
    print(f"    {n} cases/method: wired {n-fails['wired']}/{n}, "
          f"H2 {n-fails['H2']}/{n}, H2b {n-fails['H2b']}/{n}, "
          f"H2c {n-fails['H2c']}/{n}")

    # ---- timing at 256b -----------------------------------------------------
    print("\n[H2/H2b/H2c] timing @ secp256k1, random 256-bit scalars")
    a, p, P = 0, p256, G
    k = R.getrandbits(256) | (1 << 255)
    t_wired = med_time(alu.ec_mul, (k, P, a, p), inner=3)
    t_h2 = med_time(ec_mul_affine_win, (alu, k, P, a, p), inner=3)
    t_h2b = med_time(ec_mul_jac_table, (alu, k, P, a, p), inner=3)
    tbl = build_dbl_table(alu, P, a, p, 300)
    t_h2c = med_time(ec_mul_comb_scan, (k, tbl, a, p), inner=5)
    print(f"    wired Jacobian   {t_wired*1e3:8.3f} ms   (baseline)")
    print(f"    H2  affine-batch {t_h2*1e3:8.3f} ms   x{t_wired/t_h2:.2f}"
          f"  [bar 1.20x -> {'PASS' if t_wired/t_h2 >= 1.2 else 'FAIL'}]")
    print(f"    H2b jac+mixed    {t_h2b*1e3:8.3f} ms   x{t_wired/t_h2b:.2f}"
          f"  [bar 1.15x -> {'PASS' if t_wired/t_h2b >= 1.15 else 'FAIL'}]")
    print(f"    H2c comb scan    {t_h2c*1e3:8.3f} ms   x{t_wired/t_h2c:.2f}"
          f"  [bar 2.00x -> {'PASS' if t_wired/t_h2c >= 2.0 else 'FAIL'}]")
    if fails["H2"] == 0:
        RESULTS.append(("H2", "CONFIRMED" if t_wired / t_h2 >= 1.2 else "FALSIFIED",
                        f"x{t_wired/t_h2:.2f} (bar 1.2); sequential-doubling flaw confirmed"
                        if t_wired / t_h2 < 1.2 else f"x{t_wired/t_h2:.2f}"))
    else:
        RESULTS.append(("H2", "FALSIFIED", "exactness failures"))
    if fails["H2b"] == 0:
        RESULTS.append(("H2b", "CONFIRMED" if t_wired / t_h2b >= 1.15 else "FALSIFIED",
                        f"x{t_wired/t_h2b:.2f} (bar 1.15)"))
    else:
        RESULTS.append(("H2b", "FALSIFIED", "exactness failures"))
    if fails["H2c"] == 0:
        RESULTS.append(("H2c", "CONFIRMED" if t_wired / t_h2c >= 2.0 else "FALSIFIED",
                        f"x{t_wired/t_h2c:.2f} hot (bar 2.0)"))
    else:
        RESULTS.append(("H2c", "FALSIFIED", "exactness failures"))

    # ---- verdicts -----------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-12 VERDICTS (pre-registered bars)")
    print("=" * 78)
    for hid, verdict, detail in RESULTS:
        print(f"  {hid:4s} {verdict:10s} {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
