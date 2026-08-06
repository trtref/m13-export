/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003, SR-PER-005
// CATEGORY: flight_essential

// jihad/gnc/navigation.hpp — State estimation backends.
//
// Parity with 6DOF_v4_pure/gnc/navigation/{base,truth,noisy_truth,ekf15}.py.
//
// Each backend consumes a SimSnapshot (truth or sensor-derived) and emits a
// NavState consumed by guidance and control. TruthNavigation is the
// pass-through reference; NoisyTruthNavigation overlays IMU/GPS noise +
// biases for realistic but tractable testing; EKF15Navigation is a full
// 15-state error-state INS+GNSS Extended Kalman Filter (backed by
// jihad::nav::Ekf15) with bootstrap init, IMU prediction, and rate-gated
// GPS/baro updates.

#pragma once

#include "hal/i_imu.hpp"
#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Eigenvalues>

// J-PIPELINE.E2E.24.1 — FlightGncPackage sliced-binary include flags.
// Default-ON idiom (Rule #20/#101): host/sim/pybind/replay/full-fat builds
// compile this header with NO -D flags, so an undefined macro MUST mean
// "this estimator is included". The package-sliced ARM build passes
// -DJIHAD_INCLUDE_<ENGINE>=0 (derived from the locked algorithm selection
// via gnc_factories.SLICEABLE_ALGORITHM_TU) to drop a dormant estimator's
// engine header, wrapper class, by-value member, navigation.cpp methods, and
// flight_bindings factory/row together — guarding only one site leaves an
// undefined engine symbol at link. All-ON must reproduce the fat .bin byte
// for byte.
#ifndef JIHAD_INCLUDE_EKF15
#define JIHAD_INCLUDE_EKF15 1
#endif
#ifndef JIHAD_INCLUDE_EKF22
#define JIHAD_INCLUDE_EKF22 1
#endif
#ifndef JIHAD_INCLUDE_UKF15
#define JIHAD_INCLUDE_UKF15 1
#endif
#ifndef JIHAD_INCLUDE_CKF15
#define JIHAD_INCLUDE_CKF15 1
#endif

#if JIHAD_INCLUDE_EKF15
#include "jihad/nav/ekf15.hpp"
#endif
#if JIHAD_INCLUDE_EKF22
#include "jihad/nav/ekf22.hpp"
#endif
#if JIHAD_INCLUDE_UKF15
#include "jihad/nav/ukf15.hpp"
#endif
#if JIHAD_INCLUDE_CKF15
#include "jihad/nav/ckf15.hpp"
#endif
// J-R7.9.5 — Sensor noise generation extracted into design-only
// helper classes under `core_cpp/src/sim/sensor_models/`. The
// includes below give NoisyTruthNavigation access to ImuModel /
// GpsModel / MagModel; they remain header-only-friendly because
// each header is self-contained.
#include "jihad/sim/sensor_models/baro_model.hpp" // J-FAULT.1.7 — BaroDriftFault
#include "jihad/sim/sensor_models/gps_model.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"
#include "jihad/sim/sensor_models/mag_model.hpp"
#include "jihad/sim/sensor_models/pitot_model.hpp" // J-FAULT.1.8 — PitotBlockedFault

#include <memory>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SimSnapshot — what the simulator provides to navigation each tick.
// Mirrors the Python `sim_state` dict but as a typed struct.
// ---------------------------------------------------------------------------
struct SimSnapshot {
  StoredVec3 position = StoredVec3::Zero();
  StoredVec3 velocity = StoredVec3::Zero();
  StoredVec4 quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  StoredVec3 angular_velocity = StoredVec3::Zero();
  Scalar mass = 0.0;
  Scalar thrust = 0.0;
  // Physical flight-state discriminator shared by simulation and the real
  // flight adapter.  It gates estimator pseudo-measurements whose physical
  // assumptions are phase-dependent; it is not a navigation estimate.
  int flight_phase = 0;
  StoredVec4 actuator_positions = StoredVec4::Zero();
  bool has_actuator_positions = false;
  StoredVec3 accel_body = StoredVec3::Zero();
  bool has_accel_body = false;

  bool long_range_mode = false;
  StoredVec3 vel_ned_launch = StoredVec3::Zero();
  bool has_vel_ned_launch = false;
  Scalar altitude_km = 0.0;
  bool has_altitude_km = false;

  // Per-phase aiding-sensor availability gate (Stage 3.1 perPhase matrix,
  // Rule #16). Each flag says whether the corresponding AIDING measurement
  // may be fused on this tick. The Kalman estimators (EKF15/EKF22/UKF15/
  // CKF15) skip their GPS / baro / mag update when the matching flag is
  // false — modelling a sensor the operator disabled for the current flight
  // phase (e.g. GPS during boost: plume attenuation + receiver
  // acceleration/jerk limits, Groves §"GNSS shading"; baro/mag near a
  // terminal target: pressure transients + magnetic disturbance). The IMU
  // is the strapdown propagation backbone and is NOT gated (freezing it
  // would stall the predict step, not model a real flight mode). Default
  // true ⇒ every aiding update runs (bit-exact with every pre-gate run /
  // parity fixture, Rule #20). The ClosedLoopRunner sets these each tick
  // from sim_.flight_phase() + the user's per-phase mask before nav.update().
  bool gps_available = true;
  bool baro_available = true;
  bool mag_available = true;

  // Explicit body-frame magnetometer sample used only by the sensor-only
  // `update_flight()` adapter. Simulation leaves this false and continues
  // synthesising the measurement from plant truth for sensor modelling.
  StoredVec3 mag_body_measurement_nt = StoredVec3::Zero();
  bool has_mag_body_measurement = false;

  // J-FAULT.1.7 — baro drift offset (m). Set by ClosedLoopRunner::step()
  // when a baro_drift sensor fault is active. The EKF/UKF/CKF baro update
  // adds this to the altitude measurement so the filter sees a drifting
  // baro rather than truth. Default 0 ⇒ bit-exact legacy (Rule #20).
  Scalar baro_altitude_offset_m = 0.0;

  // ─────────────────────────────────────────────────────────────────
  // J-FAULT.7-WIRE + J-FAULT.10-WIRE (2026-06-08) — mission-level
  // environment / comms fault accumulators forwarded from the
  // Simulator's fault managers (mirrored from sim::SimSnapshot's
  // fault_* fields by to_gnc_snapshot in closed_loop_runner.hpp).
  // The Kalman estimators + NoisyTruthNavigation read these to
  // (a) add a body-frame offset to the GPS position measurement
  //     before EKF fusion (F.4 spoofing),
  // (b) treat GPS as unavailable when jammed (F.5 + I.3 GPS-channel
  //     EMI + I.4 solar at very high severity),
  // (c) inflate the GPS noise sigma during a solar event (I.4),
  // (d) treat Mag as unavailable when EMI Mag channel is jammed.
  //
  // Default values (zero vector / false / 0 / 0.0) preserve Rule #20
  // bit-exact when no manager is attached OR no fault is armed.
  StoredVec3 fault_gps_position_offset_ned = StoredVec3::Zero();
  bool fault_gps_jammed = false;
  std::uint8_t fault_emi_jammed_channels = 0;
  Scalar fault_solar_severity = 0.0;
  bool fault_can_bus_down = false;
};

// ---------------------------------------------------------------------------
// FlightNavInput — sensor-only input accepted by real flight estimators.
//
// Deliberately separate from SimSnapshot: no plant truth, mass, thrust, or
// actuator state can cross this boundary. GPS is already expressed in the
// launch NED frame by the board adapter; baro altitude is launch-relative;
// magnetometer is body-frame nT. Initialization is explicit and is produced
// only by a physical alignment/GNSS solution.
// ---------------------------------------------------------------------------
struct FlightNavInput {
  StoredVec3 angular_velocity_rad_s = StoredVec3::Zero();
  StoredVec3 accel_body_m_s2 = StoredVec3::Zero();
  // Acquisition time in the flight monotonic clock domain. A repeated IMU
  // timestamp is invalid because propagation must never reuse one sample.
  Scalar imu_sample_time_s = -1.0;
  bool imu_valid = false;

  StoredVec3 gps_position_ned_m = StoredVec3::Zero();
  StoredVec3 gps_velocity_ned_m_s = StoredVec3::Zero();
  Scalar gps_sample_time_s = -1.0;
  bool gps_valid = false;

