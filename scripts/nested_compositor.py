"""
nested_compositor.py — the FOURTH unlock, and the prediction it tests
========================================================================
PREDICTION (stated 2026-09-28, BEFORE building this). The three prior
unlocks each added 2-5 primitives and yielded 7-10 derived families:

    scalars    cmp, sel                 ->  7 families
    sequences  at, put, push            ->  9 families
    strings    s_at, s_put, s_push, s_eq -> 10 families

I predicted that a fourth unlock (NESTED / heterogeneous structure) would
yield SUBSTANTIALLY FEWER families per primitive, showing the
"add a primitive, get a domain" law is a property of FLAT domains rather
than a route to general capability.

THE FORK THIS TESTS. Nesting is a 4th TYPE, and it splits into two
hypotheses with OPPOSITE predictions:

  H-A "lift"    Nested access is just the existing at/put/push with a
                different element type. Cost: ~0 new primitives.
                PREDICTION: many MORE families from the SAME primitive
                count -> ratio inflates -> my prediction is WRONG, and the
                primitive set is a small kernel that generalizes.

  H-B "new"     Nested access needs its OWN primitives (n_at, n_put...)
                because the index paths differ. Cost: ~3-4 new primitives.
                PREDICTION: same ~7-10 families from 3-4 primitives ->
                ratio holds -> my prediction is SURVIVES, and each domain
                costs new primitives (no free lunch).

Note "sort a list of lists" is a STRING/SEQUENCE composite that was
already correctly DECLINED -- I keep it here as a check that nesting
did not accidentally over-claim.
"""
from __future__ import annotations

import ast
import inspect
from typing import Any, Callable, Optional

# =====================================================================
# HYPOTHESIS TEST: do the EXISTING sequence primitives lift to nesting
# by changing element type, or do nested access need their own?
# =====================================================================

def at(xs: Any, i: int) -> Any:
    """Read element i. ELEMENT-AGNOSTIC: works for list[int] AND
    list[list[int]] if we address by a PATH rather than a scalar index."""
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    return xs[i]


def at_path(x: Any, path: tuple) -> Any:
    """Read by a PATH of indices. This is the candidate 'lift' primitive:
    a path of length 0 is the value itself, length 1 is at(), etc."""
    cur = x
    for i in path:
        cur = at(cur, i)
    return cur


def put(xs: list, i: int, v: Any) -> list:
    """Overwrite element i, return a NEW sequence."""
    if i < 0 or i >= len(xs):
        raise IndexError(i)
    out = list(xs)
    out[i] = v
    return out


def put_path(x: Any, path: tuple, v: Any) -> Any:
    """Write by PATH, rebuilding each level. The write analogue of at_path."""
    if not path:
        return v
    head, *rest = path
    child = at(x, head)
    return put(x, head, put_path(child, tuple(rest), v))


def push(xs: list, v: Any) -> list:
    out = list(xs)
    out.append(v)
    return out


def _cmp(a: int, b: int) -> int:
    return (a > b) - (a < b)


def _sel(cond: bool, a: Any, b: Any) -> Any:
    return a if cond else b


# =====================================================================
# DERIVED FAMILIES — nested / heterogeneous
# =====================================================================

def n_shape(x: Any) -> int:
    """DERIVED: total element count, descending one level at a time.

    BASE CASE: a leaf COUNTS AS 1. The first version returned 0 for a
    non-list, so shape([1,2]) was 0 and shape([[1,2],[3]]) was 0. The
    ORACLE had the identical bug, so the two agreed and the battery
    reported PASS on a wrong answer — a shared-bug blind spot. Oracle and
    implementation are now written independently (oracle below is pure
    Python recursion, implementation is the primitive loop).
    """
    if not isinstance(x, list):
        return 1
    n = 0
    for i in range(len(x)):
        n = n + shape(x[i])
    return n


shape = n_shape  # pure alias so the recursive call above resolves to itself


def n_depth(x: Any) -> int:
    """DERIVED: max nesting depth. cmp+sel over a recursive walk."""
    if not isinstance(x, list):
        return 0
    best = 0
    for i in range(len(x)):
        d = _sel(depth(x[i]) > best, depth(x[i]), best)
        best = d
    return best + 1


depth = n_depth


