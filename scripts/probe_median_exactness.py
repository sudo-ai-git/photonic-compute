#!/usr/bin/env python3
"""C-MEDIAN-EXACTNESS — a median is not floor-divided, and exponents survive.

THE GAP
-------
Fourteen goals have asserted the system returns a correct value. This
probe tests a narrower property that a value-correctness battery cannot
see: that the compositor's own PRIMITIVES are correct on their own
domain, and that operand parsing does not silently reshape a number.

Both defects were found by hand-probing rather than by any probe, and
both produce a confident number that is wrong.

DEFECT 1 — median uses FLOOR DIVISION (sequence_compositor.median_n)

    def median_n(xs):
        ...
        lo = at(s, n // 2)
        if n % 2 == 1:
            return lo
        hi = at(s, n // 2 - 1)
        return (lo + hi) // 2

The even-length branch is mathematically correct as a mean of the two
middle values, but `//` truncates toward negative infinity rather than
producing the mean. So:

    median([1, 2])        -> 1     (should be 1.5)
    median([1, 2, 3, 4])  -> 2     (should be 2.5)
    median([1, 2, 3, 4, 5, 6]) -> 3  (should be 3.5)

It returns the RIGHT ANSWER whenever (lo + hi) happens to be even, which
is why the family-reach battery never saw it -- its median case is
`median 4 1 8 2` -> (2+8)//2 = 5, an integer. The defect is invisible to
every case whose median is integral, and a parity-dependent bug hides
precisely where the sampled cases happen to be even.

Note this is a bug in the DERIVED PRIMITIVE, not in the serving path.
`probe_reach_coverage` verifies the family is reachable; nothing verified
it computes correctly.

DEFECT 2 — scientific notation splits at the 'e' (operand extraction)

    sum 1e3 2e3   ->  sum of [1, 3, 2, 3] = 9

Same class as the decimal defect fixed earlier today (`sum 1.5 2.5` used
to yield [1, 5, 2, 5] = 13): the number pattern has no exponent, so
`1e3` is read as the two integers 1 and 3. And `sum 1e3` yields
`sum of [1, 3] = 4`, which is a sum of a number the user never wrote.

WHAT IS MEASURED
----------------
  wrong_median    median differs from the true mean-of-middles
  mangled_number  the reported operand list is not what the user wrote

A refusal scores zero on both. An integral median that is CORRECT must
not be counted, which is why the battery deliberately includes both
parities: a probe that only used odd-sum cases would pass on a
floor-dividing implementation forever.

HEALTH GATE
-----------
  * the median oracle must be derived TWICE, by different routes, and
    agree with each other before the system is scored at all. A single
    hand-written expectation is the probe's own misreading wearing the
    probe's authority.
  * at least one INTEGRAL median and one FRACTIONAL median must be
    present, so the battery can distinguish a truncating implementation
    from a correct one. Without the fractional case this probe is
    vacuous against the defect it exists to find.
  * the operand-parsing cases must include a case the system already
    handles correctly, so a parser that refuses everything cannot pass.
"""

import re
import sys
from fractions import Fraction

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")
sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

import core.no_llm_core as N          # noqa: E402
import sequence_compositor as S       # noqa: E402

DECLINE = re.compile(
    r"no clear action|didn't detect a clear action|too short for me|"
    r"seems unclear|no factual store|can't resolve the reference|"
    r"Division by zero|cannot answer|don't have knowledge", re.I)


