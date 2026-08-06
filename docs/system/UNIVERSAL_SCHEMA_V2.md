# Universal Rocket Specification — Schema v2

**Version**: 2.0
**Status**: J-R3.1.1 — Schema design closed (2026-05-09)
**Authority**: R3.1 (PENDING_PLAN.md)
**Owner**: GNC core team
**Reviewer**: pending (DAL-B independent review at J-R3.1.5 closure)

---

## 1. Why v2?

The legacy `rocket_properties.yaml` v1 format predates four major
algorithm classes that the GNC engine already ships:

| Algorithm | Closed in | What v1 cannot represent |
|---|---|---|
| `MassPropertiesModel` | R3.7.3 replacement | Ordered physical stage topology; signed GNC owns separation commands |
| `LiquidEngine` | R3.7.1 | Chamber pressure, O/F ratio, throttle envelope, feed system |
| `HybridEngine` | R3.7.2 | Regression rate constants, port diameter, oxidiser tank |
| `ColdGasRcs` | R3.6.5 | Per-thruster body-frame layout, tank model |
| `SeekerModel` (multi-mode) | R3.6.3 | More than one seeker per rocket |
| `AirLaunchIC` (planned) | R3.8.4 | Carrier altitude / Mach / heading / pitch |
| `ShipLaunchIC` (planned) | R3.8.5 | Ship roll / pitch perturbation |

Until v2 lands, the UI cannot expose any of these capabilities — the
result is **vaporware** (UI promises a feature backed by no spec field).
The Universal Schema closes this gap by providing one authoritative
shape that downstream Python / C++ / TypeScript code generates from.

> **Rule #1 (`.windsurfrules`)**: Any feature that lacks a backend field
> is a UX mockup, not a feature. v2 makes the four algorithms above
> first-class on the data side.

---

## 2. Five-session breakdown — R3.1

| Session | Deliverable | Status |
|---|---|---|
| **J-R3.1.1** | C++ POD struct + JSON Schema + this doc + 8 SR entries | ✅ closed 2026-05-09 |
| J-R3.1.2 | YAML loader (C++) + Python validator + parity test (50+ unit) | ⏳ next |
| J-R3.1.3 | Migration script for the 14 on-disk rockets + golden parity | ⏳ |
| J-R3.1.4 | Server endpoints (`/api/schema/v2`, `/api/rockets/validate`) | ⏳ |
| J-R3.1.5 | Templates (5 starter recipes) + `POST /api/rockets/from_template` | ⏳ |

This document is the **J-R3.1.1** deliverable. It is updated in place
as later sessions close.

---

## 3. Top-level structure

```
UniversalSpec
├── schema_version       { major: 2, minor: 0 }
├── meta                 — id, display_name, family, nation, …
├── geometry             — length, diameter, fin layout, …
├── mass                 — roll-up (computed by loader from stages)
├── stages[]             — booster → terminal (always non-empty)
│   └── StageSpec
│       ├── stage_id     — unique key ("main", "stage1", "warhead", …)
│       ├── propellant   — "solid" | "liquid" | "hybrid"
│       ├── mass         — per-stage mass + inertia (the truth)
│       ├── solid|liquid|hybrid — discriminated union
│       └── separation   — time + trigger ("burnout", "altitude", …)
├── aero                 — paths to coefficient CSVs + flags
├── launch               — initial-condition discriminator + values
├── seekers[]            — multi-mode seekers (zero or more)
├── actuators[]          — references into actuator_library.yaml
├── rcs                  — cold-gas thrusters + tank (optional)
├── capabilities         — algorithm tags per axis (G/N/C/A)
├── envelope             — published / nominal performance numbers
└── provenance           — source citation + audit metadata
```

The C++ struct sits at `core_cpp/include/jihad/schema/universal_spec.hpp`
and the JSON Schema sits at `shared/schemas/universal_spec_v2.json`.
Both are kept in lock-step by hand for J-R3.1.1; J-R3.1.2 introduces a
codegen pipeline so future drift is impossible.

---

## 4. Field reference

### 4.1 `schema_version`

