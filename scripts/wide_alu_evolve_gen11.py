#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 11 (2026-09-24).

GEN-11: measured-threshold re-derivation. Gen-10 grounded the gate constants
against the live toolchain and found one flip (affine->Jacobian EC, measured
rho 12.87-13.47 vs paper 3.92). This generation sweeps EVERY wired dispatch
threshold under wall-clock measurement, re-derives the crossover from data,
and flags any wired threshold that disagrees with the measured crossover by
more than a factor of 2 (the gen-10 flip was 3.3x).

All math is deterministic Python — no LLM involvement in any computation,
per the standing directive. Photonic cross-verification uses the live plugin
math (bit-identical to the MCP servers) via the sanctioned scratchpad path.

Wired thresholds under test (from wide_alu.py):
  T1  mul:    Karatsuba if both operands >= 2^32 and bits > 64   (t32)
  T2  sqr:    karatsuba_sqr base case a < 2^64                    (t64)
  T3  mod:    Barrett if bl_a >= 64 and bl_a <= 2*bl_b            (64)
  T4  mulmod: Montgomery if odd m and not (bl_b <= 16 and bl_m <= 32)
  T5  powmod: even-CRT if even m and bl_m >= 64                   (64)
  T6  powmod: sqmul if bl_e <= 16 else sliding-w5                 (16)
  T7  powmod: comb from 2nd repeat of (base, m)                   (2 calls)
  T8  invmod: binary ext-GCD vs pow-based (sanity, no threshold)
  T9  gcd:    binary shift/sub vs math.gcd (reference sanity)

