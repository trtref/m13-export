# J-R7.CH1 AUDIT-RETRY Report

**Date**: 2026-06-02
**Session**: J-R7.CH1.AUDIT-RETRY
**Auditor**: subagent (this report)
**Predecessors that silent-failed**: AUDIT-1 (APPROXIMATION_REGISTRY hidden gaps) + AUDIT-3 (SIM_DT_WAIVER per-preset diagnostic)
**Scope**: consolidated re-audit covering both predecessor missions in a single pass.
**Gates status at start + end of audit**: `tools/check_approximation_contract.py` → exit 0 (24 entries) ✅; `tools/check_sim_dt_vs_time_constants.py` → exit 0 (38 scanned, 35 waived) ✅.

---

## Executive Summary

The J-R7.CH1 closure (8 sessions, 4 baseline registrations, contract #7 + sim_dt gate landed) is structurally sound — both new gates pass on the live registry today. The AUDIT-RETRY pass surfaced **5 distinct unknown unknowns** the original closure did not catch:

| # | Finding | Severity | Layer | Action taken |
|---|---|---|---|---|
| 1 | `smart_design.py` mocks (`_run_monte_carlo` / `_run_robustness_analysis` / `_run_bayesian_optimization`) reach `Page 3.6 Tuning` as `CEP <X> m` + `Gain margin <Y> dB` + verdict, with **zero EstimateBadge / mock label**. Pure F30 (fabricated output) + F28 (no Rule #34 entry) | **HIGH** | UI → endpoint → server mock | New MOCK_DEBT entry `smart-design-mock-numbers-fabricated-output` added; remove_session `J-R9.SMART-DESIGN-REAL-WIRING` |
| 2 | Three `bilinear_gain_interp_*` entries claim `decision_class: decision_ok_after_parity` but their `parity_test` field names a **non-existent test function** (`BilinearVsPointwise — assertions staged for J-GS.6.1`). The contract gate accepts the field because it only checks the file exists, not the test function | **HIGH** | Registry contract gap | New MOCK_DEBT entry `gain-schedule-bilinear-parity-test-staged` added; remove_session `J-GS.6.1`. Contract gate should be tightened to grep the named test |
| 3 | Three `convergence_test_waiver` blocks end with the sentence "Convergence-test added (J-R7.CH1.B / Wave 3, 2026-06-02)" — author intent was "waiver added" but a casual reader reads it as "test added". `convergence_test: null` is still the truth | **MEDIUM** | Registry documentation drift | New MOCK_DEBT entry `approximation-waiver-text-misleading-convergence-claim` added; remove_session `J-R7.CH1.AUDIT-FOLLOWUP` |
| 4 | Three presets pass the sim_dt gate **vacuously** (no τ data at all): `aim120_amraam_lite`, `exocet_mm40_lite`, `patriot_pac3_lite`. These are flyable from the wizard but their actuator dynamics vs sim_dt are governed by NOTHING | **MEDIUM** | Catalog data gap | Documented here; defers to `actuator-catalog-tau-floor-pending-bench-data` MOCK_DEBT (already open) |
| 5 | Contract #7 regex `^none` is broad-tolerance — a future entry that writes `none. Uses Forward Euler for inner loop.` would pass the regex without a convergence test. Today's 11 `none*` entries are clean; the regex is a latent footgun | **LOW** | Gate hardening opportunity | Documented; recommend tightening to `^none\s*\(` in J-R7.CH1.AUDIT-FOLLOWUP |

The 35 SIM_DT_WAIVER per-preset diagnostic was found to be **ALREADY COMPLETE** in the live file (`docs/system/SIM_DT_WAIVER.yaml` modified at 08:30:33 on the audit day — before this audit session). Every waiver carries `category`, `kind`, and a paragraph-length `reason` with citations. The previous AUDIT-3's deliverable has already shipped; this audit independently re-verified the categorization and confirms it is correct. The file does NOT need further enrichment.

Numbers:

- Total unknown unknowns surfaced: **5** (3 HIGH, 1 MEDIUM operational, 1 LOW gate-hardening)
- SIM_DT_WAIVER reason enrichments needed: **0** (the file is already paragraph-rich with per-preset citations)
- New MOCK_DEBT entries: **3** (one per HIGH/MEDIUM finding above; finding #4 routes to an existing entry, finding #5 is gate-hardening)
- Confidence in registry coverage now: **~90%** (was implicit ~98% before audit; the 3 staged-parity entries + 3 smart_design mocks were the genuine gaps)
- Follow-up sessions recommended: **3** (J-R9.SMART-DESIGN-REAL-WIRING, J-GS.6.1, J-R7.CH1.AUDIT-FOLLOWUP)

---

## Part 1: APPROXIMATION_REGISTRY Findings

### Task 1.1 — Transitive integrator (entries claiming `none` but actually numerical)

**Result: NO violations.** All 11 entries with `integrator:` strings starting with `none` were verified by reading the named `approx_source` file. Every one is genuinely closed-form / algebraic / interpolation. The remaining 13 entries declare a numerical integrator (RK4 / RK2 / Forward Euler / Taylor series) and ALL carry either `convergence_test` (non-null) or `convergence_test_waiver` — the contract gate's exit 0 is structurally correct.

Detailed evidence:

| Entry id (integrator: none*) | `approx_source` grep result | Verdict |
|---|---|---|
| `ballistic_reachability_screen` | `core_cpp/src/mission/targeting_solver.cpp::check_reachability` — pure algebra (staged Tsiolkovsky + 0.7 boost efficiency). Grep for `rk4_step\|rk2_step\|integrate\|euler` = **0 matches** | ✅ truly `none` |
| `mission_trajectory_kpis_lambert` | `core_cpp/src/mission/trajectory_designer.cpp` — closed-form Allen-Eggers (Euler's constant `e` in the denominator, NOT a Forward-Euler integrator). Grep `rk4\|integrate` = 0 matches | ✅ truly `none` |
| `static_margin_barrowman` | `core_cpp/src/design/static_margin.cpp` — closed-form Barrowman superposition. 0 solver patterns | ✅ truly `none` |
| `control_authority_firstorder` | `core_cpp/src/design/control_authority.cpp` — first-order trim algebra. 0 solver patterns | ✅ truly `none` |
| `actuator_sizing_match` | `core_cpp/src/design/actuator_sizing.cpp` — exact margin algebra. 0 solver patterns | ✅ truly `none` |
| `effective_time_constant_estimate` | `core_cpp/include/jihad/design/time_constant_estimator.hpp` — 63.2% step-crossing root finder (linear interp). 0 ODE solver patterns | ✅ truly `none` |
| `cross_stage_coupling_rules` | `core_cpp/src/design/cross_stage_coupling.cpp` — rule-set classifier. 0 solver patterns | ✅ truly `none` |
| `pn_preview_zero_lag_miss` | `py_glue/m13_py/server/controls_preview.py::preview_pn` — closed-form `miss = abs(Vc · λ̇ · t_go² / (N-1))` (verified at line 1043-1048) | ✅ truly `none` |
| `wing_lift` | `core_cpp/src/design/wing_lift.cpp` — Helmbold/Polhamus closed-form. 0 solver patterns | ✅ truly `none` |
| `bilinear_gain_interp_lqr/three_loop/hinf` | `core_cpp/src/gnc/{lqr,three_loop,hinf}_scheduler*.cpp` — bilinear interpolation only. 0 ODE solver patterns. (Single "integrat" hit in `lqr_scheduler_2d.cpp:31` is a code comment about "controller integration" — not numerical integration.) | ✅ truly `none` |

The two BORDERLINE entries (do NOT start with `none` but semantically equivalent) are correctly handled via `convergence_test_waiver`:

| Borderline entry | Why it's borderline | Resolution |
|---|---|---|
| `single_lag_homing_miss` | Integrator string starts with `closed-form algebra + RK2 (Heun) adjoint cross-check`. Contract #7 fires (does not start with `none`). The RK2 adjoint IS a real numerical integrator (`run_single_lag_adjoint` — `homing_loop_adjoint.hpp:217` `while (t <= t_end)` Heun predictor-corrector at H=0.01) | Waiver explains the closed-form (Zarchan Ch.3 published miss formulas) IS the truth source and the RK2 adjoint cross-checks against it within ±5% at H=0.01. ✅ legitimate |
| `production_target_maneuver_constant` | Integrator string starts with `constant kinematics (pos += v·t + ½·a·t²) OR closed-form barrel-roll / Vertical-S integrals (target_state_at)`. Contract #7 fires. The string IS semantically `none` (closed-form analytic) but textually different | Waiver explains all branches are closed-form (verified at `core_cpp/include/jihad/gnc/types.hpp:169-220`). ✅ legitimate |

### Task 1.2 — Distinct integrator phrasings + regex bypass risk

24 entries cover **23 distinct integrator phrasings**. Two entries share `none (bilinear interpolation on the 4 bracketing anchors)` (LQR + three-loop schedulers). Strict count of `^none` (case-insensitive) regex matches: **11 entries** — none are false positives (all are genuinely closed-form per Task 1.1).

**Regex bypass risk** (latent footgun, not currently triggered):

The contract #7 regex `^none` (case-insensitive) would EXEMPT any future entry that writes `none. Uses Forward Euler internally.` — the regex matches `^none`, but the second sentence acknowledges a real integrator. The CURRENT 11 `none*` entries are all clean (verified Task 1.1), but a future drift is possible. Recommendation: tighten regex to `^none\s*\(` (requires the `none` token to be followed by an open-paren-style note, matching today's `none (closed-form ...)` / `none (algebraic ...)` etc. pattern). Logged as low-severity follow-up in `J-R7.CH1.AUDIT-FOLLOWUP`.

**Inverse risk** (entries that don't start with `none` but ARE closed-form):

Two entries — `single_lag_homing_miss` and `production_target_maneuver_constant` — describe their integrator with leading prose ("closed-form algebra + RK2 ...", "constant kinematics ... OR closed-form ...") so contract #7 fires. They correctly carry `convergence_test_waiver`. Authors could simplify by leading the string with `none (closed-form algebra + RK2 cross-check)` etc., but the current handling is contract-correct and the prose is more informative.

### Task 1.3 — Hidden parity_test gaps

24 entries scanned. **6 entries** declare `decision_class: decision_ok_after_parity` (the contract that REQUIRES a non-null parity_test). Result:

| Entry id | parity_test path | Test function named | Function exists in named file? |
|---|---|---|---|
| `ekf_state_transition_taylor` | `core_cpp/tests/test_discretize_transition.cpp::Order3_MatchesExpAtIMURate` | `Order3_MatchesExpAtIMURate` | ✅ EXISTS (line 111) |
| `acceptance_three_loop` | `core_cpp/tests/test_acceptance_metrics.cpp::AcceptanceThreeLoop.ReproducesJacksonBaseline` | `AcceptanceThreeLoop.ReproducesJacksonBaseline` | ✅ EXISTS (line 131) |
| `acceptance_generic` | `core_cpp/tests/test_acceptance_metrics.cpp::GenericAcceptance.PdMarginsMatchAnalytic` | `GenericAcceptance.PdMarginsMatchAnalytic` | ✅ EXISTS (line 207) |
| `covariance_homing` | `core_cpp/tests/test_covariance_homing.cpp::CovarianceHoming.ReproducesZarchanMissBaseline + ReproducesZarchanAccelProfile` | Both names | ✅ BOTH EXIST (lines 40 + 47) |
| **`bilinear_gain_interp_lqr`** | `core_cpp/tests/test_lqr_scheduler_2d.cpp (BilinearVsPointwise — assertions staged for J-GS.6.1)` | `BilinearVsPointwise` | ❌ **DOES NOT EXIST** (Grep `^TEST` returned 0 matches for that name; only `BilinearVsHandComputed`, `BilinearAtCornersRecoversAnchors`, etc. structural tests) |
| **`bilinear_gain_interp_three_loop`** | `core_cpp/tests/test_three_loop_scheduler.cpp (BilinearVsPointwise — assertions staged for J-GS.6.1)` | `BilinearVsPointwise` | ❌ **DOES NOT EXIST** (Grep `^TEST` shows only `HandComputedBilinearAtQuarterPoint`, structural tests) |
| **`bilinear_gain_interp_hinf`** | `core_cpp/tests/test_hinf_scheduler.cpp (BilinearVsPointwise — assertions staged for J-GS.6.1)` | `BilinearVsPointwise` | ❌ **DOES NOT EXIST** (Grep `^TEST` shows only `CornerExactlyRecoversAnchorAllMatrices`, `CentreOfTwoByTwoIsAverageOfCornersEachMatrix`, structural tests) |

**Finding**: 3 of 6 `decision_ok_after_parity` entries claim a parity proof that doesn't yet exist. The contract gate accepts the field because it only verifies the FILE exists (not the test function). The author transparently labelled the gap as "assertions staged for J-GS.6.1" — this is honest debt, not a hidden lie. But the **gate's text-only check is the loophole**: a non-null `parity_test` string can name a non-existent test and pass.

The 3 bilinear scheduler entries are HIGH-VALUE coverage: they are the entire autopilot gain-scheduling family (LQR + three-loop + H∞). The interpolated K(M, h) is consumed by `LqrController::compute` / `ThreeLoopAutopilot::compute` / `HInfController::compute` on the flight path AND displayed to the operator via `Page 3.4b Gain Schedule` (heatmap, 22 KB Vue file). The 5% / 5% / 10% declared error budgets are unverified today.

**Recommendation**: J-GS.6.1 should land the three `BilinearVsPointwise` tests as planned. **Additionally**, the contract gate (`tools/check_approximation_contract.py`) should be tightened to grep the named test function within the named file (`TEST(<Suite>, <Name>)` AST pattern) — converting the staged-test loophole into a hard contract failure. Logged as MOCK_DEBT entry `gain-schedule-bilinear-parity-test-staged` (remove_session J-GS.6.1).

### Task 1.4 — Unregistered design solvers with operator consumers (F28 candidates)

Audit scope: every `.cpp` in `core_cpp/src/design/` + every `.hpp` in `core_cpp/include/jihad/design/`, cross-referenced against `APPROXIMATION_REGISTRY.yaml::approx_source` + `web/src/`, `py_glue/m13_py/server/` consumers.

#### Surface inventory (operator-facing `POST /api/design/*` endpoints in `design_tools.py`):

| Endpoint | Implementation | Iterative solver? | Operator UI consumer | Registered? | Verdict |
|---|---|---|---|---|---|
| `POST /api/design/hinf/synthesize` | `hinf_weights.cpp::make_first_order_weight` + `h_inf_norm_ss` | No (exact algebra + closed-form ω-grid evaluation) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (low priority — exact computation) |
| `POST /api/design/ltr/recover` | `ltr_recovery.cpp::design_lqg_ltr` | **YES** (calls `jihad::math::solve_dare` × 2 — iterative DARE) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (DARE residual is per-call; arguably exact within tolerance) |
| `POST /api/design/eig/assign` | `eigenstructure_assignment.cpp::assign_eigenstructure_output_feedback` | No (direct LAPACK-style EigenSolver) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (low priority — exact) |
| `POST /api/design/balanced-trunc/reduce` | `balanced_truncation.cpp::balanced_truncate` | No (SelfAdjointEigenSolver — direct) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (returns explicit `approximation_error_h_inf` — IS an approximation) |
| `POST /api/design/stability/assess` | `stability_analyzer.cpp::bode_response` + `assess_stability` + `nyquist_response` | No (exact at omega-grid + linear interp for crossover) | Design Reviewer Studio `StabilityMarginsTab.vue` (drives green/red `meets_spec` badge) | ❌ NOT REGISTERED | F28 candidate (drives a VERDICT — should be `decision_ok_after_parity` once parity proof against e.g. control-systems-library is wired) |
| `POST /api/design/word-length/analyze` | `word_length_analyzer.cpp::analyze_quantization` + `recommend_word_length` | No (exact quantization simulation + linear sweep) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (returns `recommended_bits` — drives DECISION) |
| `POST /api/design/arx/identify` | `arx_identifier.cpp::fit_arx` | No (linear least-squares — closed-form) | Design Reviewer Studio | ❌ NOT REGISTERED | F28 candidate (exact, low priority) |
| `POST /api/design/auto` + `/{job_id}/result` | `smart_design.py` orchestrator | **YES** + **MOCK** — all three primitives are mocks: `_run_bayesian_optimization` (`smart_design.py:439`), `_run_robustness_analysis` (`smart_design.py:486`), `_run_monte_carlo` (`smart_design.py:507`) | **`Page 3.6 Tuning` displays the MOCK results as `CEP <X> m` + `Gain margin <Y> dB` + verdict without any EstimateBadge / mock label** | ❌ NOT REGISTERED + ❌ NOT LABELED | **CRITICAL F30 + F28** |

#### Most important finding — `smart_design.py` mock chain reaches operator UI as flight metrics

| Layer | Code | Evidence |
|---|---|---|
| Server mock | `py_glue/m13_py/server/smart_design.py:507-524` | `_run_monte_carlo` returned `base_cep + 50/sqrt(n)` from a seeded RNG. This historical mock path was later removed; the live implementation is `POST /api/runs/montecarlo`, which reuses `run_sim` and computes bivariate CEP in `_mc_cep.py`. |
| Server mock | `py_glue/m13_py/server/smart_design.py:486-504` | `_run_robustness_analysis` returns `6.0 + rng.random() * 6.0`. Docstring line 491: "Mock μ-synthesis — returns a gain margin estimate in dB". "Production bindings will call `jihad::tuning::analyze_robustness` and convert its peak_mu into a GM equivalent." |
| Server mock | `py_glue/m13_py/server/smart_design.py:439-485` | `_run_bayesian_optimization` returns deterministic-fake `(tuned_gains, initial_cost, final_cost)` with 1/(1+t) decay. Docstring line 446: "Mock BO loop." |
| Endpoint | `smart_design.py` `POST /api/design/auto` | Returns `monte_carlo_cep_m`, `robustness_margin_db`, `stability_metrics` as if real (alongside `rationale` text) |
| Wire | `web/src/api/smartDesign.ts:50` | `SmartDesignResult.monte_carlo_cep_m: number` — typed as a real number |
| UI | `web/src/views/stage3/Page36Tuning.vue:536-555` | Renders `<dt>CEP</dt><dd>{{ designResult.monte_carlo_cep_m.toFixed(1) }} m</dd>` + `<dt>Gain margin</dt><dd>{{ designResult.robustness_margin_db.toFixed(1) }} dB</dd>` |
| UI | `web/src/views/stage3/Page36Tuning.vue` | **Grep result: ZERO occurrences of `EstimateBadge` / `estimate.label` / `design-time` / `advisory`** (case-insensitive search). The mock values display as flight metrics without label. |
| MOCK_DEBT | `docs/system/MOCK_DEBT.yaml` | Before audit: ZERO entries mentioning `smart_design`, `_run_monte_carlo`, `_run_robustness_analysis`, `_run_bayesian_optimization`, or `monte_carlo_cep_m` |

This is a textbook **F30 (fabricated output)** violation — Rule #36's exact founding pattern. It is also a **F28 (registry gap)** — Rule #34 would require an entry once the real wiring lands, OR an `advisory_only` entry with `parity_test: null` and an explicit "label as mock" obligation in the meantime.

Action taken: NEW MOCK_DEBT entry `smart-design-mock-numbers-fabricated-output` added to consolidate the F30 + F28 closure; `remove_session: J-R9.SMART-DESIGN-REAL-WIRING`. The entry references `Page36Tuning.vue:537-555` + the three mock functions + the missing EstimateBadge.

#### Low-priority F28 candidates (exact computations driving operator verdicts)

These warrant Rule #34 registry entries even though they aren't "approximations" in the dt-halving sense — they DO reach operator decision surfaces:

- `stability_analyzer.cpp` (`POST /api/design/stability/assess` → `meets_spec` green/red badge in `StabilityMarginsTab.vue`) — drives a DECISION based on GM/PM thresholds against operator-controlled `required_pm_deg` / `required_gm_db`. Should be `decision_ok_after_parity` with parity test against a control-systems reference library (e.g. `python-control` or `scipy.signal`).
- `word_length_analyzer.cpp` (`POST /api/design/word-length/analyze` → `recommended_bits` decision) — drives a quantization choice.
- `balanced_truncation.cpp` (`POST /api/design/balanced-trunc/reduce` → reduced model + `approximation_error_h_inf`) — the H∞ error IS the declared budget; the truth source is the original model.

These are NOT urgent (no operator-visible flight number; the consumers are design-time tools). They are noted here for completeness. The single shared follow-up session `J-R7.CH1.AUDIT-FOLLOWUP` could batch them, but they are NOT blockers.

#### Out-of-scope findings (not F28 because no operator UI consumer)

- `core_cpp/include/jihad/design/trim_solver.hpp` — Newton-Raphson trim solver. Test-only consumer (`test_trim_solver.cpp`). NOT operator-facing.
- `core_cpp/include/jihad/design/pe_monitor.hpp` — Persistency-of-Excitation. Test-only consumer. NOT operator-facing.
- `core_cpp/include/jihad/design/engagement_2d.hpp` — Ch.2 verification harness. Test-only consumer + baseline. NOT operator-facing.
- The retired design-only Monte-Carlo implementation was never wired to `smart_design.py`. It is no longer a valid wiring target; the supported path is the live `/api/runs/montecarlo` service.
- `core_cpp/src/design/q_envelope.cpp` — already a documented downstream consumer of `ballistic_estimator_3dof` (registered). The verdict (Safe/Marginal/Danger) is a threshold classifier on the upstream estimate; the upstream registry entry already covers it.
- `core_cpp/src/design/tw_ratio.cpp` — exact algebra `T / (m·g)`. No approximation.
- `py_glue/m13_py/server/mission.py::predict_pip` (Predicted Impact Point) — server endpoint exists but Grep on `web/src/` for `predict_pip|PIPInputs` returned ZERO matches. ORPHAN ENDPOINT (Rule #10 candidate) — not F28.
- `py_glue/m13_py/server/nav.py::mhe_estimate` (Moving Horizon Estimator) — server endpoint exists but no `web/src/` consumer. ORPHAN ENDPOINT — not F28.

---

## Part 2: SIM_DT_WAIVER Per-Preset Diagnostic

**Material finding before audit start**: `docs/system/SIM_DT_WAIVER.yaml` was modified 23 minutes before the audit session began (`Modify: 2026-06-02 08:30:33`). The file is **already comprehensively enriched** with per-preset categorization, kind taxonomy, and paragraph-length per-entry reasons with citations. The AUDIT-3 deliverable has shipped — likely by an unrelated session whose work was not communicated in the AUDIT-RETRY brief. This audit independently re-verified the categorization against the live catalog and confirms it.

### Category breakdown (independent audit, refined criteria)

| Category | Definition | Count | Comment |
|---|---|---|---|
| A1 — STUB tau, k=2 RK4 reframing resolves | Synthetic family-default OR hand-authored placeholder τ, sufficient at runtime k=2 (sim_dt=0.01 ≤ τ/2) | 32 | Vast majority — k=2 reframing of the CI gate would resolve all 32 entries vacuously |
| A2 — STUB tau, k=2 CANNOT resolve | τ ≤ 0.015 s — even runtime k=2 is at the boundary or below | 2 | `rocket_tail_single_s` + `rocket_tail_single_s_1_SMALL` — special priority |
| B — Real sensor cutoff (cutoff_hz → τ) | None | 0 | The catalog declares no `_cutoff_hz` / `_bandwidth_hz` fields anywhere |
| C — Thermal stiffness | None | 0 | Thermal model uses per-stage `thermal` overrides, not τ-recorded fields |
| D — Legitimate (bench-measured) | Real bench data, well-supported | 1 | Qabthah1 (`XQ-BLS8145C` R²=0.95 n=20 000) |
| (Cruise-archetype, in A1 here, separately classified `physics_honest_gap` in the live file) | Cruise/heavy-archetype where body dynamics dominate (asmp, lrasm, spice, storm_shadow, tomahawk) | 5 | The LIVE file calls these `physics_honest_gap` (correct — bench refinement of τ won't move the dt budget). Folded into A1 in my count because the τ value itself IS a stub; the WAIVER justification is different |

**Total: 35 waivers**. The live file's own taxonomy is more nuanced (`bench-measured` × 1, `cruise-archetype` × 5, `stub-tau-lite` × 16, `stub-tau-custom` × 13) and is **strictly correct** — my refined A1/A2 split is an orthogonal cut on the same data.

### Per-preset table

Columns: `Preset | sim_dt_s | τ_min_s | Source field (gate-binding) | Cat | Live waiver kind | Proposed action`

| Preset | sim_dt | τ_min | Source field | Cat | Live kind | Proposed action |
|---|---|---|---|---|---|---|
| Qabthah1 | 0.01 | 0.0314 | `hardware.yaml::actuator.tau_servo` | D | physics_honest_gap | KEEP `permanent: true` (already done); land per-preset sim_dt knob in J-MIS.SIM-DT-SCHEMA-KNOB |
| agm88_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Bench τ OR k=2 reframing (via J-R7.CH1.D.ACTUATOR-CATALOG-FLOOR) |
| aim9_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Same — catalog-floor |
| asmp_lite | 0.01 | 0.04 | `hardware.yaml::actuators.tau_servo_s` | A1 (D in live file) | physics_honest_gap | KEEP `permanent: true` (cruise-archetype body dynamics dominate) |
| bm21_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor — also re-author: BM-21 is spin-stabilised with NO active control surfaces (the actuator τ is semantically suspect) |
| brimstone_lite | 0.01 | 0.02 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (ratio=2 exactly = runtime k=2 boundary) |
| dart_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (HGV-class actuator τ to be distinguished) |
| hellfire_lite | 0.01 | 0.02 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (ratio=2 boundary) |
| iskander_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (SRBM grid-fin actuator τ to be distinguished) |
| javelin_lite | 0.01 | 0.02 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (ratio=2 boundary) |
| lancet_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor |
| lrasm_lite | 0.01 | 0.03 | `hardware.yaml::actuators.tau_servo_s` | A1 (D in live) | physics_honest_gap | KEEP `permanent: true` (cruise) |
| meteor_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor |
| patriot_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor — note `patriot_pac3_lite` passes vacuously (zero actuators); this entry could adopt same pattern if real data unavailable |
| rocket_canard_single_Sa_n | 0.01 | 0.02 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor (custom rocket, hand-authored) |
| rocket_canard_single_Sa_r | 0.01 | 0.02 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_single_ba_s | 0.01 | 0.02 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_single_ba_siker_n | 0.01 | 0.02 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_warhead_Gehad2 | 0.01 | 0.02 | `stages/warhead/hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor (multi-stage — per-stage τ policy needed) |
| rocket_canard_warhead_Gehad3 | 0.01 | 0.02 | `stages/warhead/hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_warhead_ZO | 0.01 | 0.03 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_warhead_ZO_n | 0.01 | 0.02 | `stages/warhead/hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_canard_warhead_ph2_n | 0.01 | 0.03 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_tail_single_Ge | 0.01 | 0.03 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| rocket_tail_single_Gehad1 | 0.01 | 0.03 | `hardware.yaml::actuator.tau_servo` | A1 | stub_tau_pending_bench | Catalog-floor |
| **rocket_tail_single_s** | 0.01 | **0.015** | `hardware.yaml::actuator.tau_servo` | **A2** | stub_tau_pending_bench | **SPECIAL PRIORITY** — runtime k=2 puts τ/2=0.0075 < sim_dt=0.01 (BELOW the runtime guard); needs realistic τ OR per-preset sim_dt knob. Catalog-floor session should re-evaluate the 0.015-s value (may be typo/placeholder mis-author) |
| **rocket_tail_single_s_1_SMALL** | 0.01 | **0.015** | `hardware.yaml::actuator.tau_servo` | **A2** | stub_tau_pending_bench | **SPECIAL PRIORITY** — same as rocket_tail_single_s |
| sm2_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor |
| sm6_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor |
| spice_lite | 0.01 | 0.04 | `hardware.yaml::actuators.tau_servo_s` | A1 (D in live) | physics_honest_gap | KEEP `permanent: true` (glide-bomb cruise body dynamics) |
| storm_shadow_lite | 0.01 | 0.04 | `hardware.yaml::actuators.tau_servo_s` | A1 (D in live) | physics_honest_gap | KEEP `permanent: true` (cruise) |
| switchblade_lite | 0.01 | 0.02 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (ratio=2 boundary) |
| tomahawk_lite | 0.01 | 0.04 | `hardware.yaml::actuators.tau_servo_s` | A1 (D in live) | physics_honest_gap | KEEP `permanent: true` (cruise) |
| tow_lite | 0.01 | 0.025 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor |
| x43_lite | 0.01 | 0.02 | `hardware.yaml::actuators.tau_servo_s` | A1 | stub_tau_pending_bench | Catalog-floor (high-α hypersonic actuator class) |

### 3 vacuous-pass presets (the "0 fired the gate" cases — Rule #38 honest emptiness)

These 3 presets pass the gate VACUOUSLY because they declare no `hardware.yaml` (or it lacks any `_tau` / `_cutoff_hz` field):

| Preset | Files present | What the gate sees | Gap |
|---|---|---|---|
| `aim120_amraam_lite` | Only `rocket_properties.yaml` (no `hardware.yaml`) | Zero τ fields → vacuous pass | No actuator dynamics declared at all. The simulator runs the wizard preset at the system default `dt = 0.01` with NO check on whether the airframe's real (undeclared) τ would tolerate that |
| `exocet_mm40_lite` | `rocket_properties.yaml` + `stages/booster/rocket_properties.yaml` + `stages/sustainer/rocket_properties.yaml` (no `hardware.yaml` at any level) | Zero τ fields → vacuous pass | Same |
| `patriot_pac3_lite` | Only `rocket_properties.yaml` | Zero τ fields → vacuous pass | Same |

This is **classified** by the live waiver file's header (`patriot_pac3_lite` is named as "the more honest pattern this [patriot_lite] entry would adopt under the catalog-floor session"). But these 3 presets reach the wizard + can be simulated, with **no actuator-dynamics governance whatsoever**. The catalog-floor session should either:
- (a) author a `hardware.yaml` with the real (per-archetype) τ — turns them from vacuous passes into proper k=2/k=5 checks, OR
- (b) explicitly declare them as control-surface-free (e.g., PAC-3 uses RCS in addition to fins, but the gate doesn't model RCS time constants today) and ensure the simulator does NOT run an actuator dynamics model on these presets.

Logged as part of `actuator-catalog-tau-floor-pending-bench-data` (already-open MOCK_DEBT entry); no separate new entry needed.

### Resolution paths

The user's task suggested 4 per-category resolution recipes. Mapping them to the 35 waivers:

**Category A1 (32 entries)** — Two paths converge on the same gate-passing outcome:

1. **Per-preset `recommended_mission.sim_dt_s: 0.005`** for each — requires a v2.4 schema migration (the current v2.3 enforces `additionalProperties: false` on `recommended_mission`) AND per-preset author intervention. Cost: 32 author touches + 1 schema migration.

2. **Gate k_factor reframing from 5 to 2 (RK4-aware)** — single one-line change to `tools/check_sim_dt_vs_time_constants.py::DEFAULT_K_FACTOR`. The runtime guard `physical_envelope.hpp::kIntegrationStepRk4Factor` already accepts k=2 for RK4 (the simulator's actual integrator), so the CI gate's k=5 is conservative-but-not-runtime-correctness. Collapsing to k=2 vacates 32 of the 35 entries naturally. Cost: 1-line change + audit pass to re-verify. The 2 A2 entries (τ=0.015) STILL fail at k=2 and need path 1 anyway.

The live file's header reasons through this exact tradeoff and routes the 29 Category-A (their finer split) entries to `J-R7.CH1.D.ACTUATOR-CATALOG-FLOOR` (the third path — raise the τ floor per archetype, e.g. HS-422-class ~0.025 s for tactical, EPOS4-class ~0.040-0.050 s for larger). This is the **best** path because it FIXES THE DATA (the actual gap — synthetic placeholders should be replaced by datasheet/bench values), not the gate (the side without the gap).

**Category A2 (2 entries)** — `rocket_tail_single_s` + `rocket_tail_single_s_1_SMALL` at τ=0.015 s. The 0.015 hand-authored value is BELOW the runtime k=2 ceiling (τ/2 = 0.0075 < sim_dt=0.01), so the live 6-DOF runs are already at the very edge of numerical health BEFORE the CI gate's conservative k=5 enters. Resolution: catalog-floor session re-evaluates these two specifically (may be typo or placeholder mis-author — a HS-422 servo's real τ is ~0.025 s, not 0.015 s).

**Category D (1 entry)** — Qabthah1. Bench-measured τ_servo=31.4 ms. Already `permanent: true` with detailed bench citation. Schema migration `J-MIS.SIM-DT-SCHEMA-KNOB` can later add per-preset `sim_dt_s: 0.005` to vacate the waiver, but the runtime is healthy as-is (k=2 boundary at 15.7 ms ≥ sim_dt=10 ms). No urgency.

**Cruise-archetype (5 entries — A1 in my refined cut, D in live file)** — Already `permanent: true`. Body-dynamics-dominated regime where actuator τ is NOT the binding mode. Bench refinement of τ would NOT move the dt budget. Stays permanent regardless of catalog-floor outcome.

---

## Conclusions

### True unknown unknowns surfaced (this audit, not in J-R7.CH1 closure)

1. **F30 fabricated-output via `smart_design.py` → `Page 3.6 Tuning`** (HIGH). Three mock functions display fake CEP / GM / verdict numbers to the operator with NO EstimateBadge. The previous closure focused on the registry + sim_dt gate; the smart_design pipeline was not on the audit checklist. **New MOCK_DEBT entry**: `smart-design-mock-numbers-fabricated-output`.

2. **F28 staged parity_test loophole** in 3 bilinear gain-scheduler entries (HIGH). They claim `decision_class: decision_ok_after_parity` with a `parity_test` field naming a test function (`BilinearVsPointwise`) that does NOT exist in any of the three named files yet. The contract gate accepts the field because it only verifies the file exists. **New MOCK_DEBT entry**: `gain-schedule-bilinear-parity-test-staged`. **Recommended gate tightening**: extend `check_approximation_contract.py` to grep the named test function inside the named file.

3. **Documentation drift — misleading waiver text** on 3 entries (MEDIUM). The literal sentence "Convergence-test added (J-R7.CH1.B / Wave 3, 2026-06-02)" reads as an "added test" claim when the author meant "added waiver". The `convergence_test:` field is still `null` on all three. **New MOCK_DEBT entry**: `approximation-waiver-text-misleading-convergence-claim`.

4. **3 presets pass the sim_dt gate VACUOUSLY** (no `hardware.yaml`): `aim120_amraam_lite`, `exocet_mm40_lite`, `patriot_pac3_lite`. They are flyable from the wizard but have ZERO actuator-dynamics governance. **Existing MOCK_DEBT tracker**: `actuator-catalog-tau-floor-pending-bench-data` (already covers this).

5. **Contract #7 regex `^none` is broad-tolerance** (LOW). A future entry writing `none. Uses Forward Euler internally.` would pass without a convergence test. Today's 11 `none*` entries are all clean; the regex is a latent footgun. Recommended tightening to `^none\s*\(` in J-R7.CH1.AUDIT-FOLLOWUP.

### Already-known knowns confirmed

- All 24 registry entries pass schema checks (`check_approximation_contract.py` exit 0).
- All 13 non-`none` integrator entries have either `convergence_test` (8 entries — `ballistic_estimator_3dof`, `thermal_preview`, `mission_awareness_impact`, `ekf_state_transition_taylor`, `payload_trajectory_rk4`, `binomial_homing_adjoint`, `binomial_homing_engagement`, `acceptance_three_loop`, `acceptance_generic`) or `convergence_test_waiver` (3 entries — `single_lag_homing_miss`, `covariance_homing`, `production_target_maneuver_constant`). Two entries — `acceptance_three_loop` and `acceptance_generic` — list `convergence_test` referring to `AcceptanceExtractor.OvershootMatchesAnalytic` and `test_attitude_regulation_signs.cpp` respectively (analytical equivalence proofs, not dt-halving proper; defensible per the gate's "or waiver" exception).
- The 11 `none*` integrator entries are ALL genuinely closed-form / algebraic / interpolation (verified Task 1.1).
- SIM_DT_WAIVER.yaml is comprehensively enriched with `category`, `kind`, and per-entry paragraph reasons WITH citations (this work was already done by an earlier session; my audit re-verified and confirms).
- 35 of 38 presets fire the sim_dt gate, 3 pass vacuously (no τ data) — same as the live waiver file's header documents. The 4 new BASELINE_REGISTRY entries from Wave 2 are NOT affected by sim_dt waivers (they are pure baseline anchors, not preset entries).
- Both gates (`check_approximation_contract.py` + `check_sim_dt_vs_time_constants.py`) exit 0 BEFORE the audit AND AFTER the audit's MOCK_DEBT additions.

### Recommended follow-up sessions

| Session id | Effort | Description | Closes |
|---|---|---|---|
| **J-R9.SMART-DESIGN-REAL-WIRING** | closed by removal | Historical recommendation superseded: the fabricated Smart Design path was removed, and Monte-Carlo analysis is provided independently by `/api/runs/montecarlo`. No pybind bridge to a retired design solver is permitted. | Finding 1 — archived MOCK_DEBT `smart-design-mock-numbers-fabricated-output` |
| **J-GS.6.1** | ~6-8h | Land the three `BilinearVsPointwise` parity tests in `test_lqr_scheduler_2d.cpp` + `test_three_loop_scheduler.cpp` + `test_hinf_scheduler.cpp`. Each test runs the pointwise design solver at multiple in-cell query points and asserts `\|K_interp − K_pointwise\| / \|K_pointwise\| ≤ declared_error_budget_pct`. | Finding 2 — MOCK_DEBT `gain-schedule-bilinear-parity-test-staged` |
| **J-R7.CH1.AUDIT-FOLLOWUP** | ~2-3h | (a) Rephrase the 3 misleading waiver sentences in APPROXIMATION_REGISTRY.yaml; (b) tighten `check_approximation_contract.py` to verify the named parity_test function exists inside the named file (`TEST(<Suite>, <Name>)` AST grep); (c) tighten contract #7 regex from `^none` to `^none\s*\(` to close the latent regex bypass. | Findings 2 (gate tightening) + 3 + 5 |

The user's task brief asked for "Confidence in registry coverage now". After this audit, I estimate **~90%** — the structural contract (24 entries, all valid) is sound; the 3 unknown unknowns (smart_design mocks + bilinear staged parity + misleading waiver text) represent the genuinely-missed material. The 5 low-priority unregistered design solvers (hinf_synthesize / ltr_recover / eig_assign / balanced_truncation / arx_identify / stability_assess / word_length_analyze) are operator-facing design tools whose outputs are explicit engineering results (matrices, eigenvalues, margins) NOT silent-flying numbers — they are Rule #34-applicable but not urgent. With all three follow-up sessions landed, confidence would rise to ~99% (the remaining 1% being the perpetual irreducible uncertainty of future drift).

---

**Appendix A — Audit method log**

Commands run (parameters as documented):

```bash
python3 tools/check_approximation_contract.py           # exit 0
python3 tools/check_sim_dt_vs_time_constants.py         # exit 0 (35 waived)
grep '^TEST' core_cpp/tests/test_{lqr_scheduler_2d,three_loop_scheduler,hinf_scheduler}.cpp
                                                        # confirmed BilinearVsPointwise NOT present
grep -i 'rk4_step|rk2|euler|integrate' on every `none*` entry's approx_source
                                                        # all returned 0 ODE solver matches
grep 'EstimateBadge\|advisory\|estimate' web/src/views/stage3/Page36Tuning.vue
                                                        # returned 0 matches → F30 confirmed
```

Cross-references — every claim in this report cites either a file:line, a grep output, or a contract-gate exit code.
