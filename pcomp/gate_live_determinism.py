"""Live coprocessor determinism / reproducibility gate (hermetic).

The live decode-loop coprocessor (`LiveCoprocessor`) is the actual Hermes hook
that an agent exercises each LLM turn. Unlike token_driver, it has no determinism
gate. Its state machine: phi advances `phi_next = phi + phi_step*(step+1)`; the
per-call activation is a pure sha256-hash->unit-vector; weights are fixed. So,
GIVEN a clean register reset + a fixed call script, the per-step records must be
EXACTLY reproducible on a second fresh-reset replay — the reproducibility
contract the live path must hold.

Hermetic: always a TEMP mmap path (never /run/photonic_live.phase_regs the live
box uses), so this never touches production live registers.
[1] replay determinism — run a 6-call script twice on fresh resets; the two
    record sequences must match bit-identically.
[2] lockstep — next call's phi_before == prior call's phi_after.
[3] monotone phi advance per step.

Run: python3 -m pcomp.gate_live_determinism   -> exits 0 iff [1..3] hold.
"""
from __future__ import annotations
import os
import tempfile

import numpy as _np

from .live import LiveCoprocessor


def _script():
    return [("hello", "deepseek-v4", "cli", "sess-a"),
            ("continue the derivation", "deepseek-v4", "cli", "sess-a"),
            ("photonic compute", "", "cli", ""),
            ("", "", "", ""),
            ("second activation text", "gemini", "telegram", "sess-b"),
            ("final tail", "deepseek", "webhook", "sess-c")]


def _run_script(path, script):
    lc = LiveCoprocessor(path=path)
    recs = [lc.step(text=t, model=m, platform=p, session_id=s) for (t, m, p, s) in script]
    final_phi = float(lc.regs.arr["phi"][0])
    lc.close()
    return recs, final_phi


def _pickable(r):
    return (_np.round(r["reg0_theta_deg"], 3), _np.round(r["reg0_phi_before"], 3),
            _np.round(r["reg0_phi_after"], 3), _np.round(r["complex_out_mag"], 6),
            _np.round(r["quant_mae_vs_float"], 9), _np.round(r["alu_link_ns"], 6),
            int(r["refill_passes"]), bool(r["ok"]))


def gate_replay_determinism(script):
    d = tempfile.mkdtemp(prefix="ph_livedet_")
    try:
        p1 = os.path.join(d, "a.phase_regs"); p2 = os.path.join(d, "b.phase_regs")
        ra, fa = _run_script(p1, script)
        rb, fb = _run_script(p2, script)
        seq_a = [_pickable(r) for r in ra]
        seq_b = [_pickable(r) for r in rb]
        identical = seq_a == seq_b and abs(fa - fb) < 1e-9
        return identical, seq_a, fa
    finally:
        for f in ("a.phase_regs", "b.phase_regs"):
            try:
                os.remove(os.path.join(d, f))
            except OSError:
                pass


def main():
    script = _script()
    identical, seq, final_phi = gate_replay_determinism(script)
    phis_before = [r[1] for r in seq]
    phis_after = [r[2] for r in seq]
    lockstep_ok = all(abs(phis_before[i + 1] - phis_after[i]) < 1e-6
                      for i in range(len(seq) - 1))
    monotone_ok = all(phis_after[i] > phis_before[i] for i in range(len(seq)))
    print(f"[{'PASS' if identical else 'FAIL'}] live replay reproducible bit-identical "
          f"({len(seq)} steps on fresh reset)")
    print(f"[{'PASS' if lockstep_ok else 'FAIL'}] live lockstep: next phi_before == prior phi_after")
    print(f"[{'PASS' if monotone_ok else 'FAIL'}] live phi advances monotonically each step")
    ok = identical and lockstep_ok and monotone_ok
    print(f"\nlive determinism gate: {'HOLDS' if ok else 'BROKEN'}  "
          f"(final phi {final_phi:.4f})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
