/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/imu_model.hpp — Simulation-only IMU corruption.
//
// (inherited from navigation.cpp — see sensor_model_common.hpp for the
//  full rationale and the J-R7.9.6 demotion plan)
//
// J-R7.9.5 — Extracted from `NoisyTruthNavigation`.  Models the
// post-driver pipeline of a MEMS IMU as observed from the sim:
// persistent bias (sampled once per run) + additive white noise per
// sample. Bandwidth / saturation / quantization / latency are stubs
// for J-R7.9.6+ when the project promotes the model to second-order
// (Jackson Eq. 16).
//
// This is NOT a driver. A real flight IMU lives at
// `embedded/drivers/imu/<chip>/<chip>_driver.cpp` and talks to SPI.
// The sim model only reads ground truth and corrupts it.
//
// @req SR-SIM-SENSOR-IMU-001 (DAL B — closes design_only orphan that
//                              previously lived inside
//                              NoisyTruthNavigation::update)

#pragma once

#include <cstdint>
#include <memory>  // J-FAULT.0.4 — std::unique_ptr to forward-declared fault injectors
#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — forward-declare the
// IImuFaultInjector sub-interface so ImuModel can hold
// std::unique_ptr<...> members without a circular include (the
// injector headers include this file for ImuSample + ImuGyroStuckFault
// + ImuSaturateFault definitions). The complete-type requirement of
// unique_ptr is satisfied in imu_model.cpp, which includes the
// concrete injector headers + defines the out-of-line destructor.
namespace jihad::sim::fault_injection::sensor_faults {
class IImuFaultInjector;
}  // namespace jihad::sim::fault_injection::sensor_faults

#include <optional>
#include <random>

namespace jihad::sim::sensor_models {

// ---------------------------------------------------------------------------
// J-SENSOR-FAULT-INJECTION — adversarial fault scenarios (Rule #12).
//
// Operator-authored time-windowed faults applied AFTER the normal corruption
// pipeline. The default state (both ImuConfig::gyro_stuck_fault and
// imu_saturate_fault unset) is identity ⇒ every legacy call path keeps
// bit-exact output + RNG sequence (Rule #20). NO new RNG draws — `gyro_stuck`
// samples its frozen value FROM the existing noise stream, never from a
// fresh one. The fault layer is skipped entirely when `t_now` is non-finite
// (the legacy 3-/4-arg overloads pass NaN — see ImuModel::corrupt below).
// ---------------------------------------------------------------------------

/// Gyro stuck-at-value fault. From `t_start_s` onward, the named axis of
/// the corrupted gyro reading is FROZEN at the value first observed when
/// the fault window opened. Other axes pass through normally. Behaviour
/// resembles a MEMS gyroscope whose drive amplitude has collapsed — the
/// chip continues to report, but its sense channel is locked.
struct ImuGyroStuckFault {
    Scalar t_start_s = 0.0;
    int    axis      = 0;   // 0 = x, 1 = y, 2 = z (validator-checked upstream)
};

/// IMU saturation window fault. Within `[t_start_s, t_end_s]`, both the
/// accel and gyro readings are CLAMPED to a generous tactical-missile
/// envelope (default ±100 m/s² ≈ ±10 g, ±50 rad/s ≈ ±2800 °/s). Outside
/// the window the corruption is identity-pass.
struct ImuSaturateFault {
    Scalar t_start_s      = 0.0;
    Scalar t_end_s        = 0.0;
    Scalar accel_max_m_s2 = 100.0;
    Scalar gyro_max_rad_s = 50.0;
};

/// J-FAULT.1.5 (Phase 1 sensor fault expansion, taxonomy A.5, 2026-06-06).
/// IMU bias-walk fault — slow LINEAR drift of accel/gyro bias from
/// `t_start_s` onward. Tests the EKF bias-state stationarity assumption
/// (per FAULT_TAXONOMY.yaml A.5 description). Modelled as deterministic
/// linear drift per axis: `drift(t) = rate · (t - t_start_s)` added on
/// top of the corrupted sensor reading. Outside the activation window
/// the corruption is identity-pass.
///
/// Note on model fidelity: the taxonomy mentions Brownian random walk
/// as the canonical model; we ship the deterministic linear variant in
/// this session because it (a) captures the same EKF failure mode — a
/// time-growing bias the filter expects to be stationary — (b) keeps
/// the `IImuFaultInjector::apply(sample, t_now)` signature stateless
/// (no dt / no rng), (c) matches what real chip-degradation looks like
/// at long timescales (Allan-variance plot ramps up linearly past the
/// quantisation knee). A future J-FAULT.1.5-BROWNIAN sub-session may
/// upgrade the signature to thread (dt, rng) and switch the apply()
/// body to draw `density · √dt · N(0,1)` per tick. Until then the rates
/// here represent the steady-state derivative `d(bias)/dt`.
///
/// Six independent per-axis drift rates (accel + gyro × x/y/z) so the
/// operator can configure axis-specific failures (e.g. only the gyro-Z
/// bias drifts, matching a single failed Y-axis of a triaxial sensor).
struct ImuBiasWalkFault {
    Scalar t_start_s              = 0.0;
    Scalar accel_drift_x_m_s2_per_s = 0.0;  // m/s² per second
    Scalar accel_drift_y_m_s2_per_s = 0.0;
    Scalar accel_drift_z_m_s2_per_s = 0.0;
    Scalar gyro_drift_x_rad_s_per_s = 0.0;  // rad/s per second
    Scalar gyro_drift_y_rad_s_per_s = 0.0;
    Scalar gyro_drift_z_rad_s_per_s = 0.0;
};

// ---------------------------------------------------------------------------
// ImuConfig — sigmas in NoisyTruthConfig units (m/s², rad/s).
//
// Mirrors the IMU-relevant slice of the legacy `NoisyTruthConfig` so
// that `NoisyTruthNavigation` can keep its public API while internally
// delegating noise generation to `ImuModel`.
// ---------------------------------------------------------------------------
struct ImuConfig {
    // Bias one-sigma (DC offset, sampled once at construction).
    Scalar sig_accel_bias_x = 0.05;     // m/s²
    Scalar sig_accel_bias_y = 0.05;
    Scalar sig_accel_bias_z = 0.05;
    Scalar sig_gyro_bias_x  = 0.002;    // rad/s
    Scalar sig_gyro_bias_y  = 0.002;
    Scalar sig_gyro_bias_z  = 0.002;

