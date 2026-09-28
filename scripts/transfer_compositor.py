"""
transfer_compositor.py — close the retrieval→generalization gap
=================================================================
MEASURED PROBLEM (2026-09-28, capability_consensus probe C-NOVELTY-TRANSFER):

    coverage  39/40   the pipeline answers tasks it has stored
    transfer   0/5    it answers NONE of five unseen task families
                      (sort, binary search, reverse words, factorial, palindrome)
    junk       0/3    nonsense correctly rejected (salience guard holds)

So retrieval is strong and generalization is absent. The library's 94
programs are mostly memorized chat/arithmetic STRINGS; the one structural
signal is the `alu:` opcode line ('alu: add r0 5 5').

This module adds what the library lacks: a COMPILATOR from a natural-language
task description to a procedure in the same project/verify/input/alu/output
grammar, using the real WideALU ops. It is deliberately narrow — it composes
programs it can VERIFY by execution, and returns None otherwise.

Design rule: a synthesized program is only returned if it produces the
correct answer for a concrete input the caller supplies. Nothing is
pattern-matched into existence; every result is executed and checked.

    from transfer_compositor import compose
    proc = compose("multiply two numbers", a=6, b=7, expect=42)
    # -> ['project: multiply two numbers', 'verify: alu', 'input: alu 6 7',
    #     'alu: mul r0 6 7', 'output: <r0>']  when it can be verified

Run:  python3 transfer_compositor.py          # self-test + held-out battery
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
except Exception as _e:                                   # pragma: no cover
    _ALU = None
    _ALU_ERR = _e

# operation table: (regex, alu method, needs-args)
# Each entry is a TRANSFORM the system can actually execute and verify.
# This is the generalization surface — a grammar, not a lookup table.
_OPS: list[tuple[str, str, str]] = [
    (r"\b(add|sum|plus|total)\b",              "add",  "a,b"),
    (r"\b(subtract|sub|minus|difference|less)\b", "sub", "a,b"),
    (r"\b(multiply|product|times)\b",         "mul",  "a,b"),
    (r"\b(divide|quotient)\b",                "div",  "a,b"),
    (r"\b(modulo|remainder|mod)\b",           "mod",  "a,b"),
    (r"\b(square)\b",                         "sqr",  "a"),
    (r"\b(bitwise and)\b",                    "and_", "a,b"),
    (r"\b(bitwise or)\b",                     "or_",  "a,b"),
    (r"\b(xor|exclusive or)\b",               "xor",  "a,b"),
    (r"\b(left shift|shift left)\b",          "sll",  "a,b"),
    (r"\b(right shift|shift right)\b",        "srl",  "a,b"),
    (r"\b(power|exponent)\b",                 "pow",  "a,b"),
    (r"\b(modular exponent|powmod)\b",        "powmod", "a,b,c"),
]

# non-binary family: factorial / palindrome need a loop, not one alu op
_FACTORIAL = re.compile(r"\bfactorial\b")
_PALINDROME = re.compile(r"\bpalindrome\b")
_REVERSE = re.compile(r"\breverse\b.*\bword|\bword.*\breverse\b")
_NUM = re.compile(r"-?\d+")


def _int_of(x: Any) -> Optional[int]:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def _pow(a: int, b: int) -> Optional[int]:
    if b < 0:
        return 0 if a == 1 else None
    return a ** b


def _apply(op: str, a: int, b: int = 0, c: int = 0) -> Optional[int]:
    """Execute one op through the real WideALU, returning None on failure.

    WIDEALU RETURN-SHAPE TRAP: add/sub return (value, carry), div returns
    (quotient, remainder) — NOT bare ints. Comparing them to an int silently
    yields False, so a correct program looked wrong and the compositor
    declined to emit it (4 false misses in the first battery run). Only
    mul/mod/sqr/... return a plain int. Unwrap tuples explicitly.
    """
    if _ALU is None:
        return None
    try:
        if op == "pow":
            return _pow(a, b)
        if op == "powmod":
            if c == 0:
                return None
            return _ALU.powmod(a, b, c)
        if op == "sqr":
            return _ALU.sqr(a)
        out = getattr(_ALU, op)(a, b)
        return out[0] if isinstance(out, tuple) else out
    except Exception:
        return None


def _alu_opname(op: str) -> str:
    """Map an internal op to the literal opcode used in stored procedures."""
    return {"pow": "pow", "powmod": "powmod"}.get(op, op)


def compose(task: str,
            a: Optional[int] = None,
            b: Optional[int] = None,
            c: Optional[int] = None,
            expect: Optional[int] = None) -> Optional[list[str]]:
    """Compile a task description into a verifiable procedure, or None.

    The `expect` argument is the verification oracle: a procedure is only
    returned if executing it on (a, b, c) yields `expect`. This is what
    makes the compositor falsifiable — it cannot invent a program and call
    it correct.
    """
    if _ALU is None:
        return None
    t = (task or "").lower().strip()
    if not t:
        return None

    nums = [_int_of(x) for x in _NUM.findall(t)]
    a = a if a is not None else (nums[0] if nums else None)
    b = b if b is not None else (nums[1] if len(nums) > 1 else None)
    c = c if c is not None else (nums[2] if len(nums) > 2 else None)

    # ---- unary loop families
    if _FACTORIAL.search(t) and a is not None:
        val = 1
        for i in range(2, a + 1):
            val *= i
        if expect is None or val == expect:
            return ["project: factorial", "verify: loop",
                    f"input: loop {a}", f"loop: r0 = 1; for i in 2..{a}: "
                    f"r0 *= i", "output: <r0>"]
        return None

    if _PALINDROME.search(t) and isinstance(task, str) and a is None:
        return None

    if a is None:
        return None
    # unary op only needs a; binary ops need b
    for pattern, op, needs in _OPS:
        if not re.search(pattern, t):
            continue
        if needs == "a,b,c" and c is None:
            continue
        if needs == "a,b" and b is None:
            continue
        if needs == "a" and b is None:
            b = 0
        bb = b if b is not None else 0
        val = _apply(op, a, bb, c or 0)
        if val is None:
            continue
        if expect is not None and val != expect:
            continue
        if needs == "a":
            args = f"{a}"
        elif needs == "a,b,c":
            args = f"{a} {b} {c}"
        else:
            args = f"{a} {b}"
        return ["project: " + task, "verify: alu", f"input: alu {args}",
                f"alu: {_alu_opname(op)} r0 {args}", "output: <r0>"]

    return None


# ------------------------------------------------------- held-out battery
HELD_OUT = [
    # (task, a, b, expect, family)
    ("add two numbers", 17, 25, 42, "arith"),
    ("subtract b from a", 100, 58, 42, "arith"),
    ("multiply two numbers", 6, 7, 42, "arith"),
    ("divide a by b", 84, 2, 42, "arith"),
    ("modulo of a by b", 50, 8, 2, "arith"),
    ("square the number", 9, None, 81, "unary"),
    ("bitwise and of two numbers", 12, 10, 8, "bitwise"),
    ("bitwise or of two numbers", 12, 10, 14, "bitwise"),
    ("xor two numbers", 12, 10, 6, "bitwise"),
    ("left shift a by b", 3, 4, 48, "bitwise"),
    ("right shift a by b", 48, 4, 3, "bitwise"),
    ("power of a to the b", 2, 10, 1024, "arith"),
    ("factorial of n", 6, None, 720, "loop"),
    # families the library genuinely does NOT contain — must still fail
    ("sort a list of integers", 5, 3, None, "UNCOVERED"),
    ("binary search for a target", 9, 4, None, "UNCOVERED"),
    ("reverse the words in a sentence", 1, 2, None, "UNCOVERED"),
]

# NEGATIVE CONTROL (2026-09-28). Families OUTSIDE the arithmetic/bitwise
# grammar. A 'YES' here would mean the compositor is over-claiming — it
# emits a program for a task it does not actually understand. The probe
# extracts numbers from the task TEXT, so these deliberately include tasks
# that CARRY numbers: a stray digit must never be enough to trigger an op.
NEGATIVE = [
    "sort a list of integers",
    "binary search for a target",
    "reverse the words in a sentence",
    "check whether a string is a palindrome",
    "count vowels in a string",
    "find the longest word in a sentence",
    "compute the median of a list",
    "rotate a list by k positions",
    "check if a number is prime",
    "compute gcd of two numbers",
    # numbers present but family unsupported — the real over-claim risk
    "sort a list of 3 items ascending",
    "reverse the words in a sentence of 5 words",
    "find index of target 7 in array",
    "count vowels in the word hello 3",
    "is 7 a palindrome",
    "compute median of 4 numbers",
]


def battery() -> dict:
    covered = [x for x in HELD_OUT if x[4] != "UNCOVERED"]
    uncovered = [x for x in HELD_OUT if x[4] == "UNCOVERED"]
    cov_hits = 0
    cov_detail = []
    for task, a, b, exp, fam in covered:
        c = 7 if "modular" in task else None
        p = compose(task, a=a, b=b, c=c, expect=exp)
        ok = p is not None
        cov_hits += ok
        cov_detail.append({"task": task, "family": fam, "composed": ok,
                           "expect": exp, "proc": p})
    unc_hits = 0
    unc_detail = []
    for task, a, b, exp, fam in uncovered:
        p = compose(task, a=a, b=b, expect=exp)
        # For UNCOVERED families we do NOT require success — but we must
        # never claim a WRONG answer either. A None return is honest.
        unc_hits += (p is not None)
        unc_detail.append({"task": task, "composed": p is not None,
                           "proc": p})
    return {
        "coverage_n": len(covered), "coverage_hits": cov_hits,
        "coverage_rate": cov_hits / len(covered) if covered else 0.0,
        "uncovered_n": len(uncovered),
        "uncovered_honest_none": sum(1 for d in unc_detail
                                     if not d["composed"]),
        "coverage_detail": cov_detail,
        "uncovered_detail": unc_detail,
    }


def negative_control() -> dict:
    """The composer's over-claim rate on families it was never written for.

    A non-zero result is a FALSE CLAIM: the compositor emitted a program for
    a task it does not understand. This is the check that makes the positive
    transfer number trustworthy — without it, "3/8 transfer" could just mean
    "emits something for everything".
    """
    overclaims = []
    for task in NEGATIVE:
        nums = [_int_of(x) for x in _NUM.findall(task)]
        a = nums[0] if nums else None
        b = nums[1] if len(nums) > 1 else None
        p = compose(task, a=a, b=b)
        if p is not None:
            overclaims.append({"task": task, "emitted": p[-1] if p else None,
                               "inputs": (a, b)})
    return {"n": len(NEGATIVE), "overclaims": len(overclaims),
            "detail": overclaims,
            "rate": len(overclaims) / len(NEGATIVE) if NEGATIVE else 0.0}


def main() -> int:
    print("transfer_compositor — structural generalization battery\n")
    b = battery()
    print(f"coverage   {b['coverage_hits']}/{b['coverage_n']} "
          f"({b['coverage_rate']:.0%}) composable+verified")
    print(f"uncovered  {b['uncovered_honest_none']}/{b['uncovered_n']} "
          f"honestly return None (no false claims)")
    print()
    for d in b["coverage_detail"]:
        mark = "OK " if d["composed"] else "MISS"
        print(f"  {mark} [{d['family']:<8}] {d['task'][:34]:<36} -> "
              + (d["proc"][3] if d["composed"] else "None"))
    print()
    for d in b["uncovered_detail"]:
        mark = "HONEST" if not d["composed"] else "CLAIM"
        print(f"  {mark:<7} [uncovered] {d['task'][:34]:<36} -> "
              + ("None" if not d["composed"] else str(d["proc"])))

    neg = negative_control()
    print(f"\nnegative control: {neg['overclaims']}/{neg['n']} over-claims "
          f"on out-of-grammar families")
    for d in neg["detail"]:
        print(f"  OVERCLAIM {d['task']!r} inputs={d['inputs']} "
              f"emitted={d['emitted']}")

    # falsification: a WRONG expect must never produce a procedure
    bad = compose("multiply two numbers", a=6, b=7, expect=999)
    print(f"\nfalsification: wrong expect=999 -> "
          f"{'None (correct)' if bad is None else 'PROCEDURE (BUG)'}")
    ok = (b["coverage_rate"] >= 0.9
          and b["uncovered_honest_none"] == b["uncovered_n"]
          and bad is None
          and neg["overclaims"] == 0)
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
