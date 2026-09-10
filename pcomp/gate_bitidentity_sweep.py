"""Statistical bit-identity sweep — proves the pcomp photonic path reproduces a
plain numpy reference EXACTLY (==) over a DISTRIBUTION of integer fixtures, not
a single seed/shape. Closes the single-point weakness of gate_bitidentity.

For each fixture (X in, W out x in, small integers -> exact in float64):
  ref   = X @ W.T  (numpy, .round to int -> canonical)
  p1    = real(cgemm(Xc, W.Tc))                      -> must round == ref
  p2    = quant_forward(W, X, weight_bits=16, in16, canob 16)
  chained = ADC(cgemm real path) at high enob       -> must round == ref
Require EVERY fixture exact. Report n fixtures + worst-case residual.
Run: python3 -m pcomp.gate_bithit_sweep
"""
from __future__ import annotations
import numpy as _np
from . import cmat, quant

SPECS = [  # (n_fixtures, in, out, seed)
    (25, 5, 4, 1),
    (12, 17, 9, 2),
    (8, 33, 21, 3),
    (5, 64, 32, 4),
]


def _fixture(in_, out, seed):
    rng = _np.random.default_rng(seed)
    X = rng.integers(-3, 4, (in_, in_)).astype(_np.int64)   # square-ish (batch,in)
    X = X[: max(1, in_ // 2)]                               # (B,in), B<=in
    W = rng.integers(-3, 4, (out, in_)).astype(_np.int64)
    return X, W


def _run():
    total = 0
    worst = {"p1": 0.0, "p2": 0.0, "chain": 0.0}
    nbad = {"p1": 0, "p2": 0, "chain": 0}
    for nf, in_, out, seed in SPECS:
        for k in range(nf):
            X, W = _fixture(in_, out, seed + 1000 * k)
            C = (X.astype(_np.float64) @ W.astype(_np.float64).T).round().astype(_np.int64)
            total += 1

            # P1 cgemm real path
            p1 = _np.real(cmat.cgemm(X.astype(_np.float64).astype(complex),
                                     W.T.astype(_np.float64).astype(complex)))
            ok1 = _np.array_equal(_np.round(p1).astype(_np.int64), C)
            nbad["p1"] += (not ok1); worst["p1"] = max(worst["p1"], float(_np.abs(p1 - C).max()))

            # P2 quant_forward integer-exact at sufficient bits
            y2 = quant.quant_forward(W.astype(_np.float64), X.astype(_np.float64),
                                     weight_bits=16, in_bits=16, adc_enob=16)
            ok2 = _np.array_equal(_np.round(y2).astype(_np.int64), C)
            nbad["p2"] += (not ok2); worst["p2"] = max(worst["p2"], float(_np.abs(y2 - C).max()))

            # chained P1 -> ADC
            d, step, fs = quant.AdcQuantizer(enob=24).digitize(p1, fs="auto")
            ok3 = _np.array_equal(_np.round(d).astype(_np.int64), C)
            nbad["chain"] += (not ok3); worst["chain"] = max(worst["chain"], float(_np.abs(d - C).max()))
    return total, nbad, worst


def main():
    total, nbad, worst = _run()
    ok = nbad["p1"] == 0 and nbad["p2"] == 0 and nbad["chain"] == 0
    print(f"fixtures swept: {total}")
    for k in ("p1", "p2", "chain"):
        print(f"[{'PASS' if nbad[k]==0 else 'FAIL'}] {k:7s} exact == ref on {total-nbad[k]}/{total}  "
              f"(worst residual {worst[k]:.3e})")
    print(f"\nbit-identity over distribution: {'HOLDS (all exact ==)' if ok else 'BROKEN'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
