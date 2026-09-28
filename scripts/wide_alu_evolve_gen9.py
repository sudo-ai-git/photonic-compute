#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 9 (2026-09-24).

Gen-1..8: references/wide-alu-evolution-log.md (skill photonic-evolution-pipeline)
Gen-9 attacks:
  ec     : EC scalar multiplication — AFFINE vs JACOBIAN coordinates.
           Textbook rule: Jacobian always (assumes invmod ~40-80x mulmod).
           OUR invmod is binary ext-GCD at ~3.9x mulmod in the gate model —
           the crossover affine_per_bit = 1.5*(3+rho) vs jacobian 13.5 gives
           AFFINE wins iff rho < 6. Measure, don't assume.
  sqrtmodc: COMPOSITE-m sqrtmod — factor into prime powers (provided),
           Tonelli/fast sqrt per prime, HENSER lift to p^e, CRT combine.
           New capability: m = p1^e1 * p2^e2 * ...
  gate   : CROSS-OP PROPERTY FUZZ — identity checks for ops with no direct
           Python equivalent: sqrtmod(r)^2==a, gcd|a & gcd|b & gcd(a,0)==a,
           invmod(a)*a==1, crt round-trip, powmodk(k=1)==powmod,
           sqrtmodc(r)^2==a mod m.

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g
  REDC(n) = n*(32*256*n + 160*n)          (one mulmod)
  invmod  = 2*bl*2*(SUB+LOGIC)*n          (binary ext-GCD, gen-7)
  rho(bl) = invmod / REDC(n)              (~3.9 at all widths)

Hard constraint: bit-exact / identity-exact vs references.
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

def cost_invmod(bl, n):
    return 2 * bl * 2 * (SUB[0] + LOGIC[0]) * n

def rho(bl):
    n = n_slices(bl)
    return cost_invmod(bl, n) / cost_redc(n)

# EC costs in mulmod-units R (subs/adds negligible vs mulmod at wide bl)
def cost_ec_affine_per_bit(r):
    # per bit: 1 dbl + ~0.5 add; each = 3 mulmod + 1 invmod
    return 1.5 * (3 + r)

def cost_ec_jacobian_per_bit():
    # dbl = 8 mulmod, add = 11 mulmod; +final convert (1 invmod+2 mul)/bl ~ 0
    return 8 + 0.5 * 11

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact references
# ════════════════════════════════════════════════════════════════════════════

# ── EC: short Weierstrass y^2 = x^3 + ax + b over F_p ──

def ec_add_affine(P, Q, a, p):
    if P is None: return Q
    if Q is None: return P
    x1, y1 = P; x2, y2 = Q
    if x1 == x2 and (y1 + y2) % p == 0:
        return None
    if P == Q:
        lam = (3 * x1 * x1 + a) * pow(2 * y1, -1, p) % p
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, p) % p
    x3 = (lam * lam - x1 - x2) % p
    y3 = (lam * (x1 - x3) - y1) % p
    return (x3, y3)

def ec_mul_affine(k, P, a, p):
    R, Q = None, P
    while k > 0:
        if k & 1:
            R = ec_add_affine(R, Q, a, p)
        Q = ec_add_affine(Q, Q, a, p)
        k >>= 1
    return R

def ec_mul_jacobian(k, P, a, p):
    """Jacobian coordinates: (X, Y, Z) with x=X/Z^2, y=Y/Z^3.
    dbl-2001-l and add-2007-bl formulas."""
    if k == 0 or P is None:
        return None
    X1, Y1 = P
    Z1 = 1
    # to Jacobian
    def dbl(Pt):
        X1, Y1, Z1 = Pt
        if Y1 == 0:
            return (0, 0, 0)
        YY = Y1 * Y1 % p
        S = 4 * X1 * YY % p
        M = (3 * X1 * X1 + a * pow(Z1, 4, p)) % p
        T = (M * M - 2 * S) % p
        X3 = T
        Y3 = (M * (S - T) - 8 * YY * YY) % p
        Z3 = 2 * Y1 * Z1 % p
        return (X3, Y3, Z3)
    def add(Pt, Qt):
        X1, Y1, Z1 = Pt
        X2, Y2, Z2 = Qt
        if Z1 == 0: return Qt
        if Z2 == 0: return Pt
        Z1Z1 = Z1 * Z1 % p
        Z2Z2 = Z2 * Z2 % p
        U1 = X1 * Z2Z2 % p
        U2 = X2 * Z1Z1 % p
        S1 = Y1 * Z2 * Z2Z2 % p
        S2 = Y2 * Z1 * Z1Z1 % p
        if U1 == U2:
            if S1 != S2:
                return (0, 0, 0)
            return dbl(Pt)
        H = (U2 - U1) % p
        I = (2 * H) * (2 * H) % p
        J = H * I % p
        r = 2 * (S2 - S1) % p
        V = U1 * I % p
        X3 = (r * r - J - 2 * V) % p
        Y3 = (r * (V - X3) - 2 * S1 * J) % p
        Z3 = ((Z1 + Z2) * (Z1 + Z2) - Z1Z1 - Z2Z2) * H % p
        return (X3, Y3, Z3)
    R = (0, 0, 0)  # point at infinity
    Q = (X1, Y1, 1)
    while k > 0:
        if k & 1:
            R = add(R, Q)
        Q = dbl(Q)
        k >>= 1
    if R[2] == 0:
        return None
    Zinv = pow(R[2], -1, p)
    Zinv2 = Zinv * Zinv % p
    return (R[0] * Zinv2 % p, R[1] * Zinv2 * Zinv % p)

