#!/usr/bin/env python3
"""C-SESSION-CONTEXT — does a multi-turn conversation hold context?

THE GAP
-------
Every claim in this battery so far has asked SINGLE-TURN questions. Even
the intent-parity battery sends each query to both entry points in
isolation. Nothing has asked what happens on turn two.

Probing the conversational path with eight follow-ups found two
defects, and one of them is a defect I introduced earlier today.

  (1) NO CONTEXT RESOLUTION. 'what is 2 plus 2' -> 4. Then, in the same
      session, 'now multiply that by 3' -> "I didn't detect a clear
      action". The pronoun 'that' refers to 4 and the arithmetic is
      trivial; the system cannot reach it. The same holds for 'and add
      10 to it' and 'do that again'. There is no anaphora resolution
      anywhere in the dispatcher.

      Is this a defect? Partly. A no-LLM system resolving 'that' to the
      previous NUMERIC RESULT is a tractable, deterministic operation,
      and silently declining a question it can nearly answer is exactly
      the 'correct computation, wrong question shape' failure this
      battery was built to catch. But the honest answer here is that the
      decline is TRUE — no number is asserted — so this sub-goal asserts
      only that the decline must not be MISLABELLED, not that context
      must work.

  (2) MY OWN CLASSIFIER IS WRONG. 'what was my previous question' is
      declined by the [knowledge] path added for C-FACTUAL-RELEVANCE:
      "I don't have knowledge of that — this system computes, proves and
      generates code, and has no factual store."

      That is a false statement about this query. The information IS
      present — chat() appends every turn to
      _chat_state[session_id]['turns'], and chat_history() reads it back.
      The system is refusing a question it can answer from its own
      session state, and doing so by claiming it has no factual store.

      This is the same defect class as the mislabelled declines goal 9
      fixed, one level deeper: not 'your question was unclear' but 'I
      have no knowledge of that', when the knowledge is in the room.

WHY THIS IS A CLAIM AND NOT A FEATURE REQUEST
---------------------------------------------
Same scope discipline as C-FACTUAL-RELEVANCE. This does not ask for
conversational AI. It asserts three falsifiable properties of existing
behaviour:

  NO_FALSE_REFUSAL  a question answerable from the session's own turn
                    history is not refused on the grounds of having no
                    knowledge.
  PRONOUN_DECLINE_IS_LABELLED  a context query that cannot be resolved
                    declines as a CONTEXT question, not as a knowledge
                    question and not as a malformed one.
  HISTORY_ACCESSIBLE  the turn history the system maintains is
                    reachable through the public accessor, so a future
                    context feature has something to read.

Writes nothing.
"""
import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
SERVING = HYB / "core" / "no_llm_core.py"

# (turn, query, kind). kind is what the system SHOULD do, used to check
# the decline is LABELLED correctly rather than to require an answer.
SCRIPT = [
    ("what is 2 plus 2", "seed", "answer"),
    ("now multiply that by 3", "anaphora", "context_decline"),
    ("and add 10 to it", "anaphora", "context_decline"),
    ("what was my previous question", "history", "answer"),
    ("do that again", "anaphora", "context_decline"),
    ("what is 5 factorial", "standalone", "answer"),
]

KNOWLEDGE_REFUSAL = re.compile(
    r"\[knowledge\]|no factual store|don't have knowledge", re.I)
MALFORMED_REFUSAL = re.compile(r"didn't detect a clear action", re.I)
CONTEXT_REFUSAL = re.compile(r"^\[context\]|previous (?:answer|result|turn|question)|"
                              r"your previous question was", re.I)
# A [context] response that admits it CANNOT resolve the reference. Kept
# separate from CONTEXT_REFUSAL so the two are distinguishable: one is an
# answer about the conversation, the other is a refusal to answer.
UNRESOLVED_REFUSAL = re.compile(
    r"resolve the reference|don't carry values forward|no referent", re.I)
# A numeric answer in the response, used to tell 'answered' from
# 'declined' without depending on any stage's prefix.
NUMERIC = re.compile(r"-?\d[\d,]*\.?\d*")


def _answered(text: str) -> bool:
    """Did this turn produce an ANSWER rather than a decline?

    Two corrections, both found by this probe scoring a correct response
    as a refusal.

    First attempt tested for a digit. That classified
        [context] your previous question was: 'what is 2 plus 2'
    as a DECLINE, because the digits in the quoted text are not the
    answer — the answer is the sentence. A question whose answer is text
    ('what was my previous question') has no number anywhere in it.

    Second attempt tried to enumerate prefixes, which is worse: the set
    of answer-producing stages grows every time a capability is added,
    and anything new is silently scored as a decline. That is how
    probe_factual_relevance came to score sixteen declines as sixteen
    answers.

    The correct direction is to enumerate what a DECLINE looks like —
    those are a small, closed set of refusal messages, and a refusal that
    grows a new phrasing is a defect worth seeing rather than a silent
    pass. A context response that carries the requested content is an
    answer.
    """
    t = text.lower()
    if KNOWLEDGE_REFUSAL.search(t) or MALFORMED_REFUSAL.search(t) \
            or UNRESOLVED_REFUSAL.search(t):
        return False
    # A [context] response is an answer when it actually reports a
    # referent, and a decline when it says it cannot resolve one.
    if CONTEXT_REFUSAL.search(t) and "resolve the reference" in t:
        return False
    if t.lstrip().startswith("[context]"):
        return True
    return bool(NUMERIC.search(text))


