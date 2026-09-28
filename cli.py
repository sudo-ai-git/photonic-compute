#!/usr/bin/env python3
"""photonic-compute launcher — exercise all four pillars without an LLM.

  python3 cli.py cmat <m> <n> [block]     P1 complex/phase GEMM
  python3 cli.py quant <rows> <in> <out>  P2 fp32 bit-slice + ADC quant layer
  python3 cli.py ringbuf <di> <do> <cap>  P3 ring-bank sub-ns interconnect schedule
  python3 cli.py bridge [n]               P4 loopback RPC bridge + status (Ctrl-C)
  python3 cli.py tokenstep [steps]        integrated P4xP1xP2xP3 lockstep driver
  python3 cli.py verify                   run all correctness gates (exit 0 iff all PASS)

Canonical math lives in the pcomp/ package; this CLI and the Hermes in-process
toolset both import pcomp so they cannot drift apart.
"""
from __future__ import annotations
import os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))     # parent of pcomp/
sys.path.insert(0, _HERE)

import numpy as _np                          # noqa: E402
import pcomp.cmat as cmat                     # noqa: E402,F401
import pcomp.quant as quant
import pcomp.ringbuf as ringbuf
import pcomp.bridge as bridge
import pcomp.driver as driver


def _hdr(s):
    print("\n=== " + s + " ===")


def cmd_cmat(a):
    mn, nn = int(a[0]), int(a[1])
    blk = int(a[2]) if len(a) > 2 else 32
    rng = _np.random.default_rng(0)
    A = rng.normal(size=(mn, nn)) + 1j * rng.normal(size=(mn, nn))
    B = rng.normal(size=(nn, mn)) + 1j * rng.normal(size=(nn, mn))
    dense = cmat.cgemm(A, B); blocked = cmat.cgemm_blocked(A, B, block=blk)
    mg, ph = cmat.phase_matmul(A, B)
    _hdr(f"P1 complex GEMM {mn}x{nn} x {nn}x{mn}")
    print(f"  dense vs blocked max|err| = {float(_np.abs(dense - blocked).max()):.3e}")
    print(f"  coherent out magnitude mean = {float(_np.abs(mg).mean()):.4f}")


def cmd_quant(a):
    rows, din, dout = (int(x) for x in a[:3])
    W = _np.random.default_rng(1).normal(size=(dout, din)); W /= abs(W).max()
    X = _np.random.default_rng(2).normal(size=(rows, din)); X /= abs(X).max()
    yq = quant.quant_forward(W, X, weight_bits=8, in_bits=8, adc_enob=10, adc_fs="auto")
    ref = X @ W.T
    _hdr(f"P2 fp32 bit-slice + ADC quant layer {rows}x{din}->{dout}")
    print(f"  mac_ops = {rows * dout * 8} (one analog MAC per input bit-plane)")
    print(f"  bit-sliced+ADC out vs float MAE = {float(_np.abs(yq - ref).mean()):.6f}")


def cmd_ringbuf(a):
    di, do, cap = (int(x) for x in a)
    ft = ringbuf.feed_timing((di, do), cap)
    _hdr(f"P3 ring-bank stream {di}x{do} weights, capacity {cap} words")
    for k in ("words", "passes", "per_pass_words", "dram_refill_words",
              "words_across_alu_link", "total_link_ns", "per_pass_link_ns",
              "bandwidth_words_per_ns", "link_lat_ns"):
        print(f"  {k:24s} = {ft[k]}")
    print(f"  sub-ns interconnect = {ft['sub_ns']}")


def cmd_bridge(a):
    import time, bridge
    n = int(a[0]) if a else 8
    b = bridge.Bridge(n=n, port=0)
    print(f"P4 bridge on {b.base_url}")
    print(f"  mmap backing file = {b.regs.path}")
    print("  GET /status ->", bridge.BridgeClient(b.base_url).status())
    print("  Press Ctrl-C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        b.stop(); print("  stopped.")


def cmd_tokenstep(a):
    steps = int(a[0]) if a else 5
    tokens_per_pass = int(a[1]) if len(a) > 1 else 1
    res = driver.token_driver(n_steps=steps, tokens_per_pass=tokens_per_pass)
    _hdr(f"P4xP1xP2xP3 token lockstep driver, {steps} steps (batch={tokens_per_pass})")
    print(f"  zero-copy shared-consistent = {res['zero_copy_shared_consistent']}")
    for r in res["records"]:
        print(f"  step {r['step']} token {r['token']}: reg0_phi->{r['reg0_phi_after']:7.2f}  "
              f"complex_mag {r['complex_out_mag']:.4f}  quant_mae {r['quant_out_mae_vs_float']:.5f}  "
              f"alu_link {r['alu_link_ns']}ns passes {r['refill_passes']} batch={r['batch_size']}")


def cmd_verify(a):
    import pcomp.verify as verify
    return verify.run()


def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd, a = argv[0], argv[1:]
    fn = {"cmat": cmd_cmat, "quant": cmd_quant, "ringbuf": cmd_ringbuf,
          "bridge": cmd_bridge, "tokenstep": cmd_tokenstep, "verify": cmd_verify}.get(cmd)
    if fn is None:
        print("unknown cmd:", cmd, "\n", __doc__); return 2
    return fn(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