  Scalar baro_altitude_above_launch_m = 0.0;
  Scalar baro_sample_time_s = -1.0;
  bool baro_valid = false;

  StoredVec3 mag_body_nt = StoredVec3::Zero();
  Scalar mag_sample_time_s = -1.0;
  bool mag_valid = false;

  StoredVec4 initial_quaternion_body_to_ned = StoredVec4(1.0, 0.0, 0.0, 0.0);
  Scalar alignment_sample_time_s = -1.0;
  bool alignment_valid = false;

  int flight_phase = 0;
};

// ---------------------------------------------------------------------------
// Abstract base class
// ---------------------------------------------------------------------------
struct ImuFaultRuntimeEvidence {
  std::uint64_t saturate_window_samples = 0;
  std::uint64_t saturate_clipped_samples = 0;
  std::uint64_t saturate_clipped_components = 0;
  Scalar saturate_max_clip_delta = 0.0;
  std::uint64_t bias_walk_window_samples = 0;
  std::uint64_t bias_walk_changed_samples = 0;
  Scalar bias_walk_max_abs_offset = 0.0;
};

class NavigationBackend {
public:
  virtual ~NavigationBackend() = default;
  virtual NavState update(Scalar t, const SimSnapshot &sim_state) = 0;
  // Real-flight entry point. Simulation-only backends intentionally keep
  // the default unsupported implementation and are rejected by the flight
  // task registrar before the scheduler starts.
  virtual NavState update_flight(Scalar, const FlightNavInput &) { return {}; }
  virtual bool supports_flight_input() const noexcept { return false; }
  virtual void reset() {}
  virtual const char *name() const noexcept { return "abstract"; }
  // True only for estimators whose update() branches on
  // SimSnapshot::gps_available and therefore suppresses a real GPS fusion
  // update when the runner injects a dropout. Truth and noisy-truth remain
  // false: neither consumes that availability flag.
  virtual bool consumes_gps_aiding() const noexcept { return false; }
  // Runtime evidence belongs to the model that actually produced the IMU
  // sample consumed by this backend. Most estimators consume the runner's
  // shared IIMU and therefore keep the empty default; simulation-only
  // backends with an owned ImuModel override it. This avoids reporting a
  // reached time window as a physical sensor effect (Rule #36).
  virtual ImuFaultRuntimeEvidence imu_fault_runtime_evidence() const noexcept {
    return {};
  }
  virtual NavigationDiagnostics diagnostics_snapshot() const noexcept {
    NavigationDiagnostics d = health_diagnostics();
    // Legacy/stateless simulation backends have no internal estimator
    // health machine: a returned state is their complete result. Flight
    // registration still rejects them through supports_flight_input().
    if (d.health == NavigationHealth::Uninitialized) {
      d.health = NavigationHealth::Healthy;
      d.state_valid = true;
    }
    return d;
  }

  // J-R7.9.8 — Optional IIMU source. When set, Kalman backends read
  // IMU data from imu_->read() instead of building it from SimSnapshot.
  // nullptr (default) → legacy path (backward-compatible).
  virtual void set_imu(hal::IIMU *imu) noexcept { imu_ = imu; }

protected:
  template <typename Covariance>
  static void populate_position_covariance(NavigationDiagnostics &d,
                                           const Covariance &P) noexcept {
    const Matrix3 block = P.template block<3, 3>(0, 0);
    if (!block.allFinite())
      return;
    Eigen::SelfAdjointEigenSolver<Matrix3> solver(block, Eigen::EigenvaluesOnly);
    if (solver.info() != Eigen::Success ||
        solver.eigenvalues().minCoeff() < Scalar{-1e-10})
      return;
    d.has_position_covariance = true;
    d.position_covariance_ned_m2 = {
        block(0, 0), block(0, 1), block(0, 2),
        block(1, 1), block(1, 2), block(2, 2)};
  }

  static void record_measurement(NavigationSensorDiagnostics &sensor,
                                 Scalar time_s, bool accepted) noexcept {
    ++sensor.attempts;
    sensor.last_attempt_time_s = time_s;
    if (accepted) {
      ++sensor.accepted;
      sensor.last_accepted_time_s = time_s;
      sensor.last_status = NavigationSensorStatus::Accepted;
    } else {
      ++sensor.rejected;
      sensor.last_status = NavigationSensorStatus::Rejected;
    }
  }

  static void record_imu_propagation(NavigationImuDiagnostics &imu,
                                     Scalar time_s, bool valid) noexcept {
    ++imu.samples;
    imu.last_sample_time_s = time_s;
    if (valid) {
      ++imu.propagated;
      imu.last_propagated_time_s = time_s;
      imu.last_status = NavigationSensorStatus::Propagated;
    } else {
      ++imu.invalid;
      imu.last_status = NavigationSensorStatus::Invalid;
    }
  }

  NavigationDiagnostics health_diagnostics() const noexcept {
    NavigationDiagnostics d;
    d.health = health_;
    d.failure_reason = failure_reason_;
    d.state_valid = state_valid_;
    d.reset_count = reset_count_;
    return d;
  }

  void mark_navigation_initialized() noexcept {
    health_ = NavigationHealth::Healthy;
    failure_reason_ = NavigationFailureReason::None;
    state_valid_ = true;
  }

  void mark_navigation_degraded() noexcept {
    if (health_ != NavigationHealth::Failed) {
      health_ = NavigationHealth::Degraded;
    }
  }

  void mark_navigation_healthy() noexcept {
    if (health_ != NavigationHealth::Failed && state_valid_) {
      health_ = NavigationHealth::Healthy;
      failure_reason_ = NavigationFailureReason::None;
    }
  }

  void mark_navigation_failed(NavigationFailureReason reason) noexcept {
    health_ = NavigationHealth::Failed;
    failure_reason_ = reason;
    state_valid_ = false;
  }

  // A reset starts a new estimator generation even when it was requested
  // explicitly while the previous generation was healthy. Downstream
  // sampled-data hand-offs use this counter to reject commands produced by
  // the pre-reset navigation state. All failure paths reset the estimator
  // before latching the failure, so one failure/reinitialization event
  // advances the generation exactly once.
  void mark_navigation_reset() noexcept {
    ++reset_count_;
    health_ = NavigationHealth::Uninitialized;
    failure_reason_ = NavigationFailureReason::None;
    state_valid_ = false;
  }

  bool navigation_failed() const noexcept {
    return health_ == NavigationHealth::Failed;
  }

  // Validate the timestamped physical boundary and suppress an aiding
  // measurement already consumed by this estimator. IMU reuse/regression
  // and aiding timestamp regression are hard input failures; an equal aiding
  // timestamp is a normal cached read and is filtered out for this tick.
  NavigationFailureReason prepare_flight_measurements(
      Scalar t, const FlightNavInput &input,
      FlightNavInput &fresh_input) noexcept;

  // While the estimator waits for its first physical GNSS/alignment pair it
  // still consumes the IMU stream's identity. This prevents an uninitialized
  // caller from replaying one acquisition indefinitely without a fail-loud
  // result, while leaving early aiding samples unconsumed for initialization.
  NavigationFailureReason validate_waiting_flight_input(
      Scalar t, const FlightNavInput &input) noexcept;

  void reset_flight_measurement_history() noexcept {
    last_flight_imu_sample_time_s_ = -1.0;
    last_flight_gps_sample_time_s_ = -1.0;
    last_flight_baro_sample_time_s_ = -1.0;
    last_flight_mag_sample_time_s_ = -1.0;
  }

  hal::IIMU *imu_ = nullptr;

private:
  NavigationHealth health_ = NavigationHealth::Uninitialized;
  NavigationFailureReason failure_reason_ = NavigationFailureReason::None;
  bool state_valid_ = false;
  std::uint32_t reset_count_ = 0;
  Scalar last_flight_imu_sample_time_s_ = -1.0;
  Scalar last_flight_gps_sample_time_s_ = -1.0;
  Scalar last_flight_baro_sample_time_s_ = -1.0;
  Scalar last_flight_mag_sample_time_s_ = -1.0;
};

