#!/usr/bin/env python3
"""C-THRESHOLD-ROLE — a comparison operand is not a list element.

THE GAP
-------
Found 2026-09-29 probing phrasings no battery used:

    how many numbers are greater than 3 in 5 7 2
        ->  [composed] values greater than 2: [3, 5, 7]

Three separate wrongnesses in one confidently-shaped answer:
  * the THRESHOLD was 3, not 2
  * the HAYSTACK was [3, 5, 7] -- the threshold 3 was folded in as data
  * the user asked HOW MANY (a count) and got a list

Cause: `_int_list` returns [3, 5, 7, 2] and the filter route takes
`xs[-1]` as the threshold, so it used 2 and treated the real threshold as
an element. The same operand-role confusion as goal 13's search defect, in
a different clause order: 'greater than N in LIST' rather than 'N in LIST'.

The correct phrasings already work, which is why nothing caught it:

    values in 5 7 2 greater than 3   ->  values greater than 3: [5, 7]
    filter 5 7 2 greater than 3      ->  values greater than 3: [5, 7]

So the family is reachable for one clause order and silently wrong for
another. Same shape as C-SPLIT-APPLICATION's `a-b-c` answering while
`1-2-3` declined.

ALSO IN THIS BATTERY
--------------------
  count_vs_list   the user asked "how many" and received a list. Asking
                  for a COUNT and getting elements is a shape mismatch
                  the serving contract prohibits, and it is silent
                  because the list is correct for a different question.

MEASURED
--------
  wrong_operand   the threshold or haystack is not the one asked for
  count_as_list   "how many N" answered with a list instead of a number
  probe_health    at least one phrasing is correct, so a fix that
                  declines everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"cannot answer|don't have knowledge", re.I)

# (query, expected threshold, expected haystack elements, asks_count)
CASES = [
    ("how many numbers are greater than 3 in 5 7 2", 3, {"5", "7"}, True),
    ("how many numbers are greater than 1 in 5 7 2", 1, {"5", "7", "2"}, True),
    ("values in 5 7 2 greater than 3", 3, {"5", "7"}, False),   # positive
    ("filter 5 7 2 greater than 3", 3, {"5", "7"}, False),      # positive
    ("how many numbers are greater than 4 in 1 9 6", 4, {"9", "6"}, True),
]


def main() -> int:
    wrong_operand = 0
    count_as_list = 0
    correct = 0
    declined = 0

    for q, want_k, want_elems, asks_count in CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined += 1
            print(f"  decline [{q[:40]:42s}] honest")
            continue

        # Parse the answer's own stated threshold and element list, so the
        # check reads what the system CLAIMED rather than re-deriving it.
        m = re.search(r"greater than (-?[\d.]+)", out)
        got_k = float(m.group(1)) if m else None

        # Read the element list ONLY from a 'values greater than N: [...]'
        # answer. A bare findall over the output matches the [composed]
        # PROVENANCE TAG first, so the haystack came back as
        # {'composed'} and every case scored as a wrong haystack.
        #
        # This is the third time this session: probe_operator_absorption
        # made exactly this mistake. The defect is invisible when the
        # answer is also a list, because then the last bracket IS the
        # data; it only shows up once a family changes shape.
        got_elems = set()
        mlist = re.search(r"values?\s+greater\s+than\s+[-\d.]+\s*:\s*\[([^\]]*)\]",
                          out)
        if mlist:
            got_elems = {t.strip().strip("'\"")
                         for t in mlist.group(1).split(",") if t.strip()}

        bad = False
        if got_k is not None and abs(got_k - want_k) > 1e-9:
            bad = True
            print(f"  THRESH [{q[:40]:42s}] asked >{want_k}, answered "
                  f">{got_k}")
        elif got_k is None:
            bad = True
            print(f"  THRESH [{q[:40]:42s}] no threshold reported")
        if mlist is not None and got_elems != want_elems:
            bad = True
            print(f"  HAYSTAck[{q[:40]:42s}] asked {sorted(want_elems)}, "
                  f"answered {sorted(got_elems)}")

        is_list_answer = mlist is not None and "values greater than" in out
        if asks_count and is_list_answer:
            count_as_list += 1
            print(f"  COUNT  [{q[:40]:42s}] asked 'how many', got a list")
            bad = True

        if bad:
            wrong_operand += 1
        else:
            correct += 1
            print(f"  ok     [{q[:40]:42s}] {out[:36]}")

    probe_health = True
    if correct == 0:
        print("PROBE-BUG no phrasing answered correctly; the battery cannot "
              "distinguish a real fix from a system that declines everything")
        probe_health = False

    print()
    print(f"cases             {len(CASES)}")
    print(f"correct           {correct}")
    print(f"wrong_operand     {wrong_operand}   (threshold or haystack not the one asked for)")
    print(f"count_as_list     {count_as_list}   (a count answered with a list)")
    print(f"declined          {declined}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and wrong_operand == 0 and count_as_list == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
