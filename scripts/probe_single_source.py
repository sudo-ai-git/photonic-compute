#!/usr/bin/env python3
"""Probe: does the intent decision have a SINGLE definition?

WHY THIS EXISTS
---------------
Six code-emitting stages grew in core/no_llm_core.py. Five carried their
own hand-copied regex blocks; the sixth (an ungated `run_self_improving`
catch-all) carried none and answered every query it was reached with. The
inline comments tracked four emitters, not six.

The drift was then MEASURED on 2026-09-28: the three hand-copied blocks
in run_query() disagree with the shared core/intent.py helper on 2 of 16
queries. Both disagreements are in the loose direction — the local
blocks would permit code emission where the helper forbids it — and both
are harmless only because an earlier arithmetic or comparison stage
answers those queries first.

"Harmless because stage ordering catches it" is not a safety property.
It is the same accident class as the ungated catch-all: correct today,
because of an unrelated code path, with nothing asserting it.

WHAT IT MEASURES
----------------
This is a STRUCTURAL claim, not a behavioural one. Behavioural probes
(probe_intent_parity) already pass, so they cannot see duplication that
is currently masked. What must hold is that the discriminator is defined
in exactly one place.

  definition_sites   occurrences of the intent discriminator's regex
                     fragments across the serving path. Duplicated
                     definitions drift; the count is the tell.
  single_source      core/intent.py defines it, no_llm_core.py delegates

It deliberately does NOT re-implement the guard to compare against. A
probe that transcribed the local blocks would itself be a third copy,
and would drift the same way.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HYB = Path("/home/sudoshellz/Documents/hybrid-agi")
CORE = HYB / "core"
HELPER = CORE / "intent.py"
SERVING = CORE / "no_llm_core.py"

# Fragments unique to the intent discriminator. Deliberately narrow:
# these are the words that encode "asks for a result" and "computational
# imperative", which no unrelated code path should contain.
#
# NOTE: unescaped pipes. These are matched as PLAIN TEXT, not as regex —
# an escaped \| inside a raw string is a literal backslash followed by a
# pipe, which matches nothing. That bug made this probe report
# definition_sites 0 in both files on its first run, i.e. it appeared to
# pass a check it had never performed.
_FRAGMENTS = [
    "compute|calculate|evaluate|work out",
    "sort|search|find|reverse|shuffle|dedup",
    "edit ?distance|levenshtein",
]


def _count(path: Path, fragment: str) -> int:
    try:
        text = path.read_text()
    except OSError:
        return -1
    return text.count(fragment)


def main() -> int:
    if not SERVING.exists() or not HELPER.exists():
        print("FAIL: expected files not found "
              f"(serving={SERVING.exists()} helper={HELPER.exists()})")
        return 2

    helper_sites = sum(_count(HELPER, f) for f in _FRAGMENTS)
    serving_sites = sum(_count(SERVING, f) for f in _FRAGMENTS)

    # Does the serving path actually CALL the helper?
    delegates = bool(re.search(r"may_emit_code|wants_artifact",
                               SERVING.read_text()))

    single_source = helper_sites > 0 and serving_sites == 0 and delegates

    print(f"definition_sites  helper={helper_sites} serving={serving_sites}")
    print(f"delegates         {delegates}")
    print(f"single_source     {single_source}")
    if serving_sites:
        print(f"  DUPLICATED: {serving_sites} discriminator definition(s) "
              "still live in core/no_llm_core.py")
        for f in _FRAGMENTS:
            n = _count(SERVING, f)
            if n:
                first = SERVING.read_text()
                idx = first.find(f)
                line = first[:idx].count("\n") + 1
                print(f"    x{n}  line ~{line}  {f[:40]}")
    print("PASS" if single_source else "FAIL")
    return 0 if single_source else 1


if __name__ == "__main__":
    raise SystemExit(main())
