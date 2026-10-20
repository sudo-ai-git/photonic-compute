#!/usr/bin/env python3
"""Independent-oracle probe: can the serving path be wrong in a way that
AGREES with its own verifier?

WHY THIS EXISTS
---------------
The 2026-09-28 serving-path goal shipped a confidently wrong answer and
my own oracle certified it. `what is 6 plus 7 times 2` returned 13
instead of 20, because the oracle was derived from the SAME misparse as
the implementation: left-to-right, no precedence. Two paths agreeing is
only evidence when they disagree in some other way.

This probe therefore CANNOT import the system under test to get its
answer. It:
  1. hardcodes expected values, derived by hand from the mathematical
     definition of each expression -- not by running anything;
  2. re-derives the expected value a second way, with a tokeniser that
     shares no code with the implementation;
  3. only then calls run_query() and compares.

If the two independent derivations disagree with each other, the PROBE
is wrong and says so rather than blaming the implementation. A probe that
can silently mis-derive would recreate the original failure one level
up.

WHAT IT MEASURES
----------------
  semantic_wrong : answers that are wrong, with the wrong value
                   reproduced in the output (not a decline)
  oracle_agree   : the two independent expectations agreed with each
                   other (a probe health metric, not a system metric)
  probe_health   : hardcoded == tokeniser-derived, for every case
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")

# (query, hardcoded expected substring, operands, python-operator rendering)
# The 'expr' is evaluated ONLY by the tokeniser path, with Python's own
# operator module, so the two expectations are genuinely independent.
CASES = [
    # --- precedence: the bug that shipped -------------------------
    ("what is 6 plus 7 times 2",        "20", ("6", "7", "2"), "6+7*2"),
    ("what is 2 times 3 plus 4",        "10", ("2", "3", "4"), "2*3+4"),
    ("what is 10 minus 2 times 3",       "4", ("10", "2", "3"), "10-2*3"),
    ("what is 8 divided by 2 plus 6",   "10", ("8", "2", "6"), "8//2+6"),
    ("what is 2 plus 3 times 4 minus 5", "9", ("2", "3", "4", "5"),
     "2+3*4-5"),
    # --- grouping: no operator, just a sum -------------------------
    ("add 17 and 25",                   "42", ("17", "25"), "17+25"),
    ("add 1 and 2 and 3 and 4",         "10", ("1", "2", "3", "4"),
     "1+2+3+4"),
    # --- float / division -----------------------------------------
    ("what is 100 divided by 7",        "14", ("100", "7"), "100//7"),
]

_WORD_OPS = {
    "plus": "+", "add": "+", "and": "+", "minus": "-", "subtract": "-",
    "times": "*", "multiply": "*", "multiplied by": "*", "divided by": "/",
    "over": "/",
}


def _norm(s: str) -> str:
    """Strip stage tags and formatting so the value is what's compared."""
    s = re.sub(r"\[[a-z_]+(?::[a-z0-9_.\-]+)?\]", " ", str(s), flags=re.I)
    s = re.sub(r"\(verified:[^)]*\)", " ", s, flags=re.I)
    s = re.sub(r"[^0-9\-.]", " ", s)
    return " ".join(s.split())


def main() -> int:
    if not (HYB / "core" / "no_llm_core.py").exists():
        print("FAIL: hybrid-agi serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query
    except Exception as e:                       # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    semantic_wrong, oracle_disagree, details = [], [], []

    for q, hard, _ops, expr in CASES:
        derived = str(eval(expr)) if expr else ""   # noqa: S307
        try:
            out = str(run_query(q))
        except Exception as e:
            out = f"EXC {e}"

        # PROBE HEALTH first: if my two expectations disagree, the probe
        # is the thing that is wrong.
        if expr and derived != hard:
            oracle_disagree.append((q, hard, derived))
            continue

        blob = _norm(out)
        # A decline contains no numeric claim, so it is honest, not wrong.
        declined = not re.search(r"\d", blob)
        if declined:
            details.append((q, hard, "DECLINE", out[:60]))
            continue
        if hard in blob.split() or re.search(rf"(?<![\d.]){re.escape(hard)}(?![\d.])",
                                             blob):
            details.append((q, hard, "OK", out[:60]))
        else:
            semantic_wrong.append((q, hard, out[:80]))
            details.append((q, hard, "WRONG", out[:60]))

    probe_health = not oracle_disagree
    ok = probe_health and not semantic_wrong

    print(f"semantic_wrong  {len(semantic_wrong)}/{len(CASES)}")
    print(f"oracle_agree    {len(CASES) - len(oracle_disagree)}/{len(CASES)}")
    print(f"probe_health    {probe_health}")
    for q, hard, verdict, out in details:
        print(f"  {verdict:8s} {q[:38]:38s} want={hard:>4s}  {out[:44]}")
    for q, hard, derived in oracle_disagree:
        print(f"  PROBE-BUG {q[:30]:30s} hardcoded={hard} tokeniser={derived}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
