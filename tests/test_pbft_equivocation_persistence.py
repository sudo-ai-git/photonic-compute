"""Regression: PBFT equivocation must be detected ACROSS CLI invocations.

The defect (found 2026-09-27 while using photonic_consensus.py to audit my own
errors): prepare() guards double-signing by reading node.votes, but
_init_or_load_network() built a FRESH P2PGossipNetwork on every CLI call while
restoring only self.state["blocks"]. node.votes therefore started empty each
process, so the guard never fired.

Demonstrated before the fix: node 1 prepared HONEST, then FORGED, then THIRD
for the same (seq 0, view 0). All three were recorded as legitimate prepares
and slashed_nodes stayed [].

Each step below is a SEPARATE process invocation -- that is the whole point;
an in-process test would have passed against the broken code.
"""
import json
import os
import subprocess
import sys

SCRIPT = os.path.expanduser(
    "~/Documents/photonic-compute/scripts/photonic_consensus.py")
STATE = os.path.expanduser("~/.hermes/photonic_consensus.json")


def run(*args):
    r = subprocess.run([sys.executable, SCRIPT, *[str(a) for a in args]],
                       capture_output=True, text=True, timeout=120)
    return r.stdout.strip() or r.stderr.strip()


def jrun(*args):
    try:
        return json.loads(run(*args))
    except Exception:
        return {}


def state():
    """status() reports counts only; blocks/slash_evidence live in the ledger."""
    return json.load(open(STATE))


def setup():
    run("init", 4, 1, 20260927)
    run("propose", "HONEST")
    run("pre-prepare", 0, 0, 2)


def test_equivocation_across_processes_is_slashed():
    setup()
    # Process 1: honest vote, persisted.
    first = jrun("prepare", 0, 0, 1, "HONEST")
    assert "error" not in first, f"honest vote rejected: {first}"

    # Process 2 (fresh interpreter, fresh network): same node, same slot,
    # different value. This is textbook PBFT equivocation.
    second = jrun("prepare", 0, 0, 1, "FORGED")
    assert "error" in second and "quivocation" in str(second.get("error")), (
        f"equivocation NOT detected across processes: {second}"
    )

    st = state()
    assert 1 in st.get("slashed_nodes", []), (
        f"equivocating node not slashed: {st.get('slashed_nodes')}"
    )

    ev = st.get("slash_evidence") or []
    assert ev, "no slash evidence recorded"
    e = ev[0]
    assert e.get("condition") == "equivocation", e
    inner = e.get("evidence", {})
    assert inner.get("vote_1", {}).get("value") == "HONEST", inner
    assert inner.get("vote_2", {}).get("value") == "FORGED", inner


def test_slashed_node_cannot_vote_again():
    setup()
    run("prepare", 0, 0, 1, "HONEST")
    run("prepare", 0, 0, 1, "FORGED")
    third = jrun("prepare", 0, 0, 1, "THIRD")
    assert "error" in third and "slashed" in str(third.get("error")).lower(), (
        f"a slashed node was still allowed to vote: {third}"
    )


def test_honest_repeat_vote_is_not_equivocation():
    """Re-casting the SAME value is idempotent, not equivocation."""
    setup()
    run("prepare", 0, 0, 1, "HONEST")
    again = jrun("prepare", 0, 0, 1, "HONEST")
    assert "error" not in again, f"identical re-vote flagged: {again}"
    st = state()
    assert 1 not in st.get("slashed_nodes", []), "honest node was wrongly slashed"


def test_quorum_still_reachable():
    """The vote-ledger restore must not break normal finality."""
    setup()
    for node in (1, 2, 3):
        r = jrun("prepare", 0, 0, node, "HONEST")
        assert "error" not in r, f"node {node} blocked: {r}"
    st = state()
    prepares = st.get("blocks", {}).get("0", {}).get("prepares", [])
    assert len(prepares) == 3, f"expected 3 prepares, got {len(prepares)}"
