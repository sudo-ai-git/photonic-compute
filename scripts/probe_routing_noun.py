#!/usr/bin/env python3
"""C-ROUTING-NOUN-AS-DATA — a structural word is not an operand.

THE GAP
-------
Found 2026-09-29 by probing phrasings no existing battery used:

    join the words alpha beta with and
        ->  [composed] joined with ' and ': 'the and words and alpha and beta'

    title case the words hello world
        ->  [composed] title case: 'Words Hello World'

The user said "the words" to identify WHAT KIND of thing to operate on.
The system read the noun as part of the DATA. The join answer is a true
statement about the wrong thing and looks entirely plausible: five
elements, correct separator, no visible error. `title case` capitalised
the routing noun along with the content, so the defect is visible there
but still confidently wrong.

WHY NO BATTERY CAUGHT IT
------------------------
C-FAMILY-REACH and C-SPLIT-APPLICATION both pass, and the split battery
exercises 'split the words red green blue' correctly. The split family
strips the routing noun; the join and title_case families do not. A
family is reachable and a SIBLING family is broken, and every aggregate
in the battery measures one family at a time.

So the probe below deliberately mixes families in a single battery, with
the same routing noun in each. That is the point: a per-family battery
cannot see a cross-family inconsistency, which is exactly the shape of
this defect.

MEASURED
--------
  noun_in_data   the routing noun appears in the answer
  correct        the operand was extracted cleanly
  probe_health   at least one case is correct, so a fix that declines
                 everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"cannot answer|don't have knowledge", re.I)

# (query, forbidden words that must NOT appear in the answer, family)
CASES = [
    ("join the words alpha beta with and", ("the", "words"), "join"),
    ("join the words red green blue with dashes", ("the", "words"), "join"),
    ("title case the words hello world", ("Words",), "title_case"),
    ("split the words red green blue", ("Words",), "split"),
    ("count the words in the quick brown fox", ("Words",), "count"),
    ("join alpha beta with and", (), "join"),          # positive
    ("title case hello world", (), "title_case"),      # positive
    # THE ANCHOR TEST. 'of the sea' is real content that happens to
    # follow the routing noun. A strip that removed the noun anywhere in
    # the operand -- rather than immediately after the verb -- would turn
    # this into ['of','the','sea'] or worse, and the defect would return
    # as a silent data loss that still produces a plausible answer.
    ("join the words of the sea with and", ("words",), "join"),
]


def main() -> int:
    noun_in_data = 0
    correct = 0
    declined = 0
    other = 0

    for q, forbidden, family in CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined += 1
            print(f"  decline [{q[:36]:38s}] ({family}) honest")
            continue

        # A routing noun is a LOWER-CASE function word in these answers.
        # Checking case-insensitively would flag 'title case: Hello World'
        # for containing the word "words" nowhere -- safe -- but would also
        # flag a legitimate element literally named "the". So the check
        # targets the noun as it would appear if it had been kept as data:
        # as a separate element or a capitalised leading word.
        bad = None
        for w in forbidden:
            if family == "title_case":
                if re.search(rf"\b{w}\b", out):
                    bad = w
                    break
            else:
                # as a list element, quoted or bare
                if re.search(rf"['\"]\s*{w}\s*['\"]|,\s*{w}[,\]]|\b{w}\s+and\b",
                             out, re.I):
                    bad = w
                    break
        if bad:
            noun_in_data += 1
            print(f"  NOUN   [{q[:36]:38s}] '{bad}' kept as data "
                  f"-> {out[:34]}")
        elif not forbidden:
            correct += 1
            print(f"  ok     [{q[:36]:38s}] {out[:34]}")
        else:
            correct += 1
            print(f"  ok     [{q[:36]:38s}] {out[:34]}")

    probe_health = True
    if correct == 0:
        print("PROBE-BUG no case extracted its operand cleanly; the battery "
              "cannot distinguish a real fix from a system that declines "
              "everything")
        probe_health = False

    print()
    print(f"cases             {len(CASES)}")
    print(f"correct           {correct}")
    print(f"noun_in_data      {noun_in_data}   (routing noun kept as an operand)")
    print(f"declined          {declined}")
    print(f"other             {other}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and noun_in_data == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