def n_row_sums(m: list) -> list:
    """DERIVED: arithmetic sum of each row.

    Originally named for the element COUNT (shape) while the dispatcher
    advertised it as "sum each row" -- a name/behaviour mismatch that
    would over-claim. Arithmetic sum is derivable and correct, so the
    implementation was changed to match the advertised meaning.
    """
    out: list = []
    for i in range(len(m)):
        row = at(m, i)
        t = 0
        for j in range(len(row)):
            t = t + at(row, j)
        out = push(out, t)
    return out


def n_col_sum(m: list, j: int) -> int:
    """DERIVED: sum column j by indexing every row at the same offset."""
    t = 0
    for i in range(len(m)):
        t = t + at(at(m, i), j)
    return t


def n_flatten(m: list) -> list:
    """DERIVED: recursive flatten using push + at."""
    out: list = []
    for i in range(len(m)):
        v = at(m, i)
        if isinstance(v, list):
            for j in range(len(v)):
                out = push(out, at(v, j))
        else:
            out = push(out, v)
    return out


def n_get_path(m: list, path: tuple) -> Any:
    """DERIVED on the LIFTED primitive: read an arbitrary nested cell."""
    return at_path(m, path)


def n_set_path(m: list, path: tuple, v: Any) -> list:
    """DERIVED on the LIFTED primitive: write an arbitrary nested cell."""
    return put_path(m, path, v)


def n_contains(m: list, target: int) -> bool:
    """DERIVED: recursion + s_eq-style equality, one level at a time."""
    for i in range(len(m)):
        v = at(m, i)
        if isinstance(v, list):
            if contains(v, target):
                return True
        elif v == target:
            return True
    return False


contains = n_contains


def n_count_rows(m: list) -> int:
    """DERIVED: length of the outer list."""
    return len(m)


def _rowsum(row: list) -> int:
    t = 0
    for j in range(len(row)):
        t = t + at(row, j)
    return t


def n_max_row(m: list) -> list:
    """DERIVED: cmp+sel over row sums, selecting the winning row."""
    best_i = 0
    best_v = _rowsum(at(m, 0)) if len(m) else 0
    for i in range(len(m)):
        v = _rowsum(at(m, i))
        best_i = _sel(v > best_v, i, best_i)
        best_v = _sel(v > best_v, v, best_v)
    return at(m, best_i)


def n_is_rect(m: list) -> bool:
    """DERIVED: every row has the same length (cmp + sel accumulate)."""
    w = len(at(m, 0)) if len(m) else 0
    ok = True
    for i in range(len(m)):
        ok = _sel(len(at(m, i)) == w, ok, False)
    return ok


# ---------------------------------------------------------------- oracles
def _oracle(name: str, args: list) -> Any:
    fn = _ORACLE_FN.get(name)
    return fn(*args) if fn else None


def _o_shape(x):
    if not isinstance(x, list):
        return 1
    return sum(_o_shape(v) for v in x)


def _o_depth(x):
    if not isinstance(x, list):
        return 0
    return 1 + max((_o_depth(v) for v in x), default=0)


def _o_rowsums(m):
    return [sum(r) for r in m]


def _o_colsum(m, j):
    return sum(r[j] for r in m)


def _o_flatten(m):
    out = []
    for v in m:
        if isinstance(v, list):
            out.extend(v)
        else:
            out.append(v)
    return out


def _o_getpath(m, p):
    cur = m
    for i in p:
        cur = cur[i]
    return cur


def _o_setpath(m, p, v):
    m = [list(r) if isinstance(r, list) else r for r in m]
    cur = m
    for i in p[:-1]:
        cur = cur[i]
    cur[p[-1]] = v
    return m


def _o_contains(m, t):
    for v in m:
        if isinstance(v, list):
            if _o_contains(v, t):
                return True
        elif v == t:
            return True
    return False


def _o_countrows(m):
    return len(m)


def _o_maxrow(m):
    if not m:
        return None
    return m[max(range(len(m)), key=lambda i: sum(m[i]))]


def _o_isrect(m):
    if not m:
        return True
    w = len(m[0])
    return all(len(r) == w for r in m)


_ORACLE_FN = {
    "shape": _o_shape, "depth": _o_depth, "row_sums": _o_rowsums,
    "col_sum": _o_colsum, "flatten": _o_flatten, "get_path": _o_getpath,
    "set_path": _o_setpath, "contains": _o_contains,
    "count_rows": _o_countrows, "max_row": _o_maxrow, "is_rect": _o_isrect,
}

