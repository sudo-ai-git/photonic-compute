#!/usr/bin/env python3
"""C-REFUSAL-NOT-ARTIFACT — a refusal is never replaced by generated code.

THE GAP
-------
Found 2026-09-28 while fixing goal 17's split defect:

    split the words red green blue
        ->  [generated] <triple-quote>Generated puzzle_game: game

A query with no artifact intent, which the system cannot parse, was
answered with a fabricated source file. This is the code-dump failure
the serving contract prohibits. It is worse than a wrong answer because
the output LOOKS like a deliverable: there is no way for the user to
tell a fabricated artifact from a real one without reading it.

WHY IT SURVIVED SO LONG
-----------------------
Every other decline measured in this session is honest. That is exactly
why this survived: earlier batteries used phrasings that landed on a real
decline, so the artifact route was never exercised. The gap was in the
BATTERY, not (only) in the system -- which is why the health gate below
requires both outcomes to be reachable.

MEASURED
--------
  code_dumps      a refusal replaced by a generated artifact
  honest_declines a refusal that was a refusal  (positive / health)
  probe_health    the battery can tell the two apart
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

# Same detector the split probe uses, kept identical on purpose: two
# detectors for one property is how they drift, and a drifting detector
# reports a number for something it never measured.
CODE_DUMP = re.compile(r"\[generated\]|Generated \w+:|^\s*\"\"\"|```",
                       re.I | re.M)
DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"cannot answer|don't have knowledge", re.I)

# Phrasings observed to produce a generated artifact.
DUMP_CASES = [
    "split the words red green blue",
    "split a b c into words",
]

# Phrasings known to produce an honest decline. Without these the probe
# cannot distinguish a system that refuses properly from a battery whose
# detector matches nothing -- the same vacuous-pass shape as the
# `correct_splits 0` gate that fired earlier today.
DECLINE_CASES = [
    "asdkjhasd kjahsd kjahsd",
    "flurbulate the wibbles",
    "xyzzy plugh",
    "q",
    "!!!",
]


def main() -> int:
    code_dumps = 0
    honest = 0
    unknown = 0
    answered = 0

    for q in DUMP_CASES:
        out = str(N.run_query(q))
        if CODE_DUMP.search(out):
            code_dumps += 1
            print(f"  DUMP   [{q[:34]:36s}] {out[:44]}")
        elif DECLINE.search(out):
            honest += 1
            print(f"  ok     [{q[:34]:36s}] declined honestly")
        else:
            # A REAL ANSWER is also an acceptable outcome for these
            # phrasings -- better than either alternative. 'split the words
            # red green blue' -> ['red','green','blue'] is what the user
            # asked for. Counting it `unclassified` would make a working
            # fix look like an unexplained gap.
            #
            # It is checked for a composed VALUE, not merely "not a dump":
            # any string that is neither a decline nor an artifact would
            # pass here, which is the vacuous shape this probe has already
            # been bitten by once.
            if re.search(r"\[composed\].*\[[^\]]", out):
                answered += 1
                print(f"  ok     [{q[:34]:36s}] answered: {out[:38]}")
            else:
                unknown += 1
                print(f"  OTHER  [{q[:34]:36s}] {out[:44]}")

    for q in DECLINE_CASES:
        out = str(N.run_query(q))
        if CODE_DUMP.search(out):
            code_dumps += 1
            print(f"  DUMP   [{q[:34]:36s}] gibberish -> artifact {out[:36]}")
        elif DECLINE.search(out):
            honest += 1
        else:
            unknown += 1
            print(f"  OTHER  [{q[:34]:36s}] gibberish -> {out[:40]}")

    # Health: the battery must demonstrate BOTH outcomes are reachable.
    probe_health = True
    if honest == 0:
        print("PROBE-BUG no honest decline observed; the battery cannot "
              "distinguish a real refusal from a detector that matches "
              "nothing")
        probe_health = False

    print()
    print(f"dump_cases        {len(DUMP_CASES)}")
    print(f"decline_cases     {len(DECLINE_CASES)}")
    print(f"code_dumps        {code_dumps}   (refusal replaced by an artifact)")
    print(f"honest_declines   {honest}   (positive / health)")
    print(f"answered          {answered}   (a real value, not a refusal)")
    print(f"unclassified      {unknown}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and code_dumps == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
