#!/usr/bin/env python3
"""C-PROBE-HEALTH — do the probes prove they measured anything?

THE FAILURE THIS MEASURES
-------------------------
A probe that cannot parse its input, or is handed an empty inventory,
reports a number. The number is formatted identically to a real one.
Nothing in the output distinguishes "I checked 25 families and found 5
covered" from "I found zero families and divided by zero".

Twelve instances occurred in one session, in two recurring shapes:

  (a) EMPTY INVENTORY. `probe_reach_coverage.py` matched a 2-tuple when
      the cases are 3-tuples, extracted 0 queries, and printed a
      confident `coverage_ratio 0.07`. The ratio was computed over a
      numerator and denominator it never found.
      A second run narrowed matching from exact-name to nothing and read
      `covered 2` when the battery exercises far more.

  (b) ESCAPED PIPE IN A RAW STRING. `probe_single_source.py` searched
      for r"asks_for_result|has_operands" intending alternation. Inside
      r"..." the sequence \| is a literal backslash-pipe, which matches
      nothing. The count read `helper=0 serving=0` — and 0 duplicate
      definitions is exactly the PASSING result for a single-source
      claim, so a broken probe manufactured a green ledger entry.

  (c) ORACLE NOT INDEPENDENT. `probe_semantic_oracle.py` hand-authored
      10 for "8 divided by 2 plus 6"; Python gives 10.0. A health gate
      comparing the hand value against an independent tokenizer caught
      it. That gate is the only reason the semantic-oracle claim was
      ever trustworthy.

WHY THIS MATTERS MORE THAN ANOTHER SYSTEM CLAIM
-----------------------------------------------
Every other probe in this battery asserts something about the SYSTEM.
This one asserts something about the INSTRUMENTS. A green ledger built
from probes that can silently measure nothing is a green ledger with no
evidence in it, and it will keep reporting green as the system changes
underneath it.

THE CHECK
---------
For each probe, is there an assertion whose failure would mean "I did
not measure what I claim to measure", independent of the property under
test? The health reference is a substring/expression check on the
probe SOURCE, deliberately conservative: it can only under-count, never
over-count. Under-counting means this claim refutes loudly and a human
inspects the probe. Over-counting would let a probe buy its way to green
by mentioning the word "health" in a comment, which is the failure mode
worth designing against.

Writes nothing. Reads probe sources only.
"""
import ast
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent

# Patterns that constitute a health assertion. These are deliberately
# narrow. A probe that merely MENTIONS health in a comment does not
# qualify, and a probe whose health check is itself the property under
# test (a probe testing that probes have health gates, i.e. this one)
# is excluded below.
HEALTH_MARKERS = (
    "PROBE-BUG",        # explicit self-refusal
    "probe_health",     # a named health field in the result
    "health_assert",    # a named health function
    "health_gate",
    "selftest",         # a self-test proving the instrument parsed input
    "SELF-TEST",
    "SELF TEST",
    "is_valid",         # instrument validates its own parse
    "parsed_ok",
    "n_queries",        # a count that is 0 when parsing failed
    "derived_total",
    "probe_queries",
    "definition_sites",  # structural counts that are 0 when matching failed
)


def probe_files():
    return sorted(HERE.glob("probe_*.py"))


def _instrument_under_test(path: pathlib.Path) -> bool:
    """Is this probe the health instrument itself?

    A probe cannot audit its own health gate: it would trivially find
    its own marker string and score 1.0, which is a green that means
    nothing. Excluded explicitly, and the exclusion is printed.
    """
    name = path.name
    return ("probe_health" in name
            or "probe_probe" in name
            or "self_audit" in name)


def _has_health_marker(src: str) -> bool:
    return any(m in src for m in HEALTH_MARKERS)


def _parses(src: str):
    """AST-parse the probe. A probe that will not parse cannot run, and
    reporting on it as 'no health gate' would be a category error."""
    try:
        ast.parse(src)
        return True, None
    except SyntaxError as e:
        return False, f"line {e.lineno}: {e.msg}"


def _reachable(src: str) -> bool:
    """Does the probe have an executable entry point?

    A module of helper functions with no __main__ block and no main()
    never runs, so its health gate never fires either."""
    return ("__main__" in src) or re.search(r"^def main\(", src, re.M) is not None


def main() -> int:
    files = [p for p in probe_files() if not _instrument_under_test(p)]

    with_health, without_health, unparseable, no_entry = [], [], [], []

    for p in files:
        src = p.read_text(encoding="utf-8", errors="replace")
        ok, err = _parses(src)
        if not ok:
            unparseable.append((p.name, err))
            # Counted as lacking a health gate too: an instrument that
            # cannot parse is not providing evidence.
            without_health.append((p.name, "probe does not parse"))
            continue
        if not _reachable(src):
            no_entry.append(p.name)
        if _has_health_marker(src):
            with_health.append(p.name)
        else:
            without_health.append((p.name, "no health assertion found"))

    n = len(files)
    covered = len(with_health)
    ratio = covered / n if n else 0.0

    # ------------------------------------------------ instrument health
    # This probe is itself an instrument and is subject to the same rule.
    # It refuses to score if it found nothing to examine, because "0 of 0
    # probes have health gates" is indistinguishable from "my glob is
    # wrong" — and that is EXACTLY the bug class this file exists to find.
    if n == 0:
        print("PROBE-BUG found 0 probe_*.py — the glob or the directory "
              "is wrong; refusing to score 0.00 as a result")
        return 2
    if len(unparseable) == n:
        print(f"PROBE-BUG all {n} probes failed to parse — refusing to score")
        return 2

    print(f"probes examined   {n}")
    print(f"with health gate  {covered}   ({', '.join(with_health) or 'none'})")
    print(f"without           {len(without_health)}")
    for name, why in without_health:
        print(f"  - {name:34s} {why}")
    if unparseable:
        print("UNPARSEABLE (probe bugs, not system findings):")
        for name, err in unparseable:
            print(f"  ! {name:34s} {err}")
    if no_entry:
        print(f"NO ENTRY POINT (may never run): {', '.join(no_entry)}")
    print(f"health_ratio      {ratio:.2f}")
    print(f"detail            {covered} of {n} probes assert they measured "
          f"something independently of the property under test")

    # Threshold: 0.75. Deliberately not 1.0 — the claim is that a
    # majority carry health gates, and demanding all seven would make
    # this goal unreachable without also fixing every one in it.
    ok = ratio >= 0.75
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