// ---------------------------------------------------------------------------
// TruthNavigation — perfect knowledge passthrough
// ---------------------------------------------------------------------------
class TruthNavigation : public NavigationBackend {
public:
  explicit TruthNavigation(bool long_range_mode = false)
      : long_range_mode_(long_range_mode) {}

  NavState update(Scalar t, const SimSnapshot &sim_state) override;

  const char *name() const noexcept override { return "truth"; }

private:
  bool long_range_mode_;
};

// ---------------------------------------------------------------------------
// NoisyTruthNavigation — truth + IMU/GPS Gaussian noise + persistent biases
// ---------------------------------------------------------------------------
struct NoisyTruthConfig {
  // Bias one-sigma (DC offset, sampled once at construction).
  Scalar sig_accel_bias_x = 0.05; // m/s²
  Scalar sig_accel_bias_y = 0.05;
  Scalar sig_accel_bias_z = 0.05;
  Scalar sig_gyro_bias_x = 0.002; // rad/s
  Scalar sig_gyro_bias_y = 0.002;
  Scalar sig_gyro_bias_z = 0.002;

  // White noise per-sample.
  Scalar sig_accel_noise = 0.02;
  Scalar sig_gyro_noise = 0.001;
  Scalar sig_pos_noise = 1.0;
  Scalar sig_vel_noise = 0.1;
  Scalar sig_quat_noise = 5e-4;

  // GPS update rate (Hz). 0 → update every tick (no rate gating).
  //
  // Default 10.0 Hz (J-R7.50, C1 fix): a real GNSS receiver emits fixes at a
  // fixed wall-clock cadence (the JIHAD BOM u-blox ZED-F9P runs 10 Hz), NOT
  // once per integration step. Gating at a physical rate keeps the injected
  // GPS noise ENERGY invariant to the simulator step dt — Zarchan, "Tactical
  // and Strategic Missile Guidance", Ch.4 (Noise Analysis): an every-tick
  // (0.0) GPS re-draws a fresh σ fix each dt, so at dt=1 ms it injects 100×
  // the fixes of a 10 Hz sensor and the effective measurement information
  // rate (hence downstream filter trust + noise energy) silently scales with
  // dt. Matches the EKF/UKF/CKF/EKF22 NavConfig defaults (all 10.0 Hz). Set
  // 0.0 explicitly for a per-tick statistical-noise fixture.
  Scalar gps_update_hz = 10.0;

  // ---------------------------------------------------------------------
  // J-R7.20.3 — IMU sim-faithfulness knobs surfaced to Python/TS.
  //
  // These mirror ``sim::sensor_models::ImuConfig`` fields 1:1 so the
  // existing noisy-truth path can carry the richer IMU corruption model
  // without any caller-side ABI churn. Defaults remain zero to preserve
  // bit-identical behavior for legacy callers.
  // ---------------------------------------------------------------------
  Scalar accel_scale_factor_x = 0.0; // dimensionless
  Scalar accel_scale_factor_y = 0.0;
  Scalar accel_scale_factor_z = 0.0;
  Scalar gyro_scale_factor_x = 0.0;
  Scalar gyro_scale_factor_y = 0.0;
  Scalar gyro_scale_factor_z = 0.0;

  Scalar accel_nonortho_xy = 0.0; // dimensionless
  Scalar accel_nonortho_xz = 0.0;
  Scalar accel_nonortho_yz = 0.0;
  Scalar gyro_nonortho_xy = 0.0;
  Scalar gyro_nonortho_xz = 0.0;
  Scalar gyro_nonortho_yz = 0.0;

  Scalar gyro_g_sens_x = 0.0; // rad/s per m/s^2
  Scalar gyro_g_sens_y = 0.0;
  Scalar gyro_g_sens_z = 0.0;

  Scalar accel_bias_drift_per_c = 0.0; // m/s^2 per deg C
  Scalar gyro_bias_drift_per_c = 0.0;  // rad/s per deg C

  // J-R7.65 — Bias random walk (Zarchan Ch.4). Per-step increment
  // density·√dt ⇒ Var(bias) grows ∝ t. Default 0 ⇒ static bias
  // (bit-exact). Mirrors sim::sensor_models::ImuConfig 1:1.
  Scalar gyro_bias_rw_density = 0.0;  // (rad/s)/√s
  Scalar accel_bias_rw_density = 0.0; // (m/s²)/√s

  // J-R-SENSOR-2 — per-sample bandwidth IIR (Bachmann §3.4).
  // Default 0 ⇒ filter DISABLED ⇒ bit-exact legacy. > 0 ⇒ one-pole
  // low-pass with cutoff `bandwidth_hz` (typical MEMS settings
  // 50/100/200/400 Hz). Mirrors sim::sensor_models::ImuConfig 1:1.
  Scalar imu_bandwidth_hz = 0.0; // Hz; 0 disables

  // Physical output cadence and ADC full-scale rails. Zero disables the
  // corresponding effect and preserves the legacy every-tick/unbounded path.
  Scalar imu_update_hz = 0.0;        // Hz; 0 = every integration tick
  Scalar imu_accel_limit_m_s2 = 0.0; // m/s²; 0 = no clipping
  Scalar imu_gyro_limit_rad_s = 0.0;  // rad/s; 0 = no clipping

  // J-R-SENSOR-2 — GPS antenna lever-arm offset from IMU/CG, in
  // body frame (Stengel §11). Default zero ⇒ antenna at CG (legacy
  // bit-exact). Bounded by `gps-lever-arm-magnitude`
  // PHYSICAL_ENVELOPE entry (±5 m). Mirrors
  // sim::sensor_models::GpsConfig::lever_arm_body_m. StoredVec3
  // (unaligned) so Python pybind can `def_readwrite` without
  // tripping Eigen alignment on the struct's raw memory.
  StoredVec3 gps_lever_arm_body_m = StoredVec3::Zero();

  // J-SENSOR-CALIB-WIRE — GPS measurement latency (s). Mirrors
  // sim::sensor_models::GpsConfig::latency_s. The reported fix lags
  // the truth position by v·τ (first-order PVT + transport delay).
  // Default 0 ⇒ no lag (legacy bit-exact, Rule #20). Bounded by
  // `gps-latency` PHYSICAL_ENVELOPE (0–1 s).
  Scalar gps_latency_s = 0.0;
  // (Renaudin et al. 2010 — "Complete Triaxis Magnetometer
  // Calibration"). Maps the true body-frame field through the
  // sensor's per-axis scale + cross-axis coupling. Default
  // identity ⇒ no distortion (legacy bit-exact). Mirrors
  // sim::sensor_models::MagConfig::soft_iron. Stored as nine
  // separate scalars so Python pybind can `def_readwrite` without
  // tripping Eigen's 16-byte alignment requirement on Matrix3
  // (which is 72 B and Eigen-aligned). Row-major order.
  Scalar mag_soft_iron_xx = 1.0;
  Scalar mag_soft_iron_xy = 0.0;
  Scalar mag_soft_iron_xz = 0.0;
  Scalar mag_soft_iron_yx = 0.0;
  Scalar mag_soft_iron_yy = 1.0;
  Scalar mag_soft_iron_yz = 0.0;
  Scalar mag_soft_iron_zx = 0.0;
  Scalar mag_soft_iron_zy = 0.0;
  Scalar mag_soft_iron_zz = 1.0;

  // J-R-SENSOR-2 — Magnetometer hard-iron body-frame DC bias
  // (Renaudin et al. 2010). Permanent magnetic field from the
  // sensor mount itself (steel screws, magnetised solenoids).
  // Bounded by `mag-hard-iron-magnitude` PHYSICAL_ENVELOPE entry
  // (±5 Gauss = ±500,000 nT — beyond which the sensor saturates).
  // Default zero ⇒ no bias (legacy bit-exact).
  StoredVec3 mag_hard_iron_body_nt = StoredVec3::Zero();

  // J-R-SENSOR-2 — Mag-field white noise σ (nT). Independent from
  // the legacy `sig_quat_noise` which acts on the quaternion proxy.
  // Default 0 ⇒ no field noise.
  Scalar mag_field_noise_nt = 0.0;

