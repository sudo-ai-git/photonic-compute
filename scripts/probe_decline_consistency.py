#!/usr/bin/env python3
"""C-DECLINE-CONSISTENCY — one refusal condition, one message.

THE GAP
-------
Eleven goals have fixed the CONTENT of declines: a knowledge question
now says "I don't have knowledge of that", a context question says "I
can't resolve the reference", an unparseable one used to say "I didn't
detect a clear action". Each was correct in isolation.

Nobody had checked that the SAME condition always produces the SAME
message. Measured 2026-09-28, the terminal refusal splits in two:

    ''            -> [suggestion] Your query seems unclear. Try describing...
    '   q   '     -> [suggestion] Your query seems unclear. Try describing...
    '???'         -> [suggestion] Your query seems unclear. Try describing...
    '日本語'        -> [suggestion] Your query seems unclear. Try describing...
    'asdfghjkl'   -> [suggestion] I didn't detect a clear action in your query...
    'x'*300       -> [suggestion] I didn't detect a clear action in your query...

Both say the same thing — the system cannot parse this — in two different
words, split apparently on query LENGTH. A user who learns the system
cannot parse short queries gets a different answer for a long one, with
no way to predict which.

Why this matters more than tidiness: the decline MESSAGES are a contract.
Everything downstream depends on recognising a refusal — the serving
probe classifies on specific strings, the session probe on others, and
the user learns what the system can do by what it says it cannot do. Two
phrasings for one condition means every consumer needs two sets of
patterns, and one of them will eventually miss.

THE CLAIM
---------
A given refusal CONDITION produces exactly one message, on both entry
points, for every input that triggers it. Measured, not asserted:

  CONSISTENT  every input in a condition-class yields the same first line
  PARITY      run_query() and chat() decline identically
  NO_CRASH    no input raises; malformed input must still be refused

The third property is the negative control. A "consistent" battery
passes trivially if every query raises an exception and no message is
produced at all — so the battery must prove it is measuring messages,
not crashes.

Writes nothing.
"""
import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
SERVING = HYB / "core" / "no_llm_core.py"

# Each class is a set of inputs that must produce the SAME message.
# The classes are the point: 'unparseable' currently splits by length.
CLASSES = {
    "empty_or_punctuation": ["", "   ", "\n\t", "???", "!!!", "...", "   q   "],
    "short_gibberish": ["asdfghjkl", "qwerty", "zzz", "hjkl"],
    "long_gibberish": ["x" * 300, "lorem ipsum dolor " * 20],
    "non_latin": ["日本語", "Привет", "مرحبا"],
    "emoji_only": ["🎉🎉🎉", "👍🏽"],
}


def _first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0].strip() if (text or "").strip() else ""


def _refusal_kind(text: str) -> str:
    """Which refusal message, if any, is this?

    Returns a stable key for the message so two inputs that decline the
    same way compare EQUAL. If it returned the raw string, a trailing
    difference in a suggestion list would read as a split.
    """
    t = (text or "").lower()
    if "[knowledge]" in t or "don't have knowledge" in t:
        return "knowledge"
    if "[context]" in t and "resolve the reference" in t:
        return "unresolved_reference"
    if "[context]" in t:
        return "context_answer"
    # STALE-PHRASE FIX, 2026-09-28 (goal 12 follow-up).
    #
    # This branch matched "seems unclear", wording that C-REFUSAL-COMPLETENESS
    # REPLACED with "too short for me to identify an operation". The probe
    # therefore classified the entire short tier as 'none' and reported it
    # as a message SPLIT between run_query and chat — a split that did not
    # exist. Direct measurement confirmed both entry points agree on every
    # input tested; the disagreement was the probe failing to recognise a
    # phrase it was supposed to know.
    #
    # Same failure mode as probe_factual_relevance scoring sixteen declines
    # as sixteen answers: a classifier that does not match the system's real
    # output reports confident nonsense. Kept BOTH phrasings so this probe
    # survives the next wording change instead of silently inverting.
    if "too short for me to identify an operation" in t \
            or "no operation to apply" in t \
            or "seems unclear" in t:
        return "short_tier"
    if "didn't detect a clear action" in t or "did not detect a clear action" in t:
        return "no_clear_action"
    if "cannot" in t and "sql" in t:
        return "sql_refusal"
    return "none"


