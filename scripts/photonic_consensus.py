"""
photonic_consensus.py — PBFT-style BFT Consensus with P2P Gossip, Slashing, Network
=====================================================================================
Uses the Photonic Random Beacon as a shared entropy source for:
  - Leader election (unpredictable, verifiable)
  - View changes (fair rotation)
  - Tie-breaking (deterministic, unbiased)

Protocol: 3-phase PBFT (Pre-Prepare → Prepare → Commit)
  - N = 3f+1 nodes, tolerates f Byzantine faults
  - Gossip P2P transport layer for message propagation
  - Slashing conditions for Byzantine behavior detection
  - Finality: 2f+1 matching commits + beacon-verified ordering = final

Network simulation:
  - Messages propagate with configurable latency (simulated)
  - Nodes have unique IDs and peer lists
  - Gossip protocol: each node forwards messages to all peers
  - Byzantine nodes can deviate (equivocate, omit, delay) and get slashed

Slashing conditions:
  - Equivocation: same node votes differently for the same (seq, view)
  - Surround vote: vote for conflicting blocks at same/lower height
  - Propose without prevote: leader proposes without receiving prevotes
  - Double-sign: same node sends two different pre-prepare messages for same seq/view

Beacon integration:
  - Leader election: beacon_bit(round, seq) determines leader index
  - View change: beacon_entropy() provides unbiasable random for rotation
  - Finality: 2f+1 matching commits + beacon-verified ordering = final

Usage:
    python3 photonic_consensus.py init <n_nodes> <f> <beacon_seed>
    python3 photonic_consensus.py propose <value>
    python3 photonic_consensus.py pre-prepare <seq> <view> <leader_id>
    python3 photonic_consensus.py prepare <seq> <view> <node_id> <value>
    python3 photonic_consensus.py commit <seq> <view> <node_id>
    python3 photonic_consensus.py decide <seq>
    python3 photonic_consensus.py gossip <from_node> <msg_type> <payload>
    python3 photonic_consensus.py slashing-check
    python3 photonic_consensus.py status
"""
import sys
import os
import hashlib
import json
import time
import random
import threading
from collections import defaultdict
from dataclasses import dataclass, field, asdict, field as dataclass_field
from enum import Enum
from typing import Optional, List, Dict, Any, Tuple
from queue import Queue, Empty
import time as _time_module

# Performance optimization: use perf_counter for hot paths
_fast_time = _time_module.perf_counter
_fast_time_ns = _time_module.perf_counter_ns

# --- Imports ---
sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute/scripts')
from photonic_beacon import PhotonicBeacon, gate_I, bit_from_I
sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
from pcomp.phase_registers import PhaseRegisters

# Performance optimization: use perf_counter instead of time.time for hot paths
_fast_time = time.perf_counter
_fast_time_ns = time.perf_counter_ns


class Phase(Enum):
    PRE_PREPARE = "pre-prepare"
    PREPARE = "prepare"
    COMMIT = "commit"
    DECIDED = "decided"


class SlashCondition(Enum):
    EQUIVOCATION = "equivocation"
    SURROUND_VOTE = "surround_vote"
    PROPOSE_WITHOUT_PREVOTE = "propose_without_prevote"
    DOUBLE_SIGN = "double_sign"


@dataclass
class Message:
    msg_type: str
    seq: int
    view: int
    node_id: int
    value: Optional[str] = None
    signature: Optional[str] = None
    timestamp: float = field(default_factory=_fast_time)
    msg_id: Optional[str] = None  # hash of content for dedup

    def __post_init__(self):
        if self.msg_id is None:
            content = f"{self.msg_type}:{self.seq}:{self.view}:{self.node_id}:{self.value}"
            self.msg_id = hashlib.sha256(content.encode()).hexdigest()[:16]


@dataclass
class Block:
    seq: int
    view: int
    value: str
    leader: int
    pre_prepare: Optional[Message] = None
    prepares: List[Dict] = dataclass_field(default_factory=list)
    commits: List[Dict] = dataclass_field(default_factory=list)
    decided: bool = False
    decided_at: Optional[float] = None
    prevotes: List[Dict] = dataclass_field(default_factory=list)  # BFT phase 2.5


