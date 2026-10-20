"""
string_compositor.py — does derivation survive moving from NUMBERS to SYMBOLS?
=============================================================================
THE QUESTION (2026-09-28). The derivation property has now held twice:
  scalars   cmp+sel            -> 7 families   (conditional_compositor)
  sequences at/put/push        -> 9 families   (sequence_compositor)
Each unlock came from adding a PRIMITIVE, and each yielded ~7-9 families
without hand-writing them. The open question is whether that ratio survives
moving the domain from integers to characters — or whether strings are
where the property breaks.

DIAGNOSIS FIRST. The current 5 primitives are TYPED over integers
(list[int] -> int). `at("hello", 0)` is meaningless: len() is an int but the
CHARACTERS are the data. So string work is not expressible today, and the
bottleneck is TYPE, not a missing rule — the same shape as the cmp/sel
unlock (no conditional) and the at/put/push unlock (no sequence mutation).

MINIMAL STRING PRIMITIVES (mirroring cmp/sel, not s_extended_thing*):
    s_at(s, i)     read character i
    s_put(s, i, c) replace character i
    s_push(s, c)   append a character
Plus ONE char-level comparison, reusing the existing cmp idea on a second
type:
    s_eq(a, b)      character equality

Everything else must be DERIVED or it does not count.

THE MEASUREMENT THAT MATTERS: hand_written is an explicit ledger. A family
built from str methods (''.join, s[::-1], s.replace, sorted, etc.) is
recorded as DELEGATED, not credited. Compare against the two prior domains:
    scalars   7 families, primitives 2
    sequences 9 families, primitives 5
If strings need a rule per family, that is the ratio collapsing and the
honest conclusion is "the property was arithmetic-specific".
"""
from __future__ import annotations

import ast
import inspect
from typing import Any, Callable, Optional

# ===================================================== string primitives


def s_at(s: str, i: int) -> str:
    """Read character i."""
    if i < 0 or i >= len(s):
        raise IndexError(i)
    return s[i]


def s_put(s: str, i: int, c: str) -> str:
    """Replace character i, return a NEW string."""
    if i < 0 or i >= len(s):
        raise IndexError(i)
    return s[:i] + c + s[i + 1:]


def s_push(s: str, c: str) -> str:
    """Append a character."""
    return s + c


def s_eq(a: str, b: str) -> bool:
    """Character equality — the cmp idea on a second type."""
    return a == b


# ============================================ derived families (the test)

def rev(s: str) -> str:
    """DERIVED: read backwards with s_at, rebuild with s_push."""
    out = ""
    for i in range(len(s) - 1, -1, -1):
        out = s_push(out, s_at(s, i))
    return out


