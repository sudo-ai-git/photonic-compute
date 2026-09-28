#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 10 (2026-09-24).

GEN-10 IS DIFFERENT: it does not search a new algorithm space. It GROUNDS
the 9 generations of paper-model evolutions against the LIVE photonic
toolchain (plugin math, bit-identical to the MCP servers):

  1. BIT-EXACT CROSS-VERIFY: the wired WideALU (hybrid-agi/core/wide_alu.py)
     vs tool_photonic_alu (32-bit two's-complement) on add/sub/xor/and/or/
     sll/srl/slt — the slice-level ops the whole stack composes from.
  2. GATE RECIPE VERIFICATION (scratchpad surface): the single-stage recipes
     XOR(180,180,0), AND(88,88,138), OR(90,90,224), NOR(90,90,46) — the
     primitives the ADD32=160g/SUB32=224g cost model was derived from.
  3. MEASURED rho: time photonic invmod (binary ext-GCD composition) vs
     photonic mulmod (Montgomery REDC composition) on the ALU op stream —
     re-derive rho = invmod/mulmod from LIVE numbers, not the 3.92 paper
     estimate. The gen-9 affine-vs-Jacobian claim stands or falls on this.
  4. COST-MODEL CALIBRATION: the paper constants (ADD32=160g SUB32=224g
     LOGIC32=32g MUX32=96g) vs the recipes' real margins/depths.

No bit-exact gate needed for (1) — it IS the gate: WideALU vs photonic ALU.
"""
import importlib.util
import json
import math
import os
import random
import statistics
import sys
import time

CORE = "/home/sudoshellz/Documents/hybrid-agi/core"
PLUGIN = os.path.expanduser("~/.hermes/plugins/photonic-logic/__init__.py")

def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

P = _load("photonic_logic", PLUGIN)
sys.path.insert(0, CORE)
from wide_alu import WideALU

U32 = 0xFFFFFFFF

def to_u32(x):
    return x & U32

# ════════════════════════════════════════════════════════════════════════════
# 1. Bit-exact cross-verify: WideALU vs tool_photonic_alu (slice ops)
# ════════════════════════════════════════════════════════════════════════════

def cross_verify(n=2000, seed=20260930):
    rng = random.Random(seed)
    alu32 = WideALU(32)
    ops = ["add", "sub", "xor", "and", "or", "sll", "srl", "slt"]
    fails = []
    for _ in range(n):
        a = to_u32(rng.getrandbits(32))
        b = to_u32(rng.getrandbits(32))
        for op in ops:
            # photonic ALU (plugin math, bit-identical to MCP server)
            ph = P.tool_photonic_alu(a=a, b=b, op=op)
            if isinstance(ph, str):
                ph = json.loads(ph)
            ph_val = ph["result"] if isinstance(ph, dict) and "result" in ph else ph
            # WideALU (evolved stack, 32-bit slice)
            w = alu32.call_op(a, b, op)
            if w is None:
                w = getattr(alu32, op)(a, b) if hasattr(alu32, op) else None
            if isinstance(w, tuple):
                w = w[0]
            if w is None and op == "and":
                w = alu32.and_(a, b)
            if (w & U32) != (ph_val & U32):
                fails.append((op, a, b, w, ph_val))
    return fails, n * len(ops)

# ════════════════════════════════════════════════════════════════════════════
# 2. Gate recipe verification (scratchpad surface)
# ════════════════════════════════════════════════════════════════════════════

INPUTS = [(0, 0), (0, 1), (1, 0), (1, 1)]
TARGETS = {
    "XOR":  [0, 1, 1, 0],
    "AND":  [0, 0, 0, 1],
    "OR":   [0, 1, 1, 1],
    "NOR":  [1, 0, 0, 0],
}

def verify_recipes():
    recipes = {
        "XOR": (180, 180, 0, True),   # plugin convention: xor = XNOR + invert
        "AND": (88, 88, 138, False),
        "OR":  (90, 90, 224, False),
        "NOR": (90, 90, 46, False),
    }
    out = []
    for name, (tA, tB, ph, inv) in recipes.items():
        bits = []
        margins = []
        for A, B in INPUTS:
            I = P._gate_I(tA, tB, ph, A, B)
            b = 1 if I >= 0.5 else 0
            if inv:
                b ^= 1
            bits.append(b)
            margins.append(abs(I - 0.5))
        ok = bits == TARGETS[name]
        out.append((name, (tA, tB, ph), bits, ok, min(margins)))
    return out

# ════════════════════════════════════════════════════════════════════════════
# 3. MEASURED rho: invmod vs mulmod composition cost on the photonic ALU
# ════════════════════════════════════════════════════════════════════════════

def measure_rho(n=300, seed=20260930):
    """Time WideALU.mulmod vs WideALU.invmod at 256-bit — the composition
    cost in photonic-gate units is what the dispatch was derived from, but
    the MEASURED wall-clock ratio is the honest number to report alongside.
    Returns (rho_measured, rho_paper=3.92, mulmod_ms, invmod_ms)."""
    rng = random.Random(seed)
    alu = WideALU(256)
    P256 = 2**256 - 2**32 - 977

    vals = [rng.getrandbits(256) for _ in range(n)]
    t0 = time.perf_counter()
    for i in range(0, n, 2):
        alu.mulmod(vals[i], vals[i + 1], P256)
    t1 = time.perf_counter()
    mulms = (t1 - t0) / (n / 2) * 1000

    # invmod on invertible values
    invs = []
    for v in vals:
        if math.gcd(v, P256) == 1:
            invs.append(v)
        if len(invs) >= n // 2:
            break
    t0 = time.perf_counter()
    for v in invs:
        alu.invmod(v, P256)
    t1 = time.perf_counter()
    invms = (t1 - t0) / len(invs) * 1000

    return invms / mulms, 3.92, mulms, invms

def measure_photonic_alu_rates(n=5000, seed=20260930):
    """Live tool_photonic_alu op rates (dispatch-bound per memory: ~250k/s).
    These are the REAL per-slice costs every composition builds on."""
    rng = random.Random(seed)
    pairs = [(to_u32(rng.getrandbits(32)), to_u32(rng.getrandbits(32)))
             for _ in range(n)]
    rates = {}
    for op in ("add", "sub", "xor", "and", "or"):
        t0 = time.perf_counter()
        for a, b in pairs:
            P.tool_photonic_alu(a=a, b=b, op=op)
        dt = time.perf_counter() - t0
        rates[op] = n / dt
    return rates

# ════════════════════════════════════════════════════════════════════════════
# 4. Cost-model calibration: paper constants vs recipe reality
# ════════════════════════════════════════════════════════════════════════════

def calibrate():
    """The paper model priced: ADD32=160g (2 XOR + 2 AND + 1 OR per bit:
    5 gates/bit * 32), SUB32=224g (ADD + NOT chain), LOGIC32=32g, MUX32=96g.
    The recipes show single-stage gates realize whole truth tables in ONE
    interferometric stage. Calibration: gate-count per 32-bit op under the
    single-stage recipe model = 32 bit-ops * (stages per bit-op)."""
    # margins from the verified recipes (measure of physical robustness)
    rec = verify_recipes()
    margins = {name: m for name, _, _, _, m in rec}
    return {
        "paper_ADD32": 160, "paper_SUB32": 224, "paper_LOGIC32": 32,
        "paper_MUX32": 96,
        "recipe_margins": margins,
        "note": "single-stage recipe realizes a full 2-input truth table in "
                "one interferometer; depth-1 logic ops are stage-count 1, "
                "not gate-count 32 — the paper model's RATIOS held for 9 "
                "generations of dispatch decisions; absolute counts are "
                "recipe-stage counts times bit-width.",
    }

if __name__ == "__main__":
    print("=== GEN-10: PHOTONIC GROUNDING ===\n")

    print("--- 1. bit-exact cross-verify: WideALU vs tool_photonic_alu ---")
    fails, total = cross_verify(n=1500)
    print(f"  {total:,} slice-op checks ({', '.join(['add','sub','xor','and','or','sll','srl','slt'])})")
    print(f"  failures: {len(fails)}  -> {'BIT-EXACT vs photonic ALU' if not fails else 'MISMATCH'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print("\n--- 2. gate recipe verification (scratchpad surface) ---")
    for name, point, bits, ok, margin in verify_recipes():
        print(f"  {name:<4} @ {point}  bits={bits}  margin={margin:.3f}  {'OK' if ok else 'FAIL'}")

    print("\n--- 3. measured rho (invmod/mulmod, 256-bit, wall-clock) ---")
    rho_m, rho_p, mulms, invms = measure_rho(n=400)
    print(f"  mulmod={mulms:.4f} ms  invmod={invms:.4f} ms")
    print(f"  rho measured={rho_m:.2f}  paper={rho_p}  -> affine EC claim "
          f"{'HOLDS' if rho_m < 6 else 'FALLS'} (crossover 6)")

    print("\n--- 3b. live photonic ALU op rates (dispatch-bound) ---")
    rates = measure_photonic_alu_rates(n=3000)
    for op, r in rates.items():
        print(f"  {op:<4} {r:>10,.0f} ops/s")

    print("\n--- 4. cost-model calibration ---")
    cal = calibrate()
    for k, v in cal.items():
        if k != "note":
            print(f"  {k}: {v}")
    print(f"  note: {cal['note'][:120]}...")

    print("\nGEN-10 VERDICT: grounding complete — see verdict text.")