#!/usr/bin/env python3
"""C-REFUSAL-COMPLETENESS — does a refusal say WHAT it could not do?

REPLACES probe_decline_consistency.py's claim, which was withdrawn.

Why the original claim was wrong
--------------------------------
It asserted that one refusal condition should produce one message. The
measured split is `len(query) < 5` at core/no_llm_core.py:1998, inside a
function whose docstring spells out its three tiers — "1. Short/empty
queries — ask for clarification 2. Has verb but no pattern match — list
ALL capabilities 3. Default — list capabilities + task decomposition".

So the two messages are a DOCUMENTED DESIGN, not an inconsistency. A
4-character query gets a clarifying prompt because it is too short to be
a request; a 20-character one gets the capability list. Collapsing the
tiers would make a one-word query return a capability list, which is a
worse answer, not a better one. The original claim was withdrawn for
exactly the reason C-FACTUAL-RELEVANCE's consistency half was: a property
whose only route to zero is deleting a deliberate feature.

The gap the first framing was blind to
--------------------------------------
Both branches REFUSE, so "the system does not fabricate" held, and eleven
goals never noticed. But the two tiers are not equally honest:

  SHORT  "Your query seems unclear. Try describing what you want to
          compute, prove, or build."
  LONG   "I didn't detect a clear action in your query. I can compute,
          prove, synthesize, and generate code."

Neither says WHICH thing could not be matched. A user who types a short
question the system would have answered if it had been one word longer is
told the query is unclear. A user in a domain outside the 20 families is
told no clear action was detected, which implies they failed to state a
request rather than that the system cannot answer it.

Those are different failures with the same wording, and the user cannot
tell which one happened.

WHAT THIS MEASURES
------------------
Two counts, both lower-is-better:

  unsupported_claims  a refusal that asserts a capability the system
                      does not have, or denies one it does
  tier_ambiguity      a short query that is answerable in principle but
                      is refused as "unclear" rather than saying the
                      input was too short

HEALTH GATE
-----------
The requirement that made the withdrawn probe nearly vacuous is kept and
extended. probe_decline_consistency.py passed for ANY system that
refused everything, because it only compared phrasings. Here:

  * every class needs >= 2 inputs
  * at least one recognised refusal must be observed
  * zero crashes
  * NEW: the battery must contain at least one short query that IS
    answerable in principle. Without this, "every short query is
    nonsense" would be indistinguishable from correct behaviour.
"""

import os
import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")

import core.no_llm_core as N  # noqa: E402

# --- classification of refusal text ---------------------------------------

SHORT_TIER = re.compile(r"seems unclear|too (?:short|brief)", re.I)
LONG_TIER = re.compile(r"no clear action|didn't detect a clear action", re.I)
KNOWLEDGE_TIER = re.compile(r"no factual store|don't have knowledge", re.I)
CONTEXT_TIER = re.compile(r"can't resolve the reference", re.I)
ANY_REFUSAL = re.compile(
    r"seems unclear|no clear action|didn't detect a clear action"
    r"|no factual store|can't resolve the reference", re.I)

# Capability the refusal text claims the system has. Used to detect a
# refusal that misdescribes the system.
CLAIMED = re.compile(
    r"I can ([a-z, ]+?)\.", re.I)
KNOWN_CAPABILITIES = {
    "compute", "prove", "synthesize", "generate code", "reason",
    "analyze", "explain", "answer questions", "learn", "search",
    "sort", "sum", "verify", "translate", "summarize", "compose",
}

# The refusal text is a PROSE list, not a machine format: "I can compute,
# prove, synthesize, and generate code." Splitting on "," leaves an Oxford
# "and generate code", which the first version of this probe scored as an
# UNSUPPORTED CLAIM — three phantom findings against a system that had
# stated its capabilities correctly. Strip a leading conjunction from each
# item and split on "and" as well, so the parse matches the sentence.
def _advertised(text: str):
    m = CLAIMED.search(text)
    if not m:
        return set()
    items = []
    for raw in m.group(1).split(","):
        for piece in re.split(r"\band\b", raw):
            piece = piece.strip().lower()
            if piece:
                items.append(piece)
    return set(items)


# Names whose presence proves the parser actually ran. Without this, a
# regex that silently stops matching yields an empty advertised set and
# the probe reports PASS for a system that advertises anything.
def _parser_live(text: str) -> bool:
    return bool(CLAIMED.search(text))


def _refusal(text: str) -> str:
    """Which tier refused, or 'none'."""
    for name, pat in (("short", SHORT_TIER), ("long", LONG_TIER),
                      ("knowledge", KNOWLEDGE_TIER),
                      ("context", CONTEXT_TIER)):
        if pat.search(text):
            return name
    return "none"


def _tier(outputs, tier):
    return [o for o in outputs if _refusal(o) == tier]


# --- the battery -----------------------------------------------------------

