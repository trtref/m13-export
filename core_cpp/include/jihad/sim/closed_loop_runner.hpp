/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-CTL-TB-001 SR-CTL-TB-002 SR-CTL-TB-003 SR-CTL-TB-004 SR-CTL-TB-008
// CATEGORY: design_only

// jihad/sim/closed_loop_runner.hpp
//
// Closed-loop simulation adapter. It owns simulation time, navigation and
// plant I/O, then delegates Guidance → Autopilot → Allocator semantics to the
// same flight-essential FlightExecutive used by firmware.
//
// Track B foundation: replaces the open-loop ``sim.run()`` call in
// ``/api/runs`` so that user-selected GNC backends actually drive the
// trajectory. **C++ exclusively** in the tick body — Python in the hot
// path is forbidden (see SR-CTL-TB-002 + memory `b92553cb`).
//
// Lifetime contract: ``Simulator&`` must outlive the runner (caller-owned
// reference). The four backend ``shared_ptr``s are owned by the runner so
// pybind11 can keep them alive via ``py::keep_alive`` annotations.

#pragma once

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/autothrottle.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/flight_executive.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/target_maneuver_estimator.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/sim/rate_scheduler.hpp"
#include "jihad/sim/sensor_models/seeker_los_model.hpp"
#include "jihad/sim/simulator.hpp"

#include <array>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <random>
#include <stdexcept>
#include <vector>

namespace jihad::sim {

namespace sensor_models {
class SimulatedImu;
}  // namespace sensor_models

}  // namespace jihad::sim

namespace jihad::calibration {
class CalibratedImu;
}  // namespace jihad::calibration

namespace jihad::sim {

// ---------------------------------------------------------------------------
// to_gnc_snapshot — convert the simulator's per-tick diagnostic snapshot
// into the GNC-layer view (``jihad::gnc::SimSnapshot``).
//
// Allocation-free: every field is a copy of a small POD member. ``StoredVec*``
// uses ``Eigen::DontAlign`` so assignment never touches the heap.
//
// @req SR-CTL-TB-004 (zero allocations on hot path)
// ---------------------------------------------------------------------------
inline gnc::SimSnapshot to_gnc_snapshot(const SimSnapshot& s) noexcept {
    gnc::SimSnapshot out;
    out.position = s.pos_ned;
    out.velocity = s.vel_ned;
    out.quaternion = s.quat;
    out.angular_velocity = s.omega_body;
    out.mass = s.mass;
    out.thrust = s.thrust;
    // Actuator positions: feed the post-actuator-dynamics fin angles back to
    // navigation so estimators that consume actuator state (chain, MHE) see
    // the true position rather than the commanded one.
    for (int i = 0; i < 4; ++i) {
        out.actuator_positions[i] = s.fin_deflections[i];
    }
    out.has_actuator_positions = true;
    // Prefer the constraint-inclusive accelerometer truth stamped by
    // Simulator::step(). `forces_body / mass` is valid in free flight, but
    // not while a launcher owns the kinematics: support/ejector reactions are
    // absent from those unconstrained plant loads.
    //
    // Safe-divide: if mass collapsed to ~0 (mass-flow bug / unphysical
    // run) the fallback keeps accel_body finite + the consumer-side guard
    // still trips on the zero vector — far better than feeding NaN into
    // the autopilot (Rule #12 spirit, Joseph form of failure rejection).
    constexpr Scalar kAccelMassFloor = static_cast<Scalar>(1e-9);
    if (s.has_executed_specific_force_body &&
        s.executed_specific_force_body_m_s2.allFinite()) {
        const Vector3& accel = s.executed_specific_force_body_m_s2;
        out.accel_body = gnc::StoredVec3(accel(0), accel(1), accel(2));
        out.has_accel_body = true;
    } else if (s.mass > kAccelMassFloor) {
        const Vector3 accel = s.forces_body / s.mass;
        out.accel_body = gnc::StoredVec3(accel(0), accel(1), accel(2));
        out.has_accel_body = true;
    } else {
        out.accel_body = gnc::StoredVec3::Zero();
        out.has_accel_body = false;
    }
    // Long-range/ECEF navigation consumes the explicit MSL datum. HAE remains
    // available separately for display/ground intersection; using it here
    // would silently inject the origin geoid offset into every altitude-hold
    // controller. The launch-tangent `altitude` remains the flat-NED fallback.
    const Scalar navigation_altitude_m =
        s.has_altitude_msl ? s.altitude_msl_m : s.altitude;
    out.altitude_km =
        static_cast<Scalar>(navigation_altitude_m / Scalar{1000.0});
    out.has_altitude_km = true;
    // The estimator state remains launch-local NED even when controllers and
    // displays consume absolute MSL altitude. EKF-family barometer updates
    // form their measurement as ``altitude_km * 1000 + offset`` and compare it
    // with ``-pos_D``. Subtract the launch-site MSL datum so the barometer
    // sample is expressed in the estimator's local frame. Flat-NED has
    // navigation_altitude_m == s.altitude, preserving the zero offset.
    out.baro_altitude_offset_m =
        static_cast<Scalar>(s.altitude - navigation_altitude_m);
    // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — forward the
    // mission-level fault accumulators from the simulator's snapshot
    // (populated each tick by Simulator::compute_derivative from the
    // attached comms / power / environment fault managers) into the
    // GNC view. The Kalman estimators + NoisyTruthNavigation read
    // these fields in their GPS / Mag update branches. Default values
    // (zero / false / 0 / 0.0) on `s` ⇒ default values on `out` ⇒
    // bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
    out.fault_gps_position_offset_ned = gnc::StoredVec3(
        s.fault_gps_position_offset_ned(0),
        s.fault_gps_position_offset_ned(1),
        s.fault_gps_position_offset_ned(2));
    out.fault_gps_jammed = s.fault_gps_jammed;
    out.fault_emi_jammed_channels = s.fault_emi_jammed_channels;
    out.fault_solar_severity = s.fault_solar_severity;
    out.fault_can_bus_down = s.fault_can_bus_down;
    return out;
}

// ---------------------------------------------------------------------------
// EngagementMiss — closest-point-of-approach (CPA) miss result for a homing
// run. (Zarchan, "Tactical and Strategic Missile Guidance" Ch.2/Ch.3.)
//
// The textbook 2-D engagement TERMINATES at the closing-velocity sign change;
// the range there is the miss distance. CPA remains an analysis result here;
// when an explicit intercept radius is configured, the runner instead stops at
// the FIRST entry into that physical success sphere (before CPA). Without a
// configured radius the production 6-DOF run ends only on duration, physical
// ground impact, target intercept, or a technical simulation failure.
//
//   t_cpa = -(R · V_rel) / |V_rel|²   (clamped to the integration step)
//   miss  = |R + V_rel · t_cpa|       (the zero-effort-miss identity)
//
// Over one straight-line step this is exact to sub-metre precision, so it
// delivers the terminal accuracy Zarchan obtains by refining the integrator
// step to 0.0002 s (Ch.3 §"good to V_c·Δt") WITHOUT shrinking the fixed RK4
// step — i.e. every existing golden trajectory / MCAP-replay baseline stays
// bit-exact (Rule #20 determinism, Rule #14 schema parity). Step refinement
// would have been a baseline-regeneration event for zero accuracy gain.
//
// MAJOR-C: the linear single-tick capture is exact for straight-line relative
// motion but MISSES the CPA when the motion is strongly curved / the crossing
// is fast (the closing→receding transition skips the [0,dt] capture window). In
// that case — instead of falling back to the coarse per-tick ``min_range``
// (good only to ~V_rel·dt, metres at high closing speed) — the runner recovers
// the sub-step CPA from the cubic-Hermite interpolant of the two bracketing
// samples (``cpa_bracket.hpp``: matches position AND velocity at both ends, so
// it is exact for constant-relative-acceleration motion). Still no integrator
// sub-stepping ⇒ baselines remain bit-exact. ``cpa_from_bracket()`` reports
// which path resolved the CPA.
//
// Provenance contract (Rule #36): a value is emitted ONLY when a target was
// supplied. ``miss_distance_m`` is the analytic CPA when ``intercepted``;
// otherwise it stays NaN and ``min_range_m`` carries the running closest
// approach actually observed — never a fabricated constant.
//
// Sign convention (Zarchan Ch.3): ``miss_distance_m`` is the unsigned CPA
// magnitude, but Ch.3 stresses that the engagement simulation also records
// WHETHER the miss is positive or negative — "a positive miss means the
// target is above the missile, whereas a negative miss means the opposite."
// ``miss_vertical_m`` carries that signed altitude component of the CPA
// offset (+up): positive ⇒ target above the missile at closest approach,
// negative ⇒ below. NED frame ⇒ +up = −(Down component of target − missile).
//
// @req SR-GUI-CPA-001 SR-CTL-TB-MISS-001
// ---------------------------------------------------------------------------
struct EngagementMiss {
    bool has_target = false;        // a target was supplied to the runner
    bool intercepted = false;       // analytic CPA captured within the run
    Scalar miss_distance_m = std::numeric_limits<Scalar>::quiet_NaN();
    // Signed vertical (altitude) miss at CPA, +up (Zarchan Ch.3): positive ⇒
    // target above missile, negative ⇒ below. NaN until ``intercepted``.
    Scalar miss_vertical_m = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar time_of_cpa_s = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar min_range_m = std::numeric_limits<Scalar>::infinity();
    // Explicit physical success-radius entry. Deliberately distinct from
    // `intercepted`, which means only that analytic CPA was captured.
    bool target_reached = false;
    Scalar time_of_target_reach_s = std::numeric_limits<Scalar>::quiet_NaN();
    Scalar range_at_target_reach_m = std::numeric_limits<Scalar>::quiet_NaN();
};

// Closed-loop wrapper termination provenance. Simulator means the underlying
// Simulator stopped for one of its existing reasons (ground/duration/failure);
// TargetIntercept is the new explicit success-radius terminal event. The enum
// is intentionally small: detailed simulator classification remains owned by
// Simulator/FlightPhase and the server's existing impact classifier.
enum class ClosedLoopTerminationReason {
    None = 0,
    Simulator = 1,
    TargetIntercept = 2,
};

const char* closed_loop_termination_reason_name(
    ClosedLoopTerminationReason reason) noexcept;

// ---------------------------------------------------------------------------
// SensorPhaseMask — per-flight-phase aiding-sensor availability (Stage 3.1
// perPhase matrix, Rule #16 runtime reach).
//
// Each row carries the {gps, baro, mag} availability for one of the three
// wizard flight-phase buckets. The runner derives the active bucket from the
// simulator's FlightPhase every nav tick and writes the row onto the
// ``gnc::SimSnapshot`` aiding flags, so the Kalman estimators skip a disabled
// sensor's measurement update — modelling, e.g., GPS suppressed during boost
// (plume attenuation + receiver dynamics limits) or baro/mag dropped near a
// terminal target (pressure transients + magnetic disturbance).
//
// The FlightPhase→bucket ranges (boost [0,5] / coast [6,10] / terminal [11,13])
// MATCH the per-phase GUIDANCE schedule (``gnc_factories._GUIDANCE_PHASE_RANGES``
// — Rule #23: one mapping drives both the guidance law and the sensor gate).
//
// Default-constructed = all-true ⇒ every aiding update runs every phase, which
// is bit-exact with every pre-gate run + parity / MCAP-replay fixture
// (Rule #20). The IMU is deliberately absent: it is the strapdown propagation
// backbone, not an aiding measurement — gating it would stall the predict step,
// not model a real flight mode.
// ---------------------------------------------------------------------------
struct SensorPhaseMask {
    struct Row {
        bool gps = true;
        bool baro = true;
        bool mag = true;
    };
    Row boost;
    Row coast;
    Row terminal;

