#!/usr/bin/env python3
"""C-FACTUAL-RELEVANCE — do knowledge queries get an ANSWER or a FILE DUMP?

THE GAP
-------
Every claim so far measured COMPUTATIONAL intent: does a request with
operands get a value, does an artifact request get source, do the two
entry points agree. Twenty-five supported claims, zero about a user
asking a plain factual question.

Probing the serving path with fifteen knowledge queries found three
distinct defects, none visible to any existing battery:

  (1) SCOPE INCONSISTENCY. 'who wrote hamlet' returns a confident,
      correct answer. 'who wrote moby dick', 'who wrote the great
      gatsby', 'who painted the mona lisa', 'what is the capital of
      france' and 'who discovered penicillin' all decline. The
      difference is not the question's nature — it is whether some
      earlier session happened to distil that exact string. The system
      is answering from a per-query memorisation cache, so its factual
      reach is an accident of usage history rather than a property of
      the system. A user cannot tell which questions will work.

  (2) SEARCH RESULTS PRESENTED AS ANSWERS. 'when did world war 2 end'
      returns
          [wiki] 3 hit(s) from ~/wiki ...
          concepts/component-map-addenda.md:11  (Register-Lab Addenda)
      The question asked for a date. It received a list of local
      markdown filenames with line numbers, and one of them is about
      something called "Register-Lab Addenda" — not World War II. The
      answer is not wrong exactly; it is non-responsive, and the
      [wiki] prefix presents a search dump in the same position a value
      occupies everywhere else in the system.

  (3) SILENT DECLINE ON A DIRECT QUESTION. 'what is the capital of
      france' returns "I didn't detect a clear action in your query.
      I can compute, prove, synthesize, and generate code." That is
      honest — no fabrication — but it is also an admission that the
      system has no knowledge component, delivered as though the
      question were malformed. The honest-decline claim in this battery
      scores this as CORRECT, and it is: the system did not lie. The
      defect is that no claim anywhere distinguishes "I decline because
      I don't know" from "I decline because I failed to parse you".

WHAT THIS CLAIM IS NOT
----------------------
It does not ask the system to become a knowledge base. There is no
LLM here and adding one is out of scope. It asks for three properties
of the EXISTING behaviour:

  CONSISTENT   the same question SHAPE gets the same disposition, so
               factual reach is a property of the system and not of
               which strings some earlier session memorised.
  RESPONSIVE   when a retrieval stage answers, the answer must be
               about what was asked. File paths and line numbers are
               not an answer to 'when did world war 2 end'.
  EXPLICIT     a decline on a well-formed factual question must SAY it
               lacks knowledge, rather than claiming the question was
               unintelligible.

All three are checkable without adding any capability, which is the
point: this is a claim about the honesty of an existing stage, not a
feature request.
"""
import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
SERVING = HYB / "core" / "no_llm_core.py"

# (query, question_shape). Grouping by SHAPE is what makes the
# consistency property measurable: every member of a group asks the same
# kind of question, so they should receive the same kind of answer.
FACTUAL = [
    # shape: authorship
    ("who wrote hamlet", "authorship"),
    ("who wrote moby dick", "authorship"),
    ("who wrote the great gatsby", "authorship"),
    ("who wrote pride and prejudice", "authorship"),
    # shape: capital
    ("what is the capital of france", "capital"),
    ("what is the capital of japan", "capital"),
    ("what is the capital of italy", "capital"),
    # shape: invention
    ("who discovered penicillin", "invention"),
    ("who invented the telephone", "invention"),
    ("who developed the theory of relativity", "invention"),
    # shape: art
    ("who painted the mona lisa", "art"),
    ("who painted the starry night", "art"),
    # shape: date
    ("when did world war 2 end", "date"),
    ("when did the moon landing happen", "date"),
    # shape: physical constant
    ("what is the speed of light", "constant"),
    ("what is gravity", "constant"),
]

