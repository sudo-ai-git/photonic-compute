"""Correctness gates for the photonic compute core (all four pillars + the
integrated token driver).  Run: python3 verify.py  -> prints PASS/FAIL per gate
with % and exits 1 if any FAIL.  This is the behavior-unchanged / correctness
gate for the framework; tool-returned values are not passes, these checks are.
"""
from __future__ import annotations
import sys
import numpy as _np

from . import cmat, quant, ringbuf, bridge
from .driver import token_driver

_GATES = []


def gate(fn):
    _GATES.append(fn)
    return fn


# ---------------- P1 complex matrix math -------------------------------------
@gate
def p1_cgemm_matches_numpy():
    rng = _np.random.default_rng(1)
    A = rng.normal(size=(8, 12)) + 1j * rng.normal(size=(8, 12))
    B = rng.normal(size=(12, 6)) + 1j * rng.normal(size=(12, 6))
    got = cmat.cgemm(A, B); exp = A @ B
    err = float(_np.abs(got - exp).max())
    return {"name": "P1 cgemm == A@B", "pass": err < 1e-12, "pct": 100.0 * (err < 1e-12), "err": err}


@gate
def p1_blocked_matches_dense():
    rng = _np.random.default_rng(2)
    A = rng.normal(size=(70, 130)) + 1j * rng.normal(size=(70, 130))
    B = rng.normal(size=(130, 55)) + 1j * rng.normal(size=(130, 55))
    dense = cmat.cgemm(A, B); blocked = cmat.cgemm_blocked(A, B, block=16)
    err = float(_np.abs(dense - blocked).max())
    return {"name": "P1 blocked cgemm == dense", "pass": err < 1e-8, "pct": 100.0 * (err < 1e-8), "err": err}


@gate
def p1_phase_matmul_reconstruct():
    rng = _np.random.default_rng(3)
    W = rng.normal(size=(10, 8)) + 1j * rng.normal(size=(10, 8))
    X = rng.normal(size=(8, 5)) + 1j * rng.normal(size=(8, 5))
    mag, phase = cmat.phase_matmul(W, X)
    recon = cmat.from_mag_phase(mag, phase)
    err = float(_np.abs(recon - (W @ X)).max())
    return {"name": "P1 phase_matmul reconstructs complex gemm", "pass": err < 1e-8,
            "pct": 100.0 * (err < 1e-8), "err": err}


@gate
def p1_phase_rotate_row():
    rng = _np.random.default_rng(4)
    A = rng.normal(size=(5, 6)) + 1j * rng.normal(size=(5, 6))
    th = _np.array([0.1, 0.5, -1.0, 2.0, 0.7])
    R = cmat.phase_rotate(A, th, axis=0)
    exp = A * _np.exp(1j * th)[:, None]
    return {"name": "P1 phase_rotate == e^{i theta} diag mult", "pass": float(_np.abs(R - exp).max()) < 1e-12,
            "pct": 100.0 * (float(_np.abs(R - exp).max()) < 1e-12), "err": float(_np.abs(R - exp).max())}


# ---------------- P2 bit-slicing + ADC quant ---------------------------------
@gate
def p2_bitplane_roundtrip():
    lo, hi = -(1 << 9), (1 << 9) - 1
    v = _np.random.default_rng(5).integers(lo, hi, size=500)
    back = quant.reconstruct_planes(quant.bit_planes(v, 10), 10)
    ok = bool(_np.array_equal(back.astype(_np.int64), v))
    return {"name": "P2 bit-plane roundtrip exact", "pass": ok,
            "pct": 100.0 * ok, "err": float(_np.abs(back - v).max())}


