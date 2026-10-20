#!/usr/bin/env python3
"""Probe: is EVERY code-emitting stage gated, or only the ones we hit?

WHY THIS EXISTS
---------------
C-CODE-SUBSTITUTION took THREE rounds and two of them produced no
measurable change at all. The fix sequence was:

    helper fixed            -> substitution still 1/8
    _has_input removed      -> substitution still 1/8
    nl_to_code gated        -> substitution 0/8

The first two rounds were confidently wrong about which stage emitted the
answer. A stack-trace spy showed the response had simply moved to the
NEXT emitter down. There are at least SEVEN code-emitting stages in
core/no_llm_core.py, the inline comments tracked four, and TWO had no
gate at all (run_self_improving, nl_to_code) — both found only by
chasing a single failing query through the pipeline.

That is the defect this claim measures. Gating emitters in the order a
failing query happens to reach them cannot terminate: each round closes
one hole and exposes the next, and the measurement stays flat while you
edit confidently in the wrong place.

WHAT IT MEASURES
----------------
Structural, not behavioural. For every call site of every known code
generator, is a gate consulted nearby?

  total_sites   generator call sites found
  gated_sites   those preceded by a may_emit_code/wants_artifact gate
  ungated       the remainder, listed individually
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
SERVING = HYB / "core" / "no_llm_core.py"
HELPER = HYB / "core" / "intent.py"

# Every function observed returning implementation source to the caller.
GENERATORS = [
    "synthesize_algorithm",
    "nl_to_code",
    "generate_python",
    "run_self_improving",
    "search_recipes",
]

# Floor on the call-site inventory, for the health gate below. Measured
# 10 on 2026-09-28. Set BELOW the true count on purpose: a new emitter
# should not require editing this constant, but a probe that has lost
# most of its matches must refuse to report "every site is gated".
MIN_SITES = 8

GATE_TOKENS = ("may_emit_code", "wants_artifact", "_may_emit",
               "asks_for_result", "has_operands", "is_computational_imperative")

# The local guard flags. A site may legitimately be gated by an `if`
# over these instead of calling the helper inline — the flags are ASSIGNED
# from core/intent.py just above the call, so the branch is still
# consulting the shared gate, just one step removed.
#
# This list exists because the first version of this probe credited only
# direct helper calls and reported 6/10 sites ungated — including two that
# had just been gated, and which the behavioural probe
# (probe_code_substitution) confirmed fixed at 0/8. The probe was
# measuring an implementation style, not the property, and would have
# sent the next round of work at the wrong six places.
LOCAL_FLAGS = ("_wants_code", "_names_algo", "_imperative",
               "_wants_example", "_wants_py", "_names_py")

# Generators are invoked inside small guarded blocks. 12 lines was too
# tight: at these sites the flags are assigned from the helper, then the
# branch and the call follow, which spans ~20 lines.
WINDOW = 30


def main() -> int:
    if not SERVING.exists() or not HELPER.exists():
        print("FAIL: expected files not found")
        return 2
    lines = SERVING.read_text().splitlines()

    total, gated, ungated = 0, 0, []
    for gen in GENERATORS:
        for i, line in enumerate(lines):
            # A real call, not the word in a comment or an import.
            code = line.split("#", 1)[0]
            if gen not in code or "import" in code:
                continue
            if not re.search(rf"\b{re.escape(gen)}\s*\(", code):
                continue
            total += 1
            lo = max(0, i - WINDOW)
            # Strip comment lines so a mention in prose cannot count, and
            # keep only real code: a GATE_TOKEN assigned from the helper,
            # or an `if` over the local flags that were assigned from it.
            window_code = "\n".join(
                l.split("#", 1)[0] for l in lines[lo:i])
            direct = any(t in window_code for t in GATE_TOKENS)
            via_flags = bool(re.search(
                r"if\s+[^:]*\b(?:" + "|".join(re.escape(f) for f in LOCAL_FLAGS)
                + r")\b", window_code))
            if direct or via_flags:
                gated += 1
            else:
                ungated.append((gen, i + 1))

    all_gated = total > 0 and not ungated
    print(f"total_sites  {total}")
    print(f"gated_sites  {gated}")
    print(f"ungated      {len(ungated)}")
    for gen, ln in ungated:
        print(f"  UNGATED  {gen}() at line {ln}")
    if not ungated:
        print("  every code-emitting call site consults the shared gate")

    # ------------------------------------------------------ health gate
    #
    # `total > 0` was the original guard and it is far too weak. This
    # probe's FAILING result is "ungated: 0", so an instrument that
    # silently stopped finding call sites would report the PASSING
    # number. Shrinking the WINDOW, renaming a generator in GENERATORS, or
    # pointing SERVING at the wrong file all produce
    #     total_sites 0 ... PASS
    # which is indistinguishable from the healthy state it is imitating.
    #
    # This is the same class as the probe_single_source escaped-pipe bug,
    # where a regex matching nothing returned helper=0 serving=0 — and
    # zero duplicates is the PASSING result for a single-source claim.
    #
    # Two independent floors, because either alone is satisfiable by
    # accident:
    #   1. total_sites must meet MIN_SITES — the inventory cannot shrink
    #      silently. Measured 10 on 2026-09-28.
    #   2. EVERY generator must be seen at least once — a probe that
    #      finds 10 sites of one generator and none of the rest is not
    #      measuring coverage of call sites, it is measuring one function.
    generators_seen = {gen for gen in GENERATORS
                       if any(re.search(rf"\b{re.escape(gen)}\s*\(", l.split("#", 1)[0])
                              and "import" not in l.split("#", 1)[0]
                              for l in lines)}
    missing_gen = [g for g in GENERATORS if g not in generators_seen]

    probe_health = True
    if total < MIN_SITES:
        print(f"PROBE-BUG total_sites {total} < MIN_SITES {MIN_SITES}: the "
              f"call-site inventory shrank or the parser stopped matching. "
              f"Refusing to score — 'ungated 0' is this probe's PASSING "
              f"result, so an empty inventory manufactures a green ledger.")
        probe_health = False
    if missing_gen:
        print(f"PROBE-BUG generators never found in the serving source: "
              f"{', '.join(missing_gen)}. The inventory is not complete, so "
              f"'every site is gated' would be a statement about a subset.")
        probe_health = False

    all_gated = all_gated and probe_health
    print(f"probe_health  {probe_health}")
    print("PASS" if all_gated else "FAIL")
    return 0 if all_gated else 1


if __name__ == "__main__":
    raise SystemExit(main())
