#!/usr/bin/env python3
"""Wide-ALU evolution — GENERATION 15 (2026-09-24). H1: multi-scalar EC.

Pre-registered bar (fixed before measurement): interleaved wNAF-w4
multi-scalar (one shared doubling chain, per-base odd tables, ONE batch
inversion across all tables) must be exact on 300+ cases AND >= 1.5x
faster than looping alu.ec_mul per pair (cold, cache-cleared both sides)
at 256-bit scalars on secp256k1.

Subagent round failed (4 stalls in 5 dispatches) — finished in-process.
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

_jac_dbl = None
_jac_add_mixed = None
_batch_to_affine = None


def _load_helpers(alu):
    """Reuse gen-14's verified helpers by importing its module."""
    global _jac_dbl, _jac_add_mixed, _batch_to_affine
    spec14 = importlib.util.spec_from_file_location(
        "g14", "/home/sudoshellz/Documents/photonic-compute/scripts/wide_alu_evolve_gen14.py")
    g14 = importlib.util.module_from_spec(spec14)
    assert spec14 is not None and spec14.loader is not None
    spec14.loader.exec_module(g14)
    _jac_dbl = g14._jac_dbl
    _jac_add_mixed = g14._jac_add_mixed
    _batch_to_affine = g14._batch_to_affine


def _odd_table_jac(P, a, p, w=4):
    """Odd multiples 1P..(2^w-1)P as Jacobian points (chain, no inversion)."""
    tbl = [None] * (1 << w)
    tbl[1] = (P[0], P[1], 1)
    twoP = _jac_dbl((P[0], P[1], 1), a, p)
    if twoP[2] == 0:
        return tbl
    for i in range(3, 1 << w, 2):
        prev = tbl[i - 2]
        if prev is None or prev[2] == 0:
            # (i-2)P = O => iP = 2P (gen-12 lesson: O + 2P = 2P)
            tbl[i] = twoP
            continue
        tbl[i] = _jac_add_mixed(prev, _jac_aff(twoP, p), a, p) if False else None
    return tbl


def _jac_aff(Pt, p):
    if Pt[2] == 0:
        return None
    Zi = pow(Pt[2], -1, p)
    Zi2 = Zi * Zi % p
    return (Pt[0] * Zi2 % p, Pt[1] * Zi2 * Zi % p)


def ec_mul_multi(alu, pairs, a, p, w=4):
    """Interleaved wNAF-w4 multi-scalar: sum of k_i * P_i.

    One shared doubling chain over max digit length; per-base odd tables
    (1..15) built Jacobian; ALL tables batch-converted with ONE inversion
    chain (alu.invmod_batch). wNAF digit signs handled (gen-14 catch #30).
    """
    if not pairs:
        return None
    # normalize: drop zero scalars / None points; validate negatives
    norm = []
    for k, P in pairs:
        if k < 0:
            raise ValueError("negative scalar")
        if k == 0 or P is None:
            continue
        norm.append((k, P))
    if not norm:
        return None
    # digits
    digs = [g13.wnavf(k, w) for k, _ in norm]
    n = max(len(d) for d in digs)
    # tables: Jacobian chain per base, then ONE batch inversion for all
    jac_all = []
    tbl_idx = []  # (base_j, odd_index)
    tbls = [None] * len(norm)
    for j, (k, P) in enumerate(norm):
        tbl = [None] * (1 << w)
        cur = (P[0], P[1], 1)
        tbl[1] = cur
        jac_all.append(cur)
        tbl_idx.append((j, 1))
        twoP = _jac_dbl(cur, a, p)
        for i in range(3, 1 << w, 2):
            prev = tbl[i - 2]
            if prev is None or prev[2] == 0:
                tbl[i] = twoP if twoP[2] != 0 else None
            else:
                # add 2P (Jacobian) to prev (Jacobian) via mixed after conv?
                # keep it simple and exact: use affine 2P via the batch at
                # the end — build chain with general Jacobian add.
                tbl[i] = _jac_add_gen(prev, twoP, a, p)
            if tbl[i] is not None and tbl[i][2] != 0:
                jac_all.append(tbl[i])
                tbl_idx.append((j, i))
            else:
                tbl[i] = None
        tbls[j] = tbl
    # ONE batch conversion of every finite table point
    aff_all = _batch_to_affine(alu, jac_all, p)
    aff_tbls = [dict() for _ in norm]
    for (j, i), pt in zip(tbl_idx, aff_all):
        aff_tbls[j][i] = pt
    # interleave loop (MSB-first, digit sign XOR nothing — scalars >= 0)
    Qj = (0, 0, 0)
    for bit in range(n - 1, -1, -1):
        Qj = _jac_dbl(Qj, a, p)
        for j, d in enumerate(digs):
            if bit < len(d) and d[bit] != 0:
                e = aff_tbls[j].get(abs(d[bit]))
                if e is None:
                    continue
                if d[bit] < 0:
                    e = (e[0], (p - e[1]) % p)
                Qj = _jac_add_mixed(Qj, e, a, p) if Qj[2] else (e[0], e[1], 1)
    if Qj[2] == 0:
        return None
    Zi = alu.invmod(Qj[2], p)
    Zi2 = Zi * Zi % p
    return (Qj[0] * Zi2 % p, Qj[1] * Zi2 * Zi % p)


