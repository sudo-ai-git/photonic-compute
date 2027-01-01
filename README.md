# Photonic Compute

Photonic gate / ALU / quantum primitives plus a calibrated, phase-coherent **triage
engine** for security findings — with provenance on every decision. Deterministic,
no-LLM verification of photonic compute claims.

## What's here

- **Photonic primitives** — gate/ALU/quantum-compute building blocks (see `pcomp/`),
  implemented and verified as circuits and arithmetic.
- **Triage engine** (`photonic_triage_engine.py`) — replaces an earlier binary-template
  scorer that was unfit for real data (measured 22.5% agreement with engagement labels,
  many all-zero vectors, CRITICALs wrongly demoted). It uses calibrated, phase-coherent
  features and was cross-validated against held-out labels before being called a triage.
- **Provenance** (`photonic_provenance.py`) — records where each verdict came from.
- **CLI** (`cli.py`) — `cli.py verify` for gate/regression checks.

## Verification status (as of last recorded run)

- Engine selftest: **41/41** (includes a regression fix for a ~12h hang from an uncapped
  leave-one-out fold count).
- Fast gates (`test_triage_gates.py`): **30/30** (not slow).
- Slow/real-anchor gates: **31/31**.
- `cli.py verify`: **20/20**.

Numbers are updated in `LIGHT_AGENT_STATE.md` as work lands; the honest position is that
the suite is what it is at a given commit — check the state file for the current figure.

## Notes / known limits

- Triage accuracy is measured, not assumed; the earlier 22.5% agreement figure is
  documented as the reason the engine was rebuilt.
- A capped LOO (max folds) is used to keep the selftest terminating — full LOO on large
  fixtures is intentionally not run by default.

## Layout

| path | role |
|---|---|
| `photonic_triage_engine.py` | the triage engine + selftest |
| `cli.py` | verification CLI |
| `pcomp/` | photonic primitives |
| `tests/`, `test_triage_gates.py` | test suites |
| `LIGHT_AGENT_STATE.md` | running state / regression log |

## License

See the repository license file.