/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/truth_navigation.cpp — TruthNavigation + NoisyTruthNavigation.
//
// CATEGORY: design_only
//
// J-R7.9.7 — Split from navigation.cpp so that the flight binary
// (jihad_core_flight) contains ONLY real estimator backends
// (EKF15/EKF22/UKF15/CKF15). Truth-passthrough and noisy-truth are
// simulation-only and belong in jihad_core (design superset).
//
// @req SR-SIM-SENSOR-IMU-001
// @req SR-SIM-SENSOR-GPS-001
// @req SR-SIM-SENSOR-MAG-001

#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/registry.hpp"
#include "jihad/math/quaternion.hpp"

#include <cmath>

// ===========================================================================
// J-AUDIT-GREEN (2026-07-04) — registry registrations for the sim-only
// oracles, MOVED here from algorithm_registrations.cpp (flight_optional).
// Keeping them in the flight TU pulled the TruthNavigation vtable +
// NoisyTruthNavigation ctor into libjihad_core_flight.a — the last
// flight→design symbol edges in the ARM archive. The board's nav table
// (embedded/firmware/flight_bindings.cpp) deliberately refuses `truth` /
// `noisy` (J-PIPELINE.E2E.8.1); host consumers keep them via the
// force_link_truth_navigation_registrations() anchor below.
// ===========================================================================

JIHAD_REGISTER_NAV(jihad::gnc::TruthNavigation, "truth",
    .display_name = "Truth",
    .description = "Perfect-state oracle (sim only — never on flight hardware).",
    .reference = "",
    .dal = jihad::gnc::DalLevel::D,
    .availability = jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object()
);

JIHAD_REGISTER_NAV(jihad::gnc::NoisyTruthNavigation, "noisy",
    .display_name = "Noisy truth",
    .description = "Truth + Gaussian noise — parity sentinel.",
    .reference = "",
    .dal = jihad::gnc::DalLevel::C,
    .availability = jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object()
);

namespace jihad::gnc {

// Force-link anchor — same trick as force_link_algorithm_registrations():
// calling it from the pybind module / registry tests guarantees this TU's
// static-init registrations are linked in from the design archive.
void force_link_truth_navigation_registrations() {
    volatile int dummy = 0;
    (void)dummy;
}

}  // namespace jihad::gnc

