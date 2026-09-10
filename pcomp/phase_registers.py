"""P4 — phase-register file: the shared state a token-compute pass reads and
writes.  Backed by an mmap so Hermes / a client can manipulate simulated phase
registers ZERO-COPY (no serialization to see another writer's update).

Each register models an analog phase-setting used by a compute step:
  theta (deg)  — XPM thetaA/B-style coupling of an operating point
  phi   (deg)  — bias phase phi0
  step         — decode/token step counter that advanced this register last
  token        — token id that wrote it (lockstep marker)

The file layout is a fixed structured numpy array; multiple open handles to the
same backing file see each other's writes immediately (true shared memory).
Numpy-only, deterministic.
"""
from __future__ import annotations
import mmap as _mmap
import os as _os
import numpy as _np

__all__ = ["PhaseRegisters", "FIELD_DTYPE", "FIELD_NAMES"]

FIELD_DTYPE = _np.dtype([
    ("theta", "<f8"),   # degrees
    ("phi", "<f8"),     # degrees
    ("step", "<i8"),    # step index of last writer
    ("token", "<i8"),   # token id of last writer
])
FIELD_NAMES = list(FIELD_DTYPE.names)
_ITEMSIZE = FIELD_DTYPE.itemsize


class PhaseRegisters:
    """File-backed mmap of `n` phase registers.  `path` may be None -> a temp
    file (tests).  All array views point into the same shared mmap region."""

    def __init__(self, n=8, path=None):
        self.n = int(n)
        if path is None:
            import tempfile
            _fd, path = tempfile.mkstemp(suffix=".phase_regs")
            _os.close(_fd)
            self._tmp = path
        else:
            self._tmp = None
        self.path = path
        # ensure the file is big enough
        size = self.n * _ITEMSIZE
        if not _os.path.exists(path) or _os.path.getsize(path) < size:
            with open(path, "wb") as f:
                f.write(b"\x00" * size)
                f.flush()
        self._f = open(path, "r+b")
        self.mmap = _mmap.mmap(self._f.fileno(), size)
        self.arr = _np.ndarray(shape=(self.n,), dtype=FIELD_DTYPE, buffer=self.mmap)

    # -- single-handle random init (deterministic) --------------------------
    def init_random(self, seed=0, base_theta=180.0, base_phi=0.0, spread=60.0):
        rng = _np.random.default_rng(seed)
        self.arr["theta"] = base_theta + rng.uniform(-spread, spread, self.n)
        self.arr["phi"] = base_phi + rng.uniform(-spread, spread, self.n)
        self.arr["step"] = 0
        self.arr["token"] = -1
        self.mmap.flush()
        return self

    # -- read / write (all go through the shared buffer) ---------------------
    def snapshot(self):
        return self.arr.copy()

    def as_list(self):
        a = self.arr
        return [{"reg": int(i), "theta": float(a["theta"][i]),
                 "phi": float(a["phi"][i]), "step": int(a["step"][i]),
                 "token": int(a["token"][i])} for i in range(self.n)]

    def get(self, idx):
        i = int(idx)
        a = self.arr
        return {"reg": i, "theta": float(a["theta"][i]), "phi": float(a["phi"][i]),
                "step": int(a["step"][i]), "token": int(a["token"][i])}

    def set(self, idx, theta=None, phi=None, step=None, token=None):
        i = int(idx)
        a = self.arr
        if theta is not None:
            a["theta"][i] = float(theta)
        if phi is not None:
            a["phi"][i] = float(phi)
        if step is not None:
            a["step"][i] = int(step)
        if token is not None:
            a["token"][i] = int(token)
        self.mmap.flush()
        return self.get(i)

    def close(self):
        try:
            self.mmap.flush()
            self.mmap.close()
            self._f.close()
        finally:
            if self._tmp:
                try:
                    _os.unlink(self._tmp)
                except OSError:
                    pass
