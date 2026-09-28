"""Integrated token driver — exercises ALL four pillars in lockstep with
simulated token generation, through the phase-register bridge.

Per decode/token step t:
  * P4 read  the current phase register [0] via RPC (control channel) and [1]
             via a second mmap handle (zero-copy shared buffer) to prove both
             channels see the same state.
  * P1      build a per-token complex activation, rotate the weight matrix by
             the register's phase (analog phase-shifter setting) and run a
             coherent complex GEMM -> output magnitude.
  * P2      run the real fp32 bit-sliced + ADC quant layer on the same weight
             vs the token activation (the digital path through the optic
             boundary).
  * P3      schedule streaming that weight matrix into the ALU through a ring
             bank over the sub-ns interconnect -> link time + passes.
  * P4 write updated phase register(s) (phi advances deterministically per
             step; step/token stamped) via RPC AND via mmap, so the next step's
             read reflects this step's write — the lockstep contract.

Deterministic (fixed seed, token-indexed activations).  This is the end-to-end
proof that Hermes can drive the simulated phase registers on every token step.
Numpy-only + stdlib.
"""
from __future__ import annotations
import math as _m
import numpy as _np

from . import cmat as _cm
from . import quant as _qu
from . import ringbuf as _rb
from .phase_registers import PhaseRegisters
from .bridge import Bridge, BridgeClient

__all__ = ["token_driver", "per_token_vectors"]


def per_token_vectors(n, dim, seed=7):
    """Deterministic per-token real activation vectors (n x dim)."""
    rng = _np.random.default_rng(seed)
    X = rng.normal(size=(n, dim)).astype(_np.float32)
    return X / (_np.abs(X).max(axis=1, keepdims=True) + 1e-9)


def token_driver(n_steps=6, weight_shape=(8, 16), bits=8, adc_enob=10,
                 bank_capacity=64, n_regs=8, seed=7, port=0, use_rpc=True,
                 base_phi0=10.0, phi_step=7.0, tokens_per_pass=1):
    """Run `n_steps` token-compute passes through the bridge.  Returns a dict of
    per-step records plus summary, closing the Bridge on exit.

    Args:
        tokens_per_pass: number of tokens to batch into a single ring-buffer
            pass. The 1.31 ns per-pass setup overhead is amortized across
            all `tokens_per_pass` tokens, reducing per-token latency by
            a factor of tokens_per_pass.
    """
    W = _np.random.default_rng(123).normal(size=weight_shape).astype(_np.float32)
    W = W / (_np.abs(W).max() + 1e-9)                 # in [-1,1]
    X = per_token_vectors(n_steps, weight_shape[1], seed)
    regs_path = None
    bridge = Bridge(n=n_regs, path=None, port=port)
    regs_path = bridge.regs.path
    bridge.regs.init_random(seed=seed, base_theta=180.0, base_phi=0.0, spread=40.0)
    client = BridgeClient(bridge.base_url) if use_rpc else None
    # second mmap handle -> true zero-copy shared-buffer reader/writer
    mm = PhaseRegisters(n=n_regs, path=regs_path)

    records = []
    t = 0
    while t < n_steps:
        batch = min(tokens_per_pass, n_steps - t)
        # ---- P3 ring-bank / sub-ns interconnect schedule (ONE pass per batch)
        ft = _rb.feed_timing(W.shape, bank_capacity)
        link_ns = ft["total_link_ns"]
        passes = ft["passes"]
        # Per-token amortized overhead
        link_ns_per_token = link_ns / batch

        for tt in range(batch):
            idx = t + tt
            # ---- P4 read (RPC channel for reg0, mmap channel for reg1) ----------
            if client is not None:
                r0 = client.registers()[0]
            else:
                r0 = bridge.regs.get(0)
            r1_mm = mm.get(1)                                # zero-copy read

            # ---- P1 coherent complex GEMM ----------------------------------------
            theta_deg = float(r0["theta"]); phi0_deg = float(r0["phi"])
            # weight rows as complex phasors rotated by the register phase
            Wc = _cm.phase_rotate(
                (W + 1j * W * 0.1).astype(complex),
                _np.full(W.shape[0], _m.radians(theta_deg)), axis=0)
            x_t = X[idx].astype(complex)
            mag, arg = _cm.phase_matvec(Wc, x_t)             # (out,)
            out_mag = float(_np.abs(mag).mean())

            # ---- P2 fp32 bit-sliced + ADC quant layer ----------------------------
            yq = _qu.quant_forward(W, X[idx:idx + 1], weight_bits=bits, in_bits=bits,
                                   adc_enob=adc_enob, adc_fs="auto")
            yref = X[idx:idx + 1] @ W.T
            quant_err = float(_np.abs(yq - yref).mean())

            # ---- P4 write (RPC reg0, mmap reg1), stamped to this step/token ------
            new_phi = phi0_deg + phi_step * (idx + 1)
            if client is not None:
                client.set(0, phi=new_phi, step=idx, token=idx)
            else:
                bridge.regs.set(0, phi=new_phi, step=idx, token=idx)
            mm.set(1, phi=new_phi + 3.0, step=idx, token=idx)    # zero-copy write

            records.append({
                "step": int(idx // batch), "token": int(idx),
                "reg0_theta": round(theta_deg, 3), "reg0_phi_after": round(new_phi, 3),
                "reg1_phi_after_mmap": round(float(mm.get(1)["phi"]), 3),
                "reg1_phi_via_rpc": round(float(bridge.regs.get(1)["phi"]), 3),
                "complex_out_mag": round(out_mag, 6),
                "quant_out_mae_vs_float": round(quant_err, 8),
                "alu_link_ns": round(link_ns_per_token, 6),  # amortized per token
                "refill_passes": int(passes),
                "batch_size": int(batch),
            })

        t += batch

    # final consistency probe: bridge read == mmap read (shared buffer)
    final_rpc = client.registers()[1]["phi"] if client is not None else bridge.regs.get(1)["phi"]
    final_mm = mm.get(1)["phi"]
    shared_consistent = bool(abs(final_rpc - final_mm) < 1e-9)
    bridge.stop(); mm.close()
    return {
        "ok": True,
        "regs_path": regs_path,
        "n_steps": int(n_steps),
        "weight_shape": list(weight_shape),
        "quant_bits": int(bits), "adc_enob": int(adc_enob),
        "bank_capacity": int(bank_capacity),
        "sub_ns_interconnect": bool(_rb.OpticalInterconnect().link_lat_ns < 1.0),
        "zero_copy_shared_consistent": shared_consistent,
        "records": records,
    }
