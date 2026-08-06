# Authority Separation — Design, GNC, Flight Events, Hardware, and Operations

<!-- @req SR-DOC-AUTHORITY-SEPARATION-001 -->

This is the current system boundary defined by
[`R7-005`](adr/R7-005-authority-separated-flight-packages.md) plus the
2026-08-05 FlightExecution-v2 containment decision in
[`00_MISSION_EVENT_SYSTEM_DISCUSSION.md`](../../PLANS/MISSION_EVENT_SYSTEM/00_MISSION_EVENT_SYSTEM_DISCUSSION.md).
It replaces the retired Mission Bundle, Mission Lock, and per-mission firmware
architecture. Historical gap-analysis text remains available in Git history;
it is not an active requirement or CI authority.

## What reaches the board

The current authority state is deliberately incomplete:

1. `FlightGncPackage` has a live compiler, bounded wire codec, and board decoder
   for qualified navigation, guidance, control, allocation, scheduler,
   sensor-acceptance, and typed runtime parameters. Production release transfer
   is not wired in Phase 0B, so this category is honestly `partial`, not a current
   board upload path.
2. `m13.flight-execution-package.v2` is historical/read-only and never reaches
   activation. Compile, sign, build, release, upload, certificate, and board
   semantic activation fail with `flight_execution_v2_contained`.
3. The replacement splits logical `FlightEventPlan` from later hardware/
   firmware binding. Phase 1 now defines the owner matrix and the closed
   logical schema in `docs/system/FLIGHT_EVENT_PLAN_CONTRACTS.yaml`; it is still
   ground-side only and has no runtime wiring or board upload path.
4. `m13.operational-mission-package.v1` is historical/read-only in Phase 0B.
   Its durable records can be listed, inspected, integrity-checked, or revoked;
   create/approve/sign/stage/verify/commit/abort and its former transport/board
   storage path are contained. The replacement GCS operational contract remains
   pending and must not be presented as a current board path.

`FlightRelease` remains the sole admission authority, but is blocked both by
the absent replacement event binding and by the existing Verify/Validate/HIL
evidence gap.

## What does not reach the board as raw authoring data

- `VehicleDesignDraft` remains a design/simulation source. Only qualified,
  typed derived quantities and provenance hashes may cross into a flight
  package.
- `SimulationScenario` remains a simulation input and cannot become a board
  payload or release authority.
- `GncDesign` is not sent raw. Its qualified result can be compiled into a
  signed `FlightGncPackage`; the board decoder exists, but no production
  transfer/release path consumes it in Phase 0B.
- The future operational mission must never become a build selector or GNC
  parameter container. Its new ground-station signing and board-delivery path
  will be specified only after the event/binding contracts exist.

## Enforced flow

```text
VehicleDesign + SimulationScenario + GncDesign + Verify evidence
  -> signed FlightGncPackage
signed FlightGncPackage + signed HardwareConfiguration
  + reviewed FlightEventPlan
  -> signed board-event binding package [PENDING RUNTIME/BINDING]
firmware + GNC + board-event binding + independent evidence
  -> FlightRelease -> board package upload
ground station site/target/window/events
  -> replacement OperationalMission contract [PENDING; no current transfer]
```

The Phase-0B regression evidence is
`py_glue/tests/test_authority_separation_evidence.py`. Retired-path absence is
enforced separately by Rule #120 and
`docs/system/REPLACEMENT_CLOSURE_CONTRACTS.yaml`.

The Phase-1 `FlightEventPlan` contract evidence is
`py_glue/tests/test_flight_event_plans.py` plus
`tools/check_flight_event_plan_contract.py --check`. These prove schema and
ownership closure only; they do not claim a board-facing event package exists.
