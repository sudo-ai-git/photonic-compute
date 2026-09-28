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

CLAIMS = [
    {
        "id": "C-PHYSICS-RESIDUALS",
        "axis": "groundedness",
        "text": "Photonic compute layers are bit-exact against numpy reference",
        "probe": "probe_pcomp_residuals",
        "threshold": 0.0,          # all named residuals must be 0.0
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
]


# ----------------------------------------------------------------- probes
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
               "probe_pcomp_residuals", "probe_consensus_self"}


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
        elif claim.get("use_threshold") and isinstance(
                thr, (int, float)) and isinstance(ev.get("metric"), (int, float)):
            metric = ev["metric"]
            meets = (metric >= thr) if not claim.get("threshold_is_max") \
                else (metric <= thr)
            if not meets:
                ev = dict(ev)
                ev["threshold_missed"] = f"metric={metric} vs threshold={thr}"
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
