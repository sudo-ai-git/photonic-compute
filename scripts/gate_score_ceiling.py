#!/usr/bin/env python3
"""gate_score_ceiling.py - is a plateaued gate score a SEARCH or a MODEL ceiling?

Run this BEFORE spending another evolution generation on a gate that has
plateaued, and BEFORE believing any proposed model that claims a higher score.

Background (see ~/.hermes/skills/photonic-evolution-pipeline/references/
gate-score-ceiling.md): the evolution pipeline reports AND/OR/NAND/NOR/MAJ3 at
score 0.8828 every run. That is NOT a search failure. Model A (one MZI per
input, phi = phi0 + thetaA*A + thetaB*B) has an analytic maximum of
margin 0.3536 -> score 0.8828 for every gate that needs a *threshold*. XOR and
XNOR reach margin 0.5 -> 1.0 because a half-cycle theta lands on a true
extremum of cos^2.

Two "fixes" were tried and BOTH were modeling artifacts, each initially
reporting a confident 1.0:

  1. A second "offset arm" per input whose phase rides the input value, which
     breaks the p01 == p10 degeneracy. This is not a linear 2x2 MZI. Two MZIs
     in series collapse algebraically to Model A (theta -> theta + delta).
  2. A hand-written 2-arm intensity formula with a bilinear cross-term. A real
     2x2 MZI has |a u + b v|^2, whose cross term is proportional to the input
     AMPLITUDES u*v*, not to the phases. A cross term built from phases
     describes a device that does not exist.

This script reproduces both artifacts, audits them, and shows they collapse.

Usage:
    python3 gate_score_ceiling.py            # full audit (~1 min)
    python3 gate_score_ceiling.py --quick    # Model A only, coarse grid
"""
import math
import cmath
import itertools
import sys

# --------------------------------------------------------------------------
# Truth tables
# --------------------------------------------------------------------------
TABLES = {
    "XOR":  [0, 1, 1, 0],
    "AND":  [0, 0, 0, 1],
    "OR":   [0, 1, 1, 1],
    "NAND": [1, 1, 1, 0],
    "NOR":  [1, 0, 0, 0],
    "XNOR": [1, 0, 0, 1],
}
ROWS2 = [(0, 0), (0, 1), (1, 0), (1, 1)]
ROWS3 = [(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)]


def intensity(phi_deg):
    """Model A intensity: I = cos^2(phi/2). Always in [0,1] by construction."""
    return math.cos(math.radians(phi_deg) / 2) ** 2


# --------------------------------------------------------------------------
# Scoring - identical formula to photonic_evolution_pipeline.py
# --------------------------------------------------------------------------
def score_rows(values, expected, invert):
    """values: list of I in truth-table order. Returns (ok, min_margin, score)."""
    ok = 0
    margins = []
    for val, exp in zip(values, expected):
        bit = 1 if val >= 0.5 else 0
        if invert:
            bit ^= 1
        if bit == exp:
            ok += 1
            margins.append(abs(val - 0.5))
    n = len(expected)
    if len(margins) != n:
        return 0, 0.0, 0.0
    mm = min(margins)
    return ok, mm, (ok / n) * 0.6 + (min(mm, 0.5) / 0.5) * 0.4


def invert_score(score, ok, n):
    """Read the margin back out of a reported score (diagnostic helper)."""
    return (score - (ok / n) * 0.6) / 0.4 * 0.5


# --------------------------------------------------------------------------
# MODEL A - one MZI per input. The current, real model.
# --------------------------------------------------------------------------
def model_a(theta_a, theta_b, phi0, a, b):
    return intensity(phi0 + theta_a * a + theta_b * b)


def model_a3(theta_a, theta_b, theta_c, phi0, a, b, c):
    return intensity(phi0 + theta_a * a + theta_b * b + theta_c * c)