    // FlightPhase int → active row (Rule #23 — same ranges as the per-phase
    // guidance schedule). 14/255 (MissionComplete/SafeMode) fall
    // through to the terminal bucket (the last operationally meaningful phase).
    const Row& row_for_phase(int flight_phase) const noexcept {
        if (flight_phase <= 5) return boost;
        if (flight_phase <= 10) return coast;
        return terminal;
    }
};

// ---------------------------------------------------------------------------
// SensorFaultInjection — opt-in adversarial sensor faults (Stage 3.1 wizard,
// Rule #12 adversarial + Rule #16 runtime reach).
//
// Applied by the runner at a single chokepoint each tick: it corrupts what the
// sensors OBSERVE (the GPS aiding flag, the truth quaternion the mag is
// synthesised from) and what the SimulatedImu OUTPUTS (gyro stuck / saturation)
// — never the simulator's own dynamics. Faults gate on ``sim_.time()``.
//
// Default-constructed = every fault disabled ⇒ the runner takes the no-fault
// path and stays BIT-EXACT with every pre-fault run + parity / MCAP-replay
// fixture (Rule #20). The IMU faults (gyro stuck / saturation) act through the
// SimulatedImu, so they only bite when an ``imu_config`` was supplied (the
// EKF-family estimator path); the GPS-dropout + mag-anomaly faults act on the
// snapshot the estimators fuse from. Like the per-phase gate, the truth/noisy
// design-time backends do not model these.
//
// Scope (matches the wizard ``SensorFaultInjection`` schema):
//   * gyro_stuck  — freeze the gyro output on one axis from t_start onward.
//   * gps_dropout — suppress the GPS aiding update over [t_start, t_end].
//   * mag_anomaly — inject a heading bias (deg, about NED-Down) into the
//                   synthesised magnetometer from t_start onward.
//   * imu_saturate— rail the IMU accel + gyro at ±dynamic-range over
//                   [t_start, t_end].
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// CalibrationConfig — IMU calibration coefficients delivered to
// ``CalibratedImu`` instead of the identity defaults.
//
// Stage 6 projects configuration-bound calibration evidence captured from
// the real target HAL into the next ``/api/runs`` request. Every EKF consumer
// (EKF15, EKF22, UKF15, CKF15, IMM) then sees corrected samples.
//
// Wire format
// ───────────
// Constant per-axis biases + a 3×3 scale-misalignment matrix M for the
// accelerometer. Gyro carries the constant bias only — quadratic
// temperature compensation (GyroAxisTComp.c1, c2) is a follow-up
// (MOCK_DEBT::gyro-tcomp-wire-pending). G-sensitivity defaults to the
// ``GSensitivityMatrix::typical_bmi088()`` stub (~0.1°/s/g per axis).
//
// Pure POD — passes through pybind cleanly via py::class_ + def_readwrite.
//
// Lifecycle
// ─────────
// Only consumed when ``imu_config`` is ALSO supplied (the runner only
// builds a CalibratedImu when the noisy-truth IMU model is enabled).
// When ``imu_calibration`` is ``std::nullopt``, the runner falls back to
// ``identity_accel()`` + ``identity_gyro()`` — bit-exact with every
// pre-J-R7.CAL-WIRE-1 run (Rule #20). When supplied, the operator's
// fitted coefficients reach every EKF predict.
//
// @req SR-CAL-IMU-WIRE-001 Rule #14 Rule #16 Rule #20
struct CalibrationConfig {
    // Accelerometer:  a_true = M · (a_meas - bias_accel).
    Vector3 accel_bias{Vector3::Zero()};                      // m/s²
    Matrix3 accel_M   {Matrix3::Identity()};                  // scale + cross-axis

    // Gyro (constant T-comp only): bias subtracted before scaling.
    Vector3 gyro_bias {Vector3::Zero()};                      // rad/s

    bool has_nonidentity() const noexcept {
        return accel_bias.norm() > Scalar(0) ||
               (accel_M - Matrix3::Identity()).norm() > Scalar(0) ||
               gyro_bias.norm() > Scalar(0);
    }
};

struct SensorFaultInjection {
    struct GyroStuck {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        int axis = 0;  // 0=x, 1=y, 2=z
    };
    struct GpsDropout {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar t_end_s = 0.0;
    };
    struct MagAnomaly {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar magnitude_deg = 0.0;
    };
    struct ImuSaturate {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar t_end_s = 0.0;
        // Dynamic-range rails. Defaults ≈ a tactical MEMS IMU (16 g / 2000 dps);
        // the Python builder overrides them from the selected chip's datasheet
        // range when available.
        Scalar accel_limit_mps2 = static_cast<Scalar>(16.0 * 9.80665);
        Scalar gyro_limit_rps =
            static_cast<Scalar>(2000.0 * 0.017453292519943295);
    };
    // J-FAULT.1.5 — IMU bias linear drift (taxonomy A.5). Applied at the
    // ImuModel layer via ImuConfig forwarding (construction-time, time-gated
    // inside the injector). No per-tick setter on SimulatedImu — the fault
    // activates automatically when t >= t_start_s inside ImuModel::corrupt().
    struct ImuBiasWalk {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar accel_drift_x_m_s2_per_s = 0.0;
        Scalar accel_drift_y_m_s2_per_s = 0.0;
        Scalar accel_drift_z_m_s2_per_s = 0.0;
        Scalar gyro_drift_x_rad_s_per_s = 0.0;
        Scalar gyro_drift_y_rad_s_per_s = 0.0;
        Scalar gyro_drift_z_rad_s_per_s = 0.0;
    };
    // J-FAULT.1.6 — GPS position jump (taxonomy A.6). Applied in step() as
    // an additive NED offset on gnc_snap.position when t >= t_start_s.
    struct GpsPositionJump {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar delta_n_m = 0.0;
        Scalar delta_e_m = 0.0;
        Scalar delta_d_m = 0.0;
    };
    // J-FAULT.1.7 — Barometer linear drift (taxonomy A.7). Applied in step()
    // as a growing altitude offset on gnc_snap.baro_altitude_offset_m when
    // t >= t_start_s. The EKF baro update adds this to the altitude measurement.
    struct BaroDrift {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar pressure_drift_pa_per_s = 0.0;
        Scalar altitude_drift_m_per_s = 0.0;
    };
    // J-FAULT.1.8 — Pitot blockage (taxonomy A.8). Accepted on the struct for
    // completeness; the EKF-family backends do not yet instantiate a PitotModel
    // (J-R7.9.6 wires the model into the EKF airspeed channel). The noisy
    // backend consumes it via NoisyTruthConfig → PitotModel.
    struct PitotBlocked {
        bool enabled = false;
        Scalar t_start_s = 0.0;
        Scalar blocked_pressure_pa = 0.0;
    };
    GyroStuck gyro_stuck;
    GpsDropout gps_dropout;
    MagAnomaly mag_anomaly;
    ImuSaturate imu_saturate;
    ImuBiasWalk imu_bias_walk;
    GpsPositionJump gps_position_jump;
    BaroDrift baro_drift;
    PitotBlocked pitot_blocked;

