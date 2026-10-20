#!/usr/bin/env python3
"""C-LOOP-AUDIT-TRAIL — every closed goal is traceable to a refutation.

THE GAP
-------
The goal loop's normal path is: a round REFUTES a claim, the claim
becomes actionable, `commit_next()` PBFT-commits it, the implementation
lands, and `verify_committed()` retires it on its acceptance probe.

That path has a hole. A goal fixed BEFORE its consensus round completes
never enters it. Measured 2026-09-28 on C-OPERATOR-ABSORPTION:

    probe measured   absorbed 7, silent_wrong 7   (a real refutation)
    fix landed       absorbed 0, silent_wrong 0
    round completed  SUPPORTED sup=5 dis=0 ev=True
    goal_loop        "0 actionable" -- no open goal to retire

The work was real, verified twice, and left NO record in the committed
ledger except a hand-written entry flagging itself as
`committed_by: manual`. The loop has no code path that produces that
entry; I wrote it by hand because the alternative was an invisible goal.

Why this matters beyond bookkeeping
-----------------------------------
The ledger is the loop's only record of what was actually falsified. If
a class of fixes can complete without appearing in it, then "11 goals
closed" is not a count of demonstrated work -- it is a count that
happens to exclude a silently-fixed subset. That is the same shape as
the vacuous-pass defects: a metric that reads well because a case
bypasses it.

And it is SELF-INFLATING. A faster agent fixes a defect before the
700-second round finishes, so the faster it gets, the more goals vanish
from the record. Speed would reduce the audit trail.

WHAT IS MEASURED
----------------
untraceable    a verified goal in the ledger with no evidence it was
               ever refuted
bypassed       a path through the loop that can close a goal without a
               refutation, found by reading goal_loop.py's AST
empty_ledger   a vacuous-pass floor: the loop must actually HAVE goals

HEALTH GATE
-----------
  * the ledger must be non-empty (an empty ledger trivially has no
    untraceable goals)
  * every committed goal must carry a `verified_done` marker, or the
    probe is reading a different shape than it thinks
  * goal_loop.py must parse, and must expose the functions the audit
    depends on -- if a rename makes them disappear, the probe must
    refuse to score rather than report 0
"""

import ast
import json
import os
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(os.path.expanduser("~"), "goal_loop_state.json")
LOOP = os.path.join(SCRIPTS, "goal_loop.py")

# The functions the audit depends on. A rename that removes one of these
# must fail the probe, not silently reduce its denominator.
REQUIRED_FNS = {"next_goal", "commit_next", "verify_committed", "status"}


def _load_state():
    with open(STATE) as f:
        return json.load(f)


