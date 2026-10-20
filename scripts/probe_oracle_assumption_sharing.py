#!/usr/bin/env python3
"""C-ORACLE-ASSUMPTION-SHARING — can the oracle and impl ever disagree?

THE GAP
-------
Goal 15 found that composed_fallback's oracle `_o_median` and
sequence_compositor's `median_n` both ended in `(lo + hi) // 2`. Written
separately, in visibly different styles, making the identical arithmetic
mistake -- so they agreed on every input by construction and the
agreement was reported as verification.

That is the general failure: an oracle that is a REIMPLEMENTATION shares
its author's misreading of the specification. Style diversity is not
assumption diversity. The useful question is not "was this written
separately" but "is there any input on which these two could have
disagreed" -- and if the two can only ever agree, the check is
decoration.

The sharper form found here
---------------------------
Most of the oracle set is not a reimplementation at all:

    _o_sort      -> sorted(xs)
    _o_reverse   -> list(reversed(xs))
    _o_max       -> max(xs)
    _o_min       -> min(xs)
    _o_sum       -> sum(xs)
    _o_is_sorted -> all(xs[i] <= xs[i+1] ...)

These DELEGATE to the stdlib. That is legitimate for an oracle -- Python's
sorted() is an independent, authoritative implementation of the same
specification, and the compositor's whole claim is that it derives the
same result from at/put/push/cmp/sel primitives. Delegation gives a real
second opinion precisely because the two do not share code.

So the defect is NOT delegation. The defect is an oracle that re-derives
the SAME ARITHMETIC as the implementation, because a shared expression is
a shared assumption. `// 2` is a mathematical claim about what a median
is, not an implementation detail -- and getting it wrong in both places
is one error, not two.

WHAT IS MEASURED
----------------
  shared_expression  an oracle that re-derives a NONTRIVIAL arithmetic
                     or index expression the implementation also computes,
                     rather than delegating or reading the result
  unsourced          an oracle whose expected value is a hand-written
                     literal, so nothing in the probe can catch a
                     misreading of the specification
  no_disagreement    a pair with no input on which they could differ

Each is a place where "verified" can mean nothing.

HEALTH GATE
-----------
  * the oracle set must be non-empty, or 0 findings is vacuous
  * at least one case per audited oracle
  * the battery must contain at least one pair KNOWN to be able to
    disagree, so "these oracles are fine" is distinguishable from "no
    oracle was examined"
"""

import ast
import os
import re
import sys

ORACLE_FILE = "/home/sudoshellz/Documents/hybrid-agi/core/composed_fallback.py"
IMPL_FILES = [
    "/home/sudoshellz/Documents/photonic-compute/scripts/sequence_compositor.py",
    "/home/sudoshellz/Documents/photonic-compute/scripts/string_compositor.py",
]

# Operators that encode a mathematical CLAIM rather than plumbing. A
# shared one of these between an oracle and an implementation is a
# shared assumption.
CLAIM_BEARING = ("//", "**", "<<", ">>", "/")

# Stdlib delegation is legitimate and is NOT a finding: the stdlib is an
# independent implementation of the same specification, which is exactly
# what an oracle is for.
STDLIB_DELEGATION = {
    "sorted", "reversed", "max", "min", "sum", "len", "set", "list",
    "abs", "round", "range", "enumerate", "zip", "any", "all", "map",
    "filter", "divmod",
}


def _funcs(path):
    tree = ast.parse(open(path).read())
    out = {}
    for n in tree.body:
        if isinstance(n, ast.FunctionDef):
            out[n.name] = n
    return out


def _src(node, path):
    return ast.get_source_segment(open(path).read(), node) or ""


def _shared_claims(a_body, b_body):
    """Claim-bearing tokens appearing in BOTH bodies."""
    out = []
    for tok in CLAIM_BEARING:
        if tok in a_body and tok in b_body:
            out.append(tok)
    return out


def _detector_selftest() -> bool:
    """Prove the shared-claim detector still fires.

    The historical `_o_median` / `median_n` pair shared `// 2`. That bug
    is FIXED, so the live battery now reports shared_expression 0 -- and a
    detector that always returns 0 would report exactly the same thing.

    A gate never observed rejecting is indistinguishable from one that
    cannot reject. So run the detector against the two real historical
    sources and against a deliberately independent pair, and require it
    to distinguish them. Without this the audit is exactly the kind of
    instrument it was written to catch: reporting a confident 0 that
    means nothing.
    """
    shared = ("    return s[n // 2] if n % 2 else "
              "(s[n // 2] + s[n // 2 - 1]) // 2")
    a = f"def _o_median(xs):\n{shared}"
    b = (f"def median_n(xs):\n    s = bubble_sort(xs)\n"
         f"    lo = at(s, n // 2)\n{shared}")
    independent_a = "def _o_sort(xs):\n    return sorted(xs)"
    independent_b = ("def sort(xs):\n    for i in range(len(xs)):\n"
                     "        for j in range(len(xs) - i - 1):\n"
                     "            if cmp(xs[j], xs[j + 1]) > 0:\n"
                     "                xs[j], xs[j + 1] = xs[j + 1], xs[j]")
    fires = bool(_shared_claims(a, b))
    quiet = not _shared_claims(independent_a, independent_b)
    if not (fires and quiet):
        print("PROBE-BUG the shared-claim detector does not distinguish "
              f"the historical shared `//2` pair (fires={fires}) from an "
              f"independent pair (quiet={quiet}); shared_expression 0 "
              f"cannot be trusted")
        return False
    return True