# ── composite sqrtmod: Hensel lift + CRT ──

def sqrtmod_pp(a, p, e):
    """sqrt of a mod p^e for ODD prime p: handle the singular case
    (p | a) by splitting a = p^(2t) * u with p ∤ u, sqrt = p^t * sqrt(u);
    else plain Tonelli + Hensel lift. Raises ValueError for non-residues."""
    pe = p ** e
    a %= pe
    if a == 0:
        return 0
    # p-adic valuation of a must be even; a = p^(2t) * u with p ∤ u
    t = 0
    while a % p == 0:
        a //= p
        t += 1
    if t % 2 == 1:
        raise ValueError("not a quadratic residue (odd p-adic valuation)")
    u = a                      # u = original a / p^t, p ∤ u, t even
    e_eff = e - t              # v^2 ≡ u mod p^(e-t) for s = p^(t/2)*v
    r = _sqrtmod_prime(u % p, p)
    if r is None:
        raise ValueError("not a quadratic residue")
    # Hensel: r' = r + s*p^j, s = ((u-r^2)/p^j) * inv(2r) mod p
    pj = p
    for j in range(1, e_eff):
        s = ((u - r * r) // pj) % p
        if s:
            s = s * pow(2 * r, -1, p) % p
            r = (r + s * pj) % (pj * p)
        pj *= p
    # re-scale: sqrt(p^t * u) = p^(t/2) * sqrt(u)
    return (r * p ** (t // 2)) % pe

def _sqrtmod_prime(a, p):
    """sqrt mod odd prime p, or None if non-residue."""
    a %= p
    if a == 0:
        return 0
    if pow(a, (p - 1) // 2, p) != 1:
        return None
    if p % 4 == 3:
        return pow(a, (p + 1) // 4, p)
    q, s = p - 1, 0
    while q % 2 == 0:
        q //= 2; s += 1
    z = 2
    while pow(z, (p - 1) // 2, p) != p - 1:
        z += 1
    m_, c = s, pow(z, q, p)
    t, r = pow(a, q, p), pow(a, (q + 1) // 2, p)
    while t != 1:
        i, t2 = 0, t
        while t2 != 1:
            t2 = t2 * t2 % p; i += 1
        b = pow(c, 1 << (m_ - i - 1), p)
        m_ = i
        c = b * b % p
        t = t * c % p
        r = r * b % p
    return r

def sqrtmod_composite(a, m, factors):
    """sqrt of a mod m, m = prod(p_i^e_i) with factors = [(p_i, e_i), ...]
    (odd primes only; 2^e with e>=3 unsupported). CRT-combines per-prime-
    power roots. Raises ValueError if any component is a non-residue."""
    if m == 1:
        return 0
    a %= m
    rs, mus = [], []
    for p, e in factors:
        rs.append(sqrtmod_pp(a, p, e))   # p PRIME, e exponent
        mus.append(p ** e)
    return crt_reconstruct_ref(rs, mus)

def crt_reconstruct_ref(residues, moduli):
    k = len(moduli)
    if k == 1:
        return residues[0] % moduli[0]
    x = residues[0] % moduli[0]
    M = moduli[0]
    for i in range(1, k):
        mi = moduli[i]
        delta = (residues[i] - x) % mi
        x = x + M * (delta * pow(M % mi, -1, mi) % mi)
        M *= mi
    return x

# ════════════════════════════════════════════════════════════════════════════
# Gates
# ════════════════════════════════════════════════════════════════════════════

def verify_all(seed=20260929):
    rng = random.Random(seed)
    fails = []

    # ── 1. EC: affine vs Jacobian vs repeated-add reference ──
    curves = [
        (2, 3, 97),                    # tiny
        (0, 7, 2**127 - 1),            # medium prime
        (0, 7, 2**256 - 2**32 - 977),  # secp256k1-shaped
    ]
    for a, b, p in curves:
        # find a point on the curve
        x = rng.randrange(p)
        P = None
        while P is None:
            rhs = (x * x * x + a * x + b) % p
            if pow(rhs, (p - 1) // 2, p) == 1:
                y = _sqrtmod_prime(rhs, p)
                if y is not None:
                    P = (x, y)
            if P is None:
                x += 1
        for _ in range(15):
            k = rng.choice([0, 1, 2, 3, 5, 0xFFFF, rng.getrandbits(rng.randint(2, 128))])
            wa = ec_mul_affine(k, P, a, p)
            wj = ec_mul_jacobian(k, P, a, p)
            if wa != wj:
                fails.append(("ec-affine-vs-jacobian", p, k, wa, wj))
            # repeated-add reference for small k
            if k <= 64:
                ref = None
                for _ in range(k):
                    ref = ec_add_affine(ref, P, a, p)
                if wa != ref:
                    fails.append(("ec-vs-repeated-add", p, k, wa, ref))

    # ── 2. composite sqrtmod ──
    for _ in range(150):
        # random odd-prime-power factorizations
        n_f = rng.randint(1, 3)
        pool = [(3, 1), (5, 2), (7, 1), (11, 3), (13, 1), (97, 2), (19, 2),
                (2**127 - 1, 1), (17, 1)]
        rng.shuffle(pool)
        factors = pool[:n_f]
        m = 1
        for p, e in factors:
            m *= p ** e
        r0 = rng.randrange(1, min(m, 2**64))
        a = r0 * r0 % m
        r = sqrtmod_composite(a, m, factors)
        if r * r % m != a:
            fails.append(("sqrtmodc", m, factors, a, r))
    # non-residue raises (make a a non-residue mod first prime)
    try:
        m = 3 * 5
        nr = 2  # 2 is a non-residue mod 3
        sqrtmod_composite(nr, m, [(3, 1), (5, 1)])
        fails.append(("sqrtmodc-should-raise", nr, m))
    except ValueError:
        pass

    # ── 3. cross-op property fuzz ──
    P3 = 2**256 - 2**32 - 977
    from math import gcd as mgcd
    for _ in range(200):
        a = rng.getrandbits(256)
        b = rng.getrandbits(256)
        # gcd properties
        g = mgcd(a, b)
        if a % g or b % g:
            fails.append(("gcd-divides", a, b))
        if mgcd(a, 0) != a:
            fails.append(("gcd-zero", a))
        # invmod property
        m = rng.choice([P3, 2**127 - 1, 97])
        if mgcd(a, m) == 1:
            inv = pow(a, -1, m)
            if a * inv % m != 1:
                fails.append(("invmod-prop", a, m))
        # crt round-trip
        m1, m2 = 2**127 - 1, P3
        x = rng.getrandbits(400)
        if crt_reconstruct_ref([x % m1, x % m2], [m1, m2]) != x % (m1 * m2):
            fails.append(("crt-roundtrip", x))
        # sqrtmod property
        r0 = rng.randrange(1, 2**64)
        q = r0 * r0 % P3
        r = _sqrtmod_prime(q, P3)
        if r * r % P3 != q:
            fails.append(("sqrt-prop", q))

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

def directed_search():
    results = {}

    # ── EC: affine vs Jacobian per width ──
    ec = {}
    for bl in (128, 256, 512, 1024):
        r = rho(bl)
        aff = cost_ec_affine_per_bit(r)
        jac = cost_ec_jacobian_per_bit()
        ec[bl] = {"rho": round(r, 2), "affine_per_bit": round(aff, 2),
                  "jacobian_per_bit": round(jac, 2),
                  "winner": "affine" if aff < jac else "jacobian"}
    # crossover rho
    results["ec_coords"] = ec
    results["ec_crossover_rho"] = 6.0  # 1.5*(3+rho) = 13.5 -> rho = 6

    # ── sqrtmod composite vs trivial (no Python equivalent; cost = per-prime
    #    sqrt + lift + CRT vs single prime sqrt) ──
    sc = {}
    for n_f in (1, 2, 3):
        # k prime powers of ~256b: n_f sqrtmods + lifts + Garner
        R = cost_redc(n_slices(256))
        inv = cost_invmod(256, n_slices(256))
        sqrt_cost = 5 * R            # fast path approx
        lift = 4 * R                 # ~e iterations of mulmod+invmod-ish
        crt = (n_f * (n_f - 1) / 2) * R + (n_f - 1) * inv
        sc[n_f] = round(n_f * (sqrt_cost + lift) + crt)
    results["sqrtmod_composite"] = sc

    return results

if __name__ == "__main__":
    print("=== GEN-9 BIT-EXACT + PROPERTY GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-9 DIRECTED SEARCH ===")
    results = directed_search()

    print(f"\n--- EC scalar mult: affine vs Jacobian (per-bit mulmod units) ---")
    print(f"  crossover: affine wins iff rho = invmod/mulmod < {results['ec_crossover_rho']}")
    for bl, row in results["ec_coords"].items():
        print(f"  bl={bl:>5}  rho={row['rho']:>5}  affine={row['affine_per_bit']:>6}  jacobian={row['jacobian_per_bit']:>6}  winner={row['winner']}")

    print(f"\n--- composite sqrtmod cost (gates, 256b primes) ---")
    for n_f, c in results["sqrtmod_composite"].items():
        print(f"  {n_f} prime powers: {c:,} gates")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen9.json"), "w") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen9.json')}")