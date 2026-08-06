# Phase F.9 — MIRV / PBV Multi-Trajectory Simulator Roadmap

> هذا الـ document مَكتوب في **2026-05-22** نِهايَة Phase F session work.
> 9/10 Phase F.7-F.14 sessions أُغلِقَت في single-session work. F.9 (MIRV/PBV)
> هو الـ session الوَحيد المُتَبَقّي وَ هو genuinely architectural — يَتَطَلَّب
> multi-session window. هذا الـ document هو الـ roadmap التَنفيذيّ.
>
> **MOCK_DEBT entries**: `mirv-payload-bus-runtime` + `pbv-post-boost-vehicle`
> + `mirv-architectural-scope-note` (scope explanation entry).

---

## 1. الـ Goal الفِعليّ

ICBM / MIRV simulation: bus stage يَطير إلى الـ apogee، ثُمَّ يُسقِط 3-10
payloads مُسَتَقِلَّة. كُلّ payload لَه:

- **Initial state**: yaw/pitch offset + small Δv (cold-gas thruster)
- **Ballistic trajectory**: gravity + atmospheric drag مِن re-entry
- **Per-payload target**: lat/lon coords (PBV programmed offsets)
- **Per-payload guidance** (optional): terminal guidance backend (PN
  with seeker، or pre-programmed steering)

الـ output الـ telemetry: **N independent trajectory tracks** بَدَل single
trajectory.

---

## 2. الـ Architectural Gap

الـ Simulator الحاليّ:

```cpp
class Simulator {
  StateVector state_;  // single 15-dim state vector
  std::shared_ptr<dynamics::AerodynamicsModel> aero_;
  std::shared_ptr<dynamics::PropulsionModel> propulsion_;
  // ... single bus state
  SimSnapshot last_snap_;
};
```

كُلّ شَيء في الـ Simulator يَفتَرِض **trajectory واحِدَة**. MIRV يَحتاج:

```cpp
class Simulator {
  StateVector primary_state_;  // bus state
  std::vector<PayloadTrajectory> payloads_;  // N sub-trajectories
  // each payload owns: state + name + status (active/impacted)
  // shared infrastructure: aero, atmosphere, gravity
};
```

الـ deployment event هو الـ trigger الَّذي يَنقُل من 1 → N trajectories.

---

## 3. الـ Implementation Plan (3 sessions)

### Session 1: SubTrajectory infrastructure (~5-6h)

**Files**:
- `core_cpp/include/jihad/sim/payload_trajectory.hpp` (NEW)
- `core_cpp/src/sim/payload_trajectory.cpp` (NEW)
- `core_cpp/include/jihad/sim/simulator.hpp` (extend)
- `core_cpp/src/sim/simulator.cpp` (extend step())

**Tasks**:

1. Define `PayloadTrajectory` struct:
   ```cpp
   struct PayloadTrajectory {
     std::string name;
     StateVector state;  // 15-dim (pos, vel, quat, omega, mass)
     bool active;
     bool impacted;
     Scalar impact_time = 0.0;
     Vector3 impact_pos_ned = Vector3::Zero();
     // Shared: aero ref, atmosphere ref via pointer
   };
   ```

2. `Simulator::payloads_` member + getter:
   ```cpp
   std::vector<PayloadTrajectory> payloads_;
   const std::vector<PayloadTrajectory>& payloads() const { return payloads_; }
   ```

3. Spawn method (called from execute_separation MIRV branch):
   ```cpp
   void spawn_mirv_payloads(int count, Scalar deployment_dv_mps);
   ```
   - Clones primary state into N payloads
   - Applies small offset Δv per payload (e.g. uniform fan pattern
     in horizontal plane)
   - Names them "Payload 1", "Payload 2", ...

4. Extend `Simulator::step()`:
   - After primary propagation, iterate active payloads
   - Each payload: ballistic + drag (no thrust, no guidance, no
     control fins). Use existing `dynamics_` and `aero_` shared.
   - Mark impacted when `state(2) >= 0` (below launch altitude).

5. Add 4 C++ ctest:
   - `PayloadTrajectory_DefaultConstructed_Inactive`
   - `Simulator_SpawnPayloads_CreatesCorrectCount`
   - `Simulator_SpawnedPayloads_HaveOffsetVelocity`
   - `Simulator_StepProgresPayloads_Ballistic`

**Risk**: integrating 4-6 RK4 propagations per tick may slow runtime;
consider sub-sampling payload state at coarser dt than primary.

### Session 2: Telemetry + Snapshot extension (~3-4h)

**Files**:
- `core_cpp/include/jihad/sim/simulator.hpp` (SimSnapshot)
- `py_glue/bindings/jihad_py_module.cpp` (pybind)
- `py_glue/m13_py/server/schemas.py` (SnapshotOut + payload schema)
- `web/src/api/sim.ts` (mirror)

