// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/navigation.cpp — Kalman-based navigation backends (flight code).
//
// CATEGORY: flight_essential
//
// J-R7.9.7 — TruthNavigation + NoisyTruthNavigation moved to
// truth_navigation.cpp (CATEGORY: design_only). This file contains
// only real estimator backends that fly on hardware:
//   EKF15, EKF22, UKF15, CKF15.

#include "jihad/gnc/navigation.hpp"
#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc {

namespace {

uint64_t resolve_seed(const std::optional<uint64_t> &seed) {
  // Rule #20 (Determinism): an OMITTED seed must NOT fall back to the wall
  // clock — that makes two identical-input runs produce different noise,
  // i.e. non-reproducible (F16; breaks Zarchan Ch.4's repeatable-trial
  // requirement + the 4-axis parity contract). Default to a FIXED canonical
  // seed so an un-seeded run is bit-identical across runs/builds/devices.
  // Callers that want independent noise realisations pass DISTINCT explicit
  // seeds (e.g. the Monte-Carlo campaign uses base_seed + trial_index).
  // Mirrors ClosedLoopRunner's `seed.value_or(0x4A524732303032ULL)` pattern.
  constexpr uint64_t kCanonicalNavSeed = 0x4E4156454B46ULL; // "NAVEKF"
  return seed.value_or(kCanonicalNavSeed);
}

inline Matrix3 body_to_ned_rotation(const StoredVec4 &q) noexcept {
  const Scalar w = q(0), x = q(1), y = q(2), z = q(3);
  Matrix3 r;
  r << 1 - 2 * (y * y + z * z), 2 * (x * y - w * z),
      2 * (x * z + w * y), 2 * (x * y + w * z),
      1 - 2 * (x * x + z * z), 2 * (y * z - w * x),
      2 * (x * z - w * y), 2 * (y * z + w * x),
      1 - 2 * (x * x + y * y);
  return r;
}

template <typename Config>
inline void synthetic_gps_truth(const SimSnapshot &s, const Config &cfg,
                                Vector3 &position_ned_m,
                                Vector3 &velocity_ned_m_s) noexcept {
  const Vector3 lever_body_m(cfg.sensor_model.gps_lever_arm_body_m);
  const Matrix3 r_body_to_ned = body_to_ned_rotation(s.quaternion);
  const Vector3 antenna_velocity_body_m_s =
      Vector3(s.angular_velocity).cross(lever_body_m);
  const Vector3 antenna_velocity_ned_m_s =
      Vector3(s.velocity) + r_body_to_ned * antenna_velocity_body_m_s;
  const Vector3 delayed_antenna_position_ned_m =
      Vector3(s.position) + r_body_to_ned * lever_body_m -
      antenna_velocity_ned_m_s * cfg.sensor_model.gps_latency_s;

  // The synthetic receiver reports the antenna PVT at its delayed solution
  // epoch. EKF15/UKF15/CKF15/EKF22, however, update the current IMU/CG state
  // and their measurement contracts carry no timestamp. Feeding the delayed
  // antenna fix directly into that current-state update creates a deterministic
  // v*tau position bias (about 50 m at 1 km/s for the ZED-F9P catalog latency)
  // and makes an otherwise consistent barometer fail its innovation gate.
  //
  // Time-align the fix using the receiver velocity, then remove the calibrated
  // antenna lever arm before constructing the filter measurement. This is the
  // first-order compensation possible under the timestamp-free contract and
  // is exact for the constant-velocity interval used by the synthetic sensor.
  // Raw/noisy-truth sensor backends retain the physical delayed antenna output;
  // only the Kalman wrappers perform this known-installation correction.
  position_ned_m =
      delayed_antenna_position_ned_m +
      antenna_velocity_ned_m_s * cfg.sensor_model.gps_latency_s -
      r_body_to_ned * lever_body_m;
  velocity_ned_m_s =
      antenna_velocity_ned_m_s - r_body_to_ned * antenna_velocity_body_m_s;
}

template <typename Config>
inline Vector3 distort_synthetic_mag(const Vector3 &field_body_nt,
                                     const Config &cfg) noexcept {
  Matrix3 soft;
  const auto &m = cfg.sensor_model;
  soft << m.mag_soft_iron_xx, m.mag_soft_iron_xy, m.mag_soft_iron_xz,
      m.mag_soft_iron_yx, m.mag_soft_iron_yy, m.mag_soft_iron_yz,
      m.mag_soft_iron_zx, m.mag_soft_iron_zy, m.mag_soft_iron_zz;
  return soft *
         (field_body_nt + Vector3(cfg.sensor_model.mag_hard_iron_body_nt));
}

// J-R7.NAV-FLOOR — clamp a 3-state covariance diagonal block to a σ² floor.
// Increasing only the diagonal of a PSD matrix keeps it PSD and only RELAXES
// the off-diagonal correlation bound |P_ij| ≤ √(P_ii·P_jj), so the floored P
// remains a valid covariance. sigma <= 0 ⇒ that block is left untouched.
inline void floor_cov_block(nav::Covariance15 &P, int idx,
                            Scalar sigma) noexcept {
  if (!(sigma > 0.0))
    return;
  const Scalar var = sigma * sigma;
  for (int i = idx; i < idx + 3; ++i) {
    if (!(P(i, i) >= var))
      P(i, i) = var; // NaN-safe: !(x>=v) catches NaN
  }
}

// Apply the per-state covariance floor (config σ values) to the EKF15
// covariance. No-op when every floor is 0 (default ⇒ bit-exact legacy).
inline void apply_ekf15_cov_floor(nav::Covariance15 &P,
                                  const EKF15NavConfig &cfg) noexcept {
  floor_cov_block(P, nav::IDX_POS, cfg.cov_floor_pos_m);
  floor_cov_block(P, nav::IDX_VEL, cfg.cov_floor_vel_m_s);
  floor_cov_block(P, nav::IDX_ATT, cfg.cov_floor_att_rad);
  floor_cov_block(P, nav::IDX_BG, cfg.cov_floor_gyro_bias_rad_s);
  floor_cov_block(P, nav::IDX_BA, cfg.cov_floor_accel_bias_m_s2);
}

// Re-open EKF15 uncertainty when GPS returns after a real aiding outage.
// Strapdown error during an outage is dominated by tilt uncertainty coupling
// gravity into horizontal acceleration.  With attitude uncertainty sigma_theta
// and outage T, the conservative kinematic envelopes are
//   sigma_v = |g| sigma_theta T,
//   sigma_p = 1/2 |g| sigma_theta T^2.
// Inflating (never shrinking) these blocks lets the first physical GNSS fix
// pass the chi-square gate without copying plant truth or disabling gating.
inline void apply_ekf15_gps_reacquisition_covariance(nav::Covariance15 &P,
                                                     const EKF15NavConfig &cfg,
                                                     Scalar outage_s) noexcept {
  if (!(cfg.reacquire_att_sigma_rad > Scalar{0}) || !(outage_s > Scalar{0}) ||
      !std::isfinite(outage_s)) {
    return;
  }
  const Scalar gravity_m_s2 = Vector3(cfg.gravity_ned).norm();
  const Scalar accel_sigma_m_s2 = gravity_m_s2 * cfg.reacquire_att_sigma_rad;
  const Scalar velocity_sigma_m_s = accel_sigma_m_s2 * outage_s;
  const Scalar position_sigma_m =
      Scalar{0.5} * accel_sigma_m_s2 * outage_s * outage_s;
  if (!std::isfinite(position_sigma_m) || !std::isfinite(velocity_sigma_m_s)) {
    return;
  }
  floor_cov_block(P, nav::IDX_POS, position_sigma_m);
  floor_cov_block(P, nav::IDX_VEL, velocity_sigma_m_s);
  floor_cov_block(P, nav::IDX_ATT, cfg.reacquire_att_sigma_rad);
  floor_cov_block(P, nav::IDX_BG, cfg.reacquire_gyro_bias_sigma_rad_s);
}

// J-R7.9.8 — Build nav::ImuSample from hal::ImuSample (IIMU path).
inline nav::ImuSample imu_from_hal(const hal::ImuSample &h,
                                   Scalar dt) noexcept {
  nav::ImuSample out;
  out.dt = dt;
  out.gyro_rad_s = Vector3(h.gyro_rad_s[0], h.gyro_rad_s[1], h.gyro_rad_s[2]);
  out.accel_m_s2 = Vector3(h.accel_m_s2[0], h.accel_m_s2[1], h.accel_m_s2[2]);
  return out;
}

inline bool read_imu_once(hal::IIMU *imu, Scalar dt,
                          nav::ImuSample &out) noexcept {
  if (!imu)
    return false;
  const hal::ImuSample h = imu->read();
  if (h.status != hal::HalStatus::OK)
    return false;
  out = imu_from_hal(h, dt);
  return true;
}

// ─────────────────────────────────────────────────────────────────────
// J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level fault
// helpers for the GPS/Mag update branches in the 4 Kalman wrappers.
// Rule #23: ONE source of truth for the gating + sigma inflation logic
// — the 4 EKF wrappers below all call these helpers instead of
// duplicating the bit-arithmetic + scaling formula.
//
// SensorChannel bitmask layout (matches sim::SimSnapshot population
// in simulator.cpp): bit 0 = Imu, 1 = Gps, 2 = Mag, 3 = Baro, 4 = Pitot.
// ─────────────────────────────────────────────────────────────────────

// True when GPS should be SKIPPED this tick due to a mission-level fault
// (F.5 spoofing-induced jamming + I.3 EMI GPS channel jamming + I.4
// catastrophic solar event — severity > 0.9 forces full GPS dropout).
// F.1 CAN bus drop also suppresses GPS (GPS is CAN-routed on most
// STM32H7 flight controllers — the u-blox module talks FDCAN).
inline bool gps_fault_suppress(const SimSnapshot &s) noexcept {
  if (s.fault_gps_jammed)
    return true;
  if (s.fault_emi_jammed_channels & (1u << 1))
    return true; // GPS bit
  if (s.fault_solar_severity > Scalar{0.9})
    return true;
  if (s.fault_can_bus_down)
    return true;
  return false;
}

// True when Mag should be SKIPPED this tick due to a mission-level fault
// (I.3 EMI Mag channel jamming + I.4 catastrophic solar event — same
// 0.9 cutoff as GPS; lower-severity solar events inflate sigma instead).
// F.1 CAN bus drop also suppresses Mag (Mag is CAN-routed on most
// STM32H7 flight controllers — the LIS3MDL/HMC5983 talks FDCAN).
inline bool mag_fault_suppress(const SimSnapshot &s) noexcept {
  if (s.fault_emi_jammed_channels & (1u << 2))
    return true; // Mag bit
  if (s.fault_solar_severity > Scalar{0.9})
    return true;
  if (s.fault_can_bus_down)
    return true;
  return false;
}

// Scale-factor applied to GPS pos/vel sigma during a solar event. Maps
// severity ∈ [0, 0.9] → multiplier ∈ [1.0, 11.0] linearly (severity=0
// → 1.0× baseline; severity=0.9 → 10× baseline). Above 0.9 the GPS is
// fully suppressed by gps_fault_suppress() anyway. The 10× ceiling is
// the SWPC-X-class envelope upper bound (a worst-case X20 flare has
// been observed to inflate civil-GNSS position noise by ~10× before
// the receiver loses lock entirely).
inline Scalar solar_gps_sigma_scale(Scalar severity) noexcept {
  if (severity <= Scalar{0})
    return Scalar{1};
  const Scalar clamped = (severity > Scalar{0.9}) ? Scalar{0.9} : severity;
  return Scalar{1} + clamped * Scalar{10.0}; // 1 + sev*(10-1)/0.9 ≈ 1+11·sev
}

// F10 (2026-07-13, Rule #108 + Rule #23) — baro altitude sigma at the
// CURRENT altitude, shared by the 4 Kalman wrappers (EKF15/UKF15/CKF15/
// EKF22). A baro chip's datasheet noise is a PRESSURE sigma (Pa); the
// altitude-domain sigma follows the local barometric gradient:
//     σ_h = σ_P / (dP/dh) = σ_P / (ρ(h)·g0)      [hydrostatic]
// The legacy path froze the conversion at the SEA-LEVEL gradient
// (ρ0·g0 ≈ 12.01 Pa/m) inside sensor_resolver.py, understating the
// simulated altitude noise ~13.8× at 20 km (ρ = 0.0889 ⇒ dP/dh ≈ 0.87
// Pa/m). When cfg.baro_sigma_pa > 0 the wrapper converts at ρ(alt) from
// the US-Std-1976 SSOT table; when 0 (default) the legacy fixed
// baro_sigma_m is used unchanged (bit-exact, Rule #20).
inline Scalar baro_altitude_sigma_m(Scalar baro_sigma_pa, Scalar baro_sigma_m,
                                    Scalar altitude_m) noexcept {
  if (baro_sigma_pa <= Scalar{0})
    return baro_sigma_m;
  constexpr Scalar kG0 = 9.80665; // m/s², standard gravity
  const Scalar rho = dynamics::us_std_1976_density_kg_m3(altitude_m);
  return baro_sigma_pa / (rho * kG0);
}

// J-R7.19.1 — Rule #12 covariance health probe.
// J-R7.COVARIANCE-HEALTH-HARDENING — extended to also probe the
// covariance matrix P_ for NaN/Inf, not just the state vector.
template <class StateT, class CovT>
inline bool kalman_state_corrupted(const StateT &s, const CovT &P) noexcept {
  auto fin_vec3 = [](const auto &v) {
    return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2));
  };
  auto fin_vec4 = [](const auto &v) {
    return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2)) &&
           std::isfinite(v(3));
  };
  return !fin_vec3(s.pos_ned) || !fin_vec3(s.vel_ned) ||
         !fin_vec4(s.quat_body_to_ned) || !P.allFinite();
}

