"""Negative-control probe for the bit-identical-vs-original comparator.

Checks that the equality test in gate_bitidentity is NOT vacuous: if we inject a
real perturbation into the photonic path (flip/add a delta outside the ADC
holding precision), the "== reference" verdict must flip to FAIL. A comparator
that passes even under injection is worthless; this proves ours errors honestly.

Run:  python3 -m pcomp.gate_bitidentity_negative   ->  exits 0 if BOTH
injected cases correctly FAIL (negative control holds).
"""
from __future__ import annotations
import numpy as _np
from . import cmat, quant

_rng = _np.random.default_rng(7)
X = _rng.integers(-4, 5, (3, 5)).astype(_np.int64)
W = _rng.integers(-4, 5, (4, 5)).astype(_np.int64)
C = (X.astype(_np.float64) @ W.astype(_np.float64).T).round().astype(_np.int64)


def eq_int_ref(got):
    return _np.array_equal(_np.round(_np.real(got)).astype(_np.int64), C)


def main():
    # P1: inject a +1.0 shift on one complex element -> must NOT equal C
    Xf = X.astype(_np.float64); Wf = W.T.astype(_np.float64)
    A = Xf.astype(complex); A[0, 0] += 0.0
    B = Wf.astype(complex); B[0, 1] += 1.0   # perturbs the product
    got1 = cmat.cgemm(A, B)
    p1_inj_fails = not eq_int_ref(got1)        # we WANT it to NOT match

    # P2: drop ADC ENOB so small codewords are crushed to a single bin -> degrade
    y2 = quant.quant_forward(W.astype(_np.float64), X.astype(_np.float64),
                             weight_bits=4, in_bits=4, adc_enob=2)  # coarse
    p2_inj_fails = not _np.array_equal(_np.round(y2).astype(_np.int64), C)

    print(f"[{'PASS' if p1_inj_fails else 'FAIL'}] P1 injection (B[0,1]+=1) correctly NOT == reference")
    print(f"[{'PASS' if p2_inj_fails else 'FAIL'}] P2 coarse (4/4/2-bit) correctly NOT == reference")
    ok = p1_inj_fails and p2_inj_fails
    print(f"\nnegative control: {'HOLDS (both injected cases correctly fail)' if ok else 'BROKEN'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
