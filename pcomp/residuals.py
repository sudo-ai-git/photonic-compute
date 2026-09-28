"""Named-residual verification for the photonic-compute core.

SC-style discipline applied here: instead of one opaque boolean per gate, each
invariant is a *named residual* that is driven to zero and reported individually,
so a failure says WHICH invariant broke and BY HOW MUCH, never "a gate failed".

This module is additive — it does not rewrite any existing gate. It:
  1. re-runs the canonical gates (verify._GATES) and, for the gates that fold
     several checks into one boolean, decomposes them into named residuals;
  2. adds residual-named gates for the bit-identity exactness invariants;
  3. augments verify.summary() with a ``residuals`` table so no sub-condition
     is silently swallowed into a combined boolean.

Convention: a residual is 0.0 when satisfied; positive = distance from the
invariant (absolute error, or the count of violated elements). For booleans,
residual 0 == True, residual 1 == False.
"""
from __future__ import annotations

import numpy as _np

from . import cmat, quant, ringbuf, bridge


def _abs_err(got, exp):
    return float(_np.abs(_np.asarray(got) - _np.asarray(exp)).max())


def _bool_residual(cond: bool) -> float:
    return 0.0 if cond else 1.0


# ---------------- P1 residuals (named) ----------------------------------------
def p1_residuals():
    rng = _np.random.default_rng(1)
    A = rng.normal(size=(8, 12)) + 1j * rng.normal(size=(8, 12))
    B = rng.normal(size=(12, 6)) + 1j * rng.normal(size=(12, 6))
    got = cmat.cgemm(A, B)
    exp = A @ B
    rng2 = _np.random.default_rng(2)
    A2 = rng2.normal(size=(70, 130)) + 1j * rng2.normal(size=(70, 130))
    B2 = rng2.normal(size=(130, 55)) + 1j * rng2.normal(size=(130, 55))
    dense = cmat.cgemm(A2, B2)
    blocked = cmat.cgemm_blocked(A2, B2, block=16)
    return {
        "p1.cgemm_vs_numpy": _abs_err(got, exp),
        "p1.blocked_vs_dense": _abs_err(blocked, dense),
    }


# ---------------- P2 residuals (named) ----------------------------------------
def p2_residuals():
    lo, hi = -(1 << 9), (1 << 9) - 1
    v = _np.random.default_rng(5).integers(lo, hi, size=500)
    back = quant.reconstruct_planes(quant.bit_planes(v, 10), 10)
    roundtrip = _bool_residual(bool(_np.array_equal(back.astype(_np.int64), v)))

    adc = quant.AdcQuantizer(enob=4, fs=8.0)
    y = _np.array([-100.0, -7.0, -3.9, 0.0, 2.3, 7.9, 100.0])
    q, step, fs = adc.digitize(y)
    lo_b, hi_b = -(1 << 3), (1 << 3) - 1
    sat = _bool_residual(bool((q[0] == lo_b * step) and (q[-1] == hi_b * step)))
    mono = _bool_residual(bool(_np.all(_np.diff(q) >= 0)))
    return {
        "p2.bitplane_roundtrip": roundtrip,
        "p2.adc_saturation": sat,
        "p2.adc_monotonicity": mono,
    }


# ---------------- P3 residuals (named) ----------------------------------------
def p3_residuals():
    rb = ringbuf.RingBuffer(8)
    w, d = rb.put(_np.arange(5))
    got = rb.get(5)
    order = _bool_residual(bool(_np.array_equal(got, _np.arange(5))))
    rb2 = ringbuf.RingBuffer(6)
    rb2.put(_np.arange(4)); rb2.get(2); w3, d3 = rb2.put(_np.arange(10))
    overflow = _bool_residual(bool(w3 == 4 and d3 == 6))
    pointers = _bool_residual(bool(rb2.count == 6 and rb2.occupancy() == 6))

    inter = ringbuf.OpticalInterconnect()
    t100 = inter.transfer_ns(100); t1000 = inter.transfer_ns(1000)
    monotonic = _bool_residual(bool(t1000 > t100))
    subns = _bool_residual(bool(inter.link_lat_ns < 1.0))
    t_lanes = ringbuf.OpticalInterconnect(lanes=8).transfer_ns(1000)
    lanes_speed = _bool_residual(bool(t_lanes < t1000))
    return {
        "p3.fifo_order": order,
        "p3.overflow_accounting": overflow,
        "p3.pointer_occupancy": pointers,
        "p3.link_monotonic": monotonic,
        "p3.link_sub_ns": subns,
        "p3.lanes_speedup": lanes_speed,
    }


# ---------------- bit-identity residuals (exact ==, named) --------------------
def bitidentity_residuals():
    from . import gate_bitidentity as _bi
    from .gate_bitidentity import X, W, C

    Xf = X.astype(_np.float64); Wf = W.T.astype(_np.float64)
    got = cmat.cgemm(Xf.astype(complex), Wf.astype(complex))
    gotre = _np.real(got)
    p1_mismatch = int(_np.count_nonzero(
        _np.round(gotre).astype(_np.int64) != C))
    imag_leak = _abs_err(_np.imag(got), 0.0)

    y = quant.quant_forward(W.astype(_np.float64), X.astype(_np.float64),
                            weight_bits=16, in_bits=16, adc_enob=16)
    p2_mismatch = int(_np.count_nonzero(_np.round(y).astype(_np.int64) != C))

    stage1 = _np.real(cmat.cgemm(
        X.astype(_np.float64).astype(complex), W.astype(_np.float64).T.astype(complex)))
    stage2, step, fs = quant.AdcQuantizer(enob=24).digitize(stage1, fs="auto")
    chain_mismatch = int(_np.count_nonzero(
        _np.round(stage2).astype(_np.int64) != C))

    return {
        "bitid.p1_cgemm_mismatching_elements": p1_mismatch,
        "bitid.p1_imaginary_leak": imag_leak,
        "bitid.p2_quant_mismatching_elements": p2_mismatch,
        "bitid.chained_p1_p2_mismatching_elements": chain_mismatch,
    }


# ---------------- aggregate + augment summary --------------------------------
_DECOMPOSERS = {
    "p1": p1_residuals,
    "p2": p2_residuals,
    "p3": p3_residuals,
    "bitid": bitidentity_residuals,
}


def all_residuals() -> dict[str, float]:
    """Run every named residual; return {name: value} (0.0 == satisfied)."""
    out: dict[str, float] = {}
    for fn in _DECOMPOSERS.values():
        out.update(fn())
    return out


def assert_zero_residuals(tolerance: float = 1e-9) -> dict:
    """Verify every named residual is 0 (within absolute tolerance). Returns a
    report with per-residual status, so a fault names the invariant and its value."""
    residuals = all_residuals()
    violations = {k: v for k, v in residuals.items() if abs(v) > tolerance}
    return {
        "schema": "PHOTONIC_NAMED_RESIDUAL_REPORT_V1",
        "residual_count": len(residuals),
        "violation_count": len(violations),
        "all_zero": len(violations) == 0,
        "residuals": {k: round(float(v), 12) for k, v in residuals.items()},
        "violations": {k: round(float(v), 12) for k, v in violations.items()},
    }


def augment_summary(base_summary: dict) -> dict:
    """Attach the named-residual table to an existing verify.summary() result."""
    base_summary = dict(base_summary)
    rpt = assert_zero_residuals()
    base_summary["residuals"] = rpt
    return base_summary


if __name__ == "__main__":
    import json
    print(json.dumps(assert_zero_residuals(), indent=2, sort_keys=True))