    // White noise per sample.
    Scalar sig_accel_noise = 0.02;      // m/s²
    Scalar sig_gyro_noise  = 0.001;     // rad/s

    // ─────────────────────────────────────────────────────────────
    // J-R7.20.1 extension — sim faithfulness (Rule #29 essential #1
    // simulation adversarial coverage). Defaults are zero so that
    // existing callers + golden CSVs keep bit-identical output until
    // they opt in by setting non-zero values.
    //
    // Scale factor error (per-axis multiplicative). True_reading is
    // scaled by (1 + scale_factor_x) so e.g. 0.03 = +3% over-read.
    // BMI088 datasheet typical: ±0.5% gyro, ±1% accel.
    // ─────────────────────────────────────────────────────────────
    Scalar accel_scale_factor_x = 0.0;  // dimensionless
    Scalar accel_scale_factor_y = 0.0;
    Scalar accel_scale_factor_z = 0.0;
    Scalar gyro_scale_factor_x  = 0.0;
    Scalar gyro_scale_factor_y  = 0.0;
    Scalar gyro_scale_factor_z  = 0.0;

    // Non-orthogonality (small-angle cross-coupling) — same units as
    // axis itself (m/s² or rad/s). Off-diagonal entries of the
    // misalignment matrix `(I + S)`. Typical MEMS ≤ 0.5° ≈ 8.7 mrad.
    // We expose only the 3 free off-diagonals (S is symmetric in the
    // small-angle limit; we use the upper-triangular convention to
    // keep parameter count to 3 per sensor).
    Scalar accel_nonortho_xy = 0.0;     // y-axis leak into x-reading
    Scalar accel_nonortho_xz = 0.0;     // z-axis leak into x-reading
    Scalar accel_nonortho_yz = 0.0;     // z-axis leak into y-reading
    Scalar gyro_nonortho_xy  = 0.0;
    Scalar gyro_nonortho_xz  = 0.0;
    Scalar gyro_nonortho_yz  = 0.0;

