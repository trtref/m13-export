# Catalog YAML Runtime Audit

> **Session**: `J-CATALOG-WIRE.5.METADATA-AUDIT`
> **Closure date**: 2026-06-08
> **Plan**: `CATALOG_RUNTIME_WIRE_PLAN.md` v1.2 § Phase 5 Step 5.1

This document is the canonical reference for every top-level YAML block
under `web/public/data/rocket_models/<id>/rocket_properties.yaml`. For
each block it records:

1. **Intended runtime consumer** — what the catalog author meant the block
 to drive.
2. **Actual current consumer** — what the live `POST /api/runs` +
 `/api/runs/montecarlo` + sign endpoints actually do with it.
3. **Decision** — `wired` / `display_only` / `deferred` / `deprecated`,
 with the closure session (or open MOCK_DEBT id) when not `wired`.

The audit closes `MOCK_DEBT::catalog-metadata-blocks-display-only-pending`
and `MOCK_DEBT::catalog-stability-runtime-warning-pending` (which were
both audit-only entries waiting on this document — no code change needed
because the runtime consumers were already in place at the time of the
v1.1 plan revision).

The audit also confirms the 8 wired-correctly checkpoints from the v1.1
audit and documents the 4 remaining gaps Phase 5 closed (3 of which were
already implemented before this audit; the 4th is the
`MonteCarloResponse.warnings` wire shipped alongside this document in
`J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE`).

---

## Coverage Inventory (38 rockets)

The catalog ships **18 unique top-level YAML keys** across the 38
rocket directories. Coverage (per `python3 -c "import yaml, glob; …"`
sweep 2026-06-08):

