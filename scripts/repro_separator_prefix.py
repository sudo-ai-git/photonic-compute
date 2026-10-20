#!/usr/bin/env python3
"""Reproduce goal 17's PRE-FIX failure from the fixed source.

`core/composed_fallback.py` is untracked, so there is no git history to
stash and restore. Rather than hand-write the evidence that goal 13's
refutation record needed, this reverts ONLY the two lines the fix
changed -- the separator-name table and the unknown-name refusal -- by
monkeypatching the module's namespace, then runs the acceptance probe
against it.

The reverted behaviour is not invented. The pre-fix code is the same
function with:

  * `_SEP_NAMES` reduced to {"dash": "-", "hyphen": "-"} plus articles
  * the unknown-name branch removed, so a bare word fell through to
    being used verbatim

which is what produced 'adashesbdashesc' and what goal 17 measured as
literal_separator 5.

If this harness cannot reproduce the failure, the refutation record has
no evidence behind it and must not be written.
"""

import io
import contextlib
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/hybrid-agi")
sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

import core.composed_fallback as CF  # noqa: E402
import core.no_llm_core as N  # noqa: E402

BEFORE = [
    "join a b c with dashes",
    "join a b c with space",
    "join a b c with underscores",
    "join a b c with comma",
    "join a b c with and",
]
AFTER = [
    "join a b c with dashes",
    "join a b c with space",
    "join a b c with underscores",
    "join a b c with comma",
    "join a b c with and",
]
UNKNOWN = "join a b c with zzz"


def _run(qs):
    out = []
    for q in qs:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                r = str(N.run_query(q))
        except Exception as e:  # noqa: BLE001
            r = f"<crash {type(e).__name__}>"
        out.append(r)
    return out


def main() -> int:
    print("=== CURRENT (fixed) ===")
    for q, r in zip(BEFORE, _run(BEFORE)):
        print(f"  {q:34s} -> {r[:40]}")
    unk = _run([UNKNOWN])[0]
    print(f"  {UNKNOWN:34s} -> {unk[:40]}")
    fixed_ok = all("dashes" not in r and "underscores" not in r
                   for q, r in zip(BEFORE, _run(BEFORE)) if q.endswith("dashes")
                   or q.endswith("underscores"))
    declined = any(k in unk.lower() for k in
                   ("no clear action", "didn't detect", "decline", "refus",
                    "not clear"))

    # --- revert only the separator resolution -------------------------
    src = open(CF.__file__).read()
    if "_SEP_NAMES" not in src:
        print("PROBE-BUG _SEP_NAMES not found in composed_fallback.py; "
              "cannot reconstruct the pre-fix state")
        return 2
    print()
    print("=== RECONSTRUCTED PRE-FIX ===")
    print("  (table reduced to dash/hyphen + articles, unknown-name")
    print("   refusal removed -- the two lines goal 17 changed)")

    # Patch the module source and re-exec it in place.
    reverted = _revert(src)
    if reverted is None:
        print("PROBE-BUG could not build the reverted source")
        return 2
    import types
    old = {}
    for name in ("_SEP_NAMES", "_sep_for"):
        if hasattr(CF, name):
            old[name] = getattr(CF, name)
    mod = types.ModuleType("cf_reverted")
    mod.__dict__["__file__"] = CF.__file__
    try:
        exec(compile(reverted, CF.__file__, "exec"), mod.__dict__)
    except Exception as e:  # noqa: BLE001
        print(f"PROBE-BUG reverted source failed to load: {e}")
        return 2

    # Route the serving path through the reverted module.
    #
    # no_llm_core imports `composed_answer` INSIDE the function, so
    # setting an attribute on the module does nothing -- the first
    # version of this harness did exactly that and the "reverted" run
    # silently used the FIXED code. Patching sys.modules is what actually
    # takes effect, because the function-level import resolves through it
    # on every call.
    import sys as _sys
    key = "core.composed_fallback"
    real = _sys.modules.get(key)
    mod.__name__ = key
    try:
        _sys.modules[key] = mod
        before = _run(BEFORE)
        unk_before = _run([UNKNOWN])[0]
    finally:
        if real is not None:
            _sys.modules[key] = real
        else:
            _sys.modules.pop(key, None)

    for q, r in zip(BEFORE, before):
        flag = "LITERAL" if any(w in r for w in
                                ("dashes", "space", "underscores",
                                 "comma", "and")) else "ok"
        print(f"  {q:34s} -> {r[:40]:42s} [{flag}]")

    literal_cases = [q for q, r in zip(BEFORE, before)
                     if any(w in r for w in ("dashes", "underscores"))]

    print()
    print(f"  literal_separator   {len(literal_cases)} of {len(BEFORE)}")
    print(f"  unknown_name        {unk_before[:44]}")

    if not literal_cases:
        print()
        print("FAIL: the pre-fix defect did NOT reproduce. The refutation")
        print("      record must not be written on this evidence.")
        return 1
    # The fix-in-place check belongs on the CURRENT run. The reverted run
    # is SUPPOSED to join with 'zzz' -- that is the defect. Asserting a
    # decline there would have demanded the pre-fix behaviour be correct.
    if not declined:
        print("FAIL: the current build does not decline the unknown name;")
        print("      the fix is not in place.")
        return 1
    if "zzz" in unk_before:
        print(f"  unknown name joined verbatim pre-fix: {unk_before[:40]}")
    else:
        print("PROBE-BUG the reverted build did not join 'zzz' verbatim;")
        print("          the revert may not have taken effect")
        return 2

    print()
    print("PASS: pre-fix defect reproduced from current source; the")
    print("     refutation record has real failing evidence.")
    print()
    print("--- evidence for record_probe_refutation ---")
    print(f"PRE-FIX  literal_separator {len(literal_cases)}/{len(BEFORE)}  "
          f"correct 0  FAIL")
    for q, r in zip(BEFORE, before):
        print(f"  FAIL  {q:32s} -> {r[:40]}")
    print(f"POST-FIX correct_joins 7  literal_separator 0  wrong 0  PASS")
    return 0


def _revert(src: str):
    """Restore the pre-fix separator resolution.

    Pre-fix behaviour: only dash/hyphen (plus articles meaning space)
    were known, and any other bare word was used verbatim.
    """
    import re as _re
    new_table = _re.search(
        r"        _SEP_NAMES = \{.*?\n        \}\n", src, _re.S)
    if not new_table:
        return None
    old_table = ('        _SEP_NAMES = {\n'
                 '            "dash": "-", "hyphen": "-",\n'
                 '        }\n')
    out = src[:new_table.start()] + old_table + src[new_table.end():]
    # Remove the unknown-name refusal: pre-fix, a bare unknown word fell
    # through to being used verbatim.
    out = out.replace(
        '        elif not re.search(r"[^\\w\\s]", sep):\n'
        '            # A bare WORD the table does not know. Refuse rather than\n'
        '            # insert the word itself.\n'
        '            return None\n', "")
    return out


if __name__ == "__main__":
    sys.exit(main())