    bool any_enabled() const noexcept {
        return gyro_stuck.enabled || gps_dropout.enabled || mag_anomaly.enabled
               || imu_saturate.enabled || imu_bias_walk.enabled
               || gps_position_jump.enabled || baro_drift.enabled
               || pitot_blocked.enabled;
    }
};

// ---------------------------------------------------------------------------
// GncTraceSample — API/host observability sample for the closed-loop chain.
//
// Deliberately fixed-size: do not copy GuidanceCmd / ControlCmd /
// ActuatorCmd directly because those structs can contain dynamic Eigen
// vectors or maps. The runner records these samples at the same cadence as
// Simulator history (history_min_dt), so /api/runs can expose authoritative
// command-vs-response data without inventing it from SimSnapshot.
// ---------------------------------------------------------------------------
struct GncTraceSample {
    int tick = 0;
    // Plant endpoint time after Simulator::step().  Commands in this row were
    // computed from `gnc_input_time_s` at the outer-step start; keeping both
    // clocks prevents a pre-step GNC transition from looking one tick late.
    Scalar t = 0.0;
    Scalar gnc_input_time_s = 0.0;
    int flight_phase = 0;
    bool nav_fired = false;
    bool guidance_fired = false;
    bool control_fired = false;
    bool allocation_fired = false;
    double tick_us = 0.0;
    bool keep_running = true;
    // Legacy controller-clipping mirror.  This is not an allocator verdict.
    bool sat_flag = false;
    // Independent allocator verdict sourced only from
    // ActuatorCmd::meta["saturated"].  The availability bit is required:
    // allocators/direct-command paths that do not publish that key must never
    // be presented as a clear allocation result.
    bool allocator_saturation_available = false;
    bool allocator_saturated = false;

    // Navigation estimate consumed by guidance/control.
    gnc::StoredVec3 nav_pos_ned = gnc::StoredVec3::Zero();
    gnc::StoredVec3 nav_vel_ned = gnc::StoredVec3::Zero();
    gnc::StoredVec4 nav_quat = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    gnc::StoredVec3 nav_omega_body = gnc::StoredVec3::Zero();
    gnc::StoredVec3 nav_accel_body = gnc::StoredVec3::Zero();
    bool nav_has_accel_body = false;
    Scalar nav_mass = 0.0;
    Scalar nav_thrust = 0.0;
    Scalar nav_alt = 0.0;
    gnc::StoredVec4 nav_actuator_positions = gnc::StoredVec4::Zero();
    bool nav_has_actuator_positions = false;
    gnc::StoredVec3 nav_los_rate_meas_ned = gnc::StoredVec3::Zero();
    bool nav_has_los_rate_meas = false;
    bool nav_seeker_gated = false;
    gnc::StoredVec3 nav_target_accel_est_ned = gnc::StoredVec3::Zero();
    bool nav_has_target_accel_est = false;
    bool nav_has_covariance = false;
    int nav_covariance_rows = 0;
    int nav_covariance_cols = 0;
    Scalar nav_covariance_trace = 0.0;
    bool nav_has_filter_diagnostics = false;
    int nav_health = 0;
    int nav_failure_reason = 0;
    bool nav_state_valid = false;
    uint32_t nav_reset_count = 0;
    Scalar nav_innovation_norm = 0.0;
    Scalar nav_innovation_chi2 = 0.0;
    int nav_rejections_total = 0;
    bool nav_has_position_covariance = false;
    std::array<Scalar, 6> nav_position_covariance_ned_m2{};
    bool nav_gps_supported = false;
    uint32_t nav_gps_attempts = 0;
    uint32_t nav_gps_accepted = 0;
    uint32_t nav_gps_rejected = 0;
    Scalar nav_gps_last_attempt_time_s = -1.0;
    Scalar nav_gps_last_accepted_time_s = -1.0;
    int nav_gps_last_status = 0;
    bool nav_imu_supported = false;
    uint32_t nav_imu_samples = 0;
    uint32_t nav_imu_propagated = 0;
    uint32_t nav_imu_invalid = 0;
    Scalar nav_imu_last_sample_time_s = -1.0;
    Scalar nav_imu_last_propagated_time_s = -1.0;
    int nav_imu_last_status = 0;
    bool nav_baro_supported = false;
    uint32_t nav_baro_attempts = 0;
    uint32_t nav_baro_accepted = 0;
    uint32_t nav_baro_rejected = 0;
    Scalar nav_baro_last_attempt_time_s = -1.0;
    Scalar nav_baro_last_accepted_time_s = -1.0;
    int nav_baro_last_status = 0;
    bool nav_mag_supported = false;
    uint32_t nav_mag_attempts = 0;
    uint32_t nav_mag_accepted = 0;
    uint32_t nav_mag_rejected = 0;
    Scalar nav_mag_last_attempt_time_s = -1.0;
    Scalar nav_mag_last_accepted_time_s = -1.0;
    int nav_mag_last_status = 0;

    // J-ATM-UNIFY.6 (plan task 3.4) — air-data provenance (Rule #33/#90).
    // `nav_q_dynamic_pa_used` is the dynamic pressure the scheduler/allocator
    // choke point (`derive_scheduler_air_data`, zero offset — the exact call
    // the scheduled controllers + fin allocator make) returned this tick;
    // `nav_air_data_source` tags its origin as a `gnc::AirDataSource` ordinal
    // (IsaFallback when the block was absent/unusable so the legacy exp
    // derivation ran). Lets telemetry prove WHICH atmosphere the controller
    // scheduled against — profile table vs legacy ISA exp.
    Scalar nav_q_dynamic_pa_used = 0.0;
    Scalar nav_previous_q_dynamic_pa = 0.0;
    bool nav_has_previous_q_dynamic_pa = false;
    int nav_air_data_source = 0;  // gnc::AirDataSource ordinal