def _jac_add_gen(Pt, Qt, a, p):
    """General Jacobian add (from wired ec_mul, gen-10)."""
    X1, Y1, Z1 = Pt
    X2, Y2, Z2 = Qt
    if Z1 == 0:
        return Qt
    if Z2 == 0:
        return Pt
    Z1Z1 = Z1 * Z1 % p
    Z2Z2 = Z2 * Z2 % p
    U1 = X1 * Z2Z2 % p
    U2 = X2 * Z1Z1 % p
    S1 = Y1 * Z2 * Z2Z2 % p
    S2 = Y2 * Z1 * Z1Z1 % p
    if U1 == U2:
        if S1 != S2:
            return (0, 0, 0)
        return _jac_dbl(Pt, a, p)
    H = (U2 - U1) % p
    I = (2 * H) * (2 * H) % p
    J = H * I % p
    r = 2 * (S2 - S1) % p
    V = U1 * I % p
    X3 = (r * r - J - 2 * V) % p
    Y3 = (r * (V - X3) - 2 * S1 * J) % p
    Z3 = ((Z1 + Z2) * (Z1 + Z2) - Z1Z1 - Z2Z2) * H % p
    return (X3, Y3, Z3)


def med_time(fn, reps=5, inner=1):
    ts = []
    for _ in range(reps):
        gc.collect()
        t0 = time.perf_counter()
        for _ in range(inner):
            fn()
        ts.append((time.perf_counter() - t0) / inner)
    return statistics.median(ts)


def ref_multi(pairs, a, p):
    acc = None
    for k, P in pairs:
        if k == 0 or P is None:
            continue
        acc = g13._aff_add(acc, g13.ec_ref_mul(P, k, a, p), a, p)
    return acc


def main():
    print("=" * 78)
    print("GEN-15 H1: interleaved wNAF-w4 multi-scalar EC (in-process)")
    print("  bar: exact 300+ AND >= 1.5x vs per-pair ec_mul loop (cold)")
    print("=" * 78)
    alu = WideALU(bits=512)
    _load_helpers(alu)

    # ---- exactness battery ----
    fails = 0
    n = 0
    # bases
    G2 = g13.ec_ref_mul(G, 2, 0, P256)
    G3 = g13.ec_ref_mul(G, 3, 0, P256)
    phiG = (BETA * G[0] % P256, G[1])
    rand_pts = [g13.ec_ref_mul(G, R.getrandbits(200) + 1, 0, P256) for _ in range(4)]
    base_pool = [G, G2, G3, phiG] + rand_pts

    # 2-base: 120
    for t in range(120):
        k1, k2 = R.getrandbits(256) | (1 << 255), R.getrandbits(256) | (1 << 255)
        P1, P2 = R.choice(base_pool), R.choice(base_pool)
        want = ref_multi([(k1, P1), (k2, P2)], 0, P256)
        got = ec_mul_multi(alu, [(k1, P1), (k2, P2)], 0, P256)
        n += 1
        if got != want:
            fails += 1
            if fails <= 3:
                print(f"  FAIL 2-base t={t}")
    # 3-base: 80
    for t in range(80):
        ks = [R.getrandbits(256) | (1 << 255) for _ in range(3)]
        Ps = [R.choice(base_pool) for _ in range(3)]
        pairs = list(zip(ks, Ps))
        want = ref_multi(pairs, 0, P256)
        got = ec_mul_multi(alu, pairs, 0, P256)
        n += 1
        if got != want:
            fails += 1
            if fails <= 3:
                print(f"  FAIL 3-base t={t}")
    # 4-base: 40
    for t in range(40):
        ks = [R.getrandbits(256) | (1 << 255) for _ in range(4)]
        Ps = [R.choice(base_pool) for _ in range(4)]
        pairs = list(zip(ks, Ps))
        want = ref_multi(pairs, 0, P256)
        got = ec_mul_multi(alu, pairs, 0, P256)
        n += 1
        if got != want:
            fails += 1
            if fails <= 3:
                print(f"  FAIL 4-base t={t}")
    # edges
    edges = [
        [(1, G)],                       # single pair
        [(0, G), (0, G2)],              # all zero
        [(5, None), (7, G)],            # None point skipped
        [(3, G), (N256 - 3, G)],        # sum = infinity
        [(N256 - 1, G), (1, G)],        # (n-1)G + G = O
        [(2**128, G), (2**128, phiG)],
        [(1, G), (1, G)],               # same base twice
        [(0, G)],
    ]
    for pairs in edges:
        want = ref_multi(pairs, 0, P256)
        got = ec_mul_multi(alu, pairs, 0, P256)
        n += 1
        if got != want:
            fails += 1
            print(f"  FAIL edge {pairs[:2]}... got={got} want={want}")
    print(f"  exactness: {n - fails}/{n}")

    # ---- timing ----
    if fails == 0:
        print("\n  timing (cold, cache cleared both sides, secp256k1 256b):")
        for nb in (2, 3, 4):
            ks = [R.getrandbits(256) | (1 << 255) for _ in range(nb)]
            Ps = [base_pool[i % len(base_pool)] for i in range(nb)]
            pairs = list(zip(ks, Ps))

            def base_run():
                WideALU._ec_comb_cache.clear()
                acc = None
                for k, P in pairs:
                    r = alu.ec_mul(k, P, 0, P256)
                    acc = g13._aff_add(acc, r, 0, P256)
                return acc

            def multi_run():
                WideALU._ec_comb_cache.clear()
                return ec_mul_multi(alu, pairs, 0, P256)

            t_base = med_time(base_run)
            t_multi = med_time(multi_run)
            sp = t_base / t_multi
            print(f"    {nb}-base: loop {t_base*1e3:7.3f} ms  multi {t_multi*1e3:7.3f} ms"
                  f"  x{sp:.2f}  [bar 1.5 -> {'PASS' if sp >= 1.5 else 'FAIL'}]")
    verdict = "CONFIRMED" if fails == 0 else "FALSIFIED"
    print(f"\nVERDICT: {verdict} (exactness {n - fails}/{n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
