# CI Test Profiles (Rule #29)

Three test-intensity profiles govern how much optional testing runs at each
stage of the development lifecycle.  Essential tests (9 blockers) always run
regardless of profile.

## Profiles

| Profile     | When                        | Time budget | Hypothesis | Monte Carlo | MCAP replay |
|-------------|-----------------------------|-------------|------------|-------------|-------------|
| **quick**   | Every PR (pre-merge gate)   | < 10 min    | 100 ex.    | N=100       | 5 files     |
| **ci**      | Nightly + PRs ≥ 500 LOC     | < 60 min    | 1,000 ex.  | N=1,000     | 30 files    |
| **thorough**| Release-gate only (tag)     | < 4 h       | 10,000 ex. | N=10,000    | 91 files    |

## Selection

Hypothesis profiles are configured in `py_glue/tests/property/conftest.py`
and selected via:

1. `--hypothesis-profile=<name>` pytest flag
2. `JIHAD_HYPOTHESIS_PROFILE=<name>` environment variable
3. Default = `quick`

## Essential Tests (9 — always blocker for DAL ≥ B)

| # | Test                              | Rule   | Scope                                    |
|---|-----------------------------------|--------|------------------------------------------|
| 1 | Adversarial fixture               | #12    | per algorithm modified in session        |
| 2 | Industry baseline anchor          | #19    | per algorithm new/modified               |
| 3 | 4-axis parity                     | R2     | per math/EKF/control change              |
| 4 | Wire-level schema parity          | #14    | per cross-boundary POST affected         |
| 5 | Acceptance metrics 8/8            | #17    | per controller/estimator release         |
| 6 | Fault-injection                   | #13    | per exception path new in DAL ≥ B        |
| 7 | Mission journey e2e               | #5     | per release (not necessarily per session)|
| 8 | Physics compatibility             | #18    | per `applicable_classifications` change  |
| 9 | Reproducibility                   | #20    | per flight binary change                 |

## Session Closure Template

Every session closure note should use `docs/templates/session_closure.md` and
include the `## Tests` block with explicit checkboxes for the 9 essentials
plus the optional profile used.

## References

- `py_glue/tests/property/conftest.py` — Hypothesis profile registration
- `tools/check_session_test_coverage.py` — advisory gate for DAL ≥ B coverage
- `.github/workflows/test.yml` — CI workflow (currently monolithic; profile
  split into `pr-fast` / `nightly` / `release-gate` is a follow-up)
