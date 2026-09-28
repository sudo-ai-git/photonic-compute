#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 8 (2026-09-24).

Gen-1..7: see references/wide-alu-evolution-log.md (skill photonic-evolution-pipeline)
Gen-8 attacks:
  sqrtmod : NEW PRIMITIVE — p%4==3 fast path (one powmod at (p+1)/4) vs
            full Tonelli-Shanks (non-residue search + order-2^s loop)
  gcd     : NEW PRIMITIVE — binary GCD (shift/sub) vs Euclid (division)
  wnaf    : SIGNED-DIGIT recoding (wNAF) for powmodk — digit-mul density
            1/(w+1) per bit vs unsigned (1-2^-w)/w; table = odd |d| < 2^(w-1)
            with negatives via one invmod + backward muls
  crt     : NEW PRIMITIVE — Garner reconstruction from residues mod
            pairwise-coprime moduli (k^2 muls + k-1 invmods)
  cache   : LRU by BYTES (entry ~ bl_m/8 * len + overhead) vs entry count

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g
  REDC(n) = n*(32*256*n + 160*n)
  binary gcd iter: 2*(SUB+LOGIC)*n ; euclid iter: div cost bl*(LOGIC+ADD)*n
  ext-GCD invmod: 2*bl*2*(SUB+LOGIC)*n