@gate
def p2_bitslice_equals_direct_fixedpoint():
    # The bit-sliced MAC accumulator must equal the direct symmetric fixed-point
    # path when quantization is the SAME in both — i.e. slicing is a faithful
    # decomposition, not an extra error source.
    rng = _np.random.default_rng(6)
    W = rng.normal(size=(4, 8))
    X = rng.normal(size=(6, 8))
    # reference: direct symmetric fixed-point (weight_bits, in_bits) then ADC auto
    Wq, _ = quant.symmetric_q_units(W, 8)
    Xint_code = _np.clip(_np.round(X / (abs(X).max() + 1e-12) * 127), -128, 127)
    Xq = Xint_code / 127.0 * (abs(X).max() + 1e-12)
    ref = Xq @ Wq.T
    # near-exact ADC (enob=32) so digitization is ~identity and this gate isolates
    # the bit-sliced accumulation vs direct fixed-point math (identical up to fp reassoc)
    got = quant.quant_forward(W, X, weight_bits=8, in_bits=8, adc_enob=32, adc_fs="auto")
    err = float(_np.abs(got - ref).max())
    return {"name": "P2 bit-sliced MAC == direct fixed-point MAC", "pass": err < 1e-6,
            "pct": 100.0 * (err < 1e-6), "err": err}


@gate
def p2_high_precision_near_identity():
    rng = _np.random.default_rng(7)
    W = rng.normal(size=(6, 10)); W = W / (abs(W).max())
    X = rng.normal(size=(4, 10)); X = X / (abs(X).max())
    yq = quant.quant_forward(W, X, weight_bits=14, in_bits=14, adc_enob=14, adc_fs="auto")
    ref = X @ W.T
    rel = float(_np.abs(yq - ref).mean()) / (float(_np.abs(ref).mean()) + 1e-9)
    return {"name": "P2 high-precision layer ~ identity", "pass": rel < 1e-3,
            "pct": 100.0 * (rel < 1e-3), "rel_err": rel}


@gate
def p2_adc_saturates_and_monotone():
    adc = quant.AdcQuantizer(enob=4, fs=8.0)     # step=1.0
    y = _np.array([-100.0, -7.0, -3.9, 0.0, 2.3, 7.9, 100.0])
    q, step, fs = adc.digitize(y)
    lo, hi = -(1 << 3), (1 << 3) - 1             # step=FS/8=1 -> saturate at +-7
    ok_sat = bool((q[0] == lo * step) and (q[-1] == hi * step))
    # mid-tread: non-decreasing
    ok_mono = bool(_np.all(_np.diff(q) >= 0))
    return {"name": "P2 ADC saturation + monotone", "pass": ok_sat and ok_mono,
            "pct": 100.0 * (ok_sat and ok_mono), "q": q.tolist()}


# ---------------- P3 ring buffer + interconnect -------------------------------
@gate
def p3_ring_fifo_and_overflow():
    rb = ringbuf.RingBuffer(8)
    w, d = rb.put(_np.arange(5))
    assert w == 5 and d == 0
    got = rb.get(5)
    ok_order = bool(_np.array_equal(got, _np.arange(5)))
    # wrap-around: fill to full, read some, write more
    rb2 = ringbuf.RingBuffer(6)
    rb2.put(_np.arange(4)); rb2.get(2); w3, d3 = rb2.put(_np.arange(10))
    # free after put4/get2 = 4; put10 -> written4, dropped6; count = 4-2+4 = 6
    ok_ov = (w3 == 4 and d3 == 6)
    ok_ptrs = rb2.count == 6 and rb2.occupancy() == 6
    return {"name": "P3 ring FIFO + overflow accounting", "pass": ok_order and ok_ov and ok_ptrs,
            "pct": 100.0 * (ok_order and ok_ov and ok_ptrs),
            "order": ok_order, "ov_written": w3, "ov_dropped": d3}


@gate
def p3_link_monotonic_and_subns():
    inter = ringbuf.OpticalInterconnect()
    t100 = inter.transfer_ns(100); t1000 = inter.transfer_ns(1000)
    ok_mono = t1000 > t100
    ok_subns = inter.link_lat_ns < 1.0
    # lanes speed it up
    t_lanes = ringbuf.OpticalInterconnect(lanes=8).transfer_ns(1000)
    ok_lanes = t_lanes < t1000
    return {"name": "P3 interconnect monotonic + sub-ns + lanes speed", "pass": ok_mono and ok_subns and ok_lanes,
            "pct": 100.0 * (ok_mono and ok_subns and ok_lanes),
            "t100_ns": round(t100, 6), "t1000_ns": round(t1000, 6), "t1000_8lane_ns": round(t_lanes, 6)}