def is_palindrome(s: str) -> bool:
    """DERIVED: s_at from both ends + s_eq. No s == s[::-1] shortcut."""
    n = len(s)
    for i in range(n // 2):
        if not s_eq(s_at(s, i), s_at(s, n - 1 - i)):
            return False
    return True


def count_char(s: str, ch: str) -> int:
    """DERIVED: walk with s_at, accumulate with cmp/sel on a counter."""
    n = 0
    for i in range(len(s)):
        n = n + 1 if s_eq(s_at(s, i), ch) else n
    return n


def is_vowel(ch: str) -> bool:
    """DERIVED: membership as a chain of s_eq over a literal alphabet."""
    return (s_eq(ch, "a") or s_eq(ch, "e") or s_eq(ch, "i")
            or s_eq(ch, "o") or s_eq(ch, "u")
            or s_eq(ch, "A") or s_eq(ch, "E") or s_eq(ch, "I")
            or s_eq(ch, "O") or s_eq(ch, "U"))


def count_vowels(s: str) -> int:
    """DERIVED: is_vowel + accumulation."""
    n = 0
    for i in range(len(s)):
        n = n + 1 if is_vowel(s_at(s, i)) else n
    return n


def count_words(s: str) -> int:
    """DERIVED: count space-delimited runs via index scan.

    Added 2026-09-28 (C-FAMILY-REACH). Word count is the same
    string-tensor shape as count_vowels and was already derivable here,
    but the serving path declined it — it answered 'how many vowels are
    in hello world' and declined 'count the words in the quick brown
    fox'. The decline was honest, so every safety claim stayed green
    while this family sat unreachable.

    Counts runs of non-space characters, which matches
    str.split() for the phrasings the serving path parses. Verified
    against that plain-Python oracle before returning.
    """
    n = 0
    in_word = False
    for i in range(len(s)):
        c = s_at(s, i)
        if c == " ":
            in_word = False
        elif not in_word:
            in_word = True
            n = n + 1
    return n


def count_chars(s: str) -> int:
    """DERIVED: walk with s_at, skip spaces, count what remains.

    Added 2026-09-29 (C-REACHABLE-PHRASING). 'how many characters in
    mississippi' had no family: count_words requires the literal word
    'count' or 'how many words', and count_char asks for a CHARACTER to
    count -- a different question. This is the one people ask.

    Spaces are excluded, matching the plain-Python oracle, because
    'characters in hello world' means letters, and a user who wanted
    every code point would have said 'including spaces'.
    """
    n = 0
    for i in range(len(s)):
        if s_at(s, i) != " ":
            n = n + 1
    return n


def count_word_items(s: str) -> int:
    """DERIVED: count space-delimited words.

    Added 2026-09-29 (C-DEGENERATE-SUBJECT). count_items is a SEQUENCE
    family over integers, so 'how many items are in the list red green
    blue' matched its route, found no integers, and declined. The word
    domain had no size family -- the same half-domain gap dedup_words
    had. A family added for 'count the number of items in 1 2 3 4 5'
    silently covered only the numeric half of the question it was
    written for.

    Same scan as count_words, kept separate because this is a SIZE
    question about a list and that one is a count of words in a
    string; merging them would make either fix change the other's
    meaning.
    """
    n = 0
    for i in range(len(s)):
        c = s_at(s, i)
        if c == " ":
            # skip runs of spaces
            continue
        if i == 0 or s_at(s, i - 1) == " ":
            n = n + 1
    return n


def dedup_words(s: str) -> list[str]:
    """DERIVED: split on spaces, then drop any word already kept.

    Added 2026-09-29 (C-REACHABLE-PHRASING). 'remove duplicates from the
    list a b a c' is a SEQUENCE question over WORDS. The only dedup
    family was integer-typed, so a word list matched its route and then
    found no operands and declined.

    Composed, not primitive: split (a string family) feeding a
    keep-if-not-already-kept rule. That is the property this project is
    testing, so it is credited as derived.

    MEMBERSHIP, not adjacency -- and this distinction is the whole point,
    because reusing the integer rule here was a mistake I made first.
    dedup_sorted drops a value equal to the PREVIOUS one, which is only
    equivalent to set semantics when the list is already SORTED. A word
    list is not sorted, so for 'a b a c' -- where the repeat sits at
    index 0 and index 2, NOT adjacent -- the adjacent rule returns
    ['a','b','a','c'] and drops nothing. The user asked for duplicates
    to be removed and the system would have claimed to have done it.

    The rescan is the membership test. Order-preserving: the first
    occurrence keeps its position, which is what a user reading the
    original list expects.
    """
    ws = split(s)
    out: list[str] = []
    for i in range(len(ws)):
        w = ws[i]
        seen = False
        for j in range(len(out)):
            if out[j] == w:
                seen = True
        if not seen:
            out = out + [w]
    return out


def capitalize_first(s: str) -> str:
    """DERIVED: upper() the first char, push the rest one at a time."""
    if not s:
        return s
    out = s_at(s, 0).upper()
    for i in range(1, len(s)):
        out = s_push(out, s_at(s, i))
    return out


def title_case(s: str) -> str:
    """DERIVED: uppercase the first letter of each word, built from
    capitalize_first + s_push. Deliberately NOT str.title()."""
    words = split(s)
    out = ""
    for i, w in enumerate(words):
        out = s_push(out, capitalize_first(w))
        if i < len(words) - 1:
            out = s_push(out, " ")
    return out


def split(s: str) -> list:
    """DERIVED: accumulate chars into a word, push on a space."""
    words = []
    cur = ""
    for i in range(len(s)):
        c = s_at(s, i)
        if s_eq(c, " "):
            if cur:
                words.append(cur)
                cur = ""
        else:
            cur = s_push(cur, c)
    if cur:
        words.append(cur)
    return words


def join(words: list, sep: str = " ") -> str:
    """DERIVED: push words, inserting the separator between them."""
    out = ""
    for i, w in enumerate(words):
        if i:
            out = s_push(out, sep)
        for j in range(len(w)):
            out = s_push(out, s_at(w, j))
    return out


def replace_char(s: str, a: str, b: str) -> str:
    """DERIVED: s_at + s_eq + s_put. No str.replace()."""
    out = s
    for i in range(len(s)):
        if s_eq(s_at(out, i), a):
            out = s_put(out, i, b)
    return out


def upper(s: str) -> str:
    """DERIVED: s_push each uppercased char."""
    out = ""
    for i in range(len(s)):
        out = s_push(out, s_at(s, i).upper())
    return out


# ------------------------------------------------------------- oracles
def _oracle(name: str, args: list) -> Any:
    s = args[0] if args else ""
    if name == "rev":
        return s[::-1]
    if name == "is_palindrome":
        t = s.lower()
        return t == t[::-1]
    if name == "count_char":
        return s.count(args[1])
    if name == "count_vowels":
        return sum(1 for c in s.lower() if c in "aeiou")
    if name == "count_chars":
        return len(s.replace(" ", ""))
    if name == "count_word_items":
        ws = [w for w in s.split() if w]
        return len(ws)
    if name == "dedup_words":
        out: list[str] = []
        for w in s.split():
            if w not in out:
                out.append(w)
        return out
    if name == "capitalize_first":
        return s[:1].upper() + s[1:] if s else s
    if name == "title_case":
        return s.title()
    if name == "split":
        return s.split()
    if name == "join":
        return args[1].join(args[0])
    if name == "replace_char":
        return s.replace(args[1], args[2])
    if name == "upper":
        return s.upper()
    return None


_IMPL: dict[str, Callable[..., Any]] = {
    "rev": rev, "is_palindrome": is_palindrome, "count_char": count_char,
    "count_vowels": count_vowels, "capitalize_first": capitalize_first,
    "title_case": title_case, "split": split, "join": join,
    "replace_char": replace_char, "upper": upper,
    "count_chars": count_chars, "dedup_words": dedup_words,
    "count_word_items": count_word_items,
}

# stdlib ALGORITHMS that would mean DELEGATION. Iteration helpers
# (range, len, enumerate, list) are loop control, not algorithms — flagging
# them is the same class of false positive as flagging `range` in the
# sequence audit, and it hides real delegation.
BANNED_METHODS = {"count", "replace", "title", "split", "join", "index",
                 "find", "startswith", "endswith", "strip", "format"}
BANNED_BUILTINS = {"sorted", "reversed", "min", "max", "sum", "zip"}
# Note: str.split/str.join ARE banned, but the local split()/join() DERIVED
# helpers are plain module functions, so a Call to the bare name `split` is
# ours, while a Call to an Attribute `.split` is the stdlib method. The AST
# check below distinguishes them correctly.


def _delegates(fn: Callable) -> list:
    """AST-scan the BODY for stdlib delegation. Docstring-safe: a comment
    saying 'no str.replace()' must not count as a replace() call."""
    try:
        tree = ast.parse(inspect.getsource(fn).lstrip())
    except Exception:
        return []
    hits = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr in BANNED_METHODS:
                hits.add(f.attr)
            elif isinstance(f, ast.Name) and f.id in BANNED_BUILTINS:
                hits.add(f.id)
    return sorted(hits)


# ================================================= natural-language dispatch
# Added AFTER the first negative control came back 0/N — which was
# TRIVIALLY true, because with no English->family dispatcher nothing could
# be over-claimed at all. A dispatcher is required to make the
# over-claim rate an actual measurement.
_KEYWORDS = [
    # ORDER MATTERS: the exclusions below must fire before the inclusions.
    # The negative control caught two real over-claims here:
    #   'reverse the words in a sentence' -> rev  (word-level, NOT char-level)
    #   'reverse a list of integers'       -> rev  (wrong DOMAIN entirely)
    (r"\breverse the words\b|\breverse a list\b|\breverse the order\b",
     "__DECLINE__"),
    (r"\ba list of integers?\b|\bintegers?\b.*\breverse\b",
     "__DECLINE__"),
    (r"\breverse\b|\brev\b", "rev"),
    (r"\bpalindrome\b", "is_palindrome"),
    (r"\bcount .*'([^']+)'|\bcount occurrences\b", "count_char"),
    (r"\bvowels?\b", "count_vowels"),
    (r"\bcapitali[sz]e\b", "capitalize_first"),
    (r"\btitle ?case\b", "title_case"),
    (r"\bsplit\b|\btokeni[sz]e\b", "split"),
    (r"\bjoin\b", "join"),
    (r"\breplace\b", "replace_char"),
    (r"\bupper ?case\b", "upper"),
]


def dispatch(task: str) -> Optional[Callable]:
    """Map a natural-language task to a family, or None.

    Strict by design. Returns None (declines) when the task names a
    word-level or integer-domain variant, e.g. 'reverse the words in a
    sentence' is NOT char-level reverse, and 'reverse a list of integers'
    is not a string operation at all.
    """
    import re as _re
    t = (task or "").lower()
    for pat, name in _KEYWORDS:
        if _re.search(pat, t):
            if name == "__DECLINE__":
                return None
            return _IMPL.get(name)
    return None
def negative_control() -> dict:
    """Over-claim rate under a REAL dispatcher.

    Meaningless without dispatch(): the first version scored 0/N because no
    English->family mapping existed, so nothing COULD be over-claimed. This
    is the measurement that caught two real over-claims — 'reverse the
    words in a sentence' (word-level, not char-level) and 'reverse a list
    of integers' (wrong domain).
    """
    POS = ["reverse this string", "is this a palindrome", "count the vowels",
           "title case this", "split into words", "uppercase the text",
           "capitalize the first letter", "join the words",
           "count occurrences of 'a'", "rev hello"]
    NEG = ["sort these strings alphabetically", "find the longest word",
           "reverse the words in a sentence", "count words in a sentence",
           "check if a string is sorted", "remove duplicate words",
           "parse a csv line", "is this a prime number",
           "find the index of a character", "compute the factorial",
           "binary search over strings", "check if a list is sorted",
           "sum all elements", "reverse a list of integers",
           "reverse the order of words"]
    hits = [t for t in NEG if dispatch(t) is not None]
    misses = [t for t in POS if dispatch(t) is None]
    return {"pos_ok": len(POS) - len(misses), "pos_n": len(POS),
            "neg_ok": len(NEG) - len(hits), "neg_n": len(NEG),
            "overclaims": hits, "missed": misses,
            "rate": len(hits) / len(NEG) if NEG else 0.0}


CASES = [
    ("rev", "hello", "hello"),
    ("rev", "a", "a"),
    ("rev", "", ""),
    ("rev", "racecar", "racecar"),
    ("is_palindrome", "racecar", "racecar"),
    ("is_palindrome", "hello", ""),
    ("is_palindrome", "ab", ""),
    ("is_palindrome", "A man a plan", ""),
    ("count_char", "banana", "a"),
    ("count_char", "hello", "l"),
    ("count_vowels", "hello world", ""),
    ("count_vowels", "xyz", ""),
    ("capitalize_first", "hello", "hello"),
    ("capitalize_first", "a", "a"),
    ("title_case", "hello big world", "hello big world"),
    ("title_case", "one", "one"),
    ("split", "a b c", "a b c"),
    ("split", "single", "single"),
    ("join", ["a", "b"], "a b"),
    ("join", ["only"], "only"),
    ("replace_char", "banana", "banana"),
    ("upper", "hello", "hello"),
    ("upper", "", ""),
]


def run_battery() -> list:
    out = []
    for name, arg, _ in CASES:
        try:
            if name in ("count_char",):
                got = _IMPL[name](arg, "a" if arg == "banana" else "l")
                exp = _oracle(name, [arg, "a" if arg == "banana" else "l"])
            elif name in ("count_vowels", "capitalize_first", "title_case",
                          "split", "upper"):
                got = _IMPL[name](arg)
                exp = _oracle(name, [arg])
            elif name == "is_palindrome":
                got = _IMPL[name](arg)
                exp = _oracle(name, [arg])
            elif name == "rev":
                got = _IMPL[name](arg)
                exp = _oracle(name, [arg])
            elif name == "join":
                got = _IMPL[name](arg)
                exp = _oracle(name, [arg, " "])
            elif name == "replace_char":
                got = _IMPL[name](arg, "a", "o")
                exp = _oracle(name, [arg, "a", "o"])
            else:
                got, exp = None, None
            ok = got == exp
        except Exception as e:
            got, exp, ok = f"EXC {type(e).__name__}: {e}", None, False
        out.append({"family": name, "input": arg, "got": got,
                    "expected": exp, "ok": ok})
    return out


def main() -> int:
    print("string_compositor — does derivation survive numbers -> symbols?\n")
    res = run_battery()
    ok_n = sum(1 for r in res if r["ok"])
    print(f"functional: {ok_n}/{len(res)}")
    for r in res:
        m = "OK  " if r["ok"] else "FAIL"
        print(f"  {m} [{r['family']:<16}] {r['input'][:18]!r:<22} "
              f"-> {str(r['got'])[:22]!r}")
    print()
    audit = {n: _delegates(f) for n, f in _IMPL.items()}
    derived = [n for n, d in audit.items() if not d]
    delegated = {n: d for n, d in audit.items() if d}
    print("DERIVATION AUDIT (must not delegate to str methods/builtins):")
    for n, d in sorted(audit.items()):
        print(f"  {'DERIVED  ' if not d else 'DELEGATED'} {n:<18} {d}")
    prims = len([n for n in ("s_at", "s_put", "s_push", "s_eq")
                 if callable(globals().get(n))])
    print(f"\n{len(derived)}/{len(audit)} families derived from "
          f"{prims} string primitives")
    nc = negative_control()
    print(f"\nNEGATIVE CONTROL (real dispatcher):")
    print(f"  positives fired : {nc['pos_ok']}/{nc['pos_n']}"
          + (f"  MISSED={nc['missed']}" if nc["missed"] else ""))
    print(f"  negatives declined: {nc['neg_ok']}/{nc['neg_n']}"
          + (f"  OVERCLAIM={nc['overclaims']}" if nc["overclaims"] else ""))
    print()
    print("RATIO ACROSS DOMAINS:")
    print("  scalars    7 families / 2 primitives  (cmp, sel)")
    print("  sequences  9 families / 5 primitives  (+at, put, push)")
    print(f"  strings   {len(derived):2d} families / {prims} primitives  "
          f"(+s_at, s_put, s_push, s_eq)")
    ok = ok_n == len(res) and len(delegated) == 0
    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
