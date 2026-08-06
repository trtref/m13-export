/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/closed_loop_runner.cpp — Closed-loop GNC tick orchestrator.
//
// CATEGORY: design_only

#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/calibration/calibrated_imu.hpp"
#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/sim/cpa_bracket.hpp"
#include "jihad/sim/sensor_models/simulated_imu.hpp"

#include <chrono>
#include <cmath>
#include <stdexcept>
#include <string>

namespace jihad::sim {

namespace {

// CPA-geometry guards (Rule #25 named constants + Rule #32 envelope).
// kRangeFloorM: below this the 1/range closing-velocity normaliser is
//   numerically meaningless (sub-micron contact) → closing velocity is taken
//   as non-closing rather than dividing by ~0.
constexpr Scalar kRangeFloorM = static_cast<Scalar>(1e-6);
// kRelSpeedSqFloorM2S2: |V_rel|² floor before the t_cpa division. A target
//   and missile with ~identical velocity have no defined closest-approach time
//   over the step; reject rather than divide by ~0.
constexpr Scalar kRelSpeedSqFloorM2S2 = static_cast<Scalar>(1e-12);
// kDtMaxS: integration-step upper envelope (mirrors SimConfig / Rule #32
//   PHYSICAL_ENVELOPE dt bound). The CPA window test is meaningless if dt
//   ever escaped this bound.
constexpr Scalar kDtMaxS = static_cast<Scalar>(0.1);

// A target success radius larger than 1000 km cannot represent a physical
// terminal intercept envelope in this launch-referenced tactical runner. Keep
// the bound deliberately generous (real fuzing/hit radii are orders smaller)
// while rejecting unit mistakes such as kilometres supplied as metres.
constexpr Scalar kInterceptRadiusMaxM = static_cast<Scalar>(1'000'000.0);
constexpr Scalar kTargetManeuverFrequencyMaxRadS = static_cast<Scalar>(10.0);

// Before rail departure the velocity vector is not a valid attitude reference:
// ignition delay lets gravity create a small downward velocity even though the
// authored launch attitude points upward.  Reusing the common 5 m/s guidance
// airspeed floor prevents that transient from flipping an ideal-reference
// vehicle toward the ground.  The positive-forward-speed guard also prevents
// a post-stall/reversing trajectory from commanding an instantaneous 180°
// attitude discontinuity.
constexpr Scalar kIdealTrackingVelocityAlignMinSpeedMps =
    static_cast<Scalar>(5.0);

sensor_models::ImuConfig to_imu_config(const gnc::NoisyTruthConfig &cfg) {
    sensor_models::ImuConfig out;
    out.sig_accel_bias_x = cfg.sig_accel_bias_x;
    out.sig_accel_bias_y = cfg.sig_accel_bias_y;
    out.sig_accel_bias_z = cfg.sig_accel_bias_z;
    out.sig_gyro_bias_x = cfg.sig_gyro_bias_x;
    out.sig_gyro_bias_y = cfg.sig_gyro_bias_y;
    out.sig_gyro_bias_z = cfg.sig_gyro_bias_z;
    out.sig_accel_noise = cfg.sig_accel_noise;
    out.sig_gyro_noise = cfg.sig_gyro_noise;

    out.accel_scale_factor_x = cfg.accel_scale_factor_x;
    out.accel_scale_factor_y = cfg.accel_scale_factor_y;
    out.accel_scale_factor_z = cfg.accel_scale_factor_z;
    out.gyro_scale_factor_x = cfg.gyro_scale_factor_x;
    out.gyro_scale_factor_y = cfg.gyro_scale_factor_y;
    out.gyro_scale_factor_z = cfg.gyro_scale_factor_z;

    out.accel_nonortho_xy = cfg.accel_nonortho_xy;
    out.accel_nonortho_xz = cfg.accel_nonortho_xz;
    out.accel_nonortho_yz = cfg.accel_nonortho_yz;
    out.gyro_nonortho_xy = cfg.gyro_nonortho_xy;
    out.gyro_nonortho_xz = cfg.gyro_nonortho_xz;
    out.gyro_nonortho_yz = cfg.gyro_nonortho_yz;

    out.gyro_g_sens_x = cfg.gyro_g_sens_x;
    out.gyro_g_sens_y = cfg.gyro_g_sens_y;
    out.gyro_g_sens_z = cfg.gyro_g_sens_z;

    out.accel_bias_drift_per_c = cfg.accel_bias_drift_per_c;
    out.gyro_bias_drift_per_c = cfg.gyro_bias_drift_per_c;
    out.gyro_bias_rw_density = cfg.gyro_bias_rw_density;
    out.accel_bias_rw_density = cfg.accel_bias_rw_density;
    out.bandwidth_hz = cfg.imu_bandwidth_hz;
    out.update_rate_hz = cfg.imu_update_hz;
    out.accel_limit_m_s2 = cfg.imu_accel_limit_m_s2;
    out.gyro_limit_rad_s = cfg.imu_gyro_limit_rad_s;
    // J-FAULT.1.5 — forward the IMU bias-walk fault so the SimulatedImu's
    // ImuModel builds the bias-walk injector at construction. The injector
    // is time-gated internally (active when t >= t_start_s), so no per-tick
    // setter is needed. Default std::nullopt ⇒ identity (Rule #20).
    out.imu_bias_walk_fault = cfg.imu_bias_walk_fault;
    return out;
}

Vector3 truth_accel_body(const gnc::SimSnapshot &snap) {
    return snap.has_accel_body ? Vector3(snap.accel_body) : Vector3(0.0, 0.0, -9.80665);
}

hal::Timestamp sim_time_us(Scalar t_s) {
    return static_cast<hal::Timestamp>(t_s * Scalar{1000000.0});
}

Scalar imu_temperature_c(const SimSnapshot &snap) { return snap.temperature - Scalar{273.15}; }

// Inject a heading anomaly into a body→NED quaternion (Hamilton, w=q[0]) by
// premultiplying a yaw rotation about the NED-Down axis. The synthesised
// magnetometer (navigation.cpp) reads the earth field through this quaternion,
// so the bias surfaces as a heading error in the mag aiding update only — the
// IMU (gyro/accel) reads angular_velocity/accel, not the quaternion, and the
// CPA tracker reads position/velocity, so no other consumer is perturbed.
// Returns a normalised quaternion (Rule #12: a zero-norm result falls back to
// the input rather than emitting NaN).
gnc::StoredVec4 apply_heading_bias(const gnc::StoredVec4 &q, Scalar deg) {
    const Scalar rad = deg * static_cast<Scalar>(0.017453292519943295);
    const Scalar cw = std::cos(rad * Scalar{0.5});
    const Scalar sw = std::sin(rad * Scalar{0.5});
    const Scalar qw = q[0], qx = q[1], qy = q[2], qz = q[3];
    // (cw,0,0,sw) ⊗ (qw,qx,qy,qz)
    Scalar w = cw * qw - sw * qz;
    Scalar x = cw * qx - sw * qy;
    Scalar y = cw * qy + sw * qx;
    Scalar z = cw * qz + sw * qw;
    const Scalar n = std::sqrt(w * w + x * x + y * y + z * z);
    if (!(std::isfinite(n)) || n <= Scalar{0})
        return q;
    const Scalar inv = Scalar{1} / n;
    return gnc::StoredVec4(w * inv, x * inv, y * inv, z * inv);
}

} // namespace

ClosedLoopRunner::ClosedLoopRunner(
    Simulator &sim, std::shared_ptr<gnc::NavigationBackend> nav,
    std::shared_ptr<gnc::GuidanceLaw> guidance, std::shared_ptr<gnc::AutopilotBackend> autopilot,
    std::shared_ptr<gnc::ActuatorAllocator> allocator, std::optional<gnc::TargetState> target,
    std::optional<gnc::NoisyTruthConfig> imu_config, std::optional<RateConfig> rates,
    std::optional<sensor_models::SeekerLosConfig> seeker_los,
    std::optional<SensorPhaseMask> sensor_phase_mask, std::optional<SensorFaultInjection> faults,
    std::optional<gnc::AutothrottleConfig> autothrottle,
    std::optional<CalibrationConfig> imu_calibration, std::optional<Scalar> control_start_delay_s,
    std::optional<Scalar> intercept_radius_m, bool ideal_guidance_tracking)
    : sim_(sim), nav_(std::move(nav)), guidance_(std::move(guidance)),
      autopilot_(std::move(autopilot)), allocator_(std::move(allocator)),
      target_(std::move(target)), sensor_phase_mask_(std::move(sensor_phase_mask)),
      faults_(std::move(faults)), imu_calibration_(std::move(imu_calibration)),
      control_start_delay_s_((control_start_delay_s.has_value() &&
                              std::isfinite(*control_start_delay_s) && *control_start_delay_s > 0.0)
                                 ? *control_start_delay_s
                                 : Scalar{0}),
      ideal_guidance_tracking_(ideal_guidance_tracking) {
    if (!nav_) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: navigation backend cannot be null"));
    }
    if (!guidance_) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: guidance backend cannot be null"));
    }
    if (!autopilot_) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: autopilot backend cannot be null"));
    }
    if (!allocator_) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: allocator backend cannot be null"));
    }
    if (ideal_guidance_tracking_ &&
        (imu_config.has_value() || seeker_los.has_value() ||
         sensor_phase_mask_.has_value() || faults_.has_value() ||
         autothrottle.has_value() || imu_calibration_.has_value() ||
         control_start_delay_s_ > Scalar{0})) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosedLoopRunner: ideal guidance tracking forbids feedback, sensor, seeker, fault, and control-delay inputs"));
    }
    // Validate the optional terminal contract before reserving buffers,
    // constructing sensor models, or wiring an IMU pointer into caller-owned
    // navigation. A throwing constructor must leave external backends untouched.
    if (intercept_radius_m.has_value()) {
        set_intercept_radius_m(*intercept_radius_m);
    }
    if (sim_.config().log_history) {
        const Scalar dt_for_reserve = sim_.config().history_min_dt > Scalar{0}
                                          ? sim_.config().history_min_dt
                                          : sim_.config().dt;
        if (dt_for_reserve > Scalar{0} && sim_.config().duration > Scalar{0}) {
            trace_.reserve(static_cast<std::size_t>(sim_.config().duration / dt_for_reserve) + 2u);
        }
    }

    if (imu_config.has_value()) {
        const uint64_t seed = imu_config->seed.value_or(0x4A524732303032ULL);
        imu_rng_.seed(seed);
        const double imu_rate_hz =
            imu_config->imu_update_hz > Scalar{0.0}
                ? imu_config->imu_update_hz
                : 1.0 / sim_.config().dt;
        sim_imu_ = std::make_unique<sensor_models::SimulatedImu>(
            to_imu_config(*imu_config), imu_rng_, imu_rate_hz);

        // J-R7.CAL-WIRE-1 — populate the CalibratedImu from operator-supplied
        // coefficients when available, fall back to identity otherwise
        // (bit-exact with every pre-J-R7.CAL-WIRE-1 run — Rule #20).
        calibration::AccelCalibration accel_cal = calibration::CalibratedImu::identity_accel();
        calibration::GyroBiasModel gyro_cal = calibration::CalibratedImu::identity_gyro();
        if (imu_calibration_.has_value()) {
            accel_cal.bias = imu_calibration_->accel_bias;
            accel_cal.M = imu_calibration_->accel_M;
            // GyroBiasModel uses per-axis quadratic T-comp polynomials:
            // b_axis(T) = c0 + c1·T + c2·T². For a constant bias, only c0
            // is set (c1 = c2 = 0). T-comp wiring is a follow-up
            // (MOCK_DEBT::gyro-tcomp-wire-pending).
            gyro_cal.x.c0 = imu_calibration_->gyro_bias(0);
            gyro_cal.y.c0 = imu_calibration_->gyro_bias(1);
            gyro_cal.z.c0 = imu_calibration_->gyro_bias(2);
        }
        calibrated_imu_ =
            std::make_unique<calibration::CalibratedImu>(*sim_imu_, accel_cal, gyro_cal);
        const auto status = calibrated_imu_->init();
        if (status != hal::HalStatus::OK) {
            JIHAD_THROW_OR_TRAP(
                std::runtime_error("ClosedLoopRunner: simulated IMU failed to initialize"));
        }
        nav_->set_imu(calibrated_imu_.get());
    }

    // J-ATH.2.2 — build the speed-hold autothrottle IFF the caller opted in.
    // Construction validates the throttle band + gains (Rule #13 fail-loud).
    // It is only ACTIVATED in step() when the propulsion source is air-breathing
    // (Rule #18); building it for a rocket here is harmless (never engaged).
    if (autothrottle.has_value()) {
        autothrottle_.emplace(*autothrottle);
    }

    // J-R7.36.7 (Zarchan Ch.1 Gap #5 closure): build the multi-rate
    // scheduler IFF the caller supplied a ``RateConfig``.  The scheduler
    // ctor validates that every rate is an integer divisor of ``1 / dt``
    // (so the schedule is bit-deterministic across builds — Rule #20).
    // Skipping this branch keeps the runner in legacy single-rate mode
    // for bit-exact backward compatibility with the ~25 pre-existing
    // closed-loop tests + 91 MCAP replay fixtures.
    if (rates.has_value()) {
        rates_ = std::make_unique<RateScheduler>(*rates, sim_.config().dt);
    }

    const Scalar tick_rate_hz = Scalar{1} / sim_.config().dt;
    const RateConfig effective_rates =
        rates_ ? rates_->config()
               : RateConfig{tick_rate_hz, tick_rate_hz, tick_rate_hz,
                            tick_rate_hz};
    gnc::FlightExecutiveConfig executive_config =
        gnc::make_flight_executive_config_from_rates(
            effective_rates.nav_rate_hz, effective_rates.guidance_rate_hz,
            effective_rates.control_rate_hz,
            effective_rates.allocation_rate_hz);
    executive_config.control_not_before_s = control_start_delay_s_;
    executive_config.gate_guidance_until_control_authorized = true;
    if (!gnc::flight_executive_config_is_valid(executive_config)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosedLoopRunner: invalid shared flight executive configuration"));
    }
    flight_executive_.emplace(
        *guidance_, *autopilot_, *allocator_, executive_config);

    // MAJOR-A (Zarchan Ch.3 Fig 3.1) — build the seeker LOS-rate chain IFF the
    // caller opted in. The RNG is seeded independently of imu_rng_ so the IMU
    // noise sequence stays bit-identical whether or not the seeker is attached
    // (Rule #20). Skipping this branch leaves seeker_los_ null ⇒ guidance keeps
    // the ideal geometric LOS path (bit-exact legacy behaviour).
    if (seeker_los.has_value()) {
        const uint64_t seed = seeker_los->seed.value_or(0x53454B4C4F53ULL); // "SEKLOS"
        seeker_rng_.seed(seed);
        seeker_los_ = std::make_unique<sensor_models::SeekerLosModel>(*seeker_los, seeker_rng_);
        // J-R7.CH8.1 — remember whether this seeker can FAIL to acquire (FOV /
        // range gates). When it can, guidance must coast on a lost lock rather
        // than fall back to the ideal truth LOS (NavState::seeker_gated).
        seeker_gating_active_ = seeker_los->gates_active();

        // J-SEEKER-ACTIVATION — capture the uncage policy. Immediate (ordinal 0)
        // ⇒ armed from launch (LOBL, the default ⇒ legacy always-armed, bit-
        // exact); a conditional guard keeps the seeker caged until it fires
        // (LOAL). Latch starts armed only for Immediate.
        seeker_activation_guard_ = seeker_los->activation_guard;
        seeker_activation_value_ = seeker_los->activation_guard_value;
        seeker_armed_ =
            (seeker_activation_guard_ == static_cast<int>(gnc::GuidanceGuard::Immediate));

        // J-R7.CH7.4 (Zarchan Ch.7) — decouple the seeker sample interval Ts
        // from the integration step H. Zarchan ("Listing 7.1"): the dynamics
        // integrate every H while the filter updates every Ts, and "the ratio
        // Ts/H must be a large integer." So a positive Ts MUST be a positive
        // integer multiple of H — enforce it here (we own H = sim_.config().dt),
        // fail loud at the gate (Rule #13), never a silent clamp. Ts == 0 is the
        // legacy "sample every guidance tick" sentinel (Ts = H, bit-exact).
        const Scalar Ts = seeker_los->sample_interval_s;
        if (Ts > Scalar{0}) {
            const Scalar H = sim_.config().dt;
            JIHAD_ASSERT(std::isfinite(H) && H > Scalar{0}); // Holzmann Rule 5
            const int stride = static_cast<int>(std::lround(static_cast<double>(Ts / H)));
            // Ts must land on an integration tick: Ts = stride·H within a tight
            // relative tolerance, and stride ≥ 1 (can't sample faster than the
            // integrator advances — Ts ≥ H).
            if (stride < 1 || std::fabs(static_cast<double>(Ts - static_cast<Scalar>(stride) * H)) >
                                  1e-6 * static_cast<double>(H)) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "SeekerLosConfig.sample_interval_s must be a positive "
                    "integer multiple of the simulator dt (Zarchan Ch.7: the "
                    "Ts/H ratio must be an integer); got Ts and dt that do not "
                    "divide evenly (or Ts < dt)"));
            }
            seeker_stride_ = stride;
            // Use the realized Ts = stride·H exactly (an exact integer multiple
            // of the integrator step) so the filter recursion sees a constant,
            // tick-aligned sample interval regardless of FP rounding in Ts.
            seeker_sample_interval_s_ = static_cast<Scalar>(stride) * H;
        }

        // J-R7.CH7.5 (Zarchan Ch.7 Listing 7.4) — opt-in three-state
        // target-maneuver estimator, sharing the seeker's β. Driven on the
        // seeker's sample clock from the relative-position pseudo-measurement.
        if (seeker_los->estimate_target_maneuver) {
            target_maneuver_est_ = std::make_unique<gnc::TargetManeuverEstimator<Vector3>>(
                gnc::TargetManeuverEstimator<Vector3>::from_beta(seeker_los->los_rate_filter_beta));
        }
    }
}

