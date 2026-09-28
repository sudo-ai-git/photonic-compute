#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 3 (2026-09-24).

Gen-1: carry x mul x div  -> ripple + chunkskip + zeroskip (mul/div dominate)
Gen-2: mul/div/mulmod/powmod strategies + profiles -> montgomery REDC dispatch
Gen-3 attacks structure:
  mul    : schoolbook vs KARATSUBA (threshold 32/64/128) — O(n^1.585) vs O(n^2)
  powmod : sqmul vs k-ary window (k=3/4/5) vs SLIDING WINDOW (w=4/5)
  mod    : nonrestoring vs barrett-const  x  full-width vs RIGHT-SIZED slices
           (operand-gated n' = ceil(bitlen/32) instead of the ALU's full n)

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g  (depths as gen-2)
  schoolbook mul(bits) = (bits/2)*(96+160)*(bits/32) = 4*bits^2
  Karatsuba K(b) = 3*K(b/2) + 36*b   (6 half/full add-subs per level)
  REDC(n) = n*(32*256*n + 160*n)     (CIOS word-serial, gen-2 model)

Hard constraint: bit-exact vs Python bigint. Profiles: full512, v9, crypto256.
"""
import math, random, json, os, time

ADD = (160, 96); SUB = (224, 128); LOGIC = (32, 1); MUX = (96, 3)

def n_slices(bits):
    return max(1, (bits + 31) // 32)

def popcount(x):
    return bin(x).count("1")

# ════════════════════════════════════════════════════════════════════════════
# Cost model
# ════════════════════════════════════════════════════════════════════════════

def cost_schoolbook(bits):
    return 4 * bits * bits

def cost_karatsuba(bits, thresh):
    if bits <= thresh:
        return cost_schoolbook(bits)
    return 3 * cost_karatsuba(bits // 2, thresh) + 36 * bits

def cost_redc(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)

def cost_powmod(kind, bl_e, pop_e, n, w=4):
    R = cost_redc(n)
    if kind == "kary":
        ops = 2 + (2 ** (w - 1) - 1) + math.ceil(bl_e / w) * (w + 1)
    elif kind == "sliding":
        # squarings = bl_e; muls ≈ bl_e/(w+1) + table 2^(w-1); +2 converts
        ops = 2 + bl_e + bl_e // (w + 1) + 2 ** (w - 1)
    elif kind == "sqmul":
        ops = 2 + bl_e + pop_e
    else:
        raise ValueError(kind)
    return ops * R, ops

def cost_mod(strategy, n_full, n_right, bl_a, bl_b, pop_b):
    """mod cost under (strategy, sizing). n_right = ceil(bl_a/32) capped by n_full."""
    if strategy == "nonrestoring":
        base = max(1, bl_a) * (LOGIC[0] + ADD[0])
        fix = MUX[0] + ADD[0]
        return base * n_right + fix * n_right
    if strategy == "barrett":
        # const modulus: M = 2^s//b + 1, s >= bl_a slice-aligned
        s = max(32, ((bl_a + 31) // 32) * 32)
        M = (1 << s) // (bl_b or 2) + 1
        g_am = (popcount(M) - 1) * ADD[0]          # a*M via constfold
        g_qb = (pop_b - 1) * ADD[0]                # q*b via constfold
        return (g_am + g_qb + SUB[0] + MUX[0] + ADD[0]) * n_right
    raise ValueError(strategy)

# ════════════════════════════════════════════════════════════════════════════
# Candidate implementations
# ════════════════════════════════════════════════════════════════════════════

def mul_schoolbook(a, b):
    """Shift-add over set bits of b (chunkskip semantics on ints)."""
    r = 0
    i = 0
    bb = b
    while bb:
        low = bb & -bb
        r += a << (low.bit_length() - 1)
        bb ^= low
    return r

def karatsuba(a, b, thresh=64):
    """Karatsuba with shift-add base case at <= thresh bits. Exact for nonneg."""
    if a < (1 << thresh) or b < (1 << thresh) or a < 2 or b < 2:
        return mul_schoolbook(a, b)
    h = max(a.bit_length(), b.bit_length()) // 2
    a_lo, a_hi = a & ((1 << h) - 1), a >> h
    b_lo, b_hi = b & ((1 << h) - 1), b >> h
    z0 = karatsuba(a_lo, b_lo, thresh)
    z2 = karatsuba(a_hi, b_hi, thresh)
    z1 = karatsuba(a_lo + a_hi, b_lo + b_hi, thresh) - z0 - z2
    return z0 + (z1 << h) + (z2 << (2 * h))

def make_barrett(b, s):
    M = (1 << s) // b + 1
    def mod(a):
        q = (a * M) >> s
        r = a - q * b
        if r < 0:
            r += b
        elif r >= b:
            r -= b
        return r
    return mod, M

def powmod_sliding(base, exp, m, w=4, redc_mul=None):
    """Sliding-window powmod. redc_mul(a,b) must compute (a*b)%m exactly."""
    if m == 1:
        return 0
    if exp == 0:
        return 1
    mm = redc_mul or (lambda x, y: (x * y) % m)
    # odd-multiples table: T[i] = base^i for odd i < 2^w
    T = {1: base % m}
    b2 = mm(T[1], T[1])
    for i in range(3, 1 << w, 2):
        T[i] = mm(T[i - 2], b2)
    r = 1
    i = exp.bit_length() - 1
    while i >= 0:
        if not (exp >> i) & 1:
            r = mm(r, r)
            i -= 1
            continue
        # longest window of length <= w ending at bit i with top bit 1
        l = min(w, i + 1)
        while not (exp >> (i - l + 1)) & 1:
            l -= 1
        # make the window value odd (bottom bit 1) by shrinking if needed
        while l > 1 and not (exp >> (i - l + 1)) & 1:
            l -= 1
        val = (exp >> (i - l + 1)) & ((1 << l) - 1)
        while val % 2 == 0 and l > 1:
            l -= 1
            val = (exp >> (i - l + 1)) & ((1 << l) - 1)
        for _ in range(l):
            r = mm(r, r)
        r = mm(r, T[val])
        i -= l
    return r

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ════════════════════════════════════════════════════════════════════════════

def verify_all(n_vectors=250, seed=20260924):
    rng = random.Random(seed)
    fails = []
    # Karatsuba vs bigint, all widths + edges
    for bits in (17, 33, 64, 65, 128, 256, 512):
        for th in (32, 64, 128):
            for _ in range(25):
                a, b = rng.getrandbits(bits), rng.getrandbits(bits)
                if karatsuba(a, b, th) != a * b:
                    fails.append(f"karatsuba@{bits}/t{th}")
                    break
            for a, b in ((0, 0), (0, 5), (1, 1), (1 << bits - 1, 1), (3, 3), ((1 << bits) - 1, (1 << bits) - 1)):
                if karatsuba(a, b, th) != a * b:
                    fails.append(f"karatsuba-edge@{bits}/t{th} {a} {b}")
    # asymmetric widths
    for _ in range(50):
        a, b = rng.getrandbits(500), rng.getrandbits(13)
        if karatsuba(a, b, 64) != a * b:
            fails.append("karatsuba-asym")
            break
    # sliding window vs pow, odd+even moduli, exponent edges
    for m in (37, 97, 2 ** 40, 36, 2, 3, (1 << 61) - 1, (1 << 128) - 159):
        for w in (4, 5):
            for e in (0, 1, 2, 3, (1 << 16) - 1, 2 ** 20, rng.getrandbits(64), rng.getrandbits(200)):
                for b in (0, 1, 2, m - 1, m, m + 1, rng.getrandbits(64)):
                    if powmod_sliding(b, e, m, w) != pow(b, e, m):
                        fails.append(f"sliding m={m} w={w} e={e} b={b}")
    # random sweep
    for _ in range(120):
        m = rng.getrandbits(rng.choice([8, 32, 128, 256])) or 2
        e, b = rng.getrandbits(100), rng.getrandbits(80)
        if powmod_sliding(b, e, m, 4) != pow(b, e, m):
            fails.append(f"sliding-rand m={m}")
    # barrett right-sized: constants incl. 37, 73, P256, even, huge
    P256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
    for b in (2, 3, 36, 37, 73, 97, 1000, 65537, 2 ** 300 + 45, P256):
        for s in (32, 64, 256, 512):
            modf, _ = make_barrett(b, s)
            for _ in range(40):
                a = rng.getrandbits(s)
                if modf(a) != a % b:
                    fails.append(f"barrett b={b.bit_length()}b s={s}")
                    break
    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

P256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
PROFILES = {
    "full512":  dict(bits=512, bl_a=512, bl_b=512, pop_b=256, bl_m=512, bl_e=512, pop_e=256),
    "v9":       dict(bits=512, bl_a=11,  bl_b=6,   pop_b=3,  bl_m=11,  bl_e=11,  pop_e=6),
    "crypto256":dict(bits=256, bl_a=256, bl_b=256, pop_b=128, bl_m=256, bl_e=256, pop_e=128),
}

def evaluate():
    results = {}
    # ── mul: schoolbook vs karatsuba thresholds ──
    mul_table = {}
    for bits in (32, 64, 128, 256, 512):
        row = {"schoolbook": cost_schoolbook(bits)}
        for th in (32, 64, 128):
            row[f"karatsuba_t{th}"] = cost_karatsuba(bits, th)
        best = min(row, key=row.get)
        mul_table[bits] = {"winner": best, "costs": row}
    results["mul"] = mul_table

    # ── powmod: sqmul vs kary vs sliding (per profile) ──
    pow_table = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        row = {"sqmul": cost_powmod("sqmul", p["bl_e"], p["pop_e"], n)[0]}
        for k in (3, 4, 5):
            row[f"kary_k{k}"] = cost_powmod("kary", p["bl_e"], p["pop_e"], n, k)[0]
        for w in (4, 5):
            row[f"sliding_w{w}"] = cost_powmod("sliding", p["bl_e"], p["pop_e"], n, w)[0]
        best = min(row, key=row.get)
        _, ops_best = cost_powmod("sqmul", p["bl_e"], p["pop_e"], n)
        pow_table[pname] = {"winner": best, "costs": row,
                            "redcs_sqmul": 2 + p["bl_e"] + p["pop_e"],
                            "redcs_winner": None}
        # count redcs of winner
        if best == "sqmul":
            pow_table[pname]["redcs_winner"] = 2 + p["bl_e"] + p["pop_e"]
        elif best.startswith("kary"):
            k = int(best[-1])
            pow_table[pname]["redcs_winner"] = 2 + (2**(k-1)-1) + math.ceil(p["bl_e"]/k)*(k+1)
        else:
            w = int(best[-1])
            pow_table[pname]["redcs_winner"] = 2 + p["bl_e"] + p["bl_e"]//(w+1) + 2**(w-1)
    results["powmod"] = pow_table

    # ── mod: strategy x sizing (per profile) ──
    mod_table = {}
    for pname, p in PROFILES.items():
        n_full = n_slices(p["bits"])
        n_right = min(n_full, max(1, (p["bl_a"] + 31) // 32))
        row = {}
        for strat in ("nonrestoring", "barrett"):
            row[f"{strat}_full"] = cost_mod(strat, n_full, n_full, p["bl_a"], p["bl_b"], p["pop_b"])
            row[f"{strat}_right"] = cost_mod(strat, n_full, n_right, p["bl_a"], p["bl_b"], p["pop_b"])
        best = min(row, key=row.get)
        mod_table[pname] = {"winner": best, "costs": row, "n_full": n_full, "n_right": n_right}
    results["mod"] = mod_table
    return results

if __name__ == "__main__":
    t0 = time.time()
    print("=== GEN-3 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}" + (f" -> {fails[:5]}" if fails else "  -> ALL BIT-EXACT"))
    if fails:
        raise SystemExit(1)

    res = evaluate()
    print(f"\n=== GEN-3 DIRECTED SEARCH ({time.time()-t0:.1f}s) ===")

    print("\n--- mul: schoolbook vs karatsuba ---")
    print(f"  {'bits':>5} {'winner':>14} {'schoolbook':>12} {'best':>10} {'save':>6}")
    for bits, r in sorted(res["mul"].items()):
        c = r["costs"]
        print(f"  {bits:>5} {r['winner']:>14} {c['schoolbook']:>12,} {c[r['winner']]:>10,} "
              f"{100*(1-c[r['winner']]/c['schoolbook']):>5.1f}%")
    # threshold verdict at each width
    for bits in (128, 256, 512):
        c = res["mul"][bits]["costs"]
        print(f"    {bits}b: t32={c['karatsuba_t32']:,} t64={c['karatsuba_t64']:,} t128={c['karatsuba_t128']:,}")

    print("\n--- powmod (REDC ops, lower better) ---")
    for pname, r in res["powmod"].items():
        c = r["costs"]
        print(f"  {pname:10s} winner={r['winner']:>11s} sqmul={r['redcs_sqmul']:>4d} redcs -> "
              f"{r['redcs_winner']:>4d} ({100*(1-r['redcs_winner']/r['redcs_sqmul']):.0f}% fewer)")
        print(f"             costs: " + " ".join(f"{k}={v:,}" for k, v in sorted(c.items())))

    print("\n--- mod: strategy x sizing ---")
    for pname, r in res["mod"].items():
        c = r["costs"]
        print(f"  {pname:10s} n_full={r['n_full']:>2d} n_right={r['n_right']:>2d} winner={r['winner']:>18s} "
              f"best={c[r['winner']]:>8,}g (full nonrestoring={c['nonrestoring_full']:,}g, "
              f"save {100*(1-c[r['winner']]/c['nonrestoring_full']):.0f}%)")

    out = os.path.expanduser("~/Documents/photonic-compute/run/wide_alu_evolution_gen3.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({"generation": 3, "date": "2026-09-24", "bit_exact": True,
                   "results": res}, f, indent=2)
    print(f"\nwritten: {out}")
