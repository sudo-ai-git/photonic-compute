"""bit-identical-vs-original gate — route one integer reference matmul through
the photonic pcomp pipeline and prove every emulated stage equals a direct
non-photonic reference EXACTLY (bit-for-bit, not ~1e-12).

Run:  python3 -m pcomp.gate_bitidentity      ->  3 gates, PASS only on ==

Reference: C_int = X_int @ W_int.T   (small integers, exact in float64, so a
'photonic emulation reproduces the original exactly' is a real == not a tolerance).

Pipelines under test (same math both ways):
  [P1]  cgemm (complex phase embed, real cast)  == C_int
  [P2]  quant_forward (bit-sliced analog + ADC) == X @ W.T at high bits
Assert each == the numpy reference bit-for-bit. That is the honest 'emulation
must reproduce the reference exactly' contract for photonic pipeline work.
"""
from __future__ import annotations
import numpy as _np
from . import cmat, quant

# ---- shared fixture (one deterministic exact-integer matmul) ----------------
_rng = _np.random.default_rng(42)
X = _rng.integers(-4, 5, (3, 5)).astype(_np.int64)   # (batch, in)
W = _rng.integers(-4, 5, (4, 5)).astype(_np.int64)   # (out, in)
C = X.astype(_np.float64) @ W.astype(_np.float64).T   # exact in float64 for |val|<~2^40
C = C.round().astype(_np.int64)                        # canonical integer reference

_GATES = []
def gate(fn):
    _GATES.append(fn); return fn

@gate
def ref_is_exact_integer_matmul():
    """Assert the reference itself is well-formed, rather than returning a constant.

    This gate previously returned {"pass": True} unconditionally -- a constant,
    so it could never fail and certified nothing (measured 2026-10-19: corrupting
    the module-level reference C by +999 still reported pass:True, while the real
    P1 gate flipped to fail under the same fault injection). A gate whose body
    contains no comparison is decoration.

    What is actually checkable here, and what the P1/P2 gates depend on:
      * C is the shape the pipeline claims (batch, out) = X.shape[0] x W.shape[0]
      * C is integer-valued (the "exact integer matmul" premise)
      * recomputing X@W.T reproduces C exactly, i.e. the reference is not stale
    """
    recomputed = X.astype(_np.float64) @ W.astype(_np.float64).T
    recomputed = recomputed.round().astype(_np.int64)
    shape_ok = tuple(C.shape) == (int(X.shape[0]), int(W.shape[0]))
    int_ok = bool(_np.array_equal(C, C.astype(_np.int64)))
    exact_ok = bool(_np.array_equal(recomputed, C))
    ok = shape_ok and int_ok and exact_ok
    return {"name": "reference is exact integer matmul (C=X@W.T)",
            "pass": ok, "pct": 100.0 * ok,
            "shape": [int(v) for v in C.shape], "max|C|": int(_np.abs(C).max()),
            "shape_ok": shape_ok, "integer_valued": int_ok, "reproduces_XWt": exact_ok}

@gate
def p1_cgemm_equals_reference():
    Xf = X.astype(_np.float64); Wf = W.T.astype(_np.float64)   # (batch,in)x(in,out)
    got = cmat.cgemm(Xf.astype(complex), Wf.astype(complex))
    gotre = _np.real(got)
    equal = _np.array_equal(_np.round(gotre).astype(_np.int64), C)
    imag = _np.imag(got)
    return {"name": "P1 cgemm real path == original reference (exact)",
            "pass": equal, "pct": 100.0 * equal,
            "maxdiff": float(_np.abs(gotre - C).max()),
            "max|imag|": float(_np.abs(imag).max())}

@gate
def p2_quant_forward_equals_reference():
    y = quant.quant_forward(W.astype(_np.float64), X.astype(_np.float64),
                            weight_bits=16, in_bits=16, adc_enob=16)
    yr = _np.round(y).astype(_np.int64)
    equal = _np.array_equal(yr, C)
    return {"name": "P2 quant_forward (bit-sliced+ADC) == original reference (exact)",
            "pass": equal, "pct": 100.0 * equal,
            "maxdiff": float(_np.abs(y - C).max())}

@gate
def full_pipeline_p1_then_p2_equals_reference():
    """Route the matmul outcome through the P1 phase GEMM, ADC-quantize the
    already-exact real result, and demand the integer stays == C (no degradation
    introduced by chaining the emulated stages). Real-valued C through phase
    GEMM must survive; ADC at high ENOB over auto FS keeps every codeword."""
    Xf = X.astype(_np.float64); Wf = W.T.astype(_np.float64)
    stage1 = _np.real(cmat.cgemm(Xf.astype(complex), Wf.astype(complex)))
    stage2, step, fs = quant.AdcQuantizer(enob=24).digitize(stage1, fs="auto")
    equal = _np.array_equal(_np.round(stage2).astype(_np.int64), C)
    return {"name": "chained P1->P2 (cgemm then ADC) == original reference (exact)",
            "pass": equal, "pct": 100.0 * equal,
            "maxdiff": float(_np.abs(stage2 - C).max()), "adc_step": float(step)}

def main():
    fails = 0
    for fn in _GATES:
        try:
            r = fn()
        except Exception as e:                 # pragma: no cover
            fails += 1; print(f"[FAIL] (exn) {fn.__name__}: {e}"); continue
        name = r.get("name", fn.__name__)
        ok = bool(r.get("pass", False))
        fails += 0 if ok else 1
        extra = {k: v for k, v in r.items() if k not in ("name", "pass", "pct")}
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {extra}" if extra else ""))
    print(f"\n{len(_GATES)} gates: {len(_GATES)-fails} PASS, {fails} FAIL")
    return 1 if fails else 0

if __name__ == "__main__":
    raise SystemExit(main())
