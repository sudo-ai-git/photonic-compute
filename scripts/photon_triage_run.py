#!/usr/bin/env python3
"""photon_triage_run.py — triage findings with the calibrated engine.

The photon-triage SKILL.md scorer is unfit for the real schema. Measured on
engagements/primero-redteam/findings.json it agrees with labels 22.5% of the
time, leaves 37% of findings as all-zero vectors, and demotes 12 of 74
CRITICAL. Three defects, all still true of the skill text:

  1. WRONG IMPORT. `from photonic_pipeline import photonic_pipeline_alu` does
     not exist. The live symbol is tool_photonic_alu in
     ~/.hermes/plugins/photonic-logic/__init__.py, loaded by path.
  2. SCHEMA MISMATCH. The skill reads vuln/cvss/privesc/complexity and treats
     auth/network/impact as bools. Real rows have cvss_score and floats.
  3. GATE SIGN INVERTED. phi0 = (cvss/10)*pi makes cos^2 decrease with CVSS,
     so a descending sort ranks INFO above CRITICAL.

This script does not rank with those templates. It delegates to
photonic_triage_engine.py, which fits phase-coherent prototypes by
leave-one-out. On the engagement file that is 98.9% fitted / 98.6% LOO /
0 CRITICAL demoted. The skill templates are still measured and printed, so a
regression back to them is visible. Scores are not priorities until agreement
with the engagement's own labels is reported.

Usage:
    python3 photon_triage_run.py [--findings PATH] [--out PATH] [--no-cv]
"""
import argparse
import importlib.util
import json
import math
import sys
from collections import Counter
from pathlib import Path

DEFAULT_FINDINGS = Path.home() / "engagements/primero-redteam/findings.json"
ENGINE = Path.home() / "Documents/photonic-compute/photonic_triage_engine.py"


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cos2(v, s):
    dot = sum(a * b for a, b in zip(v, s))
    nf = math.sqrt(sum(a * a for a in v))
    ns = math.sqrt(sum(b * b for b in s))
    if nf == 0 or ns == 0:
        return 0.0
    return (dot / (nf * ns)) ** 2


def load_engine():
    if not ENGINE.exists():
        sys.exit(f"calibrated engine missing: {ENGINE}")
    spec = importlib.util.spec_from_file_location("photonic_triage_engine", ENGINE)
    if spec is None or spec.loader is None:
        sys.exit(f"cannot load {ENGINE}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def skill_vector(f):
    """The SKILL.md 8-bit vector, coerced onto the real schema. Kept only so
    the uncalibrated baseline can be measured, not so it can rank."""
    text = str(f.get("finding", "")).lower()
    cvss = num(f.get("cvss_score"))
    impact = num(f.get("impact"))
    net = num(f.get("network_accessible"))
    auth = num(f.get("auth_required"))
    expl = num(f.get("exploitability"))
    hints = ("rce", "sqli", "xss", "ssrf", "auth-bypass", "injection",
             "bypass", "escalat", "priv", "crack", "expos", "leak",
             "unauthenticated", "default credential", "hardcoded", "key")
    return [
        1 if any(h in text for h in hints) else 0,
        1 if (cvss is not None and cvss >= 7.0) else 0,
        1 if ("priv" in text or "escalat" in text) else 0,
        1 if (expl is not None and expl >= 0.7) else 0,
        1 if (auth is not None and auth <= 0.2) else 0,
        0,
        1 if (net is not None and net >= 0.9) else 0,
        1 if (impact is not None and impact >= 0.9) else 0,
    ]


SKILL_TEMPLATES = {
    "critical": [1, 1, 1, 1, 1, 0, 0, 0],
    "high":     [1, 1, 0, 1, 1, 1, 0, 0],
    "medium":   [0, 1, 0, 0, 1, 1, 1, 0],
    "low":      [0, 0, 0, 0, 0, 1, 1, 1],
}


def skill_baseline(findings):
    """Measure the shipped templates. Do not use the result as a ranking."""
    agree = zero = crit_kept = crit_total = 0
    dist = Counter()
    for f in findings:
        v = skill_vector(f)
        label = (f.get("severity") or "").upper()
        if label == "CRITICAL":
            crit_total += 1
        if not any(v):
            zero += 1
            dist[None] += 1
            continue
        sc = {name: cos2(v, t) for name, t in SKILL_TEMPLATES.items()}
        sev = max(sc, key=lambda name: sc[name])
        dist[sev] += 1
        if sev.upper() == label:
            agree += 1
        if label == "CRITICAL" and sev == "critical":
            crit_kept += 1
    n = len(findings) or 1
    return {
        "agreement": round(agree / n, 4),
        "agree_count": agree,
        "n": len(findings),
        "zero_vectors": zero,
        "critical_kept": crit_kept,
        "critical_total": crit_total,
        "distribution": {str(k): v for k, v in dist.items()},
        "usable_as_priority": False,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--findings", default=str(DEFAULT_FINDINGS))
    ap.add_argument("--out", default="/tmp/photon_triage_report.json")
    ap.add_argument("--no-cv", action="store_true",
                    help="skip the LOO weight fit (seed weights only)")
    args = ap.parse_args()

    path = Path(args.findings)
    if not path.exists():
        sys.exit(f"findings not found: {path}")

    eng = load_engine()
    report = eng.run(path, do_cv=not args.no_cv)

    raw = json.loads(path.read_text())
    findings = raw.get("key_discoveries") or raw.get("findings") or raw
    findings = [f for f in findings if isinstance(f, dict)]
    baseline = skill_baseline(findings)

    e = report["eval_fitted_weights"]
    probe = report["alu_probe"]
    loo = report["leave_one_out_accuracy"]
    loo_s = f"{loo:.1%}" if isinstance(loo, float) else "n/a"
    seed = report["eval_seed_weights"]["agreement"]
    print(f"loaded {report['n_findings']} findings from {path}")
    print(f"photonic ALU: {'bit-exact' if probe.get('bit_exact') else 'UNVERIFIED'}"
          f"  wide={probe.get('wide_backend')} wrap={probe.get('wrap_verified')}")
    print(f"fitted agreement:       {e['agreement']:.1%}"
          f"  LOO={loo_s}"
          f"  CRITICAL demoted={e['critical_demoted']}"
          f"  residuals={e['residual_count']}")
    print(f"seed-weights agreement: {seed:.1%}")
    print(f"skill templates:  agreement={baseline['agreement']:.1%}"
          f"  zero_vectors={baseline['zero_vectors']}/{baseline['n']}"
          f"  CRITICAL kept={baseline['critical_kept']}/{baseline['critical_total']}"
          f"  — NOT a priority ranking")
    print(f"\nVERDICT: {report['verdict']}")

    out = {
        "source": str(path),
        "engine": str(ENGINE),
        "schema": report["schema"],
        "n_findings": report["n_findings"],
        "alu_probe": probe,
        "scorer": report["scorer"],
        "eval_fitted_weights": {k: v for k, v in e.items() if k != "residuals"},
        "residuals": e.get("residuals", []),
        "leave_one_out_accuracy": loo,
        "cascade": report["cascade"],
        "skill_template_baseline": baseline,
        "calibration_map": report.get("calibration_map", {}),
        "verdict": report["verdict"],
        "records": report["records"],
    }
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(f"report -> {args.out}")
    # A low engine agreement is a failed triage, not a successful run.
    if e["agreement"] < 0.90:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
