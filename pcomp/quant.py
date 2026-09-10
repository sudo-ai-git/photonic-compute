"""P2 — custom fp32 quantization layers mimicking bit-slicing and
optical-to-digital (ADC) quantization, for the photonic compute core.

A real optical crossbar is analog: it multiplies a *binary-coded* input (the
input DAC is small) against weights held on the analog array, one bit-plane of
the input at a time; a digital fp32 accumulator sums the per-plane analog MAC
results weighted by each plane's signed two's-complement value.  The analog
MAC sum is then digitized by an ADC (ENOB, full-scale, mid-tread) back to
digital.

The layers here are fp32 in/out (internal accumulate + residual stay fp32) and
only quantize where the optic boundary actually quantizes:
  * weights   -> symmetric fixed-point to `weight_bits` (held on the array)
  * activations -> BIT-SLICED into `in_bits` two's-complement planes; each plane
                  is one analog MAC against Wq, accumulated digitally per plane
  * output    -> ADC digitized to `adc_enob` with full-scale `adc_fs`
                  (optional dither, mid-tread uniform, saturating)

Numpy-only, deterministic.  Correctness gates (see verify.py):
  * reconstruct_planes(bit_planes(v,bits),bits) == v for all ints in range
  * bit-sliced MAC == direct symmetric-fixed-point MAC (identical math)
  * high-precision / auto-FS limit -> layer ~= identity vs x@W.T
"""
from __future__ import annotations
import numpy as _np

__all__ = [
    "bit_planes", "reconstruct_planes", "symmetric_q_units",
    "AdcQuantizer", "quant_forward", "digitize",
]

# ---- two's-complement bit-slicing ------------------------------------------
def _int_range(bits):
    return -(1 << (bits - 1)), (1 << (bits - 1)) - 1

def bit_planes(v_int, bits):
    """Split signed integer array v_int into `bits` two's-complement bit-planes.
    Returns bool array of shape (bits,) + v_int.shape; plane index 0 = LSB,
    plane index bits-1 = sign (MSB, negative weight)."""
    v = _np.asarray(v_int, _np.int64)
    m = v & ((1 << bits) - 1)                 # bits-wide two's-complement pattern
    planes = _np.stack([((m >> p) & 1).astype(bool) for p in range(bits)])
    return planes

def _plane_weights(bits):
    """Signed two's-complement weights per plane (MSB negative)."""
    w = [2.0 ** p for p in range(bits - 1)]
    w.append(-2.0 ** (bits - 1))
    return _np.asarray(w, float)

def reconstruct_planes(planes, bits):
    """Reconstruct a signed integer array from (bits, ...) two's-complement
    planes.  Gate: reconstruct_planes(bit_planes(v,bits),bits) == v."""
    planes = _np.asarray(planes, float)
    sw = _plane_weights(bits).reshape((bits,) + (1,) * (planes.ndim - 1))
    return _np.sum(sw * planes, axis=0)

# ---- symmetric fixed-point quantization (weights / activations in units) ----
def symmetric_q_units(x, bits, scale=None):
    """Quantize x (real units) to signed symmetric fixed-point of `bits`.
    If scale given, use it (per-layer or per-row max); else max|x|.  Result is
    in the SAME real units as x (per-plane decomposition validated separately)."""
    x = _np.asarray(x, float)
    b = int(bits)
    s = float(_np.abs(x).max()) if scale is None else float(scale)
    s = s + 1e-12
    denom = float(2 ** (b - 1) - 1)
    hi, lo = 2 ** (b - 1) - 1, -(2 ** (b - 1))
    q = _np.clip(_np.round(x / s * denom), lo, hi)
    return q / denom * s, s