namespace jihad::gnc {

// ===========================================================================
// TruthNavigation — returns simulator ground truth as-is.
// ===========================================================================
NavState TruthNavigation::update(Scalar t, const SimSnapshot& s) {
    NavState ns;
    ns.t = t;
    ns.quat = s.quaternion;
    ns.omega_body = s.angular_velocity;
    ns.mass = s.mass;
    ns.thrust = s.thrust;
    if (s.has_actuator_positions) {
        ns.actuator_positions = s.actuator_positions;
        ns.has_actuator_positions = true;
    }
    if (s.has_accel_body) {
        ns.accel_body = s.accel_body;
        ns.has_accel_body = true;
    }

    if (long_range_mode_ && s.has_vel_ned_launch) {
        ns.vel_ned = s.vel_ned_launch;
        ns.pos_ned = s.position;
    } else {
        ns.pos_ned = s.position;
        ns.vel_ned = s.velocity;
    }

    if (long_range_mode_ && s.has_altitude_km) {
        ns.alt = s.altitude_km * 1000.0;
    } else {
        ns.alt = -ns.pos_ned(2);
    }
    return ns;
}

// ===========================================================================
// NoisyTruthNavigation (J-R7.9.5 — delegates sensor-noise generation to
// design-only helpers under core_cpp/src/sim/sensor_models/).
//
// RNG call ORDER per tick (parity contract):
//   1. GpsModel::sample        →  6 RNG calls (only when not rate-gated)
//   2. MagModel::corrupt_quat  →  4 RNG calls
//   3. ImuModel::corrupt       →  6 RNG calls (gyro then accel)
//   4. Long-range vel branch   →  3 RNG calls (when triggered)
// ===========================================================================

namespace sm = jihad::sim::sensor_models;

namespace {
sm::ImuConfig make_imu_cfg(const NoisyTruthConfig& cfg) {
    sm::ImuConfig out;
    out.sig_accel_bias_x = cfg.sig_accel_bias_x;
    out.sig_accel_bias_y = cfg.sig_accel_bias_y;
    out.sig_accel_bias_z = cfg.sig_accel_bias_z;
    out.sig_gyro_bias_x  = cfg.sig_gyro_bias_x;
    out.sig_gyro_bias_y  = cfg.sig_gyro_bias_y;
    out.sig_gyro_bias_z  = cfg.sig_gyro_bias_z;
    out.sig_accel_noise  = cfg.sig_accel_noise;
    out.sig_gyro_noise   = cfg.sig_gyro_noise;

    out.accel_scale_factor_x = cfg.accel_scale_factor_x;
    out.accel_scale_factor_y = cfg.accel_scale_factor_y;
    out.accel_scale_factor_z = cfg.accel_scale_factor_z;
    out.gyro_scale_factor_x  = cfg.gyro_scale_factor_x;
    out.gyro_scale_factor_y  = cfg.gyro_scale_factor_y;
    out.gyro_scale_factor_z  = cfg.gyro_scale_factor_z;

    out.accel_nonortho_xy = cfg.accel_nonortho_xy;
    out.accel_nonortho_xz = cfg.accel_nonortho_xz;
    out.accel_nonortho_yz = cfg.accel_nonortho_yz;
    out.gyro_nonortho_xy  = cfg.gyro_nonortho_xy;
    out.gyro_nonortho_xz  = cfg.gyro_nonortho_xz;
    out.gyro_nonortho_yz  = cfg.gyro_nonortho_yz;

    out.gyro_g_sens_x = cfg.gyro_g_sens_x;
    out.gyro_g_sens_y = cfg.gyro_g_sens_y;
    out.gyro_g_sens_z = cfg.gyro_g_sens_z;

    out.accel_bias_drift_per_c = cfg.accel_bias_drift_per_c;
    out.gyro_bias_drift_per_c  = cfg.gyro_bias_drift_per_c;

    out.gyro_bias_rw_density  = cfg.gyro_bias_rw_density;
    out.accel_bias_rw_density = cfg.accel_bias_rw_density;

    // J-R-SENSOR-2 — bandwidth IIR (Bachmann §3.4). Default 0 ⇒ disabled.
    out.bandwidth_hz = cfg.imu_bandwidth_hz;
    out.update_rate_hz = cfg.imu_update_hz;
    out.accel_limit_m_s2 = cfg.imu_accel_limit_m_s2;
    out.gyro_limit_rad_s = cfg.imu_gyro_limit_rad_s;

    // J-SENSOR-FAULT-INJECTION — forward the IMU-side fault hooks (Rule #12).
    // Defaults (std::nullopt) ⇒ identity pipeline, bit-exact RNG (Rule #20).
    out.gyro_stuck_fault    = cfg.gyro_stuck_fault;
    out.imu_saturate_fault  = cfg.imu_saturate_fault;
    // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk forwarding.
    out.imu_bias_walk_fault = cfg.imu_bias_walk_fault;
    return out;
}

sm::GpsConfig make_gps_cfg(const NoisyTruthConfig& cfg) {
    sm::GpsConfig out;
    out.sig_pos_noise = cfg.sig_pos_noise;
    out.sig_vel_noise = cfg.sig_vel_noise;
    out.update_hz     = cfg.gps_update_hz;
    // J-R-SENSOR-2 — antenna lever-arm offset from CG (Stengel §11).
    // Default zero ⇒ antenna at CG (legacy bit-exact).
    out.lever_arm_body_m = Vector3(cfg.gps_lever_arm_body_m);
    // J-SENSOR-CALIB-WIRE — GPS measurement latency (first-order lag).
    // Default 0 ⇒ no lag (legacy bit-exact, Rule #20).
    out.latency_s = cfg.gps_latency_s;
    // J-SENSOR-FAULT-INJECTION — forward the GPS dropout fault (Rule #12).
    // Default std::nullopt ⇒ is_new always reflects the rate-gate output
    // (legacy bit-exact, Rule #20).
    out.dropout_fault = cfg.gps_dropout_fault;
    // J-FAULT.1.6 (Phase 1, 2026-06-06) — forward the GPS position-jump
    // fault (Rule #12 multipath simulation). Default std::nullopt ⇒
    // GpsModel skips the apply() call entirely (bit-exact, Rule #20).
    out.position_jump_fault = cfg.gps_position_jump_fault;
    return out;
}

sm::MagConfig make_mag_cfg(const NoisyTruthConfig& cfg) {
    sm::MagConfig out;
    out.sig_quat_noise = cfg.sig_quat_noise;
    // J-R-SENSOR-2 — soft-iron + hard-iron (Renaudin et al. 2010).
    // Defaults (identity / zero / zero) ⇒ pure passthrough; the
    // legacy `corrupt_quat` path (used by NoisyTruthNavigation
    // today) does NOT consult these fields, so the additions are
    // available to future callers without affecting existing
    // golden-CSV / seed-pinned tests (Rule #20 bit-exact).
    Matrix3 si;
    si << cfg.mag_soft_iron_xx, cfg.mag_soft_iron_xy, cfg.mag_soft_iron_xz,
          cfg.mag_soft_iron_yx, cfg.mag_soft_iron_yy, cfg.mag_soft_iron_yz,
          cfg.mag_soft_iron_zx, cfg.mag_soft_iron_zy, cfg.mag_soft_iron_zz;
    out.soft_iron         = si;
    out.hard_iron_body_nt = Vector3(cfg.mag_hard_iron_body_nt);
    out.sig_field_noise   = cfg.mag_field_noise_nt;
    // J-SENSOR-FAULT-INJECTION — forward the mag anomaly fault (Rule #12).
    // Default std::nullopt ⇒ corrupt_quat passes through unbiased
    // (legacy bit-exact, Rule #20).
    out.anomaly_fault = cfg.mag_anomaly_fault;
    return out;
}

uint64_t pick_noisy_seed(const NoisyTruthConfig& cfg) {
    // Rule #20 (Determinism): see resolve_seed in navigation.cpp — an omitted
    // seed defaults to a FIXED canonical value, never the wall clock, so an
    // un-seeded NoisyTruth run is reproducible across runs/builds/devices.
    constexpr uint64_t kCanonicalNoisySeed = 0x4E4F495359ULL;  // "NOISY"
    return cfg.seed.value_or(kCanonicalNoisySeed);
}
}  // namespace

NoisyTruthNavigation::NoisyTruthNavigation(bool long_range_mode,
                                            NoisyTruthConfig cfg)
    : long_range_mode_(long_range_mode),
      cfg_(cfg),
      rng_(pick_noisy_seed(cfg)),
      imu_model_(make_imu_cfg(cfg), rng_),
      gps_model_(make_gps_cfg(cfg)),
      mag_model_(make_mag_cfg(cfg)) {}

void NoisyTruthNavigation::reset() {
    imu_model_.resample_biases(rng_);
    // J-R-SENSOR-2 — clear the IMU bandwidth IIR state so a fresh
    // trial does not inherit the previous run's filter memory.
    // When the filter is disabled (default), this is a no-op on
    // observable behaviour (the state is never read).
    imu_model_.reset_bandwidth_filter();
    // J-SENSOR-FAULT-INJECTION — clear the latched gyro_stuck
    // sample so a fresh trial samples a new frozen value on its
    // first window crossing. Bit-exact no-op when no fault is set.
    imu_model_.reset_fault_state();
    gps_model_.reset();
    have_last_t_ = false;  // J-R7.65 — restart the bias-RW dt clock.
}

NavState NoisyTruthNavigation::update(Scalar t, const SimSnapshot& s) {
    const Vector3 pos_truth(s.position);
    const Vector3 vel_truth(s.velocity);
    const Vector4 quat_truth(s.quaternion);
    const Vector3 omega_truth(s.angular_velocity);

    // ----- 1. GPS sample (rate-gated; 6 RNG calls when fresh) ------------
    // J-R-SENSOR-2: lever-arm-aware overload. When the operator did
    // not configure a lever arm (default), the attitude + omega args
    // are inert and the RNG / output is bit-exact identical to the
    // legacy 4-arg call (Rule #20).
    const auto gps_raw = gps_model_.sample(t, pos_truth, vel_truth,
                                            quat_truth, omega_truth, rng_);
    Vector3 pos_meas(gps_raw.pos);
    Vector3 vel_meas(gps_raw.vel);

    // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
    // GPS fault apply. NoisyTruthNavigation is a PASSTHROUGH backend
    // (no EKF; the perturbed GPS goes straight into pos_meas/vel_meas
    // which the consumer treats as the truth state). The wires
    // mirror the Kalman wrappers in navigation.cpp:
    //   (a) Add F.4 spoofing offset to position.
    //   (b) When jammed by F.5 / I.3 GPS-EMI / I.4 X-class solar,
    //       freeze the GPS sample at the LAST CLEAN value (mirror of
    //       the dropout injector's "is_new = false" semantic; the
    //       last_pos_/last_vel_ cache in GpsModel keeps a valid
    //       previous sample we can re-use).
    //   (c) Solar sub-catastrophic events inflate the noise that
    //       gps_model_.sample already injected by re-drawing a
    //       sigma-scaled extra term. This MATCHES the Kalman wrapper
    //       solar_gps_sigma_scale 1× → 10× envelope and uses the
    //       same RNG channel for determinism.
    //
    // Default snapshot fault fields ⇒ all 3 branches are cheap
    // conditionals that fall through to pos_meas/vel_meas unchanged
    // ⇒ bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
    {
        const bool gps_emi   = (s.fault_emi_jammed_channels & (1u << 1)) != 0;
        const bool gps_solar = s.fault_solar_severity > Scalar{0.9};
        if (s.fault_gps_jammed || gps_emi || gps_solar || s.fault_can_bus_down) {
            // Freeze at the LAST CLEAN sample (the value cached
            // inside gps_model_ before the per-tick perturbation
            // was applied). gps_raw still carries the noisy value
            // — discarding it preserves the consumer's view of "GPS
            // not available this tick" without exposing a NaN.
            pos_meas = pos_truth;
            vel_meas = vel_truth;
        } else {
            // Apply F.4 spoofing offset (additive to the noisy fix).
            pos_meas += Vector3(s.fault_gps_position_offset_ned(0),
                                s.fault_gps_position_offset_ned(1),
                                s.fault_gps_position_offset_ned(2));
            // Apply I.4 solar noise inflation. severity ∈ [0, 0.9]
            // maps to extra σ ∈ [0, 9·sig_pos_noise]. We draw an
            // independent gauss_vec3 here (6 RNG calls when severity
            // > 0) — the gauss_vec3 helper short-circuits to zero
            // when σ ≤ 0, so default severity (0) is bit-exact no-op.
            if (s.fault_solar_severity > Scalar{0}) {
                const Scalar sev =
                    s.fault_solar_severity > Scalar{0.9}
                        ? Scalar{0.9} : s.fault_solar_severity;
                const Scalar extra_sigma_pos =
                    cfg_.sig_pos_noise * sev * Scalar{10.0};
                const Scalar extra_sigma_vel =
                    cfg_.sig_vel_noise * sev * Scalar{10.0};
                pos_meas += sm::gauss_vec3(rng_, extra_sigma_pos);
                vel_meas += sm::gauss_vec3(rng_, extra_sigma_vel);
            }
        }
    }

    // ----- 2. Attitude / mag perturbation (4 RNG calls) ------------------
    // J-SENSOR-FAULT-INJECTION: pass `t` to enable the heading-bias
    // anomaly fault. When `mag_anomaly_fault` is unset (default), the
    // result is bit-identical to the legacy single-arg form (Rule #20).
    const Vector4 quat_meas = mag_model_.corrupt_quat(quat_truth, t, rng_);

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-CALIB-WIRE — soft/hard-iron heading distortion.
    //
    // corrupt_quat above is a quaternion heading PROXY; it does not
    // consult the soft-iron matrix / hard-iron bias that a real
    // magnetometer suffers. Here we fold their effect into the measured
    // heading: rotate the reference Earth field into the body frame,
    // apply the Renaudin soft/hard-iron distortion, recover the tilt-
    // compensated compass heading (Ozyagcilar AN4248) from BOTH the
    // clean and distorted fields, and rotate quat_meas's yaw by the
    // difference. Because the heading of the CLEAN body field equals the
    // truth yaw exactly, the difference isolates the calibration-induced
    // heading error regardless of the field-reference convention.
    //
    // Skipped when soft-iron is identity AND hard-iron is zero (default)
    // ⇒ quat_meas unchanged ⇒ bit-exact legacy (Rule #20). Deterministic
    // (no RNG draw ⇒ the RNG order set by corrupt_quat is preserved).
    // ─────────────────────────────────────────────────────────────────
    Vector4 quat_meas_out = quat_meas;
    {
        const bool soft_identity =
            cfg_.mag_soft_iron_xx == Scalar{1} &&
            cfg_.mag_soft_iron_yy == Scalar{1} &&
            cfg_.mag_soft_iron_zz == Scalar{1} &&
            cfg_.mag_soft_iron_xy == Scalar{0} &&
            cfg_.mag_soft_iron_xz == Scalar{0} &&
            cfg_.mag_soft_iron_yx == Scalar{0} &&
            cfg_.mag_soft_iron_yz == Scalar{0} &&
            cfg_.mag_soft_iron_zx == Scalar{0} &&
            cfg_.mag_soft_iron_zy == Scalar{0};
        const Vector3 hard_iron(cfg_.mag_hard_iron_body_nt);
        if (!(soft_identity && hard_iron.isZero(Scalar{0}))) {
            const Vector3 B_ned(cfg_.mag_earth_field_ned_nt);
            const math::EulerRPY e = math::quaternion_to_euler(quat_truth);
            // R_bn is body→NED; NED→body is its transpose.
            const Matrix3 R_bn = math::quaternion_to_rotation_matrix(quat_truth);
            const Vector3 m_truth_body = R_bn.transpose() * B_ned;
            Matrix3 soft;
            soft << cfg_.mag_soft_iron_xx, cfg_.mag_soft_iron_xy, cfg_.mag_soft_iron_xz,
                    cfg_.mag_soft_iron_yx, cfg_.mag_soft_iron_yy, cfg_.mag_soft_iron_yz,
                    cfg_.mag_soft_iron_zx, cfg_.mag_soft_iron_zy, cfg_.mag_soft_iron_zz;
            const Vector3 m_meas_body = soft * (m_truth_body + hard_iron);
            const Scalar sr = std::sin(e.roll),  crr = std::cos(e.roll);
            const Scalar sp = std::sin(e.pitch), cp  = std::cos(e.pitch);
            const auto heading = [&](const Vector3& m) -> Scalar {
                const Scalar xh = m(0) * cp + m(1) * sr * sp + m(2) * crr * sp;
                const Scalar yh = m(1) * crr - m(2) * sr;
                return std::atan2(-yh, xh);
            };
            Scalar dpsi = heading(m_meas_body) - heading(m_truth_body);
            constexpr Scalar kPi = Scalar{3.14159265358979323846};
            while (dpsi > kPi) dpsi -= Scalar{2} * kPi;
            while (dpsi < -kPi) dpsi += Scalar{2} * kPi;
            if (std::isfinite(dpsi) && dpsi != Scalar{0}) {
                const math::EulerRPY em = math::quaternion_to_euler(quat_meas);
                quat_meas_out = math::euler_to_quaternion(
                    em.roll, em.pitch, em.yaw + dpsi);
            }
        }
    }

    // ----- 3. IMU gyro + accel (6 RNG calls — gyro then accel) -----------
    // J-R-SENSOR-2: pass dt to enable the bandwidth IIR. Default
    // `imu_bandwidth_hz = 0` makes the filter a no-op (no state
    // mutation, bit-exact legacy). With bandwidth enabled, the first dt=0
    // sample seeds the IIR without altering its output; the second physical
    // sample is therefore filtered immediately (Bachmann §3.4 transient-free
    // start). Tick #1's RNG sequence and output are unchanged.
    //
    // J-SENSOR-FAULT-INJECTION: also pass `t` (5-arg form) so the
    // gyro_stuck_fault + imu_saturate_fault hooks observe the time
    // window. Both default to std::nullopt ⇒ identity layer + no RNG
    // draws (Rule #20 bit-exact).
    const Vector3 accel_truth = s.has_accel_body ? Vector3(s.accel_body)
                                                  : Vector3::Zero();
    const Scalar imu_dt = have_last_t_ ? (t - last_t_) : Scalar{0.0};
    const auto imu = imu_model_.corrupt(accel_truth, omega_truth,
                                        /*temperature_c=*/Scalar{25.0},
                                        imu_dt, /*t_now=*/t, rng_);
    const Vector3& omega_meas = imu.gyro;
    const Vector3& accel_meas = imu.accel;

    // ----- 4. Frame projection (3 RNG calls in the long-range branch) ----
    Vector3 vel_ned_out;
    Vector3 pos_ned_out;
    if (long_range_mode_ && s.has_vel_ned_launch) {
        vel_ned_out =
            s.vel_ned_launch + sm::gauss_vec3(rng_, cfg_.sig_vel_noise);
        pos_ned_out = pos_meas;
    } else {
        vel_ned_out = vel_meas;
        pos_ned_out = pos_meas;
    }

    Scalar alt_out = 0.0;
    if (long_range_mode_ && s.has_altitude_km) {
        alt_out = s.altitude_km * 1000.0;
    } else {
        alt_out = -pos_ned_out(2);
    }

    NavState ns;
    ns.t = t;
    ns.pos_ned = pos_ned_out;
    ns.vel_ned = vel_ned_out;
    ns.quat = quat_meas_out;
    ns.omega_body = omega_meas;
    ns.accel_body = accel_meas;
    ns.has_accel_body = true;
    ns.mass = s.mass;
    ns.thrust = s.thrust;
    if (s.has_actuator_positions) {
        ns.actuator_positions = s.actuator_positions;
        ns.has_actuator_positions = true;
    }
    ns.alt = alt_out;

    // ----- 5. Bias random walk (Zarchan Ch.4) ----------------------------
    // Advance the persistent IMU biases by an integrated-white-noise step
    // (per-step σ = density·√dt) for the NEXT tick. No-op — and ZERO RNG
    // draws (gauss() skips σ≤0) — when both rw densities are 0 (default), so
    // golden CSVs + every seed-pinned regression stay bit-identical. When
    // active the new draws come AFTER the documented GPS/mag/IMU sequence.
    if (have_last_t_) {
        imu_model_.step_bias_random_walk(t - last_t_, rng_);
    }
    last_t_ = t;
    have_last_t_ = true;
    return ns;
}

}  // namespace jihad::gnc
