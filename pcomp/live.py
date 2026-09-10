"""P4 LIVE in-process decode-loop coprocessor — the Hermes hookup.

Pure in-process: a SINGLETON PhaseRegisters (mmap-backed) handle is kept open
across calls in this process — NO Bridge/HTTP/RPC daemon is started on the live
path (that loopback server stays an optional one-shot command surface in
bridge.py). Each live LLM response triggers one `step()`:

  P4  read  reg[0] (theta/phi) from the shared mmap
  P1  phase-rotate the weight rows by reg[0].theta, run coherent complex
      phase_matvec on a deterministic per-call activation -> |out| mean
  P2  run the fp32 bit-sliced + ADC quant layer (same weight vs the real
      activation) -> MAE vs float
  P3  schedule streaming that weight through the ring bank over the sub-ns
      interconnect -> link time + passes
  P4  write reg[0] phi advanced by phi_step, stamped (step, token=int step),
      flush mmap -> the next live call reads this call's write (lockstep)

Cheap by design (tiny fixed weight 8x16) so it adds ~microseconds to a real
LLM turn. Deterministic; numpy + stdlib only. Safe-degrade: any exception is
swallowed by callers so the host agent loop is never broken by this coprocessor.
"""
from __future__ import annotations
import hashlib as _hashlib
import json as _json
import math as _m
import os as _os

import numpy as _np

from . import cmat as _cm
from . import quant as _qu
from . import ringbuf as _rb
from .phase_registers import PhaseRegisters

__all__ = ["LiveCoprocessor", "get_live", "live_step", "live_status",
           "reset_live", "close_live"]

import os as _os
_DEFAULT_PATH = _os.environ.get("PHOTONIC_REGS") or _os.path.join(
    _os.path.expanduser("~"), "photonic-compute", "run", "photonic_live.phase_regs")
_DEFAULT_LOG = "/tmp/photonic_compute_live.jsonl"


class LiveCoprocessor:
    def __init__(self, n_regs=8, path=None, log_path=None, weight_shape=(8, 16),
                 bits=8, adc_enob=10, bank_capacity=64,
                 base_theta=180.0, base_phi=0.0, spread=40.0, phi_step=7.0,
                 seed=7):
        path = path or _DEFAULT_PATH
        log_path = log_path or _DEFAULT_LOG
        _os.makedirs(_os.path.dirname(path), exist_ok=True)
        self.path = path
        self.log_path = log_path
        self.n = int(n_regs)
        self.bits = int(bits)
        self.adc_enob = int(adc_enob)
        self.bank_capacity = int(bank_capacity)
        self.base_phi = float(base_phi)
        self.phi_step = float(phi_step)
        self.seed = int(seed)
        self._step_count = 0
        self._closed = False
        self.regs = PhaseRegisters(n=self.n, path=path)
        # (Re)init only if the backing file is all-zero (fresh); otherwise a
        # previously-written live register state persists across plugin reloads.
        if float(_np.abs(self.regs.arr["phi"]).sum()) == 0.0 and \
           float(_np.abs(self.regs.arr["theta"]).sum()) == 0.0:
            self.regs.init_random(seed=self.seed, base_theta=base_theta,
                                  base_phi=base_phi, spread=spread)
        # deterministic weight (matches the token_driver's W)
        w = _np.random.default_rng(123).normal(size=weight_shape).astype(_np.float32)
        self.W = w / (_np.abs(w).max() + 1e-9)

    # -- internals ----------------------------------------------------------
    def _activation(self, text):
        """Deterministic per-call pseudo-token vector from the live text."""
        h = int(_hashlib.sha256((text or "").encode("utf-8", "ignore"))
                .hexdigest()[:8], 16)
        rng = _np.random.default_rng(h & 0xFFFFFFFF)
        x = rng.normal(size=(self.W.shape[1],)).astype(_np.float32)
        return x / (_np.abs(x).max() + 1e-9)

    def _log(self, rec):
        try:
            with open(self.log_path, "a") as f:
                f.write(_json.dumps(rec, default=str) + "\n")
        except Exception:
            pass  # logging never breaks the hook

    # -- public API ---------------------------------------------------------
    def step(self, text="", model="", platform="", session_id=""):
        t = self._step_count
        if self._closed:
            return {"ok": False, "error": "closed"}
        # P4 read (reg[0])
        a = self.regs.arr
        theta_deg = float(a["theta"][0])
        phi0 = float(a["phi"][0])
        # P1 coherent complex phase-rotated matvec
        Wc = _cm.phase_rotate(
            (self.W + 1j * self.W * 0.1).astype(complex),
            _np.full(self.W.shape[0], _m.radians(theta_deg)), axis=0)
        x = self._activation(text)
        xc = x.astype(complex)
        mag, _arg = _cm.phase_matvec(Wc, xc)
        out_mag = float(_np.abs(mag).mean())
        # P2 fp32 bit-sliced + ADC quant layer (real path)
        xr = x[None, :]
        yq = _qu.quant_forward(self.W, xr, weight_bits=self.bits,
                               in_bits=self.bits, adc_enob=self.adc_enob,
                               adc_fs="auto")
        qerr = float(_np.abs(yq - (xr @ self.W.T)).mean())
        # P3 ring-bank / sub-ns interconnect schedule
        ft = _rb.feed_timing(self.W.shape, self.bank_capacity)
        # P4 write (reg[0]) advanced + stamped to this step
        new_phi = phi0 + self.phi_step * (t + 1)
        self.regs.set(0, phi=new_phi, step=t, token=t)
        self._step_count += 1
        rec = {
            "ok": True, "step": t, "token": t,
            "session_id": session_id, "model": model, "platform": platform,
            "reg0_theta_deg": round(theta_deg, 3),
            "reg0_phi_before": round(phi0, 3),
            "reg0_phi_after": round(new_phi, 3),
            "complex_out_mag": round(out_mag, 6),
            "quant_mae_vs_float": round(qerr, 8),
            "alu_link_ns": round(ft["total_link_ns"], 6),
            "refill_passes": int(ft["passes"]),
        }
        self._log(rec)
        return rec

    def status(self):
        if self._closed:
            return {"ok": False, "error": "closed"}
        return {
            "ok": True, "armed": True, "path": self.path, "log": self.log_path,
            "n": self.n, "live_step": self._step_count,
            "bits": self.bits, "adc_enob": self.adc_enob,
            "registers": self.regs.as_list(),
        }

    def reset(self):
        if self._closed:
            return {"ok": False, "error": "closed"}
        self.regs.init_random(seed=self.seed)
        self._step_count = 0
        return self.status()

    def close(self):
        if not self._closed:
            try:
                self.regs.close()
            finally:
                self._closed = True


# -- module-level singleton (persists across hook fires within one process) --
_live = None


def _get():
    global _live
    if _live is None:
        _live = LiveCoprocessor()
    return _live


def get_live():
    return _get()


def live_step(text="", model="", platform="", session_id=""):
    """Advance the live coprocessor one optical step. Never raises (safe)."""
    try:
        return _get().step(text=text, model=model, platform=platform,
                           session_id=session_id)
    except Exception as e:  # pragma: no cover - defensive
        return {"ok": False, "error": str(e)}


def live_status():
    try:
        return _get().status()
    except Exception as e:
        return {"ok": False, "error": str(e)}


def reset_live():
    try:
        return _get().reset()
    except Exception as e:
        return {"ok": False, "error": str(e)}


def close_live():
    global _live
    if _live is not None:
        try:
            _live.close()
        finally:
            _live = None