ClosedLoopRunner::~ClosedLoopRunner() = default;

std::uint64_t ClosedLoopRunner::imu_saturate_window_samples() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return (sim_imu_ ? sim_imu_->imu_saturate_window_samples() : 0) +
           nav_evidence.saturate_window_samples;
}

std::uint64_t ClosedLoopRunner::imu_saturate_clipped_samples() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return (sim_imu_ ? sim_imu_->imu_saturate_clipped_samples() : 0) +
           nav_evidence.saturate_clipped_samples;
}

std::uint64_t ClosedLoopRunner::imu_saturate_clipped_components() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return (sim_imu_ ? sim_imu_->imu_saturate_clipped_components() : 0) +
           nav_evidence.saturate_clipped_components;
}

Scalar ClosedLoopRunner::imu_saturate_max_clip_delta() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return std::max(sim_imu_ ? sim_imu_->imu_saturate_max_clip_delta()
                             : Scalar{0},
                    nav_evidence.saturate_max_clip_delta);
}

std::uint64_t ClosedLoopRunner::imu_bias_walk_window_samples() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return (sim_imu_ ? sim_imu_->imu_bias_walk_window_samples() : 0) +
           nav_evidence.bias_walk_window_samples;
}

std::uint64_t ClosedLoopRunner::imu_bias_walk_changed_samples() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return (sim_imu_ ? sim_imu_->imu_bias_walk_changed_samples() : 0) +
           nav_evidence.bias_walk_changed_samples;
}

Scalar ClosedLoopRunner::imu_bias_walk_max_abs_offset() const noexcept {
    const auto nav_evidence = nav_->imu_fault_runtime_evidence();
    return std::max(sim_imu_ ? sim_imu_->imu_bias_walk_max_abs_offset()
                             : Scalar{0},
                    nav_evidence.bias_walk_max_abs_offset);
}

const char *closed_loop_termination_reason_name(ClosedLoopTerminationReason reason) noexcept {
    switch (reason) {
    case ClosedLoopTerminationReason::None:
        return "none";
    case ClosedLoopTerminationReason::Simulator:
        return "simulator";
    case ClosedLoopTerminationReason::TargetIntercept:
        return "target_intercept";
    default:
        return "unknown";
    }
}

void ClosedLoopRunner::set_intercept_radius_m(Scalar intercept_radius_m) {
    if (!std::isfinite(intercept_radius_m)) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: intercept radius must be finite"));
    }
    if (intercept_radius_m <= Scalar{0}) {
        intercept_radius_m_ = Scalar{0};
        return;
    }
    if (intercept_radius_m > kInterceptRadiusMaxM) {
        JIHAD_THROW_OR_TRAP(
            std::out_of_range("ClosedLoopRunner: intercept radius exceeds the 1000 km physical "
                              "envelope"));
    }
    if (!target_.has_value() || !target_->has_pos_ned_launch ||
        !Vector3(target_->pos_ned_launch).allFinite() || !Vector3(target_->vel_ned).allFinite() ||
        !Vector3(target_->accel_ned).allFinite()) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: a positive intercept radius requires a finite "
                                  "launch-referenced NED target state"));
    }
    if (target_->maneuver_kind != gnc::TargetManeuverKind::Constant &&
        (!std::isfinite(target_->maneuver_freq_rad_s) ||
         target_->maneuver_freq_rad_s <= Scalar{0} ||
         target_->maneuver_freq_rad_s > kTargetManeuverFrequencyMaxRadS)) {
        JIHAD_THROW_OR_TRAP(
            std::invalid_argument("ClosedLoopRunner: periodic target maneuver frequency must be in "
                                  "(0, 10] rad/s when intercept termination is enabled"));
    }
    intercept_radius_m_ = intercept_radius_m;
}

// ---------------------------------------------------------------------------
// update_cpa_ — running closest-point-of-approach tracker (Zarchan Ch.2/Ch.3).
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: a NaN range / closing velocity / t_cpa
//   yields false in every guard, so a poisoned tick is rejected, never
//   accepted (NaN > 0 == false, NaN <= dt == false in IEEE 754).
// - The 1/range normaliser and the |V_rel|² division are floored before use.
// - min_range_m only updates on a finite range.
// - Inline assertion density ≥ 1 (Holzmann Rule 5): dt envelope precondition.
// ---------------------------------------------------------------------------
void ClosedLoopRunner::update_cpa_(const gnc::SimSnapshot &gnc_snap) noexcept {
    if (!target_.has_value()) {
        return; // open-loop / no target → miss is unavailable (Rule #36).
    }
    miss_.has_target = true;

    // Co-temporal geometry: the missile truth at sim_.time() (the snapshot the
    // guidance law also consumes) and the target advanced to that same instant
    // via target_state_at — evaluating R and V_rel at one time is mandatory or
    // the closing velocity / ZEM are corrupted (gnc/types.hpp).
    const gnc::TargetState tgt = gnc::target_state_at(*target_, sim_.time());
    const Vector3 missile_pos_m(gnc_snap.position);
    const Vector3 missile_vel_m_s(gnc_snap.velocity);
    const Vector3 tgt_pos_m(tgt.pos_ned_launch);
    const Vector3 tgt_vel_m_s(tgt.vel_ned);

    // Relative geometry, Zarchan engagement convention (target − missile).
    const Vector3 R_m = tgt_pos_m - missile_pos_m;
    const Vector3 V_rel_m_s = tgt_vel_m_s - missile_vel_m_s;
    const Scalar range_m = R_m.norm();

    // Running closest approach — the honest fallback when the engagement never
    // reaches a clean CPA inside the sim duration (still closing at cutoff, or
    // a target that never closes).
    if (std::isfinite(range_m) && range_m < miss_.min_range_m) {
        miss_.min_range_m = range_m;
    }

    // Closing velocity (positive while approaching). NaN → not closing.
    const Scalar inv_range_per_m = (range_m > kRangeFloorM) ? Scalar{1} / range_m : Scalar{0};
    const Scalar V_c_m_s = -R_m.dot(V_rel_m_s) * inv_range_per_m;
    if (std::isfinite(V_c_m_s) && V_c_m_s > Scalar{0}) {
        was_closing_ = true;
    }

    // Per-tick state kept for the MAJOR-C bracket fallback below. ``rdotv_now``
    // < 0 ⇔ closing; its sign flip to ≥ 0 marks the closing→receding transition
    // (the CPA) bracketed by [previous tick, this tick].
    const Scalar rdotv_now = R_m.dot(V_rel_m_s);
    const Scalar dt_s = sim_.config().dt;
    JIHAD_ASSERT(dt_s > Scalar{0} && dt_s <= kDtMaxS);

    // Capture the analytic CPA once, and only after closure has begun (a CPA
    // window during pure acquisition is geometry noise, not an intercept).
    if (!miss_.intercepted && was_closing_) {
        const Scalar vrel_sq_m2s2 = V_rel_m_s.squaredNorm();

        // ── Primary: single-tick linear forward capture (UNCHANGED — keeps
        //    every captured case bit-exact with the pre-MAJOR-C path). ──
        // t_cpa = -(R · V_rel) / |V_rel|². CPA falls inside the step about to be
        // taken when 0 ≤ t_cpa ≤ dt (mirrors engagement_2d.hpp / Listing 2.1).
        if (std::isfinite(vrel_sq_m2s2) && vrel_sq_m2s2 >= kRelSpeedSqFloorM2S2) {
            const Scalar t_cpa_s = -rdotv_now / vrel_sq_m2s2;
            if (std::isfinite(t_cpa_s) && t_cpa_s >= Scalar{0} && t_cpa_s <= dt_s) {
                const Vector3 cpa_offset_m = R_m + V_rel_m_s * t_cpa_s;
                const Scalar cpa_miss_m = cpa_offset_m.norm();
                // Signed vertical miss, +up (Zarchan Ch.3 "positive = target
                // above missile"). cpa_offset = (target − missile) at CPA in
                // NED, so the up component is −Down. NaN propagates through the
                // negation, so a poisoned offset surfaces as unavailable
                // (Rule #12/#36).
                const Scalar cpa_miss_vertical_m = -cpa_offset_m.z();
                if (std::isfinite(cpa_miss_m)) {
                    miss_.miss_distance_m = cpa_miss_m;
                    miss_.miss_vertical_m = cpa_miss_vertical_m;
                    miss_.time_of_cpa_s = sim_.time() + t_cpa_s;
                    miss_.intercepted = true;
                }
            }
        }

        // ── Fallback (MAJOR-C): the linear single-tick capture missed the CPA
        //    (curved / fast-crossing relative motion) but the closing→receding
        //    transition is bracketed by [previous tick, this tick]. Recover the
        //    sub-step CPA from the cubic-Hermite interpolant of the two samples
        //    — terminal accuracy the coarse per-tick ``min_range`` cannot reach,
        //    WITHOUT sub-stepping the RK4 integrator (baselines stay bit-exact).
        if (!miss_.intercepted && has_prev_cpa_sample_ && prev_rdotv_ < Scalar{0} &&
            rdotv_now >= Scalar{0}) {
            const Vector3 R0(prev_rel_pos_m_);
            const Vector3 V0(prev_rel_vel_m_s_);
            const CpaBracket b = closest_approach_offset(R0, V0, R_m, V_rel_m_s, dt_s);
            if (b.valid) {
                const Scalar cpa_miss_m = b.offset.norm();
                // The cubic minimum can never exceed either bracketing sample's
                // range, hence never exceeds the running min_range — guard
                // anyway (Rule #12) so numerical noise never reports a CPA worse
                // than the honest coarse fallback.
                if (std::isfinite(cpa_miss_m) && cpa_miss_m <= miss_.min_range_m + Scalar{1e-6}) {
                    miss_.miss_distance_m = cpa_miss_m;
                    miss_.miss_vertical_m = -b.offset.z();
                    miss_.time_of_cpa_s = (sim_.time() - dt_s) + b.t_cpa;
                    miss_.intercepted = true;
                    cpa_from_bracket_ = true;
                }
            }
        }
    }

    // Roll the previous-tick sample forward (every tick — the bracket needs the
    // sample that immediately precedes the sign flip). Stored even on a poisoned
    // tick: a NaN prev_rdotv_ fails the ``< 0`` guard next tick (NaN-safe).
    prev_rel_pos_m_ = gnc::StoredVec3(R_m.x(), R_m.y(), R_m.z());
    prev_rel_vel_m_s_ = gnc::StoredVec3(V_rel_m_s.x(), V_rel_m_s.y(), V_rel_m_s.z());
    prev_rdotv_ = rdotv_now;
    has_prev_cpa_sample_ = true;
}

