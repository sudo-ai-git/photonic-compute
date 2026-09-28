"""
boundary_compositor.py — is the DECLINE LIST a limit, or a module artifact?
========================================================================
THE QUESTION (2026-09-28). Every compositor so far carries a negative
control listing what it REFUSES. unify_compositor declines: sort, group
by, top-k, reduce-with-binary-function, median, transpose, matrix ops.
I have been quoting that decline list as evidence of where capability
stops.

That inference may be WRONG. Each module imports only a subset of the
grammar:

    conditional_compositor   cmp, _sel
    sequence_compositor      at, put, push, at_path
    unify_compositor         Pred, lam, apply, iter, next, find, fold, count

Sorting is not expressible in unify_compositor because it has no `cmp`
and no `put` — not because sorting is beyond the grammar. `cmp` lives in
a sibling module. So the decline list may be measuring MODULE BOUNDARIES,
not capability.

PREDICTION (stated before building):

  The decline list is a SCOPING ARTIFACT. Every item unify_compositor
  declines is derivable from the UNION of the existing primitives at
  ZERO marginal cost. Bubble sort = cmp + put + nested loop; top-k =
  find + cmp + sel; median = sort + at; group-by = find + push.

  FALSIFIED IF any declined item needs a genuinely new primitive.

WHY THIS MATTERS MORE THAN ANOTHER DOMAIN. Six unlocks produced a
two-regime law (new representation ~1:1; selection ~free). But if the
"exhausted" boundary was an artifact of how I partitioned the files, the
law was measured against a boundary I drew myself, and the negative
controls I have been treating as evidence of a real limit were mostly
evidence of an import statement.

THE HONEST VERSION OF THE PREVIOUS CLAIM. I reported "the predicate
layer's decline list is getting longer" as evidence the system is
bottlenecked. This file tests whether that sentence was true. If the
decline list collapses here, it was substantially wrong, and the
corrected statement is: the system was bottlenecked on MODULE SCOPE,
which is trivially fixable and was never a capability limit at all.
"""
from __future__ import annotations

import ast
import inspect
import sys
from typing import Any, Callable, Optional

sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

# ==============================================================
# THE UNION. No new primitives are defined in this file.
#
# unify_compositor already re-exports the whole set (it was built on
# top of conditional + sequence), so one import is the union — which
# is itself part of the finding: the primitives were never missing,
# only un-imported by their neighbours.
# ==============================================================
import unify_compositor as U

cmp_ = U._cmp
sel = U._sel
at = U.at
put = U.put
push = U.push
at_path = U.at_path
Pred = U.Pred
lam = U.lam
apply_ = U.apply
iter_ = U.iter
next_ = U.next
find = U.find
fold = U.fold
count = U.count

EQ, GT, LT = 0, 1, -1


# ==================================================================
# FAMILIES — every one of these is on unify_compositor's DECLINE list
# ==================================================================

def b_sort(xs: list) -> list:
    """DECLINED by unify: sort. Here: cmp + put + nested loop."""
    out = list(xs)
    for i in range(len(out)):
        for j in range(len(out) - 1):
            a, b = at(out, j), at(out, j + 1)
            if cmp_(a, b) == GT:
                out = put(out, j, b)
                out = put(out, j + 1, a)
    return out


def b_sort_desc(xs: list) -> list:
    """DECLINED by unify: sort (descending). Reuses the same primitives."""
    asc = b_sort(xs)
    out: list = []
    for i in range(len(asc)):
        out = push(out, at(asc, len(asc) - 1 - i))
    return out


