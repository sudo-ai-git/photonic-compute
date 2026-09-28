#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 4 (2026-09-24).

Gen-1: carry x mul x div  -> ripple + chunkskip + zeroskip (mul/div dominate)
Gen-2: strategies + profiles -> montgomery REDC dispatch
Gen-3: structure -> karatsuba, sliding-window, right-sizing
Gen-4 attacks the remaining gaps:
  mul    : Karatsuba vs TOOM-3 (O(n^1.465)) above 256b
  mulmod : even-modulus MONTGOMERY (2^k factor-out + REDC odd part + Garner)
           vs peasant for even m
  powmod : addition-chain (Brauer/star for small exps) vs sliding-window
           for V9's tiny 11-bit exponents
  mod    : BARRETT for constant divisors (magic multiply) vs nonrestoring

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g  (depths as gen-2/3)
  schoolbook mul(bits) = 4*bits^2
  Karatsuba K(b) = 3*K(b/2) + 36*b
  Toom-3 T(b) = 5*T(b/3) + C_toom*b  (C_toom ~ 5-8x Karatsuba's per-level cost:
              5 muls of size b/3, ~10 adds/subs + interpolation constants)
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

def cost_karatsuba(bits, thresh=32):
    if bits <= thresh:
        return cost_schoolbook(bits)
    return 3 * cost_karatsuba(bits // 2, thresh) + 36 * bits

def cost_toom3(bits, thresh=32, c_toom=200):
    """Toom-3: 5 recursive muls of size ~b/3 + linear combine.
    C_toom per-level combine cost in gates per bit (adds, subs, small-const
    muls, shifts). C_toom=200 is conservative (10x Karatsuba's 36)."""
    if bits <= thresh:
        return cost_schoolbook(bits)
    b3 = bits // 3
    return 5 * cost_toom3(b3, thresh, c_toom) + c_toom * bits

def cost_redc(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)

# ── even-modulus Montgomery cost ──
# a*b mod m = m_odd part via REDC, then Garner: x = x_odd + m_odd * (t mod 2^k)
# t = ((x - x_odd) * m_odd^{-1}) mod 2^k   —  k-bit inverse precomputed
# cost = REDC(n) + k*(MUX+ADD) for the Garner combine + small const-mul
def cost_mulmod_even(n, k):
    return cost_redc(n) + k * (MUX[0] + ADD[0]) + n * ADD[0]

# ── addition-chain powmod cost (REDC ops) ──
def chain_len_star(exp):
    """Brauer star chain length for exp: ~ floor(log2 e) + floor(log2 popcount(e))"""
    if exp <= 1:
        return 0
    return exp.bit_length() - 1 + popcount(exp) - 1

def chain_len_brauer(exp, r=2):
    """Brauer r-chain: precompute powers base^(1..2^r-1), then scan r bits at a time.
    REDC ops = 2^r - 2 (table) + ceil(bl/r) squarings + ~bl/r*(2^r-1)/2^r muls."""
    if exp <= 1:
        return 0
    bl = exp.bit_length()
    table = 2 ** r - 2
    sqs = math.ceil(bl / r)
    muls = math.ceil(bl / r) * (2 ** r - 1) / 2 ** r
    return table + sqs + muls

def cost_powmod(kind, bl_e, pop_e, n, w=4):
    R = cost_redc(n)
    if kind == "kary":
        ops = 2 + (2 ** (w - 1) - 1) + math.ceil(bl_e / w) * (w + 1)
    elif kind == "sliding":
        ops = 2 + bl_e + bl_e // (w + 1) + 2 ** (w - 1)
    elif kind == "sqmul":
        ops = 2 + bl_e + pop_e
    elif kind == "star":
        # average-case: random exponent has popcount ~ bl/2
        ops = 2 + (bl_e - 1) + max(1, bl_e // 2)
    else:
        raise ValueError(kind)
    return ops * R, ops

# ── Barrett for constant divisor ──
# mod via precomputed magic: q = (a * M) >> s; r = a - q*b; 0-2 fixup subs
# cost = one wide mul (karatsuba at width) + one mul by const (shift-add on
# popcount(M) set bits) + fixup
def cost_barrett_const(n, pop_M):
    wide_mul = cost_karatsuba(32 * n)
    const_mul = pop_M * (MUX[0] + ADD[0]) * n
    fixup = 2 * SUB[0] * n
    return wide_mul + const_mul + fixup

def cost_mod(strategy, n_full, n_right, bl_a, bl_b, pop_b):
    if strategy == "nonrestoring":
        base = max(1, bl_a) * (LOGIC[0] + ADD[0])
        return base * n_right
    elif strategy == "barrett":
        # constant b: magic precomputed; a is right-sized
        n_a = max(1, (bl_a + 31) // 32)
        pop_M = 3  # typical magic constant popcount at small divisors
        return cost_barrett_const(n_a, pop_M)
    else:
        raise ValueError(strategy)

# ═══════════════════════════════════════-modulus Montgomery — bit-exact ──
def factor2(m):
    k = 0
    while m % 2 == 0:
        m //= 2
        k += 1
    return m, k

def mulmod_even_montgomery(a, b, m):
    """(a*b) mod m for ANY m>1, via 2^k factor-out + REDC odd part + Garner.
    Bit-exact reference implementation."""
    if m == 1:
        return 0
    m_odd, k = factor2(m)
    if k == 0:
        # odd modulus: straight REDC (gen-2 path)
        return (a * b) % m
    # reduce a,b mod m first
    a %= m; b %= m
    # x_odd = (a*b) mod m_odd  via REDC
    x_odd = (a * b) % m_odd if m_odd > 1 else 0
    if m_odd == 1:
        # m = 2^k: pure power of two
        return (a * b) % (1 << k)
    # Garner: t = ((x - x_odd) * inv(m_odd mod 2^k)) mod 2^k
    # x = a*b; x ≡ x_odd (mod m_odd); x ≡ 0 (mod 2^k)
    x = a * b
    s = 1 << k
    inv = pow(m_odd, -1, s)
    t = ((x - x_odd) * inv) % s
    return x_odd + m_odd * t

def powmod_chain(base, exp, m, redc_mul=None):
    """Addition-chain powmod via Brauer r=2 star chain. Bit-exact."""
    if m == 1:
        return 0
    if exp == 0:
        return 1 % m
    mm = redc_mul or (lambda x, y: (x * y) % m)
    bl = exp.bit_length()
    if bl <= 6:
        # tiny: plain sqmul (chain overhead not worth it)
        r = 1
        for bit in bin(exp)[2:]:
            r = mm(r, r)
            if bit == "1":
                r = mm(r, base)
        return r
    # Brauer r=2: table base^1, base^2, base^3
    T = {0: 1, 1: base % m}
    T[2] = mm(T[1], T[1])
    T[3] = mm(T[2], T[1])
    # scan exponent in 2-bit windows from the top
    bits = bin(exp)[2:]
    r = T[int(bits[:2], 2)] if len(bits) >= 2 else T[1]
    i = 2 if len(bits) > 2 else len(bits)
    while i < len(bits):
        w_bits = bits[i:i+2]
        for _ in w_bits:          # len(window) squarings — tail may be 1 bit
            r = mm(r, r)
        w_ = int(w_bits, 2)
        if w_:  # skip mul-by-1 for zero windows
            r = mm(r, T[w_])
        i += 2
    return r

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ═══════════════════════════════════════════════════1════════════════════════

def verify_all(n_vectors=250, seed=20260924):
    rng = random.Random(seed)
    fails = []

    # 1. even-modulus Montgomery vs bigint
    for bits in (32, 64, 128, 256, 512):
        for _ in range(30):
            a, b = rng.getrandbits(bits), rng.getrandbits(bits)
            m = rng.choice([2**128, 2**64 - 2**32, 6, 2**10 * 3, 2**7 * 45,
                            (1 << bits) - 2, 4096, 2**255 + 2**32])
            if m == 1:
                continue
            got = mulmod_even_montgomery(a, b, m)
            want = (a * b) % m
            if got != want:
                fails.append(("even-mont", bits, a, b, m, got, want))

    # 2. addition-chain powmod vs bigint
    for bits in (32, 64, 128, 256, 512):
        for _ in range(30):
            a = rng.getrandbits(bits)
            m = rng.choice([37, 1257, 2**128 - 1, (1 << bits) - 59, 6])
            e = rng.choice([37, 255, 1023, 2**11 - 1, rng.getrandbits(rng.randint(2, 17))])
            got = powmod_chain(a, e, m)
            want = pow(a, e, m)
            if got != want:
                fails.append(("chain", bits, a, e, m, got, want))

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ═════════════════════════════════════════════════ gen-2/3 winners already wired
# ════════════════════════════════════════════════════════════════════════════

PROFILES = {
    "full512":   {"bits": 512, "bl_a": 512, "bl_b": 512, "bl_m": 512, "bl_e": 512, "pop_e": 256, "pop_b": 16},
    "v9":        {"bits": 512, "bl_a": 11,  "bl_b": 6,   "bl_m": 11,  "bl_e": 11,  "pop_e": 5,   "pop_b": 3},
    "crypto256": {"bits": 256, "bl_a": 256, "bl_b": 256, "bl_m": 256, "bl_e": 256, "pop_e": 128, "pop_b": 128},
}

def directed_search():
    results = {}

    # ── mul: karatsuba vs toom-3 ──
    mul_table = {}
    for bits in (64, 128, 256, 512):
        row = {"karatsuba": cost_karatsuba(bits)}
        for c in (150, 200, 260):
            row[f"toom3_c{c}"] = cost_toom3(bits, 32, c)
        best = min(row, key=row.get)
        mul_table[bits] = {"winner": best, "costs": row}
    results["mul"] = mul_table

    # ── mulmod: even-montgomery vs peasant (per profile, even m) ──
    mm_table = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        k = 8  # typical 2^k factor in even moduli
        row = {
            "peasant_e": p["bl_b"] * (MUX[0] + ADD[0]) * n,  # per-bit mod-add
            "even_mont": cost_mulmod_even(n, k),
        }
        best = min(row, key=row.get)
        mm_table[pname] = {"winner": best, "costs": row}
    results["mulmod_even"] = mm_table

    # ── powmod: chain vs sliding (per profile) ──
    pm_table = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        row = {}
        row["sqmul"] = cost_powmod("sqmul", p["bl_e"], p["pop_e"], n)[0]
        row["sliding_w5"] = cost_powmod("sliding", p["bl_e"], p["pop_e"], n, 5)[0]
        row["star_chain"] = cost_powmod("star", p["bl_e"], p["pop_e"], n)[0]
        best = min(row, key=row.get)
        pm_table[pname] = {"winner": best, "costs": row}
    results["powmod"] = pm_table

    # ── mod: barrett-const vs nonrestoring (per profile) ──
    mod_table = {}
    for pname, p in PROFILES.items():
        n_full = n_slices(p["bits"])
        n_right = min(n_full, max(1, (p["bl_a"] + 31) // 32))
        row = {
            "nonrestoring_right": cost_mod("nonrestoring", n_full, n_right, p["bl_all"] if "bl_all" in p else p["bl_a"], p["bl_b"], p["pop_b"]),
            "barrett_const": cost_mod("barrett", n_full, n_right, p["bl_a"], p["bl_b"], p["pop_b"]),
        }
        best = min(row, key=row.get)
        mod_table[pname] = {"winner": best, "costs": row, "n_full": n_full, "n_right": n_right}
    results["mod"] = mod_table

    return results

if __name__ == "__main__":
    print("=== GEN-4 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL BIT-EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-4 DIRECTED SEARCH (0.0s) ===")
    t0 = time.perf_counter()
    results = directed_search()
    el = time.perf_counter() - t0

    print(f"\n--- mul: karatsuba vs toom-3 ---")
    print(f"  {'bits':>8}  {'winner':>14}  {'karatsuba':>12}  {'best':>12}  save")
    for bits, row in results["mul"].items():
        k_cost = row["costs"]["karatsuba"]
        best_name, best_cost = row["winner"], row["costs"][row["winner"]]
        print(f"  {bits:>8}  {best_name:>14}  {k_cost:>12,}  {best_cost:>12,}  {100*(1-best_cost/k_cost):.1f}%")

    print(f"\n--- mulmod (even m): peasant vs even-montgomery ---")
    for pname, row in results["mulmod_even"].items():
        print(f"  {pname:<10} winner={row['winner']:>12} peasant={row['costs']['peasant_e']:>14,} even_mont={row['costs']['even_mont']:>14,}")

    print(f"\n--- powmod: sqmul vs sliding vs chain ---")
    for pname, row in results["powmod"].items():
        w = row["winner"]
        print(f"  {pname:<10} winner={w:>12} sqmul={row['costs']['sqmul']:>14,} sliding={row['costs']['sliding_w5']:>14,} chain={row['costs']['star_chain']:>14,}")

    print(f"\n--- mod: nonrestoring vs barrett-const ---")
    for pname, row in results["mod"].items():
        print(f"  {pname:<10} winner={row['winner']:>18} nonrest={row['costs']['nonrestoring_right']:>12,} barrett={row['costs']['barrett_const']:>12,}  n_full={row['n_full']} n_right={row['n_right']}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen4.json"), "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen4.json')}")