#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 5 (2026-09-24).

Gen-1: carry x mul x div  -> ripple + chunkskip + zeroskip
Gen-2: strategies + profiles -> montgomery REDC dispatch
Gen-3: structure -> karatsuba, sliding-window, right-sizing
Gen-4: honest negatives (toom3<=512, even-mont, star) + barrett cache
Gen-5 attacks the leftovers:
  mul    : Karatsuba threshold sweep (t16/24/32/48/64 — gen-3 fixed t32
           without testing) + TOOM-3 at 1024b (new width profile)
  sqr    : DEDICATED SQUARING (doubling trick: n(n+1)/2 partial products vs
           n^2) vs generic mul(a,a) — powmod is ~50% squarings
  powmod : FIXED-BASE COMB (amortized table: g^(2^i) precomputed once,
           each powmod = popcount(e) muls) vs sliding-w5 — the crypto256
           workload repeats the generator base
  redc   : CIOS operand-scanning vs FIPS product-scanning inner-loop order

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g
  schoolbook mul(bits) = 4*bits^2   (popcount~bl/2 adds, elision mode)
  schoolbook sqr(bits) = 2*bits^2 + bits*SUB  (n(n+1)/2 PPs, doubles via shift)
  Karatsuba K(b,t) = 3*K(b/2,t) + 36*b
  Karatsuba-sqr S(b,t) = 3*S(b/2,t) + 36*b  (same combine, cheaper base)
  Toom-3 T(b) = 5*T(b/3) + 200*b
  REDC(n) = n*(32*256*n + 160*n)   (CIOS)
  REDC_FIPS(n) = n*(32*256*n + 96*n)  (product-scanning: MUX instead of ADD
               in the carry loop — modeled 160->96 per word)

Hard constraint: bit-exact vs Python bigint.
Profiles: full512, full1024 (NEW), v9, crypto256, fixedbase256 (NEW).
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

def cost_schoolbook_sqr(bits):
    # n(n-1)/2 cross-term ANDs (doubled via shift = free), n square terms
    # (a_i^2 = a_i, wiring). Accumulation ~ half of generic mul's.
    return 2 * bits * bits + LOGIC[0] * bits

