#!/usr/bin/env python3
"""
photonic_scratch.py — zero-context photonic scratchpad.

Loads the photonic-logic plugin's deterministic functions directly (no LLM,
no gateway, no token spend) and gives an interactive REPL + one-shot mode for
exploring XPM-gate / cavity-Q / ALU / adder-sizing combos.

Usage:
    python3 photonic_scratch.py                 # interactive REPL
    python3 photonic_scratch.py gate 180 180 0  # one-shot expression
    echo "gate 90 90 46 / q 0.85 / log finding" | python3 photonic_scratch.py

The math is bit-identical to the plugin (imports its __init__.py): gate I =
cos^2((phi0+thetaA*A+thetaB*B)/2 in radians), bit = I>=0.5 (xor invert).

Scratch log lives at ~/.hermes/photonic_scratch.md (timestamped notes survive
sessions — no model context needed to remember them).
"""
import importlib.util
import math
import os
import sys

PLUGIN = os.path.expanduser("~/.hermes/plugins/photonic-logic/__init__.py")
SCRATCH = os.path.expanduser("~/.hermes/photonic_scratch.md")

def _load():
    spec = importlib.util.spec_from_file_location("photonic_logic", PLUGIN)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)   # register() is NOT invoked at import -> safe
    return m

P = _load()

# Known single-stage gate recipes: name -> expected bit pattern over (00,01,10,11)
TARGETS = {
    "XOR":  [0, 1, 1, 0],
    "XNOR": [1, 0, 0, 1],
    "AND":  [0, 0, 0, 1],
    "NAND": [1, 1, 1, 0],
    "OR":   [0, 1, 1, 1],
    "NOR":  [1, 0, 0, 0],
}
INPUTS = [(0, 0), (0, 1), (1, 0), (1, 1)]

def _bits(thetaA, thetaB, phi0, invert=False):
    Is = []
    for A, B in INPUTS:
        I = P._gate_I(thetaA, thetaB, phi0, A, B)
        b = 1 if I >= 0.5 else 0
        if invert:
            b ^= 1
        Is.append((A, B, I, b))
    return Is

def cmd_gate(args):
    if len(args) < 3:
        return "gate <thetaA> <thetaB> <phi0> [invert]\n  full 4-state table + best-margin target match"
    tA, tB, ph = float(args[0]), float(args[1]), float(args[2])
    inv = len(args) > 3 and args[3].lower() in ("1", "true", "inv")
    rows = _bits(tA, tB, ph, inv)
    pat = [b for *_ , b in rows]
    out = [f"gate thetaA={tA} thetaB={tB} phi0={ph} invert={inv}"]
    for (A, B, I, b) in rows:
        out.append(f"  A={A} B={B}  I={I:.4f}  bit={b}")
    # match a single-stage target (pattern or its complement = invert)
    match = []
    for name, exp in TARGETS.items():
        if pat == exp:
            marg = min(abs(I - 0.5) for *_ , I, _ in rows)
            match.append(f"{name}  pattern={pat}  margin={marg:.3f}")
        elif [1 - x for x in pat] == exp:
            marg = min(abs(I - 0.5) for *_ , I, _ in rows)
            match.append(f"{name} (via invert)  margin={marg:.3f}")
    out.append("  matches: " + ("; ".join(match) if match else "none (pattern " + ",".join(map(str, pat)) + " not a single-stage target)"))
    return "\n".join(out)

def cmd_q(args):
    if not args:
        return "q <kappa> [Psat]  (default Psat=10)"
    k = float(args[0]); ps = float(args[1]) if len(args) > 1 else 10.0
    return P.tool_photonic_q(kappa=k, Psat=ps)

def cmd_alu(args):
    if len(args) < 3:
        return "alu <a> <b> <op:add|sub|xor|and|or|sll|srl|slt>"
    return P.tool_photonic_alu(a=int(args[0]), b=int(args[1]), op=args[2])

