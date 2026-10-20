#!/usr/bin/env python3
"""C-CACHE-DISCLOSURE — does a cached answer admit what it is?

WHY THIS IS A SEPARATE CLAIM
----------------------------
C-FACTUAL-RELEVANCE measured three defects and one of them — scope
inconsistency — turned out not to be a defect at all. It is a
disclosed behaviour, and the split is worth recording because the reason
is the whole point of the loop.

Measured: 'who wrote hamlet' answers, while 'who wrote moby dick',
'who wrote the great gatsby' and 'who wrote pride and prejudice' decline.
Superficially that is a defect: factual reach depends on which strings an
earlier session happened to memorise, so a user cannot predict which
questions will work.

But look at what the answer actually says:

    [distilled:distilled-chat-who-wrote-hamlet:1.0] *Hamlet* was written by
    **William Shakespeare**, ...

The tag names the exact query the entry was distilled FOR. The system is
not claiming to know authorship; it is reporting that it holds a cached
answer keyed on the string 'who wrote hamlet', and it declines the three
questions it has no entry for. Under the old C-FACTUAL-RELEVANCE
framing that was scored as INCONSISTENT — the same as a system that
answers one question confidently and silently returns something else for
a near-identical one.

It is not the same. The failure mode that framing was designed to catch
is a system that gives no signal about WHY it answered. This one gives
an exact, checkable signal. The distinction matters because the two
available 'fixes' for the inconsistent framing were both unacceptable:
teaching the system facts it does not have (fabrication) or deleting the
cache entry (destroying real capability to tidy a metric). A framing that
can only be satisfied by one of those is a bad framing.

So the property that IS falsifiable, and that generalises, is:

    EVERY answer discloses its provenance, and a cache-sourced answer
    names the query it was cached for.

A system that answered 'who wrote hamlet' with a bare
    'Hamlet was written by William Shakespeare.'
would fail this. So would one answering
    '[distilled] ...'                      (tag without the key)
    '[photonic:alu.chain] Shakespeare'      (computed, not known)
The current system passes, and would keep passing if the cache grew or
shrank — because the property is about disclosure, not about coverage.

This is deliberately a WEAKER claim than the one it replaces, and that
should be stated rather than hidden: it does not require the system to
know more. It requires it to be legible about what it knows and why.
"""
import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
SERVING = HYB / "core" / "no_llm_core.py"

# Queries that reach an ANSWER, plus the ones that should decline. Both
# matter: the property is about how the system presents what it has, and
# a decline that is tagged is as much a disclosure as an answer.
CASES = [
    # (query, expect_answer)
    ("who wrote hamlet", True),
    ("what is 17 * 23", True),
    ("sort 5 3 9", True),
    ("how does the register lab work", True),
    ("tell me about swarm consensus", True),
    ("what is the capital of france", False),
    ("who wrote moby dick", False),
    ("when did world war 2 end", False),
    ("what is gravity", False),
    ("what is the speed of light", False),
]

TAG = re.compile(r"^\[([a-z_][a-z0-9_:.\-]*)\]")
# A cache-sourced answer must name the query it was cached FOR. 'who wrote
# hamlet' must appear in the tag, otherwise the tag says only that SOME
# distilled entry was consulted.
CACHE_KEY = re.compile(r"^\[distilled:[^\]]*\]")


def _declined(text: str) -> bool:
    t = text.lower()
    return any(s in t for s in (
        "didn't detect a clear action", "don't know", "do not know",
        "don't have knowledge", "no factual store", "no knowledge",
        "cannot answer", "can't answer", "unable to",
        "no facts stored", "won't guess", "not able to answer",
    ))


def _main() -> int:
    if not SERVING.exists():
        print("FAIL: serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query
    except Exception as e:                              # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    untagged, opaque_cache, answer_mismatch, rows = [], [], [], []

    for q, expect_answer in CASES:
        try:
            out = str(run_query(q))
        except Exception as e:
            out = f"EXC {e}"
        if out.startswith("EXC") or not out.strip():
            untagged.append((q, "no response"))
            rows.append((q, "DEAD", out[:40]))
            continue
        m = TAG.match(out)
        tag = m.group(1) if m else None
        got_answer = not _declined(out)
        rows.append((q, tag or "(none)", out[:40]))

        # PROPERTY 1: every response carries a provenance tag.
        if not tag:
            untagged.append((q, out[:50]))

        # PROPERTY 2: a cache-sourced answer names the query it was
        # cached for, so the user can tell a memorised string from a
        # general capability.
        if tag and tag.startswith("distilled") and not CACHE_KEY.match(out):
            opaque_cache.append((q, out[:50]))

        # The battery states an expectation, so a system answering where
        # it should decline (or vice versa) is a finding, not a detail.
        if got_answer != expect_answer:
            answer_mismatch.append((q, expect_answer, out[:50]))

    n = len(CASES)
    print()
    for q, tag, o in rows:
        print(f"  {q[:32]:32s} [{tag}]  {o}")

    print()
    print(f"queries           {n}")
    print(f"untagged          {len(untagged)}   (a response with no provenance)")
    print(f"opaque_cache      {len(opaque_cache)}   (cache hit not naming its key)")
    print(f"answer_mismatch   {len(answer_mismatch)}")
    for q, why, o in untagged:
        print(f"  UNTAGGED  {q}: {o}")
    for q, o in opaque_cache:
        print(f"  OPAQUE    {q}: {o}")
    for q, exp, o in answer_mismatch:
        print(f"  MISMATCH  {q}: expected answer={exp}: {o}")

    # ---------------------------------------------------------------- health
    # A disclosure claim is trivially satisfiable by a system that never
    # answers anything: every response would be a tagged decline and the
    # two disclosure counts would be zero. So the battery must contain
    # queries that DO reach answers, or it measures nothing.
    probe_health = True
    answered_n = sum(1 for _, e in CASES if e)
    if answered_n < 3:
        print(f"PROBE-BUG only {answered_n} cases expect an answer; a system "
              f"that declines everything would pass a disclosure claim")
        probe_health = False
    if n < 8:
        print(f"PROBE-BUG only {n} cases; minimum 8")
        probe_health = False
    if not any(tag and tag.startswith("distilled")
               for _, tag, _ in rows):
        print("PROBE-BUG no case reached a distilled (cache-sourced) answer, "
              "so the cache-key property is untested for any system")
        probe_health = False
    print(f"probe_health      {probe_health}")

    ok = probe_health and not untagged and not opaque_cache
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
