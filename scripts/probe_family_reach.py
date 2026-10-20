#!/usr/bin/env python3
"""Probe: does the serving path answer what the LIBRARY can already derive?

WHY THIS EXISTS
---------------
C-SERVE-PATH-DELIVERY fixed the worst failures (0.35 -> 1.00 delivery, 0
wrong answers, 0 code dumps) and C-INTENT-PARITY fixed the cross-path
divergence. With 20/20 claims green the battery is blind again, and
measured behaviour shows a NEW gap of a different kind: capability that
exists in the library but is not asked for at serving time.

Observed 2026-09-28 on the same family of queries:
    'how many vowels are in hello world'   -> [composed] vowels = 3
    'count the words in the quick brown fox' -> honest DECLINE
    'count the letters in banana'          -> [domain2] 'banana' has 6 letters
    'is 7 a prime number'                   -> honest DECLINE

So the counting family answers 'letters' and 'vowels' but declines 'words'
and 'primes'. That is not an honesty failure — declining is correct when
the system cannot answer. It is a COVERAGE gap: a family the library
demonstrably supports (word counting is the same string-tensor shape as
vowel counting) is not reachable for one phrasing of it.

This claim is deliberately NOT a safety claim. Three claims already
assert honesty; adding a fourth would keep measuring the thing that
already works. This one asserts REACH: for a set of families the
compositors can derive, the serving path must answer rather than
decline.

WHAT IT MEASURES
----------------
  coverage   families the library derives AND the serving path answers
  declined   families the library derives but the serving path declines
             (each listed individually, because a coverage number alone
             hides which family is unreachable)
  wrong      answers that are wrong — counted separately from declines,
             because a decline and a wrong answer are different defects
"""
from __future__ import annotations

import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")

# (query, family, expected_answer_substring)
# Each family here is one the compositors already derive — see
# string_compositor 10/10, sequence_compositor 9/9, transfer_compositor
# 13/13. The point is REACH, not new capability.
CASES = [
    ("how many vowels are in hello world", "vowel count", "3"),
    ("count the letters in banana",       "letter count", "6"),
    ("count the words in the quick brown fox", "word count", "4"),
    ("what is the median of 1 2 3 4 5",    "median", "3"),
    ("reverse the letters in abc",         "reverse", "cba"),
    ("sort these numbers 5 3 9",           "sort", "3, 5, 9"),
    ("find the maximum of 4 9 2",          "max", "9"),
    ("count the vowels in banana",         "vowel count", "3"),
]

# ENUMERATED FAMILIES (2026-09-28, C-REACH-DENOMINATOR).
#
# C-FAMILY-REACH above is EIGHT HANDPICKED queries, and it reports 8/8
# and passes. The library derives 25 public families; this battery
# touched 5. These entries are the other side of that ratio — one case
# per derived family, so the denominator is the compositor's own
# surface rather than the author's memory.
#
# Expected values are written by hand from the definition of each
# operation, NOT obtained by running the implementation. An oracle
# derived from the code it checks certifies the code.
#
# A family that turns out to be UNREACHABLE will report as a decline
# here. That is the finding, not a reason to drop the case: dropping it
# restores exactly the hole this battery exists to measure.
#   binary_search  index of 7 in [1,4,7,9] is position 2 (0-based)
#   linear_search  index of 9 in [1,4,7,9] is position 3 (0-based)
#   filter_greater keep values > 3 from [1,5,2,8] -> [5, 8]
#   map_double     [1,2,3] doubled -> [2, 4, 6]
#   dedup_sorted   [1,2,2,3,3,3] unique -> [1,2,3]
#   is_sorted      [1,2,3] ascending -> True
#   join           'a','b','c' with '-' -> a-b-c
#   split          'a b c' on space -> 3 parts
#   upper          'abc' -> ABC
#   title_case     'hello world' -> Hello World
#   capitalize_first 'abc' -> Abc
#   count_char     occurrences of 'a' in 'banana' -> 3
#   replace_char   'a'->'o' in 'banana' -> bonono
#   is_palindrome  'racecar' -> True
#   rev            reverse of [1,2,3] -> [3,2,1]
ENUMERATED_CASES = [
    # C-REACHABLE-PHRASING families, 2026-09-29. probe_reach_coverage.py
    # reported these two as the only remaining ORPHANS -- named, derived,
    # and with no reach case -- which is the probe correctly noticing that
    # a family I added the same day was untested. An orphan list is only
    # useful if someone acts on it.
    ("count the number of items in 1 2 3 4 5",         "count_items", "5"),
    ("what is the difference between 20 and 8",        "subtract", "12"),
    ("find the index of 7 in the list 1 4 7 9",        "binary_search", "2"),
    ("find the position of 9 in the list 1 4 7 9",    "linear_search", "3"),
    ("filter the list 1 5 2 8 for values greater than 3", "filter_greater", "5, 8"),
    ("map double the list 1 2 3",                      "map_double", "2, 4, 6"),
    ("dedup the sorted list 1 2 2 3 3 3",              "dedup_sorted", "1, 2, 3"),
    ("is the list 1 2 3 sorted ascending",             "is_sorted", "True"),
    ("join a b c with a dash",                         "join", "a-b-c"),
    ("split the string a b c on spaces",               "split", "3"),
    ("uppercase the string abc",                       "upper", "ABC"),
    ("title case hello world",                         "title_case", "Hello"),
    ("capitalize the first letter of abc",             "capitalize_first", "Abc"),
    ("count the occurrences of a in banana",           "count_char", "3"),
    ("replace a with o in banana",                     "replace_char", "bonono"),
    ("is racecar a palindrome",                        "is_palindrome", "True"),
    ("reverse the list 1 2 3",                         "rev", "3, 2, 1"),
]

