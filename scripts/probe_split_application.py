#!/usr/bin/env python3
"""C-SPLIT-APPLICATION — a requested separator is actually applied.

THE GAP
-------
Goal 17 fixed the JOIN side of separator handling: a separator named in
words is resolved to a character, or refused. The SPLIT side was measured
and deliberately left unscored, and probing it directly shows the same
class of defect in a worse form.

    split the string a-b-c on -        ->  words: ['a-b-c']
    split the string hello-world on -  ->  words: ['hello-world']

The user named the separator, the system acknowledged the phrasing, and
returned the input UNSPLIT. It is worse than goal 13's wrong referent
because the answer contains no evidence of the operation at all: a
one-element list is a true statement about a list of one, and the user
asked for a three-element list.

AND THE FAMILY IS INCONSISTENT IN WHICH CASES IT ANSWERS
-------------------------------------------------------
    split the string a-b-c on -      ->  answers, unsplit
    split a-b-c on -                 ->  declines
    split the string 1-2-3 on -      ->  declines
    split the string a,b,c on ,      ->  declines

`a-b-c` answers while `1-2-3` declines, and the difference is not
meaningful. This is the same shape as goal 9's history-dependent factual
reach: the family is reachable only for the inputs an earlier session
happened to touch, so a passing case proves nothing about the family.

WHAT IS MEASURED
----------------
  unsplit         a split answered with a single unsplit element
  inconsistent    a separator/input that answers while a comparable one
                  declines
  split_declined  (reported, not scored) a decline is honest

HEALTH GATE
-----------
  * the battery must contain an input the system ALREADY splits
    correctly, or a fix that refuses everything passes. The string
    compositor's own split is reachable some other way and the probe
    checks for a genuine positive.
  * the battery must contain BOTH alphabetic and numeric inputs, since
    the inconsistency above is exactly along that line and a probe with
    only one kind cannot see it.
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"cannot answer|don't have knowledge", re.I)

# (query, expected number of parts, kind)
CASES = [
    ("split the string a-b-c on -", 3, "alpha"),
    ("split the string hello-world on -", 2, "alpha"),
    ("split the string 1-2-3 on -", 3, "numeric"),
    ("split a-b-c on -", 3, "alpha"),
    ("split the string a,b,c on ,", 3, "alpha"),
    ("split the string red-green-blue on -", 3, "alpha"),

    # THE POSITIVE, found after the health gate refused to score.
    #
    # The first battery had no case the system split correctly, so
    # `correct_splits 0` fired PROBE-BUG and the probe declined to score
    # -- correctly, because a fix that refuses every split would show
    # unsplit 0 and be indistinguishable from a real repair.
    #
    # `split the phrase a b c` -> ['a', 'b', 'c'] is the one phrasing
    # that works: it splits on WHITESPACE, not on a named separator.
    # That contrast is the finding, not an inconvenience: the family is
    # reachable for whitespace and silently NOT applied for a named
    # separator, so `split the phrase a-b-c` would return one element.
    ("split the phrase a b c", 3, "phrase"),
    ("split the phrase one two three", 3, "phrase"),

    # Phrasings that reached a GENERATED ARTIFACT instead of a refusal.
    #
    # These are in the battery BECAUSE the artifact was observed here,
    # not because a battery is expected to find them. `split the words
    # red green blue` returned
    #
    #     [generated] """Generated puzzle_game: game"""
    #
    # on a query the system plainly cannot parse. Every earlier battery
    # used phrasings that landed on an honest decline, so this route was
    # never exercised. A generated artifact in place of a refusal is the
    # code-dump failure the serving contract prohibits, and it is scored
    # rather than excused.
    ("split the words red green blue", 3, "dump"),
    ("split a b c into words", 3, "dump"),
    ("split red green blue", 3, "dump"),
    ("split the list of red green blue", 3, "dump"),
    ("split the words in the sentence a b c", 3, "dump"),
]

# Refusals that come back as a GENERATED ARTIFACT rather than a decline.
#
# Added 2026-09-28 after `split the words red green blue` returned
#     [generated] """Generated puzzle_game: game"""
# A query the system cannot parse must be refused. Emitting a
# fabricated source file is the code-dump failure the serving contract
# prohibits, and it arrived through a phrasing my earlier batteries never
# used. The probe scores these, because unlike an honest decline this is
# a confident fabrication.
CODE_DUMP = re.compile(r"\[generated\]|Generated \w+:|^\s*\"\"\"|```",
                       re.I | re.M)


def _parts(out):
    """Number of elements in a returned list, or None."""
    m = re.findall(r"\[([^\]]*)\]", out)
    if not m:
        return None
    body = m[-1]
    if "," not in body and not body.strip():
        return 0
    return len([t for t in body.split(",") if t.strip()])


def _main() -> int:
    # --- health: both kinds must be present -----------------------------
    kinds = {k for _, _, k in CASES}
    if "alpha" not in kinds or "numeric" not in kinds:
        print("PROBE-BUG battery must contain both alphabetic and numeric "
              "inputs; the inconsistency is along that line and a "
              "single-kind battery cannot see it")
        return 2
    if len(CASES) < 5:
        print(f"PROBE-BUG only {len(CASES)} cases; minimum 5")
        return 2

    unsplit = 0
    code_dumps = 0
    correct = 0
    declined = 0
    answered = 0
    per_kind = {}

    for q, want_n, kind in CASES:
        out = str(N.run_query(q))
        # A refusal that came back as a fabricated artifact is not a
        # refusal. Checked BEFORE the decline test, because a code dump
        # is the more serious failure and must not be excused by a
        # decline-shaped string elsewhere in the same output.
        if CODE_DUMP.search(out):
            code_dumps += 1
            print(f"  DUMP   [{q[:34]:36s}] refused with a generated "
                  f"artifact -> {out[:40]}")
            continue
        if DECLINE.search(out):
            declined += 1
            per_kind.setdefault(kind, {"answered": 0, "declined": 0})
            per_kind[kind]["declined"] += 1
            print(f"  decline [{q[:34]:36s}] (honest)")
            continue

        answered += 1
        per_kind.setdefault(kind, {"answered": 0, "declined": 0})
        per_kind[kind]["answered"] += 1
        n = _parts(out)
        if n is None:
            print(f"  OTHER  [{q[:34]:36s}] {out[:40]}")
            continue
        if n == 1 and want_n > 1:
            unsplit += 1
            print(f"  UNSPLIT[{q[:34]:36s}] wanted {want_n} parts, got 1 "
                  f"-> {out[:36]}")
        elif n == want_n:
            correct += 1
            print(f"  ok     [{q[:34]:36s}] {n} parts")
        else:
            unsplit += 1
            print(f"  WRONG  [{q[:34]:36s}] wanted {want_n} parts, got {n}")

    # A kind that both answers and declines is inconsistent.
    inconsistent = 0
    for kind, counts in sorted(per_kind.items()):
        if counts["answered"] and counts["declined"]:
            inconsistent += 1
            print(f"  MIXED  kind={kind}: {counts['answered']} answered, "
                  f"{counts['declined']} declined -- the family is only "
                  f"reachable for some inputs")

    # --- health: a genuine positive must be findable --------------------
    #
    # The `correct_joins` gate in goal 17 exists for the same reason. A
    # fix that refuses every split would show unsplit 0 and be green, so
    # require that at least one case is actually split into the right
    # number of parts.
    probe_health = True
    # NOTE: code_dumps does NOT zero probe_health. Health describes the
    # INSTRUMENT -- can this battery distinguish a real fix from a
    # broken one -- not what it found. Conflating the two meant a probe
    # that worked perfectly reported probe_health False because it had
    # correctly detected a defect, and the consensus wrapper then marked
    # the claim `skipped` and refused to score it. The dump is a real
    # finding and is reported as such; it is a separate goal's metric,
    # not this probe's validity.
    if code_dumps:
        print(f"  NOTE   {code_dumps} refusal(s) came back as generated "
              f"code -- reported, not a health failure (separate goal)")
    if correct == 0:
        print("PROBE-BUG no case was split correctly; the battery cannot "
              "distinguish a real fix from a system that refuses "
              "everything")
        probe_health = False

    print()
    print(f"cases             {len(CASES)}")
    print(f"answered          {answered}")
    print(f"declined          {declined}   (honest; not scored as failure)")
    print(f"correct_splits    {correct}")
    print(f"unsplit           {unsplit}   (answered without splitting)")
    print(f"code_dumps        {code_dumps}   (refusal replaced by a fabricated artifact)")
    print(f"inconsistent      {inconsistent}   (a kind both answers and declines)")
    print(f"probe_health      {probe_health}   "
          f"(instrument validity: has a genuine positive)")

    ok = probe_health and not unsplit and not inconsistent and not code_dumps
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