    // Guidance command.
    int guidance_mode = 0;
    gnc::StoredVec3 guidance_accel_cmd_raw_ned = gnc::StoredVec3::Zero();
    bool guidance_has_accel_cmd_raw = false;
    bool guidance_accel_cmd_limited = false;
    gnc::StoredVec3 guidance_accel_cmd_ned = gnc::StoredVec3::Zero();
    bool guidance_has_accel_cmd = false;
    gnc::StoredVec4 guidance_quat_cmd = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    bool guidance_has_quat_cmd = false;
    gnc::StoredVec3 guidance_omega_cmd = gnc::StoredVec3::Zero();
    bool guidance_has_omega_cmd = false;
    Scalar guidance_thrust_cmd = 0.0;
    bool guidance_has_thrust_cmd = false;
    gnc::StoredVec3 guidance_los_los_rate = gnc::StoredVec3::Zero();
    bool guidance_has_los_los_rate = false;
    Scalar guidance_time_to_go = 0.0;
    bool guidance_has_time_to_go = false;
    gnc::StoredVec3 guidance_angular_accel_cmd_raw_body =
        gnc::StoredVec3::Zero();
    bool guidance_has_angular_accel_cmd_raw = false;
    bool guidance_angular_accel_cmd_limited = false;
    gnc::StoredVec3 guidance_angular_accel_cmd_body = gnc::StoredVec3::Zero();
    bool guidance_has_angular_accel_cmd = false;
    // Every authority domain is recorded after contract canonicalization.
    // This makes the trace prove that non-authoritative raw realization twins
    // were removed before either execution or operator-facing telemetry.
    gnc::StoredVec4 guidance_fin_cmd_direct = gnc::StoredVec4::Zero();
    bool guidance_has_fin_cmd_direct = false;
    Scalar guidance_alt_setpoint_m = 0.0;
    bool guidance_has_alt_setpoint = false;
    Scalar guidance_alt_datum_m = 0.0;
    Scalar guidance_air_alt_msl_offset_m = 0.0;
    // Exact command domain selected for the active controller on its latest
    // control tick. This field is a controller-input ZOH: on rows where
    // `control_fired == false` it intentionally retains the last selection,
    // even if a faster guidance tick has already transferred program authority
    // to a different output contract. Compatibility with the *current*
    // guidance contract is therefore validated only on control-fired rows.
    // Zero means no controller-facing command (including the direct-fin bypass
    // and before the first compatible command).  In the design oracle this
    // still records the channel the configured controller WOULD consume; the
    // controller itself remains causally excluded and control_fired is false.
    std::uint16_t guidance_controller_selected_output_domain_mask = 0u;
    // Plant-realization channel used only by the design ideal oracle.  This is
    // deliberately distinct from the controller-input selection above: an
    // altitude/attitude controller may be tuned against a quaternion command
    // while the design oracle realizes the law through acceleration.  Zero in
    // every ordinary closed-loop run.
    std::uint16_t guidance_oracle_realization_output_domain_mask = 0u;
    int guidance_diag_kind = 0;
    bool guidance_is_augmented_pn = false;
    int guidance_los_filter_rejections = 0;
    bool guidance_has_min_range = false;
    Scalar guidance_min_range_m = 0.0;
    bool guidance_has_opn_diagnostics = false;
    Scalar guidance_opn_t_go = 0.0;
    Scalar guidance_opn_closing_speed = 0.0;
    gnc::StoredVec3 guidance_opn_zem = gnc::StoredVec3::Zero();
    bool guidance_has_bang_bang_diagnostics = false;
    gnc::StoredVec3 guidance_bang_bang_switching_surface =
        gnc::StoredVec3::Zero();
    std::array<int, 3> guidance_bang_bang_axis_state{0, 0, 0};
    bool guidance_has_los_rate_diagnostics = false;
    bool guidance_los_rate_filter_enabled = false;
    Scalar guidance_los_rate_filter_cutoff_hz = 0.0;
    gnc::StoredVec3 guidance_los_rate_raw_ned = gnc::StoredVec3::Zero();
    gnc::StoredVec3 guidance_los_rate_filtered_ned = gnc::StoredVec3::Zero();
    bool guidance_has_impact_angle_diagnostics = false;
    Scalar guidance_impact_gamma_rad = 0.0;
    Scalar guidance_impact_gamma_desired_rad = 0.0;
    Scalar guidance_impact_gamma_error_rad = 0.0;
    gnc::StoredVec3 guidance_impact_pn_accel_ned = gnc::StoredVec3::Zero();
    gnc::StoredVec3 guidance_impact_correction_accel_ned =
        gnc::StoredVec3::Zero();
    bool guidance_has_smc_guidance_diagnostics = false;
    gnc::StoredVec3 guidance_smc_sliding_surface = gnc::StoredVec3::Zero();
    gnc::StoredVec3 guidance_smc_boundary_output = gnc::StoredVec3::Zero();
    bool guidance_smc_outside_boundary_layer = false;
    bool guidance_has_igc_diagnostics = false;
    gnc::StoredVec3 guidance_igc_predicted_miss_ned = gnc::StoredVec3::Zero();
    std::array<Scalar, 6> guidance_igc_augmented_state{};

    // J-GNC-FP (plan §4.2/§4.4) — guidance-program sequencer observability.
    // guidance_has_program is true only when the active guidance law IS an
    // authored GuidanceProgramGuidance; the operator-facing log/UI uses the
    // active step index (with the echoed program) to show which AUTHORED step
    // is driving, distinct from the physical flight_phase above. The active
    // law id (string) is NOT stored here (fixed-size trace); it is resolved
    // from guidance_program_active_index against the run's echoed program, and
    // surfaced directly by the guidance_program_effective summary.
    bool guidance_has_program = false;
    int guidance_program_active_index = 0;
    int guidance_program_segment_count = 0;
    int guidance_program_active_guard = 0;
    Scalar guidance_program_active_guard_value =
        std::numeric_limits<Scalar>::quiet_NaN();
    int guidance_program_last_transition_guard = -1;
    Scalar guidance_program_last_transition_value =
        std::numeric_limits<Scalar>::quiet_NaN();
    std::uint32_t guidance_program_calculating_mask = 0u;
    int guidance_program_authority_index = 0;
    int guidance_program_reference_epoch = 0;
    int guidance_program_preactivation_policy = 0;
    std::uint16_t guidance_program_output_domains_mask = 0u;
    int guidance_program_output_composition = 0;
    std::uint16_t guidance_program_reference_output_domain_mask = 0u;
    bool guidance_program_blending = false;
    int guidance_program_blend_from_index = -1;
    int guidance_program_blend_to_index = -1;
    Scalar guidance_program_blend_alpha = 0.0;
    bool guidance_program_transition_blocked = false;

    // Fused-reserve table/control observability (runtime values, never
    // reconstructed from the authored package).
    bool guidance_has_frg_reference_tracking = false;
    int guidance_frg_phase = 0;
    bool guidance_frg_has_attitude_reference = false;
    int guidance_frg_attitude_lower_index = -1;
    int guidance_frg_attitude_upper_index = -1;
    Scalar guidance_frg_attitude_alpha = 0.0;
    Scalar guidance_frg_pitch_table_rad = 0.0;
    Scalar guidance_frg_bearing_table_rad = 0.0;
    Scalar guidance_frg_pitch_trim_rad = 0.0;
    Scalar guidance_frg_bearing_trim_rad = 0.0;
    Scalar guidance_frg_pitch_effective_cmd_rad = 0.0;
    Scalar guidance_frg_bearing_effective_cmd_rad = 0.0;
    Scalar guidance_frg_pitch_measured_rad = 0.0;
    Scalar guidance_frg_bearing_measured_rad = 0.0;
    Scalar guidance_frg_pitch_error_raw_rad = 0.0;
    Scalar guidance_frg_pitch_error_applied_rad = 0.0;
    Scalar guidance_frg_bearing_error_rad = 0.0;
    bool guidance_frg_has_lateral_reference = false;
    int guidance_frg_lateral_lower_index = -1;
    int guidance_frg_lateral_upper_index = -1;
    Scalar guidance_frg_lateral_alpha = 0.0;
    Scalar guidance_frg_lateral_pos_cmd_m = 0.0;
    Scalar guidance_frg_lateral_vel_cmd_mps = 0.0;
    Scalar guidance_frg_lateral_pos_measured_m = 0.0;
    Scalar guidance_frg_lateral_vel_measured_mps = 0.0;
    Scalar guidance_frg_lateral_pos_error_m = 0.0;
    Scalar guidance_frg_lateral_vel_error_mps = 0.0;
    Scalar guidance_frg_lateral_vel_error_weighted_m = 0.0;
    Scalar guidance_frg_lateral_gain = 0.0;
    Scalar guidance_frg_lateral_limit_g = 0.0;
    Scalar guidance_frg_lateral_accel_cmd_g = 0.0;
    Scalar guidance_frg_accel_feedback_pitch_g = 0.0;
    Scalar guidance_frg_accel_feedback_yaw_g = 0.0;
    int guidance_frg_terminal_yaw_law = 0;
    Scalar guidance_frg_terminal_bias_limit_g = 0.0;
    Scalar guidance_frg_terminal_pitch_limit_g = 0.0;
    Scalar guidance_frg_terminal_yaw_limit_g = 0.0;
    bool guidance_frg_terminal_pitch_gate_blocked = false;
    bool guidance_frg_terminal_yaw_gate_blocked = false;
    Scalar guidance_frg_terminal_signed_downrange_m = 0.0;
    Scalar guidance_frg_terminal_forward_velocity_mps = 0.0;
    bool guidance_frg_launch_gate_held = false;
    int guidance_frg_pressure_regime = 0;
    int guidance_frg_pressure_coordinate_semantics = 0;
    int guidance_frg_surface_mach_coordinate = 0;
    bool guidance_frg_inner_rate_pitch_enabled = false;
    bool guidance_frg_inner_rate_yaw_enabled = false;
    int guidance_frg_rate_axis_convention = 0;
    std::int32_t guidance_frg_yaw_command_axis_convention = 0;
    int guidance_frg_angular_rate_reference = 0;
    int guidance_frg_roll_attitude_reference = 0;
    Scalar guidance_frg_control_bank_angle_rad = 0.0;
    int guidance_frg_pitch_rate_feedback_mode = 0;
    int guidance_frg_accel_feedback_output_semantics = 0;
    Scalar guidance_frg_pitch_control_sign = 0.0;
    Scalar guidance_frg_yaw_control_sign = 0.0;
    Scalar guidance_frg_effective_qbar_pa = 0.0;
    Scalar guidance_frg_guidance_qbar_pa = 0.0;
    bool guidance_frg_has_guidance_qbar_sample = false;
    int guidance_frg_guidance_qbar_sample_boundary = 0;
    bool guidance_frg_boost_peak_latched = false;
    bool guidance_frg_terminal_falling_latched = false;
    gnc::StoredVec3 guidance_frg_control_input_cmd = gnc::StoredVec3::Zero();
    gnc::StoredVec4 guidance_frg_active_gains = gnc::StoredVec4::Zero();
    gnc::StoredVec3 guidance_frg_virtual_fin_cmd = gnc::StoredVec3::Zero();
    Scalar guidance_frg_pitch_command_applied_rad = 0.0;
    Scalar guidance_frg_pitch_integrand_applied_rad = 0.0;
    Scalar guidance_frg_pitch_rate_filter_body_z_rad_s = 0.0;
    Scalar guidance_frg_pitch_rate_feedback_rad_s = 0.0;
    Scalar guidance_frg_pitch_outer_integrator_rad = 0.0;
    Scalar guidance_frg_pitch_attitude_term_rad = 0.0;
    Scalar guidance_frg_pitch_rate_term_rad = 0.0;
    Scalar guidance_frg_pitch_inner_integrator_term_rad = 0.0;
    Scalar guidance_frg_pitch_output_pre_rotation_rad = 0.0;
    Scalar guidance_frg_pitch_equation_sum_rad = 0.0;
    Scalar guidance_frg_pitch_equation_residual_rad = 0.0;
    Scalar guidance_frg_pitch_command_limit_rad = 0.0;
    Scalar guidance_frg_yaw_command_applied_rad = 0.0;
    Scalar guidance_frg_yaw_integrand_applied_rad = 0.0;
    Scalar guidance_frg_yaw_rate_filter_body_y_rad_s = 0.0;
    Scalar guidance_frg_yaw_rate_feedback_rad_s = 0.0;
    Scalar guidance_frg_yaw_gain_att = 0.0;
    Scalar guidance_frg_yaw_gain_rate = 0.0;
    Scalar guidance_frg_yaw_gain_int = 0.0;
    Scalar guidance_frg_yaw_outer_integrator_rad = 0.0;
    Scalar guidance_frg_yaw_attitude_term_rad = 0.0;
    Scalar guidance_frg_yaw_rate_term_rad = 0.0;
    Scalar guidance_frg_yaw_inner_integrator_term_rad = 0.0;
    Scalar guidance_frg_yaw_output_pre_rotation_rad = 0.0;
    Scalar guidance_frg_yaw_equation_sum_rad = 0.0;
    Scalar guidance_frg_yaw_equation_residual_rad = 0.0;
    Scalar guidance_frg_yaw_command_limit_rad = 0.0;

