# ADR R7-005 — Authority-Separated Flight Packages

## Status

ACCEPTED WITH AMENDMENT (2026-08-05) — the design/GNC/GCS authority split
supersedes R7-001, R7-003, and R7-004. The FlightExecutionPackage-v2 portion
below is superseded by Phase 0B containment: v2 is historical/read-only, and
its FlightEventPlan + later hardware-binding replacement is still pending.
Independent DAL-B/flight-release evidence review remains required.

## Context

The former workflow treated a Stage-2 design mission as the owner of vehicle,
GNC, build, verification, upload, and operational data. That made simulation
inputs reachable from firmware through Mission/Params/Catalog/Chain aggregates
and encouraged new endpoints to wrap rather than remove the old path. The
system needs separate design, qualification, and operations authorities so the
board receives only typed signed flight authorities. Phase 0B intentionally has
no complete authority set because the board-event replacement is still pending.

## Options Considered

| ID | Option | Pros | Cons |
|---|---|---|---|
| A | Keep Mission Bundle/Lock and add package fields | smallest diff | preserves two authorities and dead adapters |
| B | Convert new packages back into Mission/Params at build time | reuses old loaders | new API still executes the retired implementation |
| **C** | Separate design evidence, signed flight packages, FlightRelease, and GCS OperationalMission | clear authority and fail-closed boundaries | requires deletion/migration across every layer |
| D | Put all configuration directly in firmware source | simple wire format | destroys provenance, reproducibility, and runtime mission entry |

## Decision

**Choose C as the target authority architecture. In current Phase 0B,
FlightGncPackage is partial (compiler/wire/decoder without production transfer),
OperationalMission v1 and FlightExecution v2 are historical/read-only, and both
replacement operations/event contracts remain pending.**

The authoritative order is:

```text
VehicleDesign + SimulationScenario + GncDesign + Verify evidence
  → compile/qualify FlightGncPackage
signed HardwareConfiguration + signed FlightGncPackage
  + reviewed FlightEventPlan
  → compile/qualify board-event binding package [PENDING CONTRACT]
independent Verify + Validate + physical HIL receipts
  → FlightRelease
GCS site/target/window/event instance
  → replacement OperationalMission contract [PENDING; no current transfer]
board
  → GNC decoder exists; production package transfer/event consumers [PENDING]
```

## Rationale

- Vehicle and mission design remain ground-side tools for simulation and GNC
  qualification; their raw drafts never become board payloads.
- GNC remains the intended typed signed board authority. Its compiler, wire
  codec, and decoder exist, but production transfer/release is not wired in
  Phase 0B and must not be described as complete consumption.
- HardwareConfiguration owns the board, sensors, buses, power, and actuators.
  The future board-event binding compiler, not FlightEventPlan authoring, will
  bind event capability to signed hardware/GNC/firmware.
- The future OperationalMission replacement will own the actual site, target,
  window, and event instance without changing qualified package or firmware
  hashes. The v1 service is an archive/tombstone surface only.
- FlightRelease is the sole build/upload authority and must fail closed until
  real signed Verify, Validate, and physical HIL evidence authorities exist.
- Rule #120 requires deleting the retired loaders, adapters, routes, build
  flags, tests, and active documentation rather than keeping compatibility.

## Consequences

**Positive**:

- Simulation cannot silently program the board.
- Package signatures and identity bindings are reviewable independently.
- GCS can prepare operations without rebuilding GNC for each actual target.
- Unknown or untyped fields fail before release instead of becoming defaults.
- Dependency slicing remains deterministic, now driven by FlightGncPackage
  selection rather than mission identity.

**Negative**:

- Existing Mission Bundle/Lock/per-mission endpoints and tests are removed.
- A complete release cannot be signed until external Validate and real HIL
  receipt authorities are implemented and evidence is captured, and until an
  active board-event binding replaces the contained v2 contract.
- Air/sea operational launch modes remain fail-closed until the typed carrier
  initial-state contract and EKF initialization consumer are implemented.
- Package-native replay/HIL coverage is initially partial and must remain
  disclosed in the Rule #101 registry.

## Implementation

| Artifact | Location | Role |
|---|---|---|
| GNC compiler/archive records | `py_glue/m13_py/server/flight_packages.py` | active GNC compile/sign plus contained execution/release forward actions |
| Historical build archive | `py_glue/m13_py/server/burn.py` | read-only rows; build/sign/upload tombstones |
| Hardware preflight uploader | `py_glue/m13_py/server/firmware_upload.py` | firmware-only; no current package/release transfer |
| Historical operations archive | `py_glue/m13_py/server/operational_missions.py` | read/verify/revoke; every forward action contained |
| Board wire loader | `embedded/runtime/flight_package_wire_loader.cpp` | independent signed package decode |
| Semantic adapter | `embedded/runtime/flight_package_semantic_adapter.cpp` | cross-package constraints |
| GNC/runtime binding | `embedded/firmware/flight_bindings.cpp` | decoder/binding evidence; production transfer remains pending |
| Replacement closure | `docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml` | negative evidence for retired paths |

## Cross-references

- **Supersedes**: R7-001 Mission Bundle, R7-003 Per-Mission Build, R7-004
  Stage-5 Lock-in as flight authority. R7-002 target profiles remains active.
- **Rules**: #5, #6, #75, #87, #96, #101, #111, #112, #120.
- **Plan**: `PLANS/MISSION_EVENT_SYSTEM/00_MISSION_EVENT_SYSTEM_DISCUSSION.md`.
- **SRs**: SR-FLIGHT-PACKAGE-001/002, SR-RT-FLIGHT-TASKS-001.

## Signature

| Role | Name | Ed25519 fingerprint | Date | Audit row ID |
|---|---|---|---|---|
| **GNC technical lead** | _pending; architecture directed by project owner_ | _pending_ | — | — |
| **DAL-B reviewer** | _pending_ | _pending_ | — | — |
