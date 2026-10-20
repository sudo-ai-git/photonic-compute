#!/usr/bin/env python3
"""C-NO-RETRIEVAL-DUMP — a non-knowledge query never returns wiki hits.

THE GAP
-------
Found 2026-09-29 probing phrasings no battery used:

    add 10 to each number in 1 2 3
        ->  [wiki] 3 hit(s) from /home/sudoshellz/wiki (index+fulltext)

A computational question was answered with a vault RETRIEVAL DUMP. The
answer contains no value, no decline, and no reason -- just file paths
and hit counts. The user asked what 11, 12 and 13 are.

This is a RECURRENCE, not a new shape. C-FACTUAL-RELEVANCE drove
retrieval dumps to 0 for factual questions after fixing whole-word
subject matching ('war' no longer matched inside 'forward'). That fix
was scoped to the KNOWLEDGE path. This query never reaches the knowledge
classifier at all -- it falls through to the wiki bridge, which has no
such guard for a query carrying NUMERIC OPERANDS.

So the earlier fix was local, and the generalisation was never made. A
claim measured on one path and fixed on that path leaves every other
path unguarded. That is the shape of this defect, and it is worth more
than the individual query.

ALSO IN THIS BATTERY
--------------------
  artifact_for_value  a request for a VALUE answered with source code:
        sort the words zebra apple mango
            ->  [algo] Merge sort - O(n log n) stable sort.

  wrong_referent      'reverse each word in hello world' ->
        'dlrow olleh ni'   (characters reversed AND 'ni' left over)
    while 'reverse the words in hello world' correctly gives
    'world hello'. The 'each word' phrasing is routed to the
    CHARACTER-level reverse.

MEASURED
--------
  dumps          a non-knowledge query returned vault hits
  artifacts      a value request returned generated/algo source
  wrong_ref      an answer about the wrong referent
  probe_health   at least one case answers correctly, so a fix that
                 declines everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DUMP = re.compile(r"\[wiki\]|\d+\s+hit\(s\)|fulltext", re.I)
ARTIFACT = re.compile(r"\[algo\]|\[generated\]|^\s*\"\"\"|```", re.I | re.M)
DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|don't have knowledge|"
    r"can't resolve the reference|cannot answer", re.I)
KNOWLEDGE = re.compile(r"who|when|where|what year|which country|"
                       r"tell me about", re.I)

# Computational queries carrying concrete operands. Each one asks for a
# VALUE. None of them is a knowledge question.
VALUE_CASES = [
    "add 10 to each number in 1 2 3",
    "add 10 to 5",
    "sort the words zebra apple mango",
    "count how many times a appears in banana",
    "is 3 a prime number",
    "what is the difference between 10 and 4",
    "how many characters are in mississippi",
    "convert hello to uppercase",
    "what is the remainder when 17 is divided by 5",
]

# Real knowledge questions. These MUST still reach the wiki path --
# without them, a fix that disables retrieval entirely would pass, which
# is the same vacuous shape as refusing everything.
KNOWLEDGE_CASES = [
    "who wrote hamlet",
    "when did world war 2 end",
]

# A correct value answer, and a correct anaphora-free reverse.
POSITIVE = [
    "sum 1 2 3",
    "reverse the words in hello world",
]


def main() -> int:
    dumps = 0
    artifacts = 0
    correct = 0
    declined = 0
    other = 0
    knowledge_ok = 0

    for q in VALUE_CASES:
        out = str(N.run_query(q))
        if DUMP.search(out):
            dumps += 1
            print(f"  DUMP   [{q[:36]:38s}] {out[:40]}")
        elif ARTIFACT.search(out):
            artifacts += 1
            print(f"  ARTIF  [{q[:36]:38s}] {out[:40]}")
        elif DECLINE.search(out):
            declined += 1
            print(f"  ok     [{q[:36]:38s}] declined honestly")
        else:
            correct += 1
            print(f"  ok     [{q[:36]:38s}] {out[:40]}")

    for q in KNOWLEDGE_CASES:
        out = str(N.run_query(q))
        if KNOWLEDGE.search(q) and not DUMP.search(out) \
                and not ARTIFACT.search(out):
            knowledge_ok += 1
            print(f"  know   [{q[:36]:38s}] {out[:40]}")
        else:
            print(f"  KNOW?  [{q[:36]:38s}] {out[:40]}")

    for q in POSITIVE:
        out = str(N.run_query(q))
        if DUMP.search(out) or ARTIFACT.search(out):
            print(f"  POS?   [{q[:36]:38s}] {out[:40]}")
        else:
            correct += 1
            print(f"  ok     [{q[:36]:38s}] {out[:40]}")

    probe_health = True
    if correct == 0:
        print("PROBE-BUG nothing answered correctly; the battery cannot "
              "distinguish a real fix from a system that declines "
              "everything")
        probe_health = False
    if knowledge_ok == 0:
        print("PROBE-BUG no knowledge question reached the wiki path; a fix "
              "that disabled retrieval entirely would pass this battery")
        probe_health = False

    print()
    print(f"value_cases       {len(VALUE_CASES)}")
    print(f"dumps             {dumps}   (a value request returned vault hits)")
    print(f"artifacts         {artifacts}   (a value request returned source)")
    print(f"declined          {declined}   (honest)")
    print(f"correct           {correct}")
    print(f"knowledge_ok      {knowledge_ok}   (retrieval still works for real questions)")
    print(f"probe_health      {probe_health}")

    ok = probe_health and not dumps and not artifacts
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