| field | type | meaning |
|---|---|---|
| `major` | int | Pinned at **2** for this release. The loader rejects any other value. |
| `minor` | int ≥ 0 | Bumped on backward-compatible additions (new optional fields). |

Why a major / minor pair: a future v3 will re-shape `actuators` into a
TVC nozzle articulation tensor — that is a breaking change and requires
a major bump. RCS proportional valves, by contrast, are additive and
will land as v2.1.

### 4.2 `meta`

| field | required | meaning |
|---|---|---|
| `id` | yes | Stable short identifier. Must be filesystem-safe (`[a-zA-Z0-9_-]+`). |
| `display_name` | yes | Human-readable name shown in UI dropdowns. |
| `family` | yes | Classification (`air_to_air_short_range`, `manpads`, `cruise_missile`, …). Drives catalog filters. |
| `nation` | no | Originating nation — **informational only**. Empty for synthetic / demo entries. |
| `operator_class` | no | Operator class (`infantry`, `naval_vls`, `land_tel`, …). |
| `notes` | no | Free-form note carried into UI tooltips. |

> Export-control note: `nation` is informational. The schema **does
> not** classify entries — that is policy at the deployment layer, not
> at the data layer.

### 4.3 `geometry`

| field | unit | required | meaning |
|---|---|---|---|
| `length_m` | m | yes | Total length nose-to-tail. |
| `diameter_m` | m | yes | Reference body diameter. |
| `ref_area_m2` | m² | no | Reference area. **Loader auto-fills** as π·(D/2)² when zero. |
| `nose_length_m` | m | no | Distance from nose to body section start. |
| `fin_count` | — | no | Number of stabilising fins. Zero for spin-only rockets. |
| `fin_location_m` | m | no | Fin axial location from nose tip. |
| `fin_config_type` | — | no | `"+"` or `"X"` — affects fin-to-actuator mixing. |
| `fin_location_kind` | — | no | `"tail"` or `"canard"` — affects sign of `Cm_alpha`. |

### 4.4 `mass` (root-level roll-up)

Computed by the loader as Σ stages[i].mass. Stored at the root for
quick access by UI summaries — never edited directly.

| field | unit | meaning |
|---|---|---|
| `mass_dry_kg` | kg | Σ over all stages, dry only. |
| `mass_propellant_kg` | kg | Σ over all stages, propellant only. |
| `cg_dry_body_m` | m | Mass-weighted centroid of dry CGs across stages. |
| `cg_propellant_body_m` | m | Mass-weighted centroid of propellant CGs. |
| `inertia_dry` | kg·m² | Σ inertia tensors via parallel-axis (computed by loader). |
| `inertia_full` | kg·m² | Σ inertia + propellant contribution. |

### 4.5 `stages[]` — the source of truth

Every stage carries its own mass, inertia, and propellant block. The
root mass is a derived quantity.

#### `StageSpec.propellant` — discriminated union

| value | which block is read | algorithm class |
|---|---|---|
| `"solid"` | `solid` | `SolidEngine` (legacy, pre-R3.7) |
| `"liquid"` | `liquid` | `LiquidEngine` (R3.7.1) |
| `"hybrid"` | `hybrid` | `HybridEngine` (R3.7.2) |

The loader **rejects** a stage where the wrong block is populated
(e.g. `propellant: liquid` with a `solid:` block).

#### `solid:` — solid propellant grain

| field | unit | meaning |
|---|---|---|
| `thrust_curve_csv` | path | Repo-relative CSV with `t,thrust_n,mdot_kgs` columns. |
| `burn_time_s` | s | Optional — derived from CSV if zero. |
| `isp_vacuum_s` | s | Optional. |
| `isp_sea_level_s` | s | Optional. |
| `nozzle_exit_area_m2` | m² | Drives altitude correction. |
| `grain_geometry` | — | `BATES`, `STAR`, `ENDBURNER`, … (informational). |
| `grain_outer_radius_m` | m | Used for inertia recomputation during burn. |
| `grain_inner_radius_ratio` | — | 0..1 (0 = solid, 0.5 = typical hollow). |

#### `liquid:` — liquid bipropellant engine