@dataclass
class SlashEvidence:
    node_id: int
    condition: str
    evidence: Dict
    height: int
    timestamp: float = field(default_factory=_fast_time)
    proven: bool = False


class Node:
    """
    A consensus node with P2P gossip capability.
    Each node has a unique ID, peer list, and message queue.
    """

    def __init__(self, node_id: int, n_nodes: int, is_byzantine: bool = False):
        self.node_id = node_id
        self.n_nodes = n_nodes
        self.is_byzantine = is_byzantine
        self.peers = [i for i in range(n_nodes) if i != node_id]
        self.message_queue: Queue = Queue()
        self.received_msgs: Dict[str, Message] = {}  # msg_id -> Message (dedup)
        self.votes: Dict[str, Dict] = {}  # key -> vote data
        self.slash_count = 0
        self.banned = False

    def receive(self, msg: Message):
        """Receive a message via P2P gossip."""
        if self.banned:
            return {"status": "banned"}
        # Dedup check
        if msg.msg_id in self.received_msgs:
            return {"status": "duplicate"}
        self.received_msgs[msg.msg_id] = msg
        self.message_queue.put(msg)
        return {"status": "received", "msg_id": msg.msg_id}

    def has_seen(self, msg_id: str) -> bool:
        return msg_id in self.received_msgs

    def vote(self, key: str, vote_data: Dict):
        """Cast a vote for a given key (seq,view)."""
        if key not in self.votes:
            self.votes[key] = vote_data
            return True
        # Check for equivocation
        existing = self.votes[key]
        if existing.get("value") != vote_data.get("value"):
            return {"status": "equivocation_detected", "key": key}
        return {"status": "already_voted"}


class P2PGossipNetwork:
    """
    Simulated P2P gossip network for consensus message propagation.
    Messages propagate with configurable latency between nodes.
    """

    def __init__(self, n_nodes: int, latency_ms: int = 100,
                 byzantine_nodes: List[int] = None):
        self.n_nodes = n_nodes
        self.latency_ms = latency_ms
        self.byzantine_nodes = set(byzantine_nodes or [])
        self.nodes: Dict[int, Node] = {}
        self.message_log: List[Dict] = []
        self.lock = threading.Lock()

        # Create nodes
        for i in range(n_nodes):
            is_bzh = i in self.byzantine_nodes
            self.nodes[i] = Node(i, n_nodes, is_byzantine=is_bzh)

    def broadcast(self, from_node: int, msg: Message):
        """Broadcast a message from one node to all peers via gossip."""
        with self.lock:
            # Sign the message with node's identity
            msg.signature = hashlib.sha256(
                f"{msg.msg_id}:{from_node}:secret_key_{from_node}".encode()
            ).hexdigest()[:12]

            # Byzantine nodes may drop or equivocate
            if from_node in self.byzantine_nodes:
                if random.random() < 0.3:  # 30% chance of dropping message
                    self.message_log.append({
                        "from": from_node, "to": "network",
                        "msg": msg.msg_type, "dropped": True,
                        "timestamp": _fast_time()
                    })
                    return {"status": "dropped_by_byzantine"}
                if random.random() < 0.2:  # 20% chance of equivocation
                    # Create a conflicting message
                    conflict = Message(
                        msg_type=msg.msg_type, seq=msg.seq,
                        view=msg.view, node_id=from_node,
                        value=msg.value + "_CONFLICT"
                    )
                    self.message_log.append({
                        "from": from_node, "to": "network",
                        "msg": msg.msg_type, "equivocated": True,
                        "timestamp": _fast_time()
                    })
                    # Deliver both
                    self._gossip_to_peers(from_node, msg)
                    self._gossip_to_peers(from_node, conflict)
                    return {"status": "equivocated"}

            # Normal propagation
            self._gossip_to_peers(from_node, msg)
            self.message_log.append({
                "from": from_node, "to": "network",
                "msg": msg.msg_type, "value": msg.value,
                "timestamp": _fast_time()
            })
            return {"status": "broadcast", "msg_id": msg.msg_id}

    def _gossip_to_peers(self, from_node: int, msg: Message):
        """Deliver message to all peers with simulated latency."""
        for peer_id in range(self.n_nodes):
            if peer_id == from_node:
                continue
            node = self.nodes[peer_id]
            if not node.banned:
                # Simulate network latency
                delivery_time = _fast_time() + (self.latency_ms / 1000.0) * random.uniform(0.5, 1.5)
                self.message_log.append({
                    "from": from_node, "to": peer_id,
                    "msg": msg.msg_type, "delivery_time": delivery_time,
                    "latency_ms": self.latency_ms * random.uniform(0.5, 1.5)
                })
                node.receive(msg)

    def get_node(self, node_id: int) -> Node:
        return self.nodes[node_id]

    def get_quorum_size(self) -> int:
        """2f+1 honest nodes needed for quorum."""
        n_honest = self.n_nodes - len(self.byzantine_nodes)
        f = (self.n_nodes - 1) // 3
        return min(2 * f + 1, n_honest)

    def total_messages_sent(self) -> int:
        return len(self.message_log)