    // Autopilot output.
    gnc::StoredVec3 control_moment_body = gnc::StoredVec3::Zero();
    gnc::StoredVec3 control_force_body = gnc::StoredVec3::Zero();
    bool control_saturated = false;
    bool control_has_rcs_request = false;
    int control_rcs_request_count = 0;
    Scalar control_rcs_request_l1 = 0.0;
    int control_diag_kind = 0;
    bool control_has_pid_integrators = false;
    gnc::StoredVec3 control_omega_integrator = gnc::StoredVec3::Zero();
    gnc::StoredVec3 control_attitude_integrator = gnc::StoredVec3::Zero();
    bool control_has_lqr_diagnostics = false;
    int control_lqr_gain_rows = 0;
    int control_lqr_gain_cols = 0;
    Scalar control_lqr_gain_fro_norm = 0.0;
    Scalar control_lqr_cost_trace = 0.0;
    int control_lqr_dare_iterations = 0;
    bool control_has_sliding_diagnostics = false;
    gnc::StoredVec3 control_sliding_surface = gnc::StoredVec3::Zero();
    gnc::StoredVec3 control_unsat_moment_body = gnc::StoredVec3::Zero();
    bool control_has_mpc_diagnostics = false;
    int control_mpc_iterations = 0;
    bool control_mpc_converged = true;
    Scalar control_mpc_primal_residual = 0.0;
    Scalar control_mpc_dual_residual = 0.0;
    Scalar control_mpc_solution_l1 = 0.0;
    bool control_has_hinf_diagnostics = false;
    int control_hinf_controller_order = 0;
    Scalar control_hinf_state_l1 = 0.0;

    // Live gain-schedule trace (J-GNC-GAINTRACE) — the individual feedback
    // gains the active autopilot applied THIS tick (see
    // gnc::AutopilotDiagnostics::active_gains). `control_active_gain_count`
    // says how many of the fixed-capacity slots are meaningful; the labels are
    // resolved from `control_diag_kind` + index on the wire/UI side. Enables
    // the live individual-gain time-history (the classical 12-gain schedule
    // trace) that the aggregate `control_lqr_gain_fro_norm` cannot show.
    bool control_has_active_gains = false;
    int control_active_gain_count = 0;
    std::array<Scalar, gnc::AutopilotDiagnostics::kMaxActiveGains>
        control_active_gains{};

    // Per-fin hinge moment (J-GNC-HINGE) — the aerodynamic torque the actuator
    // fights on each fin THIS tick, read verbatim from the plant's aero truth
    // (`AeroState::hinge_moment_Nm` = ch_delta coefficient × q̄·S_ref·D_body).
    // Rule #108 single-source: the AerodynamicsModel owns the hinge coefficient;
    // the runner never re-derives it. Streams the in-flight actuator-load
    // time-history instead of only the design-time worst-case (max-Q) sizing
    // value. `has_hinge_moment` is true when the aero model has a ch_delta
    // table (so a zero-deflection tick is a genuine zero, not "no data").
    bool has_hinge_moment = false;
    gnc::StoredVec4 hinge_moment_per_fin_Nm = gnc::StoredVec4::Zero();

    // Allocator command.
    gnc::StoredVec4 actuator_fin_cmd = gnc::StoredVec4::Zero();
    Scalar actuator_tvc_gimbal_pitch = 0.0;
    Scalar actuator_tvc_gimbal_yaw = 0.0;
    int actuator_rcs_pulse_count = 0;
    Scalar actuator_rcs_pulse_l1 = 0.0;

