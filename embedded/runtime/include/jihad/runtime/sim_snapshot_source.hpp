// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/sim_snapshot_source.hpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-RT-EKF-ON-SCHED-001
//
// `ISimSnapshotSource` — a richer alternative to `IImuSource` for nav
// backends that need more than just the IMU subset. Sprint A.6 wired
// `IImuSource` (gyro + accel only) which is enough for `TruthNavigation`
// passthrough, but not for stateful estimators like `EKF15Navigation` that
// need:
//
//   * `position` / `velocity` / `quaternion` truth on the **first** update
//     (filter bootstrap).
//   * `position` / `velocity` from a fused source on every tick (the EKF
//     internally gates these to GPS/baro update rates and adds the
//     measurement noise itself via its `seed`).
//   * `angular_velocity` + `accel_body` for the predict step.
//
// In production the implementation is a multi-sensor fusion node that
// stitches IMU + GPS + baro + magnetometer + altimeter into a single
// `gnc::SimSnapshot` per nav tick. In host tests it is a deterministic
// trajectory driver (Sprint A.6.2 `TrajectorySimSource`).
//
// `FlightTaskBindings` accepts `sim_source` as an *optional* field — when
// non-null the nav task pipes its output directly to
// `NavigationBackend::update`, bypassing the `IImuSource` → `SimSnapshot`
// adapter in `flight_tasks.cpp`. When null, behaviour falls back to the
// Sprint A.6 IMU-only path so existing callers (`TruthNavigation` +
// `MockImuSource` flow) keep working unchanged.

#pragma once

#include "jihad/gnc/navigation.hpp"   // for jihad::gnc::SimSnapshot

namespace jihad::runtime {

class ISimSnapshotSource {
public:
    virtual ~ISimSnapshotSource() = default;

    // Non-blocking — returns the freshest `gnc::SimSnapshot` the source
    // has produced. Implementations populate AT LEAST `position`,
    // `velocity`, `quaternion`, `angular_velocity`, `accel_body` (with
    // `has_accel_body = true`). Time stamps must be monotonic non-
    // decreasing across successive calls.
    //
    // Hot-path constraints: O(1), allocation-free, exception-free. The
    // result is copied by value into the nav task's local frame so the
    // implementation may safely mutate its internal buffer between calls.
    virtual jihad::gnc::SimSnapshot latest() noexcept = 0;
};

}  // namespace jihad::runtime
