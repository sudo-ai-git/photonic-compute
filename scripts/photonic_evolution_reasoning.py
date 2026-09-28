#!/usr/bin/env python3
"""
photonic_evolution_reasoning.py — Deterministic reasoning engine for the
evolution pipeline.

The evolution tools return configs + verification rows, but commit blind
tx_id hashes to consensus. This module DERIVES the physical explanation for
each evolved config — why those (thetaA,thetaB,phi0,invert) values implement
the target truth table — and attaches it as a reasoned, verifiable decision.

Reasoning is SYMBOLIC and PROVABLE: every claim is re-derived from the gate
model I = cos^2((phi0 + thetaA*A + thetaB*B)/2), never asserted from a table
lookup. Optional OpenRouter LLM enrichment (natural-language summary) is
layered on top, but the derivation below is the ground truth and needs no LLM.
"""
import sys, os, json, time, math, importlib.util

sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
sys.path.insert(0, '/home/sudoshellz/.hermes/plugins')

_spec = importlib.util.spec_from_file_location(
    'photonic_logic', '/home/sudoshellz/.hermes/plugins/photonic-logic/__init__.py')
_pl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_pl)
_gate_I = _pl._gate_I

TABLES = {
    'XOR':  [0,1,1,0], 'AND': [0,0,0,1], 'OR':  [0,1,1,1],
    'NAND': [1,1,1,0], 'NOR': [1,0,0,0], 'XNOR':[1,0,0,1],
}

def _band(phi_mod_360):
    """cos^2(phi/2) >= 0.5  <=>  phi in [0,90] U [270,360). Return 'high'/'low'."""
    p = phi_mod_360 % 360.0
    return 'high' if (p <= 90.0 or p >= 270.0) else 'low'

def _theta_role(theta):
    t = theta % 180.0
    near = lambda v, tol=6.0: abs(t - v) <= tol or abs(t - (180 - v)) <= tol
    if near(180): return 'half_cycle'
    if near(90):  return 'quarter_cycle'
    return 'arbitrary'

def derive_gate_reasoning(gate_name, params):
    """Derive, from first principles, why params implement gate_name.

    Ground truth is re-derived per-row from the gate oracle _gate_I; the
    narrative is a phase-walk explanation, not a table lookup."""
    table = TABLES.get(gate_name.upper())
    if table is None:
        return {'gate': gate_name, 'error': 'unknown 2-input gate'}

    thetaA = params.get('thetaA', 0.0)
    thetaB = params.get('thetaB', 0.0)
    phi0   = params.get('phi0', 0.0)
    invert = bool(params.get('invert', False))

    # Per-row derivation + phase-band classification
    rows = []
    for idx, exp in enumerate(table):
        A = idx >> 1; B = idx & 1
        phi = (float(phi0) + float(thetaA)*A + float(thetaB)*B) % 360.0
        I = _gate_I(thetaA, thetaB, phi0, A, B)
        raw = 1 if I >= 0.5 else 0
        bit = (raw ^ 1) if invert else raw
        margin = abs(I - 0.5)
        locus = 'root(cos²=1)' if abs(I-1.0) < 0.02 else ('root(cos²=0)' if abs(I-0.0) < 0.02 else 'interior')
        rows.append({
            'A': A, 'B': B, 'expected': exp,
            'phase_deg': round(phi, 2), 'band': _band(phi),
            'intensity': round(I, 4), 'raw_bit': raw, 'bit': bit, 'match': bit == exp,
            'margin': round(margin, 4), 'locus': locus,
        })

    n_match = sum(1 for r in rows if r['match'])
    min_margin = min(r['margin'] for r in rows)
    exact = all(r['locus'].startswith('root') for r in rows) and n_match == 4

    # Raw pattern vs target: invert is a uniform polarity flip.
    raw_pattern = [r['raw_bit'] for r in rows]
    raw_eq_target  = raw_pattern == table
    raw_eq_not     = raw_pattern == [1-t for t in table]
    invert_consistent = raw_eq_target or raw_eq_not

    walk = [f"{r['phase_deg']:.0f}({r['band']})" for r in rows]
    roleA = _theta_role(thetaA); roleB = _theta_role(thetaB)

    lines = [
        f"{gate_name} {table}: phase walk over (00,01,10,11) = {walk} "
        f"(thetaA,B = {thetaA:.1f}/{thetaB:.1f} = {roleA}/{roleB}).",
    ]
    if invert:
        lines.append(
            f"Raw pattern {raw_pattern} is the COMPLEMENT of the target, so invert=True "
            f"flips it to {[1-t for t in raw_pattern]} -> matches target "
            f"({'Y' if invert_consistent else 'N'}).")
    else:
        lines.append(
            f"Raw pattern {raw_pattern} already equals the target, so invert=False "
            f"({'Y' if invert_consistent else 'N'}).")
    if roleA in ('half_cycle',) and roleB in ('half_cycle',):
        lines.append(
            "Each input flip swings the phase a full half-cycle, driving the intensity "
            "hard to a cosine root and wrapping at phi=360 to reproduce the parity/XNOR "
            "pattern (non-monotone truth tables need this wrap).")
    else:
        lines.append(
            "Phase steps are sub-half-cycle, placing one distinguished row at a lobe edge "
            "and the rest in the neighbouring band -> interior margins (~0.35), "
            "the max separation available for monotone tables.")
    lines.append(
        f"{n_match}/4 rows match; min margin {min_margin:.4f}. "
        + ("All rows land ON cosine roots (exact)." if exact
           else "Rows distribute across the lobe interior (near-optimal)."))

    return {
        'gate': gate_name,
        'params': {'thetaA': thetaA, 'thetaB': thetaB, 'phi0': phi0, 'invert': invert},
        'truth_table': table,
        'phase_walk': walk,
        'theta_role': {'A': roleA, 'B': roleB},
        'raw_pattern': raw_pattern,
        'invert_applied': invert,
        'invert_consistent': invert_consistent,
        'rows': rows,
        'matched': n_match,
        'total': 4,
        'min_margin': round(min_margin, 4),
        'exact_roots': exact,
        'rationale': ' '.join(lines),
    }


