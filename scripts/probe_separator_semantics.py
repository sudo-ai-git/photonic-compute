#!/usr/bin/env python3
"""C-SEPARATOR-SEMANTICS — a named separator is a separator, not a word.

THE GAP
-------
Goal 13 found a binary operator being consumed as a list element, so
`sum 10 20 / 2` returned a sum. That was a wrong REFERENT. This is the
same shape one level down: the separator ARGUMENT is misread, and the
answer is confidently built on it.

    join a b c with dashes      ->  'adashesbda'
    join a b c with space       ->  'aspacebspacec'
    join a b c with underscores ->  'aunderscoresbunderscoresc'
    join a b c with and        ->  'aandbandc'

Each is a true statement about the wrong referent: the system really did
join the letters with the text "dashes". The user asked for a dash.

Two operands distinguish this from a normal decline, and a decline is the
CORRECT behaviour for the cases that currently fail:

    join a b c with ,           ->  declines
    split a b c on spaces       ->  declines
    split a b c                ->  declines
    split hello world          ->  declines

Those are honest refusals and score ZERO. The defect is only the
confident wrong answers, and the battery is built so that fixing it by
refusing everything is detectable -- the correct cases must keep
working.

ALSO MEASURED: reachability of the split/join families
--------------------------------------------------------
`split` declines on every phrasing tried, while `join` answers on some.
That asymmetry is worth measuring rather than assuming: a family that
declines uniformly may be unreachable, or merely unreachable in the
phrasings this author happened to try. The probe counts declines
separately from wrong answers so the two are never confused.

WHAT IS MEASURED
----------------
  literal_separator  a named separator was inserted as text
  wrong_join         a join result that does not contain the requested
                     separator at all
  split_unreachable  every split phrasing declined

HEALTH GATE
-----------
  * at least one case must be one the system ALREADY gets right, so a
    fix that refuses everything cannot pass
  * the battery must contain a NAMED separator, or the defect is
    invisible -- a literal `with -` works today and proves nothing
  * declines must be counted, not silently dropped, so a system that
    declines more can never look better than one that answers wrongly
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"cannot answer|don't have knowledge", re.I)

# (query, the separator the user NAMED in words, items, expected)
#
# `expected` is the correct output. A refusal scores zero; only a
# confidently wrong answer is a failure.
JOIN_CASES = [
    # NAMED separators -- the defect.
    ("join a b c with dashes", "dash", ["a", "b", "c"], "a-b-c"),
    ("join a b c with space", "space", ["a", "b", "c"], "a b c"),
    ("join a b c with underscores", "underscore", ["a", "b", "c"],
     "a_b_c"),
    # 'and' is the awkward case: `join a b c with and` is a request for
    # the word "and" WITH surrounding spaces, so the resolved separator
    # is ' and ' while the name the user typed is 'and'. Storing the
    # resolved form in the name column made them equal, and the
    # discriminator below -- which tests exactly that equality -- fired
    # on a correct answer. The two columns must stay distinct: `name` is
    # what the user wrote, `expect` is the whole correct result.
    ("join a b c with and", "and", ["a", "b", "c"], "a and b and c"),
    ("join a b c with comma", "comma", ["a", "b", "c"], "a,b,c"),

    # LITERAL separators -- these already work and must keep working.
    # They are the health gate: a fix that refuses all joins passes
    # nothing here.
    ("join a b c with -", "-", ["a", "b", "c"], "a-b-c"),
    ("join 1 2 3 with -", "-", ["1", "2", "3"], "1-2-3"),
]

# Phrasings tried against the split family. Declines are expected and
# score zero; the count is reported so a uniform decline is visible.
SPLIT_PHRASINGS = [
    "split a b c",
    "split a, b, c",
    "split a b c on spaces",
    "split a-b-c on -",
    "split a-b-c on hyphen",
    "split the string a-b-c on -",
    "split hello world",
    "split the list 1 2 3",
]


def _joined_output(out):
    """Extract the quoted result from `[composed] joined with 'X': 'R'`.

    Returns None when the output is not a join result.

    NOTE 2026-09-28: the separator capture is `[^']*` and was verified
    against a single-SPACE separator, which is what `join a b c with
    space` now correctly produces. An earlier draft of this docstring
    offered a stale-import explanation for a stale reading and then
    contradicted itself; the regex was never the problem. Re-run the
    probe in a fresh process before believing a number that contradicts a
    direct measurement.
    """
    m = re.search(r"joined with\s+'([^']*)':\s*'([^']*)'", out)
    if not m:
        return None
    return m.group(1), m.group(2)


def _main() -> int:
    # --- health: the battery must be able to tell a fix from a refusal --
    literal = [c for c in JOIN_CASES if c[1] in ("-",)]
    if not literal:
        print("PROBE-BUG no literal-separator case; a fix that refuses every "
              "join would pass this battery")
        return 2
    named = [c for c in JOIN_CASES if c[1] != "-"]
    if not named:
        print("PROBE-BUG no NAMED-separator case; the defect is invisible "
              "without one, since a literal separator already works")
        return 2
    if len(JOIN_CASES) < 6:
        print(f"PROBE-BUG only {len(JOIN_CASES)} join cases; minimum 6")
        return 2

    literal_separator = 0
    wrong_join = 0
    declined_joins = 0
    answered_joins = 0
    correct_joins = 0

    for q, sep_name, items, expect in JOIN_CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            # Honest refusal. NOT a failure, and NOT a pass either -- it
            # is tracked separately so a system that declines more can
            # never look better than one that answers wrongly.
            declined_joins += 1
            print(f"  decline [{q[:30]:32s}] (safe)")
            continue

        answered_joins += 1
        got = _joined_output(out)
        if got is None:
            # Answered, but not in a join shape. Cannot assess the
            # separator; report rather than assume.
            print(f"  OTHER  [{q[:30]:32s}] {out[:44]}")
            continue

        used_sep, result = got

        # THE TEST, stated once so it cannot drift:
        #
        # The user NAMED a separator in words. The system reports the
        # character it resolved. Two outcomes:
        #
        #   resolved to a real character  -> correct, the name was
        #     understood. `a-b-c` for 'with dashes'.
        #   resolved to the WORD ITSELF   -> defect, the name was
        #     inserted literally. `adashesbdashesc` for 'with dashes'.
        #
        # So the discriminator is whether the resolved value is a
        # single character the user did not type, or the typed word
        # echoed back. Compare the RESOLVED value against the REQUESTED
        # NAME: if they are equal, the word was used as the separator.
        #
        # The two earlier versions of this check were both wrong:
        #   v1  \b{name}\b against the result -- missed every real case,
        #       because 'adashesbdashesc' has no boundary, and scored
        #       literal_separator 0 on a system with five.
        #   v2  "resolved in result" -- fired on every CORRECT join,
        #       because 'a-b-c' contains '-'. It counted the resolved
        #       character instead of the user's word.
        # v3, below, compares the two values the system reported and
        # asked for, which is the only comparison that separates them.
        if sep_name != "-" and used_sep == sep_name:
            literal_separator += 1
            print(f"  LITERAL[{q[:30]:32s}] the word {used_sep!r} was used "
                  f"as the separator -> {result[:28]}")
            continue
        if result != expect:
            wrong_join += 1
            print(f"  WRONG  [{q[:30]:32s}] got {result!r} want {expect!r}")
            continue

        correct_joins += 1
        print(f"  ok     [{q[:30]:32s}] {result[:32]}")

    # --- split reachability --------------------------------------------
    split_declined = 0
    split_answered = 0
    for q in SPLIT_PHRASINGS:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            split_declined += 1
        else:
            split_answered += 1
            print(f"  split  [{q[:30]:32s}] {out[:40]}")

    # --- health: the positives must fire --------------------------------
    probe_health = True
    if correct_joins < 2:
        print(f"PROBE-BUG only {correct_joins} join case(s) answered "
              f"correctly; the battery cannot distinguish a real fix from a "
              f"system that refuses everything")
        probe_health = False
    if not SPLIT_PHRASINGS:
        print("PROBE-BUG no split phrasings; 0 unreachable would be vacuous")
        probe_health = False

    print()
    print(f"join_cases        {len(JOIN_CASES)} "
          f"({len(named)} named, {len(literal)} literal)")
    print(f"answered_joins    {answered_joins}")
    print(f"declined_joins    {declined_joins}   (safe; not a pass, not a failure)")
    print(f"correct_joins     {correct_joins}   (positives still fire)")
    print(f"literal_separator {literal_separator}   (named word inserted as text)")
    print(f"wrong_join        {wrong_join}   (answered, but not the request)")
    print(f"split_phrasings   {len(SPLIT_PHRASINGS)}")
    print(f"split_answered    {split_answered}")
    print(f"split_declined    {split_declined}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and not literal_separator and not wrong_join
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