void ClosedLoopRunner::maybe_record_trace_(bool nav_fired, bool guidance_fired, bool control_fired,
                                           bool allocation_fired, bool keep_running,
                                           double tick_us) {
    if (!trace_enabled_) {
        return;
    }
    const SimConfig &cfg = sim_.config();
    if (!cfg.log_history)
        return;
    const SimSnapshot actual = sim_.snapshot();
    const Scalar interval = cfg.history_min_dt > Scalar{0} ? cfg.history_min_dt : Scalar{0};
    if (interval > Scalar{0} && actual.t - last_trace_t_ + Scalar{1e-12} < interval &&
        actual.t > Scalar{0}) {
        return;
    }

    GncTraceSample sample;
    sample.tick = tick_;
    sample.t = actual.t;
    // The trace is appended after Simulator::step(), therefore `actual.t` is
    // the plant endpoint while nav_buf_ is the state/time consumed by this
    // tick's guidance and control calls.  Do not relabel a causal pre-step
    // decision with the post-step plant clock (Rule #116).
    sample.gnc_input_time_s = nav_buf_.t;
    sample.flight_phase = nav_buf_.flight_phase;
    sample.nav_fired = nav_fired;
    sample.guidance_fired = guidance_fired;
    sample.control_fired = control_fired;
    sample.allocation_fired = allocation_fired;
    sample.tick_us = tick_us;
    sample.keep_running = keep_running;
    sample.sat_flag = sat_;
    const auto allocator_saturation = act_buf_.meta.find("saturated");
    sample.allocator_saturation_available =
        allocator_saturation != act_buf_.meta.end() &&
        std::isfinite(allocator_saturation->second);
    sample.allocator_saturated =
        sample.allocator_saturation_available &&
        allocator_saturation->second > Scalar{0.5};

    sample.nav_pos_ned = nav_buf_.pos_ned;
    sample.nav_vel_ned = nav_buf_.vel_ned;
    sample.nav_quat = nav_buf_.quat;
    sample.nav_omega_body = nav_buf_.omega_body;
    sample.nav_accel_body = nav_buf_.accel_body;
    sample.nav_has_accel_body = nav_buf_.has_accel_body;
    sample.nav_mass = nav_buf_.mass;
    sample.nav_thrust = nav_buf_.thrust;
    sample.nav_alt = nav_buf_.alt;
    sample.nav_actuator_positions = nav_buf_.actuator_positions;
    sample.nav_has_actuator_positions = nav_buf_.has_actuator_positions;
    sample.nav_los_rate_meas_ned = nav_buf_.los_rate_meas_ned;
    sample.nav_has_los_rate_meas = nav_buf_.has_los_rate_meas;
    sample.nav_seeker_gated = nav_buf_.seeker_gated;
    sample.nav_target_accel_est_ned = nav_buf_.target_accel_est_ned;
    sample.nav_has_target_accel_est = nav_buf_.has_target_accel_est;
    const gnc::NavigationDiagnostics nav_diag = nav_->diagnostics_snapshot();
    sample.nav_has_covariance = nav_diag.has_covariance;
    sample.nav_covariance_rows = nav_diag.covariance_rows;
    sample.nav_covariance_cols = nav_diag.covariance_cols;
    sample.nav_covariance_trace = nav_diag.covariance_trace;
    sample.nav_has_filter_diagnostics = nav_diag.has_filter_diagnostics;
    sample.nav_health = static_cast<int>(nav_diag.health);
    sample.nav_failure_reason = static_cast<int>(nav_diag.failure_reason);
    sample.nav_state_valid = nav_diag.state_valid;
    sample.nav_reset_count = nav_diag.reset_count;
    sample.nav_innovation_norm = nav_diag.innovation_norm;
    sample.nav_innovation_chi2 = nav_diag.innovation_chi2;
    sample.nav_rejections_total = nav_diag.rejections_total;
    sample.nav_has_position_covariance = nav_diag.has_position_covariance;
    sample.nav_position_covariance_ned_m2 = nav_diag.position_covariance_ned_m2;
    sample.nav_gps_supported = nav_diag.gps.supported;
    sample.nav_gps_attempts = nav_diag.gps.attempts;
    sample.nav_gps_accepted = nav_diag.gps.accepted;
    sample.nav_gps_rejected = nav_diag.gps.rejected;
    sample.nav_gps_last_attempt_time_s = nav_diag.gps.last_attempt_time_s;
    sample.nav_gps_last_accepted_time_s = nav_diag.gps.last_accepted_time_s;
    sample.nav_gps_last_status = static_cast<int>(nav_diag.gps.last_status);
    sample.nav_imu_supported = nav_diag.imu.supported;
    sample.nav_imu_samples = nav_diag.imu.samples;
    sample.nav_imu_propagated = nav_diag.imu.propagated;
    sample.nav_imu_invalid = nav_diag.imu.invalid;
    sample.nav_imu_last_sample_time_s = nav_diag.imu.last_sample_time_s;
    sample.nav_imu_last_propagated_time_s = nav_diag.imu.last_propagated_time_s;
    sample.nav_imu_last_status = static_cast<int>(nav_diag.imu.last_status);
    sample.nav_baro_supported = nav_diag.baro.supported;
    sample.nav_baro_attempts = nav_diag.baro.attempts;
    sample.nav_baro_accepted = nav_diag.baro.accepted;
    sample.nav_baro_rejected = nav_diag.baro.rejected;
    sample.nav_baro_last_attempt_time_s = nav_diag.baro.last_attempt_time_s;
    sample.nav_baro_last_accepted_time_s = nav_diag.baro.last_accepted_time_s;
    sample.nav_baro_last_status = static_cast<int>(nav_diag.baro.last_status);
    sample.nav_mag_supported = nav_diag.mag.supported;
    sample.nav_mag_attempts = nav_diag.mag.attempts;
    sample.nav_mag_accepted = nav_diag.mag.accepted;
    sample.nav_mag_rejected = nav_diag.mag.rejected;
    sample.nav_mag_last_attempt_time_s = nav_diag.mag.last_attempt_time_s;
    sample.nav_mag_last_accepted_time_s = nav_diag.mag.last_accepted_time_s;
    sample.nav_mag_last_status = static_cast<int>(nav_diag.mag.last_status);

    // J-ATM-UNIFY.6 (plan task 3.4, Rule #33/#90 origin-stamp) — air-data
    // provenance. The q̄ recorded is the SAME zero-offset choke-point call
    // the scheduled controllers + fin allocator make this tick; the source
    // tag shares `air_data_block_usable` with the derive itself so the tag
    // can never drift from the branch actually taken (Rule #23).
    sample.nav_q_dynamic_pa_used =
        gnc::derive_scheduler_air_data(nav_buf_).q_dynamic_pa;
    sample.nav_previous_q_dynamic_pa = nav_buf_.previous_q_dynamic_pa;
    sample.nav_has_previous_q_dynamic_pa =
        nav_buf_.has_previous_q_dynamic_pa;
    sample.nav_air_data_source = gnc::air_data_block_usable(nav_buf_.air_data)
                                     ? static_cast<int>(nav_buf_.air_data.source)
                                     : static_cast<int>(gnc::AirDataSource::IsaFallback);

    sample.guidance_mode = static_cast<int>(guid_buf_.mode);
    sample.guidance_accel_cmd_raw_ned = guid_buf_.accel_cmd_raw_ned;
    sample.guidance_has_accel_cmd_raw = guid_buf_.has_accel_cmd_raw;
    sample.guidance_accel_cmd_limited = guid_buf_.accel_cmd_limited;
    sample.guidance_accel_cmd_ned = guid_buf_.accel_cmd_ned;
    sample.guidance_has_accel_cmd = guid_buf_.has_accel_cmd;
    sample.guidance_quat_cmd = guid_buf_.quat_cmd;
    sample.guidance_has_quat_cmd = guid_buf_.has_quat_cmd;
    sample.guidance_omega_cmd = guid_buf_.omega_cmd;
    sample.guidance_has_omega_cmd = guid_buf_.has_omega_cmd;
    sample.guidance_thrust_cmd = guid_buf_.thrust_cmd;
    sample.guidance_has_thrust_cmd = guid_buf_.has_thrust_cmd;
    sample.guidance_los_los_rate = guid_buf_.los_los_rate;
    sample.guidance_has_los_los_rate = guid_buf_.has_los_los_rate;
    sample.guidance_time_to_go = guid_buf_.time_to_go;
    sample.guidance_has_time_to_go = guid_buf_.has_time_to_go;
    sample.guidance_angular_accel_cmd_raw_body =
        guid_buf_.angular_accel_cmd_raw_body;
    sample.guidance_has_angular_accel_cmd_raw =
        guid_buf_.has_angular_accel_cmd_raw;
    sample.guidance_angular_accel_cmd_limited =
        guid_buf_.angular_accel_cmd_limited;
    sample.guidance_angular_accel_cmd_body = guid_buf_.angular_accel_cmd_body;
    sample.guidance_has_angular_accel_cmd = guid_buf_.has_angular_accel_cmd;
    sample.guidance_fin_cmd_direct = guid_buf_.fin_cmd_direct;
    sample.guidance_has_fin_cmd_direct = guid_buf_.has_fin_cmd_direct;
    sample.guidance_alt_setpoint_m = guid_buf_.alt_setpoint_m;
    sample.guidance_has_alt_setpoint = guid_buf_.has_alt_setpoint;
    sample.guidance_alt_datum_m = guid_buf_.alt_datum_m;
    sample.guidance_air_alt_msl_offset_m = guid_buf_.air_alt_msl_offset_m;
    sample.guidance_controller_selected_output_domain_mask =
        static_cast<std::uint16_t>(selected_control_guidance_domain_);
    sample.guidance_oracle_realization_output_domain_mask =
        static_cast<std::uint16_t>(selected_oracle_realization_domain_);
    const gnc::GuidanceDiagnostics guidance_diag = guidance_->diagnostics_snapshot();
    sample.guidance_diag_kind = static_cast<int>(guidance_diag.kind);
    sample.guidance_is_augmented_pn = guidance_diag.is_augmented_pn;
    sample.guidance_los_filter_rejections = guidance_diag.los_rate_filter_rejections;
    sample.guidance_has_min_range = guidance_diag.has_min_range;
    sample.guidance_min_range_m = guidance_diag.min_range_m;
    sample.guidance_has_opn_diagnostics = guidance_diag.has_opn_diagnostics;
    sample.guidance_opn_t_go = guidance_diag.opn_t_go;
    sample.guidance_opn_closing_speed = guidance_diag.opn_closing_speed;
    sample.guidance_opn_zem = guidance_diag.opn_zem;
    sample.guidance_has_bang_bang_diagnostics =
        guidance_diag.has_bang_bang_diagnostics;
    sample.guidance_bang_bang_switching_surface =
        guidance_diag.bang_bang_switching_surface;
    sample.guidance_bang_bang_axis_state =
        guidance_diag.bang_bang_axis_state;
    sample.guidance_has_los_rate_diagnostics =
        guidance_diag.has_los_rate_diagnostics;
    sample.guidance_los_rate_filter_enabled =
        guidance_diag.los_rate_filter_enabled;
    sample.guidance_los_rate_filter_cutoff_hz =
        guidance_diag.los_rate_filter_cutoff_hz;
    sample.guidance_los_rate_raw_ned = guidance_diag.los_rate_raw_ned;
    sample.guidance_los_rate_filtered_ned =
        guidance_diag.los_rate_filtered_ned;
    sample.guidance_has_impact_angle_diagnostics =
        guidance_diag.has_impact_angle_diagnostics;
    sample.guidance_impact_gamma_rad = guidance_diag.impact_gamma_rad;
    sample.guidance_impact_gamma_desired_rad =
        guidance_diag.impact_gamma_desired_rad;
    sample.guidance_impact_gamma_error_rad =
        guidance_diag.impact_gamma_error_rad;
    sample.guidance_impact_pn_accel_ned =
        guidance_diag.impact_pn_accel_ned;
    sample.guidance_impact_correction_accel_ned =
        guidance_diag.impact_correction_accel_ned;
    sample.guidance_has_smc_guidance_diagnostics =
        guidance_diag.has_smc_guidance_diagnostics;
    sample.guidance_smc_sliding_surface =
        guidance_diag.smc_sliding_surface;
    sample.guidance_smc_boundary_output =
        guidance_diag.smc_boundary_output;
    sample.guidance_smc_outside_boundary_layer =
        guidance_diag.smc_outside_boundary_layer;
    sample.guidance_has_igc_diagnostics = guidance_diag.has_igc_diagnostics;
    sample.guidance_igc_predicted_miss_ned =
        guidance_diag.igc_predicted_miss_ned;
    sample.guidance_igc_augmented_state = guidance_diag.igc_augmented_state;
    // J-GNC-FP (plan §4.2/§4.4) — guidance-program sequencer step. has_program
    // is true only when the active law is an authored GuidanceProgramGuidance.
    sample.guidance_has_program = guidance_diag.has_program;
    sample.guidance_program_active_index = guidance_diag.program_active_index;
    sample.guidance_program_segment_count = guidance_diag.program_segment_count;
    sample.guidance_program_active_guard = guidance_diag.program_active_guard;
    sample.guidance_program_active_guard_value = guidance_diag.program_active_guard_value;
    sample.guidance_program_last_transition_guard = guidance_diag.program_last_transition_guard;
    sample.guidance_program_last_transition_value = guidance_diag.program_last_transition_value;
    sample.guidance_program_calculating_mask = guidance_diag.program_calculating_mask;
    sample.guidance_program_authority_index = guidance_diag.program_authority_index;
    sample.guidance_program_reference_epoch = guidance_diag.program_reference_epoch;
    sample.guidance_program_preactivation_policy = guidance_diag.program_preactivation_policy;
    sample.guidance_program_output_domains_mask =
        guidance_diag.program_output_domains_mask;
    sample.guidance_program_output_composition =
        guidance_diag.program_output_composition;
    sample.guidance_program_reference_output_domain_mask =
        guidance_diag.program_reference_output_domain_mask;
    sample.guidance_program_blending = guidance_diag.program_blending;
    sample.guidance_program_blend_from_index = guidance_diag.program_blend_from_index;
    sample.guidance_program_blend_to_index = guidance_diag.program_blend_to_index;
    sample.guidance_program_blend_alpha = guidance_diag.program_blend_alpha;
    sample.guidance_program_transition_blocked = guidance_diag.program_transition_blocked;
    sample.guidance_has_frg_reference_tracking =
        guidance_diag.has_frg_reference_tracking;
    sample.guidance_frg_phase = guidance_diag.frg_phase;
    sample.guidance_frg_has_attitude_reference =
        guidance_diag.frg_has_attitude_reference;
    sample.guidance_frg_attitude_lower_index =
        guidance_diag.frg_attitude_lower_index;
    sample.guidance_frg_attitude_upper_index =
        guidance_diag.frg_attitude_upper_index;
    sample.guidance_frg_attitude_alpha = guidance_diag.frg_attitude_alpha;
    sample.guidance_frg_pitch_table_rad = guidance_diag.frg_pitch_table_rad;
    sample.guidance_frg_bearing_table_rad = guidance_diag.frg_bearing_table_rad;
    sample.guidance_frg_pitch_trim_rad = guidance_diag.frg_pitch_trim_rad;
    sample.guidance_frg_bearing_trim_rad = guidance_diag.frg_bearing_trim_rad;
    sample.guidance_frg_pitch_effective_cmd_rad =
        guidance_diag.frg_pitch_effective_cmd_rad;
    sample.guidance_frg_bearing_effective_cmd_rad =
        guidance_diag.frg_bearing_effective_cmd_rad;
    sample.guidance_frg_pitch_measured_rad =
        guidance_diag.frg_pitch_measured_rad;
    sample.guidance_frg_bearing_measured_rad =
        guidance_diag.frg_bearing_measured_rad;
    sample.guidance_frg_pitch_error_raw_rad =
        guidance_diag.frg_pitch_error_raw_rad;
    sample.guidance_frg_pitch_error_applied_rad =
        guidance_diag.frg_pitch_error_applied_rad;
    sample.guidance_frg_bearing_error_rad =
        guidance_diag.frg_bearing_error_rad;
    sample.guidance_frg_has_lateral_reference =
        guidance_diag.frg_has_lateral_reference;
    sample.guidance_frg_lateral_lower_index =
        guidance_diag.frg_lateral_lower_index;
    sample.guidance_frg_lateral_upper_index =
        guidance_diag.frg_lateral_upper_index;
    sample.guidance_frg_lateral_alpha = guidance_diag.frg_lateral_alpha;
    sample.guidance_frg_lateral_pos_cmd_m =
        guidance_diag.frg_lateral_pos_cmd_m;
    sample.guidance_frg_lateral_vel_cmd_mps =
        guidance_diag.frg_lateral_vel_cmd_mps;
    sample.guidance_frg_lateral_pos_measured_m =
        guidance_diag.frg_lateral_pos_measured_m;
    sample.guidance_frg_lateral_vel_measured_mps =
        guidance_diag.frg_lateral_vel_measured_mps;
    sample.guidance_frg_lateral_pos_error_m =
        guidance_diag.frg_lateral_pos_error_m;
    sample.guidance_frg_lateral_vel_error_mps =
        guidance_diag.frg_lateral_vel_error_mps;
    sample.guidance_frg_lateral_vel_error_weighted_m =
        guidance_diag.frg_lateral_vel_error_weighted_m;
    sample.guidance_frg_lateral_gain = guidance_diag.frg_lateral_gain;
    sample.guidance_frg_lateral_limit_g = guidance_diag.frg_lateral_limit_g;
    sample.guidance_frg_lateral_accel_cmd_g =
        guidance_diag.frg_lateral_accel_cmd_g;
    sample.guidance_frg_accel_feedback_pitch_g =
        guidance_diag.frg_accel_feedback_pitch_g;
    sample.guidance_frg_accel_feedback_yaw_g =
        guidance_diag.frg_accel_feedback_yaw_g;
    sample.guidance_frg_terminal_yaw_law =
        guidance_diag.frg_terminal_yaw_law;
    sample.guidance_frg_terminal_bias_limit_g =
        guidance_diag.frg_terminal_bias_limit_g;
    sample.guidance_frg_terminal_pitch_limit_g =
        guidance_diag.frg_terminal_pitch_limit_g;
    sample.guidance_frg_terminal_yaw_limit_g =
        guidance_diag.frg_terminal_yaw_limit_g;
    sample.guidance_frg_terminal_pitch_gate_blocked =
        guidance_diag.frg_terminal_pitch_gate_blocked;
    sample.guidance_frg_terminal_yaw_gate_blocked =
        guidance_diag.frg_terminal_yaw_gate_blocked;
    sample.guidance_frg_terminal_signed_downrange_m =
        guidance_diag.frg_terminal_signed_downrange_m;
    sample.guidance_frg_terminal_forward_velocity_mps =
        guidance_diag.frg_terminal_forward_velocity_mps;
    sample.guidance_frg_launch_gate_held =
        guidance_diag.frg_launch_gate_held;
    sample.guidance_frg_pressure_regime =
        guidance_diag.frg_pressure_regime;
    sample.guidance_frg_pressure_coordinate_semantics =
        guidance_diag.frg_pressure_coordinate_semantics;
    sample.guidance_frg_surface_mach_coordinate =
        guidance_diag.frg_surface_mach_coordinate;
    sample.guidance_frg_inner_rate_pitch_enabled =
        guidance_diag.frg_inner_rate_pitch_enabled;
    sample.guidance_frg_inner_rate_yaw_enabled =
        guidance_diag.frg_inner_rate_yaw_enabled;
    sample.guidance_frg_rate_axis_convention =
        guidance_diag.frg_rate_axis_convention;
    sample.guidance_frg_yaw_command_axis_convention =
        guidance_diag.frg_yaw_command_axis_convention;
    sample.guidance_frg_angular_rate_reference =
        guidance_diag.frg_angular_rate_reference;
    sample.guidance_frg_roll_attitude_reference =
        guidance_diag.frg_roll_attitude_reference;
    sample.guidance_frg_control_bank_angle_rad =
        guidance_diag.frg_control_bank_angle_rad;
    sample.guidance_frg_pitch_rate_feedback_mode =
        guidance_diag.frg_pitch_rate_feedback_mode;
    sample.guidance_frg_accel_feedback_output_semantics =
        guidance_diag.frg_accel_feedback_output_semantics;
    sample.guidance_frg_pitch_control_sign =
        guidance_diag.frg_pitch_control_sign;
    sample.guidance_frg_yaw_control_sign =
        guidance_diag.frg_yaw_control_sign;
    sample.guidance_frg_effective_qbar_pa =
        guidance_diag.frg_effective_qbar_pa;
    sample.guidance_frg_guidance_qbar_pa =
        guidance_diag.frg_guidance_qbar_pa;
    sample.guidance_frg_has_guidance_qbar_sample =
        guidance_diag.frg_has_guidance_qbar_sample;
    sample.guidance_frg_guidance_qbar_sample_boundary =
        guidance_diag.frg_guidance_qbar_sample_boundary;
    sample.guidance_frg_boost_peak_latched =
        guidance_diag.frg_boost_peak_latched;
    sample.guidance_frg_terminal_falling_latched =
        guidance_diag.frg_terminal_falling_latched;
    sample.guidance_frg_control_input_cmd =
        guidance_diag.frg_control_input_cmd;
    sample.guidance_frg_active_gains = guidance_diag.frg_active_gains;
    sample.guidance_frg_virtual_fin_cmd = guidance_diag.frg_virtual_fin_cmd;
    sample.guidance_frg_pitch_command_applied_rad =
        guidance_diag.frg_pitch_command_applied_rad;
    sample.guidance_frg_pitch_integrand_applied_rad =
        guidance_diag.frg_pitch_integrand_applied_rad;
    sample.guidance_frg_pitch_rate_filter_body_z_rad_s =
        guidance_diag.frg_pitch_rate_filter_body_z_rad_s;
    sample.guidance_frg_pitch_rate_feedback_rad_s =
        guidance_diag.frg_pitch_rate_feedback_rad_s;
    sample.guidance_frg_pitch_outer_integrator_rad =
        guidance_diag.frg_pitch_outer_integrator_rad;
    sample.guidance_frg_pitch_attitude_term_rad =
        guidance_diag.frg_pitch_attitude_term_rad;
    sample.guidance_frg_pitch_rate_term_rad =
        guidance_diag.frg_pitch_rate_term_rad;
    sample.guidance_frg_pitch_inner_integrator_term_rad =
        guidance_diag.frg_pitch_inner_integrator_term_rad;
    sample.guidance_frg_pitch_output_pre_rotation_rad =
        guidance_diag.frg_pitch_output_pre_rotation_rad;
    sample.guidance_frg_pitch_equation_sum_rad =
        guidance_diag.frg_pitch_equation_sum_rad;
    sample.guidance_frg_pitch_equation_residual_rad =
        guidance_diag.frg_pitch_equation_residual_rad;
    sample.guidance_frg_pitch_command_limit_rad =
        guidance_diag.frg_pitch_command_limit_rad;
    sample.guidance_frg_yaw_command_applied_rad =
        guidance_diag.frg_yaw_command_applied_rad;
    sample.guidance_frg_yaw_integrand_applied_rad =
        guidance_diag.frg_yaw_integrand_applied_rad;
    sample.guidance_frg_yaw_rate_filter_body_y_rad_s =
        guidance_diag.frg_yaw_rate_filter_body_y_rad_s;
    sample.guidance_frg_yaw_rate_feedback_rad_s =
        guidance_diag.frg_yaw_rate_feedback_rad_s;
    sample.guidance_frg_yaw_gain_att = guidance_diag.frg_yaw_gain_att;
    sample.guidance_frg_yaw_gain_rate = guidance_diag.frg_yaw_gain_rate;
    sample.guidance_frg_yaw_gain_int = guidance_diag.frg_yaw_gain_int;
    sample.guidance_frg_yaw_outer_integrator_rad =
        guidance_diag.frg_yaw_outer_integrator_rad;
    sample.guidance_frg_yaw_attitude_term_rad =
        guidance_diag.frg_yaw_attitude_term_rad;
    sample.guidance_frg_yaw_rate_term_rad =
        guidance_diag.frg_yaw_rate_term_rad;
    sample.guidance_frg_yaw_inner_integrator_term_rad =
        guidance_diag.frg_yaw_inner_integrator_term_rad;
    sample.guidance_frg_yaw_output_pre_rotation_rad =
        guidance_diag.frg_yaw_output_pre_rotation_rad;
    sample.guidance_frg_yaw_equation_sum_rad =
        guidance_diag.frg_yaw_equation_sum_rad;
    sample.guidance_frg_yaw_equation_residual_rad =
        guidance_diag.frg_yaw_equation_residual_rad;
    sample.guidance_frg_yaw_command_limit_rad =
        guidance_diag.frg_yaw_command_limit_rad;

    sample.control_moment_body = ctrl_buf_.moment_body;
    sample.control_force_body = ctrl_buf_.force_body;
    sample.control_saturated = ctrl_buf_.saturated;
    sample.control_has_rcs_request = ctrl_buf_.has_rcs_request;
    sample.control_rcs_request_count = static_cast<int>(ctrl_buf_.rcs_request.size());
    Scalar ctrl_l1 = Scalar{0};
    for (Eigen::Index i = 0; i < ctrl_buf_.rcs_request.size(); ++i) {
        ctrl_l1 += std::abs(ctrl_buf_.rcs_request[i]);
    }
    sample.control_rcs_request_l1 = ctrl_l1;
    const gnc::AutopilotDiagnostics control_diag = autopilot_->diagnostics_snapshot();
    sample.control_diag_kind = static_cast<int>(control_diag.kind);
    sample.control_has_pid_integrators = control_diag.has_pid_integrators;
    sample.control_omega_integrator = control_diag.omega_integrator;
    sample.control_attitude_integrator = control_diag.attitude_integrator;
    sample.control_has_lqr_diagnostics = control_diag.has_lqr_diagnostics;
    sample.control_lqr_gain_rows = control_diag.lqr_gain_rows;
    sample.control_lqr_gain_cols = control_diag.lqr_gain_cols;
    sample.control_lqr_gain_fro_norm = control_diag.lqr_gain_fro_norm;
    sample.control_lqr_cost_trace = control_diag.lqr_cost_trace;
    sample.control_lqr_dare_iterations = control_diag.lqr_dare_iterations;
    sample.control_has_sliding_diagnostics = control_diag.has_sliding_diagnostics;
    sample.control_sliding_surface = control_diag.sliding_surface;
    sample.control_unsat_moment_body = control_diag.unsat_moment_body;
    sample.control_has_mpc_diagnostics = control_diag.has_mpc_diagnostics;
    sample.control_mpc_iterations = control_diag.mpc_iterations;
    sample.control_mpc_converged = control_diag.mpc_converged;
    sample.control_mpc_primal_residual = control_diag.mpc_primal_residual;
    sample.control_mpc_dual_residual = control_diag.mpc_dual_residual;
    sample.control_mpc_solution_l1 = control_diag.mpc_solution_l1;
    sample.control_has_hinf_diagnostics = control_diag.has_hinf_diagnostics;
    sample.control_hinf_controller_order = control_diag.hinf_controller_order;
    sample.control_hinf_state_l1 = control_diag.hinf_state_l1;

    // J-GNC-GAINTRACE — live individual-gain time-history. The active autopilot
    // publishes the feedback gains it applied this tick via its diagnostics
    // snapshot; the runner forwards them verbatim (fixed-size copy, Rule #26).
    sample.control_has_active_gains = control_diag.has_active_gains;
    sample.control_active_gain_count = control_diag.active_gain_count;
    sample.control_active_gains = control_diag.active_gains;

    sample.actuator_fin_cmd = act_buf_.fin_deflections;
    sample.actuator_tvc_gimbal_pitch = act_buf_.tvc_gimbal(0);
    sample.actuator_tvc_gimbal_yaw = act_buf_.tvc_gimbal(1);
    sample.actuator_rcs_pulse_count = static_cast<int>(act_buf_.rcs_pulses.size());
    Scalar actuator_l1 = Scalar{0};
    for (Eigen::Index i = 0; i < act_buf_.rcs_pulses.size(); ++i) {
        actuator_l1 += std::abs(act_buf_.rcs_pulses[i]);
    }
    sample.actuator_rcs_pulse_l1 = actuator_l1;

    sample.actual_fin_deflections =
        gnc::StoredVec4(actual.fin_deflections(0), actual.fin_deflections(1),
                        actual.fin_deflections(2), actual.fin_deflections(3));
    sample.fin_pos_saturated = actual.fin_pos_saturated;
    sample.fin_rate_saturated = actual.fin_rate_saturated;
    sample.any_saturated = actual.any_saturated;
    sample.motor_anomaly = actual.motor_anomaly;
    sample.mach = actual.mach;
    sample.dynamic_pressure = actual.dynamic_pressure;
    // J-GNC-HINGE — per-fin hinge-moment time-history. Read the aero-truth
    // value the plant computed this tick (Rule #108 single-source: the
    // AerodynamicsModel owns the hinge coefficient; the runner NEVER
    // re-derives it with a constant Ch_δ). `has_hinge_moment` reflects whether
    // the aero model has a ch_delta table, so a legitimate zero-deflection
    // tick still renders as 0 rather than a gap.
    sample.hinge_moment_per_fin_Nm =
        gnc::StoredVec4(actual.hinge_moment_per_fin_Nm[0], actual.hinge_moment_per_fin_Nm[1],
                        actual.hinge_moment_per_fin_Nm[2], actual.hinge_moment_per_fin_Nm[3]);
    sample.has_hinge_moment = actual.has_hinge_moment;
    sample.alpha = actual.alpha;
    sample.beta = actual.beta;
    sample.CA = actual.CA;
    sample.CN = actual.CN;
    sample.CM = actual.CM;
    sample.CM_static = actual.CM_static;
    sample.CM_damping = actual.CM_damping;
    sample.CM_control = actual.CM_control;
    sample.CM_reference_transfer = actual.CM_reference_transfer;
    sample.forces_body =
        gnc::StoredVec3(actual.forces_body(0), actual.forces_body(1), actual.forces_body(2));
    sample.moments_body =
        gnc::StoredVec3(actual.moments_body(0), actual.moments_body(1), actual.moments_body(2));

    trace_.push_back(sample);
    last_trace_t_ = actual.t;
}

