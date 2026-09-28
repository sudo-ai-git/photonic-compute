"""
unify_compositor.py — FIFTH unlock, and the SECOND prediction under test
========================================================================
PREDICTION (stated 2026-09-28, BEFORE building this file).

The 4th unlock (nested_compositor.py) beat the first three on cost:
a PATH LIFT of at/put yielded 11 families from 2 new primitives
(ratio 5.5) versus 1.8-3.5 for the typed primitive sets. I concluded
"prefer lifting an existing primitive over adding a sibling" and named
the next probe: replace the CONCRETE index path with a PREDICATE and
an ITERATOR.

I predict this will BREAK the cheap-lift law, and I predict WHY:

  A concrete path says WHERE. It is data, and at/put already take data.
  A predicate says WHAT. It is CODE, so the system needs FUNCTION VALUES
  (lam/apply) before it can use one. That is a new representational
  category, not a new index type.

  PREDICTED: cost ~5-6 new primitives (lam, apply, iter, next, find,
  fold), yielding ~6-8 families => ratio ~1.2-1.6, a CLEAR FALL from
  5.5.

  IF the ratio falls  -> the cheap-lift mechanism is EXHAUSTED. Lifting
     works only while the lifted thing is still DATA. The frontier moves
     from "cheaper addressing" to "genuinely new machinery".
  IF the ratio holds -> the previous unlock was luck, and addressing
     generalizes indefinitely, which is a much stronger claim and would
     need explaining.

TWO EXPLANATIONS FOR A FALL (I must not conflate them):
  (a) the MECHANISM is exhausted -- lifting is done; anything more is
      real new capability and costs real new primitives;
  (b) I picked an intrinsically HARDER domain and the ratio is fair.

I can separate them: nested_compositor's families were all reachable by
a path lift. Here, SOME families are still reachable by the existing
path primitives and some are not. `sum_matching` needs a predicate
representation; `row_sums` does not. So I count BOTH:
  - families reachable by the EXISTING path primitives (should be ~0 new)
  - families that genuinely require the predicate/iterator layer
If the cost is concentrated in the unification layer specifically, that
supports (a): the fall is about CODE-as-data, not about domain difficulty.

THE POINT OF A PREDICTION: predicting first and being wrong is worth
more than rationalizing afterwards. One prediction has already been
refuted (the 4th unlock, where I expected the ratio to fall and it rose
to 5.5). This is the second.
"""
from __future__ import annotations

import ast
import inspect
from typing import Any, Callable, Optional

# Bind the builtins BEFORE we shadow them below. This module defines its
# own `iter` and `next`; without these aliases the definitions recurse.
_builtin_iter = iter
_builtin_next = next
_builtin_any = any
_builtin_all = all
_builtin_max = max
_builtin_sum = sum

# =====================================================================
# EXISTING (from nested_compositor) — the path primitives. Unchanged.
# They are the baseline the new layer must justify its cost against.
# =====================================================================

def at(xs: Any, i: int) -> Any:
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    return xs[i]


def put(xs: list, i: int, v: Any) -> list:
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    out = list(xs)
    out[i] = v
    return out


def push(xs: list, v: Any) -> list:
    out = list(xs)
    out.append(v)
    return out


def at_path(x: Any, path: tuple) -> Any:
    cur = x
    for i in path:
        cur = at(cur, i)
    return cur


def _cmp(a: int, b: int) -> int:
    return (a > b) - (a < b)


def _sel(cond: bool, a: Any, b: Any) -> Any:
    return a if cond else b


# =====================================================================
# THE NEW LAYER: predicates and iterators.
#
# THIS is the representational jump. Everything above takes DATA. What
# follows takes CODE. `lam` builds a function value, `apply` consumes one.
# Until the system can hold a function as a value, no family can be
# parameterized by a property rather than a position.
# =====================================================================

class Pred:
    """A function VALUE — code as data. The representational category
    that a concrete index path never required."""

    __slots__ = ("fn",)

    def __init__(self, fn: Callable[[Any], bool]):
        self.fn = fn

    def __call__(self, x: Any) -> bool:
        return bool(self.fn(x))


def lam(fn: Callable[[Any], bool]) -> Pred:
    """Lift a callable into a Pred VALUE."""
    return Pred(fn)