    // Simulator response after applying the command.
    gnc::StoredVec4 actual_fin_deflections = gnc::StoredVec4::Zero();
    std::array<bool, 4> fin_pos_saturated{false, false, false, false};
    std::array<bool, 4> fin_rate_saturated{false, false, false, false};
    bool any_saturated = false;
    bool motor_anomaly = false;
    Scalar mach = 0.0;
    Scalar dynamic_pressure = 0.0;
    Scalar alpha = 0.0;
    Scalar beta = 0.0;
    Scalar CA = 0.0;
    Scalar CN = 0.0;
    Scalar CM = 0.0;
    Scalar CM_static = 0.0;
    Scalar CM_damping = 0.0;
    Scalar CM_control = 0.0;
    Scalar CM_reference_transfer = 0.0;
    gnc::StoredVec3 forces_body = gnc::StoredVec3::Zero();
    gnc::StoredVec3 moments_body = gnc::StoredVec3::Zero();
};

// ---------------------------------------------------------------------------
// ClosedLoopRunner
//
// Orchestrates a single simulator + four GNC backends. Each ``step()`` owns
// navigation/scheduling/plant I/O and delegates the shared flight stages:
//
//   1. nav->update(t, sim_snap_as_gnc)  → NavState
//   2..4. FlightExecutive(input/time/phase → Guidance → Autopilot → Allocator)
//        → FlightActuatorFrame
//   5. sim.step(actuator_cmd.fin_deflections) → keep_running
//
// All intermediate POD structs (NavState, GuidanceCmd, ControlCmd,
// ActuatorCmd) live as members so the tick body performs zero heap
// allocations beyond what the backend implementations themselves choose
// to allocate. The runner itself is allocation-free.
//
// @req SR-CTL-TB-001 (deterministic)
// @req SR-CTL-TB-003 (≤ 1 ms per tick budget)
// @req SR-CTL-TB-004 (no allocations on the runner's path)
// ---------------------------------------------------------------------------
class ClosedLoopRunner {
   public:
    // ----------------------------------------------------------------------
    // Constructor.
    //
    // ``rates`` (J-R7.36.7 — Zarchan Ch.1 Gap #5 closure): optional
    // multi-rate scheduling for the GNC chain.  When **not supplied** (legacy
    // mode, default) every GNC stage fires on every tick — bit-exact
    // compatibility with the pre-J-R7.36.7 code path, which all of the
    // pre-existing closed-loop / parity / MCAP-replay tests depend on.
    //
    // When **supplied** the four stages (nav, guidance, autopilot, allocator)
    // fire at the configured rates, all derived from ``sim.config().dt`` via
    // integer strides (see ``RateScheduler``).  Skipped stages reuse their
    // previous output buffers — Zero-Order Hold (ZOH) — so downstream
    // stages always see a valid command.  Tick 0 fires every stage to
    // establish a cold-start command set.
    //
    // Constraints (enforced by ``RateScheduler`` ctor, propagated here):
    //   * each configured rate must be an integer divisor of ``1 / dt``
    //   * each rate must be in ``(0, 1/dt]``
    // Violations throw ``std::invalid_argument`` (or trap when exceptions
    // are disabled on flight builds).
    //
    // @req SR-CTL-TB-001 (deterministic across modes)
    // @req SR-CTL-TB-002 (no Python in the tick body)
    // ----------------------------------------------------------------------
    ClosedLoopRunner(
        Simulator& sim,
        std::shared_ptr<gnc::NavigationBackend> nav,
        std::shared_ptr<gnc::GuidanceLaw> guidance,
        std::shared_ptr<gnc::AutopilotBackend> autopilot,
        std::shared_ptr<gnc::ActuatorAllocator> allocator,
        std::optional<gnc::TargetState> target = std::nullopt,
        std::optional<gnc::NoisyTruthConfig> imu_config = std::nullopt,
        std::optional<RateConfig> rates = std::nullopt,
        // MAJOR-A (Zarchan Ch.3 Fig 3.1) — optional seeker LOS-rate measurement
        // chain. When supplied (and a target is present), proportional
        // navigation consumes a noisy + filtered measured LOS rate instead of
        // the ideal geometric rate computed from truth. Default (nullopt) keeps
        // every legacy run on the bit-exact ideal path (Rule #20 / Rule #14).
        std::optional<sensor_models::SeekerLosConfig> seeker_los = std::nullopt,
        // Stage 3.1 per-phase aiding-sensor mask (Rule #16 runtime reach).
        // When supplied, the runner writes the per-phase {gps,baro,mag}
        // availability onto the SimSnapshot each nav tick so the estimators
        // gate the matching aiding update. Default (nullopt) ⇒ every aiding
        // update runs every phase (bit-exact legacy, Rule #20).
        std::optional<SensorPhaseMask> sensor_phase_mask = std::nullopt,
        // Stage 3.1 opt-in adversarial sensor faults (Rule #12 + Rule #16).
        // When supplied, the runner injects the active faults each tick
        // (gated on sim time). Default (nullopt) / all-disabled ⇒ bit-exact
        // no-fault path (Rule #20).
        std::optional<SensorFaultInjection> faults = std::nullopt,
        // J-ATH.2.2 — speed-hold autothrottle (cruise Mach-hold). When supplied
        // AND the active propulsion source is air-breathing, the runner computes
        // a throttle from the Mach error each tick and feeds sim.set_throttle so
        // the engine holds the commanded cruise speed. Default (nullopt) ⇒ the
        // engine runs at the simulator's default throttle (bit-exact legacy,
        // Rule #20). Applicability (air-breathing only) is enforced here + at the
        // wire (Rule #18).
        std::optional<gnc::AutothrottleConfig> autothrottle = std::nullopt,
        // J-R7.CAL-WIRE-1 — operator-supplied IMU calibration coefficients
        // (delivered to the runner's CalibratedImu wrapper). When supplied AND
        // imu_config is also supplied, every raw IMU sample is corrected by
        //     a_true = M · (a_meas - accel_bias)
        //     g_true = g_meas - gyro_bias
        // before the EKF sees it. Default (nullopt) ⇒ identity calibration
        // (bit-exact baseline — same as runs that hard-coded identity_*(),
        // Rule #20). The Stage-6 workspace projects the matching schema from
        // configuration-bound real-HAL evidence.
        std::optional<CalibrationConfig> imu_calibration = std::nullopt,
        // J-GNC-CTRL-START-DELAY (2026-07-10, Rule #105) — GNC control-start
        // delay t_ctrl (s), the M130 launch-guard equivalent. While
        // sim time < t_ctrl the runner holds guidance+control+allocation
        // UN-fired (no integrator/filter wind-up) and forces the actuators
        // neutral — the single enforcement point covering BOTH the direct-fin
        // and the cascade output paths. Independent of the physical launcher.
        // nullopt / 0 ⇒ control armed from t=0 (bit-exact legacy, Rule #20).
        std::optional<Scalar> control_start_delay_s = std::nullopt,
        // Physical target-success sphere radius (m). nullopt / <= 0 disables
        // target termination and preserves the legacy run-to-ground/duration
        // behavior. A finite positive radius requires a finite NED target and
        // stops at the first swept-segment entry (not a sampled-point guess).
        std::optional<Scalar> intercept_radius_m = std::nullopt,
        // Design-only ideal feasibility rollout (non-prescribed). Guidance
        // runs on truth state; autopilot, allocator, sensors and actuator
        // commands are bypassed. The physical plant retains propulsion/mass/
        // atmosphere/gravity/axial aero while exactly realizing an explicit
        // guidance attitude/normal-acceleration command. A no-command law is
        // rejected rather than reported as a successful rollout.
        bool ideal_guidance_tracking = false);

    ~ClosedLoopRunner();

    // Single tick. Returns ``true`` if the simulator should keep running.
    // Updates ``tick_count`` and ``last_tick_us`` as a side effect.
    bool step();

    // Loop ``step()`` until termination (ground impact / duration / etc.).
    // No Python callback — the caller hands the runner the four backends and
    // the runner drives the loop entirely in C++.
    void run();

    // Cooperative host/design cancellation, sampled at outer-tick boundaries.
    // Returns false on cancellation and true on ordinary physical termination.
    bool run_interruptible(const RunCancellationToken& cancellation);

    // Response shaping only. Disabling retained trace rows must not change any
    // GNC, target/CPA, actuator, or plant computation.
    void set_trace_enabled(bool enabled) noexcept { trace_enabled_ = enabled; }
    bool trace_enabled() const noexcept { return trace_enabled_; }

    // Reset internal counters (NOT the simulator's state — caller controls
    // that via ``sim.initialize(...)``). Useful when re-using the runner
    // across multiple scenarios in unit tests.
    void reset_counters() noexcept;

    // Diagnostics ----------------------------------------------------------
    int tick_count() const noexcept { return tick_; }
    double last_tick_us() const noexcept { return last_tick_us_; }
    bool sat_flag() const noexcept { return sat_; }
    bool uses_simulated_imu() const noexcept { return static_cast<bool>(sim_imu_); }
    // True when a seeker LOS-rate measurement chain is driving guidance
    // (MAJOR-A realistic homing loop) rather than the ideal geometric LOS.
    bool uses_seeker_los() const noexcept { return static_cast<bool>(seeker_los_); }

    // True when ≥ 1 opt-in sensor fault (Rule #12) is configured. Telemetry +
    // test evidence that the fault path is active (Rule #16 runtime reach).
    bool uses_sensor_faults() const noexcept {
        return faults_.has_value() && faults_->any_enabled();
    }

    // True when the Zarchan Ch.7 three-state target-maneuver estimator is
    // driving APN/OPN's augmentation term (J-R7.CH7.5) rather than the truth
    // target acceleration.
    bool uses_target_maneuver_estimator() const noexcept {
        return static_cast<bool>(target_maneuver_est_);
    }

    // J-R7.CH7.4 — seeker sample-rate decoupling diagnostics (Zarchan Ch.7).
    // ``seeker_stride`` is the integer Ts/H ratio (0 ⇒ legacy every-tick);
    // ``seeker_sample_interval_s`` is the realized fixed Ts the filter runs at
    // (0 ⇒ the integration step); ``seeker_fires`` counts how many LOS samples
    // were actually taken over the run (proves the seeker samples every stride
    // ticks, not every tick — Rule #16 runtime-reach evidence).
    int seeker_stride() const noexcept { return seeker_stride_; }
    Scalar seeker_sample_interval_s() const noexcept {
        return seeker_sample_interval_s_;
    }
    // J-R7.CH8.1 — true when the seeker has FOV/range acquisition gates. With it
    // active, seeker_fires() counts ACQUIRED samples (the measure block is
    // gated), so seeker_fires() == 0 ⇒ the seeker never saw the target.
    bool seeker_gating_active() const noexcept { return seeker_gating_active_; }
    int seeker_fires() const noexcept { return seeker_fires_; }

    // Multi-rate scheduling diagnostics (J-R7.36.7). All ``false`` / ``true``
    // semantics match the single-rate legacy mode when no ``rates`` was
    // supplied to the constructor.
    bool multi_rate_enabled() const noexcept {
        return static_cast<bool>(rates_);
    }
    const RateScheduler* rate_scheduler() const noexcept {
        return rates_.get();
    }
    // Effective contract consumed by the shared executive. This is the same
    // configuration surface exposed by FlightLoopState on firmware, allowing
    // tests and telemetry adapters to compare authored rates with runtime
    // truth instead of reconstructing them independently.
    const gnc::FlightExecutiveConfig& flight_executive_config()
        const noexcept {
        return flight_executive_->config();
    }

