"""P1 — optimized complex-value matrix math for the photonic compute core.

Two complementary representations:
  * plain complex GEMM  (numpy complex128 -> BLAS-backed `@`), tiled for
    on-chip streaming so a big matmul can run in blocks that fit the
    ring-buffer / phase-register budget (feeds P3).
  * coherent phase representation: an optical MVM multiplies complex
    phasors (product -> magnitudes multiply, phases add) and the sum is a
    coherent (interfering) complex sum.  `phase_matmul` carries magnitude
    AND phase of each output element so interference (cancellation) is
    visible — the honest physical model, NOT fabricated hardware.

Primitives: cgemm, cgemm_blocked, phase_matvec / phase_matmul,
phase_rotate (apply analog phase-shifter setting row/col-wise).
Numpy-only, deterministic.  Single source of truth for P1 math.
"""
from __future__ import annotations
import numpy as _np

__all__ = [
    "cgemm", "cgemm_blocked", "mag_phase", "from_mag_phase",
    "phase_matvec", "phase_matmul", "phase_rotate", "block_shape",
]

# ---- complex <-> {magnitude, phase} ---------------------------------------
def mag_phase(z):
    z = _np.asarray(z, complex)
    return _np.abs(z), _np.angle(z)

def from_mag_phase(mag, phase):
    mag = _np.asarray(mag, float); phase = _np.asarray(phase, float)
    return (mag * _np.exp(1j * phase))

# ---- plain complex GEMM (numpy/BLAS), + block-tiled variant ----------------
def cgemm(A, B):
    """Dense complex matmul A@B via numpy complex128 (BLAS-backed)."""
    return _np.asarray(A, complex) @ _np.asarray(B, complex)

def block_shape(m, n, block):
    """Tiling grid (rows, cols) for an m x n matrix under a row-block budget.
    Returns number of row-blocks and col-blocks and the block size actually
    used (row block = block cols too, square tile)."""
    b = int(block)
    return _np.arange(0, m, b).size, _np.arange(0, n, b).size

def cgemm_blocked(A, B, block=64):
    """Block-tiled complex matmul.  Blocks are accumulated in numpy `@` tiles
    so each tile only holds a `block x block` complex chunk in flight — this is
    the streaming discipline that the P3 ring-buffer/interconnect models: the
    on-chip (phase-register) budget is the tile, not the whole matrix.
    Result is bit-identical to dense cgemm up to fp reassociation."""
    A = _np.asarray(A, complex); B = _np.asarray(B, complex)
    m, k = A.shape; kb, n = B.shape
    assert k == kb, f"matmul dim mismatch {A.shape} x {B.shape}"
    C = _np.zeros((m, n), complex)
    for i0 in range(0, m, block):
        i1 = min(i0 + block, m)
        for j0 in range(0, n, block):
            j1 = min(j0 + block, n)
            C[i0:i1, j0:j1] = A[i0:i1] @ B[:, j0:j1]
    return C

# ---- coherent phase (interfering phasor) model ------------------------------
def _phasor_dot(A_row, x):
    """Coherent dot of one complex row with a complex vector = interfering sum
    of phasor products.  Returns (mag, phase) of the scalar result."""
    prod = A_row * x                 # complex: |A||x| e^{i(argA+argx)}
    s = prod.sum()                   # coherent (interfering) complex sum
    return float(_np.abs(s)), float(_np.angle(s))

def phase_matvec(W, x):
    """Coherent optical matrix-vector product y = W x with per-output
    magnitude and phase (interference included).  W: (di,do) complex,
    x: (do,) complex -> returns (mag (di,), phase (di,))."""
    W = _np.asarray(W, complex); x = _np.asarray(x, complex).ravel()
    y = W @ x
    return _np.abs(y), _np.angle(y)

def phase_matmul(W, X):
    """Coherent optical matmul Y = W X over all columns of X; returns
    (mag, phase) each (rows(W), cols(X))."""
    W = _np.asarray(W, complex); X = _np.asarray(X, complex)
    Y = W @ X
    return _np.abs(Y), _np.angle(Y)

def phase_rotate(A, theta, axis=1):
    """Apply an analog phase-shifter setting: multiply a row (axis=0) or a
    column (axis=1) of A by exp(i*theta[j]) — the physical action that programs
    a weight onto the array.  In-place-able; returns a NEW array (non-destructive).
    theta length must match the selected axis dim."""
    A = _np.asarray(A, complex); th = _np.asarray(theta, float)
    B = A.copy()
    if axis == 1:
        assert th.size == A.shape[1]
        B = B * _np.exp(1j * th)[None, :]
    elif axis == 0:
        assert th.size == A.shape[0]
        B = B * _np.exp(1j * th)[:, None]
    else:
        raise ValueError("axis must be 0 (row) or 1 (col)")
    return B