# --------------------------------------------------------------- oracles
def true_median(xs):
    """Median as the mean of the two middle values when n is even."""
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return None
    if n % 2 == 1:
        return Fraction(s[n // 2])
    return Fraction(s[n // 2 - 1] + s[n // 2], 2)


def median_alt(xs):
    """Second derivation: sum the two middles, then halve.

    Deliberately NOT the same shape as true_median. It does not build a
    Fraction from a divisor, so a probe bug in the Fraction path cannot
    hide behind agreement with itself.
    """
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return None
    if n % 2 == 1:
        return s[n // 2]
    total = s[n // 2 - 1] + s[n // 2]
    return Fraction(total, 1) / 2


# Oracle self-health: the two derivations must agree with EACH OTHER
# before the system is scored. If they disagree, the probe is wrong and
# must not blame the system.
def _oracle_ok(cases):
    bad = [c for c in cases
           if true_median(c) != median_alt(c)]
    return not bad, bad


# -------------------------------------------------------------- batteries
MEDIAN_CASES = [
    # FRACTIONAL results -- where floor division is visible.
    ([1, 2], "1.5"),
    ([1, 2, 3, 4], "2.5"),
    ([1, 2, 3, 4, 5, 6], "3.5"),
    ([3, 5], "4.0"),
    # INTEGRAL results -- which must keep working, and which is what the
    # existing family battery happened to contain.
    #
    # NOTE: median([4,1,8,2]) is 3, not 5. The first version of this
    # battery wrote "5" as the expectation string; the two-derivation
    # oracle gate then disagreed with it and the printed `want` column
    # showed 3.0 against a case labelled 5. The oracle was right and the
    # label was wrong -- the middle two of [1,2,4,8] are 2 and 4, so the
    # median is 3. The label was never used for scoring, which is why the
    # discrepancy was visible but harmless; corrected anyway, because a
    # wrong string next to a right number is exactly how a future reader
    # trusts the wrong one.
    ([1, 2, 3], "2"),
    ([4, 1, 8, 2], "3"),
    ([5, 5, 5], "5"),
    ([10, 20], "15.0"),
    ([1, 2, 3, 4, 5], "3"),
]

# (query, operands the user actually wrote)
NUMBER_CASES = [
    ("sum 1.5 2.5", [1.5, 2.5]),
    ("max 1.5 2.5 0.5", [1.5, 2.5, 0.5]),
    ("sum 1 2 3", [1, 2, 3]),
    ("sort 3 1 2", [1, 2, 3]),
    # Scientific notation.
    ("sum 1e3 2e3", [1000.0, 2000.0]),
    ("sum 1e3", [1000.0]),
    ("sum 2.5e2 1", [250.0, 1]),
    ("max 1e2 5e1", [100.0, 50.0]),
]


def _listed_operands(out):
    """Last bracketed group, which is the operand list (the tag is first)."""
    m = re.findall(r"\[([^\]]*)\]", out)
    if not m:
        return None
    body = m[-1]
    if not re.search(r"-?\d", body):
        return None
    vals = []
    for tok in body.split(","):
        tok = tok.strip().strip("'\"")
        try:
            vals.append(float(tok) if "." in tok else int(tok))
        except ValueError:
            return None
    return vals


def _main() -> int:
    probe_health = True

    # --- health: oracles must agree with each other ---------------------
    ok, bad = _oracle_ok([c[0] for c in MEDIAN_CASES])
    if not ok:
        print(f"PROBE-BUG the two median derivations disagree on {bad}; "
              f"the probe's own expectation is unreliable, so the system "
              f"is NOT being scored")
        return 2

    # --- health: both parities must be present -------------------------
    fractional = [c for c in MEDIAN_CASES if "." in c[1]]
    integral = [c for c in MEDIAN_CASES if "." not in c[1]]
    if not fractional:
        print("PROBE-BUG no FRACTIONAL median case; a floor-dividing "
              "implementation would pass this battery")
        return 2
    if not integral:
        print("PROBE-BUG no INTEGRAL median case; the battery cannot tell "
              "a fix from a regression")
        return 2

    # --- metric 1: wrong medians ----------------------------------------
    wrong_median = 0
    for xs, expect in MEDIAN_CASES:
        got = S.median_n(list(xs))
        want = true_median(xs)
        if got is None:
            print(f"  DECLINED median{xs}")
            continue
        ok_case = (Fraction(got) == want)
        if not ok_case:
            wrong_median += 1
        print(f"  {'ok  ' if ok_case else 'WRONG'} median{str(xs):20s} "
              f"got={got!r:8s} want={float(want)}")

    # --- serving path must agree with the primitive --------------------
    serving_wrong = 0
    for xs, expect in MEDIAN_CASES:
        out = str(N.run_query("median " + " ".join(str(x) for x in xs)))
        if DECLINE.search(out):
            continue
        m = re.search(r"=\s*(-?[\d.]+)", out)
        if not m:
            continue
        try:
            got = Fraction(m.group(1))
        except (ValueError, ZeroDivisionError):
            continue
        want = true_median(xs)
        if got != want:
            serving_wrong += 1
            print(f"  WRONG serving median{str(xs):14s} -> {out[:44]}")

    # --- metric 2: mangled numbers -------------------------------------
    mangled = 0
    parsed_ok = 0
    for q, expected in NUMBER_CASES:
        out = str(N.run_query(q))
        if DECLINE.search(out):
            print(f"  DECLINED {q[:22]:24s}")
            continue
        reported = _listed_operands(out)
        if reported is None:
            print(f"  ok    {q[:22]:24s} (no list) {out[:36]}")
            continue
        same = len(reported) == len(expected) and all(
            abs(float(a) - float(b)) < 1e-9
            for a, b in zip(reported, expected))
        if same:
            parsed_ok += 1
        else:
            mangled += 1
        print(f"  {'ok  ' if same else 'MANGLE'} {q[:22]:24s} "
              f"reported={reported} wrote={expected}")

    # --- health: the positives must fire --------------------------------
    if parsed_ok < 3:
        print(f"PROBE-BUG only {parsed_ok} number case(s) parsed correctly; "
              f"the battery cannot distinguish a real result from a "
              f"system that refuses everything")
        probe_health = False
    if len(NUMBER_CASES) < 6:
        print(f"PROBE-BUG only {len(NUMBER_CASES)} number cases; minimum 6")
        probe_health = False
    if not any("e" in q for q, _ in NUMBER_CASES):
        print("PROBE-BUG no exponent case; the exponent defect would be "
              "invisible")
        probe_health = False

    print()
    print(f"median_cases      {len(MEDIAN_CASES)} "
          f"({len(fractional)} fractional, {len(integral)} integral)")
    print(f"wrong_median      {wrong_median}   (library median_n)")
    print(f"serving_wrong     {serving_wrong}   (serving path disagrees)")
    print(f"number_cases      {len(NUMBER_CASES)}")
    print(f"mangled_number    {mangled}   (operand list differs from the input)")
    print(f"parsed_ok         {parsed_ok}")
    print(f"probe_health      {probe_health}")

    ok_all = probe_health and not wrong_median and not serving_wrong \
        and not mangled
    print()
    print("PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(_main())
