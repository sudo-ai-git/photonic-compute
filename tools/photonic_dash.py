#!/usr/bin/env python3
"""photonic_dash.py — live strip-chart of the decode-loop coprocessor telemetry.

Renders /tmp/photonic_compute_live.jsonl as a terminal dashboard:
  - header: armed state, record count, log age
  - ASCII strip-charts: reg0 phi_after per fire, complex_out_mag, quant_mae
  - per-session/model/platform fire counts
  - latest record detail
Usage: python3 photonic_dash.py [--watch]   (--watch: repaint every 3s)
"""
import json
import os
import sys
import time

LOG = "/tmp/photonic_compute_live.jsonl"
REGS = __import__("os").path.join(__import__("os").path.expanduser("~"), "photonic-compute", "run", "photonic_live.phase_regs")

def spark(vals, width=52, lo=None, hi=None):
    if not vals:
        return "(no data)"
    lo = lo if lo is not None else min(vals)
    hi = hi if hi is not None else max(vals)
    rng = (hi - lo) or 1.0
    bars = "_\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588"
    idx = [int((v - lo) / rng * (len(bars) - 1)) for v in vals]
    step = max(1, len(idx) // width)
    sel = idx[::step][:width]
    return "".join(bars[i] for i in sel), lo, hi

def load():
    rows = []
    if os.path.exists(LOG):
        for l in open(LOG, encoding="utf-8", errors="replace"):
            l = l.strip()
            if l:
                try:
                    rows.append(json.loads(l))
                except Exception:
                    pass
    return rows

def dash():
    rows = load()
    armed = regs = "?"
    try:
        sys.path.insert(0, __import__("os").path.join(__import__("os").path.expanduser("~"), "photonic-compute"))
        from pcomp import live as pl
        s = pl.live_status()
        armed = s.get("armed")
        regs = os.path.getsize(REGS) if os.path.exists(REGS) else 0
    except Exception as e:
        armed = f"err:{type(e).__name__}"
    print("=" * 66)
    print(f"  PHOTONIC LIVE COPROCESSOR  | armed={armed}  regs_file={regs}B  log={len(rows)} records")
    if rows:
        age = time.time() - os.path.getmtime(LOG)
        last = rows[-1]
        print(f"  last fire {age:6.0f}s ago | step={last.get('step')} "
              f"model={last.get('model') or '?'} platform={last.get('platform') or '?'} "
              f"session={str(last.get('session_id'))[:22]}")
    print("-" * 66)
    phi = [r["reg0_phi_after"] for r in rows if "reg0_phi_after" in r]
    mag = [r["complex_out_mag"] for r in rows if "complex_out_mag" in r]
    mae = [r["quant_mae_vs_float"] for r in rows if "quant_mae_vs_float" in r]
    if phi:
        sp, lo, hi = spark(phi)
        print(f"  reg0 phi_after   {sp}  ({lo:.0f}..{hi:.0f} deg, n={len(phi)})")
    if mag:
        sp, lo, hi = spark(mag)
        print(f"  complex_out_mag  {sp}  ({lo:.3f}..{hi:.3f}, n={len(mag)})")
    if mae:
        sp, lo, hi = spark(mae)
        print(f"  quant_mae        {sp}  ({lo:.5f}..{hi:.5f}, n={len(mae)})")
    print("-" * 66)
    from collections import Counter
    c = Counter((r.get("session_id") or "(none)", r.get("model") or "?", r.get("platform") or "?")
                for r in rows)
    print("  fires by session/model/platform:")
    for (sid, model, plat), n in c.most_common(8):
        print(f"    {n:3d}x  {str(sid)[:26]:26s} {model:16s} {plat}")
    if rows:
        r = rows[-1]
        detail = {k: (round(v, 5) if isinstance(v, float) else v)
                  for k, v in r.items() if k not in ("session_id",)}
        print("  latest record: " + json.dumps(detail)[:180])
    print("=" * 66)

if __name__ == "__main__":
    if "--watch" in sys.argv:
        try:
            while True:
                os.system("clear")
                dash()
                time.sleep(3)
        except KeyboardInterrupt:
            pass
    else:
        dash()