    // G-sensitivity: spurious gyro response to acceleration. Diagonal
    // only (rad/s per m/s²). BMI088 datasheet typical ±0.1°/s/g
    // ≈ 1.78e-4 rad/s per m/s². Use `GSensitivityMatrix::typical_bmi088()`
    // in CalibratedImu to compensate.
    Scalar gyro_g_sens_x = 0.0;         // rad/s per m/s²
    Scalar gyro_g_sens_y = 0.0;
    Scalar gyro_g_sens_z = 0.0;

    // Temperature dependence — additive linear drift on bias.
    // Effective bias becomes  b₀ + drift_c · (T - 25°C).
    // BMI088 typical: gyro bias drift 0.05 °/s/°C ≈ 8.7e-4 rad/s/°C.
    Scalar accel_bias_drift_per_c = 0.0;   // m/s² per °C
    Scalar gyro_bias_drift_per_c  = 0.0;   // rad/s per °C

    // ─────────────────────────────────────────────────────────────
    // J-R7.65 — Bias instability / random walk (Zarchan, "Tactical and
    // Strategic Missile Guidance", Ch.4 — Noise Analysis). The bias is
    // driven by white noise, so its variance grows LINEARLY with time
    // (Var(bias(t)) = density²·t) and the per-step increment scales as
    // density·√dt. Units = amplitude spectral density of the driving
    // white noise: gyro (rad/s)/√s, accel (m/s²)/√s. Defaults are zero ⇒
    // STATIC bias (one-shot draw, bit-identical to J-R7.20.x). Propagated
    // per tick by ImuModel::step_bias_random_walk(); when zero, that call
    // draws no RNG (gauss() skips σ≤0) → bit-exact golden-CSV parity.
    // ─────────────────────────────────────────────────────────────
    Scalar gyro_bias_rw_density  = 0.0;    // (rad/s)/√s
    Scalar accel_bias_rw_density = 0.0;    // (m/s²)/√s

    // ─────────────────────────────────────────────────────────────
    // J-R-SENSOR-2 — Per-sample first-order analog/digital anti-alias
    // bandwidth (Bachmann, "MEMS Sensors", §3 — Bandwidth and
    // Anti-Aliasing; BMI088 datasheet §1.1, ICM-45686 datasheet
    // §6.3). A real MEMS IMU has a configurable on-chip low-pass
    // (typical settings 50/100/200/400 Hz) that attenuates above-
    // bandwidth content BEFORE the ADC samples it. Sim faithfulness
    // requires modelling the same one-pole IIR on the corrupted
    // sample stream so EKF tests see the same step-response shape
    // a real chip would deliver.
    //
    // Discrete form (single pole, RC analog equivalent):
    //   τ  = 1 / (2π · f_c)
    //   α  = dt / (dt + τ)
    //   y  = α · x + (1 - α) · y_prev          // y_prev = last filtered sample
    //
    // Default 0.0 ⇒ filter DISABLED (sentinel — skips the IIR
    // entirely; y == x; no state mutation). Rule #20 bit-exact
    // parity holds because the legacy code path never updated the
    // IIR state. Operator sets `bandwidth_hz = 200.0` (or similar)
    // to enable.
    //
    // Bounded by `imu-bandwidth-hz` PHYSICAL_ENVELOPE entry
    // (Rule #32, [10, 1000] Hz — below 10 Hz the filter is so
    // aggressive that any aero / boost transient is lost; above
    // 1 kHz the filter is essentially a passthrough at a 1 kHz
    // tick rate — set to 0.0 instead for that case).
    // ─────────────────────────────────────────────────────────────
    Scalar bandwidth_hz = 0.0;    // Hz; 0 disables the filter (bit-exact)

    // Physical ADC/output contract. update_rate_hz uses deterministic
    // sample-and-hold when the caller supplies a positive dt. Full-scale
    // limits clip normal samples independently of transient fault injection.
    Scalar update_rate_hz = 0.0;   // Hz; 0 = fresh sample every call
    Scalar accel_limit_m_s2 = 0.0; // m/s²; 0 = unbounded
    Scalar gyro_limit_rad_s = 0.0;  // rad/s; 0 = unbounded

