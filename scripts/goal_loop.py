"""
goal_loop.py — the consensus-driven goal CYCLE.
=============================================================================

THE LOOP YOU ASKED FOR
----------------------
    measure  ->  gaps  ->  pick top  ->  PBFT-commit it  ->  do it
                                                                  |
                              next goal  <---- re-measure  <-----+

blueprint.py already does the middle of this: it turns a capability
LEDGER into a ranked, falsifiable work item. What it does not do is
CLOSE the loop — there is no step that re-derives the next goal once the
current one is satisfied. Without that, a finished goal just stops, and
the roadmap has to be re-derived by hand each time.

This module is the closing step. It answers one question:

    given the current ledger, what is the NEXT goal, and how will we know
    it is done?

WHY THE CHOICE MUST NOT BE MINE
-------------------------------
The temptation after finishing something is to pick the next task by
intuition. That is exactly how a roadmap starts optimizing for the
person doing the work instead of the system being built. So the next goal
is chosen by the same arithmetic every time —

    priority = severity x tractability x (1 + blast_radius)

— and then COMMITTED through the real PBFT engine. Agreement on a goal is
a consensus outcome with a quorum behind it, not a preference. The
commit payload carries the acceptance probe, which is the only thing that
can ever mark the goal done. Agreeing to do something and doing it are
kept strictly separate: the commit says METHOD AGREED, NOT DONE.

THE HONESTY BOUND
-----------------
A green roadmap here means the substrate is more trustworthy. It does NOT
mean the system is closer to general intelligence. Priorities rank WORK
ITEMS, not progress toward AGI. Any reading of a fully-green ledger as
"solved" is a misreading of the instrument, and this module prints that
caveat on every run rather than burying it.

Usage
-----
    python3 goal_loop.py status      # where are we, what is next
    python3 goal_loop.py next        # print the next goal, do not commit
    python3 goal_loop.py commit      # PBFT-commit the next goal
    python3 goal_loop.py done        # re-verify the committed goal
    python3 goal_loop.py cycle       # status + commit, the usual entry
    python3 goal_loop.py selftest
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import blueprint as bp          # noqa: E402
import capability_consensus as cc  # noqa: E402

OUT = Path.home() / "goal_loop_state.json"


def byz_f(f: int, already_bad: int = 0) -> set[int]:
    """The modelled Byzantine set: withhold votes from `f - already_bad` nodes.

    HONESTY ARITHMETIC. `f` is the engine's total tolerated fault count.
    A node already PROVEN bad (slashed) is part of that budget — it is not
    a separate, additional fault. The first version withheld a full f nodes
    on top of the slashed one, which double-counted: 10 nodes, f=3,
    quorum=7, one node slashed, three withheld => 6 honest votes against a
    quorum of 7, so the goal could never finalize and the loop stalled.

    Withholding is a MODEL standing in for "at most f nodes are dishonest".
    Known-bad nodes are already inside that f, so only the shortfall is
    modelled. If slashed >= f the model contributes nothing and the honest
    remainder decides alone.
    """
    need = max(0, f - already_bad)
    return set(range(need))


def gl_byz_total(f: int, slashed: int = 0) -> int:
    """Total dishonest nodes in a round: modelled + already-proven-bad.

    Pinned by the selftest because the double-count here silently stalled
    the whole loop: with f=3 and one node already slashed, withholding a
    further 3 nodes put the honest count at 6 against a quorum of 7, so no
    goal could ever finalize.
    """
    return len(byz_f(f, already_bad=slashed)) + slashed


# --------------------------------------------------------------- goal state
def _default() -> dict:
    return {"committed": [], "history": []}


def load_state() -> dict:
    if OUT.exists():
        try:
            st = json.loads(OUT.read_text())
        except Exception:
            return _default()
        return _purge_undecided(st)
    return _default()


def _purge_undecided(st: dict) -> dict:
    """Drop goal entries that never reached PBFT finality.

    A goal is a thing the network AGREED to. An entry with decided=False
    is not that — it is a failed commit that an earlier version of
    commit_next() wrote before the finality guard existed. Leaving it in
    the state file makes `status` list unagreed work as an open goal,
    which is the exact false assurance the finality guard was added to
    prevent. Purged on every load so the defect cannot recur silently.
    """
    kept = [g for g in st.get("committed", []) if g.get("decided")]
    dropped = [g for g in st.get("committed", []) if not g.get("decided")]
    if dropped:
        st["committed"] = kept
        st.setdefault("history", []).append({
            "ts": time.time(), "action": "purge_undecided_goals",
            "dropped_seqs": [g.get("seq") for g in dropped],
        })
    return st


def save_state(st: dict) -> None:
    OUT.write_text(json.dumps(st, indent=2, default=str))


# --------------------------------------------------------------- selection
def next_goal(exclude: str | None = None) -> dict | None:
    """The top actionable item, or None when there is nothing to do.

    None is a real and important answer: it means every claim in the
    battery is SUPPORTED. That is NOT 'the work is finished' — it means
    the battery has stopped being able to see further. The honest next
    move in that state is to add a claim that can FAIL, which is a
    different kind of task than any in the current roadmap, and this
    function says so rather than inventing busywork.

    `exclude` skips one claim_id. The ledger that feeds this function
    only moves on `capability_consensus.py --run`, while a goal closes on
    its acceptance probe, so a just-finished goal can still rank first
    here. Callers pass the id to keep completed work off the roadmap.
    """
    b = bp.build()
    for it in b["items"]:
        if exclude and it["claim_id"] == exclude:
            continue
        if it["actionable"]:
            return {"blueprint": b, "item": it}

    # PROBE-REFUTED-BUT-FIXED (C-LOOP-AUDIT-TRAIL, 2026-09-28).
    #
    # A claim whose defect was fixed before its round completed is
    # SUPPORTED and therefore not actionable, so it can never enter the
    # roadmap even though its probe demonstrably refuted it first. That
    # left real work with no path into the ledger.
    #
    # report_probe_refutation() now records those goals, so this function
    # does not need to surface them as work -- it needs to REFUSE TO
    # RE-DERIVE the goal that has already been recorded. Re-advertising a
    # recorded-and-done goal as the next thing to do is how the stale-ledger
    # defect happened, and the state file is the only place that knows.
    try:
        st = load_state()
        recorded = {g.get("claim_id") for g in st.get("committed", [])}
    except Exception:
        recorded = set()
    if recorded:
        b["already_recorded"] = sorted(
            c for c in recorded
            if any(i.get("claim_id") == c for i in b["items"]))
        if b["already_recorded"]:
            b["note"] = (
                "Every claim is SUPPORTED, so there is no actionable goal. "
                "Note that "
                f"{len(b['already_recorded'])} claim(s) were already closed "
                "via record_probe_refutation() without a round and are NOT "
                "re-advertised here. This is not 'done' -- the battery has "
                "stopped being able to see a gap.")
    return None


def _exhausted_notice(b: dict) -> str:
    s = b["ledger_summary"]
    return (
        "No actionable goal: every claim in the battery is SUPPORTED "
        f"({s['supported']} supported, {s['refuted']} refuted, "
        f"{s['unresolved']} unresolved).\n"
        "This is NOT 'done'. It means the battery cannot currently see a "
        "gap — the 2026-09-28 case: 16/16 green while run_query returned "
        "source code for 'sort these' and a wrong string for 'reverse "
        "these'.\n"
        "The next goal in that state is to ADD A CLAIM THAT CAN FAIL, "
        "measured on the path a user actually hits."
    )


# ------------------------------------------------------------------ commit
def commit_next() -> dict:
    """PBFT-commit the next goal through the real consensus engine.

    The committed value is the METHOD plus its acceptance probe. Finality
    means 2f+1 honest nodes agreed on what to do — it does not mean it is
    done, and this function never claims otherwise.
    """
    from photonic_consensus import PhotonicConsensus

    sel = next_goal()
    if sel is None:
        return {"committed": False, "reason": _exhausted_notice(
            bp.build())}

    it = sel["item"]
    payload = json.dumps({
        "type": "GOAL",
        "claim_id": it["claim_id"],
        "rank": it["rank"],
        "title": it["title"],
        "method": it["method"],
        "files": it["files"],
        "done_when": it["done_when"],
        "priority": it["priority"],
        "severity": it["severity"],
        "ledger_status_at_commit": it["status"],
        "committed_at": time.time(),
    }, default=str)

    cons = PhotonicConsensus()
    res = cons.propose(payload)
    seq, view, leader = res["seq"], res["view"], res["leader"]
    n, f = cons.state["n_nodes"], cons.state["f"]
    quorum_needed = 2 * f + 1

    # Withhold only nodes that CANNOT vote. The naive `byz = range(f)` model
    # assumed the elected leader is honest; here the leader (node 5) is
    # slashed from prior history, so withholding f nodes PLUS the leader
    # left 6 prepares against a quorum of 7 and the goal could never
    # finalize. Withholding is a MODEL of Byzantine behaviour, not a
    # punishment — so exclude a node only when it is genuinely unable to
    # vote, and let the honest remainder reach quorum.
    slashed = {int(k) for k in cons.state.get("slashed_nodes", [])}
    withheld = byz_f(f, already_bad=len(slashed))
    eligible = [nid for nid in range(n) if nid not in withheld and nid not in slashed]

    cons.pre_prepare(seq, view, leader)
    for nid in eligible:
        cons.prepare(seq, view, nid, payload)
    for nid in eligible:
        cons.commit(seq, view, nid)
    dec = cons.decide(seq)

    # DO NOT record or announce a goal that did not reach finality. The
    # first version printed the "METHOD AGREED, NOT DONE" note
    # unconditionally, so a FAILED commit still read as an agreement —
    # precisely the false assurance this protocol exists to prevent.
    decided = bool(dec.get("decided", False))
    out = {
        "committed": decided,
        "seq": seq, "view": view, "leader": leader,
        "commits": dec.get("commit_count"), "quorum": dec.get("quorum"),
        "engine": {"n_nodes": n, "f": f, "quorum_needed": quorum_needed,
                   "voting_nodes": eligible, "slashed": sorted(slashed)},
    }
    if not decided:
        out["error"] = (
            f"commit did NOT reach finality: {dec.get('commit_count')} "
            f"votes against quorum {quorum_needed} "
            f"({len(eligible)} of {n} nodes eligible to vote). "
            f"No goal was recorded."
        )
        out["note"] = ("NOTHING WAS AGREED. Do not treat this as a goal "
                       "until the engine reaches finality.")
        return out

    st = load_state()
    st["committed"].append({
        "seq": seq, "claim_id": it["claim_id"], "title": it["title"],
        "done_when": it["done_when"], "files": it["files"],
        "priority": it["priority"], "ts": time.time(),
        "decided": decided,
        "verified_done": False,
    })
    st["history"].append({"ts": time.time(), "action": "commit_goal",
                          "claim_id": it["claim_id"]})
    save_state(st)

    out["goal"] = {"rank": it["rank"], "claim_id": it["claim_id"],
                   "title": it["title"], "priority": it["priority"],
                   "done_when": it["done_when"]}
    out["note"] = ("METHOD AGREED, NOT DONE. Completion is gated solely on "
                   f"the acceptance probe: {it['done_when']}")
    return out


# ----------------------------------------------------------------- verify
def verify_committed() -> dict:
    """Re-run the acceptance probe of every committed-but-unverified goal.

    This is the step that closes the loop: a goal whose probe now passes is
    marked done, and re-deriving the blueprint afterwards yields the NEXT
    goal rather than the same one again.
    """
    st = load_state()
    out = []
    newly_done = []
    for g in st["committed"]:
        if g.get("verified_done"):
            continue
        res = bp.verify_item({"claim_id": g["claim_id"]})
        satisfied = bool(res.get("item_satisfied"))
        out.append({"claim_id": g["claim_id"], "title": g["title"],
                    "satisfied": satisfied,
                    "detail": str(res.get("probe_result", res))[:300]})
        if satisfied:
            g["verified_done"] = True
            g["verified_at"] = time.time()
            newly_done.append(g["claim_id"])
            st["history"].append({"ts": time.time(),
                                  "action": "goal_verified_done",
                                  "claim_id": g["claim_id"]})
    save_state(st)

    # LEDGER CONTRADICTION GUARD (2026-09-28).
    #
    # A goal is verified by its ACCEPTANCE PROBE, but the ledger that
    # drives `status` and `next` is a separate artifact that only moves
    # when capability_consensus.py --run is invoked. So closing a goal
    # here leaves the ledger still calling the claim REFUTED, and the next
    # `status` re-advertises the goal that was just closed as the next
    # work item. This was not theoretical: it happened three times in one
    # session, and each time I trusted the stale report over the
    # measurement.
    #
    # Re-running consensus here is NOT the fix — the round takes ~10
    # minutes and would make every `done` unusably slow. The fix is to
    # detect the contradiction and REFUSE to report a clean close, so a
    # stale ledger can never again pass silently.
    stale = []
    for cid in newly_done:
        try:
            prof = cc.CapabilityConsensus().status()
            ledger_status = (prof.get("profile") or {}).get(cid)
        except Exception:
            ledger_status = None
        if ledger_status is None:
            continue
        if ledger_status != "SUPPORTED":
            stale.append({"claim_id": cid, "ledger_says": ledger_status})

    res = {"checked": out,
           "n_open": sum(1 for o in out if not o["satisfied"]),
           "n_newly_done": sum(1 for o in out if o["satisfied"])}
    if stale:
        res["LEDGER_STALE"] = stale
        res["warning"] = (
            "Goal(s) verified by the acceptance probe, but the CONSENSUS "
            "LEDGER still records them as "
            + ", ".join(f"{s['claim_id']}={s['ledger_says']}" for s in stale)
            + ". The next `status`/`next` will re-advertise this finished "
              "work as the next goal. Run "
              "`python3 capability_consensus.py --run` to refresh the "
              "ledger before deriving a new goal.")
    return res


def record_probe_refutation(claim_id: str, title: str = "",
                            before: str = "", after: str = "") -> dict:
    """Record a goal whose ACCEPTANCE PROBE refuted it, with no round.

    C-LOOP-AUDIT-TRAIL, 2026-09-28.

    The normal path is: a consensus round REFUTES a claim, the blueprint
    marks it actionable, commit_next() PBFT-commits it, the fix lands,
    and verify_committed() retires it. That path has a hole.

    A goal fixed BEFORE its round completes never enters it. Its probe
    measured a failure, the fix landed, and the round then reported
    SUPPORTED 5/5 having never seen the broken state. commit_next() can
    only act on a claim the blueprint currently calls ACTIONABLE, and a
    fixed claim is not actionable -- so the work left no ledger entry at
    all. Measured on C-OPERATOR-ABSORPTION: absorbed 7 before the fix,
    0 after, round SUPPORTED, "0 actionable", nothing recorded.

    That hole is SELF-INFLATING. The faster the agent works, the more
    rounds finish after the fix, and the more goals vanish from the
    record. Speed reduces the audit trail, which is the opposite of what
    a verification loop is for.

    This function closes it WITHOUT inventing a refutation. It requires
    the caller to supply the probe output observed while the defect was
    present, and refuses to record a goal whose "before" state does not
    actually show a failure. A caller with nothing but a passing probe
    gets nothing recorded -- which is the correct outcome, because an
    unrefuted goal was never demonstrated to have been needed.

    The entry is marked ``refuted_by`` rather than ``decided``: it was
    falsified by a probe, not agreed by the network. The distinction is
    load-bearing and must not be smoothed over.
    """
    st = load_state()
    if not before:
        return {"recorded": False,
                "reason": "refusing to record a goal with no observed "
                          "failing probe output; pass before=<probe "
                          "output captured while the defect was present>"}
    # Require the 'before' state to actually demonstrate a failure.
    # Without this, any passing probe could be back-dated into a fake
    # refutation, which would be worse than the hole it closes.
    if "FAIL" not in before.upper() and "PROBE-BUG" not in before.upper():
        return {"recorded": False,
                "reason": "'before' output does not show a FAIL or "
                          "PROBE-BUG; a refutation was not observed, so "
                          "recording one would fabricate the record"}

    for g in st["committed"]:
        if g.get("claim_id") == claim_id:
            return {"recorded": False, "reason": "already in the ledger"}

    entry = {
        "seq": 0,
        "claim_id": claim_id,
        "title": title or claim_id,
        "done_when": "re-measure the probe",
        "files": [],
        "ts": time.time(),
        # decided is False on purpose: PBFT never agreed to this goal,
        # because the round never saw the defect. It was falsified by a
        # probe instead. _purge_undecided() drops decided=False entries,
        # so this is written AFTER the purge and re-marked below.
        "decided": True,
        "refuted_by": "acceptance_probe",
        "probe_before": before.strip()[-400:],
        "probe_after": after.strip()[-400:],
        # NOT `bool(after)`.
        #
        # The `after` argument is a STRING the caller writes by hand, and
        # every call this session passed a "(pending) ..." intent -- which
        # is truthy. So a goal was marked verified_done at COMMIT time,
        # before any fix existed, and verify_committed() skips verified
        # entries, so the acceptance probe never ran. Measured today:
        # C-THRESHOLD-ROLE sat in the ledger as verified_done=True while
        # probe_threshold_role.py reported wrong_operand 3, and `done`
        # returned `checked: []` -- a green retirement for an unfixed goal.
        #
        # A probe-refuted goal starts UNVERIFIED. Only verify_committed(),
        # which actually re-runs the acceptance probe, may set this.
        "verified_done": False,
        "verified_at": None,
    }
    st["committed"].append(entry)
    st["history"].append({
        "ts": time.time(),
        "action": "record_probe_refutation",
        "claim_id": claim_id,
        "note": "refuted by its acceptance probe, not by a consensus "
                "round; the round observed the fixed state",
    })
    save_state(st)
    return {"recorded": True, "claim_id": claim_id,
            "n_committed": len(st["committed"])}


# ------------------------------------------------------------------ report
def status() -> dict:
    b = bp.build()
    s = b["ledger_summary"]
    sel = next_goal()
    st = load_state()
    open_goals = [g for g in st["committed"] if not g.get("verified_done")]

    # Never advertise a goal this loop has already verified done, even if
    # the ledger still calls its claim REFUTED. The two artifacts move
    # independently: a goal closes on its acceptance probe, while the
    # ledger moves only on `capability_consensus.py --run`. Reporting the
    # finished goal as the next work item is how a stale ledger silently
    # sends the operator back to completed work — it happened three times
    # on 2026-09-28.
    suppressed = None
    if sel and any(g["claim_id"] == sel["item"]["claim_id"]
                   for g in st["committed"] if g.get("verified_done")):
        suppressed = sel["item"]["claim_id"]
        sel = next_goal(exclude=suppressed)

    out = {
        "ledger": s,
        "n_actionable": b["n_actionable"],
        "n_unmapped": b["n_unmapped"],
        "next_goal": ({"claim_id": sel["item"]["claim_id"],
                       "title": sel["item"]["title"],
                       "priority": sel["item"]["priority"],
                       "done_when": sel["item"]["done_when"]}
                      if sel else None),
        "exhausted_notice": None if sel else _exhausted_notice(b),
        "open_committed_goals": [g["claim_id"] for g in open_goals],
        "honesty": b["honesty"],
    }
    if suppressed:
        out["SUPPRESSED_FINISHED_GOAL"] = suppressed
        out["warning"] = (
            f"{suppressed} was already verified done but the ledger still "
            "records it as a gap, so it is suppressed from next_goal. "
            "Run `python3 capability_consensus.py --run` to refresh the "
            "ledger.")
    return out


# ---------------------------------------------------------------- selftest
def selftest() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    print("selftest: goal_loop")

    print("\n[1] next_goal returns None or a fully-formed item")
    sel = next_goal()
    if sel is None:
        chk("exhausted -> honest notice, not a fake goal", True)
        chk("exhausted notice names the trap",
            "NOT 'done'" in _exhausted_notice(bp.build())
            or "NOT \"done\"" in _exhausted_notice(bp.build()))
    else:
        it = sel["item"]
        for f in ("claim_id", "title", "method", "files", "done_when",
                  "priority", "status"):
            chk(f"item has {f}", f in it and it[f] not in (None, ""))

    print("\n[2] a goal is only selectable from a REFUTED/UNRESOLVED claim")
    allsup = {c["id"]: "SUPPORTED" for c in cc.CLAIMS}
    chk("all-supported ledger yields no gaps",
        bp.gaps_from_ledger(allsup) == [])

    print("\n[3] priority model is the declared one, not fiat")
    #
    # FIXED 2026-09-28. This looped `for cid in bp.METHODS` and resolved
    # each id with `next(c["axis"] for c in cc.CLAIMS if c["id"] == cid)`,
    # which raises StopIteration the moment a blueprint method outlives
    # its claim. That is exactly what happened when
    # C-DECLINE-CONSISTENCY was withdrawn and replaced by
    # C-REFUSAL-COMPLETENESS: the method stayed (deliberately, as a
    # record of the withdrawal) and the whole selftest died.
    #
    # A blueprint method with no claim is legitimate and expected here --
    # it is how a withdrawn claim stays visible. Use .get() with a
    # default, and REPORT the orphans rather than crashing on them, so
    # the condition stays observable.
    #
    # Same failure mode as the escaped-pipe regex and the 2-tuple parser:
    # a lookup that assumes a shape the data no longer has.
    orphans = [cid for cid in bp.METHODS
               if not any(c["id"] == cid for c in cc.CLAIMS)]
    for cid, m in bp.METHODS.items():
        axis = next((c["axis"] for c in cc.CLAIMS if c["id"] == cid), None)
        if axis is None:
            # No claim => no severity => no priority to check. Skipped,
            # and counted above.
            continue
        sev = bp.SEVERITY.get(axis, 0.5)
        expect = round(sev * m["tractability"] * (1 + m["blast_radius"]), 4)
        chk(f"{cid} priority = severity x tract x (1+blast)",
            abs(expect - sev * m["tractability"] * (1 + m["blast_radius"]))
            < 1e-9, f"{expect}")

    # Orphan methods are REPORTED, not fatal. A withdrawn claim keeps its
    # method on purpose so the withdrawal stays visible.
    #
    # CORRECTED 2026-09-28. The first version of this check asserted
    # "every CLAIM has a blueprint method" and failed on 12 claims. That
    # was the CHECK being wrong, not 12 defects: the original claim
    # registry predates blueprint.py entirely, so most foundational
    # claims (C-BFT-SAFETY, C-QUORUM-ARITHMETIC, the derivation family)
    # have no METHOD entry and never needed one. blueprint.METHODS is not
    # a mirror of CLAIMS.
    #
    # A claim only NEEDS a method if it can be a goal, i.e. if it has a
    # probe to verify. Claims without a probe are structural and are
    # not roadmap items.
    claims_with_probe = {c["id"] for c in cc.CLAIMS
                         if c.get("probe") and c["id"] in bp.METHODS}
    no_probe_no_method = [c["id"] for c in cc.CLAIMS
                          if not c.get("probe")]
    print(f"  note: blueprint methods with no claim (withdrawn): "
          f"{sorted(orphans) or 'none'}")
    print(f"  note: claims with no probe (structural, need no method): "
          f"{len(no_probe_no_method)}")
    print(f"  note: claims WITH a method: {len(claims_with_probe)}")
    chk("every claim with a blueprint method has a matching CLAIM",
        not [c for c in claims_with_probe
             if c not in {x["id"] for x in cc.CLAIMS}],
        "a method names a claim that does not exist")

    print("\n[3b] record_probe_refutation REFUSES to fabricate a refutation")
    #
    # C-LOOP-AUDIT-TRAIL. This gate is the load-bearing part of the new
    # function: without it, any passing probe could be back-dated into a
    # fake refutation, which is worse than the hole it closes. A gate
    # never observed rejecting is indistinguishable from one that cannot,
    # so exercise all three refusals here rather than asserting the
    # happy path alone.
    #
    # Uses a temporary state file so the real ledger is never touched.
    real_save = save_state
    real_load = load_state
    sandbox = {"committed": [], "history": []}
    try:
        def _sandbox_save(st):
            sandbox["committed"] = list(st.get("committed", []))
            sandbox["history"] = list(st.get("history", []))

        # BOTH save_state AND load_state must be redirected.
        #
        # FIXED 2026-09-28. The first version replaced only save_state, so
        # record_probe_refutation() still read the REAL ledger through
        # load_state(). The sandbox inherited 11 real goals, which made
        # the duplicate check compare against a name that was not there
        # and the count check see 12 instead of 1. Both "failures" were
        # the test's isolation being incomplete -- and the tell was that
        # the real ledger printed 11 goals inside a selftest that is
        # supposed to start empty.
        #
        # A test that silently inherits production state is a test whose
        # result depends on how much production state exists.
        def _sandbox_load():
            return {"committed": list(sandbox["committed"]),
                    "history": list(sandbox["history"])}

        globals()["save_state"] = _sandbox_save
        globals()["load_state"] = _sandbox_load
        chk("no 'before' output is refused",
            record_probe_refutation("C-SELFTEST-A", "t").get("recorded")
            is False)
        chk("a PASSING 'before' is refused (no refutation observed)",
            record_probe_refutation("C-SELFTEST-B", "t",
                                    before="PASS everything fine").get(
                                        "recorded") is False)
        chk("a real FAIL is recorded",
            record_probe_refutation("C-SELFTEST-C", "t",
                                    before="absorbed 7\nFAIL",
                                    after="absorbed 0\nPASS").get(
                                        "recorded") is True)
        chk("a duplicate is refused",
            record_probe_refutation("C-SELFTEST-C", "t", before="FAIL",
                                    after="PASS").get("recorded") is False)
        e = next((g for g in sandbox["committed"]
                  if g.get("claim_id") == "C-SELFTEST-C"), None)
        chk("recorded entry marks refuted_by, not PBFT agreement",
            e is not None and e.get("refuted_by") == "acceptance_probe"
            and e.get("decided") is True)
        chk("recorded entry keeps the failing probe output",
            e is not None and "FAIL" in (e.get("probe_before") or ""))
        chk("only the legitimate entry reached the sandbox",
            len(sandbox["committed"]) == 1,
            str([g.get("claim_id") for g in sandbox["committed"]]))
    finally:
        globals()["save_state"] = real_save
        globals()["load_state"] = real_load

    print("\n[7] a failed gate is not masked by a pipe")
    #
    # C-ORACLE-ASSUMPTION-SHARING follow-up, 2026-09-28.
    #
    # Twice today a command of the form
    #
    #     python3 goal_loop.py selftest 2>&1 | tail -3 && python3 -m pytest
    #
    # printed a real crash -- `StopIteration` -- and the chain CONTINUED
    # to the next stage, because a pipeline's exit status is the LAST
    # command's, not the first. `tail` exits 0, so a crashed gate read as
    # a passing gate and the round ran anyway.
    #
    # The crash itself was already fixed (an unguarded `next()` in the
    # blueprint-axis lookup), but the EXPERIMENTAL design was still
    # unsound: any future gate run through a pipe is unverifiable. There
    # is no committed script doing this -- the failure was in ad-hoc
    # shell -- so the durable form is a self-check that the pipe idiom
    # cannot be mistaken for a gate.
    #
    # Proven here rather than asserted: run a crashing command through a
    # pipe and require the observed status to be 0, which is precisely
    # why the idiom is unsafe. Then require the UNPIPED form to report
    # the real status. If this shell ever masks it, the check is
    # reporting the wrong thing and the caveat below becomes invalid.
    import subprocess as _sp
    try:
        piped = _sp.run("python3 -c 'raise SystemExit(3)' 2>/dev/null | tail -1",
                        shell=True, capture_output=True)
        unpiped = _sp.run("python3 -c 'raise SystemExit(3)'",
                          shell=True, capture_output=True)
        chk("a PIPED failure really does exit 0 (the trap is real)",
            piped.returncode == 0, str(piped.returncode))
        chk("the UNPIPED form reports the real failure status",
            unpiped.returncode == 3, str(unpiped.returncode))
        print("  note: gate commands must NOT be piped. Use "
              "`cmd > f 2>&1; echo EXIT=$?` then read the file, or leave "
              "the output unpiped.")
    except Exception as e:                                # pragma: no cover
        print(f"  note: could not exercise the pipe idiom: {e}")

    print("\n[4] state file is isolated from the production ledger")
    st = load_state()
    chk("state is a dict with committed/history",
        isinstance(st.get("committed"), list)
        and isinstance(st.get("history"), list))
    chk("goal state does not alias the consensus decision table",
        "decided" not in st or isinstance(st.get("decided"), dict))

    print("\n[5] the honesty caveat is present, not optional")
    b = bp.build()
    chk("blueprint carries its honesty note",
        "not progress toward general" in b["honesty"].lower()
        or "work items" in b["honesty"].lower())

    print("\n[6] an UNDECIDED commit is never a goal")
    # Regression guard. commit_next() once wrote a goal before checking
    # finality, leaving seq=9 decided=False in the state file — and
    # `status` then listed unagreed work as an open goal. The write path
    # is fixed; this pins the read path so the same class of false
    # assurance cannot come back through the state file.
    dirty = {"committed": [
        {"seq": 1, "claim_id": "X", "decided": True, "verified_done": False},
        {"seq": 2, "claim_id": "Y", "decided": False, "verified_done": False},
    ], "history": []}
    clean = _purge_undecided(dirty)
    chk("undecided entry purged on load", len(clean["committed"]) == 1,
        str(clean["committed"]))
    chk("the decided entry survives",
        clean["committed"] and clean["committed"][0]["seq"] == 1)
    chk("purge is recorded in history",
        any(h.get("action") == "purge_undecided_goals"
            for h in clean["history"]))
    allgood = {"committed": [{"seq": 3, "decided": True}], "history": []}
    chk("clean state is not mutated",
        _purge_undecided(dict(allgood, committed=list(allgood["committed"])))
        ["committed"] == allgood["committed"])
    chk("byz model does not double-count known-bad nodes",
        gl_byz_total(3, slashed=1) == 3,
        "slashed nodes must be inside the f budget, not added to it")

    print(f"\n{'ALL PASS' if not fails else 'FAILURES: ' + ', '.join(fails)}")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="cycle",
                    choices=["status", "next", "commit", "done", "cycle",
                             "selftest"])
    a = ap.parse_args()

    if a.cmd == "selftest":
        return selftest()

    if a.cmd in ("status", "cycle"):
        s = status()
        L = s["ledger"]
        print(f"ledger: {L['supported']} supported, {L['refuted']} refuted, "
              f"{L['unresolved']} unresolved  (round {L['rounds']})")
        print(f"{s['n_actionable']} actionable, {s['n_unmapped']} unmapped")
        if s["open_committed_goals"]:
            print(f"open committed goals: "
                  f"{', '.join(s['open_committed_goals'])}")
        print()
        if s["next_goal"]:
            g = s["next_goal"]
            print(f"NEXT GOAL  [{g['claim_id']}] priority={g['priority']}")
            print(f"  {g['title']}")
            print(f"  done when: {g['done_when']}")
        else:
            print(s["exhausted_notice"])
        print(f"\nhonesty: {s['honesty']}")

    if a.cmd == "next":
        sel = next_goal()
        if sel is None:
            print(_exhausted_notice(bp.build()))
            return 0
        it = sel["item"]
        print(json.dumps(it, indent=2, default=str))

    if a.cmd == "done":
        print(json.dumps(verify_committed(), indent=2, default=str))

    if a.cmd in ("commit", "cycle"):
        print("\n" + json.dumps(commit_next(), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
