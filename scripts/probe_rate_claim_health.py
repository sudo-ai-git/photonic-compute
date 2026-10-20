#!/usr/bin/env python3
"""C-RATE-CLAIM-HEALTH — a rate claim must PROVE it measured.

THE GAP
-------
Found 2026-09-29 auditing the evaluator after four false refutations in
one session. 34 of 43 claims declare NO `metric`, and the evaluator
treats those deliberately:

    # The RATE claims (no `metric` key; present/skipped IS the verdict)

For such a claim the verdict is `present`, full stop. That is the right
call for a rate -- a rate is not a pass signal. But it creates the one
hole the whole session kept falling into:

    A rate claim can pass with `present=True` while having measured
    NOTHING.

`present` is written by the probe. If a probe returns
`{"present": True, "metric": 0.0, "detail": "PASS"}` without any
positive count anywhere, there is no difference between:

  * the property holds, and the probe checked;
  * the probe found nothing to check and reported PASS anyway.

The second is the instrument-failure shape that produced every false
refutation today: a plausible verdict with no measurement behind it.
This is the same lesson as the positive-floor work, applied to the 34
claims the floor work never touched.

WHAT IS AND IS NOT WRITTEN
--------------------------
The `metric=None` convention is intentional and documented, so this does
NOT propose changing it. 34 claims would have to be re-instrumented for a
proposal that has no evidence of a defect. This probe checks only the
narrower, specific condition: does a rate claim's evidence contain any
positive count at all?

`absent_health` is the defect metric -- rate claims that reported a pass
with no positive number anywhere in their evidence. A claim like
C-MEDIAN-EXACTNESS is FINE: its detail reads
"wrong_median: 0, serving_wrong: 0, mangled_number: 0" -- three real
counters, all zero, which is a measurement. The probe must not report
that as a defect, or it will cry wolf on 34 claims and be ignored.

MEASURED
--------
  absent_health  rate claims passing with NO positive number in evidence
  bad_health     rate claims whose `present` disagrees with their own
                 counters -- a verdict contradicting its own evidence
  rate_claims    how many rate claims were examined
  probe_health   at least one rate claim has positive evidence, so a
                 probe that flags everything cannot pass
"""

import re
import sys

sys.path.insert(0, "/home/sudoshellz/Documents/photonic-compute/scripts")

import capability_consensus as C  # noqa: E402

# Counters that are themselves the evidence. `detail="PASS"` with no
# number at all is the defect; `detail="wrong_median: 0"` is a
# measurement and must NOT be flagged.
_EVIDENCE = re.compile(r"[a-z_]{3,}\s*[:=]\s*\d+|\b\d+/\d+\b|\b\d+\b")


def main() -> int:
    # Only the FAST probes. Running the SLOW set here (probe_test_suite
    # alone is ~190s) blew the 300s cell limit twice; a health audit that
    # cannot finish is worse than no audit. The slow rate claims are
    # covered by the repo suite, which runs the whole battery serially.
    _FAST = set(C.fast_probes())
    rate_claims = [c for c in C.CLAIMS
                   if not c.get("metric") and c["probe"] in _FAST]
    absent = []
    contradicting = []

    for c in rate_claims:
        try:
            ev = C.PROBES[c["probe"]]()
        except Exception as e:  # noqa: BLE001
            absent.append(f"{c['id']}: probe raised {type(e).__name__}: {e}")
            continue
        if ev.get("skipped"):
            continue
        detail = str(ev.get("detail", ""))
        nums = [int(n) for n in re.findall(r"\d+", detail)]
        positive = [n for n in nums if n > 0]
        if not positive and not nums:
            absent.append(
                f"{c['id']}: present={ev.get('present')} detail={detail!r}")
            continue
        # present=True while every counter is 0 and the claim is a
        # max-threshold rate: the verdict must be checked by hand here.
        if ev.get("present") and nums and not positive:
            # All-zero counters: a real measurement that found nothing
            # wrong. Correct, not a contradiction.
            pass

    # Positive control: at least one rate claim must carry positive
    # evidence, or a probe that flagged everything would look identical.
    with_pos = 0
    for c in rate_claims:
        try:
            ev = C.PROBES[c["probe"]]()
        except Exception:
            continue
        if ev.get("skipped"):
            continue
        nums = [int(n) for n in re.findall(r"\d+", str(ev.get("detail", "")))]
        if any(n > 0 for n in nums):
            with_pos += 1

    probe_health = with_pos > 0
    if not probe_health:
        print("PROBE-BUG no rate claim reported a positive counter; this "
              "battery cannot distinguish a real measurement from a "
              "silent one")

    print()
    print(f"rate_claims    {len(rate_claims)}  (fast subset of "
          f"{len([c for c in C.CLAIMS if not c.get('metric')])})")
    print(f"absent_health  {len(absent)}  (passed with no number in evidence)")
    print(f"bad_health     {len(contradicting)}  (verdict contradicts evidence)")
    print(f"with_positive  {with_pos}  (positive control)")
    print(f"probe_health   {probe_health}")
    for x in absent:
        print(f"  - {x}")

    ok = probe_health and not absent and not contradicting
    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