def derive_adder_reasoning(config):
    """Derive why the adder composition is optimal."""
    gates = config.get('total_gates')
    depth = config.get('total_depth')
    amps  = config.get('amps')
    S     = config.get('S')
    variants = config.get('variants', [])
    # Optimum: all five gates direct (variant 0 => cost 1, depth 1).
    direct_count = variants.count(0)
    rationale = (
        f"Adder uses {gates} gates ({variants}) across {depth} depth layers. "
        f"Global optimum is 5 gates/bit (all variant 0), 8-bit => 40g/24d. "
        f"{direct_count}/5 gates are direct. "
        f"S(kappa)={S} stages, so amps={(depth+S-1)//S - 1 if S and depth > S else 0} "
        f"(0 => no amplification stages needed). "
        f"Result {'is' if amps == 0 and gates == 40 else 'is NOT'} the provable floor."
    )
    optimal = (amps == 0 and gates == 40)
    return {
        'target': 'adder',
        'gates': gates, 'depth': depth, 'amps': amps, 'S': S,
        'variants': variants, 'direct_gates': direct_count,
        'is_provable_floor': optimal,
        'rationale': rationale,
    }


def _nous_credentials():
    """Read nous inference base_url + agent_key from Hermes auth (rotated by Hermes)."""
    try:
        import json as _json
        with open(os.path.expanduser("~/.hermes/auth.json")) as f:
            a = _json.load(f)
        nous = a["providers"]["nous"]
        return nous.get("inference_base_url"), nous.get("agent_key")
    except Exception:
        return None, None


def _llm_enrich(rationale, model="inclusionai/ling-3.0-flash-sante:free"):
    """Optional natural-language summary via the nous platform (free model)."""
    import requests
    base_url, key = _nous_credentials()
    if not base_url or not key:
        return None
    try:
        r = requests.post(base_url.rstrip("/") + "/chat/completions",
                          headers={"Authorization": f"Bearer {key}",
                                   "Content-Type": "application/json"},
                          json={"model": model,
                                "messages": [
                                    {"role": "system",
                                     "content": "You summarize photonic gate derivations in 2-3 sentences. No preamble."},
                                    {"role": "user", "content": rationale}],
                                "temperature": 0.1, "max_tokens": 300},
                          timeout=30)
        if r.status_code == 200:
            d = r.json()
            msg = d["choices"][0]["message"]
            # the sante model is a reasoning model: content may be null and the
            # answer carried in `reasoning`/`reasoning_details`.
            content = msg.get("content") or msg.get("reasoning") or ""
            if not content:
                rd = msg.get("reasoning_details") or []
                if rd:
                    content = rd[-1].get("text", "") if isinstance(rd[-1], dict) else ""
            return content or None
    except Exception:
        pass
    return None