    // ─────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — adversarial fault hooks (Rule #12).
    // Both default to std::nullopt ⇒ identity pipeline + bit-exact
    // RNG sequence (Rule #20). When set, the matching fault is
    // applied AFTER the noise+bias+scale+bandwidth pipeline but
    // BEFORE the sample is returned. The legacy 3-/4-arg corrupt()
    // overloads pass `t_now = NaN`, which is gated by isfinite() in
    // the 5-arg implementation — so existing call sites that never
    // carry a `t_now` see ZERO fault behaviour regardless of these
    // fields. Only the new 5-arg call site (from
    // NoisyTruthNavigation::update) activates the layer.
    // ─────────────────────────────────────────────────────────────
    std::optional<ImuGyroStuckFault> gyro_stuck_fault;
    std::optional<ImuSaturateFault>  imu_saturate_fault;
    // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk fault.
    // Default std::nullopt ⇒ identity pipeline + bit-exact RNG sequence
    // (Rule #20). When set, the matching ImuBiasWalkFaultInjector is
    // built in ImuModel's ctor and called via apply() in corrupt() to
    // add `rate · (t_now - t_start_s)` to the post-bandwidth gyro/accel
    // sample. No new RNG draws.
    std::optional<ImuBiasWalkFault>  imu_bias_walk_fault;
};

// ---------------------------------------------------------------------------
// ImuModel — stateless-per-tick IMU corruption.
//
// Biases are sampled at construction (`resample_biases`) and survive
// across calls. `corrupt(...)` adds bias + white noise to ground-
// truth accelerations / gyro rates and advances the caller-owned RNG
// by 6 calls in a fixed order: gyro.{x,y,z} then accel.{x,y,z}.
//
// Parity contract with the original `NoisyTruthNavigation::update`:
//   * resample_biases() advances the RNG by 6 (accel_x/y/z, gyro_x/y/z).
//   * corrupt() advances the RNG by 6 (gyro_x/y/z, accel_x/y/z).
//   * The TOTAL number of RNG calls per tick is unchanged.
// ---------------------------------------------------------------------------
struct ImuSample {
    Vector3 accel;   // m/s², body frame, post-bias + post-noise
    Vector3 gyro;    // rad/s, body frame, post-bias + post-noise
};

class ImuModel {
public:
    /// Builds the model and IMMEDIATELY samples the persistent
    /// biases from `rng`. Parity: the RNG advances by 6 calls
    /// (accel_x, accel_y, accel_z, gyro_x, gyro_y, gyro_z) — same
    /// order as `NoisyTruthNavigation::resample_biases`.
    ///
    /// J-FAULT.0.4 — if `cfg.gyro_stuck_fault` and/or
    /// `cfg.imu_saturate_fault` are set, the matching fault injector
    /// (ImuGyroStuckFaultInjector / ImuSaturateFaultInjector — both
    /// in `core_cpp/include/jihad/sim/fault_injection/sensor_faults/`)
    /// is constructed here and called by `corrupt(...)` instead of the
    /// pre-J-FAULT.0.4 inline fault block. The legacy std::optional
    /// fault configs in ImuConfig are preserved as the public API
    /// (Pydantic resolver + 18 Python tests stay byte-identical).
    ImuModel(ImuConfig cfg, std::mt19937_64& rng);

    /// J-FAULT.0.4 — out-of-line destructor declaration. Required
    /// because ImuModel owns `std::unique_ptr<IImuFaultInjector>`
    /// members where IImuFaultInjector is forward-declared in this
    /// header; the complete type is only visible in imu_model.cpp.
    /// `= default` body lives in imu_model.cpp.
    ~ImuModel();

    /// J-FAULT.1.5 — copy is DELETED (unique_ptr makes ImuModel
    /// non-copyable). Move is MOVABLE (test_simulated_imu.cpp
    /// `make_clean_imu` returns SimulatedImu by value, which embeds
    /// ImuModel by value; the return-by-value path requires a move
    /// ctor when NRVO is not guaranteed). Declared out-of-line for
    /// the same unique_ptr-to-incomplete-type reason as the dtor;
    /// `= default` body lives in imu_model.cpp.
    ImuModel(const ImuModel&)            = delete;
    ImuModel& operator=(const ImuModel&) = delete;
    ImuModel(ImuModel&&) noexcept;
    ImuModel& operator=(ImuModel&&) noexcept;

    /// Resample the persistent biases. Advances RNG by 6. Idempotent
    /// only across distinct RNG seeds — calling twice produces
    /// different biases.
    void resample_biases(std::mt19937_64& rng);