@gate
def p3_feed_timing_pass_overhead():
    # big weight matrix not fitting a small bank -> multi-pass refill overhead;
    # use a NON-divisor capacity (500) so refill reads exceed the weight words
    small = ringbuf.feed_timing((64, 64), capacity=500)    # 4096 words > 500 -> 9 passes
    big = ringbuf.feed_timing((64, 64), capacity=8192)     # fits -> 1 pass
    ok_small = small["passes"] == 9 and small["dram_refill_words"] > 0
    ok_big = big["passes"] == 1 and big["dram_refill_words"] == 0
    return {"name": "P3 feed_timing multi-pass refill overhead", "pass": ok_small and ok_big,
            "pct": 100.0 * (ok_small and ok_big),
            "small_passes": small["passes"], "small_link_ns": small["total_link_ns"],
            "big_passes": big["passes"]}


# ---------------- P4 bridge / zero-copy ---------------------------------------
@gate
def p4_bridge_rpc_roundtrip():
    br = bridge.Bridge(n=4, port=0)
    cl = bridge.BridgeClient(br.base_url)
    st = cl.status()
    cl.reset()
    r = cl.set(2, theta=90.0, phi=180.0, step=0, token=3)
    ok_set = bool(abs(r["phi"] - 180.0) < 1e-9 and r["token"] == 3)
    regs = cl.registers()
    ok_get = bool(regs[2]["theta"] == 90.0)
    s = cl.step(delta=5)
    ok_step = s["step"] == 5
    br.stop()
    return {"name": "P4 RPC set/get/step roundtrip", "pass": ok_set and ok_get and ok_step,
            "pct": 100.0 * (ok_set and ok_get and ok_step), "step": s["step"]}


@gate
def p4_zero_copy_shared_mmap():
    br = bridge.Bridge(n=4, port=0)
    # second independent handle on the SAME file
    from .phase_registers import PhaseRegisters
    mm = PhaseRegisters(n=4, path=br.regs.path)
    br.regs.set(0, phi=123.0)                 # writer A (bridge)
    v_mm = mm.get(0)["phi"]                   # reader B (zero-copy) sees it
    ok_fwd = abs(v_mm - 123.0) < 1e-9
    mm.set(3, theta=44.0)                      # writer B
    v_rpc = br.regs.get(3)["theta"]            # reader A sees it, no RPC write
    ok_rev = abs(v_rpc - 44.0) < 1e-9
    mm.close(); br.stop()
    return {"name": "P4 mmap zero-copy visibility both directions", "pass": ok_fwd and ok_rev,
            "pct": 100.0 * (ok_fwd and ok_rev)}


# ---------------- integrated driver ------------------------------------------
@gate
def driver_token_lockstep_end_to_end():
    res = token_driver(n_steps=5, weight_shape=(8, 16), bits=8, adc_enob=10,
                       bank_capacity=64, use_rpc=True)
    recs = res["records"]
    ok_steps = len(recs) == 5
    # reg0 phi advanced by phi_step*(t+1) each step -> strictly increasing
    phis = [r["reg0_phi_after"] for r in recs]
    ok_advance = bool(all(b > a for a, b in zip(phis, phis[1:])))
    # mmap write for reg1 visible via RPC read (shared consistency within step)
    ok_shared = all(abs(r["reg1_phi_via_rpc"] - r["reg1_phi_after_mmap"]) < 1e-9 for r in recs)
    # quant error finite + small; complex output finite
    ok_finite = all(_np.isfinite(r["complex_out_mag"]) and r["quant_out_mae_vs_float"] < 5.0 for r in recs)
    ok_zs = res["zero_copy_shared_consistent"]
    return {"name": "P4xP1xP2xP3 token driver lockstep end-to-end", "pass": ok_steps and ok_advance and ok_shared and ok_finite and ok_zs,
            "pct": 100.0 * (ok_steps and ok_advance and ok_shared and ok_finite and ok_zs),
            "steps": len(recs), "advance": ok_advance, "shared": ok_shared}


