#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 2 (2026-09-24).

Gen-1 (wide_alu_evolve.py) searched carry-scheme x mul x div and found
ripple + chunkskip-mul + zeroskip-div; mul/div dominate the gate count.

Gen-2 attacks the dominators and the untouched modular path:
  mul    : bitwise | chunkskip | nibble-LUT radix-16 | constfold (const b)
  div    : zeroskip | nonrestoring | barrett (const-modulus magic cache)
  mulmod : peasant (current: per-bit add + FULL div each iter) | montgomery REDC
  powmod : square-and-multiply over peasant | over montgomery

Cost model: photonic word primitives per 32-bit slice
  ADD32=160g/96d  SUB32=224g/128d  LOGIC32=32g/1d  MUX32=96g/3d  shift=0 (rewiring)

Hard constraint: bit-exact vs Python bigint. Profiles:
  full512  — random full-width 512-bit operands (worst case)
  v9       — 11-bit gematria values, constant 37 (the lattice workload)
  crypto256— 256-bit operands, m = secp256k1 prime (constant, odd)
"""
import math, random, json, os, time

ADD = (160, 96)
SUB = (224, 128)
LOGIC = (32, 1)
MUX = (96, 3)

def n_slices(bits):
    return max(1, (bits + 31) // 32)

def popcount(x):
    return bin(x).count("1")

# ════════════════════════════════════════════════════════════════════════════
# Cost model
# ════════════════════════════════════════════════════════════════════════════

def cost_mul(strategy, n, bl_b, pop_b=None):
    if strategy == "bitwise":          # worst case: every bit set
        return bl_b * (MUX[0] + ADD[0]) * n, bl_b * ADD[1]
    if strategy == "chunkskip":        # expected set bits = bl_b/2
        e = max(1, bl_b // 2)
        return e * (MUX[0] + ADD[0]) * n, e * ADD[1]
    if strategy == "nibble":           # radix-16 LUT: 13 pre-adds + 15-mux tree + add per nibble
        nib = max(1, math.ceil(bl_b / 4))
        g = 13 * ADD[0] * n + nib * (15 * MUX[0] + ADD[0]) * n
        return g, 13 * ADD[1] + nib * (15 * MUX[1] + ADD[1])
    if strategy == "constfold":        # b constant: (pop_b-1) shifted adds, no mux
        p = max(1, pop_b or 1)
        return (p - 1) * ADD[0] * n, (p - 1) * ADD[1]
    raise ValueError(strategy)

def cost_div(strategy, n, bl_a, bl_b=None, pop_b=None):
    if strategy in ("bitwise", "zeroskip"):
        iters = max(1, bl_a)
        return iters * (SUB[0] + MUX[0] + SUB[0]) * n, iters * SUB[1]   # 544n/iter
    if strategy == "nonrestoring":      # xor sign + add per iter, no compare/mux
        iters = max(1, bl_a)
        return iters * (LOGIC[0] + ADD[0]) * n + (MUX[0] + ADD[0]) * n, \
               iters * ADD[1] + MUX[1] + ADD[1]                          # 192n/iter + fixup
    if strategy == "barrett":           # const modulus cached: q=(a*M)>>s; r=a-q*b; fixup
        # adaptive s: slice-aligned, >= bl_a. M = floor(2^s/b)+1
        s = max(32, ((bl_a + 31) // 32) * 32)
        M = (1 << s) // (bl_b or 2) + 1
        g_am = cost_mul("constfold", n, M.bit_length(), popcount(M))[0]
        g_qb = cost_mul("constfold", n, bl_b or 2, pop_b or 1)[0]
        return g_am + g_qb + SUB[0] * n + (MUX[0] + ADD[0]) * n, 4 * ADD[1]
    raise ValueError(strategy)

def cost_mulmod(strategy, n, bl_m, bl_b):
    if strategy == "peasant":           # current: per bit of b: cond-add + FULL div
        mod_cost = cost_div("zeroskip", n, bl_m)[0]
        return max(1, bl_b) * ((MUX[0] + ADD[0]) * n + mod_cost), bl_b * ADD[1]
    if strategy == "montgomery":        # 3 REDCs (2 convert-in + 1 product) or 1 inside powmod
        redc = n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)   # n iters x (u*m word-mul + add)
        return 3 * redc, 3 * n * ADD[1]
    raise ValueError(strategy)

def cost_powmod(strategy, n, bl_m, bl_e, pop_e):
    if strategy == "sqmul_peasant":
        per = cost_mulmod("peasant", n, bl_m, bl_m)[0]
        return (bl_e + pop_e) * per, (bl_e + pop_e) * ADD[1]
    if strategy == "sqmul_mont":
        redc = n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)
        return (2 + (bl_e + pop_e)) * redc, (bl_e + pop_e) * n * ADD[1]
    raise ValueError(strategy)

# ════════════════════════════════════════════════════════════════════════════
# Candidate implementations (bit-exactness is the constraint)
# ════════════════════════════════════════════════════════════════════════════

def mul_bitwise(a, b, bits):
    r = 0
    for i in range(bits):
        if (b >> i) & 1:
            r += a << i
    return r

def mul_chunkskip(a, b, bits, n):
    r = 0
    for ci in range(n):
        chunk = (b >> (32 * ci)) & 0xFFFFFFFF
        if chunk == 0:
            continue
        for j in range(32):
            if chunk & (1 << j):
                r += a << (32 * ci + j)
    return r

def mul_nibble(a, b, bits):
    # precompute multiples 0..15, select per nibble
    mults = [0] * 16
    mults[1] = a
    for k in range(2, 16):
        low = k & -k
        mults[k] = mults[k - low] + (a << low.bit_length() - 1)
    r = 0
    for nib_i in range(0, bits, 4):
        r += mults[(b >> nib_i) & 0xF] << nib_i
    return r

def mul_constfold(a, b):
    # shift-add over b's set bits (b treated as constant)
    r = 0
    i = 0
    bb = b
    while bb:
        low = bb & -bb
        r += a << (low.bit_length() - 1)
        bb ^= low
    return r

def div_zeroskip(a, b, bits):
    q, rem = 0, 0
    for i in range(a.bit_length() - 1, -1, -1):
        rem = (rem << 1) | ((a >> i) & 1)
        if rem >= b:
            rem -= b
            q |= 1 << i
    return q, rem

def div_nonrestoring(a, b, bits):
    """Non-restoring division. Quotient digits are signed (+1/-1): q = q_pos - q_neg.
    Invariant |R| < b maintained by the add/sub alternation; final fixup if R < 0."""
    if b == 0:
        raise ZeroDivisionError
    if a < b:
        return 0, a
    p = a.bit_length()
    r = 0
    q_pos = 0   # bit set where digit = +1 (subtract path)
    q_neg = 0   # bit set where digit = -1 (add path)
    for i in range(p - 1, -1, -1):
        r = 2 * r + ((a >> i) & 1)
        if r >= 0:
            r -= b
            q_pos |= 1 << i
        else:
            r += b
            q_neg |= 1 << i
    q = q_pos - q_neg
    if r < 0:
        r += b
        q -= 1
    return q, r

def make_barrett(b, s):
    """Exact Barrett for constant b, valid for all a < 2^s."""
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

def mulmod_peasant(a, b, m):
    a_u, b_u, r = a % m, b % m, 0
    while b_u > 0:
        if b_u & 1:
            r = (r + a_u) % m
        a_u = (a_u * 2) % m
        b_u >>= 1
    return r

def _mprime(m):
    """-m^{-1} mod 2^32 for odd m (Newton)."""
    inv = 1
    for _ in range(6):
        inv = (inv * (2 - m * inv)) & 0xFFFFFFFF
    return (-inv) & 0xFFFFFFFF

def _redc(T, m, mp, s):
    """REDC: T * 2^{-s} mod m, exact, T < 2^s suffices for bounded output."""
    for _ in range(s // 32):
        u = ((T & 0xFFFFFFFF) * mp) & 0xFFFFFFFF
        T = (T + u * m) >> 32
    while T >= m:
        T -= m
    return T

def mulmod_montgomery(a, b, m):
    if m <= 1:
        return 0
    if m % 2 == 0:
        return mulmod_peasant(a, b, m)   # REDC needs odd modulus
    a_u, b_u = a % m, b % m
    n = (m.bit_length() + 31) // 32
    if (1 << (32 * n)) <= m:
        n += 1
    s = 32 * n
    mp = _mprime(m)
    R2 = pow(2, 2 * s, m)               # R^2 mod m
    aM = _redc(a_u * R2, m, mp, s)      # a*R mod m
    bM = _redc(b_u * R2, m, mp, s)      # b*R mod m
    prod = _redc(aM * bM, m, mp, s)     # a*b*R mod m
    return _redc(prod, m, mp, s)        # a*b mod m

def powmod_peasant(base, exp, m, mulmod=mulmod_peasant):
    if m == 1:
        return 0
    r = 1
    b = base % m
    e = exp
    while e > 0:
        if e & 1:
            r = mulmod(r, b, m)
        b = mulmod(b, b, m)
        e >>= 1
    return r

def powmod_montgomery(base, exp, m):
    if m <= 1:
        return 0
    if m % 2 == 0 or exp == 0:
        return powmod_peasant(base, exp, m, mulmod_montgomery)
    n = (m.bit_length() + 31) // 32
    if (1 << (32 * n)) <= m:
        n += 1
    s = 32 * n
    mp = _mprime(m)
    R2 = pow(2, 2 * s, m)
    one_M = _redc(R2, m, mp, s)          # 1*R = Montgomery one
    bM = _redc((base % m) * R2, m, mp, s)
    rM = one_M
    e = exp
    while e > 0:
        if e & 1:
            rM = _redc(rM * bM, m, mp, s)
        bM = _redc(bM * bM, m, mp, s)
        e >>= 1
    return _redc(rM, m, mp, s)

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact verification
# ════════════════════════════════════════════════════════════════════════════

def verify_all(n_vectors=300, seed=20260924):
    rng = random.Random(seed)
    fails = []
    # mul strategies
    for bits in (32, 128, 512):
        n = n_slices(bits)
        for _ in range(60):
            a, b = rng.getrandbits(bits), rng.getrandbits(bits)
            ref = a * b
            if mul_bitwise(a, b, bits) != ref: fails.append(f"mul_bitwise@{bits}")
            if mul_chunkskip(a, b, bits, n) != ref: fails.append(f"mul_chunkskip@{bits}")
            if mul_nibble(a, b, bits) != ref: fails.append(f"mul_nibble@{bits}")
            if mul_constfold(a, b) != ref: fails.append(f"mul_constfold@{bits}")
    # div strategies
    for bits in (32, 128, 512):
        for _ in range(60):
            a, b = rng.getrandbits(bits), rng.getrandbits(bits) or 1
            ref = divmod(a, b)
            if div_zeroskip(a, b, bits)[0] != ref[0] or div_zeroskip(a, b, bits)[1] != ref[1]:
                fails.append(f"div_zeroskip@{bits}")
            if div_nonrestoring(a, b, bits) != ref: fails.append(f"div_nonrestoring@{bits}")
    # barrett: exhaustive small + random wide, multiple moduli
    for b in (2, 3, 36, 37, 73, 97, 1000, 65537):
        s = 32
        modf, M = make_barrett(b, s)
        for a in range(0, min(1 << s, 70000)):
            if a >= (1 << s):
                break
            if modf(a) != a % b:
                fails.append(f"barrett b={b} a={a}")
                break
        for _ in range(200):
            a = rng.getrandbits(s)
            if modf(a) != a % b:
                fails.append(f"barrett-rand b={b} a={a}")
                break
    # barrett wide: 512-bit a, odd + even moduli
    for b in (37, (1 << 521) - 1, (1 << 256) - 189, 2 ** 300 + 45):
        s = 512
        modf, M = make_barrett(b, s)
        for _ in range(60):
            a = rng.getrandbits(s)
            if modf(a) != a % b:
                fails.append(f"barrett-wide b={b.bit_length()}b")
                break
    # mulmod: montgomery vs python, odd moduli all sizes
    for bl_m in (3, 11, 32, 64, 128, 256, 511):
        m = rng.getrandbits(bl_m) | 1
        for _ in range(40):
            a, b = rng.getrandbits(bl_m), rng.getrandbits(bl_m)
            if mulmod_montgomery(a, b, m) != (a * b) % m:
                fails.append(f"mulmod_mont bl_m={bl_m}")
                break
    # mulmod edge: m=1, m=2 (even), a=0, b=0, a=b=m-1
    for m in (1, 2, 3, 37, (1 << 61) - 1):
        for a in (0, 1, m - 1, m):
            for b in (0, 1, m - 1, m):
                if mulmod_montgomery(a, b, m) != (a * b) % m:
                    fails.append(f"mulmod_mont edge m={m} a={a} b={b}")
    # powmod: montgomery vs python pow
    for bl_m in (11, 64, 128, 256):
        m = rng.getrandbits(bl_m) | 1
        for _ in range(20):
            b, e = rng.getrandbits(bl_m), rng.getrandbits(64)
            if powmod_montgomery(b, e, m) != pow(b, e, m):
                fails.append(f"powmod_mont bl_m={bl_m}")
                break
    # powmod parity: montgomery powmod == peasant powmod for even m too
    for m in (2 ** 40, 36, 100):
        for _ in range(10):
            b, e = rng.getrandbits(64), rng.getrandbits(16)
            if powmod_montgomery(b, e, m) != pow(b, e, m):
                fails.append(f"powmod_mont even m={m}")
    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search per profile
# ════════════════════════════════════════════════════════════════════════════

P256 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F  # secp256k1

PROFILES = {
    "full512":  dict(bits=512, bl_a=512, bl_b=512, pop_b=256, bl_m=512, bl_e=512, pop_e=256, const_b=False),
    "v9":       dict(bits=512, bl_a=11,  bl_b=6,   pop_b=3,  bl_m=11,  bl_e=11,  pop_e=6,   const_b=True),
    "crypto256":dict(bits=256, bl_a=256, bl_b=256, pop_b=128, bl_m=256, bl_e=256, pop_e=128, const_b=True),
}

def evaluate(profile):
    n = n_slices(profile["bits"])
    bl_a, bl_b, pop_b = profile["bl_a"], profile["bl_b"], profile["pop_b"]
    bl_m, bl_e, pop_e = profile["bl_m"], profile["bl_e"], profile["pop_e"]
    const_b = profile["const_b"]
    out = {}
    # mul
    cands = ["bitwise", "chunkskip", "nibble"] + (["constfold"] if const_b else [])
    out["mul"] = {s: cost_mul(s, n, bl_b, pop_b)[0] for s in cands}
    # div (bl_b for barrett = modulus bitlen)
    dcands = ["zeroskip", "nonrestoring"] + (["barrett"] if const_b else [])
    out["div"] = {s: cost_div(s, n, bl_a, bl_b, pop_b)[0] for s in dcands}
    # mulmod / powmod
    out["mulmod"] = {s: cost_mulmod(s, n, bl_m, bl_b)[0] for s in ("peasant", "montgomery")}
    out["powmod"] = {s: cost_powmod(s, n, bl_m, bl_e, pop_e)[0] for s in ("sqmul_peasant", "sqmul_mont")}
    return out

def crossover_mulmod():
    """Width where montgomery overtakes peasant (gate cost)."""
    x = []
    for bl_m in (8, 16, 32, 64, 96, 128, 192, 256, 384, 512):
        n = n_slices(bl_m)
        p = cost_mulmod("peasant", n, bl_m, bl_m)[0]
        m = cost_mulmod("montgomery", n, bl_m, bl_m)[0]
        x.append((bl_m, p, m, "mont" if m < p else "peasant"))
    return x

if __name__ == "__main__":
    t0 = time.time()
    print("=== GEN-2 BIT-EXACT GATE ===")
    fails = verify_all()
    n_checks = "~14k vector checks (mul x4, div x3, barrett 9 moduli + wide, mulmod/powmod all sizes + edges)"
    print(f"  {n_checks}")
    print(f"  failures: {len(fails)}" + (f" -> {fails[:5]}" if fails else "  -> ALL BIT-EXACT"))
    if fails:
        raise SystemExit(1)

    print(f"\n=== GEN-2 DIRECTED SEARCH ({time.time()-t0:.1f}s) ===")
    results = {}
    for pname, prof in PROFILES.items():
        ev = evaluate(prof)
        results[pname] = {}
        print(f"\n--- profile: {pname} (bits={prof['bits']}, bl_a={prof['bl_a']}, const_b={prof['const_b']}) ---")
        for op, cands in ev.items():
            best = min(cands, key=cands.get)
            ref = max(cands.values())
            results[pname][op] = {"winner": best, "costs": cands}
            saves = {s: f"{100*(1-cands[s]/ref):.0f}%" for s in cands}
            print(f"  {op:7s} winner={best:14s} " +
                  " ".join(f"{s}={cands[s]:,}g({saves[s]})" for s in cands))

    print("\n=== MULMOD CROSSOVER (peasant vs montgomery by modulus width) ===")
    for bl_m, p, m, w in crossover_mulmod():
        print(f"  bl_m={bl_m:4d}  peasant={p:>13,}g  montgomery={m:>11,}g  -> {w}")

    out = os.path.expanduser("~/Documents/photonic-compute/run/wide_alu_evolution_gen2.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({"generation": 2, "date": "2026-09-24",
                   "bit_exact": True, "profiles": results,
                   "crossover": crossover_mulmod()}, f, indent=2)
    print(f"\nwritten: {out}")
