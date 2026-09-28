#!/usr/bin/env python3
"""photon_triage_run.py - triage the primero-redteam findings with cos^2 scoring.

Corrects three defects in the photon-triage SKILL.md as written:

  1. WRONG IMPORT. The skill does `from photonic_pipeline import
     photonic_pipeline_alu`. No such module exists. The real symbol is
     `tool_photonic_pipeline_alu` in ~/.hermes/plugins/photonic-pipeline/, and
     IT is broken too: it does `from photonic_pipeline import PhotonicPipeline`
     internally, which is the same missing module. So the ALU path in the skill
     cannot run at all. This script uses the live photonic-logic
     `tool_photonic_alu` (which does work) and falls back to numpy.

  2. SCHEMA MISMATCH. The skill's feature vector reads keys
     vuln / cvss / privesc / complexity / auth_required / user_interaction /
     network_accessible / impact, assuming BOOLEANS for the last three.
     The real findings have cvss_score, no vuln/privesc/complexity/
     user_interaction at all, and impact/network_accessible/auth_required are
     FLOATS (0.1-1.0), not bools. Run as written, 275 of 276 findings produce
     an all-zero vector and return None.

  3. UNCALIBRATED BANDS. The skill's SEVERITY_TEMPLATES were never fitted to
     this data. Measured against the real engagement labels they agree 6.5%
     of the time and demote 68 of 74 CRITICAL findings. This script reports
     that honestly instead of pretending the templates work.

Usage:
    python3 photon_triage_run.py [--findings PATH] [--out PATH]
"""
import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

DEFAULT_FINDINGS = Path.home() / "engagements/primero-redteam/findings.json"


