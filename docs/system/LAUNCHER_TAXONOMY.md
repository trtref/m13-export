# Launcher Taxonomy — R7.21 Foundation Document

> **Authority**: AGENTS.md §1 Rules #4 (Full-Stack Honesty) + #10 (Consumer-Reach) + #16 (Runtime Reachability) + #18 (Physics-Compatibility) + #29 (Test Priority) + #32 (Physical Envelope).
>
> **Status**: ✅ Wave 1 — Foundation Documentation (J-R7.21.1, 2026-05-24).
>
> **Surviving authority**: this taxonomy + `docs/system/LAUNCHER_R7_21_CLOSURE.md`.
> The historical `LAUNCH_PLATFORM_PLAN.md` named by older records is not
> present in the imported Git history; see `docs/system/REPOSITORY_PROVENANCE.md`.
>
> **Audience**: engineers implementing J-R7.21.2..21; DAL reviewers signing off on launcher physics; UX engineers wiring Page 2.3.

---

## 1. Purpose of this document

This file is the **single source of truth** for the launcher taxonomy that R7.21 introduces. It locks:

1. The **canonical 10 archetypes** + their physical signatures (Section 3).
2. The **5-state lifecycle** that every archetype's state machine subsets (Section 4).
3. The **release-trigger taxonomy** (5 kinds × default thresholds per archetype, Section 5).
4. The **frame conventions** that the C++ interface enforces (Section 6).
5. The **Coverage Declaration** for Rule #4 (which of the 8 layers are in-scope, partial, deferred, Section 7).
6. The **per-archetype baseline citation plan** (Rule #19, Section 8).
7. The **applicable_launcher_types ↔ vehicle compatibility matrix** (Rule #18, Section 9).

Anything not in this file is **outside R7.21 scope** — submarine, sea-state coupling, and RSO procedures. Those land in R7.22 / R7.23 / Operations track.

---

## 2. Why this taxonomy exists (the gap R7.21 closes)

### 2.1 What is in the live tree today

| Layer | Status |
|---|---|
| C++ ICs | `core_cpp/include/jihad/sim/launch_initial_conditions.hpp` — 3 pure functions (Ground/Air/Ship) emit `(pos, vel, quat, omega)` tuple at `t=0` |
| Simulator | `Simulator::initialize(pos, vel, quat, omega)` immediately enters 6-DOF free flight — **no constraint phase** |
| Wizard UI | Page 2.2 (launch site) + Page 2.3 (launch setup with 3 fields: tower attitude + azimuth + window) |
| TS schema | `LaunchModeSpec` flat — mode + air params + ship params |
| Python schema | `LaunchModeSpec` Pydantic (mirrors TS) |
| Frozen reference | `6DOF_v4_pure/dynamics/launcher.py::LaunchRailModel` — ~450 LOC, never ported to C++ Track B |

### 2.2 What is missing (the 11 physics gaps)

| Gap | Effect on simulation fidelity |
|---|---|
| Rail constraint (1-DOF along rail) | Tip-off transient = 0; tactical CEP error +3-8% |
| Hold-down dynamics | T/W < 1 transients absent; rocket falls in sim instead of staying on pad |
| Rail friction | Exit velocity error ~0.5-2 m/s for MLRS-class |
| Tip-off moment | Initial pitch rate transient (5-15 deg/s for tactical) missing |
| Canister blast pressure | Ship mode uses single eject velocity; no chamber-pressure profile |
| Cold launch (eject motor → free fall → main ignition) | All "hot launch" implicitly today |
| Pylon separation transient | Air mode uses instant release; ejector-cartridge dynamics absent |
| Umbilical / swing-arm tip-off | Not modelled |
| TEL erection sequence | Not modelled |
| Silo cold launch + lid + tube exit | Not modelled |
| Launcher reaction loads | `launchSite` is lat/lon/alt only — no platform mass/inertia/coupling |

These gaps are tracked one-to-one in `MOCK_DEBT.yaml` under the `launcher-*` ids; each entry's `remove_by_session` points at the J-R7.21.x session that closes it.

### 2.3 The 10 rules R7.21 keeps honest

| Rule | What R7.21 fixes |
|---|---|
| #4 Full-Stack Honesty | Adds an explicit Coverage Declaration for the launcher layer |
| #5 Vertical Slice Discipline | Each archetype gets ≥ 1 wizard → firmware journey test (Rule #29 essential 7) |
| #10 Consumer-Reach | `LaunchRailModel` (in `6DOF_v4_pure`) was orphan — the registry path lifts it from orphan to wired |
| #16 Runtime Reachability | Closes the F12-class gap "wizard writes launcher → runtime ignores" |
| #18 Physics-Compatibility | Stinger ≠ VLS — `applicable_launcher_types` per rocket + endpoint guard 422 |
| #19 Industry Benchmark | Each archetype anchored to a published reference (Section 8) |
| #23 Reusability | The 6DOF_v4_pure `LaunchRailModel` pattern is ported, not reinvented |
| #24 Extensibility | New launcher = 1 derived class + 1 macro line; no other-file edits |
| #29 Test Priority | Essential 9 × 10 archetypes = full coverage matrix |
| #32 Physical Envelope | 13 launcher quantities anchored with min/max + rationale + citation |

---

## 3. The 10 Canonical Archetypes

> **CLOSED-ENUM** (Rule #24): adding a new archetype requires updating `LauncherType` enum + 10-card UI picker + applicable_launcher_types matrix per rocket + DAL B reviewer pass + entry below. Submarine (#11) is intentionally deferred to R7.23 (no SLBM in current fleet).

| # | id | Display | Real-world examples | Unique physics | DAL |
|---|---|---|---|---|---|
| 1 | `free_body` | Free body | legacy ground launches (default fallback) | None — instant 6-DOF | D |
| 2 | `rail` | Rail | M270 MLRS, AIM-9 LAU-7, sounding rockets | 1-DOF + friction + tip-off moment | B |
| 3 | `tube` | Tube | RPG-7, Stinger, 60/81/120mm mortar | 1-DOF + tube friction + barrel pressure | B |
| 4 | `soft_tube` | Soft launch tube | Javelin, NLAW, LOSAT | eject motor → free fall → main ignition | B |
| 5 | `canister_vls` | Canister / VLS | Mk 41 hot, Sylver SAAB, Kalibr cold UVLS | canister blast + hot/cold mode + lid blow-out | B |
| 6 | `silo` | Silo | Minuteman III, R-36, Sarmat | cold launch + lid + tube exit + ignition trigger | A |
| 7 | `tel` | TEL | Scud, Iskander, Topol-M, HIMARS | erection + alignment + INS spin-up | B |
| 8 | `tower` | Tower | Falcon 9, Atlas V, Saturn V, SLS | multi-engine hold-down + umbilical + swing-arm tip-off | A |
| 9 | `aircraft_pylon` | Aircraft pylon | AIM-120, AGM-86, Hellfire (drop) | gravity drop + ejector cartridge + carrier downwash | B |
| 10 | `aircraft_rail` | Aircraft rail | AIM-9 from F-16 LAU-7 (rail-launched) | rail constraint while attached + carrier inheritance + ejector | B |

### 3.1 Excluded archetypes

| Archetype | Reason for exclusion | Future track |
|---|---|---|
| Submarine (#11) | 0 SLBMs in current 38-rocket fleet — adding it without consumer = Rule #10 violation | R7.23 (when Trident D-5 / Bulava / Polaris lands) |
| Spacecraft (e.g. ISS-deploy) | Out of JIHAD scope (atmospheric flight) | Out of scope |
| Naval gun launch (5"/127mm) | Out of JIHAD scope (artillery, not rocketry) | Out of scope |

---

## 4. Lifecycle State Machine (5 states + Free)

```
        ┌─────────┐  initialize()    ┌──────────┐
   ─►   │Attached │ ───────────────► │ Erecting │
        └─────────┘                  └────┬─────┘
                                          │ on_erection_complete()
                                          ▼
                                     ┌──────────┐
                                     │ Aligned  │
                                     └────┬─────┘
                                          │ on_ignition_command()
                                          ▼
                                     ┌──────────┐
                                     │ Ignition │
                                     └────┬─────┘
                                          │ release_trigger.fired()
                                          ▼
                                     ┌──────────┐
                                     │Releasing │
                                     └────┬─────┘
                                          │ on_release_complete()
                                          ▼
                                     ┌──────────┐
                                     │   Free   │ ← Simulator switches to fast-path
                                     └──────────┘
```

### 4.1 Per-archetype lifecycle subset (which states are visited)

| Archetype | Attached | Erecting | Aligned | Ignition | Releasing | Free |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| FreeBody | ✓ | — | — | — | — | ✓ |
| Rail | ✓ | — | — | ✓ | ✓ | ✓ |
| Tube | ✓ | — | — | ✓ | ✓ | ✓ |
| SoftTube | ✓ | — | — | ✓ | ✓ | ✓ |
| CanisterVLS hot | ✓ | — | ✓ | ✓ | ✓ | ✓ |
| CanisterVLS cold | ✓ | — | ✓ | ✓ | ✓ | ✓ |
| Silo | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| TEL | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Tower | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| AircraftPylon | ✓ | — | — | ✓ | ✓ | ✓ |
| AircraftRail | ✓ | — | — | ✓ | ✓ | ✓ |

A skipped state (—) is **not silently elided**: `step()` simply transitions through it in zero ticks, and `status().t_in_phase_s` reads `0.0` for the duration of that transition. State machines never skip via `if`-chains — the canonical sequence is enforced.

### 4.2 Why 5 states (not 3, not 7)

- 3 states (Attached → Ignition → Free) is too coarse for Tower / TEL / Silo: erection vs ignition vs release are physically distinct phases with distinct trigger conditions (hydraulic ram done vs chamber pressure threshold vs hold-down release).
- 7+ states proliferate without buying additional decoupling — empirically reviewed against Saturn V LCC procedures + Falcon 9 user guide § 3.2 + R-36 cold launch sequence + Iskander TEL manual.
- 5 states + Free is the minimum that captures every published reference sequence in the 10 archetypes.

### 4.3 Modifying the lifecycle

CLOSED-ENUM (Rule #24): `LifecyclePhase` extension requires:
- Update `lifecycle_phase_str()` switch in `i_launcher_model.hpp`.
- Update all 10 archetype state-machines.
- DAL B reviewer pass (state machine = safety classification).
- Section 4.1 row update + corresponding Mermaid in this file.

---

## 5. Release Trigger Taxonomy

### 5.1 The 5 kinds (CLOSED-ENUM)

```cpp
enum class TriggerKind {
    Time,             // "release after X seconds since Ignition entry"
    ChamberPressure,  // "release when chamber_pressure_Pa >= threshold"
    ExitVelocity,     // "release when v_along_rail >= threshold"
    ThrustToWeight,   // "release when T/W >= threshold"
    ExternalCommand,  // "release on GO from the ground sequencer"
};

struct ReleaseTrigger {
    TriggerKind kind;
    Scalar threshold;        // unit depends on kind (s, Pa, m/s, dimensionless, none)
    Scalar fallback_time_s;  // safety release timeout — fires regardless of trigger
};
```

`fallback_time_s` is a **safety belt-and-suspenders**: even if the trigger condition never fires (sensor failure, threshold mis-set, physics blow-up), the simulator must release the rocket so the run terminates instead of running for the full duration with the launcher attached. CI gate `tools/check_launcher_envelope.py` (J-R7.21.13) ensures `fallback_time_s ∈ [0, 60]` (Rule #32).

### 5.2 Per-archetype default trigger

| Archetype | TriggerKind | threshold | fallback_time_s | Source |
|---|---|---|---|---|
| FreeBody | Time | 0.0 | 0.0 | (instant — degenerate) |
| Rail | Time | 0.5 (s) | 1.0 | NAVAIR 01-AIM9 §3.4 (60ms exit at 15 m/s + slack) |
| Tube | Time | 0.3 (s) | 0.8 | Raytheon Stinger TM (250ms exit at 32 m/s + slack) |
| SoftTube | ExitVelocity | 8.0 (m/s) | 1.5 | Lockheed Javelin TM 9-1425 (eject phase) |
| CanisterVLS hot | ChamberPressure | 4.0e5 (Pa) | 3.0 | NSWCDD-TR-91/162 Mk 41 §A2 |
| CanisterVLS cold | ExitVelocity | 25.0 (m/s) | 2.0 | UVLS Sylver SAAB envelope |
| Silo | ExternalCommand | (GO) | 10.0 | START-II R-36 cold launch protocol |
| TEL | ChamberPressure | 5.0e5 (Pa) | 5.0 | MIL-STD-810G launcher vibration regime |
| Tower | ChamberPressure | 6.0e5 (Pa) | 7.0 | SpaceX user guide §3.2 (chamber-stable threshold) |
| AircraftPylon | Time | 0.5 (s) | 1.5 | MIL-STD-8591 §5.4 (post-ejector cartridge) |
| AircraftRail | ExitVelocity | 15.0 (m/s) | 1.0 | NAVAIR LAU-7 manual |

The hybrid `{kind, threshold, fallback}` design means **every archetype has both a primary physical trigger AND a safety timeout**, eliminating two failure modes:
- "Sensor never crosses threshold" → fallback fires.
- "Sensor crosses threshold spuriously at t=0" → caller-side gate (the simulator only checks the trigger during phase = `Ignition`).

---

## 6. Frame Conventions

### 6.1 The 3 frames

| Frame | Origin | +X | +Y | +Z | Owner |
|---|---|---|---|---|---|
| **NED** | launch site | North | East | Down | Simulator |
| **Body** | rocket CG | nose | starboard | down (when level) | Simulator |
| **Launcher** | launcher mount point | along launch axis | platform-Y | platform-Z | `ILauncherModel` |

### 6.2 Why an explicit Launcher frame?

Three pain points in the live `launch_initial_conditions.hpp` motivate this:

1. **Vessel motion** (CanisterVLS / Silo on a ship) couples pitch + roll + heave into the body initial state. Without a Launcher frame intermediate, the math conflates carrier motion with launcher orientation.
2. **TEL azimuth slew** (Iskander rotates the erector before ignition) needs a launcher orientation that **rotates** between t=0 and ignition. The Body frame can't represent this because the rocket body is locked to the launcher during erection.
3. **Carrier banking** (AircraftRail / AircraftPylon during a turning release) — the ejector cartridge fires in the carrier's body frame, not NED.

The Launcher frame **decouples** the platform's orientation from the rocket's orientation, both of which evolve independently during the Erecting / Aligned / Ignition phases.

### 6.3 Transform chain (per tick during attached phases)

```
launcher_to_ned(t) = R_NED_to_PLATFORM(t) ⊗ R_PLATFORM_to_LAUNCHER(t)
body_to_ned(t)     = launcher_to_ned(t) ⊗ R_LAUNCHER_to_BODY(t)
```

For **stationary launchers** (FreeBody / Rail / Tube / Silo / Tower / TEL once erected) the transforms collapse to constants; the 3-step chain is then a formality with zero overhead.

For **moving launchers** (CanisterVLS on a ship, AircraftPylon, AircraftRail) the transforms are **rate-limited tabular interpolations** (no integration mid-tick — the platform attitude is read once per outer loop and held constant within a launcher tick).

### 6.4 Quaternion convention

Every quaternion in the launcher subsystem is **scalar-first, body-to-NED, unit norm enforced** — same convention as `Simulator::initialize`. CI gate `tools/check_quaternion_convention.py` (existing, J-R3.0.x) covers `core_cpp/src/sim/launchers/`.

---

## 7. Coverage Declaration (Rule #4)

> R7.21 explicitly **does not** ship all 8 layers. Below is the honest map.

| # | Layer | R7.21 status | Where the residual lives |
|---|---|---|---|
| 1 | Math | ✅ Already complete | Rotation matrices in `core_cpp/src/math/`. No new math. |
| 2 | GNC | ✅ R7.21 (small edit) | `IGuidanceLaw::compute()` + `IControlLaw::compute()` get `is_launcher_attached: bool` flag → Standby mode while attached. ~30min edit. |
| 3 | Embedded Runtime | 🟡 Deferred | No current boot integration activates a launcher state machine. The deleted boot orchestrator/stub is not evidence; a replacement must bind real typed sensor facts without simulation-oracle leakage. |
| 4 | Board | 🟡 Deferred | Launcher trigger sensor wiring (microswitch, strain gauge, lid sensor) in `board.yaml::sensors` is R7.22+. |
| 5 | Drivers | 🟡 Deferred | Hold-down release driver (servo / pyro) + lid sensor driver in `embedded/drivers/launcher/` is R7.22+. |
| 6 | Manufacturing | 🚫 Out of scope | Launcher hardware (canister, rail, tube, TEL frame) is tracked in `HARDWARE_MASTER_PLAN.md` only. |
| 7 | Certification | 🟡 Tracked elsewhere | DO-178C ground test campaigns for launcher release sequences live under R2.9; R7.21 adds new test cases there. |
| 8 | Operations | 🟡 Deferred | Per-archetype launch site setup procedures + RSO briefings live in `docs/system/OPERATIONS.md` (deferred). |

### 7.1 What this means for reviewers

- **DAL A reviewers**: layers 1–2 + tests are reviewable now. Layers 3–5 carry MOCK_DEBT entries `launcher-runtime-stub` / `launcher-driver-stub` / `launcher-board-sensor-stub` that name the closing session (R7.22+) so the deferral is auditable.
- **DAL B reviewers**: same.
- **Manufacturing / range / safety reviewers**: layers 6–8 are out of scope here — point to `HARDWARE_MASTER_PLAN.md` / `OPERATIONS.md` / `R2.9 ground campaigns`.

### 7.2 Partial readiness gates

`R7.21` itself **does not unlock**:
- Real-flight launcher integration (waits on R2.10 free flight).
- Cross-archetype baseline anchoring on flight HW (waits on R2.6 + R5.5 3-unit gate).
- DAL A signoff on Tower / Silo (DAL A items, deferred to R3.10.x extension cycles).

It **does unlock**:
- Wizard ↔ sim end-to-end story for tactical rockets (Stinger, Javelin, MLRS, AIM-9 etc.) — closes the F12-class gap on the journey.
- Tip-off dispersion baked into initial CEP statistics (improves accuracy by 3-8% for tactical class).
- Industry-anchored physics fixtures for 10 archetype + frozen-CSV regression suite (Rule #19 adherence for the launcher subsystem).

---

## 8. Per-archetype Baseline Citation Plan (Rule #19)

> These citations are the **frozen anchor** for the C++ implementation that lands per-archetype session. The actual `BASELINE_REGISTRY.yaml` entry + frozen CSV + meta.yaml are added in the J-R7.21.x session that creates the corresponding `.cpp` file (deferred from J-R7.21.1 because the baseline gate requires the algorithm path to resolve to a real file — chicken-and-egg).

| # | id | Citation (primary) | Locator | Anchor metric (tolerance) | Closing session |
|---|---|---|---|---|---|
| 1 | `free_body` | (none — degenerate identity) | n/a | exit_velocity = initial_speed_m_s exactly | J-R7.21.3 |
| 2 | `rail` | NAVAIR 01-AIM9-OPS §3.4 — AIM-9 Sidewinder ops manual | §3.4 (rail exit) | exit_velocity 15 m/s @ 60 ms (±5%, ±10%) | J-R7.21.4 |
| 3 | `tube` | Raytheon FIM-92E Stinger Technical Brochure §2.1 (2018) | §2.1 (muzzle exit) | exit_velocity 32 m/s @ 250 ms (±10%) | J-R7.21.5 |
| 4 | `soft_tube` | Lockheed Martin Javelin TM 9-1425 (User Manual) | "Soft Launch Sequence" §4 | eject 8 m/s + main ignition 4-5m forward (±15%) | J-R7.21.6 |
| 5 | `canister_vls` | NSWCDD-TR-91/162 — Mk 41 VLS Engineering Documentation | §A2 (hot launch) + §A4 (lid blow) | chamber 4e5 Pa @ 0.8s (±10%) | J-R7.21.7 |
| 6 | `silo` | START-II Annex / Russian R-36 cold launch published envelope | "Cold launch sequence" | eject 30 m/s + main ignition @ 30m altitude (±10%) | J-R7.21.8 |
| 7 | `tel` | MIL-STD-810G §514.7 (vibration) + Iskander published erection time | published Iskander 90s erection | erection 60-180s + INS settle ≤10s (±15%) | J-R7.21.9 |
| 8 | `tower` | SpaceX Falcon 9 user guide §3.2 + Saturn V Apollo flight manuals | §3.2 (tip-off ω) | tip-off ω ≤ 0.5 deg/s + chamber 6e5 Pa hold-down (±5%) | J-R7.21.10 |
| 9 | `aircraft_pylon` | MIL-STD-8591 §5.4 + AIAA 2014-1066 (F-18 weapon separation) | §5.4 (ejector cartridge) | drop velocity = carrier-vel + ejector 4-6 ft/s @ 35ms (±10%) | J-R7.21.11 |
| 10 | `aircraft_rail` | NAVAIR LAU-7 manual + AIM-9 from F-16 published exit | LAU-7 §3 (rail exit) | exit_velocity 15 m/s + carrier-velocity inheritance (±10%) | J-R7.21.12 |

**Open-literature provenance**: every primary citation above is publicly available (mil-spec, OEM brochure, peer-reviewed AIAA paper, or START-II treaty annex). No classified data needed.

**Test artefact pattern** (per archetype):
```
core_cpp/tests/baselines/<archetype>/<id>.csv         ← frozen reference trajectory
core_cpp/tests/baselines/<archetype>/<id>.meta.yaml   ← citation + scenario + tolerance
core_cpp/tests/test_baseline_<archetype>.cpp          ← reads CSV, asserts ≤ tolerance
docs/system/BASELINE_REGISTRY.yaml::<id>              ← manifest entry
```

---

## 9. Vehicle Compatibility Matrix (Rule #18)

> Each rocket declares `meta.applicable_launcher_types: [<id>, ...]` in its `rocket_properties.yaml`. The endpoint guard rejects mismatched (rocket, launcher) tuples with HTTP 422 (`physics_incompatible`). The CI gate `tools/check_launcher_applicability.py` (J-R7.21.13) enforces:
>
> 1. Every rocket has `applicable_launcher_types` non-empty.
> 2. Every value is in the canonical 10-id taxonomy.
> 3. Every declared `(rocket, launcher_type)` has a passing wire-level integration test.

The proposed matrix below is **draft** — reviewer pass in J-R7.21.19 may revise. Marked `★` indicates the historically-canonical pairing for that rocket; the rocket may also be compatible with other types but the canonical pairing drives the default in the wizard.

| Rocket id | free_body | rail | tube | soft_tube | canister_vls | silo | tel | tower | aircraft_pylon | aircraft_rail |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| `aim9_lite` | ✓ | ✓ | — | — | — | — | — | — | — | ★ |
| `aim120_amraam_lite` | ✓ | — | — | — | ✓ | — | — | — | ★ | ✓ |
| `agm88_lite` | ✓ | — | — | — | — | — | — | — | ★ | — |
| `bm21_lite` (Grad MLRS) | ✓ | ★ | ✓ | — | — | — | ✓ | — | — | — |
| `brimstone_lite` | ✓ | ✓ | — | — | — | — | — | — | ★ | — |
| `exocet_mm40_lite` | ✓ | — | — | — | ★ | — | ✓ | — | ✓ | — |
| `hellfire_lite` | ✓ | ★ | — | — | — | — | — | — | ✓ | ✓ |
| `iskander_lite` | ✓ | — | — | — | — | — | ★ | — | — | — |
| `javelin_lite` | ✓ | — | — | ★ | — | — | — | — | — | — |
| `lancet_lite` | ✓ | ★ | ✓ | — | — | — | — | — | — | — |
| `meteor_lite` | ✓ | — | — | — | — | — | — | — | ★ | ✓ |
| `patriot_lite` / `patriot_pac3_lite` | ✓ | — | — | — | ★ | — | ✓ | — | — | — |
| `sm2_lite` / `sm6_lite` | ✓ | — | — | — | ★ | — | — | — | — | — |
| `tomahawk_lite` | ✓ | — | — | — | ★ | — | ✓ | — | ✓ | — |
| `storm_shadow_lite` | ✓ | — | — | — | — | — | — | — | ★ | — |
| `spice_lite` | ✓ | — | — | — | — | — | — | — | ★ | — |
| `lrasm_lite` | ✓ | — | — | — | ✓ | — | — | — | ★ | — |
| `asmp_lite` | ✓ | — | — | — | — | — | — | — | ★ | — |
| `switchblade_lite` | ✓ | — | — | ★ | — | — | — | — | — | — |
| `tow_lite` | ✓ | — | ★ | — | — | — | — | — | ✓ | — |
| `dart_lite` / `x43_lite` (research) | ✓ | ✓ | — | — | — | — | — | ★ | ✓ | — |
| `Qabthah1` (small SR) | ✓ | ★ | — | — | — | — | ✓ | — | — | — |
| `rocket_canard_warhead_*` (5 custom) | ✓ | ★ | — | — | — | — | ✓ | — | — | — |
| `rocket_canard_single_*` (4 custom) | ✓ | ★ | — | — | — | — | ✓ | — | — | — |
| `rocket_tail_single_*` (4 custom) | ✓ | ★ | — | — | — | — | ✓ | — | — | — |

The `free_body` column is universally `✓` because every rocket in the catalog is compatible with the legacy "instant 6-DOF" launcher (it is the **degenerate identity case** — same as today). The `★` column marks the operationally-default that the wizard auto-selects when the operator picks the rocket.

### 9.1 What the endpoint guard does (Rule #18 contract)

```python
# Pseudocode — see py_glue/m13_py/server/gnc_factories.py for the live impl after J-R7.21.19
def _validate_launcher_compatibility(rocket_id: str, launcher_type: str) -> None:
    rocket = load_rocket(rocket_id)
    applicable = rocket.meta.applicable_launcher_types  # e.g. ["rail", "tel"]
    if launcher_type not in applicable:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "physics_incompatible",
                "rocket_id": rocket_id,
                "launcher_type": launcher_type,
                "applicable_launcher_types": applicable,
                "message": f"Rocket {rocket_id} declares {applicable} as applicable; "
                           f"received {launcher_type}.",
            },
        )
```

The UI mirrors the constraint by **disabling** the incompatible launcher cards in the Page 2.3 picker + showing a tooltip that lists the compatible ids. Rule #14 (cross-language schema parity) ensures the canonical id list lives in **one** place (`shared/schemas/universal_spec_v2_1_launcher.json`); both the TS picker and the Python validator import from there.

---

## 10. Out-of-scope items + their tracking

| Item | Why out of scope for R7.21 | Tracker |
|---|---|---|
| Submarine launcher | 0 SLBM in fleet → orphan backend (Rule #10) | R7.23 future plan |
| Sea state coupling (vessel pitch/roll/heave) | Orthogonal mixin; archetypes need to mature first | R7.22+ Tier 2 mixin |
| Pad damage tracking (Falcon 9 scour) | Diagnostic-only, no flight effect | R7.23 |
| Real strain gauge / lid sensor wiring | Drivers + board layer | R7.22 |
| Range coord + RSO procedures | Operations layer | R2.9 / R2.10 |
| Manufacturing of physical launchers | Out of JIHAD scope | `HARDWARE_MASTER_PLAN.md` |

Each item above has a corresponding `MOCK_DEBT.yaml` entry where applicable, with `remove_by_session` pointing at the closing track.

---

## 11. Closing checklist for R7.21

When all 21 sessions close, this document graduates from "WAVE 1 — Foundation" to "✅ R7.21 closed". The graduation is gated on:

- [ ] 10 archetypes implemented + registered (verified by `m13_py.launchers.list()`)
- [ ] 22 SRs closed in `SRS.yaml`
- [ ] ≥ 150 tests passing (~90 ctest + ~60 pytest/vitest)
- [ ] 10/10 industry baseline anchors in `BASELINE_REGISTRY.yaml` (one per archetype)
- [ ] 11/11 `MOCK_DEBT.yaml` `launcher-*` entries removed
- [ ] 13/13 `PHYSICAL_ENVELOPE.yaml` entries enforced
- [ ] 4/4 new CI gates passing in blocking mode (`check_launcher_applicability` + `check_launcher_envelope` + `check_launcher_interface_coverage` + `check_launcher_baseline_anchor`)
- [ ] Page 2.3 renamed `launch-platform`, 10 launcher cards + per-type forms + 3D viewer + lifecycle scrubber + hotspots
- [ ] 10/10 wire-level integration tests (FastAPI TestClient, not mocked)
- [ ] 10 mission journey e2e tests (Playwright, ≥ 1 non-mock per archetype)
- [ ] `applicable_launcher_types` declared on all 38 catalog rockets
- [x] Closure recorded in `docs/system/LAUNCHER_R7_21_CLOSURE.md`

---

## 12. References + cross-document links

- **Closure ledger**: `docs/system/LAUNCHER_R7_21_CLOSURE.md`
- **Historical artifact disposition**: `docs/system/REPOSITORY_PROVENANCE.md`
- **Frozen reference port**: `@/home/yoga/FULL/m13/6DOF_v4_pure/dynamics/launcher.py::LaunchRailModel` (~450 LOC)
- **Existing IC functions**: `@/home/yoga/FULL/m13/core_cpp/include/jihad/sim/launch_initial_conditions.hpp`
- **Existing wizard pages**: `@/home/yoga/FULL/m13/web/src/views/stage2/Page22LaunchSite.vue` + `Page23LaunchSetup.vue`
- **Rules referenced** (AGENTS.md §1): #4, #5, #10, #14, #16, #18, #19, #23, #24, #29, #32
- **MOCK_DEBT entries** (this session): `launcher-model-missing-port`, `launcher-rail-friction-not-modeled`, `launcher-tip-off-moment-not-modeled`, `launcher-hold-down-not-modeled`, `launcher-canister-pressure-not-modeled`, `launcher-cold-launch-not-modeled`, `launcher-sea-state-coupling-not-modeled`, `launcher-tel-erection-not-modeled`, `launcher-tower-strongback-not-modeled`, `launcher-pylon-downwash-not-modeled`, `launcher-applicable-types-per-vehicle-missing`
- **SRs added** (this session): SR-LAUNCH-TAX-001 + SR-LAUNCH-IFACE-001 + SR-LAUNCH-LIFECYCLE-001 + SR-LAUNCH-TRIGGER-001 + SR-LAUNCH-REG-001 + SR-LAUNCH-FREEBODY-001 + SR-LAUNCH-RAIL-001 + SR-LAUNCH-TUBE-001 + SR-LAUNCH-SOFTTUBE-001 + SR-LAUNCH-VLS-001 + SR-LAUNCH-VLS-002 + SR-LAUNCH-SILO-001 + SR-LAUNCH-TEL-001 + SR-LAUNCH-TOWER-001 + SR-LAUNCH-PYLON-001 + SR-LAUNCH-ACRAIL-001 + SR-LAUNCH-SCHEMA-001 + SR-LAUNCH-WIRE-001 + SR-LAUNCH-UI-001 + SR-LAUNCH-3D-001 + SR-LAUNCH-3D-002 + SR-LAUNCH-3D-003 + SR-LAUNCH-COMPAT-001 + SR-LAUNCH-METRICS-001 + SR-LAUNCH-BASELINE-001 (25 SRs total — 22 from plan + 3 expansion: COMPAT-001, METRICS-001, BASELINE-001 broken out per Rule #11 scope discipline)

---

**Last updated**: 2026-05-24, J-R7.21.1 (Wave 1 — Foundation Documentation).

**Next session**: J-R7.21.2 — `i_launcher_model.hpp` interface + 5-state lifecycle + ReleaseTrigger struct + unit tests skeleton.
