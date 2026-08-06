// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/host_replay/host_replay.hpp
// @req SR-FLIGHT-PACKAGE-002
// @req SR-BEN-001
//
// J-PIPELINE.E2E.HOST-REPLAY-HARNESS (Phase 7.2 of
// PIPELINE_E2E_INTEGRITY_PLAN.md) — Rule #5 ladder rung 2
// (instrumented-host) executor for the Rule #101 equivalence gate.
//
// Purpose
// -------
// Drive the REAL flight loop (`runtime::register_flight_tasks` + the
// project scheduler) on the host, replaying a canned IMU stream and
// recording the actuator commands the control task emits for the first
// N control ticks. This is the flight-path counterpart to the host sim
// in the Rule #101 differential-equivalence test: the same operator
// perturbation is run through the sim (`POST /api/runs`) AND through
// this harness, and the observable deltas must agree within tolerance
// (see py_glue/m13_py/server/pipeline_equivalence.py +
// docs/system/PIPELINE_EQUIVALENCE_REGISTRY.yaml).
//
// Faithfulness (Rule #23 — no logic duplication)
// ----------------------------------------------
// The harness does NOT re-implement the nav→guidance→control→allocator
// tick. It injects a replay IMU source + a recording actuator sink into
// a caller-supplied `FlightTaskBindings` and hands them to the SAME
// `register_flight_tasks` the firmware uses. The GNC objects in the
// bindings are the SAME core_cpp classes the sim instantiates (Axiom 1).
//
// Why the caller supplies bindings
// --------------------------------
// `firmware/build_flight_bindings` (the production dispatch) lives in the
// ARM firmware translation unit. To keep this harness host-buildable and
// reusable, the caller constructs the bindings (either by hand in a host
// test, or via build_flight_bindings on targets where it links) and the
// harness owns only the replay plumbing. The harness overwrites the
// `imu` and `actuator_sink` pointers with its own instances so the caller
// must keep the GNC objects (nav/guidance/autopilot/allocator) alive for
// the duration of the call.

#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/runtime/flight_tasks.hpp"

namespace jihad::bench {

// ---------------------------------------------------------------------------
// CannedImuSample — one replayed IMU reading. The harness converts it to
// `runtime::ImuSample` on demand. `t` is the source timestamp (seconds);
// the nav backend stamps its update with this value, so the replay is
// deterministic in VALUE regardless of host wall-clock jitter.
// ---------------------------------------------------------------------------
struct CannedImuSample {
    jihad::Scalar t          = 0.0;
    jihad::Scalar gyro[3]    = {0.0, 0.0, 0.0};   // body rad/s
    jihad::Scalar accel[3]   = {0.0, 0.0, 0.0};   // body m/s^2 specific force
    bool          has_accel  = true;
};

// ---------------------------------------------------------------------------
// HostReplayConfig — capture bounds.
// ---------------------------------------------------------------------------
struct HostReplayConfig {
    // Stop once this many control-task commands have been recorded.
    std::size_t max_control_samples = 100;
    // Hard wall-clock ceiling so a stalled chain cannot hang the bench.
    int wallclock_budget_ms = 1000;
    // Scheduler rates forwarded to FlightTasksConfig (defaults match the
    // canonical nav 1 kHz / guidance 100 Hz / control 250 Hz). Exposed so
    // Part 2 frequency equivalence tests can replay at the operator-chosen
    // rate.
    double nav_rate_hz      = 1000.0;
    double guidance_rate_hz = 100.0;
    double control_rate_hz  = 250.0;
};

// ---------------------------------------------------------------------------
// HostReplayResult — first-N-ticks capture. `fin_commands[i]` is the
// fin-0 deflection emitted at control tick i; `tvc_pitch`/`tvc_yaw` mirror
// the TVC gimbal channels. Series are aligned by control-tick index so a
// caller can diff baseline vs perturbed at the same tick. The last nav
// snapshot is exposed for navigation-param equivalence tests whose observable
// is the estimator output rather than an actuator command.
// ---------------------------------------------------------------------------
struct HostReplayResult {
    std::vector<double> fin_commands;   // fin_deflections(0) per control tick
    std::vector<double> tvc_pitch;      // tvc_gimbal(0) per control tick
    std::vector<double> tvc_yaw;        // tvc_gimbal(1) per control tick
    double              last_nav_t          = 0.0;
    double              last_nav_pos_ned[3] = {0.0, 0.0, 0.0};
    double              last_nav_vel_ned[3] = {0.0, 0.0, 0.0};
    std::uint64_t       nav_ticks     = 0;
    std::uint64_t       guidance_ticks = 0;
    std::uint64_t       control_ticks = 0;
    std::uint64_t       neutralized_control_ticks = 0;
    bool                last_nav_valid = false;
    bool                ok            = false;
    std::string         error;         // non-empty when ok == false
};

// ---------------------------------------------------------------------------
// run_host_replay — execute the flight loop against a canned IMU stream.
//
// `bindings` must have non-null nav / guidance / autopilot / allocator
// (the GNC chain). Its `imu` and `actuator_sink` are IGNORED and replaced
// by the harness. `target` / `flight_phase` / seeker fields are honoured.
//
// Returns a populated result on success. On failure (empty samples,
// register_flight_tasks rejected the bindings, scheduler failed to start)
// `ok == false` and `error` describes why.
// ---------------------------------------------------------------------------
HostReplayResult run_host_replay(
    runtime::FlightTaskBindings        bindings,
    const std::vector<CannedImuSample>& samples,
    const HostReplayConfig&             cfg = {}) noexcept;

}  // namespace jihad::bench