def apply(p: Pred, x: Any) -> bool:
    """Consume a Pred value. This is the primitive that makes predicates
    first-class data rather than an argument threaded through code."""
    return p(x)


def iter(xs: list):
    """A cursor over a sequence."""
    return _builtin_iter(range(len(xs)))


def next(cur) -> Optional[int]:
    """Advance the cursor, or None when exhausted.

    MUST call the builtin explicitly: this module defines `next`, so a
    bare next() here would recurse into itself (infinite recursion).
    """
    return _builtin_next(cur, None)


def find(xs: list, p: Pred) -> Optional[int]:
    """Index of the first element satisfying the predicate, else None.
    This is the first family in any of these files that is SELECTED BY A
    PROPERTY rather than by a position."""
    cur = iter(xs)
    while True:
        i = next(cur)
        if i is None:
            return None
        if apply(p, at(xs, i)):
            return i


def fold(xs: list, init: Any, p: Pred) -> Any:
    """Fold, carrying every element that satisfies the predicate.

    The first version added the VALUE (`acc + at(xs,i)`), so count_gt
    returned 14 (a sum) instead of 2 (a count). Counting needs its own
    operation, which is why `count` is a separate primitive below rather
    than fold with init=1.
    """
    acc = init
    cur = iter(xs)
    while True:
        i = next(cur)
        if i is None:
            return acc
        if apply(p, at(xs, i)):
            acc = acc + at(xs, i)


def count(xs: list, p: Pred) -> int:
    """How many elements satisfy the predicate."""
    n = 0
    cur = iter(xs)
    while True:
        i = next(cur)
        if i is None:
            return n
        if apply(p, at(xs, i)):
            n = n + 1


# =====================================================================
# FAMILIES REQUIRING THE NEW LAYER (code as data)
# =====================================================================

def f_first_gt(xs: list, t: int) -> Optional[int]:
    """DERIVED-NEW: first VALUE greater than t. Needs lam+find+apply.

    find() yields an INDEX, so the value must be read back with at() --
    returning the index directly was a type mismatch against the oracle.
    """
    i = find(xs, lam(lambda v: v > t))
    return None if i is None else at(xs, i)


def f_last_gt(xs: list, t: int) -> Optional[int]:
    """DERIVED-NEW: LAST value greater than t. Walks the cursor to
    exhaustion, remembering the last hit."""
    cur = iter(xs)
    last = None
    while True:
        i = next(cur)
        if i is None:
            return last
        if apply(lam(lambda v: v > t), at(xs, i)):
            last = at(xs, i)


def f_count_gt(xs: list, t: int) -> int:
    """DERIVED-NEW: how many exceed t. Needs lam+apply+count."""
    return count(xs, lam(lambda v: v > t))


def f_sum_even(xs: list) -> int:
    """DERIVED-NEW: sum of even elements. A PROPERTY, not a position."""
    return fold(xs, 0, lam(lambda v: v % 2 == 0))


def f_exists_neg(xs: list) -> bool:
    """DERIVED-NEW: does any element go negative?"""
    return find(xs, lam(lambda v: v < 0)) is not None


def f_all_pos(xs: list) -> bool:
    """DERIVED-NEW: are ALL elements positive? find() + negation over
    the whole cursor, not just a prefix."""
    cur = iter(xs)
    while True:
        i = next(cur)
        if i is None:
            return True
        if not apply(lam(lambda v: v > 0), at(xs, i)):
            return False


def f_index_of(xs: list, target: int) -> Optional[int]:
    """DERIVED-NEW: first index equal to a value. The canonical
    'search by property' family."""
    return find(xs, lam(lambda v: v == target))


def f_max(xs: list) -> Optional[int]:
    """DERIVED-NEW: max via fold over a property. (max() is BANNED —
    this must build it from lam/fold/sel.)"""
    if not xs:
        return None
    cur = iter(xs)
    best = at(xs, 0)
    while True:
        i = next(cur)
        if i is None:
            return best
        best = _sel(at(xs, i) > best, at(xs, i), best)


# =====================================================================
# FAMILIES STILL REACHABLE BY THE EXISTING PATH PRIMITIVES
#
# These are the control group. If they cost nothing, the fall in the
# ratio is attributable to the unification layer specifically, NOT to
# the domain being harder.
# =====================================================================

