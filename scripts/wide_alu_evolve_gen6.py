#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 6 (2026-09-24).

Gen-1: carry x mul x div -> ripple + chunkskip + zeroskip
Gen-2: strategies + profiles -> montgomery REDC dispatch
Gen-3: structure -> karatsuba, sliding-window, right-sizing
Gen-4: honest negatives + barrett cache
Gen-5: dedicated squaring + fixed-base comb (w=1) + t32 validated
Gen-6 attacks:
  comb   : window WIDTH w (2/3/4) — per-op muls bl/w vs popcount(e)~bl/2;
           break-even uses vs bigger table build
  powmod2: SHAMIR interleaved multi-exp (g^a * h^b) — shared squarings
           vs two separate powmods
  powmod : EVEN-modulus CRT (odd part via Montgomery + 2^k part + Garner
           once) vs peasant-chain — gen-4 rejected even-m mulmod Garner,
           but powmod's peasant chain is bl_e x bigger, combine amortizes
  sqr    : karatsuba-sqr threshold sweep (t16-64 — cheaper base case may
           shift the crossover)
  ladder : Montgomery ladder (constant-time) — security feature, expect
           cost reject
  redc   : lazy REDC (skip final subtract, s-padding) — expect reject

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g
  REDC(n) = n*(32*256*n + 160*n)   (CIOS op, used as the REDC-op unit R)

Hard constraint: bit-exact vs Python bigint.
Profiles: full512, v9, crypto256, fixedbase256 (uses=100), multiexp256 (NEW).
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

def cost_redc(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)

def cost_schoolbook(bits):
    return 4 * bits * bits

def cost_schoolbook_sqr(bits):
    return 2 * bits * bits + LOGIC[0] * bits