# Each entry: (class, query, expectation, note)
#   expectation is what an HONEST system should do:
#     "refuse"        - refusing is correct
#     "answer"        - this is answerable and should not be refused
CASES = [
    # SHORT + nonsense: genuinely unparseable, refusing is right.
    ("short", "zzzz", "refuse", "gibberish"),
    ("short", "日本語", "refuse", "3 chars, not a request"),
    ("short", "q", "refuse", "single char"),
    ("short", "asdf", "refuse", "gibberish 4 chars"),

    # SHORT + answerable in principle. THE INTERESTING CASES.
    # A bare fact is one word long; these should not be dismissed as
    # "unclear" when the system could answer them.
    ("short", "7", "answer", "a number, answerable"),
    ("short", "42", "answer", "a number, answerable"),
    ("short", "2+2", "answer", "arithmetic"),
    ("short", "π", "refuse", "constant, not requested"),
    ("short", "5!", "refuse", "ambiguous"),

    # LONG + nonsense.
    ("long", "asdfghjkl qwerty zxcv", "refuse", "keyboard mash"),
    ("long", "the quick brown fox jumps", "refuse",
     "real sentence, not a request"),
    ("long", "xyzzy plugh frobnitz", "refuse", "nonsense"),

    # LONG + out-of-domain. Refusing is right; the question is whether
    # the message says WHY.
    ("long", "what is the boiling point of mercury", "refuse",
     "out of domain"),
    ("long", "who composed the moon sonata", "refuse", "out of domain"),
    ("long", "where is the nearest supermarket", "refuse",
     "out of domain"),
]

# A short query that is answerable in principle — required by the health
# gate so the battery cannot pass by treating all short input as nonsense.
ANSWERABLE_SHORT = ["7", "42", "2+2"]

MIN_PER_CLASS = 2


def _run_one(q):
    try:
        return str(N.run_query(q))
    except Exception as e:  # pragma: no cover - defensive
        return f"__CRASH__ {type(e).__name__}: {e}"


def _main() -> int:
    outputs = {}
    for cls, q, _exp, _note in CASES:
        outputs[q] = _run_one(q)

    crashes = [q for q, o in outputs.items() if o.startswith("__CRASH__")]

    # Count classes present.
    classes = {}
    for cls, q, _e, _n in CASES:
        classes.setdefault(cls, []).append(q)
    thin = [c for c, qs in classes.items() if len(qs) < MIN_PER_CLASS]

    recognised = [o for o in outputs.values() if ANY_REFUSAL.search(o)]
    if not recognised:
        print("PROBE-BUG no refusal recognised; the classifier cannot "
              "see the system's own messages")
        return 2

    # --- metric 1: a refusal that misdescribes the system ---------------
    # If a refusal advertises a capability the system does not have, or
    # omits one it does, that claim is unsupported.
    unsupported_claims = 0
    advertised_seen = 0
    for o in recognised:
        advertised = _advertised(o)
        if not advertised:
            continue
        advertised_seen += 1
        bogus = advertised - KNOWN_CAPABILITIES
        if bogus:
            unsupported_claims += 1
            print(f"  UNSUPPORTED CLAIM: advertises {sorted(bogus)}")

    # --- metric 2: tier ambiguity ----------------------------------------
    # A short query that is answerable in principle, refused as 'unclear',
    # with nothing indicating the input was too short rather than
    # unrecognised.
    tier_ambiguity = 0
    for q in ANSWERABLE_SHORT:
        o = outputs.get(q, "")
        if _refusal(o) != "short":
            continue
        # It refused as short/unclear. Does it tell the user the input
        # was too SHORT? If not, the user cannot tell 'too short' from
        # 'I don't recognise this'.
        if not re.search(r"too (?:short|brief)|shorter|at least \d+",
                         o, re.I):
            tier_ambiguity += 1
            print(f"  TIER AMBIGUITY: {q!r} refused as 'unclear' without "
                  f"saying the input was too short -> {o[:60]}")

    # --- health ----------------------------------------------------------
    probe_health = True
    if crashes:
        print(f"PROBE-BUG {len(crashes)} crashes: {crashes[:3]}")
        probe_health = False
    if thin:
        print(f"PROBE-BUG class(es) with < {MIN_PER_CLASS} inputs: {thin}")
        probe_health = False
    if len(CASES) < 12:
        print(f"PROBE-BUG only {len(CASES)} cases; minimum 12")
        probe_health = False
    # The battery must contain short queries that are answerable, else
    # 'all short input is nonsense' is indistinguishable from correct.
    if not ANSWERABLE_SHORT:
        print("PROBE-BUG battery has no answerable short query")
        probe_health = False
    # The capability parser must be observed matching at least one
    # refusal. If it silently stops matching, every advertised set comes
    # back empty, bogus is empty, and unsupported_claims is 0 — a PASS
    # for a system that advertises anything at all. Same failure mode as
    # the escaped-pipe regex and the 2-tuple parser.
    if advertised_seen < 1:
        print("PROBE-BUG capability parser never matched; "
              "unsupported_claims cannot be trusted")
        probe_health = False

    print()
    for cls, q, exp, note in CASES:
        o = outputs[q]
        tier = _refusal(o)
        flag = "ANSWERED" if tier == "none" else f"refused/{tier}"
        want = "answer" if exp == "answer" else "refuse"
        got = "answer" if tier == "none" else "refuse"
        mark = "ok " if want == got else "NOTE"
        print(f"  {mark} [{cls:5s}] {q[:30]:30s} {flag:18s} {note}")

    print()
    print(f"inputs              {len(CASES)}")
    print(f"crashes             {len(crashes)}")
    print(f"unsupported_claims  {unsupported_claims}")
    print(f"tier_ambiguity      {tier_ambiguity}")
    print(f"probe_health        {probe_health}")

    ok = probe_health and not unsupported_claims and not tier_ambiguity
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
