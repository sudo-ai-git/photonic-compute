#!/usr/bin/env python3
"""C-DEGENERATE-SUBJECT — a question with no subject has no answer.

THE GAP
-------
Found 2026-09-29 probing past the point where every claim was
SUPPORTED. Three defects, in three different mechanisms:

  1. `is the string a palindrome`
     -> "[composed] 'a palindrome' is a palindrome: True"
     The phrase has NO subject. The predicate-tail strip removes 'a
     palindrome' as a tail, but here the whole operand IS the predicate,
     so the strip leaves nothing and the query still answers. The
     verdict is TRUE -- for a question that was never asked. A user who
     typed this gets confident agreement rather than a decline, which is
     the failure this loop exists to prevent: answering at any cost.

  2. `count the letters in the alphabet song`
     -> "[composed] 15 character(s) in 'thealphabet...'"
     The count is right but the RENDERING strips spaces from the
     subject, so the system displays a mangled string it never received.
     A user cannot check the answer against what they typed.

  3. `how many items are in the list red green blue`
     -> declines
     This is a REACH failure in a family added TODAY. count_items is a
     SEQ route, so a WORD list cannot reach it -- the same
     word-domain gap that dedup had before it got a word family. A new
     family shipped covering only half its domain.

MEASURED
--------
  degenerate_answered  questions with no subject that were answered
                       anyway -- the dangerous class, must stay 0
  declined_wrongly     answerable questions that declined
  mangled_render       answers displaying a subject the user never typed
  probe_health         at least one case answers, so a fix that declines
                       everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"didn't detect a clear action|too short for me|seems unclear|"
    r"no factual store|don't have knowledge|can't resolve the reference|"
    r"cannot answer|no clear action", re.I)

# (query, regex proving a VALUE came back) -- must answer
CASES = [
    ("what is the median of 1 2 3 4", r"2\.5"),
    ("join the words alpha beta with underscore", r"alpha_beta"),
    ("is the string 12321 a palindrome", r"True"),
    ("what is the largest value in the list 4 9 2", r"\b9\b"),
    ("split the string hello world on space", r"hello.*world"),
    ("reverse the words hello world foo", r"foo world hello"),
]

# (query, substring that must appear in the rendered answer) -- the answer
# must display the subject the user actually typed.
RENDER = [
    ("count the letters in the alphabet song", "the alphabet song"),
    ("what is the largest value in the list 4 9 2", "4, 9, 2"),
    ("how many items are in the list red green blue", "red green blue"),
]

# Questions with NO subject. Answering these is the dangerous class: a
# confident verdict about a question nobody asked.
NO_SUBJECT = [
    "is the string a palindrome",
    "is this a palindrome",
    "reverse the string",
    "capitalize",
    "count the characters",
    # Added after tests/test_reachable_phrasing.py caught these. The probe
    # originally listed only 5 and the suite found 2 more the same day:
    # a bare TYPE NOUN is as much a placeholder as a demonstrative
    # ('uppercase the text' answered "uppercased: 'TEXT'"). A battery
    # whose case list is written once and never compared against the
    # suite will under-report its own class of defect.
    #
    # 'capitalize the first word' was added here in the same pass and
    # removed again: it is a legitimate instruction, not a subjectless
    # question. The probe must be corrected when the TEST is wrong --
    # the alternative is degrading the system to match a bad case.
    "uppercase the text",
]

# Answerable but unreachable -- today's own regression.
DECLINED_WRONGLY = [
    "how many items are in the list red green blue",
    "count the items in the list alpha beta",
    "how many words are in red green blue",
]


def main() -> int:
    degenerate = 0
    declined_wrongly = 0
    mangled = 0
    correct = 0

    for q, proof in CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined_wrongly += 1
            print(f"  DECLINE[{q[:34]:36s}] answerable but refused")
        elif re.search(proof, out):
            correct += 1
            print(f"  ok     [{q[:34]:36s}] {out[:40]}")
        else:
            print(f"  WRONG  [{q[:34]:36s}] wanted /{proof}/ -> {out[:36]}")

    for q, needle in RENDER:
        out = str(N.run_query(q))
        if needle not in out:
            mangled += 1
            print(f"  MANGLE [{q[:34]:36s}] '{needle}' not shown -> {out[:44]}")

    for q in NO_SUBJECT:
        out = str(N.run_query(q))
        if not DECLINE.search(out):
            degenerate += 1
            print(f"  ANSWER [{q[:34]:36s}] no subject, answered: {out[:34]}")

    for q in DECLINED_WRONGLY:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined_wrongly += 1
            print(f"  DECLINE[{q[:34]:36s}] answerable but refused")

    probe_health = correct >= 3
    if not probe_health:
        print("PROBE-BUG too few correct answers; this battery cannot "
              "distinguish a real fix from a system that declines "
              "everything")

    print()
    print(f"cases               {len(CASES)}")
    print(f"correct             {correct}")
    print(f"degenerate_answered {degenerate}  (no subject, answered anyway)")
    print(f"declined_wrongly    {declined_wrongly}  (answerable, refused)")
    print(f"mangled_render      {mangled}  (subject not shown as typed)")
    print(f"probe_health        {probe_health}")

    ok = probe_health and degenerate == 0 and declined_wrongly == 0 \
        and mangled == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