inline bool vector_is_finite(const Vector3 &v) noexcept {
  return std::isfinite(v(0)) && std::isfinite(v(1)) && std::isfinite(v(2));
}

inline bool quat_is_finite(const Vector4 &q) noexcept {
  return std::isfinite(q(0)) && std::isfinite(q(1)) && std::isfinite(q(2)) &&
         std::isfinite(q(3));
}

// Velocity-alignment (NHC) and gravity-leveling are pseudo-measurements, not
// physical sensors.  Their steady/free-flight assumptions are invalid while
// thrust and commanded boost manoeuvres dominate the specific force.  Use the
// physical phase state machine in both simulation and flight so the estimator
// cannot feed a false boost correction back into the controller.
inline bool
phase_allows_attitude_pseudo_measurements(int flight_phase) noexcept {
  using dynamics::FlightPhase;
  switch (static_cast<FlightPhase>(flight_phase)) {
  case FlightPhase::Burnout:
  case FlightPhase::CoastAscent:
  case FlightPhase::NearSpaceAscent:
  case FlightPhase::ExoatmCoast:
  case FlightPhase::Apogee:
  case FlightPhase::Midcourse:
  case FlightPhase::Terminal:
  case FlightPhase::ImpactPrep:
    return true;
  case FlightPhase::SafeOnPad:
  case FlightPhase::Preflight:
  case FlightPhase::Armed:
  case FlightPhase::Launch:
  case FlightPhase::PoweredAscent:
  case FlightPhase::Impact:
  case FlightPhase::MissionComplete:
  case FlightPhase::SafeMode:
    return false;
  }
  return false;
}

template <class Config>
NavigationFailureReason
initialization_failure_reason(Scalar t, const SimSnapshot &s,
                              const Config &cfg) noexcept {
  const Scalar pos_norm = s.position.norm();
  const Scalar vel_norm = s.velocity.norm();
  const Scalar quat_norm = s.quaternion.norm();
  if (!std::isfinite(t) || !vector_is_finite(Vector3(s.position)) ||
      !vector_is_finite(Vector3(s.velocity)) ||
      !quat_is_finite(Vector4(s.quaternion)) || !std::isfinite(pos_norm) ||
      !std::isfinite(vel_norm) || !std::isfinite(quat_norm) ||
      quat_norm < Scalar{1e-9}) {
    return NavigationFailureReason::NonFiniteStateOrCovariance;
  }
  if (std::abs(quat_norm - Scalar{1}) > Scalar{1e-3}) {
    return NavigationFailureReason::InvalidAlignmentMeasurement;
  }
  if (cfg.max_position_norm_m > Scalar{0} &&
      pos_norm > cfg.max_position_norm_m) {
    return NavigationFailureReason::PositionEnvelopeExceeded;
  }
  if (cfg.max_velocity_norm_m_s > Scalar{0} &&
      vel_norm > cfg.max_velocity_norm_m_s) {
    return NavigationFailureReason::VelocityEnvelopeExceeded;
  }
  return NavigationFailureReason::None;
}

NavigationFailureReason
flight_measurement_failure_reason(Scalar t,
                                  const FlightNavInput &input) noexcept {
  constexpr Scalar kSensorClockLeadToleranceS = Scalar{1e-6};
  const auto valid_time =
      [t, kSensorClockLeadToleranceS](Scalar sample_time_s) noexcept {
        return std::isfinite(sample_time_s) && sample_time_s >= Scalar{0} &&
               sample_time_s <= t + kSensorClockLeadToleranceS;
      };
  if (!std::isfinite(t) || !input.imu_valid ||
      !valid_time(input.imu_sample_time_s) ||
      !vector_is_finite(Vector3(input.angular_velocity_rad_s)) ||
      !vector_is_finite(Vector3(input.accel_body_m_s2))) {
    return NavigationFailureReason::InvalidImuMeasurement;
  }
  if (input.gps_valid &&
      (!valid_time(input.gps_sample_time_s) ||
       !vector_is_finite(Vector3(input.gps_position_ned_m)) ||
       !vector_is_finite(Vector3(input.gps_velocity_ned_m_s)))) {
    return NavigationFailureReason::InvalidGpsMeasurement;
  }
  if (input.baro_valid &&
      (!valid_time(input.baro_sample_time_s) ||
       !std::isfinite(input.baro_altitude_above_launch_m))) {
    return NavigationFailureReason::InvalidBarometerMeasurement;
  }
  if (input.mag_valid && (!valid_time(input.mag_sample_time_s) ||
                          !vector_is_finite(Vector3(input.mag_body_nt)))) {
    return NavigationFailureReason::InvalidMagnetometerMeasurement;
  }
  const Scalar alignment_norm = input.initial_quaternion_body_to_ned.norm();
  if (input.alignment_valid &&
      (!valid_time(input.alignment_sample_time_s) ||
       !quat_is_finite(Vector4(input.initial_quaternion_body_to_ned)) ||
       !std::isfinite(alignment_norm) ||
       std::abs(alignment_norm - Scalar{1}) > Scalar{1e-3})) {
    return NavigationFailureReason::InvalidAlignmentMeasurement;
  }
  return NavigationFailureReason::None;
}

inline SimSnapshot flight_input_carrier(const FlightNavInput &input) noexcept {
  SimSnapshot s;
  s.flight_phase = input.flight_phase;
  s.angular_velocity = input.angular_velocity_rad_s;
  s.accel_body = input.accel_body_m_s2;
  s.has_accel_body = input.imu_valid;
  if (input.gps_valid) {
    s.position = input.gps_position_ned_m;
    s.velocity = input.gps_velocity_ned_m_s;
  }
  s.gps_available = input.gps_valid;
  s.baro_available = input.baro_valid;
  s.mag_available = input.mag_valid;
  // Existing baro wrappers form altitude as -position_down + offset. Choose
  // the offset that makes that expression equal the physical barometer
  // sample, independent of whether a GPS fix exists on this tick.
  s.baro_altitude_offset_m = input.baro_altitude_above_launch_m + s.position(2);
  s.mag_body_measurement_nt = input.mag_body_nt;
  s.has_mag_body_measurement = input.mag_valid;
  if (input.alignment_valid) {
    s.quaternion = input.initial_quaternion_body_to_ned;
  }
  return s;
}

template <class NominalState, class Covariance, class Config>
NavigationFailureReason
navigation_failure_reason(const NominalState &nom, const Covariance &covariance,
                          const Config &cfg,
                          int consecutive_aiding_rejections) noexcept {
  const Scalar cov_trace = static_cast<Scalar>(covariance.trace());
  const Scalar pos_norm = nom.pos_ned.norm();
  const Scalar vel_norm = nom.vel_ned.norm();
  if (!vector_is_finite(nom.pos_ned) || !vector_is_finite(nom.vel_ned) ||
      !quat_is_finite(nom.quat_body_to_ned) || !std::isfinite(cov_trace) ||
      !std::isfinite(pos_norm) || !std::isfinite(vel_norm)) {
    return NavigationFailureReason::NonFiniteStateOrCovariance;
  }
  if (cfg.max_position_norm_m > Scalar{0} &&
      pos_norm > cfg.max_position_norm_m) {
    return NavigationFailureReason::PositionEnvelopeExceeded;
  }
  if (cfg.max_velocity_norm_m_s > Scalar{0} &&
      vel_norm > cfg.max_velocity_norm_m_s) {
    return NavigationFailureReason::VelocityEnvelopeExceeded;
  }
  if (cfg.max_covariance_trace > Scalar{0} &&
      cov_trace > cfg.max_covariance_trace) {
    return NavigationFailureReason::CovarianceEnvelopeExceeded;
  }
  if (cfg.max_consecutive_rejection_steps > 0 &&
      consecutive_aiding_rejections >= cfg.max_consecutive_rejection_steps) {
    return NavigationFailureReason::InnovationRejectionLockout;
  }
  return NavigationFailureReason::None;
}

// FDIR rejection streaks are defined on REAL aiding-sample boundaries, not on
// propagation ticks and not on optional pseudo measurements.  This keeps the
// contract independent of the IMU/GPS rate ratio and shared by all four
// flight Kalman wrappers.  A tick with no real aid preserves the streak; one
// accepted real aid clears an all-aids-rejected streak.
inline void
update_aiding_rejection_streak(int aiding_attempts, int aiding_rejections,
                               int &consecutive_aiding_rejections) noexcept {
  if (aiding_attempts <= 0)
    return;
  if (aiding_rejections >= aiding_attempts) {
    consecutive_aiding_rejections += aiding_attempts;
  } else {
    consecutive_aiding_rejections = 0;
  }
}