    // Per-stage fire counters — useful for parity tests + telemetry to
    // confirm the scheduler is honoring the requested rates over a run.
    int nav_fires() const noexcept { return nav_fires_; }
    int guidance_fires() const noexcept { return guidance_fires_; }
    int control_fires() const noexcept { return control_fires_; }
    int allocation_fires() const noexcept { return allocation_fires_; }
    int wcet_affected_ticks() const noexcept { return wcet_affected_ticks_; }
    int wcet_skip_ticks() const noexcept { return wcet_skip_ticks_; }
    Scalar wcet_nav_time_offset_s() const noexcept {
        return wcet_nav_time_offset_s_;
    }
    std::uint64_t imu_saturate_window_samples() const noexcept;
    std::uint64_t imu_saturate_clipped_samples() const noexcept;
    std::uint64_t imu_saturate_clipped_components() const noexcept;
    Scalar imu_saturate_max_clip_delta() const noexcept;
    std::uint64_t imu_bias_walk_window_samples() const noexcept;
    std::uint64_t imu_bias_walk_changed_samples() const noexcept;
    Scalar imu_bias_walk_max_abs_offset() const noexcept;
    std::uint64_t gps_dropout_window_ticks() const noexcept {
        return gps_dropout_window_ticks_;
    }
    std::uint64_t gps_dropout_changed_ticks() const noexcept {
        return gps_dropout_changed_ticks_;
    }
    std::uint64_t gps_dropout_consumed_nav_updates() const noexcept {
        return gps_dropout_consumed_nav_updates_;
    }

    // Read-only views of the most recent intermediate commands. Useful for
    // telemetry mirroring + parity tests that assert against the chain at
    // every tick without re-running the GNC stages.
    const gnc::NavState& last_nav() const noexcept { return nav_buf_; }
    const gnc::GuidanceCmd& last_guidance_cmd() const noexcept { return guid_buf_; }
    const gnc::ControlCmd& last_control_cmd() const noexcept { return ctrl_buf_; }
    const gnc::ActuatorCmd& last_actuator_cmd() const noexcept { return act_buf_; }
    const std::vector<GncTraceSample>& trace() const noexcept { return trace_; }
    [[nodiscard]] bool navigation_failed() const noexcept {
        return navigation_failed_;
    }
    [[nodiscard]] gnc::NavigationFailureReason navigation_failure_reason() const noexcept {
        return navigation_failure_reason_;
    }

    // ----- J-ATM-UNIFY.2/.6 — air-data fill (default ON since Phase 6) ----
    // When true, after every nav update the runner stamps
    // ``sim_.air_data_flight_estimate()`` into ``nav_buf_.air_data`` so every
    // downstream consumer (`derive_scheduler_air_data`: scheduled gains,
    // fin allocator q̄, autothrottle Mach) reads the SAME atmosphere the
    // physics integrates against (Rule #108 single source). **Default true**
    // (J-ATM-UNIFY.6, 2026-07-14 — flipped atomically with the guided-golden
    // re-freeze). `set_fill_air_data(false)` opts back into the legacy
    // exp()/ISA fallback path (bit-exact pre-unification behaviour, Rule #20)
    // — used by fallback-parity fixtures and available for HIL rehearsals.
    void set_fill_air_data(bool enabled) noexcept { fill_air_data_ = enabled; }
    [[nodiscard]] bool fill_air_data() const noexcept { return fill_air_data_; }

    // Closest-point-of-approach miss for this engagement (Zarchan Ch.2/Ch.3).
    // ``has_target == false`` on open-loop / no-target runs — the caller MUST
    // treat the miss as unavailable in that case (Rule #36 provenance).
    // @req SR-CTL-TB-MISS-001
    const EngagementMiss& engagement_miss() const noexcept { return miss_; }

    // Configure/disable target-success termination after construction (useful
    // for pybind callers that keep the legacy constructor signature). NaN/Inf,
    // an out-of-envelope positive radius, or a positive radius without a valid
    // NED target fails loudly; <= 0 explicitly disables the feature.
    void set_intercept_radius_m(Scalar intercept_radius_m);
    void clear_intercept_radius() noexcept { intercept_radius_m_ = Scalar{0}; }
    Scalar intercept_radius_m() const noexcept { return intercept_radius_m_; }
    ClosedLoopTerminationReason termination_reason() const noexcept {
        return termination_reason_;
    }
    bool terminated_on_target_intercept() const noexcept {
        return termination_reason_ ==
               ClosedLoopTerminationReason::TargetIntercept;
    }

   private:
    // Update the running CPA tracker from the current tick's truth geometry.
    // Deterministic (Rule #20): pure function of sim truth + target, no RNG,
    // no wall clock, no allocation (Rule #26). No-op when no target supplied.
    void update_cpa_(const gnc::SimSnapshot& gnc_snap) noexcept;
    void maybe_record_trace_(bool nav_fired,
                             bool guidance_fired,
                             bool control_fired,
                             bool allocation_fired,
                             bool keep_running,
                             double tick_us);

    Simulator& sim_;
    std::shared_ptr<gnc::NavigationBackend> nav_;
    std::shared_ptr<gnc::GuidanceLaw> guidance_;
    std::shared_ptr<gnc::AutopilotBackend> autopilot_;
    std::shared_ptr<gnc::ActuatorAllocator> allocator_;
    std::optional<gnc::FlightExecutive> flight_executive_;
    std::optional<gnc::TargetState> target_;

    // Stage 3.1 per-phase aiding-sensor mask (Rule #16). nullopt ⇒ no gating
    // (every aiding update runs every phase — bit-exact legacy, Rule #20).
    std::optional<SensorPhaseMask> sensor_phase_mask_;

    // Stage 3.1 opt-in sensor faults (Rule #12). nullopt / all-disabled ⇒ the
    // no-fault path (bit-exact legacy, Rule #20). gps-dropout latch tracks
    // whether the dropout window is currently suppressing GPS (telemetry).
    std::optional<SensorFaultInjection> faults_;

    // J-ATH.2.2 — speed-hold autothrottle. nullopt ⇒ no speed-hold (engine at
    // the simulator default throttle, bit-exact legacy). Active only when the
    // propulsion source is air-breathing (Rule #18).
    std::optional<gnc::Autothrottle> autothrottle_;

    // J-R7.CAL-WIRE-1 — operator-supplied IMU calibration coefficients
    // applied via CalibratedImu (nullopt ⇒ identity, bit-exact legacy).
    std::optional<CalibrationConfig> imu_calibration_;

    // J-GNC-CTRL-START-DELAY (Rule #105) — control-start delay t_ctrl (s).
    // Resolved from the optional ctor arg (nullopt ⇒ 0, finite, floored at 0).
    // While sim time < this, the tick keeps guidance/control/allocation
    // un-fired and drives neutral fins. 0 ⇒ control armed from t=0 (Rule #20).
    Scalar control_start_delay_s_ = Scalar{0};
    bool ideal_guidance_tracking_ = false;

    std::mt19937_64 imu_rng_;
    std::unique_ptr<sensor_models::SimulatedImu> sim_imu_;
    std::unique_ptr<calibration::CalibratedImu> calibrated_imu_;

    // MAJOR-A — seeker LOS-rate measurement chain (optional). Its RNG is owned
    // here and kept independent of imu_rng_ so attaching the seeker leaves the
    // IMU noise sequence bit-identical (Rule #20). last_seeker_t_s_ holds the
    // previous sample time so the legacy (every-tick) path's elapsed dt is
    // correct under multi-rate guidance scheduling.
    std::mt19937_64 seeker_rng_;
    std::unique_ptr<sensor_models::SeekerLosModel> seeker_los_;
    Scalar last_seeker_t_s_ = 0.0;
    bool has_seeker_sample_ = false;

    // J-R7.CH7.4 (Zarchan Ch.7) — seeker sample-rate decoupling. The seeker has
    // its OWN fixed sample interval Ts, distinct from the integration step H
    // (= sim_.config().dt). When seeker_stride_ > 0 the seeker samples once
    // every seeker_stride_ ticks (Ts = seeker_stride_·H, an integer multiple as
    // Zarchan requires) and the two-state filter is driven with the fixed
    // seeker_sample_interval_s_; between samples the measured rate is held (ZOH)
    // in nav_buf_. seeker_stride_ == 0 ⇒ legacy "sample every guidance tick"
    // (Ts = H, bit-exact). Computed + validated once in the ctor.
    Scalar seeker_sample_interval_s_ = 0.0;  // realized Ts (s); 0 ⇒ every-tick
    int seeker_stride_ = 0;                   // round(Ts/H); 0 ⇒ every-tick
    int seeker_fires_ = 0;                    // # seeker samples taken (telemetry)