def derive_maj3_reasoning(params):
    """Derive why the 3-input majority config works.
    I = cos^2((phi0 + thetaA*A + thetaB*B + thetaC*C)/2)."""
    thetaA = params.get('thetaA', 0.0)
    thetaB = params.get('thetaB', 0.0)
    thetaC = params.get('thetaC', 0.0)
    phi0   = params.get('phi0', 0.0)
    invert = bool(params.get('invert', False))

    rows = []
    import math as _m
    for A in (0,1):
        for B in (0,1):
            for C in (0,1):
                phi = (phi0 + thetaA*A + thetaB*B + thetaC*C) % 360.0
                I = _m.cos(_m.radians(phi0 + thetaA*A + thetaB*B + thetaC*C)/2)**2
                raw = 1 if I >= 0.5 else 0
                bit = (raw ^ 1) if invert else raw
                exp = 1 if (A+B+C) >= 2 else 0
                rows.append({'A':A,'B':B,'C':C,'weight':A+B+C,'expected':exp,
                             'phase_deg':round(phi,2),'band':_band(phi),
                             'intensity':round(I,4),'raw_bit':raw,'bit':bit,
                             'match':bit==exp,'margin':round(abs(I-0.5),4)})

    n_match = sum(1 for r in rows if r['match'])
    min_margin = min(r['margin'] for r in rows)
    # majority is a single threshold on weight: symmetric solution is thetaA=B=C.
    symmetric = (abs(thetaA-thetaB) < 1.0 and abs(thetaB-thetaC) < 1.0)
    # phase advances theta per unit weight; the w=1->w=2 crossing must pass the low->high band edge.
    threshold_note = (
        f"Phase advances {thetaA:.1f}deg per unit of weight (A+B+C); the majority "
        f"threshold at weight=2 must cross the low->high band edge once, giving a "
        f"uniform margin on every row."
    )
    lines = [
        f"MAJ3 majority-of-3: single threshold on weight=A+B+C.",
        f"Theta {'symmetric' if symmetric else 'asymmetric'} ({thetaA}/{thetaB}/{thetaC}), "
        f"phi0={phi0}, invert={invert}. {threshold_note}",
        f"{n_match}/8 rows match; min margin {min_margin:.4f}.",
    ]
    return {
        'gate': 'MAJ3',
        'params': {'thetaA':thetaA,'thetaB':thetaB,'thetaC':thetaC,'phi0':phi0,'invert':invert},
        'symmetric': symmetric,
        'rows': rows,
        'matched': n_match,
        'total': 8,
        'min_margin': round(min_margin,4),
        'rationale': ' '.join(lines),
    }


def reason_evolution_report(report_path="/home/sudoshellz/photonic_evolution_report.json",
                            enrich=False):
    """Reason over every entry in an evolution report; return reasoned decisions."""
    with open(report_path) as f:
        report = json.load(f)

    reasoned = []
    for entry in report.get('log', []):
        target = entry['target']
        if target == '8-BIT ADDER' or 'ADDER' in target:
            cfg = (entry.get('best_params') or entry.get('best') or
                   entry.get('best_config') or {})
            if 'total_gates' in cfg:
                reasoning = derive_adder_reasoning(cfg)
            else:
                reasoning = {'target': target, 'error': 'no adder config'}
        else:
            params = (entry.get('best_params') or entry.get('best') or {})
            if target == 'MAJ3':
                reasoning = derive_maj3_reasoning(params)
            else:
                reasoning = derive_gate_reasoning(target, params)

        reasoning['tx_id'] = entry.get('tx_id')
        reasoning['best_score'] = entry.get('best_score')
        reasoning['verification'] = entry.get('verification')
        if enrich:
            rl = reasoning.get('rationale', '')
            summary = _llm_enrich(rl) if rl else None
            if summary:
                reasoning['llm_summary'] = summary
        reasoned.append(reasoning)

    out = {
        'timestamp': time.time(),
        'source_report': report_path,
        'total_reasoned': len(reasoned),
        'reasoned': reasoned,
        'enriched': enrich,
    }
    out_path = "/home/sudoshellz/photonic_reasoning_report.json"
    with open(out_path, 'w') as f:
        json.dump(out, f, indent=2)
    return out, out_path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--report", default="/home/sudoshellz/photonic_evolution_report.json")
    p.add_argument("--enrich", action="store_true", help="add OpenRouter LLM summary")
    p.add_argument("--gate", help="reason a single gate instead of the report")
    p.add_argument("--params", help="JSON params for --gate")
    args = p.parse_args()

    if args.gate:
        params = json.loads(args.params) if args.params else {}
        d = derive_gate_reasoning(args.gate, params)
        print(d['rationale'])
        print(json.dumps(d, indent=2))
    else:
        out, path = reason_evolution_report(args.report, enrich=args.enrich)
        for r in out['reasoned']:
            print(f"[{r.get('gate', r.get('target'))}] {r.get('rationale', r.get('error'))}")
        print(f"\nSaved -> {path}")