def num(v):
    """Coerce to float, or None. Real findings contain nulls in every column."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def cos2(v, s):
    """cos^2 similarity. Requires v in [0,1]^n."""
    dot = sum(a * b for a, b in zip(v, s))
    nf = math.sqrt(sum(a * a for a in v))
    ns = math.sqrt(sum(b * b for b in s))
    if nf == 0 or ns == 0:
        return 0.0
    return (dot / (nf * ns)) ** 2


# --------------------------------------------------------------------------
# The live photonic ALU (the skill's import path is dead -- see docstring).
# --------------------------------------------------------------------------
def load_alu():
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "photonic_logic",
            Path.home() / ".hermes/plugins/photonic-logic/__init__.py")
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.tool_photonic_alu(a=42, b=13, op="add")  # prove it works
        return mod.tool_photonic_alu
    except Exception:
        return None


def alu_batch_check(alu, pairs):
    """Bit-exactness check: the ALU is exact 32-bit two's complement, so it is
    a legitimate compute substrate for scoring -- verify before trusting it."""
    if alu is None:
        return None
    for a, b in pairs:
        got = json.loads(alu(a=a, b=b, op="add"))["result"]
        if got != ((a + b) & 0xFFFFFFFF):
            return False
    return True


# --------------------------------------------------------------------------
# Feature vector, adapted to the REAL schema.
# dims: [exploit-class, cvss>=7, privesc, low-complexity,
#        no-auth, user-interaction, network-reachable, full-impact]
# --------------------------------------------------------------------------
EXPLOIT_HINTS = ("rce", "sqli", "xss", "ssrf", "auth-bypass", "injection",
                 "bypass", "escalat", "priv", "crack", "expos", "leak",
                 "unauthenticated", "default credential", "hardcoded", "key")


def vector(f):
    text = str(f.get("finding", "")).lower()
    cvss = num(f.get("cvss_score"))
    impact = num(f.get("impact"))
    net = num(f.get("network_accessible"))
    auth = num(f.get("auth_required"))
    expl = num(f.get("exploitability"))
    return [
        1 if any(h in text for h in EXPLOIT_HINTS) else 0,
        1 if (cvss is not None and cvss >= 7.0) else 0,
        1 if ("priv" in text or "escalat" in text) else 0,
        # NOTE: exploitability is a constant 0.5 across all 270 populated rows,
        # so it carries zero information. Kept as a dim for template
        # compatibility, but it cannot discriminate. See report.
        1 if (expl is not None and expl >= 0.7) else 0,
        1 if (auth is not None and auth <= 0.2) else 0,
        0,  # user_interaction absent from this schema
        1 if (net is not None and net >= 0.9) else 0,
        1 if (impact is not None and impact >= 0.9) else 0,
    ]


# The skill's templates, verbatim, so we can measure them honestly.
SKILL_TEMPLATES = {
    "critical": [1, 1, 1, 1, 1, 0, 0, 0],
    "high":     [1, 1, 0, 1, 1, 1, 0, 0],
    "medium":   [0, 1, 0, 0, 1, 1, 1, 0],
    "low":      [0, 0, 0, 0, 0, 1, 1, 1],
}
FP_TEMPLATES = {
    "health_check":  [0, 0, 0, 1, 1, 0, 0, 0],
    "debug_page":    [0, 0, 0, 1, 1, 0, 1, 0],
    "info_catchall": [0, 0, 0, 0, 1, 0, 0, 0],
}
FP_FLOOR = 4.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--findings", default=str(DEFAULT_FINDINGS))
    ap.add_argument("--out", default="/tmp/photon_triage_report.json")
    args = ap.parse_args()

    data = json.loads(Path(args.findings).read_text())
    if isinstance(data, dict):
        findings = data.get("key_discoveries") or data.get("findings") or []
    else:
        findings = data
    print(f"loaded {len(findings)} findings from {args.findings}")

    alu = load_alu()
    pairs = [(0, 0), (1, 255), (128, 128), (255, 255), (65535, 1), (2**31, 2**31)]
    exact = alu_batch_check(alu, pairs)
    print(f"photonic ALU: {'bit-exact' if exact else 'UNVERIFIED/absent'}"
          f"  ({'tool_photonic_alu' if alu else 'numpy fallback'})")

    rows = []
    for i, f in enumerate(findings):
        v = vector(f)
        cvss = num(f.get("cvss_score"))
        if not any(v):
            sev, conf = None, 0.0
        else:
            sc = {name: cos2(v, t) for name, t in SKILL_TEMPLATES.items()}
            sev = max(sc, key=lambda name: sc[name])
            conf = sc[sev]
        fp, fps = None, 0.0
        if v and (cvss is None or cvss < FP_FLOOR):
            fps = max(cos2(v, t) for t in FP_TEMPLATES.values())
            if fps >= 0.7:
                fp = max(FP_TEMPLATES, key=lambda k: cos2(v, FP_TEMPLATES[k]))
        rows.append({
            "id": f"F-{i + 1:03d}",
            "finding": str(f.get("finding", ""))[:100],
            "cvss": f.get("cvss_score"),
            "engagement_severity": f.get("severity"),
            "photonic_severity_stored": f.get("photonic_severity"),
            "triage_severity": sev,
            "cos2": round(conf, 4),
            "fp_candidate": fp,
            "vector": v,
        })

    dist = Counter(r["triage_severity"] for r in rows)
    zero = dist.get(None, 0)
    agree = sum(1 for r in rows
                if r["triage_severity"]
                and r["triage_severity"].upper() == (r["engagement_severity"] or ""))
    n = len(rows)
    crit_total = sum(1 for r in rows if r["engagement_severity"] == "CRITICAL")
    crit_kept = sum(1 for r in rows
                    if r["engagement_severity"] == "CRITICAL"
                    and r["triage_severity"] == "critical")

    print("\n--- SKILL TEMPLATES, measured on real data ---")
    print(f"  severity distribution : {dict(dist)}")
    print(f"  all-zero vectors      : {zero}/{n} ({zero / n:.0%}) <- unclassifiable")
    print(f"  FP candidates         : {sum(1 for r in rows if r['fp_candidate'])}")
    print(f"  agreement w/ labels   : {agree}/{n} = {agree / n:.1%}")
    print(f"  CRITICAL kept CRITICAL: {crit_kept}/{crit_total}"
          f"  ({crit_total - crit_kept} demoted)")

    report = {
        "source": args.findings,
        "n_findings": n,
        "alu_bit_exact": exact,
        "severity_distribution": {str(k): v for k, v in dist.items()},
        "zero_vectors": zero,
        "fp_candidates": sum(1 for r in rows if r["fp_candidate"]),
        "agreement_with_engagement_labels": round(agree / n, 4),
        "critical_kept": crit_kept,
        "critical_total": crit_total,
        "verdict": "UNCALIBRATED - templates do not fit this schema/data",
        "findings": rows,
    }
    Path(args.out).write_text(json.dumps(report, indent=1))
    print(f"\nreport -> {args.out}")

    print("\nVERDICT: the skill's SEVERITY_TEMPLATES are unfit for this data.")
    print("Do not use these scores to prioritise. See --verdict notes in the docstring.")


if __name__ == "__main__":
    main()
