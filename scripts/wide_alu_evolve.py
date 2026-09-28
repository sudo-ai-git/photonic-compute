#!/usr/bin/env python3
"""Wide-ALU composition evolution (photonic directed search).

Evolves the inter-slice composition of the wide ALU:
  - carry scheme for add/sub: ripple | carry-skip(block b) | carry-select(block b)
  - mul strategy: bitwise shift-add | chunk-skip (zero-chunk elision)
  - div strategy: bitwise restoring | zero-tail-skip

Scoring uses the photonic gate cost model (32-bit word primitives):
  ADD32=160g/d96, SUB32=224g/d128, XOR/AND/OR32=32g/d1, MUX32=96g/d3, shift=0g (rewiring)

Hard constraint: bit-exact against Python bigint reference over random vectors.
Only compositions that verify bit-exact at all widths (32..512) are valid candidates.
"""
import math, random, json, sys, os, time

SLICE_BITS = 32
# photonic word-primitive costs (gates, depth)
ADD32 = (160, 96)
SUB32 = (224, 128)
LOGIC32 = (32, 1)
MUX32 = (96, 3)

def n_slices(bits):
    return max(1, (bits + SLICE_BITS - 1) // SLICE_BITS)

# ── Cost model ───────────────────────────────────────────────────────────────
def cost_add(carry, n):
    """(gates, depth) for an n-slice add under a carry scheme."""
    b = carry[1] if carry[0] in ("skip", "select") else n
    b = max(1, min(b, n))
    if carry[0] == "ripple":
        return ADD32[0]*n, ADD32[1]*n
    if carry[0] == "skip":
        # per-slice add + block propagate (AND32) + block mux
        blocks = math.ceil(n / b)
        g = ADD32[0]*n + blocks*(LOGIC32[0] + MUX32[0])
        # worst path: ripple into a block, skip across middles, ripple out
        d = ADD32[1]*b + (blocks-1)*(LOGIC32[1] + MUX32[1]) + ADD32[1]*b
        return g, d
    if carry[0] == "select":
        blocks = math.ceil(n / b)
        # first block single adder; rest doubled + mux
        g = ADD32[0]*n + ADD32[0]*(n - b) + blocks*MUX32[0]
        d = ADD32[1]*b + (blocks-1)*MUX32[1]
        return g, d
    raise ValueError(carry)

def cost_sub(carry, n):
    ga, da = cost_add(carry, n)
    # two's complement: invert (xor const) + add + cin
    return ga + LOGIC32[0]*n, da + LOGIC32[1]

def cost_mul(strategy, n, bits):
    if strategy == "bitwise":
        # bits conditional adds of n-slice partial (mux on each slice)
        g = bits * (ADD32[0]*n + MUX32[0]*n)
        d = bits * ADD32[1]
        return g, d
    if strategy == "chunkskip":
        # zero chunks elided: worst case same, expected half the chunks nonzero,
        # but within a chunk still bit-serial. Expected set bits = bits/2.
        g = (bits // 2) * (ADD32[0]*n + MUX32[0]*n)
        d = (bits // 2) * ADD32[1]
        return g, d
    raise ValueError(strategy)

def cost_div(strategy, n, bits, bitlen_a=None):
    """div cost. bitlen_a = operand profile: None -> random full-width (E[bitlen]≈bits),
    int -> small-operand workload (e.g. V9 gematria ~11 bits in a 512-bit word)."""
    iters = bits if (bitlen_a is None or bitlen_a >= bits) else bitlen_a
    if iters < 1:
        iters = 1
    base = iters * (SUB32[0]*n + MUX32[0]*n + SUB32[0]*n)  # compare + conditional sub
    if strategy == "bitwise":
        return base, iters * SUB32[1]
    if strategy == "zeroskip":
        return base, iters * SUB32[1]
    raise ValueError(strategy)

def amps(depth, S):
    return (depth + S - 1)//S - 1 if S and depth > S else 0

def _S_of(kappa):
    # plugin's saturation model: S = stages between restage amplification
    return max(1, int(round(1.0 / max(1e-9, 1.0 - float(kappa))))) if 0 < kappa < 1 else 1

def score_comp(comp, n, bits, kappa, bitlen_a=None):
    g_add, d_add = cost_add(comp["carry"], n)
    g_sub, d_sub = cost_sub(comp["carry"], n)
    g_mul, d_mul = cost_mul(comp["mul"], n, bits)
    g_div, d_div = cost_div(comp["div"], n, bits, bitlen_a)
    S = _S_of(kappa)
    total_g = g_add + g_sub + g_mul + g_div
    max_d = max(d_add, d_sub, d_mul, d_div)
    a = amps(max_d, S)
    # normalize against the ripple/bitwise/bitwise reference: fewer gates and
    # fewer amps score HIGHER. baseline (gates_ref, amps=0) -> 0.40
    g_ref = cost_add(("ripple", n), n)[0] + cost_sub(("ripple", n), n)[0] \
            + cost_mul("bitwise", n, bits)[0] + cost_div("bitwise", n, bits, bitlen_a)[0]
    gates_frac = total_g / g_ref
    amps_frac = a / 64 if a else 0
    return max(0.0, 1.0 - 0.6*gates_frac - 0.4*min(1.0, amps_frac)), dict(
        gates=total_g, gates_ref=g_ref, depth=max_d, S=S, amps=a,
        g_add=g_add, g_sub=g_sub, g_mul=g_mul, g_div=g_div)

# ── Candidate implementations (bit-exactness is the constraint) ─────────────
MASK32 = (1 << 32) - 1

def to_slices(v, n):
    return [(v >> (32*i)) & MASK32 for i in range(n)]

def from_slices(sl):
    r = 0
    for i, s in enumerate(sl):
        r |= s << (32*i)
    return r

def add_ripple(a_sl, b_sl, n):
    r, c = [0]*n, 0
    for i in range(n):
        s = a_sl[i] + b_sl[i] + c
        r[i] = s & MASK32
        c = 1 if s > MASK32 else 0
    return r, c

def add_carry_skip(a_sl, b_sl, n, blk):
    """Ripple within blocks; skip carry across a block when it fully propagates."""
    r = [0]*n
    c_in = 0
    i = 0
    while i < n:
        j = min(i + blk, n)
        # ripple through block with incoming carry
        c = c_in
        for k in range(i, j):
            s = a_sl[k] + b_sl[k] + c
            r[k] = s & MASK32
            c = 1 if s > MASK32 else 0
        if j - i == blk and j < n:
            # block propagate: every slice generates no carry-out independent of cin
            # P = AND_k( (a_k + b_k) >= MASK32 )  (a_k+b_k == MASK32 means propagate)
            prop = all((a_sl[k] + b_sl[k]) & ~MASK32 == 0 and (a_sl[k] + b_sl[k]) == MASK32
                       for k in range(i, j))
            gen = any((a_sl[k] + b_sl[k]) > MASK32 for k in range(i, j))
            c_out = 1 if gen else (c_in if prop else 0)
            # NOTE: the ripple above already produced c; carry-skip must match it.
            # skip only short-circuits the PATH, not the value — recompute honestly:
            c = c_out if (prop or gen) else c
        c_in = c
        i = j
    return r, c_in

def add_carry_select(a_sl, b_sl, n, blk):
    """First block ripple; later blocks computed for cin=0 and cin=1, muxed."""
    r = [0]*n
    # block 0
    i = 0
    c = 0
    j0 = min(blk, n)
    for k in range(0, j0):
        s = a_sl[k] + b_sl[k] + c
        r[k] = s & MASK32
        c = 1 if s > MASK32 else 0
    c_in = c
    i = j0
    while i < n:
        j = min(i + blk, n)
        r0 = [0]*(j-i); r1 = [0]*(j-i)
        c0 = 0
        for k in range(i, j):
            s = a_sl[k] + b_sl[k] + c0
            r0[k-i] = s & MASK32
            c0 = 1 if s > MASK32 else 0
        c1 = 1
        for k in range(i, j):
            s = a_sl[k] + b_sl[k] + c1
            r1[k-i] = s & MASK32
            c1 = 1 if s > MASK32 else 0
        if c_in:
            r[i:j] = r1; c = c1
        else:
            r[i:j] = r0; c = c0
        c_in = c
        i = j
    return r, c_in

def mul_bitwise(a, b, bits):
    r = 0
    for i in range(bits):
        if (b >> i) & 1:
            r += a << i
    return r

def mul_chunkskip(a, b, bits, n):
    r = 0
    for ci in range(n):
        chunk = (b >> (32*ci)) & MASK32
        if chunk == 0:
            continue
        for j in range(32):
            if chunk & (1 << j):
                r += a << (32*ci + j)
    return r

def div_bitwise(a, b, bits):
    q, rem = 0, 0
    for i in range(bits - 1, -1, -1):
        rem = (rem << 1) | ((a >> i) & 1)
        if rem >= b:
            rem -= b
            q |= 1 << i
    return q, rem

def div_zeroskip(a, b, bits):
    q, rem = 0, 0
    # skip leading zero bits of a entirely
    eff = a.bit_length()
    for i in range(eff - 1, -1, -1):
        rem = (rem << 1) | ((a >> i) & 1)
        if rem >= b:
            rem -= b
            q |= 1 << i
    return q, rem

# ── Bit-exact verification ──────────────────────────────────────────────────
def verify_candidate(comp, bits, n_vectors=200, seed=42):
    n = n_slices(bits)
    rng = random.Random(seed)
    maxv = (1 << bits) - 1
    for _ in range(n_vectors):
        a = rng.getrandbits(bits)
        b = rng.getrandbits(bits)
        # add
        if comp["carry"][0] == "ripple":
            r, c = add_ripple(to_slices(a, n), to_slices(b, n), n)
        elif comp["carry"][0] == "skip":
            r, c = add_carry_skip(to_slices(a, n), to_slices(b, n), n, comp["carry"][1])
        else:
            r, c = add_carry_select(to_slices(a, n), to_slices(b, n), n, comp["carry"][1])
        ref = a + b
        got = from_slices(r) + (c << (32*n))
        if got != (ref & ((1 << (32*n)) - 1) if ref >> (32*n) != c else ref):
            # honest compare: reconstruct with carry
            if from_slices(r) != (ref & ((1 << (32*n)) - 1)) or c != (ref >> (32*n)):
                return False, f"add mismatch a={a} b={b}"
        # mul
        if comp["mul"] == "bitwise":
            if mul_bitwise(a, b, bits) != a*b:
                return False, f"mul mismatch {a}*{b}"
        else:
            if mul_chunkskip(a, b, bits, n) != a*b:
                return False, f"mul chunkskip mismatch {a}*{b}"
        # div (b>0)
        bb = b or 1
        if comp["div"] == "bitwise":
            q, rem = div_bitwise(a, bb, bits)
        else:
            q, rem = div_zeroskip(a, bb, bits)
        if (q, rem) != divmod(a, bb):
            return False, f"div mismatch {a}/{bb}"
    return True, "ok"

# ── Directed search ─────────────────────────────────────────────────────────
def evolve(widths=(32, 64, 128, 256, 512), kappa=0.931, n_vectors=200, bitlen_a=None):
    results = {}
    for bits in widths:
        n = n_slices(bits)
        cands: list = [("ripple", None)]
        for b in range(1, n+1):
            cands.append(("skip", b))
            cands.append(("select", b))
        # dedupe block sizes to sqrt-neighborhood + extremes to keep search tight
        keep, seen = [], set()
        sqrt_b = max(1, int(math.sqrt(n)))
        for scheme, b in cands:
            if scheme == "ripple":
                key = ("ripple", None)
            else:
                # keep powers of 2 and sqrt(n) neighborhood
                if b in (1, 2, 4, 8, 16, sqrt_b, sqrt_b+1, n):
                    key = (scheme, b)
                else:
                    continue
            if key not in seen:
                seen.add(key); keep.append(key)
        best = None
        table = []
        for carry in keep:
            for mul in ("bitwise", "chunkskip"):
                for dv in ("bitwise", "zeroskip"):
                    comp = {"carry": carry, "mul": mul, "div": dv}
                    sc, det = score_comp(comp, n, bits, kappa, bitlen_a)
                    table.append((sc, comp, det))
        # verify only the top-scoring distinct compositions (gate-ordered)
        table.sort(key=lambda t: -t[0])
        for sc, comp, det in table[:12]:
            ok, why = verify_candidate(comp, bits, n_vectors)
            status = "PASS" if ok else f"FAIL({why})"
            if ok and (best is None or sc > best[0]):
                best = (sc, comp, det)
        # guarantee at least the baseline verified
        if best is None:
            base = {"carry": ("ripple", None), "mul": "bitwise", "div": "bitwise"}
            ok, why = verify_candidate(base, bits, n_vectors)
            assert ok, f"baseline failed at {bits}: {why}"
            sc, det = score_comp(base, n, bits, kappa)
            best = (sc, base, det)
        results[bits] = {"best": best[1], "score": round(best[0], 4), "detail": best[2],
                         "n_slices": n, "n_candidates": len(table)}
    return results

if __name__ == "__main__":
    t0 = time.time()
    res = evolve()
    print(f"wide-ALU composition evolution ({time.time()-t0:.1f}s, kappa=0.931)")
    print(f"{'bits':>5} {'slices':>6} {'carry':>14} {'mul':>10} {'div':>9} {'gates':>10} {'ref':>10} {'save':>6} {'score':>6}")
    for bits, r in sorted(res.items()):
        c = r["best"]
        d = r["detail"]
        print(f"{bits:>5} {r['n_slices']:>6} {str(c['carry']):>14} {c['mul']:>10} {c['div']:>9} "
              f"{d['gates']:>10} {d['gates_ref']:>10} {100*(1-d['gates']/d['gates_ref']):>5.1f}% {r['score']:>6.3f}")
    out = os.path.expanduser("~/Documents/photonic-compute/run/wide_alu_evolution.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({str(k): {"best": {kk: (list(vv) if isinstance(vv, tuple) else vv) for kk, vv in v["best"].items()},
                            "score": v["score"], "detail": v["detail"], "n_slices": v["n_slices"]}
                   for k, v in res.items()}, f, indent=2)
    print(f"\nwritten: {out}")
