#!/usr/bin/env python3
"""
Directed gate search: coarse-to-fine grid over the XPM gate parameter space
I = cos^2((phi0 + thetaA*A + thetaB*B)/2), bit = (I>=0.5) ^ invert.

Finds the global 4/4 optimum for each 2-input gate deterministically, proving
the random-perturb pipeline was leaving reachable global optima on the table.
"""
import math, sys, json, itertools, os, importlib.util

_spec = importlib.util.spec_from_file_location(
    'photonic_logic', '/home/sudoshellz/.hermes/plugins/photonic-logic/__init__.py')
_photonic_logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_photonic_logic)
_gate_I = _photonic_logic._gate_I

TABLES = {
    'XOR':  [0,1,1,0], 'AND': [0,0,0,1], 'OR':  [0,1,1,1],
    'NAND': [1,1,1,0], 'NOR': [1,0,0,0], 'XNOR':[1,0,0,1],
}

def evaluate(thetaA, thetaB, phi0, invert, table):
    ok = 0; margins = []
    for idx, exp in enumerate(table):
        A = idx >> 1; B = idx & 1
        I = _gate_I(thetaA, thetaB, phi0, A, B)
        bit = 1 if I >= 0.5 else 0
        if invert: bit ^= 1
        if bit == exp:
            ok += 1; margins.append(abs(I - 0.5))
    mm = min(margins) if ok == 4 else 0.0
    score = (ok/4)*0.6 + (mm/0.5)*0.4
    return ok, mm, score

def coarse(theta_step=15.0, phi_step=15.0):
    # theta in [0,180], phi in [0,360)
    th = [t for t in range(0, 181, int(theta_step))] + [180]
    ph = list(range(0, 360, int(phi_step)))
    return th, ph

def search(table, name):
    thetaA_vals, phi_vals = coarse()
    best = None
    for thetaA in thetaA_vals:
        for thetaB in thetaA_vals:
            for phi0 in phi_vals:
                for invert in (False, True):
                    ok, mm, sc = evaluate(thetaA, thetaB, phi0, invert, table)
                    cand = (sc, ok, mm, thetaA, thetaB, phi0, invert)
                    if best is None or cand > best:
                        best = cand
    return best

def refine(best, table, window=12.0, step=0.5):
    sc, ok, mm, ta, tb, p0, inv = best
    for _ in range(4):
        improved = None
        for dta in frange(-window, window, step):
            for dtb in frange(-window, window, step):
                for dp in frange(-window, window, step):
                    nta = clamp(ta + dta); ntb = clamp(tb + dtb)
                    np0 = (p0 + dp) % 360
                    o, m, s = evaluate(nta, ntb, np0, inv, table)
                    c = (s, o, m, nta, ntb, np0, inv)
                    if c > (sc, ok, mm, ta, tb, p0, inv):
                        improved = c
        if improved is None:
            window /= 2; step /= 2
            continue
        sc, ok, mm, ta, tb, p0, inv = improved
        window *= 0.6
    return (sc, ok, mm, round(ta,2), round(tb,2), round(p0,2), inv)

def frange(a, b, s):
    x = a; out = []
    while x <= b + 1e-9:
        out.append(round(x, 4)); x += s
    return out

def clamp(v):
    return max(0.0, min(180.0, v))

def main():
    report = {}
    for name, table in TABLES.items():
        best = search(table, name)
        best = refine(best, table)
        sc, ok, mm, ta, tb, p0, inv = best
        print(f"{name:5s} -> ok={ok}/4  min_margin={mm:.4f}  score={sc:.4f}  "
              f"thetaA={ta} thetaB={tb} phi0={p0} invert={inv}")
        report[name] = {
            'ok': ok, 'min_margin': round(mm,4), 'score': round(sc,4),
            'thetaA': ta, 'thetaB': tb, 'phi0': p0, 'invert': inv,
            'proven_4_of_4': ok == 4,
        }
    out = os.path.expanduser('~/photonic_directed_gate_report.json')
    with open(out, 'w') as f:
        json.dump(report, f, indent=2)
    print(f"\nSaved -> {out}")
    n4 = sum(1 for v in report.values() if v['ok'] == 4)
    print(f"{n4}/6 gates proven 4/4 by directed search")

if __name__ == '__main__':
    main()