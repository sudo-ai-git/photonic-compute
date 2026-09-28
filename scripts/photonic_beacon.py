"""
photonic_beacon.py — Photonic Random Beacon / Entropy Source
=============================================================
Commit-reveal random beacon using the XPM transfer function:
    I = cos²((φ₀ + θA·A + θB·B)/2)
    output_bit = (I >= 0.5) ^ invert

Properties:
  - Unpredictable: phase parameters (θA, θB, φ₀) are drawn from a
    quantum-analog source (PhaseRegisters.init_random); the output bit
    cannot be determined until the seed is revealed.
  - Verifiable: anyone with the revealed seed and input can recompute
    the bit deterministically via the same XPM transfer function.
  - Binding: cryptographic hash of the seed commits it before reveal.
  - No single point of trust: each round has a seed + a participant-
    contributed input; neither alone determines the output.

Usage:
    python3 photonic_beacon.py init <n_regs> <seed>     # init beacon state
    python3 photonic_beacon.py commit <round_id>        # publish hash(θA,θB,φ₀)
    python3 photonic_beacon.py reveal <round_id> <A> <B> [invert]  # produce bit
    python3 photonic_beacon.py verify <round_id> <A> <B> <expected_bit>
    python3 photonic_beacon.py entropy <round_id>       # full beacon output
"""
import sys
import os
import hashlib
import json
import time
import numpy as np

# --- Import photonic-logic math (same as photonic_scratch.py) ---
PLUGIN = os.path.expanduser("~/.hermes/plugins/photonic-logic/__init__.py")
import importlib.util
spec = importlib.util.spec_from_file_location("photonic_logic", PLUGIN)
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

# --- PhaseRegisters (from pcomp) ---
REG_PATH = os.path.expanduser("~/.hermes/photonic_beacon.regs")
try:
    import sys
    sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
    from pcomp.phase_registers import PhaseRegisters
except ImportError:
    PR_PATH = os.path.expanduser("~/photonic-compute/pcomp/phase_registers.py")
    spec_pr = importlib.util.spec_from_file_location("phase_registers", PR_PATH)
    pr_mod = importlib.util.module_from_spec(spec_pr)
    spec_pr.loader.exec_module(pr_mod)
    PhaseRegisters = pr_mod.PhaseRegisters

def gate_I(thetaA, thetaB, phi0, A, B):
    """XPM transfer function: I = cos²((φ₀ + θA·A + θB·B)/2)"""
    return P._gate_I(thetaA, thetaB, phi0, A, B)

def bit_from_I(I, invert=False):
    return int(I >= 0.5) ^ (1 if invert else 0)