inline NavState build_truth_nav_state(Scalar t, const SimSnapshot &s,
                                      bool long_range_mode) {
  NavState ns;
  ns.t = t;
  ns.pos_ned = s.position;
  ns.vel_ned = s.velocity;
  ns.quat = s.quaternion;
  ns.omega_body = s.angular_velocity; // gyro-derived rate (post-bias removed)
  ns.mass = s.mass;
  ns.thrust = s.thrust;
  if (s.has_actuator_positions) {
    ns.actuator_positions = s.actuator_positions;
    ns.has_actuator_positions = true;
  }
  if (long_range_mode && s.has_altitude_km) {
    ns.alt = s.altitude_km * 1000.0;
  } else {
    ns.alt = -ns.pos_ned(2);
  }
  return ns;
}

// A rejected update still belongs to one physical acquisition and one flight
// phase. Diagnostics carry invalidity; the returned carrier must not collapse
// its causal identity to t=0 / SafeOnPad.
inline NavState invalid_nav_state(Scalar t, int flight_phase) noexcept {
  NavState ns;
  ns.t = t;
  ns.flight_phase = flight_phase;
  return ns;
}

} // namespace

NavigationFailureReason NavigationBackend::prepare_flight_measurements(
    Scalar t, const FlightNavInput &input,
    FlightNavInput &fresh_input) noexcept {
  const NavigationFailureReason invalid =
      flight_measurement_failure_reason(t, input);
  if (invalid != NavigationFailureReason::None) {
    return invalid;
  }

  fresh_input = input;
  if (last_flight_imu_sample_time_s_ >= Scalar{0} &&
      input.imu_sample_time_s <= last_flight_imu_sample_time_s_) {
    return NavigationFailureReason::InvalidImuMeasurement;
  }
  last_flight_imu_sample_time_s_ = input.imu_sample_time_s;

  const auto filter_aiding = [](bool &valid, Scalar sample_time_s,
                                Scalar &last_time_s,
                                NavigationFailureReason reason) noexcept {
    if (!valid) {
      return NavigationFailureReason::None;
    }
    if (last_time_s >= Scalar{0}) {
      if (sample_time_s < last_time_s) {
        return reason;
      }
      if (sample_time_s == last_time_s) {
        valid = false;
        return NavigationFailureReason::None;
      }
    }
    last_time_s = sample_time_s;
    return NavigationFailureReason::None;
  };

  NavigationFailureReason failure =
      filter_aiding(fresh_input.gps_valid, input.gps_sample_time_s,
                    last_flight_gps_sample_time_s_,
                    NavigationFailureReason::InvalidGpsMeasurement);
  if (failure != NavigationFailureReason::None) {
    return failure;
  }
  failure = filter_aiding(fresh_input.baro_valid, input.baro_sample_time_s,
                          last_flight_baro_sample_time_s_,
                          NavigationFailureReason::InvalidBarometerMeasurement);
  if (failure != NavigationFailureReason::None) {
    return failure;
  }
  return filter_aiding(fresh_input.mag_valid, input.mag_sample_time_s,
                       last_flight_mag_sample_time_s_,
                       NavigationFailureReason::InvalidMagnetometerMeasurement);
}

NavigationFailureReason NavigationBackend::validate_waiting_flight_input(
    Scalar t, const FlightNavInput &input) noexcept {
  const NavigationFailureReason invalid =
      flight_measurement_failure_reason(t, input);
  if (invalid != NavigationFailureReason::None) {
    return invalid;
  }
  if (last_flight_imu_sample_time_s_ >= Scalar{0} &&
      input.imu_sample_time_s <= last_flight_imu_sample_time_s_) {
    return NavigationFailureReason::InvalidImuMeasurement;
  }
  last_flight_imu_sample_time_s_ = input.imu_sample_time_s;
  return NavigationFailureReason::None;
}

// J-PIPELINE.E2E.24.1 — sliced-binary guards (see navigation.hpp default-ON
// block). Each wrapper's out-of-line methods are dropped together with its
// header/class when the package-sliced build passes -DJIHAD_INCLUDE_<ENGINE>=0.
#if JIHAD_INCLUDE_EKF15
// ===========================================================================
// EKF15Navigation
// ===========================================================================
EKF15Navigation::EKF15Navigation(bool long_range_mode, EKF15NavConfig cfg)
    : long_range_mode_(long_range_mode), cfg_(cfg), ekf_() {
  nav::Ekf15Config ekf_cfg;
  ekf_cfg.gate_innovations = cfg_.gate_innovations;
  // J-R7.62: forward the wizard-tuned process-noise densities into the
  // filter's Q (discretised dt-safe as σ²·dt in Ekf15::predict). Default
  // ProcessNoise{} == the filter's built-in densities ⇒ bit-exact legacy.
  ekf_cfg.process_noise = cfg_.process_noise;
  // Rule #108 — fly the plant's launch-site gravity in the mechanization so
  // the WGS-84 model mismatch is no longer absorbed as a phantom accel-bias.
  ekf_cfg.gravity_ned = cfg_.gravity_ned;
  ekf_ = nav::Ekf15(ekf_cfg);
  rng_.seed(resolve_seed(cfg_.seed));
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.supported = true;
}

void EKF15Navigation::reset() {
  ekf_.reset();
  reset_flight_measurement_history();
  initialized_ = false;
  last_t_ = 0.0;
  last_gps_t_ = -1.0;
  last_gps_accepted_t_ = -1.0;
  last_baro_t_ = -1.0;
  last_mag_t_ = -1.0;
  last_rejections_total_ = 0;
  consecutive_rejection_steps_ = 0;
  rejection_accum_ = 0.0;
  reacquire_pending_ = false;
  gps_diag_ = {};
  imu_diag_ = {};
  baro_diag_ = {};
  mag_diag_ = {};
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.supported = true;
  mark_navigation_reset();
}

Scalar EKF15Navigation::gauss(Scalar sigma) {
  if (sigma <= 0.0)
    return 0.0;
  std::normal_distribution<Scalar> d(0.0, sigma);
  return d(rng_);
}

Vector3 EKF15Navigation::gauss_vec3(Scalar sigma) {
  return Vector3(gauss(sigma), gauss(sigma), gauss(sigma));
}