  // J-SENSOR-CALIB-WIRE — reference Earth magnetic field in NED (nT)
  // used to turn the soft/hard-iron field distortion into a HEADING
  // error that NoisyTruthNavigation folds into its attitude output.
  // NoisyTruthNavigation carries no lat/lon, so the reference field is
  // an explicit, operator-overridable canonical value (mid-latitude
  // Northern hemisphere default: 20 µT North, 0 East, 44 µT down ⇒
  // ~48 µT total, ~66° inclination). Only consulted when the soft-iron
  // is non-identity OR the hard-iron is non-zero — with the default
  // identity/zero calibration the heading path is skipped entirely
  // (legacy bit-exact, Rule #20). StoredVec3 for pybind alignment.
  StoredVec3 mag_earth_field_ned_nt = StoredVec3(20000.0, 0.0, 44000.0);

  // ─────────────────────────────────────────────────────────────────
  // J-SENSOR-FAULT-INJECTION — adversarial fault hooks (Rule #12).
  //
  // Operator-authored time-windowed faults that mirror the matching
  // ImuConfig / GpsConfig / MagConfig fields 1:1. The make_*_cfg()
  // helpers in truth_navigation.cpp forward them into the sub-models
  // at construction. All four default to std::nullopt ⇒ identity
  // pipeline + bit-exact RNG sequence ⇒ every golden CSV and
  // seed-pinned regression test stays untouched (Rule #20).
  //
  // The Python resolver fills these from `SensorsConfig.faults`
  // (gyroStuck / gpsDropout / magAnomaly / imuSaturate). Wire-level
  // tests round-trip them through FastAPI TestClient → Pydantic →
  // gnc_factories → pybind → C++.
  // ─────────────────────────────────────────────────────────────────
  std::optional<sim::sensor_models::ImuGyroStuckFault> gyro_stuck_fault;
  std::optional<sim::sensor_models::ImuSaturateFault> imu_saturate_fault;
  std::optional<sim::sensor_models::GpsDropoutFault> gps_dropout_fault;
  std::optional<sim::sensor_models::MagAnomalyFault> mag_anomaly_fault;
  // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk fault.
  // Forwarded into ImuConfig by `truth_navigation.cpp::make_imu_cfg`,
  // then consumed by ImuBiasWalkFaultInjector in the ImuModel ctor.
  std::optional<sim::sensor_models::ImuBiasWalkFault> imu_bias_walk_fault;
  // J-FAULT.1.6 (Phase 1, 2026-06-06) — A.6 gps_position_jump fault.
  // Forwarded into GpsConfig by `truth_navigation.cpp::make_gps_cfg`,
  // then consumed by GpsPositionJumpFaultInjector in the GpsModel ctor.
  // Runs BEFORE the dropout injector in GpsModel::sample (physical
  // signal path: multipath corrupts pos → optional SNR/chi² gate
  // decides publication).
  std::optional<sim::sensor_models::GpsPositionJumpFault>
      gps_position_jump_fault;
  // J-FAULT.1.7 (Phase 1, 2026-06-06) — A.7 baro_drift fault.
  //
  // SCOPE NOTE: This field is operator-authorable + Pydantic-validated
  // + wire-tested through pybind today, BUT `NoisyTruthNavigation`
  // does NOT yet instantiate a `BaroModel` (the EKF altitude channel
  // reads `pos_ned.z` straight from truth — see baro_model.hpp J-R7.9.5
  // skeleton note). The fault is end-to-end functionally verified at
  // the `BaroModel` layer (C++ tests instantiate the model directly +
  // assert apply() works), but it does NOT yet affect the live EKF
  // altitude state. J-R7.9.6 (separate session per Rule #11) wires
  // BaroModel into NoisyTruthNavigation; until then the field
  // round-trips through the wire but the model layer is the only
  // active consumer.
  std::optional<sim::sensor_models::BaroDriftFault> baro_drift_fault;
  // J-FAULT.1.8 (Phase 1, 2026-06-06) — A.8 pitot_blocked fault.
  // Same scope note as baro_drift_fault above: operator-authorable
  // + Pydantic-validated + wire-tested + C++-verified at the
  // PitotModel layer; NOT yet consumed by NoisyTruthNavigation
  // (J-R7.9.6 wires the model into the EKF airspeed channel).
  std::optional<sim::sensor_models::PitotBlockedFault> pitot_blocked_fault;

  // RNG seed. std::nullopt → a FIXED canonical default (Rule #20), NOT the
  // wall clock, so an un-seeded NoisyTruth run is reproducible across
  // runs/builds/devices (see pick_noisy_seed() in truth_navigation.cpp,
  // kCanonicalNoisySeed = "NOISY"). Pass DISTINCT explicit seeds for
  // independent Monte-Carlo noise realisations (base_seed + trial_index).
  std::optional<uint64_t> seed;
};

class NoisyTruthNavigation : public NavigationBackend {
public:
  NoisyTruthNavigation(bool long_range_mode = false, NoisyTruthConfig cfg = {});

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  void reset() override;

  const char *name() const noexcept override { return "noisy_truth"; }

  // Diagnostics / introspection — now delegate to the underlying
  // design-only helper classes (J-R7.9.5). The public API stays
  // bit-compatible: every caller (pybind, vitest fixtures, C++ tests)
  // sees the same return type and refresh semantics.
  const Vector3 &accel_bias() const noexcept { return imu_model_.accel_bias(); }
  const Vector3 &gyro_bias() const noexcept { return imu_model_.gyro_bias(); }
  const NoisyTruthConfig &config() const noexcept { return cfg_; }
  ImuFaultRuntimeEvidence imu_fault_runtime_evidence() const noexcept override {
    ImuFaultRuntimeEvidence out;
    out.saturate_window_samples = imu_model_.imu_saturate_window_samples();
    out.saturate_clipped_samples = imu_model_.imu_saturate_clipped_samples();
    out.saturate_clipped_components =
        imu_model_.imu_saturate_clipped_components();
    out.saturate_max_clip_delta = imu_model_.imu_saturate_max_clip_delta();
    out.bias_walk_window_samples = imu_model_.imu_bias_walk_window_samples();
    out.bias_walk_changed_samples = imu_model_.imu_bias_walk_changed_samples();
    out.bias_walk_max_abs_offset = imu_model_.imu_bias_walk_max_abs_offset();
    return out;
  }

private:
  bool long_range_mode_;
  NoisyTruthConfig cfg_;

  // J-R7.9.5 — Owned RNG stays here so that the deterministic
  // sequence consumed by every seed-pinned test is unchanged. The
  // sub-models borrow this RNG by reference.
  std::mt19937_64 rng_;

  // J-R7.9.5 — Per-kind helpers. Their order in the update() body
  // is part of the parity contract (see navigation.cpp comments).
  sim::sensor_models::ImuModel imu_model_;
  sim::sensor_models::GpsModel gps_model_;
  sim::sensor_models::MagModel mag_model_;

  // J-R7.65 — previous-tick time for the bias random-walk dt (Zarchan
  // Ch.4). `have_last_t_` skips the first tick (no dt yet). Reset by
  // reset(). Default rw densities = 0 ⇒ step is a no-op (no RNG draw).
  Scalar last_t_ = 0.0;
  bool have_last_t_ = false;
};

// ---------------------------------------------------------------------------
// EKF15Navigation — error-state EKF backed by jihad::nav::Ekf15.
// ---------------------------------------------------------------------------
struct KalmanSensorModelConfig {
  // GPS antenna offset and transport/solution latency. Defaults preserve the
  // legacy CG-mounted, zero-latency synthetic measurement.
  StoredVec3 gps_lever_arm_body_m = StoredVec3::Zero();
  Scalar gps_latency_s = 0.0;

  // Magnetometer installation distortion. Used by wrappers that fuse mag
  // (EKF15/EKF22); retained in the shared config so the factory has one
  // cross-backend projection contract.
  Scalar mag_soft_iron_xx = 1.0;
  Scalar mag_soft_iron_xy = 0.0;
  Scalar mag_soft_iron_xz = 0.0;
  Scalar mag_soft_iron_yx = 0.0;
  Scalar mag_soft_iron_yy = 1.0;
  Scalar mag_soft_iron_yz = 0.0;
  Scalar mag_soft_iron_zx = 0.0;
  Scalar mag_soft_iron_zy = 0.0;
  Scalar mag_soft_iron_zz = 1.0;
  StoredVec3 mag_hard_iron_body_nt = StoredVec3::Zero();
};