**Tasks**:

1. Extend `SimSnapshot` with payload telemetry:
   ```cpp
   struct PayloadSnapshot {
     std::string name;
     Vector3 pos_ned;
     Vector3 vel_ned;
     Scalar mass;
     bool active;
     bool impacted;
   };
   std::vector<PayloadSnapshot> payloads;
   ```

2. `Simulator::step()` fills `last_snap_.payloads` each tick.

3. pybind the struct + the list.

4. Python `SnapshotOut.payloads: Optional[List[PayloadSnapshotOut]]`
   mirror via Pydantic.

5. TS `SnapshotOut.payloads?: PayloadSnapshot[]` (Rule #14 parity).

6. Run history MCAP extension: emit N tracks instead of 1 (or one
   message-per-payload-per-tick with index field).

**Tests**:
- pytest: MIRV separation produces N payload entries in snapshot
- vitest source-text: TS schema mirrors Python
- Rule #14 schema parity gate stays green

### Session 3: Wizard authoring + UI telemetry (~4-5h)

**Files**:
- `web/src/types/vehicle.ts` (MirvSpec)
- `py_glue/m13_py/server/schemas.py` (StageOverrideSpec extension)
- `web/src/views/stage1/Page13Stages.vue` (MIRV authoring UI)
- `web/src/views/stage4/...` (per-payload trajectory display)
- `py_glue/m13_py/server/presets.py` (build spawn call)

**Tasks**:

1. Wizard authors MIRV intent:
   - `payload_count: int` (2-10)
   - `deployment_dv_mps: float` (default 1.0 m/s)
   - `deployment_pattern: 'fan' | 'random'`

2. Wire to `RunRequest.stages_override[i].mirv_config`.

3. C++ honors the spawn config when MIRV separation fires.

4. Stage 4 UI: per-payload trajectory traces on the 3D viewer.

5. Wire-level pytest: MIRV stage with payload_count=3 produces 3
   independent ground-impact points.

**Per-payload guidance** (further deferred):

Each payload uses ballistic + drag only. Adding per-payload guidance
(PN with seeker per payload, or pre-programmed steering profiles) is
a Session 4 follow-up. The schema and infrastructure are ready.

---

## 4. الـ Total Effort Estimate

- Session 1: 5-6h (PayloadTrajectory + Simulator integration)
- Session 2: 3-4h (telemetry + snapshot)
- Session 3: 4-5h (wizard + UI)
- **Total**: 12-15h focused work عَبر 3 sessions

Per-payload guidance backends: + 1-2 sessions حَسَب الـ scope (PN
per payload، target-specific steering، seeker per payload).

---

## 5. الـ MOCK_DEBT Closure Plan

- Session 1 + 2: closes `mirv-payload-bus-runtime` (ballistic-only)
- Session 3: closes `pbv-post-boost-vehicle` (PBV operator interaction)
- Per-payload guidance follow-up: closes the deferred guidance
  per-payload entries (currently scoped under MOCK_DEBT
  `mirv-architectural-scope-note`)

---

## 6. الـ Test Coverage Required

- C++ ctest: PayloadTrajectory class، spawn، step propagation،
  impact detection (~6 tests)
- pytest wire: MIRV stage produces N payloads in run response
  (~5 tests)
- vitest source-text: schema parity for MIRV config + payload
  snapshots (~5 tests)
- Rule #14 + #16 gates stay clean

---

## 7. الـ Risks

1. **Performance**: 4-10 RK4 propagations per tick may double or
   triple sim runtime. Mitigation: sub-sample payloads at 2-5× the
   primary dt.
2. **Telemetry size**: snapshots become N× larger. Mitigation: emit
   payload deltas instead of full state.
3. **MCAP schema breaking change**: existing replays may not load
   if the new payload field is mandatory. Mitigation: keep payloads
   optional in MCAP schema، default empty list.

---

## 8. الـ Pre-Requisites (Already Satisfied)

- `SeparationMode::MIRV` enum (Phase F.8 ✅)
- `StageSpec.separationMode = 'mirv'` schema (Phase B ✅)
- Page 1.3 Advanced staging UI with MIRV dropdown (Phase F.14 ✅)
- AGENTS.md §6.3 documentation framework (Phase D ✅)

كُلّ شَيء جاهِز لِلـ implementation. F.9 لا تَتَطَلَّب أَيّ بِنيَة جَديدَة قَبل البَدء.

---

## 9. الـ References

- Zarchan, P. (2012). *Tactical and Strategic Missile Guidance*، Ch.
  on MIRV trajectory mechanics
- MMRBM / Pershing-II PBV configuration (open-source aerospace refs)
- `MOCK_DEBT.yaml::mirv-architectural-scope-note` (this document
  is the architectural-scope-note expansion)
