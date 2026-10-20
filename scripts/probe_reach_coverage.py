#!/usr/bin/env python3
"""Probe: does the reach battery COVER the derived families, or only the
ones someone remembered to list?

WHY THIS EXISTS
---------------
C-FAMILY-REACH reports coverage 8/8 and passes. That number is a
statement about EIGHT HANDPICKED QUERIES, not about reach. The library
derives 22 functions in string_compositor and 20 in sequence_compositor;
the battery exercises 8 cases. Everything else is untested, and the
first thing I probed after it passed found an unreachable family anyway:

    'count the number of 2s in 12345'  -> honest DECLINE   (answer: 1)
    'how many 3s are in 333'           -> honest DECLINE   (answer: 3)

Both are honest, so C-SERVE-PATH-DELIVERY, C-FAMILY-REACH and every
truthfulness claim stay green. Same class as the word-count gap that
C-FAMILY-REACH was created for — and adding another handpicked case to
the battery would be treating the symptom.

THE ACTUAL DEFECT IS THE BATTERY'S SHAPE
----------------------------------------
A coverage claim whose denominator is chosen by the author measures the
author's memory, not the system. This probe measures the denominator
itself: how much of the derived surface the battery actually touches.

WHAT IT MEASURES
----------------
  derived_total   public derived functions across the compositors
  covered         families the reach battery exercises
  coverage_ratio  covered / derived_total
  orphans         named families with no reach case — listed, so the
                  gap is concrete rather than a bare percentage
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
COMPOSITORS = [SCRIPTS / "string_compositor.py", SCRIPTS / "sequence_compositor.py"]
REACH_PROBE = SCRIPTS / "probe_family_reach.py"

# Public derived functions. Compositors also expose primitives
# (s_at, s_push, is_vowel...) and routing helpers; those are machinery,
# not answerable families, so a leading underscore and a small set of
# known primitives are excluded.
PRIMITIVES = {
    "s_at", "s_push", "s_len", "s_eq", "is_vowel", "s_upper", "s_lower",
    "s_sub", "s_index_of", "s_join", "s_split", "s_slice", "i_at", "i_push",
    "i_len", "i_eq", "compose", "derive", "verify", "selftest",
    # Module-level scaffolding, not answerable families.
    "main", "dispatch", "derivation_audit", "at", "run", "audit",
    "derived_methods", "keyword_table", "self_test",
    # List/string mutators and harness entry points. These are machinery
    # the derived families are BUILT from, not things a user asks for:
    # 'push' and 'put' are internal accumulation steps, and
    # run_battery/negative_control are test-harness functions. Counting
    # them as families would inflate the denominator and understate the
    # ratio — the same cheat the claim forbids in the other direction.
    "push", "put", "s_put", "negative_control", "run_battery",
    "battery", "keyword_report",
}


def _public_functions(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text())
    except (OSError, SyntaxError):
        return set()
    out = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            if node.name not in PRIMITIVES:
                out.add(node.name)
    return out


def _probe_families() -> set[str]:
    """Family labels the reach battery actually exercises."""
    try:
        text = REACH_PROBE.read_text()
    except OSError:
        return set()
    fams = set()
    for m in re.finditer(r'"([a-z_ ]{3,20})"\s*,\s*"[^"]*"\)', text):
        fams.add(m.group(1).strip())
    for m in re.finditer(r'\("([^"]+)"', text):
        pass
    return fams


def _probe_queries() -> list[str]:
    """Query texts the reach battery exercises.

    The CASES entries are THREE-tuples (query, family, expected). An
    earlier version of this probe matched a two-element shape and
    silently extracted ZERO queries, then reported coverage 0.07 as if it
    had measured something. Parse the tuple arity properly.
    """
    try:
        text = REACH_PROBE.read_text()
    except OSError:
        return []
    return re.findall(
        r'^\s*\(\s*"([^"]+)"\s*,\s*"[^"]*"\s*,', text, re.M)


def main() -> int:
    derived = set()
    for c in COMPOSITORS:
        derived |= _public_functions(c)
    queries = _probe_queries()
    labels = set(_probe_families())

    # Token-overlap matching. Naming the exact function name is too
    # strict and UNDERCOUNTS: the battery labels the case "vowel count"
    # while the function is count_vowels, so a literal substring test
    # reported those families as untested when they are exercised every
    # run. This version matched function names only and claimed
    # coverage 0.08 for a battery that demonstrably covers 8 families.
    #
    # GENERIC tokens carry no family identity and are excluded from the
    # match, so 'count' alone cannot make count_char and count_vowels
    # look alike.
    GENERIC = {"count", "is", "the", "a", "an", "of", "in", "list", "string"}

    def _toks(s: str) -> set[str]:
        out = set()
        for t in re.split(r"[^a-z0-9]+", s.lower()):
            if t and t not in GENERIC:
                out.add(t[:-1] if t.endswith("s") and len(t) > 3 else t)
        return out

    label_toks = set()
    for lb in labels:
        label_toks |= _toks(lb)
    for q in queries:
        label_toks |= _toks(q)

    covered, orphans = set(), []
    for f in sorted(derived):
        ft = _toks(f)
        if ft & label_toks:
            covered.add(f)
        else:
            orphans.append(f)

    ratio = len(covered) / len(derived) if derived else 0.0
    ok = ratio >= 0.8 and len(queries) > 0

    print(f"derived_total   {len(derived)}")
    print(f"covered         {len(covered)}")
    print(f"probe_queries   {len(queries)}")
    print(f"coverage_ratio  {ratio:.2f}")
    print(f"orphans         {len(orphans)}")
    for f in orphans:
        print(f"  NO REACH CASE  {f}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
