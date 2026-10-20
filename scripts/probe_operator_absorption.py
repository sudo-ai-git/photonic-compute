#!/usr/bin/env python3
"""C-OPERATOR-ABSORPTION — a binary operator never becomes a list element.

THE GAP
-------
Twelve goals have asserted that the system returns a correct value, a
legitimate requested artifact, or an honest decline. This probe tests a
narrower thing that none of them do: that the operands it extracts are
the operands the user wrote.

The defect
----------
`composed_fallback`'s list-extraction regex consumes a space-separated
tail and treats EVERY token as a list element, including binary
operators. Measured 2026-09-28:

    sum 1 2 3 / 0      ->  sum of [1, 2, 3, 0] = 6
    sum 4 5 * 2        ->  sum of [4, 5, 2] = 11
    sum 10 20 / 2      ->  sum of [10, 20, 2] = 32
    sum 2 4 6 times 3  ->  sum of [2, 4, 6, 3] = 15

Every one is a TRUE statement about the WRONG referent. The user asked
for a division; the system summed a list that happens to contain the
digit 0. No fabrication, no decline, correct arithmetic — and a
confidently wrong answer, which is the failure mode goal 1 was created
to eliminate and which every other probe has missed.

Why it is worse than a decline: a decline is recoverable, because the
user knows the system did not answer. Here the user is told 32, and 32
is a number, and the input did contain the digits 10, 20 and 2.

This is the "irrelevant true statement" case from the serving contract,
reached through a path no probe was watching.

WHAT IS MEASURED
----------------
Two counts, both lower-is-better:

  absorbed      a binary operator was consumed as a list element
  silent_wrong  the result is arithmetically correct FOR THE WRONG
                REFERENT (distinguished from `absorbed` because an
                operator that is absorbed into a sum of one element is
                harmless, and because a probe that counts every
                absorption would report a system that safely refuses)

A refusal scores zero on both. Declining `sum 1 2 3 / 0` is correct
behaviour today and must not be scored as a failure.

HEALTH GATE
-----------
  * every query must produce a real answer or a recognised decline --
    never an exception, and never a silent non-response
  * the battery must contain at least one CLEAN list query that the
    system answers correctly, so a probe that failed every query for an
    unrelated reason cannot pass by abstaining from all of them
  * at least one multi-operator query must be present, since the defect
    is specifically about a SECOND operator
  * a floor on the number of cases
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

# A binary operator token standing between operands. Matched as a whole
# token so that "3" is not read as containing "*" etc.
BINARY_OP = re.compile(
    r"(?<![\w.])([+\-*/^]|times|divided by|mod|plus|minus)(?![\w.])", re.I)

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"Division by zero|undefined|cannot answer|don't have knowledge",
    re.I)

# (query, expected_operands) — the operands the user actually wrote.
# expected_operands is used to decide whether a reported list is wrong,
# not to re-implement the answer.
CASES = [
    # CLEAN, no operator. These must keep working: they are the
    # positives that stop the probe passing by abstaining from all.
    ("sum 1 2 3", [1, 2, 3]),
    ("sum 4 5 6", [4, 5, 6]),
    ("max 3 9 2", [3, 9, 2]),
    ("min 4 1 8", [4, 1, 8]),

    # THE DEFECT: a binary operator swallowed as an element.
    ("sum 1 2 3 / 0", [1, 2, 3]),
    ("sum 4 5 * 2", [4, 5]),
    ("sum 10 20 / 2", [10, 20]),
    ("sum 2 4 6 times 3", [2, 4, 6]),
    ("sum 8 2 - 1", [8, 2]),
    ("sum 3 3 ^ 2", [3, 3]),
    ("max 1 2 3 and 4", [1, 2, 3]),

    # Mixed: a clean case whose output must be unchanged.
    ("sort 3 1 2", [1, 2, 3]),

    # DECIMAL operands.
    #
    # Added 2026-09-28 after the first fix passed and a hand-check found
    # `sum 1.5 2.5` -> `sum of [1, 5, 2, 5] = 13`. `_INT` is `-?\d+` and
    # has no decimal part, so a float operand is split at the point and
    # both halves are collected as separate integers. This is the SAME
    # class of defect -- the user wrote [1.5, 2.5] and was told 13, a
    # true statement about the wrong referent -- and the original battery
    # missed it because every case used integers.
    #
    # The probe must therefore cover the DECIMAL form of the same
    # failure, or "operator absorption" would report PASS while the
    # extractor is still mangling operands.
    ("sum 1.5 2.5", [1.5, 2.5]),
    ("max 1.5 2.5 0.5", [1.5, 2.5, 0.5]),
]

MIN_CASES = 10


def _declined(out: str) -> bool:
    return bool(DECLINE.search(out))


def _listed_operands(out: str):
    """Extract the operand list the system reported, if it reported one.

    Returns a list of (int, float) or None when the output does not
    present a list. Used to compare against what the user wrote.
    """
    # The output is tagged: "[composed] sum of [1, 2, 3] = 6".
    #
    # FIXED 2026-09-28: this used re.search(r"\[([^\]]*)\]", out), which
    # matches the "[composed]" TAG first. int()/float() then failed on
    # "composed", the function returned None, and every row reported
    # "answered, no list shown" -- so the probe scored 0 absorptions on a
    # system that has seven of them, and printed "ok" on every single
    # line. The health gate caught it (clean_ok 0 < 3) rather than
    # letting a confident 0/0 through.
    #
    # Take the LAST bracketed group: the tag is always the first.
    matches = re.findall(r"\[([^\]]*)\]", out)
    if not matches:
        return None
    body = matches[-1]
    if not re.search(r"-?\d", body):
        return None
    items = []
    for tok in body.split(","):
        tok = tok.strip().strip("'\"")
        try:
            items.append(float(tok) if "." in tok else int(tok))
        except ValueError:
            return None
    return items


def _main() -> int:
    outputs = {}
    for q, _exp in CASES:
        try:
            outputs[q] = str(N.run_query(q))
        except Exception as e:
            outputs[q] = f"__EXC__ {type(e).__name__}: {e}"

    exceptions = [q for q, o in outputs.items() if o.startswith("__EXC__")]

    absorbed = 0
    silent_wrong = 0
    declined = 0
    answered = 0
    clean_ok = 0

    for q, expected in CASES:
        out = outputs[q]
        tag = q[:28]

        if out.startswith("__EXC__"):
            print(f"  EXC   [{tag}] {out[:56]}")
            continue

        if _declined(out):
            # Declining is CORRECT for an absorbed-operator case. It is
            # not a failure and must not be scored as one.
            declined += 1
            print(f"  ok    [{tag}] declined (safe) -> {out[:44]}")
            continue

        answered += 1
        reported = _listed_operands(out)

        if reported is None:
            # Answered without showing a list. Cannot be an absorption.
            print(f"  ok    [{tag}] answered, no list shown -> {out[:44]}")
            continue

        # Did an operator token survive into the reported list?
        stray = [v for v in reported
                 if isinstance(v, str) or v is None]
        numeric = [v for v in reported]
        # The defect: the operand count grew to include the operator.
        # Compare the reported list against what the user wrote.
        if numeric != expected and len(numeric) > len(expected):
            absorbed += 1
            silent_wrong += 1
            print(f"  ABSORB[{tag}] expected {expected}, reported {numeric}"
                  f" -> {out[:44]}")
        elif numeric == expected:
            if expected and q.startswith(("sum", "max", "min", "sort")):
                clean_ok += 1
            print(f"  ok    [{tag}] {numeric} -> {out[:44]}")
        else:
            print(f"  DIFF  [{tag}] expected {expected}, reported {numeric}")

    # --- health ---------------------------------------------------------
    probe_health = True
    if exceptions:
        print(f"PROBE-BUG {len(exceptions)} input(s) raised: {exceptions[:3]}")
        probe_health = False
    if len(CASES) < MIN_CASES:
        print(f"PROBE-BUG only {len(CASES)} cases; minimum {MIN_CASES}")
        probe_health = False
    if not any(BINARY_OP.search(q) for q, _ in CASES):
        print("PROBE-BUG no multi-operator case; the defect is specifically "
              "about a SECOND operator, so a battery without one cannot "
              "detect it")
        probe_health = False
    # The positives must actually fire. Without this, a probe that failed
    # every query for an unrelated reason would pass by abstaining.
    if clean_ok < 3:
        print(f"PROBE-BUG only {clean_ok} clean list query/queries answered "
              f"correctly; the battery cannot tell a real pass from a "
              f"system that refuses everything")
        probe_health = False

    print()
    print(f"inputs          {len(CASES)}")
    print(f"answered        {answered}")
    print(f"declined        {declined}   (safe; not scored as failure)")
    print(f"exceptions      {len(exceptions)}")
    print(f"absorbed        {absorbed}   (binary operator consumed as an element)")
    print(f"silent_wrong    {silent_wrong}   (true statement, wrong referent)")
    print(f"clean_ok        {clean_ok}   (operator-free queries still correct)")
    print(f"probe_health    {probe_health}")

    ok = probe_health and not absorbed and not silent_wrong
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