def cost_karatsuba(bits, thresh=32):
    if bits <= thresh:
        return cost_schoolbook(bits)
    return 3 * cost_karatsuba(bits // 2, thresh) + 36 * bits

def cost_karatsuba_sqr(bits, thresh=32):
    if bits <= thresh:
        return cost_schoolbook_sqr(bits)
    return 3 * cost_karatsuba_sqr(bits // 2, thresh) + 36 * bits

def cost_toom3(bits, thresh=32, c_toom=200):
    if bits <= thresh:
        return cost_schoolbook(bits)
    b3 = bits // 3
    return 5 * cost_toom3(b3, thresh, c_toom) + c_toom * bits

def cost_redc(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)

def cost_redc_fips(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + MUX[0] * n)

# ── fixed-base comb cost ──
# table[i] = g^(2^i) mod m — build costs ONE MODULAR SQUARING per entry
# (bl_e squarings total), NOT per slice. Each powmod: popcount(e) muls + 2 converts.
def cost_powmod_comb(bl_e, pop_e, n, uses):
    table = cost_redc(n) * bl_e
    per_op = (max(1, pop_e)) * cost_redc(n) + 2 * cost_redc(n)
    return table / uses + per_op

def cost_powmod(kind, bl_e, pop_e, n, w=4, uses=1):
    R = cost_redc(n)
    if kind == "kary":
        ops = 2 + (2 ** (w - 1) - 1) + math.ceil(bl_e / w) * (w + 1)
    elif kind == "sliding":
        ops = 2 + bl_e + bl_e // (w + 1) + 2 ** (w - 1)
    elif kind == "sqmul":
        ops = 2 + bl_e + pop_e
    elif kind == "comb":
        return cost_powmod_comb(bl_e, pop_e, n, uses), None
    else:
        raise ValueError(kind)
    return ops * R, ops

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact reference implementations
# ════════════════════════════════════════════════════════════════════════════

def sqr_schoolbook(a, bits):
    """Dedicated squaring: cross terms doubled via shift, n square terms.
    Bit-exact vs a*a."""
    result = 0
    bl = a.bit_length()
    # cross terms i<j: 2 * a_i * a_j << (i+j)
    for i in range(bl):
        if not (a >> i) & 1:
            continue
        # square term (plain add — carries must propagate)
        result += 1 << (2 * i)
        # cross terms with higher bits, doubled via << 1 (free shift)
        for j in range(i + 1, bl):
            if (a >> j) & 1:
                result += 1 << (i + j + 1)
    return result

def karatsuba_sqr(a, thresh=32):
    if a < (1 << thresh) or a < 2:
        return sqr_schoolbook(a, a.bit_length()) if a >= 2 else a * a
    h = max(a.bit_length() // 2, 1)
    mask = (1 << h) - 1
    a_lo, a_hi = a & mask, a >> h
    z0 = karatsuba_sqr(a_lo, thresh)
    z2 = karatsuba_sqr(a_hi, thresh)
    # middle: (a_lo+a_hi)^2 - z0 - z2 = 2*a_lo*a_hi
    z1 = karatsuba_sqr(a_lo + a_hi, thresh) - z0 - z2
    return z0 + (z1 << h) + (z2 << (2 * h))

def toom3(a, b, thresh=32):
    """Toom-3 reference: split into 3 limbs, evaluate at 5 points,
    interpolate, recombine. Bit-exact."""
    if min(a.bit_length(), b.bit_length()) <= thresh or a < 2 or b < 2:
        return a * b
    # split point: third of the larger operand
    k = max(a.bit_length(), b.bit_length())
    h = max(k // 3, 1)
    mask = (1 << h) - 1
    a0, a1, a2 = a & mask, (a >> h) & mask, a >> (2 * h)
    b0, b1, b2 = b & mask, (b >> h) & mask, b >> (2 * h)
    # evaluate at points 0, 1, -1, 2, inf
    a_m1 = a0 - a1 + a2
    b_m1 = b0 - b1 + b2
    a_2 = a0 + 2 * a1 + 4 * a2
    b_2 = b0 + 2 * b1 + 4 * b2
    c0 = toom3(a0, b0, thresh)
    c1 = toom3(a0 + a1 + a2, b0 + b1 + b2, thresh)
    c_m1 = toom3(a_m1, b_m1, thresh)
    c2 = toom3(a_2, b_2, thresh)
    c4 = toom3(a2, b2, thresh)
    # interpolate (derived by hand 2026-09-24):
    # c(x) = r4 x^4 + r3 x^3 + r2 x^2 + r1 x + r0
    # Solve properly (derived by hand 2026-09-24):
    # c(0)=c0, c(1)=c1, c(-1)=c_m1, c(2)=c2, c(inf)=c4
    r0 = c0
    r4 = c4
    r2 = (c1 + c_m1) // 2 - c0 - c4
    r3 = (c2 + r0 - 2 * r2 - 14 * r4 - 2 * c1) // 6
    r1 = c1 - r0 - r2 - r3 - r4
    return r0 + (r1 << h) + (r2 << (2 * h)) + (r3 << (3 * h)) + (r4 << (4 * h))

def powmod_comb(base, exp, m, table=None):
    """Fixed-base comb: table[i] = base^(2^i) mod m, each powmod = popcount muls.
    Bit-exact."""
    if m == 1:
        return 0
    if exp == 0:
        return 1 % m
    if table is None:
        table = {0: base % m}
        for i in range(1, exp.bit_length()):
            table[i] = (table[i - 1] ** 2) % m
    r = 1
    for i in range(exp.bit_length()):
        if (exp >> i) & 1:
            r = (r * table[i]) % m
    return r

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ════════════════════════════════════════════════════════════════════════════

def verify_all(n_vectors=250, seed=20260925):
    rng = random.Random(seed)
    fails = []

    # 1. dedicated squaring vs bigint
    for bits in (8, 17, 32, 64, 128, 256, 512, 1024):
        for _ in range(25):
            a = rng.getrandbits(bits)
            if sqr_schoolbook(a, bits) != a * a:
                fails.append(("sqr-school", bits, a))
            if karatsuba_sqr(a, 32) != a * a:
                fails.append(("sqr-karat", bits, a))

    # 2. Toom-3 vs bigint (all widths incl. 1024)
    for bits in (33, 64, 128, 256, 512, 1024):
        for _ in range(20):
            a, b = rng.getrandbits(bits), rng.getrandbits(bits)
            if toom3(a, b, 32) != a * b:
                fails.append(("toom3", bits, a, b))
            # asymmetric
            a2, b2 = rng.getrandbits(bits), rng.getrandbits(bits // 3)
            if toom3(a2, b2, 32) != a2 * b2:
                fails.append(("toom3-asym", bits, a2, b2))

    # 3. fixed-base comb vs bigint
    for bits in (32, 256, 512):
        for _ in range(20):
            g = rng.getrandbits(bits)
            m = rng.choice([(1 << bits) - 59, 2**128 - 1, 97, 2701])
            e = rng.choice([37, rng.getrandbits(rng.randint(2, 64)), 2**64 + 7])
            if powmod_comb(g, e, m) != pow(g, e, m):
                fails.append(("comb", bits, g, e, m))

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

PROFILES = {
    "full512":     {"bits": 512,  "bl_m": 512,  "bl_e": 512,  "pop_e": 256, "uses": 1},
    "full1024":    {"bits": 1024, "bl_m": 1024, "bl_e": 1024, "pop_e": 512, "uses": 1},
    "v9":          {"bits": 512,  "bl_m": 11,   "bl_e": 11,   "pop_e": 5,   "uses": 13},
    "crypto256":   {"bits": 256,  "bl_m": 256,  "bl_e": 256,  "pop_e": 128, "uses": 1},
    "fixedbase256":{"bits": 256,  "bl_m": 256,  "bl_e": 256,  "pop_e": 128, "uses": 100},
}

def directed_search():
    results = {}

    # ── mul: karatsuba threshold sweep + toom-3 @ 1024 ──
    mul_table = {}
    for bits in (64, 128, 256, 512, 1024):
        row = {}
        for t in (16, 24, 32, 48, 64):
            row[f"karat_t{t}"] = cost_karatsuba(bits, t)
        if bits >= 512:
            for c in (150, 200, 260):
                row[f"toom3_c{c}"] = cost_toom3(bits, 32, c)
        best = min(row, key=row.get)
        mul_table[bits] = {"winner": best, "costs": row}
    results["mul"] = mul_table

    # ── sqr: dedicated vs generic mul (per width) ──
    sqr_table = {}
    for bits in (32, 64, 128, 256, 512, 1024):
        gen = cost_karatsuba(bits, 32)
        ded = cost_karatsuba_sqr(bits, 32)
        sqr_table[bits] = {"winner": "dedicated" if ded < gen else "generic",
                           "generic": gen, "dedicated": ded,
                           "save": 1 - ded / gen}
    results["sqr"] = sqr_table

    # ── powmod: sliding-w5 vs comb (per profile) ──
    pm_table = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        row = {
            "sliding_w5": cost_powmod("sliding", p["bl_e"], p["pop_e"], n, 5)[0],
            "comb": cost_powmod("comb", p["bl_e"], p["pop_e"], n, uses=p["uses"])[0],
        }
        best = min(row, key=row.get)
        pm_table[pname] = {"winner": best, "costs": row, "uses": p["uses"]}
    results["powmod"] = pm_table

    # ── redc: CIOS vs FIPS ──
    redc_table = {}
    for n in (1, 2, 4, 8, 16, 32):
        redc_table[n] = {"cios": cost_redc(n), "fips": cost_redc_fips(n),
                         "winner": "fips" if cost_redc_fips(n) < cost_redc(n) else "cios"}
    results["redc"] = redc_table

    return results

if __name__ == "__main__":
    print("=== GEN-5 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL BIT-EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-5 DIRECTED SEARCH ===")
    results = directed_search()

    print(f"\n--- mul: karatsuba threshold sweep + toom-3 ---")
    print(f"  {'bits':>8}  {'winner':>14}  {'best':>12}  {'karat_t32':>12}  save")
    for bits, row in results["mul"].items():
        best_name, best_cost = row["winner"], row["costs"][row["winner"]]
        t32 = row["costs"].get("karat_t32", best_cost)
        print(f"  {bits:>8}  {best_name:>14}  {best_cost:>12,}  {t32:>12,}  {100*(1-best_cost/t32):.1f}%")

    print(f"\n--- sqr: dedicated squaring vs generic mul ---")
    for bits, row in results["sqr"].items():
        print(f"  {bits:>8}  {row['winner']:>10}  generic={row['generic']:>12,}  dedicated={row['dedicated']:>12,}  save={100*row['save']:.1f}%")

    print(f"\n--- powmod: sliding-w5 vs fixed-base comb ---")
    for pname, row in results["powmod"].items():
        print(f"  {pname:<14} winner={row['winner']:>10}  sliding={row['costs']['sliding_w5']:>14,}  comb={row['costs']['comb']:>14,}  (uses={row['uses']})")

    print(f"\n--- redc: CIOS vs FIPS product-scanning ---")
    for n, row in results["redc"].items():
        print(f"  n={n:>2}  winner={row['winner']:>5}  cios={row['cios']:>14,}  fips={row['fips']:>14,}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen5.json"), "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen5.json')}")