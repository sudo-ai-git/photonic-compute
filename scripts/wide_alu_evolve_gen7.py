#!/usr/bin/env python3
"""Wide-ALU composition evolution — GENERATION 7 (2026-09-24).

Gen-1: carry x mul x div -> ripple + chunkskip + zeroskip
Gen-2: strategies + profiles -> montgomery REDC dispatch
Gen-3: structure -> karatsuba, sliding-window, right-sizing
Gen-4: honest negatives + barrett cache
Gen-5: dedicated squaring + fixed-base comb w1 + t32/t64 validated
Gen-6: Shamir 2-way + even-CRT + sqr t64; comb w>1/ladder/lazy rejected
Gen-7 attacks:
  multi  : k-WAY SHAMIR (k=2,3,4) with ADAPTIVE window w — shared squarings
           across k bases; w balances scan muls against k*(2^w-2) build
  invmod : NEW PRIMITIVE — binary ext-GCD (shift/add, odd m) vs Fermat
           powmod (prime m) vs plain ext-Euclid (even m fallback)
  batch  : MONTGOMERY'S TRICK batch inversion — 3(n-1) muls + 1 inv vs n invs
  cache  : comb-table LRU cap (unbounded growth is a leak; entry = bl ints
           of m bits — ~16KB per (base,m) pair at 256b)

Cost model (photonic word primitives per 32-bit slice):
  ADD32=160g  SUB32=224g  LOGIC32=32g  MUX32=96g
  REDC(n) = n*(32*256*n + 160*n)   (one modular-mul op unit R)
  binary ext-GCD inverse: ~2*bl iterations x 2*(SUB+LOGIC)*n per iteration

Hard constraint: bit-exact vs Python bigint (incl. pow(a,-1,m)).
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

def cost_shamir_ops(k, bl, w):
    """REDC-op count for k-way Shamir with window w."""
    nd = max(1, math.ceil(bl / w))
    return (nd - 1) * w + k * nd * (1 - 2 ** -w) + k * ((1 << w) - 2) + 2 * k

def cost_separate_ops(k, bl, w=5):
    """k separate sliding-window powmods."""
    return k * (2 + bl + bl // (w + 1) + (1 << (w - 1)))

def best_w(k, bl):
    row = {w: cost_shamir_ops(k, bl, w) for w in (2, 3, 4, 5)}
    w = min(row, key=row.get)
    return w, row[w]

def cost_invmod_extgcd(bl, n):
    """Binary ext-GCD: ~2*bl iters, 2 tracked coeff updates per iter."""
    return 2 * bl * 2 * (SUB[0] + LOGIC[0]) * n

def cost_invmod_fermat(bl, n, w=5):
    R = cost_redc(n)
    return (2 + bl + bl // (w + 1) + (1 << (w - 1))) * R

def cost_batch(n_elems, bl, n):
    """(batch_total, individual_total) gates for n_elems inversions."""
    R = cost_redc(n)
    inv = cost_invmod_extgcd(bl, n)
    return (3 * (n_elems - 1)) * R + inv, n_elems * inv

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact references
# ════════════════════════════════════════════════════════════════════════════

def powmod_k(bases, exps, m, w=4):
    """k-way Shamir: prod(base_i^exp_i) mod m. One shared squaring pass,
    per-base digit tables T[d] = x^d (d < 2^w). Bit-exact."""
    if m == 1:
        return 0
    if all(e == 0 for e in exps):
        return 1 % m
    bl = max(e.bit_length() for e in exps)
    nd = (bl + w - 1) // w
    tables = []
    for x in bases:
        x %= m
        T = [1 % m, x]
        for _ in range(2, 1 << w):
            T.append(T[-1] * T[1] % m)
        tables.append(T)
    r = 1
    for i in range(nd - 1, -1, -1):
        if i != nd - 1:
            for _ in range(w):          # shared squarings — the whole point
                r = r * r % m
        for T, e in zip(tables, exps):
            d = (e >> (i * w)) & ((1 << w) - 1)
            if d:
                r = r * T[d] % m
    return r

def invmod_binary(a, m):
    """a^-1 mod m for ODD m via binary ext-GCD (shift/add only).
    Invariant: a*u ≡ x (mod m), a*v ≡ y (mod m). Raises if gcd != 1."""
    if m == 1:
        return 0
    a %= m
    if a == 0:
        raise ValueError("0 not invertible")
    x, y = a, m
    u, v = 1, 0
    while x != y:
        if x & 1 == 0:
            x >>= 1
            if u & 1:
                u += m
            u >>= 1
        elif y & 1 == 0:
            y >>= 1
            if v & 1:
                v += m
            v >>= 1
        elif x > y:
            x -= y; u -= v
        else:
            y -= x; v -= u
    if x != 1:
        raise ValueError("not invertible")
    return u % m

def invmod_euclid(a, m):
    """a^-1 mod m for ANY m via extended Euclid (division-based; even-m
    fallback — the binary variant's halving trick needs m odd)."""
    if m == 1:
        return 0
    a %= m
    if a == 0:
        raise ValueError("0 not invertible")
    old_r, r = a, m
    old_s, s = 1, 0
    while r:
        q = old_r // r
        old_r, r = r, old_r - q * r
        old_s, s = s, old_s - q * s
    if old_r != 1:
        raise ValueError("not invertible")
    return old_s % m

def invmod_ref(a, m):
    return invmod_binary(a, m) if m & 1 else invmod_euclid(a, m)

def invmod_batch(vals, m):
    """Montgomery's trick: prefix products, ONE inversion, back-substitution.
    3(n-1) muls + 1 inv instead of n invs. Bit-exact; raises if any
    element is non-invertible."""
    n = len(vals)
    if n == 0:
        return []
    pref = [1] * (n + 1)
    for i, v in enumerate(vals):
        pref[i + 1] = pref[i] * (v % m) % m
    inv = invmod_ref(pref[n], m)
    out = [0] * n
    for i in range(n - 1, -1, -1):
        out[i] = pref[i] * inv % m
        inv = inv * (vals[i] % m) % m
    return out

# ════════════════════════════════════════════════════════════════════════════
# Bit-exact gate
# ════════════════════════════════════════════════════════════════════════════

def verify_all(seed=20260927):
    rng = random.Random(seed)
    fails = []
    P = 2**256 - 2**32 - 977

    # 1. k-way Shamir vs bigint (k=1..4, w=2..5, mixed widths/edges)
    for k in (1, 2, 3, 4):
        for _ in range(25):
            bl = rng.choice((17, 32, 64, 128, 256))
            bases = [rng.getrandbits(256) for _ in range(k)]
            exps = []
            for _ in range(k):
                e = rng.choice([0, 1, 0xFFFF, 0x10000,
                                rng.getrandbits(rng.randint(2, bl))])
                exps.append(e)
            m = rng.choice([97, 2701, 2**128 - 1, P, (1 << 512) - 59,
                            2 * 3 * 5 * 7 * 11])  # include one even m
            want = 1
            for b, e in zip(bases, exps):
                want = want * pow(b, e, m) % m
            for w in (2, 3, 4, 5):
                if powmod_k(bases, exps, m, w) != want:
                    fails.append(("shamir-k", k, w, bases, exps, m))
            # zero base with positive exp -> product 0
            if any(e > 0 for e in exps):
                bz = list(bases); bz[0] = 0
                want0 = 1
                for b, e in zip(bz, exps):
                    want0 = want0 * pow(b, e, m) % m
                if powmod_k(bz, exps, m, 4) != want0:
                    fails.append(("shamir-zerobase", k, bases, exps, m))

    # 2. invmod vs pow(a, -1, m) — odd, even, prime, composite, tiny
    for m in (97, 2701, 2**128 - 1, P, (1 << 512) - 59, 2 * 3 * 5 * 7 * 11,
              2**64 - 2**32, 6, 1):
        for _ in range(40):
            a = rng.getrandbits(rng.choice((11, 128, 256)))
            from math import gcd
            g = gcd(a, m)
            if g == 1:
                if invmod_ref(a, m) != pow(a, -1, m):
                    fails.append(("invmod", a, m))
                got = invmod_binary(a, m) if m & 1 else invmod_euclid(a, m)
                if got != pow(a, -1, m):
                    fails.append(("invmod-path", a, m))
            else:
                try:
                    invmod_ref(a, m)
                    fails.append(("invmod-should-raise", a, m))
                except ValueError:
                    pass

    # 3. batch inversion vs element-wise
    for m in (97, 2701, 2**128 - 1, P, 2 * 3 * 5 * 7 * 11):
        for n in (1, 2, 4, 8):
            from math import gcd
            vals = []
            for _ in range(n):
                a = rng.getrandbits(256)
                while gcd(a, m) != 1:
                    a += 1
                vals.append(a)
            want = [pow(v, -1, m) for v in vals]
            if invmod_batch(vals, m) != want:
                fails.append(("batch", m, n))
        # non-invertible element in batch -> raise
        bad = [3, 6] if m % 3 == 0 else [2, 4] if m % 2 == 0 else None
        if bad:
            try:
                invmod_batch(bad, m)
                fails.append(("batch-should-raise", m, bad))
            except ValueError:
                pass

    return fails

# ════════════════════════════════════════════════════════════════════════════
# Directed search
# ════════════════════════════════════════════════════════════════════════════

PROFILES = {
    "full512":   {"bl": 512, "n": 16},
    "crypto256": {"bl": 256, "n": 8},
    "v9":        {"bl": 11,  "n": 1},
}

def directed_search():
    results = {}

    # ── k-way Shamir with adaptive w ──
    kt = {}
    for k in (1, 2, 3, 4):
        for bl in (32, 64, 128, 256, 512):
            w, ops = best_w(k, bl)
            sep = cost_separate_ops(k, bl)
            kt[f"k{k}_bl{bl}"] = {"w": w, "ops": round(ops), "separate": round(sep),
                                  "save": 1 - ops / sep}
    results["shamir_k"] = kt

    # ── invmod dispatch ──
    iv = {}
    for pname, p in PROFILES.items():
        ext = cost_invmod_extgcd(p["bl"], p["n"])
        fer = cost_invmod_fermat(p["bl"], p["n"])
        iv[pname] = {"extgcd": ext, "fermat": fer, "ratio": fer / ext}
    results["invmod"] = iv

    # ── batch inversion ──
    bt = {}
    p = PROFILES["crypto256"]
    for n_e in (2, 4, 8, 16, 32):
        b, i = cost_batch(n_e, p["bl"], p["n"])
        bt[n_e] = {"batch": b, "individual": i, "save": 1 - b / i}
    results["batch"] = bt

    # ── comb cache memory ──
    cm = {}
    for bl, n in ((256, 8), (512, 16)):
        per_entry_bits = bl * (bl + 32)  # bl table ints of bl bits + overhead
        per_entry = per_entry_bits / 8
        cm[bl] = {"bytes_per_entry": round(per_entry),
                  "cap64_bytes": round(per_entry * 64)}
    results["comb_memory"] = cm
    return results

if __name__ == "__main__":
    print("=== GEN-7 BIT-EXACT GATE ===")
    fails = verify_all()
    print(f"  failures: {len(fails)}  -> {'ALL BIT-EXACT' if not fails else 'GATE FAILED'}")
    for f in fails[:5]:
        print("   FAIL:", f)

    print()
    print("=== GEN-7 DIRECTED SEARCH ===")
    results = directed_search()

    print(f"\n--- k-way Shamir: adaptive w vs k separate powmods ---")
    print(f"  {'k':>2} {'bl':>4}  {'w*':>3} {'shamir-ops':>11} {'separate-ops':>13}  save")
    for key, row in results["shamir_k"].items():
        k, bl = key.split("_")
        print(f"  {k[1:]:>2} {bl[2:]:>4}  {row['w']:>3} {row['ops']:>11,} {row['separate']:>13,}  {100*row['save']:.1f}%")

    print(f"\n--- invmod: binary ext-GCD vs Fermat powmod ---")
    for pname, row in results["invmod"].items():
        print(f"  {pname:<10} extgcd={row['extgcd']:>14,}  fermat={row['fermat']:>16,}  extgcd faster {row['ratio']:.0f}x")

    print(f"\n--- batch inversion (crypto256) ---")
    for n_e, row in results["batch"].items():
        print(f"  n={n_e:>2}  batch={row['batch']:>14,}  individual={row['individual']:>14,}  save={100*row['save']:.1f}%")

    print(f"\n--- comb cache memory ---")
    for bl, row in results["comb_memory"].items():
        print(f"  bl={bl}: {row['bytes_per_entry']:,} B/entry, cap-64 total {row['cap64_bytes']:,} B")

    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "wide_alu_evolution_gen7.json"), "w") as f:
        json.dump({k: v for k, v in results.items()}, f, indent=2, default=str)
    print(f"\nwritten: {os.path.join(out, 'wide_alu_evolution_gen7.json')}")