// Behavior:
//   * On first update(), the filter is initialized from the SimSnapshot's
//     position/velocity/quaternion (acts as truth-bootstrap).
//   * On subsequent updates, the EKF runs:
//       1) IMU predict using sim_state.angular_velocity and
//       sim_state.accel_body
//          (synthesized from sim_state if has_accel_body is false).
//       2) GPS update at the configured rate using sim_state position+velocity
//          (with optional measurement noise).
//       3) Baro update at the configured rate using -pos_z.
//   * Outputs the EKF's nominal state as NavState.
//
// This makes the simulator's nav backend exercise the full Phase 8 stack so
// that EKF performance can be validated against truth in regression tests.
#if JIHAD_INCLUDE_EKF15
struct EKF15NavConfig {
  KalmanSensorModelConfig sensor_model{};
  Scalar gps_update_hz = 10.0;  // Hz (0 → every tick)
  Scalar baro_update_hz = 20.0; // Hz
  // Per-measurement R sigmas (these become GpsMeas/BaroMeas sigmas → R).
  // Wired from NavigationParams.ekf_r_diag (per-sensor variances → σ=√var).
  Scalar gps_pos_sigma_m = 1.0;
  Scalar gps_vel_sigma_m_s = 0.1;
  Scalar baro_sigma_m = 1.0;
  // Physical synthetic-sensor noise is intentionally distinct from the
  // estimator's R above.  This permits truth-noise and filter-confidence
  // studies to vary independently (Rule #99/#110). Defaults mirror R for
  // backward compatibility; the Python factory replaces them from the chip.
  Scalar gps_pos_noise_sigma_m = 1.0;
  Scalar gps_vel_noise_sigma_m_s = 0.1;
  Scalar baro_noise_sigma_m = 1.0;
  // F10 (2026-07-13, Rule #108): baro chip pressure noise (Pa). When > 0
  // the baro update converts it to an altitude sigma AT THE CURRENT
  // ALTITUDE via σ_h = σ_P / (ρ(h)·g0), ρ(h) from the US-Std-1976 SSOT
  // table (us_std_1976_table.hpp) — the frozen sea-level conversion
  // (ρ₀·g₀ ≈ 12.01 Pa/m) understated σ_h ~13.8× at 20 km where the true
  // gradient is ~0.87 Pa/m. Default 0 ⇒ legacy fixed baro_sigma_m path
  // (bit-exact, Rule #20). Shared helper: baro_altitude_sigma_m()
  // in navigation.cpp (Rule #23 — one conversion for all 4 wrappers).
  Scalar baro_sigma_pa = 0.0;
  Scalar baro_noise_sigma_pa = 0.0;
  Scalar mag_noise_sigma_nt = 100.0;
  Scalar imu_accel_noise = 0.0; // Gaussian sigma (m/s²) on the IMU input
  Scalar imu_gyro_noise = 0.0;  // rad/s
  bool add_measurement_noise =
      false; // when true, applies above sigmas to the input
  bool gate_innovations = true;
  // Rule #108 (Physical-Truth Single-Source): the gravity vector the plant
  // flies, single-sourced from the run's launch-site WGS-84 model. Default
  // (0,0,+9.80665) ⇒ bit-exact legacy (Rule #20); the run factory overwrites
  // it with the plant's launch-site gravity when a launch latitude is
  // authored, so the strapdown mechanization no longer absorbs the
  // gravity-model mismatch (±0.27 %, 9.780↔9.832 m/s²) as a phantom accel-bias.
  // StoredVec3 (unaligned) for the pybind numpy round-trip — see
  // earth_field_ned_nt.
  StoredVec3 gravity_ned = StoredVec3(0.0, 0.0, 9.80665);
  // Process-noise spectral densities forwarded to the inner filter's Q
  // (wired from NavigationParams.ekf_q_diag). Default = the filter's
  // built-in densities ⇒ bit-exact legacy. Discretised dt-SAFE in the
  // filter predict() (Zarchan Ch.4 σ²·dt): the pos-vel block uses the full
  // CWNA van-Loan form (φ·dt³/3, φ·dt²/2, φ·dt) and attitude/bias use φ·dt
  // (see process_noise_q.hpp) — every entry scales with dt, NOT a raw
  // dt-independent Q diagonal (which would reintroduce F16 dt-dependence).
  nav::ProcessNoise process_noise{};
  std::optional<uint64_t> seed;

  // J-R7.19.1 + C1/C5 fix:
  // hard guardrails for EKF15 when realistic sensor seams stress the filter.
  // If any limit is exceeded, EKF15Navigation resets and re-bootstrap from
  // the current truth snapshot to avoid flight-scale runaway.
  Scalar max_position_norm_m = 1.0e6;       // m
  Scalar max_velocity_norm_m_s = 1.0e6;     // m/s
  Scalar max_covariance_trace = 1.0e9;      // covariance-health cap
  int max_consecutive_rejection_steps = 50; // locked-out tick cap

  // J-R7.NAV-FLOOR (Qabthah1 EKF15 divergence root-cause fix) — per-state
  // covariance DIAGONAL floor (σ values; the floored variance is σ²),
  // applied each tick after the GPS/baro updates. This prevents the
  // over-confident covariance COLLAPSE that, under a realistic biased IMU +
  // boost-phase GPS outage, leaves the attitude/gyro-bias error unobservable
  // — the filter then locks the innovation gate and diverges. Keeping a
  // covariance floor preserves enough attitude/bias uncertainty for the
  // aiding (GPS velocity) updates to keep correcting the bias, so the filter
  // never enters the lockout regime. 0 ⇒ that state is not floored (default
  // ⇒ bit-exact legacy, Rule #20). Wired from the resolved sensor suite for
  // library/custom sensor modes (gnc_factories); ideal/None ⇒ all zero.
  Scalar cov_floor_pos_m = 0.0;           // m
  Scalar cov_floor_vel_m_s = 0.0;         // m/s
  Scalar cov_floor_att_rad = 0.0;         // rad
  Scalar cov_floor_gyro_bias_rad_s = 0.0; // rad/s
  Scalar cov_floor_accel_bias_m_s2 = 0.0; // m/s²

  // J-R7.NAV-NHC — non-holonomic / velocity-vector attitude aiding. The
  // GPS+baro observation set barely constrains ATTITUDE, so under a realistic
  // biased IMU the EKF15 attitude estimate runs away during the long coast,
  // the autopilot acts on it, and the missile tumbles (Qabthah1 miss after
  // the divergence was already bounded). This pseudo-measurement constrains
  // the lateral body-frame velocity to ~0 (vehicle flies near its velocity
  // vector), making attitude observable from the GPS-anchored velocity. When
  // > 0, applied after GPS/baro only in post-burnout free-flight phases.
  // `aoa_tol_rad` sets the 1σ lateral tolerance
  // σ = speed·sin(aoa_tol_rad) — wide enough to admit the trim AoA.
  // 0 ⇒ disabled (bit-exact legacy, Rule #20). Wired on for library/custom.
  Scalar velocity_attitude_aoa_tol_rad = 0.0;    // 0 = disabled
  Scalar velocity_attitude_min_speed_m_s = 30.0; // m/s airspeed floor

  // J-NAV-MAG-15 — magnetometer attitude aiding (the ABSOLUTE attitude
  // reference the GPS+baro 15-state filter otherwise lacks). When
  // ``synthesize_mag`` is true and ``mag_update_hz`` > 0, the wrapper
  // synthesises a body-frame mag sample every period by rotating
  // ``earth_field_ned_nt`` through the TRUTH attitude (a real hardware
  // path replaces this with a mag driver reading) and feeds
  // ``Ekf15::update_mag`` — which, unlike EKF22, attributes the full
  // innovation to the attitude error (fixed-field model, no mag
  // states). Gated by the per-phase ``mag_available`` mask + the EMI /
  // solar fault wires exactly like EKF22. Defaults ⇒ disabled ⇒
  // bit-exact legacy (Rule #20). Wired on for library/custom sensor
  // suites that carry a mag chip (gnc_factories).
  Scalar mag_update_hz = 0.0; // 0 → mag updates disabled
  Scalar mag_sigma_nt = 100.0;
  bool synthesize_mag = false;
  StoredVec3 earth_field_ned_nt = StoredVec3(20'000.0, 0.0, 45'000.0);