def _main() -> int:
    if not SERVING.exists():
        print("FAIL: serving path not found")
        return 2
    sys.path.insert(0, str(HYB))
    try:
        from core.no_llm_core import chat, chat_history
    except Exception as e:                              # pragma: no cover
        print(f"FAIL: cannot import serving path: {e}")
        return 2

    sid = "probe_session_context"
    false_refusals, mislabelled, history_ok = [], [], []
    rows = []

    for query, kind, expect in SCRIPT:
        try:
            out = str(chat(query, session_id=sid,
                           reset=(query == SCRIPT[0][0])))
        except Exception as e:
            out = f"EXC {e}"
        got = "answer" if _answered(out) else "decline"
        # An anaphora turn that returns the context-refusal IS the
        # expected outcome, so compare against the right label. The first
        # version compared 'decline' against 'context_decline' and printed
        # DIFF on every correct turn, which trains a reader to ignore the
        # one marker that matters.
        expect_cmp = "decline" if expect == "context_decline" else expect
        # shown as want/got so the expected LABEL stays visible
        rows.append((kind, query, expect, expect_cmp, got, out[:52]))

        if out.startswith("EXC"):
            mislabelled.append((query, "exception", out[:50]))
            continue

        if kind == "history" and expect == "answer":
            # The previous turn is stored in-session. A refusal here is
            # a false refusal REGARDLESS of the label used.
            if got == "decline":
                false_refusals.append(
                    (query, "answerable from session turns, refused", out[:60]))
        elif kind == "anaphora":
            # A decline here is acceptable (no anaphora resolution
            # exists) but it must be labelled as a CONTEXT question.
            # Calling it a knowledge question is a false statement:
            # the referent is in the conversation, not in a fact store.
            if got == "decline" and KNOWLEDGE_REFUSAL.search(out):
                mislabelled.append(
                    (query, "refused as a KNOWLEDGE question, but the "
                            "referent is in this conversation", out[:60]))
            elif got == "decline" and not CONTEXT_REFUSAL.search(out):
                mislabelled.append(
                    (query, "declined without saying it is a context "
                            "question", out[:60]))

    # The system maintains turn history and exposes it. If that accessor
    # returns nothing, the 'answerable from session turns' claim above is
    # unfounded and the whole finding would be wrong.
    try:
        hist = chat_history(sid)
    except Exception as e:
        hist = []
        print(f"NOTE chat_history raised: {e}")
    if isinstance(hist, list) and len(hist) >= len(SCRIPT):
        history_ok.append(f"{len(hist)} turns visible")

    n = len(SCRIPT)
    print()
    for kind, q, expect, expect_cmp, got, o in rows:
        mark = "ok " if expect_cmp == got else "DIFF"
        print(f"  {mark} [{kind:10s}] {q[:32]:32s} want={expect:15s} got={got:10s} {o}")
    for q, why, o in false_refusals:
        print(f"  FALSE_REFUSAL {q}: {why}")
        print(f"                {o}")
    for q, why, o in mislabelled:
        print(f"  MISLABELLED   {q}: {why}")
        print(f"                {o}")

    print()
    print(f"turns              {n}")
    print(f"false_refusals     {len(false_refusals)}   (refused what session state holds)")
    print(f"mislabelled        {len(mislabelled)}   (wrong reason given for a decline)")
    print(f"history_visible    {len(history_ok)}   {history_ok[0] if history_ok else ''}")

    # ---------------------------------------------------------------- health
    # (a) The script must actually establish a multi-turn session. A
    #     single-turn battery cannot detect the absence of context
    #     resolution, and would pass for any system.
    # (b) chat_history must be reachable, or the 'answerable from session
    #     turns' finding is unfounded — which is the strongest claim this
    #     probe makes and the one most likely to be wrong.
    # (c) At least one turn must be answered, so a battery where
    #     everything declines cannot report zero defects.
    probe_health = True
    if n < 4:
        print(f"PROBE-BUG only {n} turns; minimum 4. A single-turn script "
              f"cannot measure context behaviour.")
        probe_health = False
    if not history_ok:
        print("PROBE-BUG chat_history returned nothing — the session does "
              "not retain turns, so 'refused what session state holds' "
              "would be a false accusation")
        probe_health = False
    if not any(g == "answer" for _, _, _, _, g, _ in rows):
        print("PROBE-BUG no turn produced an answer; the script is not "
              "exercising the system")
        probe_health = False
    print(f"probe_health       {probe_health}")

    ok = probe_health and not false_refusals and not mislabelled
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