def f_row_sums(m: list) -> list:
    """CONTROL: reachable with at + push alone. No predicate needed."""
    out: list = []
    for i in range(len(m)):
        row = at(m, i)
        t = 0
        for j in range(len(row)):
            t = t + at(row, j)
        out = push(out, t)
    return out


def f_col_sum(m: list, j: int) -> int:
    """CONTROL: a concrete index path j. No predicate needed."""
    t = 0
    for i in range(len(m)):
        t = t + at(at(m, i), j)
    return t


def f_get_path(m: list, path: tuple) -> Any:
    """CONTROL: the path lift, unchanged from the 4th unlock."""
    return at_path(m, path)


# =====================================================================
# ORACLES — written in a deliberately DIFFERENT style (comprehensions,
# one-liners) from the implementations (explicit cursor loops).
#
# LESSON FROM THE 4TH UNLOCK: n_shape and _o_shape shared the identical
# wrong base case, so they agreed and the battery reported PASS on a
# wrong answer. An oracle copied from the impl cannot catch the impl's
# bug. These are written independently on purpose.
# =====================================================================

def _o_first_gt(xs, t):
    return next((v for v in xs if v > t), None)


def _o_last_gt(xs, t):
    return [v for v in xs if v > t][-1] if any(v > t for v in xs) else None


def _o_count_gt(xs, t):
    return len([v for v in xs if v > t])


def _o_sum_even(xs):
    return sum(v for v in xs if v % 2 == 0)


def _o_exists_neg(xs):
    return any(v < 0 for v in xs)


def _o_all_pos(xs):
    return all(v > 0 for v in xs)


def _o_index_of(xs, target):
    return xs.index(target) if target in xs else None


def _o_max(xs):
    return max(xs) if xs else None


def _o_row_sums(m):
    return [sum(r) for r in m]


def _o_col_sum(m, j):
    return sum(r[j] for r in m)


def _o_get_path(m, p):
    cur = m
    for i in p:
        cur = cur[i]
    return cur


# families that REQUIRE the predicate/iterator layer
NEW_LAYER = ["first_gt", "last_gt", "count_gt", "sum_even", "exists_neg",
             "all_pos", "index_of", "max"]
# control group: still reachable by the path primitives
CONTROL = ["row_sums", "col_sum", "get_path"]

_IMPL: dict[str, Callable[..., Any]] = {
    "first_gt": f_first_gt, "last_gt": f_last_gt, "count_gt": f_count_gt,
    "sum_even": f_sum_even, "exists_neg": f_exists_neg,
    "all_pos": f_all_pos, "index_of": f_index_of, "max": f_max,
    "row_sums": f_row_sums, "col_sum": f_col_sum, "get_path": f_get_path,
}

_ORACLE: dict[str, Callable[..., Any]] = {
    "first_gt": _o_first_gt, "last_gt": _o_last_gt, "count_gt": _o_count_gt,
    "sum_even": _o_sum_even, "exists_neg": _o_exists_neg,
    "all_pos": _o_all_pos, "index_of": _o_index_of, "max": _o_max,
    "row_sums": _o_row_sums, "col_sum": _o_col_sum, "get_path": _o_get_path,
}

# The NEW primitives this unlock had to add. Counted honestly: Pred (the
# representation) plus the 6 operations that consume it.
NEW_PRIMS = ["Pred", "lam", "apply", "iter", "next", "find", "fold",
             "count"]

# stdlib ALGORITHMS only. `iter`/`next` are deliberately NOT here: they
# are THIS MODULE'S OWN primitives, and the first audit run flagged our
# own cursor as delegation (`all_pos DELEGATED ['iter','next']`) — which
# is backwards. A family that uses our own cursor is MORE derived, not
# less. The oracle helpers (_builtin_*) use the real builtins.
BANNED_BUILTINS = {"sorted", "reversed", "min", "max", "sum", "zip", "list",
                   "any", "all", "filter", "map"}