def exhaust_model_a(step):
    """Exhaustive grid over Model A. Returns {gate: (ok, mm, score, params)}."""
    grid = list(range(0, 360, step))
    out = {}
    for tgt, exp in TABLES.items():
        best = (0, 0.0, 0.0, None)
        for ta in grid:
            for tb in grid:
                for p0 in grid:
                    vals = [model_a(ta, tb, p0, a, b) for a, b in ROWS2]
                    for inv in (False, True):
                        ok, mm, sc = score_rows(vals, exp, inv)
                        if (sc, ok, mm) > (best[2], best[0], best[1]):
                            best = (ok, mm, sc, (ta, tb, p0, inv))
        out[tgt] = best
    return out


def exhaust_model_a_maj3(step):
    """MAJ3 ceiling: single threshold on weight A+B+C."""
    grid = list(range(0, 360, step))
    best = (0, 0.0, 0.0, None)
    for ta in grid:
        for tb in grid:
            for tc in grid:
                for p0 in grid:
                    vals = [model_a3(ta, tb, tc, p0, a, b, c) for a, b, c in ROWS3]
                    exp = [1 if (a + b + c) >= 2 else 0 for a, b, c in ROWS3]
                    for inv in (False, True):
                        ok, mm, sc = score_rows(vals, exp, inv)
                        if (sc, ok, mm) > (best[2], best[0], best[1]):
                            best = (ok, mm, sc, (ta, tb, tc, p0, inv))
    return best


# --------------------------------------------------------------------------
# ARTIFACT 1 - the "second offset arm" (breaks p01 == p10)
# --------------------------------------------------------------------------
def artifact_offset_arm(t, phi0, a, b):
    """NOT a linear 2x2 MZI. The phase of the offset arm rides the input value
    but is DROPPED on the (1,1) row, so p01 != p10 and four independent phases
    become reachable. Reported score 1.0; physically meaningless."""
    t_a, t_b, d_a, d_b = t
    phi = phi0 + t_a * a + t_b * b
    # offset applies only when exactly one input is high
    if a + b == 1:
        phi += d_a * a + d_b * b
    return intensity(phi)


# --------------------------------------------------------------------------
# ARTIFACT 2 - bilinear cross-term not producible by a linear unitary
# --------------------------------------------------------------------------
def artifact_bilinear(f, g, a, b):
    """A hand-written 2-arm intensity whose cross term is built from PHASES.
    A real 2x2 MZI gives |a*u + b*v|^2, whose cross term is proportional to the
    input AMPLITUDES u*v*. This one is proportional to sin(D)*cos(alpha/2),
    which is a bilinear device that does not exist."""
    d = math.radians((f - g) * a)
    alpha = math.radians((f + g) * a)
    return (math.cos(d / 2) ** 2 * a
            + math.sin(d / 2) ** 2 * b
            + math.sin(d) * a * b * math.cos(alpha / 2))


# --------------------------------------------------------------------------
# LEGAL 2x2 MZI - two arms, A drives arm 1, B drives arm 2
# --------------------------------------------------------------------------
def legal_mzi_rows(leak_a, phase_a, leak_b, phase_b, port):
    """o0 = (x_A + x_B)/sqrt2, o1 = (x_A - x_B)/sqrt2, normalized to peak port
    power so I lives in [0,1] and the 0.5 threshold is meaningful."""
    raw = {}
    for a, b in ROWS2:
        xa = (leak_a if a == 0 else 1.0) * cmath.exp(1j * math.radians(phase_a * a))
        xb = (leak_b if b == 0 else 1.0) * cmath.exp(1j * math.radians(phase_b * b))
        o = (xa + xb) / math.sqrt(2) if port == 0 else (xa - xb) / math.sqrt(2)
        raw[(a, b)] = abs(o) ** 2
    peak = max(raw.values())
    if peak <= 0:
        return None
    return {k: v / peak for k, v in raw.items()}