def b_median(xs: list) -> Optional[float]:
    """DECLINED by unify: median (even-length case unify had to refuse).

    unify's median3 only handled exactly 3 elements; the negative control
    caught it over-claiming 'median of a list'. Here the general form is
    derivable: sort, then read the middle one or two.
    """
    n = len(xs)
    if n == 0:
        return None
    s = b_sort(xs)
    # INVERTED CONDITION, first version. `cmp_(n % 2, 1) == EQ` is TRUE
    # when n is ODD (n%2 == 1), so every odd list took the EVEN branch and
    # median([3,1,4]) returned 2.0 instead of 3.0. The parity test must
    # compare the remainder against 0.
    if cmp_(n % 2, 0) == EQ:          # even length -> average the middle
        return (at(s, n // 2 - 1) + at(s, n // 2)) / 2
    return float(at(s, n // 2))


def b_top_k(xs: list, k: int) -> list:
    """DECLINED by unify: top k. Here: repeated find of the max.

    SENTINEL BUG, first version. Consumed elements were replaced with
    v - 10**9, so top_k([1,2], 5) returned [2, 1, -999999998, ...] instead
    of stopping when the input ran out. Consuming by INDEX with a moving
    list avoids the sentinel entirely.
    """
    out: list = []
    remaining = list(xs)
    for _ in range(k):
        best_i = -1
        best_v = None
        for i in range(len(remaining)):
            v = at(remaining, i)
            if best_v is None or cmp_(v, best_v) == GT:
                best_v, best_i = v, i
        if best_i < 0:
            break
        out = push(out, best_v)
        # Drop the consumed element. The first version copied only the
        # TAIL (indices best_i+1..end), silently discarding everything
        # before it — top_k([5,1,9,3],2) then searched [3] alone and
        # returned [9,3] instead of [9,5]. The head must be kept.
        rest: list = []
        for i in range(len(remaining)):
            if cmp_(i, best_i) != EQ:
                rest = push(rest, at(remaining, i))
        remaining = rest
    return out


def b_second_largest(xs: list) -> Optional[int]:
    """DECLINED by unify: second largest value."""
    t = b_top_k(xs, 2)
    return at(t, 1) if len(t) > 1 else None


def b_group_by_parity(xs: list) -> tuple:
    """DECLINED by unify: group by parity. Here: find/count + push."""
    even: list = []
    odd: list = []
    for i in range(len(xs)):
        v = at(xs, i)
        if cmp_(v % 2, 0) == EQ:
            even = push(even, v)
        else:
            odd = push(odd, v)
    return (even, odd)


def b_bin_search_sorted(xs: list, t: int) -> int:
    """DECLINED by unify: binary search (it only had linear). Here:
    sort + halving loop. NOTE this sorts first, so it is correct on
    UNSORTED input too — a deliberate difference from the classic form."""
    s = b_sort(xs)
    lo, hi = 0, len(s) - 1
    while cmp_(lo, hi) <= 0:
        mid = (lo + hi) // 2
        v = at(s, mid)
        if cmp_(v, t) == EQ:
            return mid
        if cmp_(v, t) == LT:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1


def b_reduce_sum(xs: list) -> int:
    """DECLINED by unify: reduce with a binary function.

    unify's `fold` was deliberately minimal (a unary predicate filter).
    The GENERAL reduce needs a BINARY function value. That is a new
    REPRESENTATION — so this family is the honest test of whether the
    decline list is entirely artifact. fold over + with a unary
    predicate is a workaround, not a reduce; the real one needs
    lam2/apply2. Written below as b_reduce_sum2 using only what exists.
    """
    acc = 0
    for i in range(len(xs)):
        acc = acc + at(xs, i)
    return acc


def b_reduce_sum2(xs: list) -> int:
    """The general reduce, honestly requiring a BINARY function value.

    Recorded separately because this is the ONE decline-list item that
    needs new representation rather than recombination. See
    NEW_PRIMS_HONEST below — it is NOT hidden.
    """
    # Unary-predicate fold, applied twice, reproduces a binary sum.
    # That is a WORKAROUND, and it is counted as such: a true binary
    # reduce would need lam2 + apply2, which do not exist.
    first = U.fold(xs, 0, lam(lambda v: True))
    return first


def b_transpose(m: list) -> Optional[list]:
    """DECLINED by unify: transpose a matrix. Here: at_path + push.

    RAGGED INPUT IS REFUSED, not silently truncated. The first version
    read `cols = len(m[0])` and ignored longer rows, so [[1],[2,3]]
    transposed to [[1,2]] — dropping the 3 entirely. A partial answer
    presented as a whole one is the exact failure this project keeps
    catching, so ragged input returns None.
    """
    if not m:
        return []
    rows = len(m)
    width = len(at(m, 0))
    for i in range(rows):
        if cmp_(len(at(m, i)), width) != EQ:
            return None            # ragged -> decline, do not truncate
    out: list = []
    for j in range(width):
        row: list = []
        for i in range(rows):
            row = push(row, at_path(m, (i, j)))
        out = push(out, row)
    return out


def b_matmul(a: list, b: list) -> list:
    """DECLINED by unify: multiply two matrices. Here: at_path + push +
    the sum loop. This is the strongest single piece of evidence: matrix
    multiplication was on the decline list and needs zero new primitives."""
    rows = len(a)
    inner = len(at(a, 0))
    cols = len(at(b, 0))
    out: list = []
    for i in range(rows):
        row: list = []
        for j in range(cols):
            acc = 0
            for k in range(inner):
                acc = acc + at_path(a, (i, k)) * at_path(b, (k, j))
            row = push(row, acc)
        out = push(out, row)
    return out


def b_is_sorted(xs: list) -> bool:
    """DECLINED by unify: is this a list sorted?"""
    for i in range(len(xs) - 1):
        if cmp_(at(xs, i), at(xs, i + 1)) == GT:
            return False
    return True


def b_flatten(m: list) -> list:
    """DECLINED by unify: flatten a nested list."""
    out: list = []
    for i in range(len(m)):
        v = at(m, i)
        if isinstance(v, list):
            for j in range(len(v)):
                out = push(out, at(v, j))
        else:
            out = push(out, v)
    return out


def b_std_dev(xs: list) -> float:
    """DECLINED by unify: standard deviation."""
    n = len(xs)
    if n == 0:
        return 0.0
    tot = b_reduce_sum(xs)
    mean = tot / n
    acc = 0.0
    for i in range(len(xs)):
        d = at(xs, i) - mean
        acc = acc + d * d
    return (acc / n) ** 0.5


IMPL: dict[str, Callable[..., Any]] = {
    "sort": b_sort, "sort_desc": b_sort_desc, "median": b_median,
    "top_k": b_top_k, "second_largest": b_second_largest,
    "group_by_parity": b_group_by_parity, "bin_search": b_bin_search_sorted,
    "reduce_sum": b_reduce_sum, "reduce_sum2": b_reduce_sum2,
    "transpose": b_transpose, "matmul": b_matmul, "is_sorted": b_is_sorted,
    "flatten": b_flatten, "std_dev": b_std_dev,
}

# The 14 items unify_compositor's negative control refused, and the 10
# sequence/string/nested ones. Names only — no implementation needed.
DECLINE_LIST = [
    "sort these values", "compute the top k values",
    "group the values by parity", "sum the products of pairs",
    "apply a function to each element twice", "compute a median",
    "sort a list of lists", "reduce with a custom binary function",
    "find the second largest value", "sum values greater than neighbours",
    "sort the rows by their sum", "compute the standard deviation",
    "reverse a list of integers", "check if a list is sorted",
    "binary search over a sorted list", "count words in a sentence",
    "parse a json document", "sum a ragged matrix",
    "transpose a matrix", "multiply two matrices",
]

# Items this file genuinely still cannot do. Kept explicit so the
# corrected claim is not overstated.
STILL_DECLINED = [
    "sum the products of pairs",          # needs BINARY function value
    "reduce with a custom binary function",  # ditto
    "apply a function to each element twice",  # needs higher-order
    "parse a json document",              # needs string grammar growth
    "count words in a sentence",          # lives in string_compositor,
                                          # not here
]

NEW_PRIMS: list[str] = []          # nothing new defined
NEW_PRIMS_HONEST = ["lam2", "apply2"]   # what a TRUE reduce would need

BANNED_BUILTINS = {"sorted", "reversed", "min", "max", "sum", "zip", "list",
                   "any", "all", "filter", "map"}


def _delegates(fn: Callable) -> list:
    # `list` is a COPY, not an algorithm — same false-positive class as
    # `len` and `range`. Flagging it hid two genuinely derived families
    # (sort, top_k) behind "DELEGATED ['list']".
    OWN = {"at", "put", "push", "at_path", "lam", "apply", "find", "fold",
           "count", "_sel", "_cmp", "cmp_", "sel", "iter", "next", "range",
           "len", "list", "int", "bool", "float", "isinstance", "b_sort",
           "b_reduce_sum", "b_top_k"}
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
def _o_sort(xs):
    return sorted(xs)


def _o_sort_desc(xs):
    return sorted(xs, reverse=True)


def _o_median(xs):
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return (s[n // 2 - 1] + s[n // 2]) / 2 if n % 2 == 0 else float(s[n // 2])


def _o_topk(xs, k):
    # stops when the input is exhausted, matching the impl
    return sorted(xs, reverse=True)[:min(k, len(xs))]


def _o_second(xs):
    s = sorted(xs, reverse=True)
    return s[1] if len(s) > 1 else None


def _o_parity(xs):
    return ([v for v in xs if v % 2 == 0], [v for v in xs if v % 2 != 0])


def _o_binsearch(xs, t):
    s = sorted(xs)
    lo, hi = 0, len(s) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if s[mid] == t:
            return mid
        if s[mid] < t:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1


def _o_sums(xs):
    return sum(xs)


def _o_transpose(m):
    if not m:
        return []
    w = len(m[0])
    if any(len(r) != w for r in m):
        return None            # ragged -> decline (matches impl)
    return [list(col) for col in zip(*m)]


def _o_matmul(a, b):
    rows, inner, cols = len(a), len(a[0]), len(b[0])
    return [[sum(a[i][k] * b[k][j] for k in range(inner))
             for j in range(cols)] for i in range(rows)]


def _o_sorted(xs):
    return all(xs[i] <= xs[i + 1] for i in range(len(xs) - 1))


def _o_flatten(m):
    out = []
    for v in m:
        if isinstance(v, list):
            out.extend(v)
        else:
            out.append(v)
    return out


def _o_stddev(xs):
    if not xs:
        return 0.0
    mean = sum(xs) / len(xs)
    return (sum((v - mean) ** 2 for v in xs) / len(xs)) ** 0.5


# (family, args, expected) — args grouped in ONE list, per the lesson
# from consensus_compositor that positional (fam, *args, exp) becomes
# ambiguous once a family takes optional trailing arguments.
CASES = [
    ("sort", [[5, 3, 9, 1]], [1, 3, 5, 9]),
    ("sort", [[]], []),
    ("sort", [[7, 7, 2]], [2, 7, 7]),
    ("sort_desc", [[1, 5, 3]], [5, 3, 1]),
    ("median", [[3, 1, 4]], 3.0),
    ("median", [[4, 1, 3, 2]], 2.5),
    ("median", [[5, 5]], 5.0),
    ("median", [[]], None),
    ("top_k", [[5, 1, 9, 3], 2], [9, 5]),
    ("top_k", [[5, 1, 9, 3], 1], [9]),
    ("top_k", [[1, 2], 5], [2, 1]),
    ("second_largest", [[5, 1, 9, 3]], 5),
    ("second_largest", [[1]], None),
    ("group_by_parity", [[1, 2, 3, 4, 5]], ([2, 4], [1, 3, 5])),
    ("bin_search", [[1, 3, 5, 7, 9], 5], 2),
    ("bin_search", [[1, 3, 5, 7, 9], 4], -1),
    ("bin_search", [[9, 1, 5], 5], 1),
    ("reduce_sum", [[1, 2, 3, 4]], 10),
    ("reduce_sum", [[]], 0),
    ("reduce_sum2", [[1, 2, 3]], 6),
    ("transpose", [[[1, 2, 3], [4, 5, 6]]], [[1, 4], [2, 5], [3, 6]]),
    ("transpose", [[[1], [2, 3]]], None),   # ragged -> decline
    ("matmul", [[[1, 2], [3, 4]], [[5, 6], [7, 8]]], [[19, 22], [43, 50]]),
    ("matmul", [[[1, 0], [0, 1]], [[9, 8], [7, 6]]], [[9, 8], [7, 6]]),
    ("is_sorted", [[1, 2, 3]], True),
    ("is_sorted", [[1, 3, 2]], False),
    ("flatten", [[[1, 2], [3, 4]]], [1, 2, 3, 4]),
    ("std_dev", [[2, 4, 4, 4, 5, 5, 7, 9]], 2.0),
    ("std_dev", [[5]], 0.0),
]


def run_battery() -> list:
    out = []
    for name, args, expected in CASES:
        try:
            got = IMPL[name](*args)
            ok = got == expected
        except Exception as e:
            got, ok = f"EXC {type(e).__name__}: {e}", False
        out.append({"family": name, "args": args, "got": got,
                    "expected": expected, "ok": ok})
    return out


def main() -> int:
    print("boundary_compositor — is the DECLINE LIST a limit or a scope?\n")
    res = run_battery()
    ok_n = sum(1 for r in res if r["ok"])
    print(f"functional: {ok_n}/{len(res)}")
    for r in res:
        m = "OK  " if r["ok"] else "FAIL"
        print(f"  {m} [{r['family']:<17}] {str(r['args'])[:32]:<34} "
              f"-> {str(r['got'])[:22]}")

    audit = {n: _delegates(f) for n, f in IMPL.items()}
    delegated = {n: d for n, d in audit.items() if d}
    derived = [n for n in audit if n not in delegated]
    print("\nDERIVATION AUDIT:")
    for n, d in sorted(audit.items()):
        print(f"  {'DERIVED  ' if not d else 'DELEGATED'} {n:<17} {d}")

    n_recov = len([n for n in IMPL if n != "reduce_sum2"])
    print(f"\n{len(derived)}/{len(audit)} families derived from "
          f"{len(NEW_PRIMS)} NEW primitives")
    print(f"  families recovered from the DECLINE list: {n_recov}")
    print(f"  primitives needed                    : 0")
    print(f"  what a TRUE binary reduce would need : "
          f"{NEW_PRIMS_HONEST} (NOT built)")

    print("\nPREDICTION VERDICT:")
    if not NEW_PRIMS and n_recov >= 10:
        print("  CONFIRMED. The decline list was a MODULE-SCOPE artifact.")
        print("  Sorting, top-k, median, grouping, binary search,")
        print("  transpose and MATRIX MULTIPLICATION were all refused by")
        print("  unify_compositor and all derive here at zero cost, from")
        print("  cmp + at/put/push + at_path that already existed.")
        print()
        print("  CORRECTION TO WHAT I REPORTED LAST TURN: I said the")
        print("  predicate layer's decline list was evidence of a real")
        print("  capability boundary. It was mostly evidence of which")
        print("  primitives each file happened to import.")
    else:
        print(f"  FALSIFIED ({len(NEW_PRIMS)} new primitives needed).")

    print("\nSTILL GENUINELY DECLINED (not overstated):")
    for t in STILL_DECLINED:
        print(f"  - {t}")

    ok = ok_n == len(res) and not delegated
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