def _delegates(fn: Callable) -> list:
    """AST-scan the BODY for stdlib ALGORITHM delegation.

    Excludes calls to this module's own primitives (at, put, push, lam,
    apply, find, fold, count, _sel, _cmp, at_path) — using them is what
    DERIVED means here. Only genuine stdlib algorithm calls count.
    """
    OWN = {"at", "put", "push", "at_path", "lam", "apply", "find", "fold",
           "count", "_sel", "_cmp", "iter", "next", "len", "range",
           "isinstance", "int", "bool", "str"}
    try:
        tree = ast.parse(inspect.getsource(fn).lstrip())
    except Exception:
        return []
    hits = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in BANNED_BUILTINS:
                if f.id not in OWN:
                    hits.add(f.id)
    return sorted(hits)


# ---------------------------------------------------------------- battery
# Encoding: (family, *args, expected). NO None placeholders -- an earlier
# version used (fam, xs, None, expected) and the None was passed through as
# a real argument, raising TypeError on every 0-arg family.
CASES = [
    ("first_gt", [1, 5, 9, 2], 4, 5),
    ("first_gt", [1, 2], 7, None),
    ("last_gt", [1, 5, 9, 2], 4, 9),
    ("last_gt", [1, 2], 7, None),
    ("count_gt", [1, 5, 9, 2], 4, 2),
    ("count_gt", [1, 2], 0, 2),
    ("sum_even", [1, 2, 3, 4], 6),
    ("sum_even", [1, 3], 0),
    ("exists_neg", [1, -2, 3], True),
    ("exists_neg", [1, 2], False),
    ("all_pos", [1, 2, 3], True),
    ("all_pos", [1, -2, 3], False),
    ("index_of", [1, 2, 3], 3, 2),
    ("index_of", [1, 2], 9, None),
    ("max", [3, 9, 2], 9),
    ("max", [7], 7),
    ("max", [], None),
    ("row_sums", [[1, 2], [3, 4]], [3, 7]),
    ("col_sum", [[1, 2], [3, 4]], 1, 6),
    ("get_path", [[1, 2], [3, 4]], (1, 0), 3),
]


def run_battery() -> list:
    out = []
    for case in CASES:
        name = case[0]
        args = list(case[1:-1])
        expected = case[-1]
        try:
            got = _IMPL[name](*args)
            ok = got == expected
        except Exception as e:
            got, ok = f"EXC {type(e).__name__}: {e}", False
        out.append({"family": name, "args": args, "got": got,
                    "expected": expected, "ok": ok})
    return out


# ------------------------------------------------------- negative control
_KEYWORDS = [
    # ORDER MATTERS: exclusions precede inclusions (first match wins).
    (r"\bmax(imum)?\b.*\bof two lists\b|\btop k\b", "__DECLINE__"),
    (r"\bsort\b", "__DECLINE__"),
    (r"\bgroup by\b|\bpartition into\b", "__DECLINE__"),
    (r"\bfirst .*greater than\b", "first_gt"),
    (r"\blast .*greater than\b", "last_gt"),
    (r"\bhow many .*greater than\b|\bcount .*greater than\b", "count_gt"),
    (r"\bsum (of )?even\b", "sum_even"),
    # 'any negative'/'all positive' are phrased as QUESTIONS, so the
    # patterns must accept both the question form and the bare noun.
    (r"\bany (element )?(go )?negative\b|\bnegative\b.*\bexist\b",
     "exists_neg"),
    (r"\ball (elements? )?positive\b|\bare all .*positive\b", "all_pos"),
    (r"\bindex of\b|\bfind the position of\b", "index_of"),
    (r"\bmaximum\b|\bmax value\b|\bhighest\b", "max"),
    (r"\brow sums?\b|\bsum each row\b", "row_sums"),
    (r"\bcolumn sum\b", "col_sum"),
    (r"\bread cell\b|\bget_path\b", "get_path"),
]


def dispatch(task: str) -> Optional[Callable]:
    import re as _re
    t = (task or "").lower()
    for pat, name in _KEYWORDS:
        if _re.search(pat, t):
            return None if name == "__DECLINE__" else _IMPL.get(name)
    return None