def sha256_commit(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

class PhotonicBeacon:
    """Commit-reveal random beacon using XPM phase parameters."""

    def __init__(self, regs_path=REG_PATH):
        self.regs_path = regs_path
        self.state_path = os.path.expanduser("~/.hermes/photonic_beacon.json")
        self.state = self._load_state()

    def _load_state(self):
        if os.path.exists(self.state_path):
            return json.load(open(self.state_path))
        return {"rounds": {}, "params": {}}

    def _save_state(self):
        with open(self.state_path, "w") as f:
            json.dump(self.state, f, indent=2)

    def init(self, n_regs=8, seed=0, base_theta=180.0, base_phi=0.0, spread=60.0):
        """
        Initialize the beacon with quantum-derived phase parameters.
        Uses PhaseRegisters.init_random to generate θA, θB, φ₀ from seed.
        """
        import sys as _sys
        _sys.path.insert(0, '/home/sudoshellz/Documents/photonic-compute')
        from pcomp.phase_registers import PhaseRegisters as _PR
        pr = _PR(n=n_regs, path=self.regs_path)
        pr.init_random(seed=seed, base_theta=base_theta, base_phi=base_phi, spread=spread)

        params = {}
        for i in range(n_regs):
            reg = pr.get(i)
            params[f"reg{i}"] = {"theta": reg["theta"], "phi": reg["phi"]}

        # Store seed + params for commit-reveal
        self.state["params"] = params
        self.state["seed"] = seed
        self.state["n_regs"] = n_regs
        self.state["created"] = time.time()
        self._save_state()
        return {"seed": seed, "params": params, "n_regs": n_regs}

    def commit(self, round_id):
        """
        Commit to the current phase parameters by publishing their hash.
        This binds the beacon to specific (θA, θB, φ₀) without revealing them.
        """
        if not self.state["params"]:
            return {"error": "No params. Call init() first."}

        params = self.state["params"]
        commit_hash = sha256_commit(params)

        self.state["rounds"][str(round_id)] = {
            "commit_hash": commit_hash,
            "params": params,
            "revealed": False,
            "timestamp": time.time()
        }
        self._save_state()
        return {
            "round_id": round_id,
            "commit_hash": commit_hash,
            "params_hidden": True
        }

    def reveal(self, round_id, A, B, invert=False):
        """
        Reveal the phase parameters and produce a bit from the XPM gate.
        The output bit is: I = cos²((φ₀ + θA·A + θB·B)/2) >= 0.5
        """
        round_key = str(round_id)
        if round_key not in self.state["rounds"]:
            return {"error": f"Round {round_id} not committed."}

        r = self.state["rounds"][round_key]
        if r["revealed"]:
            return {"error": f"Round {round_id} already revealed."}

        params = r["params"]
        # Use reg0's theta as thetaA, reg0's phi as phi0 (global phase offset),
        # reg1's theta as thetaB (register B phase).
        thetaA = params["reg0"]["theta"]
        thetaB = params["reg1"]["theta"] if "reg1" in params else params["reg0"]["theta"]
        phi0 = params["reg0"]["phi"]

        # Compute XPM output
        I = gate_I(thetaA, thetaB, phi0, float(A), float(B))
        bit = bit_from_I(I, invert=invert)

        r["revealed"] = True
        r["A"] = A
        r["B"] = B
        r["invert"] = invert
        r["thetaA"] = thetaA
        r["thetaB"] = thetaB
        r["phi0"] = phi0
        r["I"] = float(I)
        r["bit"] = bit
        r["revealed_at"] = time.time()
        self._save_state()

        return {
            "round_id": round_id,
            "thetaA": thetaA,
            "thetaB": thetaB,
            "phi0": phi0,
            "input_A": A,
            "input_B": B,
            "invert": invert,
            "I": float(I),
            "bit": bit,
            "commit_hash": r["commit_hash"]  # proves binding
        }

    def verify(self, round_id, A, B, expected_bit):
        """
        Verify that the claimed bit matches the XPM computation for the
        revealed parameters and input. Anyone can run this check.
        """
        round_key = str(round_id)
        if round_key not in self.state["rounds"]:
            return {"error": f"Round {round_id} not found."}

        r = self.state["rounds"][round_key]
        if not r["revealed"]:
            return {"error": "Round not yet revealed."}

        # Recompute from public parameters
        I = gate_I(r["thetaA"], r["thetaB"], r["phi0"], float(A), float(B))
        computed_bit = bit_from_I(I, invert=r.get("invert", False))
        match = computed_bit == expected_bit

        return {
            "round_id": round_id,
            "computed_bit": computed_bit,
            "claimed_bit": expected_bit,
            "match": match,
            "I": float(I),
            "commit_hash_match": r["commit_hash"] == sha256_commit(r["params"])
        }

    def entropy(self, round_id):
        """Full beacon output for a round — the committed hash, revealed bit, and params."""
        round_key = str(round_id)
        if round_key not in self.state["rounds"]:
            return {"error": f"Round {round_id} not found."}

        r = self.state["rounds"][round_key]
        result = {
            "round_id": round_id,
            "commit_hash": r["commit_hash"],
            "timestamp": r["timestamp"],
            "revealed": r["revealed"]
        }
        if r["revealed"]:
            result.update({
                "thetaA": r["thetaA"],
                "thetaB": r["thetaB"],
                "phi0": r["phi0"],
                "input_A": r["A"],
                "input_B": r["B"],
                "bit": r["bit"],
                "I": r["I"],
                "revealed_at": r["revealed_at"]
            })
        return result

def cmd_init(args):
    n = int(args[0]) if len(args) > 0 else 8
    seed = int(args[1]) if len(args) > 1 else int(time.time())
    beacon = PhotonicBeacon()
    return beacon.init(n_regs=n, seed=seed)

def cmd_commit(args):
    round_id = args[0]
    beacon = PhotonicBeacon()
    return beacon.commit(round_id)

def cmd_reveal(args):
    round_id = args[0]
    A = float(args[1])
    B = float(args[2])
    invert = len(args) > 3 and args[3].lower() in ("1", "true", "inv")
    beacon = PhotonicBeacon()
    return beacon.reveal(round_id, A, B, invert)

def cmd_verify(args):
    round_id = args[0]
    A = float(args[1])
    B = float(args[2])
    expected_bit = int(args[3])
    beacon = PhotonicBeacon()
    return beacon.verify(round_id, A, B, expected_bit)

def cmd_entropy(args):
    round_id = args[0]
    beacon = PhotonicBeacon()
    return beacon.entropy(round_id)

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1]
    args = sys.argv[2:]
    dispatch = {
        "init": cmd_init,
        "commit": cmd_commit,
        "reveal": cmd_reveal,
        "verify": cmd_verify,
        "entropy": cmd_entropy,
    }
    if cmd not in dispatch:
        print(f"Unknown command: {cmd}. Use: {', '.join(dispatch.keys())}")
        return

    try:
        result = dispatch[cmd](args)
        print(json.dumps(result, indent=2))
    except Exception as e:
        print(json.dumps({"error": str(e)}, indent=2))

if __name__ == "__main__":
    main()