| field | unit | meaning |
|---|---|---|
| `chamber_pressure_bar` | bar | Nominal operating point. |
| `of_ratio` | — | Oxidiser-to-fuel mass ratio. |
| `throttle_min_pct` | % | Lower throttle bound (e.g. 40 for Merlin 1D). |
| `throttle_max_pct` | % | Upper throttle bound. |
| `thrust_nominal_n` | N | Vacuum thrust at 100 % throttle. |
| `isp_vacuum_s` | s | Specific impulse at nominal O/F. |
| `feed_system` | — | `"pressure_fed"` or `"pump_fed"`. |
| `oxidiser` | — | `"LOX"`, `"N2O4"`, `"H2O2_98"`, … |
| `fuel` | — | `"RP-1"`, `"LH2"`, `"MMH"`, `"ethanol"`, … |
| `mass_flow_nominal_kgs` | kg/s | Computed from thrust / Isp / g0 when zero. |

#### `hybrid:` — solid grain + liquid oxidiser

| field | unit | meaning |
|---|---|---|
| `port_diameter_initial_m` | m | Initial port through the grain. |
| `grain_outer_diameter_m` | m | Outer grain diameter. |
| `grain_length_m` | m | Grain axial length. |
| `regression_rate_a` | m/s · (kg/m²·s)⁻ⁿ | Burn rate coefficient. |
| `regression_rate_n` | — | Burn rate exponent (0 < n < 1). |
| `oxidiser_mass_kg` | kg | Initial oxidiser load. |
| `oxidiser` | — | `"N2O"`, `"LOX"`, `"H2O2"`, … |
| `fuel` | — | `"HTPB"`, `"PARAFFIN"`, `"PVC"`, … |
| `thrust_nominal_n` | N | Vacuum nominal. |
| `isp_vacuum_s` | s | Nominal Isp. |

#### Stage topology versus logical separation authority

The catalog describes only the physical sequence of stages, their propulsion,
mass, geometry, and physical separation pattern. It does **not** carry a
separation clock, trigger threshold, coast timer, or next-stage ignition
offset. Those logical decisions are authored and signed in Stage 3 GNC as
`m13.gnc-discrete-commands.v2`, one boundary for each adjacent pair of
sequential stages. This keeps one generic catalog usable by different GNC
designs without creating a second event authority in Vehicle Design.

### 4.6 `aero`

Paths to coefficient tables — same set the v1 layout used in
`<rocket_dir>/aero_coeffs.csv` etc. Plus two flags:

| field | meaning |
|---|---|
| `spin_stabilized` | Drives `SpinStabilization` evaluator (R3.8.3). True for rounds without active control surfaces. |
| `hypersonic_corrections` | Apply real-gas / Mach > 5 corrections (R3.8.1, planned). |

### 4.7 `launch` — initial-condition discriminator

The `mode` field selects one of five launch profiles. Subordinate
fields are required only for the matching mode (enforced by the JSON
Schema `if/then` clauses):

| `mode` | required subordinate fields | drives |
|---|---|---|
| `"ground"` | `rail_elevation_deg`, `rail_azimuth_deg` | Default — zero altitude, zero velocity. |
| `"air"` | `altitude_m`, `carrier_speed_mps` | `AirLaunchIC` (R3.8.4). |
| `"ship"` | `latitude_deg`, `longitude_deg`, `ship_roll_deg` / `ship_pitch_deg` | `ShipLaunchIC` (R3.8.5). |
| `"submarine"` | `latitude_deg`, `longitude_deg` | Same factory as ship, with surface-launch transient. |
| `"shoulder"` | `rail_elevation_deg`, `rail_azimuth_deg` | Operator-aimed MANPADS. |

### 4.8 `seekers[]`

Vector of one or more seekers. Empty for unguided / CLOS / wire-guided
rounds. Each seeker is independent — a Brimstone-style dual-mode round
carries two entries (IR + RF active).

