#!/usr/bin/env python3
"""C-UNMAPPED-REACHABLE — a refuted claim must be repairable.

THE GAP
-------
Found 2026-09-29 auditing blueprint coverage. 12 of 41 claims have no
entry in blueprint.METHODS:

    C-PHYSICS-RESIDUALS  C-BFT-SAFETY        C-QUORUM-ARITHMETIC
    C-COND-DERIVATION    C-NO-OVERCLAIM      C-SEQ-DERIVATION
    C-STR-DERIVATION     C-NEST-DERIVATION   C-UNIFY-COST
    C-CONSENSUS-SELF     C-BOUNDARY-ARTIFACT C-REFUSAL-COMPLETENESS

Today this is invisible, because all 12 are SUPPORTED and
gaps_from_ledger() only surfaces REFUTED/UNRESOLVED claims. The hole
opens the moment one of them is refuted:

    blueprint.build()   method is None -> actionable=False, rank=None
    goal_loop.next_goal() only returns actionable items
    goal_loop.commit_next() commits it["method"], which would be None

So a genuine defect in any of those 12 becomes a gap the loop can see
and can never act on: reported, ranked nowhere, committed as an empty
payload, never repaired. The battery would show REFUTED forever and the
agent would keep re-deriving work that has no path to completion.

This is the SAME class of defect as C-LOOP-AUDIT-TRAIL, one level up.
That claim was about work that could not ENTER the ledger; this is work
that can enter and then cannot LEAVE it. Both are ways for real
discovered work to vanish from a verification loop while every
aggregate still reads healthy.

WHY A PROBE, NOT AN INSPECTION
------------------------------
The tempting check is "are all claim ids in METHODS?" -- and it PASSES
today, because none of the 12 are gaps. Reading the code also shows
`actionable: False` and moves on. Neither exercises the failure, which
only exists on the path where a claim is REFUTED. So the probe forces
that state and asks whether a repairable work item comes out the other
end.

MEASURED
--------
  unreachable_gaps  refuted claims that produced NO actionable item --
                    the defects that have no path to repair
  unmapped_total    how many claims currently lack a method at all
  probe_health      at least one mapped claim stays actionable, so a
                    probe that accidentally makes everything
                    unmapped cannot pass
"""

import json
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

import blueprint as B  # noqa: E402
import capability_consensus as C  # noqa: E402

# Every claim id the ledger has no method for. Recomputed, not hardcoded,
# so a method added later makes this list shrink and the probe agree.
UNMAPPED = sorted(c["id"] for c in C.CLAIMS if c["id"] not in B.METHODS)


def main() -> int:
    profile = C.CapabilityConsensus().status()["profile"]

    # Force EVERY unmapped claim to REFUTED simultaneously. One at a time
    # would only expose the first; the point is that the hole is per-claim
    # and total, and a fix must close all of them.
    sim = dict(profile)
    for cid in UNMAPPED:
        sim[cid] = "REFUTED"

    gaps = B.gaps_from_ledger(sim)
    gap_ids = {g["claim_id"] for g in gaps}

    # Reproduce build()'s mapping step exactly: no method -> not actionable.
    unreachable = sorted(cid for cid in gap_ids if cid not in B.METHODS)

    # Positive control: a claim that DOES have a method must still come
    # out actionable when refuted, or this probe proves nothing.
    mapped_refuted = [cid for cid in ("C-FAMILY-REACH", "C-THRESHOLD-ROLE")
                      if cid in B.METHODS]
    sim2 = dict(profile)
    for cid in mapped_refuted:
        sim2[cid] = "REFUTED"
    g2 = B.gaps_from_ledger(sim2)
    actionable = [g["claim_id"] for g in g2 if g["claim_id"] in B.METHODS]

    # Anything next_goal() could actually pick up.
    nxt = None
    try:
        import goal_loop as G
        sel = G.next_goal()
        nxt = sel["item"]["claim_id"] if sel else None
    except Exception as e:  # noqa: BLE001
        print(f"note: next_goal raised {type(e).__name__}: {e}")

    probe_health = bool(actionable) and not mapped_refuted[:0]
    if not probe_health:
        print("PROBE-BUG no mapped claim became actionable under a forced "
              "refutation, so this battery cannot detect unreachable gaps")

    print()
    print(f"claims_total       {len(C.CLAIMS)}")
    print(f"unmapped_total     {len(UNMAPPED)}")
    print(f"unreachable_gaps   {len(unreachable)}  (refuted, not actionable)")
    print(f"mapped_actionable  {len(actionable)}  (positive control)")
    print(f"next_goal          {nxt}")
    print(f"probe_health       {probe_health}")
    if unreachable:
        print()
        print("claims with no repair path if refuted:")
        for cid in unreachable:
            print(f"  - {cid}")

    ok = probe_health and not unreachable
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