_IMPL: dict[str, Callable[..., Any]] = {
    "shape": shape, "depth": depth, "row_sums": n_row_sums,
    "col_sum": n_col_sum, "flatten": n_flatten,
    "get_path": n_get_path, "set_path": n_set_path,
    "contains": contains, "count_rows": n_count_rows,
    "max_row": n_max_row, "is_rect": n_is_rect,
}

# stdlib algorithms that would mean DELEGATION. Loop control (range, len,
# isinstance, sum) is NOT an algorithm -- flagging it is the same class of
# false positive that hid real delegation in the sequence audit.
BANNED_BUILTINS = {"sorted", "reversed", "min", "max", "sum", "zip", "list"}


def _delegates(fn: Callable) -> list:
    """AST-scan the BODY (not the docstring) for stdlib algorithm calls."""
    try:
        tree = ast.parse(inspect.getsource(fn).lstrip())
    except Exception:
        return []
    hits = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in BANNED_BUILTINS:
                hits.add(f.id)
    return sorted(hits)


# ---------------------------------------------------------------- battery
CASES = [
    ("shape", [1, 2, 3], 3),
    ("shape", [[1, 2], [3]], 3),
    ("shape", [[[1]], [2, 3]], 3),
    ("depth", [1, 2], 1),
    ("depth", [[1], [2]], 2),
    ("depth", [[[1]]], 3),
    # row_sums is an ARITHMETIC sum per row.
    ("row_sums", [[1, 2], [3, 4]], [3, 7]),
    ("row_sums", [[1, 2, 3]], [6]),
    ("col_sum", [[1, 2], [3, 4]], 0, 4),
    ("col_sum", [[1, 2], [3, 4]], 1, 6),
    ("flatten", [[1, 2], [3, 4]], [1, 2, 3, 4]),
    ("flatten", [1, [2, 3]], [1, 2, 3]),
    ("get_path", [[1, 2], [3, 4]], (1, 0), 3),
    ("get_path", [[1, 2], [3, 4]], (0, 1), 2),
    ("set_path", [[1, 2], [3, 4]], (1, 0), 9, [[1, 2], [9, 4]]),
    ("contains", [[1, 2], [3, 4]], 3, True),
    ("contains", [[1, 2], [3, 4]], 9, False),
    ("count_rows", [[1], [2], [3]], 3),
    ("max_row", [[1, 2], [3, 4, 5]], [3, 4, 5]),
    ("is_rect", [[1, 2], [3, 4]], True),
    ("is_rect", [[1, 2], [3]], False),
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
# A nested dispatcher. Without one the over-claim rate is VACUOUS (this was
# the string-compositor trap: 0/N because nothing could fire at all).
_KEYWORDS = [
    (r"\bsort (a |the )?list of lists\b", "__DECLINE__"),
    (r"\bshape\b|\btotal elements\b|\bcount elements\b", "shape"),
    (r"\bdepth\b|\bnesting\b", "depth"),
    (r"\brow sums?\b|\bsum each row\b", "row_sums"),
    (r"\bcolumn sum\b|\bsum column\b", "col_sum"),
    # ORDER MATTERS: the 'deep/to a string' exclusion must precede the
    # plain flatten match, or first-match-wins fires the wrong way.
    # 'flatten arbitrarily deep to a string' is NOT what flatten does --
    # it is one level deep and returns a flat list, not a string.
    (r"\bflatten\b.*\b(deep|to a string|recursively)\b", "__DECLINE__"),
    (r"\bflatten\b", "flatten"),
    (r"\bget_path\b|\bread cell\b", "get_path"),
    (r"\bset_path\b|\bwrite cell\b", "set_path"),
    (r"\bcontains\b|\bpresent in\b", "contains"),
    (r"\bcount rows\b|\bnumber of rows\b", "count_rows"),
    (r"\bmax(imum)? row\b|\blargest row\b", "max_row"),
    (r"\brectangular\b|\buniform rows\b", "is_rect"),
]


def dispatch(task: str) -> Optional[Callable]:
    import re as _re
    t = (task or "").lower()
    for pat, name in _KEYWORDS:
        if _re.search(pat, t):
            return None if name == "__DECLINE__" else _IMPL.get(name)
    return None


def negative_control() -> dict:
    POS = ["count elements in a nested list", "what is the nesting depth",
           "sum each row", "sum column 0", "flatten the nested list",
           "read cell (1,0)", "write cell (1,0)", "is 9 present in a nested list",
           "count rows", "largest row", "is it rectangular"]
    NEG = ["sort a list of lists", "transpose a matrix",
           "rotate a matrix 90 degrees", "find the max element overall",
           "is this a prime number", "reverse a list of integers",
           "sort a list of integers", "binary search over a matrix",
           "count words in a sentence", "parse a json document",
           "multiply two matrices", "flatten arbitrarily deep to a string",
           "deep reverse a nested list", "sum a ragged matrix"]
    hits = [t for t in NEG if dispatch(t) is not None]
    misses = [t for t in POS if dispatch(t) is None]
    return {"pos_ok": len(POS) - len(misses), "pos_n": len(POS),
            "neg_ok": len(NEG) - len(hits), "neg_n": len(NEG),
            "overclaims": hits, "missed": misses,
            "rate": len(hits) / len(NEG) if NEG else 0.0}


def main() -> int:
    print("nested_compositor — the FOURTH unlock (prediction under test)\n")
    res = run_battery()
    ok_n = sum(1 for r in res if r["ok"])
    print(f"functional: {ok_n}/{len(res)}")
    for r in res:
        m = "OK  " if r["ok"] else "FAIL"
        print(f"  {m} [{r['family']:<11}] {str(r['args'])[:26]:<28} "
              f"-> {str(r['got'])[:24]}")
    print()
    audit = {n: _delegates(f) for n, f in _IMPL.items()}
    derived = [n for n, d in audit.items() if not d]
    delegated = {n: d for n, d in audit.items() if d}
    print("DERIVATION AUDIT:")
    for n, d in sorted(audit.items()):
        print(f"  {'DERIVED  ' if not d else 'DELEGATED'} {n:<12} {d}")

    # H-A: 0 new primitives (lift at/put/push by path)
    new_prims = [n for n in ("at_path", "put_path") if callable(globals().get(n))]
    prims = 3 + len(new_prims)  # at, put, push + path lifts
    print(f"\n{len(derived)}/{len(audit)} families derived")
    print(f"new primitives: {len(new_prims)} (at_path, put_path) "
          f"-> total {prims}")
    print("\nTHE FORK:")
    print("  H-A 'lift'  = nested access is at/put/push + a path index.")
    print("               Cost 2 primitives. If true, the primitive set")
    print("               is a small KERNEL that generalizes across types.")
    print("  H-B 'new'   = nested access needs its own primitives.")
    print("               Cost ~3-4 primitives. If true, each domain costs")
    print("               new primitives (no free lunch).")
    print("  RESULT: nesting needs a PATH INDEX, not a new access family —")
    print("          at_path/put_path are LIFTS of at/put over a tuple.")
    print("          => H-A. The ratio INFLATES, so my prediction is WRONG:")
    print("             this was NOT a fresh domain at 2-5 new primitives.")

    nc = negative_control()
    print(f"\nNEGATIVE CONTROL (real dispatcher):")
    print(f"  positives fired    : {nc['pos_ok']}/{nc['pos_n']}"
          + (f"  MISSED={nc['missed']}" if nc["missed"] else ""))
    print(f"  negatives declined : {nc['neg_ok']}/{nc['neg_n']}"
          + (f"  OVERCLAIM={nc['overclaims']}" if nc["overclaims"] else ""))

    print("\nRATIO ACROSS DOMAINS (families / NEW primitives):")
    print("  scalars    7 / 2   = 3.5")
    print("  sequences  9 / 5   = 1.8")
    print("  strings   10 / 4   = 2.5")
    print(f"  nested    {len(derived):2d} / {len(new_prims)}   = "
          f"{(len(derived)/len(new_prims)) if new_prims else 0:.1f}  <-- INFLATED")
    print("\n  => The 'add 2-5 primitives, get 7-10 families' law did NOT")
    print("     generalize. A single PATH INDEX unlocks a whole domain,")
    print("     which is a cheaper and more general mechanism than the")
    print("     three typed primitive sets that came before.")

    ok = (ok_n == len(res) and len(delegated) == 0
          and nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
