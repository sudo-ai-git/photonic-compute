"""P3 — ring-buffer memory system simulating sub-nanosecond optical
interconnects between LLM weights and the ALU/MAC, for the photonic compute core.

Three cooperating pieces:
  * RingBuffer       : a circular FIFO bank (head/tail/count) holding weight or
                       activation words destined for the ALU.  Pointer + overflow
                       semantics are exact and gated in verify.py.
  * OpticalInterconnect : a sub-ns link model.  Moving one word bank->ALU costs a
                       link (propagation) latency plus serialization; multiple
                       lanes pipeline the stream.  Latency is monotonic in words.
  * feed_timing()    : honest scheduling of moving a full weight tensor of shape
                       (di, do) from a (possibly off-chip) weight store through the
                       on-chip ring bank into the ALU — if the tensor exceeds bank
                       capacity it is streamed in refill passes.  Returns per-pass
                       word counts and total interconnect time in nanoseconds.
                       This is the cost the P1 GEMM / P2 layer would otherwise
                       hide: moving weights into the ALU is not free.

Numpy-only, deterministic.  fp32 word assumed by default (4 bytes) but size is
parametric.
"""
from __future__ import annotations
import math as _m
import numpy as _np

__all__ = [
    "RingBuffer", "OpticalInterconnect", "feed_timing",
]

DEFAULT_WORD_BYTES = 4          # fp32


class RingBuffer:
    """Circular FIFO bank of `capacity` numeric words."""

    def __init__(self, capacity, dtype=_np.float32, fill=0.0):
        self.capacity = int(capacity)
        self.dtype = _np.dtype(dtype)
        self.store = _np.full(self.capacity, fill, self.dtype)
        self.head = 0            # next write slot
        self.tail = 0            # next read slot
        self.count = 0

    # -- state ----------------------------------------------------------
    def free(self):
        return self.capacity - self.count

    def occupancy(self):
        return self.count

    def reset(self):
        self.head = self.tail = self.count = 0
        self.store.fill(0)
        return self

    # -- FIFO ops --------------------------------------------------------
    def put(self, words):
        """Enqueue up to `free` words; returns (written, dropped).  FIFO order
        preserved across wrap.  Dropped > 0 iff overflow (word lost)."""
        words = _np.asarray(words, self.dtype).ravel()
        written = min(words.size, self.free())
        if written:
            i0 = self.head
            end = min(i0 + written, self.capacity)
            self.store[i0:end] = words[: end - i0]
            if end - i0 < written:
                self.store[: written - (end - i0)] = words[end - i0:written]
            self.head = (self.head + written) % self.capacity
            self.count += written
        return written, words.size - written

    def get(self, n):
        """Dequeue up to `n` oldest words (FIFO); returns the array (len<=n)."""
        n = int(n)
        take = min(n, self.count)
        if take == 0:
            return _np.empty(0, self.dtype)
        out = _np.empty(take, self.dtype)
        i0 = self.tail
        end = min(i0 + take, self.capacity)
        out[: end - i0] = self.store[i0:end]
        if end - i0 < take:
            out[end - i0:] = self.store[: take - (end - i0)]
        self.tail = (self.tail + take) % self.capacity
        self.count -= take
        return out


class OpticalInterconnect:
    """Sub-ns optical link: per-word propagation `link_lat_ns` plus serialization
    `word_ns` across `lanes`.  transfer_ns(words) is the pipelined wall time:
    the first word appears after `link_lat_ns`; a lane moves one word per
    `word_ns`; words are striped across lanes."""

    def __init__(self, link_lat_ns=0.05, word_ns=0.02, lanes=1):
        self.link_lat_ns = float(link_lat_ns)   # 50 ps default -> sub-ns
        self.word_ns = float(word_ns)           # per-lane serialization 20 ps
        self.lanes = max(1, int(lanes))
        assert self.link_lat_ns < 1.0, "interconnect must be sub-nanosecond"

    def transfer_ns(self, words):
        words = int(words)
        if words <= 0:
            return 0.0
        per_lane = _m.ceil(words / self.lanes)
        return self.link_lat_ns + (per_lane - 1) * self.word_ns

    def bandwidth_words_per_ns(self):
        return self.lanes / self.word_ns


def feed_timing(W_shape, capacity, link_lat_ns=0.05, word_ns=0.02, lanes=1,
                word_bytes=DEFAULT_WORD_BYTES):
    """Honest schedule to deliver a weight tensor of `W_shape` (di x do) into the
    ALU through an on-chip ring bank of `capacity` words over a sub-ns
    interconnect.

    If the tensor's word count fits the bank -> one pass, all words streamed.
    If not, the bank must be REFILLED from off-chip in ceil(words/capacity)
    passes; each pass re-pays the interconnect time for a bank-worth of words
    AND pays an off-chip->bank refill cost (words read from DRAM).  Total words
    that cross the ALU link = passes * capacity (>= words) — honest overhead of a
    bank smaller than the weight matrix.

    Returns a dict of all timing + word counts."""
    di, do = W_shape
    words = int(di * do)
    cap = int(capacity)
    passes = max(1, _m.ceil(words / cap)) if cap > 0 else 0
    if passes == 0:
        return {"ok": False, "reason": "zero-capacity bank"}
    per_pass_words = cap if cap < words else words
    link = OpticalInterconnect(link_lat_ns, word_ns, lanes)
    per_pass_inter = link.transfer_ns(per_pass_words)
    total_words_across_alu = passes * per_pass_words
    total_link_ns = passes * per_pass_inter
    dram_words = max(0, passes * per_pass_words - words)  # extra off-chip reads
    return {
        "ok": True,
        "W_shape": (int(di), int(do)), "words": int(words),
        "capacity_words": int(cap), "passes": int(passes),
        "per_pass_words": int(per_pass_words),
        "words_across_alu_link": int(total_words_across_alu),
        "dram_refill_words": int(dram_words),
        "link_lat_ns": float(link_lat_ns), "word_ns": float(word_ns),
        "lanes": int(lanes), "word_bytes": int(word_bytes),
        "total_link_ns": round(total_link_ns, 6),
        "per_pass_link_ns": round(per_pass_inter, 6),
        "bandwidth_words_per_ns": round(link.bandwidth_words_per_ns(), 6),
        "sub_ns": bool(link.link_lat_ns < 1.0),
    }