  // J-NAV-GRAV-15 — gravity / accelerometer-leveling attitude aiding. In
  // steady low-acceleration flight the IMU specific force is the reaction to
  // gravity ⇒ a tilt reference that makes pitch/roll observable (Titterton &
  // Weston; Groves). This is the attitude observability the GPS+baro+mag set
  // lacks at LOW AIRSPEED (where the velocity-vector NHC weakens and a low-
  // inclination mag barely constrains pitch — the Qabthah1 low-altitude
  // cruise tumble root). Applied each tick AFTER predict, GATED on a near-|g|
  // specific-force magnitude (|‖a_meas‖ − g| ≤ accel_tol) so boost / hard-
  // manoeuvre ticks are skipped. A physical phase gate additionally forbids
  // it through PoweredAscent. accel_tol = 0 ⇒ DISABLED (bit-exact legacy,
  // Rule #20). Wired on for library/custom sensor suites (gnc_factories).
  Scalar gravity_leveling_accel_tol_m_s2 = 0.0; // 0 = disabled
  Scalar gravity_leveling_sigma_m_s2 = 0.5;     // measurement σ (m/s²)

  // J-NAV-FDIR-REACQ-15 — innovation-gate re-acquisition. The chi² gate that
  // protects the filter from outliers ALSO locks out the LEGITIMATE large
  // corrections needed to recover once the attitude estimate has already
  // diverged: with a floored (small) attitude covariance, a 30° true error
  // produces an innovation whose chi² ≫ gate ⇒ every mag / gravity / GPS
  // update is rejected ⇒ permanent lockout + divergence (the Qabthah1 low-
  // speed cruise tumble; named PENDING in the catalog case study). The
  // existing consecutive-rejection reset never fires here because the
  // rejections are INTERMITTENT (any accepted tick zeroes the consecutive
  // counter), so this adds a LEAKY rejection accumulator: when sustained
  // rejection crosses ``reacquire_rejection_accum_threshold`` the NEXT tick
  // INFLATES the attitude (+ gyro-bias) covariance to ``reacquire_*_sigma``
  // so the absolute aids (mag / gravity) pass the gate and re-acquire the
  // attitude — a flight-realistic recovery (no truth snapshot). Sigma = 0 ⇒
  // DISABLED (bit-exact legacy, Rule #20). Wired on for library/custom.
  Scalar reacquire_att_sigma_rad = 0.0;              // 0 = disabled
  Scalar reacquire_gyro_bias_sigma_rad_s = 0.0;      // companion bias inflation
  Scalar reacquire_rejection_accum_threshold = 30.0; // leaky-accum trip level
  Scalar reacquire_rejection_decay = 0.9;            // per-tick leak (0..1)
};

class EKF15Navigation : public NavigationBackend {
public:
  explicit EKF15Navigation(bool long_range_mode = false,
                           EKF15NavConfig cfg = {});

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  NavState update_flight(Scalar t, const FlightNavInput &input) override;
  bool supports_flight_input() const noexcept override { return true; }
  void reset() override;

  const char *name() const noexcept override { return "ekf15"; }
  bool consumes_gps_aiding() const noexcept override { return true; }

  const nav::Ekf15 &ekf() const noexcept { return ekf_; }
  nav::Ekf15 &mutable_ekf() noexcept { return ekf_; }
  const EKF15NavConfig &config() const noexcept { return cfg_; }
  NavigationDiagnostics diagnostics_snapshot() const noexcept override {
    NavigationDiagnostics d = health_diagnostics();
    if (!initialized_)
      return d;
    const auto &P = ekf_.covariance();
    const auto &diag = ekf_.diagnostics();
    d.has_covariance = true;
    d.covariance_rows = static_cast<int>(P.rows());
    d.covariance_cols = static_cast<int>(P.cols());
    d.covariance_trace = static_cast<Scalar>(P.trace());
    d.has_filter_diagnostics = true;
    d.innovation_norm = diag.last_innovation_norm;
    d.innovation_chi2 = diag.last_innovation_chi2;
    d.rejections_total = diag.rejections_total;
    populate_position_covariance(d, P);
    d.gps = gps_diag_;
    d.imu = imu_diag_;
    d.baro = baro_diag_;
    d.mag = mag_diag_;
    return d;
  }

private:
  bool long_range_mode_;
  EKF15NavConfig cfg_;
  nav::Ekf15 ekf_;
  std::mt19937_64 rng_;
  bool initialized_ = false;
  Scalar last_t_ = 0.0;
  // Cadence and outage provenance are distinct. A rejected GNSS sample is an
  // attempt, not a fix; using one timestamp for both made a permanently
  // rejected receiver look continuously available to the re-acquisition FDIR.
  Scalar last_gps_t_ = -1.0;
  Scalar last_gps_accepted_t_ = -1.0;
  Scalar last_baro_t_ = -1.0;
  Scalar last_mag_t_ = -1.0; // J-NAV-MAG-15 rate gate
  NavigationSensorDiagnostics gps_diag_{};
  NavigationImuDiagnostics imu_diag_{};
  NavigationSensorDiagnostics baro_diag_{};
  NavigationSensorDiagnostics mag_diag_{};
  int last_rejections_total_ = 0;
  int consecutive_rejection_steps_ = 0;
  // J-NAV-FDIR-REACQ-15 — leaky rejection accumulator + one-tick-deferred
  // re-acquire request (inflate attitude/bias covariance to re-open the gate).
  Scalar rejection_accum_ = 0.0;
  bool reacquire_pending_ = false;

  Scalar gauss(Scalar sigma);
  Vector3 gauss_vec3(Scalar sigma);
};
#endif // JIHAD_INCLUDE_EKF15

#if JIHAD_INCLUDE_UKF15
// ---------------------------------------------------------------------------
// UKF15Navigation — error-state UKF backend backed by jihad::nav::Ukf15.
// ---------------------------------------------------------------------------
// Same interface and operating envelope as EKF15Navigation: bootstrap from
// SimSnapshot truth on first tick, then run sigma-point predict per IMU
// sample with rate-gated GPS + baro updates. UKF uses the unscented
// transform during predict (captures higher-order Taylor moments that EKF's
// Jacobian linearization misses); update step is closed-form linear KF
// because GPS/baro measurement functions are linear in the error state.
//
// @req SR-NAV-UKF-001 SR-NAV-UKF-002
struct UKF15NavConfig {
  KalmanSensorModelConfig sensor_model{};
  Scalar gps_update_hz = 10.0;
  Scalar baro_update_hz = 20.0;
  Scalar gps_pos_sigma_m = 1.0;
  Scalar gps_vel_sigma_m_s = 0.1;
  Scalar baro_sigma_m = 1.0;
  Scalar gps_pos_noise_sigma_m = 1.0;
  Scalar gps_vel_noise_sigma_m_s = 0.1;
  Scalar baro_noise_sigma_m = 1.0;
  // F10: baro pressure noise (Pa) → altitude-dependent σ_h. See EKF15NavConfig.
  Scalar baro_sigma_pa = 0.0;
  Scalar baro_noise_sigma_pa = 0.0;
  Scalar imu_accel_noise = 0.0;
  Scalar imu_gyro_noise = 0.0;
  bool add_measurement_noise = false;
  bool gate_innovations = true;
  // Rule #108 (Physical-Truth Single-Source): plant launch-site gravity,
  // single-sourced by the run factory. Default (0,0,+9.80665) ⇒ bit-exact
  // legacy (Rule #20). StoredVec3 (unaligned) for the pybind round-trip.
  StoredVec3 gravity_ned = StoredVec3(0.0, 0.0, 9.80665);
  // UKF tuning (Wan-van der Merwe scaled UKF). Default α=0.1 for n=15
  // avoids round-off drift that afflicts α=1e-3 at this dimensionality.
  Scalar alpha = 1e-1;
  Scalar beta = 2.0;
  Scalar kappa = 0.0;
  // Process-noise spectral densities forwarded to the inner filter's Q
  // (wired from NavigationParams.ekf_q_diag, dt-safe σ²·dt — see EKF15).
  nav::ProcessNoise process_noise{};
  std::optional<uint64_t> seed;

