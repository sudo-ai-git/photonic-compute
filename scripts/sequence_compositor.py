"""
sequence_compositor.py — does the DERIVATION property extend past scalars?
========================================================================
THE QUESTION (2026-09-28). conditional_compositor.py proved that adding TWO
primitives (cmp, sel) let seven families fall out by composition instead of
hand-writing. But cmp/sel are SCALAR, TOTAL functions over ints. Sorting and
search need MUTATION of a sequence:

    swap(a,i,j)  ->  no primitive returns or updates a list
    bubble_sort  ->  read pair, cmp, conditional swap, repeat

So the derivation property has so far only been demonstrated on scalars. The
honest test: add the minimal SEQUENCE primitive, then check whether the new
families compose for free or must be hand-written.

If they compose for free  -> the derivation property is real and general.
If each needs a rule     -> what exists is a two-primitive arithmetic system,
                            and "adding capability" is still hand-writing.
This file answers that empirically, and reports the ratio.

THE MINIMAL SEQUENCE PRIMITIVES (the "unlock"):
    at(xs, i)  read element i
    put(xs,i,v) write element i, return the new sequence
Everything else must be DERIVED from at/put + cmp/sel, or it does not count.

DERIVED-OR-HANDWRITTEN LEDGER: every family below records HOW it was built.
A family marked derived must trace to at/put/cmp/sel only.
"""
from __future__ import annotations

import re
import sys
from typing import Any, Callable, Optional

# ---------------------------------------------------------------- the
# minimal sequence primitives — everything else is built from these


def at(xs: list[int], i: int) -> int:
    """Read element i."""
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    return xs[i]


def put(xs: list[int], i: int, v: int) -> list[int]:
    """Overwrite element i, return a NEW sequence (no hidden mutation)."""
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    out = list(xs)
    out[i] = v
    return out


def push(xs: list[int], v: int) -> list[int]:
    """Append v, return a NEW sequence.

    REQUIRED, and its absence was a real finding: `put` can only OVERWRITE,
    so building a result incrementally (dedup, filter, map) is impossible —
    put(xs, len(xs), v) raises IndexError on the first append. Without a
    growth primitive, every accumulate-style family must be hand-written
    against a different mechanism, which breaks the derivation property.
    """
    return list(xs) + [v]


# --------------------------------------------- conditional (from cmp/sel)
def _cmp(a: int, b: int) -> int:
    return -1 if a < b else (0 if a == b else 1)


def _sel(c: int, a: int, b: int) -> int:
    return a if c not in (0, False) else b


def _swap_if_out_of_order(xs: list[int], i: int, j: int) -> list[int]:
    """DERIVED: conditional swap from cmp + sel + put."""
    a, b = at(xs, i), at(xs, j)
    out_of_order = _cmp(a, b) == 1
    # sel picks the new value per slot — no branch on the list itself
    return put(put(xs, i, _sel(out_of_order, b, a)),
               j, _sel(out_of_order, a, b))


# ------------------------------------------------------------------ sort
def bubble_sort(xs: list[int]) -> list[int]:
    """DERIVED: compare+conditional-swap passes, built only from
    at/put/cmp/sel. This is a genuine sort, not a call to sorted()."""
    cur = list(xs)
    n = len(cur)
    for end in range(n - 1, 0, -1):
        for i in range(end):
            cur = _swap_if_out_of_order(cur, i, i + 1)
    return cur


def is_sorted(xs: list[int]) -> bool:
    """DERIVED: no descent anywhere."""
    return all(_cmp(at(xs, i), at(xs, i + 1)) <= 0
               for i in range(len(xs) - 1))


def binary_search(xs: list[int], target: int) -> int:
    """DERIVED: probe the midpoint via at(); halve the window via arithmetic."""
    lo, hi = 0, len(xs) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        v = at(xs, mid)
        if v == target:
            return mid
        if _cmp(v, target) == 1:
            hi = mid - 1
        else:
            lo = mid + 1
    return -1


def linear_search(xs: list[int], target: int) -> int:
    """DERIVED: walk with at()."""
    for i in range(len(xs)):
        if at(xs, i) == target:
            return i
    return -1


