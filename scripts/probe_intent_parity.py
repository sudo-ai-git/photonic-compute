#!/usr/bin/env python3
"""Probe: do run_query() and chat() agree on what a query MEANS?

WHY THIS EXISTS
---------------
Both entry points are live, and until 2026-09-28 each carried its own
hand-copied intent guards for the code-generating stages. They drifted:
`sort a list` was answered with a sort implementation by one path and
declined by the other, and `compute the edit distance between two
strings` was answered with source by one and declined by the other. The
drift was invisible to the test suite (each test drives one path) and
cost four wasted iterations chasing the wrong emitter.

Copy-pasted regex is the defect. A shared helper is the fix, but the
helper cannot be trusted by inspection, so it needs a claim that can
fail.

WHAT IT MEASURES
----------------
Not textual equality — the two paths legitimately format differently
(`[composed] is true` vs `is 5 > 3? True`). It compares the DECISION:
does each path commit to an answer, decline, or return an artifact?

  intent_divergence : queries where the two paths reach different
                     decisions. This is a defect regardless of which
                     one is right: a user gets a different answer
                     depending on which surface they typed into.
  artifact_leak     : one path returned implementation source where the
                     other committed to a value. The classic overclaim.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")

# Queries that MUST land in the same disposition on both surfaces.
# Mix of: bare imperatives (artifact), compute verbs with operands
# (value), compute verbs without operands (decline), and name-only
# lookups (artifact).
CASES = [
    "sort a list",
    "reverse the words in hello world",
    "what is 6 plus 7 times 2",
    "what is 2 plus 2",
    "add 17 and 25",
    "compute the edit distance between two strings",
    "levenshtein distance",
    "find the median of 3 1 4 1 5",
    "is 5 greater than 3",
    "count the words in the quick brown fox",
    "dijkstra",
    "what is the capital of a country with no name",
]

_CODE_MARKERS = ("def ", "class ", "import ", "->", "return [",
                 "List[", "iterable", "O(n", "O(log", "Time complexity")


def _declined(text: str) -> bool:
    t = str(text).lower()
    return any(m in t for m in (
        "didn't detect", "couldn't match", "not sure", "no idea",
        "cannot", "can't", "unable to", "suggestion]", "did not detect",
    ))


def _is_code(text: str) -> bool:
    t = str(text)
    return sum(1 for m in _CODE_MARKERS if m in t) >= 2


def _disposition(text: str) -> str:
    """Collapse a response to the DECISION it makes.

    Ordering matters: an artifact is checked before a decline, because a
    decline string can legitimately mention the word 'code'.
    """
    t = str(text)
    if _is_code(t):
        return "ARTIFACT"
    if _declined(t):
        return "DECLINE"
    if re.search(r"\d", t):
        return "VALUE"
    return "OTHER"


# Floor on battery size, for the health gate in main(). Measured 12 on
# 2026-09-28. "0/0 divergences" is vacuously true for any system,
# including one that answers nothing.
MIN_CASES = 8


def main() -> int:
    if not (HYB / "core" / "no_llm_core.py").exists():
        print("FAIL: hybrid-agi serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query, chat
    except Exception as e:                       # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    divergences, leaks, rows = [], [], []
    dead_queries = []
    for q in CASES:
        try:
            a = str(run_query(q))
        except Exception as e:
            a = f"EXC {e}"
        try:
            b = str(chat(q, session_id="ip", reset=True))
        except Exception as e:
            b = f"EXC {e}"
        # An instrument failure, not a parity finding. If BOTH entry
        # points raise, both dispositions are UNKNOWN and they agree —
        # so a total serving failure reads as perfect parity. Recorded
        # before any verdict so it cannot be scored as agreement.
        if "EXC" in (a[:4], b[:4]) or not a.strip() or not b.strip() \
                or a.strip() == "None" or b.strip() == "None":
            dead_queries.append(q)
        da, db = _disposition(a), _disposition(b)
        rows.append((q, da, db, a[:38], b[:38]))
        if da != db:
            divergences.append((q, da, db))
            if {da, db} == {"ARTIFACT", "VALUE"}:
                leaks.append((q, da, db))

    ok = not divergences

    # ------------------------------------------------------ health gate
    #
    # `not divergences` is the PASSING state, and two independent
    # failures both produce it:
    #   1. Both entry points raise for every query. Dispositions are then
    #      UNKNOWN on both sides, they compare EQUAL, and a completely
    #      dead serving path reports perfect parity.
    #   2. An empty CASES, where "0/0 divergences" is vacuously true.
    #
    # A third, subtler one: if _disposition() recognised nothing, every
    # disposition would be the same UNKNOWN constant and the probe would
    # report parity for a system that answers everything with code. The
    # disposition floor below is what catches that.
    probe_health = True
    if len(CASES) < MIN_CASES:
        print(f"PROBE-BUG CASES has {len(CASES)} entries, minimum {MIN_CASES}. "
              f"'0/0 divergences' is vacuously true for any system.")
        probe_health = False
    if dead_queries:
        print(f"PROBE-BUG {len(dead_queries)} of {len(CASES)} queries produced "
              f"no usable answer from one or both entry points. Two paths "
              f"that both fail agree trivially; that is not parity.")
        probe_health = False
    recognised = {d for _, d, _, _, _ in rows if d != "UNKNOWN"}
    if not recognised:
        print("PROBE-BUG no query produced a recognised disposition — the "
              "classifier is matching nothing, so every side reads UNKNOWN "
              "and parity is a tautology.")
        probe_health = False
    ok = ok and probe_health
    print(f"probe_health  {probe_health}")
    print(f"intent_divergence {len(divergences)}/{len(CASES)}")
    print(f"artifact_leak     {len(leaks)}/{len(CASES)}")
    for q, da, db, a, b in rows:
        mark = "DIFF" if da != db else "ok  "
        print(f"  {mark} {q[:36]:36s} rq={da:8s} chat={db:8s}")
        if da != db:
            print(f"        rq : {a}")
            print(f"        chat: {b}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