  // J-R7.19.1 + C1/C5 fix:
  // hard guardrails for UKF15 when realistic sensor seams stress the filter.
  // If any limit is exceeded, UKF15Navigation resets and re-bootstrap from
  // the current truth snapshot to avoid flight-scale runaway.
  Scalar max_position_norm_m = 1.0e6;       // m
  Scalar max_velocity_norm_m_s = 1.0e6;     // m/s
  Scalar max_covariance_trace = 1.0e9;      // covariance-health cap
  int max_consecutive_rejection_steps = 50; // locked-out tick cap
};

class UKF15Navigation : public NavigationBackend {
public:
  explicit UKF15Navigation(bool long_range_mode = false,
                           UKF15NavConfig cfg = {});

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  NavState update_flight(Scalar t, const FlightNavInput &input) override;
  bool supports_flight_input() const noexcept override { return true; }
  void reset() override;

  const char *name() const noexcept override { return "ukf15"; }
  bool consumes_gps_aiding() const noexcept override { return true; }

  const nav::Ukf15 &ukf() const noexcept { return ukf_; }
  nav::Ukf15 &mutable_ukf() noexcept { return ukf_; }
  const UKF15NavConfig &config() const noexcept { return cfg_; }
  NavigationDiagnostics diagnostics_snapshot() const noexcept override {
    NavigationDiagnostics d = health_diagnostics();
    if (!initialized_)
      return d;
    const auto &P = ukf_.covariance();
    const auto &diag = ukf_.diagnostics();
    d.has_covariance = true;
    d.covariance_rows = static_cast<int>(P.rows());
    d.covariance_cols = static_cast<int>(P.cols());
    d.covariance_trace = static_cast<Scalar>(P.trace());
    d.has_filter_diagnostics = true;
    d.innovation_norm = diag.last_innovation_norm;
    d.innovation_chi2 = diag.last_innovation_chi2;
    d.rejections_total = diag.rejections_total;
    populate_position_covariance(d, P);
    d.gps = gps_diag_;
    d.imu = imu_diag_;
    d.baro = baro_diag_;
    d.mag = mag_diag_;
    return d;
  }

private:
  bool long_range_mode_;
  UKF15NavConfig cfg_;
  nav::Ukf15 ukf_;
  std::mt19937_64 rng_;
  bool initialized_ = false;
  Scalar last_t_ = 0.0;
  Scalar last_gps_t_ = -1.0;
  Scalar last_baro_t_ = -1.0;
  NavigationSensorDiagnostics gps_diag_{};
  NavigationImuDiagnostics imu_diag_{};
  NavigationSensorDiagnostics baro_diag_{};
  NavigationSensorDiagnostics mag_diag_{};
  int last_rejections_total_ = 0;
  int consecutive_rejection_steps_ = 0;

  Scalar gauss(Scalar sigma);
  Vector3 gauss_vec3(Scalar sigma);
};
#endif // JIHAD_INCLUDE_UKF15

#if JIHAD_INCLUDE_CKF15
// ---------------------------------------------------------------------------
// CKF15Navigation — error-state CKF backend backed by jihad::nav::Ckf15.
// ---------------------------------------------------------------------------
// Same operating envelope as UKF15Navigation: bootstrap from SimSnapshot
// truth on first tick, then run cubature-point predict per IMU sample
// with rate-gated GPS + baro updates. CKF uses the 3rd-order spherical-
// radial cubature rule during predict — equivalent moment accuracy to UKF
// without the α/β/κ tuning sensitivity. Update step is closed-form linear
// KF because GPS/baro measurement functions are linear in the error state.
//
// @req SR-NAV-CKF-001 SR-NAV-CKF-002
struct CKF15NavConfig {
  KalmanSensorModelConfig sensor_model{};
  Scalar gps_update_hz = 10.0;
  Scalar baro_update_hz = 20.0;
  Scalar gps_pos_sigma_m = 1.0;
  Scalar gps_vel_sigma_m_s = 0.1;
  Scalar baro_sigma_m = 1.0;
  Scalar gps_pos_noise_sigma_m = 1.0;
  Scalar gps_vel_noise_sigma_m_s = 0.1;
  Scalar baro_noise_sigma_m = 1.0;
  // F10: baro pressure noise (Pa) → altitude-dependent σ_h. See EKF15NavConfig.
  Scalar baro_sigma_pa = 0.0;
  Scalar baro_noise_sigma_pa = 0.0;
  Scalar imu_accel_noise = 0.0;
  Scalar imu_gyro_noise = 0.0;
  bool add_measurement_noise = false;
  bool gate_innovations = true;
  // Rule #108 (Physical-Truth Single-Source): plant launch-site gravity,
  // single-sourced by the run factory. Default (0,0,+9.80665) ⇒ bit-exact
  // legacy (Rule #20). StoredVec3 (unaligned) for the pybind round-trip.
  StoredVec3 gravity_ned = StoredVec3(0.0, 0.0, 9.80665);
  // No α/β/κ — CKF has no tuning parameters (whole point vs UKF).
  // Process-noise spectral densities forwarded to the inner filter's Q
  // (wired from NavigationParams.ekf_q_diag, dt-safe σ²·dt — see EKF15).
  nav::ProcessNoise process_noise{};
  std::optional<uint64_t> seed;

  // J-R7.19.1 + C1/C5 fix:
  // hard guardrails for CKF15 when realistic sensor seams stress the filter.
  // If any limit is exceeded, CKF15Navigation resets and re-bootstrap from
  // the current truth snapshot to avoid flight-scale runaway.
  Scalar max_position_norm_m = 1.0e6;       // m
  Scalar max_velocity_norm_m_s = 1.0e6;     // m/s
  Scalar max_covariance_trace = 1.0e9;      // covariance-health cap
  int max_consecutive_rejection_steps = 50; // locked-out tick cap
};

class CKF15Navigation : public NavigationBackend {
public:
  explicit CKF15Navigation(bool long_range_mode = false,
                           CKF15NavConfig cfg = {});

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  NavState update_flight(Scalar t, const FlightNavInput &input) override;
  bool supports_flight_input() const noexcept override { return true; }
  void reset() override;

  const char *name() const noexcept override { return "ckf15"; }
  bool consumes_gps_aiding() const noexcept override { return true; }

  const nav::Ckf15 &ckf() const noexcept { return ckf_; }
  nav::Ckf15 &mutable_ckf() noexcept { return ckf_; }
  const CKF15NavConfig &config() const noexcept { return cfg_; }
  NavigationDiagnostics diagnostics_snapshot() const noexcept override {
    NavigationDiagnostics d = health_diagnostics();
    if (!initialized_)
      return d;
    const auto &P = ckf_.covariance();
    const auto &diag = ckf_.diagnostics();
    d.has_covariance = true;
    d.covariance_rows = static_cast<int>(P.rows());
    d.covariance_cols = static_cast<int>(P.cols());
    d.covariance_trace = static_cast<Scalar>(P.trace());
    d.has_filter_diagnostics = true;
    d.innovation_norm = diag.last_innovation_norm;
    d.innovation_chi2 = diag.last_innovation_chi2;
    d.rejections_total = diag.rejections_total;
    populate_position_covariance(d, P);
    d.gps = gps_diag_;
    d.imu = imu_diag_;
    d.baro = baro_diag_;
    d.mag = mag_diag_;
    return d;
  }

private:
  bool long_range_mode_;
  CKF15NavConfig cfg_;
  nav::Ckf15 ckf_;
  std::mt19937_64 rng_;
  bool initialized_ = false;
  Scalar last_t_ = 0.0;
  Scalar last_gps_t_ = -1.0;
  Scalar last_baro_t_ = -1.0;
  NavigationSensorDiagnostics gps_diag_{};
  NavigationImuDiagnostics imu_diag_{};
  NavigationSensorDiagnostics baro_diag_{};
  NavigationSensorDiagnostics mag_diag_{};
  int last_rejections_total_ = 0;
  int consecutive_rejection_steps_ = 0;

  Scalar gauss(Scalar sigma);
  Vector3 gauss_vec3(Scalar sigma);
};
#endif // JIHAD_INCLUDE_CKF15