def _unitary_err(u):
    """max|U^H U - I| for a 2x2 complex matrix (pure python, no numpy)."""
    uh = [[u[j][i].conjugate() for j in range(2)] for i in range(2)]
    prod = [[sum(uh[i][k] * u[k][j] for k in range(2)) for j in range(2)]
            for i in range(2)]
    ident = [[1.0 if i == j else 0.0 for j in range(2)] for i in range(2)]
    return max(abs(prod[i][j] - ident[i][j]) for i in range(2) for j in range(2))


def legal_mzi_element(phi0, delta):
    """A REAL Mach-Zehnder element.

    Both arm pairs share ONE differential phase, so the element has exactly
    2 degrees of freedom (common mode phi0, differential delta) and is unitary
    for every value of both:

        U = 1/sqrt2 [[ e^{i(phi0+d/2)},  i*e^{i(phi0-d/2)} ],
                    [ i*e^{i(phi0+d/2)},  e^{i(phi0-d/2)} ]]

    The i* on the cross terms is the fixed pi/2 the two arms pick up crossing.
    Omit it and you no longer have an MZI, you have a plain 2x2 phase mask.
    """
    s = math.sqrt(2)
    a = cmath.exp(1j * math.radians(phi0 + delta / 2)) / s
    b = cmath.exp(1j * math.radians(phi0 - delta / 2)) / s
    return [[a, 1j * b], [1j * a, b]]


def arbitrary_phase_mask(f1, f2, f3, f4):
    """A general 2x2 phase mask: 4 INDEPENDENT phases. Unitarity requires
    (f1-f2) == (f3-f4) mod 360 -- i.e. it must secretly reduce to legal_mzi_element.
    Give it four free phases and it stops being a physical MZI."""
    s = math.sqrt(2)
    return [[cmath.exp(1j * math.radians(f1)) / s,
             1j * cmath.exp(1j * math.radians(f3)) / s],
            [1j * cmath.exp(1j * math.radians(f2)) / s,
             cmath.exp(1j * math.radians(f4)) / s]]


# --------------------------------------------------------------------------
def audit_unitarity():
    print("=" * 72)
    print("AUDIT 1 - unitarity: how many degrees of freedom does the device have?")
    print("=" * 72)
    print("  A real MZI has 2 DOF (common mode phi0, differential delta) and is")
    print("  unitary for EVERY setting, because the i* cross term is fixed:")
    for phi0, delta in [(0, 0), (37.5, 90), (180, 270), (275.3, 143.7)]:
        e = _unitary_err(legal_mzi_element(phi0, delta))
        print(f"    legal MZI phi0={phi0:6.1f} delta={delta:6.1f} -> {e:.2e}")
    print("  A general 2x2 phase mask has 4 INDEPENDENT phases and is unitary only")
    print("  when (f1-f2)==(f3-f4); otherwise it is not a physical MZI:")
    for ph in [(0, 0, 0, 0), (0, 90, 0, 90), (30, 200, 150, 20)]:
        e = _unitary_err(arbitrary_phase_mask(*ph))
        f1, f2, f3, f4 = ph
        shared = abs(((f1 - f2) - (f3 - f4)) % 360) < 1e-9
        print(f"    mask {str(ph):22s} -> {e:.2e}   shared differential? {shared}")
    print("  => The audit: if your candidate needs FOUR independent phases, it is")
    print("     not one MZI. A real MZI is unitary to ~1e-16 at every setting.\n")