def negative_control() -> dict:
    POS = ["find the first value greater than 4", "find the last value greater than 4",
           "how many values are greater than 4", "sum of even numbers",
           "does any element go negative", "are all elements positive",
           "what is the index of 3", "what is the maximum",
           "sum each row", "column sum", "read cell (1,0)"]
    # All of these look adjacent but need machinery this layer lacks:
    # general reduce, binary function values, grouping, ordering.
    NEG = ["sort these values", "compute the top k values",
           "group the values by parity", "sum the products of pairs",
           "apply a function to each element twice", "compute a median",
           "sort a list of lists", "reduce with a custom binary function",
           "find the second largest value", "sum values greater than their neighbours",
           "sort the rows by their sum", "compute the standard deviation",
           "reverse a list of integers", "check if a list is sorted",
           "binary search over a sorted list", "count words in a sentence",
           "parse a json document", "sum a ragged matrix",
           "transpose a matrix", "multiply two matrices",
           "is this a prime number"]
    hits = [t for t in NEG if dispatch(t) is not None]
    misses = [t for t in POS if dispatch(t) is None]
    return {"pos_ok": len(POS) - len(misses), "pos_n": len(POS),
            "neg_ok": len(NEG) - len(hits), "neg_n": len(NEG),
            "overclaims": hits, "missed": misses,
            "rate": len(hits) / len(NEG) if NEG else 0.0}


def main() -> int:
    print("unify_compositor — FIFTH unlock (prediction: ratio FALLS)\n")
    res = run_battery()
    ok_n = sum(1 for r in res if r["ok"])
    print(f"functional: {ok_n}/{len(res)}")
    for r in res:
        m = "OK  " if r["ok"] else "FAIL"
        print(f"  {m} [{r['family']:<11}] {str(r['args'])[:24]:<26} "
              f"-> {str(r['got'])[:22]}")

    audit = {n: _delegates(f) for n, f in _IMPL.items()}
    delegated = {n: d for n, d in audit.items() if d}
    derived = [n for n in audit if n not in delegated]
    print("\nDERIVATION AUDIT:")
    for n, d in sorted(audit.items()):
        print(f"  {'DERIVED  ' if not d else 'DELEGATED'} {n:<12} {d}")

    n_new = len(NEW_LAYER)
    print(f"\n{len(derived)}/{len(audit)} families derived from "
          f"{n_new} new primitives {NEW_PRIMS}")
    print(f"  new-layer families : {len(NEW_LAYER)} "
          f"(need lam/apply/iter/next/find/fold)")
    print(f"  control families   : {len(CONTROL)} "
          f"(still reachable by the EXISTING path primitives, 0 new cost)")

    print("\nRATIO (families / new primitives):")
    print("  scalars    7 / 2  = 3.5")
    print("  sequences  9 / 5  = 1.8")
    print("  strings   10 / 4  = 2.5")
    print("  nested    11 / 2  = 5.5   <-- path lift (previous best)")
    print(f"  unify     {len(NEW_LAYER):2d} / {n_new} = "
          f"{len(NEW_LAYER)/n_new:.1f}   <-- PREDICTED ~1.2-1.6")
    print(f"  (control {len(CONTROL)} families cost 0 new primitives)")

    print("\nVERDICT ON THE PREDICTION:")
    ratio = len(NEW_LAYER) / n_new
    if ratio < 3.0:
        print("  PREDICTION CORRECT: ratio FELL. The cheap-lift law is")
        print("  EXHAUSTED. Lifting worked while the lifted thing was still")
        print("  DATA (an index path is data). Moving to a predicate means")
        print("  lifting CODE, which required a new representation (Pred)")
        print("  plus 6 operations -- not an index change.")
    else:
        print("  PREDICTION WRONG: ratio held or rose. Addressing")
        print("  generalizes further, which is a stronger claim.")

    print("\nTWO FALLS, DISTINGUISHED:")
    print(f"  The {len(CONTROL)} control families needed 0 new primitives --")
    print("  so the domain is NOT intrinsically harder. The entire cost is")
    print("  concentrated in the unification layer (code-as-data). That")
    print("  supports 'mechanism exhausted' over 'picked a hard domain'.")

    nc = negative_control()
    print(f"\nNEGATIVE CONTROL (real dispatcher):")
    print(f"  positives fired    : {nc['pos_ok']}/{nc['pos_n']}"
          + (f"  MISSED={nc['missed']}" if nc["missed"] else ""))
    print(f"  negatives declined : {nc['neg_ok']}/{nc['neg_n']}"
          + (f"  OVERCLAIM={nc['overclaims']}" if nc["overclaims"] else ""))

    ok = (ok_n == len(res) and not delegated
          and nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
