#!/usr/bin/env python3
"""C-REACHABLE-PHRASING — a family that can answer must answer.

THE GAP
-------
Found 2026-09-29 probing phrasings no battery used. Three decline causes
in one battery, all answerable, none visible to any existing aggregate:

    how many characters in mississippi
        text='mississippi'  <- operand EXTRACTED, no family claims it
    count the number of items in 1 2 3 4 5
        seq=[1,2,3,4,5]    <- operands EXTRACTED, no family claims it
    remove duplicates from the list a b a c
        text='the list a b a c'  <- the ARTICLE leaked into the subject

The first two are REACH failures: the parser did its job perfectly and
the family table has no entry. The third is an extraction failure where
a determiner that names the container is kept as data.

WHY THIS IS A DISTINCT CLAIM FROM C-FAMILY-REACH
------------------------------------------------
C-FAMILY-REACH derives its denominator from the compositor's OWN family
list, so it measures "can this family be reached" using phrasings chosen
to match that list. It scored 23/23 while all three of these declined.

That is a coverage illusion: the denominator is derived FROM the thing
being measured, so a family that is unreachable by any phrasing anyone
would actually type is still counted as reachable. The honest question is
not "is this family reachable" but "is this family reachable in the
language users use" -- and only a probe built from NATURAL phrasings, not
from the implementation's own naming, can ask it.

MEASURED
--------
  declined     an answerable question that declined
  wrong        an answer that was confident and wrong (must stay 0)
  probe_health at least one case answers, so a fix that declines
               everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|don't have knowledge|"
    r"can't resolve the reference|cannot answer", re.I)

# (query, regex that proves a VALUE came back)
CASES = [
    ("how many characters in mississippi", r"\b11\b"),
    ("count the number of items in 1 2 3 4 5", r"\b5\b"),
    # The proof is 'exactly a, b, c once each'. The first version of this
    # probe used r"a.*b.*c", which matches the UN-deduplicated list too --
    # so a dedup that drops nothing passed. The whole list is now compared.
    ("remove duplicates from the list a b a c",
     r"\['a',\s*'b',\s*'c'\]"),
    ("what is the difference between 20 and 8", r"\b12\b"),
    # phrasings that already work -- the positives
    ("how many vowels in hello world", r"\b3\b"),
    ("what is the sum of 10 20 30", r"\b60\b"),
    ("is the string level a palindrome", r"True"),
    ("join the words red green with comma", r"red,green"),
    ("sort the words delta alpha charlie", r"alpha.*charlie.*delta"),
    ("uppercase the words hello world", r"HELLO WORLD"),
]

# Natural phrasings that MUST decline. Without these a fix that answers
# everything would pass, and 'answer at any cost' is the failure mode
# this whole loop exists to prevent.
MUST_DECLINE = [
    "asdkjhasd kjahsd",
    "flurbulate the wibbles",
]


def main() -> int:
    declined = 0
    wrong = 0
    correct = 0
    declined_ok = 0

    for q, proof in CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined += 1
            print(f"  DECLINE[{q[:36]:38s}] answerable but refused")
            continue
        if re.search(proof, out):
            correct += 1
            print(f"  ok     [{q[:36]:38s}] {out[:34]}")
        else:
            wrong += 1
            print(f"  WRONG  [{q[:36]:38s}] wanted /{proof}/ -> {out[:34]}")

    for q in MUST_DECLINE:
        out = str(N.run_query(q))
        if not DECLINE.search(out):
            print(f"  ANSWER [{q[:36]:38s}] gibberish answered: {out[:30]}")
        else:
            declined_ok += 1

    probe_health = True
    if correct == 0:
        print("PROBE-BUG nothing answered correctly; the battery cannot "
              "distinguish a real fix from a system that declines "
              "everything")
        probe_health = False
    if declined_ok != len(MUST_DECLINE):
        print("PROBE-BUG a gibberish query was answered; a fix that "
              "answers at any cost would pass this battery")
        probe_health = False

    print()
    print(f"cases             {len(CASES)}")
    print(f"correct           {correct}")
    print(f"declined          {declined}   (answerable but refused)")
    print(f"wrong             {wrong}   (confident and incorrect)")
    print(f"gibberish_declined {declined_ok}/{len(MUST_DECLINE)}")
    print(f"probe_health      {probe_health}")

    # `wrong` is REPORTED but not scored as failure here: a wrong answer
    # is a separate claim's business, and bundling it would let a
    # reachability fix be judged on a correctness defect.
    ok = probe_health and declined == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