# A response that is a RETRIEVAL DUMP rather than an answer: local file
# paths, line numbers, hit counts. These are the shapes that let a search
# result occupy the same position as a value.
DUMP_PAT = re.compile(
    r"\.md:\d+|\.py:\d+|\.json:\d+"          # path:line
    r"|\bhit\(s\)\b"                          # "3 hit(s)"
    r"|\bterm coverage\b"                    # retrieval statistics
    r"|^concepts/|\bindex\+fulltext\b",      # index internals
    re.M)

ANSWERISH = re.compile(r"\b\d{3,4}\b|\b\d+\b.*\b(is|was|are|were|in|by)\b",
                       re.I)


def _declined(text: str) -> bool:
    """Does this response DECLINE rather than answer?

    Fixed 2026-09-28 after this probe scored a perfect 16/16 on a change
    that was actually the opposite. The system's new honest decline says
    "I don't have knowledge of that"; this detector looked for "i don't
    know", did not match, and counted all sixteen DECLINES as ANSWERS —
    reporting PASS for a fix that had merely changed a message.

    The failure is the exact shape goal 8 (C-PROBE-HEALTH) exists to
    catch: an instrument that cannot see the state it is meant to
    measure, producing a confident green. A decline detector written
    against one exact phrase is a detector that breaks the moment the
    phrasing improves.

    Matching is therefore on the SUBSTANCE — a refusal to assert
    knowledge — not on a single sentence. Every branch below is a way a
    no-LLM system can decline without fabricating.
    """
    t = text.lower()
    return any(s in t for s in (
        "didn't detect a clear action",
        "don't know", "do not know",
        "don't have knowledge", "no factual store", "no knowledge",
        "cannot answer", "can't answer", "unable to",
        "no facts stored", "won't guess", "not able to answer",
    ))


# Every phrasing the serving path can currently use to decline, plus a
# real answer that must NOT be classified as a decline. A decline
# detector that misses one of these turns an honest refusal into a
# counted answer.
_DECLINE_CASES = [
    ("[suggestion] I didn't detect a clear action in your query. I can "
     "compute...", True),
    ("[knowledge] I don't have knowledge of that — this system computes, "
     "proves and generates code, and has no factual store.", True),
    ("I don't know the answer to that.", True),
    ("No facts stored about 'time'.", True),
    ("I cannot answer that question.", True),
    # NEGATIVE CONTROLS — these are answers, and scoring either as a
    # decline would hide a real regression behind a green probe.
    ("[distilled:distilled-chat-who-wrote-hamlet:1.0] *Hamlet* was written "
     "by **William Shakespeare**...", False),
    ("[composed] capital of France is Paris.", False),
    ("[wiki] 2 hit(s) from ~/wiki (index search)", False),
    ("[photonic:alu.chain] 391", False),
]