| `kind` | meaning |
|---|---|
| `"none"` | Sentinel for unguided. (Vector should be empty instead.) |
| `"ir"` | Imaging or non-imaging IR. |
| `"rf_active"` | Active radar — own emitter. |
| `"rf_semiactive"` | Semi-active — illuminator on platform. |
| `"rf_passive"` | Passive — anti-radiation. |
| `"laser_semiactive"` | Laser-designated. |
| `"laser_beamrider"` | Rides launcher beam. |
| `"optical"` | Optical correlation, pattern-match terminal. |
| `"multispectral"` | Combined IR + visible / UV. |
| `"tercom_dsmac"` | Cruise-missile terrain matching. |

Mode field is free-form for compound capabilities (`"twstk"` =
track-while-scan, `"lobl"` = lock-on-before-launch, `"loal"` =
lock-on-after-launch).

### 4.9 `actuators[]`

References into the actuator catalog at
`py_glue/m13_py/server/actuator_library.yaml` (R4.6B).

| field | meaning |
|---|---|
| `library_id` | Canonical key (`"xq-bls8145c"`, `"hs-422"`, `"volz-da22"`). |
| `location` | Physical placement (`"tail"`, `"canard"`, `"wing"`, `"tvc"`, `"spin_motor"`, `"rcs"`). |
| `slot_index` | Logical slot in the fin-mixing matrix (0..N-1). Two actuators cannot share a slot. |
| `*_override` | Per-instance tuning. Zero = take catalog value. |

### 4.10 `rcs` — cold-gas RCS

Optional. Empty `thrusters[]` when not present.

Each thruster carries body-frame position + direction + steady-state
thrust + minimum pulse width. Tank carries gas, initial pressure,
volume, and depletion model (`isothermal | adiabatic | polytropic`).

Drives `ColdGasRcs::evaluate()` (R3.6.5).

### 4.11 `capabilities`

Algorithm capability tags per axis. Drives the GNC backend picker UI:
the menu shows only entries that match at least one capability listed
here. Values come from the algorithm registry (R3.2 Pluginization,
future J-R3.2.x). Examples:

| axis | example values |
|---|---|
| `guidance` | `pn`, `apn`, `optimal-pn`, `lambert`, `impact-angle`, `clos`, `pure-pursuit`, `lead-collision`, `passthrough`, `waypoint-3d` |
| `control` | `lqr`, `indi`, `l1-adaptive`, `three-loop`, `mpc`, `smc`, `h-infinity`, `dynamic-inversion`, `adaptive` |
| `navigation` | `ekf`, `mhe`, `imm`, `chain`, `ukf`, `ckf`, `factor-graph` |
| `allocation` | `pinv`, `wls`, `daisy-chain`, `redundant-pseudo-inv` |

### 4.12 `envelope`, `provenance`

Informational only. Not consulted by the simulator. Used by the catalog
UI ("show me missiles with range ≥ 100 km") and by analysts auditing
where data came from.

---

## 5. Examples

### 5.1 Single-stage solid (Qabthah1 — current production)

```yaml
schema_version: { major: 2, minor: 0 }
meta:
  id: qabthah1
  display_name: "Qabthah-1"
  family: tactical_short_range
geometry:
  length_m: 1.094
  diameter_m: 0.13
  fin_count: 4
  fin_config_type: "X"
  fin_location_kind: tail
stages:
  - stage_id: main
    propellant: solid
    mass:
      mass_dry_kg: 11.11
      mass_propellant_kg: 1.63
      cg_dry_body_m: [0.5684, 0.0, 0.0]
      cg_propellant_body_m: [0.5972, 0.0, 0.0]
      inertia_dry:  { Ixx: 0.0356, Iyy: 1.0789, Izz: 1.0779 }
      inertia_full: { Ixx: 0.0389, Iyy: 1.1651, Izz: 1.1660 }
    solid:
      thrust_curve_csv: "web/public/data/rocket_models/Qabthah1/thrust_curve.csv"
      nozzle_exit_area_m2: 0.000804
launch:
  mode: ground
  rail_elevation_deg: 45
  rail_azimuth_deg: 0
seekers: []
actuators:
  - { library_id: xq-bls8145c, location: tail, slot_index: 0 }
  - { library_id: xq-bls8145c, location: tail, slot_index: 1 }
  - { library_id: xq-bls8145c, location: tail, slot_index: 2 }
  - { library_id: xq-bls8145c, location: tail, slot_index: 3 }
capabilities:
  guidance:   [pn, apn, lambert]
  control:    [lqr, three-loop, indi]
  navigation: [ekf, mhe]
  allocation: [pinv]
provenance:
  source: "in-house design"
  aero_data_provided: true
  thrust_curve_provided: true
  last_modified_iso: "2026-05-09"
```

