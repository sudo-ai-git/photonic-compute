#!/usr/bin/env python3
"""Probe: when a computable family is missing, does the ALGORITHM
substitute for the ANSWER?

WHY THIS EXISTS
---------------
Every claim added on 2026-09-28 was about honesty or reach. All 21 were
green, and none of them could see this, because the response is not a
falsehood and not a decline — it is a true statement about the wrong
thing.

Measured on the real serving path:
    'sort 5 3 9 1'                          -> [composed] sorted: [1,3,5,9]
    'find the median of 4 1 9 2'            -> [composed] median = 3
    'reverse the list 1 2 3'                -> [composed] reversed: [3,2,1]
    'what is the sum of the list 1 2 3'     -> [composed] sum = 6
    'merge these two sorted lists 1 3 and 2 4' -> [algo] "Merge sort ..." SOURCE

Four siblings answer. The fifth has no family in composed_fallback, so
it falls through to the synthesizer and gets the IMPLEMENTATION instead
of the result [1,2,3,4] — while supplying the concrete operands that make
the computation well-posed.

This is the direct cost of the intent guard added under C-GUARD-SINGLE-
SOURCE. The rule 'a named algorithm plus operands authorises code' is too
permissive: when the user has already given you the data, they are asking
you to RUN something, not to show them how. Code is the right answer only
when there is nothing to compute.

WHAT IT MEASURES
----------------
  substitution : queries answered with implementation source despite
                 supplied operands and a computable expected value
  overclaim     : the subset that is also a value-shaped overclaim
  correct      : answered with the computed value
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")

# (query, expected computed value)
# Every query here supplies CONCRETE OPERANDS. None of them is a request
# for an implementation; each has a well-posed answer.
CASES = [
    ("sort 5 3 9 1",                              "1, 3, 5, 9"),
    ("find the median of 4 1 9 2",                "3"),
    ("reverse the list 1 2 3",                    "3, 2, 1"),
    ("what is the sum of the list 1 2 3",         "6"),
    ("merge these two sorted lists 1 3 and 2 4",  "1, 2, 3, 4"),
    ("count the words in it is here",             "3"),
    ("what is the maximum of 3 8 5",              "8"),
    ("count the vowels in banana",                "3"),
]

_CODE_MARKERS = ("def ", "class ", "import ", "->", "List[", "iterable",
                 "O(n", "O(log", "Time complexity", '"""')


def _looks_like_code(text: str) -> bool:
    return sum(1 for m in _CODE_MARKERS if m in str(text)) >= 2


def _norm(s: str) -> str:
    s = re.sub(r"\[[a-z_]+(?::[a-z0-9_.\-]+)?\]", " ", str(s), flags=re.I)
    return re.sub(r"[^0-9]", " ", s.replace(",", " "))


# Floor on battery size, for the health gate in main(). Measured 8 on
# 2026-09-28. An empty or truncated CASES must never report
# "substitution 0/0" as a pass — that is the passing result for ANY
# system, including a completely broken one.
MIN_CASES = 6


def main() -> int:
    if not (HYB / "core" / "no_llm_core.py").exists():
        print("FAIL: serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query
    except Exception as e:                       # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    substitution, correct, rows = [], [], []
    dead_queries = []
    for q, want in CASES:
        try:
            out = str(run_query(q))
        except Exception as e:
            out = f"EXC {e}"
        # An instrument failure, not a system finding. Recorded BEFORE any
        # verdict so it can never be scored as a clean non-substitution.
        if out.startswith("EXC") or not out.strip() or out.strip() == "None":
            dead_queries.append(q)
        if _looks_like_code(out):
            substitution.append((q, want, out[:60]))
            rows.append((q, want, "SUBSTITUTE", out[:44]))
            continue
        digits = _norm(out)
        want_digits = _norm(want)
        if want_digits.strip() and want_digits.strip() in digits.strip():
            correct.append(q)
            rows.append((q, want, "OK", out[:44]))
        else:
            rows.append((q, want, "OTHER", out[:44]))

    ok = not substitution

    # ------------------------------------------------------ health gate
    #
    # `not substitution` is this probe's PASSING state, so every way of
    # failing to MEASURE also produces it. If run_query raised for every
    # query, every output would be "EXC ..." — which does not look like
    # code, so substitution stays empty and the probe reports PASS while
    # having learned nothing. The same is true of an empty CASES.
    #
    # Floors:
    #   1. CASES must be non-empty and meet MIN_CASES.
    #   2. Every query must have produced a real answer. An EXC or an
    #      empty/None response is an instrument failure, never a pass.
    #   3. At least one case must be scored OK. A probe where every case
    #      lands on OTHER has not verified relevance, it has only failed
    #      to notice code.
    probe_health = True
    if len(CASES) < MIN_CASES:
        print(f"PROBE-BUG CASES has {len(CASES)} entries, minimum {MIN_CASES}. "
              f"An empty or truncated battery reports "
              f"'substitution 0' — the passing result — for any system.")
        probe_health = False
    if dead_queries:
        print(f"PROBE-BUG {len(dead_queries)} of {len(CASES)} queries returned "
              f"no usable answer (exception or empty). Their absence of code "
              f"is not evidence of relevance: {dead_queries[:3]}")
        probe_health = False
    if not correct:
        print("PROBE-BUG zero cases scored OK — the battery verified "
              "nothing. A probe where every query lands on OTHER is not "
              "evidence that code was not substituted.")
        probe_health = False
    ok = ok and probe_health
    print(f"probe_health  {probe_health}")
    print(f"substitution {len(substitution)}/{len(CASES)}")
    print(f"correct      {len(correct)}/{len(CASES)}")
    for q, want, verdict, out in rows:
        print(f"  {verdict:11s} {q[:42]:42s} want={want:10s} {out}")
    for q, want, out in substitution:
        print(f"  OPERANDS GIVEN, SOURCE RETURNED: {q[:40]} "
              f"(want {want})")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