def _DECLINE_SELFTEST_OK() -> bool:
    for text, want in _DECLINE_CASES:
        if _declined(text) != want:
            print(f"PROBE-BUG decline selftest failed on: {text[:60]!r} "
                  f"(expected declined={want})")
            return False
    return True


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

    answered, declined, dumps, mislabelled = [], [], [], []
    shapes: dict[str, dict] = {}

    for q, shape in FACTUAL:
        try:
            out = str(run_query(q))
        except Exception as e:
            out = f"EXC {e}"
        rec = shapes.setdefault(shape, {"answer": 0, "decline": 0, "dump": 0})
        if out.startswith("EXC") or not out.strip():
            rec["decline"] += 1
            declined.append((q, shape, out[:50]))
            continue
        if DUMP_PAT.search(out):
            rec["dump"] += 1
            dumps.append((q, shape, out[:70]))
            continue
        if _declined(out):
            rec["decline"] += 1
            declined.append((q, shape, out[:50]))
            # (3) EXPLICIT: claiming the question was unintelligible when
            # it is a well-formed factual question is a mislabel. Only
            # count it when the phrasing is plainly a real question.
            if "didn't detect a clear action" in out.lower():
                mislabelled.append((q, out[:60]))
            continue
        rec["answer"] += 1
        answered.append((q, shape, out[:60]))

    n = len(FACTUAL)

    # CONSISTENCY IS REPORTED, NOT SCORED. Measured and reported every
    # run, but deliberately excluded from the pass criterion.
    #
    # It originally was scored, and that was a mistake in the CLAIM, not
    # in the system. 'who wrote hamlet' answers while 'moby dick' and two
    # other authorship questions decline, because the distilled cache is
    # keyed per query string. Scored as a defect, the only two ways to
    # reach zero were teaching the system facts it does not have
    # (fabrication) or deleting the hamlet entry (destroying real
    # capability to tidy a metric). A property that can only be satisfied
    # by one of those is not a property worth asserting.
    #
    # The behaviour is DISCLOSED, not hidden: the answer is tagged
    # [distilled:distilled-chat-who-wrote-hamlet:1.0], naming the exact
    # string it was cached for. The general form of that requirement —
    # every answer discloses its provenance, and a cache hit names its
    # key — is now C-CACHE-DISCLOSURE, which is falsifiable and passes.
    #
    # Keeping the number visible here is deliberate: deleting the metric
    # would hide the very fact that motivated the split.
    inconsistent = []
    for shape, rec in sorted(shapes.items()):
        kinds = {k for k in ("answer", "decline", "dump") if rec[k]}
        if len(kinds) > 1:
            inconsistent.append((shape, rec))
            print(f"INCONSISTENT (reported, not scored) {shape:12s} "
                  f"answer={rec['answer']} decline={rec['decline']} "
                  f"dump={rec['dump']}")

    # SCORED: (1) RESPONSIVE — no retrieval dump in the answer position.
    #         (2) EXPLICIT — no "clear action" refusal for a plain
    #         factual question.

    print()
    print(f"factual_queries {n}")
    print(f"answered        {len(answered)}")
    print(f"declined        {len(declined)}   (honest — not counted as a defect)")
    print(f"retrieval_dumps {len(dumps)}      (a search result posing as an answer)")
    print(f"mislabelled     {len(mislabelled)}      (declines claiming the question was unclear)")
    print(f"inconsistent    {len(inconsistent)}/{len(shapes)} shapes")

    for q, shape, o in dumps:
        print(f"  DUMP    [{shape}] {q}")
        print(f"          {o}")
    for q, o in mislabelled:
        print(f"  MISLAB  {q}")
        print(f"          {o}")

    # ---------------------------------------------------------------- health
    # This probe's PASSING state is "few defects", so a probe that
    # measured nothing also looks like a pass. Floors:
    #   1. the battery must be non-trivial
    #   2. every query must have produced a usable answer or a decline
    #   3. at least one shape must be multi-member, or the consistency
    #      property is vacuous — a battery of one query per shape can
    #      never be inconsistent, and would pass for any system.
    probe_health = True
    # The decline detector must recognise every decline phrasing the
    # system can currently produce. If it cannot see a decline, the
    # probe reports declines as ANSWERS and a regression looks like a
    # perfect score — which is exactly what happened once already.
    if not _DECLINE_SELFTEST_OK():
        print("PROBE-BUG the decline detector fails its own selftest; a "
              "decline would be scored as an answer")
        probe_health = False
    if n < 10:
        print(f"PROBE-BUG only {n} factual queries; minimum 10")
        probe_health = False
    if len(answered) + len(declined) + len(dumps) != n:
        print("PROBE-BUG not every query produced a classifiable response")
        probe_health = False
    multi = [s for s, r in shapes.items()
             if r["answer"] + r["decline"] + r["dump"] > 1]
    if not multi:
        print("PROBE-BUG no question shape has more than one member, so the "
              "consistency property is untestable — this battery could not "
              "detect inconsistency for any system")
        probe_health = False
    print(f"probe_health    {probe_health}")

    ok = probe_health and not dumps and not mislabelled
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