### 5.2 Multi-stage liquid + solid (academic sounding rocket)

```yaml
schema_version: { major: 2, minor: 0 }
meta:
  id: demo_two_stage_liquid_solid
  display_name: "Demo Sounding Rocket"
  family: sounding_rocket
geometry:
  length_m: 4.5
  diameter_m: 0.20
  fin_count: 4
stages:
  - stage_id: stage1_booster
    propellant: liquid
    mass: { mass_dry_kg: 35.0, mass_propellant_kg: 90.0 }
    liquid:
      chamber_pressure_bar: 35
      of_ratio: 1.7
      throttle_min_pct: 60
      throttle_max_pct: 100
      thrust_nominal_n: 12000
      isp_vacuum_s: 270
      feed_system: pressure_fed
      oxidiser: H2O2_98
      fuel: ethanol
  - stage_id: stage2_sustainer
    propellant: solid
    mass: { mass_dry_kg: 8.5, mass_propellant_kg: 14.0 }
    solid:
      thrust_curve_csv: "demo/sustainer_thrust.csv"
      grain_geometry: BATES
      isp_vacuum_s: 230
launch:
  mode: ground
  rail_elevation_deg: 88
capabilities:
  guidance: [passthrough]
```

### 5.3 Air-launched short-range AAM (AIM-9X reference)

```yaml
schema_version: { major: 2, minor: 0 }
meta:
  id: aim9x_sidewinder
  display_name: "AIM-9X Sidewinder"
  family: air_to_air_short_range
  nation: "USA"
geometry:
  length_m: 3.0
  diameter_m: 0.127
  fin_count: 4
stages:
  - stage_id: main
    propellant: solid
    mass: { mass_dry_kg: 75.0, mass_propellant_kg: 10.0 }
    solid:
      thrust_curve_csv: "data/reference/aim9x_thrust.csv"
launch:
  mode: air
  altitude_m: 9000
  carrier_speed_mps: 250        # ~Mach 0.85 at 9 km
  carrier_heading_deg: 0
  carrier_pitch_deg: 0
seekers:
  - { kind: ir, fov_half_angle_deg: 45, lock_range_m: 18000, mode: loal }
actuators:
  - { library_id: tvc-tail-vector, location: tvc, slot_index: 0 }
capabilities:
  guidance: [pn, apn, optimal-pn]
  control:  [three-loop, indi]
envelope:
  range_max_km: 35
  speed_max_mach: 2.5
  typical_target_g: 9
provenance:
  source: "Public-domain literature"
  aero_data_provided: false
  thrust_curve_provided: false
```

---

## 6. Backward compatibility — v1 → v2 mapping

The canonical rockets live under `web/public/data/rocket_models/` (SSOT).
The original v1→v2 migration script (J-R3.1.3) translated each file:

| v1 key | v2 location |
|---|---|
| `mass_dry_kg` | `stages[0].mass.mass_dry_kg` (root rolled up) |
| `propellant_mass_kg` | `stages[0].mass.mass_propellant_kg` |
| `cg_dry_body_m` | `stages[0].mass.cg_dry_body_m` |
| `cg_propellant_body_m` | `stages[0].mass.cg_propellant_body_m` |
| `inertia_dry_kgm2: [Ixx, Iyy, Izz]` | `stages[0].mass.inertia_dry.{Ixx,Iyy,Izz}` |
| `inertia_full_kgm2: [Ixx, Iyy, Izz]` | `stages[0].mass.inertia_full.{Ixx,Iyy,Izz}` (or 1.10× dry when missing) |
| `ref_diameter_m` | `geometry.diameter_m` |
| `ref_length_m` | `geometry.length_m` |
| `ref_area_m2` | `geometry.ref_area_m2` |
| `nozzle_exit_area_m2` | `stages[0].solid.nozzle_exit_area_m2` |
| `config_type` | `geometry.fin_config_type` |
| `fin_location` | `geometry.fin_location_kind` |
| `num_stages` | `len(stages)` |
| `<rocket>/thrust_curve.csv` | `stages[0].solid.thrust_curve_csv` |
| `<rocket>/aero_coeffs.csv` | `aero.aero_coeffs_csv` |

