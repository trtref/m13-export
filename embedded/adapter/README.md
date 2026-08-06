# `embedded/adapter/` — GNC ↔ HAL bridge

This directory hosts the only place in the codebase that depends on **both**
`jihad_core` (from `core_cpp/`) and `jihad_hal` (from `embedded/`).  Everything
else stays one-directional:

```
core_cpp/  ── (jihad_core, Eigen)
embedded/  ── (jihad_hal, no Eigen)
embedded/adapter/  ── depends on BOTH (Eigen)
applications/      ── depends on adapter (or directly on hal)
```

## Why a separate directory?

Phase 6 explicitly forbids `jihad_hal` from pulling in Eigen — that lets the
HAL link clean on STM32 / NDK / WASM where Eigen is heavy or unavailable.
The adapter, however, must convert sensor structs to `Eigen::Vector3` and
cannot escape the dependency.  Keeping it isolated means:

* `jihad_hal` stays Eigen-free.
* Apps that don't need GNC (e.g. a telemetry-only logger, a hardware
  smoke test, a CAN sniffer) link only `jihad_hal` and skip the adapter.
* Apps that *do* run the full pipeline (Phase 7+, simulator HIL, real
  flights) link both.

## Build switch

```cmake
option(JIHAD_HAL_GNC_ADAPTER "Build GNC ↔ HAL adapter" OFF)
```

When `ON`, the adapter looks for `jihad_core` either via
`find_package(jihad_core)` (system install) or as a sibling source tree at
`../core_cpp/`.  If neither is found, the option silently becomes OFF.

## What the adapter does

`GncPipelineAdapter` is a thin façade that turns the four GNC layers
into the four `PipelineHooks` callbacks expected by
`embedded/bus/sensor_pipeline.hpp`:

| HAL pipeline hook | GNC operation |
|---|---|
| `update_nav` | Build `SimSnapshot` from `ImuSample`/`GpsFix`/`BaroSample`, call `NavigationBackend::update()`, latch `NavState`. |
| `compute_guidance` | Call `GuidanceLaw::compute(nav, target, phase)`, latch `GuidanceCmd`. |
| `compute_control` | Call `AutopilotBackend::compute(nav, gcmd, phase)`, latch `ControlCmd`. |
| `allocate` | Call `ActuatorAllocator::allocate(ctrl, nav)`, copy `ActuatorCmd::fin_deflections` (4×) into `ServoCommand::angle_rad`. |

Phase 6.5 ships only the **skeleton** — `SimSnapshot` is filled best-effort
from the sensor structs.  Phase 8 will swap in a real EKF that owns its
own state and replaces the simple passthrough.

## Files

| File | Role |
|---|---|
| `gnc_pipeline_adapter.hpp` | Public class |
| `gnc_pipeline_adapter.cpp` | Implementation |
| `tests/test_gnc_pipeline_adapter.cpp` | Smoke + integration test |
