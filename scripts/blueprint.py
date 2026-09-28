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
        pri = (g["severity"] * m["tractability"] * (1 + m["blast_radius"]))
        items.append({
            **g,
            "title": m["title"],
            "method": m["method"],
            "files": m["files"],
            "done_when": m["done_when"],
            "tractability": m["tractability"],
            "blast_radius": m["blast_radius"],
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
    return {
        "claim_id": item["claim_id"],
        "ran": not ev.get("skipped"),
        "probe_result": ev,
        "item_satisfied": bool(ev.get("present")) and not ev.get("skipped"),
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