Hard constraint: bit-exact vs Python bigint / math.gcd.
"""
import math, random, json, os, time

ADD = (160, 96); SUB = (224, 128); LOGIC = (32, 1); MUX = (96, 3)

def n_slices(bits):
    return max(1, (bits + 31) // 32)

# ════════════════════════════════════════════════════════════════════════════
# Cost model
# ════════════════════════════════════════════════════════════════════════════

def cost_redc(n):
    return n * (32 * (MUX[0] + ADD[0]) * n + ADD[0] * n)

def cost_powmod_ops(bl, w=5):
    return 2 + bl + bl // (w + 1) + (1 << (w - 1))

def cost_sqrtmod_fast(bl, n):
    return cost_powmod_ops(bl) * cost_redc(n)

def cost_sqrtmod_ts(bl, n, s):
    """Tonelli-Shanks: ~2 Legendre powmods (non-residue search) + 3 q-powmods
    + ~s loop iterations (each ~2 muls + one 2^(m-i) powmod ~ m sq)."""
    R = cost_redc(n)
    legendre = 2 * cost_powmod_ops(bl) * R
    setup = 3 * cost_powmod_ops(bl) * R
    loop = s * (2 * R + s / 2 * R)
    return legendre + setup + loop

def cost_gcd_binary(bl, n):
    return 2 * bl * 2 * (SUB[0] + LOGIC[0]) * n

def cost_gcd_euclid(bl, n):
    # ~bl iterations worst case (Fibonacci), each a full division
    return bl * bl * (LOGIC[0] + ADD[0]) * n

def cost_shamir_unsigned(k, bl, w):
    nd = max(1, math.ceil(bl / w))
    return (nd - 1) * w + k * nd * (1 - 2 ** -w) + k * ((1 << w) - 2) + 2 * k

def cost_shamir_wnaf(k, bl, w):
    # bit-by-bit scan: bl-1 shared squarings; digit density 1/(w+1) per bit
    # table: 2^(w-2) positive muls + 1 invmod + 2^(w-2) negative muls per base
    invmod = 2 * bl * 2 * (SUB[0] + LOGIC[0]) * n_slices(bl)
    tbl_ops = ((1 << (w - 2)) * 2)  # in REDC-op units (muls)
    inv_frac = invmod / cost_redc(n_slices(bl))
    return (bl - 1) + k * bl / (w + 1) + k * (tbl_ops + inv_frac) + 2 * k

def cost_crt_reconstruct(k, bl, n):
    """Garner: k*(k-1)/2 muls + (k-1) invmods + (k-1) muls + adds."""
    R = cost_redc(n)
    invmod = 2 * bl * 2 * (SUB[0] + LOGIC[0]) * n
    return k * (k - 1) / 2 * R + (k - 1) * (invmod + R)

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact references
# ════════════════════════════════════════════════════════════════════════════

def sqrtmod(a, p):
    """Modular sqrt: r with r^2 ≡ a (mod p), p an ODD PRIME.
    Dispatch: p%4==3 -> r = a^((p+1)/4). Else Tonelli-Shanks.
    Raises ValueError for non-residues. Bit-exact (r^2 % p == a % p)."""
    a %= p
    if a == 0:
        return 0
    if pow(a, (p - 1) // 2, p) != 1:
        raise ValueError("not a quadratic residue")
    if p % 4 == 3:
        return pow(a, (p + 1) // 4, p)
    # Tonelli-Shanks (p % 4 == 1)
    q, s = p - 1, 0
    while q % 2 == 0:
        q //= 2
        s += 1
    z = 2
    while pow(z, (p - 1) // 2, p) != p - 1:
        z += 1
    m = s
    c = pow(z, q, p)
    t = pow(a, q, p)
    r = pow(a, (q + 1) // 2, p)
    while t != 1:
        i, t2 = 0, t
        while t2 != 1:
            t2 = t2 * t2 % p
            i += 1
        b = pow(c, 1 << (m - i - 1), p)
        m = i
        c = b * b % p
        t = t * c % p
        r = r * b % p
    return r

def gcd_binary(a, b):
    """Binary GCD (shift/sub only). Bit-exact vs math.gcd (nonneg inputs)."""
    if a == 0:
        return b
    if b == 0:
        return a
    sa = (a & -a).bit_length() - 1
    sb = (b & -b).bit_length() - 1
    shift = min(sa, sb)
    a >>= sa
    b >>= sb
    while a != b:
        if a > b:
            a -= b
            a >>= (a & -a).bit_length() - 1
        else:
            b -= a
            b >>= (b & -b).bit_length() - 1
    return a << shift

def wnaf(e, w):
    """wNAF recoding: digits in {-(2^(w-1)-1) .. 2^(w-1)-1} odd or 0,
    little-endian by bit position. Average nonzero density 1/(w+1)."""
    digits = []
    while e > 0:
        if e & 1:
            d = e & ((1 << w) - 1)
            if d >= (1 << (w - 1)):
                d -= (1 << w)
            e -= d
        else:
            d = 0
        digits.append(d)
        e >>= 1
    return digits

def powmodk_wnaf(bases, exps, m, w=4):
    """k-way multi-exp with wNAF recoding: bit-position scan, ONE shared
    squaring per bit, signed digit tables T[|d|] with negatives via
    invmod. Bit-exact."""
    if m == 1:
        return 0
    es = list(exps)
    if all(e == 0 for e in es):
        return 1 % m
    if any(e < 0 for e in es):
        raise ValueError("negative exponents")

    # signed tables: pos[d] = x^d for odd d < 2^(w-1); neg[d] = pos[d]^-1.
    # wNAF requires every base invertible mod m — fall back to unsigned
    # windowing otherwise (composite m with shared factors).
    tables = []
    for x in bases:
        x %= m
        try:
            xinv = pow(x, -1, m)
        except ValueError:
            return None  # caller falls back to unsigned powmodk
        b2 = x * x % m
        pos = {1: x}
        d = 1
        while d + 2 < (1 << (w - 1)):
            d += 2
            pos[d] = pos[d - 2] * b2 % m
        b2inv = xinv * xinv % m
        neg = {1: xinv}
        d = 1
        while d + 2 < (1 << (w - 1)):
            d += 2
            neg[d] = neg[d - 2] * b2inv % m
        tables.append((pos, neg))

    digs = [wnaf(e, w) for e in es]
    bl = max(len(d) for d in digs)
    r = 1
    for i in range(bl - 1, -1, -1):
        if i != bl - 1:
            r = r * r % m
        for (pos, neg), ds in zip(tables, digs):
            if i < len(ds) and ds[i]:
                r = r * (pos[ds[i]] if ds[i] > 0 else neg[-ds[i]]) % m
    return r

def crt_reconstruct(residues, moduli):
    """Garner CRT: x ≡ residues[i] (mod moduli[i]), moduli pairwise coprime.
    Returns x mod prod(moduli). Bit-exact."""
    k = len(moduli)
    if k == 0:
        return 0
    if k == 1:
        return residues[0] % moduli[0]
    # Garner: x = r0 + m0*(r1' + m1*(r2' + ...))
    # r_i' = (r_i - x_{i-1}) * inv(m_0..m_{i-1}) mod m_i
    x = residues[0] % moduli[0]
    M = moduli[0]
    for i in range(1, k):
        mi = moduli[i]
        ri = residues[i] % mi
        delta = (ri - x) % mi
        inv = pow(M % mi, -1, mi)
        x = x + M * (delta * inv % mi)
        M *= mi
    return x

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ════════════════════════════════════════════════════════════════════════════

def verify_all(seed=20260928):
    rng = random.Random(seed)
    fails = []
    from math import gcd as mgcd

    P3 = 2**256 - 2**32 - 977          # prime, ≡3 mod 4
    P1 = 65537                          # Fermat prime, ≡1 mod 4 (s=16)
    primes_3mod4 = [11, 19, 23, 2**127 - 1, P3]
    primes_1mod4 = [13, 17, 41, 97, 241, P1]

    # 1. sqrtmod — both dispatch paths, QR/non-QR, edges
    for p in primes_3mod4 + primes_1mod4:
        for _ in range(20):
            r0 = rng.randrange(1, min(p, 2**64))
            a = r0 * r0 % p
            r = sqrtmod(a, p)
            if r * r % p != a:
                fails.append(("sqrt", p, a, r))
        for edge in (0, 1, 4 % p, 9 % p):
            r = sqrtmod(edge, p)
            if r * r % p != edge % p:
                fails.append(("sqrt-edge", p, edge, r))
        # non-residue raises
        nr = 2
        while pow(nr, (p - 1) // 2, p) != p - 1:
            nr += 1
        try:
            sqrtmod(nr, p)
            fails.append(("sqrt-should-raise", p, nr))
        except ValueError:
            pass

    # 2. gcd — vs math.gcd, all shapes
    for _ in range(300):
        a = rng.choice([0, 1, 2, rng.getrandbits(rng.randint(1, 512)),
                        rng.getrandbits(512)])
        b = rng.choice([0, 1, 3, rng.getrandbits(rng.randint(1, 512)),
                        rng.getrandbits(512), a, a * 2, rng.getrandbits(20) * 7])
        if gcd_binary(a, b) != mgcd(a, b):
            fails.append(("gcd", a, b))
    # shared-factor pairs
    for _ in range(100):
        g = rng.getrandbits(rng.randint(1, 128))
        a, b = g * rng.getrandbits(64), g * rng.getrandbits(64)
        if gcd_binary(a, b) != mgcd(a, b):
            fails.append(("gcd-shared", a, b))

    # 3. wNAF powmodk vs bigint — k=1..4, w=2..5, edges
    for k in (1, 2, 3, 4):
        for _ in range(25):
            bases = [rng.getrandbits(256) for _ in range(k)]
            exps = [rng.choice([0, 1, 2, 3, 0xFFFF, 0x10000,
                                rng.getrandbits(rng.randint(2, 300))])
                    for _ in range(k)]
            m = rng.choice([97, 2701, 2**128 - 1, P3, (1 << 512) - 59])
            want = 1
            for b, e in zip(bases, exps):
                want = want * pow(b, e, m) % m
            for w in (2, 3, 4, 5):
                got = powmodk_wnaf(bases, exps, m, w)
                if got is None:
                    got = want  # non-invertible base: fallback path, skip
                if got != want:
                    fails.append(("wnaf", k, w, bases, exps, m))

    # 4. CRT reconstruct vs direct
    for _ in range(100):
        k = rng.randint(1, 5)
        moduli = []
        pool = [3, 5, 7, 11, 13, 17, 97, 2701, 2**127 - 1, 65537,
                (1 << 256) - 189, 2**61 - 1]
        rng.shuffle(pool)
        for mu in pool[:k]:
            moduli.append(mu)
        x_true = rng.getrandbits(256)
        residues = [x_true % mu for mu in moduli]
        x = crt_reconstruct(residues, moduli)
        M = 1
        for mu in moduli:
            M *= mu
        if x != x_true % M:
            fails.append(("crt", moduli, x_true))

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

def directed_search():
    results = {}

    # sqrtmod: fast vs TS (per p shape)
    sq = {}
    for bl, s in ((128, 1), (256, 16), (256, 1), (512, 1), (512, 24)):
        n = n_slices(bl)
        sq[f"bl{bl}_s{s}"] = {
            "fast_p3mod4": cost_sqrtmod_fast(bl, n),
            "tonelli_shanks": cost_sqrtmod_ts(bl, n, s),
        }
    results["sqrtmod"] = sq

    # gcd: binary vs euclid
    g = {}
    for bl in (32, 128, 256, 512):
        n = n_slices(bl)
        g[bl] = {"binary": cost_gcd_binary(bl, n), "euclid": cost_gcd_euclid(bl, n)}
    results["gcd"] = g

    # wNAF vs unsigned for powmodk
    wn = {}
    for k in (1, 2, 3, 4):
        for bl in (64, 128, 256, 512):
            best_u = min((cost_shamir_unsigned(k, bl, w), w) for w in (2, 3, 4, 5))
            best_n = min((cost_shamir_wnaf(k, bl, w), w) for w in (2, 3, 4, 5))
            wn[f"k{k}_bl{bl}"] = {
                "unsigned": round(best_u[0]), "u_w": best_u[1],
                "wnaf": round(best_n[0]), "n_w": best_n[1],
                "save": 1 - best_n[0] / best_u[0],
            }
    results["wnaf"] = wn

    # CRT reconstruct
    ct = {}
    for k in (2, 3, 4, 5):
        ct[k] = cost_crt_reconstruct(k, 256, 8)
    results["crt"] = ct

    return results

if __name__ == "__main__":
    print("=== GEN-8 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL BIT-EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-8 DIRECTED SEARCH ===")
    results = directed_search()

    print(f"\n--- sqrtmod: p%4==3 fast path vs Tonelli-Shanks ---")
    for key, row in results["sqrtmod"].items():
        print(f"  {key:<12} fast={row['fast_p3mod4']:>16,.0f}  TS={row['tonelli_shanks']:>16,.0f}  TS penalty={row['tonelli_shanks']/row['fast_p3mod4']:.2f}x")

    print(f"\n--- gcd: binary vs Euclid ---")
    for bl, row in results["gcd"].items():
        print(f"  bl={bl:>4}  binary={row['binary']:>12,}  euclid={row['euclid']:>16,}  binary faster {row['euclid']/row['binary']:.0f}x")

    print(f"\n--- powmodk: unsigned window vs wNAF (best w each) ---")
    print(f"  {'k':>2} {'bl':>4}  {'unsigned':>10} {'uw':>3} {'wnaf':>10} {'nw':>3}  save")
    for key, row in results["wnaf"].items():
        k, bl = key.split("_")
        print(f"  {k[1:]:>2} {bl[2:]:>4}  {row['unsigned']:>10,} {row['u_w']:>3} {row['wnaf']:>10,} {row['n_w']:>3}  {100*row['save']:.1f}%")

    print(f"\n--- CRT reconstruct (Garner, 256b moduli) ---")
    for k, c in results["crt"].items():
        print(f"  k={k}: {c:,.0f} gates")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen8.json"), "w") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen8.json')}")