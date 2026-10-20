#!/usr/bin/env python3
"""C-PREDICATE-TAIL — a question's own predicate is not the subject.

THE GAP
-------
Found 2026-09-29 probing phrasings no battery used:

    is the string racecar a palindrome
        ->  [composed] 'racecar a palindrome' is a palindrome: False

Two wrongnesses stacked, and the second is the serious one:

  1. The subject swallowed the phrase naming the PREDICATE -- 'a
     palindrome' is how the user asks the question, not part of what
     they asked about.
  2. The VERDICT is therefore wrong. 'racecar' IS a palindrome; the
     system says False. The answer is confidently false and internally
     consistent -- the string it chose really is not a palindrome.

This is worse than a wrong subject, because the sibling phrasing works:

    is hello a palindrome
        ->  [domain2] 'hello' is not a palindrome    <- correct

So the family is right for one shape and confidently FALSE for another,
and nothing in the output distinguishes them: both are well-formed
sentences with a boolean.

WHY NO BATTERY SAW IT
--------------------
C-FAMILY-REACH exercises palindrome with a bare subject, and
probe_routing_noun checks the routing noun 'words' but not the predicate
tail. Every existing case puts the predicate BEFORE the subject or omits
it entirely; none appends it.

MEASURED
--------
  tail_in_subject   the predicate phrase appears inside the subject
  wrong_verdict     the boolean does not match the true answer
  probe_health      at least one case is correct, so a fix that refuses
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

# (query, true answer text, expected boolean)
CASES = [
    ("is the string racecar a palindrome", "racecar", True),
    ("is the string hello a palindrome", "hello", False),
    ("is the string level a palindrome", "level", True),
    ("is the string python a palindrome", "python", False),
    # positives: the shapes that already worked
    ("is racecar a palindrome", "racecar", True),
    ("is the string racecar a palindrome or not", "racecar", True),
]


def main() -> int:
    tail_in_subject = 0
    wrong_verdict = 0
    correct = 0
    declined = 0

    for q, subject, want in CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            declined += 1
            print(f"  decline [{q[:38]:40s}] honest")
            continue

        # Did the predicate phrase get absorbed into the subject?
        m = re.search(r"'([^']*)'\s+is (?:a )?palindrome", out)
        got_subject = m.group(1) if m else None
        # Read the boolean from the '[composed] ... : True/False' form
        # FIRST. The domain2 phrasing says "'python' is not a palindrome",
        # and the old alternation tried that branch after the explicit
        # True/False one -- so for an answer that was BOTH
        # "not a palindrome" and carrying no explicit boolean it inferred
        # True and reported a correct False as a wrong verdict.
        #
        # The probe was wrong about a system that was right. Same shape
        # as every other instrument failure today: the number is
        # confident, specific, and not measuring the thing it names.
        got_bool = None
        ex = re.search(r"palindrome:\s*(True|False)", out)
        if ex:
            got_bool = ex.group(1) == "True"
        else:
            neg = re.search(r"is not a palindrome", out)
            pos = re.search(r"\bis an? palindrome\b", out)
            if neg:
                got_bool = False
            elif pos:
                got_bool = True

        bad = False
        if got_subject is not None and got_subject != subject:
            tail_in_subject += 1
            bad = True
            print(f"  TAIL   [{q[:38]:40s}] subject "
                  f"{got_subject!r} != {subject!r}")
        if got_bool is not None and got_bool != want:
            wrong_verdict += 1
            bad = True
            print(f"  VERDICT[{q[:38]:40s}] said {got_bool}, truth is {want}")
        if not bad:
            correct += 1
            print(f"  ok     [{q[:38]:40s}] {out[:34]}")

    probe_health = True
    if correct == 0:
        print("PROBE-BUG no case answered correctly; the battery cannot "
              "distinguish a real fix from a system that declines "
              "everything")
        probe_health = False

    print()
    print(f"cases             {len(CASES)}")
    print(f"correct           {correct}")
    print(f"tail_in_subject   {tail_in_subject}   (predicate phrase absorbed into the subject)")
    print(f"wrong_verdict     {wrong_verdict}   (confidently false boolean)")
    print(f"declined          {declined}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and tail_in_subject == 0 and wrong_verdict == 0
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