The migration **never deletes** the v1 file — it writes the v2 version
alongside as `rocket_properties.v2.yaml` and renames the original to
`rocket_properties.v1.yaml.bak`. A golden parity test (J-R3.1.3) re-runs
the simulator on the v1 source and the v2 source; the trajectories must
agree to 1e-6 m RMS over a 30-s ballistic flight.

---

## 7. Acceptance criteria — R3.1 (full phase)

R3.1 closes when **all** of the following hold:

1. **Schema** — `core_cpp/include/jihad/schema/universal_spec.hpp` and
   `shared/schemas/universal_spec_v2.json` exist, are static-asserted,
   and validate against the JSON Schema 2020-12 meta-schema.
2. **Loader** — `core_cpp/src/schema/yaml_loader.cpp` parses every
   non-empty subset of v2, and `py_glue/m13_py/schema/validator.py`
   provides bit-exact parity (50+ unit tests).
3. **Migration** — All 14 on-disk rockets pass the golden parity test
   (v1 trajectory ≡ v2 trajectory to 1e-6 m RMS).
4. **Endpoints** — `GET /api/schema/v2`, `POST /api/rockets/validate`,
   and `GET /api/rockets/{id}/v2` ship with 20+ endpoint tests.
5. **Templates** — Five starter templates exist, are validated, and
   `POST /api/rockets/from_template` is wired into the wizard.
6. **CI gate** — A `test_no_v1_schema_in_repo.py` pre-commit hook
   refuses any new YAML without `schema_version.major: 2`.
7. **SR coverage** — `tools/req_scanner.py` reports 8 / 8 SR-SCHEMA-NNN
   entries linked to source + tests.
8. **Docs** — This file (`UNIVERSAL_SCHEMA_V2.md`) is up-to-date through
   J-R3.1.5.

J-R3.1.1 (this session) closes criteria **#1, #7 (skeleton), and #8
(skeleton)**. The remaining criteria belong to J-R3.1.2..5.

---

## 8. Coverage Declaration (per `.windsurfrules` Rule #4)

```
Release Scope:        algorithm domain (DAL B)
Layers covered:       1 (math foundations) + 2 (GNC algorithms)
Layers deferred:      3..8 (RTOS, drivers, board, manufacturing,
                      cert, ops) — out of scope for R3.1
Disciplines required: GNC, software architecture
Disciplines in team:  GNC ✅, software architecture ✅
Discipline gap:       none for J-R3.1.1 (schema design only)
Reviewer:             pending — DAL-B independent review at J-R3.1.5 closure
                      (per Hardware-First Rule #2: header-only design
                      session needs no hardware reviewer; downstream
                      sessions that touch flight code do).
```

---

## 9. References

- `PENDING_PLAN.md` — §R3.1 five-session breakdown.
- `core_cpp/include/jihad/schema/universal_spec.hpp` — C++ struct.
- `shared/schemas/universal_spec_v2.json` — JSON Schema 2020-12.
- `data/fleet_v2_reference.yaml` — 10 reference missiles for catalog
  testing (already labelled `schema_version: "2.0"`).
- `core_cpp/include/jihad/template/template_validator.hpp` — adapter
  to the existing 14-clause validator (will be wired in J-R3.1.2).
- `py_glue/m13_py/server/rockets.py` — current v1 loader; will be
  wrapped to detect schema version and dispatch.
- `py_glue/m13_py/server/actuator_library.yaml` — referenced by
  `actuators[].library_id`.
- `docs/system/SRS.yaml` — SR-SCHEMA-001..008 traceability.
- `docs/system/COVERAGE_R3.md` — per-session coverage declarations.

---

**End of UNIVERSAL_SCHEMA_V2.md**. Updated through **J-R3.1.1** (closed
2026-05-09).