def audit_artifact_bilinear():
    print("=" * 72)
    print("AUDIT 2 - the un-normalized intensity artifact, caught in the act")
    print("=" * 72)
    print("  Two arms, both at unit amplitude, in phase:")
    s = math.sqrt(2)
    print(f"    |o0|^2 = |(1+1)/sqrt2|^2 = {abs((1 + 1) / s) ** 2:.3f}  <- EXCEEDS 1.0")
    print("  The score formula assumes I in [0,1] (threshold 0.5, margin")
    print("  |I-0.5|). Raw two-arm |o|^2 reaches 2.0 because the two arms carry")
    print("  unit power EACH; a score computed on un-normalized I is")
    print("  threshold-scaling, not physics.\n")
    # the config that reported a confident 1.0 un-normalized
    c = (1.0, 1.0, 90, 270)

    def row(A, B):
        xa = cmath.exp(1j * math.radians(c[2] * A))
        xb = cmath.exp(1j * math.radians(c[3] * B))
        return abs((xa + xb) / s) ** 2

    raw = [row(a, b) for a, b in ROWS2]
    peak = max(raw)
    print(f"  candidate (gA=gB=1.0, thA=90, thB=270) raw I: {[round(v, 3) for v in raw]}")
    ok, mm, sc = score_rows(raw, TABLES["AND"], True)
    print(f"    un-normalized: ok={ok}/4 mm={mm:.4f} score={sc:.4f}   <- looks PERFECT")
    norm = [v / peak for v in raw]
    ok2, mm2, sc2 = score_rows(norm, TABLES["AND"], True)
    print(f"    normalized   : ok={ok2}/4 mm={mm2:.4f} score={sc2:.4f}   <- AND COLLAPSES")
    print(f"    renormalized I = {[round(v, 3) for v in norm]}")
    print("  -> the 1.0 was a monotone ramp 2.0/1.0/1.0/0.0, not a gate.")
    print("     A real gate gives a flat high/low pattern. Artifact confirmed.\n")


def audit_artifact_offset_arm(step):
    print("=" * 72)
    print("AUDIT 3 - the offset-arm artifact vs. legal series 2-MZI")
    print("=" * 72)
    grid = list(range(0, 360, max(step, 15)))
    # (a) honest series: theta -> theta + delta, collapses to Model A
    best_series = (0, 0.0, 0.0)
    for d in grid:
        for ta in range(0, 181, 15):
            for tb in range(0, 181, 15):
                for p0 in grid:
                    vals = [model_a(ta + d, tb + d, p0, a, b) for a, b in ROWS2]
                    ok, mm, sc = score_rows(vals, TABLES["AND"], False)
                    if (sc, ok, mm) > (best_series[2], best_series[0], best_series[1]):
                        best_series = (ok, mm, sc)
    print(f"  series 2-MZI  (theta->theta+delta): AND best mm={best_series[1]:.4f} "
          f"score={best_series[2]:.4f}")
    print("  -> identical to Model A. Two MZIs in series change nothing.")
    # (b) the fake offset arm
    best_off = (0, 0.0, 0.0, None)
    for ta in (0, 180):
        for tb in (0, 180):
            for da in grid:
                for db in grid:
                    for p0 in grid:
                        vals = [artifact_offset_arm((ta, tb, da, db), p0, a, b)
                                for a, b in ROWS2]
                        ok, mm, sc = score_rows(vals, TABLES["AND"], False)
                        if (sc, ok, mm) > (best_off[2], best_off[0], best_off[1]):
                            best_off = (ok, mm, sc, (ta, tb, da, db, p0))
    print(f"  offset arm (drops delta on 11): AND mm={best_off[1]:.4f} "
          f"score={best_off[2]:.4f} params={best_off[3]}")
    print("  -> reports 1.0, but it is not a linear 2x2 MZI. It breaks p01==p10")
    print("     by DROPPING the offset on the (1,1) row - a modelling trick with")
    print("     no physical device behind it. Do not implement this.\n")