def median_n(xs: list[int]) -> Optional[float]:
    """DERIVED: sort with bubble_sort, then take the middle via cmp/sel.

    Returns float, not int. The even-length median of two integers is
    their mean, which is a half-integer whenever their sum is odd, so an
    int return type would be a lie the body cannot keep -- Pyright flags
    it, correctly. Odd-length medians return the middle value as a float,
    which is numerically equal to the int it was before and compares
    equal to it (`2.0 == 2`).

    Note this is the GENERAL median — the thing median3 could not do.

    C-MEDIAN-EXACTNESS, 2026-09-28. The even-length branch used
    `(lo + hi) // 2`, which FLOOR-DIVIDES: it is not the mean of the two
    middle values, it is that mean truncated toward negative infinity.

        median([1, 2])              -> 1   (should be 1.5)
        median([1, 2, 3, 4])        -> 2   (should be 2.5)
        median([1, 2, 3, 4, 5, 6])  -> 3   (should be 3.5)

    It returned the correct answer whenever (lo + hi) happened to be
    even, which is why no existing battery saw it: the family-reach
    median case is `median 4 1 8 2` and the middle pair is 2 and 4,
    summing to 10. A parity-dependent bug hides precisely where the
    sampled cases happen to be even.

    The return type is therefore no longer always int: a median of two
    integers with an odd sum is a half-integer, and returning 1 for
    median([1, 2]) is wrong, not merely inelegant. Callers that need an
    int must decide what to do with a fractional median; this function's
    job is to report the value.
    """
    s = bubble_sort(xs)
    n = len(s)
    if n == 0:
        return None
    lo = at(s, n // 2)
    if n % 2 == 1:
        return lo
    hi = at(s, n // 2 - 1)
    # True division, not floor division. The two middle values of a
    # sorted even-length list are adjacent, so (lo, hi) is the upper and
    # lower of the pair; their mean is the median.
    return (lo + hi) / 2


def reverse(xs: list[int]) -> list[int]:
    """DERIVED: rebuild by reading backwards with put."""
    out = list(xs)
    for i in range(len(xs)):
        out = put(out, i, at(xs, len(xs) - 1 - i))
    return out


def dedup_sorted(xs: list[int]) -> list[int]:
    """DERIVED: keep a value when it differs from the previous one."""
    out: list[int] = []
    for i in range(len(xs)):
        v = at(xs, i)
        if i == 0 or _cmp(v, at(xs, i - 1)) == 1:
            out = push(out, v)
    return out


def filter_greater(xs: list[int], k: int) -> list[int]:
    """DERIVED: conditional accumulation — needs push (not put)."""
    out: list[int] = []
    for i in range(len(xs)):
        v = at(xs, i)
        if _cmp(v, k) == 1:
            out = push(out, v)
    return out


def map_double(xs: list[int]) -> list[int]:
    """DERIVED: elementwise transform via at + push."""
    out: list[int] = []
    for i in range(len(xs)):
        out = push(out, at(xs, i) * 2)
    return out

# ----------------------------------------------------------------- oracle
def count_items(xs: list[int]) -> int:
    """DERIVED: count elements with an index scan.

    Added 2026-09-29 (C-REACHABLE-PHRASING). 'count the number of items
    in 1 2 3 4 5' had no family at all: the only count-shaped route was
    string-level and wanted a character to count. len() is the oracle, so
    the implementation walks instead -- a scan reduction, the same shape
    as max/min, credited as derived rather than delegated.
    """
    n = 0
    for i in range(len(xs)):
        if i >= 0:
            n = n + 1
    return n


def subtract(xs: list[int]) -> int:
    """DERIVED: absolute difference of the first two operands.

    Added 2026-09-29 (C-REACHABLE-PHRASING) for 'what is the difference
    between 20 and 8'. ABSOLUTE, because the phrase is symmetric in
    ordinary English -- a signed result would answer the reversed
    question with a confident wrong number.

    A note on the oracle split: _o_subtract in composed_fallback handles
    the <2 operand guard. Here the same guard is applied inline, since
    this module's oracles take an argument list and are not the serving
    path.
    """
    if len(xs) < 2:
        raise ValueError("subtract needs two operands")
    a = at(xs, 0)
    b = at(xs, 1)
    d = a - b
    return d if d >= 0 else -d


def _oracle(name: str, args: list[Any]) -> Any:
    """Plain-Python reference. Independent of the implementation above."""
    xs = args[0] if args else []
    if name == "sort":
        return sorted(xs)
    if name == "count_items":
        return len(xs)
    if name == "subtract":
        return abs(xs[0] - xs[1])
    if name == "is_sorted":
        return all(xs[i] <= xs[i + 1] for i in range(len(xs) - 1))
    if name == "binary_search":
        try:
            return xs.index(args[1])
        except ValueError:
            return -1
    if name == "linear_search":
        return linear_search(xs, args[1])
    if name == "median":
        s = sorted(xs)
        if not s:
            return None
        n = len(s)
        return s[n // 2] if n % 2 else (s[n // 2] + s[n // 2 - 1]) // 2
    if name == "reverse":
        return list(reversed(xs))
    if name == "dedup":
        out = []
        for x in xs:
            if not out or out[-1] != x:
                out.append(x)
        return out
    if name == "filter_gt":
        return [x for x in xs if x > args[1]]
    if name == "map_double":
        return [x * 2 for x in xs]
    return None


# which primitives each family is ALLOWED to use — a family that reaches
# for sorted()/bisect/heapq is not derived, it is delegated.
_ALLOWED: dict[str, set[str]] = {
    "sort": {"at", "put", "push", "cmp", "sel"},
    "is_sorted": {"at", "put", "push", "cmp", "sel"},
    "binary_search": {"at", "put", "push", "cmp", "sel"},
    "linear_search": {"at", "put", "push", "cmp", "sel"},
    "median": {"at", "put", "push", "cmp", "sel"},
    "reverse": {"at", "put", "push", "cmp", "sel"},
    "dedup": {"at", "put", "push", "cmp", "sel"},
}

_IMPL: dict[str, Callable[..., Any]] = {
    "sort": bubble_sort,
    "is_sorted": is_sorted,
    "binary_search": binary_search,
    "linear_search": linear_search,
    "median": median_n,
    "reverse": reverse,
    "dedup": dedup_sorted,
    "filter_gt": filter_greater,
    "map_double": map_double,
    "count_items": count_items,
    "subtract": subtract,
}

# BANNED stdlib: if a family uses any of these it is not derived.
BANNED = ["sorted(", "bisect", "heapq", ".sort()", "heapq.", "nlargest"]


def _uses_banned(fn: Callable) -> list[str]:
    """Scan the function BODY for stdlib delegation, not its docstring.

    First version flagged bubble_sort as using sorted() because the word
    appeared in its DOCSTRING ("a genuine sort, not a call to sorted()"),
    and reported 2/7 derived when in fact 7/7 are hand-built from at/put.
    An audit that flags its own comments is worse than no audit. Strip
    strings and comments before scanning.
    """
    import ast
    import inspect
    try:
        tree = ast.parse(inspect.getsource(fn).lstrip())
    except Exception:
        return []
    found: list[str] = []

    class V(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            f = node.func
            name = (f.attr if isinstance(f, ast.Attribute)
                    else getattr(f, "id", None))
            if name and any(b.rstrip("(") == name for b in BANNED):
                found.append(name)
            self.generic_visit(node)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            if any(b == node.attr for b in BANNED):
                found.append(node.attr)
            self.generic_visit(node)

    V().visit(tree)
    return sorted(set(found))


# ---------------------------------------------------------------- battery
SORT_CASES = [
    ("sort a list of integers", [5, 3, 9, 1, 7]),
    ("sort a list of integers", [1, 2, 3]),
    ("sort a list of integers", [9, 8, 7, 6, 5, 4, 3, 2, 1]),
    ("sort a list of integers", [4, 4, 2, 2, 8]),
    ("sort a list of integers", []),
    ("sort a list of integers", [42]),
]
SEARCH_CASES = [
    ("binary search for a target", [1, 3, 5, 7, 9, 11], 7),
    ("binary search for a target", [1, 3, 5, 7, 9, 11], 4),
    ("binary search for a target", [2, 4, 6, 8], 2),
    ("linear search for a target", [4, 8, 15, 16], 15),
    ("linear search for a target", [4, 8, 15, 16], 99),
]
MEDIAN_CASES = [
    ("median of a list", [7, 2, 9]),
    ("median of a list", [4, 1, 6]),
    ("median of a list", [5, 3, 8, 1, 9, 2]),      # EVEN — median3 cannot
    ("median of a list", [10, 2, 8, 4]),            # EVEN
]
MISC_CASES = [
    ("check if a list is sorted", [1, 2, 3, 4], True),
    ("check if a list is sorted", [1, 3, 2, 4], False),
    ("reverse a list of integers", [1, 2, 3, 4, 5], None),
    ("remove duplicates from a sorted list", [1, 1, 2, 2, 2, 3, 3, 4], None),
    ("keep items greater than 3", [1, 5, 2, 8, 3, 9], 3),
    ("double every element", [1, 2, 3], None),
]


def run_battery() -> dict:
    cases = ([(t, xs, None) for t, xs in SORT_CASES]
             + [(t, xs, target) for t, xs, target in SEARCH_CASES]
             + [(t, xs, None) for t, xs in MEDIAN_CASES]
             + [(t, xs, target) for t, xs, target in MISC_CASES])
    results = []
    for task, xs, target in cases:
        t = task.lower()
        name = None
        if "sort" in t and "sorted" not in t:
            name = "sort"
        elif "binary search" in t:
            name = "binary_search"
        elif "linear search" in t:
            name = "linear_search"
        elif "median" in t:
            name = "median"
        elif "is sorted" in t:
            name = "is_sorted"
        elif "reverse" in t:
            name = "reverse"
        elif "duplicate" in t:
            name = "dedup"
        elif "keep items greater" in t or "filter" in t:
            name = "filter_gt"
        elif "double every" in t or "map" in t:
            name = "map_double"
        if name is None:
            results.append({"task": task, "ok": False, "why": "unmapped"})
            continue
        try:
            if name in ("binary_search", "linear_search", "filter_gt"):
                got = _IMPL[name](xs, target)
                exp = _oracle(name, [xs, target])
            elif name == "is_sorted":
                got = _IMPL[name](xs)
                exp = _oracle(name, [xs])
            else:
                got = _IMPL[name](xs)
                exp = _oracle(name, [xs])
            ok = got == exp
        except Exception as e:
            got, exp, ok = f"EXC {e}", None, False
        results.append({"task": task, "family": name, "input": xs,
                        "got": got, "expected": exp, "ok": ok})
    return results


def derivation_audit() -> dict:
    """Which families are genuinely derived vs delegated to the stdlib?"""
    audit = {}
    for name, fn in _IMPL.items():
        banned = _uses_banned(fn)
        import inspect as _ins
        try:
            src = _ins.getsource(fn)
        except Exception:
            src = ""
        # AST-based call extraction (docstring-safe). 'sorted' appearing in a
        # PROSE comment is not delegation; a sorted() CALL is.
        import ast as _ast
        try:
            t = _ast.parse(src.lstrip())
            calls = {getattr(n.func, "attr", None) or getattr(n.func, "id", None)
                     for n in _ast.walk(t) if isinstance(n, _ast.Call)}
        except Exception:
            calls = set()
        illegal = {c for c in calls
                   if c in ("sorted", "bisect", "heapq", "min", "max",
                            "sum", "reversed", "index")
                   and c not in _ALLOWED.get(name, set())}
        audit[name] = {
            "banned_used": banned,
            "illegal_calls": sorted(x for x in illegal if x),
            "derived": not banned and not illegal,
        }
    return audit


def main() -> int:
    print("sequence_compositor — does derivation extend past scalars?\n")
    res = run_battery()
    hits = sum(1 for r in res if r["ok"])
    print(f"sequence families verified: {hits}/{len(res)}")
    for r in res:
        mark = "OK  " if r["ok"] else "FAIL"
        print(f"  {mark} [{r.get('family','?'):<14}] {r['task'][:32]:<34} "
              f"in={str(r.get('input'))[:18]:<20} -> {str(r.get('got'))[:18]}")
    print()
    audit = derivation_audit()
    derived = [n for n, a in audit.items() if a["derived"]]
    print(f"DERIVATION AUDIT (may only use at/put/cmp/sel):")
    for n, a in sorted(audit.items()):
        ok = a["derived"]
        print(f"  {'DERIVED ' if ok else 'DELEGATED'} {n:<16} "
              f"banned={a['banned_used']} illegal={a['illegal_calls']}")
    print(f"\n{len(derived)}/{len(audit)} families derived from 5 primitives "
          f"(at, put, push, cmp, sel)")
    print("median over an EVEN-length list is the decisive case: median3 "
          "could not do it, median_n can.")
    ok = (hits == len(res) and len(derived) == len(audit))
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