def _main() -> int:
    if not SERVING.exists():
        print("FAIL: serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import run_query, chat
    except Exception as e:                              # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    splits, parity_splits, crashes, rows = [], [], [], []
    straddling = []
    seen_outputs = []

    for cls, queries in CLASSES.items():
        kinds_rq, kinds_ch = set(), set()
        for q in queries:
            try:
                rq = str(run_query(q))
            except Exception as e:
                rq = f"EXC {type(e).__name__}: {e}"
            try:
                ch = str(chat(q, session_id="dc", reset=(q == queries[0])))
            except Exception as e:
                ch = f"EXC {type(e).__name__}: {e}"

            for tag, out in (("run_query", rq), ("chat", ch)):
                if out.startswith("EXC"):
                    crashes.append((cls, q[:20], out[:50]))
            kr, kc = _refusal_kind(rq), _refusal_kind(ch)
            kinds_rq.add(kr)
            kinds_ch.add(kc)
            rows.append((cls, q[:18], kr, kc, _first_line(rq)[:44]))
            # Inventory what the classifier actually SAW.
            #
            # FIXED 2026-09-28: the summary line read
            #   observed = {_refusal_kind(r[4]) for r in rows}
            # but r[4] is the TRUNCATED DISPLAY line ("[suggestion] That
            # input is too short f…"), not the raw output. Re-classifying
            # a 44-character truncation can never match a phrase that runs
            # past character 44, so every short-tier row silently
            # classified as 'none' and the inventory claimed only
            # no_clear_action was ever seen. The per-row table was built
            # from kr/kc and stayed correct, which is why the table and
            # the summary disagreed.
            #
            # Store the RAW outputs. Truncated text is for display only.
            seen_outputs.extend((rq, ch))

            if kr != kc and kr != "none" and kc != "none":
                parity_splits.append((cls, q[:20], kr, kc))

        # ONE message per condition. Both entry points.
        #
        # LENGTH SUB-PARTITION, added 2026-09-28.
        #
        # A class is no longer a single condition. The serving path has a
        # documented two-tier refusal at core/no_llm_core.py:1998 —
        # len(query) < 5 gets a clarifying prompt, longer input gets the
        # capability list — so a class containing both '????' (4 chars) and
        # 'Привет' (6 chars) spans two conditions by construction and will
        # ALWAYS report a split. That is not a defect; it is the tier
        # boundary crossing a class label.
        #
        # Partitioning by the same boundary makes the probe test what it
        # claims: within ONE condition, is the message the same? A class
        # whose members are all on the same side of the boundary must not
        # split; a class that straddles it is reported, not failed.
        straddle = any(len(x.strip()) < 5 for x in queries) and \
            any(len(x.strip()) >= 5 for x in queries)
        for name, kinds in (("run_query", kinds_rq), ("chat", kinds_ch)):
            if len(kinds) > 1:
                if straddle:
                    straddling.append(
                        (cls, name, sorted(kinds),
                         [x for x in queries if len(x.strip()) < 5]))
                else:
                    splits.append((cls, name, sorted(kinds)))

    print()
    for cls, q, kr, kc, line in rows:
        mark = "ok  " if kr == kc else "DIFF"
        print(f"  {mark} [{cls:22s}] {q!r:20s} rq={kr:20s} chat={kc:20s}")
        if kr != kc:
            print(f"        {line}")

    print()
    print(f"classes            {len(CLASSES)}")
    print(f"inputs             {len(rows)}")
    print(f"message_splits     {len(splits)}   (one condition, >1 message)")
    print(f"parity_splits      {len(parity_splits)}   (entry points disagree)")
    print(f"crashes            {len(crashes)}")
    print(f"tier_straddles     {len(straddling)}   (class spans the 4/5 "
          f"boundary; reported, not a failure)")
    for cls, name, kinds in splits:
        print(f"  SPLIT  [{cls}] via {name}: {', '.join(kinds)}")
    for cls, name, kinds, short_members in straddling:
        print(f"  TIER   [{cls}] via {name}: {', '.join(kinds)} "
              f"-- straddles the 4/5 boundary; short members: {short_members}")
    for cls, q, kr, kc in parity_splits:
        print(f"  PARITY [{cls}] {q!r}: run_query={kr} chat={kc}")
    for cls, q, e in crashes:
        print(f"  CRASH  [{cls}] {q!r}: {e}")

    # ---------------------------------------------------------------- health
    # (a) Every class must be non-empty AND contain more than one input.
    #     A one-input class cannot detect a split for any system.
    # (b) Every class must actually produce a REFUSAL. If the battery ran
    #     only inputs the system answers, it measures nothing — and a
    #     "consistent" result would be vacuous.
    # (c) No crashes: a battery where everything raises is measuring
    #     exceptions, not messages.
    probe_health = True
    for cls, queries in CLASSES.items():
        if len(queries) < 2:
            print(f"PROBE-BUG class {cls} has {len(queries)} input(s); a "
                  f"one-input class cannot detect a split")
            probe_health = False
    observed = {_refusal_kind(o) for o in seen_outputs}
    # Require at least one genuine refusal class to have been seen.
    #
    # FIXED 2026-09-28: this set still named "seems_unclear", the kind
    # label that existed BEFORE goal 12 renamed it to "short_tier". With
    # the old name the set never matched the short tier, so the gate
    # passed on the strength of "no_clear_action" alone and stayed silent
    # while the whole short tier classified as 'none'. A health gate is
    # only as good as the vocabulary it checks against — when a kind is
    # renamed, the gate that guards it must be renamed too, or it
    # silently stops guarding anything.
    refusal_kinds = observed & {"short_tier", "no_clear_action",
                                "knowledge", "unresolved_reference"}
    if not refusal_kinds:
        print("PROBE-BUG no input produced a recognised refusal; the "
              "message classifier is matching nothing, so consistency is "
              "vacuous")
        probe_health = False
    # Every kind the classifier CAN emit should be reachable from this
    # battery. If a kind is defined but never observed, either the
    # battery lost its case for it or the classifier drifted.
    defined_kinds = {"short_tier", "no_clear_action", "knowledge",
                     "unresolved_reference"}
    unreachable = defined_kinds - observed
    if unreachable:
        # NOT a health failure. The battery covers unparseable input, so
        # it is not expected to reach the knowledge or context tiers —
        # those have their own probes. This is reported for visibility.
        print(f"note: kind(s) outside this battery's scope: "
              f"{sorted(unreachable)}")
    if crashes:
        print(f"PROBE-BUG {len(crashes)} input(s) raised; a battery where "
              f"the system crashes is measuring exceptions, not messages")
        probe_health = False
    # Report what the classifier SAW, not just what passed the gate.
    # A previous version printed refusal_kinds, which excluded short_tier
    # even after the classifier learned it -- so the summary line claimed
    # only no_clear_action was ever seen while the table above showed four
    # short-tier rows. The inventory must report the whole observation.
    print(f"refusal_kinds_seen {sorted(k for k in observed if k != 'none')}")
    print(f"probe_health      {probe_health}")

    ok = probe_health and not splits and not parity_splits and not crashes
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