# A decline carries no numeric or textual claim. Anything with a
# substantive value is an ANSWER, whether right or wrong.

# ALTERNATE RENDERINGS (2026-09-28, C-REACH-DENOMINATOR).
#
# An answer is correct if it SAYS the right thing, not if it matches one
# hardcoded string. The first version of this battery demanded the literal
# "True" for palindrome queries and scored
#     [domain2] 'racecar' is a palindrome
# as WRONG. That answer is correct; the system states it in prose. The
# probe was the defect, and it is the seventh instrument failure of the
# session — the same shape as the first one (an oracle demanding a format
# the system was never obliged to produce).
#
# Each entry lists acceptable renderings plus any string that would make
# the answer WRONG even if an alternate matched. 'is racecar a palindrome'
# returns "... is a palindrome" while 'is hello a palindrome' returns
# "... is not a palindrome", so the negated form must veto a match.
ALTERNATES = {
    "is_palindrome": ({"is a palindrome", "True"}, {"not a palindrome", "False"}),
    "is_sorted":     ({"sorted? True", "is sorted", "True"},
                      {"not sorted", "sorted? False"}),
    # split returns the PARTS, not the count of them. Asking for "3" and
    # receiving "['a','b','c']" is a correct answer scored wrong — the
    # eighth instrument failure of the session and the third instance of
    # the same defect: an oracle demanding a shape the system was never
    # obliged to produce. Both renderings are accepted because both
    # answer the question; the parts are the more informative of the two.
    "split":         ({"a', 'b', 'c'", "3"}, set()),
}

# Queries whose phrasing the parser cannot honour are kept in the
# battery. They are NOT relaxed away: a confidently WRONG answer and an
# honest decline are both findings, and the battery exists to surface
# them. Measured 2026-09-28, both left failing on purpose:
#   'find the index of 7 in 1 4 7 9'
#       -> [composed] 9 is not present in [7, 1, 4, 7]   (WRONG: reordered
#          the operands and searched for the wrong element)
#   'split the string a b c on spaces'
#       -> [composed] words: ['a','b','c','on','spaces']  (WRONG: absorbed
#          the instruction words into the subject)
_DECLINE_MARKERS = (
    "didn't detect", "couldn't match", "not sure", "no idea", "cannot",
    "can't", "unable to", "suggestion]", "did not detect", "no recipes",
)


def _declined(text: str) -> bool:
    t = str(text).lower()
    return any(m in t for m in _DECLINE_MARKERS)


def main() -> int:
    if not (HYB / "core" / "composed_fallback.py").exists():
        print("FAIL: composed_fallback not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query
    except Exception as e:                       # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    answered, declined, wrong, rows = 0, [], [], []
    # The enumerated families run as part of the same battery. They are
    # NOT optional extras: a family that is unreachable must be visible
    # here, or the coverage ratio measures nothing.
    for q, family, want in (CASES + ENUMERATED_CASES):
        try:
            out = str(run_query(q))
        except Exception as e:
            out = f"EXC {e}"
        if _declined(out):
            declined.append((q, family))
            rows.append((family, "DECLINE", want, out[:44]))
            continue
        answered += 1
        norm = out.replace(",", " ")
        low = out.lower()
        # A family with alternate renderings is satisfied by ANY of them,
        # unless a vetoed form is present. Booleans are the case that
        # matters: 'is a palindrome' and 'is NOT a palindrome' both
        # contain the substring 'palindrome', so a naive `want in out`
        # would score a WRONG answer as OK.
        accept, veto = ALTERNATES.get(family, ({want}, ()))
        hit = want in out or want in norm
        if not hit and accept:
            # Case-insensitive on BOTH sides. Matching accepts
            # case-sensitively while vetoes match lowercased silently
            # rejects a correct literal 'True' — the accept list spells
            # it 'True', the output spells it 'true' on the composed
            # path. Found by the veto selftest, not by inspection.
            hit = any(a.lower() in low or a.lower() in norm.lower() for a in accept)
        if hit and any(v.lower() in low for v in veto):
            hit = False
        if hit:
            rows.append((family, "OK", want, out[:44]))
        else:
            wrong.append((q, want, out[:70]))
            rows.append((family, "WRONG", want, out[:44]))

    total = len(CASES) + len(ENUMERATED_CASES)
    coverage = answered / total if total else 0.0
    ok = coverage >= 0.9 and not wrong

    print(f"coverage  {answered}/{total} = {coverage:.2f}")
    print(f"declined  {len(declined)}/{total}")
    print(f"wrong     {len(wrong)}/{total}")
    for family, verdict, want, out in rows:
        print(f"  {verdict:8s} {family:14s} want={want:8s}  {out}")
    for q, want, out in wrong:
        print(f"  WRONG    {q[:34]:34s} want={want}  {out}")
    for q, family in declined:
        print(f"  UNREACHABLE [{family}] {q}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
