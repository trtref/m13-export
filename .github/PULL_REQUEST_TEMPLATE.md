<!--
JIHAD project PR template — assembled from the 19 AGENTS.md rules
(see /home/yoga/FULL/m13/AGENTS.md §1). Each block below maps to a
specific Rule; delete the blocks that genuinely do not apply, but
do NOT delete a block just because you didn't think about it.
-->

## Summary

<!-- 1-3 bullets describing what changed at a behavioural level (not
file-by-file). Answer: "why" first, "what" second. -->

-
-
-

## Symptom → Root Cause → Fix Scope (Rule #15)

<!-- For any bug fix, required. For pure feature work, can collapse
to "N/A — net-new feature". -->

| البند | المُحتَوى |
|---|---|
| **Symptom** | ... |
| **Root Cause** | ... |
| **Fix Scope** | ... |
| **Critical Q** | لَو نَفس الـ bug ظَهَر غَداً في مَلَفّ مُجاوِر، هَل الـ fix الحاليّ يَمنَعه؟ |

## Acceptance Metrics (Rule #17 — DAL ≥ B only)

<!-- Required for any session touching a controller / estimator /
guidance module under `core_cpp/src/gnc/` or `core_cpp/src/nav/`.
The 8 Jackson §VII canonical metrics. Mark each as PASS / FAIL /
N/A (with reason).

If the change is DAL D (UI / theming), strike this block. -->

| Metric | Threshold | Measured | Verdict |
|---|---|---|---|
| rise_time_s            | ≤ design target | ... | 🟢 / 🔴 |
| settling_time_s        | ≤ design target | ... | 🟢 / 🔴 |
| overshoot_pct          | ≤ 30%           | ... | 🟢 / 🔴 |
| steady_state_error_pct | ≤ 5%            | ... | 🟢 / 🔴 |
| cross_coupling_pct     | ≤ 10%           | ... | 🟢 / 🔴 |
| gain_margin_db         | ≥ 6.0 (Jackson §VII) | ... | 🟢 / 🔴 |
| phase_margin_deg       | ≥ 30.0 (Jackson §VII) | ... | 🟢 / 🔴 |
| command_to_motion_lag_ms | ≤ design target | ... | 🟢 / 🔴 |

If GM < 6 dB or PM < 30°, link the `MOCK_DEBT.yaml::robustness_waiver`
entry justifying the relaxation.

## Baseline Anchor (Rule #19 — DAL ≥ B only)

<!-- Required when this PR adds a new `.cpp` under
`core_cpp/src/{nav,gnc,dynamics,math,control,calibration}/` with
`// CATEGORY: flight_essential` or `flight_optional`, OR when it
changes the algorithm in a way that could shift the numerical output.

For each affected algorithm: -->

| Algorithm | Citation | CSV fixture | Tolerance |
|---|---|---|---|
| `core_cpp/src/...` | Author (Year). Title. Journal. | `core_cpp/tests/baselines/<algo>/<scenario>.csv` | per-metric |

If the algorithm is a pure helper / plumbing / type-only file,
strike this block. If it's a flight algorithm with no industry
reference yet identified, add a `baseline_missing` entry to
`docs/system/MOCK_DEBT.yaml` and link it here.

CI gate: `python3 tools/check_baseline_anchor.py --check` must be green.

## Tests

<!-- C++ tests, pytest, vitest, Playwright — name them by suite. -->

- C++ ctest: ... / ...
- pytest:    ... / ...
- vitest:    ... / ...
- e2e:       ... / ...

## Rules Applied

<!-- Tick every rule you actively invoked. Don't tick a rule just
because it didn't apply (e.g. Rule #6 doesn't apply to a UI-only
change — skip it). -->

- [ ] **#1**  Backend-First (no UI without a backend endpoint)
- [ ] **#2**  Hardware-First for flight code
- [ ] **#3**  Backend = SoT for DAL ≥ B
- [ ] **#4**  Full-stack 8-layer honesty
- [ ] **#5**  Vertical slice — ≥ 1 e2e with non-default user choice
- [ ] **#6**  Source-set classification (`flight_essential` / `flight_optional` / `design_only`)
- [ ] **#7**  Mock debt — every new `_mock_` / `_stub_` recorded in `MOCK_DEBT.yaml`
- [ ] **#8**  Target profile explicit (mcu / linux / accelerated)
- [ ] **#9**  Cross-store / cross-service wiring test with non-default value
- [ ] **#10** Consumer-reach — no orphan backends (`ALGORITHM_REACH.yaml`)
- [ ] **#11** Session closure — `PROGRESS.md` + `PENDING_PLAN.md` updated
- [ ] **#12** Adversarial input hardening (R-floor + LDLT-before-gate + Joseph form)
- [ ] **#13** Fail-loud discipline (no silent `except: pass`)
- [ ] **#14** Cross-language schema parity (TS ↔ Python wire-level integration test)
- [ ] **#15** Root-cause discipline (no band-aid fixes — see Symptom→Root Cause block above)
- [ ] **#16** Runtime reachability (every UI option has a hot-path consumer)
- [ ] **#17** Acceptance-metric completeness (8 Jackson §VII metrics — see block above)
- [ ] **#18** Physics-architecture coupling (vehicle ↔ controller compatibility)
- [ ] **#19** Industry-benchmark anchoring (`BASELINE_REGISTRY.yaml` — see Baseline Anchor block above)

## Tooling Verification

<!-- Run before opening the PR; paste the trailing lines of each
command's output. -->

```bash
python3 tools/check_baseline_anchor.py     --check    # Rule #19
python3 tools/check_runtime_reachability.py --strict  # Rule #16
python3 tools/check_algorithm_reach.py     --check    # Rule #10
python3 tools/check_no_silent_except.py    --check    # Rule #13
python3 tools/check_ts_python_schema_parity.py --check  # Rule #14
```