| Block | Coverage | Audit row | Decision |
|---|---|---|---|
| `schema_version` | 38/38 | Schema discipline | ✅ wired (Rule #14 + Rule #78) |
| `meta` | 38/38 | §1 | ✅ wired |
| `geometry` | 38/38 | §2 | ✅ wired (core physics) |
| `mass` | 38/38 | §3 | ✅ wired (core physics) |
| `stages` | 38/38 | §4 | ✅ wired (multi-stage path) |
| `aero` | 38/38 | §5 | ✅ wired (CSV resolution) — Phases 1-4 closed |
| `launch` | 38/38 | §6 | ✅ wired (mode + IC) |
| `propellant`† | 38/38 | §7 | ✅ wired (mdot path closed J-FAULT.CAT5.MDOT-WIRE) |
| `mission_envelope` | 38/38 | §8 | ✅ wired (Rule #18 sandbox warn + strict 422) |
| `stability` | 38/38 | §9 | ✅ wired (Rule #18 R7.RULE18-STAB-B3) |
| `recommended_gnc` | 38/38 | §10 | ✅ wired (Phase 5 — J-CATALOG-WIRE.5.RECOMMENDED-GNC) |
| `recommended_mission` | 38/38 | §11 | ✅ wired (Phase 5 — J-CATALOG-WIRE.5.RECOMMENDED-MISSION) |
| `validation` | 24/38 | §12 | ✅ wired (Phase 5 — J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE) |
| `capabilities` | 24/38 | §13 | 🟡 **deferred** (redundancy audit, Step 5.5 below) |
| `envelope` | 24/38 | §14 | 📐 display-only (manifest metadata) |
| `seekers` | 20/38 | §15 | 🟡 **deferred** (Rule #34 closed-loop session — `J-RULE34-SEEKER-CLOSED-LOOP`) |
| `provenance` | 38/38 | §16 | 📐 display-only + sign-time provenance (Rule #67) |
| `actuators` | 1/38 | §17 | 📐 display-only (Gehad1 TVC metadata — Phase 2.B wires `cll_delta_2d`) |
| `rcs` | 1/38 | §18 | 📐 display-only (1 rocket — RCS thruster geometry, not in run pipeline yet) |

† `propellant` is nested under `stages[].propellant` (not a top-level
block) — covered in §7 for clarity.

**Legend**:

- ✅ **wired** — block drives runtime decisions (controller selection,
 trajectory physics, validation gate). Grep proof of the consumer chain
 lives in `CATALOG_FIELD_REACH.yaml::status: wired`.
- 📐 **display_only** — block is read by Pydantic + displayed in the UI
 or copied into a sign-time manifest, but does not influence the
 trajectory. Allow-listed in `CATALOG_FIELD_REACH_ALLOW_LIST.yaml`.
- 🟡 **deferred** — runtime consumer is known but not yet built; tracked
 in `MOCK_DEBT.yaml` with `remove_by_session`.

---

## §1 `meta` — display + provenance

**Coverage**: 38/38.

**Intended consumer**: UI (Page 1.0 catalog picker, sidebar display,
sign-time manifest).

**Actual consumer**: ✅ wired.

- `meta.id` — primary key; `presets.get_preset(meta.id)` is the canonical
 catalog lookup.
- `meta.display_name`, `meta.family` — wizard Page 1.0 / 2.x filtering.
- `meta.dal_target`, `meta.maturity_level` — Rule #95 physical
 validation provenance + Rule #67 sign-time manifest.
- `meta.designed_by`, `meta.source_dataset` — display + audit trail.

**Decision**: ✅ wired. No action.

---

## §2 `geometry` — core physics

**Coverage**: 38/38.

**Intended consumer**: aerodynamics + structural + thermal models.

**Actual consumer**: ✅ wired.

- `geometry.length_m`, `geometry.diameter_m` → `RocketPreset.L_ref`,
 `D_body`, `S_ref` → `AerodynamicsModel` ctor + `Simulator` integration.
- `geometry.wall_thickness_mm` → `StructuralModel` strain calc.
- `geometry.nose_shape`, `geometry.fin_location_kind` → Barrowman static
 margin derivation (`stability` block), wing/canard placement.
- `geometry.fin_set` → fin deflection coefficient interpolation.

**Decision**: ✅ wired. The chain is verified by
`CATALOG_FIELD_REACH.yaml::geometry-*` entries.

---

## §3 `mass` — core physics

**Coverage**: 38/38.

**Intended consumer**: `MassPropertiesModel` (CG + inertia tensor).

**Actual consumer**: ✅ wired.

- `mass.mass_dry_kg`, `mass.mass_propellant_kg` → wet/dry mass timeline
 driven by thrust curve mdot (J-FAULT.CAT5.MDOT-WIRE).
- `mass.cg_dry_body_m`, `mass.cg_propellant_body_m` → CG migration with
 mass burn.
- `mass.inertia_dry`, `mass.inertia_propellant` → 6-DOF angular dynamics.

**Decision**: ✅ wired. Coverage extends across all 6 trajectory
integrators + Rule #74 cross-field invariants
(`payload_within_wet_mass`, `cg_within_frame`).

---

## §4 `stages` — multi-stage path

**Coverage**: 38/38 (single-stage rockets ship a 1-entry `stages` list).

**Intended consumer**: multi-stage runtime (cold/hot staging, fairing
drop, drop-tank, MIRV).

**Actual consumer**: ✅ wired. See the multi-stage maturity matrix; per-stage
custom aerodynamic grids and secondary tables cross the run wire and swap at
separation.

**Decision**: ✅ wired.

---

## §5 `aero` — CSV resolution + tables

**Coverage**: 38/38.

**Intended consumer**: `AerodynamicsModel` (Cd / Cn / Cm + damping + roll
+ Reynolds-aware CA + fin deflection moments).

**Actual consumer**: ✅ wired (post Phases 1-4 of this plan).

| Sub-block | Status | Closure session |
|---|---|---|
| `aero.aero_csv` (2-D Cd/Cn/Cm) | ✅ wired (always was) | — |
| `aero.fin_deflection_csv` (Cn_d/Cm_d) | ✅ wired | J-R7.48 |
| `aero.fin_deflection_csv` (Cl_d/CH_d, 7-col) | 🟡 **parser-captured + display only** (BTT cross-coupling); C++ moment-compute hot path deferred | `J-CATALOG-WIRE.2.B-CPP` (deferred — Phase 2.B, see `MOCK_DEBT::catalog-fin-cl-d-ch-d-cpp-wire-pending`) |
| `aero.damping_coeffs_csv` (Cmq/Cnq/Clp + Clnr/Cyr) | ✅ wired | `J-CATALOG-WIRE.1.DAMPING` |
| `aero.roll_aero_csv` (Cll 3-D) | ✅ wired (36/38 rectangular; 2 sparse rockets fall back to `Cll_static_default = 0.0`) | `J-CATALOG-WIRE.3.ROLL-AERO` (sparse-grid fill deferred — `MOCK_DEBT::catalog-roll-aero-sparse-grids-pending`) |
| `aero.ca_3d_motor_on_csv` + `motor_off_csv` (Reynolds-aware CA) | ✅ wired | `J-CATALOG-WIRE.4.CA-3D` |

**Decision**: ✅ wired (with two narrowly-scoped deferrals tracked in
`MOCK_DEBT.yaml`). No further action in this audit.

---

## §6 `launch` — launch mode + initial conditions

**Coverage**: 38/38.

**Intended consumer**: `Simulator` initial state (position + velocity +
attitude); `LaunchMode` discriminated union (free-body / rail / tube /
soft-tube / canister-VLS / silo / TEL / tower / aircraft-pylon /
aircraft-rail) wires through to per-archetype launcher config consumers.

**Actual consumer**: ✅ wired.

- `launch.mode` → `LaunchMode` enum dispatch in `presets.build_simulator`.
- `launch.attitude_deg`, `launch.azimuth_deg` → IC quaternion via
 `_quat_from_launch_angles`.
- `launch.altitude_m`, `launch.window_start/end` → IC altitude + window
 enforcement.
- `launch.launcher_config` (10 per-archetype shapes, Rule #79 typed
 companions) → `jihad_py.launchers.create()` → per-archetype C++
 `parse_config()` (rail length, tube barrel pressure, canister cells,
 silo doors, TEL elevation, etc).

**Decision**: ✅ wired. Coverage backed by `Rule #79` typed companions +
`Rule #18` launcher↔family compatibility warnings
(`_warnings.collect_launcher_compatibility_warnings`).

---

## §7 `stages[].propellant` — thrust + mdot

**Coverage**: 38/38 (every stage carries a `propellant` block).

**Intended consumer**: `PropulsionModel` (thrust force + mass-flow
timeline + multi-pulse + hot-stage + dual-thrust + strap-on summation).

**Actual consumer**: ✅ wired (post J-FAULT.CAT5.MDOT-WIRE).

- `propellant.kind` (solid / liquid / hybrid / air-breathing / ramjet /
 scramjet) — only `solid` ships in the catalog today (Rule #79 closed-set
 enforcement).
- `propellant.thrust_curve_csv` → `_load_thrust_curve_csv` → time +
 thrust + **mdot** (the latter wired in J-FAULT.CAT5.MDOT-WIRE,
 2026-06-08).
- `propellant.dual_thrust` → the physical dual-thrust motor model.
- Stage separation conditions, command-chain delays, and next-stage ignition
 offsets are intentionally absent from catalog propulsion. Stage 3 GNC owns
 them through the signed discrete-command design; the run projection applies
 that authority to the already-resolved physical stage stack.

**Decision**: ✅ wired. Cross-references:
- `MOCK_DEBT::propellant-thrust-curve-mdot-missing-42-stages` (closed)
- AGENTS.md §6.3 multi-stage maturity matrix (multi-pulse SRM,
 dual-thrust, strap-on, hot staging — all ✅ wired)

---

## §8 `mission_envelope` — reach gate

**Coverage**: 38/38.

**Intended consumer**: pre-launch mission feasibility gate (range +
altitude reach).

**Actual consumer**: ✅ wired via Rule #18 (J-MIS.3.1).

- `mission_envelope.range_max_m`, `mission_envelope.altitude_max_m`,
 `mission_envelope.launch_modes[]` → `_warnings.
 collect_mission_compatibility_warnings(mission_envelope, ...)` →
 sandbox warn + 422 under `strict_physics_check`.
- The Stage 2 wizard reach badge reads the same data via
 `GET /api/rockets/{id}/properties` so the operator's wizard view +
 the runtime gate agree (Rule #14).

**Decision**: ✅ wired. No action.

---

## §9 `stability` — controller compatibility

**Coverage**: 38/38 (every rocket carries `stability` with `derived:
true` + `derived_at` + `derived_from` per Rule #18).

**Intended consumer**: controller picker grey-out (wizard Page 3.4) +
runtime controller compatibility gate.

**Actual consumer**: ✅ **wired** (Rule #18 R7.RULE18-STAB-B3).

- `stability.classification` (`stable` / `marginal` / `unstable`) →
 `_warnings.collect_controller_compatibility_warnings(control_backend,
 classification)` → sandbox warn + 422 under `strict_physics_check`.
- The wizard Page 3.4 reads the same derived classification from
 `rocket.stability` → grey-out unsupported controllers → operator's UI
 picker + the runtime gate agree (Rule #14/#18).
- Underlying derivation: Barrowman static margin from `geometry` +
 `mass` + `fin_set`, cached as `stability.static_margin_calibers`,
 verified by `tools/check_stability_parity.py` against the live C++
 computation (±0.05 cal tolerance).

**Decision**: ✅ wired. The v1.0 plan claim "the runtime NEVER checks
stability" is stale — has been wired since
`J-R7.RULE18-STAB-B3` (2026-06-01). Closes
`MOCK_DEBT::catalog-stability-runtime-warning-pending` (audit-only
entry, no code change required).

---

## §10 `recommended_gnc` — engineering recommendation

**Coverage**: 38/38.

**Intended consumer**: "Apply recommended" wizard button (operator
opt-in) + runtime divergence advisory.

**Actual consumer**: ✅ wired.

- Wizard Page 3.x `<RecommendedGncCard>` reads
 `rocket.recommended_gnc.control` (3-tuple: controller, guidance,
 navigation) + recommended gains + allocation; operator clicks "Apply"
 to seed the GNC draft.
- Runtime: `_warnings.collect_recommended_gnc_divergence_warnings(
 rocket_id, operator_control, operator_navigation, operator_allocation)`
 — ONE `warn` per diverging axis. Severity `warn` ONLY (never 422 even
 under strict — sandbox philosophy R7.34).

**Decision**: ✅ wired (J-CATALOG-WIRE.5.RECOMMENDED-GNC). Wired into
`app.py::run_sim` after `_make_controller`. 8 wire tests in
`test_catalog_yaml_warnings.py` cover exact match + per-axis divergence
+ all-axes divergence + unknown rocket + operator-None axis.

---

## §11 `recommended_mission` — mission archetype recommendation

**Coverage**: 38/38.

**Intended consumer**: "Apply recommended" wizard button (operator
opt-in) + runtime divergence advisory.

**Actual consumer**: ✅ wired.

- Wizard Page 2.x reads `rocket.recommended_mission.archetype` (M-A /
 M-B / etc) + `regime` (ballistic / glide / cruise / intercept /
 data-collection); operator clicks "Apply" to seed the mission draft.
- Runtime: `_warnings.collect_recommended_mission_divergence_warnings(
 rocket_id, operator_archetype, operator_regime)` — ONE `warn` per
 diverging axis. Note: `archetype=None` is passed by `app.py::run_sim`
 today because `RunRequest.mission_type` only carries the regime axis
 — the archetype axis is internal to the mission design campaign tool
 and not exposed on the wire (Rule #38 honest scope — no fabricated
 divergence on an axis the operator can't set).

**Decision**: ✅ wired (J-CATALOG-WIRE.5.RECOMMENDED-MISSION). 3 wire
tests in `test_catalog_yaml_warnings.py`.

---

## §12 `validation` — measured-vs-reference CEP

**Coverage**: 24/38 (the 14 rockets without `validation` typically have
no published spec CEP, e.g. internal experimental designs).

**Intended consumer**: post-MC compliance dashboard + runtime drift
advisory tied to the published spec.

**Actual consumer**: ✅ wired (J-CATALOG-WIRE.5.VALIDATION-CEP +
J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE).

- `validation.reference_cep_m` — published spec CEP (with
 `reference_source` citation per Rule #19 industry-baseline anchoring).
- `validation.reference_source` — citation string (e.g. "AGM-114K spec",
 "MIL-STD-1235 baseline").
- `validation.reference_confidence` — `published` / `derived` /
 `estimated`.
- Compliance dashboard (Page 5.x): displays both the catalog reference
 + the measured CEP side-by-side.
- Runtime: `_warnings.collect_validation_cep_drift_warnings(
 rocket_id, measured_cep_m)` — fires ONE `RunWarning` with the drift
 ratio + source citation when measured > 1.5× reference. Severity
 escalates by ratio (warn @ 1.5× / error @ 2.5× / error-critical @
 4.0×). **Wired into `app.py::run_montecarlo`** via the new
 `MonteCarloResponse.warnings` field (closure session
 `J-CATALOG-WIRE.5.VALIDATION-CEP-MC-WIRE`, this document's
 companion). 6 wire tests in `test_montecarlo_validation_cep_wire.py`
 (healthy + drift > 1.5× + drift > 2.5× + no catalog ref + no aim
 point + synthetic preset short-circuit).

**Decision**: ✅ wired.

---

## §13 `capabilities` — allowed-algorithm enum

**Coverage**: 24/38.

**Intended consumer** (catalog author's intent): runtime gate that
rejects operator picks outside the rocket-specific allow-list.

**Actual consumer**: ❌ none today. The runtime accepts any registered
controller / guidance / allocator regardless of the catalog's
`capabilities` list.

**Audit decision**: **deferred** (`J-CATALOG-WIRE.5.CAPABILITIES`).

**Rationale** (audit per Step 5.5):

The `capabilities` block was added to the catalog schema as a
forward-compatibility provision (the v2 universal schema). In practice,
the runtime relies on TWO orthogonal compatibility mechanisms that are
already wired and that subsume most of what `capabilities` would
enforce:

1. **Rule #18 stability classification** (`stability.classification` →
 `_warnings.collect_controller_compatibility_warnings`): rejects
 controllers physically incompatible with the rocket's stability class
 (e.g. PID on an unstable rocket). This is the **physics-derived**
 filter — the catalog's intrinsic classification drives it.

2. **Algorithm `.deps.yaml::applicable_classifications`** (Rule #18
 declaration side, `tools/check_algorithm_applicability.py` CI gate):
 each algorithm declares which stability classes it works on
 (`[stable, marginal, unstable]` subset). The wizard's controller
 picker reads this to grey out incompatible options.

The remaining axis `capabilities` could capture — **rocket-specific
intent** (e.g. "this rocket was designed with PID + three-loop + LQR
only, not NMPC — even though NMPC works physically on this stability
class") — is a softer constraint than physics-derived rejection. It
would map onto a sandbox-warn pattern (per the R7.34 philosophy: the
operator may diverge intentionally; the warning surfaces it in the
certification trace).

**Three paths forward** (defer the decision to a dedicated session):

- **Path A** (preferred): add `_warnings.collect_capabilities_
 compatibility_warnings(rocket, gnc_draft) → List[RunWarning]` that
 fires a `warn`-severity advisory when the operator's pick is outside
 `capabilities.control` / `capabilities.guidance` /
 `capabilities.allocation`. Sandbox-warn only (consistent with
 `recommended_gnc` divergence). Estimated ~2h.

- **Path B**: deprecate the `capabilities` block as redundant with
 `.deps.yaml::applicable_classifications`. Add a migration tool that
 verifies every `capabilities.control[]` entry on the live 24 rockets
 is consistent with the `applicable_classifications` filter for that
 rocket's stability class. If consistency holds → safe to deprecate.
 Estimated ~3h (audit + migration tool + 1 release deprecation lane
 entry per Rule #24).

- **Path C** (do nothing): mark the block as **display-only metadata**
 — the catalog author records intent, the operator sees it in the
 wizard's rocket properties panel, but the runtime does not enforce.
 This is what happens today. Estimated 0h.

**Recommendation**: Path A (add the divergence collector). It's
consistent with the established `recommended_gnc` pattern, takes ~2h,
and gives the certification reviewer a visible signal when the operator
flies a controller the catalog author did not anticipate. Tracked in
`MOCK_DEBT::catalog-capabilities-runtime-enforcement-pending` with
`remove_by_session: J-CATALOG-WIRE.5.CAPABILITIES` (already opened in
Phase 0).

The deferral does NOT block any other Phase 5 closure — the runtime
behavior today (controllers gated by `stability` + `.deps.yaml`) is
already safer than what a `capabilities`-only gate would provide.

**Decision**: 🟡 **deferred**. No regression risk (today's behavior is
unchanged); a follow-up session lands either Path A or B.

---

## §14 `envelope` — manifest metadata

**Coverage**: 24/38.

**Intended consumer**: catalog manifest display (Page 1.0 catalog
picker, Stage 2 reach hint).

**Actual consumer**: 📐 display-only.

The `envelope` block captures **manifest-level reach metadata** (the
catalog author's intent for the rocket's design envelope). It overlaps
with `mission_envelope` (§8 above) on the `range_max_m` /
`altitude_max_m` axes — when the two disagree, `mission_envelope`
(empirically derived from running the rocket through the trajectory
integrator) is the authoritative runtime gate (Rule #18).

The `envelope` block survives for:
1. UI display in Page 1.0 catalog picker (operator picks rocket family
 by reach).
2. Sign-time manifest metadata (the operator's declared design intent
 captured at sign-off — Rule #67 provenance trail).

**Decision**: 📐 **display-only**. Allow-listed in
`CATALOG_FIELD_REACH_ALLOW_LIST.yaml::envelope-manifest-metadata`. No
runtime enforcement needed — the runtime relies on `mission_envelope`
for the empirical reach gate.

---

## §15 `seekers` — closed-loop physics (deferred)

**Coverage**: 20/38 (the 18 rockets without `seekers` are unguided
ballistic / glide / cruise with no closed-loop terminal homing).

**Intended consumer**: closed-loop terminal guidance (the seeker physics
model — FOV, gimbal limits, signal-to-noise — feeds the guidance law's
LOS-rate observer).

**Actual consumer**: 📐 post-run audit display only.

Today the wizard runtime uses simplified PN guidance (the C++
`ProportionalNavigationGuidance` law) that does NOT consume the seeker
physics block. The block is read into `RocketProperties.seekers[]` for
display on Page 4.5 Review and Page 5.x compliance, but the closed-loop
guidance simulation uses idealized LOS-rate inputs.

This is a Rule #34 **approximation-fidelity gap with a published
assumption** — the catalog declares the seeker physics, the runtime
declares it uses simplified PN, the gap is documented + tracked.

**Decision**: 🟡 **deferred** to `J-RULE34-SEEKER-CLOSED-LOOP` (out of
scope for this catalog wire plan — requires C++ guidance to consume
the seeker model + wizard to expose the closed-loop knobs + Rule #34
parity test + new approximation registry entry). Tracked in
`MOCK_DEBT::catalog-seekers-closed-loop-pending`.

No regression risk — today's behavior (simplified PN) is unchanged; the
follow-up session ships the closed-loop wire with explicit Rule #34
approximation contract.

---

## §16 `provenance` — sign-time + display

**Coverage**: 38/38.

**Intended consumer**: catalog author attribution + sign-time manifest
(Rule #67 artifact provenance).

**Actual consumer**: ✅ wired.

- `provenance.source_dataset`, `provenance.designed_by`,
 `provenance.physical_validation_level` — display on Page 1.0 +
 Stage 8.x sign-off panel.
- Sign-time: included in the `CatalogSnapshot` block of `SignManifest`
 (Rule #67) — the `signed_hash` covers the catalog snapshot, which
 in turn covers `provenance` verbatim. Any post-sign edit to
 `provenance` breaks the chain (Rule #87 + Rule #92 runtime
 integrity).

**Decision**: 📐 **display-only + sign-time provenance**. Allow-listed
as `provenance-sign-time-only` in `CATALOG_FIELD_REACH_ALLOW_LIST.yaml`.
No drift comparison needed (any drift is detected by the chain
integrity walker).

---

## §17 `actuators` — TVC / canard authority metadata (1 rocket)

**Coverage**: 1/38 (Gehad1 only — the bank-to-turn controller's TVC +
canard reference).

**Intended consumer**: BTT controller's roll authority + TVC moment
allocation.

**Actual consumer**: 📐 display only today.

The `actuators` block on Gehad1 documents TVC gimbal limits + canard
deflection ranges. The runtime BTT controller currently uses scalar
defaults from the algorithm's own `params` rather than reading the
catalog block. This is partially overlapping with `aero.fin_set` (which
IS wired) and partially with the deferred Phase 2.B
`cll_delta_2d` + `ch_delta_2d` BTT cross-coupling wire.

**Decision**: 📐 **display-only** today. The runtime moment authority
comes from `aero.fin_set` + algorithm-internal scalars; the
`actuators` block survives as Gehad1-specific design metadata. The
Phase 2.B C++ wire (`MOCK_DEBT::catalog-fin-cl-d-ch-d-cpp-wire-pending`)
will subsume the BTT roll-authority axis when it lands; the TVC axis
remains display-only unless a TVC controller (e.g. SpaceX-style
gimballed first-stage) ships that needs catalog-driven authority.

Allow-listed as `actuators-tvc-display-only` in
`CATALOG_FIELD_REACH_ALLOW_LIST.yaml`.

---

## §18 `rcs` — RCS thruster geometry (1 rocket)

**Coverage**: 1/38 (the bang-bang RCS guidance demonstrator rocket).

**Intended consumer**: bang-bang RCS guidance + actuator allocation.

**Actual consumer**: 📐 display only today.

The `rcs` block documents RCS thruster geometry (position + thrust
magnitude + on-time minimum). The runtime RCS allocator currently uses
scalar defaults; the catalog block is metadata for the operator's
reference but does not feed the allocator.

This will be wired when the bang-bang RCS guidance ↔ allocator
compatibility gate (Rule #18 actuator dimension, J-R7.36.9) is
expanded to consume per-thruster geometry. Today it gates on the
existence of an RCS allocator (yes/no) which is sufficient for the
single rocket in the catalog.

**Decision**: 📐 **display-only** today. Allow-listed as
`rcs-thruster-geometry-display-only` in
`CATALOG_FIELD_REACH_ALLOW_LIST.yaml`.

---

## Summary

| Decision | Count |
|---|---|
| ✅ wired (drives runtime) | 12 blocks |
| 📐 display_only (intentional) | 4 blocks (envelope + provenance + actuators + rcs) |
| 🟡 deferred (known consumer, follow-up session) | 2 blocks (capabilities + seekers) |

**Net Phase 5 closure**:

- All 11 P2 items in the original plan are closed (recommended_gnc +
 recommended_mission + validation_cep including the new MC wire).
- `capabilities` (P3) is **deferred** with a clear 3-path recommendation
 + a tracked MOCK_DEBT entry. Today's behavior is safe (overlapping
 enforcement via `stability` + `.deps.yaml`).
- `seekers` is deferred to a Rule #34 session (out of scope).

**Closed MOCK_DEBT entries by this audit**:

- `catalog-metadata-blocks-display-only-pending` →
 `J-CATALOG-WIRE.5.METADATA-AUDIT`
- `catalog-stability-runtime-warning-pending` →
 `J-CATALOG-WIRE.5.METADATA-AUDIT` (audit-only entry; runtime was
 already wired)

**Open MOCK_DEBT entries**:

- `catalog-capabilities-runtime-enforcement-pending` —
 `remove_by_session: J-CATALOG-WIRE.5.CAPABILITIES` (deferred, see §13)
- `catalog-seekers-closed-loop-pending` —
 `remove_by_session: J-RULE34-SEEKER-CLOSED-LOOP` (Rule #34 session)
- `catalog-fin-cl-d-ch-d-cpp-wire-pending` —
 `remove_by_session: J-CATALOG-WIRE.2.B-CPP` (Phase 2.B C++ moment-
 compute hot path)
- `catalog-roll-aero-sparse-grids-pending` —
 `remove_by_session: J-CATALOG-WIRE.3.ROLL-AERO-FILL` (2 rockets sparse
 grid fill — requires aerodynamicist call)

---

*This document is the closure note for `J-CATALOG-WIRE.5.METADATA-AUDIT`
(`CATALOG_RUNTIME_WIRE_PLAN.md` v1.2 Phase 5 Step 5.1). It also serves
as the canonical reference for any subagent asking "is X catalog block
wired into the runtime?" — the answer is in the §1-§18 audit rows above.*