bool ClosedLoopRunner::step() {
    // A terminal event is sticky. In particular, a caller that invokes step()
    // once more after a target hit must not advance the simulator beyond the
    // reported intercept state.
    if (termination_reason_ != ClosedLoopTerminationReason::None) {
        return false;
    }

    using clock = std::chrono::steady_clock;
    const auto t0 = clock::now();

    // 1. Convert the simulator's per-tick diagnostic snapshot into the
    //    GNC-layer view consumed by NavigationBackend.  This is always
    //    refreshed — it is the simulator's truth, not a GNC stage.
    const SimSnapshot &sim_snap = sim_.snapshot();
    const bool wcet_active = sim_snap.fault_wcet_active;
    const bool wcet_skip_tick = sim_snap.fault_wcet_skip_tick;
    if (wcet_active) {
        const Scalar extra_dt_s =
            sim_snap.fault_wcet_perturbed_dt_s - sim_.config().dt;
        if (std::isfinite(extra_dt_s) && extra_dt_s > Scalar{0}) {
            wcet_nav_time_offset_s_ += extra_dt_s;
        }
        ++wcet_affected_ticks_;
        if (wcet_skip_tick) ++wcet_skip_ticks_;
    }
    gnc::SimSnapshot gnc_snap = to_gnc_snapshot(sim_snap);
    // Phase is a physical state-machine output, not plant kinematics.  Forward
    // it before navigation runs so phase-dependent estimator assumptions use
    // the same contract here as FlightNavInput on the real flight path.
    gnc_snap.flight_phase = sim_.flight_phase();

    // Stage 3.1 per-phase aiding-sensor gate (Rule #16 runtime reach). When the
    // operator supplied a perPhase mask, write the {gps,baro,mag} availability
    // for the CURRENT flight phase onto the snapshot before navigation consumes
    // it — so the Kalman estimators skip a sensor the operator disabled for this
    // phase (e.g. GPS during boost). No mask ⇒ flags stay default-true ⇒ every
    // aiding update runs (bit-exact legacy, Rule #20). The IMU is not gated (it
    // is the propagation backbone, not an aiding measurement).
    if (sensor_phase_mask_.has_value()) {
        const SensorPhaseMask::Row &row = sensor_phase_mask_->row_for_phase(sim_.flight_phase());
        gnc_snap.gps_available = row.gps;
        gnc_snap.baro_available = row.baro;
        gnc_snap.mag_available = row.mag;
    }

    // CPA / miss-distance tracking (Zarchan Ch.2/Ch.3). Sampled here so the
    // missile truth and sim_.time() are the same instant the guidance law
    // consumes below — the analytic CPA is measured in the guidance frame.
    // No-op when no target was supplied. @req SR-CTL-TB-MISS-001
    update_cpa_(gnc_snap);

    const bool monitor_target_intercept = intercept_radius_m_ > Scalar{0};
    const Scalar intercept_step_start_time_s = sim_.time();
    Vector3 intercept_missile_start_pos_m = Vector3::Zero();
    Vector3 intercept_missile_start_vel_m_s = Vector3::Zero();
    Vector3 intercept_relative_start_m = Vector3::Zero();
    if (monitor_target_intercept) {
        // set_intercept_radius_m() proved target presence + launch NED shape;
        // target_state_at() may still overflow under an adversarial maneuver,
        // so every live sample is independently finite-checked (Rule #12).
        const gnc::TargetState target_at_start = gnc::target_state_at(*target_, sim_.time());
        const Vector3 target_pos_start_m(target_at_start.pos_ned_launch);
        const Vector3 target_vel_start_m_s(target_at_start.vel_ned);
        const Vector3 missile_pos_start_m(gnc_snap.position);
        const Vector3 missile_vel_start_m_s(gnc_snap.velocity);
        if (!target_pos_start_m.allFinite() || !target_vel_start_m_s.allFinite() ||
            !missile_pos_start_m.allFinite() || !missile_vel_start_m_s.allFinite()) {
            JIHAD_THROW_OR_TRAP(
                std::runtime_error("ClosedLoopRunner: intercept geometry became non-finite"));
        }
        intercept_missile_start_pos_m = missile_pos_start_m;
        intercept_missile_start_vel_m_s = missile_vel_start_m_s;
        intercept_relative_start_m = target_pos_start_m - missile_pos_start_m;
        const Scalar range_start_m = intercept_relative_start_m.norm();
        if (!std::isfinite(range_start_m)) {
            JIHAD_THROW_OR_TRAP(
                std::runtime_error("ClosedLoopRunner: intercept range became non-finite"));
        }
        if (range_start_m <= intercept_radius_m_) {
            // A scenario initialized inside the enabled success sphere is
            // already terminal. Record an explicit t=0/current-time terminal
            // sample and do not fire any GNC or physics stage.
            miss_.has_target = true;
            miss_.target_reached = true;
            miss_.time_of_target_reach_s = sim_.time();
            miss_.range_at_target_reach_m = range_start_m;
            if (range_start_m < miss_.min_range_m) {
                miss_.min_range_m = range_start_m;
            }
            termination_reason_ = ClosedLoopTerminationReason::TargetIntercept;
            sim_.finalize_current_state();
            const auto t1 = clock::now();
            last_tick_us_ = std::chrono::duration<double, std::micro>(t1 - t0).count();
            maybe_record_trace_(false, false, false, false, false, last_tick_us_);
            ++tick_;
            return false;
        }
    }

    // The simulated-IMU truth feed is the sensor model, not a GNC stage,
    // so it samples at the simulator's tick rate regardless of multi-rate
    // scheduling.  Decoupling sensor sampling from GNC stage rates keeps
    // the sensor-model parity contract (Rule #18 / Rule #29 essentials)
    // intact across single-rate and multi-rate modes.
    if (sim_imu_) {
        sim_imu_->set_truth(truth_accel_body(gnc_snap), Vector3(gnc_snap.angular_velocity),
                            sim_time_us(sim_.time()), imu_temperature_c(sim_snap));
    }

    // Sensor fault injection (J-R7.9.4 — Rule #12 adversarial / Rule #16 reach).
    // Opt-in + sim-time-gated; no fault config ⇒ skipped entirely (bit-exact,
    // Rule #20). Corrupts what the sensors OBSERVE / OUTPUT, never the
    // simulator dynamics. Applied after the IMU truth feed (which reads
    // accel/gyro, unaffected by the gps/mag faults) and before navigation.
    bool gps_dropout_changed_this_tick = false;
    if (faults_.has_value()) {
        const Scalar t = sim_.time();
        const SensorFaultInjection &f = *faults_;

        // GPS dropout — suppress the GPS aiding update over [t_start, t_end].
        // Combines with the per-phase mask above (either source can drop GPS).
        if (f.gps_dropout.enabled && t >= f.gps_dropout.t_start_s && t <= f.gps_dropout.t_end_s) {
            ++gps_dropout_window_ticks_;
            gps_dropout_changed_this_tick = gnc_snap.gps_available;
            gnc_snap.gps_available = false;
            if (gps_dropout_changed_this_tick) {
                ++gps_dropout_changed_ticks_;
            }
        }

        // Mag anomaly — heading bias into the synthesised magnetometer. Only
        // the quaternion the mag update reads is perturbed (apply_heading_bias).
        if (f.mag_anomaly.enabled && t >= f.mag_anomaly.t_start_s) {
            gnc_snap.quaternion =
                apply_heading_bias(gnc_snap.quaternion, f.mag_anomaly.magnitude_deg);
        }

        // IMU faults act on the SimulatedImu output (EKF-family path). No-op
        // when no imu_config was supplied (truth/noisy backends skip this).
        if (sim_imu_) {
            sim_imu_->set_gyro_stuck(f.gyro_stuck.axis,
                                     f.gyro_stuck.enabled && t >= f.gyro_stuck.t_start_s);
            const bool sat_on = f.imu_saturate.enabled && t >= f.imu_saturate.t_start_s &&
                                t <= f.imu_saturate.t_end_s;
            sim_imu_->set_saturation(sat_on, f.imu_saturate.accel_limit_mps2,
                                     f.imu_saturate.gyro_limit_rps);
        }

        // J-FAULT.1.6 — GPS position jump: add a fixed NED offset to the
        // snapshot position when t >= t_start_s. The EKF GPS update reads
        // gnc_snap.position, so the corrupted position flows into the filter.
        if (f.gps_position_jump.enabled && t >= f.gps_position_jump.t_start_s) {
            gnc_snap.position(0) += f.gps_position_jump.delta_n_m;
            gnc_snap.position(1) += f.gps_position_jump.delta_e_m;
            gnc_snap.position(2) += f.gps_position_jump.delta_d_m;
        }

        // J-FAULT.1.7 — Baro drift: accumulate a growing altitude offset.
        // The EKF/UKF/CKF baro update adds s.baro_altitude_offset_m to the
        // altitude measurement, so the filter sees a drifting baro.
        if (f.baro_drift.enabled && t >= f.baro_drift.t_start_s) {
            const Scalar dt_fault = t - f.baro_drift.t_start_s;
            gnc_snap.baro_altitude_offset_m +=
                f.baro_drift.altitude_drift_m_per_s * dt_fault;
        }
    }

    // J-R7.36.7 — Multi-rate dispatch.
    //
    // ``should_fire`` is true for every stage in legacy single-rate mode
    // (no scheduler attached).  In multi-rate mode the ``RateScheduler``
    // decides — and tick 0 always fires every stage so cold-start state
    // propagates through the full chain (see RateScheduler unit tests).
    //
    // When a stage is skipped, its ``*_buf_`` retains the previous
    // tick's value (Zero-Order Hold).  Downstream stages therefore always
    // see a valid command — the cardinal multi-rate property.
    const bool fire_nav = !rates_ || rates_->should_tick_nav(tick_);
    const bool guidance_due =
        !rates_ || rates_->should_tick_guidance(tick_);
    const bool control_due =
        !rates_ || rates_->should_tick_control(tick_);
    const bool allocation_due =
        !rates_ || rates_->should_tick_allocation(tick_);
    // J-GNC-CTRL-START-DELAY (Rule #105) — the M130 launch-guard equivalent.
    // Until sim time reaches t_ctrl the control chain stays UN-fired so no
    // integrator/filter winds up (guidance's alt_int_accum_, the autopilot's
    // PID integrators), exactly like M130 zeroing its filters/integrators on
    // the pad. Nav is intentionally NOT gated — the estimator must keep
    // converging through the delay. control_start_delay_s_ == 0 ⇒ armed from
    // t=0 (bit-exact legacy, Rule #20). Uses the deterministic sim clock,
    // never wall time (Rule #20). Neutral actuators are forced at step 6.
    const bool control_armed = sim_.time() >= control_start_delay_s_;
    const bool fire_guidance =
        control_armed && !wcet_skip_tick && guidance_due;

    // 2. Navigation — produces the state estimate fed into guidance + control.
    if (fire_nav) {
        if (gps_dropout_changed_this_tick && nav_->consumes_gps_aiding()) {
            ++gps_dropout_consumed_nav_updates_;
        }
        nav_buf_ = nav_->update(sim_.time() + wcet_nav_time_offset_s_, gnc_snap);
        ++nav_fires_;
    }
    const gnc::NavigationDiagnostics navigation_diagnostics = nav_->diagnostics_snapshot();
    if (!navigation_diagnostics.state_valid ||
        navigation_diagnostics.health == gnc::NavigationHealth::Failed) {
        navigation_failed_ = true;
        navigation_failure_reason_ = navigation_diagnostics.failure_reason;
        guidance_frame_ = gnc::FlightGuidanceFrame{};
        guid_buf_ = gnc::GuidanceCmd{};
        selected_control_guidance_domain_ =
            gnc::GuidanceOutputDomain::Dynamic;
        selected_oracle_realization_domain_ =
            gnc::GuidanceOutputDomain::Dynamic;
        ctrl_buf_ = gnc::ControlCmd{};
        act_buf_ = gnc::ActuatorCmd{};
        maybe_record_trace_(fire_nav, false, false, false, false, 0.0);
        return false;
    }
    // ``flight_phase`` lives outside the nav backend output and must always
    // reflect the simulator's current truth so downstream phase-gated
    // logic (boost vs coast vs terminal) does not stale-cache across a
    // multi-rate nav skip.
    nav_buf_.flight_phase = sim_.flight_phase();
    // Stage-aware guidance (the Fused Reserve Boost1/Boost2 split) needs the
    // active powered stage that the flat FlightPhase enum hides behind a single
    // PoweredAscent. Mirror it every tick from the mass model (0-based; 0 while
    // pre-separation / single-stage, advancing at each separation). Default 0
    // keeps every legacy law bit-exact (Rule #20).
    nav_buf_.stage_index = sim_.current_stage_idx();

    // J-ATM-UNIFY.2/.6 — air-data fill (default ON since Phase 6). Runs
    // after nav (so the fill reflects the freshest state estimate stamp) and
    // after the flight_phase patch (so consumers see a consistent block).
    // When the accessor returns `valid=true` (finite state + finite ρ/a),
    // `derive_scheduler_air_data` prefers this block over the ISA exp()
    // fallback — closing Rule #108 SSOT for the flight controller.
    // `set_fill_air_data(false)` skips the branch and restores the legacy
    // fallback path bit-exactly (Rule #20).
    if (fill_air_data_) {
        nav_buf_.air_data = sim_.air_data_flight_estimate();
    }
    // Make the sampled-data boundary explicit for every GNC backend. The
    // navigation state and authoritative air-data block remain on tick n;
    // laws that declare PreviousSchedulerTick read q[n-1] from these fields.
    // Observe q[n] only after stamping the predecessor so call ordering cannot
    // accidentally collapse the boundary into a same-tick read.
    nav_buf_.previous_q_dynamic_pa =
        has_previous_scheduler_q_dynamic_pa_
            ? previous_scheduler_q_dynamic_pa_
            : Scalar{0};
    nav_buf_.has_previous_q_dynamic_pa =
        has_previous_scheduler_q_dynamic_pa_;
    const Scalar current_scheduler_q_dynamic_pa =
        gnc::derive_scheduler_air_data(nav_buf_).q_dynamic_pa;
    if (std::isfinite(current_scheduler_q_dynamic_pa) &&
        current_scheduler_q_dynamic_pa >= Scalar{0}) {
        previous_scheduler_q_dynamic_pa_ =
            current_scheduler_q_dynamic_pa;
        has_previous_scheduler_q_dynamic_pa_ = true;
    } else {
        previous_scheduler_q_dynamic_pa_ = Scalar{0};
        has_previous_scheduler_q_dynamic_pa_ = false;
    }

    // 2b. Seeker LOS-rate measurement (MAJOR-A — Zarchan Ch.3 Fig 3.1 homing
    //     loop + Ch.7 sample-rate decoupling). When a seeker model is attached
    //     AND an engagement target exists, replace the guidance law's ideal
    //     geometric ω_LOS with a noisy, two-state-fading-memory-filtered
    //     measurement of the LOS rate (Zarchan Ch.7 — NOT a finite difference).
    //
    //     Sample-clock (J-R7.CH7.4): the seeker has its OWN fixed interval Ts.
    //       * seeker_stride_ > 0 ⇒ sample once every seeker_stride_ ticks
    //         (Ts = seeker_stride_·H, an integer multiple as Zarchan requires),
    //         driving the filter with the FIXED seeker_sample_interval_s_ so β's
    //         noise/lag tradeoff is dt-independent. Between samples nav_buf_
    //         holds the last measured rate (ZOH) — the cardinal sampled-data
    //         property the reference models.
    //       * seeker_stride_ == 0 ⇒ legacy: sample every guidance tick at the
    //         elapsed sim dt (bit-exact pre-J-R7.CH7.4 path).
    //     No-op when no seeker model is attached.
    const bool seeker_should_sample =
        seeker_los_ && target_.has_value() &&
        (seeker_stride_ > 0 ? (tick_ % seeker_stride_ == 0) : fire_guidance);
    // J-R7.CH8.1 — the seeker boresight (missile body +x in NED) for the FOV
    // gate. Body→NED is scalar-first q = [w,x,y,z]; the body-x column of R(q) is
    // computed inline (no throw — the throwing quaternion_to_rotation_matrix is
    // unfit for the tick, Rule #26). Non-finite quat ⇒ a non-finite boresight ⇒
    // acquires() rejects (Rule #12). Only needed when a gating seeker is active.
    Vector3 seeker_boresight_ned = Vector3::UnitX();
    if (seeker_gating_active_) {
        const gnc::StoredVec4 &q = nav_buf_.quat;
        const Scalar w = q[0], x = q[1], y = q[2], z = q[3];
        seeker_boresight_ned = Vector3(Scalar{1} - Scalar{2} * (y * y + z * z),
                                       Scalar{2} * (x * y + w * z), Scalar{2} * (x * z - w * y));
        const Scalar bn = seeker_boresight_ned.norm();
        if (std::isfinite(bn) && bn > Scalar{1e-9}) {
            seeker_boresight_ned /= bn; // renormalise (guards a non-unit quat)
        }
    }
    if (seeker_should_sample) {
        const gnc::TargetState tgt = gnc::target_state_at(*target_, sim_.time());
        const Vector3 missile_pos_ned(gnc_snap.position);
        const Vector3 target_pos_ned(tgt.pos_ned_launch);
        const Vector3 R_ned = target_pos_ned - missile_pos_ned;
        const Vector3 V_rel_ned = Vector3(tgt.vel_ned) - Vector3(gnc_snap.velocity);
        // J-R7.CH8.4 — body-frame LOS for the GIMBAL envelope gate. los_body =
        // Rᵀ(quat)·(R_ned/|R_ned|): each column of R(q) (the body axes expressed
        // in NED) dotted with the NED LOS unit. Computed inline (no throw — the
        // throwing quaternion_to_rotation_matrix is unfit for the tick, Rule
        // #26). Only needed for a gimballed seeker. Defaults to body +x (on-
        // boresight) so gimbal_acquires() is a no-op for a strap-down seeker.
        Vector3 los_body_unit = Vector3::UnitX();
        const Scalar range_for_los = R_ned.norm();
        if (seeker_los_->config().is_gimballed && std::isfinite(range_for_los) &&
            range_for_los > Scalar{1e-9}) {
            const gnc::StoredVec4 &q = nav_buf_.quat;
            const Scalar w = q[0], x = q[1], y = q[2], z = q[3];
            const Vector3 los_ned = R_ned / range_for_los;
            const Vector3 col0(Scalar{1} - Scalar{2} * (y * y + z * z), Scalar{2} * (x * y + w * z),
                               Scalar{2} * (x * z - w * y));
            const Vector3 col1(Scalar{2} * (x * y - w * z), Scalar{1} - Scalar{2} * (x * x + z * z),
                               Scalar{2} * (y * z + w * x));
            const Vector3 col2(Scalar{2} * (x * z + w * y), Scalar{2} * (y * z - w * x),
                               Scalar{1} - Scalar{2} * (x * x + y * y));
            los_body_unit = Vector3(col0.dot(los_ned), col1.dot(los_ned), col2.dot(los_ned));
        }
        // J-SEEKER-ACTIVATION — uncage policy (doctrine gate, layered ON TOP of
        // the physical acquisition below). Latch armed once the activation guard
        // fires; one-way (a seeker doesn't re-cage). Immediate was armed at ctor
        // (LOBL). range_to_go_below uses the slant range available here — active
        // for the seeker (unlike the guidance compute site). FlightPhase::Launch
        // = ordinal 3 latches the TimeSinceIgnition reference (≤ Ts quantised).
        if (!seeker_t_ignition_.has_value() && nav_buf_.flight_phase >= 3) {
            seeker_t_ignition_ = nav_buf_.t;
        }
        if (!seeker_armed_) {
            seeker_armed_ =
                gnc::evaluate_guard(static_cast<gnc::GuidanceGuard>(seeker_activation_guard_),
                                    seeker_activation_value_, nav_buf_, nav_buf_.flight_phase,
                                    gnc::GuardContext{seeker_t_ignition_, R_ned.norm()});
        }
        // J-R7.CH8.1/.4/.5 — ACQUISITION GATE. The seeker measures only when it
        // is ARMED (uncaged) AND all physical gates pass: acquires() (spectral +
        // range bracket + FOV cone + SNR), gimbal_acquires() (gimbal travel
        // envelope, supersedes the FOV cone when gimballed), and transmits()
        // (smoke/countermeasure obscuration). Any failure → no measurement this
        // sample: the held rate (if any) survives for ZOH (coast); if never
        // acquired, held_has_los_rate_meas_ stays false → guidance coasts
        // (seeker_gated). (Rule #27 — structured.)
        const bool acquired = seeker_armed_ && seeker_los_->acquires(R_ned, seeker_boresight_ned) &&
                              seeker_los_->gimbal_acquires(los_body_unit) &&
                              seeker_los_->transmits(missile_pos_ned, target_pos_ned, sim_.time());
        if (acquired) {
            Scalar seeker_dt_s;
            if (seeker_stride_ > 0) {
                // Fixed Ts (Zarchan Ch.7): an exact integer multiple of H, so
                // the filter recursion sees a constant tick-aligned interval.
                seeker_dt_s = seeker_sample_interval_s_;
            } else {
                // Legacy every-tick path: the elapsed sim time since the last
                // sample (nominal sim dt on the first sample).
                seeker_dt_s = sim_.config().dt;
                if (has_seeker_sample_) {
                    const Scalar candidate = sim_.time() - last_seeker_t_s_;
                    // NaN-safe: a non-positive / non-finite delta falls back to
                    // the nominal sim dt rather than corrupting the interval.
                    // J-R7.CH8.5 — a BREAK-LOCK → RE-ACQUIRE gap (the seeker was
                    // gated for many ticks by FOV/range/SNR/spectral/gimbal/smoke
                    // then re-acquired) makes `candidate` the whole blackout
                    // span, which can exceed the two-state filter's valid dt
                    // envelope and trip its assertion. Cap it at the filter's
                    // max valid step: a long re-acquisition is treated as one
                    // max-interval sample (the filter re-converges from there).
                    // Bit-exact for any run without a gap (candidate == dt <
                    // the cap), so every pre-J-R7.CH8.x baseline is preserved.
                    if (std::isfinite(candidate) && candidate > Scalar{0}) {
                        seeker_dt_s = std::min(candidate, gnc::kFadingMemoryDtMaxS);
                    }
                }
            }
            const Vector3 los_rate_ned =
                seeker_los_->measure(R_ned, V_rel_ned, seeker_dt_s, seeker_rng_);
            held_los_rate_meas_ned_ =
                gnc::StoredVec3(los_rate_ned.x(), los_rate_ned.y(), los_rate_ned.z());
            held_has_los_rate_meas_ = true;
            last_seeker_t_s_ = sim_.time();
            has_seeker_sample_ = true;
            ++seeker_fires_;

            // J-R7.CH7.5 (Zarchan Ch.7 Listing 7.4) — target-maneuver estimator.
            // Pseudo-measurement = range × the seeker's RAW measured LOS unit (≈
            // the relative position, corrupted by the same LOS noise). The known
            // missile acceleration is the previous guidance command (guid_buf_
            // holds the last tick's command — guidance fires AFTER this block).
            if (target_maneuver_est_) {
                const Scalar range_m = R_ned.norm();
                if (std::isfinite(range_m) && range_m > Scalar{0}) {
                    const Vector3 rel_pos_meas = range_m * seeker_los_->last_los_unit_meas();
                    const Vector3 missile_accel = guid_buf_.has_accel_cmd
                                                      ? Vector3(guid_buf_.accel_cmd_ned)
                                                      : Vector3::Zero();
                    const Vector3 a_t_est =
                        target_maneuver_est_->update(rel_pos_meas, missile_accel, seeker_dt_s);
                    held_target_accel_est_ned_ =
                        gnc::StoredVec3(a_t_est.x(), a_t_est.y(), a_t_est.z());
                    held_has_target_accel_est_ = true;
                }
            }
        }
    }

    // Zero-Order Hold: re-stamp the most recent measured LOS rate onto nav_buf_
    // EVERY tick the seeker is active. nav_->update() above returns a fresh
    // NavState that does not carry the measurement, so without this the held
    // rate would be lost on every non-sample tick (stride mode) — guidance must
    // see the last sample held until the next one (Zarchan Ch.7 sampled-data
    // loop). In legacy every-tick mode the seeker just sampled above, so this is
    // bit-exact (it re-stamps the value the block above just computed).
    if (held_has_los_rate_meas_) {
        nav_buf_.los_rate_meas_ned = held_los_rate_meas_ned_;
        nav_buf_.has_los_rate_meas = true;
    }
    // J-R7.CH8.1 — flag a GATING seeker so guidance coasts (not ideal-truth
    // fallback) when it has no lock. Stamped every tick a gating seeker is
    // active, independent of whether it currently holds a measurement.
    nav_buf_.seeker_gated = seeker_gating_active_;
    // J-R7.CH7.5 — same ZOH for the estimated target acceleration so APN/OPN
    // see the held estimate between seeker samples.
    if (held_has_target_accel_est_) {
        nav_buf_.target_accel_est_ned = held_target_accel_est_ned_;
        nav_buf_.has_target_accel_est = true;
    }

    // 3..5. One shared flight transaction. The simulator scheduler supplies
    // due flags and the plant adapter supplies the estimated-navigation frame;
    // validation, phase/time authority, stage order, ZOH and neutralization are
    // identical to firmware inside FlightExecutive.
    gnc::FlightInputFrame executive_input;
    executive_input.navigation = &nav_buf_;
    executive_input.target = &target_;
    executive_input.phase =
        gnc::make_flight_phase_frame(sim_.flight_phase_status());
    executive_input.navigation_sample_time_s = nav_buf_.t;
    executive_input.navigation_generation = navigation_diagnostics.reset_count;
    executive_input.navigation_generation_valid = true;
    executive_input.valid = true;

    gnc::FlightCycleContext executive_cycle;
    executive_cycle.monotonic_time_s = sim_.time();
    executive_cycle.cycle_index = static_cast<std::uint64_t>(tick_);
    // A runner instance is one explicit process-local boot/session epoch. It is
    // never serialized as board reboot evidence.
    executive_cycle.boot_epoch = 1u;
    executive_cycle.boot_epoch_valid = true;
    executive_cycle.guidance_due = guidance_due;
    executive_cycle.control_due = !ideal_guidance_tracking_ && control_due;
    executive_cycle.allocation_due =
        !ideal_guidance_tracking_ && allocation_due;
    executive_cycle.deadline_missed = wcet_skip_tick;

    const gnc::FlightExecutiveExecution executive_execution =
        flight_executive_->execute(
            executive_input, executive_cycle, flight_output_);
    if (!executive_execution.ok()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "ClosedLoopRunner: shared flight executive rejected cycle"));
    }
    if (executive_execution.guidance_executed) {
        ++guidance_fires_;
    }
    if (executive_execution.pipeline.controller_executed) {
        ++control_fires_;
    }
    if (executive_execution.pipeline.allocator_executed) {
        ++allocation_fires_;
    }

    // Design-only ideal feasibility rollout (non-prescribed): the guidance
    // law owns the trial command; controller/allocation/actuator outputs are
    // causally excluded.  For an
    // alternatives contract, the law's declared native reference domain is
    // selected explicitly when the oracle can realize it.  If that semantic
    // objective is a setpoint (for example boost-alt-hold altitude), the law's
    // own declared acceleration/attitude realization is selected instead;
    // this is not an invented adapter. Acceleration references retain a
    // velocity-aligned attitude while the simulator realizes their normal-
    // acceleration command exactly. Unsupported domains fail loud.
    // @req SR-SIM-GUI-REF-ORACLE-001
    if (ideal_guidance_tracking_) {
        selected_control_guidance_domain_ =
            gnc::GuidanceOutputDomain::Dynamic;
        selected_oracle_realization_domain_ =
            gnc::GuidanceOutputDomain::Dynamic;
        const gnc::GuidanceOutputDomain active_domains =
            guidance_frame_.active_domains;
        const gnc::GuidanceOutputComposition active_composition =
            guidance_frame_.active_composition;
        const gnc::GuidanceOutputDomain reference_domain =
            guidance_frame_.preferred_output_domain;
        if (active_composition == gnc::GuidanceOutputComposition::Compound) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Ideal guidance oracle does not support compound command domains"));
        }
        const gnc::GuidanceOutputDomain oracle_supported =
            gnc::GuidanceOutputDomain::AccelerationNed |
            gnc::GuidanceOutputDomain::AttitudeQuaternion;
        gnc::GuidanceOutputDomain realization_domain = reference_domain;
        if (active_composition == gnc::GuidanceOutputComposition::Alternatives &&
            !gnc::guidance_output_domain_is_subset(reference_domain,
                                                    oracle_supported)) {
            if (gnc::guidance_output_domain_contains(
                    active_domains, gnc::GuidanceOutputDomain::AccelerationNed)) {
                realization_domain = gnc::GuidanceOutputDomain::AccelerationNed;
            } else if (gnc::guidance_output_domain_contains(
                           active_domains,
                           gnc::GuidanceOutputDomain::AttitudeQuaternion)) {
                realization_domain =
                    gnc::GuidanceOutputDomain::AttitudeQuaternion;
            }
        }
        if (realization_domain == gnc::GuidanceOutputDomain::Dynamic ||
            !gnc::guidance_output_domain_is_subset(realization_domain,
                                                   oracle_supported)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Ideal guidance oracle cannot realize the declared reference "
                "output domain (stage=contract,t_s=" +
                std::to_string(sim_.time()) + ",flight_phase=" +
                std::to_string(nav_buf_.flight_phase) + ",active_domains=" +
                std::to_string(static_cast<std::uint16_t>(active_domains)) +
                ",active_composition=" +
                std::to_string(static_cast<std::uint8_t>(active_composition)) +
                ",reference_domain=" +
                std::to_string(static_cast<std::uint16_t>(reference_domain)) +
                ",guidance_executed=" +
                std::to_string(executive_execution.guidance_executed ? 1 : 0) +
                ",guidance_inhibited=" +
                std::to_string(executive_execution.guidance_inhibited ? 1 : 0) +
                ")"));
        }
        selected_oracle_realization_domain_ = realization_domain;
        // Record the exact command channel the configured controller would
        // consume without executing that controller.  This is reference
        // metadata, not a control tick.  A no-control/pass-through backend has
        // an empty input contract and therefore truthfully leaves the mask at
        // Dynamic instead of impersonating the oracle realization channel.
        const gnc::GuidanceOutputDomain available_controller_domains =
            gnc::guidance_command_output_domains(guid_buf_);
        if (available_controller_domains !=
            gnc::GuidanceOutputDomain::Dynamic) {
            const gnc::AutopilotGuidanceInputContract input_contract =
                autopilot_->guidance_input_contract(nav_buf_.flight_phase);
            bool has_compatible_controller_input = false;
            if (active_composition == gnc::GuidanceOutputComposition::Single) {
                has_compatible_controller_input =
                    available_controller_domains == active_domains &&
                    gnc::guidance_output_domain_is_subset(
                        active_domains, input_contract.accepted_domains);
            } else if (active_composition ==
                       gnc::GuidanceOutputComposition::Alternatives) {
                for (std::size_t i = 0u;
                     i < static_cast<std::size_t>(
                             input_contract.alternative_priority_count);
                     ++i) {
                    const gnc::GuidanceOutputDomain candidate =
                        input_contract.alternative_priority[i];
                    if (gnc::guidance_output_domain_contains(
                            active_domains, candidate) &&
                        gnc::guidance_output_domain_contains(
                            available_controller_domains, candidate)) {
                        has_compatible_controller_input = true;
                        break;
                    }
                }
            }
            if (has_compatible_controller_input) {
                selected_control_guidance_domain_ =
                    gnc::select_autopilot_guidance_input_domain(
                        input_contract, active_domains, active_composition,
                        available_controller_domains);
            }
        }
        const gnc::GuidanceCmd oracle_cmd =
            gnc::canonicalize_guidance_command(
                guid_buf_, active_domains, active_composition,
                active_composition == gnc::GuidanceOutputComposition::Alternatives
                    ? realization_domain
                    : gnc::GuidanceOutputDomain::Dynamic);
        const gnc::GuidanceOutputDomain oracle_domains =
            gnc::guidance_command_output_domains(oracle_cmd);
        if (oracle_domains == gnc::GuidanceOutputDomain::Dynamic) {
            // A physically valid law may intentionally coast during rail
            // departure before its minimum-air-speed gate opens.  Its declared
            // realization channel is still explicit, so preserve the current
            // attitude and apply no ideal normal acceleration for this tick.
            // A true no-command/Dynamic contract was rejected above.
            sim_.set_design_ideal_guidance_tracking(
                nav_buf_.quat, Vector3::Zero(), false);
            ctrl_buf_ = gnc::ControlCmd{};
            act_buf_ = gnc::ActuatorCmd{};
        } else {
            if ((oracle_domains & oracle_supported) != oracle_domains) {
                JIHAD_THROW_OR_TRAP(std::invalid_argument(
                    "Ideal guidance oracle cannot realize the declared "
                    "reference output domain (stage=command,t_s=" +
                    std::to_string(sim_.time()) + ",flight_phase=" +
                    std::to_string(nav_buf_.flight_phase) +
                    ",oracle_domains=" +
                    std::to_string(static_cast<std::uint16_t>(oracle_domains)) +
                    ")"));
            }
            Vector4 desired_quat = nav_buf_.quat;
            if (oracle_cmd.has_quat_cmd) {
                desired_quat = oracle_cmd.quat_cmd;
            } else {
                const Vector3 velocity_ned(nav_buf_.vel_ned);
                const Scalar speed_m_s = velocity_ned.norm();
                const Matrix3 body_to_ned =
                    math::quaternion_to_rotation_matrix(desired_quat);
                const Scalar forward_speed_m_s =
                    velocity_ned.dot(body_to_ned.col(0));
                if (velocity_ned.allFinite() && std::isfinite(speed_m_s) &&
                    std::isfinite(forward_speed_m_s) &&
                    speed_m_s >= kIdealTrackingVelocityAlignMinSpeedMps &&
                    forward_speed_m_s > Scalar{0}) {
                    desired_quat = gnc::quat_from_body_x(velocity_ned, nav_buf_.quat);
                }
            }
            sim_.set_design_ideal_guidance_tracking(
                desired_quat, Vector3(oracle_cmd.accel_cmd_ned),
                oracle_cmd.has_accel_cmd);
            ctrl_buf_ = gnc::ControlCmd{};
            act_buf_ = gnc::ActuatorCmd{};
        }
    } else {
        selected_oracle_realization_domain_ =
            gnc::GuidanceOutputDomain::Dynamic;
        if (executive_execution.pipeline.guidance_direct_fin) {
            selected_control_guidance_domain_ =
                gnc::GuidanceOutputDomain::Dynamic;
        }
        if (executive_execution.pipeline.controller_executed) {
            selected_control_guidance_domain_ =
                executive_execution.pipeline.selected_control_domain;
        }
    }

    // Skip-mode models a missed FCS cycle, not a normal multi-rate hold.  A
    // held actuator command would contradict the operator contract, so force
    // the controller and allocator outputs neutral for the affected tick.
    // Deadline-miss neutralization is owned by FlightExecutive; this block is
    // intentionally absent so simulation and firmware cannot drift here.

    // Legacy controller-clipping mirror.  Allocator saturation is published
    // independently from ActuatorCmd::meta["saturated"] in GncTraceSample;
    // do not fold it into this field or infer one layer from the other.
    sat_ = ctrl_buf_.saturated;

    // 6. Forward the fin command into the simulator. Map the StoredVec4
    //    (Eigen vector with DontAlign) into a std::array<Scalar, 4> as
    //    required by Simulator::step.
    // J-GNC-CTRL-START-DELAY (Rule #105) — during the control-start delay the
    // chain is un-fired (above), so act_buf_ still holds its neutral cold-start
    // value; forcing {0,0,0,0} here makes the neutral output explicit and
    // covers BOTH paths (direct-fin ZOH + cascade), matching the M130 launch
    // guard's zero return. control_armed==true ⇒ verbatim legacy (Rule #20).
    std::array<Scalar, 4> fin_cmd{};
    if (control_armed) {
        for (int i = 0; i < 4; ++i) {
            fin_cmd[i] = act_buf_.fin_deflections[i];
        }
    }

    // J-R3.6.7 + J-R7.RCS-ALLOC-FIX — Forward RCS firing pulses to the
    // Simulator when a ColdGasRcsModel was attached. The allocator
    // (e.g. RCSAllocator or BangBangAllocator) writes per-thruster
    // on/off bits into ``act_buf_.rcs_pulses`` as an Eigen::VectorXd;
    // we convert to ``std::vector<bool>`` for the Simulator API.
    //
    // Rule #26 (Real-Time Bounded Execution, F22) closure: the buffer
    // is a member (``rcs_pulses_buf_``) instead of a per-tick local.
    // The first tick after the RCS model attaches grows the vector to
    // ``act_buf_.rcs_pulses.size()`` (one allocation, hidden inside
    // ``assign``); every subsequent tick just overwrites the existing
    // bits — zero heap touch, deterministic WCET. Pre-fix the local
    // ``std::vector<bool> pulses(n, false)`` issued ``new`` + ``delete``
    // on every tick, causing fragmentation drift the unit tests could
    // not see (tick #1 was always the measurement). The dual size guard
    // handles the legitimate-but-rare hot-swap case (a future caller
    // attaches a second RCS model with a different thruster count).
    //
    // ``Simulator::set_rcs_command`` itself is allocation-free for the
    // size-match path — it pre-sized ``rcs_command_`` in
    // ``attach_rcs_model`` (simulator.cpp:1328) and the copy-assign on
    // a size-matched ``std::vector<bool>`` doesn't grow the storage.
    //
    // @req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RES-001 (Rule #26 / F22)
    if (sim_.has_rcs_model() && act_buf_.rcs_pulses.size() > 0) {
        const std::size_t n = static_cast<std::size_t>(act_buf_.rcs_pulses.size());
        if (rcs_pulses_buf_.size() != n) {
            // First tick after RCS attach (the lifecycle invariant), or
            // a (currently impossible) hot-swap to a different thruster
            // count. Either way ``assign`` is the canonical one-shot
            // grow — subsequent ticks fall through to the bit overwrite
            // below with zero allocations.
            rcs_pulses_buf_.assign(n, false);
        }
        for (Eigen::Index i = 0; i < act_buf_.rcs_pulses.size(); ++i) {
            rcs_pulses_buf_[static_cast<std::size_t>(i)] = act_buf_.rcs_pulses(i) > 0.5;
        }
        sim_.set_rcs_command(rcs_pulses_buf_);
    }

    // J-AIR.GNC.REALIZE.2 — feed the engagement target's current NED position to
    // the simulator so its flight-phase manager can hand off to terminal homing
    // by RANGE (near the target), not altitude alone. target_state_at resolves a
    // moving target to this instant; a stationary ground target passes through.
    // Only NED-frame targets feed it (lat/lon would need geodesy here) — others
    // leave the range +∞ ⇒ the altitude-only handoff (Rule #36, no guess).
    if (target_.has_value()) {
        const gnc::TargetState tgt = gnc::target_state_at(*target_, sim_.time());
        if (tgt.has_pos_ned_launch) {
            sim_.set_terminal_target_ned(Vector3(tgt.pos_ned_launch));
        }
    }

    // A direct-fin producer owns both the fin command and phase-dependent
    // actuator dynamics on that command path. Its MissionMode therefore wins
    // while direct-fin authority is active. The ordinary separated
    // guidance->autopilot->allocator path clears the override and remains
    // governed by FlightPhaseManager exactly as before.
    const bool direct_fin_authority =
        guid_buf_.has_fin_cmd_direct || ctrl_buf_.has_fin_cmd_direct;
    if (direct_fin_authority) {
        sim_.set_direct_fin_actuator_terminal_mode(
            guid_buf_.mode == gnc::MissionMode::Terminal);
    } else {
        sim_.clear_direct_fin_actuator_terminal_mode();
    }

    // J-ATH.2.2 — speed-hold autothrottle. Active ONLY when (a) the operator
    // opted in AND (b) the live propulsion source is air-breathing (Rule #18 —
    // a rocket has no throttle to modulate; the gate also makes this a no-op for
    // every ballistic preset, preserving bit-exact legacy, Rule #20) AND (c) the
    // missile is flying past the launch constraint (FlightPhase ≥ PoweredAscent
    // = 4) — covering both a powered cruise climbing under thrust and an
    // air-dropped sustainer that enters at CoastAscent (6).
    //
    // J-ATM-F1 (2026-07-13, Rule #101/#108/#23) — the Mach fed to the PI law is
    // derived from the NAV state through `derive_scheduler_air_data` — the SAME
    // chokepoint the scheduled controllers, the allocators and the on-board
    // 250 Hz control task (flight_tasks.cpp) use. Pre-fix this line consumed
    // `sim_snap.mach` = |v_air| / a_table(h_true): a WIND-relative, truth-table
    // Mach that no pitot-less board can ever reproduce (the flight hardware
    // has only ground speed + baro/GPS altitude) — so the Mach-hold validated
    // in sim was not the Mach-hold the board executes (SS→F violation, F108).
    // Truth `sim_snap.mach` stays telemetry/diagnostic-only. The ground-speed
    // derivation is wind-blind BY DESIGN (declared no-pitot limitation — see
    // MOCK_DEBT::autothrottle-mach-wind-blind-no-pitot); the physics still
    // applies wind-relative forces, so the closed loop faithfully includes the
    // wind-induced hold error the real vehicle would fly.
    //
    // Datum (J-BOOST-ALT-HOLD-DATUM pattern): on the flat-NED path nav.alt is
    // PAD-relative while the physics flies in site air ⇒ add the surveyed
    // launch-site altitude; on the ECEF/long-range path (has_altitude_msl)
    // nav.alt is already true MSL ⇒ offset 0. This mirrors navigation.cpp's
    // own per-path datum choice — app.py wires the sim origin mode and the
    // nav long_range_mode from the same flag.
    if (autothrottle_.has_value() && sim_.propulsion_is_air_breathing() &&
        sim_.flight_phase() >= static_cast<int>(dynamics::FlightPhase::PoweredAscent)) {
        const Scalar autothrottle_alt_offset_m =
            sim_snap.has_altitude_msl ? Scalar{0} : sim_.config().launch_altitude_m;
        const gnc::SchedulerAirData autothrottle_air =
            gnc::derive_scheduler_air_data_at_boundary(
                nav_buf_,
                gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick,
                autothrottle_alt_offset_m);
        const Scalar throttle = autothrottle_->compute(autothrottle_air.mach, sim_.config().dt);
        sim_.set_throttle(throttle);
    }

    const bool simulator_keep_running = sim_.step(fin_cmd);
    bool keep_running = simulator_keep_running;

    if (monitor_target_intercept) {
        const Scalar intercept_step_duration_s = sim_.time() - intercept_step_start_time_s;
        const gnc::TargetState target_at_end = gnc::target_state_at(*target_, sim_.time());
        const Vector3 target_pos_end_m(target_at_end.pos_ned_launch);
        const Vector3 target_vel_end_m_s(target_at_end.vel_ned);
        const Vector3 missile_pos_end_m(sim_.snapshot().pos_ned);
        const Vector3 missile_vel_end_m_s(sim_.snapshot().vel_ned);
        if (!target_pos_end_m.allFinite() || !target_vel_end_m_s.allFinite()) {
            JIHAD_THROW_OR_TRAP(
                std::runtime_error("ClosedLoopRunner: target intercept state became non-finite"));
        }
        if (missile_pos_end_m.allFinite() && missile_vel_end_m_s.allFinite() &&
            std::isfinite(intercept_step_duration_s) && intercept_step_duration_s > Scalar{0}) {
            // Missile motion is reconstructed by cubic Hermite from the actual
            // integrator endpoint position+velocity. Target motion is evaluated
            // from its authored closed form at every isolation sample (including
            // Weave/Vertical-S), so a curved enter+exit between endpoints cannot
            // collapse to the old straight chord.
            const auto relative_state_at_fraction =
                [&](Scalar fraction) -> RelativeKinematicSample {
                const RelativeKinematicSample missile = cubic_hermite_relative_state(
                    intercept_missile_start_pos_m, intercept_missile_start_vel_m_s,
                    missile_pos_end_m, missile_vel_end_m_s, intercept_step_duration_s, fraction);
                if (!missile.valid)
                    return RelativeKinematicSample{};
                const Scalar sample_time_s =
                    intercept_step_start_time_s + fraction * intercept_step_duration_s;
                const gnc::TargetState target_now = gnc::target_state_at(*target_, sample_time_s);
                RelativeKinematicSample relative;
                relative.position = Vector3(target_now.pos_ned_launch) - missile.position;
                relative.velocity = Vector3(target_now.vel_ned) - missile.velocity;
                relative.valid = relative.position.allFinite() && relative.velocity.allFinite();
                return relative;
            };
            const SphereEntry entry = first_sphere_entry(
                relative_state_at_fraction, intercept_radius_m_, intercept_step_duration_s);
            if (!entry.input_valid) {
                JIHAD_THROW_OR_TRAP(
                    std::runtime_error("ClosedLoopRunner: cubic-Hermite target entry could not be "
                                       "resolved from finite bounded input"));
            }
            if (entry.entered) {
                // Rewind the just-completed simulator step to the first physical
                // sphere entry. This also replaces a full-step history row, so
                // neither telemetry nor a subsequent step can pass the target.
                sim_.finalize_last_step_at_fraction(entry.fraction);
                const gnc::TargetState target_at_entry =
                    gnc::target_state_at(*target_, sim_.time());
                const Scalar range_at_entry_m =
                    (Vector3(target_at_entry.pos_ned_launch) - sim_.snapshot().pos_ned).norm();
                if (!std::isfinite(range_at_entry_m)) {
                    JIHAD_THROW_OR_TRAP(
                        std::runtime_error("ClosedLoopRunner: terminal intercept range became "
                                           "non-finite"));
                }
                constexpr Scalar kRangeVerificationAbsToleranceM = Scalar{1e-6};
                const Scalar range_verification_tolerance_m =
                    kRangeVerificationAbsToleranceM + Scalar{64} *
                                                          std::numeric_limits<Scalar>::epsilon() *
                                                          (intercept_radius_m_ + range_at_entry_m);
                if (std::abs(range_at_entry_m - intercept_radius_m_) >
                    range_verification_tolerance_m) {
                    JIHAD_THROW_OR_TRAP(
                        std::logic_error("ClosedLoopRunner: terminal state does not lie on the "
                                         "configured target success radius"));
                }
                miss_.has_target = true;
                miss_.target_reached = true;
                miss_.time_of_target_reach_s = sim_.time();
                miss_.range_at_target_reach_m = range_at_entry_m;
                if (range_at_entry_m < miss_.min_range_m) {
                    miss_.min_range_m = range_at_entry_m;
                }
                termination_reason_ = ClosedLoopTerminationReason::TargetIntercept;
                keep_running = false;
            }
        } else if (simulator_keep_running) {
            // The underlying simulator claims it can continue despite a
            // poisoned position: fail loudly instead of silently losing the
            // enabled target termination contract.
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "ClosedLoopRunner: missile intercept position became non-finite"));
        }
    }

    if (!keep_running && termination_reason_ == ClosedLoopTerminationReason::None) {
        termination_reason_ = ClosedLoopTerminationReason::Simulator;
    }

    // Update budget gauge + append the downsampled closed-loop command trace.
    const auto t1 = clock::now();
    last_tick_us_ = std::chrono::duration<double, std::micro>(t1 - t0).count();
    const bool controller_executed =
        executive_execution.pipeline.controller_executed;
    const bool allocator_executed =
        executive_execution.pipeline.allocator_executed;
    maybe_record_trace_(fire_nav, executive_execution.guidance_executed,
                        controller_executed, allocator_executed,
                        keep_running, last_tick_us_);
    ++tick_;
    return keep_running;
}