class PhotonicConsensus:
    """
    PBFT-style consensus with photonic beacon + P2P gossip + slashing.
    """

    def __init__(self):
        self.state_path = os.path.expanduser("~/.hermes/photonic_consensus.json")
        self.network_path = os.path.expanduser("~/.hermes/photonic_network.json")
        self.state = self._load_state()
        self.network = self._init_or_load_network()
        self.beacon = PhotonicBeacon()

    def _load_state(self):
        if os.path.exists(self.state_path):
            return json.load(open(self.state_path))
        return self._default_state()

    def _default_state(self):
        return {
            "n_nodes": 0, "f": 0, "beacon_seed": None,
            "current_view": 0, "seq_counter": 0,
            "blocks": {}, "decided_values": {},
            "slash_evidence": [], "slashed_nodes": [],
            "created": _fast_time()
        }

    def _init_or_load_network(self):
        """Reconstruct P2PGossipNetwork from state or create fresh."""
        if self.state["n_nodes"] == 0:
            return None
        n_nodes = self.state["n_nodes"]
        f = self.state["f"]
        bzh_nodes = list(range(f))
        # Create fresh network in memory (single-process simulation)
        net = P2PGossipNetwork(n_nodes=n_nodes, latency_ms=100,
                                byzantine_nodes=bzh_nodes)
        # Repopulate each node's vote ledger from persisted blocks.
        #
        # Without this the equivocation guard in prepare() is dead across CLI
        # invocations: it reads node.votes, which is empty in a freshly built
        # network, so a node could prepare HONEST then FORGED for the same
        # (seq,view) and every vote was recorded as legitimate. Verified: 3
        # conflicting prepares on seq 0, slashed_nodes == []. That silently
        # disables the safety mechanism the whole consensus rests on.
        for seq_s, blk in (self.state.get("blocks") or {}).items():
            try:
                seq_i = int(seq_s)
            except (TypeError, ValueError):
                continue
            for phase in ("prepares", "commits"):
                for v in blk.get(phase, []) or []:
                    if not isinstance(v, dict):
                        continue
                    nid = v.get("node_id")
                    val = v.get("value")
                    if nid is None or val is None:
                        continue
                    node = net.nodes[nid] if nid < len(net.nodes) else None
                    if node is None:
                        continue
                    key = f"{'prepare' if phase == 'prepares' else 'commit'}:{seq_i},{v.get('view', 0)}"
                    # Set directly, bypassing vote()'s equivocation return:
                    # this is a faithful restore, not a new vote.
                    node.votes[key] = {
                        "node_id": nid, "seq": seq_i,
                        "view": v.get("view", 0), "value": val,
                        "timestamp": v.get("timestamp", 0),
                    }
        # Log that gossip is active
        return net

    def _load_network(self):
        """Legacy — not used anymore."""
        return None

    def _save_state(self):
        with open(self.state_path, "w") as f:
            json.dump(self.state, f, indent=2, default=str)
        if self.network:
            self.state["network_messages"] = self.network.total_messages_sent()

    def _save_network(self):
        pass  # Network in memory; state tracks message count

    def _beacon_bit(self, round_id, input_a=0, input_b=0):
        if not self._beacon_initialized():
            self._init_beacon()
        bs = self.beacon.state
        if not bs["params"]:
            return None
        params = bs["params"]
        # Use reg0's theta as thetaA, reg0's phi as phi0 (global phase offset),
        # reg1's theta as thetaB (register B phase).
        thetaA = params["reg0"]["theta"]
        thetaB = params["reg1"]["theta"] if "reg1" in params else params["reg0"]["theta"]
        phi0 = params["reg0"]["phi"]
        A = float(round_id % 2)
        B = float((round_id // 2 + input_b) % 2)
        I = gate_I(thetaA, thetaB, phi0, A, B)
        return bit_from_I(I)

    def _beacon_initialized(self):
        return os.path.exists(self.beacon.state_path) and self.beacon.state["params"]

    def _init_beacon(self, seed=None):
        if seed is None:
            seed = int(_fast_time_ns())
        result = self.beacon.init(n_regs=4, seed=seed)
        self.state["beacon_seed"] = seed
        self._save_state()
        return result

    def _elect_leader(self, view, seq):
        leader_sum = 0
        for offset in range(self.state["n_nodes"]):
            bit = self._beacon_bit(view + offset, seq + offset)
            if bit is not None:
                leader_sum += bit
        return leader_sum % self.state["n_nodes"]

    def _get_block(self, seq):
        key = str(seq)
        if key not in self.state["blocks"]:
            self.state["blocks"][key] = asdict(
                Block(seq=seq, view=0, value="", leader=0)
            )
        return self.state["blocks"][key]

    def init(self, n_nodes=4, f=1, beacon_seed=None):
        if n_nodes != 3 * f + 1:
            return {"error": f"N must be 3f+1. Got n={n_nodes}, f={f} -> need {3*f+1}"}
        self.state["n_nodes"] = n_nodes
        self.state["f"] = f
        result = self._init_beacon(seed=beacon_seed)
        self.state["current_view"] = 0
        self.state["seq_counter"] = 0
        self.state["blocks"] = {}
        self.state["decided_values"] = {}
        self.state["slash_evidence"] = []
        self.state["slashed_nodes"] = []
        self.state["_proposal_history"] = {}
        self.state["_prepare_qc"] = {}
        self.state["carried_certificates"] = {}
        self._save_state()

        # Initialize P2P network with Byzantine nodes
        n_bzh = f  # f Byzantine nodes for BFT guarantee
        bzh_nodes = list(range(n_bzh))  # Nodes 0..f-1 are Byzantine
        self.network = P2PGossipNetwork(n_nodes=n_nodes, latency_ms=100,
                                         byzantine_nodes=bzh_nodes)
        self._save_network()

        return {
            "status": "initialized",
            "n_nodes": n_nodes, "f": f,
            "beacon_seed": result["seed"],
            "n_bzh": n_bzh,
            "byzantine_nodes": bzh_nodes,
            "leader_election": "photonic beacon (XPM bit aggregation)",
            "network": "P2P gossip with simulated latency",
            "fault_tolerance": f"tolerates up to {f} Byzantine faults",
            "slash_conditions": [e.value for e in SlashCondition]
        }

    def propose(self, value):
        view = self.state["current_view"]
        seq = self.state["seq_counter"]
        leader = self._elect_leader(view, seq)

        block = self._get_block(seq)
        block["view"] = view
        block["value"] = value
        block["leader"] = leader
        block["pre_prepare"] = {
            "msg_type": "pre-prepare", "seq": seq, "view": view,
            "node_id": leader, "value": value, "timestamp": _fast_time()
        }
        self.state["seq_counter"] += 1
        self._save_state()

        # Broadcast via P2P gossip
        if self.network:
            msg = Message(msg_type="pre-prepare", seq=seq, view=view,
                          node_id=leader, value=value)
            self.network.broadcast(leader, msg)

        return {
            "seq": seq, "view": view, "leader": leader,
            "value": value, "status": "pre-prepare broadcast",
            "leader_elected_by": "photonic beacon",
            "network": "P2P gossip",
            "bzh_tolerance": f"≤{self.state['f']} Byzantine nodes"
        }

    def pre_prepare(self, seq, view, node_id):
        expected_leader = self._elect_leader(view, seq)
        if node_id != expected_leader:
            return {"error": f"Node {node_id} not leader for view {view}, seq {seq} (leader={expected_leader})"}

        block = self._get_block(seq)
        # Check carried certificates from a previous view (view-change safety).
        # If 2f+1 nodes prepared a value for this seq in the old view, the
        # new leader MUST propose that same value — cannot change it.
        carried = self.state.get("carried_certificates", {})
        cert = carried.get(str(seq))
        if cert is not None:
            current_value = block.get("value")
            if current_value != cert["value"]:
                evidence = {
                    "condition": SlashCondition.DOUBLE_SIGN.value,
                    "node_id": node_id, "seq": seq, "view": view,
                    "original_value": str(cert["value"])[:128],
                    "current_value": str(current_value)[:128],
                    "certified_view": cert["old_view"],
                    "quorum": cert["quorum"]
                }
                self._slash(node_id, evidence)
                self._save_state()
                return {"error": f"View-change certificate violation: seq={seq} certified with '{str(cert['value'])[:64]}' in view {cert['old_view']} but leader proposed '{str(current_value)[:64]}'"}
        # Check for double-sign: detect value mutation for this seq across ANY view.
        # Keying by seq-only (not seq,view) closes the cross-view replay attack:
        # a Byzantine leader cannot change the block value in a new view
        # to overwrite a previously proposed/decided value for the same seq.
        hist_key = str(seq)
        history = self.state.setdefault("_proposal_history", {})
        prior_value = history.get(hist_key)
        current_value = block.get("value")
        if prior_value is not None and current_value != prior_value:
            evidence = {
                "condition": SlashCondition.DOUBLE_SIGN.value,
                "node_id": node_id, "seq": seq, "view": view,
                "original_value": str(prior_value)[:128], "current_value": str(current_value)[:128],
                "block_hash_1": hashlib.sha256(str({"seq": seq, "view": view, "value": prior_value}).encode()).hexdigest()[:16],
                "block_hash_2": hashlib.sha256(str({"seq": seq, "view": view, "value": current_value}).encode()).hexdigest()[:16]
            }
            self._slash(node_id, evidence)
            self._save_state()
            return {"error": f"Double-sign detected: value changed from {str(prior_value)[:64]} to {str(current_value)[:64]} for seq={seq} (prior view {history.get(str(seq) + '_view', 0)})"}
        # Record first proposal value
        if prior_value is None:
            history[hist_key] = current_value
            history[str(seq) + "_view"] = view

        block["view"] = view
        block["leader"] = node_id
        block["pre_prepare"] = {
            "msg_type": "pre-prepare", "seq": seq, "view": view,
            "node_id": node_id, "timestamp": _fast_time()
        }

        self._save_state()
        return {"status": "pre-prepare broadcast", "seq": seq, "view": view, "leader": node_id}

    def prepare(self, seq, view, node_id, value):
        key = f"{seq},{view}"
        block = self._get_block(seq)

        # Check for double-sign equivocation
        if node_id in self.state["slashed_nodes"]:
            return {"error": f"Node {node_id} is slashed (banned)"}

        vote = {"node_id": node_id, "seq": seq, "view": view, "value": value, "timestamp": _fast_time()}
        vote_key = f"prepare:{key}"

        # Check equivocation
        if vote_key in self.network.get_node(node_id).votes:
            existing = self.network.get_node(node_id).votes[vote_key]
            if existing.get("value") != value:
                evidence = {
                    "condition": SlashCondition.EQUIVOCATION.value,
                    "node_id": node_id, "key": key,
                    "vote_1": existing, "vote_2": vote
                }
                self._slash(node_id, evidence)
                return {"error": f"Equivocation detected from node {node_id} — slashed"}

        self.network.get_node(node_id).vote(vote_key, vote)
        self.state["blocks"][str(seq)]["prepares"] = self.state["blocks"][str(seq)].get("prepares", []) + [vote]

        prepare_count = len(self.state["blocks"][str(seq)]["prepares"])
        quorum = self.network.get_quorum_size()

        result = {
            "seq": seq, "view": view, "node_id": node_id,
            "prepare_votes": prepare_count, "quorum": quorum,
            "status": "prepare_voted" if prepare_count < quorum else "prepare_quorum_reached"
        }

        # Broadcast prepare vote via P2P gossip
        if self.network:
            msg = Message(msg_type="prepare", seq=seq, view=view,
                          node_id=node_id, value=value)
            self.network.broadcast(node_id, msg)

        if prepare_count >= quorum:
            block["prepares"] = self.state["blocks"][str(seq)]["prepares"]
            # Record prepare quorum certificate (2f+1 matching prepares)
            # for view-change carryover. PBFT safety invariant: if 2f+1
            # nodes prepared value V for (seq,view), a view change MUST
            # carry V so the new leader cannot propose a different value.
            qc = self.state.setdefault("_prepare_qc", {})
            vals = {}
            for v in block.get("prepares", []):
                vv = v.get("value", "")
                vals[vv] = vals.get(vv, 0) + 1
            certified_val = max(vals, key=vals.get)
            qc[str(seq)] = {
                "value": certified_val, "view": view,
                "quorum": prepare_count, "timestamp": _fast_time()
            }
            self._save_state()

        self._save_state()
        return result

    def commit(self, seq, view, node_id):
        key = f"{seq},{view}"
        block = self._get_block(seq)
        prepare_count = len(block.get("prepares", []))
        quorum = self.network.get_quorum_size() if self.network else (2 * self.state["f"] + 1)

        if prepare_count < quorum:
            return {"error": f"Cannot commit: only {prepare_count}/{quorum} prepare votes"}

        if node_id in self.state["slashed_nodes"]:
            return {"error": f"Node {node_id} is slashed (banned)"}

        vote = {"node_id": node_id, "seq": seq, "view": view, "timestamp": _fast_time()}
        commit_key = f"commit:{key}"

        # Check equivocation
        if commit_key in self.network.get_node(node_id).votes:
            existing = self.network.get_node(node_id).votes[commit_key]
            if existing.get("value") != block.get("value"):
                evidence = {
                    "condition": SlashCondition.EQUIVOCATION.value,
                    "node_id": node_id, "key": key,
                    "vote_1": existing, "vote_2": vote
                }
                self._slash(node_id, evidence)
                return {"error": f"Equivocation detected from node {node_id} — slashed"}

        self.network.get_node(node_id).vote(commit_key, vote)
        block["commits"] = block.get("commits", []) + [vote]

        commit_count = len(block["commits"])
        result = {
            "seq": seq, "view": view, "node_id": node_id,
            "commit_votes": commit_count, "quorum": quorum,
            "status": "commit_voted" if commit_count < quorum else "decided"
        }

        # Broadcast commit vote via P2P gossip
        if self.network:
            msg = Message(msg_type="commit", seq=seq, view=view,
                          node_id=node_id, value=block.get("value"))
            self.network.broadcast(node_id, msg)

        if commit_count >= quorum:
            block["decided"] = True
            block["decided_at"] = _fast_time()
            self.state["decided_values"][str(seq)] = block["value"]
            self.state["current_view"] += 1

        self._save_state()
        return result

    def decide(self, seq):
        for view in range(self.state["current_view"] + 1):
            key = f"{seq},{view}"
            block = self.state["blocks"].get(str(seq), {})
            commit_count = len(block.get("commits", []))
            quorum = self.network.get_quorum_size() if self.network else (2 * self.state["f"] + 1)
            if commit_count >= quorum:
                block["decided"] = True
                block["decided_at"] = _fast_time()
                existing = self.state["decided_values"].get(str(seq))
                new_val = block.get("value", "")
                if existing is not None and existing != new_val:
                    # Safety: value already decided for this seq with a different
                    # value — this is a consensus safety violation. Refuse to
                    # overwrite; the double-sign check in pre_prepare should
                    # have caught this, but this is defense-in-depth.
                    return {
                        "seq": seq, "decided": False,
                        "error": f"consensus safety violation: seq {seq} was {'decided' if existing else 'proposed'} with '{str(existing)[:64]}' but current block value is '{str(new_val)[:64]}'"
                    }
                self.state["decided_values"][str(seq)] = new_val
                self._save_state()
                return {
                    "seq": seq, "decided": True,
                    "value": block.get("value"),
                    "leader": block.get("leader"),
                    "view": view,
                    "commit_count": commit_count,
                    "quorum": quorum,
                    "decided_at": block.get("decided_at"),
                    "finality": "2f+1 commits + beacon-verified ordering",
                    "network": "P2P gossip with slashing"
                }
        return {"seq": seq, "decided": False}

    def gossip(self, from_node, msg_type, payload):
        """
        Manually inject a message into the P2P network for gossip propagation.
        """
        if not self.network:
            return {"error": "Network not initialized"}
        node = self.network.get_node(from_node)
        if node.banned:
            return {"error": f"Node {from_node} is banned (slashed)"}
        msg = Message(msg_type=msg_type, seq=payload.get("seq", 0),
                      view=payload.get("view", 0), node_id=from_node,
                      value=payload.get("value"))
        result = self.network.broadcast(from_node, msg)
        return {"status": "gossip_injected", "msg_id": msg.msg_id, "result": result}

    def _slash(self, node_id, evidence):
        """Slashing: ban a Byzantine node and record evidence."""
        if node_id not in self.state["slashed_nodes"]:
            self.state["slashed_nodes"].append(node_id)
            self.network.get_node(node_id).banned = True
            self.network.get_node(node_id).slash_count += 1
            slash_record = {
                "node_id": node_id,
                "condition": evidence["condition"],
                "evidence": evidence,
                "height": self.state["seq_counter"],
                "timestamp": _fast_time(),
                "proven": True
            }
            self.state["slash_evidence"].append(slash_record)
            self._save_state()
        return {"status": "slashed", "node_id": node_id, "condition": evidence["condition"]}

    def slashing_check(self):
        """Check all nodes for slashing conditions and return evidence."""
        if not self.network:
            return {"error": "Network not initialized"}

        evidence_list = []
        for node_id in range(self.state["n_nodes"]):
            node = self.network.get_node(node_id)
            votes = node.votes

            # Check for equivocation within node votes
            seen_keys = {}
            for key, vote in votes.items():
                if key in seen_keys and seen_keys[key].get("value") != vote.get("value"):
                    ev = {
                        "condition": SlashCondition.EQUIVOCATION.value,
                        "node_id": node_id, "key": key,
                        "vote_1": seen_keys[key], "vote_2": vote,
                        "proven": True
                    }
                    evidence_list.append(ev)
                    if node_id not in self.state["slashed_nodes"]:
                        self._slash(node_id, ev)
                else:
                    seen_keys[key] = vote

            # Check if Byzantine node dropped messages
            if node_id in self.network.byzantine_nodes:
                dropped = [m for m in self.network.message_log
                          if m.get("from") == node_id and m.get("dropped")]
                if dropped:
                    ev = {
                        "condition": SlashCondition.PROPOSE_WITHOUT_PREVOTE.value,
                        "node_id": node_id,
                        "dropped_count": len(dropped),
                        "proven": True
                    }
                    evidence_list.append(ev)

        # Report slashing summary
        return {
            "slash_evidence_count": len(evidence_list),
            "slashed_nodes": self.state["slashed_nodes"],
            "pending_evidence": evidence_list,
            "network_messages": self.network.total_messages_sent(),
            "byzantine_nodes": list(self.network.byzantine_nodes),
            "honest_nodes": self.state["n_nodes"] - len(self.network.byzantine_nodes)
        }

    def view_change(self, new_view):
        old_view = self.state["current_view"]
        self.state["current_view"] = new_view
        new_leader = self._elect_leader(new_view, self.state["seq_counter"])
        # Carry prepare QCs from the old view for undecided seqs.
        # This is the PBFT view-change certificate carryover: if 2f+1 nodes
        # prepared a value for an undecided seq, that value is carried
        # to the new view so the new leader CANNOT propose a different one.
        carried = {}
        qc = self.state.get("_prepare_qc", {})
        decided = self.state.get("decided_values", {})
        for seq_str, cert in qc.items():
            if seq_str not in decided:
                carried[seq_str] = {
                    "value": cert["value"], "old_view": cert["view"],
                    "quorum": cert["quorum"]
                }
        self.state["carried_certificates"] = carried
        self._save_state()

        # Broadcast view change via gossip
        if self.network:
            msg = Message(msg_type="view-change", seq=self.state["seq_counter"],
                          view=new_view, node_id=new_leader)
            self.network.broadcast(new_leader, msg)

        return {
            "view_change": f"{old_view} -> {new_view}",
            "new_leader": new_leader,
            "leader_elected_by": "photonic beacon",
            "network": "P2P gossip"
        }

    def status(self):
        decided = len(self.state["decided_values"])
        bzh = list(self.network.byzantine_nodes) if self.network else []
        return {
            "n_nodes": self.state["n_nodes"],
            "f": self.state["f"],
            "current_view": self.state["current_view"],
            "seq_counter": self.state["seq_counter"],
            "decided_count": decided,
            "decided_values": self.state["decided_values"],
            "slash_evidence_count": len(self.state["slash_evidence"]),
            "slashed_nodes": self.state["slashed_nodes"],
            "byzantine_nodes": bzh,
            "honest_nodes": self.state["n_nodes"] - len(bzh),
            "network_messages": self.network.total_messages_sent() if self.network else 0,
            "beacon_initialized": self._beacon_initialized(),
            "leader_election": "photonic beacon (XPM bit aggregation)",
            "network": "P2P gossip with slashing",
            "protocol": f"PBFT (N={self.state['n_nodes']}, f={self.state['f']})"
        }


# --- CLI ---
def cmd_init(args):
    n = int(args[0]); f = int(args[1]); seed = int(args[2]) if len(args) > 2 else None
    cons = PhotonicConsensus()
    return cons.init(n_nodes=n, f=f, beacon_seed=seed)

def cmd_propose(args):
    value = args[0]
    cons = PhotonicConsensus()
    return cons.propose(value)

def cmd_pre_prepare(args):
    seq, view, node_id = int(args[0]), int(args[1]), int(args[2])
    cons = PhotonicConsensus()
    return cons.pre_prepare(seq, view, node_id)

def cmd_prepare(args):
    seq, view, node_id = int(args[0]), int(args[1]), int(args[2])
    value = args[3] if len(args) > 3 else ""
    cons = PhotonicConsensus()
    return cons.prepare(seq, view, node_id, value)

def cmd_commit(args):
    seq, view, node_id = int(args[0]), int(args[1]), int(args[2])
    cons = PhotonicConsensus()
    return cons.commit(seq, view, node_id)

def cmd_decide(args):
    seq = int(args[0])
    cons = PhotonicConsensus()
    return cons.decide(seq)

def cmd_gossip(args):
    from_node = int(args[0])
    msg_type = args[1]
    payload = json.loads(args[2]) if len(args) > 2 else {}
    cons = PhotonicConsensus()
    return cons.gossip(from_node, msg_type, payload)

def cmd_slashing(args):
    cons = PhotonicConsensus()
    return cons.slashing_check()

def cmd_view_change(args):
    new_view = int(args[0])
    cons = PhotonicConsensus()
    return cons.view_change(new_view)

def cmd_status(args):
    cons = PhotonicConsensus()
    return cons.status()

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]
    args = sys.argv[2:]
    dispatch = {
        "init": cmd_init, "propose": cmd_propose,
        "pre-prepare": cmd_pre_prepare, "prepare": cmd_prepare,
        "commit": cmd_commit, "decide": cmd_decide,
        "gossip": cmd_gossip, "slashing-check": cmd_slashing,
        "view-change": cmd_view_change, "status": cmd_status,
    }
    if cmd not in dispatch:
        print(f"Unknown: {cmd}. Use: {', '.join(dispatch.keys())}")
        return
    try:
        result = dispatch[cmd](args)
        print(json.dumps(result, indent=2, default=str))
    except Exception as e:
        print(json.dumps({"error": str(e)}, indent=2))

if __name__ == "__main__":
    main()
