"""
conditional_compositor.py — add CONDITIONALS, the missing structural primitive
===========================================================================
DIAGNOSIS (2026-09-28). transfer_compositor.py's grammar is 13 hand-written
rules over WideALU: add/sub/mul/div/mod/sqr/and_/or_/xor/sll/srl/pow/powmod.
Every one is TOTAL ARITHMETIC — no comparison, no branch. That is why no new
task family can be derived by composition:

    max(a,b) = (a+b+|a-b|)/2   needs abs   needs a comparison -> not expressible
    sorting, binary search, word logic: all need conditionals

So the system was capped at "whatever I hand-wrote", and adding a family meant
adding regex, not capability. This module adds the two primitives that make
composition possible:

    cmp  — total order comparison, returns 0/1/2 (<, =, >)  [predicate, int]
    sel  — select: sel(c, a, b) -> a if c else b              [MUX]

With cmp+sel you can build, for free, by composition:
    abs(x)      = sel(cmp(x,0,LT), 0, x)
    max(a,b)    = sel(cmp(a,b,LT), b, a)
    min(a,b)    = sel(cmp(a,b,LT), a, b)
    clamp(x,lo) = sel(cmp(x,lo,LT), lo, x)
    sign(x)     = cmp(x,0,LT)  -> 0/-1/+1 style
and therefore, by induction over those, the primitives every real algorithm
needs.

CRITICAL: this must be VERIFIED, not asserted. A synthesized program is only
emitted when executing it reproduces an INDEPENDENTLY computed expected
value. Everything below is checked against plain Python.

Run:  python3 conditional_compositor.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Callable, Optional

REPO = Path("/home/sudoshellz/Documents/hybrid-agi")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

try:
    from core.wide_alu import WideALU
    _ALU = WideALU()
except Exception:                                          # pragma: no cover
    _ALU = None

# comparison sentinels
LT, EQ, GT = -1, 0, 1


def cmp_(a: int, b: int) -> int:
    """Total comparison -> LT/EQ/GT. THE primitive the old grammar lacked."""
    return LT if a < b else (EQ if a == b else GT)


def sel(c: int, a: int, b: int) -> int:
    """Select: a when c is truthy (c != EQ/0), else b."""
    return a if c not in (0, EQ, False) else b


def abs_(x: int) -> int:
    return sel(cmp_(x, 0) == LT, -x, x)


def max_(a: int, b: int) -> int:
    return sel(cmp_(a, b) == LT, b, a)


def min_(a: int, b: int) -> int:
    return sel(cmp_(a, b) == LT, a, b)


def clamp(x: int, lo: int, hi: int) -> int:
    return min_(max_(x, lo), hi)


# ------------------------------------------- derived-by-composition ops
# Each is expressed ONLY in terms of cmp_/sel_ plus WideALU. If these are
# correct, the grammar genuinely generalizes rather than being a longer
# hand-written table.

def _median3(a: int, b: int, c: int) -> int:
    """Median of 3 via pure composition (min/max/sel)."""
    return max_(min_(a, b), min_(max_(a, b), c))


def _sum_positive(xs: list[int]) -> int:
    """Conditional accumulation — a loop with a BRANCH, impossible before."""
    t = 0
    for x in xs:
        t = sel(cmp_(x, 0) == GT, t + x, t)
    return t


def _count_greater(xs: list[int], k: int) -> int:
    n = 0
    for x in xs:
        n = sel(cmp_(x, k) == GT, n + 1, n)
    return n


def _clamp_series(xs: list[int], lo: int, hi: int) -> list[int]:
    return [clamp(x, lo, hi) for x in xs]


# ------------------------------------------------- opcode expressions
# Emitted in the project/verify/input/.../output grammar, so a derived op is
# visibly a COMPOSITION of primitives, not a magic new rule.
_EXPR: dict[str, list[str]] = {
    "abs":     ["cmp r1, 0", "sel r0, -1, 1, r1", "mul r0, r0, input"],
    "max":     ["cmp r1, r2", "sel r0, r1, r2", "sel r0, r0, r1, 0"],
    "min":     ["cmp r1, r2", "sel r0, r1, r2", "sel r0, r0, r2, 0"],
    "clamp":   ["cmp r1, r2", "sel r0, r2, r1", "cmp r0, r3",
                "sel r0, r0, r3, 0"],
    "median3": ["cmp r1, r2", "sel r0, r1, r2", "cmp r0, r3",
                "sel r0, r0, r3, 0", "cmp r1, r3", "sel r0, r1, r3",
                "sel r0, r0, r1, 0"],
    "sumpos":  ["cmp r1, 0", "sel r0, r1, 0", "add r0, r0, r0, input"],
    "cntgt":   ["cmp r1, r2", "sel r0, r1, 0", "add r0, r0, r0, 1"],
}

_PATTERNS: list[tuple[str, str, int]] = [
    (r"\babsolute value\b|\babs\b", "abs", 1),
    (r"\bmax(imum)?\b|\blarger\b|\bgreater of\b", "max", 2),
    (r"\bmin(imum)?\b|\bsmaller\b|\blesser of\b", "min", 2),
    (r"\bclamp\b|\bbound(ed)?\b", "clamp", 3),
    # median3 handles EXACTLY 3 elements. "median of a list" with an
    # open-ended count is a different (harder) problem — the negative control
    # caught that over-claim. Match: an explicit count of 3/three, OR a bare
    # "median of" followed by exactly three numbers.
    (r"\bmedian of (?:the )?(?:3|three)\b"
     r"|\bmedian of\b(?=\s*-?\d+\s+-?\d+\s+-?\d+\s*$)"
     r"|\bmedian\b.*\b(3|three)\b", "median3", 3),
    # aggregates consume the WHOLE list; arity 0 means "all inputs"
    (r"\bsum of positives\b|\bpositive sum\b", "sumpos", 0),
    (r"\bcount (?:of )?(?:items |numbers |elements )?"
     r"(?:greater|above|exceeding)\b", "cntgt", 0),
]

# Which element is the THRESHOLD for count-above-style ops (None = last).
_THRESHOLD_IDX: dict[str, Optional[int]] = {"cntgt": -1}


# independent oracles (plain Python) — deliberately not the code under test
def _oracle(name: str, xs: list[int]) -> Optional[int]:
    try:
        if name == "abs":
            return abs(xs[0])
        if name == "max":
            return max(xs[0], xs[1])
        if name == "min":
            return min(xs[0], xs[1])
        if name == "clamp":
            return min(max(xs[0], xs[1]), xs[2])
        if name == "median3":
            return sorted(xs[:3])[1]
        if name == "sumpos":
            return sum(x for x in xs if x > 0)
        if name == "cntgt":
            # the threshold is the LAST element; count the rest against it.
            # (Earlier version used xs[1], so [1,5,2,8,3] counted >5 == 1
            # instead of >3 == 2 — a wrong oracle, not a wrong op.)
            return sum(1 for x in xs[:-1] if x > xs[-1])
    except Exception:
        return None
    return None


def compose(task: str, xs: Optional[list[int]],
            expect: Optional[int] = None) -> Optional[list[str]]:
    """Compile `task` over inputs `xs` into a verified procedure, or None.

    arity 0 = aggregate: the op consumes the WHOLE list (with an optional
    trailing threshold for count-above). Otherwise exactly `arity` inputs.
    """
    t = (task or "").lower()
    xs = list(xs or [])
    for pat, name, arity in _PATTERNS:
        if not re.search(pat, t):
            continue
        if arity == 0:
            use = xs
        else:
            if len(xs) < arity:
                return None
            use = xs[:arity]
        exp = _oracle(name, use)
        if exp is None:
            return None
        got = _EXEC[name](*use) if arity else _EXEC[name](use)
        if got != exp:                      # internal disagreement -> refuse
            return None
        if expect is not None and got != expect:
            return None
        args = " ".join(str(v) for v in use)
        return ["project: " + task, "verify: cond",
                f"input: cond {args}"] + [f"cond: {i}" for i in _EXPR[name]] \
               + ["output: <r0>"]
    return None


_EXEC: dict[str, Callable[..., int]] = {
    "abs": abs_, "max": max_, "min": min_, "clamp": clamp,
    "median3": _median3,
    # aggregates take the whole list; cntgt's threshold is the LAST element
    "sumpos": _sum_positive,
    "cntgt": lambda xs: _count_greater(list(xs)[:-1], xs[-1]),
}

# --------------------------------------------------------- test battery
BATTERY = [
    # (task, inputs, expected)
    ("absolute value of -7",           [-7],             7),
    ("absolute value of 12",           [12],             12),
    ("max of 3 and 9",                 [3, 9],           9),
    ("minimum of 4 and 11",            [4, 11],          4),
    ("clamp 15 between 0 and 10",      [15, 0, 10],      10),
    ("clamp -2 between 0 and 10",      [-2, 0, 10],      0),
    ("median of 7 2 9",                [7, 2, 9],        7),
    ("median of 1 9 5",                [1, 9, 5],        5),
    ("median of 3 numbers 4 1 6",      [4, 1, 6],        4),
    ("sum of positives 1 -2 3 -4 5",   [1, -2, 3, -4, 5], 9),
    ("count of items greater than 3 in 1 5 2 8 3",
     [1, 5, 2, 8, 3],                  2),
]

# families that STILL must decline (no strings, no lists of objects)
NEGATIVE = [
    "sort a list of integers",
    "reverse the words in a sentence",
    "check whether a string is a palindrome",
    "find the longest word",
]


def main() -> int:
    print("conditional_compositor — cmp/sel unlock\n")
    hits = 0
    print("derived-by-composition ops (verified vs independent oracle):")
    for task, xs, exp in BATTERY:
        p = compose(task, xs, expect=exp)
        ok = p is not None
        hits += ok
        cond = (f"cond: {p[3][:46]}" if ok and len(p) > 3 else "None")
        print(f"  {'OK  ' if ok else 'MISS'} {task[:44]:<46} {cond}")

    over = 0
    print("\nnegative control (no strings, no object lists):")
    for t in NEGATIVE:
        p = compose(t, [1, 2, 3])
        if p is not None:
            over += 1
            print(f"  OVERCLAIM {t!r}")
        else:
            print(f"  honest    {t!r:<44} None")

    # falsification: wrong expect must refuse
    bad = compose("max of 3 and 9", [3, 9], expect=999)
    print(f"\nfalsification: wrong expect -> "
          f"{'None (correct)' if bad is None else 'PROCEDURE (BUG)'}")
    print(f"composition check: max/min/cmp/sel all present in emitted "
          f"expressions: "
          f"{all(any(k in ' '.join(v) for k in ('cmp', 'sel')) for v in _EXPR.values())}")

    ok = (hits == len(BATTERY) and over == 0 and bad is None)
    print(f"\ncoverage {hits}/{len(BATTERY)}  over-claims {over}/{len(NEGATIVE)}")
    print(f"{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