#if JIHAD_INCLUDE_EKF22
// ---------------------------------------------------------------------------
// EKF22Navigation — error-state EKF backend backed by jihad::nav::Ekf22.
// ---------------------------------------------------------------------------
// Same operating envelope as EKF15Navigation, but with seven extra states
// for in-flight observability of the magnetic environment + barometric
// drift:
//
//   [15..17] δm_earth_NED  : earth-field perturbation (nT)
//   [18..20] δb_mag_body   : body-frame mag bias (nT)
//   [21]     δb_baro       : barometric pressure bias (Pa)
//
// Magnetometer measurements arrive only when ``cfg_.synthesize_mag`` is
// enabled. Without a mag stream the extra states still observably drift
// through the GPS+baro updates (their information matrix is rank-2 from
// gravity + GPS-derived course), which is exactly what an FDIR sensor-
// dropout monitor wants to see.
//
// @req SR-FDI-002 GPS dropout shall trigger INS-only mode within 1 cycle
// @req SR-NAV-EKF22-001 22-state EKF wraps EKF15 with mag/baro bias states
struct EKF22NavConfig {
  KalmanSensorModelConfig sensor_model{};
  Scalar gps_update_hz = 10.0;
  Scalar baro_update_hz = 20.0;
  Scalar mag_update_hz = 0.0; // 0 → mag updates disabled
  Scalar gps_pos_sigma_m = 1.0;
  Scalar gps_vel_sigma_m_s = 0.1;
  Scalar baro_sigma_m = 1.0;
  Scalar gps_pos_noise_sigma_m = 1.0;
  Scalar gps_vel_noise_sigma_m_s = 0.1;
  Scalar baro_noise_sigma_m = 1.0;
  // F10: baro pressure noise (Pa) → altitude-dependent σ_h. See EKF15NavConfig.
  Scalar baro_sigma_pa = 0.0;
  Scalar baro_noise_sigma_pa = 0.0;
  Scalar mag_sigma_nt = 100.0;
  Scalar mag_noise_sigma_nt = 100.0;
  Scalar imu_accel_noise = 0.0;
  Scalar imu_gyro_noise = 0.0;
  bool add_measurement_noise = false;
  bool gate_innovations = true;
  // Rule #108 (Physical-Truth Single-Source): plant launch-site gravity,
  // single-sourced by the run factory. Default (0,0,+9.80665) ⇒ bit-exact
  // legacy (Rule #20). StoredVec3 (unaligned) for the pybind round-trip.
  StoredVec3 gravity_ned = StoredVec3(0.0, 0.0, 9.80665);

  // Mag synthesis: when ``synthesize_mag`` is true and ``mag_update_hz``
  // > 0, the wrapper synthesises a mag sample every period using the
  // current attitude rotated against ``earth_field_ned_nt``. A real
  // hardware path would replace this with a mag driver reading.
  //
  // ``earth_field_ned_nt`` is declared as ``StoredVec3`` (unaligned)
  // so that Python can write to it via ``def_readwrite`` without
  // tripping Eigen's 16-byte alignment requirement on the struct's
  // raw memory location. The runtime path lifts it to ``Vector3``
  // when calling into the EKF.
  bool synthesize_mag = false;
  StoredVec3 earth_field_ned_nt = StoredVec3(20'000.0, 0.0, 45'000.0);

  // Process-noise spectral densities forwarded to the inner filter's Q
  // (wired from NavigationParams.ekf_q_diag, dt-safe σ²·dt — see EKF15).
  // EKF22 consumes all 7 ProcessNoise groups (incl. mag/baro bias RW).
  nav::ProcessNoise process_noise{};
  std::optional<uint64_t> seed;

  // J-R7.19.1 + C1/C5 fix:
  // hard guardrails for EKF22 when realistic sensor seams stress the filter.
  // If any limit is exceeded, EKF22Navigation resets and re-bootstrap from
  // the current truth snapshot to avoid flight-scale runaway.
  Scalar max_position_norm_m = 1.0e6;       // m
  Scalar max_velocity_norm_m_s = 1.0e6;     // m/s
  Scalar max_covariance_trace = 1.0e9;      // covariance-health cap
  int max_consecutive_rejection_steps = 50; // locked-out tick cap
};

class EKF22Navigation : public NavigationBackend {
public:
  explicit EKF22Navigation(bool long_range_mode = false,
                           EKF22NavConfig cfg = {});

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  NavState update_flight(Scalar t, const FlightNavInput &input) override;
  bool supports_flight_input() const noexcept override { return true; }
  void reset() override;

  const char *name() const noexcept override { return "ekf22"; }
  bool consumes_gps_aiding() const noexcept override { return true; }

  const nav::Ekf22 &ekf() const noexcept { return ekf_; }
  nav::Ekf22 &mutable_ekf() noexcept { return ekf_; }
  const EKF22NavConfig &config() const noexcept { return cfg_; }
  NavigationDiagnostics diagnostics_snapshot() const noexcept override {
    NavigationDiagnostics d = health_diagnostics();
    if (!initialized_)
      return d;
    const auto &P = ekf_.covariance();
    const auto &diag = ekf_.diagnostics();
    d.has_covariance = true;
    d.covariance_rows = static_cast<int>(P.rows());
    d.covariance_cols = static_cast<int>(P.cols());
    d.covariance_trace = static_cast<Scalar>(P.trace());
    d.has_filter_diagnostics = true;
    d.innovation_norm = diag.last_innovation_norm;
    d.innovation_chi2 = diag.last_innovation_chi2;
    d.rejections_total = diag.rejections_total;
    populate_position_covariance(d, P);
    d.gps = gps_diag_;
    d.imu = imu_diag_;
    d.baro = baro_diag_;
    d.mag = mag_diag_;
    return d;
  }

private:
  bool long_range_mode_;
  EKF22NavConfig cfg_;
  nav::Ekf22 ekf_;
  std::mt19937_64 rng_;
  bool initialized_ = false;
  Scalar last_t_ = 0.0;
  Scalar last_gps_t_ = -1.0;
  Scalar last_baro_t_ = -1.0;
  Scalar last_mag_t_ = -1.0;
  NavigationSensorDiagnostics gps_diag_{};
  NavigationImuDiagnostics imu_diag_{};
  NavigationSensorDiagnostics baro_diag_{};
  NavigationSensorDiagnostics mag_diag_{};
  int last_rejections_total_ = 0;
  int consecutive_rejection_steps_ = 0;

  Scalar gauss(Scalar sigma);
  Vector3 gauss_vec3(Scalar sigma);
};
#endif // JIHAD_INCLUDE_EKF22

// ---------------------------------------------------------------------------
// J-R3.5.x-chain-runner — EstimatorChainNavigation
//
// Composite NavigationBackend that delegates update() to one of several
// child estimators based on the current flight phase. Each child is a
// standard NavigationBackend (EKF15/UKF15/CKF15/EKF22). The chain selects
// the active child per tick by reading sim_state.flight_phase() and
// matching it against the stage→phase mapping. If no stage matches the
// current phase, the first enabled stage is used (fallback).
//
// All children are ticked every step so their covariance stays current
// and the handoff is seamless when the active estimator switches. The
// active child's NavState is what the chain returns.
//
// @req SR-NAV-CHAIN-001 Rule #16 Rule #23
// ---------------------------------------------------------------------------
struct ChainStageConfig {
  std::string backend_id; // "ekf15", "ukf15", "ckf15", "ekf22"
  int flight_phase = -1;  // -1 = any phase (fallback)
  bool enabled = true;
};

class EstimatorChainNavigation : public NavigationBackend {
public:
  explicit EstimatorChainNavigation(
      bool long_range_mode = false, std::vector<ChainStageConfig> stages = {},
      std::optional<uint64_t> seed = std::nullopt);

  NavState update(Scalar t, const SimSnapshot &sim_state) override;
  void reset() override;
  void set_imu(hal::IIMU *imu) noexcept override;
  const char *name() const noexcept override { return "chain"; }
  bool consumes_gps_aiding() const noexcept override { return true; }

  int active_stage_index() const noexcept { return active_idx_; }
  int switches_total() const noexcept { return switches_; }

private:
  bool long_range_mode_;
  std::vector<ChainStageConfig> stages_;
  std::vector<std::unique_ptr<NavigationBackend>> children_;
  int active_idx_ = 0;
  int switches_ = 0;
  bool initialized_ = false;

  std::unique_ptr<NavigationBackend> build_child(const std::string &backend_id,
                                                 std::optional<uint64_t> seed);
  int select_stage(int flight_phase) const;
};

} // namespace jihad::gnc