    // Zero-Order Hold of the most recent measured LOS rate. ``nav_->update()``
    // returns a fresh NavState every nav tick (it does not carry the seeker
    // measurement), so on a tick where the seeker does NOT sample (stride mode,
    // between Ts boundaries) the held value is re-stamped onto nav_buf_ — the
    // cardinal sampled-data property (the command sees the last sample held
    // until the next one). Set the first time the seeker fires; never cleared
    // mid-run (a real seeker keeps reporting its last track).
    gnc::StoredVec3 held_los_rate_meas_ned_ = gnc::StoredVec3::Zero();
    bool held_has_los_rate_meas_ = false;
    // J-R7.CH8.1 — true when the attached seeker has FOV/range acquisition gates
    // (cfg.gates_active()). Stamped into NavState::seeker_gated each tick so
    // guidance coasts (not ideal-truth fallback) when the seeker has no lock.
    // seeker_fires_ already counts ACQUIRED samples (the measure block is gated),
    // so seeker_fires() == 0 with a gating seeker ⇒ it never saw the target.
    bool seeker_gating_active_ = false;

    // J-SEEKER-ACTIVATION — seeker uncage policy. The seeker stays caged (no
    // measurement, even when geometrically acquired) until `seeker_armed_`
    // latches true the first tick the activation guard fires (one-way — a
    // seeker doesn't re-cage). Immediate (ordinal 0) arms at ctor (LOBL, the
    // default ⇒ legacy always-armed, bit-exact Rule #20); a conditional guard
    // gives LOAL. Evaluated via the shared gnc::evaluate_guard with slant
    // range-to-target supplied (so range_to_go_below — uncage at range R — is
    // active for the seeker). seeker_t_ignition_ is the TimeSinceIgnition ref.
    bool seeker_armed_ = false;
    int seeker_activation_guard_ = 0;  // gnc::GuidanceGuard ordinal (0 = Immediate)
    Scalar seeker_activation_value_ = std::numeric_limits<Scalar>::quiet_NaN();
    std::optional<Scalar> seeker_t_ignition_;

    // J-R7.CH7.5 (Zarchan Ch.7 Listing 7.4) — opt-in three-state target-maneuver
    // estimator. When attached, the runner forms the relative-position pseudo-
    // measurement (range × the seeker's measured LOS unit), feeds it + the known
    // missile acceleration (the previous guidance command) to the estimator on
    // the seeker's sample clock, and ZOH-stamps the estimated target accel into
    // nav_buf_ so APN/OPN consume the estimate instead of truth. Null ⇒ APN uses
    // the supplied (truth in sim) target accel — the deterministic default.
    std::unique_ptr<gnc::TargetManeuverEstimator<Vector3>> target_maneuver_est_;
    gnc::StoredVec3 held_target_accel_est_ned_ = gnc::StoredVec3::Zero();
    bool held_has_target_accel_est_ = false;

    // Pre-allocated buffers — reused across ticks so the runner's path is
    // allocation-free per SR-CTL-TB-004.  When multi-rate scheduling is
    // enabled and a stage skips a tick, its buffer retains the previous
    // value (Zero-Order Hold) — downstream stages always read a valid
    // command.
    gnc::NavState nav_buf_;
    // One-tick sampled-data history shared by every guidance/control backend.
    // It is updated from the same scheduler-air-data choke point stamped into
    // NavState and cleared with the runner counters between engagements.
    Scalar previous_scheduler_q_dynamic_pa_ = Scalar{0};
    bool has_previous_scheduler_q_dynamic_pa_ = false;
    gnc::FlightOutputFrame flight_output_;
    // Compatibility names for the existing simulator/trace code. They alias
    // the shared executive's one held output frame; no duplicate state/copy is
    // maintained at the adapter boundary.
    gnc::FlightGuidanceFrame& guidance_frame_ = flight_output_.guidance;
    gnc::GuidanceCmd& guid_buf_ = flight_output_.guidance.command;
    gnc::GuidanceOutputDomain selected_control_guidance_domain_ =
        gnc::GuidanceOutputDomain::Dynamic;
    gnc::GuidanceOutputDomain selected_oracle_realization_domain_ =
        gnc::GuidanceOutputDomain::Dynamic;
    gnc::ControlCmd& ctrl_buf_ = flight_output_.control;
    gnc::ActuatorCmd& act_buf_ = flight_output_.actuator.command;
    std::vector<GncTraceSample> trace_;
    bool trace_enabled_ = true;
    Scalar last_trace_t_ = static_cast<Scalar>(-1e9);
    bool navigation_failed_ = false;
    gnc::NavigationFailureReason navigation_failure_reason_ =
        gnc::NavigationFailureReason::None;

    // J-ATM-UNIFY.2/.6 — see `set_fill_air_data`. Default ON since Phase 6
    // (2026-07-14): the controllers schedule from the physics atmosphere
    // table. `false` restores the legacy exp()/ISA fallback bit-exactly
    // (Rule #20) for fallback-parity fixtures + HIL rehearsals.
    bool fill_air_data_ = true;

    // J-R7.RCS-ALLOC-FIX (2026-06-02) — pre-allocated buffer for the
    // per-tick RCS thruster firing command forwarded to ``Simulator::
    // set_rcs_command``. Pre-fix the tick body constructed a fresh
    // ``std::vector<bool> pulses(n, false)`` every iteration (a Rule #26
    // F22 violation: heap touch ⇒ fragmentation ⇒ tick #1 = 0.8 ms,
    // tick #N>>1 = unbounded). Re-uses the same storage for the lifetime
    // of the runner; the first tick after RCS attach grows the vector to
    // ``sim_.rcs_model()->n_thrusters()``, every subsequent tick just
    // overwrites the bits in place (zero heap touch). The dual ``size()``
    // guard in the tick body (size mismatch ⇒ ``assign``, size match ⇒
    // bit overwrite) handles the rare hot-swap case where the operator
    // attaches a different RCS model mid-run (currently impossible — the
    // model attaches once before the first tick — but the guard keeps
    // the code correct even if the lifecycle ever widens).
    //
    // @req SR-RCS-WIRE-001 SR-RES-001 (Rule #26 / F22)
    std::vector<bool> rcs_pulses_buf_;

    // J-R7.36.7 — optional multi-rate scheduler.  Held by ``unique_ptr`` so
    // the legacy single-rate mode pays zero memory cost (just a null check
    // per stage at tick time).
    std::unique_ptr<RateScheduler> rates_;
    int nav_fires_ = 0;
    int guidance_fires_ = 0;
    int control_fires_ = 0;
    int allocation_fires_ = 0;
    int wcet_affected_ticks_ = 0;
    int wcet_skip_ticks_ = 0;
    Scalar wcet_nav_time_offset_s_ = 0.0;
    std::uint64_t gps_dropout_window_ticks_ = 0;
    std::uint64_t gps_dropout_changed_ticks_ = 0;
    std::uint64_t gps_dropout_consumed_nav_updates_ = 0;

    int tick_ = 0;
    double last_tick_us_ = 0.0;
    bool sat_ = false;

    // CPA tracking state. ``was_closing_`` is a monotone false→true latch so a
    // CPA window before the engagement ever begins closing (pure acquisition)
    // is not mistaken for an intercept — mirrors gnc::ClosurePhase.
    EngagementMiss miss_;
    bool was_closing_ = false;

    // MAJOR-C — previous-tick relative geometry, kept so a curved / fast-crossing
    // CPA the single-tick linear capture misses can be recovered by the cubic
    // Hermite bracket (cpa_bracket.hpp) between the two samples that straddle the
    // closing→receding transition. Stored DontAlign (no heap-alignment burden).
    gnc::StoredVec3 prev_rel_pos_m_ = gnc::StoredVec3::Zero();
    gnc::StoredVec3 prev_rel_vel_m_s_ = gnc::StoredVec3::Zero();
    Scalar prev_rdotv_ = Scalar{0};
    bool has_prev_cpa_sample_ = false;
    // Diagnostic: true when the captured CPA came from the bracket fallback
    // rather than the single-tick linear path (telemetry + test coverage).
    bool cpa_from_bracket_ = false;

    // Optional physical intercept termination. Zero is the explicit disabled
    // sentinel (legacy path). The radius is constructor/setter validated.
    Scalar intercept_radius_m_ = Scalar{0};
    ClosedLoopTerminationReason termination_reason_ =
        ClosedLoopTerminationReason::None;

   public:
    // Whether the captured CPA was resolved by the cubic-Hermite bracket
    // fallback (curved / fast-crossing miss the linear single-tick path could
    // not catch). False when no intercept or when the linear path captured.
    bool cpa_from_bracket() const noexcept { return cpa_from_bracket_; }
};

}  // namespace jihad::sim
