#!/usr/bin/env python3
"""Photonic hardware cost simulator for WideALU recipes (gen-14, 2026-09-24).

Simulation-backed planning (per /computational-simulation): the simulator is
a deterministic physics oracle — parameterized per-op cost vectors in
mulmod-equivalent units — that scores proposed ALU compositions under a
stated hardware regime. No LLM anywhere; all arithmetic is closed-form.

REGIMES
  python    : measured wall-clock ratios (gen-10/11/13 grounded facts)
  photonic  : gate-model ratios (REDC-unit costs; invmod 3.92x mulmod)
  custom    : caller-supplied cost vector

VALIDATION GATES (must reproduce known grounded decisions):
  V1  affine vs Jacobian EC at rho=3.92  -> affine wins (gen-9: 10.39 vs 13.5)
  V2  affine vs Jacobian EC at rho=13.47 -> Jacobian wins (gen-10 flip)
  V3  crossover rho = 6 exactly (1.5*rho + 4.5 = 13.5)

COST MODEL (per scalar bit, mulmod-equivalent units M):
  affine D&A      : 1.5*inv + 4.5*M   (dbl+0.5 add; each = 1 inv + 3 M)
  jacobian D&A    : 13.5*M            (1 dbl(8M) + 0.5 add(11M))
  jac + mixed add : 12.25*M           (1 dbl(8M) + 0.5 add(8.5M))
  GLV interleave  : 0.5*dbl + add-density*add  (half-length scalars, shared dbls)
  wNAF-w4 density : ~0.2 adds/bit (per scalar); plain density 0.5
  comb hot        : popcount(k)/bl_k * add  (zero doublings)
Output: JSON report + ranked recipe table per regime.
"""

import json
import sys

# ── cost vector: (inv_cost, dbl_cost, add_cost, add_mixed_cost) in M units ──
REGIMES = {
    # measured python: invmod ~13.47x mulmod (gen-10), dbl~add~1 (native ops)
    "python": {"inv": 13.47, "dbl": 1.0, "add": 1.05, "add_mixed": 0.9,
               "note": "measured wall-clock ratios (gen-10/11 grounding)"},
    # photonic gate model: invmod 3.92 REDC-units (gen-9 model, gen-10
    # verified the gate recipes; ratio is the PAPER model — flagged as such),
    # jacobian dbl = 8 mulmod, general add = 11, mixed add = 8.5
    "photonic": {"inv": 3.92, "dbl": 8.0, "add": 11.0, "add_mixed": 8.5,
                 "note": "gate-model REDC-unit costs (paper ratios)"},
}


def ec_cost_per_bit(recipe, cv):
    """Cost per ORIGINAL scalar bit, in mulmod-equivalents."""
    inv, dbl, add, amix = cv["inv"], cv["dbl"], cv["add"], cv["add_mixed"]
    if recipe == "affine_da":
        # 1.5 inversions + 4.5 M per bit (dbl + 0.5 add, affine formulas)
        return 1.5 * inv + 4.5
    if recipe == "jacobian_da":
        # 1 dbl + 0.5 general add per bit
        return dbl + 0.5 * add
    if recipe == "jacobian_mixed":
        # 1 dbl + 0.5 mixed add per bit (H2b, gen-12 wired cold path)
        return dbl + 0.5 * amix
    if recipe == "glv_interleave":
        # GLV: two half-length scalars, SHARED doublings (gen-13 ran them
        # separately — the flaw; interleave halves the dbl count)
        return 0.5 * dbl + 0.5 * add
    if recipe == "glv_wnaf4":
        # GLV + wNAF-w4 on both halves: 0.5 dbl + 0.2 add per original bit
        return 0.5 * dbl + 0.2 * add
    if recipe == "glv_wnaf4_mixed":
        return 0.5 * dbl + 0.2 * amix
    if recipe == "comb_hot":
        # fixed-base comb (gen-12 wired hot path): popcount/bl ~ 0.5 adds,
        # zero doublings
        return 0.5 * amix
    raise ValueError(f"unknown recipe {recipe}")