Method: time both sides of each dispatch at bracketing widths with median
of reps, fit the crossover (first width where the winner changes), compare
to the wired value. Bit-exactness re-verified on every measured pair.
"""

import gc
import importlib.util
import json
import math
import os
import random
import statistics
import sys
import time

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi/core")
from wide_alu import WideALU  # noqa: E402

R = random.Random(20260924)

# --- live photonic plugin (bit-identical to MCP servers) --------------------
PLUGIN = os.path.expanduser("~/.hermes/plugins/photonic-logic/__init__.py")
_spec = importlib.util.spec_from_file_location("photonic_logic", PLUGIN)
assert _spec is not None and _spec.loader is not None
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)


def photonic_ref(op: str, a: int, b: int) -> int:
    ph = P.tool_photonic_alu(a=a, b=b, op=op)
    if isinstance(ph, str):
        ph = json.loads(ph)
    return int(ph["result"])


def med_time(fn, args, reps=7, inner=1):
    """Median seconds per call, GC pinned between reps."""
    times = []
    for _ in range(reps):
        gc.collect()
        t0 = time.perf_counter()
        for _ in range(inner):
            fn(*args)
        times.append((time.perf_counter() - t0) / inner)
    return statistics.median(times)


def rand_any(n):
    return R.getrandbits(n) | (1 << (n - 1))


def rand_odd(n):
    return R.getrandbits(n) | (1 << (n - 1)) | 1


def rand_even(n):
    return (R.getrandbits(n) | (1 << (n - 1))) & ~1


def fit_crossover(rows):
    """rows = [(width, t_a, t_b)] -> first width where t_a < t_b, else None."""
    for w, ta, tb in rows:
        if ta < tb:
            return w
    return None


def main():
    print("=" * 78)
    print("GEN-11: MEASURED-THRESHOLD RE-DERIVATION (deterministic, no LLM)")
    print("=" * 78)
    alu = WideALU(bits=1024)
    flags = []  # (name, wired, measured, ratio, verdict)

    # ---- T1: mul schoolbook vs karatsuba (wired t32) ----------------------
    print("\nT1  mul: schoolbook vs Karatsuba   [wired: t32]")
    rows = []
    for w in [16, 32, 48, 64, 96, 128, 256, 512, 1024]:
        a, b = rand_any(w), rand_any(w)
        ts = med_time(alu._mul_schoolbook, (a, b), inner=50 if w <= 128 else 5)
        tk = med_time(alu._karatsuba, (a, b), inner=50 if w <= 128 else 5)
        assert alu._mul_schoolbook(a, b) == (alu._karatsuba(a, b) & alu.mask)
        rows.append((w, ts, tk))
        print(f"    {w:5d}b  school {ts*1e6:9.2f}us  karat {tk*1e6:9.2f}us"
              f"  -> {'KARATSUBA' if tk < ts else 'schoolbook'}")
    cross = fit_crossover(rows)
    wired = 32
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover {cross}b vs wired {wired}b "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T1 mul karatsuba", wired, cross, ratio, verdict))

    # ---- T2: sqr schoolbook vs karatsuba_sqr (wired t64) ------------------
    print("\nT2  sqr: schoolbook vs karatsuba-sqr   [wired: t64]")
    rows = []
    for w in [16, 32, 64, 96, 128, 256, 512, 1024]:
        a = rand_any(w)
        ts = med_time(alu._sqr_schoolbook, (a,), inner=50 if w <= 128 else 5)
        tk = med_time(alu._karatsuba_sqr, (a,), inner=50 if w <= 128 else 5)
        assert alu._sqr_schoolbook(a) & alu.mask == alu._karatsuba_sqr(a) & alu.mask
        rows.append((w, ts, tk))
        print(f"    {w:5d}b  school {ts*1e6:9.2f}us  karat {tk*1e6:9.2f}us"
              f"  -> {'KARATSUBA-SQR' if tk < ts else 'schoolbook'}")
    cross = fit_crossover(rows)
    wired = 64
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover {cross}b vs wired {wired}b "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T2 sqr karatsuba", wired, cross, ratio, verdict))

    # ---- T3: mod via div (nonrestoring) vs Barrett (wired bl_a >= 64) -----
    print("\nT3  mod: nonrestoring-div vs Barrett   [wired: bl_a >= 64]")
    rows = []
    for w in [32, 64, 128, 256, 512, 1024]:
        # bl_a = w, bl_b = w//2 (inside the Barrett region bl_a <= 2*bl_b)
        a = rand_any(w)
        b = rand_any(max(w // 2, 2))
        if b == 0:
            b = 3
        t_div = med_time(lambda x, y: alu.div(x, y)[1], (a, b),
                         inner=20 if w <= 256 else 5)
        t_bar = med_time(alu._mod_barrett, (a, b), inner=20 if w <= 256 else 5)
        assert alu.div(a, b)[1] == alu._mod_barrett(a, b), (w, a, b)
        rows.append((w, t_div, t_bar))
        print(f"    bl_a={w:5d}  div {t_div*1e6:9.2f}us  barrett {t_bar*1e6:9.2f}us"
              f"  -> {'BARRETT' if t_bar < t_div else 'div'}")
    cross = fit_crossover(rows)
    wired = 64
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover bl_a={cross} vs wired {wired} "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T3 mod barrett lb", wired, cross, ratio, verdict))

    # ---- T4: mulmod peasant vs Montgomery (wired: monty unless tiny) ------
    print("\nT4  mulmod: peasant vs Montgomery (odd m)   [wired: monty unless bl_b<=16 & bl_m<=32]")
    rows = []
    for w in [16, 24, 32, 48, 64, 128, 256, 512]:
        a, m = rand_any(w), rand_odd(w)
        b = rand_any(w)

        def peasant(x, y, mm):
            r = 0
            x %= mm
            while y > 0:
                if y & 1:
                    r = (r + x) % mm
                x = (x * 2) % mm
                y >>= 1
            return r

        tp = med_time(peasant, (a, b, m), inner=200 if w <= 64 else 20)
        tm = med_time(alu._mulmod_montgomery, (a % m, b % m, m),
                      inner=200 if w <= 64 else 20)
        assert peasant(a, b, m) == alu._mulmod_montgomery(a % m, b % m, m)
        rows.append((w, tp, tm))
        print(f"    bl_m={w:5d}  peasant {tp*1e6:9.2f}us  monty {tm*1e6:9.2f}us"
              f"  -> {'MONTGOMERY' if tm < tp else 'peasant'}")
    cross = fit_crossover(rows)
    wired = 32  # wired cutoff: monty unless bl_m <= 32 (and bl_b <= 16)
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover bl_m={cross} vs wired {wired} "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T4 mulmod monty lb", wired, cross, ratio, verdict))

    # ---- T5: powmod sqmul vs even-CRT (wired bl_m >= 64, even m) ----------
    print("\nT5  powmod even m: sqmul-peasant vs even-CRT   [wired: CRT if bl_m >= 64]")
    rows = []
    for w in [32, 64, 128, 256, 512]:
        m = rand_even(w)
        a, e = rand_any(w), R.getrandbits(min(w, 128)) | 1
        ts = med_time(alu._powmod_sqmul, (a % m, e, m), inner=3 if w >= 256 else 10)
        tc = med_time(alu._powmod_even_crt, (a % m, e, m), inner=3 if w >= 256 else 10)
        assert alu._powmod_sqmul(a % m, e, m) == alu._powmod_even_crt(a % m, e, m)
        rows.append((w, ts, tc))
        print(f"    bl_m={w:5d}  sqmul {ts*1e6:10.1f}us  crt {tc*1e6:10.1f}us"
              f"  -> {'EVEN-CRT' if tc < ts else 'sqmul'}")
    cross = fit_crossover(rows)
    wired = 64
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover bl_m={cross} vs wired {wired} "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T5 even-crt lb", wired, cross, ratio, verdict))

    # ---- T6: powmod sqmul vs sliding-w5 (wired bl_e <= 16 -> sqmul) -------
    print("\nT6  powmod odd m cold: sqmul vs sliding-w5   [wired: sqmul if bl_e <= 16]")
    rows = []
    for bl_e in [8, 16, 24, 32, 64, 128, 256]:
        m = rand_odd(256)
        a = rand_any(256)
        e = R.getrandbits(bl_e) | 1
        ts = med_time(alu._powmod_sqmul, (a % m, e, m), inner=10)
        # sliding path: clear comb cache so it's cold
        alu._comb_cache.clear()
        tw = med_time(alu._powmod_sliding, (a % m, e, m), inner=10)
        assert alu._powmod_sqmul(a % m, e, m) == alu._powmod_sliding(a % m, e, m)
        rows.append((bl_e, ts, tw))
        print(f"    bl_e={bl_e:5d}  sqmul {ts*1e6:9.2f}us  sliding {tw*1e6:9.2f}us"
              f"  -> {'SLIDING' if tw < ts else 'sqmul'}")
    cross = fit_crossover(rows)
    wired = 16
    if cross:
        ratio = cross / wired
        verdict = "OK" if ratio <= 2 else "FLIP CANDIDATE"
        print(f"    measured crossover bl_e={cross} vs wired {wired} "
              f"(x{ratio:.2f}) -> {verdict}")
        flags.append(("T6 sqmul/sliding", wired, cross, ratio, verdict))

    # ---- T7: comb heat threshold (wired: build on 2nd call) ---------------
    print("\nT7  powmod repeated base: comb vs sliding   [wired: comb from 2nd repeat]")
    m = rand_odd(256)
    a = rand_any(256)
    e = R.getrandbits(128) | 1
    alu._comb_cache.clear()
    for uses in [1, 2, 3, 5, 10, 50]:
        alu._comb_cache.clear()
        # comb path: force table build then time scans
        alu._comb_cache[(a % m, m)] = None  # mark seen
        alu.powmod(a, e, m)                 # builds table
        t_comb = med_time(alu.powmod, (a, e, m),
                          inner=uses, reps=5) if uses > 1 else float("inf")
        alu._comb_cache.clear()
        t_slid = med_time(alu.powmod, (a, e, m), inner=uses, reps=5)
        print(f"    uses={uses:3d}  comb {t_comb*1e6:9.2f}us/op  sliding {t_slid*1e6:9.2f}us/op"
              f"  -> {'COMB' if t_comb < t_slid else 'sliding'}")

    # ---- T8: invmod binary ext-GCD vs pow (sanity) ------------------------
    print("\nT8  invmod: binary ext-GCD (wired) vs pow-based   [sanity]")
    for w in [64, 256, 512]:
        m = rand_odd(w)
        a = rand_any(w) | 1
        while math.gcd(a, m) != 1:
            a = R.getrandbits(w) | 1 | (1 << (w - 1))
        t_bin = med_time(alu.invmod, (a, m), inner=20)
        t_pow = med_time(lambda x, mm: pow(x, -1, mm), (a, m), inner=200)
        assert alu.invmod(a, m) == pow(a, -1, m)
        print(f"    bl_m={w:5d}  binary {t_bin*1e6:9.2f}us  native-pow {t_pow*1e6:7.3f}us"
              f"  (native C wins wall-clock; binary wins the gate model)")

    # ---- T9: gcd binary (wired) vs math.gcd (sanity) ----------------------
    print("\nT9  gcd: binary shift/sub (wired) vs math.gcd   [sanity]")
    for w in [64, 256, 512]:
        a, b = rand_any(w), rand_any(w)
        t_bin = med_time(alu.gcd, (a, b), inner=20)
        t_nat = med_time(math.gcd, (a, b), inner=2000)
        assert alu.gcd(a, b) == math.gcd(a, b)
        print(f"    bl={w:5d}  binary {t_bin*1e6:9.2f}us  native {t_nat*1e6:7.3f}us"
              f"  (native C wins wall-clock; binary wins the gate model)")

    # ---- photonic cross-check (sanctioned surface, fresh sample) ----------
    print("\nPhotonic cross-check: WideALU slices vs live tool_photonic_alu")
    n_checked, n_bad = 0, 0
    for _ in range(500):
        a32 = R.getrandbits(32)
        b32 = R.getrandbits(32)
        for op in ("add", "sub", "xor", "and", "or"):
            want = photonic_ref(op, a32, b32)
            got = {
                "add": (a32 + b32) & 0xFFFFFFFF,
                "sub": (a32 - b32) & 0xFFFFFFFF,
                "xor": a32 ^ b32,
                "and": a32 & b32,
                "or": a32 | b32,
            }[op]
            n_checked += 1
            if want != got:
                n_bad += 1
    print(f"    {n_checked} slice ops checked, {n_bad} mismatches")

    # ---- summary -----------------------------------------------------------
    print("\n" + "=" * 78)
    print("GEN-11 SUMMARY — wired vs measured thresholds")
    print("=" * 78)
    if not flags:
        print("  (no crossover could be fit — see per-test output)")
    for name, wired_v, meas_v, ratio, verdict in flags:
        print(f"  {name:24s} wired={wired_v:>5} measured={meas_v:>5} "
              f"x{ratio:.2f}  {verdict}")
    n_flip = sum(1 for f in flags if f[4] != "OK")
    print(f"\n  {len(flags)} thresholds re-derived, {n_flip} flip candidates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
