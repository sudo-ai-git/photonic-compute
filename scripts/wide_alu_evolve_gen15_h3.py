#!/usr/bin/env python3
"""Wide-ALU evolution — GEN-15 H3: adversarial audit (2026-09-24).

div (nonrestoring), powmod2/powmodk (Shamir), comb-cache dispatch state
machine — vs Python ground truth. READ-ONLY on wide_alu.py.
"""

import random
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi/core")
from wide_alu import WideALU  # noqa: E402

R = random.Random(20260924)
alu = WideALU(bits=1024)
mask = alu.mask
fails = []
counts = {}


def check(target, ok, detail=""):
    counts[target] = counts.get(target, 0) + 1
    if not ok:
        fails.append((target, detail))


# ---- (1) div ---------------------------------------------------------------
for t in range(400):
    w = R.choice([32, 64, 128, 256, 512, 1024])
    a = R.getrandbits(w)
    b = R.getrandbits(R.choice([32, 64, 128, 256, 512, 1024])) or 1
    q, r = alu.div(a, b)
    wq, wr = divmod(a, b)
    check("div", (q, r) == (wq, wr), f"a={a} b={b} got=({q},{r}) want=({wq},{wr})")
    check("div", q * b + r == a and 0 <= r < b, f"property a={a} b={b}")
edges = [(5, 1), (7, 7), (5, 8), (0, 7), (2**64, 2**32), (mask, mask),
         (mask, 2**1000 - 1 if False else 3), (0, 0)]
for a, b in edges:
    if b == 0:
        try:
            alu.div(a, b)
            check("div-edge", False, f"no raise b=0")
        except ZeroDivisionError:
            check("div-edge", True)
        continue
    q, r = alu.div(a, b)
    check("div-edge", (q, r) == divmod(a, b), f"a={a} b={b}")
# inputs exceeding the mask
for t in range(20):
    a = R.getrandbits(1400)
    b = R.getrandbits(700) or 1
    q, r = alu.div(a, b)
    check("div-mask", (q, r) == divmod(a & mask, b & mask), f"overflow a={a} b={b}")

# ---- (2) powmod2 / powmodk -------------------------------------------------
def gt_multi(bs, es, m):
    r = 1
    for b, e in zip(bs, es):
        r = (r * pow(b, e, m)) % m
    return r

for t in range(400):
    w = R.choice([32, 64, 128, 256, 512, 1024])
    m = R.getrandbits(w) | 1
    if m < 2:
        m = 3
    b1, b2 = R.randrange(m), R.randrange(m)
    e1 = R.getrandbits(R.choice([4, 16, 64, 256, 512]))
    e2 = R.getrandbits(R.choice([4, 16, 64, 256, 512]))
    got = alu.powmod2(b1, e1, b2, e2, m)
    check("powmod2", got == gt_multi([b1, b2], [e1, e2], m),
          f"b1={b1} e1={e1} b2={b2} e2={e2} m={m}")
    if t % 4 == 0:
        bs = [R.randrange(m) for _ in range(R.choice([1, 3, 4, 5]))]
        es = [R.getrandbits(R.choice([4, 64, 256, 1024])) for _ in bs]
        got = alu.powmodk(bs, es, m)
        check("powmodk", got == gt_multi(bs, es, m), f"bs={bs} es={es} m={m}")
# edges
edge_cases = []
for m in (2, 3, 15, 16, 2**64, 2**127 - 1, 2**256 - 2**32 - 977):
    for (b1, e1, b2, e2) in [(0, 0, 5, 3), (0, 5, 5, 0), (1, 999, 1, 1),
                             (m, 3, 2, 2), (2, 1, 3, 1), (5, 0, 0, 0),
                             (m - 1, 2, m - 1, 3)]:
        edge_cases.append((b1 % max(m, 1), e1, b2 % max(m, 1), e2, m))
# non-coprime wNAF fallback: m=15, base 5 and 10
edge_cases += [(5, 7, 10, 9, 15), (10, 100, 5, 3, 15), (5, 3, 5, 3, 15)]
# same base twice (comb-scan path)
g = 3
m = 2**127 - 1
edge_cases += [(g, 55, g, 66, m), (g, 66, g, 55, m)]
for b1, e1, b2, e2, m in edge_cases:
    got = alu.powmod2(b1, e1, b2, e2, m)
    check("powmod2-edge", got == gt_multi([b1, b2], [e1, e2], m),
          f"b1={b1} e1={e1} b2={b2} e2={e2} m={m}")
# m=1 and negative exp contract
check("contract", alu.powmod(5, 0, 7) == 1, "exp=0")
check("contract", alu.powmod(5, -5, 7) == 1, "exp<0")
check("contract", alu.powmod(5, 3, 1) == 0, "m=1")
check("contract", alu.mulmod(5, 5, 1) == 0, "mulmod m=1")
try:
    alu.mod(5, 0)
    check("contract", False, "mod b=0 no raise")
except ZeroDivisionError:
    check("contract", True)
# mod with b multiple of 2^bits
check("contract", alu.mod(5, 1 << 1024) == 5, "b=2^bits")
# k=1 and empty
check("powmodk-edge", alu.powmodk([7], [5], 13) == pow(7, 5, 13), "k=1")

# ---- (3) comb-cache state machine ------------------------------------------
WideALU._comb_cache.clear()
g1, m1 = 3, 2**127 - 1
e1 = R.getrandbits(128) | (1 << 127)
for phase in range(3):  # mark, build, scan
    got = alu.powmod(g1, e1, m1)
    check("comb-sm", got == pow(g1, e1, m1), f"phase={phase}")
e2 = e1 | (1 << 200)  # larger exponent: extension
got = alu.powmod(g1, e2, m1)
check("comb-sm", got == pow(g1, e2, m1), "extension")
# LRU churn: 40 pairs interleaved
pairs = [(R.randrange(2, 1000), R.choice([2**61 - 1, 2**89 - 1, 2**107 - 1, 2**127 - 1]))
         for _ in range(40)]
for cycle in range(4):
    for (b, m) in pairs:
        e = R.getrandbits(64) | (1 << 63)
        got = alu.powmod(b, e, m)
        check("comb-lru", got == pow(b, e, m), f"b={b} m={m} e={e} cycle={cycle}")
check("comb-lru", WideALU._comb_bytes() <= 512 * 1024, "byte budget exceeded")

# ---- report ------------------------------------------------------------------
print("=" * 78)
print("GEN-15 H3: ADVERSARIAL AUDIT (in-process)")
print("=" * 78)
for target in sorted(counts):
    print(f"  {target:14s} {counts[target]} checks")
print(f"  TOTAL         {sum(counts.values())} checks, {len(fails)} failures")
for target, detail in fails[:10]:
    print(f"  FAIL [{target}] {detail}")
print("VERDICT:", "AUDIT CLEAN" if not fails else f"BUGS FOUND ({len(fails)})")
sys.exit(1 if fails else 0)
