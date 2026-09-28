#!/usr/bin/env python3
"""
photonic_selftune.py — tune Hermes's own hyperparameters with the photonic
directed optimizer (grid + refine over a cost/quality objective).

The knobs (compression.threshold, compression.target_ratio, memory caps) are
hand-set today. This harness treats them as an evolvable vector, evaluates a
cost model grounded in the measured token economics (cache:fresh ~24:1 is the
dominant cost lever), and converges to the setting that minimises cost while
holding a quality floor — emitting `hermes config set ...` commands you run.

Read-only on config.yaml (never hand-edits it); emits commands, never writes.
"""
import sys, os, json, math, subprocess

HERMES_HOME = os.path.expanduser("~/.hermes")
CONFIG = os.path.join(HERMES_HOME, "config.yaml")

# Knobs and their upstream defaults (hermes_cli/config.py; matching `hermes config show`).
DEFAULTS = {"compression.threshold": 0.50, "compression.target_ratio": 0.20,
            "memory.memory_char_limit": 2200, "memory.user_char_limit": 1375,
            "compression.tail_mode": "lean"}


def read_current():
    """Read the knobs from config.yaml (read-only); fall back to upstream defaults."""
    cur = dict(DEFAULTS)
    try:
        with open(CONFIG) as f:
            txt = f.read()
        # tolerate both `key: value` anywhere and nested `compression:\n  threshold:` form
        for line in txt.splitlines():
            s = line.strip()
            for key in ("threshold:", "target_ratio:", "memory_char_limit:",
                        "user_char_limit:", "tail_mode:"):
                if s.startswith(key):
                    base = {"threshold": "compression.threshold",
                            "target_ratio": "compression.target_ratio",
                            "memory_char_limit": "memory.memory_char_limit",
                            "user_char_limit": "memory.user_char_limit",
                            "tail_mode": "compression.tail_mode"}[key[:-1]]
                    val = s.split(":", 1)[1].strip().strip('"').strip("'")
                    if base.endswith("char_limit"):
                        try: cur[base] = int(val)
                        except Exception: pass
                    elif base.endswith("tail_mode"):
                        cur[base] = val
                    else:
                        try: cur[base] = float(val)
                        except Exception: pass
    except Exception:
        pass
    return cur


def cost_model(threshold, target_ratio, cache_fresh_ratio=24.0):
    """Directional cost model (SCAFFOLD — calibrate against live token data).

    Direction that is grounded in the measured cache:fresh ~24:1 ratio: cache reads
    dominate, so anything that shortens the cacheable prefix is ~24x more expensive
    than it appears. Compress LATER (high threshold) and KEEP more (high ratio) to
    preserve the prompt-cache prefix; only compress aggressively when fresh-token
    spend is the binding constraint. Returns (cost, quality); cost lower=better,
    quality in [0,1] = fraction of context retained."""
    kept = min(1.0, max(0.0, target_ratio))
    # retention quality: later threshold + higher kept fraction => more context survives
    quality = 0.4 * min(1.0, threshold + 0.5) + 0.6 * kept
    # fresh-token savings (compressing removes some context budget)
    fresh = 1.0 + 0.8 * (1.0 - kept) + 0.2 * (1.0 - min(1.0, threshold + 0.5))
    # cache-miss penalty: premature/aggressive compression shortens the shared prefix
    cache_miss = (1.0 - min(1.0, threshold + 0.5)) + 0.5 * (1.0 - kept)
    cost = fresh + cache_fresh_ratio * cache_miss
    return cost, quality


def directed_search(objective, lo_th=0.20, hi_th=0.60, lo_r=0.05, hi_r=0.40):
    """Grid + refine minimisation (photonic global-optimum finder pattern)."""
    best = None
    for th in _frange(lo_th, hi_th, 0.05):
        for r in _frange(lo_r, hi_r, 0.05):
            q = objective(th, r)
            if best is None or q < best[0]:
                best = (q, th, r)
    c, th, r = best
    # refine around the coarse optimum
    for _ in range(3):
        improved = None
        for dth in _frange(-0.04, 0.04, 0.01):
            for dr in _frange(-0.04, 0.04, 0.01):
                nt, nr = round(th + dth, 3), round(r + dr, 3)
                if not (lo_th <= nt <= hi_th and lo_r <= nr <= hi_r):
                    continue
                cq = objective(nt, nr)
                if cq < c:
                    c, improved = cq, (nt, nr)
        if improved is None:
            break
        th, r = improved
    return round(c, 4), th, r


def _frange(a, b, s):
    out = []
    x = a
    while x <= b + 1e-9:
        out.append(round(x, 4))
        x += s
    return out


def main():
    current = read_current()
    print("=== photonic selftune (Hermes hyperparameters) ===")
    print("current knobs:", json.dumps(current))

    # objective: minimse cost subject to quality floor 0.75
    def obj(th, r):
        c, q = cost_model(th, r)
        return c + (1000.0 if q < 0.75 else 0.0)   # hard quality floor

    cost, th, r = directed_search(obj)
    c_only, quality = cost_model(th, r)
    print(f"\noptimal: threshold={th:.2f}  target_ratio={r:.2f}")
    print(f"  cost={c_only:.3f}  quality={quality:.3f}")

    cur_th = current.get("compression.threshold")
    cur_ratio = current.get("compression.target_ratio")
    cmds = []
    if cur_th is None or abs(cur_th - th) > 0.01:
        cmds.append(f"hermes config set compression.threshold {th:.2f}")
    if cur_ratio is None or abs(cur_ratio - r) > 0.01:
        cmds.append(f"hermes config set compression.target_ratio {r:.2f}")

    print("\napply (run these yourself):")
    for c in cmds:
        print("  " + c)
    if not cmds:
        print("  (no change needed — current settings already optimal)")
    print("\nNOTE: emits commands only; never hand-edits config.yaml (Hermes invariant).")


if __name__ == "__main__":
    main()