void ClosedLoopRunner::run() {
    // Tight loop — no Python callbacks, no allocations beyond what the
    // backend implementations themselves perform.
    while (step()) {
        // intentionally empty
    }
}

bool ClosedLoopRunner::run_interruptible(
    const RunCancellationToken& cancellation) {
    while (true) {
        if (cancellation.cancellation_requested()) {
            return false;
        }
        if (!step()) {
            return true;
        }
    }
}

void ClosedLoopRunner::reset_counters() noexcept {
    tick_ = 0;
    last_tick_us_ = 0.0;
    sat_ = false;
    // J-R7.36.7 — reset multi-rate fire counters too so a fresh scenario
    // run starts from a known zero baseline (useful for parity tests that
    // compare expected vs actual fire counts after N ticks).
    nav_fires_ = 0;
    guidance_fires_ = 0;
    control_fires_ = 0;
    allocation_fires_ = 0;
    wcet_affected_ticks_ = 0;
    wcet_skip_ticks_ = 0;
    wcet_nav_time_offset_s_ = Scalar{0};
    gps_dropout_window_ticks_ = 0;
    gps_dropout_changed_ticks_ = 0;
    gps_dropout_consumed_nav_updates_ = 0;
    trace_.clear();
    last_trace_t_ = static_cast<Scalar>(-1e9);
    navigation_failed_ = false;
    navigation_failure_reason_ = gnc::NavigationFailureReason::None;
    selected_control_guidance_domain_ =
        gnc::GuidanceOutputDomain::Dynamic;
    selected_oracle_realization_domain_ =
        gnc::GuidanceOutputDomain::Dynamic;
    flight_output_ = gnc::FlightOutputFrame{};
    previous_scheduler_q_dynamic_pa_ = Scalar{0};
    has_previous_scheduler_q_dynamic_pa_ = false;
    nav_buf_.previous_q_dynamic_pa = Scalar{0};
    nav_buf_.has_previous_q_dynamic_pa = false;
    // Reset CPA tracking so a re-used runner starts a fresh engagement.
    miss_ = EngagementMiss{};
    was_closing_ = false;
    prev_rel_pos_m_ = gnc::StoredVec3::Zero();
    prev_rel_vel_m_s_ = gnc::StoredVec3::Zero();
    prev_rdotv_ = Scalar{0};
    has_prev_cpa_sample_ = false;
    cpa_from_bracket_ = false;
    termination_reason_ = ClosedLoopTerminationReason::None;
    // Reset the seeker sample history + two-state filter so a re-used runner
    // restarts a fresh measurement history (the boresight bias is retained
    // inside the model — it is a fixed sensor property, not per-engagement
    // state). seeker_stride_ / seeker_sample_interval_s_ are config-derived
    // (computed in the ctor) and intentionally NOT reset here.
    has_seeker_sample_ = false;
    last_seeker_t_s_ = 0.0;
    seeker_fires_ = 0; // J-R7.CH8.1 — now counts ACQUIRED samples (gated)
    held_los_rate_meas_ned_ = gnc::StoredVec3::Zero();
    held_has_los_rate_meas_ = false;
    held_target_accel_est_ned_ = gnc::StoredVec3::Zero();
    held_has_target_accel_est_ = false;
    if (seeker_los_) {
        seeker_los_->reset();
    }
    if (target_maneuver_est_) {
        target_maneuver_est_->reset();
    }
}

} // namespace jihad::sim