    /// Corrupt truth-state into a measured IMU sample. Advances RNG
    /// by 6 calls in fixed order: gyro_x, gyro_y, gyro_z, accel_x,
    /// accel_y, accel_z.
    ///
    /// `accel_truth` and `gyro_truth` are in body frame.
    ///
    /// PARITY: when scale/non-ortho/g-sens/T-drift/bandwidth
    /// coefficients in ImuConfig are all zero (the default), the
    /// output is bit-identical to the J-R7.9.5 implementation. Golden
    /// CSVs and seed-dependent regression tests do NOT regress.
    /// The 3-/4-arg overloads call the 5-arg form with `dt = 0` —
    /// the bandwidth filter is skipped when dt is non-positive (so
    /// existing call sites that never carried a dt remain bit-exact
    /// even when `bandwidth_hz > 0`; only the new 5-arg call site
    /// activates the filter).
    ImuSample corrupt(const Vector3& accel_truth,
                      const Vector3& gyro_truth,
                      std::mt19937_64& rng);

    /// Temperature-aware overload. T defaults to 25°C; when called
    /// with a non-25 value, the persistent biases are augmented by
    /// `drift_per_c · (T - 25)` before being added (sim faithfulness
    /// for J-R7.20.1). RNG sequence unchanged (6 calls).
    ImuSample corrupt(const Vector3& accel_truth,
                      const Vector3& gyro_truth,
                      Scalar temperature_c,
                      std::mt19937_64& rng);

    /// J-R-SENSOR-2 — bandwidth-aware overload. Applies a one-pole
    /// IIR low-pass with cutoff `cfg_.bandwidth_hz` AFTER the
    /// noise+bias+scale+non-ortho+g-sens pipeline. The filter state
    /// (`gyro_filtered_` / `accel_filtered_`) is mutated each call.
    /// When `cfg_.bandwidth_hz <= 0` OR `dt <= 0` OR `dt` is non-
    /// finite, the filter is SKIPPED entirely and no state mutation
    /// occurs (Rule #20 bit-exact preservation + Rule #12 NaN-safe).
    /// First call (with the filter active) initialises the state to
    /// the un-filtered sample so the response is anchored to truth,
    /// not zero (Bachmann §3.4 transient-free start).
    ImuSample corrupt(const Vector3& accel_truth,
                      const Vector3& gyro_truth,
                      Scalar temperature_c,
                      Scalar dt,
                      std::mt19937_64& rng);

    /// J-SENSOR-FAULT-INJECTION — fault-aware overload. Runs the
    /// 4-arg corruption pipeline first (RNG order unchanged), then
    /// applies time-windowed faults:
    ///
    ///   * gyro_stuck_fault: at `t_now >= t_start_s`, the named axis
    ///     is FROZEN at the value first observed (sampled from the
    ///     just-computed corrupted reading — no new RNG draws).
    ///   * imu_saturate_fault: at `t_now in [t_start_s, t_end_s]`,
    ///     both accel and gyro are clamped per-axis to the configured
    ///     envelope.
    ///
    /// Rule #20 bit-exact: when `t_now` is non-finite (the 3-/4-arg
    /// overloads pass NaN), the fault layer is SKIPPED entirely. When
    /// both fault fields are unset (default), the layer is a pass-
    /// through even with a finite `t_now`. Golden CSVs and seed-pinned
    /// regression tests do NOT regress.
    ImuSample corrupt(const Vector3& accel_truth,
                      const Vector3& gyro_truth,
                      Scalar temperature_c,
                      Scalar dt,
                      Scalar t_now,
                      std::mt19937_64& rng);

    /// Reset the bandwidth-filter state (and the iir_initialised_
    /// flag). The next call with the filter active will re-anchor
    /// to the input sample. Called from
    /// `NoisyTruthNavigation::reset()` so a fresh trial does not
    /// inherit the previous run's filter memory.
    void reset_bandwidth_filter() noexcept;

    /// J-SENSOR-FAULT-INJECTION — reset the fault-injection state
    /// (clears `stuck_gyro_truth_`). Called from
    /// `NoisyTruthNavigation::reset()` so a fresh trial does not
    /// inherit the previous run's frozen gyro value.
    void reset_fault_state() noexcept;

