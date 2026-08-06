# JIHAD — CI Gates Reference

> **Authority**: This file is the canonical listing of every gate that
> runs in `.github/workflows/test.yml`. The workflow YAML is the
> source of truth at execution time; this document is the source of
> truth at *review* time (what does a green checkmark on a PR actually
> mean?).
>
> **Updated**: 2026-07-31 (J-RULE58-OUTCOME-INTEGRITY-V3 — outcome-bound,
> append-only rule-system audits and release/sign enforcement).

---

## 1. Why this file exists

A PR reviewer who sees a green CI checkmark needs to know:

1. **Which subsystems were checked** — every gate has a scope.
2. **Which gates are strict vs informational** — a strict gate
   blocks the merge; an informational gate only warns.
3. **How to reproduce a failure locally** — the exact shell command
   the CI ran.
4. **What evidence the gate left behind** — artifacts uploaded
   (coverage XML, MCDC reports) so the conversation does not depend
   on re-running CI.

Without this file, every "is this gate trustworthy?" question becomes
an archaeology dig through the workflow YAML.

---

## 2. Job-level overview

`.github/workflows/test.yml` has three top-level jobs that run in
parallel on every push and pull-request:

| Job | Runner | Timeout | Scope |
|---|---|---|---|
| `python` | ubuntu-latest | 20 min | Python server, bindings, property tests, lint, coverage |
| `cpp-embedded` | ubuntu-latest | 15 min | C++ GoogleTest suite (ctest), embedded bench, pyro MCDC |
| `web-typecheck` | ubuntu-latest | 10 min | TS typecheck (`vue-tsc`) + Vitest unit tests |

All three must be green before a PR is mergeable into `main`/`master`.

---

## 3. Strict vs informational classification

| Tier | Behaviour | Use case |
|---|---|---|
| **Strict** | exits non-zero → PR blocked from merge | invariants we have already audited and cleaned |
| **Informational** | always runs, exit code ignored, output uploaded | broad checks during an in-progress cleanup pass |

The two-tier design exists because **strict-mode-on-broken-subsystem
turns the gate into noise**: PR authors learn to ignore the red
checkmark. Informational gates surface the regression count to the
reviewer without crying wolf.

The rule for promoting an informational gate to strict: the subsystem
must pass for **2 consecutive weeks** with **zero new regressions**
in the metric (count, %, or count delta).

---

## 4. `python` job — gate inventory

Listed in execution order.

### 4.0a Rule #58 audit freshness and outcome integrity (strict)

| Field | Value |
|---|---|
| **Commands** | `python3 tools/check_rule_system_audit_freshness.py --check`; `python3 tools/check_rule_system_audit_outcomes.py --check --base-ref "$RULE_ENFORCEMENT_BASE_REF"` |
| **Scope** | `docs/system/RULE_SYSTEM_AUDIT.yaml`, indexed session evidence, finding lifecycle, and trusted Git history |
| **Tier** | strict |
| **Why** | A recent long entry can still be ritual. Schema v3 reconciles explicit findings and buckets, requires owner/tracker/fixed SLA, gate+test evidence for closure, cluster disposition, immutable legacy SHA, and append-only v3 history. |
| **Release boundary** | `.github/workflows/release-gate.yml` runs both checkers in `--release-mode`; open critical/high findings block. |
| **Release boundary** | The release-mode CI runs the same outcome decision. Phase 0B exposes no cert-pack producer; its archive endpoint cannot mint artifact bytes. |
| **Companion tests** | `tools/tests/test_check_rule_system_audit_outcomes.py`, `tools/tests/test_check_rule_system_audit_freshness.py` |

### 4.0 Rule #11 active-plan and archive hygiene (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_session_record_location.py --check` |
| **Scope** | `PENDING_PLAN.md`, `AGENTS.md`, Rule #11, and `docs/system/SESSION_ARCHIVE/INDEX.md` plus every machine-indexed archive |
| **Tier** | strict |
| **Why** | Prevents the active plan from becoming a multi-megabyte chronological log while preserving every rotated closure as byte-counted, SHA-256-verified evidence. |
| **Limits** | active plan ≤ 10 KiB; current-session record ≤ 2 KiB; at most one current-session heading |
| **Rotation** | `python3 tools/archive_pending_session.py --archive` writes archive + index before clearing the current record |
| **Companion tests** | `tools/tests/test_check_session_record_location.py` + `tools/tests/test_archive_pending_session.py` |

### 4.1 Lint gate (strict, scoped)

| Field | Value |
|---|---|
| **Command** | `ruff check py_glue/m13_py/server/bench py_glue/tests/test_preflight_md_drift.py py_glue/tests/property/strategies.py tools/gen_preflight_md.py` |
| **Scope** | clean subsystems (P0.8 audit set — bench + drift test + drift tool + property strategies) |
| **Tier** | strict |
| **SR** | SR-CI-LINT-001 |
| **Config** | `pyproject.toml` `[tool.ruff]` — see §6.1 |
| **Reproduce locally** | `ruff check <same paths>` |
| **Bypass policy** | NEVER — add the violating file to `[tool.ruff.lint.per-file-ignores]` with a justification comment if it must merge |

### 4.2 Lint gate (informational, full tree)

| Field | Value |
|---|---|
| **Command** | `ruff check . --statistics` |
| **Scope** | every Python source in the tree |
| **Tier** | informational (`continue-on-error: true`) |
| **Reproduce locally** | `ruff check .` |
| **Promotion plan** | P0.8.1 — one-time `ruff --fix` sweep (~184 auto-fixable errors at P0.8 land time) brings the count down enough to strict |

### 4.3 Schema drift checks (strict)

Three codegen tools verify on-disk artifacts still match their YAML
sources:

| Tool | What it pins | SR |
|---|---|---|
| `tools/taxonomy_codegen.py --check` | vehicle taxonomy → TS + Py enums | SR-DSN-TAX-001 |
| `tools/enum_codegen.py --check` | generic enum schemas → TS + Py | SR-DSN-ENUMS-003 |
| `tools/mdb_codegen.py --check` | MDB schema → Pydantic + Vue | SR-DSN-MDB-001 |

A failure here means a developer edited a YAML but forgot to
regenerate. The error message tells them which file to regenerate.

### 4.4 Preflight policy drift check (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/gen_preflight_md.py --check` |
| **Scope** | `docs/system/PREFLIGHT_GATE_CRITERIA.md` |
| **Tier** | strict |
| **SR** | SR-DOCS-PREFLIGHT-001 |
| **Why** | The MD that RSO + DAL-A reviewer sign is auto-generated from `preflight_gate.py`. Without this gate the policy MD would silently lag behind runtime constants — the worst kind of safety drift. |
| **Reproduce locally** | `python3 tools/gen_preflight_md.py --check` (then `--write` if it complains) |

### 4.4e Board catalog drift check (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/sync_board_catalog.py --check` |
| **Scope** | `embedded/boards/*/board.yaml` ↔ `shared/schemas/board_catalog.generated.json` |
| **Tier** | strict |
| **SR** | SR-DOC-BOARDS-001 |
| **Why** | The generated snapshot, firmware build targets, and hardware configurator must mirror every real board manifest. Without this gate, a new `board.yaml` can exist on disk while remaining unavailable to hardware workflows. `shared/schemas/board_catalog.generated.json` is the generated projection. |
| **Reproduce locally** | `python3 tools/sync_board_catalog.py --report` (read-only) then `--write` to fix |
| **Companion test** | `py_glue/tests/test_board_catalog_sync.py` — drift, determinism, per-board schema, firmware-target coverage, and kebab-case tests |

### 4.4b Rocket data SSOT gates (strict, 3-gate triad)

> **Note**: replaces the former `sync_rocket_catalogs.py --check` gate (R7.0.3,
> 2026-05-18) after the 2026-05-19 SSOT migration collapsed the four-source
> rocket data chaos into `web/public/data/rocket_models/` (sole SSOT
> + `6DOF_v4_pure/data/rocket_models/`) into a single canonical source at
> `web/public/data/rocket_models/`. See `AGENTS.md` §6.2 for the convention
> + `PROGRESS.md` Session 4 (2026-05-19) for the post-mortem.

#### 4.4b.1 SSOT path discipline check (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_rocket_ssot.py --check` |
| **Scope** | every Python / C++ / TS / Vue source under the repo |
| **Tier** | strict |
| **SR** | SR-DOC-ROCKETS-001 + SR-DOC-ROCKETS-SSOT-001 |
| **Why** | After the 2026-05-19 SSOT migration, no code may read from `data/rockets/`, `data/fleet/`, or `6DOF_v4_pure/data/rocket_models/` — those folders are deleted. A new PR that re-introduces a legacy path (copy-paste from old docs, or git revert overreach) gets blocked immediately. The check also enforces that `index.json` lists exactly the folders on disk and that every rocket folder carries the canonical layout (`rocket_properties.yaml` + `rocket_properties.json` + `hardware.yaml` + aero CSVs). |
| **Reproduce locally** | `python3 tools/check_rocket_ssot.py --report` (read-only audit) then fix the offending callsite(s) by re-pointing to `web/public/data/rocket_models/<id>/` |
| **Companion test** | `py_glue/tests/test_rocket_ssot_gate.py` — covers grep-for-legacy-paths + per-rocket layout invariants + index.json integrity |

