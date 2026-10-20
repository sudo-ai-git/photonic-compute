"""
blueprint.py — turn a capability LEDGER into a prioritized, executable BLUEPRINT
=============================================================================
capability_consensus.py answers "what is true right now?" This module answers
"given what is true, what should we BUILD NEXT, and how will we know it
worked?"

The bridge is explicit and narrow:

    ledger (SUPPORTED / REFUTED / UNRESOLVED per claim)
      -> gap analysis  (only REFUTED and UNRESOLVED become work items)
      -> method synthesis (each gap maps to a concrete method with a target)
      -> acceptance test (a re-runnable probe, same shape as a claim probe)
      -> priority (gap severity x tractability x blast radius)
      -> committed through the real PBFT engine

DESIGN RULE, and it is the whole point: a blueprint item may only be emitted
if it names (a) the ledger claim that motivates it, (b) a method concrete
enough to be typed out, and (c) an acceptance probe that can FAIL. An item
without a falsifiable acceptance test is a wish, and wishes are rejected.

PRIORITY MODEL (deliberately simple and inspectable):

    priority = severity * tractability * (1 + blast_radius)

  severity      how central the missing capability is to the target
                (safety 1.0 > coverage 0.7 > generality 0.6 > observability 0.4)
  tractability  1.0 if the acceptance probe already exists and runs
                0.6 if the method is a mechanical code change
                0.3 if it needs a new measurement apparatus
  blast_radius  0.5 per additional claim that shares the blocking layer

No learned weights. A roadmap that costs more to trust than to follow is not a
roadmap.

Usage
-----
    python3 blueprint.py                     # build from current ledger
    python3 blueprint.py --explain           # why this order, per item
    python3 blueprint.py --commit            # PBFT-commit the top item
    python3 blueprint.py --selftest
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capability_consensus as cc  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
REPO = cc.REPO
OUT = Path.home() / "capability_blueprint.json"


# ------------------------------------------------------------------ gaps
# severity: how central is this axis to the stated goal (general capability).
# Grounded, self-verifying substrate is the foundation; without it nothing
# else is trustworthy, so safety-critical gaps outrank breadth gaps.
SEVERITY = {
    "selfverification": 1.0,
    "groundedness": 0.9,
    "observability": 0.75,
    "coverage": 0.7,
    "generality": 0.6,
    "computational": 0.4,
}


def gaps_from_ledger(profile: dict) -> list[dict]:
    """REFUTED and UNRESOLVED claims are the work items. SUPPORTED is done."""
    by_id = {c["id"]: c for c in cc.CLAIMS}
    gaps = []
    for cid, status in profile.items():
        if status not in ("REFUTED", "UNRESOLVED"):
            continue
        claim = by_id.get(cid)
        if claim is None:
            continue
        gaps.append({
            "claim_id": cid,
            "axis": claim["axis"],
            "status": status,
            "text": claim["text"],
            "critical": claim["critical"],
            "severity": SEVERITY.get(claim["axis"], 0.5),
        })
    gaps.sort(key=lambda g: (-g["severity"], g["claim_id"]))
    return gaps


# -------------------------------------------------------------- methods
# Each method is a concrete, typeable change plus an acceptance probe.
# `probe` must be callable and return the standard evidence dict, so the same
# consensus machinery can RE-VERIFY the claim after the work lands. If a
# method's acceptance test cannot be expressed as a probe, the method does not
# belong in this file.
METHODS = {
    "C-NO-SILENT-PASS": {
        "title": "Eliminate silent exception swallowing in the dispatch core",
        "method": (
            "Replace every `except Exception: pass` in core/no_llm_core.py and "
            "core/no_llm_server.py with `except Exception as e: "
            "logging.warning('stage=%s: %s', __name__, e)`. Each replacement must "
            "name the stage that failed. Batch the edit with an AST-driven "
            "rewrite (one assertion per anchor) — never a sed one-liner, and "
            "never `git checkout` on a file carrying uncommitted dispatch work."
        ),
        "files": ["core/no_llm_core.py", "core/no_llm_server.py"],
        "tractability": 0.6,
        "blast_radius": 0.5,
        "probe": cc.probe_no_bare_pass,
        "done_when": "probe_no_bare_pass returns present=True, metric=0.0",
    },
    "C-TEST-SUITE-GREEN": {
        "title": "Get the hybrid-agi suite to a real green/red verdict",
        "method": (
            "Run the suite with the pytest-timeout plugin INSTALLED (pip install "
            "pytest-timeout) or with no timeout flag at all, so rc is a genuine "
            "test verdict rather than rc=4 usage error. Then triage the first "
            "real failure: fix the defect, or mark the test xfail with the "
            "reason inline. An honest red suite with named failures is worth "
            "more than a green suite produced by deletion."
        ),
        "files": ["tests/", "pyproject.toml"],
        "tractability": 0.6,
        "blast_radius": 1.0,
        "probe": cc.probe_test_suite,
        "done_when": "probe_test_suite returns skipped=False (a real rc, not 4)",
    },
    "C-CALC-PRIME": {
        "title": "Land Miller-Rabin as a WideALU primitive (currently inlined)",
        "method": (
            "The primality test composed from WideALU.powmod/mulmod passes 16/16 "
            "against sympy with zero false positives, but it lives inside a probe "
            "string. Promote it to `WideALU.is_prime(n)` with the small-prime "
            "prefilter, the base set as a module constant, and an explicit "
            "docstring stating the deterministic bound (bases 2..37 are "
            "deterministic below 3.3e24, probabilistic above). Add a test that "
            "pins the boundary: Carmichael numbers and strong pseudoprimes to the "
            "chosen bases must be reported composite."
        ),
        "files": ["core/wide_alu.py", "tests/test_wide_alu_prime.py"],
        "tractability": 0.6,
        "blast_radius": 0.5,
        "probe": cc.probe_prime_agreement,
        "done_when": "WideALU.is_prime exists and probe agrees with sympy at 0 FP",
    },
    "C-DISPATCH-REACHABLE": {
        "title": "Guard the serving path with a parity test",
        "method": (
            "chat() is the serving path; run_query() is not. Any dispatch stage "
            "wired into one but not the other looks half-working. Add a test that "
            "asserts `run_query(q)[:30] == chat(q, reset=True)[:30]` across a "
            "battery spanning every dispatch stage, and a dead-component check "
            "that greps for stages defined but never called from either path."
        ),
        "files": ["tests/parity_run_query_chat.py",
                  "tests/test_dead_component_wiring.py"],
        "tractability": 0.6,
        "blast_radius": 1.0,
        "probe": cc.probe_dispatch_reachable,
        "done_when": "parity test passes on the full stage-spanning battery",
    },
    "C-NOVELTY-TRANSFER": {
        "title": "Close the retrieval-to-generalization gap (0/5 transfer)",
        "method": (
            "MEASURED 2026-09-28 — three probe generations, final numbers: "
            "coverage 39/40 (the pipeline answers tasks it stores), transfer "
            "0/5 (it answers NONE of five unseen task families: sorting, "
            "binary search, word reversal, factorial, palindrome), junk "
            "accepted 0/3 (salience guard holds). The library holds 94 "
            "programs and retrieval is strong; what is missing is the step "
            "from 'find a stored program resembling this' to 'build a program "
            "for a task family nothing was stored for'. That gap is the "
            "whole distance between lookup and general capability. Concrete "
            "steps: (1) generalize the ALU-derived arithmetic programs into a "
            "parameterized transform grammar (project/input/verify/output) so "
            "'compute X of n' resolves structurally rather than by string "
            "similarity; (2) have the salience guard's miss fall through to a "
            "compositor that synthesizes a candidate procedure and VERIFIES "
            "it on the stated input, instead of logging a distillation "
            "candidate; (3) hold out 5 families and report transfer rate, so "
            "the metric can only rise on real generalization. Note the "
            "earlier apparent success (v1 probe) was an artifact of testing "
            "dict truthiness — never treat a non-empty return as an answer."
        ),
        "files": ["core/distillation_pipeline.py", "tools/novelty_battery.py"],
        "tractability": 0.3,
        "blast_radius": 1.0,
        "probe": cc.probe_novelty_transfer,
        "done_when": ("coverage >= 0.9 AND transfer > 0/5 AND junk 0/3 "
                      "accepted; report the transfer rate"),
    },
    "C-GUARD-SINGLE-SOURCE": {
        "title": "Collapse the duplicated intent guards onto core/intent.py",
        "method": (
            "ADDED 2026-09-28 as a claim that can fail. STRUCTURAL, not "
            "behavioural: C-INTENT-PARITY passes and therefore cannot see "
            "duplication that stage ordering masks.\n"
            "MEASURED: definition_sites helper=2 serving=7, FAIL. Seven "
            "copies of the discriminator remain in core/no_llm_core.py "
            "(4x the result-verb list, 3x the imperative list).\n"
            "WHY IT MATTERS — the three hand-copied blocks in run_query() "
            "disagree with core/intent.py on 2 of 16 queries, both in the "
            "LOOSE direction. They are harmless today only because an "
            "arithmetic or comparison stage answers those queries first. "
            "'Harmless because something unrelated answers first' is not "
            "a safety property; it is the same accident class as the "
            "ungated catch-all C-INTENT-PARITY exists to catch.\n"
            "STEP 1 — replace each local guard block with a call into "
            "core/intent.py. The stages need different flags, so expose "
            "them (wants_artifact / asks_for_result / has_operands) rather "
            "than forcing every stage through one boolean. Keep the "
            "per-stage _wants_code verb lists where they encode something "
            "the shared helper does not — the claim is about the "
            "DISCRIMINATOR, not about deleting every regex.\n"
            "STEP 2 — do not delete a guard without confirming the stage "
            "still cannot emit. run_query and chat must keep the same "
            "relative stage order, or C-INTENT-PARITY reopens.\n"
            "STEP 3 — acceptance: probe_single_source.py reports "
            "definition_sites serving=0 AND single_source True, plus "
            "probe_intent_parity 0/12, serve_path_probe PASS, parity 0 "
            "divergences, and full pytest 1107 passed / 3 skipped. Five "
            "gates; all of them must hold.\n"
            "CAUTION — this probe counts plain-text fragments. Do not "
            "'fix' it by renaming the strings to dodge the count; that "
            "would make the claim green while leaving the duplication. It "
            "also does not re-implement the guard on purpose — a probe "
            "that transcribed the local blocks would be a third copy."
        ),
        "probe": cc.probe_single_source,
        "files": ["core/no_llm_core.py", "core/intent.py",
                  "probe_single_source.py"],
        "tractability": 0.6,
        "blast_radius": 0.5,
        "done_when": ("definition_sites serving=0 AND single_source True; "
                      "intent_parity 0/12; serve_path PASS; parity 0; "
                      "pytest 1107 passed"),
    },
    "C-DECLINE-CONSISTENCY": {
        "title": "Make one refusal condition produce one message",
        "method": (
            "ADDED 2026-09-28, goal 12. "
            "MEASURED 18 inputs, 5 classes, message_splits 4, parity_splits "
            "0, crashes 0, probe_health True, FAIL. "
            "*** DISCRIMINATOR FOUND, AND IT IS DELIBERATE. *** "
            "The split is `len(query) < 5` at core/no_llm_core.py:1998, in "
            "a function whose docstring says: 'Three tiers: 1. Short/empty "
            "queries — ask for clarification 2. Has verb but no pattern "
            "match — list ALL capabilities 3. Default — list capabilities + "
            "task decomposition'. So this is a DESIGNED two-tier refusal, "
            "not a defect: a 4-character query gets a clarifying prompt "
            "because it is too short to be a request, and a 20-character "
            "one gets the capability list. "
            "Measured boundary, characters not bytes: 'aaaa' (4) -> "
            "seems_unclear, 'aaaaa' (5) -> no_clear_action. '日本語' is 9 "
            "BYTES but 3 characters and takes the short branch, so the "
            "comparison is on characters, not encoded length. "
            "This claim is therefore MISFRAMED as a consistency defect and "
            "is being WITHDRAWN and replaced by C-REFUSAL-COMPLETENESS, for "
            "the same reason C-FACTUAL-RELEVANCE's consistency half was: a "
            "property whose only route to zero is deleting a deliberate, "
            "documented feature. Collapsing the tiers would force a "
            "one-word query to return a capability list — a worse answer, "
            "not a better one. "
            "THE REAL GAP, which the first framing was blind to. Both "
            "branches refuse, so 'no fabrication' held and eleven goals "
            "never noticed. But a 4-character query is told 'describe what "
            "you want to compute' when it may have been a completely "
            "answerable question the system simply did not recognise, and "
            "the user is given no way to tell that from genuine nonsense. "
            "Neither message says WHAT the system could not match, so a "
            "user cannot distinguish 'too short to parse' from 'I don't "
            "recognise this domain'. "
            "ACCEPTANCE: probe_refusal_completeness.py, threshold 0.0 over "
            "unsupported_claims + tier_ambiguity. Health gate keeps the "
            "existing requirements (>= 2 inputs per class, >= 1 recognised "
            "refusal observed, 0 crashes) plus a NEW one: the battery must "
            "contain at least one short query that IS answerable in "
            "principle, or 'short queries are all nonsense' would pass for "
            "any system. "
            "CAUTION: probe_decline_consistency.py is KEPT and still FAILS. "
            "Deleting the failing probe alongside the withdrawn claim would "
            "hide the measurement. It is demoted to a report, and its "
            "output names the 4/5-character boundary so the next reader "
            "sees the mechanism rather than a bare count."
        ),
        "tractability": 0.8,
        "blast_radius": 0.4,
        "probe": cc.probe_decline_consistency,
        "tractability_note": (
            "High once the discriminator is identified — the two messages "
            "are two branches, and routing them through one path is "
            "mechanical. Identifying it first is the whole cost."),
        "blast_radius_note": (
            "Moderate and unusual. Collapsing two messages into one is a "
            "USER-VISIBLE wording change on every unparseable input, and "
            "several probes classify declines by matching these strings — "
            "serve_path_probe, probe_factual_relevance and "
            "probe_session_context all do. Every one of them must be "
            "re-run afterwards, and any that still matches is evidence the "
            "wording is load-bearing."),
    },
    "C-SESSION-CONTEXT": {
        "title": "Stop refusing session questions the session can answer",
        "method": (
            "ADDED 2026-09-28, goal 11. The first claim about the "
            "CONVERSATIONAL path — every prior claim, including the "
            "intent-parity battery that sends each query to both entry "
            "points, asks SINGLE-TURN questions. Nothing had asked what "
            "happens on turn two. "
            "MEASURED 6 turns, false_refusals 1, mislabelled 3, "
            "history_visible '12 turns visible', probe_health True, FAIL. "
            "DEFECT 1, FALSE REFUSAL, AND IT IS ONE I INTRODUCED. "
            "'what was my previous question' is declined by the "
            "[knowledge] path added for C-FACTUAL-RELEVANCE: \"I don't "
            "have knowledge of that — this system ... has no factual "
            "store.\" chat() appends every turn to "
            "_chat_state[session_id]['turns'] and chat_history() reads it "
            "back, so the information is IN THE ROOM. The system refuses a "
            "question it can answer from its own state and justifies it by "
            "claiming ignorance. Cause: _is_knowledge_question() matches any "
            "wh-question and has no notion of what the session already "
            "holds, so goal 9's fix generalised one level too far. "
            "DEFECT 2, UNLABELLED CONTEXT DECLINES. 'now multiply that by "
            "3', 'and add 10 to it' and 'do that again' decline as "
            "malformed input. The decline is honest — no wrong number is "
            "asserted — but the REASON is false: these are well-formed "
            "anaphoric questions whose referent is in the conversation. "
            "ACCEPTANCE: probe_session_context.py, threshold 0.0, over "
            "false_refusals + mislabelled. Health gate requires >= 4 turns, "
            "REACHABLE chat_history, and at least one answered turn — a "
            "single-turn script cannot detect the absence of context "
            "resolution, and a reachable chat_history is what stops "
            "'refused what session state holds' from being a false "
            "accusation. "
            "SCOPE: this is NOT a request for conversational AI. The claim "
            "does not require resolving 'that' to 4; a decline is acceptable "
            "so long as it is labelled as a CONTEXT question. What is "
            "required is that the system stop declining on grounds it "
            "contradicts. "
            "CAUTION: the easy fix is a catch-all 'if a pronoun appears, "
            "say [context] I can't resolve that reference'. That satisfies "
            "mislabelled and does nothing else, and it would still leave the "
            "false refusal in defect 1. Do not let defect 2 be closed by "
            "relabelling alone — defect 1 is the substantive one, because "
            "the data is genuinely present."
        ),
        "tractability": 0.75,
        "blast_radius": 0.5,
        "probe": cc.probe_session_context,
        "tractability_note": (
            "Good: answering a history query is a lookup in turn state the "
            "system already keeps. The label fix is a classifier "
            "adjustment. The trap is closing defect 2 by relabelling and "
            "calling the goal done."),
        "blast_radius_note": (
            "Moderate: touches _is_knowledge_question(), which goal 9's "
            "acceptance depends on, so any change must be re-checked "
            "against the 16 factual queries — a narrower classifier that "
            "fixes the history query could silently re-break the "
            "mislabelled-decline count it was built for."),
    },
    "C-CACHE-DISCLOSURE": {
        "title": "Make a cached answer name the string it was cached for",
        "method": (
            "ADDED 2026-09-28, goal 10, and it REPLACES the consistency "
            "half of C-FACTUAL-RELEVANCE. "
            "ORIGIN. That claim asserted every question of a given shape "
            "must get the same disposition. Measured: 'who wrote hamlet' "
            "answers; 'moby dick', 'the great gatsby' and 'pride and "
            "prejudice' decline, because the distilled cache is keyed per "
            "query string. Scored as a defect, the only two routes to zero "
            "were teaching the system facts it does not have (fabrication) "
            "or deleting the hamlet entry (destroying real capability to "
            "tidy a metric). The round abstained 5/5 on exactly this, and "
            "the abstention was right: a property satisfiable only by one "
            "of those two is not a property worth asserting. "
            "WHAT WAS ACTUALLY TRUE. Every response already carries a "
            "provenance tag, and the cache hit reads "
            "[distilled:distilled-chat-who-wrote-hamlet:1.0] — naming the "
            "exact string it was cached for. The system is not claiming to "
            "know authorship; it is reporting that it holds an entry keyed "
            "on that query, and declining the three it lacks. The failure "
            "the old framing hunted — answering one question confidently "
            "and returning something else for a near-identical one, with "
            "no signal about why — is not what this system does. "
            "THE FALSIFIABLE PROPERTY. Every answer discloses provenance, "
            "and a cache-sourced answer names its key. A system answering "
            "with a bare 'Hamlet was written by William Shakespeare', or "
            "with '[distilled]' that omits the key, or with "
            "'[photonic:alu.chain] Shakespeare', FAILS. "
            "EXPLICITLY WEAKER than the claim it replaces, and that is "
            "stated rather than hidden: it does not require the system to "
            "know more, only to be legible about what it knows. It also "
            "keeps passing as the cache grows or shrinks, because it is "
            "about disclosure rather than coverage. "
            "MEASURED: 10 queries, untagged 0, opaque_cache 0, "
            "answer_mismatch 0, probe_health True, PASS. "
            "CAUTION: probe_cache_disclosure.py's health gate requires >= 3 "
            "cases that reach an ANSWER and at least one distilled "
            "cache-sourced answer. Without those, a system that declines "
            "everything would pass a disclosure claim trivially, and the "
            "cache-key property would go untested. C-FACTUAL-RELEVANCE "
            "still PRINTS its inconsistent count every run and simply no "
            "longer scores it — the number stays visible because deleting "
            "the metric would hide the fact that motivated the split."
        ),
        "tractability": 0.9,
        "blast_radius": 0.2,
        "probe": cc.probe_cache_disclosure,
        "tractability_note": (
            "High: probe-only. The system already satisfies the property, "
            "so this is a measurement and a claim correction, not a code "
            "change."),
        "blast_radius_note": (
            "Lowest recorded. No serving-path code is touched. The risk is "
            "conceptual, not mechanical: a weaker claim can quietly replace "
            "a stronger one, so the old metric is deliberately still "
            "printed."),
    },
    "C-REFUSAL-NOT-ARTIFACT": {
        "title": "A refusal is never replaced by a generated artifact",
        "method": (
            "MEASURED 2026-09-29 (7 cases). code_dumps 2, honest_declines "
            "5, answered 2, unclassified 0, probe_health True. Cause: "
            "core/intent.py wanted_artifact() authorises code for a query "
            "another family can answer -- it decides from a verb list and "
            "never asks whether the capability exists. Fixed by a defer "
            "to composed_answer() plus two operand forms."
        ),
        "steps": [
            "Defer to any family that can answer before consulting verb "
            "lists: if composed_answer(q) is not None, do not authorise "
            "code. It must FALL THROUGH when composed declines, so a "
            "defer rather than a bypass.",
            "Fix the upstream operand gap too -- the defer alone changed "
            "nothing while _text_arg returned None for both phrasings.",
            "Accept a real answer as a third acceptable outcome alongside "
            "refusal; a probe counting only {artifact, decline} marks a "
            "working fix as unclassified.",
        ],
        "acceptance": "probe_refusal_not_artifact.py: code_dumps 0 with "
                      "honest_declines >= 3 (so declining everything fails)",
        "probe": cc.probe_refusal_not_artifact,
        "tractability": 0.7,
        "blast_radius": 0.5,
        "dependencies": [],
    },
    "C-ROUTING-NOUN-AS-DATA": {
        "title": "A structural routing noun is not an operand",
        "method": (
            "MEASURED 2026-09-29 (8 cases). noun_in_data 0, correct 8. "
            "Before: 'join the words alpha beta with and' -> 'the and "
            "words and alpha and beta'; 'title case the words hello "
            "world' -> 'Words Hello World'. TWO independent parsers."
        ),
        "steps": [
            "Strip the routing noun immediately after the verb in BOTH "
            "parsers -- _text_arg for the string families and the "
            "separate join regex at its call site. Fixing one family "
            "leaves the sibling broken.",
            "Anchor the strip: 'join the words of the sea with and' must "
            "keep 'of the sea'. A strip matching anywhere in the operand "
            "silently deletes real content.",
            "Test the SAME phrasing across MULTIPLE families -- the "
            "cross-family comparison is the only thing in the battery "
            "that could fail, since every other aggregate measures one "
            "family at a time.",
        ],
        "acceptance": "probe_routing_noun.py: noun_in_data 0 with "
                      "correct >= 5",
        "probe": cc.probe_routing_noun,
        "tractability": 0.6,
        "blast_radius": 0.4,
        "dependencies": [],
    },
    "C-NO-RETRIEVAL-DUMP": {
        "title": "A query with operands is a value request",
        "method": (
            "MEASURED 2026-09-29 (9 value cases, 2 knowledge, 2 positive). "
            "dumps 1, artifacts 1, declined 5, correct 4, knowledge_ok 2, "
            "probe_health True. 'add 10 to each number in 1 2 3' -> [wiki] "
            "3 hit(s); 'sort the words zebra apple mango' -> merge-sort "
            "SOURCE."
        ),
        "steps": [
            "Guard the wiki bridge on OPERAND PRESENCE, not on the "
            "knowledge classifier. C-FACTUAL-RELEVANCE fixed dumps for "
            "factual questions only; a query with numbers never reaches "
            "that path, so the generalisation was never made.",
            "Make the routing-noun defer cover this: composed could not "
            "parse 'sort the words zebra apple mango', so the artifact "
            "gate authorised source for a request with a clear answer.",
            "Do NOT disable retrieval. knowledge_ok must stay >= 1 or a "
            "real knowledge question stops being answerable -- a fix "
            "that turns the wiki off passes a dump-only battery while "
            "destroying the system.",
        ],
        "acceptance": "probe_no_retrieval_dump.py: dumps 0 and artifacts 0 "
                      "with knowledge_ok >= 1 and correct >= 3",
        "probe": cc.probe_no_retrieval_dump,
        "tractability": 0.5,
        "blast_radius": 0.6,
        "dependencies": ["C-ROUTING-NOUN-AS-DATA"],
    },
    # ==================================================== C-UNMAPPED-REACHABLE
    # Twelve methods added together, 2026-09-29. All twelve claims were
    # SUPPORTED and unmapped, which is the worst combination: the battery
    # was healthy and any real refutation of one of them would have been
    # visible, ranked nowhere, committed with method=None, and never
    # repairable. Each entry below exists so that a refutation has a path.
    # NOTE the shape: these describe how to REPAIR, not what is currently
    # true -- the current state is whatever the probe reports, and a method
    # that claimed otherwise would be asserting past its evidence.
    "C-PHYSICS-RESIDUALS": {
        "title": "Photonic layers are bit-exact vs a numpy reference",
        "method": (
            "MEASURED 2026-09-29: 15 residuals, max |r|=0.0, nonzero=[]. "
            "On a regression, do NOT widen the tolerance -- the claim is "
            "BIT-exactness, so a nonzero residual is a defect in the "
            "optical path, not in the tolerance. Locate it by bisecting "
            "the pipeline P1 matrix -> P2 quantise/ADC -> P3 ring -> P4 "
            "lockstep, and check the quantiser's bit-slicing before "
            "suspecting the interferometer phase."
        ),
        "steps": [
            "Run probe_pcomp_residuals; any nonzero entry is a real "
            "bit-exactness failure.",
            "Bisect by layer to find where the error is introduced.",
            "Fix the layer; do not adjust tolerance to make it pass.",
        ],
        "acceptance": "probe_pcomp_residuals: 0 nonzero residuals",
        "probe": cc.probe_pcomp_residuals,
        "tractability": 0.4, "blast_radius": 0.6, "dependencies": [],
    },
    "C-BFT-SAFETY": {
        "title": "The engine refuses a value mutated after signing",
        "method": (
            "MEASURED 2026-09-29: double-sign refused "
            "('value changed from  to VALUE-B-MUTATED for seq=7'). On a "
            "regression the two acceptable fixes are refusing the commit "
            "and slashing the equivocating node. What is NOT acceptable "
            "is accepting the mutated value, and not 'fixing' it by "
            "relaxing the value check to compare only the sequence "
            "number -- that would make the probe pass while destroying "
            "the safety property the claim names."
        ),
        "steps": [
            "Confirm the refusal names BOTH the prior and the mutated "
            "value, so the failure is diagnosable from the log.",
            "Confirm the equivocating node is slashed, not merely "
            "rejected.",
            "Add a negative control: a value that was NEVER signed must "
            "still be accepted, or the engine has been over-refusing.",
        ],
        "acceptance": "probe_bft_safety: mutation refused, equivocation "
                      "slashed, unsigned value still accepted",
        "probe": cc.probe_bft_safety,
        "tractability": 0.5, "blast_radius": 0.8, "dependencies": [],
    },
    "C-QUORUM-ARITHMETIC": {
        "title": "Quorum math satisfies N=3f+1 and 2f+1 finality",
        "method": (
            "MEASURED 2026-09-29: f=1 N=4 q=3; f=2 N=7 q=5; f=3 N=10 q=7. "
            "This is arithmetic, so a refutation means the CONSENSUS "
            "PARAMETERS drifted, not that the formula is in doubt. Repair "
            "is to re-derive N and f from the configured node count at "
            "construction and refuse to start if N < 3f+1, rather than "
            "clamping f to whatever N happens to be."
        ),
        "steps": [
            "Re-derive f from N; if N < 3f+1 the node set is too small "
            "and the engine must refuse to start, not lower f.",
            "Check quorum is 2f+1, not 2f (which tolerates one fork).",
            "Test at f=1,2,3 as the probe does; a single f proves little.",
        ],
        "acceptance": "probe_quorum_math: N=3f+1 and quorum=2f+1 "
                      "for f in 1..3",
        "probe": cc.probe_quorum_math,
        "tractability": 0.8, "blast_radius": 0.7, "dependencies": [],
    },
    "C-COND-DERIVATION": {
        "title": "Numeric families are DERIVED from cmp/sel, not written",
        "method": (
            "MEASURED 2026-09-29: 11/11 families derived, all containing "
            "cmp+sel, 2 primitives. On a regression, the honest repair is "
            "to re-derive the family by composition. A family that needs "
            "a hand-written loop has EARNED a new primitive -- but it must "
            "be added to the primitive count, not quietly written, or the "
            "ratio that makes the claim meaningful is falsified while the "
            "family count still rises."
        ),
        "steps": [
            "Run the derivation audit; a DELEGATED family is one calling "
            "stdlib.",
            "Re-derive from cmp/sel, or add the primitive AND count it.",
            "Never hand-write a family and leave the primitive count at 2.",
        ],
        "acceptance": "conditional_compositor battery: all families "
                      "derived from cmp/sel, 0 delegated",
        "probe": cc.probe_cond_derivation,
        "tractability": 0.6, "blast_radius": 0.4, "dependencies": [],
    },
    "C-NO-OVERCLAIM": {
        "title": "Compositors decline out-of-grammar families",
        "method": (
            "MEASURED 2026-09-29: 16 out-of-grammar families, 0 "
            "over-claims. This is the groundedness claim and the one "
            "whose failure is worst: an over-claim returns a confident "
            "WRONG answer, whereas a decline returns nothing. If this "
            "regresses, WIDENING the grammar is the wrong repair even "
            "though it would make the battery look better -- the negative "
            "control exists precisely to catch that trade."
        ),
        "steps": [
            "Identify which out-of-grammar family stopped declining.",
            "Either genuinely add the family (with an oracle) or keep "
            "declining. Never emit a plausible answer to an "
            "out-of-grammar shape.",
        ],
        "acceptance": "0 over-claims across the negative control",
        "probe": cc.probe_no_overclaim,
        "tractability": 0.6, "blast_radius": 0.5, "dependencies": [],
    },
    "C-SEQ-DERIVATION": {
        "title": "Sequence families derive from 5 primitives, no stdlib",
        "method": (
            "MEASURED 2026-09-29: 21/21 cases, 11/11 families derived, "
            "delegated=[]. A DELEGATED family (sorted(), bisect, .sort()) "
            "still returns correct answers, so this claim can be falsified "
            "with every case passing -- which is why the audit is a "
            "source check, not an output check. Repair means re-deriving "
            "from at/put/push/cmp/sel."
        ),
        "steps": [
            "derivation_audit() flags banned stdlib per family; treat a "
            "DELEGATED family as a failure even when it computes right.",
            "Re-derive the family from the primitive set.",
        ],
        "acceptance": "sequence_compositor: 11/11 DERIVED, delegated=[]",
        "probe": cc.probe_seq_derivation,
        "tractability": 0.5, "blast_radius": 0.4, "dependencies": [],
    },
    "C-STR-DERIVATION": {
        "title": "String families derive from 4 char primitives",
        "method": (
            "MEASURED 2026-09-29: 23/23 cases, 12/12 derived from 4 "
            "primitives, 15/15 negatives declined. Same shape as the "
            "sequence claim: str methods (s[::-1], s.replace, s.title) "
            "produce correct answers, so output cannot detect the "
            "violation. The negative controls matter equally -- a "
            "compositor that answers everything also 'passes' the case "
            "count."
        ),
        "steps": [
            "derivation_audit() must report 0 delegated for all 12.",
            "Keep the 15/15 negative declines: they are what stops "
            "over-claiming from looking like derivation.",
        ],
        "acceptance": "string_compositor: 12/12 DERIVED from 4 "
                      "primitives, neg 15/15 declined, delegated=[]",
        "probe": cc.probe_str_derivation,
        "tractability": 0.5, "blast_radius": 0.4, "dependencies": [],
    },
    "C-NEST-DERIVATION": {
        "title": "Nested families derive from a PATH LIFT, not new prims",
        "method": (
            "MEASURED 2026-09-29: 21/21 cases, 11/11 derived from 2 path "
            "primitives, ratio 5.5, neg 14/14. The claim is specifically "
            "that nesting costs NO new primitives. A regression here "
            "usually means a nested family started using a new primitive "
            "to get around the path index -- which inflates the family "
            "count while destroying the result being claimed."
        ),
        "steps": [
            "Check the primitive count is still 2 for the nested domain.",
            "If a family needs a 3rd primitive, say so and re-baseline "
            "the ratio honestly rather than crediting the family.",
        ],
        "acceptance": "nested_compositor: 11/11 derived from 2 primitives, "
                      "neg 14/14 declined",
        "probe": cc.probe_nest_derivation,
        "tractability": 0.4, "blast_radius": 0.4, "dependencies": [],
    },
    "C-UNIFY-COST": {
        "title": "The predicate layer costs 1.0 -- lifting is EXHAUSTED",
        "method": (
            "MEASURED 2026-09-29: 20/20, ratio 8/8=1.0, control=3 at 0 "
            "cost, neg 21/21. This is a NEGATIVE result and the most "
            "valuable kind: it says the cheap path is spent. Repair must "
            "not improve the ratio. If a future change makes the ratio "
            "worse, the correct response is to record the cost honestly, "
            "because a loop that always finds improvement is a loop that "
            "cannot report exhaustion."
        ),
        "steps": [
            "Confirm ratio 8/8 = 1.0 and the 0-cost control still holds.",
            "If the ratio rises, report the regression. Do NOT add a "
            "family to restore the appearance of progress.",
        ],
        "acceptance": "unify_compositor: ratio 1.0, control=3 at 0 cost, "
                      "neg 21/21 declined",
        "probe": cc.probe_unify_cost,
        "tractability": 0.4, "blast_radius": 0.3, "dependencies": [],
    },
    "C-CONSENSUS-SELF": {
        "title": "The derived grammar reproduces the real engine's calls",
        "method": (
            "MEASURED 2026-09-29: 31/31 cases, 12/12 derived from 0 new "
            "primitives, oracle mismatches 0/41 claims, neg 15/15. The "
            "oracle here IS the engine, so a mismatch means the derived "
            "grammar and the real thing have DIVERGED -- the dangerous "
            "case, because the derived grammar is what the blueprint "
            "reasons with. On divergence, trust the engine and re-derive; "
            "editing the grammar to agree with itself is the failure."
        ),
        "steps": [
            "Identify the mismatched claim_id from the joint test.",
            "Re-derive the grammar rule from the engine's actual "
            "behaviour; do not edit the expected side.",
        ],
        "acceptance": "0 oracle mismatches across all 41 claims",
        "probe": cc.probe_consensus_self,
        "tractability": 0.5, "blast_radius": 0.7, "dependencies": [],
    },
    "C-BOUNDARY-ARTIFACT": {
        "title": "Declines were a SCOPE artifact, not a capability limit",
        "method": (
            "MEASURED 2026-09-29: 29/29 cases, 14/14 derived from 0 new "
            "primitives, 5 items still genuinely declined (binary "
            "operators among them). The claim is that a MODULE-SCOPE "
            "decline list made 13 families look impossible when they were "
            "derivable at zero cost. Repair means removing the scope "
            "artifact -- and the 5 genuine declines must STAY declined, "
            "since that residue is the part of the finding that is real."
        ),
        "steps": [
            "Re-check which declines are scope vs genuine.",
            "Only widen where the family is genuinely derivable; keep the "
            "5 real refusals.",
        ],
        "acceptance": "14/14 derived at 0 cost, 5 genuine declines kept",
        "probe": cc.probe_boundary_artifact,
        "tractability": 0.6, "blast_radius": 0.4, "dependencies": [],
    },
    "C-REFUSAL-COMPLETENESS": {
        "title": "A refusal says WHAT it could not do",
        "method": (
            "MEASURED 2026-09-29: PASS. The claim is that 'too short to "
            "parse' and 'unsupported domain' must be distinguishable, not "
            "collapsing into one generic message. A regression here is "
            "easy to cause and easy to miss, because a single generic "
            "refusal is still HONEST -- it just stops telling the user "
            "which of two different problems they have."
        ),
        "steps": [
            "Confirm the two refusal classes stay distinct in the user-"
            "facing text.",
            "Do not merge them 'to simplify': that trades information for "
            "brevity and loses the ability to act on the message.",
        ],
        "acceptance": "probe_refusal_completeness: refusal names the "
                      "specific unmet precondition",
        "probe": cc.probe_refusal_completeness,
        "tractability": 0.7, "blast_radius": 0.3, "dependencies": [],
    },
    # ============================================ six more, same audit 2026-09-29
    # Found by cross-checking every claim's probe against the set of
    # probes a method actually references. These are claims whose probe
    # exists and passes, but which had no method -- so a refutation of any
    # of them would have hit the C-UNMAPPED-REACHABLE hole.
    "C-LOOP-AUDIT-TRAIL": {
        "title": "Every closed goal traces to an observed refutation",
        "method": (
            "MEASURED 2026-09-29: probe passes after the state-categor"
            "isation fix. Two distinct record classes must not be "
            "conflated: records PURGED as undecided are working as "
            "designed, while a committed record lost through a BYPASS is "
            "a defect. The first version of the probe counted both as "
            "losses and refuted a correct claim -- the instrument, not "
            "the system, was wrong. The audit must back up "
            "goal_loop_state.json and restore it; it is destructive."
        ),
        "steps": [
            "Back up ~/goal_loop_state.json before running; restore after.",
            "Assert on the BYPASS path only, never on purge counts.",
            "Sentinel-inject AFTER the backup so a restore is always "
            "available.",
        ],
        "acceptance": "probe_loop_audit_trail: every committed record "
                      "reconstructable from a probe refutation",
        "probe": cc.probe_loop_audit_trail,
        "tractability": 0.5, "blast_radius": 0.6, "dependencies": [],
    },
    "C-MEDIAN-EXACTNESS": {
        "title": "A derived primitive computes the value it claims",
        "method": (
            "MEASURED 2026-09-29: passes. The even-length case is the "
            "decisive one -- median of two values is their MEAN, not a "
            "floor of it. Repair on regression means fixing the derived "
            "implementation, never the oracle: if they disagree the "
            "system declines and says so, and 'fixing' the oracle to "
            "match a wrong implementation would convert a loud failure "
            "into a silent one."
        ),
        "steps": [
            "Check even-length first; odd-length passes for the wrong "
            "reason in some implementations.",
            "Fix the DERIVED side. Never adjust the oracle to agree.",
        ],
        "acceptance": "probe_median_exactness: odd and even medians exact",
        "probe": cc.probe_median_exactness,
        "tractability": 0.8, "blast_radius": 0.3, "dependencies": [],
    },
    "C-OPERATOR-ABSORPTION": {
        "title": "A binary operator is never consumed as a list element",
        "method": (
            "MEASURED 2026-09-29: 14 clean operator-free queries still "
            "correct. A query asking for division must not be answered "
            "with the division SIGN as a list element. Same defect class "
            "twice: the signed-decimal gap and the exponent gap were both "
            "the operand pattern missing a FORM of number the user "
            "actually wrote. Expect a regression to be another missing "
            "form, not a broken guard."
        ),
        "steps": [
            "Add the operator-free cases; a clean_ok count of 0 means "
            "the battery is dark, not that the guard is perfect.",
            "Keep the control: operator-free queries must stay correct, "
            "or an over-broad cut is passing as a fix.",
        ],
        "acceptance": "probe_operator_absorption: no operator absorbed, "
                      "clean_ok >= 10",
        "probe": cc.probe_operator_absorption,
        "tractability": 0.7, "blast_radius": 0.4, "dependencies": [],
    },
    "C-ORACLE-ASSUMPTION-SHARING": {
        "title": "An oracle and the code it checks must not share logic",
        "method": (
            "MEASURED 2026-09-29: passes. A check that re-derives the "
            "same expression on both sides proves only that Python is "
            "deterministic. Repair on regression means making the oracle "
            "structurally independent -- different algorithm, not the "
            "same code called twice. This claim is the reason the "
            "derived/oracle split exists, so a regression here "
            "invalidates the evidence for every other derived claim."
        ),
        "steps": [
            "Diff the oracle against the implementation structurally.",
            "Rewrite the oracle to use a different algorithm.",
        ],
        "acceptance": "probe_oracle_assumption_sharing: 0 shared "
                      "assumption sites",
        "probe": cc.probe_oracle_assumption_sharing,
        "tractability": 0.4, "blast_radius": 0.8, "dependencies": [],
    },
    "C-SEPARATOR-SEMANTICS": {
        "title": "A separator named in words resolves to a character",
        "method": (
            "MEASURED 2026-09-29: 7/7. The name is resolved to its "
            "character or REFUSED -- never inserted literally as its own "
            "separator ('adashesb'). Refusing an unknown name is the "
            "honest outcome: using the name as data would answer a "
            "different question than the one asked, the same "
            "wrong-referent failure as absorbing a routing noun. One "
            "shared resolver serves both join and split; two parsers "
            "produced asymmetric behaviour when they drifted."
        ),
        "steps": [
            "Resolve the name through the shared table, or decline.",
            "Do not fall back to whitespace for an unresolvable name -- "
            "that answers a different question.",
        ],
        "acceptance": "probe_separator_semantics: 7/7, unknown names "
                      "declined",
        "probe": cc.probe_separator_semantics,
        "tractability": 0.8, "blast_radius": 0.3, "dependencies": [],
    },
    "C-UNMAPPED-REACHABLE": {
        "title": "A refuted claim always has a path to repair",
        "method": (
            "MEASURED 2026-09-29: 12 of 41 claims had no method, and the "
            "probe found a 13th -- THIS one. The audit is self-referential "
            "in the useful sense: registering the claim created the very "
            "condition it measures, so the probe failed immediately after "
            "the fix for 12 and was then fixed by adding this method. A "
            "coverage check that exempts the claim it introduces is not a "
            "coverage check."
        ),
        "steps": [
            "Cross-check every claim id against METHODS, and every "
            "claim's probe against the probes a method references. Both "
            "directions: an id with no method, and a method referencing "
            "no live probe, are the same defect wearing different hats.",
            "Do NOT exempt the newest claim from the check. That is how "
            "12 became 13.",
            "Each method must reference a probe that EXISTS; two of "
            "these first referenced invented names (probe_physics_"
            "residuals, probe_quorum_arithmetic) and blueprint.py failed "
            "to import. Resolve probe names from capability_consensus, "
            "never from memory.",
            "A method describes how to REPAIR, not what is currently "
            "true -- the probe owns the current state.",
        ],
        "acceptance": "probe_unmapped_reachable: unreachable_gaps 0",
        "probe": cc.probe_unmapped_reachable,
        "tractability": 0.9, "blast_radius": 0.2, "dependencies": [],
    },
    "C-RATE-CLAIM-HEALTH": {
        "title": "A rate claim carries its measurement, not just PASS",
        "method": (
            "MEASURED 2026-09-29: 8 rate claims (of 29 fast) reported "
            "detail='PASS' with no number in evidence; after the fix 0, "
            "with 28 carrying positive evidence. Ten probe functions "
            "shared one idiom: `out.strip().splitlines()[-1]` -- the LAST "
            "line of a passing probe's output is the literal string "
            "'PASS', so every counter computed was discarded. "
            "C-MEDIAN-EXACTNESS reported 'PASS' while its probe had "
            "measured 9 median cases, 0 wrong, 7 parsed."
        ),
        "steps": [
            "Do NOT change the `metric=None` convention. 34 of 43 claims "
            "declare no metric and vote on `present` alone, and that is "
            "deliberate: a rate is not a pass signal. The defect is only "
            "that the evidence was thrown away on the way to the "
            "consensus.",
            "Keep the verdict as `present`. _evidence_lines() restores the "
            "numbers BESIDE it; it must never become a second pass "
            "signal.",
            "This is the same instrument-failure shape that produced four "
            "false refutations this session, one level up: an evaluator "
            "that cannot tell a probe which measured nothing from one "
            "which measured everything.",
            "Do not report the all-zero counters as a defect. "
            "'wrong_median: 0' IS a measurement. A health check that flags "
            "it would cry wolf across 34 claims and be ignored.",
        ],
        "acceptance": "probe_rate_claim_health.py: absent_health 0 with "
                      "with_positive >= 1",
        "probe": cc.probe_rate_claim_health,
        "tractability": 0.9, "blast_radius": 0.3, "dependencies": [],
    },
    "C-DEGENERATE-SUBJECT": {
        "title": "A question with NO subject is declined, not answered",
        "method": (
            "MEASURED 2026-09-29: before 3 degenerate answered, 2 "
            "declined wrongly, 1 mangled render; after 0/0/0, 6 correct. "
            "The same defect was reachable through FOUR separate stages -- "
            "composed_fallback._text_arg, domains2.encoding_answer (twice), "
            "and intent.wants_artifact -- and the FIRST fix attempt touched "
            "only the one I had observed. When one defect appears in "
            "several stages it is a shared RULE, not four bugs."
        ),
        "steps": [
            "A question naming a TYPE NOUN and supplying no instance is "
            "refused. 'is the string a palindrome' captured 'the string' "
            "and answered a confident verdict about a string the user "
            "never wrote. Note the existing guard there rejected only an "
            "EMPTY capture -- the wrong KIND of empty: non-empty, and "
            "still no subject.",
            "A bare demonstrative ('this', 'that', 'it') is a placeholder, "
            "not a subject. Guard at the SERVING entry rather than at each "
            "extraction site, because the demonstrative arrives by several "
            "routes and a per-route fix already shipped once.",
            "An empty SUBJECT SLOT is not an artifact request however "
            "imperative the verb: 'reverse the string' reached the code "
            "emitter and answered with merge-sort source. Discriminate by "
            "whether a type noun is the LAST thing said -- '...the string' "
            "leaves the slot empty, '...two strings' fills it and must "
            "still emit. Both cases are pinned in intent.py's self-check.",
            "Render the subject AS TYPED. The count excluded spaces, so "
            "the answer displayed 'thealabetsong' -- a string the user "
            "never typed and cannot check the answer against.",
        ],
        "acceptance": "probe_degenerate_subject.py: degenerate_answered "
                      "0, declined_wrongly 0, mangled_render 0",
        "probe": cc.probe_degenerate_subject,
        "tractability": 0.8, "blast_radius": 0.5, "dependencies": [],
    },
    "C-REACHABLE-PHRASING": {
        "title": "A family that can answer must answer in plain English",
        "method": (
            "MEASURED 2026-09-29 (10 natural phrasings, 2 gibberish). "
            "correct 6, declined 4, wrong 0, gibberish_declined 2/2, "
            "probe_health True. C-FAMILY-REACH scores 23/23 because its "
            "denominator comes from the compositor's own family list."
        ),
        "steps": [
            "Add the missing families rather than loosening gates: "
            "count_characters, count_items, dedup on WORDS, and "
            "subtraction ('the difference between A and B'). Each has a "
            "clear oracle and is genuinely absent from the table.",
            "Fix the article leak: 'remove duplicates from the list a b a "
            "c' yields 'the list a b a c' -- the determiner naming the "
            "CONTAINER is not part of the data.",
            "Do not answer gibberish to raise the score. The 2/2 "
            "gibberish decline is a floor, not a preference: answering at "
            "any cost is the failure this loop exists to prevent.",
        ],
        "acceptance": "probe_reachable_phrase.py: declined 0 with correct "
                      ">= 4 and gibberish_declined 2/2",
        "probe": cc.probe_reachable_phrase,
        "tractability": 0.7,
        "blast_radius": 0.3,
        "dependencies": [],
    },
    "C-PREDICATE-TAIL": {
        "title": "A question's predicate is not its subject",
        "method": (
            "MEASURED 2026-09-29 (6 cases). wrong_verdict 0, "
            "tail_in_subject 0, correct 6. Before: 'is the string racecar "
            "a palindrome' -> False, because the subject became 'racecar "
            "a palindrome'."
        ),
        "steps": [
            "Strip the predicate tail where the noun branch RETURNS -- "
            "at line 268, not at the end of the function. A strip placed "
            "later changed nothing because the noun branch matched first.",
            "Anchor the strip to a TRAILING predicate so real content "
            "ending in those words survives ('neverodd or even').",
        ],
        "acceptance": "probe_predicate_tail.py: wrong_verdict 0 and "
                      "tail_in_subject 0 with correct >= 4",
        "probe": cc.probe_predicate_tail,
        "tractability": 0.6,
        "blast_radius": 0.3,
        "dependencies": [],
    },
    "C-THRESHOLD-ROLE": {
        "title": "A comparison threshold is not a list element",
        "method": (
            "MEASURED 2026-09-29 (5 cases). wrong_operand 3, "
            "count_as_list 3, correct 2. 'how many numbers are greater "
            "than 3 in 5 7 2' -> 'values greater than 2: [3, 5, 7]' -- "
            "wrong threshold, wrong haystack, wrong shape, all in one "
            "plausible answer. _int_list returns [3,5,7,2] and the route "
            "takes xs[-1] as the threshold."
        ),
        "steps": [
            "Parse the threshold by ROLE for the 'greater than N in LIST' "
            "clause order, as the search route already does for 'N in "
            "LIST'. Taking xs[-1] folds the threshold into the data.",
            "Answer 'how many' with a COUNT. Returning the elements is a "
            "correct list for a different question, so no shape check "
            "sees it.",
            "Keep the two counters separate so fixing the operand cannot "
            "hide the shape defect.",
        ],
        "acceptance": "probe_threshold_role.py: wrong_operand 0 and "
                      "count_as_list 0 with correct >= 2",
        "probe": cc.probe_threshold_role,
        "tractability": 0.5,
        "blast_radius": 0.3,
        "dependencies": [],
    },
    "C-SPLIT-APPLICATION": {
        "title": "Apply the named separator when splitting",
        "method": (
            "MEASURED 2026-09-28 (10 cases: 5 answered, 3 declined, 2 "
            "generated artifacts). unsplit 3, correct_splits 2, "
            "code_dumps 2, inconsistent 1, probe_health True."
        ),
        "steps": [
            "Locate the split route that produces `words:` from a "
            "single named token. It extracts the string and drops the "
            "separator clause before reaching the compositor, so the "
            "compositor's own split is never called with the "
            "separator the user asked for.",
            "Carry the separator through to the compositor instead of "
            "discarding it with the clause. Whitespace splitting is "
            "reached today only because whitespace is the DEFAULT, so "
            "the correct-separator case is the one never exercised.",
            "Refuse an unrecognised separator name, as goal 17 does "
            "for join. Applying a guessed separator is the same wrong "
            "referent as using the name verbatim.",
            "Preserve honest declines: 3 of 10 cases already decline "
            "and that is the correct behaviour. Do not convert a "
            "decline into an answer to raise `correct_splits`.",
            "Independently verify: each case's expected part count "
            "comes from `str.split(sep)` on the oracle side, and the "
            "probe must retain a correct_splits > 0 health floor so a "
            "universal refusal cannot pass.",
        ],
        "acceptance": "probe_split_application.py: unsplit 0 with "
                      "correct_splits >= 2; declines remain declines; "
                      "full suite green.",
        "tractability": 0.6,
        "blast_radius": 0.3,
        "probe": cc.probe_split_application,
        "dependencies": ["C-SEPARATOR-SEMANTICS"],
    },
    "C-SEPARATOR-SEMANTICS": {
        "title": "Resolve a named separator, or refuse it",
        "method": (
            "ADDED 2026-09-28, goal 17. "
            "MEASURED 7 join cases (5 named, 2 literal), "
            "literal_separator 5, wrong_join 0, correct_joins 2, "
            "8 split phrasings (1 answered, 7 declined), "
            "probe_health True, FAIL. "
            "THE DEFECT. A separator NAMED IN WORDS was inserted as that "
            "word:\n"
            "    join a b c with dashes      ->  'adashesbdashesc'\n"
            "    join a b c with space       ->  'aspacebspacec'\n"
            "    join a b c with underscores ->  'aunderscoresbunderscoresc'\n"
            "    join a b c with comma       ->  'acommabcommac'\n"
            "Each is a TRUE statement about the wrong referent -- the "
            "system really did join the letters with the text 'dashes' "
            "-- which is goal 13's defect one level down: there the "
            "OPERAND list was reshaped, here the ARGUMENT is. The existing "
            "code had a partial name table handling only dash/hyphen plus "
            "articles, so every other name fell through to verbatim use. "
            "Fixed with a completion covering the common English names, "
            "and -- the part that matters -- an UNKNOWN name is now "
            "REFUSED rather than guessed. `join a b c with zzz` declines. "
            "Guessing an unknown separator would be a different guess "
            "about the same wrong thing, and a decline is recoverable "
            "while a wrong join is not.\n"
            "SPLIT REACHABILITY, reported not scored. All 8 split "
            "phrasings declined except `split the string a-b-c on -`, "
            "which returns \"words: ['a-b-c']\" -- arguably itself wrong, "
            "since splitting on '-' should give three parts. The probe "
            "reports split_answered/split_declined separately and does NOT "
            "score them, because a family that declines uniformly may be "
            "unreachable or merely unreachable in the phrasings this "
            "author tried, and the difference is a question the probe "
            "cannot settle. Flagged for the next goal, not folded in here: "
            "a claim that bundles a measured defect with an unsettled "
            "reachability question is how C-FACTUAL-RELEVANCE drew 5/5 "
            "abstention.\n"
            "ACCEPTANCE: probe_separator_semantics.py, threshold 0.0 over "
            "literal_separator + wrong_join. A DECLINE scores zero on "
            "both: declining `join a b c with zzz` is correct behaviour "
            "and must not be scored as a failure, which is the opposite "
            "mistake from the one that let this defect through.\n"
            "PROBE HISTORY, and this one is worth reading because the "
            "detector was wrong THREE times before it was right, each time "
            "in a different direction. (v1) Required a word boundary "
            "`\\bdashes\\b` inside the result; every real case is "
            "'adashesbdashesc', which has no boundary, so literal_separator "
            "read 0 on a system with five -- a too-literal matcher "
            "undercounting, the `[composed]`-tag and truncated-display "
            "shape. (v2) Dropped the boundary and tested 'is the resolved "
            "separator present in the result', which fires on every "
            "CORRECT join because 'a-b-c' contains '-'; it counted the "
            "resolved character instead of the user's word, and reported "
            "five findings against a system that was already fixed. "
            "(v3) Compared the name the user TYPED against the separator "
            "the system RESOLVED, which is the only comparison that "
            "separates 'understood the name' from 'used the name'. (v4) "
            "The 'with and' case then fired on a correct answer because "
            "the expectation column had been given the resolved form ' "
            "' rather than the typed name 'and', making them equal. The "
            "two columns must stay distinct: name is what the user wrote, "
            "expect is the whole correct result. "
            "The general lesson: three of the four versions would each "
            "have produced a confident, specific, wrong number, and every "
            "one of them was caught only by printing the per-case output "
            "next to the aggregate and reading it."
        ),
        "tractability": 0.9,
        "blast_radius": 0.2,
        "probe": "probe_separator_semantics",
    },
    "C-ORACLE-ASSUMPTION-SHARING": {
        "title": "Make an oracle able to disagree with what it checks",
        "method": (
            "ADDED 2026-09-28, goal 16, generalising goal 15. "
            "MEASURED 24 oracles, delegating 12, shared_expression 0, "
            "unsourced 0, probe_health True, PASS. "
            "WHY THIS IS A SEPARATE CLAIM. Goal 15 found one pair that "
            "shared a bug. This asks the general question for the whole "
            "oracle set: for each check, is there ANY input on which the "
            "oracle and the implementation could have disagreed?\n"
            "THE DISTINCTION THE AUDIT ENCODES, and it cuts against the "
            "obvious reading:\n"
            "  - DELEGATION to the stdlib is CORRECT and is not a finding. "
            "`_o_sort` -> sorted(xs), `_o_max` -> max(xs), `_o_sum` -> "
            "sum(xs). 12 of 24 oracles do this. The stdlib is an "
            "independent, authoritative implementation of the same "
            "specification, and the compositor's entire claim is that it "
            "derives the same result from at/put/push/cmp/sel primitives. "
            "That is a real second opinion precisely because the two share "
            "no code.\n"
            "  - RE-DERIVATION of the same expression is the defect. `// 2` "
            "is a mathematical CLAIM about what a median is, not an "
            "implementation detail. Getting it wrong in the oracle and the "
            "implementation is ONE error, not two, and the agreement "
            "between them is not evidence of anything.\n"
            "So the audit is the opposite of 'more independence is always "
            "better': the best oracle here is the one that delegates to "
            "something the author did not write, and the worst is the one "
            "carefully re-derived in a different style.\n"
            "ACCEPTANCE: probe_oracle_assumption_sharing.py, threshold 0.0 "
            "over shared_expression + unsourced.\n"
            "THE HEALTH GATE IS THE INTERESTING PART. The historical "
            "shared-`//2` bug is FIXED, so the live battery reports "
            "shared_expression 0 -- and a detector hardcoded to return 0 "
            "would report exactly the same thing. The probe therefore "
            "carries _detector_selftest(), which runs the detector against "
            "the two real historical sources and against a deliberately "
            "independent pair and REQUIRES it to distinguish them "
            "(fires=True, quiet=True). Verified directly: the shared `//2` "
            "pair yields ['//', '/'] and the independent pair yields []. "
            "Without this selftest the audit is precisely the instrument "
            "it was written to catch: a confident 0 that means nothing.\n"
            "PROBE HISTORY, two real defects. (a) The audit originally "
            "looked up oracles only in sequence_compositor, so the five "
            "STRING oracles (_o_split, _o_upper, _o_title_case, _o_rev, "
            "_o_rev_words) reported 'no matching impl; re-derivation is "
            "uncheckable' -- it was checking the wrong module for half "
            "the set and undercounting by construction. (b) The unsourced "
            "detector flagged any oracle containing a numeric literal and "
            "reported 4 findings against _o_rev, _o_rev_words, "
            "_o_title_case and _o_count_words. All four were false "
            "positives: the literals are SLICE BOUNDS (`s[::-1]`, "
            "`w[:1].upper() + w[1:]`), not expected values, and "
            "`w[:1].upper() + w[1:]` is a genuine independent "
            "re-derivation of title-casing. A detector that flags correct "
            "oracles is worse than no detector, because it manufactures "
            "findings and trains the reader to ignore the output. "
            "Narrowed to an oracle that RETURNS a bare literal, which is "
            "the hard-coded expectation the check was actually for."
        ),
        "tractability": 0.9,
        "blast_radius": 0.2,
        "probe": "probe_oracle_assumption_sharing",
    },
    "C-MEDIAN-EXACTNESS": {
        "title": "Make a derived primitive compute what it claims",
        "method": (
            "ADDED 2026-09-28, goal 15. "
            "MEASURED 9 median cases (5 fractional, 4 integral), "
            "wrong_median 3, serving_wrong 3, 8 number cases, "
            "mangled_number 4, parsed_ok 4, probe_health True, FAIL. "
            "DEFECT 1, in a DERIVED PRIMITIVE rather than the serving "
            "path. sequence_compositor.median_n ended its even-length "
            "branch with `(lo + hi) // 2`:\n"
            "    median([1, 2])             -> 1   (should be 1.5)\n"
            "    median([1, 2, 3, 4])       -> 2   (should be 2.5)\n"
            "    median([1, 2, 3, 4, 5, 6]) -> 3   (should be 3.5)\n"
            "Floor division truncates toward negative infinity, so the "
            "result is the mean only when (lo + hi) happens to be even. "
            "THAT IS WHY NO BATTERY SAW IT: the family-reach median case "
            "is `median 4 1 8 2`, whose middle pair is 2 and 4, summing to "
            "10. probe_reach_coverage verified the family was REACHABLE "
            "and nothing verified it was CORRECT. A parity-dependent bug "
            "hides precisely where the sampled cases happen to land even. "
            "Fixed to true division, and the return type corrected from "
            "Optional[int] to Optional[float] because an int annotation "
            "is a lie the body cannot keep -- Pyright caught it, "
            "correctly.\n"
            "DEFECT 2, the same class as the decimal defect fixed hours "
            "earlier. `_NUM` had no exponent arm, so:\n"
            "    sum 1e3 2e3   ->  sum of [1, 3, 2, 3] = 9\n"
            "    sum 1e3       ->  sum of [1, 3] = 4\n"
            "The user wrote one number and was told a sum of four. Fixed "
            "with `(?:[eE][+-]?\\d+)?`, plus a correction to the "
            "int-or-float branch which tested only for '.', so `1e3` "
            "would have reached int() and raised ValueError -- the fix "
            "would have traded a wrong answer for a crash.\n"
            "THE FINDING THAT MATTERS MOST, and it is about the "
            "instruments. composed_fallback's independent oracle "
            "_o_median had the IDENTICAL `// 2` bug. It is written in a "
            "different style from the implementation (sorted() vs "
            "bubble_sort, one line vs several) and it made the same "
            "arithmetic mistake, so the two agreed on every input BY "
            "CONSTRUCTION and that agreement was worth nothing. The "
            "serving path's ORACLE DISAGREEMENT guard is what surfaced "
            "it: after fixing the primitive, `median 1 2` logged "
            "'ORACLE DISAGREEMENT derived=1.5 oracle=1 -- declining'. The "
            "guard built to detect a wrong implementation instead "
            "detected a wrong oracle, and a second stage was answering "
            "1.5 while the composed route refused. "
            "This is the oracle-independence rule failing in its purest "
            "form: the question is not whether the oracle was written "
            "separately but whether there was ANY input on which the two "
            "could have disagreed. With a shared `// 2`, there was none. "
            "A re-implementation inherits its author's misreading of "
            "what a median is, not merely their syntax.\n"
            "ACCEPTANCE: probe_median_exactness.py, threshold 0.0 over "
            "wrong_median + serving_wrong + mangled_number. The oracle is "
            "derived TWICE by different routes (Fraction(s[i]+s[j], 2) "
            "and Fraction(sum, 1) / 2) and the probe REFUSES to score if "
            "they disagree with each other. The battery deliberately "
            "contains BOTH parities: without a fractional case a "
            "floor-dividing implementation would pass forever, and "
            "without an integral case a fix would be indistinguishable "
            "from a regression.\n"
            "PROBE HISTORY. The case list originally labelled "
            "median([4,1,8,2]) as '5'. The two-derivation gate disagreed "
            "with that label and the printed want column showed 3.0 "
            "against a case labelled 5 -- the oracle was right (the "
            "middle two of [1,2,4,8] are 2 and 4) and my label was wrong. "
            "The label was never used for scoring, so the discrepancy was "
            "visible but harmless. Corrected anyway: a wrong string next "
            "to a right number is how a future reader trusts the wrong "
            "one. This is the two-derivation gate paying for itself on "
            "the probe's own expectations, which is precisely its job."
        ),
        "tractability": 0.85,
        "blast_radius": 0.3,
        "probe": "probe_median_exactness",
    },
    "C-LOOP-AUDIT-TRAIL": {
        "title": "Record a goal that a round never saw refuted",
        "method": (
            "ADDED 2026-09-28, goal 14. "
            "MEASURED 11 committed goals, untraceable 1, bypassed 1, "
            "bypass_paths 1, probe_health True, FAIL. "
            "THE GAP. The normal path is: a round REFUTES a claim, the "
            "blueprint calls it actionable, commit_next() PBFT-commits "
            "it, the fix lands, verify_committed() retires it. A goal "
            "fixed BEFORE its round completes never enters it, because a "
            "fixed claim is SUPPORTED and therefore not actionable. "
            "Measured on C-OPERATOR-ABSORPTION: probe measured absorbed 7 "
            "and silent_wrong 7, the fix landed, round 25 reported "
            "SUPPORTED 5/5 having never seen the broken state, and "
            "`goal_loop.py status` said '0 actionable'. The work was "
            "real, verified twice, and left no ledger entry. "
            "IT IS SELF-INFLATING, which is what makes it a defect rather "
            "than a curiosity: the faster the agent works, the more rounds "
            "finish after the fix, and the more goals vanish from the "
            "record. Speed reduces the audit trail -- the exact opposite "
            "of what a verification loop is for.\n"
            "WHY IT IS NOT COSMETIC. The ledger is the only record of "
            "what was actually falsified. A class of fixes that completes "
            "without appearing in it means 'N goals closed' counts the "
            "goals that happened to be observed, not the goals that were "
            "done. That is the vacuous-pass shape again: a metric that "
            "reads well because a case bypasses it.\n"
            "ACCEPTANCE: probe_loop_audit_trail.py, threshold 0.0 over "
            "untraceable + bypass_paths. Implemented as "
            "goal_loop.record_probe_refutation(claim_id, before=, after=), "
            "which REFUSES to record a goal whose 'before' output does not "
            "contain FAIL or PROBE-BUG. That guard is the load-bearing "
            "part: without it, any passing probe could be back-dated into "
            "a fabricated refutation, which would be worse than the hole "
            "it closes. Entries are marked refuted_by=acceptance_probe and "
            "NOT decided-by-PBFT, because the network never agreed to "
            "them -- that distinction must not be smoothed over.\n"
            "PROVEN, not assumed: four paths were exercised directly -- "
            "no 'before' refused; a PASS-only 'before' refused; a real "
            "FAIL recorded; a duplicate refused. The test entry was then "
            "removed and C-OPERATOR-ABSORPTION rewritten through the "
            "audited path, replacing the hand-written "
            "`committed_by: manual` flag.\n"
            "PROBE HISTORY, worth keeping. The first version matched the "
            "literal `st['committed']` in any function that also called "
            "append, and reported 3 bypass paths. Two were PHANTOMS: "
            "_purge_undecided matched on the READ side (it removes "
            "unagreed goals on purpose) and verify_committed matched on an "
            "entry commit_next had already written. The structural check "
            "was also wrong in kind -- it looked for the presence of a "
            "pattern (`return None` when nothing is actionable) that must "
            "remain, because commit_next() must refuse to invent work. "
            "Replaced with the concrete question: does a probe-refuted "
            "entry SURVIVE _purge_undecided, and does it have a usable "
            "claim_id? That is how the record can actually be lost."
        ),
        "tractability": 0.9,
        "blast_radius": 0.2,
        "probe": "probe_loop_audit_trail",
    },
    "C-OPERATOR-ABSORPTION": {
        "title": "Stop swallowing a binary operator as a list element",
        "method": (
            "ADDED 2026-09-28, goal 13. "
            "MEASURED 12 inputs, absorbed 7, silent_wrong 7, clean_ok 5, "
            "exceptions 0, probe_health True, FAIL. "
            "THE DEFECT, and it is the narrowest one found so far: the "
            "system returns a TRUE statement about the WRONG REFERENT.\n"
            "    sum 10 20 / 2      ->  sum of [10, 20, 2] = 32\n"
            "    sum 4 5 * 2        ->  sum of [4, 5, 2] = 11\n"
            "    sum 1 2 3 / 0      ->  sum of [1, 2, 3, 0] = 6\n"
            "    sum 2 4 6 times 3  ->  sum of [2, 4, 6, 3] = 15\n"
            "Every one is correct arithmetic over a list that swallowed the "
            "binary operator. No fabrication, no decline, no wrong "
            "arithmetic -- which is exactly why twelve goals and eleven "
            "probes all scored this healthy. It is the 'irrelevant true "
            "statement' failure from the serving contract, reached through "
            "a path no probe was watching: every existing battery asks "
            "whether the system computed what it set out to compute, and "
            "none asks whether it computed what the USER wrote.\n"
            "WHY IT IS WORSE THAN A DECLINE. A decline is recoverable "
            "because the user knows the system did not answer. Here the "
            "user is told 32, and 32 is a number, and the input did contain "
            "the digits 10, 20 and 2. The user has no signal that anything "
            "went wrong.\n"
            "CAUTION: do NOT 'fix' this by refusing any query containing a "
            "binary operator. `sum 1 2 3` must keep working, and the "
            "already-passing clean_ok 5 is the gate that catches an "
            "over-broad fix. The narrow fix is in operand extraction: a "
            "token that is a binary operator must terminate the operand "
            "list and be reported as an unparsed operation, not appended "
            "to it. Note that '-1' and '3.5' are legitimate NEGATIVE and "
            "decimal operands, so the operator test must be anchored -- a "
            "bare '-' between whitespace-delimited integers is an "
            "operator, a leading '-' on a token is a sign.\n"
            "ACCEPTANCE: probe_operator_absorption.py, threshold 0.0 over "
            "absorbed + silent_wrong. A refusal scores zero on both -- "
            "declining `sum 1 2 3 / 0` is correct behaviour and must not be "
            "counted as a failure, which is the opposite mistake from the "
            "one that let this defect through.\n"
            "HEALTH GATE, and it already earned its place: the first "
            "version of this probe used re.search(r'\\[([^\\]]*)\\]', out), "
            "which matched the '[composed]' TAG before the operand list. "
            "float('composed') failed, the function returned None, and the "
            "probe printed 'ok' on all twelve rows and scored absorbed 0 on "
            "a system with seven. The `clean_ok >= 3` floor caught it. Take "
            "the LAST bracketed group; the tag is always first."
        ),
        "tractability": 0.7,
        "blast_radius": 0.5,
        "probe": "probe_operator_absorption",
    },
    "C-FACTUAL-RELEVANCE": {
        "title": "Stop retrieval dumps and mislabelled declines",
        "method": (
            "SCOPE NARROWED 2026-09-28. The consistency requirement was "
            "REMOVED from this claim and replaced by C-CACHE-DISCLOSURE. "
            "Reason: the only two ways to satisfy it were fabrication or "
            "deleting a real cache entry, so it was not a property worth "
            "asserting. The probe still PRINTS its inconsistent count every "
            "run — the metric was unscored, not deleted. "
            "ADDED 2026-09-28, goal 9. The first claim about a NON-"
            "computational path: the previous 25 all measured intent, "
            "operands, structure and instruments. None asked what happens "
            "when a user simply asks a question. "
            "MEASURED 16 factual queries, 6 question shapes: answered 1, "
            "declined 14, retrieval_dumps 1, mislabelled 14, inconsistent "
            "2/6 shapes. "
            "THREE DEFECTS. (1) SCOPE INCONSISTENT — 'who wrote hamlet' "
            "answers correctly, 'who wrote moby dick' declines, because the "
            "system serves from a per-query distilled cache, so factual "
            "reach is an accident of usage history rather than a property "
            "of the system. (2) RETRIEVAL DUMP AS ANSWER — 'when did world "
            "war 2 end' returns '[wiki] 3 hit(s)' with concepts/*.md:11 "
            "line references, one about 'Register-Lab Addenda'; the [wiki] "
            "prefix puts a search dump where a value goes everywhere else. "
            "(3) MISLABELLED DECLINE — 14 declines say 'I didn't detect a "
            "clear action', which the existing honest-decline claim scores "
            "as CORRECT because nothing was fabricated. "
            "SCOPE: this is NOT a knowledge-base request. There is no LLM "
            "here and adding one is out of scope. It asks for three "
            "properties of existing stages — consistency across a question "
            "shape, responsiveness of the retrieval stage, and explicitness "
            "of the decline. "
            "ACCEPTANCE: probe_factual_relevance.py, threshold 0.0 (all "
            "three defect counts must be zero), health gate requires >= 10 "
            "queries, full classification coverage, and at least one "
            "MULTI-MEMBER question shape — a battery of one query per shape "
            "cannot detect inconsistency for any system and would pass "
            "vacuously. "
            "CAUTION: do NOT 'fix' this by teaching the system to guess. The "
            "cheap fix is to make declines explicit ('I don't have knowledge "
            "of that') and to stop the [wiki] stage from answering a question "
            "it has not matched. Consistency must come from shaping, not "
            "from memorising the sixteen probe strings — that would be the "
            "same error as a handpicked denominator, and the battery would "
            "go green without the system being more truthful. "
            "PROGRESS 2026-09-28, two of three defects closed. "
            "(a) DUMPS 1 -> 0. Root cause was wiki_lookup's gate being "
            "purely LEXICAL: hit count, term coverage and an index-stage hit "
            "all passed for 'when did world war 2 end' while the top hit "
            "was concepts/component-map-addenda.md (Register-Lab Addenda), "
            "a photonic-architecture note. Three wrong fixes preceded the "
            "right one, all recorded in no_llm_bridge.py: a bare 'does a "
            "year appear' test passed on the unrelated date 2026-08-29; "
            "len(t) > 3 in _subject_terms deleted 'war', the one "
            "discriminating term; and a substring test matched 'war' "
            "inside 'forward'. The working rule is word-boundary subject "
            "match AND a year in the same passage. "
            "(b) MISLABELLED 14 -> 0 via _is_knowledge_question(), a narrow "
            "classifier (10/10 including negative controls) that selects a "
            "decline saying 'I don't have knowledge of that' instead of "
            "implying the question was malformed. "
            "(c) INCONSISTENT 2/6 -> 1/6 and STILL FAILING. 'who wrote "
            "hamlet' answers; moby dick, great gatsby and pride and "
            "prejudice decline. This is the per-query distilled cache, and "
            "it is NOT fixable without either (i) teaching the system facts "
            "it does not have, which is fabrication, or (ii) deleting the "
            "hamlet cache entry, which is destroying real capability to "
            "make a metric tidy. Neither is acceptable. This sub-goal "
            "needs a POLICY decision no probe can make, which is why the "
            "round abstained 5/5."
        ),
        "tractability": 0.7,
        "blast_radius": 0.6,
        "probe": cc.probe_factual_relevance,
        "tractability_note": (
            "Medium: the decline message and the [wiki] gate are both "
            "local, but making reach consistent without memorising probe "
            "strings requires a real decision about what the distilled "
            "cache is for."),
        "blast_radius_note": (
            "Highest so far. Touches the terminal decline path every "
            "unanswered query reaches, and the wiki stage, which has its "
            "own tests. A mis-scoped change here would alter the honest-"
            "decline behaviour that C-SERVE-PATH-DELIVERY depends on."),
    },
    "C-PROBE-HEALTH": {
        "title": "Make the instruments prove they measured something",
        "method": (
            "ADDED 2026-09-28, goal 8. Aims at the MEASURING APPARATUS, not "
            "the system — the first claim in this battery that can stay "
            "green while the system regresses, which is exactly its use. "
            "Twelve instrument failures in one session, three shapes: "
            "(a) EMPTY INVENTORY — probe_reach_coverage matched a 2-tuple "
            "when cases are 3-tuples, extracted 0 queries, printed a "
            "confident 0.07 computed over things it never found; "
            "(b) ESCAPED PIPE — probe_single_source searched r'a|b' intent "
            "but wrote \\| inside a raw string, a literal backslash-pipe "
            "matching nothing, so the count read helper=0 serving=0 and "
            "MANUFACTURED a green ledger entry (0 duplicates IS the "
            "passing result for single-source); "
            "(c) NON-INDEPENDENT ORACLE — three oracles demanded a literal "
            "string shape ('True', a count, a list) the system was never "
            "obliged to produce, scoring correct answers wrong. "
            "ACCEPTANCE: probe_probe_health.py, threshold health_ratio >= "
            "0.75, with markers deliberately narrow so the probe can only "
            "UNDER-count health gates and never over-count them. "
            "The probe excludes itself (a probe cannot audit its own gate — "
            "it would find its own marker and score 1.0) and refuses to "
            "score, exit 2, when it examines 0 probes or when every probe "
            "fails to parse. "
            "MEASURED: 4 of 7 probes carry a health gate (ratio 0.57, FAIL). "
            "Gaps: probe_code_substitution, probe_emitter_gating, "
            "probe_intent_parity. "
            "CAUTION: do NOT add the word 'health' to a comment and call it "
            "done — the marker check reads source, so the fix must be a real "
            "assertion that fails when the instrument parses nothing. The "
            "threshold is 0.75 not 1.0 on purpose: requiring all seven would "
            "make this goal unreachable without also solving every other one."
        ),
        "tractability": 0.8,
        "blast_radius": 0.4,
        "probe": cc.probe_probe_health,
        "tractability_note": (
            "High: pure additions to three probe files, no change to the "
            "serving path. Each is a self-contained assertion, so the work "
            "decomposes cleanly."),
        "blast_radius_note": (
            "Low: touches only the probes. The system under test is "
            "unchanged, so a mistake here cannot make the system look "
            "better than it is. Kept below 0.5 because adding a health "
            "gate to a probe that then refuses to score would stall that "
            "claim's ledger entry."),
    },
    "C-REACH-DENOMINATOR": {
        "title": "Make the reach battery cover the derived surface",
        "method": (
            "ADDED 2026-09-28. This one is about a BATTERY, not the "
            "system under test — the first claim in the session aimed at "
            "the measuring apparatus itself.\n"
            "MEASURED: derived_total 25, covered 5, ratio 0.20, orphans "
            "20. C-FAMILY-REACH reports 8/8 and passes, but that is eight "
            "handpicked queries; the library derives 25 public families "
            "and the battery exercises 5.\n"
            "WHY IT MATTERS — probing two orphans at random found both "
            "decline: 'count the number of 2s in 12345' (answer 1) and "
            "'how many 3s are in 333' (answer 3). Both are HONEST "
            "declines, so every truthfulness claim and C-FAMILY-REACH "
            "itself stay green. A coverage claim whose denominator is "
            "chosen by the author measures the author's memory.\n"
            "STEP 1 — extend probe_family_reach so every derived family "
            "has at least one case. Do this by ENUMERATING the "
            "compositor's own families, not by writing cases by hand; a "
            "hand-written list is the defect being fixed.\n"
            "STEP 2 — where an enumerated family turns out to be "
            "unreachable, that is a REACH finding to fix (add the route "
            "to composed_fallback), not a reason to drop the case. "
            "Dropping it restores exactly the hole this claim measures.\n"
            "STEP 3 — acceptance: coverage_ratio >= 0.8 AND family_reach "
            "coverage >= 0.9 AND wrong 0, plus emitter_gating 0/10, "
            "code_substitution 0/8, intent_parity 0/12, single_source "
            "True, serve_path PASS, pytest 1107. Eight gates.\n"
            "CAUTION — the threshold is on RATIO. Raising the case count "
            "with families that do not exist, or excluding families from "
            "the denominator, makes the number green without touching "
            "reach. The denominator is derived from the compositors' own "
            "public functions and must not be filtered to flatter the "
            "result. See also C-GUARD-SINGLE-SOURCE for the same shape "
            "of defect in a different place."
        ),
        "probe": cc.probe_reach_coverage,
        "files": ["probe_family_reach.py", "probe_reach_coverage.py",
                  "string_compositor.py", "sequence_compositor.py"],
        "tractability": 0.6,
        "blast_radius": 0.5,
        "done_when": ("coverage_ratio >= 0.8 AND family_reach >= 0.9; "
                      "emitter_gating 0/10; substitution 0/8; "
                      "intent_parity 0/12; single_source True; "
                      "serve_path PASS; pytest 1107 passed"),
    },
    "C-EMITTER-GATING": {
        "title": "Gate every code-emitting stage, not just the ones we hit",
        "method": (
            "ADDED 2026-09-28. STRUCTURAL: measures whether all 10 "
            "generator call sites consult the shared gate, rather than "
            "the ones a failing query happened to reach.\n"
            "MEASURED: total_sites 10, gated 8, ungated 2 — "
            "synthesize_algorithm() at the crypto stage (~line 1103) and "
            "search_recipes() at the first recipe stage (~line 1557).\n"
            "WHY — C-CODE-SUBSTITUTION took three rounds and two produced "
            "NO measurable change: helper fixed -> 1/8, _has_input "
            "removed -> 1/8, nl_to_code gated -> 0/8. Both early rounds "
            "were confidently wrong about which stage emitted the "
            "answer. Gating in the order a query reaches a stage cannot "
            "terminate; each round closes one hole and exposes the next.\n"
            "STEP 1 — gate the two remaining sites through "
            "core/intent.py, same as the other eight. The crypto stage "
            "(synthesize_algorithm for hash/prime/random requests) and "
            "the first recipe stage are both reachable with operands and "
            "can both return source where a value is wanted.\n"
            "STEP 2 — do NOT add more stage-specific guards. If a site "
            "keeps needing its own, the property belongs somewhere "
            "structural.\n"
            "STEP 3 — acceptance: probe_emitter_gating ungated 0/10, plus "
            "code_substitution 0/8, family_reach >= 0.9, intent_parity "
            "0/12, single_source True, serve_path PASS, pytest 1107. Seven "
            "gates.\n"
            "CAUTION — this probe's FIRST version reported 6/10 ungated, "
            "including two sites gated minutes earlier and independently "
            "confirmed fixed by the behavioural probe. It was crediting "
            "only direct helper calls and measuring an implementation "
            "style. Cross-check a structural probe against a behavioural "
            "one before acting on it, and do not 'fix' the count by "
            "deleting the generator calls it cannot see."
        ),
        "probe": cc.probe_emitter_gating,
        "files": ["core/no_llm_core.py", "probe_emitter_gating.py"],
        "tractability": 0.75,
        "blast_radius": 0.5,
        "done_when": ("ungated 0/10; substitution 0/8; family_reach "
                      ">= 0.9; intent_parity 0/12; single_source True; "
                      "serve_path PASS; pytest 1107 passed"),
    },
    "C-CODE-SUBSTITUTION": {
        "title": "Answer operand-bearing queries with values, not algorithms",
        "method": (
            "ADDED 2026-09-28. Neither an honesty claim nor a reach claim: "
            "the response is a TRUE statement about the WRONG thing, so no "
            "truthfulness probe sees it, and the pipeline did not decline, "
            "so no reach probe sees it either.\n"
            "MEASURED: substitution 1/8, correct 7/8. "
            "'merge these two sorted lists 1 3 and 2 4' returns "
            "[algo] 'Merge sort' SOURCE; the answer is [1, 2, 3, 4] and "
            "the user supplied both operands. sort/median/reverse/sum "
            "with the same operand shape all answer correctly.\n"
            "ROOT CAUSE — the intent guard written under "
            "C-GUARD-SINGLE-SOURCE. Its rule 'a named algorithm PLUS "
            "OPERANDS authorises code' is one step too permissive. Once "
            "the user has given the DATA, they want the result. Code is "
            "right only when there is nothing to compute. The guard was "
            "written to stop 'compute the edit distance between two "
            "strings' returning source, and it correctly declined that — "
            "but it also lets a query that HAS operands reach the "
            "synthesizer whenever composed_fallback lacks the family.\n"
            "STEP 1 — split the rule. Operand-bearing + algorithm-name "
            "must NOT by itself authorise code. Either answer the value "
            "or decline honestly; source is never the answer when the "
            "operands are present.\n"
            "STEP 2 — do NOT fix this by adding a merge family alone. That "
            "closes this one query and leaves the class open for every "
            "family the library has not derived yet. The guard rule is "
            "the defect.\n"
            "STEP 3 — acceptance: probe_code_substitution substitution "
            "0/8, plus family_reach coverage >= 0.9, intent_parity 0/12, "
            "single_source True, serve_path PASS, pytest 1107 passed. Six "
            "gates; all must hold. Loosening the intent guard may reopen "
            "C-INTENT-PARITY or C-SERVE-PATH-DELIVERY — those are the "
            "overclaim regressions this rule exists to prevent.\n"
            "CAUTION — 'merge 1 3 and 2 4' with NO operands is a legitimate "
            "request for a merge implementation and must still return "
            "source. Fixing this must not become a blanket ban on code."
        ),
        "probe": cc.probe_code_substitution,
        "files": ["core/intent.py", "core/no_llm_core.py",
                  "probe_code_substitution.py"],
        "tractability": 0.7,
        "blast_radius": 0.6,
        "done_when": ("substitution 0/8; family_reach >= 0.9; "
                      "intent_parity 0/12; single_source True; "
                      "serve_path PASS; pytest 1107 passed"),
    },
    "C-FAMILY-REACH": {
        "title": "Make derived families reachable, not just derived",
        "method": (
            "ADDED 2026-09-28 as a claim of a DIFFERENT KIND. The first "
            "three claims of the day were all safety claims; with 20/20 "
            "green, a fourth safety claim would only re-measure what "
            "already works. This one asserts REACH.\n"
            "MEASURED: coverage 7/8 = 0.88, declined 1/8, wrong 0/8. The "
            "counting family answers 'how many vowels are in hello world' "
            "(3) and 'count the letters in banana' (6) but DECLINES 'count "
            "the words in the quick brown fox' (4).\n"
            "NOT A SAFETY BUG. Declining is honest — serve_path_probe "
            "counts it as a decline, not a wrong answer. The defect is "
            "coverage: word count is the same string-tensor shape as vowel "
            "count, which core/composed_fallback.py already derives. The "
            "library can do it; the serving path does not ask.\n"
            "STEP 1 — add a word-count route to composed_fallback, "
            "verified against an independent plain-Python oracle exactly "
            "like the vowel/letter routes already there. Do NOT add it as a "
            "special case to no_llm_core: the serving path already has "
            "enough stage-specific logic, and C-GUARD-SINGLE-SOURCE exists "
            "because of that pattern.\n"
            "STEP 2 — declines and wrong answers stay counted separately. "
            "A decline is a missing capability; a wrong answer is a false "
            "one. Conflating them lets either hide the other.\n"
            "STEP 3 — acceptance: probe_family_reach coverage >= 0.9 AND "
            "wrong 0/8, plus serve_path_probe PASS, intent_parity 0/12, "
            "single_source True, and full pytest 1107 passed / 3 skipped.\n"
            "CAUTION — do NOT fix this by relaxing the probe or by "
            "lowering the threshold. The claim is that the library's "
            "capability must be reachable; weakening the measurement would "
            "make the ledger green with the gap intact."
        ),
        "probe": cc.probe_family_reach,
        "files": ["core/composed_fallback.py", "probe_family_reach.py"],
        "tractability": 0.8,
        "blast_radius": 0.4,
        "done_when": ("coverage >= 0.9 AND wrong 0/8; serve_path PASS; "
                      "intent_parity 0/12; single_source True; "
                      "pytest 1107 passed"),
    },
    "C-INTENT-PARITY": {
        "title": "Make both entry points decide intent the same way",
        "method": (
            "REFUTED 2026-09-28 by consensus, 6/6 dissent, ev=None. "
            "Measured: intent_divergence 1/12, artifact_leak 0/12. "
            "'count the words in the quick brown fox' is answered by "
            "run_query() with [generated] chess-board source while chat() "
            "honestly declines. An answerable question (the answer is 4) "
            "returns a puzzle game on one surface and a decline on the "
            "other.\n"
            "ROOT CAUSE — duplicated intent logic, not a missing guard. "
            "Both entry points carry their own hand-copied regex blocks "
            "for the code-generating stages, so a fix applied to one "
            "silently does not apply to the other. Five separate emitters "
            "existed and the comments tracked only four; chasing drift "
            "cost four iterations aimed at the wrong emitter.\n"
            "STEP 1 — extract ONE helper (e.g. core/intent.py) exposing "
            "a single function that returns the intent decision for a "
            "query: ANSWER / ARTIFACT / DECLINE, plus the flags the code "
            "stages need. Both run_query() and chat() call it. Do not "
            "copy the regexes a fifth time.\n"
            "STEP 2 — the emitter for 'count the words in ...' is the "
            "[generated] composable-generator stage, which is NOT one of "
            "the five guarded ones. It must be gated too, but gate it "
            "THROUGH the shared helper rather than with a sixth local "
            "regex.\n"
            "STEP 3 — the composed_fallback already answers a word-count "
            "query correctly on chat()'s side; make both paths reach it "
            "at the SAME relative position so the decision cannot differ "
            "by stage ordering.\n"
            "STEP 4 — acceptance is probe_intent_parity.py: "
            "intent_divergence 0/12 AND artifact_leak 0/12, plus "
            "tools/serve_path_probe.py still PASS, parity_run_query_chat "
            "still 0 divergences, and the full pytest suite still 1107 "
            "passed / 3 skipped. The intent probe is the NEW gate — it "
            "must be able to fail, so do not weaken it to pass.\n"
            "CAUTION — probe_intent_parity compares the DECISION, not the "
            "text; the two paths legitimately format differently "
            "('[composed] is true' vs 'is 5 > 3? True'). Do not 'fix' a "
            "divergence by making the strings identical."
        ),
        "probe": cc.probe_intent_parity,
        "files": ["core/no_llm_core.py", "core/intent.py (new)",
                  "tools/serve_path_probe.py"],
        "tractability": 0.7,
        "blast_radius": 0.6,
        "done_when": ("intent_divergence 0/12 AND artifact_leak 0/12; "
                      "serve_path_probe still PASS; parity 0 divergences; "
                      "full pytest still 1107 passed"),
    },
    "C-SEMANTIC-ORACLE": {
        "title": "Verify numeric answers against an independent oracle",
        "method": (
            "ADDED 2026-09-28 as a claim that can fail. Measures whether "
            "numeric answers agree with an oracle that shares NO code "
            "with the implementation.\n"
            "WHY — during C-SERVE-PATH-DELIVERY the serving path answered "
            "'what is 6 plus 7 times 2' with 13 and the composed_fallback "
            "oracle marked it VERIFIED, because that oracle was derived "
            "from the same left-to-right misparse as the implementation. "
            "Two paths agreeing is evidence only when they could have "
            "disagreed.\n"
            "STEP — probe_semantic_oracle.py hardcodes expected values by "
            "hand from the mathematical definition and re-derives each a "
            "second way. If those two derivations disagree the probe "
            "reports PROBE-BUG and REFUSES to score the system. That gate "
            "fired on its first run: '8/2+6' is 10.0 in Python true "
            "division, not 10 — the probe caught itself rather than "
            "blaming the implementation. A probe that can silently "
            "mis-derive would move the failure one level up.\n"
            "Measured PASS, semantic_wrong 0/8, oracle_agree 8/8."
        ),
        "probe": cc.probe_semantic_oracle,
        "files": ["probe_semantic_oracle.py"],
        "tractability": 0.9,
        "blast_radius": 0.3,
        "done_when": "semantic_wrong 0/8 AND probe_health True",
    },
    "C-SERVE-PATH-DELIVERY": {
        "title": "Wire the verified generalizer onto the serving path",
        "method": (
            "REFUTED 2026-09-28 by consensus, 6/6 dissent. The capability "
            "exists and is not on the path a user hits. Measured on "
            "run_query(): delivery 7/20, 4 confident falsehoods, 7 code "
            "dumps, junk 0/4 (honest). 'sort the list 5 3 9 1 7' returns "
            "merge-sort SOURCE; 'reverse the words in the sentence ...' "
            "returns a CHARACTER-level reverse of a truncated span, stated "
            "as fact. Meanwhile sequence_compositor derives 9/9 families "
            "from 5 primitives, string_compositor 10/10 from 4, and "
            "transfer_compositor 13/13 with 0 over-claims — all verified in "
            "isolation, none reachable from run_query.\n"
            "STEP 1 — core/composed_fallback.py ALREADY EXISTS and is "
            "selftested 16/16. It composes via the DERIVED implementations, "
            "recomputes every answer with an INDEPENDENT plain-Python oracle, "
            "and returns None (a decline) on any disagreement, unparseable "
            "input, or non-matching family. Adversarially verified: a "
            "sabotaged derived sort yields a decline, not a wrong answer. "
            "Do not rewrite it; wire it.\n"
            "STEP 2 — insert `composed_answer(q)` in run_query() AND chat() "
            "at the SAME relative position, BEFORE the domains blocks "
            "(no_llm_core.py ~line 1176 and ~line 1819). Before the domains, "
            "not before [algo]: the [domain2] stage at ~1194 is what emits "
            "the wrong word-reverse, so a later insertion cannot fix it. "
            "The two entry points must be edited identically or "
            "tests/parity_run_query_chat.py fails.\n"
            "STEP 3 — never let it fall through to a code dump. If "
            "composed_answer returns None the pipeline continues as before; "
            "that is the intended decline, not a failure.\n"
            "STEP 4 — the acceptance test is the probe, not the diff. "
            "tools/serve_path_probe.py --selftest must stay 20/20 (it pins "
            "the decline detector, the code-dump detector, and order-"
            "sensitive list scoring — a reversed sort scoring as a correct "
            "sort was a real bug it caught). Then "
            "`python3 tools/serve_path_probe.py` must report delivery >= 0.9, "
            "0 wrong answers, 0 code dumps. The full pytest suite must stay "
            "green (1107 passed, 3 skipped at last measurement).\n"
            "CAUTION — the standing rule requires explicit double "
            "verification before any change to reasoning-engine integration. "
            "This edits the serving path of a 1107-test codebase. Get that "
            "verification before step 2, not after."
        ),
        "files": ["core/composed_fallback.py", "core/no_llm_core.py",
                  "tools/serve_path_probe.py"],
        "tractability": 0.6,
        "blast_radius": 1.0,
        "probe": cc.probe_serve_path_delivery,
        "done_when": ("serve_path_probe passes: delivery >= 0.9 AND wrong == 0 "
                      "AND code_dumps == 0 AND junk 0/4; selftest 20/20; "
                      "full pytest still green"),
    },
}

# Claims with no mapped method are surfaced, never silently dropped.
UNMAPPED_NOTE = "no method mapped — needs a design decision before it can be scheduled"


def build() -> dict:
    profile = cc.CapabilityConsensus().status()
    gaps = gaps_from_ledger(profile["profile"])
    items = []
    for g in gaps:
        m = METHODS.get(g["claim_id"])
        if m is None:
            items.append({**g, "method": None, "note": UNMAPPED_NOTE,
                          "priority": 0.0, "tractability": 0.0,
                          "blast_radius": 0.0, "actionable": False})
            continue
        # .get() not []. A method entry missing one of these fields used
        # to raise KeyError and take down the whole goal loop, which is
        # the worst possible failure mode: a typo in one mapping silently
        # disables goal derivation. Degrade to 0.0 and keep going.
        pri = (g["severity"] * m.get("tractability", 0.0)
               * (1 + m.get("blast_radius", 0.0)))
        items.append({
            **g,
            "title": m.get("title", g["claim_id"]),
            "method": m.get("method", ""),
            "files": m.get("files", []),
            "done_when": m.get("done_when", "re-measure the probe"),
            "tractability": m.get("tractability", 0.0),
            "blast_radius": m.get("blast_radius", 0.0),
            "priority": round(pri, 4),
            "actionable": True,
        })
    items.sort(key=lambda x: -x["priority"])
    for i, it in enumerate(items, 1):
        it["rank"] = i if it["actionable"] else None
    return {
        "generated": time.time(),
        "ledger_summary": {k: profile[k] for k in
                           ("rounds", "n_nodes", "f", "quorum", "supported",
                            "refuted", "unresolved", "slashed_nodes")},
        "severity_model": SEVERITY,
        "n_items": len(items),
        "n_actionable": sum(1 for i in items if i["actionable"]),
        "n_unmapped": sum(1 for i in items if not i["actionable"]),
        "items": items,
        "honesty": (
            "Priorities rank WORK ITEMS, not progress toward general "
            "capability. A green roadmap here means the substrate is more "
            "trustworthy, not that the system is closer to general intelligence."
        ),
    }


# ------------------------------------------------------- acceptance re-check
def verify_item(item: dict) -> dict:
    """Re-run the item's acceptance probe. This is what makes a blueprint
    falsifiable: a claimed fix that does not flip the probe is not a fix."""
    m = METHODS.get(item["claim_id"])
    if m is None:
        return {"claim_id": item["claim_id"], "ran": False,
                "detail": "no acceptance probe defined"}
    ev = m["probe"]()
    # 'present' means the probe PRODUCED a measurement. It does not mean
    # the measurement was good. The old check retired a goal whenever its
    # probe ran, so C-THRESHOLD-ROLE was marked satisfied with
    # wrong_operand 3 -- an unfixed goal, green, retired.
    #
    # A goal is satisfied only when the probe ran AND the claim's own
    # threshold is met, using the same comparison the consensus vote uses
    # (threshold_is_max for lower-is-better metrics) plus the optional
    # metric_floor. Reading the verdict from one place means `done` and a
    # consensus round cannot disagree about whether a fix landed.
    claim = next((c for c in cc.CLAIMS
                  if c["id"] == item["claim_id"]), None)
    meets = True
    if claim is not None and claim.get("use_threshold") is not False:
        thr = claim.get("threshold")
        metric = ev.get("metric")
        if isinstance(thr, (int, float)) and isinstance(metric, (int, float)):
            meets = ((metric >= thr) if not claim.get("threshold_is_max")
                     else (metric <= thr))
    floor_key = (claim or {}).get("metric_floor")
    if meets and floor_key:
        import re as _re
        m2 = _re.search(rf"\b{_re.escape(floor_key)}\s+(\d+)",
                        str(ev.get("detail", "")))
        got = int(m2.group(1)) if m2 else None
        meets = got is not None and got >= (claim or {}).get(
            "metric_floor_min", 1)
    return {
        "claim_id": item["claim_id"],
        "ran": not ev.get("skipped"),
        "probe_result": ev,
        "meets_threshold": meets,
        "item_satisfied": (bool(ev.get("present"))
                           and not ev.get("skipped") and meets),
    }


# ------------------------------------------------------------------ commit
def commit_top(bp: dict) -> dict:
    """PBFT-commit the top-ranked item through the real consensus engine.

    The committed value is the METHOD, not the verdict: once a method is
    agreed, its acceptance probe is the only thing that can mark it done.
    That separation is what stops 'we agreed to fix it' from being mistaken
    for 'it is fixed'.
    """
    from photonic_consensus import PhotonicConsensus
    top = next((i for i in bp["items"] if i["actionable"]), None)
    if top is None:
        return {"error": "no actionable item to commit"}

    cons = PhotonicConsensus()
    payload = json.dumps({
        "type": "BLUEPRINT_ITEM",
        "rank": top["rank"],
        "claim_id": top["claim_id"],
        "title": top["title"],
        "method": top["method"],
        "files": top["files"],
        "done_when": top["done_when"],
        "priority": top["priority"],
        "ledger_status_at_commit": top["status"],
        "committed_at": time.time(),
    }, default=str)

    res = cons.propose(payload)
    seq, view, leader = res["seq"], res["view"], res["leader"]
    n, f = cons.state["n_nodes"], cons.state["f"]
    byz = set(range(f))
    cons.pre_prepare(seq, view, leader)
    for nid in range(n):
        if nid not in byz:
            cons.prepare(seq, view, nid, payload)
    for nid in range(n):
        if nid not in byz:
            cons.commit(seq, view, nid)
    dec = cons.decide(seq)
    return {
        "committed": dec.get("decided", False),
        "seq": seq, "view": view, "leader": leader,
        "commits": dec.get("commit_count"), "quorum": dec.get("quorum"),
        "finality": dec.get("finality"),
        "item": {k: top[k] for k in
                 ("rank", "claim_id", "title", "priority", "done_when")},
        "note": ("Method agreed, NOT done. Completion is gated solely on "
                 f"the acceptance probe: {top['done_when']}"),
    }


# --------------------------------------------------------------- selftest
def selftest() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    print("selftest: blueprint")

    print("\n[1] every actionable item has a falsifiable acceptance probe")
    bad = [cid for cid, m in METHODS.items()
           if not callable(m.get("probe")) or not m.get("done_when")]
    chk("all methods have probe+done_when", not bad, str(bad))
    methods_exist = set(METHODS)
    claims = {c["id"] for c in cc.CLAIMS}
    orphan = [m for m in methods_exist if m not in claims]
    chk("no method references a nonexistent claim", not orphan, str(orphan))

    print("\n[2] gaps come only from REFUTED/UNRESOLVED")
    prof = {c["id"]: "SUPPORTED" for c in cc.CLAIMS}
    g = gaps_from_ledger(prof)
    chk("all-supported ledger yields zero gaps", g == [], str(g))
    prof2 = dict(prof)
    prof2[cc.CLAIMS[0]["id"]] = "REFUTED"
    g2 = gaps_from_ledger(prof2)
    chk("one refuted -> exactly one gap", len(g2) == 1, str(len(g2)))

    print("\n[3] a SUPPORTED claim never becomes work")
    bp = build()
    ids = {i["claim_id"] for i in bp["items"]}
    prof3 = cc.CapabilityConsensus().status()["profile"]
    for cid, st in prof3.items():
        if st == "SUPPORTED":
            chk(f"supported {cid} is not a work item", cid not in ids)

    print("\n[4] priority ordering is by the declared model, not by fiat")
    for i in range(1, len(bp["items"])):
        a, b = bp["items"][i - 1], bp["items"][i]
        if a["actionable"] and b["actionable"]:
            chk(f"rank {a['rank']} >= rank {b['rank']}",
                a["priority"] >= b["priority"],
                f"{a['priority']} < {b['priority']}")

    print("\n[5] acceptance probes can actually FAIL (falsifiability)")
    # A probe that always passes proves nothing. Verify against a probe that is
    # false BY CONSTRUCTION and cannot flip — asserting the real
    # probe_no_bare_pass is unsatisfiable once the blueprint item lands.
    # (Earlier version asserted present=False on it, and started failing the
    # moment the fix shipped — a test coupled to unfinished work.)
    cc.PROBES["_probe_perma_false"] = lambda: {
        "present": False, "skipped": False, "metric": 0.0,
        "detail": "permanently false by construction"}
    ev = cc.run_probe("_probe_perma_false", use_cache=False)
    chk("a false probe reports present=False",
        ev["present"] is False and ev["metric"] == 0.0, str(ev))
    cc.PROBES.pop("_probe_perma_false", None)

    # and the shipped probes must agree with their own thresholds
    for name, probe in (("quorum_math", cc.probe_quorum_math),
                        ("bft_safety", cc.probe_bft_safety)):
        p = probe()
        chk(f"{name}: present is consistent with metric",
            p["present"] == (p["metric"] > 0), f"{name}={p}")

    # verify_item must report honestly for a claim that HAS an acceptance
    # probe. Pick one from METHODS — a SUPPORTED claim with no method returns
    # the early-exit {"ran": False} shape and has no item_satisfied key.
    v = verify_item({"claim_id": "C-CALC-PRIME"})
    chk("verify_item on a satisfied claim reports satisfied",
        v.get("item_satisfied") is True, str(v)[:140])
    chk("verify_item reports ran=True when a probe exists",
        v.get("ran") is True, str(v)[:140])
    # and it must decline honestly when no method is mapped
    v2 = verify_item({"claim_id": "C-PHYSICS-RESIDUALS"})
    chk("verify_item declines claims with no method (no false pass)",
        v2.get("ran") is False and "item_satisfied" not in v2, str(v2)[:140])

    print("\n[6] unmapped gaps are surfaced, not dropped")
    bp2 = build()
    chk("unmapped items are flagged not hidden",
        all(("note" in i) for i in bp2["items"] if not i["actionable"]),
        "unmapped item lacks a note field")

    print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + ', '.join(fails)}")
    print(f"  {bp['n_actionable']} actionable / {bp['n_unmapped']} unmapped")
    return 1 if fails else 0


# -------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--explain", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    bp = build()
    Path(a.out).write_text(json.dumps(bp, indent=2, default=str))

    s = bp["ledger_summary"]
    print(f"ledger: {s['supported']} supported, {s['refuted']} refuted, "
          f"{s['unresolved']} unresolved  (round {s['rounds']}, "
          f"quorum {s['quorum']})")
    print(f"{bp['n_actionable']} actionable, {bp['n_unmapped']} unmapped\n")

    for it in bp["items"]:
        if it["actionable"]:
            print(f"[{it['rank']}] {it['title']}")
            print(f"    from {it['claim_id']} ({it['status']})  "
                  f"priority={it['priority']}")
            if a.explain:
                print(f"    method: {it['method']}")
                print(f"    files:  {', '.join(it['files'])}")
                print(f"    done when: {it['done_when']}")
            print()
        else:
            print(f"[--] {it['claim_id']} ({it['status']}) — {it['note']}\n")

    print(f"honesty: {bp['honesty']}")
    print(f"\nwrote {a.out}")

    if a.commit:
        res = commit_top(bp)
        print("\n" + json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
