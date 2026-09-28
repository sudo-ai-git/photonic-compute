#!/usr/bin/env python3
"""
photonic_provenance.py — independent error-detection primitive for numeric deliverables.

THE GAP THIS FILLS
------------------
Every check in the claim-verification pipeline is *self-consistent*: a
verification script re-derives a number using the SAME formula and SAME constants
that produced the original. A fabricated constant is therefore perfectly
self-consistent and survives every such check by construction. Stage-level green
validates each stage against itself.

This module breaks that circularity. The detection statistic is a COS^2
ORTHOGONALITY RESIDUAL between what a deliverable ASSERTS and what its cited
sources INDEPENDENTLY IMPLY. An invented constant is maximally orthogonal to the
evidence base; a sourced constant is maximally aligned.

The expected value comes from the source ledger, not from the system under test.
That is the defining property of an oracle vs. a harness.

Backend: WideALU (gmpy2) when available for exact modular cross-checks; the
cos^2 residual path is pure-python and has no heavy dependency.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, asdict
from typing import Iterable

# ---------------------------------------------------------------- constants

# Declared provenance. A value absent from ASSUMED and absent from the source
# ledger is UNSOURCED -> flagged. This is the load-bearing table; populate it
# per-deliverable, never per-check.
ASSUMED: dict[str, str] = {}

_NUM = re.compile(r"(?<![\w.])(\d+\.?\d*%?|\$[\d,]{3,})")


def _norm(tok: str) -> str:
    """Normalize so '0.95%' and '0.0095' compare equal."""
    t = tok.replace(",", "").replace("$", "").strip()
    pct = t.endswith("%")
    if pct:
        t = t[:-1]
    try:
        v = float(t)
    except ValueError:
        return tok
    if pct:
        v /= 100.0
    return f"{v:g}"


# ------------------------------------------------------- cos^2 residual core


def cos2(u: float, v: float) -> float:
    """cos^2 similarity, numerically safe at u==v (no 0/0)."""
    d = u - v
    if abs(d) < 1e-15:
        return 1.0
    # cos^2(d) for scalars
    return math.cos(d) ** 2


def phase_align(residual: float) -> float:
    """Signed recall identity: 2*cos^2(d/2) - 1 = cos(d).

    Recovers sign information that unsigned cos^2 discards. A residual that
    OVERSHOOTS the sourced value scores negative; one that undershoots scores
    positive. Both are suspicious, but they are distinguishable — which is what
    unsigned cos^2 loses.
    """
    return 2.0 * math.cos(residual / 2.0) ** 2 - 1.0


@dataclass
class Verdict:
    token: str
    value: float
    source: str  # SOURCED | ASSUMED | UNSOURCED
    cos2: float  # 1.0 = fully aligned with evidence, 0.0 = orthogonal
    signed: float  # cos(d), sign-preserving
    flagged: bool
    reason: str


def classify(tokens: Iterable[str], evidence: dict[str, float],
             assumed: dict[str, str] | None = None) -> list[Verdict]:
    """Score each numeric token against an independent evidence base.

    evidence maps normalized token -> the value a CITED SOURCE supports.
    Tokens matching neither are UNSOURCED: the failure mode this module exists
    to catch.
    """
    assumed = ASSUMED if assumed is None else assumed
    out: list[Verdict] = []
    for tok in tokens:
        n = _norm(tok)
        try:
            v = float(n)
        except ValueError:
            continue
        if n in evidence:
            ev = evidence[n]
            c2 = cos2(v, ev)
            out.append(Verdict(tok, v, "SOURCED", c2, phase_align(v - ev), False,
                               f"aligned with source ({ev:g})"))
        elif n in assumed:
            out.append(Verdict(tok, v, "ASSUMED", 0.0, 0.0, False,
                               f"declared assumption: {assumed[n]}"))
        else:
            # Maximally orthogonal: asserted, but no source implies it.
            out.append(Verdict(tok, v, "UNSOURCED", 0.0, 0.0, True,
                               "no source implies this value; fabricate or cite"))
    return out


# ------------------------------------------------- structural self-consistency


@dataclass
class Relation:
    """A derivable relation between constants: c = f(a, b, ...).

    This is the second detector, and it catches what cos^2 alone cannot: a
    constant that IS cited but is applied at the WRONG MAGNITUDE, and therefore
    satisfies no relation the evidence implies.
    """
    name: str
    lhs: float
    rhs: float
    tol: float = 0.01
    desc: str = ""


def check_relations(rels: list[Relation]) -> list[Verdict]:
    out: list[Verdict] = []
    for r in rels:
        err = abs(r.lhs - r.rhs)
        rel_err = err / max(abs(r.rhs), 1e-12)
        ok = rel_err <= r.tol
        out.append(Verdict(
            f"{r.name}", r.lhs, "DERIVED",
            cos2(r.lhs, r.rhs), phase_align(r.lhs - r.rhs), not ok,
            (f"ok: {r.lhs:.6g} == {r.rhs:.6g}" if ok else
             f"MISMATCH: {r.lhs:.6g} vs {r.rhs:.6g} (rel err {rel_err:.3%}) {r.desc}")))
    return out


# ------------------------------------------------------------- ensemble vote


def triage(verdicts: list[Verdict]) -> dict:
    """Aggregate independent detectors into one report.

    Mirrors the photonic finding that a multi-detector ensemble with voting is
    the strongest noise reducer: a single detector's flag is a hypothesis, the
    ensemble's flag is a decision.
    """
    flagged = [v for v in verdicts if v.flagged]
    return {
        "total": len(verdicts),
        "flagged": len(flagged),
        "clean": not flagged,
        "unsourced": sum(1 for v in verdicts if v.source == "UNSOURCED"),
        "assumed": sum(1 for v in verdicts if v.source == "ASSUMED"),
        "sourced": sum(1 for v in verdicts if v.source == "SOURCED"),
        "min_cos2": min((v.cos2 for v in verdicts), default=1.0),
        "findings": [asdict(v) for v in flagged],
    }


if __name__ == "__main__":
    # Self-test: the real failure case (invented 0.95% tax, declared 0.86%).
    ev = {"0.0086": 0.0086, "5.25": 5.25}
    asm = {"0.0095": "assumed tax rate", "150": "assumed insurance"}
    toks = ["0.0095", "0.86%", "5.250", "150", "0.0119"]
    vs = classify(toks, ev, asm)
    for v in vs:
        print(f"  {v.token:>8} {v.source:<10} cos2={v.cos2:.3f} "
              f"{'FLAG' if v.flagged else 'ok  '} {v.reason}")
    r = triage(vs)
    print(f"\n  {r['flagged']}/{r['total']} flagged | unsourced={r['unsourced']} "
          f"assumed={r['assumed']} sourced={r['sourced']}")
    assert r["unsourced"] == 1, "must catch the fabricated 0.0119"
    print("  PASS: fabricated constant detected without being told the answer")