#### 4.4b.2 YAML ↔ JSON sidecar drift check (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/regenerate_rocket_json.py --check` |
| **Scope** | every `web/public/data/rocket_models/<id>/rocket_properties.yaml` + sidecar `rocket_properties.json` (single-stage + multi-stage `stages/<stage>/`) |
| **Tier** | strict |
| **SR** | SR-DOC-ROCKETS-SSOT-001 |
| **Why** | The C++ fleet runner reads `rocket_properties.json` (no yaml-cpp dependency). The YAML is the canonical source. Editing YAML without regenerating JSON silently desynchronises the C++ trajectory from what the operator sees in the UI (Bug #3 in the SSOT post-mortem). The drift gate compares deterministic YAML hash vs JSON hash for every rocket and fails CI on the first mismatch. |
| **Reproduce locally** | `python3 tools/regenerate_rocket_json.py --write` to heal then `--check` to confirm |

#### 4.4b.3 Schema validation check (strict)

| Field | Value |
|---|---|
| **Command** | `pytest py_glue/tests/test_web_public_schema.py` |
| **Scope** | every `rocket_properties.yaml` under `web/public/data/rocket_models/` validated against `_schema/universal_spec_v2.json` |
| **Tier** | strict |
| **SR** | SR-DOC-ROCKETS-SSOT-002 |
| **Why** | The UniversalSpec v2 JSON Schema is the contract between the YAML authors + every consumer (Vue UI types, Python Pydantic models, C++ POD structs, golden trajectory generator). A v1 leak (flat `mass_dry_kg` instead of nested `mass.mass_dry_kg`) or a missing required block (`meta.display_name`, `stages[]`) silently degrades the wizard's per-rocket experience. The check rejects any rocket whose YAML fails schema validation. |
| **Reproduce locally** | `pytest py_glue/tests/test_web_public_schema.py -v` to see offending fields, then edit YAML to conform |
| **Note** | `tools/verify_promotion.py` was removed in Session 4 (2026-05-19); validation now lives in pytest |

### 4.4d ADR consistency check (strict)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_adr_consistency.py -q --tb=short` |
| **Scope** | `docs/system/adr/*.md` (4 ADRs + README) |
| **Tier** | strict |
| **SR** | SR-DOC-ADR-001 |
| **Why** | ADRs are immutable architectural commitments. An ADR with the wrong section order, a missing `## Signature` block, or a Fissure reference that doesn't exist would invalidate the audit chain that R7.0 hands DAL-A reviewer + Flight Authority. The test enforces filename convention, the 9-section Michael Nygard structure, status enum, signature roles, fissure cross-link integrity, README inventory consistency, and the ACCEPTED-no-TODO discipline. |
| **Reproduce locally** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_adr_consistency.py -v` |
| **Companion docs** | `docs/system/adr/README.md` (index + conventions), `docs/system/AUTHORITY_SEPARATION.md` (current authority boundary) |

### 4.4c Authority-separation evidence check (strict)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_authority_separation_evidence.py -q --tb=short` |
| **Scope** | Design/GNC/contained-v2/pending-board-event/operations authority boundaries from R7-005 through the server models, APIs, and board consumers |
| **Tier** | strict |
| **SR** | SR-DOC-AUTHORITY-SEPARATION-001 |
| **Why** | Proves that qualified GNC remains active as `FlightGncPackage`; `FlightExecutionPackage v2` and OperationalMission v1 are historical/read-only and fail every forward transition; no replacement board-event or operational authority is claimed yet. It also rejects the retired Mission/Params/Lock authority. |
| **Reproduce locally** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_authority_separation_evidence.py -v` |
| **Companion doc** | `docs/system/AUTHORITY_SEPARATION.md` |

### 4.5 Board manifest validation (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/board_manifest_validator.py --all -v` |
| **Scope** | `embedded/boards/<board>/board.yaml` for every board |
| **SR** | SR-BRD-001, SR-BRD-002 |
| **Tier** | strict |

### 4.6 Hardware catalog validation (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/hw_catalog_validate.py -v` |
| **Scope** | `data/hw_catalog/*.yaml` against `data/hw_catalog/_schema/*.yaml` |
| **SR** | SR-HW-CAT-001, SR-HW-CAT-002 |
| **Tier** | strict |

### 4.7 Pybind11 build (strict)

| Field | Value |
|---|---|
| **Command** | `cmake -S py_glue -B py_glue/build -GNinja -DCMAKE_BUILD_TYPE=Release && cmake --build py_glue/build` |
| **Scope** | `core_cpp/` + `py_glue/bindings/` |
| **Tier** | strict |
| **Why before tests** | every Python test that touches a binding (~80% of the suite) would `ImportError` without the `.so` |

### 4.8 Unit + integration tests (strict)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/ -q --tb=short --maxfail=10 --ignore=py_glue/tests/property` |
| **Scope** | every `py_glue/tests/test_*.py` except property tests |
| **Tier** | strict |
| **`--maxfail=10`** | stop after 10 failures to keep PR feedback fast — author still sees enough signal to start debugging |

### 4.9 Property tests with strict-warning gate (strict)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/property/ -q --tb=short -W error::Warning` |
| **Env** | `JIHAD_HYPOTHESIS_PROFILE=ci` (1000 examples per property) |
| **Scope** | `py_glue/tests/property/test_*.py` |
| **Tier** | strict |
| **SR** | SR-BEN-060, SR-BEN-061 |
| **`-W error::Warning`** | **upgrades every Python warning to a hard failure**. This is the long-term guard that prevents P0.1 from regressing — if a new strategy emits a HypothesisWarning, CI catches it before merge. |
| **Reproduce locally** | `PYTHONPATH=py_glue JIHAD_HYPOTHESIS_PROFILE=ci pytest py_glue/tests/property/ -W error::Warning` |

### 4.10 Preflight aggregator tests (strict)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/test_preflight_aggregator.py -v --tb=short` |
| **SR** | SR-BEN-070, SR-BEN-071 |
| **Tier** | strict |
| **Why separate step** | aggregator failures are flight-safety-relevant; making them their own step means the PR comment shows the failure name explicitly |

### 4.11 Coverage gate (informational baseline)

| Field | Value |
|---|---|
| **Command** | `PYTHONPATH=py_glue python3 -m pytest py_glue/tests/ --ignore=py_glue/tests/property --cov --cov-report=term --cov-report=xml:coverage.xml -q --tb=no \|\| true` |
| **Scope** | `py_glue/m13_py/` modules |
| **Tier** | informational (Phase 1, `fail_under = 0`) |
| **SR** | SR-CI-COV-001 |
| **Artifact** | `coverage-report` — `coverage.xml` uploaded for PR delta comparison |
| **Promotion plan** | P0.8.2 — raise `fail_under` to 60 % module-by-module once post-R7 test suite stabilises |

### 4.12 Hypothesis counter-example guard (advisory)

| Field | Value |
|---|---|
| **Command** | shell `if [ -d ".hypothesis_db" ] && ...` |
| **SR** | SR-BEN-061 |
| **Tier** | advisory (emits `::warning::` annotation, never fails) |
| **Why** | committed counter-example seeds are reproducibility gold; we surface their presence so reviewers can decide whether to ship the fix that owns them |

### 4.13 Rule #34 + Zarchan Ch.1 — sim_dt vs time constants (strict, J-R7.CH1.D)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_sim_dt_vs_time_constants.py` |
| **Scope** | every preset under `web/public/data/rocket_models/<id>/` — scans `rocket_properties.yaml` + sibling `hardware.yaml` + `stages/<id>/hardware.yaml` for τ fields and enforces `effective_sim_dt_s ≤ τ_min / k_factor` (default `k_factor = 5`) |
| **Tier** | strict |
| **SR** | SR-DSN-RULE34-SIM-DT-001 |
| **Rule** | Rule #34 (Approximation Fidelity Contract) — runtime-data side. Companion to `tools/check_approximation_contract.py` contract #7 (registry side). |
| **Anchor** | Zarchan, *Tactical and Strategic Missile Guidance*, Ch.1 page 5: «an initial step size is chosen to be SEVERAL TIMES SMALLER than the smallest time constant of the system». |
| **Recognised τ fields** | `actuator.tau_servo` / `tau_servo_s` / `tau_servo_per_fin` (list-min) + any leaf key ending in `_tau_s` / `_tau` (scalar or list) + any leaf key ending in `_cutoff_hz` / `_bandwidth_hz` (converted via `τ = 1 / (2π × f_c)`). Sample-rate fields (`imu_rate_hz`) are NOT cutoffs and are excluded by construction. |
| **Effective sim_dt source** | `recommended_mission.sim_dt_s` from `rocket_properties.yaml` when declared; else the system default `0.01 s` (mirrors `RunRequest.dt` in `schemas.py`). |
| **Waivers** | `docs/system/SIM_DT_WAIVER.yaml` — each entry carries `preset_id`, observed `sim_dt_s`, observed `tau_min_s`, `reason`, `added_in`, and explicit `remove_session` (Rule #11 self-cleaning). Founding population: 35 / 38 presets waived honestly because no preset authors its own `sim_dt_s` (Rule #38 — documents the whole-catalog drift instead of relaxing `k_factor` to fudge the gate green). |
| **Reproduce locally** | `python3 tools/check_sim_dt_vs_time_constants.py --report` (advisory, exit 0) or `--check` (default, exit 1 on any unwaived violation). Optional overrides: `--k-factor 2.0` (RK4-aware), `--default-sim-dt 0.005` (override system default), `--catalog-root <path>`, `--waiver <path>`. |
| **Companion tests** | `tools/tests/test_check_sim_dt_vs_time_constants.py` — 8 tests covering vacuous-pass / k=5 boundary / cutoff-hz conversion / list-τ min / system-default fallback / waiver bypass / `--report` exit-code downgrade. |
| **Why** | Rule #32 already pins `sim-integration-dt` to the *envelope* `[1e-6, 0.1] s` (`physical_envelope.hpp::kSimIntegrationDtMaxS`), but that bound cannot see the loop's *fastest* time constant. A perfectly "in-envelope" `dt = 0.01 s` is still wrong for a rocket whose actuator has `τ = 0.005 s` — the dominant pole gets aliased and RK4 starts producing fiction within the first second. This gate closes the data-side enforcement gap of the Rule #34 + Ch.1 contract that J-R7.CH1.B closed on the registry side. |

### 4.14 J-GS.2.5 — gain-table Lipschitz continuity (strict, auto-discovers canonical YAML)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_gain_table_lipschitz.py --check` |
| **Scope** | every rocket under `web/public/data/rocket_models/<id>/` that ships a `gain_table.json` sidecar (24 / 38 rockets at 2026-06-02) — bounds `‖K[i+1,j] - K[i,j]‖_F / Δmach` and `‖K[i,j+1] - K[i,j]‖_F / Δalt` per adjacent grid cell |
| **Tier** | strict (the 4 gain-table gates are wired in `tools/tests/test_check_gain_table_gates.py` and run via the `python` job) |
| **SR** | SR-DSN-GAIN-SCHEDULE-LIPSCHITZ-001 |
| **Rule** | Rule #34 (Approximation Fidelity Contract — bilinear-interp-between-anchors is the approximation, Lipschitz bound is the parity proof) + Rule #18 (derive-cache-verify — bounds derived from measured rates, cached in the canonical YAML, verified by the gate). |
| **Canonical bounds YAML** | `docs/system/LIPSCHITZ_BOUNDS.yaml` — per-archetype bounds (5 archetypes: A1_tactical 50/0.01, A2_sam 1800/0.35, A3_srbm 12000/2.5, A4_cruise 9000/0.60, A6_hgv 6500/3.0) + 7 per-rocket overrides. Each entry carries a `rationale:` field documenting the measured-rate maximum + ≥ 20 % engineering margin behind the bound (Rule #34 audit trail). |
| **Auto-discovery** | When invoked WITHOUT `--bounds-yaml`, the gate **auto-discovers** the canonical YAML if present (J-GS.5.2-CRUISE-FOLLOWUP H1, 2026-06-02). The first line of stdout becomes `ⓘ auto-discovered bounds from docs/system/LIPSCHITZ_BOUNDS.yaml (pass --bounds-yaml to override)` and the source label `(auto-discovered)` surfaces in the bound-source banner so the operator never sees a bound applied without seeing WHICH YAML fired (Rule #38 honesty + Rule #36 output provenance). |
| **Explicit override** | `python3 tools/check_gain_table_lipschitz.py --check --bounds-yaml <path>` always wins over auto-discovery (Rule #24 extensibility — the operator override stays cleanly opt-in). The explicit-flag pathway is **fail-loud** (Rule #13): missing file → exit 2 + `❌ --bounds-yaml path does not exist` to stderr; YAML parse error → exit 2 + `❌ --bounds-yaml could not be parsed`. The auto-discovery pathway is **soft-fallback**: parse failures degrade to CLI defaults with a stderr warning so the host bootstrap path without PyYAML stays unaffected (the user did NOT ask for the YAML; the explicit user request stays loud). |
| **Resolution order** | per-rocket override → per-archetype bound (from `meta.family` in `rocket_properties.yaml` via `_ARCHETYPE_RULES` table, most-specific-first) → yaml-default → CLI fall-through (50/0.01). Each violation diagnostic surfaces `bound_src=<source>` so the operator sees which knob fired. |
| **Reproduce locally** | `python3 tools/check_gain_table_lipschitz.py --check` (default, exit 1 on any violation — auto-discovers the canonical YAML) or `--report` (advisory, exit 0 — same auto-discovery). To override the canonical YAML: `--bounds-yaml <path>`. To dump per-rocket resolution: any invocation prints `  - <rocket>: bounds resolved via <source> → mach<= <m>, alt<= <a>` before the verdict. |
| **Companion tests** | `tools/tests/test_check_gain_table_gates.py` — 29 tests covering the 4 gain-table gates (parity + derived + lipschitz + envelope); the 9 lipschitz tests include the per-archetype YAML pathway, per-rocket-overrides-archetype precedence, fail-loud on missing `--bounds-yaml`, and **auto-discovery of the canonical YAML** (J-GS.5.2-CRUISE-FOLLOWUP H1). |
| **Why** | Bilinear interpolation between gain anchors is the runtime approximation `LqrScheduler2D` / `ThreeLoopScheduler` / `HinfScheduler` apply between adjacent design points. A Lipschitz violation means the schedule jumps too quickly between cells — the runtime interpolation will produce a control-transient spike when the in-flight Mach / altitude crosses the discontinuity. Catching it at design time keeps the operator out of that surprise. The per-archetype bounds reflect physics: cruise / SAM / SRBM / HGV envelopes have intrinsically larger `Δq / q` swings than tactical (q varies 10×..120× vs ~2×), so their gain rates-of-change are naturally larger per Mach unit. Tightening the tactical default to fit cruise would either reject valid schedules (false positives) or weaken the bound for tactical (false negatives) — hence the per-archetype YAML. The auto-discovery makes the canonical YAML the default lens rather than something the operator must remember to pass. |

### 4.15 Rule #101 — qualified-package execution equivalence (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_pipeline_equivalence.py --check` |
| **Scope** | Recursive fields of the active `FlightGncPackage`, deprecated tombstones for contained `FlightExecutionPackage v2` fields, `docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml`, and evidence named by every `wired` entry. A future board-event package enters scope only after its contract is active. |
| **Tier** | strict; 100% registration coverage is blocking, while honest `partial` / `pending` rows remain visible until package-native replay/HIL evidence exists |
| **Rule** | Rule #101 (Qualified-Package Execution Equivalence) + Rule #5 rung 2/3 evidence |
| **Why** | Design RunRequest/SimulationScenario values are not board payloads. Every accepted field of an active flight package must be registered; `wired` requires package-byte A→B→A replay evidence with an observable delta and tolerance. Containment/rejection is not execution-equivalence evidence, so every retained v2 row is `deprecated` and cannot authorize release or board activation. |
| **Reproduce locally** | `python3 tools/check_pipeline_equivalence.py --check`; use `--report` only for advisory local inventory output. |
| **Companion tests** | `tools/tests/test_check_pipeline_equivalence.py` guards active-package discovery, registration coverage, evidence integrity, and exclusion of RunRequest/design-scenario payloads. Phase-0B containment is additionally exercised by `py_glue/tests/test_flight_execution_v2_containment.py`. |

### 4.16 Rule #112 — simulation-oracle isolation (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_simulation_oracle_isolation.py --check` |
| **Scope** | `FlightNavInput`; `jihad_core_flight` source set; firmware navigation dispatch; embedded runtime/board production sources; navigation SRS; fail-closed behavioral proofs |
| **Tier** | strict from founding; no advisory interval |
| **SR** | SR-NAV-ORACLE-ISO-001 + corrected SR-NAV-EKF22-001 + SR-RT-EKF-ON-SCHED-001 |
| **Rule** | Rule #112 (Simulation-Oracle Isolation) + Rule #6 source sets + Rule #13 fail-loud + Rule #59 test-the-tester |
| **Registry** | `docs/system/ORACLE_ISOLATION_CONTRACTS.yaml`; transitional exact-token debts only in `docs/system/ORACLE_ISOLATION_ALLOW_LIST.yaml` with owner + `remove_by_session` |
| **Companion tests** | `tools/tests/test_check_simulation_oracle_isolation.py` — positive sensor boundary, truth-field/source/dispatch negatives, comment edge, exact allow-list, malformed YAML, and live-repository smoke. Boundary/runtime proofs are `FlightInputRejectsSimulationSnapshotConversion`, `RequiresPhysicalInitialization`, `InvalidSensorFailsClosedAndLatches`, and `NavigationFailureStopsBeforeGuidanceAndPhysics`. |
| **Why** | An estimator fed plant truth can look perfectly accurate while physical navigation is broken. The gate protects information provenance rather than only class/source placement, and also scans SRS so a stale requirement cannot order the bug back into the code. |

### 4.17 Rule #115 — discriminator-payload transition closure (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_discriminator_transition_closure.py --check` |
| **Scope** | `docs/system/DISCRIMINATOR_TRANSITION_CONTRACTS.yaml` v2; AST-discovered backend candidate inventory; declared transition/hydration entrypoints; generated launcher union + typed target union; backend validators; raw spread and direct discriminator assignments under the configured frontend scan roots |
| **Tier** | strict from founding; no advisory interval |
| **SR** | SR-RULE115-001 + SR-RULE115-002 |
| **Rule** | Rule #115 + Rule #14/#79 boundary typing + Rule #23 shared helper + Rule #59 test-the-tester |
| **Generated mirror** | `python3 tools/generate_launcher_config_types.py --check`; regenerate with `--write` after changing a Pydantic launcher config schema |
| **Companion tests** | `tools/tests/test_check_discriminator_transition_closure.py` (15 gate tests) plus the six-case behavioral matrix referenced by each registry contract |
| **Why** | Static validation can correctly reject a mixed variant only after the UI has already created it. The gate now discovers potential pairs/unions from Python AST, requires every one to be contract-linked or explicitly classified, prevents spread/direct discriminator mutations, and repairs stale local/server records before autosave can issue the first invalid PATCH. |

### 4.18 Rule #116 — intra-step dynamics event semantics (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_dynamics_event_semantics.py --check` |
| **Scope** | `docs/system/DYNAMICS_EVENT_SEMANTICS.yaml`; source predicates and runtime proofs for launcher transition, ignition, burnout, separation, and guidance-mode handoff |
| **Tier** | strict from founding; no advisory interval |
| **Rule** | Rule #116 + Rule #15 root-cause + Rule #20 determinism + Rule #59 test-the-tester + Rule #62 closed taxonomy |
| **Registry** | `docs/system/DYNAMICS_EVENT_SEMANTICS.yaml` (5/5 founding event kinds enforced, zero debt) |
| **Companion tests** | `tools/tests/test_check_dynamics_event_semantics.py` — 14 tests covering complete/missing kinds, taxonomy, boundary signs/triplet, equality/operator conflict, dense trace, broken references, exact temporary debt, duplicate IDs, malformed YAML, CLI modes, and live smoke. |
| **Why** | A deterministic integrator can still move a discontinuous event by one tick if one implementation evaluates the predicate at the outer-step boundary and another reevaluates it inside substages. End-state tests often hide that phase error. The gate binds every event to its evaluation/crossing/equality phase, ownership/visibility handoff, exact boundary triplet, and dense ±2Δt evidence; legacy replacements additionally bind call-order provenance and a comparison proof. |

### 4.19 Rule #47 — atomic capability exposure (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_capability_exposure_contracts.py --check` |
| **Scope** | `docs/system/CAPABILITY_EXPOSURE_CONTRACTS.yaml`; every declared algorithm, enum value, or capability. Operator entries require C++/binding/server/schema/UI/E2E evidence. Internal-only entries require implementation evidence plus a token leak scan over explicit public roots. |
| **Tier** | strict from founding; no inherited partial contracts |
| **SR** | SR-RULE47-CAPABILITY-ATOMIC-001 |
| **Rule** | Rule #47 strengthened by Rules #1/#4/#10/#16/#49/#59/#61 |
| **Registry** | `docs/system/CAPABILITY_EXPOSURE_CONTRACTS.yaml` |
| **Companion tests** | `tools/tests/test_check_capability_exposure_contracts.py` — complete operator positive; missing binding/UI test/non-atomic/stale fragment negatives; internal clean/leak/missing-guard cases; invalid taxonomy; duplicate ID; live smoke. |
| **Why** | Field-level audience tags do not stop an algorithm or enum from landing only in the numerical core while its operator surface is deferred. This gate makes public capability delivery atomic and makes an internal-only classification fail closed against later leakage. |

### 4.20 Rules #16/#85 — exact local-debt ratchets (strict)

| Field | Value |
|---|---|
| **Commands** | `python3 tools/check_orphan_ratchet.py --check --base-ref "$RULE_ENFORCEMENT_BASE_REF"`; `python3 tools/check_visual_clamp_ratchet.py --check --base-ref "$RULE_ENFORCEMENT_BASE_REF"` |
| **Scope** | Complete identity sets for `UI_RUNTIME_REACH.yaml::ui_orphan` and `buildLauncher.ts::clamp(cfg/spec)` |
| **Baselines** | `UI_ORPHAN_BASELINE.yaml` schema v2: 13 identities; `VISUAL_CLAMP_BASELINE.yaml` schema v2: 27 identities |
| **Failure** | New identity, same-count substitution, stale reduction, baseline increase, history rewrite, or untrusted/missing Git event baseline |
| **History boundary** | `pull_request.base.sha` for PRs; `push.before` for pushes; explicit ancestor SHA for manual runs |
| **Companion tests** | `test_exact_identity_ratchet.py`, both gate suites, and `test_migrate_local_ratchets_v1_to_v2.py` |

### 4.21 Rule #59 — semantic test-the-tester (strict)

| Field | Value |
|---|---|
| **Static command** | `python3 tools/check_gate_test_coverage.py --check` |
| **Execution command** | `python3 tools/check_gate_test_coverage.py --run-tests` |
| **Scope** | Every `tools/check_*.py`, including the meta-gate itself; evidence may live in `tools/tests/` or `py_glue/tests/` |
| **Tier** | strict |
| **Contract** | At least five pytest-collectable substantive cases; distinct negative/positive/edge/live-smoke roles; distinct exemption role when an executable exemption surface exists |
| **Rejects** | `pass`, ellipsis, constant/self tautologies, nested non-collected tests, reused role evidence, stale/missing exact role overrides, and any open tracked legacy gap |
| **Registry** | `docs/system/GATE_TEST_ROLE_OVERRIDES.yaml` schema v1 with closed role taxonomy |
| **Current evidence** | 171/171 gates `ok`; 0 orphan, 0 tracked legacy, 0 quality gap, 0 configuration error; the sharded MOCK_DEBT and Rule #58 outcome gates are included |
| **Local reproduction** | `tools/local_ci.sh --gate-tests` |

### 4.22 Rules #7/#62 — bounded sharded mock-debt registry (strict)

| Field | Value |
|---|---|
| **Command** | `python3 tools/check_mock_debt_registry.py --check` |
| **Scope** | `docs/system/MOCK_DEBT.yaml`, all declared `docs/system/mock_debt/{active,archive}/*.yaml`, generated summary, and Python consumers |
| **Tier** | strict |
| **Contract** | ≤64 KiB manifest; ≤256 KiB shards; ≤4 MiB total; ≤300 active and ≤2000 archived entries; global ID uniqueness; closed taxonomy/lifecycle; SHA-256, byte, and count binding; deterministic ID order; fresh review summary |
| **Consumer rule** | Python consumers must use `tools/mock_debt_registry.py`; direct manifest/shard reads fail |
| **Migration evidence** | schema v1 source: 635 entries and SHA-256 `97844516e87c2dcd2611009110d9253e8136021d76554b560caed285b061e6d8`; schema v2: 235 active + 400 archived = 635 unique IDs |
| **Companion tests** | `tools/tests/test_check_mock_debt_registry.py` covers preservation, reviewed duplicate resolution, missing legacy fields, digest tamper, cross-shard duplicates, taxonomy, aliases, consumer bypass, size, stale summary, and live smoke |
| **Local reproduction** | `tools/local_ci.sh --mock-debt` |

---

## 5. `cpp-embedded` job — gate inventory

### 5.1 Embedded bench + ctest (strict)

| Field | Value |
|---|---|
| **Command** | `cmake -S embedded -B embedded/build -GNinja -DJIHAD_BUILD_TESTS=ON && cmake --build embedded/build && ctest --test-dir embedded/build --output-on-failure --parallel 4` |
| **Scope** | `embedded/runtime/`, `embedded/boards/`, `embedded/bench/noop/`, `core_cpp/tests/` |
| **Tier** | strict |

### 5.2 Pyro MCDC coverage gate (strict, DAL-B)

| Field | Value |
|---|---|
| **Command** | builds `core_cpp/build-cov/` with `-DJIHAD_PYRO_COVERAGE=ON`, runs `test_pyro_arming` + `test_pyro_controller`, asserts 100 % line + 100 % branch via `tools/check_pyro_mcdc.py` |
| **Scope** | `core_cpp/src/safety/pyro_*.cpp` only |
| **Tier** | **strict** (J-R2.5.5 / SR-PYR-MCDC-001 — DAL-B) |
| **Artifact** | `pyro-mcdc-report` — `core_cpp/build-cov/coverage_pyro/` |

---

## 6. `web-typecheck` job — gate inventory

### 6.1 `vue-tsc --noEmit` (strict)

| Field | Value |
|---|---|
| **Command** | `npx vue-tsc --noEmit -p tsconfig.app.json` |
| **Scope** | every `.ts` / `.vue` under `web/src/` |
| **Tier** | strict |

### 6.2 Vitest (strict, unit tests only)

| Field | Value |
|---|---|
| **Command** | `npx vitest run --reporter=dot` |
| **Scope** | `web/src/**/*.spec.ts` |
| **Tier** | strict |
| **Excludes** | Playwright e2e tests (run separately on demand) |

---

## 7. Config locations

| File | Tool | What it configures |
|---|---|---|
| `pyproject.toml` `[tool.ruff]` | ruff | line length, target version, exclude list, rule selection |
| `pyproject.toml` `[tool.ruff.lint.per-file-ignores]` | ruff | per-path rule waivers (must carry justification) |
| `pyproject.toml` `[tool.coverage.run]` / `[tool.coverage.report]` | pytest-cov | coverage source, omit list, exclude lines, `fail_under` floor |
| `pytest.ini` | pytest | testpaths, markers, plugin opt-outs |
| `py_glue/tests/property/conftest.py` | hypothesis | profile registration (quick / ci / thorough) |
| `requirements.txt` (root) | pip | re-includes `py_glue/requirements.txt` + dev tools (ruff, pytest-cov, pyyaml) |
| `py_glue/requirements.txt` | pip | runtime deps (numpy, fastapi, pydantic, …) |

---

## 8. Adding a new gate — checklist

1. **Is it strict or informational?** Use the §3 rule. A strict gate
   that turns on for a broken subsystem becomes noise.
2. **Write the SR** in `docs/system/SRS.yaml` first. Without an SR
   the traceability matrix has nothing to anchor the gate to.
3. **Add the step** to `.github/workflows/test.yml`. The step name
   must include the SR reference: `Lint gate (...) — P0.8, SR-CI-LINT-001`.
4. **Document the command, scope, and reproduce-locally recipe**
   here in §4 / §5 / §6.
5. **Upload an artifact** if the gate produces evidence (coverage
   XML, MCDC HTML, lint report) so PR reviewers can see the delta
   without re-running CI.
6. **Verify locally**: run the exact CI command from the repo root
   and confirm it exits 0 on a clean tree.
7. **Prove the gate itself**: Rule #59 requires substantive
   negative/positive/edge/smoke cases and CI execution via
   `check_gate_test_coverage.py --run-tests`.

---

## 9. SR coverage

| SR | DAL | Phase | Anchor in this doc |
|---|---|---|---|
| SR-CI-LINT-001 | C | P0.8 | §4.1 (lint strict scope) |
| SR-CI-COV-001 | C | P0.8 | §4.11 (coverage informational) |
| SR-DOCS-PREFLIGHT-001 | B | R5 / P0.4 | §4.4 (preflight drift) |
| SR-DOC-ROCKETS-001 | C | R7.0.3 | §4.4b (rocket catalog drift) |
| SR-DOC-AUTHORITY-SEPARATION-001 | B | R7.0 / R7-005 | §4.4c (authority-separation evidence) |
| SR-DOC-ADR-001 | C | R7.0.2 | §4.4d (ADR consistency) |
| SR-DOC-BOARDS-001 | B | R7.1.4 | §4.4e (board catalog drift) |
| SR-DSN-ENUMS-003 | C | R3 | §4.3 (schema drift) |
| SR-BEN-060, SR-BEN-061 | B | R5.10 | §4.9 (property tests) |
| SR-BEN-070, SR-BEN-071 | B/A | R5.11 | §4.10 (aggregator) |
| SR-PYR-MCDC-001 | **B** | R2.5 / J-R2.5.5 | §5.2 (pyro MCDC) |
| SR-BRD-001, SR-BRD-002 | B | R2.1 | §4.5 (board manifest) |
| SR-HW-CAT-001, SR-HW-CAT-002 | B | R2.1 / Sprint 2a | §4.6 (HW catalog) |
| SR-DSN-RULE34-SIM-DT-001 | B | J-R7.CH1.D | §4.13 (sim_dt vs τ_min — Zarchan Ch.1) |
| SR-DSN-GAIN-SCHEDULE-LIPSCHITZ-001 | B | J-GS.2.5 + J-GS.VERIFY.F4 + J-GS.5.2-CRUISE-FOLLOWUP H1 | §4.14 (gain-table Lipschitz continuity — auto-discovers canonical YAML) |
| Rule #101 | B | J-PIPELINE.E2E.7 | §4.15 (qualified-package equivalence — strict) |
| SR-RULE115-001, SR-RULE115-002 | B/C | J-RULE115.DISCRIMINATOR-TRANSITION-CLOSURE | §4.17 (discriminator-payload transition closure — strict) |
| SR-RULE47-CAPABILITY-ATOMIC-001 | B | J-RULE47.ATOMIC-CAPABILITY-EXPOSURE | §4.19 (atomic capability exposure — strict) |

---

## 10. Change log

| Date | Change |
|---|---|
| 2026-07-31 | J-RULE59-SEMANTIC-GATE-TESTS — replaced `def test_*` counting with substantive-oracle and distinct-role validation, included the meta-gate itself, closed the final ten legacy gaps with 50 tests, removed debt amnesty, and wired execution of every evidence module in CI and local CI. |
| 2026-07-30 | J-RULE11.PENDING-MEMORY-DISTILLATION — replaced the unbounded session-log contract with a 10 KiB active-plan budget, one 2 KiB current closure, deterministic archive rotation, and SHA-256 archive verification. |
| 2026-05-18 | P0.8 initial — root `requirements.txt`, `pyproject.toml` with ruff + coverage config, two-tier lint, preflight drift step, `-W error::Warning` for property tests, informational coverage gate. |
| 2026-05-18 | R7.0.3 — rocket catalog drift gate added as §4.4b. 15 previously-hidden rockets now appear in the Vue picker. |
| 2026-05-19 | SSOT cleanup — `sync_rocket_catalogs.py`, `test_rocket_catalog_sync.py`, `verify_promotion.py` removed; replaced by `check_rocket_ssot.py`, `test_rocket_ssot_gate.py`, `test_web_public_schema.py`. |
| 2026-06-02 | J-R7.CH1.D — added §4.13 `check_sim_dt_vs_time_constants.py` (Rule #34 + Zarchan Ch.1 page 5 «several times smaller than the smallest time constant»); founding waiver populated with 35 of 38 presets in `SIM_DT_WAIVER.yaml` (Rule #38 honest documentation of whole-catalog drift, pending the `J-R7.CH1.D.PRESET-FOLLOWUP` session). |
| 2026-06-02 | J-GS.5.2-CRUISE-FOLLOWUP H1 — added §4.14 `check_gain_table_lipschitz.py`; gate now **auto-discovers** `docs/system/LIPSCHITZ_BOUNDS.yaml` when invoked without `--bounds-yaml` so `python3 tools/check_gain_table_lipschitz.py --check` exits 0 by default on the live 24-rocket catalog (was exit 1 unless the operator passed `--bounds-yaml docs/system/LIPSCHITZ_BOUNDS.yaml`). Explicit-flag pathway preserved as the operator override (Rule #24) and stays fail-loud on missing/unparseable files (Rule #13); 29/29 sibling tests pass + 1 new auto-discovery test. |
| 2026-06-09 | J-PIPELINE.E2E.7 closure — added §4.15 `check_pipeline_equivalence.py --report` as the Rule #101 advisory workflow gate, plus its Rule #59 gate-tool tests. |
| 2026-07-22 | J-RULE115.DISCRIMINATOR-TRANSITION-CLOSURE — added strict Rule #115 registry/codegen/helper/hydration/raw-spread gate and its 10 Rule #59 tests. |
| 2026-07-22 | J-RULE116.EVENT-BOUNDARY-SEMANTICS — added strict Rule #116 source-bound event-phase/ownership/boundary/dense-trace gate and its 14 Rule #59 tests. |
| 2026-07-22 | J-RULE47.ATOMIC-CAPABILITY-EXPOSURE — strengthened Rule #47 with a strict capability-level audience contract: operator features close six layers atomically; internal-only features carry a public-token leak guard; 11 Rule #59 tests. |

---

## 11. Open follow-ups

| ID | Description | Anchor |
|---|---|---|
| **P0.8.1** | Bulk `ruff --fix` sweep on the ~184 auto-fixable errors outside the strict scope (`F401`, `F841`, `F541`, `E401`). Promote `ruff check .` from informational to strict. | §4.2 |
| **P0.8.2** | Raise `fail_under` floor module-by-module post-R7. Start with the bench subsystem (already at high coverage). | §4.11 |
| **P0.8.3** | Wire `mypy --strict` for the `py_glue/m13_py/server/bench/` subsystem (small, well-typed, easy first slice). | future |
| **P0.8.4** | Add a smoke-test gate that boots the FastAPI app, hits `/api/health`, and tears it down — catches import-time regressions that unit tests miss. | future |