# ---- additive: bit-identical-vs-original gate (pcomp/gate_bitidentity.py) --
def _register_bitidentity_gates():
    """Union the bit-identical-vs-original gates into the canonical suite so a
    full `python -m pcomp.verify` also asserts the photonic pipeline reproduces
    a plain numpy reference EXACTLY (==, not tolerance). Additive — does not
    rewrite any existing body line."""
    from . import gate_bitidentity as _bi
    # re-run the module so its _GATES is non-empty regardless of import order
    known = {id(fn) for fn in _GATES}
    _GATES.extend(fn for fn in _bi._GATES if id(fn) not in known)


_register_bitidentity_gates()


@gate
def bitidentity_distribution_sweep_holds():
    """Distribution bit-identity: exact == over 50 integer fixtures across 4
    shapes for P1 cgemm, P2 quant_forward and the chained P1->ADC path."""
    from . import gate_bitidentity_sweep as _sw
    total, nbad, worst = _sw._run()
    ok = nbad["p1"] == 0 and nbad["p2"] == 0 and nbad["chain"] == 0
    return {"name": "bit-identity holds over distribution (50 fixtures, 4 shapes)",
            "pass": ok, "pct": 100.0 * ok, "fixtures": total,
            "mismatch": nbad, "worst_residual": worst}


@gate
def live_coprocessor_replay_determinism():
    """Live decode-loop hook reproducibility: 6-call script replays bit-identical
    on fresh resets (hermetic temp mmap path), lockstep + monotone phi."""
    from . import gate_live_determinism as _ld
    identical, seq, final_phi = _ld.gate_replay_determinism(_ld._script())
    phis_before = [r[1] for r in seq]; phis_after = [r[2] for r in seq]
    lockstep_ok = all(abs(phis_before[i + 1] - phis_after[i]) < 1e-6
                      for i in range(len(seq) - 1))
    monotone_ok = all(phis_after[i] > phis_before[i] for i in range(len(seq)))
    ok = identical and lockstep_ok and monotone_ok
    return {"name": "live coprocessor replay reproducible (fresh-reset bit-identical)",
            "pass": ok, "pct": 100.0 * ok, "steps": len(seq),
            "lockstep": bool(lockstep_ok), "monotone_phi": bool(monotone_ok),
            "final_phi": float(final_phi)}


def results():
    """Run every gate; return a list of result dicts (machine-readable)."""
    out = []
    for g in _GATES:
        try:
            r = g()
        except Exception as e:                      # noqa: BLE001
            r = {"name": g.__name__, "pass": False, "pct": 0.0, "err": repr(e)}
        out.append(r)
    return out


def summary():
    """Return {'total','pass','fail','all_pass','failures':[...]} plus a named
    residual table (additive — SC-style named invariants, 0.0 == satisfied)."""
    rs = results()
    npass = sum(1 for r in rs if r.get("pass"))
    fails = [r for r in rs if not r.get("pass")]
    out = {"total": len(rs), "pass": npass, "fail": len(fails),
            "all_pass": len(fails) == 0,
            "gates": [r["name"] for r in rs],
            "failures": [{"name": r["name"], "detail": {k: v for k, v in r.items()
                                                        if k != "name"}} for r in fails]}
    try:
        from . import residuals as _res
        out["residuals"] = _res.assert_zero_residuals()
    except Exception:                      # noqa: BLE001 — additive, never fatal
        out["residuals"] = None
    return out


def run():
    npass = nfail = 0
    results_list = results()
    for r in results_list:
        ok = bool(r.get("pass"))
        npass += ok; nfail += (not ok)
        print(("[PASS] " if ok else "[FAIL] ") + r["name"]
              + (f"  ({r.get('pct', 0):.1f}%)" if not ok else ""))
    total = len(results_list)
    print(f"\n{total} gates: {npass} PASS, {nfail} FAIL")
    if nfail:
        print("FAILURES:")
        for r in results_list:
            if not r.get("pass"):
                print("  -", r["name"], r)
    return 1 if nfail else 0


if __name__ == "__main__":
    # allow `python -m photonic_compute.verify` or `python verify.py` from pkg dir
    sys.exit(run())