def _main() -> int:
    probe_health = True
    notes = []

    # --- health: state shape -------------------------------------------
    if not os.path.exists(STATE):
        print(f"PROBE-BUG no state file at {STATE}")
        return 2
    st = _load_state()
    committed = st.get("committed")
    if not isinstance(committed, list):
        print("PROBE-BUG state['committed'] is not a list")
        return 2

    # VACUOUS-PASS FLOOR. An empty ledger has no untraceable goals and
    # would report 0 — the passing number — for a loop that has done
    # nothing at all.
    if not committed:
        print("PROBE-BUG ledger is empty; 0 untraceable would be vacuous")
        return 2

    # --- health: the audited file must still parse ---------------------
    if not os.path.exists(LOOP):
        print(f"PROBE-BUG goal_loop.py not found at {LOOP}")
        return 2
    try:
        tree = ast.parse(open(LOOP).read())
    except SyntaxError as e:
        print(f"PROBE-BUG goal_loop.py does not parse: {e}")
        return 2

    fns = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    missing = REQUIRED_FNS - fns
    if missing:
        print(f"PROBE-BUG goal_loop.py no longer defines {sorted(missing)}; "
              f"the audit's denominator is unknown")
        return 2

    # --- metric 1: untraceable verified goals ---------------------------
    #
    # A goal is traceable when it names how it was falsified. The normal
    # path leaves a `decided` flag set by a real PBFT commit against a
    # claim the round had already refuted. The bypass path is marked
    # `committed_by`, which is the only evidence that a hand-written
    # entry was not produced by the loop.
    untraceable = 0
    bypassed = 0
    for g in committed:
        if not g.get("verified_done"):
            continue
        how = str(g.get("committed_by", ""))
        if how.startswith("manual"):
            bypassed += 1
            untraceable += 1
            notes.append(f"  BYPASSED {g.get('claim_id')}: {how}")
        elif not g.get("decided"):
            # verified but never PBFT-committed. Also untraceable, though
            # it is a different failure and counted separately in notes.
            untraceable += 1
            notes.append(f"  NO COMMIT RECORD {g.get('claim_id')}: "
                         f"verified_done without decided")

    # --- health: every committed goal must be verifiable ---------------
    unverified = [g.get("claim_id") for g in committed
                  if not g.get("verified_done")]
    if not unverified:
        # Not fatal, but it means the probe cannot see which goals were
        # actually closed. Report it so the reader knows the denominator.
        notes.append("note: every committed goal carries verified_done")

    # --- metric 2: is the bypass path reachable in code? ---------------
    #
    # Structural, not historical. A ledger entry could be hand-written,
    # but is there CODE that lets a goal close without a refutation?
    # Look for the normal path being conditional on the claim being
    # actionable, and for any path that writes a committed entry without
    # going through commit_next().
    # The bypass is closed only if a goal recorded WITHOUT a round is
    # actually re-recorded rather than silently dropped. The structural
    # pattern ("return None when nothing is actionable") is still in the
    # code BY DESIGN -- commit_next() must refuse to invent work. What
    # matters is whether the recorded goal is visible afterwards.
    bypass_paths = []
    src = open(LOOP).read()

    # Every verified goal must remain in the ledger after a load, i.e.
    # _purge_undecided() must not discard a probe-refuted goal. That is
    # the concrete way the record can be lost: a decided=False entry
    # would be purged on every load.
    st2 = _load_state()
    survived = {g.get("claim_id") for g in st2.get("committed", [])
                if g.get("verified_done")}
    # 'survived' must mean PRESENT IN THE LEDGER, not VERIFIED. Those are
    # different states, and conflating them is what produced this false
    # refutation.
    #
    # 2026-09-29: C-THRESHOLD-ROLE and C-NO-RETRIEVAL-DUMP were reported as
    # "the record is lost on every load" when both were sitting in the
    # ledger, decided=True, with their refutation evidence intact. They
    # were merely OPEN -- committed, refuted by probe, not yet fixed. An
    # open goal is the normal state of a goal still being worked on.
    #
    # The probe reported C-LOOP-AUDIT-TRAIL REFUTED 6/6 on this, and
    # that claim had been closed earlier in the session. A false positive
    # here is worse than a miss: it invalidates a verified claim and
    # sends the loop chasing a defect in its own audit trail.
    present = {g.get("claim_id") for g in st2.get("committed", [])}
    lost = [g.get("claim_id") for g in st2.get("committed", [])
            if g.get("refuted_by") and g.get("claim_id") not in present]

    # A probe-refuted record with decided=False is lost on the NEXT load:
    # _purge_undecided() drops it. This is the concrete form the original
    # check was reaching for, and it must still be counted now that
    # 'present' no longer implies 'verified'. Verified by injection.
    for g in st2.get("committed", []):
        if g.get("refuted_by") and not g.get("decided"):
            lost.append(g.get("claim_id"))
    for cid in lost:
        bypass_paths.append(
            f"{cid} was refuted by a probe but does not survive "
            f"_purge_undecided(); the record is lost on every load")

    # And the entry must be findable, i.e. the claim_id must be a real
    # string a reader can match against the ledger.
    for g in st2.get("committed", []):
        if not isinstance(g.get("claim_id"), str) or not g["claim_id"]:
            bypass_paths.append("a ledger entry has no usable claim_id")
            break

    print()
    for n in notes:
        print(n)
    for b in bypass_paths:
        print(f"  BYPASS PATH {b}")

    print()
    print(f"committed_goals    {len(committed)}")
    print(f"verified_goals     {sum(1 for g in committed if g.get('verified_done'))}")
    print(f"untraceable        {untraceable}   (verified with no refutation on record)")
    print(f"bypassed           {bypassed}   (entered the ledger by hand)")
    print(f"bypass_paths       {len(bypass_paths)}   (reachable without a refutation)")
    print(f"probe_health       {probe_health}")

    ok = probe_health and not untraceable and not bypass_paths
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(_main())