NavState EKF15Navigation::update(Scalar t, const SimSnapshot &s) {
  if (navigation_failed())
    return invalid_nav_state(t, s.flight_phase);

  // A corrupted estimate is a latched navigation failure. Re-initialising
  // from SimSnapshot here would be a truth reset in simulation and a zero-
  // state reset on hardware; both are forbidden. Recovery requires an
  // explicit reset followed by a new physical alignment/GNSS solution.
  if (initialized_ && kalman_state_corrupted(ekf_.state(), ekf_.covariance())) {
    reset();
    mark_navigation_failed(NavigationFailureReason::NonFiniteStateOrCovariance);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- First call: initialize from truth -----------------------------
  if (!initialized_) {
    const NavigationFailureReason failure =
        initialization_failure_reason(t, s, cfg_);
    if (failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(failure);
      return invalid_nav_state(t, s.flight_phase);
    }
    nav::NavStateInternal init;
    init.pos_ned = s.position;
    init.vel_ned = s.velocity;
    init.quat_body_to_ned = s.quaternion;
    init.t = t;
    ekf_.initialize(init, nav::Ekf15::default_initial_covariance());
    initialized_ = true;
    mark_navigation_initialized();
    last_t_ = t;
    last_gps_t_ = t;
    // Truth bootstrap represents the initial alignment/GNSS solution. Future
    // outage duration must be measured from this accepted epoch, never from a
    // rejected cadence attempt (Rule #20 deterministic FDIR timing).
    last_gps_accepted_t_ = t;
    last_baro_t_ = t;
    // Return immediately — a single tick before predict.
    return build_truth_nav_state(t, s, long_range_mode_);
  }

  // ---- Predict step --------------------------------------------------
  Scalar dt = t - last_t_;
  last_t_ = t;
  // J-NAV-GRAV-15 — the measured body specific force this tick, captured for
  // the gravity-leveling attitude update below (NaN ⇒ no sample this tick).
  Vector3 specific_force_body(std::numeric_limits<Scalar>::quiet_NaN(),
                              std::numeric_limits<Scalar>::quiet_NaN(),
                              std::numeric_limits<Scalar>::quiet_NaN());
  if (dt > 0.0) {
    nav::ImuSample imu;
    // J-R7.9.8: prefer IIMU when wired (unified sim/flight path).
    if (read_imu_once(imu_, dt, imu)) {
    } else {
      imu.dt = dt;
      imu.gyro_rad_s =
          Vector3(s.angular_velocity) + (cfg_.add_measurement_noise
                                             ? gauss_vec3(cfg_.imu_gyro_noise)
                                             : Vector3::Zero());
      Vector3 acc_b;
      if (s.has_accel_body) {
        acc_b = Vector3(s.accel_body);
      } else {
        acc_b = Vector3(0.0, 0.0, -9.80665);
      }
      if (cfg_.add_measurement_noise)
        acc_b += gauss_vec3(cfg_.imu_accel_noise);
      imu.accel_m_s2 = acc_b;
    }
    specific_force_body = imu.accel_m_s2;
    ekf_.predict(imu);
    record_imu_propagation(imu_diag_, t,
                           imu.dt > 0.0 && imu.gyro_rad_s.allFinite() &&
                               imu.accel_m_s2.allFinite());
  }

  // ---- J-NAV-FDIR-REACQ-15: gate re-acquisition (pre-update) ---------
  // A prior tick detected SUSTAINED innovation rejection (the attitude
  // estimate diverged past the chi² gate, locking out its own corrections).
  // Re-open the gate by INFLATING the attitude (+ gyro-bias) covariance so
  // this tick's absolute aids (GPS/baro/mag/gravity) are accepted and pull
  // the attitude back — a flight-realistic recovery (no truth snapshot).
  // No-op when disabled (reacquire_att_sigma_rad = 0 ⇒ bit-exact legacy).
  if (reacquire_pending_ && cfg_.reacquire_att_sigma_rad > 0.0) {
    auto &Pq = ekf_.mutable_covariance();
    const Scalar att_var =
        cfg_.reacquire_att_sigma_rad * cfg_.reacquire_att_sigma_rad;
    Pq.diagonal().segment<3>(nav::IDX_ATT).setConstant(att_var);
    if (cfg_.reacquire_gyro_bias_sigma_rad_s > 0.0) {
      const Scalar bg_var = cfg_.reacquire_gyro_bias_sigma_rad_s *
                            cfg_.reacquire_gyro_bias_sigma_rad_s;
      Pq.diagonal().segment<3>(nav::IDX_BG).setConstant(bg_var);
    }
    reacquire_pending_ = false;
    rejection_accum_ = 0.0;
  }

  // Only REAL aiding measurements own the fatal innovation-lockout
  // contract.  NHC and gravity-leveling below are optional pseudo-
  // measurements: rejecting one means its physical assumption is not valid
  // at this instant, not that GPS/baro/mag navigation has failed.
  int aiding_attempts_this_update = 0;
  int aiding_rejections_this_update = 0;
  bool gps_attempted_this_update = false;
  bool gps_rejected_this_update = false;

  // Resolve rate gates once so the outage-reacquisition decision and the
  // measurement branches operate on the same sample boundary.
  const bool gps_due =
      s.gps_available && cfg_.gps_update_hz > 0.0 && !gps_fault_suppress(s) &&
      (last_gps_t_ < 0.0 ||
       (t - last_gps_t_) >= (Scalar{1} / cfg_.gps_update_hz) - Scalar{1e-9});
  const bool baro_due =
      s.baro_available && cfg_.baro_update_hz > 0.0 &&
      (last_baro_t_ < 0.0 ||
       (t - last_baro_t_) >= (Scalar{1} / cfg_.baro_update_hz) - Scalar{1e-9});
  const bool mag_due =
      s.mag_available && cfg_.synthesize_mag && cfg_.mag_update_hz > 0.0 &&
      !mag_fault_suppress(s) &&
      (last_mag_t_ < 0.0 ||
       (t - last_mag_t_) >= (Scalar{1} / cfg_.mag_update_hz) - Scalar{1e-9});

  // A GNSS gap longer than three nominal fix periods is an outage, not an
  // ordinary cadence interval.  Reopen covariance BEFORE the first returning
  // fix so the innovation gate assesses it against physically accumulated
  // uncertainty.  The factor 3 tolerates two missed fixes without a reset.
  constexpr Scalar kGpsMissedFixTolerance = Scalar{3};
  if (gps_due && last_gps_accepted_t_ >= Scalar{0}) {
    const Scalar gps_gap_s = t - last_gps_accepted_t_;
    const Scalar outage_threshold_s =
        kGpsMissedFixTolerance / cfg_.gps_update_hz;
    if (gps_gap_s > outage_threshold_s) {
      apply_ekf15_gps_reacquisition_covariance(ekf_.mutable_covariance(), cfg_,
                                               gps_gap_s);
    }
  }

  // ---- GPS update (rate-gated) ---------------------------------------
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // fault wires: (a) skip GPS when jammed by F.5 / I.3 GPS-EMI /
  // I.4 X-class solar (severity > 0.9); (b) add F.4 spoofing offset
  // to measured position; (c) inflate noise sigma during I.4 solar
  // sub-catastrophic events. The shared helpers (gps_fault_suppress
  // + solar_gps_sigma_scale) ensure the same logic across the 4
  // Kalman wrappers (Rule #23 single source). Default snapshot
  // fault fields ⇒ bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
  if (gps_due) {
    gps_attempted_this_update = true;
    const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
    const Scalar pos_sigma = cfg_.gps_pos_sigma_m * solar_scale;
    const Scalar vel_sigma = cfg_.gps_vel_sigma_m_s * solar_scale;
    const Scalar pos_noise_sigma = cfg_.gps_pos_noise_sigma_m * solar_scale;
    const Scalar vel_noise_sigma = cfg_.gps_vel_noise_sigma_m_s * solar_scale;
    const Vector3 spoof_offset(s.fault_gps_position_offset_ned(0),
                               s.fault_gps_position_offset_ned(1),
                               s.fault_gps_position_offset_ned(2));
    Vector3 gps_position_ned_m;
    Vector3 gps_velocity_ned_m_s;
    synthetic_gps_truth(s, cfg_, gps_position_ned_m, gps_velocity_ned_m_s);
    nav::GpsMeas meas;
    meas.pos_ned =
        gps_position_ned_m + spoof_offset +
        (cfg_.add_measurement_noise ? gauss_vec3(pos_noise_sigma) : Vector3::Zero());
    meas.vel_ned =
        gps_velocity_ned_m_s +
        (cfg_.add_measurement_noise ? gauss_vec3(vel_noise_sigma) : Vector3::Zero());
    meas.pos_sigma_m = pos_sigma;
    meas.vel_sigma_m_s = vel_sigma;
    meas.has_velocity = true;
    const nav::MeasurementUpdateOutcome outcome = ekf_.update_gps(meas);
    const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
    record_measurement(gps_diag_, t, accepted);
    ++aiding_attempts_this_update;
    if (!accepted) {
      ++aiding_rejections_this_update;
      gps_rejected_this_update = true;
    } else {
      last_gps_accepted_t_ = t;
    }
    // This timestamp owns rate cadence only. It deliberately advances on a
    // rejection; outage provenance lives in last_gps_accepted_t_.
    last_gps_t_ = t;
  }

  // ---- Baro update (rate-gated) --------------------------------------
  if (baro_due) {
    nav::BaroMeas meas;
    // alt = -p_D for short-range NED; for long_range_mode caller
    // passes altitude_km on the snapshot.
    Scalar alt{};
    if (long_range_mode_ && s.has_altitude_km) {
      alt = s.altitude_km * 1000.0;
    } else {
      alt = -s.position(2);
    }
    const Scalar baro_sigma =
        baro_altitude_sigma_m(cfg_.baro_sigma_pa, cfg_.baro_sigma_m, alt);
    const Scalar baro_noise_sigma = baro_altitude_sigma_m(
        cfg_.baro_noise_sigma_pa, cfg_.baro_noise_sigma_m, alt);
    meas.altitude_m = alt + s.baro_altitude_offset_m +
                      (cfg_.add_measurement_noise ? gauss(baro_noise_sigma) : 0.0);
    meas.sigma_m = baro_sigma;
    const nav::MeasurementUpdateOutcome outcome = ekf_.update_baro(meas);
    const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
    record_measurement(baro_diag_, t, accepted);
    ++aiding_attempts_this_update;
    if (!accepted) {
      ++aiding_rejections_this_update;
    }
    last_baro_t_ = t;
  }

  // ---- J-NAV-MAG-15: mag update (rate-gated, opt-in) -----------------
  // Synthesise a body-frame mag reading by rotating the configured earth
  // field through the current TRUTH quaternion (mirrors the EKF22 mag
  // synthesis — Rule #23 same model) and feed Ekf15::update_mag, the
  // fixed-field attitude observation. Gated by the per-phase
  // ``mag_available`` mask and the same EMI / solar fault wires as EKF22
  // (severity > 0.9 suppresses; lower severity inflates sigma 1× → 10×).
  // Defaults (synthesize_mag=false / mag_update_hz=0) ⇒ block skipped ⇒
  // bit-exact legacy (Rule #20).
  if (mag_due) {
    const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
    const Scalar mag_sigma = cfg_.mag_sigma_nt * solar_scale;
    const Scalar mag_noise_sigma = cfg_.mag_noise_sigma_nt * solar_scale;
    Vector3 mag_body;
    if (s.has_mag_body_measurement) {
      mag_body = Vector3(s.mag_body_measurement_nt);
    } else {
      // Simulation sensor model: rotate the reference field through
      // plant attitude. The flight adapter never enters this branch.
      const StoredVec4 &q = s.quaternion;
      Scalar w = q(0), x = q(1), y = q(2), z = q(3);
      Vector3 vn = Vector3(cfg_.earth_field_ned_nt);
      Matrix3 R_ned_to_body;
      R_ned_to_body << 1 - 2 * (y * y + z * z), 2 * (x * y + w * z),
          2 * (x * z - w * y), 2 * (x * y - w * z), 1 - 2 * (x * x + z * z),
          2 * (y * z + w * x), 2 * (x * z + w * y), 2 * (y * z - w * x),
          1 - 2 * (x * x + y * y);
      mag_body = distort_synthetic_mag(R_ned_to_body * vn, cfg_);
      if (cfg_.add_measurement_noise) {
        mag_body += gauss_vec3(mag_noise_sigma);
      }
    }
    nav::MagMeas meas;
    meas.field_body_nt = mag_body;
    meas.sigma_nt = mag_sigma;
    const nav::MeasurementUpdateOutcome outcome =
        ekf_.update_mag(meas, Vector3(cfg_.earth_field_ned_nt));
    const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
    record_measurement(mag_diag_, t, accepted);
    ++aiding_attempts_this_update;
    if (!accepted) {
      ++aiding_rejections_this_update;
    }
    last_mag_t_ = t;
  }

  // ---- J-R7.NAV-NHC: velocity-vector attitude aiding -----------------
  // Constrain the lateral body-frame velocity to ~0 (vehicle flies near its
  // velocity vector) so ATTITUDE becomes observable from the GPS-anchored
  // velocity. This is the lever that stops the EKF15 attitude estimate from
  // running away during the long coast (the residual Qabthah1 miss: bounded
  // position but a tumbling attitude estimate the autopilot then acts on).
  // No-op when aoa_tol = 0 (default ⇒ bit-exact legacy, Rule #20).  The
  // physical phase gate is mandatory: body velocity is not a valid near-zero
  // lateral-velocity constraint during powered boost manoeuvres.
  const bool attitude_pseudo_measurements_allowed =
      phase_allows_attitude_pseudo_measurements(s.flight_phase);
  if (attitude_pseudo_measurements_allowed) {
    ekf_.update_velocity_attitude(cfg_.velocity_attitude_aoa_tol_rad,
                                  cfg_.velocity_attitude_min_speed_m_s);
  }

  // ---- J-NAV-GRAV-15: gravity / accelerometer-leveling attitude aid ----
  // Steady-flight tilt reference (Titterton & Weston; Groves). Makes
  // pitch/roll observable from the measured specific force when the velocity-
  // vector NHC weakens at low airspeed (the Qabthah1 low-altitude cruise
  // attitude-runaway root). Self-gated on a near-|g| specific-force magnitude
  // so manoeuvre ticks are skipped.  The same physical phase gate makes
  // powered boost categorically ineligible even if the instantaneous force
  // magnitude happens to pass the numeric self-gate. No-op when accel_tol = 0
  // (default ⇒ bit-exact legacy, Rule #20) or no IMU sample this tick.
  if (attitude_pseudo_measurements_allowed &&
      cfg_.gravity_leveling_accel_tol_m_s2 > 0.0 &&
      specific_force_body.allFinite()) {
    ekf_.update_gravity_leveling(specific_force_body,
                                 cfg_.gravity_leveling_sigma_m_s2,
                                 cfg_.gravity_leveling_accel_tol_m_s2);
  }

  // ---- J-R7.NAV-FLOOR: covariance floor (pre-FDIR) -------------------
  // Clamp the covariance diagonal up to the configured per-state floor so a
  // sequence of aggressive GPS corrections cannot drive the attitude/bias
  // uncertainty to ~0 (over-confidence). Without this, a realistic biased
  // IMU + boost GPS-outage leaves the attitude/gyro-bias error unobservable
  // → the innovation gate locks out → divergence (the Qabthah1 case). No-op
  // when every floor is 0 (default ⇒ bit-exact legacy, Rule #20).
  apply_ekf15_cov_floor(ekf_.mutable_covariance(), cfg_);

  // ---- FDIR divergence monitor + recovery ---------------------------
  // 1) Track innovation rejections as an indicator of sustained sensor
  // mismatch/fault (e.g., boost GPS dropout + biased IMU in Qabthah1).
  const auto &diag = ekf_.diagnostics();
  const int rejections_delta = diag.rejections_total - last_rejections_total_;
  // Advance the fatal streak only at a real aiding SAMPLE boundary.  Ticks
  // between a 10 Hz GPS update must neither clear nor advance it.  One
  // accepted real aid on the same tick proves that the navigation solution
  // is still observable and clears the all-aids-rejected streak.
  update_aiding_rejection_streak(aiding_attempts_this_update,
                                 aiding_rejections_this_update,
                                 consecutive_rejection_steps_);
  last_rejections_total_ = diag.rejections_total;
  if (aiding_attempts_this_update > 0 &&
      aiding_rejections_this_update < aiding_attempts_this_update) {
    mark_navigation_healthy();
  } else if (rejections_delta > 0) {
    mark_navigation_degraded();
  }

  // J-NAV-FDIR-REACQ-15 — sample-clocked rejection accumulator. The former
  // implementation decayed this on every 100 Hz control tick but incremented
  // it only on a 10 Hz GNSS sample. With decay=0.9 its mathematical ceiling
  // was ~1.54, so the default threshold 30 was unreachable. It also let an
  // accepted barometer sample hide a rejected GNSS fix on the same tick.
  // Rejections now accumulate on the GNSS sample clock and decay only when
  // GNSS itself is accepted. Other aids use the same rule only on ticks where
  // GNSS was not sampled. Crossing the threshold arms one-tick-deferred
  // covariance re-acquisition. No wall-clock or tick-rate dependence.
  if (cfg_.reacquire_att_sigma_rad > 0.0) {
    if (gps_attempted_this_update) {
      if (gps_rejected_this_update) {
        rejection_accum_ += Scalar{1};
      } else {
        rejection_accum_ *= cfg_.reacquire_rejection_decay;
      }
    } else if (aiding_attempts_this_update > 0) {
      if (aiding_rejections_this_update == aiding_attempts_this_update) {
        rejection_accum_ +=
            static_cast<Scalar>(aiding_rejections_this_update);
      } else {
        rejection_accum_ *= cfg_.reacquire_rejection_decay;
      }
    }
    if (rejection_accum_ >= cfg_.reacquire_rejection_accum_threshold) {
      reacquire_pending_ = true;
    }
  }

  // 2) Bound and sanitize state after the update to prevent run-away
  // before data exits this backend.
  const auto &nom = ekf_.state();
  const NavigationFailureReason failure = navigation_failure_reason(
      nom, ekf_.covariance(), cfg_, consecutive_rejection_steps_);
  if (failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(failure);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- Output -------------------------------------------------------
  NavState ns;
  ns.t = t;
  ns.pos_ned = nom.pos_ned;
  ns.vel_ned = nom.vel_ned;
  ns.quat = nom.quat_body_to_ned;
  ns.omega_body = s.angular_velocity; // gyro-derived rate (post-bias removed)
  ns.mass = s.mass;
  ns.thrust = s.thrust;
  // J-3LOOP-ACCEL-FEEDBACK — publish the measured body specific force so an
  // acceleration-tracking autopilot (three-loop, M130 _apc_autopilot mirror)
  // closes its outer loop on the SENSED accel instead of running open-loop.
  // Without this, nav.has_accel_body stayed false, the three-loop saw
  // accel_err = accel_cmd − 0 (never reduced by feedback), commanded max
  // moment every tick, and departed (root cause of the Rule #104 limit-
  // cycle). `specific_force_body` is imu.accel_m_s2 (the accelerometer
  // reading) captured above; NaN ⇒ no IMU sample this tick ⇒ leave the
  // field absent (bit-exact legacy for consumers that don't read it).
  if (specific_force_body.allFinite()) {
    ns.accel_body = specific_force_body;
    ns.has_accel_body = true;
  }
  if (s.has_actuator_positions) {
    ns.actuator_positions = s.actuator_positions;
    ns.has_actuator_positions = true;
  }
  if (long_range_mode_ && s.has_altitude_km) {
    ns.alt = s.altitude_km * 1000.0;
  } else {
    ns.alt = -ns.pos_ned(2);
  }
  return ns;
}

NavState EKF15Navigation::update_flight(Scalar t, const FlightNavInput &input) {
  if (navigation_failed())
    return invalid_nav_state(t, input.flight_phase);
  if (!initialized_ && (!input.gps_valid || !input.alignment_valid)) {
    const NavigationFailureReason input_failure =
        validate_waiting_flight_input(t, input);
    if (input_failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(input_failure);
    }
    return invalid_nav_state(t, input.flight_phase);
  }
  FlightNavInput fresh_input;
  const NavigationFailureReason input_failure =
      prepare_flight_measurements(t, input, fresh_input);
  if (input_failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(input_failure);
    return invalid_nav_state(t, input.flight_phase);
  }
  NavState ns = update(t, flight_input_carrier(fresh_input));
  ns.t = t;
  ns.flight_phase = input.flight_phase;
  return ns;
}

#endif // JIHAD_INCLUDE_EKF15

#if JIHAD_INCLUDE_UKF15
// ===========================================================================
// UKF15Navigation
// ===========================================================================
UKF15Navigation::UKF15Navigation(bool long_range_mode, UKF15NavConfig cfg)
    : long_range_mode_(long_range_mode), cfg_(cfg), ukf_() {
  nav::Ukf15Config ukf_cfg;
  ukf_cfg.gate_innovations = cfg_.gate_innovations;
  ukf_cfg.alpha = cfg_.alpha;
  ukf_cfg.beta = cfg_.beta;
  ukf_cfg.kappa = cfg_.kappa;
  ukf_cfg.process_noise = cfg_.process_noise; // J-R7.62 (dt-safe σ²·dt)
  ukf_cfg.gravity_ned =
      cfg_.gravity_ned; // Rule #108 (plant launch-site gravity)
  ukf_ = nav::Ukf15(ukf_cfg);
  rng_.seed(resolve_seed(cfg_.seed));
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.last_status = NavigationSensorStatus::Unsupported;
}

void UKF15Navigation::reset() {
  ukf_.reset();
  reset_flight_measurement_history();
  initialized_ = false;
  last_t_ = 0.0;
  last_gps_t_ = -1.0;
  last_baro_t_ = -1.0;
  last_rejections_total_ = 0;
  consecutive_rejection_steps_ = 0;
  gps_diag_ = {};
  imu_diag_ = {};
  baro_diag_ = {};
  mag_diag_ = {};
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.last_status = NavigationSensorStatus::Unsupported;
  mark_navigation_reset();
}

Scalar UKF15Navigation::gauss(Scalar sigma) {
  if (sigma <= 0.0)
    return 0.0;
  std::normal_distribution<Scalar> d(0.0, sigma);
  return d(rng_);
}

Vector3 UKF15Navigation::gauss_vec3(Scalar sigma) {
  return Vector3(gauss(sigma), gauss(sigma), gauss(sigma));
}

NavState UKF15Navigation::update(Scalar t, const SimSnapshot &s) {
  if (navigation_failed())
    return invalid_nav_state(t, s.flight_phase);
  if (initialized_ && kalman_state_corrupted(ukf_.state(), ukf_.covariance())) {
    reset();
    mark_navigation_failed(NavigationFailureReason::NonFiniteStateOrCovariance);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- First call: bootstrap from truth -------------------------------
  if (!initialized_) {
    const NavigationFailureReason failure =
        initialization_failure_reason(t, s, cfg_);
    if (failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(failure);
      return invalid_nav_state(t, s.flight_phase);
    }
    nav::NavStateInternal init;
    init.pos_ned = s.position;
    init.vel_ned = s.velocity;
    init.quat_body_to_ned = s.quaternion;
    init.t = t;
    ukf_.initialize(init, nav::Ukf15::default_initial_covariance());
    initialized_ = true;
    mark_navigation_initialized();
    last_t_ = t;
    last_gps_t_ = t;
    last_baro_t_ = t;
    NavState ns;
    ns.t = t;
    ns.pos_ned = init.pos_ned;
    ns.vel_ned = init.vel_ned;
    ns.quat = init.quat_body_to_ned;
    ns.omega_body = s.angular_velocity;
    ns.mass = s.mass;
    ns.thrust = s.thrust;
    ns.alt = -ns.pos_ned(2);
    return ns;
  }

  // ---- Predict step --------------------------------------------------
  Scalar dt = t - last_t_;
  last_t_ = t;
  if (dt > 0.0) {
    nav::ImuSample imu;
    if (read_imu_once(imu_, dt, imu)) {
    } else {
      imu.dt = dt;
      imu.gyro_rad_s =
          Vector3(s.angular_velocity) + (cfg_.add_measurement_noise
                                             ? gauss_vec3(cfg_.imu_gyro_noise)
                                             : Vector3::Zero());
      Vector3 acc_b;
      if (s.has_accel_body) {
        acc_b = Vector3(s.accel_body);
      } else {
        acc_b = Vector3(0.0, 0.0, -9.80665);
      }
      if (cfg_.add_measurement_noise)
        acc_b += gauss_vec3(cfg_.imu_accel_noise);
      imu.accel_m_s2 = acc_b;
    }
    ukf_.predict(imu);
    record_imu_propagation(imu_diag_, t,
                           imu.dt > 0.0 && imu.gyro_rad_s.allFinite() &&
                               imu.accel_m_s2.allFinite());
  }

  int aiding_attempts_this_update = 0;
  int aiding_rejections_this_update = 0;

  // ---- GPS update (rate-gated) ---------------------------------------
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // fault wires: (a) skip GPS when jammed by F.5 / I.3 GPS-EMI /
  // I.4 X-class solar (severity > 0.9); (b) add F.4 spoofing offset
  // to measured position; (c) inflate noise sigma during I.4 solar
  // sub-catastrophic events. The shared helpers (gps_fault_suppress
  // + solar_gps_sigma_scale) ensure the same logic across the 4
  // Kalman wrappers (Rule #23 single source). Default snapshot
  // fault fields ⇒ bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
  if (s.gps_available && cfg_.gps_update_hz > 0.0 && !gps_fault_suppress(s)) {
    Scalar gps_period = 1.0 / cfg_.gps_update_hz;
    if (last_gps_t_ < 0.0 || (t - last_gps_t_) >= gps_period - 1e-9) {
      const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
      const Scalar pos_sigma = cfg_.gps_pos_sigma_m * solar_scale;
      const Scalar vel_sigma = cfg_.gps_vel_sigma_m_s * solar_scale;
      const Scalar pos_noise_sigma = cfg_.gps_pos_noise_sigma_m * solar_scale;
      const Scalar vel_noise_sigma = cfg_.gps_vel_noise_sigma_m_s * solar_scale;
      const Vector3 spoof_offset(s.fault_gps_position_offset_ned(0),
                                 s.fault_gps_position_offset_ned(1),
                                 s.fault_gps_position_offset_ned(2));
      Vector3 gps_position_ned_m;
      Vector3 gps_velocity_ned_m_s;
      synthetic_gps_truth(s, cfg_, gps_position_ned_m, gps_velocity_ned_m_s);
      nav::GpsMeas meas;
      meas.pos_ned = gps_position_ned_m + spoof_offset +
                     (cfg_.add_measurement_noise ? gauss_vec3(pos_noise_sigma)
                                                 : Vector3::Zero());
      meas.vel_ned = gps_velocity_ned_m_s + (cfg_.add_measurement_noise
                                                ? gauss_vec3(vel_noise_sigma)
                                                : Vector3::Zero());
      meas.pos_sigma_m = pos_sigma;
      meas.vel_sigma_m_s = vel_sigma;
      meas.has_velocity = true;
      const nav::MeasurementUpdateOutcome outcome = ukf_.update_gps(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(gps_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_gps_t_ = t;
    }
  }

  // ---- Baro update (rate-gated) --------------------------------------
  if (s.baro_available && cfg_.baro_update_hz > 0.0) {
    Scalar baro_period = 1.0 / cfg_.baro_update_hz;
    if (last_baro_t_ < 0.0 || (t - last_baro_t_) >= baro_period - 1e-9) {
      nav::BaroMeas meas;
      Scalar alt{};
      if (long_range_mode_ && s.has_altitude_km) {
        alt = s.altitude_km * 1000.0;
      } else {
        alt = -s.position(2);
      }
      const Scalar baro_sigma =
          baro_altitude_sigma_m(cfg_.baro_sigma_pa, cfg_.baro_sigma_m, alt);
      const Scalar baro_noise_sigma = baro_altitude_sigma_m(
          cfg_.baro_noise_sigma_pa, cfg_.baro_noise_sigma_m, alt);
      meas.altitude_m = alt + s.baro_altitude_offset_m +
                        (cfg_.add_measurement_noise ? gauss(baro_noise_sigma) : 0.0);
      meas.sigma_m = baro_sigma;
      const nav::MeasurementUpdateOutcome outcome = ukf_.update_baro(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(baro_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_baro_t_ = t;
    }
  }

  // ---- FDIR divergence monitor + recovery ---------------------------
  const auto &diag = ukf_.diagnostics();
  const int rejections_delta = diag.rejections_total - last_rejections_total_;
  update_aiding_rejection_streak(aiding_attempts_this_update,
                                 aiding_rejections_this_update,
                                 consecutive_rejection_steps_);
  last_rejections_total_ = diag.rejections_total;
  if (rejections_delta > 0) {
    mark_navigation_degraded();
  } else {
    mark_navigation_healthy();
  }

  const auto &nom = ukf_.state();
  const NavigationFailureReason failure = navigation_failure_reason(
      nom, ukf_.covariance(), cfg_, consecutive_rejection_steps_);
  if (failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(failure);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- Output ---------------------------------------------------------
  NavState ns;
  ns.t = t;
  ns.pos_ned = nom.pos_ned;
  ns.vel_ned = nom.vel_ned;
  ns.quat = nom.quat_body_to_ned;
  ns.omega_body = s.angular_velocity;
  ns.mass = s.mass;
  ns.thrust = s.thrust;
  if (s.has_actuator_positions) {
    ns.actuator_positions = s.actuator_positions;
    ns.has_actuator_positions = true;
  }
  if (long_range_mode_ && s.has_altitude_km) {
    ns.alt = s.altitude_km * 1000.0;
  } else {
    ns.alt = -ns.pos_ned(2);
  }
  return ns;
}

NavState UKF15Navigation::update_flight(Scalar t, const FlightNavInput &input) {
  if (navigation_failed())
    return invalid_nav_state(t, input.flight_phase);
  if (!initialized_ && (!input.gps_valid || !input.alignment_valid)) {
    const NavigationFailureReason input_failure =
        validate_waiting_flight_input(t, input);
    if (input_failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(input_failure);
    }
    return invalid_nav_state(t, input.flight_phase);
  }
  FlightNavInput fresh_input;
  const NavigationFailureReason input_failure =
      prepare_flight_measurements(t, input, fresh_input);
  if (input_failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(input_failure);
    return invalid_nav_state(t, input.flight_phase);
  }
  NavState ns = update(t, flight_input_carrier(fresh_input));
  ns.t = t;
  ns.flight_phase = input.flight_phase;
  return ns;
}

#endif // JIHAD_INCLUDE_UKF15

#if JIHAD_INCLUDE_CKF15
// ===========================================================================
// CKF15Navigation (R3.5.2)
// ===========================================================================
CKF15Navigation::CKF15Navigation(bool long_range_mode, CKF15NavConfig cfg)
    : long_range_mode_(long_range_mode), cfg_(cfg), ckf_() {
  nav::Ckf15Config ckf_cfg;
  ckf_cfg.gate_innovations = cfg_.gate_innovations;
  // CKF has no α/β/κ (the whole point vs UKF).
  ckf_cfg.process_noise = cfg_.process_noise; // J-R7.62 (dt-safe σ²·dt)
  ckf_cfg.gravity_ned =
      cfg_.gravity_ned; // Rule #108 (plant launch-site gravity)
  ckf_ = nav::Ckf15(ckf_cfg);
  rng_.seed(resolve_seed(cfg_.seed));
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.last_status = NavigationSensorStatus::Unsupported;
}

void CKF15Navigation::reset() {
  ckf_.reset();
  reset_flight_measurement_history();
  initialized_ = false;
  last_t_ = 0.0;
  last_gps_t_ = -1.0;
  last_baro_t_ = -1.0;
  last_rejections_total_ = 0;
  consecutive_rejection_steps_ = 0;
  gps_diag_ = {};
  imu_diag_ = {};
  baro_diag_ = {};
  mag_diag_ = {};
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.last_status = NavigationSensorStatus::Unsupported;
  mark_navigation_reset();
}

Scalar CKF15Navigation::gauss(Scalar sigma) {
  if (sigma <= 0.0)
    return 0.0;
  std::normal_distribution<Scalar> d(0.0, sigma);
  return d(rng_);
}

Vector3 CKF15Navigation::gauss_vec3(Scalar sigma) {
  return Vector3(gauss(sigma), gauss(sigma), gauss(sigma));
}

NavState CKF15Navigation::update(Scalar t, const SimSnapshot &s) {
  if (navigation_failed())
    return invalid_nav_state(t, s.flight_phase);
  if (initialized_ && kalman_state_corrupted(ckf_.state(), ckf_.covariance())) {
    reset();
    mark_navigation_failed(NavigationFailureReason::NonFiniteStateOrCovariance);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- First call: bootstrap from truth -------------------------------
  if (!initialized_) {
    const NavigationFailureReason failure =
        initialization_failure_reason(t, s, cfg_);
    if (failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(failure);
      return invalid_nav_state(t, s.flight_phase);
    }
    nav::NavStateInternal init;
    init.pos_ned = s.position;
    init.vel_ned = s.velocity;
    init.quat_body_to_ned = s.quaternion;
    init.t = t;
    ckf_.initialize(init, nav::Ckf15::default_initial_covariance());
    initialized_ = true;
    mark_navigation_initialized();
    last_t_ = t;
    last_gps_t_ = t;
    last_baro_t_ = t;
    NavState ns;
    ns.t = t;
    ns.pos_ned = init.pos_ned;
    ns.vel_ned = init.vel_ned;
    ns.quat = init.quat_body_to_ned;
    ns.omega_body = s.angular_velocity;
    ns.mass = s.mass;
    ns.thrust = s.thrust;
    ns.alt = -ns.pos_ned(2);
    return ns;
  }

  // ---- Predict step --------------------------------------------------
  Scalar dt = t - last_t_;
  last_t_ = t;
  if (dt > 0.0) {
    nav::ImuSample imu;
    if (read_imu_once(imu_, dt, imu)) {
    } else {
      imu.dt = dt;
      imu.gyro_rad_s =
          Vector3(s.angular_velocity) + (cfg_.add_measurement_noise
                                             ? gauss_vec3(cfg_.imu_gyro_noise)
                                             : Vector3::Zero());
      Vector3 acc_b;
      if (s.has_accel_body) {
        acc_b = Vector3(s.accel_body);
      } else {
        acc_b = Vector3(0.0, 0.0, -9.80665);
      }
      if (cfg_.add_measurement_noise)
        acc_b += gauss_vec3(cfg_.imu_accel_noise);
      imu.accel_m_s2 = acc_b;
    }
    ckf_.predict(imu);
    record_imu_propagation(imu_diag_, t,
                           imu.dt > 0.0 && imu.gyro_rad_s.allFinite() &&
                               imu.accel_m_s2.allFinite());
  }

  int aiding_attempts_this_update = 0;
  int aiding_rejections_this_update = 0;

  // ---- GPS update (rate-gated) ---------------------------------------
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // fault wires: (a) skip GPS when jammed by F.5 / I.3 GPS-EMI /
  // I.4 X-class solar (severity > 0.9); (b) add F.4 spoofing offset
  // to measured position; (c) inflate noise sigma during I.4 solar
  // sub-catastrophic events. The shared helpers (gps_fault_suppress
  // + solar_gps_sigma_scale) ensure the same logic across the 4
  // Kalman wrappers (Rule #23 single source). Default snapshot
  // fault fields ⇒ bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
  if (s.gps_available && cfg_.gps_update_hz > 0.0 && !gps_fault_suppress(s)) {
    Scalar gps_period = 1.0 / cfg_.gps_update_hz;
    if (last_gps_t_ < 0.0 || (t - last_gps_t_) >= gps_period - 1e-9) {
      const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
      const Scalar pos_sigma = cfg_.gps_pos_sigma_m * solar_scale;
      const Scalar vel_sigma = cfg_.gps_vel_sigma_m_s * solar_scale;
      const Scalar pos_noise_sigma = cfg_.gps_pos_noise_sigma_m * solar_scale;
      const Scalar vel_noise_sigma = cfg_.gps_vel_noise_sigma_m_s * solar_scale;
      const Vector3 spoof_offset(s.fault_gps_position_offset_ned(0),
                                 s.fault_gps_position_offset_ned(1),
                                 s.fault_gps_position_offset_ned(2));
      Vector3 gps_position_ned_m;
      Vector3 gps_velocity_ned_m_s;
      synthetic_gps_truth(s, cfg_, gps_position_ned_m, gps_velocity_ned_m_s);
      nav::GpsMeas meas;
      meas.pos_ned = gps_position_ned_m + spoof_offset +
                     (cfg_.add_measurement_noise ? gauss_vec3(pos_noise_sigma)
                                                 : Vector3::Zero());
      meas.vel_ned = gps_velocity_ned_m_s + (cfg_.add_measurement_noise
                                                ? gauss_vec3(vel_noise_sigma)
                                                : Vector3::Zero());
      meas.pos_sigma_m = pos_sigma;
      meas.vel_sigma_m_s = vel_sigma;
      meas.has_velocity = true;
      const nav::MeasurementUpdateOutcome outcome = ckf_.update_gps(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(gps_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_gps_t_ = t;
    }
  }

  // ---- Baro update (rate-gated) --------------------------------------
  if (s.baro_available && cfg_.baro_update_hz > 0.0) {
    Scalar baro_period = 1.0 / cfg_.baro_update_hz;
    if (last_baro_t_ < 0.0 || (t - last_baro_t_) >= baro_period - 1e-9) {
      nav::BaroMeas meas;
      Scalar alt{};
      if (long_range_mode_ && s.has_altitude_km) {
        alt = s.altitude_km * 1000.0;
      } else {
        alt = -s.position(2);
      }
      const Scalar baro_sigma =
          baro_altitude_sigma_m(cfg_.baro_sigma_pa, cfg_.baro_sigma_m, alt);
      const Scalar baro_noise_sigma = baro_altitude_sigma_m(
          cfg_.baro_noise_sigma_pa, cfg_.baro_noise_sigma_m, alt);
      meas.altitude_m = alt + s.baro_altitude_offset_m +
                        (cfg_.add_measurement_noise ? gauss(baro_noise_sigma) : 0.0);
      meas.sigma_m = baro_sigma;
      const nav::MeasurementUpdateOutcome outcome = ckf_.update_baro(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(baro_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_baro_t_ = t;
    }
  }

  // ---- FDIR divergence monitor + recovery ---------------------------
  const auto &diag = ckf_.diagnostics();
  const int rejections_delta = diag.rejections_total - last_rejections_total_;
  update_aiding_rejection_streak(aiding_attempts_this_update,
                                 aiding_rejections_this_update,
                                 consecutive_rejection_steps_);
  last_rejections_total_ = diag.rejections_total;
  if (rejections_delta > 0) {
    mark_navigation_degraded();
  } else {
    mark_navigation_healthy();
  }

  const auto &nom = ckf_.state();
  const NavigationFailureReason failure = navigation_failure_reason(
      nom, ckf_.covariance(), cfg_, consecutive_rejection_steps_);
  if (failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(failure);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- Output ---------------------------------------------------------
  NavState ns;
  ns.t = t;
  ns.pos_ned = nom.pos_ned;
  ns.vel_ned = nom.vel_ned;
  ns.quat = nom.quat_body_to_ned;
  ns.omega_body = s.angular_velocity;
  ns.mass = s.mass;
  ns.thrust = s.thrust;
  if (s.has_actuator_positions) {
    ns.actuator_positions = s.actuator_positions;
    ns.has_actuator_positions = true;
  }
  if (long_range_mode_ && s.has_altitude_km) {
    ns.alt = s.altitude_km * 1000.0;
  } else {
    ns.alt = -ns.pos_ned(2);
  }
  return ns;
}

NavState CKF15Navigation::update_flight(Scalar t, const FlightNavInput &input) {
  if (navigation_failed())
    return invalid_nav_state(t, input.flight_phase);
  if (!initialized_ && (!input.gps_valid || !input.alignment_valid)) {
    const NavigationFailureReason input_failure =
        validate_waiting_flight_input(t, input);
    if (input_failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(input_failure);
    }
    return invalid_nav_state(t, input.flight_phase);
  }
  FlightNavInput fresh_input;
  const NavigationFailureReason input_failure =
      prepare_flight_measurements(t, input, fresh_input);
  if (input_failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(input_failure);
    return invalid_nav_state(t, input.flight_phase);
  }
  NavState ns = update(t, flight_input_carrier(fresh_input));
  ns.t = t;
  ns.flight_phase = input.flight_phase;
  return ns;
}

#endif // JIHAD_INCLUDE_CKF15

#if JIHAD_INCLUDE_EKF22
// ===========================================================================
// EKF22Navigation (R3.15 — Type-2 follow-up)
// ===========================================================================
EKF22Navigation::EKF22Navigation(bool long_range_mode, EKF22NavConfig cfg)
    : long_range_mode_(long_range_mode), cfg_(cfg), ekf_() {
  nav::Ekf22Config ekf_cfg;
  ekf_cfg.gate_innovations = cfg_.gate_innovations;
  ekf_cfg.process_noise = cfg_.process_noise; // J-R7.62 (dt-safe σ²·dt)
  ekf_cfg.gravity_ned =
      cfg_.gravity_ned; // Rule #108 (plant launch-site gravity)
  ekf_ = nav::Ekf22(ekf_cfg);
  rng_.seed(resolve_seed(cfg_.seed));
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.supported = true;
}

void EKF22Navigation::reset() {
  ekf_.reset();
  reset_flight_measurement_history();
  initialized_ = false;
  last_t_ = 0.0;
  last_gps_t_ = -1.0;
  last_baro_t_ = -1.0;
  last_mag_t_ = -1.0;
  last_rejections_total_ = 0;
  consecutive_rejection_steps_ = 0;
  gps_diag_ = {};
  imu_diag_ = {};
  baro_diag_ = {};
  mag_diag_ = {};
  gps_diag_.supported = imu_diag_.supported = baro_diag_.supported = true;
  mag_diag_.supported = true;
  mark_navigation_reset();
}

Scalar EKF22Navigation::gauss(Scalar sigma) {
  if (sigma <= 0.0)
    return 0.0;
  std::normal_distribution<Scalar> d(0.0, sigma);
  return d(rng_);
}

Vector3 EKF22Navigation::gauss_vec3(Scalar sigma) {
  return Vector3(gauss(sigma), gauss(sigma), gauss(sigma));
}

NavState EKF22Navigation::update(Scalar t, const SimSnapshot &s) {
  if (navigation_failed())
    return invalid_nav_state(t, s.flight_phase);
  if (initialized_ && kalman_state_corrupted(ekf_.state(), ekf_.covariance())) {
    reset();
    mark_navigation_failed(NavigationFailureReason::NonFiniteStateOrCovariance);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- First call: bootstrap from truth -------------------------------
  if (!initialized_) {
    const NavigationFailureReason failure =
        initialization_failure_reason(t, s, cfg_);
    if (failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(failure);
      return invalid_nav_state(t, s.flight_phase);
    }
    nav::NavStateInternal init;
    init.pos_ned = s.position;
    init.vel_ned = s.velocity;
    init.quat_body_to_ned = s.quaternion;
    // Initialise the EKF22-only states from the config so that the
    // mag-update residuals are O(noise) rather than O(field) on the
    // first measurement. Without this, the first mag innovation
    // would be ~50 kT and the gating logic would either diverge
    // (gate disabled) or reject every sample (gate enabled).
    // The cast lifts the unaligned StoredVec3 to an aligned Vector3.
    init.mag_earth_nt = Vector3(cfg_.earth_field_ned_nt);
    init.t = t;
    ekf_.initialize(init, nav::Ekf22::default_initial_covariance());
    initialized_ = true;
    mark_navigation_initialized();
    last_t_ = t;
    last_gps_t_ = t;
    last_baro_t_ = t;
    last_mag_t_ = t;
    NavState ns;
    ns.t = t;
    ns.pos_ned = init.pos_ned;
    ns.vel_ned = init.vel_ned;
    ns.quat = init.quat_body_to_ned;
    ns.omega_body = s.angular_velocity;
    ns.mass = s.mass;
    ns.thrust = s.thrust;
    ns.alt = -ns.pos_ned(2);
    return ns;
  }

  // ---- Predict step ---------------------------------------------------
  Scalar dt = t - last_t_;
  last_t_ = t;
  if (dt > 0.0) {
    nav::ImuSample imu;
    if (read_imu_once(imu_, dt, imu)) {
    } else {
      imu.dt = dt;
      imu.gyro_rad_s =
          Vector3(s.angular_velocity) + (cfg_.add_measurement_noise
                                             ? gauss_vec3(cfg_.imu_gyro_noise)
                                             : Vector3::Zero());
      Vector3 acc_b;
      if (s.has_accel_body) {
        acc_b = Vector3(s.accel_body);
      } else {
        acc_b = Vector3(0.0, 0.0, -9.80665);
      }
      if (cfg_.add_measurement_noise)
        acc_b += gauss_vec3(cfg_.imu_accel_noise);
      imu.accel_m_s2 = acc_b;
    }
    ekf_.predict(imu);
    record_imu_propagation(imu_diag_, t,
                           imu.dt > 0.0 && imu.gyro_rad_s.allFinite() &&
                               imu.accel_m_s2.allFinite());
  }

  int aiding_attempts_this_update = 0;
  int aiding_rejections_this_update = 0;

  // ---- GPS update (rate-gated) ---------------------------------------
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // fault wires: (a) skip GPS when jammed by F.5 / I.3 GPS-EMI /
  // I.4 X-class solar (severity > 0.9); (b) add F.4 spoofing offset
  // to measured position; (c) inflate noise sigma during I.4 solar
  // sub-catastrophic events. The shared helpers (gps_fault_suppress
  // + solar_gps_sigma_scale) ensure the same logic across the 4
  // Kalman wrappers (Rule #23 single source). Default snapshot
  // fault fields ⇒ bit-exact pre-J-FAULT-WIRE baseline (Rule #20).
  if (s.gps_available && cfg_.gps_update_hz > 0.0 && !gps_fault_suppress(s)) {
    Scalar gps_period = 1.0 / cfg_.gps_update_hz;
    if (last_gps_t_ < 0.0 || (t - last_gps_t_) >= gps_period - 1e-9) {
      const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
      const Scalar pos_sigma = cfg_.gps_pos_sigma_m * solar_scale;
      const Scalar vel_sigma = cfg_.gps_vel_sigma_m_s * solar_scale;
      const Scalar pos_noise_sigma = cfg_.gps_pos_noise_sigma_m * solar_scale;
      const Scalar vel_noise_sigma = cfg_.gps_vel_noise_sigma_m_s * solar_scale;
      const Vector3 spoof_offset(s.fault_gps_position_offset_ned(0),
                                 s.fault_gps_position_offset_ned(1),
                                 s.fault_gps_position_offset_ned(2));
      Vector3 gps_position_ned_m;
      Vector3 gps_velocity_ned_m_s;
      synthetic_gps_truth(s, cfg_, gps_position_ned_m, gps_velocity_ned_m_s);
      nav::GpsMeas meas;
      meas.pos_ned = gps_position_ned_m + spoof_offset +
                     (cfg_.add_measurement_noise ? gauss_vec3(pos_noise_sigma)
                                                 : Vector3::Zero());
      meas.vel_ned = gps_velocity_ned_m_s + (cfg_.add_measurement_noise
                                                ? gauss_vec3(vel_noise_sigma)
                                                : Vector3::Zero());
      meas.pos_sigma_m = pos_sigma;
      meas.vel_sigma_m_s = vel_sigma;
      meas.has_velocity = true;
      const nav::MeasurementUpdateOutcome outcome = ekf_.update_gps(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(gps_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_gps_t_ = t;
    }
  }

  // ---- Baro update (rate-gated) --------------------------------------
  if (s.baro_available && cfg_.baro_update_hz > 0.0) {
    Scalar baro_period = 1.0 / cfg_.baro_update_hz;
    if (last_baro_t_ < 0.0 || (t - last_baro_t_) >= baro_period - 1e-9) {
      nav::BaroMeas meas;
      Scalar alt{};
      if (long_range_mode_ && s.has_altitude_km) {
        alt = s.altitude_km * 1000.0;
      } else {
        alt = -s.position(2);
      }
      const Scalar baro_sigma =
          baro_altitude_sigma_m(cfg_.baro_sigma_pa, cfg_.baro_sigma_m, alt);
      const Scalar baro_noise_sigma = baro_altitude_sigma_m(
          cfg_.baro_noise_sigma_pa, cfg_.baro_noise_sigma_m, alt);
      meas.altitude_m = alt + s.baro_altitude_offset_m +
                        (cfg_.add_measurement_noise ? gauss(baro_noise_sigma) : 0.0);
      meas.sigma_m = baro_sigma;
      const nav::MeasurementUpdateOutcome outcome = ekf_.update_baro(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(baro_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_baro_t_ = t;
    }
  }

  // ---- Mag update (rate-gated, opt-in) -------------------------------
  // Synthesise a body-frame mag reading by rotating the configured
  // earth field through the current quaternion. With noise enabled
  // the residuals exercise the mag-bias states; without noise the
  // filter sees zero residual but still propagates the Jacobian.
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // mag fault wire: skip the mag update when EMI Mag channel is
  // armed OR I.4 solar event is catastrophic. The Mag-EMI bit (2)
  // is queried via the same bitmask helper as GPS; the solar
  // suppress + sigma scaling uses the same heuristic boundaries
  // (severity > 0.9 fully suppresses; lower severity inflates the
  // mag sigma 1× → 10× — magnetic disturbance during a solar
  // proton event scales similarly to GNSS receiver noise per
  // NOAA G-class scaling). Bit-exact preservation: default snapshot
  // ⇒ mag_fault_suppress returns false ⇒ solar_scale = 1.0 ⇒ same
  // mag_body + sigma_nt as pre-J-FAULT-WIRE (Rule #20).
  if (s.mag_available && cfg_.synthesize_mag && cfg_.mag_update_hz > 0.0 &&
      !mag_fault_suppress(s)) {
    Scalar mag_period = 1.0 / cfg_.mag_update_hz;
    if (last_mag_t_ < 0.0 || (t - last_mag_t_) >= mag_period - 1e-9) {
      const Scalar solar_scale = solar_gps_sigma_scale(s.fault_solar_severity);
      const Scalar mag_sigma = cfg_.mag_sigma_nt * solar_scale;
      const Scalar mag_noise_sigma = cfg_.mag_noise_sigma_nt * solar_scale;
      Vector3 mag_body;
      if (s.has_mag_body_measurement) {
        mag_body = Vector3(s.mag_body_measurement_nt);
      } else {
        // Simulation-only synthesis from plant attitude.
        const StoredVec4 &q = s.quaternion;
        Scalar w = q(0), x = q(1), y = q(2), z = q(3);
        Vector3 vn = Vector3(cfg_.earth_field_ned_nt);
        Matrix3 R_ned_to_body;
        R_ned_to_body << 1 - 2 * (y * y + z * z), 2 * (x * y + w * z),
            2 * (x * z - w * y), 2 * (x * y - w * z), 1 - 2 * (x * x + z * z),
            2 * (y * z + w * x), 2 * (x * z + w * y), 2 * (y * z - w * x),
            1 - 2 * (x * x + y * y);
        mag_body = distort_synthetic_mag(R_ned_to_body * vn, cfg_);
        if (cfg_.add_measurement_noise) {
          mag_body += gauss_vec3(mag_noise_sigma);
        }
      }
      nav::MagMeas meas;
      meas.field_body_nt = mag_body;
      meas.sigma_nt = mag_sigma;
      const nav::MeasurementUpdateOutcome outcome = ekf_.update_mag(meas);
      const bool accepted = outcome == nav::MeasurementUpdateOutcome::Accepted;
      record_measurement(mag_diag_, t, accepted);
      ++aiding_attempts_this_update;
      if (!accepted) {
        ++aiding_rejections_this_update;
      }
      last_mag_t_ = t;
    }
  }

  // ---- FDIR divergence monitor + recovery ---------------------------
  const auto &diag = ekf_.diagnostics();
  const int rejections_delta = diag.rejections_total - last_rejections_total_;
  update_aiding_rejection_streak(aiding_attempts_this_update,
                                 aiding_rejections_this_update,
                                 consecutive_rejection_steps_);
  last_rejections_total_ = diag.rejections_total;
  if (rejections_delta > 0) {
    mark_navigation_degraded();
  } else {
    mark_navigation_healthy();
  }

  const auto &nom = ekf_.state();
  const NavigationFailureReason failure = navigation_failure_reason(
      nom, ekf_.covariance(), cfg_, consecutive_rejection_steps_);
  if (failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(failure);
    return invalid_nav_state(t, s.flight_phase);
  }

  // ---- Output --------------------------------------------------------
  NavState ns;
  ns.t = t;
  ns.pos_ned = nom.pos_ned;
  ns.vel_ned = nom.vel_ned;
  ns.quat = nom.quat_body_to_ned;
  ns.omega_body = s.angular_velocity;
  ns.mass = s.mass;
  ns.thrust = s.thrust;
  if (s.has_actuator_positions) {
    ns.actuator_positions = s.actuator_positions;
    ns.has_actuator_positions = true;
  }
  if (long_range_mode_ && s.has_altitude_km) {
    ns.alt = s.altitude_km * 1000.0;
  } else {
    ns.alt = -ns.pos_ned(2);
  }
  return ns;
}

NavState EKF22Navigation::update_flight(Scalar t, const FlightNavInput &input) {
  if (navigation_failed())
    return invalid_nav_state(t, input.flight_phase);
  if (!initialized_ && (!input.gps_valid || !input.alignment_valid)) {
    const NavigationFailureReason input_failure =
        validate_waiting_flight_input(t, input);
    if (input_failure != NavigationFailureReason::None) {
      reset();
      mark_navigation_failed(input_failure);
    }
    return invalid_nav_state(t, input.flight_phase);
  }
  FlightNavInput fresh_input;
  const NavigationFailureReason input_failure =
      prepare_flight_measurements(t, input, fresh_input);
  if (input_failure != NavigationFailureReason::None) {
    reset();
    mark_navigation_failed(input_failure);
    return invalid_nav_state(t, input.flight_phase);
  }
  NavState ns = update(t, flight_input_carrier(fresh_input));
  ns.t = t;
  ns.flight_phase = input.flight_phase;
  return ns;
}
#endif // JIHAD_INCLUDE_EKF22

// ===========================================================================
// J-R3.5.x-chain-runner — EstimatorChainNavigation
// ===========================================================================
EstimatorChainNavigation::EstimatorChainNavigation(
    bool long_range_mode, std::vector<ChainStageConfig> stages,
    std::optional<uint64_t> seed)
    : long_range_mode_(long_range_mode), stages_(std::move(stages)) {
  // Rule #13: empty stages is a configuration error.
  if (stages_.empty()) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "EstimatorChainNavigation: stages must not be empty"));
  }
  // Build child backends.
  for (const auto &stage : stages_) {
    if (!stage.enabled) {
      children_.push_back(nullptr);
      continue;
    }
    children_.push_back(build_child(stage.backend_id, seed));
  }
  // Rule #13: at least one enabled child.
  bool has_any = false;
  for (const auto &c : children_) {
    if (c) {
      has_any = true;
      break;
    }
  }
  if (!has_any) {
    JIHAD_THROW_OR_TRAP(
        std::invalid_argument("EstimatorChainNavigation: no enabled stages"));
  }
}

void EstimatorChainNavigation::set_imu(hal::IIMU *imu) noexcept {
  // The chain is itself the runner-facing NavigationBackend, but every child
  // performs its own predict. Propagate the one sampled/calibrated IMU source
  // to all enabled children so an estimator handoff cannot silently switch
  // from faulted sensor data back to plant truth.
  NavigationBackend::set_imu(imu);
  for (auto &child : children_) {
    if (child) {
      child->set_imu(imu);
    }
  }
}

std::unique_ptr<NavigationBackend>
EstimatorChainNavigation::build_child(const std::string &backend_id,
                                      std::optional<uint64_t> seed) {
  // Rule #23: reuse the existing wrapper classes.
  if (backend_id == "ekf15") {
#if JIHAD_INCLUDE_EKF15
    EKF15NavConfig cfg;
    if (seed)
      cfg.seed = *seed;
    return std::make_unique<EKF15Navigation>(long_range_mode_, cfg);
#else
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "EstimatorChainNavigation: EKF15 sliced out of this build"));
#endif
  }
  if (backend_id == "ukf15") {
#if JIHAD_INCLUDE_UKF15
    UKF15NavConfig cfg;
    if (seed)
      cfg.seed = *seed;
    return std::make_unique<UKF15Navigation>(long_range_mode_, cfg);
#else
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "EstimatorChainNavigation: UKF15 sliced out of this build"));
#endif
  }
  if (backend_id == "ckf15") {
#if JIHAD_INCLUDE_CKF15
    CKF15NavConfig cfg;
    if (seed)
      cfg.seed = *seed;
    return std::make_unique<CKF15Navigation>(long_range_mode_, cfg);
#else
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "EstimatorChainNavigation: CKF15 sliced out of this build"));
#endif
  }
  if (backend_id == "ekf22") {
#if JIHAD_INCLUDE_EKF22
    EKF22NavConfig cfg;
    if (seed)
      cfg.seed = *seed;
    return std::make_unique<EKF22Navigation>(long_range_mode_, cfg);
#else
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "EstimatorChainNavigation: EKF22 sliced out of this build"));
#endif
  }
  JIHAD_THROW_OR_TRAP(std::invalid_argument(
      "EstimatorChainNavigation: unknown backend id '" + backend_id + "'"));
}

int EstimatorChainNavigation::select_stage(int flight_phase) const {
  // Match phase first, then fallback to first enabled.
  for (int i = 0; i < static_cast<int>(stages_.size()); ++i) {
    if (stages_[i].enabled && stages_[i].flight_phase == flight_phase) {
      return i;
    }
  }
  // Fallback: first enabled stage with flight_phase == -1 (any).
  for (int i = 0; i < static_cast<int>(stages_.size()); ++i) {
    if (stages_[i].enabled && stages_[i].flight_phase == -1) {
      return i;
    }
  }
  // Last resort: first enabled.
  for (int i = 0; i < static_cast<int>(stages_.size()); ++i) {
    if (stages_[i].enabled)
      return i;
  }
  return 0;
}

void EstimatorChainNavigation::reset() {
  for (auto &c : children_) {
    if (c)
      c->reset();
  }
  active_idx_ = 0;
  switches_ = 0;
  initialized_ = false;
}

NavState EstimatorChainNavigation::update(Scalar t, const SimSnapshot &s) {
  // Phase discriminator: thrust > 0 = boost (phase 0), else coast/terminal
  // (phase 1).
  const int phase = (s.thrust > Scalar{0}) ? 0 : 1;
  const int new_idx = select_stage(phase);

  // Track switches for diagnostics.
  if (initialized_ && new_idx != active_idx_) {
    ++switches_;
  }
  active_idx_ = new_idx;

  // Tick ALL enabled children so their covariance stays current.
  for (auto &c : children_) {
    if (c)
      c->update(t, s);
  }

  initialized_ = true;

  // Return the active child's NavState.
  if (children_[active_idx_]) {
    return children_[active_idx_]->update(t, s);
  }
  // Fallback: truth passthrough (Rule #13 — never return garbage).
  return build_truth_nav_state(t, s, long_range_mode_);
}

} // namespace jihad::gnc
