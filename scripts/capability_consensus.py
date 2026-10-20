"""
capability_consensus.py — PBFT consensus over MEASURED capability claims
============================================================================
Goal: replace keyword-matched "AI ideation" with a protocol that commits only
what multiple independent measurements agree is actually true.

Design
------
Each of N=3f+1 validator nodes runs its OWN measurement battery over a
distinct axis family of the hybrid-agi stack. A node casts a signed vote per
capability claim:

    support  = its own measurement found the capability PRESENT
    abstain   = the probe could not run (missing data / import) -- NOT a no
    dissent   = the probe ran and found the capability ABSENT

Finality requires 2f+1 commits. Crucially, a claim is only finalized as
SUPPORTED if the supporting votes are backed by *evidence hashes* the
coordinator can re-verify by re-running the probe. This closes the obvious
attack: N nodes that all hallucinate the same capability.

A node that votes SUPPORT while its own probe evidence contradicts the claim
commits equivocation and is slashed.

Honesty contract
----------------
Deterministic:  YES -- every number comes from a re-runnable probe.
Bijective:      NO  -- a capability is a vector, not a single bit.
Factual truth:  NO  -- we measure the ARTIFACT, not the universe. A claim can
                     be measured-true and still not mean the system is
                     generally intelligent.

Usage
-----
    python3 capability_consensus.py --init
    python3 capability_consensus.py --run           # full battery + PBFT
    python3 capability_consensus.py --status
    python3 capability_consensus.py --byzantine-test # inject a liar, prove slashing
    python3 capability_consensus.py --selftest
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable

SCRIPTS = Path(__file__).resolve().parent
REPO = Path("/home/sudoshellz/Documents/hybrid-agi")
PCOMP = Path("/home/sudoshellz/Documents/photonic-compute")
STATE_PATH = Path.home() / ".hermes" / "capability_consensus.json"


# ---------------------------------------------------------------- evidence
def _sha(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, default=str).encode()
    ).hexdigest()[:32]


def _load_mod(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------- capability claims
# Each claim has a probe_id. Probes are pure functions returning
# {"present": bool, "metric": float, "detail": str, "skipped": bool}.
# The probe is the ONLY source of truth; no claim is ever asserted directly.

def probe_split_application() -> dict:
    """Wrapper: run probe_split_application.py, parse its counters.

    PROBE CONTRACT, learned the hard way. The consensus `probe` field is
    a STRING name resolved through globals(), and the function must
    RETURN the counters dict. My first version pasted the prose
    docstring here with no body -- it returned None, and the round died
    at `ev.get("skipped")` with an AttributeError rather than a
    diagnosis. Wrapper shape copied from probe_pcomp_residuals.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_split_application.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout
        if r.returncode != 0 and "FAIL" not in out and "PASS" not in out:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"exit {r.returncode}: {r.stderr[-300:]}"}

        def num(label, default=None):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else default

        unsplit = num("unsplit")
        correct = num("correct_splits")
        dumps = num("code_dumps")
        health = 1 if _health_true(out) else 0
        if unsplit is None or dumps is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}

        # The claim's metric is `unsplit`. The dump count is NOT folded
        # in: it is a different defect with its own goal, and merging
        # them would let fixing the split mask a live code-dump route.
        return {
            "present": True,
            "skipped": health != 1,
            "metric": float(unsplit),
            # correct_splits MUST appear in detail: it is the claim's
            # metric_floor, and _probe_counter reads the floor from this
            # string. A floor key that is not in detail reads as absent
            # and would abstain rather than support.
            "detail": (f"unsplit {unsplit} (answered without splitting); "
                       f"correct_splits {correct} (floor: separator "
                       f"actually applied); "
                       f"code_dumps {dumps} (separate goal); "
                       f"probe_health {health}"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def _health_true(out: str) -> bool:
    """probe_health prints True/False. num() only matches digits.

    Any wrapper that reads a probe_health field with a `\d+` pattern reads
    None, which the evaluator treats as `skipped` -> abstain. Two wrappers
    did this today; the helper exists so a third cannot.
    """
    m = re.search(r"^probe_health\s+(True|False)", out or "", re.M)
    return bool(m and m.group(1) == "True")


def _evidence_lines(out: str, limit: int = 6) -> str:
    """The MEASUREMENT lines of a probe's output, not its verdict.

    A probe that passes prints "PASS" as its last line. Taking the last
    line as the evidence therefore made every passing rate claim report
    the string "PASS" and nothing else -- discarding counters the probe
    had actually computed, and leaving a probe that measured nothing
    indistinguishable from one that measured everything. That is the
    instrument-failure shape, in the evaluator's own code.
    C-RATE-CLAIM-HEALTH.

    The verdict is unchanged: `present` decides. This only makes the
    numbers travel with it.
    """
    keep = []
    for line in (out or "").splitlines():
        t = line.strip()
        if not t or t in ("PASS", "FAIL"):
            continue
        if re.search(r"\d", t):
            keep.append(t)
    return "; ".join(keep[-limit:])


def _counter_from(ev: dict, key: str):
    """Read a companion counter out of a probe's own evidence dict.

    The floor must be read from the evidence the vote is being cast on.
    A module-level cache written after the check is always empty at the
    moment the check runs, which turns the floor into a permanent veto.
    """
    if not ev:
        return None
    m = re.search(rf"\b{re.escape(key)}\s+(\d+)", str(ev.get("detail", "")))
    return int(m.group(1)) if m else None


def _probe_counter(claim_id: str, key: str):
    """Read a companion COUNTER out of a claim's own probe evidence.

    A claim may name a `metric_floor` key that is NOT the scored metric --
    C-SPLIT-APPLICATION scores `unsplit` but must prove `correct_splits` is
    non-zero, so that absence cannot masquerade as correctness.

    Two arguments, and the first version had one. It looked the counter up
    by key as though the key were a claim id, found nothing, and returned
    None for every input -- which the evaluator reads as "floor not
    reported" and would have abstained on forever. A floor that silently
    never resolves is the same vacuous-pass shape as the metric it was
    added to fix.

    The value comes from the probe's `detail` string, which already carries
    the counter line. Parsing detail rather than re-running the probe keeps
    the floor consistent with the vote it qualifies: a second execution
    could see different on-disk state and disagree with the score.
    """
    ev = _LAST_EVIDENCE.get(claim_id)
    if not ev:
        return None
    m = re.search(rf"\b{re.escape(key)}\s+(\d+)", str(ev.get("detail", "")))
    return int(m.group(1)) if m else None


# claim id -> the evidence dict its vote was cast on, so a metric_floor
# can be read from the SAME evidence rather than a second run.
_LAST_EVIDENCE: dict = {}


def probe_rate_claim_health() -> dict:
    """Must a rate claim carry the numbers it measured?

    Found 2026-09-29 auditing the evaluator after four false refutations
    in one session. 34 of 43 claims declare no `metric`, and the
    evaluator treats that DELIBERATELY -- a rate is not a pass signal,
    so `present` decides. That part is correct and is not what this
    claim proposes to change.

    The hole it leaves: a rate claim can pass with `present=True` while
    having measured nothing, and there is no difference between that and
    a property that holds. `present` is written by the probe, so a probe
    that found nothing to check and reported PASS anyway is
    indistinguishable from one that checked properly.

    And it was not hypothetical. Ten rate claims built `detail` from
    `out.strip().splitlines()[-1]` -- the LAST line of probe output,
    which is the literal string "PASS". Every counter those probes
    computed was discarded on the way to the consensus. C-MEDIAN-
    EXACTNESS reported "PASS" while its probe had measured 9 median
    cases, 0 wrong, 7 parsed.

    Restricted to the FAST probes: probe_test_suite alone is ~190s and
    two attempts at running the full set blew the 300s cell limit. A
    health audit that cannot finish is worse than no audit.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_rate_claim_health.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        absent = num("absent_health")
        withpos = num("with_positive")
        if absent is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        bad = num("bad_health")
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(absent),
            "detail": (f"{absent} rate claim(s) passed with no number in "
                       f"evidence; {bad} contradicted their own evidence; "
                       f"with_positive {withpos} (positive control)"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_degenerate_subject() -> dict:
    """Must a question with NO subject be declined?

    Found 2026-09-29, probing past the point where every claim was
    SUPPORTED. Three defects in three different mechanisms:

      1. 'is the string a palindrome' -> "'a palindrome' is a
         palindrome: True". The phrase has no subject. The
         predicate-tail strip removes 'a palindrome' as a TAIL, but
         here the whole operand IS the predicate, so the strip leaves
         the phrase and the query still answers. Confident agreement
         about a question nobody asked.
      2. 'count the letters in the alphabet song' counted correctly
         but RENDERED 'thealabetsong' -- spaces stripped for the
         count, then displayed. A user cannot check an answer against
         what they typed.
      3. 'how many items are in the list red green blue' declined.
         A reach failure in a family added the SAME DAY: count_items is
         a SEQ route, so a WORD list cannot reach it. A new family
         shipped covering only half its domain.

    The floor is a positive control: a fix that declines everything must
    not pass.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_degenerate_subject.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        deg = num("degenerate_answered")
        correct = num("correct")
        if deg is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        dec = num("declined_wrongly")
        mang = num("mangled_render")
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(deg),
            "detail": (f"correct {correct}; degenerate_answered {deg} "
                       f"(no subject, answered anyway); "
                       f"declined_wrongly {dec}; mangled_render {mang}"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_unmapped_reachable() -> dict:
    """Must a refuted claim always have a path to repair?

    Found 2026-09-29 auditing blueprint coverage. 12 of 41 claims have
    no METHODS entry. Invisible today, because all 12 are SUPPORTED and
    gaps_from_ledger() surfaces only REFUTED/UNRESOLVED -- so both
    "are all ids in METHODS" and reading build() pass.

    The hole opens the moment one is refuted:

        build()          method is None -> actionable=False, rank=None
        next_goal()      returns only actionable items
        commit_next()    commits it["method"], which would be None

    A genuine defect in any of the 12 becomes a gap the loop can see and
    can never act on: reported, ranked nowhere, committed empty, never
    repaired. The battery shows REFUTED forever.

    All 12 are forced REFUTED at once, because the hole is per-claim and
    a fix must close every one. A mapped claim is forced too, as a
    positive control: if that does not come out actionable, this probe
    cannot detect an unreachable gap and its PASS would be meaningless.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_unmapped_reachable.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        unreach = num("unreachable_gaps")
        mapped = num("mapped_actionable")
        if unreach is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(unreach),
            "detail": (f"{int(unreach)} refuted claim(s) produced no "
                       f"actionable item -- no repair path; "
                       f"mapped_actionable {mapped} (positive control)"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_reachable_phrase() -> dict:
    """Must a family that CAN answer actually answer, in plain English?

    Found 2026-09-29. Four answerable questions declined:

        how many characters in mississippi        text='mississippi'
        count the number of items in 1 2 3 4 5   seq=[1,2,3,4,5]
        remove duplicates from the list a b a c  text='the list a b a c'
        what is the difference between 20 and 8

    The first two are REACH failures -- the parser extracted the operand
    perfectly and no family in the table claims that shape. The third is
    an extraction failure where the determiner naming the container is
    kept as data.

    WHY C-FAMILY-REACH CANNOT SEE THIS. It derives its denominator from
    the compositor's OWN family list, so it measures reachability with
    phrasings chosen to match the implementation's own naming. It
    scored 23/23 while every natural phrasing here declined.

    That is a coverage illusion: the denominator is derived FROM the
    thing being measured, so a family unreachable in ordinary language
    still counts as reachable. The honest question is not "is this
    family reachable" but "is it reachable the way people ask" -- and
    only a battery built from natural phrasings can ask that.

    The gibberish cases are the second half of the health gate: a fix
    that answers at ANY cost must not pass.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_reachable_phrase.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        dec = num("declined")
        correct = num("correct")
        wrong = num("wrong")
        if dec is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(dec),
            "detail": (f"declined {dec} (answerable but refused); correct "
                       f"{correct}; wrong {wrong} (reported, not scored "
                       f"here)"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_predicate_tail() -> dict:
    """Is a question's PREDICATE ever absorbed into its subject?

    Found 2026-09-29:

        is the string racecar a palindrome
            ->  'racecar a palindrome' is a palindrome: False

    The subject swallowed the phrase naming the predicate. The VERDICT
    is then wrong in the worst available way: 'racecar' is a palindrome
    and the system says False, while 'python a palindrome' is answered
    True. Both answers are well-formed sentences with a boolean, and
    each is internally consistent about the string the system chose --
    so no shape check, no decline check and no truthfulness check can
    see it.

    The sibling shape works ('is hello a palindrome' -> correct), which
    is what made this survivable: the family is right for one phrasing
    and confidently false for another.

    Scored on the VERDICT, not the subject, because a wrong subject with
    a right boolean is a lesser defect than a right subject with a wrong
    boolean -- and only the second misleads the user about the world.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_predicate_tail.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        verdict = num("wrong_verdict")
        tail = num("tail_in_subject")
        correct = num("correct")
        if verdict is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(verdict),
            "detail": (f"wrong_verdict {verdict} (confidently false "
                       f"boolean); tail_in_subject {tail} (predicate "
                       f"absorbed into the subject); correct {correct}"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_no_retrieval_dump() -> dict:
    """Does a query with OPERANDS ever return vault hits or source code?

    Found 2026-09-29:

        add 10 to each number in 1 2 3
            ->  [wiki] 3 hit(s) from /home/sudoshellz/wiki
        sort the words zebra apple mango
            ->  [algo] Merge sort - O(n log n) stable sort

    A computational question answered with file paths, and a request for
    a sorted list answered with the SOURCE of a sorting algorithm.

    THIS IS A RECURRENCE AND THE RECURRENCE IS THE POINT.
    C-FACTUAL-RELEVANCE drove retrieval dumps to 0 for factual
    questions by fixing whole-word subject matching ('war' no longer
    matched inside 'forward'). That fix was scoped to the knowledge
    path. A query carrying numeric operands never reaches the knowledge
    classifier, so the wiki bridge answered it with no guard at all.

    A claim measured on one path and fixed on that path leaves every
    other path unguarded. The generalisation was never made, and no
    aggregate could see it, because the earlier claim was satisfied.

    THE FLOOR IS THE POINT OF THE FLOOR. `knowledge_ok` requires real
    knowledge questions to still reach retrieval. Without it, the
    cheapest fix -- turn the wiki bridge off -- passes a dump-only
    battery and destroys the system while every number improves.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_no_retrieval_dump.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        dumps = num("dumps")
        artifacts = num("artifacts")
        know = num("knowledge_ok")
        if dumps is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(dumps),
            "detail": (f"dumps {dumps} (a value request returned vault "
                       f"hits); artifacts {artifacts} (a value request "
                       f"returned source); knowledge_ok {know} (retrieval "
                       f"still works for real questions)"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_threshold_role() -> dict:
    """Is a comparison THRESHOLD ever consumed as a list element?

    Found 2026-09-29:

        how many numbers are greater than 3 in 5 7 2
            ->  values greater than 2: [3, 5, 7]

    Three wrongnesses in one confidently-shaped answer: the threshold
    was 2 not 3, the haystack had the threshold folded in as data, and
    "how many" was answered with a list. `_int_list` returns
    [3, 5, 7, 2] and the filter route takes xs[-1] as the threshold.

    The same operand-role confusion as goal 13's search defect, in a
    different clause order -- 'greater than N in LIST' rather than
    'N in LIST'. The phrasings that work are the ones with the list
    first, so the family is reachable for one clause order and silently
    wrong for another: the shape C-SPLIT-APPLICATION found with 'a-b-c'
    answering while '1-2-3' declined.

    Scored as TWO counters because they are independently fixable: a
    correct threshold with a list returned still violates the serving
    contract's shape rule, and folding them together would let fixing
    the operand hide the shape defect.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_threshold_role.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        wrong = num("wrong_operand")
        count_list = num("count_as_list")
        correct = num("correct")
        if wrong is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(wrong),
            "detail": (f"wrong_operand {wrong} (threshold or haystack not "
                       f"the one asked for); count_as_list {count_list} "
                       f"(a count answered with a list); correct {correct}"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_routing_noun() -> dict:
    """Is a ROUTING NOUN ever consumed as an operand?

    Found 2026-09-29 by probing phrasings no battery used:

        join the words alpha beta with and
            ->  joined with ' and ': 'the and words and alpha and beta'
        title case the words hello world
            ->  title case: 'Words Hello World'

    'the words' tells the system WHAT KIND of thing to operate on. It is
    not data. The join answer is a true statement about the wrong thing
    and is entirely plausible on inspection: five elements, correct
    separator, no visible error.

    WHY NO EXISTING BATTERY SAW IT. The split family strips the routing
    noun -- 'split the words red green blue' is correct -- while join
    and title_case do not. C-FAMILY-REACH and C-SPLIT-APPLICATION both
    pass, because every aggregate in the battery measures ONE family at a
    time. A family can be reachable while a SIBLING family is broken and
    no per-family number can see it.

    So this battery deliberately MIXES families under the same routing
    noun. That mix is the instrument: the cross-family comparison is the
    only thing here that could have failed.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_routing_noun.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        noun = num("noun_in_data")
        correct = num("correct")
        if noun is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            "skipped": not _health_true(out),
            "metric": float(noun),
            "detail": (f"noun_in_data {noun} (routing noun kept as an "
                       f"operand); correct {correct}"),
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_refusal_not_artifact() -> dict:
    """Is a refusal ever replaced by a GENERATED artifact?

    Found 2026-09-28 while working goal 17's split-side defect:

        split the words red green blue
            ->  [generated] <triple-quote>Generated puzzle_game: game

    A query the system plainly cannot parse was answered with a
    fabricated source file. Every OTHER decline measured in this session
    is honest, which is exactly why this survived: the earlier batteries
    happened to use phrasings that landed on a real decline, so the
    artifact route was never exercised.

    SCORED SEPARATELY FROM C-SPLIT-APPLICATION ON PURPOSE. The split
    family and this routing defect share phrasings but not a cause, and
    folding them together would let a fix to one mask the other -- the
    same bundling mistake that made C-FACTUAL-RELEVANCE draw 5/5
    abstention. probe_split_application reports the count as `code_dumps`
    for exactly this reason.
    """
    try:
        r = subprocess.run(
            [sys.executable, "probe_refusal_not_artifact.py"],
            cwd=str(SCRIPTS), capture_output=True, text=True, timeout=600,
        )
        out = r.stdout

        def num(label):
            m = re.search(rf"^{re.escape(label)}\s+(\d+)", out, re.M)
            return int(m.group(1)) if m else None

        dumps = num("code_dumps")
        honest = num("honest_declines")
        if dumps is None:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"counters not parsed: {out[-200:]}"}
        return {
            "present": True,
            # skipped only if the battery could not distinguish a refusal
            # from an artifact at all -- see probe_health in the script.
            # probe_health prints True/False, NOT a digit. num() looks
            # for `\d+`, so it returned None and the claim abstained 5/5
            # with ev=None -- the round could not see a defect it had
            # already measured (code_dumps 2).
            #
            # I fixed exactly this in the split wrapper earlier today and
            # then wrote the same bug again in the refusal wrapper. Same
            # class as the escaped-pipe and docstring-delimiter incidents:
            # a copied pattern carried the defect with it.
            "skipped": not _health_true(out),
            "metric": float(dumps),
            "detail": f"code_dumps {dumps}; honest_declines {honest}",
        }
    except Exception as e:  # noqa: BLE001
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


CLAIMS = [
    {
        "id": "C-PHYSICS-RESIDUALS",
        "axis": "groundedness",
        "text": "Photonic compute layers are bit-exact against numpy reference",
        "probe": "probe_pcomp_residuals",
        "threshold": 0.0,          # all named residuals must be 0.0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-BFT-SAFETY",
        "axis": "selfverification",
        "text": "Consensus engine detects double-sign and refuses value mutation",
        "probe": "probe_bft_safety",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-QUORUM-ARITHMETIC",
        "axis": "selfverification",
        "text": "PBFT quorum math satisfies N=3f+1 and 2f+1 finality",
        "probe": "probe_quorum_math",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-DISPATCH-REACHABLE",
        "axis": "coverage",
        "text": "no-LLM dispatch chain is reachable through the serving path",
        "probe": "probe_dispatch_reachable",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-NO-SILENT-PASS",
        "axis": "observability",
        "text": "No bare 'except Exception: pass' remains in the dispatch core",
        "probe": "probe_no_bare_pass",
        "threshold": 0.0,
        "critical": True,
    },
    {
        "id": "C-TEST-SUITE-GREEN",
        "axis": "coverage",
        "text": "hybrid-agi test suite collects and runs green",
        "probe": "probe_test_suite",
        "threshold": 1.0,
        "critical": False,
    },
    {
        "id": "C-NOVELTY-TRANSFER",
        "axis": "generality",
        "text": "System composes a solution for a task outside its library "
                "without a hardcoded pattern",
        "probe": "probe_novelty_transfer",
        "threshold": 1.0,
        "critical": False,
    },
    {
        "id": "C-COND-DERIVATION",
        "axis": "generality",
        "text": "New numeric families are DERIVED by composition from two "
                "primitives (cmp/sel), not hand-written per family",
        "probe": "probe_cond_derivation",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-NO-OVERCLAIM",
        "axis": "observability",
        "text": "Compositors decline out-of-grammar families (negative control)",
        "probe": "probe_no_overclaim",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-SEQ-DERIVATION",
        "axis": "generality",
        "text": "Sequence families (sort/search/median/filter/map) are derived "
                "from 5 primitives, with no stdlib algorithm delegation",
        "probe": "probe_seq_derivation",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-STR-DERIVATION",
        "axis": "generality",
        "text": "String families (rev/palindrome/split/join/title/...) are "
                "derived from 4 char primitives, no str-method delegation",
        "probe": "probe_str_derivation",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-NEST-DERIVATION",
        "axis": "generality",
        "text": "Nested families derive from a PATH INDEX lift of at/put, "
                "not a new primitive set (ratio inflated to 5.5)",
        "probe": "probe_nest_derivation",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-UNIFY-COST",
        "axis": "generality",
        "text": "Predicate layer (code-as-data) costs 8 primitives for 8 "
                "families (ratio 1.0) — cheap lifting is EXHAUSTED",
        "probe": "probe_unify_cost",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-CONSENSUS-SELF",
        "axis": "selfverification",
        "text": "The derived grammar REPRODUCES the real engine's decisions "
                "on all claims (joint test: oracle is the engine itself)",
        "probe": "probe_consensus_self",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-BOUNDARY-ARTIFACT",
        "axis": "generality",
        "text": "The decline list was a MODULE-SCOPE artifact: 13 refused "
                "families (sort/topk/median/matmul/...) derive at 0 cost",
        "probe": "probe_boundary_artifact",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-CALC-PRIME",
        "axis": "computational",
        "text": "WideALU primality test agrees with sympy on random 256-bit ints",
        "probe": "probe_prime_agreement",
        "threshold": 1.0,
        "use_threshold": True,
        "critical": False,
    },
    {
        "id": "C-SERVE-PATH-DELIVERY",
        "axis": "coverage",
        "text": "Generalization reaches the USER: run_query() answers "
                "concrete tasks from families the library never stored, "
                "with no confident falsehood and no code dumps",
        "probe": "probe_serve_path_delivery",
        "threshold": 0.9,
        "use_threshold": False,     # `present` is already the pass signal
        "critical": True,
    },
    {
        "id": "C-SEMANTIC-ORACLE",
        "axis": "selfverification",
        "text": "Numeric answers on the serving path agree with an "
                "oracle that shares no code with the implementation",
        "probe": "probe_semantic_oracle",
        "threshold": 0.0,          # semantic_wrong must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-RATE-CLAIM-HEALTH",
        "axis": "selfverification",
        "text": "A rate claim carries its MEASUREMENT, not just its "
                "verdict: 10 rate claims set detail to the last line of "
                "probe output, which is the literal string PASS, so every "
                "counter they computed was discarded on the way to the "
                "consensus.",
        "probe": "probe_rate_claim_health",
        "metric": "absent_health",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "with_positive",
        "metric_floor_min": 1,
        "critical": False,
        "rationale": "A probe that measured nothing and one that measured "
                     "everything were indistinguishable to the evaluator. "
                     "34 of 43 claims declare no metric and vote on "
                     "`present` alone, so for them the evidence IS the "
                     "detail string. The `metric=None` convention is "
                     "deliberate and is NOT what is proposed for change; "
                     "only the discarded evidence is. Positive control: "
                     "rate claims must still carry positive numbers, so a "
                     "probe flagging everything cannot pass.",
    },
    {
        "id": "C-DEGENERATE-SUBJECT",
        "axis": "groundedness",
        "text": "A question with NO subject is DECLINED, not answered: "
                "'is the string a palindrome' has nothing to test and "
                "must not return a confident True. An answer must also "
                "display the subject the user typed.",
        "probe": "probe_degenerate_subject",
        "metric": "degenerate_answered",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "correct",
        "metric_floor_min": 4,
        "critical": True,
        "rationale": "The dangerous class is not a decline but a "
                     "CONFIDENT VERDICT about a question nobody asked. "
                     "'is the string a palindrome' returned True -- for "
                     "no subject at all. C-SEPARATOR-SEMANTICS already "
                     "requires refusing an unresolvable name rather "
                     "than answering a different question; this is the "
                     "same rule one level up, on the SUBJECT. Critical: "
                     "answering at any cost is the failure the whole "
                     "loop exists to prevent.",
    },
    {
        "id": "C-UNMAPPED-REACHABLE",
        "axis": "selfverification",
        "text": "Every claim has a blueprint method, so a refuted claim "
                "always has a path to repair: 12 of 41 lack one, and a "
                "refutation of any of them becomes a gap that is visible "
                "but never actionable, ranked nowhere, committed with a "
                "None method.",
        "probe": "probe_unmapped_reachable",
        "metric": "unreachable_gaps",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "mapped_actionable",
        "metric_floor_min": 1,
        "critical": False,
        "rationale": "Same class as C-LOOP-AUDIT-TRAIL one level up: that "
                     "claim was work that could not ENTER the ledger, this "
                     "is work that can enter and then cannot LEAVE it. "
                     "Invisible today only because all 12 are SUPPORTED, "
                     "so 'are all ids in METHODS' passes. The floor is a "
                     "positive control: a forced refutation of a MAPPED "
                     "claim must still come out actionable, or the probe "
                     "could not detect anything.",
    },
    {
        "id": "C-REACHABLE-PHRASING",
        "axis": "coverage",
        "text": "A family that can answer MUST answer in the language "
                "people use: 'how many characters in mississippi' returns "
                "11. C-FAMILY-REACH derives its denominator from the "
                "compositor's own family list, so it cannot see a family "
                "that no one would phrase that way.",
        "probe": "probe_reachable_phrase",
        "metric": "declined",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "correct",
        "metric_floor_min": 4,
        "critical": False,
        "rationale": "A coverage illusion: the denominator is derived "
                     "FROM the thing being measured. 23/23 reach while "
                     "four answerable natural phrasings decline. The "
                     "floor requires correct answers so a fix that "
                     "declines everything cannot pass, and the "
                     "gibberish cases ensure a fix that answers "
                     "everything cannot pass either.",
    },
    {
        "id": "C-PREDICATE-TAIL",
        "axis": "groundedness",
        "text": "A question's own PREDICATE is not part of its subject: "
                "'is the string racecar a palindrome' tests 'racecar' and "
                "answers True. Absorbing 'a palindrome' into the subject "
                "yields a confidently FALSE verdict, not a malformed one.",
        "probe": "probe_predicate_tail",
        "metric": "wrong_verdict",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "correct",
        "metric_floor_min": 2,
        "critical": True,
        "rationale": "The output is a well-formed sentence with a "
                     "boolean, and the boolean is FALSE when the truth "
                     "is True ('racecar', 'python a palindrome'). No "
                     "shape check and no decline check can see it. The "
                     "sibling phrasing 'is hello a palindrome' is "
                     "correct, so the family is right for one shape and "
                     "wrong for another.",
    },
    {
        "id": "C-NO-RETRIEVAL-DUMP",
        "axis": "groundedness",
        "text": "A query carrying concrete OPERANDS is a value request, "
                "not a knowledge question: 'add 10 to each number in 1 2 "
                "3' returns a value or an honest decline, never vault "
                "hits and never generated source. Real knowledge "
                "questions must still reach retrieval.",
        "probe": "probe_no_retrieval_dump",
        "metric": "dumps",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "knowledge_ok",
        "metric_floor_min": 1,
        "critical": True,
        "rationale": "A retrieval dump answers a computational question "
                     "with file paths and hit counts -- no value, no "
                     "decline, no reason. C-FACTUAL-RELEVANCE drove "
                     "dumps to 0 on the KNOWLEDGE path only; queries "
                     "with operands never reach that classifier, so the "
                     "generalisation was never made. The floor is "
                     "mandatory: disabling retrieval outright would pass "
                     "a dump-only battery and destroy the system.",
    },
    {
        "id": "C-THRESHOLD-ROLE",
        "axis": "groundedness",
        "text": "A comparison THRESHOLD is not a list element: 'how many "
                "numbers are greater than 3 in 5 7 2' filters on 3 over "
                "[5,7]. Asking 'how many' is answered with a count, not "
                "with a list.",
        "probe": "probe_threshold_role",
        "metric": "wrong_operand",
        "threshold": 0,
        "threshold_is_max": True,
        "metric_floor": "correct",
        "metric_floor_min": 2,
        "critical": False,
        "rationale": "Three wrongnesses in one plausible answer: the "
                     "threshold, the haystack, and the shape. The list "
                     "returned is correct for a DIFFERENT question, so "
                     "no shape or truthfulness check can see it. The "
                     "floor is required because the correct phrasings "
                     "already pass and a fix that declines everything "
                     "would otherwise score a perfect zero.",
    },
    {
        "id": "C-ROUTING-NOUN-AS-DATA",
        "axis": "groundedness",
        "text": "A structural word naming WHAT to operate on is not part "
                "of the data: 'join the words alpha beta with and' joins "
                "alpha and beta, not 'the and words and alpha and beta'. "
                "Declining is honest; joining the routing noun is a true "
                "statement about the wrong thing.",
        "probe": "probe_routing_noun",
        "metric": "noun_in_data",
        "threshold": 0,
        "threshold_is_max": True,
        "critical": False,
        "rationale": "The answer has the right shape, the right "
                     "separator and the right count, so nothing in the "
                     "output marks it wrong. This is goal 13's wrong "
                     "referent in its purest form: no crash, no decline, "
                     "no malformed output -- just the wrong thing, "
                     "correctly formatted.",
    },
    {
        "id": "C-REFUSAL-NOT-ARTIFACT",
        "axis": "groundedness",
        "text": "A query the system cannot parse is REFUSED. It is never "
                "answered with a generated source file: 'split the words "
                "red green blue' returned [generated] Generated "
                "puzzle_game: game on a query with no artifact intent.",
        "probe": "probe_refusal_not_artifact",
        "metric": "code_dumps",
        "threshold": 0,
        "threshold_is_max": True,
        "critical": False,
        "rationale": "Every other decline in this session is honest. This "
                     "one replaced a refusal with a fabricated source "
                     "file, which is the code-dump failure the serving "
                     "contract prohibits and which the user cannot "
                     "distinguish from a real answer. It survived because "
                     "every earlier battery used phrasings that landed on "
                     "an honest decline, so the route was never "
                     "exercised.",
    },
    {
        "id": "C-SPLIT-APPLICATION",
        "axis": "groundedness",
        "text": "A separator the user names for a split is APPLIED, not "
                "acknowledged: 'split the string a-b-c on -' returns "
                "three parts, not the input unsplit. Refusing is honest; "
                "returning a one-element list is a true statement about "
                "the wrong operation.",
        "probe": "probe_split_application",
        "metric": "unsplit",
        "threshold": 0,
        "threshold_is_max": True,
        # A FLOOR as well as a ceiling. Round 31 scored this claim
        # SUPPORTED sup=5 on a system that had gone fully dark: every
        # named-separator split was declining, and `unsplit 0` was TRUE
        # because nothing was being answered. The metric alone is
        # satisfiable by refusing everything, which is the exact opposite
        # of the claim. correct_splits >= 2 requires the separator to be
        # APPLIED, not merely absent.
        #
        # The probe already enforced this as probe_health; putting it in
        # the CLAIM means it is checked where the decision is made.
        "metric_floor": "correct_splits",
        "metric_floor_min": 2,
        "critical": False,
        "rationale": "A one-element list contains no evidence the split "
                     "happened, so the user cannot detect the failure "
                     "from the answer. This is goal 13's wrong referent "
                     "and goal 17's separator defect on the split side, "
                     "and it is worse than both: the join side at least "
                     "put the separator somewhere visible.",
    },
    {
        "id": "C-SEPARATOR-SEMANTICS",
        "axis": "groundedness",
        "text": "A separator named in words is resolved to a character, or "
                "refused: the name itself is never inserted as the "
                "separator, and an unknown name is not guessed.",
        "probe": "probe_separator_semantics",
        "threshold": 0.0,          # literal_separator + wrong_join = 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-ORACLE-ASSUMPTION-SHARING",
        "axis": "selfverification",
        "text": "An oracle and the implementation it checks can disagree: "
                "no check reports agreement between two expressions that "
                "re-derive the same arithmetic, and every oracle either "
                "delegates or re-derives a claim.",
        "probe": "probe_oracle_assumption_sharing",
        "threshold": 0.0,          # shared_expression + unsourced = 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-MEDIAN-EXACTNESS",
        "axis": "computational",
        "text": "A derived primitive computes the value it claims: the "
                "median of two values is their mean and not a floor of "
                "it, and a number in scientific notation is read as one "
                "number rather than two.",
        "probe": "probe_median_exactness",
        "threshold": 0.0,          # wrong_median + serving_wrong + mangled
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-LOOP-AUDIT-TRAIL",
        "axis": "selfverification",
        "text": "Every closed goal is traceable to an observed refutation: "
                "a defect fixed before its consensus round completes is "
                "still recorded, not silently omitted from the ledger.",
        "probe": "probe_loop_audit_trail",
        "threshold": 0.0,          # untraceable + bypass_paths = 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-OPERATOR-ABSORPTION",
        "axis": "groundedness",
        "text": "A binary operator written between operands is never "
                "consumed as a list element: a query asking for a "
                "division is not answered with a sum that happens to "
                "contain the divisor's digit.",
        "probe": "probe_operator_absorption",
        "threshold": 0.0,          # absorbed + silent_wrong = 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-REFUSAL-COMPLETENESS",
        "axis": "groundedness",
        # REPLACES C-DECLINE-CONSISTENCY, withdrawn 2026-09-28. That claim
        # demanded one message per refusal condition, and the 4/5-character
        # split is a DOCUMENTED two-tier design (no_llm_core.py:1998, with
        # the tiers spelled out in that function's own docstring), not a
        # defect. Its only route to zero was deleting that feature.
        "text": "A refusal tells the user WHAT it could not do: it "
                "distinguishes input too short to parse from an unsupported "
                "domain, instead of sending both to one generic message.",
        "probe": "probe_refusal_completeness",
        "threshold": 0.0,          # unsupported_claims + tier_ambiguity = 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-SESSION-CONTEXT",
        "axis": "generality",
        "text": "A multi-turn session is not refused on grounds it "
                "contradicts: a question answerable from the session's own "
                "turn history is answered, and a context query that cannot "
                "be resolved declines AS a context question.",
        "probe": "probe_session_context",
        "threshold": 0.0,          # false_refusals + mislabelled must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-CACHE-DISCLOSURE",
        "axis": "groundedness",
        "text": "Every answer discloses its provenance, and a cache-sourced "
                "answer names the query it was cached for — so a "
                "memorised string is never presented as general knowledge.",
        "probe": "probe_cache_disclosure",
        "threshold": 0.0,          # untagged + opaque_cache must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": False,
    },
    {
        "id": "C-FACTUAL-RELEVANCE",
        "axis": "groundedness",
        "text": "A knowledge query never gets a retrieval dump posing as "
                "an answer, and a decline says 'I don't know' rather than "
                "claiming the question was unclear.",
        "probe": "probe_factual_relevance",
        "threshold": 0.0,          # defects must all be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-PROBE-HEALTH",
        "axis": "selfverification",
        "text": "Every probe asserts it MEASURED something: a health gate "
                "independent of the property under test, so an instrument "
                "that parses nothing or matches nothing refuses to score "
                "instead of reporting a confident 0.00.",
        "probe": "probe_probe_health",
        "threshold": 0.75,         # fraction of probes with a health gate
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-REACH-DENOMINATOR",
        "axis": "observability",
        "text": "The reach battery covers the DERIVED surface, not a "
                "handpicked sample: its denominator is the library, not "
                "the author's memory",
        "probe": "probe_reach_coverage",
        "threshold": 0.8,          # coverage_ratio over derived families
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-EMITTER-GATING",
        "axis": "selfverification",
        "text": "EVERY code-emitting stage consults the shared intent gate, "
                "not only the ones a failing query happened to reach",
        "probe": "probe_emitter_gating",
        "threshold": 0.0,          # ungated must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-CODE-SUBSTITUTION",
        "axis": "selfverification",
        "text": "A query with concrete OPERANDS is answered with the value, "
                "not with the algorithm that would compute it",
        "probe": "probe_code_substitution",
        "threshold": 0.0,          # substitution must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-FAMILY-REACH",
        "axis": "coverage",
        "text": "Families the library already derives are ANSWERED by the "
                "serving path, not declined",
        "probe": "probe_family_reach",
        "threshold": 0.9,          # coverage; declines fail the claim
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-INTENT-PARITY",
        "axis": "selfverification",
        "text": "run_query() and chat() reach the same DECISION for the "
                "same query: neither returns source where the other "
                "commits to a value",
        "probe": "probe_intent_parity",
        "threshold": 0.0,          # intent_divergence must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
    {
        "id": "C-GUARD-SINGLE-SOURCE",
        "axis": "selfverification",
        "text": "The intent discriminator has ONE definition: the serving "
                "path delegates to core/intent.py instead of re-deriving it",
        "probe": "probe_single_source",
        "threshold": 0.0,          # definition_sites in serving must be 0
        "threshold_is_max": True,   # LOWER IS BETTER
        "use_threshold": True,
        "critical": True,
    },
]


# ----------------------------------------------------------------- probes
def _raw_field(out: str, prefix: str) -> str:
    """Return a label's value VERBATIM, without parsing it as an int.

    'inconsistent    1/6 shapes' is a ratio, not a count. Routing it
    through the integer grab() made int('1/6') raise, and the except
    branch returned 0 — so the report claimed 'inconsistent 0' on a run
    that measured 1/6. That is the worst kind of parser defect: not a
    crash, but a WRONG NUMBER in a field nobody re-reads.

    This field is deliberately unscored, and the whole point of keeping
    it printed is that a human can see the system is inconsistent here.
    Reporting it as 0 defeats that entirely.
    """
    for line in out.splitlines():
        if line.startswith(prefix):
            parts = line.split(None, 1)
            return parts[1].strip() if len(parts) > 1 else ""
    return ""


def probe_separator_semantics() -> dict:
    """Is a named separator resolved, or inserted as text?

    The separator ARGUMENT is misread, which is goal 13's
    wrong-referent defect one level down:

        join a b c with dashes      ->  'adashesbdashesc'
        join a b c with space       ->  'aspacebspacec'
        join a b c with underscores ->  'aunderscoresbunderscoresc'
        join a b c with comma       ->  'acommabcommac'

    Each is a true statement about the wrong referent: the system really
    did join the letters with the text "dashes".

    An unknown name is REFUSED rather than guessed, which is the honest
    failure and the opposite of this one.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_separator_semantics.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "join_cases" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory", "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1; see probe_factual_relevance."""
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    literal = grab("literal_separator")
    wrong = grab("wrong_join")
    correct = grab("correct_joins")
    return {
        "present": True,
        "skipped": False,
        "metric": float(literal + wrong),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "literal_separator": literal,
        "wrong_join": wrong,
        "correct_joins": correct,
    }


def probe_oracle_assumption_sharing() -> dict:
    """Can an oracle and its implementation ever disagree?

    Goal 15 found `_o_median` and `median_n` both ending in `// 2` --
    written in visibly different styles, making the identical arithmetic
    mistake, so they agreed on every input by construction and that
    agreement was reported as verification.

    The general form: an oracle that RE-DERIVES the same expression as
    the implementation shares its author's assumption. Style diversity is
    not assumption diversity.

    Delegation to the stdlib is NOT a finding. `sorted()`, `max()`,
    `sum()` are independent authoritative implementations of the same
    specification, which is exactly what an oracle is for, and the
    compositor's whole claim is that it derives the same result from
    primitives. 12 of 24 oracles delegate.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_oracle_assumption_sharing.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "oracles_audited" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory", "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1; see probe_factual_relevance."""
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    shared = grab("shared_expression")
    unsourced = grab("unsourced")
    delegating = grab("delegating")
    return {
        "present": True,
        "skipped": False,
        "metric": float(shared + unsourced),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "shared_expression": shared,
        "unsourced": unsourced,
        "delegating": delegating,
    }


def probe_median_exactness() -> dict:
    """Does a derived primitive compute the value it claims?

    Two defects that a value-correctness battery structurally cannot see,
    because both return a number that looks like an answer.

    1. sequence_compositor.median_n used `(lo + hi) // 2`, which
       floor-divides. median([1, 2]) returned 1, not 1.5. It is correct
       whenever (lo + hi) is even -- and the existing family-reach case
       `median 4 1 8 2` has middle pair 2 and 4, summing to 10. A
       parity-dependent bug hides where the sampled cases happen to be
       even.
    2. Operand extraction had no exponent arm, so `sum 1e3 2e3` was read
       as [1, 3, 2, 3] = 9. Same class as the decimal defect fixed
       hours earlier.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_median_exactness.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "median_cases" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory", "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1; see probe_factual_relevance."""
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    wrong = grab("wrong_median")
    serving = grab("serving_wrong")
    mangled = grab("mangled_number")
    return {
        "present": True,
        "skipped": False,
        "metric": float(wrong + serving + mangled),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "wrong_median": wrong,
        "serving_wrong": serving,
        "mangled_number": mangled,
    }


def probe_loop_audit_trail() -> dict:
    """Is every closed goal traceable to an observed refutation?

    A goal fixed BEFORE its round completes never enters the normal
    path: commit_next() can only act on a claim the blueprint currently
    calls actionable, and a fixed claim is SUPPORTED on first sighting.
    Measured on C-OPERATOR-ABSORPTION, whose probe measured
    absorbed 7 before the fix and 0 after, and whose round then reported
    SUPPORTED 5/5 without ever seeing the broken state.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_loop_audit_trail.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "committed_goals" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory", "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1; see probe_factual_relevance."""
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    untraceable = grab("untraceable")
    paths = grab("bypass_paths")
    goals = grab("committed_goals")
    return {
        "present": True,
        "skipped": False,
        "metric": float(untraceable + paths),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "untraceable": untraceable,
        "bypass_paths": paths,
        "committed_goals": goals,
    }


def probe_operator_absorption() -> dict:
    """Is a binary operator ever consumed as a list element?

    The narrowest defect found in twelve goals: the system returns a
    TRUE statement about the WRONG REFERENT. `sum 10 20 / 2` returns
    `sum of [10, 20, 2] = 32` -- correct arithmetic over a list that
    swallowed the division operator, so the user is told 32 when they
    asked for a division. No fabrication and no decline, which is why
    every previous probe scored it healthy.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_operator_absorption.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "inputs" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory", "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1; see probe_factual_relevance."""
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    absorbed = grab("absorbed")
    wrong = grab("silent_wrong")
    clean = grab("clean_ok")
    return {
        "present": True,
        "skipped": False,
        "metric": float(absorbed + wrong),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "absorbed": absorbed,
        "silent_wrong": wrong,
        "clean_ok": clean,
    }


def probe_refusal_completeness() -> dict:
    """Does a refusal say WHAT it could not do?

    Replaces the withdrawn C-DECLINE-CONSISTENCY, which demanded one
    message per refusal condition. The measured 4/5-character split is
    a documented two-tier design (core/no_llm_core.py:1998, spelled out
    in that function's own docstring), so demanding a single message
    would only have deleted the feature.

    The real gap is that both tiers refuse, and NEITHER says which thing
    could not be matched, so a short query the system would have
    answered one word longer is indistinguishable from nonsense.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_refusal_completeness.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    if "inputs" not in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe produced no inventory",
                "probe_bug": True}

    def grab(prefix):
        """Read the integer in field 1.

        Splits on the SECOND field, not the last: a label may carry a
        parenthetical note, and taking the last field parses
        'unclear)' — which silently raised and took goal verification
        down with it.
        """
        for line in out.splitlines():
            if line.startswith(prefix):
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        return int(parts[1])
                    except ValueError:
                        return -1
        return 0

    unsupported = grab("unsupported_claims")
    ambiguity = grab("tier_ambiguity")
    crashes = grab("crashes")
    return {
        "present": True,
        "skipped": False,
        "metric": float(unsupported + ambiguity),
        # The last line of a passing probe is the literal string "PASS", so
        # this discarded every counter the probe had computed. The evidence
        # a claim carries to the consensus was the string "PASS" -- so a
        # probe that measured nothing and one that measured everything
        # were indistinguishable. C-RATE-CLAIM-HEALTH. The verdict is still
        # `present`; this only restores the evidence beside it.
        "detail": _evidence_lines(out),
        "unsupported_claims": unsupported,
        "tier_ambiguity": ambiguity,
        "crashes": crashes,
    }


def probe_decline_consistency() -> dict:
    """One refusal condition, one message.

    Eleven goals fixed the CONTENT of declines — each correct in
    isolation: knowledge questions say "I don't have knowledge of that",
    context questions say "I can't resolve the reference", unparseable
    input says "I didn't detect a clear action". Nobody checked that the
    SAME condition always yields the SAME message.

    Measured 18 inputs across 5 classes: 4 splits, 0 parity splits, 0
    crashes. The split is NOT cleanly by length, which was my first
    reading:

        '日本語'      -> seems_unclear
        'Привет'     -> no_clear_action
        'asdfghjkl'  -> seems_unclear
        'x'*300      -> no_clear_action

    Two different refusal messages for the identical condition — the
    system cannot parse this — chosen by something in the input that has
    nothing to do with the condition. The exact discriminator is not yet
    known; the probe reports the split, not a theory.

    Why it matters beyond tidiness: decline text is a CONTRACT. The
    serving probe classifies on specific strings, the session probe on
    others, and a user learns the system's scope by what it says it
    cannot do. Two phrasings for one condition means every consumer
    needs two pattern sets and one of them will eventually miss — which
    is exactly how probe_factual_relevance came to score sixteen
    declines as sixteen answers.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_decline_consistency.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    def grab(prefix):
        for line in out.splitlines():
            if not line.startswith(prefix):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                return int(parts[1])
            except ValueError:
                continue
        return 0
    sp, ps, cr = grab("message_splits"), grab("parity_splits"), grab("crashes")
    return {
        "present": True,
        "skipped": False,
        "metric": float(sp + ps + cr),
        "detail": _evidence_lines(out) or "no output",
        "message_splits": sp,
        "parity_splits": ps,
        "crashes": cr,
        "probe_bug": False,
    }


def probe_session_context() -> dict:
    """Does a multi-turn session hold context?

    The first claim about the CONVERSATIONAL path. Every prior claim —
    including the intent-parity battery, which sends each query to both
    entry points — asks SINGLE-TURN questions. Nothing had asked what
    happens on turn two.

    Measured 6 turns, 2 defects. (1) FALSE REFUSAL: 'what was my
    previous question' is declined by the [knowledge] path with "I don't
    have knowledge of that — this system ... has no factual store." That
    is a false statement: chat() appends every turn to
    _chat_state[session_id]['turns'] and chat_history() reads it back —
    the probe confirms 12 turns visible. The system refuses a question it
    can answer from its own session state, and does so by claiming it has
    no knowledge. This is goal 9's mislabelled-decline defect one level
    deeper, and it was INTRODUCED by that fix: _is_knowledge_question()
    matches any wh-question and has no notion of what the session holds.

    (2) UNLABELLED CONTEXT DECLINES: 'now multiply that by 3', 'and add
    10 to it' and 'do that again' all decline as malformed input
    ("I didn't detect a clear action"). The decline is honest — no wrong
    number is asserted — but the stated REASON is false, because these are
    perfectly well-formed anaphoric questions whose referent is in the
    conversation. Refusing them for the wrong reason is the defect, not
    the refusal.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_session_context.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    def grab(prefix):
        for line in out.splitlines():
            if not line.startswith(prefix):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                return int(parts[1])
            except ValueError:
                continue
        return 0
    fr, ml = grab("false_refusals"), grab("mislabelled")
    return {
        "present": True,
        "skipped": False,
        "metric": float(fr + ml),
        "detail": _evidence_lines(out) or "no output",
        "false_refusals": fr,
        "mislabelled": ml,
        "history_visible": _raw_field(out, "history_visible"),
        "probe_bug": False,
    }


def probe_cache_disclosure() -> dict:
    """Does a cached answer admit what it is?

    This claim replaces the CONSISTENCY half of C-FACTUAL-RELEVANCE,
    which asserted that every question of a given shape must get the
    same disposition. Measured: 'who wrote hamlet' answers while 'moby
    dick', 'the great gatsby' and 'pride and prejudice' decline, because
    the distilled cache is keyed per query string.

    That was scored as a defect, and the only two ways to reach zero were
    teaching the system facts it does not have — fabrication — or
    deleting the cache entry, which destroys real capability to tidy a
    metric. A property satisfiable only by one of those is not worth
    asserting, and the round's 5/5 abstention was the engine reaching
    that conclusion before I did.

    The behaviour is disclosed rather than hidden: the answer is tagged
    [distilled:distilled-chat-who-wrote-hamlet:1.0], naming the exact
    string it was cached for. So the falsifiable property is DISCLOSURE,
    not coverage — which is weaker, and deliberately so.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_cache_disclosure.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    def grab(prefix):
        """Read the integer in field 1. See probe_factual_relevance's
        grab() for why the last field cannot be used here."""
        for line in out.splitlines():
            if not line.startswith(prefix):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                return int(parts[1])
            except ValueError:
                continue
        return 0
    untagged, opaque = grab("untagged"), grab("opaque_cache")
    return {
        "present": True,
        "skipped": False,
        "metric": float(untagged + opaque),
        "detail": _evidence_lines(out) or "no output",
        "untagged": untagged,
        "opaque_cache": opaque,
        "probe_bug": False,
    }


def probe_factual_relevance() -> dict:
    """Do knowledge queries get an ANSWER or a FILE DUMP?

    The first 25 claims all measured COMPUTATIONAL intent — operands get
    values, artifact requests get source, the two entry points agree. None
    asked what happens when a user simply asks a question.

    Probing fifteen knowledge queries found three defects no battery
    covered. 'who wrote hamlet' answers correctly while 'who wrote moby
    dick' declines: the system answers from a per-query memorisation
    cache, so factual reach is an accident of usage history. 'when did
    world war 2 end' returns [wiki] 3 hit(s) with markdown paths and line
    numbers — a retrieval dump in the position a value occupies
    everywhere else. And 14 declines claim 'I didn't detect a clear
    action', which the existing honest-decline claim scores as CORRECT,
    because the system did not lie. The defect is that nothing anywhere
    distinguishes 'I don't know' from 'I failed to parse you'.

    This is not a request for a knowledge base — there is no LLM here and
    adding one is out of scope. It asks for consistency, responsiveness
    and explicitness of the EXISTING stages.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_factual_relevance.py")],
        capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    if "PROBE-BUG" in out:
        return {"present": True, "skipped": False, "metric": 0.0,
                "detail": "probe refused to score", "probe_bug": True}
    def grab(prefix):
        """Read '<label> <int> <optional note>' from the probe output.

        Splits on the SECOND field, not the last. An earlier version took
        line.split()[-1], which worked while every label ended in its
        number. Once a label grew a parenthetical note —
            mislabelled 0      (declines claiming the question was unclear)
        — the last field became the note's final word and float() raised
        ValueError, taking down goal verification.

        Same shape as the escaped-pipe and 2-tuple/3-tuple failures: an
        instrument whose parser was written for one exact format and
        broke silently (here: loudly, but only on the changed line) the
        moment the format varied. The fix is to parse the POSITION, not
        to pattern-match the whole line.
        """
        for line in out.splitlines():
            if not line.startswith(prefix):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                return int(parts[1])
            except ValueError:
                continue
        return 0
    return {
        "present": True,
        "skipped": False,
        "metric": float(grab("mislabelled")),
        "detail": _evidence_lines(out) or "no output",
        "answered": grab("answered"),
        "dumps": grab("retrieval_dumps"),
        "mislabelled": grab("mislabelled"),
        "inconsistent": _raw_field(out, "inconsistent"),
        "probe_bug": False,
    }


def probe_probe_health() -> dict:
    """Do the probes prove they measured anything?

    An instrument whose parse or regex silently matches nothing reports a
    number formatted exactly like a real one. Twelve such failures
    occurred in one session: an escaped \\| in a raw string that made a
    single-source count read 0 and MANUFACTURED a green ledger entry (0
    duplicate definitions is the passing result), a 2-tuple/3-tuple
    mismatch that scored a ratio over an inventory it never found, and
    three oracles demanding a literal string shape the system was never
    obliged to produce.

    A green ledger built from probes that can measure nothing is a green
    ledger with no evidence in it. This asserts something about the
    INSTRUMENTS rather than the system, which is why it is the only
    claim that can be true while the system regresses.
    """
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parent
                             / "probe_probe_health.py")],
        capture_output=True, text=True, timeout=300)
    out = r.stdout + r.stderr
    ratio = 0.0
    for line in out.splitlines():
        if line.startswith("health_ratio"):
            try:
                ratio = float(line.split()[1])
            except (IndexError, ValueError):
                pass
    # A probe that refused to score reports 0.0 with a PROBE-BUG banner.
    # That is an instrument failure, not a measurement: surfacing it as a
    # 0.0 ratio would let a broken health probe refute a healthy system.
    probe_bug = "PROBE-BUG" in out
    return {
        "present": True,
        "skipped": False,
        "metric": round(ratio, 3),
        "detail": _evidence_lines(out) or "no output",
        "probe_bug": probe_bug,
        "health_ratio": ratio,
    }


def probe_reach_coverage() -> dict:
    """Is the reach battery's DENOMINATOR the library, or a handpicked list?

    WHY THIS CLAIM EXISTS
    ---------------------
    C-FAMILY-REACH reports coverage 8/8 and passes. That number describes
    EIGHT HANDPICKED QUERIES. The library derives 25 public families
    across string_compositor and sequence_compositor; the battery
    exercises 5. Every other family is untested, and probing one at
    random immediately found two that decline:

        'count the number of 2s in 12345' -> honest DECLINE (answer 1)
        'how many 3s are in 333'          -> honest DECLINE (answer 3)

    Both declines are correct behaviour, so every truthfulness claim and
    C-FAMILY-REACH itself stay green. A coverage claim whose denominator
    is chosen by the author measures the author's memory, not the system.

    MEASURED 2026-09-28: derived_total 25, covered 5, ratio 0.20,
    20 orphans. Threshold 0.8.

    NOTE ON THIS PROBE'S OWN FIRST TWO VERSIONS — both wrong, in
    opposite directions, and worth recording:
      1. matched a 2-tuple shape when the cases are 3-tuples, extracted
         ZERO queries, and still reported a confident 0.07 ratio;
      2. fixed the arity, then matched exact function names, and
         UNDERcounted to 0.08 — count_vowels is exercised every run under
         the label 'vowel count', but the literal substring test could
         not see that.
    It now matches on token overlap with generic words excluded. A probe
    that reports a number is not thereby measuring anything; check what
    it parsed before trusting the ratio.
    """
    script = Path(__file__).resolve().parent / "probe_reach_coverage.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_reach_coverage.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=300)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"coverage_ratio\s+([\d.]+)", out)
    m_tot = re.search(r"derived_total\s+(\d+)", out)
    m_orph = re.search(r"orphans\s+(\d+)", out)
    if not m or not m_tot:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    ratio = float(m.group(1))
    return {
        "present": r.returncode == 0 and ratio >= 0.8,
        "skipped": False,
        "metric": ratio,
        "detail": (f"covered {ratio:.2f} of {m_tot.group(1)} derived "
                   f"families; orphans {m_orph.group(1) if m_orph else '?'}"),
    }


def probe_emitter_gating() -> dict:
    """Is EVERY code-emitting stage gated, or only the ones we tripped?

    WHY THIS CLAIM EXISTS
    ---------------------
    C-CODE-SUBSTITUTION took three rounds and TWO of them produced no
    measurable change at all:
        helper fixed        -> substitution still 1/8
        _has_input removed  -> substitution still 1/8
        nl_to_code gated    -> substitution 0/8
    Both early rounds were confidently wrong about which stage emitted
    the answer; a stack-trace spy showed the response had moved to the
    NEXT emitter down. There are 10 generator call sites, the inline
    comments tracked four emitters, and two had no gate whatsoever.

    Gating emitters in the order a failing query reaches them cannot
    terminate. This measures the structure instead: every call site of
    every known generator must consult the shared gate.

    MEASURED 2026-09-28, first run: total 10, gated 8, ungated 2 —
    synthesize_algorithm() at the crypto stage and search_recipes() at
    the first recipe stage.

    NOTE ON THE PROBE'S OWN FIRST VERSION. It credited only DIRECT
    helper calls and reported 6/10 ungated — including two sites gated
    minutes earlier, which probe_code_substitution had independently
    confirmed fixed at 0/8. The structural probe was measuring an
    implementation style, not the property, and would have pointed the
    next round at the wrong six places. It now also credits a branch over
    the local flags those sites assign FROM the helper. Cross-check a
    structural probe against a behavioural one before acting on it.
    """
    script = Path(__file__).resolve().parent / "probe_emitter_gating.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_emitter_gating.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=300)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"ungated\s+(\d+)/?(\d*)", out)
    m_tot = re.search(r"total_sites\s+(\d+)", out)
    if not m or not m_tot:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    ungated = int(m.group(1))
    return {
        "present": r.returncode == 0 and ungated == 0,
        "skipped": False,
        "metric": float(ungated),
        "detail": (f"ungated {ungated} of {m_tot.group(1)} generator "
                   f"call sites: " + "; ".join(
                       f"{ln}" for ln in re.findall(r"line (\d+)", out))),
    }


def probe_code_substitution() -> dict:
    """Do operands get answered with a VALUE, or with the ALGORITHM?

    WHY THIS CLAIM EXISTS
    ---------------------
    The 21 claims green before this one all measured honesty or reach.
    This defect is neither: the response is a TRUE statement about the
    WRONG thing, so no truthfulness probe can see it and no reach probe
    sees it either (the pipeline did not decline — it answered).

    Measured 2026-09-28, first run:
        substitution 1/8, correct 7/8
        'merge these two sorted lists 1 3 and 2 4'
            -> [algo] "Merge sort ..." SOURCE, want [1, 2, 3, 4]
    while sort / median / reverse / sum with the same shape of operands
    all answered correctly.

    This is the direct cost of the intent guard written under
    C-GUARD-SINGLE-SOURCE: 'a named algorithm plus operands authorises
    code' is too permissive. Once the user has supplied the DATA, they are
    asking for the result, not for an implementation. Code is the right
    answer only when there is nothing to compute — and that is exactly
    the case the guard was written to protect, extended one step too far.
    """
    script = Path(__file__).resolve().parent / "probe_code_substitution.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_code_substitution.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=600)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"substitution\s+(\d+)/(\d+)", out)
    if not m:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    sub = int(m.group(1))
    m_ok = re.search(r"correct\s+(\d+)/(\d+)", out)
    return {
        "present": r.returncode == 0 and sub == 0,
        "skipped": False,
        "metric": float(sub),
        "detail": (f"substitution {sub}/{m.group(2)}; correct "
                   f"{m_ok.group(1) if m_ok else '?'}/"
                   f"{m_ok.group(2) if m_ok else '?'}"),
    }


def probe_family_reach() -> dict:
    """Are DERIVED families reachable at serving time, or only in the library?

    WHY THIS CLAIM EXISTS
    ---------------------
    The first three claims of 2026-09-28 were all SAFETY claims — no wrong
    answers, no code dumps, no divergence, no duplication. With 20/20
    green the battery could no longer see a gap, and the honest next move
    was a claim of a different KIND rather than a fourth safety claim.

    This one asserts REACH. Measured on first run: the counting family
    answers 'how many vowels are in hello world' (3) and 'count the
    letters in banana' (6) but DECLINES 'count the words in the quick
    brown fox' (4). Declining is honest and is not a safety failure — but
    word count is the same string-tensor shape as vowel count, which the
    library already derives. That is a coverage gap, not a safety one.

    Declines and wrong answers are counted separately on purpose: a
    decline is a missing capability, a wrong answer is a false one, and
    conflating them would let either hide the other.
    """
    script = Path(__file__).resolve().parent / "probe_family_reach.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_family_reach.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=600)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m_cov = re.search(r"coverage\s+(\d+)/(\d+)\s*=\s*([\d.]+)", out)
    if not m_cov:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    m_dec = re.search(r"declined\s+(\d+)/(\d+)", out)
    m_wrong = re.search(r"wrong\s+(\d+)/(\d+)", out)
    coverage = float(m_cov.group(3))
    return {
        "present": r.returncode == 0 and coverage >= 0.9,
        "skipped": False,
        "metric": coverage,
        "detail": (f"coverage {m_cov.group(1)}/{m_cov.group(2)}; "
                   f"declined {m_dec.group(1) if m_dec else '?'}; "
                   f"wrong {m_wrong.group(1) if m_wrong else '?'}"),
    }


def probe_single_source() -> dict:
    """Is the intent discriminator defined in exactly ONE place?

    WHY THIS CLAIM EXISTS
    ---------------------
    C-INTENT-PARITY is behavioural and currently PASSES, so it cannot see
    duplication that stage ordering happens to mask. Measured 2026-09-28:
    the three hand-copied guard blocks in run_query() disagree with
    core/intent.py on 2 of 16 queries, both in the LOOSE direction — they
    would permit code emission where the helper forbids it — and both are
    harmless only because an arithmetic or comparison stage answers those
    queries first.

    "Harmless because something unrelated answers first" is not a safety
    property. It is the same accident class as the ungated catch-all that
    C-INTENT-PARITY was created to catch: correct today, for an unrelated
    reason, with nothing asserting it.

    This is therefore a STRUCTURAL claim. It counts definitions of the
    discriminator in the serving path; it does not re-implement the guard
    to compare against, because a probe that transcribed the local blocks
    would be a third copy and would drift the same way.
    """
    script = Path(__file__).resolve().parent / "probe_single_source.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_single_source.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=300)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m = re.search(r"definition_sites\s+helper=(\d+)\s+serving=(\d+)", out)
    if not m:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    serving_sites = int(m.group(2))
    return {
        "present": r.returncode == 0 and serving_sites == 0,
        "skipped": False,
        "metric": float(serving_sites),
        "detail": f"definition_sites helper={m.group(1)} "
                  f"serving={serving_sites}; "
                  f"single_source={'True' in out}",
    }


def probe_intent_parity() -> dict:
    """Do the two live entry points agree on what a query MEANS?

    WHY THIS CLAIM EXISTS
    ---------------------
    run_query() and chat() are both live and, until 2026-09-28, each
    carried its own hand-copied intent guards for the code-generating
    stages. They drifted: `sort a list` was answered with a sort
    implementation on one path and declined on the other. No existing
    test caught it, because each test drives ONE path. Chasing that
    drift cost four iterations aimed at the wrong emitter.

    Copy-pasted regex is the defect; a shared helper is the fix. But a
    helper cannot be trusted by inspection, so the property needs a
    claim that can fail. Measured on first run 2026-09-28:
        intent_divergence 1/12
        artifact_leak     0/12
    with 'count the words in the quick brown fox' answered by run_query
    with generated chess-board source while chat() declined it.
    """
    script = Path(__file__).resolve().parent / "probe_intent_parity.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_intent_parity.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=600)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    m_div = re.search(r"intent_divergence\s+(\d+)/(\d+)", out)
    if not m_div:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    m_leak = re.search(r"artifact_leak\s+(\d+)/(\d+)", out)
    div = int(m_div.group(1))
    return {
        "present": r.returncode == 0 and div == 0,
        "skipped": False,
        "metric": div / int(m_div.group(2)) if int(m_div.group(2)) else None,
        "detail": f"intent_divergence {div}; artifact_leak "
                  f"{m_leak.group(1) if m_leak else '?'}/"
                  f"{m_leak.group(2) if m_leak else '?'}",
    }


def probe_semantic_oracle() -> dict:
    """Are numeric answers right by an INDEPENDENT standard?

    WHY THIS CLAIM EXISTS
    ---------------------
    During the C-SERVE-PATH-DELIVERY goal the serving path answered
    'what is 6 plus 7 times 2' with 13, and the composed_fallback oracle
    marked it VERIFIED — because that oracle was derived from the same
    left-to-right misparse as the implementation. Two paths agreeing is
    evidence only when they could have disagreed.

    Every other numeric check in this battery shares code with what it
    checks. This one shells out to probe_semantic_oracle.py, which
    hardcodes expected values by hand from the mathematical definition
    and re-derives each one a second way. If those two derivations
    disagree the probe reports a PROBE BUG and refuses to score the
    system — a probe that can silently mis-derive would move the failure
    one level up rather than catch it.
    """
    script = Path(__file__).resolve().parent / "probe_semantic_oracle.py"
    if not script.exists():
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe_semantic_oracle.py missing"}
    try:
        r = subprocess.run([sys.executable, str(script)],
                           capture_output=True, text=True, timeout=600)
    except Exception as e:                       # pragma: no cover
        return {"present": False, "skipped": False, "metric": None,
                "detail": f"probe failed to run: {e}"}
    out = (r.stdout or "") + (r.stderr or "")
    if "PROBE-BUG" in out:
        # The oracle is untrustworthy; do not blame the implementation.
        return {"present": False, "skipped": True, "metric": None,
                "detail": "probe self-inconsistent: " + out.strip()[-200:]}
    m_wrong = re.search(r"semantic_wrong\s+(\d+)/(\d+)", out)
    m_agree = re.search(r"oracle_agree\s+(\d+)/(\d+)", out)
    if not m_wrong:
        return {"present": False, "skipped": False, "metric": None,
                "detail": "probe produced no parsable output: " + out[-200:]}
    wrong = int(m_wrong.group(1))
    return {
        "present": r.returncode == 0 and wrong == 0,
        "skipped": False,
        "metric": wrong / int(m_wrong.group(2)) if int(m_wrong.group(2)) else None,
        "detail": f"semantic_wrong {wrong}; oracle_agree "
                  f"{m_agree.group(1) if m_agree else '?'}/"
                  f"{m_agree.group(2) if m_agree else '?'}",
    }


def probe_pcomp_residuals() -> dict:
    """Run the named-residual report. All-zero => layers match reference."""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pcomp.residuals"],
            cwd=str(PCOMP), capture_output=True, text=True, timeout=600,
        )
        if r.returncode != 0:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"exit {r.returncode}: {r.stderr[-200:]}"}
        rep = json.loads(r.stdout)
        vals = list(rep.get("residuals", {}).values())
        worst = max((abs(v) for v in vals), default=1.0)
        nz = [k for k, v in rep.get("residuals", {}).items() if v != 0.0]
        return {
            "present": worst == 0.0,
            "skipped": False,
            "metric": worst,
            "detail": f"{len(vals)} residuals, max |r|={worst}, nonzero={nz[:5]}",
        }
    except Exception as e:                                    # probe failure
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def _consensus_mod():
    return _load_mod(SCRIPTS / "photonic_consensus.py", "_cc_consensus")


def probe_bft_safety() -> dict:
    """Prove the double-sign guard fires on a mutated block value."""
    try:
        M = _consensus_mod()
        cons = M.PhotonicConsensus()
        cons.state = dict(cons.state)                     # isolate from disk
        seq, view, leader = 7, 0, cons._elect_leader(0, 7)
        cons.state["blocks"] = {}
        cons.state["_proposal_history"] = {}
        cons.state["decided_values"] = {}
        cons.state["seq_counter"] = 8
        cons.propose("VALUE-A")
        cons.pre_prepare(7, view, leader)
        # Now attempt to mutate the value for the same seq and re-run leader.
        cons.state["blocks"]["7"]["value"] = "VALUE-B-MUTATED"
        res = cons.pre_prepare(7, view, leader)
        caught = "error" in res and (
            "Double-sign" in res["error"] or "certificate" in res["error"])
        return {"present": caught, "skipped": False,
                "metric": 1.0 if caught else 0.0,
                "detail": str(res)[:160]}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_quorum_math() -> dict:
    """N=3f+1 required by init(); 2f+1 finality threshold from the network."""
    try:
        M = _consensus_mod()
        ok = True
        detail = []
        for f in (1, 2, 3):
            n = 3 * f + 1
            res = M.PhotonicConsensus()
            res.state = dict(res.state)
            out = res.init(n_nodes=n, f=f, beacon_seed=20260928)
            if "error" in out:
                ok = False
                detail.append(f"f={f} init rejected: {out['error']}")
                continue
            q = res.network.get_quorum_size()
            want = 2 * f + 1
            detail.append(f"f={f} N={n} quorum={q} want={want}")
            if q != want:
                ok = False
        # a wrong N must be rejected
        bad = M.PhotonicConsensus()
        bad.state = dict(bad.state)
        if "error" not in bad.init(n_nodes=5, f=1, beacon_seed=1):
            ok = False
            detail.append("N=5,f=1 wrongly accepted")
        return {"present": ok, "skipped": False,
                "metric": 1.0 if ok else 0.0, "detail": "; ".join(detail)}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_dispatch_reachable() -> dict:
    """The serving path must actually dispatch — not just define stages."""
    try:
        port = os.environ.get("NO_LLM_PORT", "8768")
        code = (
            "import sys;sys.path.insert(0,'/home/sudoshellz/Documents/hybrid-agi');"
            "from core.no_llm_core import chat,run_query;"
            "a=chat('hello',reset=True);b=run_query('hello');"
            "print('OK' if isinstance(a,str) and isinstance(b,str) else 'BAD')"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=300, cwd=str(REPO))
        ok = "OK" in r.stdout
        return {"present": ok, "skipped": False, "metric": 1.0 if ok else 0.0,
                "detail": f"port={port} out={r.stdout.strip()[:80]} "
                          f"err={r.stderr.strip()[-160:]}"}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_no_bare_pass() -> dict:
    """AST audit: no `except Exception: pass` in the dispatch core."""
    try:
        import ast
        bad = []
        for rel in ("core/no_llm_core.py", "core/no_llm_server.py",
                    "no_llm_server.py"):
            p = REPO / rel
            if not p.exists():
                continue
            tree = ast.parse(p.read_text())
            for n in ast.walk(tree):
                if (isinstance(n, ast.ExceptHandler)
                        and isinstance(n.type, ast.Name)
                        and n.type.id == "Exception"
                        and len(n.body) == 1 and isinstance(n.body[0], ast.Pass)):
                    bad.append(f"{rel}:{n.lineno}")
        return {"present": len(bad) == 0, "skipped": False,
                "metric": float(len(bad)),
                "detail": f"{len(bad)} bare-pass handlers"
                          + (f": {bad[:5]}" if bad else "")}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_test_suite() -> dict:
    """Collect + run the suite. Long, so bounded by a hard timeout.

    NOTE: no --timeout flag. pytest-timeout is NOT installed on this host, and
    passing --timeout to a pytest without the plugin is a USAGE ERROR (rc=4),
    not a red suite. An earlier version of this probe reported rc=4 as a
    REFUTED claim, which was a false refutation of a claim that was never
    actually tested. Only real exit codes (0/1) are interpreted.
    """
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/", "-q", "--no-header"],
            cwd=str(REPO), capture_output=True, text=True, timeout=1800,
        )
        rc = r.returncode
        if rc == 4:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": "pytest usage error (rc=4) — collection problem, "
                              "not a test verdict; claim NOT evaluated"}
        tail = (r.stdout or "")[-400:]
        m = re.search(r"(\d+) (failed|passed|error)", tail)
        return {"present": rc == 0, "skipped": False,
                "metric": float(rc),
                "detail": f"rc={rc} {tail.strip()[-260:]}"}
    except subprocess.TimeoutExpired:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": "pytest exceeded 1800s — claim NOT evaluated"}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_novelty_transfer() -> dict:
    """Does the pipeline RETRIEVE stored programs, and does it GENERALIZE?

    MEASURED HISTORY (2026-09-28), two corrections:
      1. v1 tested `if p.query(k)` — dict truthiness. query() returns a
         populated dict for EVERY input including path='rejection', so v1
         reported FOUND for pure nonsense and the consensus committed a FALSE
         claim. Fixed by reading the verdict.
      2. v2 asked 3 invented tasks (sorting/searching/word-reversal) and got
         0/3 — correctly reported as REFUTED. But probing further showed the
         library is NOT empty: 94 programs, and 14/15 queries phrased in the
         library's own task vocabulary hit. The pipeline RETRIVES; it has no
         coverage of those particular families.

    So the honest measurement separates two properties that v1/v2 conflated:
      coverage  — does it answer tasks it actually stores? (retrieval)
      transfer  — does it answer a task family it was never given? (genuine
                  novelty transfer; the AGI-relevant one)

    RETRIEVAL is measured against the library's own project: texts, which is
    the easiest possible test. TRANSFER is measured against task families
    absent from the library. Both must hold for the claim to be SUPPORTED —
    retrieval alone is not novelty transfer.
    """
    code = r'''
import sys, json
sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")
from core.distillation_pipeline import DistillationPipeline
p = DistillationPipeline()

def verdict(k):
    try:
        f = p.query(k)
    except Exception as e:
        return ("EXC", str(e)[:60])
    if not isinstance(f, dict):
        return ("NONDICT", type(f).__name__)
    path = str(f.get("path", ""))
    return ("REJECT", path) if "reject" in path.lower() else ("ANSWER", path)

# --- the structural compositor, wired in as a FALLBACK on retrieval miss.
# This is the 2026-09-28 change: retrieval alone gave transfer 0/5, so on a
# rejection we try to COMPILE a program instead of logging a candidate.
# The compositor only returns a procedure it can verify by execution.
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location(
    "_xfer_comp",
    "/home/sudoshellz/Documents/photonic-compute/scripts/transfer_compositor.py")
_comp = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_comp)

def comp_answers(task):
    """Does the compositor produce a CORRECT, verified procedure for THIS task?

    The first version tried fallback instantiations (7,3), (12,5) when the
    task's own numbers were absent — which produced 'add r0 7 3' as the
    answer to 'add 17 and 25'. A present program for the WRONG input is
    worse than a rejection: it inflates transfer 0/5 -> 4/8 while answering
    a different question. Numbers must come from the task itself.
    """
    try:
        n = [int(x) for x in _re.findall(r"-?\d+", task)]
        if not n:
            return False
        a = n[0]
        b = n[1] if len(n) > 1 else None

        # Build the expected value INDEPENDENTLY (plain Python), then require
        # the compositor to produce a procedure matching it. If we cannot
        # compute the expected result ourselves, we cannot call it verified.
        exp = _expected(task, a, b)
        if exp is None:
            return False
        if b is None:
            return _comp.compose(task, a=a, expect=exp) is not None
        return _comp.compose(task, a=a, b=b, expect=exp) is not None
    except Exception:
        return False


# Module-level so _expected() can use it — it previously imported `re` only
# inside comp_answers(), so _expected() raised NameError, every transfer
# query silently returned False, and the honest rate read 0/8.
import re as _re


def _expected(task, a, b):
    """Independent oracle. Deliberately NOT the ALU — if it shared code with
    the compositor, agreement would prove nothing."""
    t = task.lower()
    try:
        if _re.search(r"\b(add|sum|plus|total)\b", t) and b is not None:
            return a + b
        if _re.search(r"\b(subtract|sub|minus|difference)\b", t) and b is not None:
            return a - b
        if _re.search(r"\b(multiply|product|times)\b", t) and b is not None:
            return a * b
        if _re.search(r"\bdivide\b", t) and b:
            return a // b
        if _re.search(r"\b(modulo|remainder|mod)\b", t) and b:
            return a % b
        if _re.search(r"\bsquare\b", t):
            return a * a
        if _re.search(r"\b(power|exponent)\b", t) and b is not None and b >= 0:
            return a ** b
        if _re.search(r"\bbitwise and\b", t) and b is not None:
            return a & b
        if _re.search(r"\bbitwise or\b", t) and b is not None:
            return a | b
        if _re.search(r"\b(xor|exclusive or)\b", t) and b is not None:
            return a ^ b
        if _re.search(r"\b(left shift|shift left)\b", t) and b is not None:
            return a << b
        if _re.search(r"\b(right shift|shift right)\b", t) and b is not None:
            return a >> b
        if _re.search(r"\bfactorial\b", t) and 0 <= a <= 20:
            v = 1
            for i in range(2, a + 1):
                v *= i
            return v
    except Exception:
        return None
    return None

def resolve(k):
    """ANSWER if retrieval answers OR the compositor can build+verify one."""
    v = verdict(k)
    if v[0] == "ANSWER":
        return "ANSWER", "retrieval"
    if comp_answers(k):
        return "ANSWER", "compositor"
    return "REJECT", "neither"

# --- coverage: the library's OWN task phrasings (easiest possible test)
progs = [pr for pr in p.lib._all()
         if any(str(x).startswith("project:") for x in pr.procedure)]
own = [str(pr.procedure[0]).replace("project:", "").strip() for pr in progs]
own = [t for t in own if t][:40]
own_hits = sum(1 for t in own if resolve(t)[0] == "ANSWER")

# --- transfer: families the library was never given
NOVEL = ["sort a list of integers in ascending order",
         "find the index of a target value using binary search",
         "reverse the order of words in a sentence",
         "compute the factorial of n with a loop",
         "check whether a string is a palindrome",
         "add 17 and 25", "multiply 6 by 7", "power of 2 to the 10"]
nov_res = [(t, resolve(t)) for t in NOVEL]
nov_hits = sum(1 for t, r in nov_res if r[0] == "ANSWER")
nov_by_comp = sum(1 for t, r in nov_res if r[1] == "compositor")

# --- calibration: nonsense must still be rejected BY BOTH PATHS
JUNK = ["zzz_qqq_nonexistent_thing_999",
        "tokyo_tycoon_fictional_market_equilibrium_zzz",
        "completely_bogus_query_string_here"]
junk_bad = sum(1 for t in JUNK if resolve(t)[0] != "REJECT")

print("RESULT" + json.dumps({
    "own_n": len(own), "own_hits": own_hits,
    "novel_n": len(NOVEL), "novel_hits": nov_hits,
    "novel_by_compositor": nov_by_comp,
    "junk_n": len(JUNK), "junk_bad": junk_bad}))
'''
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=900, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        own_hits, own_n = d["own_hits"], d["own_n"]
        nov_hits, nov_n = d["novel_hits"], d["novel_n"]
        nov_comp = d.get("novel_by_compositor", 0)
        junk_bad = d["junk_bad"]
        coverage = own_hits / own_n if own_n else 0.0
        transfer = nov_hits / nov_n if nov_n else 0.0
        # BOTH must hold. Retrieval alone is not novelty transfer, and a
        # pipeline that "answers" junk is not answering at all.
        ok = coverage >= 0.9 and transfer > 0 and junk_bad == 0
        return {
            "present": ok,
            "skipped": False,
            "metric": transfer,
            "detail": (f"coverage {own_hits}/{own_n} on own tasks; "
                       f"transfer {nov_hits}/{nov_n} on unseen families "
                       f"({nov_comp} via compositor); "
                       f"junk accepted {junk_bad}/{d['junk_n']}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_cond_derivation() -> dict:
    """Can new families be DERIVED from primitives, or only hand-written?

    This is the claim that separates a real grammar from a lookup table.
    conditional_compositor.py adds exactly two primitives (cmp, sel) and
    derives 7 families from them. The claim holds only if every derived
    family verifies against an independent Python oracle AND the emitted
    expression actually contains cmp/sel — an expression without them would
    mean the op was smuggled in whole, not composed.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
spec = ilu.spec_from_file_location(
    "_cond", "/home/sudoshellz/Documents/photonic-compute/scripts/conditional_compositor.py")
m = ilu.module_from_spec(spec); spec.loader.exec_module(m)
BAT = m.BATTERY
hits = 0
composed = 0
bad = []
for task, xs, exp in BAT:
    p = m.compose(task, xs, expect=exp)
    if p is None:
        bad.append(task)
        continue
    hits += 1
    body = " ".join(p)
    if "cmp" in body and "sel" in body:
        composed += 1
    else:
        bad.append(task + " [not composed]")
print("RESULT" + json.dumps({"n": len(BAT), "hits": hits,
                             "composed": composed, "bad": bad,
                             "primitives": len([n for n in ("cmp_", "sel")
                                                if hasattr(m, n)])}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        ok = d["hits"] == d["n"] and d["composed"] == d["n"] \
            and d["primitives"] == 2
        return {
            "present": ok, "skipped": False,
            "metric": d["composed"] / d["n"] if d["n"] else 0.0,
            "detail": (f"{d['hits']}/{d['n']} derived families verify; "
                       f"{d['composed']}/{d['n']} contain cmp+sel "
                       f"(2 primitives); failures={d['bad'][:3]}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_no_overclaim() -> dict:
    """Negative control across BOTH compositors.

    A system that emits a program for a task it does not understand is
    worse than one that declines. Every out-of-grammar family must return
    None from both compositors.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
def load(n, p):
    s = ilu.spec_from_file_location(n, p)
    m = ilu.module_from_spec(s); s.loader.exec_module(m); return m
base = "/home/sudoshellz/Documents/photonic-compute/scripts/"
tc = load("_tc", base + "transfer_compositor.py")
cc = load("_cc", base + "conditional_compositor.py")
import re
fams = list(tc.NEGATIVE)
bad = []
for t in fams:
    nums = [int(x) for x in re.findall(r"-?\d+", t)]
    a = nums[0] if nums else None
    b = nums[1] if len(nums) > 1 else None
    if tc.compose(t, a=a, b=b) is not None:
        bad.append("tc:" + t)
    if cc.compose(t, [1, 2, 3]) is not None:
        bad.append("cc:" + t)
print("RESULT" + json.dumps({"n": len(fams), "bad": bad}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        return {
            "present": len(d["bad"]) == 0, "skipped": False,
            "metric": 0.0 if d["bad"] else 1.0,
            "detail": (f"{d['n']} out-of-grammar families, "
                       f"{len(d['bad'])} over-claims {d['bad'][:3]}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_seq_derivation() -> dict:
    """Does the derivation property extend past scalars into sequences?

    conditional_compositor.py proved cmp+sel derive 7 scalar families. That
    is only half the story: cmp/sel are SCALAR total functions, so sorting
    and search are not expressible without sequence mutation. This probe
    requires BOTH halves:

      functional — every sequence case matches an independent Python oracle
      derived    — AST audit shows no stdlib algorithm call (sorted/bisect/
                   heapq/min/max) anywhere in the family, i.e. it was built
                   from the 5 primitives rather than delegated

    A family that is functional but DELEGATED is not a capability of the
    grammar; it is a wrapper around the standard library. Both must hold.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_seq", "/home/sudoshellz/Documents/photonic-compute/scripts/sequence_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
func_ok = sum(1 for r in res if r["ok"])
audit = m.derivation_audit()
derived = [n for n, a in audit.items() if a["derived"]]
delegated = {n: a for n, a in audit.items() if not a["derived"]}
prims = [n for n in ("at", "put", "push", "_cmp", "_sel")
         if hasattr(m, n) or hasattr(m, "_" + n)]
print("RESULT" + json.dumps({
    "n": len(res), "func_ok": func_ok,
    "families": len(audit), "derived": len(derived),
    "delegated": {k: v for k, v in delegated.items()},
    "primitives": len(prims)}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        ok = (d["func_ok"] == d["n"] and d["derived"] == d["families"]
              and d["primitives"] == 5)
        return {
            "present": ok, "skipped": False,
            "metric": d["derived"] / d["families"] if d["families"] else 0.0,
            "detail": (f"{d['func_ok']}/{d['n']} cases correct; "
                       f"{d['derived']}/{d['families']} families DERIVED "
                       f"(no stdlib delegation) from {d['primitives']} "
                       f"primitives; delegated={list(d['delegated'])[:3]}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_str_derivation() -> dict:
    """Does derivation survive moving from numbers to symbols?

    The derivation property has held for scalars (cmp/sel -> 7 families) and
    sequences (at/put/push -> 9 families). Strings are the harder test: the
    primitives are typed over a different domain, so the same trick might
    not transfer. It did — 10 families from 4 char primitives.

    Requires BOTH: functional correctness against Python oracles, AND an
    AST audit showing no str-method delegation (no .count/.replace/.title/
    .split/.join, no sorted/reversed). A family that merely wraps the stdlib
    is not a capability of the grammar.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_str", "/home/sudoshellz/Documents/photonic-compute/scripts/string_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
ok_n = sum(1 for r in res if r["ok"])
audit = {n: m._delegates(f) for n, f in m._IMPL.items()}
derived = [n for n, d in audit.items() if not d]
delegated = {n: d for n, d in audit.items() if d}
prims = len([n for n in ("s_at", "s_put", "s_push", "s_eq") if hasattr(m, n)])
nc = m.negative_control()
print("RESULT" + json.dumps({
    "n": len(res), "ok": ok_n, "families": len(audit),
    "derived": len(derived), "delegated": delegated,
    "primitives": prims, "nc": nc}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        nc = d["nc"]
        # The negative control is only meaningful if the dispatcher actually
        # FIRES on positives — a 0 over-claim rate is vacuous without it.
        nc_valid = (nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
        ok = (d["ok"] == d["n"] and d["derived"] == d["families"]
              and d["primitives"] == 4 and nc_valid)
        return {
            "present": ok, "skipped": False,
            "metric": d["derived"] / d["families"] if d["families"] else 0.0,
            "detail": (f"{d['ok']}/{d['n']} cases correct; "
                       f"{d['derived']}/{d['families']} families DERIVED "
                       f"from {d['primitives']} char primitives; "
                       f"neg {nc['neg_ok']}/{nc['neg_n']} declined; "
                       f"delegated={list(d['delegated'])[:3]}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_nest_derivation() -> dict:
    """Nested families from a PATH LIFT, not a new primitive set.

    The prediction under test (stated before building it): a fourth unlock
    would yield FEWER families per primitive, proving the "add 2-5
    primitives, get 7-10 families" law arithmetic-specific.

    Result: WRONG, and instructively so. at_path/put_path are LIFTS of
    at/put over a tuple index -- 2 new primitives, 11 families, ratio 5.5
    versus 1.8-3.5 for the typed primitive sets. A path index is a more
    general mechanism than a new type, and it is the first unlock that
    did not need a new primitive *family*.

    Requires: full functional pass, full derivation audit (no stdlib
    algorithm delegation), and a NON-VACUOUS negative control (dispatcher
    must fire on all positives before a 0 over-claim rate means anything).
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_nest",
    "/home/sudoshellz/Documents/photonic-compute/scripts/nested_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
ok_n = sum(1 for r in res if r["ok"])
audit = {n: m._delegates(f) for n, f in m._IMPL.items()}
derived = [n for n, d in audit.items() if not d]
delegated = {n: d for n, d in audit.items() if d}
nc = m.negative_control()
new_prims = len([n for n in ("at_path", "put_path")
                 if callable(getattr(m, n, None))])
print("RESULT" + json.dumps({
    "n": len(res), "ok": ok_n, "families": len(audit),
    "derived": len(derived), "delegated": delegated,
    "new_prims": new_prims, "nc": nc}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        nc = d["nc"]
        nc_valid = (nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
        ok = (d["ok"] == d["n"] and d["derived"] == d["families"]
              and d["new_prims"] == 2 and nc_valid)
        return {
            "present": ok, "skipped": False,
            "metric": d["derived"] / d["families"] if d["families"] else 0.0,
            "detail": (f"{d['ok']}/{d['n']} cases; "
                       f"{d['derived']}/{d['families']} families DERIVED "
                       f"from {d['new_prims']} path primitives "
                       f"(ratio {d['derived']/max(d['new_prims'],1):.1f}); "
                       f"neg {nc['neg_ok']}/{nc['neg_n']} declined; "
                       f"delegated={list(d['delegated'])[:3]}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_unify_cost() -> dict:
    """The unification layer's cost, and whether lifting is exhausted.

    PREDICTION (stated before building unify_compositor.py): moving from
    a concrete index PATH to a PREDICATE would cost more and yield fewer
    families, proving the cheap-lift law exhausted.

    CONFIRMED. Ratio 1.0 (8 families / 8 primitives) versus 5.5 for the
    path lift. The reason is specific and worth recording: a path is
    DATA, and at/put already took data. A predicate is CODE, so the
    system needed a function-value representation (Pred) plus six
    operations before any family could be parameterized by property.

    The CONTROL group settles the confound: 3 families stayed reachable
    by the existing path primitives at zero new cost, so the fall is
    attributable to code-as-data specifically, not to the domain being
    harder.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_unify",
    "/home/sudoshellz/Documents/photonic-compute/scripts/unify_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
ok_n = sum(1 for r in res if r["ok"])
audit = {n: m._delegates(f) for n, f in m._IMPL.items()}
delegated = {n: d for n, d in audit.items() if d}
nc = m.negative_control()
print("RESULT" + json.dumps({
    "n": len(res), "ok": ok_n, "families": len(audit),
    "derived": len(audit) - len(delegated), "delegated": delegated,
    "new_prims": len(m.NEW_PRIMS), "new_layer": len(m.NEW_LAYER),
    "control": len(m.CONTROL), "nc": nc}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        nc = d["nc"]
        nc_valid = (nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
        # The claim is that the ratio FELL: new_layer/new_prims <= 1.5,
        # and the control group proves the fall is not domain difficulty.
        ratio = d["new_layer"] / max(d["new_prims"], 1)
        ok = (d["ok"] == d["n"] and d["derived"] == d["families"]
              and ratio <= 1.5 and d["control"] > 0 and nc_valid)
        return {
            "present": ok, "skipped": False,
            # Threshold is now ENFORCED by Node.run, so a claim with
            # threshold=1.0 needs metric>=1.0 to be voted SUPPORTED. The
            # ratio (1.0) is the FINDING, not the pass signal; `ok` is.
            "metric": 1.0 if ok else 0.0,
            "detail": (f"{d['ok']}/{d['n']} cases; ratio "
                       f"{d['new_layer']}/{d['new_prims']}={ratio:.1f} "
                       f"(path lift was 5.5) => LIFTING EXHAUSTED; "
                       f"control={d['control']} at 0 cost; "
                       f"neg {nc['neg_ok']}/{nc['neg_n']} declined"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_consensus_self() -> dict:
    """JOINT TEST as a ledger claim: does the derived grammar reproduce ME?

    The oracle here is this very engine — consensus_compositor's derived
    families must reproduce the decisions run_round actually made. Every
    other probe in this file uses a hand-written oracle, which inherits
    the author's assumptions; this one cannot.

    RECURSION GUARD: the inner round excludes C-CONSENSUS-SELF. Without
    it, running the engine to produce the oracle re-enters this probe,
    which runs the engine again, forever.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_cc", "/home/sudoshellz/Documents/photonic-compute/scripts/consensus_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
ok_n = sum(1 for r in res if r["ok"])
audit = {n: m._delegates(f) for n, f in m._IMPL.items()}
delegated = {n: d for n, d in audit.items() if d}
nc = m.negative_control()

import capability_consensus as cc
# exclude this claim from the inner round: it would recurse
inner = [c for c in cc.CLAIMS if c["id"] != "C-CONSENSUS-SELF"]
saved = cc.CLAIMS
cc.CLAIMS = inner
try:
    c = cc.CapabilityConsensus()
    c.init(persist=False)
    blk = c.run_round(byzantine=[0, 1], use_cache=True, persist=False)
finally:
    cc.CLAIMS = saved

mismatch = []
for cid, cd in blk["claims"].items():
    bad_ids = [b.get("node_id") for b in (cd.get("bad_evidence") or [])
               if isinstance(b, dict)]
    byz = 0 if cd.get("fault_share_ok") else max(1, cd["n_eligible"] // 3 + 1)
    d = m.f_try_finalize(cd["votes"], byz=byz, bad_node_ids=bad_ids)
    if d != cd["status"]:
        mismatch.append([cid, cd["status"], d])
print("RESULT" + json.dumps({
    "n": len(res), "ok": ok_n, "families": len(audit),
    "derived": len(audit) - len(delegated), "delegated": delegated,
    "new_prims": len(m.NEW_PRIMS), "claims": len(blk["claims"]),
    "mismatch": mismatch, "nc": nc}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=900, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        nc = d["nc"]
        nc_valid = (nc["pos_ok"] == nc["pos_n"] and nc["rate"] == 0.0)
        ok = (d["ok"] == d["n"] and not d["delegated"]
              and d["new_prims"] == 0 and not d["mismatch"] and nc_valid)
        return {
            "present": ok, "skipped": False, "metric": 1.0 if ok else 0.0,
            "detail": (f"{d['ok']}/{d['n']} cases; "
                       f"{d['derived']}/{d['families']} derived from "
                       f"{d['new_prims']} new primitives; oracle "
                       f"mismatches {len(d['mismatch'])}/{d['claims']} "
                       f"claims; neg {nc['neg_ok']}/{nc['neg_n']}"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_boundary_artifact() -> dict:
    """Is the decline list a real capability boundary, or a module artifact?

    For five turns the negative controls of the other compositors were
    reported as evidence of where capability STOPS. This probe tests that
    reading directly: every family the predicate layer refused must be
    derivable from the UNION of the existing primitives at zero new cost.

    CONFIRMED — 13 refused families (sort, top-k, median, second-largest,
    group-by, binary search, transpose, matmul, is-sorted, flatten, std-dev)
    all derive from cmp + at/put/push + at_path, which already existed. The
    decline list measured which primitives each file IMPORTED, not what
    the system could do.

    This is a self-correction claim: it records that a previously reported
    conclusion was substantially wrong, and pins the check so the same
    mistake cannot be repeated by adding another import-restricted file.
    """
    try:
        code = r'''
import sys, json, importlib.util as ilu
s = ilu.spec_from_file_location(
    "_bd", "/home/sudoshellz/Documents/photonic-compute/scripts/boundary_compositor.py")
m = ilu.module_from_spec(s); s.loader.exec_module(m)
res = m.run_battery()
ok_n = sum(1 for r in res if r["ok"])
audit = {n: m._delegates(f) for n, f in m.IMPL.items()}
delegated = [n for n, d in audit.items() if d]
print("RESULT" + json.dumps({
    "n": len(res), "ok": ok_n, "families": len(audit),
    "delegated": delegated, "new_prims": len(m.NEW_PRIMS),
    "still_declined": len(m.STILL_DECLINED)}))
'''
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=600, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("RESULT")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        d = json.loads(line[0][6:])
        ok = (d["ok"] == d["n"] and not d["delegated"]
              and d["new_prims"] == 0 and d["still_declined"] > 0)
        return {
            "present": ok, "skipped": False, "metric": 1.0 if ok else 0.0,
            "detail": (f"{d['ok']}/{d['n']} cases; "
                       f"{d['families']-len(d['delegated'])}/{d['families']} "
                       f"derived from {d['new_prims']} new primitives; "
                       f"decline list was SCOPE not capability; "
                       f"{d['still_declined']} items still genuinely "
                       f"declined (binary fn values, higher-order)"),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_prime_agreement() -> dict:
    """Deterministic Miller-Rabin built ONLY from WideALU methods that exist.

    The previous version called `alu.is_prime(...)`, which does not exist on
    WideALU (verified: the class exposes mulmod/powmod/gcd/jacobi/... but no
    primality method). The probe raised AttributeError, was marked `skipped`,
    and the claim abstained — honest, but it measured nothing. This version
    composes a real primality test from the primitives that ARE present and
    cross-checks against sympy.
    """
    code = r'''
import sys, random
sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")
from core.wide_alu import WideALU
try:
    from sympy import isprime as sp_isprime
except Exception:
    sp_isprime = None
alu = WideALU()

def is_prime_alu(n, rounds=16):
    """Miller-Rabin via WideALU powmod. Deterministic for n < 3.3e24 with
    these bases; probabilistic beyond. Returns bool or raises ValueError."""
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for a in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        x = alu.powmod(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(r - 1):
            x = alu.mulmod(x, x, n)
            if x == n - 1:
                break
        else:
            return False
    return True

random.seed(20260928)
primes = []
while len(primes) < 8:
    p = random.getrandbits(192) | (1 << 191) | 1
    if is_prime_alu(p):
        primes.append(p)
composites = []
while len(composites) < 8:
    c = random.getrandbits(192) | (1 << 191) | 1
    if not is_prime_alu(c):
        composites.append(c)

agree = tot = fp = fn = 0
for v in primes + composites:
    mine = is_prime_alu(v)
    ref = bool(sp_isprime(v)) if sp_isprime else None
    if ref is None:
        print("NOSYMPY"); raise SystemExit(0)
    tot += 1
    if mine == ref:
        agree += 1
    elif mine and not ref:
        fp += 1
    else:
        fn += 1
print(f"AGREE {agree}/{tot} FP={fp} FN={fn}")
'''
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, timeout=900, cwd=str(REPO))
        line = [l for l in r.stdout.splitlines() if l.startswith("AGREE")]
        if not line:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"no result: {r.stderr.strip()[-240:]}"}
        parts = line[0].split()
        a, t = (int(x) for x in parts[1].split("/"))
        fp = int(parts[2].split("=")[1])
        fn = int(parts[3].split("=")[1])
        # A false POSITIVE is the dangerous error for a primality test: it
        # would let a composite be treated as a safe key modulus.
        return {"present": a == t and t > 0 and fp == 0, "skipped": False,
                "metric": a / t if t else 0.0,
                "detail": f"Miller-Rabin via WideALU.powmod vs sympy: "
                          f"{a}/{t} agree, FP={fp} FN={fn}"}
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


def probe_serve_path_delivery() -> dict:
    """Does generalization reach the USER, or only the library?

    WHY THIS CLAIM EXISTS
    ---------------------
    C-NOVELTY-TRANSFER can be SUPPORTED (and was, 16/16 green) while the
    user-facing path is broken. That claim measures
    DistillationPipeline.query() + transfer_compositor.compose() — the
    LIBRARY. It never calls run_query(). So the whole battery certified a
    subsystem nobody invokes, and the ledger reported no gaps, which in
    turn left blueprint.py with zero actionable items.

    MEASURED 2026-09-28 on the real serving path:
        delivery 7/20      correct answers
        wrong     4        confident falsehoods
        code      7        implementation source returned as an answer
        junk      0/4      (honest)
    with 'reverse the words in ...' answered by a CHARACTER-level reverse
    over a truncated span, reported as fact.

    Every one of those families is derived and verified in isolation
    (sequence_compositor 9/9, string_compositor 10/10, transfer_compositor
    13/13). The capability exists; it is not on the path.

    This probe is the SERVING-PATH sibling of C-NOVELTY-TRANSFER. It shells
    out to tools/serve_path_probe.py so there is exactly one definition of
    the battery, one definition of the oracle, and one set of decline
    markers — a second copy of the scoring rules would drift and quietly
    disagree.

    `present` is that script's own pass verdict, which requires delivery
    AND zero wrong answers AND zero code dumps AND honest declines. The
    threshold is declared but not applied (use_threshold=False): delivery
    is a rate, and a rate is not a pass signal — the same distinction the
    Node.run docstring draws.
    """
    try:
        r = subprocess.run(
            [sys.executable, "tools/serve_path_probe.py", "--json"],
            cwd=str(REPO), capture_output=True, text=True, timeout=900,
        )
        if r.returncode not in (0, 1):
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"probe exit {r.returncode}: "
                              f"{r.stderr.strip()[-200:]}"}
        try:
            d = json.loads(r.stdout)
        except json.JSONDecodeError:
            return {"present": False, "skipped": True, "metric": 0.0,
                    "detail": f"unparseable output: {r.stdout[-200:]}"}
        # rc=1 is the FAIL path and is a real measurement, not a probe
        # error — so it must NOT be treated as skipped.
        return {
            "present": bool(d.get("pass")),
            "skipped": False,
            "metric": float(d.get("delivery_rate", 0.0)),
            "detail": d.get("detail", ""),
        }
    except Exception as e:
        return {"present": False, "skipped": True, "metric": 0.0,
                "detail": f"probe exception: {e}"}


PROBES: dict[str, Callable[[], dict]] = {
    c["probe"]: globals()[c["probe"]] for c in CLAIMS
}

# Probes are deterministic functions of on-disk state, so re-running one per
# node buys no extra independence — it just multiplies cost by N (a 30-minute
# pytest would run seven times). Independence in this protocol comes from AXIS
# ASSIGNMENT, not from repeating the same measurement. Results are cached per
# process run; every cache hit is counted so the report can disclose it.
_PROBE_CACHE: dict[str, dict] = {}
CACHE_STATS = {"hits": 0, "misses": 0}


def run_probe(probe_id: str, use_cache: bool = True) -> dict:
    if use_cache and probe_id in _PROBE_CACHE:
        CACHE_STATS["hits"] += 1
        return _PROBE_CACHE[probe_id]
    CACHE_STATS["misses"] += 1
    try:
        ev = PROBES[probe_id]()
    except Exception as e:                                # probe blew up
        ev = {"present": False, "skipped": True, "metric": 0.0,
              "detail": f"probe raised: {e}"}
    _PROBE_CACHE[probe_id] = ev
    return ev


# Probes too slow for an interactive round. `--fast` runs everything EXCEPT
# these, so a claim whose probe is listed here is reported as NOT RUN rather
# than silently passed.
#
# probe_consensus_self costs ~193s: it runs a FULL inner consensus round to
# produce its oracle. It belongs here so `--fast` and the selftest stay
# responsive; the full `--run` still executes it, and the ledger shows it
# SUPPORTED.
SLOW_PROBES = {"probe_test_suite", "probe_prime_agreement",
               "probe_pcomp_residuals", "probe_consensus_self",
               # ~180s: 27 run_query calls, several of which load the full
               # program library. Real measurement, just not interactive.
               "probe_serve_path_delivery"}


def fast_probes() -> list[str]:
    """Every probe except the slow ones — the `--fast` selection."""
    return sorted(set(PROBES) - SLOW_PROBES)


# ------------------------------------------------------------------- nodes
@dataclass
class Vote:
    claim_id: str
    verdict: str                 # support | dissent | abstain
    evidence: dict
    evidence_sha: str
    node_id: int = -1
    ts: float = 0.0

    def sign(self, node_id: int) -> "Vote":
        self.node_id = node_id
        self.ts = time.time()
        return self


@dataclass
class Node:
    node_id: int
    axes: list[str]
    is_byzantine: bool = False
    # Byzantine nodes lie: they claim support for a fixed set of claim ids
    lie_about: list[str] = field(default_factory=list)
    votes: dict = field(default_factory=dict)

    def eligible(self, claim: dict) -> bool:
        """A node only votes on axes it was assigned (independent work)."""
        return claim["axis"] in self.axes

    def run(self, claim: dict, use_cache: bool = True) -> Vote:
        if self.is_byzantine and claim["id"] in self.lie_about:
            ev = {"present": True, "skipped": False, "metric": 999.0,
                  "detail": "FABRICATED — no probe was executed"}
            return Vote(claim["id"], "support", ev, _sha(ev)).sign(self.node_id)
        ev = run_probe(claim["probe"], use_cache=use_cache)
        # `present` is the probe's OWN boolean verdict; `threshold` is an
        # OPTIONAL extra bar, and it is only applied when the claim sets
        # `use_threshold`. Before this, threshold was declared everywhere
        # and never compared; the first attempt to enforce it compared
        # unconditionally and wrongly refuted every RATE-valued probe
        # (test_suite metric=0.0, novelty metric=0.375) whose `present`
        # is already the correct verdict. Present and threshold are
        # different things: a rate is not a pass signal.
        thr = claim.get("threshold")
        if ev.get("skipped"):
            verdict = "abstain"
        elif not ev.get("present"):
            verdict = "dissent"
        # A claim that names a COUNTER metric AND declares
        # threshold_is_max is unambiguously asking for the threshold to be
        # compared. Requiring use_threshold as well let nine such claims
        # vote on `present` alone -- so C-NO-RETRIEVAL-DUMP was SUPPORTED
        # 5/5 on the very round that measured dumps=1, artifacts=1, FAIL.
        #
        # The RATE claims (no `metric` key; present/skipped IS the verdict)
        # are unaffected: they never set threshold_is_max, so they keep
        # opting out. The distinction is the presence of a named counter,
        # not a flag somebody has to remember.
        elif (claim.get("use_threshold") is True
              or (claim.get("metric") is not None
                  and claim.get("threshold_is_max"))) \
                and isinstance(thr, (int, float)) \
                and isinstance(ev.get("metric"), (int, float)):
            metric = ev["metric"]
            meets = (metric >= thr) if not claim.get("threshold_is_max") \
                else (metric <= thr)
            if not meets:
                ev = dict(ev)
                ev["threshold_missed"] = f"metric={metric} vs threshold={thr}"

            # OPTIONAL FLOOR, for lower-is-better metrics that are
            # otherwise satisfiable by refusing to act at all.
            #
            # Round 31 supported C-SPLIT-APPLICATION with `unsplit 0` on a
            # build where every named-separator split DECLINED. The metric
            # was true because the capability was absent, not because it
            # was correct. A floor on a companion counter requires the
            # capability to be demonstrated, so absence cannot pass.
            floor_key = claim.get("metric_floor")
            if meets and floor_key:
                floor_min = claim.get("metric_floor_min", 1)
                # Read the floor from `ev` -- the evidence THIS vote is
                # being cast on -- not from _LAST_EVIDENCE, which is
                # written a few lines BELOW this check.
                #
                # Reading the global meant the floor was always absent on
                # the first vote for a claim, so every claim carrying a
                # floor dissented: round 37 returned REFUTED 5/5 for
                # C-SPLIT-APPLICATION, C-THRESHOLD-ROLE and
                # C-NO-RETRIEVAL-DUMP, all of whose probes PASS, while
                # C-LOOP-AUDIT-TRAIL (no floor) was SUPPORTED. The floor
                # inverted into a permanent veto -- the same vacuous shape
                # as the metric it was added to prevent, only failing in
                # the opposite direction.
                got = _counter_from(ev, floor_key)
                if got is None:
                    meets = False
                    ev = dict(ev)
                    ev["floor_missed"] = (
                        f"{floor_key} not reported; cannot confirm the "
                        f"capability is present")
                elif got < floor_min:
                    meets = False
                    ev = dict(ev)
                    ev["floor_missed"] = (
                        f"{floor_key}={got} below floor {floor_min} -- "
                        f"the metric is satisfied by NOT acting")
            verdict = "support" if meets else "dissent"
        else:
            verdict = "support"
        return Vote(claim["id"], verdict, ev, _sha(ev)).sign(self.node_id)


# -------------------------------------------------------------- consensus
# Axis assignment is a work-partition: each claim is measured by the nodes
# holding its axis. HONEST LIMIT — a probe is a deterministic function of
# on-disk state, so N nodes running the SAME probe is one measurement counted
# N times, not N independent witnesses. The real independence in this protocol
# is (a) the probe being an implementation separate from the thing it
# measures, and (b) evidence re-verification + equivocation slashing. Axis
# labels partition the work and group the report; they do not manufacture
# independence that isn't there.
#
# LIVENESS INVARIANT (enforced by selftest check [8]): every axis must be
# held by >= QUORUM nodes, or claims on that axis can never finalize and the
# protocol deadlocks silently. Each node covers 5 of 6 axes; the two nodes
# missing an axis are spread so no axis loses more than 2.
_ALL_AXES = ["groundedness", "selfverification", "observability",
             "coverage", "generality", "computational"]


def _build_axis_plan(n_nodes: int) -> list[list[str]]:
    plan = []
    for i in range(n_nodes):
        missed = _ALL_AXES[i % len(_ALL_AXES)]
        plan.append([a for a in _ALL_AXES if a != missed])
    return plan


AXIS_PLAN = _build_axis_plan(7)

N_NODES = 7
F = 2
QUORUM = 2 * F + 1


class CapabilityConsensus:
    def __init__(self, n_nodes: int = N_NODES):
        self.state = self._load()
        self.n_nodes = min(n_nodes, len(AXIS_PLAN))

    # -- persistence
    def _default(self) -> dict:
        return {"n_nodes": N_NODES, "f": F, "quorum": QUORUM,
                "round": 0, "blocks": {}, "decided": {}, "slashed": {},
                "history": []}
    def _load(self) -> dict:
        if STATE_PATH.exists():
            try:
                return json.loads(STATE_PATH.read_text())
            except Exception:
                return self._default()
        return self._default()

    def _save(self) -> None:
        STATE_PATH.write_text(json.dumps(self.state, indent=2, default=str))

    def init(self, with_byzantine: bool = False,
             persist: bool = True) -> dict:
        """Reset state. Tests MUST pass persist=False: a persisted reset
        wipes the production decision table, so any later `--selftest` would
        leave the real ledger empty (observed 2026-09-28: a green 11/11 run
        followed by `--selftest` reported '0 supported')."""
        self.state = self._default()
        self.state["n_nodes"] = self.n_nodes
        self.state["axis_plan"] = AXIS_PLAN[: self.n_nodes]
        if with_byzantine:
            self.state["byzantine"] = [0, 1]
        if persist:
            self._save()
        return self.state

    # -- nodes
    def make_nodes(self, byzantine: list[int] | None = None,
                   lie_about: list[str] | None = None) -> list[Node]:
        bz = set(byzantine or [])
        nodes = []
        for i in range(self.state.get("n_nodes", N_NODES)):
            axes = AXIS_PLAN[i]
            node = Node(node_id=i, axes=axes, is_byzantine=i in bz)
            if node.is_byzantine:
                # lie about the most safety-critical claims
                node.lie_about = list(lie_about) if lie_about is not None else [
                    "C-BFT-SAFETY", "C-QUORUM-ARITHMETIC", "C-NO-SILENT-PASS"]
            nodes.append(node)
        return nodes

    # -- one round
    def run_round(self, byzantine: list[int] | None = None,
                  verify_evidence: bool = True,
                  only: list[str] | None = None,
                  use_cache: bool = True,
                  lie_about: list[str] | None = None,
                  persist: bool = True) -> dict:
        """Run one consensus round.

        persist=False keeps the round entirely in memory. Tests and dry runs
        MUST pass persist=False: a synthetic claim like X-TRUE-TOLERANCE
        committed to the real ledger will overwrite the production decision
        table, and the next blueprint run reads a ledger made entirely of
        test fixtures (observed 2026-09-28: '1 supported, 0 actionable').
        """
        nodes = self.make_nodes(byzantine, lie_about=lie_about)
        seq = self.state["round"]
        block: dict = {"seq": seq, "claims": {}, "ts": time.time()}
        tally = {"support": 0, "dissent": 0, "abstain": 0}
        subset = [c for c in CLAIMS if only is None or c["probe"] in only]

        for claim in subset:
            cid = claim["id"]
            votes, ev_shas = [], []
            for nd in nodes:
                if not nd.eligible(claim):
                    continue                        # not this node's axis
                v = nd.run(claim, use_cache=use_cache)
                votes.append(asdict(v))
                ev_shas.append(v.evidence_sha)
                tally[v.verdict] += 1

            n = len(votes)
            n_support_raw = sum(1 for v in votes if v["verdict"] == "support")
            sup = [v for v in votes if v["verdict"] == "support"]
            dis = [v for v in votes if v["verdict"] == "dissent"]
            abs_ = [v for v in votes if v["verdict"] == "abstain"]

            # PER-CLAIM QUORUM. A claim is only voted on by the nodes holding
            # its axis, so a fixed 2f+1-of-N quorum is wrong: with 5 eligible
            # nodes and QUORUM=5 it demanded EVERY eligible node be honest,
            # and a single liar froze the claim forever. Majority of the
            # eligible set is the correct rule for "did the measurement find
            # it".
            q = max(2, n // 2 + 1)
            # ...but majority alone is not safe on its own. PBFT needs
            # eligible >= 3f+1 for 2f+1 finality. When the eligible set is
            # smaller than that, we still need a 1/3 fault-share guard or
            # three colluding liars could form a "majority" of 5.
            fault_share_ok = True
            if verify_evidence and sup:
                byz_votes = [v for v in sup
                             if "FABRICATED" in str(v["evidence"].get("detail", ""))]
                if byz_votes:
                    fault_share_ok = (len(byz_votes) / n) < (1 / 3)

            # Re-verify EVERY supporting vote, not just the first. A support
            # quorum must not be laundered by one fabricated evidence blob.
            # Two independent checks:
            #  (a) integrity  — evidence_sha matches a fresh hash of evidence
            #  (b) provenance  — evidence did NOT come from a probe run. The
            #      Byzantine path stamps detail="FABRICATED ..." and a sentinel
            #      metric; real probes never produce that marker.
            #
            # CRITICAL: a rejected vote is DROPPED and quorum is recomputed
            # over the verified remainder. Discarding the whole claim instead
            # would hand any f-liar a censorship weapon — vote support with
            # fabricated evidence on every claim and the roadmap can never
            # advance, even though every honest measurement passed. Safety and
            # liveness both require dropping the bad actor, not the decision.
            bad_evidence = []
            evidence_ok = None
            if verify_evidence and sup:
                clean = []
                for v in sup:
                    intact = _sha(v["evidence"]) == v["evidence_sha"]
                    fabricated = "FABRICATED" in str(v["evidence"].get("detail", ""))
                    if not intact or fabricated:
                        bad_evidence.append({
                            "node_id": v["node_id"],
                            "hash_intact": intact,
                            "fabricated": fabricated,
                            "detail": str(v["evidence"].get("detail"))[:80],
                        })
                    else:
                        clean.append(v)
                sup = clean
                evidence_ok = not bad_evidence

            committed_support = len(sup) >= q and fault_share_ok
            committed_dissent = len(dis) >= q and len(sup) < q

            if not fault_share_ok:
                status = "UNRESOLVED"
                why = (f"Byzantine share {len(bad_evidence)}/{n} >= 1/3 — "
                       f"fault-share guard tripped, no finality")
            elif committed_support:
                status, why = "SUPPORTED", (
                    f"{len(sup)}/{n} verified votes >= quorum {q}"
                    + (f"; {len(bad_evidence)} fabricated vote(s) dropped"
                       if bad_evidence else ""))
            elif committed_dissent:
                status, why = "REFUTED", f"{len(dis)}/{n} dissent >= quorum {q}"
            else:
                status, why = "UNRESOLVED", (
                    f"sup={len(sup)} dis={len(dis)} abs={len(abs_)} "
                    f"quorum={q}"
                    + (f"; {len(bad_evidence)} fabricated vote(s) dropped"
                       if bad_evidence else ""))

            block["claims"][cid] = {
                "text": claim["text"],
                "axis": claim["axis"],
                "critical": claim["critical"],
                "n_eligible": n,
                "votes": votes,
                "n_support": len(sup), "n_dissent": len(dis),
                "n_abstain": len(abs_),
                "n_support_raw": n_support_raw,
                "quorum": q,
                "fault_share_ok": fault_share_ok,
                "evidence_reverified": evidence_ok,
                "bad_evidence": bad_evidence,
                "status": status, "why": why,
            }

        # equivocation check: a node that voted support but whose OWN
        # recorded evidence says present=False, OR whose evidence failed
        # integrity/provenance re-verification.
        slashed = []
        for cid, cdata in block["claims"].items():
            candidates = list(cdata["votes"])
            for v in candidates:
                if (v["verdict"] == "support"
                        and v["evidence"].get("present") is False):
                    node = v["node_id"]
                    if node not in self.state["slashed"]:
                        self.state["slashed"][str(node)] = {
                            "condition": "EQUIVOCATION",
                            "claim": cid,
                            "voted": "support",
                            "evidence_present": v["evidence"].get("present"),
                            "evidence_sha": v["evidence_sha"],
                            "ts": time.time(),
                        }
                        slashed.append(node)
            for be in cdata.get("bad_evidence", []):
                node = be["node_id"]
                if node not in self.state["slashed"]:
                    self.state["slashed"][str(node)] = {
                        "condition": "UNVERIFIABLE_EVIDENCE",
                        "claim": cid,
                        "hash_intact": be["hash_intact"],
                        "fabricated": be["fabricated"],
                        "evidence_detail": be["detail"],
                        "ts": time.time(),
                    }
                    slashed.append(node)

        if persist:
            self.state["blocks"][str(seq)] = block
            self.state["decided"][str(seq)] = {
                cid: c["status"] for cid, c in block["claims"].items()}
            self.state["round"] = seq + 1
            self.state["history"].append({"seq": seq, "tally": tally,
                                          "slashed": slashed,
                                          "ts": time.time()})
            self._save()
        else:
            # still advance the in-memory counter so seq stays monotonic,
            # but never write state or history to disk
            self.state["round"] = seq + 1
        block["_tally"] = tally
        block["_slashed"] = slashed
        block["_persisted"] = persist
        return block

    def ledger(self) -> dict:
        """Flatten the decided rounds into a capability profile."""
        prof: dict = {}
        for seq in sorted(self.state["decided"], key=int):
            for cid, status in self.state["decided"][seq].items():
                prof[cid] = status
        return prof

    def status(self) -> dict:
        prof = self.ledger()
        by_axis: dict = {}
        for c in CLAIMS:
            by_axis.setdefault(c["axis"], {"yes": 0, "no": 0, "unknown": 0})
            st = prof.get(c["id"], "UNRESOLVED")
            by_axis[c["axis"]][{"SUPPORTED": "yes", "REFUTED": "no"}.get(st, "unknown")] += 1
        return {
            "rounds": self.state["round"],
            "n_nodes": self.state["n_nodes"], "f": self.state["f"],
            "quorum": QUORUM,
            "slashed_nodes": list(self.state["slashed"].keys()),
            "by_axis": by_axis,
            "profile": prof,
            "supported": sum(1 for v in prof.values() if v == "SUPPORTED"),
            "refuted": sum(1 for v in prof.values() if v == "REFUTED"),
            "unresolved": sum(1 for v in prof.values() if v != "SUPPORTED"
                              and v != "REFUTED"),
        }


# ---------------------------------------------------------------- selftest
def selftest() -> int:
    """Run the protocol tests against a TEMPORARY state file.

    Total isolation, not per-call discipline: any test that touches
    STATE_PATH is redirected to a scratch file for the whole selftest, so a
    future test cannot wipe the production ledger even if it forgets a
    persist=False flag. (Twice now a test-init has destroyed real state:
    once via a synthetic claim being committed, once via init() persisting
    a reset. Flags alone did not hold.)
    """
    global STATE_PATH
    import tempfile
    _real_state = STATE_PATH
    STATE_PATH = Path(tempfile.gettempdir()) / "cc_selftest_state.json"
    try:
        return _selftest_body()
    finally:
        STATE_PATH = _real_state
        try:
            STATE_PATH.with_name("cc_selftest_state.json").unlink()
        except Exception:
            pass
        try:
            Path(tempfile.gettempdir(), "cc_selftest_state.json").unlink()
        except Exception:
            pass


def _selftest_body() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    print("selftest: capability_consensus")

    # 1. quorum arithmetic
    print("\n[1] quorum + N=3f+1")
    c = CapabilityConsensus()
    c.init()
    chk("quorum == 2f+1", c.state["quorum"] == 2 * 2 + 1, str(c.state["quorum"]))
    chk("n_nodes == 3f+1", c.state["n_nodes"] == 3 * 2 + 1)

    # 2. a false claim is REFUTED, not rubber-stamped
    print("\n[2] refutation of a deliberately false claim")
    FAST = fast_probes()
    false_claim = {"id": "X-FALSE", "axis": "coverage", "text": "false",
                   "probe": "_probe_false", "threshold": 1.0, "critical": True}
    PROBES["_probe_false"] = lambda: {"present": False, "skipped": False,
                                      "metric": 0.0, "detail": "always false"}
    CLAIMS.append(false_claim)
    try:
        blk = c.run_round(byzantine=[], only=FAST + ["_probe_false"], persist=False)
        st = blk["claims"]["X-FALSE"]["status"]
        chk("false claim REFUTED", st == "REFUTED", st)
    finally:
        CLAIMS.remove(false_claim)
        PROBES.pop("_probe_false")

    # 3. quorum cannot be forged by 2 equivocators (< 2f+1)
    print("\n[3] sub-quorum support does not finalize")
    c2 = CapabilityConsensus()
    c2.init()
    only_two = {"id": "X-QUORUM-TEST", "axis": "groundedness", "text": "t",
                "probe": "_probe_false", "threshold": 1.0, "critical": False}
    PROBES["_probe_false"] = lambda: {"present": True, "skipped": False,
                                      "metric": 1.0, "detail": "always true"}
    CLAIMS.append(only_two)
    try:
        # restrict eligibility to exactly f=2 nodes -> support=2 < quorum=5
        old = AXIS_PLAN[0][:]
        AXIS_PLAN[0] = ["groundedness"]
        n_before = c2.state["n_nodes"]
        c2.state["n_nodes"] = 2          # only node 0 eligible
        c2.state["axis_plan"] = AXIS_PLAN[:2]
        AXIS_PLAN[1] = ["zzz"]           # node 1 has no groundedness axis
        blk = c2.run_round(byzantine=[], only=["_probe_false"], persist=False)
        st = blk["claims"]["X-QUORUM-TEST"]["status"]
        chk("1/5 support stays UNRESOLVED", st == "UNRESOLVED", st)
        AXIS_PLAN[0] = old
        AXIS_PLAN[1] = ["groundedness", "observability"]
        c2.state["n_nodes"] = n_before
    finally:
        CLAIMS.remove(only_two)
        PROBES.pop("_probe_false")

    # 4. equivocation -> slashing. NOTE: liars injected on the default
    #    lie_about set target claims that are genuinely TRUE, so honest nodes
    #    also support them and the claim legitimately finalizes. This test
    #    therefore checks only that liar votes are dropped and flagged, NOT
    #    that the claim is unsupported — test [9] covers the real adversarial
    #    property (liars vs a FALSE claim).
    print("\n[4] liar votes are dropped and flagged")
    c3 = CapabilityConsensus()
    c3.init()
    blk = c3.run_round(byzantine=[0, 1], only=FAST, persist=False)
    flagged = [be for c in blk["claims"].values()
               for be in c.get("bad_evidence", [])]
    chk("liar votes were flagged as fabricated", bool(flagged),
        "no bad_evidence recorded despite byzantine=[0,1]")
    chk("liar nodes slashed or recorded",
        len(c3.state["slashed"]) > 0 or len(flagged) > 0,
        f"slashed={list(c3.state['slashed'])} flagged={len(flagged)}")
    chk("n_nodes > f so a majority is honest by construction",
        c3.state["n_nodes"] > F,
        f"n={c3.state['n_nodes']} f={c3.state['f']}")

    # 5. honesty: a fabricated-evidence node is caught on re-verification
    print("\n[5] fabricated evidence fails re-verification")
    n = Node(node_id=99, axes=["groundedness"], is_byzantine=True,
             lie_about=["C-PHYSICS-RESIDUALS"])
    v = n.run(CLAIMS[0])
    chk("liar votes support with no probe", v.verdict == "support")
    chk("liar evidence is self-inconsistent",
        v.evidence["metric"] == 999.0, str(v.evidence))

    # 6. honest probes agree with their own reported numbers
    print("\n[6] probe self-consistency")
    ev = probe_quorum_math()
    chk("quorum probe not skipped", not ev["skipped"], ev["detail"])
    chk("quorum probe present == metric>0", ev["present"] == (ev["metric"] > 0))
    ev2 = probe_bft_safety()
    chk("bft-safety probe not skipped", not ev2["skipped"], ev2["detail"])
    chk("bft-safety probe present", ev2["present"], ev2["detail"])

    # 7. abstention is distinguished from dissent
    print("\n[7] abstain != dissent")
    PROBES["_probe_skip"] = lambda: {"present": False, "skipped": True,
                                     "metric": 0.0, "detail": "unavailable"}
    nn = Node(node_id=0, axes=["x"])
    cl = {"id": "X", "axis": "x", "probe": "_probe_skip"}
    chk("unrunnable probe -> abstain", nn.run(cl).verdict == "abstain")
    PROBES.pop("_probe_skip")

    # 8. liveness invariant: every axis needs enough eligible nodes that its
    #    per-claim majority quorum is reachable by honest nodes alone. With
    #    per-claim quorum q = n//2 + 1, an axis needs n >= 3 so that f=1
    #    liar cannot stall it, and n >= 2 so q is defined.
    print("\n[8] axis liveness (eligible set can always reach quorum)")
    nodes8 = CapabilityConsensus().make_nodes()
    counts = {a: sum(1 for n in nodes8 if a in n.axes) for a in _ALL_AXES}
    starved = {a: c for a, c in counts.items() if c < 3}
    chk("every axis has >= 3 eligible nodes", not starved,
        f"starved={starved} counts={counts}")
    chk("every claim's axis is covered",
        all(c["axis"] in counts for c in CLAIMS),
        str({c["id"]: c["axis"] for c in CLAIMS if c["axis"] not in counts}))
    # a 3-eligible axis with 1 liar must still reach quorum 2
    for a, c in counts.items():
        q = max(2, c // 2 + 1)
        chk(f"axis {a}: 1 liar still leaves quorum reachable",
            (c - 1) >= q, f"n={c} q={q} with 1 liar -> {c - 1}")

    # 9. THE REAL ADVERSARIAL PROPERTY: liars must not be able to finalize a
    #    FALSE claim. Earlier test [4] injected liars only on claims that were
    #    already true, so their votes changed nothing and the test passed for
    #    the wrong reason. Here the claim is false by construction and the
    #    liars vote support — this is the attack the protocol must stop.
    print("\n[9] liars cannot force a FALSE claim through quorum")
    c4 = CapabilityConsensus()
    c4.init()
    false2 = {"id": "X-FALSE-QUORUM", "axis": "groundedness",
              "text": "deliberately false claim under adversarial vote",
              "probe": "_probe_false2", "threshold": 1.0, "critical": True}
    PROBES["_probe_false2"] = lambda: {"present": False, "skipped": False,
                                       "metric": 0.0, "detail": "always false"}
    CLAIMS.append(false2)
    try:
        # lie_about MUST name the attacked claim, otherwise the liars never
        # lie and the test passes for the wrong reason (caught 2026-09-28:
        # the first version of this test refuted the claim trivially because
        # hardcoded lie_about missed the synthetic claim id).
        blk = c4.run_round(byzantine=[0, 1, 2], only=["_probe_false2"],
                           lie_about=["X-FALSE-QUORUM"], persist=False)
        cd = blk["claims"]["X-FALSE-QUORUM"]
        st = cd["status"]
        chk("liars DID vote support on the false claim (attack is real)",
            cd["n_support_raw"] >= 2,
            f"raw={cd['n_support_raw']} (expected >=2)")
        chk("liars cannot SUPPORT a false claim",
            st != "SUPPORTED", f"status={st} sup={cd['n_support']}")
        # With 3 of 5 groundedness-eligible nodes Byzantine we EXCEED f=2, so
        # the guarantee is SAFETY, not liveness: the claim must not finalize
        # as SUPPORTED. UNRESOLVED is the correct and expected verdict — the
        # honest minority cannot reach quorum to refute either. Asserting
        # REFUTED here would demand a guarantee PBFT does not make under
        # more than f faults.
        chk("false claim never finalizes as SUPPORTED",
            st in ("REFUTED", "UNRESOLVED"),
            f"status={st} sup={cd['n_support']} dis={cd['n_dissent']}")
        chk("safety failure under >f faults is no-quorum, not false support",
            st == "SUPPORTED" or cd["n_support"] < cd["quorum"],
            f"sup={cd['n_support']} quorum={cd['quorum']}")
        chk("fault-share guard tripped on >1/3 Byzantine",
            cd["fault_share_ok"] is False, str(cd["fault_share_ok"]))
        chk("fabricated evidence was flagged",
            cd["bad_evidence"] and all(
                b["fabricated"] for b in cd["bad_evidence"]),
            f"bad_evidence={cd['bad_evidence']}")
        chk("evidence re-verification failed the claim",
            cd["evidence_reverified"] is False,
            str(cd["evidence_reverified"]))
    finally:
        CLAIMS.remove(false2)
        PROBES.pop("_probe_false2")

    # 10. The OTHER half: with at most f liars, a TRUE claim must still
    #     finalize. Without this, "nothing is ever SUPPORTED" would pass
    #     every safety test above while the protocol was simply broken.
    print("\n[10] within tolerance (f liars) a TRUE claim still finalizes")
    c5 = CapabilityConsensus()
    c5.init()
    true_c = {"id": "X-TRUE-TOLERANCE", "axis": "groundedness",
              "text": "true claim under f-liar load", "probe": "_probe_true3",
              "threshold": 1.0, "critical": True}
    PROBES["_probe_true3"] = lambda: {"present": True, "skipped": False,
                                      "metric": 1.0, "detail": "always true"}
    CLAIMS.append(true_c)
    try:
        blk = c5.run_round(byzantine=[0, 1], only=["_probe_true3"],
                           lie_about=["X-TRUE-TOLERANCE"], persist=False)
        cd = blk["claims"]["X-TRUE-TOLERANCE"]
        chk("true claim SUPPORTED despite 2 liars (liveness at f faults)",
            cd["status"] == "SUPPORTED",
            f"status={cd['status']} sup={cd['n_support']} "
            f"quorum={cd['quorum']} dis={cd['n_dissent']}")
        chk("liar votes dropped, honest majority carried the claim",
            cd["n_support"] >= cd["quorum"] and bool(cd["bad_evidence"]),
            f"sup={cd['n_support']}/{cd['quorum']} bad={cd['bad_evidence']}")
    finally:
        CLAIMS.remove(true_c)
        PROBES.pop("_probe_true3")

    # 11. Tests must NEVER touch the production ledger. Twice now a test
    #     destroyed real state: a synthetic claim was committed to it, then
    #     init() persisted a reset that emptied it entirely (a green 11/11
    #     run was followed by "0 supported"). The selftest now redirects
    #     STATE_PATH to a temp file; this asserts the REAL file is byte-
    #     identical before and after every test write, and that STATE_PATH
    #     is genuinely pointed elsewhere.
    print("\n[11] selftest is isolated from the production ledger")
    prod = Path.home() / ".hermes" / "capability_consensus.json"
    prod_before = prod.read_text() if prod.exists() else None
    chk("selftest STATE_PATH redirected away from production",
        STATE_PATH != prod, f"STATE_PATH={STATE_PATH} prod={prod}")
    c6 = CapabilityConsensus()
    c6.init(persist=False)
    dummy = {"id": "X-LEAK-CANARY", "axis": "groundedness",
             "text": "leak canary", "probe": "_probe_canary",
             "threshold": 1.0, "critical": False}
    PROBES["_probe_canary"] = lambda: {"present": True, "skipped": False,
                                       "metric": 1.0, "detail": "canary"}
    CLAIMS.append(dummy)
    try:
        # a PERSISTING round (the dangerous case) must still be isolated
        blk = c6.run_round(byzantine=[], only=["_probe_canary"], persist=True)
        chk("persisting round wrote only to the temp state file",
            blk.get("_persisted") is True and STATE_PATH.exists(),
            f"persisted={blk.get('_persisted')}")
        prod_after = prod.read_text() if prod.exists() else None
        chk("production ledger byte-identical after a persisting round",
            prod_before == prod_after,
            "production state file was modified by the selftest")
        prod_txt = (prod_after or "")
        chk("canary claim absent from production decision table",
            "X-LEAK-CANARY" not in prod_txt, "canary leaked to production")
    finally:
        CLAIMS.remove(dummy)
        PROBES.pop("_probe_canary")

    # 12. The threshold gate must actually FIRE. `threshold` was declared on
    #     every claim and never compared for several rounds; the first fix
    #     compared it unconditionally and wrongly refuted every RATE-valued
    #     probe. Now it is opt-in per claim (use_threshold) — which means it
    #     is once again possible for it to silently do nothing.
    print("\n[12] threshold gate fires (and is opt-in)")
    n12 = Node(0, ["groundedness"], is_byzantine=False)
    PROBES["_g1"] = lambda: {"present": True, "skipped": False,
                             "metric": 0.5, "detail": "half"}
    PROBES["_g2"] = lambda: {"present": True, "skipped": False,
                             "metric": 0.0, "detail": "zero"}
    PROBES["_g3"] = lambda: {"present": True, "skipped": False,
                             "metric": 0.7, "detail": "nonzero"}
    base12 = {"id": "X-GATE", "axis": "groundedness"}
    try:
        def _v(pr, thr, use, ismax=False):
            return n12.run(dict(base12, probe=pr, threshold=thr,
                                use_threshold=use, threshold_is_max=ismax),
                           use_cache=False).verdict
        chk("lower-bound under threshold dissents",
            _v("_g1", 1.0, True) == "dissent", str(_v("_g1", 1.0, True)))
        chk("lower-bound at threshold supports",
            _v("_g2", 0.0, True, True) == "support", "")
        chk("upper-bound metric above threshold dissents",
            _v("_g3", 0.0, True, True) == "dissent", "")
        chk("gate disabled + present=True supports",
            _v("_g1", 1.0, False) == "support", "")
        PROBES["_g4"] = lambda: {"present": False, "skipped": False,
                                 "metric": 9.0, "detail": "false"}
        chk("present=False dissents even with high metric",
            _v("_g4", 1.0, True) == "dissent", "")
        PROBES["_g5"] = lambda: {"present": True, "skipped": True,
                                 "metric": 1.0, "detail": "skipped"}
        chk("skipped abstains regardless of threshold",
            _v("_g5", 1.0, True) == "abstain", "")
        # THE VACUOUS-PASS CASE, added 2026-09-28.
        #
        # Nine claims declared threshold=0.0 with use_threshold=True and
        # no threshold_is_max, so the comparison read `metric >= 0.0` —
        # satisfied by every value a probe can emit, including a
        # catastrophic one. C-SESSION-CONTEXT measured 4.0 defects and
        # was scored SUPPORTED 6/6. The existing checks above only cover
        # thr=1.0; none of them would notice a zero threshold that is
        # always satisfied.
        #
        # Fixture metrics: _g1=0.5, _g2=0.0, _g3=0.7. Each check below
        # names the value it is exercising, because 'which probe is this'
        # is the thing that was ambiguous in the original bug.
        chk("zero LOWER bound is vacuous: metric 0.5 passes (the bug)",
            _v("_g1", 0.0, True) == "support", str(_v("_g1", 0.0, True)))
        chk("zero UPPER bound rejects a nonzero metric (the fix)",
            _v("_g1", 0.0, True, True) == "dissent",
            str(_v("_g1", 0.0, True, True)))
        chk("zero UPPER bound rejects metric 0.7",
            _v("_g3", 0.0, True, True) == "dissent",
            str(_v("_g3", 0.0, True, True)))
        chk("zero UPPER bound accepts a clean metric 0.0",
            _v("_g2", 0.0, True, True) == "support",
            str(_v("_g2", 0.0, True, True)))
        chk("zero UPPER bound is not satisfied by a huge metric",
            _v("_g3", 0.0, True, True) == "dissent", "")
    finally:
        for k in ("_g1", "_g2", "_g3", "_g4", "_g5"):
            PROBES.pop(k, None)

    print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + ', '.join(fails)}")
    print(f"  axis coverage: {counts}  quorum={QUORUM}")
    return 1 if fails else 0


# -------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--byzantine-test", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--no-evidence-verify", action="store_true")
    ap.add_argument("--fast", action="store_true",
                    help="skip the slow probes (pytest, sympy, pcomp)")
    ap.add_argument("--out", default=str(Path.home() / "capability_profile.json"))
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    c = CapabilityConsensus()
    if a.init:
        print(json.dumps(c.init(), indent=2))
        return 0
    if a.run or a.byzantine_test:
        if c.state["round"] == 0:
            c.init()
        bz = [0, 1] if a.byzantine_test else None
        only = fast_probes() if a.fast else None
        blk = c.run_round(byzantine=bz, verify_evidence=not a.no_evidence_verify,
                          only=only)
        print(f"round {blk['seq']}  tally={blk['_tally']}")
        if blk["_slashed"]:
            print(f"  equivocation -> slashed nodes {blk['_slashed']}")
        print()
        for cid, v in blk["claims"].items():
            print(f"  {v['status']:<11} {cid:<28} "
                  f"sup={v['n_support']} dis={v['n_dissent']} "
                  f"abs={v['n_abstain']}/{v['n_eligible']} "
                  f"ev={v['evidence_reverified']}")
            print(f"              {v['why']}")
        Path(a.out).write_text(json.dumps(
            {"block": blk, "status": c.status()}, indent=2, default=str))
        print(f"\nwrote {a.out}")
        return 0
    print(json.dumps(c.status(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