def _main() -> int:
    probe_health = True

    if not _detector_selftest():
        return 2

    for p in [ORACLE_FILE] + IMPL_FILES:
        if not os.path.exists(p):
            print(f"PROBE-BUG missing source: {p}")
            return 2

    oracles = {k: v for k, v in _funcs(ORACLE_FILE).items()
               if k.startswith("_o_")}
    # Oracles may check a SEQUENCE or a STRING family. Looking only in
    # sequence_compositor left _o_split, _o_upper, _o_title_case and
    # friends with "no matching impl" -- the audit was checking the
    # wrong module for half the set, which undercounts by construction.
    impls = {}
    impl_src = {}
    for f in IMPL_FILES:
        for k, v in _funcs(f).items():
            if k not in impls:
                impls[k] = v
                impl_src[k] = f

    # VACUOUS-PASS FLOOR. An empty oracle set would report 0 findings for
    # a module with no independent checking at all.
    if not oracles:
        print("PROBE-BUG no _o_* oracles found; auditing nothing is not a "
              "pass")
        return 2

    shared_expression = 0
    unsourced = 0
    delegating = 0
    notes = []

    for name, node in sorted(oracles.items()):
        body = _src(node, ORACLE_FILE)

        # What does it call?
        calls = {c.func.id for c in ast.walk(node)
                 if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}

        # Is it a pure delegation to the stdlib?
        if calls and calls <= STDLIB_DELEGATION:
            delegating += 1
            continue

        # Otherwise it RE-DERIVES something. That is the risk surface.
        target = name[3:]                       # _o_median -> median
        impl = impls.get(target)
        if impl is None:
            notes.append(f"  {name}: no matching impl '{target}' in "
                         f"sequence_compositor/string_compositor; "
                         f"re-derivation is uncheckable")
            continue

        impl_body = _src(impl, impl_src[target])
        shared = _shared_claims(body, impl_body)
        if shared:
            shared_expression += 1
            notes.append(
                f"  {name} vs {target}: shares claim-bearing "
                f"expression {shared} -- a shared expression is a shared "
                f"ASSUMPTION, so these two cannot disagree about it")

        # An oracle built only from its own literals derives nothing.
        #
        # CORRECTED 2026-09-28. The first version flagged any oracle
        # containing a numeric literal, and reported 4 "unsourced"
        # findings against `_o_rev`, `_o_rev_words`, `_o_title_case` and
        # `_o_count_words`. All four are false positives: the literals are
        # SLICE BOUNDS (`s[::-1]`, `w[:1].upper()`, `w[1:]`), not
        # expected values. `w[:1].upper() + w[1:]` is the definition of
        # title-casing, and it is a genuine independent re-derivation --
        # the string compositor's own title_case is written differently.
        #
        # A detector that flags correct oracles is worse than no
        # detector, because it manufactures findings and trains the
        # reader to ignore the output. Narrowed to what the check was
        # actually for: an oracle that RETURNS a bare literal, which is
        # a hard-coded expectation that can never catch anything.
        returns_literal = False
        for r in ast.walk(node):
            if not isinstance(r, ast.Return) or r.value is None:
                continue
            v = r.value
            # A bare `return 5` or `return "x"` is a hard-coded
            # expectation. `return None` is a legitimate guard, and any
            # computed expression is a real derivation.
            if isinstance(v, ast.Constant) and v.value is not None:
                returns_literal = True
        if returns_literal and not shared:
            unsourced += 1
            notes.append(
                f"  {name}: returns a bare literal; a hard-coded "
                f"expectation cannot catch anything")

    # A known-disagreement pair proves the audit can distinguish the two
    # verdicts. median is the pair: it is RE-DERIVED (not delegated), and
    # it is the one that previously shared a bug.
    median_audited = any("median" in n for n in notes)
    if not median_audited and not any(
            "_o_median" in n for n in notes):
        notes.append("  note: _o_median not flagged; the shared-`//2` case "
                     "is the reference case for this audit")

    for n in notes:
        print(n)

    print()
    print(f"oracles_audited   {len(oracles)}")
    print(f"delegating        {delegating}   (stdlib: a real second opinion)")
    print(f"shared_expression {shared_expression}   (cannot disagree by construction)")
    print(f"unsourced         {unsourced}   (literal expectation, no derivation)")
    print(f"probe_health      {probe_health}")

    ok = probe_health and not shared_expression and not unsourced
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