# ---- ADC (optical-to-digital) quantizer -------------------------------------
class AdcQuantizer:
    """Mid-tread uniform digitizer over full-scale FS with ENOB bits.
    y_dig = clip(floor(y/step), -(2^(enob-1)), 2^(enob-1)-1) * step.
    step = FS / 2^(enob-1).  Optional dither in units of LSB (uniform)."""

    def __init__(self, enob=8, fs=None, dither=0.0):
        self.enob = int(enob)
        self.fs = fs                 # None/'auto' resolved per-call
        self.dither = float(dither)

    def digitize(self, y, fs=None):
        y = _np.asarray(y, float)
        FS = self.fs if fs is None else fs
        if FS is None or FS == "auto":
            FS = float(_np.abs(y).max()) + 1e-12
        step = FS / float(2 ** (self.enob - 1))
        hi, lo = 2 ** (self.enob - 1) - 1, -(2 ** (self.enob - 1))
        yd = y.copy()
        if self.dither:
            rng = _np.random.default_rng(int(self.dither * 1e6) % (2 ** 31))
            yd = yd + rng.uniform(-0.5, 0.5, size=y.shape) * self.dither * step
        idx = _np.clip(_np.floor(yd / step), lo, hi)
        return idx * step, step, FS

def digitize(y, enob=8, fs=None, dither=0.0):
    return AdcQuantizer(enob, fs, dither).digitize(y)[0]

# ---- composite fp32 quant layer --------------------------------------------
def quant_forward(W, X, weight_bits=8, in_bits=8, adc_enob=8, adc_fs=None,
                  dither=0.0, detail=False):
    """Photonic-faithful layer forward y = X @ W.T (X: (batch,in), W:(out,in)).

    Weights -> symmetric fixed `weight_bits`.  Activations -> bit-sliced into
    `in_bits` two's-complement planes; one analog MAC of Wq against each plane,
    digitally accumulated (fp32) weighted by plane values.  Accumulator output
    digitized by the ADC to `adc_enob`.

    mac_ops reported = batch*out*in_bits (one analog MAC per input plane per
    output).  Correctness: at large weight_bits/in_bits/adc_enob + auto FS the
    layer approaches X@W.T (quantization-free limit), and the bit-sliced path
    is algebraically identical to direct symmetric fixed-point MAC."""
    W = _np.asarray(W, float); X = _np.asarray(X, float)
    if X.ndim == 1:
        X = X[None, :]
    assert W.shape[1] == X.shape[1], f"dim mismatch W{W.shape} X{X.shape}"
    batch, indim = X.shape
    out = W.shape[0]

    # 1) weights held on array -> symmetric fixed-point to weight_bits
    Wq, sW = symmetric_q_units(W, weight_bits)

    # 2) activations bit-sliced to in_bits
    Xint, sX = symmetric_q_units(X, in_bits)     # Xint = quantized real units
    sxs = sX / float(2 ** (in_bits - 1) - 1)
    Xcode = _np.round(X / (sX + 1e-12) * float(2 ** (in_bits - 1) - 1))
    Xcode = _np.clip(Xcode, *sorted(_int_range(in_bits))).astype(_np.int64)
    planes = bit_planes(Xcode, in_bits)          # (in_bits, batch, in)

    # 3) analog MAC per plane, digital accumulate, unscale
    acc = _np.zeros((batch, out), float)
    for p in range(in_bits):
        pl = planes[p].astype(float)             # (batch, in) {0,1}
        acc = acc + _plane_weights(in_bits)[p] * (pl @ Wq.T)
    acc = acc * sxs                                # back to real units of X

    # 4) ADC digitize accumulator
    y, step, FS = AdcQuantizer(adc_enob, adc_fs, dither).digitize(acc)

    if not detail:
        return y
    return {
        "y": y, "Wq": Wq, "planes": planes.astype(_np.uint8),
        "weight_scale": sW, "act_scale": sX, "adc_step": step, "adc_fs": FS,
        "weight_bits": int(weight_bits), "in_bits": int(in_bits),
        "adc_enob": int(adc_enob), "mac_ops": int(batch * out * in_bits),
    }