def audit_legal_family(leaks, phase_step):
    print("=" * 72)
    print("AUDIT 4 - legal 2x2 MZI family (per-input leakage + phase, both ports)")
    print("=" * 72)
    ph = list(range(0, 360, phase_step))
    print(f"  {'gate':5s} {'L':>5s} {'mm':>7s} {'score':>7s}")
    for tgt, exp in TABLES.items():
        best = (0, 0.0, 0.0, None)
        for leak in leaks:
            for pa in ph:
                for pb in ph:
                    for port in (0, 1):
                        rows = legal_mzi_rows(leak, pa, leak, pb, port)
                        if rows is None:
                            continue
                        vals = [rows[r] for r in ROWS2]
                        for inv in (False, True):
                            ok, mm, sc = score_rows(vals, exp, inv)
                            if (sc, ok, mm) > (best[2], best[0], best[1]):
                                best = (ok, mm, sc, (leak, pa, pb, port, inv))
        leak_used = best[3][0] if best[3] else 0
        db = -10 * math.log10(leak_used) if leak_used > 0 else 99.0
        print(f"  {tgt:5s} {db:5.1f} {best[1]:7.4f} {best[2]:7.4f}   "
              f"(best at ~{db:.0f} dB extinction)")
    print("  -> AND/NAND top out below 1.0 and only at terrible extinction")
    print("     (~3 dB, 50% leakage). At realistic >=13 dB they fall BELOW the")
    print("     current Model A ceiling. XOR/XNOR/OR/NOR reach 1.0 here, but")
    print("     that is the same half-cycle extremum Model A already uses.")
    print("     The real lever is a NONLINEARITY, not another MZI.\n")


def report_model_a(step):
    print("=" * 72)
    print(f"MODEL A ceiling (exhaustive, {step}-degree grid)")
    print("=" * 72)
    print(f"  {'gate':6s} {'ok':>5s} {'min_margin':>11s} {'score':>7s}  params")
    res = exhaust_model_a(step)
    for tgt in TABLES:
        ok, mm, sc, prm = res[tgt]
        print(f"  {tgt:6s} {ok:2d}/4 {mm:11.4f} {sc:7.4f}  {prm}")
    if step <= 10:
        # MAJ3 is 4-dimensional: 73^4 = 28M evaluations at step=5, which takes
        # ~15 min. It is symmetric (equal thetas) and the doc already records
        # 90/90/90/135 -> 0.3536, so verify it at a coarser grid and say so.
        maj_step = 15
        ok, mm, sc, prm = exhaust_model_a_maj3(maj_step)
        print(f"  {'MAJ3':6s} {ok:2d}/8 {mm:11.4f} {sc:7.4f}  {prm}"
              f"   [{maj_step}-deg grid: 4-D, 5-deg = 28M evals]")
    print()
    print("  -> 0.8828 IS the analytic maximum for every threshold gate.")
    print("     This is a MODEL ceiling, not a search failure. More iterations,")
    print("     finer grids, or smarter search cannot move it.\n")
    return res


def main():
    quick = "--quick" in sys.argv
    step = 15 if quick else 5
    leaks = [0.0, 0.05, 0.2, 0.5] if quick else \
            [0.0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5]
    pstep = 30 if quick else 10

    print("GATE SCORE CEILING AUDIT")
    print("A plateaued score is not evidence of a search failure.")
    print("This distinguishes a SEARCH ceiling from a MODEL ceiling, and")
    print("audits any candidate model that claims a higher score.\n")

    res = report_model_a(step)
    audit_unitarity()
    audit_artifact_bilinear()
    audit_artifact_offset_arm(step)
    audit_legal_family(leaks, pstep)

    print("=" * 72)
    print("VERDICT")
    print("=" * 72)
    and_mm = res["AND"][1]
    and_sc = res["AND"][2]
    print(f"  AND ceiling = margin {and_mm:.4f} -> score {and_sc:.4f}")
    print(f"  read back from score: mm = {invert_score(and_sc, 4, 4):.4f}")
    print("  This is CORRECT behaviour. The evolver is already at the optimum.")
    print("  Do NOT add MZIs. The only honest path to a higher score is a")
    print("  physical nonlinearity (saturable absorber, EO feedback,")
    print("  nonlinear ring) or optical-electronic regeneration.")


if __name__ == "__main__":
    main()
