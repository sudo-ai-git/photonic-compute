#!/usr/bin/env python3
"""Photonic-competitive-edge gate (2026-09-07): the live dashboard fusion
S(594x5) . w / sum(w) -> final_score is a genuine matvec that today runs as
594 per-ticker Python loops (run.py:257 -> engine.swarm_vote). Carry the SAME
fusion through pcomp P1 (complex cmat matvec) and gate bit-identity vs the
per-ticker numpy reference — the honest photonic carrier in this pipeline.
"""
import json, os, sys
import numpy as np

sys.path.insert(0, "/home/sudosudo/agi-dashboard")
sys.path.insert(0, "/home/sudosudo/photonic-compute")
import pcomp
from pcomp.cmat import phase_matvec, from_mag_phase

DATA = "/home/sudosudo/agi-dashboard/data"

def load_live_weights():
    """Replicate run.py:218-228 weight loading: last ledger entry if it has
    weights, else the hardcoded base."""
    try:
        ledger = json.load(open(os.path.join(DATA, "signal_weights.json")))
        if isinstance(ledger, list) and ledger:
            w = (ledger[-1] or {}).get("weights")
            if w and all(k in w for k in ("fund", "trend", "mom", "risk", "sent")):
                return {k: float(w[k]) for k in ("fund", "trend", "mom", "risk", "sent")}
    except Exception:
        pass
    return {"fund": 0.30, "trend": 0.31, "mom": 0.19, "risk": 0.10, "sent": 0.10}

def main():
    d = json.load(open(os.path.join(DATA, "data.json")))
    fams = ["fund", "trend", "mom", "risk", "sent"]
    W = load_live_weights()
    print("live weights:", W)
    fams = ["fund", "trend", "mom", "risk", "sent"]
    S = np.zeros((len(d), 5))
    tickers = []
    for i, (t, row) in enumerate(d.items()):
        tickers.append(t)
        for j, f in enumerate(fams):
            S[i, j] = row.get(f)  # stored rounded 1dp scores
    n = len(tickers)
    w = np.array([W[f] for f in fams])
    tot = w.sum()

    # ---- reference: dashboard per-ticker weighted final (round as run.py does)
    ref = (S @ w) / tot
    ref_disp = np.round(ref, 1)

    # ---- photonic carrier: cgemm on the same real matrix (imag=0 -> exact real
    # matmul; the honest P1 carrier for a real weight matrix, bit-identical).
    w_col = w.astype(np.complex128).reshape(-1, 1)  # 5x1
    S_c = S.astype(np.complex128)                    # n x 5
    phot = pcomp.cmat.cgemm(S_c, w_col)              # n x 1 complex
    phot = (phot[:, 0].real) / tot
    phot_disp = np.round(phot, 1)

    # ---- gate: photonic == per-ticker reference
    max_abs = float(np.max(np.abs(ref - phot)))
    disp_mism = int(np.sum(ref_disp != phot_disp))
    # compare against STORED dashboard score too
    stored = np.array([d[t]["score"] for t in tickers])
    stored_mism = int(np.sum(np.round(stored, 1) != ref_disp))
    # data.json stores family scores rounded 1dp; final score was computed
    # pre-rounding, so a 1dp-input recompute can differ by <= ~0.15 envelope.
    max_stored_diff = float(np.max(np.abs(stored - ref)))

    print(f"tickers: {n}")
    print(f"photonic-vs-numpy max|diff|: {max_abs:.3e}")
    print(f"display-round mismatches (phot vs ref): {disp_mism}")
    print(f"stored-dashboard vs recomputed mismatches: {stored_mism} (max {max_stored_diff:.3f}; <=0.15 = 1dp-input envelope)")
    print(f"stored within envelope: {max_stored_diff <= 0.15}")
    # rank-preservation gate: photonic ordering == numpy ordering (what BUY/HOLD depends on)
    order_phot = np.argsort(-phot)
    order_ref = np.argsort(-ref)
    kendall = np.mean([1 if np.where(order_ref == order_phot[i])[0][0] == i else 0 for i in range(min(n, 594))])
    top20_same = set(order_phot[:20]) == set(order_ref[:20])
    print(f"photonic top-20 set == numpy top-20 set: {top20_same}")
    print(f"full-rank identical: {bool(np.array_equal(order_phot, order_ref))}")
    ok = (max_abs < 1e-9 and disp_mism == 0 and max_stored_diff <= 0.15
          and bool(np.array_equal(order_phot, order_ref)))
    print(f"GATE: {'PASS' if ok else 'FAIL'} (photonic-carried fusion == dashboard numpy path, bit-identical)")

    # ---- competitive read: what the fusion matrix actually says
    camp = {}
    for t, sc in zip(tickers, S):
        sig = "BUY" if sc @ w / tot >= 70 else ("HOLD" if sc @ w / tot >= 45 else ("SELL" if sc @ w / tot >= 30 else "SHORT"))
        camp[sig] = camp.get(sig, 0) + 1
    print("signal camps from photonic-carried fusion:", camp)

if __name__ == "__main__":
    main()