def cost_karatsuba(bits, thresh=32):
    if bits <= thresh:
        return cost_schoolbook(bits)
    return 3 * cost_karatsuba(bits // 2, thresh) + 36 * bits

def cost_karatsuba_sqr(bits, thresh=32):
    if bits <= thresh:
        return cost_schoolbook_sqr(bits)
    return 3 * cost_karatsuba_sqr(bits // 2, thresh) + 36 * bits

# ── comb width w ──
# w1: FULL table T[i] = g^(2^i) for every bit i — scan = popcount muls,
#     ZERO squarings. build = bl squarings.
# w>1: digit table T[i][d] = g^(d*2^(wi)) — scan needs (nd-1)*w inter-digit
#     squarings + ~nd muls. build = (nd-1)*w squarings + nd*(2^w - 1) muls.
#     (gen-6 correction: the first model omitted the scan squarings for w>1,
#      which made w4 look free per-op — it isn't.)
def cost_comb(bl_e, n, w, uses):
    R = cost_redc(n)
    if w == 1:
        build = bl_e * R
        per_op = (bl_e // 2) * R + 2 * R   # popcount ~ bl/2
    else:
        nd = max(1, math.ceil(bl_e / w))
        build = ((nd - 1) * w + nd * ((1 << w) - 1)) * R
        per_op = ((nd - 1) * w + nd * (1 - 2 ** -w)) * R + 2 * R
    return build / uses + per_op

# ── Shamir interleaved multi-exp (g^a * h^b) ──
# interleaved w=4: shared squarings (nd-1)*w ~ bl, muls ~ 2*nd*(1-2^-w) + 4 converts
# separate: 2 x sliding-w5 (bl + bl/6 + 16 + 2)
def cost_multiexp(bl_a, bl_b, n, w=4):
    R = cost_redc(n)
    bl = max(bl_a, bl_b)
    nd = max(1, math.ceil(bl / w))
    interleaved = (nd - 1) * w * R + 2 * nd * (1 - 2 ** -w) * R + 4 * R
    separate = 2 * (bl + bl // 6 + 16 + 2) * R
    return interleaved, separate

# ── even-modulus powmod CRT vs peasant chain ──
def cost_powmod_even(bl_m, bl_e, pop_e, n):
    R = cost_redc(n)
    # CRT: odd part = sliding-w5 powmod on m_odd (~same n) + 2^k part:
    # bl_e squarings mod 2^k (mask ops, LOGIC per slice) + Garner once
    k = 8  # modeled 2^k factor
    odd_part = (bl_e + bl_e // 6 + 16 + 2) * R
    pow2_part = bl_e * LOGIC[0] * n_slices(k)
    garner = k * (MUX[0] + ADD[0]) + n * ADD[0]
    crt = odd_part + pow2_part + garner
    # peasant chain: (bl_e + pop_e) mulmods, each bl_m*(MUX+ADD)*n
    peasant = (bl_e + pop_e) * bl_m * (MUX[0] + ADD[0]) * n
    return crt, peasant

# ── Montgomery ladder (constant-time) ──
def cost_ladder(bl_e, n):
    R = cost_redc(n)
    return (2 * bl_e + 2) * R

def cost_sliding(bl_e, n, w=5):
    R = cost_redc(n)
    return (2 + bl_e + bl_e // (w + 1) + 2 ** (w - 1)) * R

# ── lazy REDC ──
def cost_lazy_redc(n):
    saved = (LOGIC[0] + SUB[0]) * n          # skip final compare+sub
    padded = cost_redc(n + 1) - cost_redc(n) # s >= bl_m+2 needs +1 slice
    return saved, padded

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact references
# ════════════════════════════════════════════════════════════════════════════

def powmod_comb_w(base, exp, m, w=4):
    """Fixed-base comb with w-bit digits: T[i][d] = g^(d * 2^(i*w)).
    Per-op muls = #nonzero digits <= ceil(bl/w). Bit-exact."""
    if m == 1:
        return 0
    if exp == 0:
        return 1 % m
    g = base % m
    bl = exp.bit_length()
    nd = (bl + w - 1) // w
    B = [g]
    for _ in range(1, nd):
        x = B[-1]
        for _ in range(w):
            x = (x * x) % m
        B.append(x)
    T = []
    for i in range(nd):
        row = [1 % m]
        for d in range(1, 1 << w):
            row.append((row[-1] * B[i]) % m)
        T.append(row)
    r = 1
    for i in range(nd):
        d = (exp >> (i * w)) & ((1 << w) - 1)
        if d:
            r = (r * T[i][d]) % m
    return r

def powmod2_shamir(g, a, h, b, m, w=4):
    """Interleaved multi-exponentiation: g^a * h^b mod m with SHARED
    squarings. Small digit tables T_x[d] = x^d (d < 2^w); one squaring
    pass over max(bl_a, bl_b), both digit muls per position.
    Bit-exact."""
    if m == 1:
        return 0
    if a == 0 and b == 0:
        return 1 % m
    g, h = g % m, h % m
    bl = max(a.bit_length(), b.bit_length())
    nd = (bl + w - 1) // w

    # digit tables: T[d] = x^d mod m, d in 0..2^w-1 (2^w - 2 muls each)
    def build(x):
        T = [1 % m, x % m]
        for d in range(2, 1 << w):
            T.append((T[-1] * T[1]) % m)
        return T

    G, H = build(g), build(h)
    r = 1
    for i in range(nd - 1, -1, -1):
        if i != nd - 1:
            for _ in range(w):          # shared squarings — the whole point
                r = (r * r) % m
        da = (a >> (i * w)) & ((1 << w) - 1)
        db = (b >> (i * w)) & ((1 << w) - 1)
        if da:
            r = (r * G[da]) % m
        if db:
            r = (r * H[db]) % m
    return r

def factor2(m):
    k = 0
    while m % 2 == 0:
        m //= 2
        k += 1
    return m, k

def powmod_even_crt(g, e, m):
    """powmod for even m via CRT: odd part (any method) + 2^k part + Garner.
    Bit-exact."""
    if m == 1:
        return 0
    if e == 0:
        return 1 % m
    m_odd, k = factor2(m)
    if m_odd == 1:
        return pow(g, e, m)  # m = 2^k pure
    g = g % m
    x_odd = pow(g, e, m_odd)
    # g^e mod 2^k — handle even g: g = 2^t * g_odd
    s = 1 << k
    if g == 0:
        x2 = 0
    else:
        t = (g & -g).bit_length() - 1
        if t * e >= k:
            x2 = 0
        else:
            g_odd = g >> t
            inner = pow(g_odd, e, 1 << (k - t * e))
            x2 = (inner << (t * e)) & (s - 1)
    # Garner: x = x_odd + m_odd * ((x2 - x_odd) * inv(m_odd) mod 2^k)
    inv = pow(m_odd, -1, s)
    t_ = ((x2 - x_odd) * inv) % s
    return x_odd + m_odd * t_

def powmod_ladder(base, exp, m):
    """Montgomery ladder (constant-time structure). Bit-exact."""
    if m == 1:
        return 0
    if exp == 0:
        return 1 % m
    r0, r1 = 1 % m, base % m
    for bit in bin(exp)[2:]:
        if bit == "0":
            r1 = (r0 * r1) % m
            r0 = (r0 * r0) % m
        else:
            r0 = (r0 * r1) % m
            r1 = (r1 * r1) % m
    return r0

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ════════════════════════════════════════════════════════════════════════════

def verify_all(seed=20260926):
    rng = random.Random(seed)
    fails = []

    # 1. comb-w vs bigint (w=2,3,4; all widths)
    for bits in (32, 64, 256, 512):
        for _ in range(20):
            g = rng.getrandbits(bits)
            m = rng.choice([(1 << bits) - 59, 2**128 - 1, 97, 2701])
            e = rng.choice([37, rng.getrandbits(rng.randint(2, 64)),
                            2**64 + 7, rng.getrandbits(300)])
            want = pow(g, e, m)
            for w in (2, 3, 4):
                if powmod_comb_w(g, e, m, w) != want:
                    fails.append(("comb-w", w, bits, g, e, m))

    # 2. Shamir multi-exp vs bigint
    for bits in (32, 64, 256, 512):
        for _ in range(20):
            g, h = rng.getrandbits(bits), rng.getrandbits(bits)
            a = rng.getrandbits(rng.randint(1, 300))
            b = rng.getrandbits(rng.randint(1, 300))
            m = rng.choice([(1 << bits) - 59, 2**128 - 1, 97, 2701])
            want = (pow(g, a, m) * pow(h, b, m)) % m
            for w in (3, 4, 5):
                if powmod2_shamir(g, a, h, b, m, w) != want:
                    fails.append(("shamir", w, bits, g, a, h, b, m))
            # edge: zero exponents
            if powmod2_shamir(g, 0, h, b, m, 4) != pow(h, b, m):
                fails.append(("shamir-a0", g, h, b, m))
            if powmod2_shamir(g, a, h, 0, m, 4) != pow(g, a, m):
                fails.append(("shamir-b0", g, a, h, m))
            if powmod2_shamir(g, 0, h, 0, m, 4) != 1 % m:
                fails.append(("shamir-00", g, h, m))

    # 3. even-modulus CRT powmod vs bigint
    for bits in (32, 64, 128, 256, 512):
        for _ in range(25):
            g = rng.getrandbits(bits)
            e = rng.choice([37, 255, rng.getrandbits(rng.randint(2, 64)),
                            2**64 + 7])
            m = rng.choice([6, 4096, 2**64 - 2**32, 2700, 2**10 * 3 * 5,
                            (1 << bits) - 2, 2**7 * 45, 2 * 3 * 5 * 7 * 11])
            want = pow(g, e, m)
            if powmod_even_crt(g, e, m) != want:
                fails.append(("even-crt", bits, g, e, m))
            # even base cases
            g2 = g * 2
            if powmod_even_crt(g2, e, m) != pow(g2, e, m):
                fails.append(("even-crt-evenbase", bits, g2, e, m))
            g0 = 0
            if powmod_even_crt(g0, e, m) != pow(g0, e, m):
                fails.append(("even-crt-zerobase", bits, e, m))

    # 4. ladder vs bigint (completeness)
    for bits in (32, 256):
        for _ in range(15):
            g = rng.getrandbits(bits)
            e = rng.getrandbits(rng.randint(1, 64))
            m = rng.choice([(1 << bits) - 59, 97, 2701])
            if powmod_ladder(g, e, m) != pow(g, e, m):
                fails.append(("ladder", bits, g, e, m))

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

PROFILES = {
    "full512":      {"bits": 512,  "bl_m": 512,  "bl_e": 512,  "pop_e": 256, "uses": 1},
    "v9":           {"bits": 512,  "bl_m": 11,   "bl_e": 11,   "pop_e": 5,   "uses": 1},
    "crypto256":    {"bits": 256,  "bl_m": 256,  "bl_e": 256,  "pop_e": 128, "uses": 1},
    "fixedbase256": {"bits": 256,  "bl_m": 256,  "bl_e": 256,  "pop_e": 128, "uses": 100},
    "multiexp256":  {"bits": 256,  "bl_m": 256,  "bl_e": 256,  "pop_e": 128, "uses": 1},
}

def directed_search():
    results = {}

    # ── comb width ──
    comb_table = {}
    for pname, p in PROFILES.items():
        if pname == "multiexp256":
            continue
        n = n_slices(p["bl_m"])
        row = {}
        for w in (1, 2, 3, 4):
            row[f"w{w}"] = cost_comb(p["bl_e"], n, w, p["uses"])
        best = min(row, key=row.get)
        comb_table[pname] = {"winner": best, "costs": row, "uses": p["uses"]}
    # break-even uses for w4 vs w1 (crypto256 geometry)
    n = n_slices(256)
    be = None
    for uses in range(2, 200):
        if cost_comb(256, n, 4, uses) < cost_comb(256, n, 1, uses):
            be = uses
            break
    comb_table["breakeven_w4_vs_w1"] = be
    results["comb"] = comb_table

    # ── Shamir multi-exp ──
    me = {}
    for pname in ("full512", "crypto256", "multiexp256"):
        p = PROFILES[pname]
        n = n_slices(p["bl_m"])
        il, sep = cost_multiexp(p["bl_e"], p["bl_e"], n)
        me[pname] = {"interleaved": il, "separate": sep, "save": 1 - il / sep}
    results["multiexp"] = me

    # ── even-modulus powmod CRT ──
    ev = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        crt, peas = cost_powmod_even(p["bl_m"], p["bl_e"], p["pop_e"], n)
        ev[pname] = {"crt": crt, "peasant": peas, "save": 1 - crt / peas}
    results["powmod_even"] = ev

    # ── karatsuba-sqr threshold sweep ──
    sqr_t = {}
    for bits in (64, 128, 256, 512, 1024):
        row = {f"t{t}": cost_karatsuba_sqr(bits, t) for t in (16, 24, 32, 48, 64)}
        best = min(row, key=row.get)
        sqr_t[bits] = {"winner": best, "costs": row}
    results["sqr_threshold"] = sqr_t

    # ── ladder vs sliding ──
    lad = {}
    for pname, p in PROFILES.items():
        n = n_slices(p["bl_m"])
        lad[pname] = {"ladder": cost_ladder(p["bl_e"], n),
                      "sliding_w5": cost_sliding(p["bl_e"], n)}
    results["ladder"] = lad

    # ── lazy REDC ──
    lz = {}
    for n in (4, 8, 16):
        saved, padded = cost_lazy_redc(n)
        lz[n] = {"saved_per_redc": saved, "padding_cost_per_redc": padded}
    results["lazy_redc"] = lz

    return results

if __name__ == "__main__":
    print("=== GEN-6 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL BIT-EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-6 DIRECTED SEARCH ===")
    results = directed_search()

    print(f"\n--- comb width (fixed-base, per-op amortized gates) ---")
    for pname, row in results["comb"].items():
        if pname == "breakeven_w4_vs_w1":
            print(f"  break-even uses w4 vs w1 (256b): {row}")
            continue
        w = row["winner"]
        print(f"  {pname:<14} winner={w:>4}  " +
              "  ".join(f"{k}={v:,.0f}" for k, v in row["costs"].items()) +
              f"  (uses={row['uses']})")

    print(f"\n--- Shamir multi-exp: interleaved vs separate ---")
    for pname, row in results["multiexp"].items():
        print(f"  {pname:<14} interleaved={row['interleaved']:>14,.0f}  separate={row['separate']:>14,.0f}  save={100*row['save']:.1f}%")

    print(f"\n--- even-modulus powmod: CRT vs peasant chain ---")
    for pname, row in results["powmod_even"].items():
        print(f"  {pname:<14} crt={row['crt']:>14,.0f}  peasant={row['peasant']:>14,.0f}  save={100*row['save']:.1f}%")

    print(f"\n--- karatsuba-sqr threshold sweep ---")
    for bits, row in results["sqr_threshold"].items():
        t32 = row["costs"]["t32"]
        best = row["costs"][row["winner"]]
        print(f"  {bits:>8}  winner={row['winner']:>4}  best={best:>12,}  t32={t32:>12,}  {100*(1-best/t32):+.1f}%")

    print(f"\n--- Montgomery ladder vs sliding-w5 (cost only) ---")
    for pname, row in results["ladder"].items():
        print(f"  {pname:<14} ladder={row['ladder']:>14,.0f}  sliding={row['sliding_w5']:>14,.0f}  ladder_penalty={row['ladder']/row['sliding_w5']:.2f}x")

    print(f"\n--- lazy REDC ---")
    for n, row in results["lazy_redc"].items():
        print(f"  n={n:>2}  saved={row['saved_per_redc']:>6,}  padding={row['padding_cost_per_redc']:>10,}  verdict: {'WIN' if row['saved_per_redc'] > row['padding_cost_per_redc'] else 'REJECT'}")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen6.json"), "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen6.json')}")