def cmd_recipe(_args=None):
    L = ["Best-margin single-stage recipes — point is (thetaA,thetaB,phi0) deg:",
         "  XOR  (180,180,0)   pattern [0,1,1,0]  margin 0.500  (via invert — raw bits are XNOR [1,0,0,1])",
         "  AND  (88,88,138)   pattern [0,0,0,1]  margin 0.347  (direct)  [also 90,90,134]",
         "  OR   (90,90,224)   pattern [0,1,1,1]  margin 0.347  (direct)  [also 90,90,222 m0.335]",
         "  NOR  (90,90,46)    pattern [1,0,0,0]  margin 0.347  (direct)",
         "  NAND (90,90,0)     degenerate: bits(0,1)/(1,0) sit exactly on I=0.5 (margin 0.000);",
         "        reach NAND via AND+invert, or 2-level NAND-composite for 0100/1011.",
         "NOR = ~OR and NAND = ~AND: same thetaA/thetaB, phase tuned to sit low-side (46/90-ish) vs",
         "        high-side (224/134-ish) of threshold — the two 4-state patterns are complements.",
         "Confirm any point live:  gate <thetaA> <thetaB> <phi0>"]
    return "\n".join(L)

def _log(msg):
    pre = os.path.getsize(SCRATCH) if os.path.exists(SCRATCH) else 0
    with open(SCRATCH, "a") as f:
        f.write("# " + __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S") + chr(10) + msg + chr(10))
    post = os.path.getsize(SCRATCH)
    line = "logged -> %s" % SCRATCH
    if post > 100 * 1024:
        line += ("   [[soft-cap: scratch now %dKB (%dKB -> +%dKB). `show` slurs the WHOLE "
                 "file into any model turn that calls it - run `clear`, or `log` a path-pointer "
                 "instead of big blobs.]]" % (post/1024, pre/1024, (post-pre)/1024))
    return line

def cmd_log(args):
    return _log(" ".join(args)) if args else "log <text>  (append timestamped note)"

def cmd_show(_args=None):
    return open(SCRATCH).read().rstrip() if os.path.exists(SCRATCH) else "(scratch empty)"

def cmd_clear(_args=None):
    open(SCRATCH, "w").close()
    return f"cleared {SCRATCH}"

def cmd_adder(args):
    # quick ripple-adder sizing on the XPM gate set (5 gates / full-adder bit)
    if args:
        N = int(args[0])
        # depth model from Target-B: gates=N*5, carry chain depth ~ N (ripple)
        kappa = float(args[1]) if len(args) > 1 else 0.80
        S = P._passive_stages(kappa)
        depth = 4 * N           # ~ per-bit depth proxy (carry-in to carry-out ripple)
        amps = max(0, math.ceil(depth / S) - 1) if S else 0
        return f"8-bit-ish ripple sizing: N={N} kappa={kappa}\n  gates={N*5}  passive_stages S={S}  ~depth={depth}  restoring_amps~{amps}  Q={int(1000/(1-kappa))}"
    return "adder <N> [kappa]  (ripple sizing: gates=N*5, amps from passive margin)"

def _dispatch(toks):
    if not toks:
        return ""
    c, a = toks[0].lower(), toks[1:]
    if c in ("gate", "g"): return cmd_gate(a)
    if c in ("q",):        return cmd_q(a)
    if c in ("alu",):      return cmd_alu(a)
    if c in ("recipe", "r"): return cmd_recipe()
    if c in ("log",):      return cmd_log(a)
    if c in ("show",):     return cmd_show()
    if c in ("clear", "cls"): return cmd_clear()
    if c in ("adder",):    return cmd_adder(a)
    if c in ("help", "h", "?"): return _help()
    if c in ("quit", "exit"): sys.exit(0)
    return f"unknown: {c}  (try help)"

def _help():
    return ("commands:  gate <tA> <tB> <phi0> [inv] | q <kappa> [Psat] | alu <a> <b> <op>"
            " | adder <N> [kappa] | recipe | log <note> | show | clear | help | quit\n"
            "one-shot:  python3 photonic_scratch.py <command> <args>")

def main():
    if len(sys.argv) > 1:
        print(_dispatch(sys.argv[1:]))
        return
    print("photonic scratchpad  (zero-context, plugin math)  —  help / quit")
    try:
        while True:
            try:
                line = input("ph> ").strip()
            except EOFError:
                print(); break
            if not line:
                continue
            print(_dispatch(line.split()) or "")
    except KeyboardInterrupt:
        print()

if __name__ == "__main__":
    main()