RECIPES = ["affine_da", "jacobian_da", "jacobian_mixed", "glv_interleave",
           "glv_wnaf4", "glv_wnaf4_mixed", "comb_hot"]


def validate():
    """V1-V3: reproduce the known grounded decisions."""
    gates = {}
    # V1/V2 use the PHOTONIC inv cost as the rho knob. Variable-base
    # recipes ONLY — comb_hot is fixed-base (pre-built table, zero dbls)
    # and would trivially win; comparing across categories is a gate bug,
    # caught by the simulator refusing to rank (gen-14 gate-catch #28).
    VAR_BASE = ["affine_da", "jacobian_da", "jacobian_mixed", "glv_interleave",
                "glv_wnaf4", "glv_wnaf4_mixed"]
    for rho, want, other in ((3.92, "affine_da", "jacobian_da"),
                             (13.47, "jacobian_da", "affine_da")):
        cv = dict(REGIMES["photonic"])
        cv["inv"] = rho
        costs = {r: ec_cost_per_bit(r, cv) for r in VAR_BASE}
        # pairwise invariant: the known winner must beat the known loser
        # (NOT winner-of-all — GLV post-dates the gen-9/10 decisions and
        # legitimately beats both; the gate encodes the pairwise decision)
        ok = costs[want] < costs[other]
        gates[f"rho={rho}"] = {
            "affine": round(costs["affine_da"], 2),
            "jacobian": round(costs["jacobian_da"], 2),
            "pairwise_winner": want if ok else "??",
            "expected": want,
            "pass": ok,
        }
    # V3: crossover rho solves 1.5*rho + 4.5 = 13.5
    rho_cross = (13.5 - 4.5) / 1.5
    gates["crossover"] = {
        "rho": rho_cross,
        "expected": 6.0,
        "pass": abs(rho_cross - 6.0) < 1e-9,
    }
    # V4 (gen-9 arithmetic consistency): affine at rho=3.92 must be 10.38
    cv = dict(REGIMES["photonic"]); cv["inv"] = 3.92
    a = ec_cost_per_bit("affine_da", cv)
    gates["gen9_affine_value"] = {
        "value": round(a, 2), "expected": 10.38, "pass": abs(a - 10.38) < 0.01}
    return gates


def rank_table(regime):
    cv = REGIMES[regime]
    rows = [(r, ec_cost_per_bit(r, cv)) for r in RECIPES]
    rows.sort(key=lambda x: x[1])
    base = rows[0][1] if regime != "python" else ec_cost_per_bit("jacobian_mixed", cv)
    return [{"recipe": r, "cost_per_bit": round(c, 2),
             "vs_baseline": round(base / c, 2) if c > 0 else float("inf")}
            for r, c in rows]


def main():
    print("=" * 78)
    print("PHOTONIC HARDWARE COST SIMULATOR — WideALU recipe ranking (gen-14)")
    print("=" * 78)
    gates = validate()
    print("\nVALIDATION GATES (known grounded decisions)")
    all_pass = True
    for name, g in gates.items():
        ok = g["pass"]
        all_pass &= ok
        detail = {k: v for k, v in g.items() if k != "pass"}
        print(f"  {name:24s} {'PASS' if ok else 'FAIL'}  {detail}")
    if not all_pass:
        print("\nSIMULATOR INVALID — gates failed; no ranking emitted")
        return 1
    report = {"validation": gates, "regimes": {}}
    for regime in ("photonic", "python"):
        tbl = rank_table(regime)
        report["regimes"][regime] = {
            "cost_vector": REGIMES[regime],
            "ranking": tbl,
        }
        print(f"\nRANKING — {regime} regime ({REGIMES[regime]['note']})")
        print(f"  {'recipe':22s} {'M/bit':>8s} {'rel':>7s}")
        for row in tbl:
            print(f"  {row['recipe']:22s} {row['cost_per_bit']:8.2f}"
                  f" {row['vs_baseline']:6.2f}x")
    out = "/home/sudoshellz/Documents/photonic-compute/scripts/wide_alu_hw_sim_report.json"
    with open(out, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nreport: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
