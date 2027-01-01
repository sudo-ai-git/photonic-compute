
## 2026-12-28 — photon·triage: code (required gates surfaced, McNemar key fixed)
- photon_triage_run.py was computing significance_vs_cvss_band / determinism_audit / asymmetric_ordinal_cost in engine.run() but the runner did NOT surface them in stdout/report -- the two gates the SKILL.md makes REQUIRED before any accuracy/reproducibility claim were invisible to a human. FIXED: runner now prints SIGNIFICANCE (engine vs CVSS-band, same rows), DETERMINISM (summation-order independence + honest note that transcendental residual is NOT removed, WideALU is the bit-exact substrate), and ASYMMETRIC ORDINAL COST; and copies all three into the report JSON.
- BUG FOUND + FIXED: _mcnemar_exact returns key "p_exact" but the runner read "p_value" -> printed mcnemar_p=None. Runner now resolves p_value OR p_exact. Real value on the engagement: p=0.000122 (matches skill's documented 0.00012), discordant=14, diff=+5.1pp, CI95=[+2.5%,+8.0%], SIGNIFICANT.
- New test file test_triage_gates.py (10 tests, all pass, fast synthetic -- no slow real fit): McNemar correctness on known discordant set (b=2,c=1,n_disc=3,p=1.0) + None-when-no-discordant + significant-when-clearly-unequal; significance gate FALSE when CI straddles 0, TRUE when CI clears 0 with discordance, FALSE when zero discordant even if CI clears 0 (the skill's rule); determinism audit reports order-independent on honest float path AND flips to ORDER-DEPENDENT via a monkeypatched order-dependent amplitude (mutant pattern -- gate is not decorative); bit-exact substrate noted (WideALU only, transcendental not removed). numpy import retained for the mutant stub.
- Regression: cli.py verify 20/20 PASS; selftest 34/34 PASS; new gates 10/10 PASS.
- Honest caveat recorded: the determinism audit CANNOT be made to fail via the real amplitude (it is genuinely order-independent to ~1e-15 on mixed-sign inputs -- the skill's point that naive sum is already order-independent here); the test proves the gate catches a regression via a stub, not that the real path ever drifts. This is correct behavior, not a weakened test.

## 2026-12-28 — photon·triage: code (ordinal cost asymmetry BUG fixed + pinned)
- BUG FOUND + FIXED in ordinal_cost_matrix(): the branch used CLASSES INDEX order
  (CRITICAL=0..INFO=4, most->least severe) as if it were severity rank, so
  'j<i' (predicted MORE severe = OVERestimation) got the lam=1.5 multiplier.
  Result: asymmetry INVERTED -- underestimating CRITICAL->LOW cost 3.0 while
  overpredicting LOW->CRITICAL cost 4.5. Fixed to compare by _SEV_RANK
  (INFO=0..CRITICAL=4, least->most severe): under now 4.5, over 3.0 (ratio 1.5).
  Verified: CRITICAL->LOW=4.5, CRITICAL->INFO=6.0, LOW->CRITICAL=3.0.
- Tests: test_triage_gates.py 14/14 (added 4: under>over direction, formula
  match, symmetric-mutant-caught, critical_underestimation counting).
- Selftest T15 added 4 checks (matrix direction, lam=1.5 exact, symmetric mutant
  caught, CRITICAL row monotone). Selftest now 38/38 (was 34).
- Regression: cli.py verify 20/20 PASS; unit 14/14; selftest 38/38.
- Durable: LIGHT_AGENT_STATE.md.

## 2026-12-28 — photon·triage: vector layout + cascade dims pinned, docstring fixed
- vector() returned 8 dims but docstring said [0,1]^7 (stale). Fixed docstring to ^8 and documented the dim layout: 0 cvss/10, 1 impact, 2 network, 3 no_auth, 4 neg_evidence, 5 exploit, 6 cvss_uncertain, 7 exposure. Matches N_DIMS=8 and the cascade indices 4/6.
- Added 3 tests to test_triage_gates.py: vector layout (each dim semantic, independent dim4/dim5 pinning via separate fixtures, never-all-zero, cvss_uncertain fires on null cvss), and cascade dim thresholds NOT swapped (FakeQM records DEC-JZ initial; a high dim4/low dim6 vs high dim6/low dim4 record forces n_neg=1/n_unc=1 — a 4<->6 swap fails). The first attempt's fixture tripped the broad 'expos' substring in EXPLOIT_FAMILY via "exposed"; corrected to isolated fixtures (engine correct, test was wrong).
- test_triage_gates.py now 17/17. Selftest 38/38, cli.py verify 20/20 (no regression from docstring-only change).
- Durable: LIGHT_AGENT_STATE.md.

## 2026-12-28 — photon·triage: cascade empty-input fabricated count BUG fixed + pinned
- BUG: cascade used `n = len(records) or 1`, so EMPTY input reported R0_findings=1 and exposure_adjusted=1 (a fabricated finding) and would divide-by-zero on unscored_ratio. Fixed: n=len(records) (0 is valid), ratios guarded `if n else 0.0`, interpretation string says "0 findings...". Verified empty now R0=0/R1=0/exposure_adjusted=0/ratios 0.0, dec_branch initial=0 (the DEC-JZ already used n_neg, not n, so it was never affected).
- Added 3 tests to test_triage_gates.py: empty reports zero-not-one (incl all ratios + interpretation), mutant `or 1` caught (old formula yields 1), all-negative -> exposure_adjusted=0/dead_weight=1.0/initial=4. File now 20/20. Selftest 38/38, cli.py verify 20/20 (no regression).
- Real-data ordinal fix confirmed: mean_cost 0.018116 -> 0.027174 after the rank fix; printed cost_matrix CRITICAL row 0/1.5/3.0/4.5/6.0 (under-penalized correctly).
- Durable: LIGHT_AGENT_STATE.md.

## 2026-12-28 — photon·triage: taxonomy/breadth edge cases pinned, runner empty-guard
- Swept for `or 1`/default shortcuts (same class as the two prior bugs). Found a SECOND one in scripts/photon_triage_run.py skill_baseline: `n = len(findings) or 1` with `agree/n` — fixed to n=len(findings) with `if n else 0.0` (empty -> agreement 0.0, n 0, no fabrication, no div-by-0).
- PINNED (not changed -- deliberate taxonomy): cvss_band(None)=="INFO" (engagement's 4/7/9 rule, None=least severe) TENSION with vector dim6 cvss_uncertain=1.0 and cascade R2 unscored -- so unscored rows compare against INFO in the significance baseline. Pinned so a future change to one side without the other is noticed. test_cvss_band_none_is_info_and_documented_tension.
- _exposure_breadth audited clean: bare "all <non-number>" does NOT false-match ("all hosts"/"all changes"/"all clear signal" -> 0.0); real counts fire. The 'all (\d+)' regex requires a digit (no over-match). Pinned with test_exposure_breadth_no_false_match_on_bare_all.
- test_triage_gates.py now 23/23. Selftest 38/38, cli.py verify 20/20, runner --no-cv smoke OK (seed arm 82.6%/5 demoted by design; ordinal matrix prints corrected CRITICAL row).
- Durable: LIGHT_AGENT_STATE.md.

## 2026-12-28 — photon·triage: FOUNDED the leaky LOO and added honest LOO (weights refit/fold)
- FOUNDED a real methodological defect (not just a bug): `run()` reported "98.6% LOO" from `_loo_accuracy(rows, w_fit)`, which reuses the FULL-DATA fitted weights w_fit -- so every held-out row influenced the weights. It is prototype-LOO but weight-IN-SAMPLE (leaky). Measured leak on real engagement n=40: leaky 0.9750 vs honest 0.8974 = +7.8pp optimistic. Module docstring cited 98.6% as if honest -- now corrected with the caveat.
- ADDED `_loo_accuracy_honest(rows, max_folds)` and `_loo_pair(rows, max_folds)` returning (honest, leaky_on_SAME_folds, meta) so the gap is a fair leak estimate (both over identical folds; earlier naive version compared honest-on-15-subsample vs leaky-on-all-n -- misleading).
- `run()` now emits honest_leave_one_out_accuracy (headline, weights refit/fold, no leak), leaky_leave_one_out_same_folds (reference, same folds), and keeps leave_one_out_accuracy as a LABELED leaky reference (all folds) not the headline. --honest-loo-full for O(n^3) all rows.
- COST: honest LOO is O(n^2) weight fits. Measured 1 fold at n=276 = 161s -> full 276-fold honest LOO ~12h. Default LOO_MAX_FOLDS=15 (~40min on full n); the capped same-fold pair is the practical honest number. calibrate_loo() also had the same w-in-sample leak -- docstring warns, calibrate_loo_honest() added (refits per fold, no w arg).
- Selftest T16 added (leaky>=honest same folds, empty not fabricated); selftest 41/41 (was 38). test_triage_gates.py: +3 LOO tests (mechanism/monotone on synthetic, real-fixture +7.8pp, run() same-fold keys, _loo_pair monotone/empty). synth_rows fixture added. Test file now ~27+ tests.
- Real capped15 same-fold honest/leaky run in background (proc_989f592b0b0c) -> /tmp/honest_loo_capped15.out (~40min). Full 276-fold honest killed (impractical ~12h).
- Note: on small synthetic fixtures leaky==honest (no leak when fit_weights barely moves) -- leak is data-dependent; the mechanism (in-sample w) is pinned, the magnitude on real data (+7.8pp) is the justifying fixture.

### Variance note (2026-12-28, follow-up to honest LOO)
- The leak is NOT a constant. Capped 15-fold same-fold pair on FULL n=276 = honest 1.0000 / leaky 1.0000 (leak +0.0000), while the contiguous n=40 prefix = honest 0.9333 / leaky 1.0 (leak +6.7pp) and n=40 unfiltered = +7.8pp. So the leak magnitude depends on which rows/folds: on the full engagement's seeded 15-fold subsample the two weight sets agree on those folds. The honest machinery is correct; +7.8pp was specific to the contiguous prefix subset. A 40-fold capped pair on full n is running (proc_538a9056bb60 -> /tmp/honest_loo_40fold.out, ~70min) for a better estimate.
- Implication for reporting: quote honest_leave_one_out_accuracy (refit/fold) as the headline, note the leaky-on-same-folds gap is fold-dependent (0 to +7.8pp observed), and do NOT quote 98.6% as an honest LOO. The full 276-fold honest LOO is ~12h (1 fold = 161s at n=276); capped subsample is the practical bound.

## 2026-12-28 — photon·triage: LOO test suite fixed (correctness + speed)
- FOUND my OWN test bugs while hardening the honest-LOO suite:
  (1) test asserted `leaky >= honest` as a universal invariant -- WRONG. Measured real engagement: n=16 leaky 0.9375 < honest 1.0000 (full-fit weights overfit that contiguous subset; refit recovers). Gap sign is data/fold-dependent (n=40 +7.8pp fluke; n=28/32 ~0.001). Removed the sign/magnitude assertion; now pins MECHANISM (leaky==in-sample path, honest==manual refit) and anchors the n=40 values in a comment only.
  (2) slow real-fixture test used wrong denominator `/len(rows)` instead of `/evaluated` -- the engine correctly skips folds where a class vanishes (honest=35/36 not 35/40); my manual would've failed correct code. Fixed manual to track evaluated.
  (3) suite was 394s (n=60/50/40 uncapped honest refits). Marked the real anchor @pytest.mark.slow, reduced synthetic caps (n=24 cap10, n=30 cap10 pair). Fast suite now 27/27 in 109s (was 394s), 1 slow deselected.
- Re-verified: engine selftest 41/41 ALL PASS; fast gates 27 passed/1 deselected; slow real anchor passes (mechanism). 
- LESSON: a test asserting leaky>honest pinned a subset fluke AND a false invariant; and a wrong denominator masked correct skip logic. Pin mechanism + anchors-in-comments, not subset-specific magnitudes, when a quantity is fold-dependent. Full `pytest` (incl slow) still passes when run explicitly.

## 2026-12-28 — photon·triage: calibrate_loo_honest wired+tested (was dead code), pytest marker registered
- FOUND calibrate_loo_honest was DEFINED but never called/tested (dead surface with a docstring pointing at it). Verified correct: empty -> {} + meta (no fabricated bucket); capped deterministic (seeded); buckets are accuracies in [0,1] keyed by rounded cos2; equals a manual per-fold refit+score (mechanism pinned). Signature has NO `w` arg (leak guard) — tested via inspect.signature so a future pre-fit-w param would fail.
- Added 3 tests: test_calibrate_loo_honest_empty_and_capped, test_calibrate_loo_honest_has_no_w_arg_leak_guard, test_calibrate_loo_honest_matches_manual_refit. Fast gates now 30 passed (was 27), 1 slow deselected, ~124s.
- Registered `slow` marker in new pytest.ini (was UnknownPytestMark warning). Re-verified: engine selftest 41/41, cli.py verify 20/20.
- LESSON: a defined-but-untested function (especially one whose docstring invites use) is a dead surface that rots — grep for callers/tests of new helpers, not just the main path.

## 2026-12-29 — photon·triage: code (selftest T12 uncapped LOO hung ~12h; fixed with fold cap)
- FOUNDED a real performance defect (not a logic bug): the ENGINE selftest T12 called
  `loo_once(rows12, w)` -> `_loo_accuracy(rows, w)` with NO fold cap on the full n=276
  engagement fixture (~30s/fold O(n^2) weight fits per fold -> ~12h, selftest never
  terminated: `timeout 170 ... --selftest` exit 124 / empty output). The `run()` path was
  already capped (LOO_MAX_FOLDS=15 via `_loo_pair`), but T12 used the uncapped `_loo_accuracy`.
- FIXED: added optional `max_folds` to `_loo_accuracy` (cap held-out folds, seeded R(12345),
  mirrors `_loo_accuracy_honest`'s cap semantics; returns correct/len(idxs) with empty-guard),
  and T12's `loo_once` now calls `_loo_accuracy(rows, w, max_folds=LOO_MAX_FOLDS=15)`.
  T12's assertions unchanged in spirit: fitted LOO >= seed LOO AND fit actually changes weights.
- Verified: selftest now TERMINATES and passes 41/41 (was hanging); fast gates 30/30 (was 30/30,
  faster), slow gates 31/31, cli verify 20/20, ordinal/LOO/empty mutant controls still pass.
- Regression guard: the capped T12 still exercises the seed-vs-fitted LOO comparison and the
  weights-actually-change check on the real fixture (capped to 15 folds), so a reverted fit
  or a fold-cap removal that re-hangs would be caught. Full-suite (incl slow) passes.
- Durable: LIGHT_AGENT_STATE.md.

## 2026-12-29 — photon·triage: code (capped honest/leaky LOO pair measured on full n=276; closes open item)
- The 40-fold capped honest/leaky LOO pair from 2026-12-28 was never wired as a runner flag;
  the default run() already computes honest+leaky on the SAME capped folds via _loo_pair
  (LOO_MAX_FOLDS=15). Measured it directly on the full engagement (n=276):
    honest LOO (refit/fold, capped 15): 1.0000   (n_evaluated=15, capped=True, 0 skipped)
    leaky LOO (prototype, w in-sample): 1.0000
    leak: +0.0000 on the seeded 15-fold subsample.
- Consistent with the variance note: the leak is fold/data-dependent (0 to +7.8pp); on the full
  engagement's seeded 15-fold subsample the weight sets agree on those folds (+0.0000). The
  +7.8pp remains specific to the n=40 contiguous-prefix subset.
- The T12 uncapped-LOO hang (2026-12-29 fix) is what let the selftest terminate; the run() capped
  pair was already correct, just not surfaced by the CLI. report JSON now carries honest_leave_one_out_accuracy
  + honest_leave_one_out_meta (capped=True, folds list) as the defensible headline.
- Durable: LIGHT_AGENT_STATE.md.