    /// Advance the persistent biases by ONE random-walk step of length
    /// `dt` seconds (Zarchan Ch.4 — integrated white noise):
    ///   bias += density·√dt·N(0,1)   per axis.
    /// So Var(bias) grows ∝ t and the per-step increment ∝ √dt (the
    /// discrete equivalent of a continuous bias-instability PSD). Draws up
    /// to 6 RNG values (gyro x/y/z then accel x/y/z) — but ZERO when the
    /// matching density is 0 (gauss() skips σ≤0), so the default static-bias
    /// config keeps bit-exact RNG parity. No-op when dt is non-finite or
    /// ≤ 0 (e.g. the first tick before a step is known — Rule #12 NaN-safe).
    void step_bias_random_walk(Scalar dt, std::mt19937_64& rng);

    // Introspection / diagnostics.
    const Vector3& accel_bias() const noexcept { return accel_bias_; }
    const Vector3& gyro_bias()  const noexcept { return gyro_bias_; }
    const ImuConfig& config()   const noexcept { return cfg_; }
    std::uint64_t imu_saturate_window_samples() const noexcept {
        return imu_saturate_window_samples_;
    }
    std::uint64_t imu_saturate_clipped_samples() const noexcept {
        return imu_saturate_clipped_samples_;
    }
    std::uint64_t imu_saturate_clipped_components() const noexcept {
        return imu_saturate_clipped_components_;
    }
    Scalar imu_saturate_max_clip_delta() const noexcept {
        return imu_saturate_max_clip_delta_;
    }
    std::uint64_t imu_bias_walk_window_samples() const noexcept {
        return imu_bias_walk_window_samples_;
    }
    std::uint64_t imu_bias_walk_changed_samples() const noexcept {
        return imu_bias_walk_changed_samples_;
    }
    Scalar imu_bias_walk_max_abs_offset() const noexcept {
        return imu_bias_walk_max_abs_offset_;
    }

private:
    ImuConfig cfg_;
    Vector3 accel_bias_ = Vector3::Zero();
    Vector3 gyro_bias_  = Vector3::Zero();

    // J-R-SENSOR-2 — one-pole IIR state for `cfg_.bandwidth_hz`.
    // Both vectors are zero-initialised; the `iir_initialised_` flag
    // tells the first active call to anchor the state to the input
    // sample (avoids a single-step transient from 0 → truth on the
    // first measurement; Bachmann §3.4).
    Vector3 accel_filtered_ = Vector3::Zero();
    Vector3 gyro_filtered_  = Vector3::Zero();
    bool    iir_initialised_ = false;

    ImuSample held_sample_{};
    Scalar sample_hold_elapsed_s_ = 0.0;
    bool have_held_sample_ = false;

    // J-FAULT.0.4 — fault injector instances built lazily in the
    // constructor from the optional configs above. If a config is
    // unset, the matching unique_ptr stays null and the corrupt()
    // delegation skips the apply() call. This replaces the pre-
    // J-FAULT.0.4 inline `stuck_gyro_truth_` latched member (the
    // state moved INTO the injector — Rule #23 single source of
    // truth for the gyro_stuck semantics).
    //
    // The pointers are forward-declared above (IImuFaultInjector);
    // the concrete classes (ImuGyroStuckFaultInjector +
    // ImuSaturateFaultInjector + ImuBiasWalkFaultInjector) are included
    // in imu_model.cpp so the unique_ptr operations have complete-type
    // visibility.
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IImuFaultInjector>
        gyro_stuck_inj_;
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IImuFaultInjector>
        imu_saturate_inj_;
    // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk fault.
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IImuFaultInjector>
        imu_bias_walk_inj_;

    // Runtime-effect evidence.  A time window reaching an IMU fault is not
    // proof that the sample changed: saturation only has an effect when a rail
    // is crossed, while bias walk is exactly zero at its start instant.  These
    // counters are updated at the canonical apply chokepoint so reporting can
    // distinguish window reach from a real downstream measurement mutation.
    std::uint64_t imu_saturate_window_samples_ = 0;
    std::uint64_t imu_saturate_clipped_samples_ = 0;
    std::uint64_t imu_saturate_clipped_components_ = 0;
    Scalar imu_saturate_max_clip_delta_ = 0.0;
    std::uint64_t imu_bias_walk_window_samples_ = 0;
    std::uint64_t imu_bias_walk_changed_samples_ = 0;
    Scalar imu_bias_walk_max_abs_offset_ = 0.0;
};

}  // namespace jihad::sim::sensor_models
