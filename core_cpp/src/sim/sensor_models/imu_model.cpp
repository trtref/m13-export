/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/imu_model.cpp — IMU corruption implementation.
//
// CATEGORY: design_only
// (see imu_model.hpp + sensor_model_common.hpp for the rationale)

#include "jihad/sim/sensor_models/imu_model.hpp"

#include <algorithm>
#include <cmath>
#include <limits>

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — concrete injector headers
// for the gyro_stuck + imu_saturate fault types. These provide the
// complete IImuFaultInjector type needed by std::unique_ptr's destructor
// + std::make_unique<...> in the ImuModel ctor. The headers are
// transitively design_only (Rule #6 source-set classification).
#include "jihad/sim/fault_injection/sensor_faults/imu_gyro_stuck_fault_injector.hpp"
#include "jihad/sim/fault_injection/sensor_faults/imu_saturate_fault_injector.hpp"
// J-FAULT.1.5 (Phase 1 sensor fault expansion, 2026-06-06) — A.5
// imu_bias_walk injector header. Same include shape as the J-FAULT.0.4
// pair; the ctor builds the injector lazily from cfg.imu_bias_walk_fault.
#include "jihad/sim/fault_injection/sensor_faults/imu_bias_walk_fault_injector.hpp"

namespace jihad::sim::sensor_models {

namespace fi_sensor = jihad::sim::fault_injection::sensor_faults;

ImuModel::ImuModel(ImuConfig cfg, std::mt19937_64& rng)
    : cfg_(cfg) {
    resample_biases(rng);
    // J-FAULT.0.4 — build the fault injectors lazily from the optional
    // configs. When a config is unset (the default), the matching
    // unique_ptr stays null and corrupt() skips the apply() call.
    // RNG sequence preserved (the injector constructors do NOT touch
    // the RNG — every stochastic decision happens at apply() time, and
    // the two wired injectors are RNG-free per Rule #20).
    if (cfg_.gyro_stuck_fault.has_value()) {
        gyro_stuck_inj_ =
            std::make_unique<fi_sensor::ImuGyroStuckFaultInjector>(
                *cfg_.gyro_stuck_fault);
    }
    if (cfg_.imu_saturate_fault.has_value()) {
        imu_saturate_inj_ =
            std::make_unique<fi_sensor::ImuSaturateFaultInjector>(
                *cfg_.imu_saturate_fault);
    }
    // J-FAULT.1.5 (Phase 1, 2026-06-06) — A.5 imu_bias_walk.
    if (cfg_.imu_bias_walk_fault.has_value()) {
        imu_bias_walk_inj_ =
            std::make_unique<fi_sensor::ImuBiasWalkFaultInjector>(
                *cfg_.imu_bias_walk_fault);
    }
}

// J-FAULT.0.4 — out-of-line destructor. Required because the header
// holds std::unique_ptr<IImuFaultInjector> where IImuFaultInjector is
// only forward-declared in imu_model.hpp; this translation unit has
// the complete type (via the concrete injector includes above) so
// `= default` here generates the correct destructor body.
ImuModel::~ImuModel() = default;

// J-FAULT.1.5 — out-of-line move ctor/op (same unique_ptr-to-incomplete-
// type reason as the dtor). `= default` here generates a member-wise
// move that transfers the 3 unique_ptrs without re-running the ctor
// injector-build logic (the moved-from instance is left empty).
ImuModel::ImuModel(ImuModel&&) noexcept            = default;
ImuModel& ImuModel::operator=(ImuModel&&) noexcept = default;

void ImuModel::resample_biases(std::mt19937_64& rng) {
    // PARITY: this matches `NoisyTruthNavigation::resample_biases` exactly:
    //   accel_bias_x, accel_bias_y, accel_bias_z,
    //   gyro_bias_x,  gyro_bias_y,  gyro_bias_z.
    accel_bias_(0) = gauss(rng, cfg_.sig_accel_bias_x);
    accel_bias_(1) = gauss(rng, cfg_.sig_accel_bias_y);
    accel_bias_(2) = gauss(rng, cfg_.sig_accel_bias_z);
    gyro_bias_(0)  = gauss(rng, cfg_.sig_gyro_bias_x);
    gyro_bias_(1)  = gauss(rng, cfg_.sig_gyro_bias_y);
    gyro_bias_(2)  = gauss(rng, cfg_.sig_gyro_bias_z);
}

ImuSample ImuModel::corrupt(const Vector3& accel_truth,
                            const Vector3& gyro_truth,
                            std::mt19937_64& rng) {
    // Default to 25 °C — backward compatible with J-R7.9.5 callers
    // (no T-drift contribution because drift_per_c defaults to zero).
    // dt=0 → bandwidth filter is skipped (legacy bit-exact path).
    // t_now = NaN → fault layer is skipped (J-SENSOR-FAULT-INJECTION
    // bit-exact path, Rule #20).
    return corrupt(accel_truth, gyro_truth, /*temperature_c=*/Scalar{25.0},
                   /*dt=*/Scalar{0.0},
                   /*t_now=*/std::numeric_limits<Scalar>::quiet_NaN(), rng);
}

ImuSample ImuModel::corrupt(const Vector3& accel_truth,
                            const Vector3& gyro_truth,
                            Scalar temperature_c,
                            std::mt19937_64& rng) {
    // dt=0 → bandwidth filter is skipped (J-R7.20.1 bit-exact path).
    // t_now = NaN → fault layer is skipped (J-SENSOR-FAULT-INJECTION).
    return corrupt(accel_truth, gyro_truth, temperature_c,
                   /*dt=*/Scalar{0.0},
                   /*t_now=*/std::numeric_limits<Scalar>::quiet_NaN(), rng);
}

ImuSample ImuModel::corrupt(const Vector3& accel_truth,
                            const Vector3& gyro_truth,
                            Scalar temperature_c,
                            Scalar dt,
                            std::mt19937_64& rng) {
    // t_now = NaN → fault layer is skipped (J-SENSOR-FAULT-INJECTION
    // bit-exact path for the J-R-SENSOR-2 bandwidth callers that
    // never carried a time stamp).
    return corrupt(accel_truth, gyro_truth, temperature_c, dt,
                   /*t_now=*/std::numeric_limits<Scalar>::quiet_NaN(), rng);
}

ImuSample ImuModel::corrupt(const Vector3& accel_truth,
                            const Vector3& gyro_truth,
                            Scalar temperature_c,
                            Scalar dt,
                            Scalar t_now,
                            std::mt19937_64& rng) {
    // A finite positive output rate models the chip's data-ready cadence.
    // Between sample instants the output register holds its previous value;
    // importantly, no new white-noise draw occurs on a held sample.
    if (cfg_.update_rate_hz > Scalar{0.0} && std::isfinite(dt) &&
        dt > Scalar{0.0} && have_held_sample_) {
        sample_hold_elapsed_s_ += dt;
        const Scalar period_s = Scalar{1.0} / cfg_.update_rate_hz;
        constexpr Scalar kCadenceEpsilonS = Scalar{1e-12};
        if (sample_hold_elapsed_s_ + kCadenceEpsilonS < period_s) {
            return held_sample_;
        }
        sample_hold_elapsed_s_ = std::fmod(sample_hold_elapsed_s_, period_s);
    }
    // PARITY: the original `NoisyTruthNavigation::update` issued the
    // gyro `gauss_vec3` BEFORE the accel `gauss_vec3`, so we preserve
    // that order to keep every seed-dependent regression test bit-
    // identical post-refactor.
    //
    // Pipeline (each step is identity when its coefficients are zero —
    // golden CSV parity holds at default config):
    //
    //   1. white noise   — gauss_vec3(rng, sigma)
    //   2. temperature drift on bias — additive linear (T - 25°C)
    //   3. persistent bias — sampled once at construction
    //   4. scale factor — (1 + sf) per-axis multiplicative
    //   5. non-orthogonality — small-angle cross-coupling (upper tri)
    //   6. g-sensitivity (gyro only) — G·a_truth additive

    // Step 1 — noise. KEEP THIS ORDER (gyro then accel) for RNG parity.
    const Vector3 gyro_noise  = gauss_vec3(rng, cfg_.sig_gyro_noise);
    const Vector3 accel_noise = gauss_vec3(rng, cfg_.sig_accel_noise);

    // Step 2 — T-drift on bias (default coefficients = 0 → no drift).
    const Scalar dT          = temperature_c - Scalar{25.0};
    const Vector3 accel_bias = accel_bias_ + Vector3::Constant(
        cfg_.accel_bias_drift_per_c * dT);
    const Vector3 gyro_bias  = gyro_bias_  + Vector3::Constant(
        cfg_.gyro_bias_drift_per_c  * dT);

    // Step 4 — scale-factor matrix (diagonal).
    auto build_scale = [](Scalar sx, Scalar sy, Scalar sz) {
        Matrix3 S = Matrix3::Identity();
        S(0, 0) = Scalar{1.0} + sx;
        S(1, 1) = Scalar{1.0} + sy;
        S(2, 2) = Scalar{1.0} + sz;
        return S;
    };

    // Step 5 — non-orthogonality (upper-triangular small-angle).
    auto build_ortho = [](Scalar xy, Scalar xz, Scalar yz) {
        Matrix3 N = Matrix3::Identity();
        N(0, 1) = xy;
        N(0, 2) = xz;
        N(1, 2) = yz;
        // Lower triangle stays identity (mirror symmetry would
        // double-apply the cross-coupling — caller can use full 3
        // free upper-triangle params).
        return N;
    };

    const Matrix3 S_accel = build_scale(cfg_.accel_scale_factor_x,
                                        cfg_.accel_scale_factor_y,
                                        cfg_.accel_scale_factor_z);
    const Matrix3 N_accel = build_ortho(cfg_.accel_nonortho_xy,
                                        cfg_.accel_nonortho_xz,
                                        cfg_.accel_nonortho_yz);
    const Matrix3 S_gyro  = build_scale(cfg_.gyro_scale_factor_x,
                                        cfg_.gyro_scale_factor_y,
                                        cfg_.gyro_scale_factor_z);
    const Matrix3 N_gyro  = build_ortho(cfg_.gyro_nonortho_xy,
                                        cfg_.gyro_nonortho_xz,
                                        cfg_.gyro_nonortho_yz);

    // Step 6 — g-sensitivity (diagonal only — datasheet typical).
    const Vector3 g_sens_term(
        cfg_.gyro_g_sens_x * accel_truth(0),
        cfg_.gyro_g_sens_y * accel_truth(1),
        cfg_.gyro_g_sens_z * accel_truth(2));

    // Assemble corrupted reading:
    //   measured = N · S · truth + bias(T) + noise [+ g_sens for gyro]
    ImuSample s;
    s.gyro  = N_gyro  * (S_gyro  * gyro_truth ) + gyro_bias  + gyro_noise  + g_sens_term;
    s.accel = N_accel * (S_accel * accel_truth) + accel_bias + accel_noise;

    // ─────────────────────────────────────────────────────────────
    // J-R-SENSOR-2 — Step 7: per-sample bandwidth IIR (Bachmann §3.4
    // analog/digital anti-alias). Mirrors a real MEMS chip's on-chip
    // configurable low-pass (BMI088, ICM-45686).
    //
    // Rule #20 bit-exact: bandwidth_hz <= 0 skips the IIR entirely. When the
    // filter is enabled, a finite dt=0 initial sample seeds its memory without
    // changing that sample; the first subsequent physical step is therefore
    // filtered instead of escaping through an uninitialised state. Legacy
    // callers keep bandwidth_hz=0, so their output/state remains unchanged.
    //
    // Rule #12 NaN-safe: non-finite dt is rejected by the same gate
    // (`!(finite && >0)` rejects NaN because NaN comparisons are
    // false in IEEE 754).
    // ─────────────────────────────────────────────────────────────
    if (cfg_.bandwidth_hz > Scalar{0.0} && std::isfinite(dt)
        && dt >= Scalar{0.0}) {
        if (!iir_initialised_) {
            // Anchor the filter to the first sample so the response
            // is transient-free — otherwise the first call would
            // step from y_prev=0 to truth and an EKF would see a
            // spurious "settling" pulse on cold-start.
            gyro_filtered_  = s.gyro;
            accel_filtered_ = s.accel;
            iir_initialised_ = true;
        }
        if (dt > Scalar{0.0}) {
            // τ = 1 / (2π · f_c)   α = dt / (dt + τ)
            constexpr Scalar two_pi =
                Scalar{2.0} * Scalar{3.14159265358979323846};
            const Scalar tau = Scalar{1.0} / (two_pi * cfg_.bandwidth_hz);
            const Scalar alpha = dt / (dt + tau);
            gyro_filtered_ =
                alpha * s.gyro + (Scalar{1.0} - alpha) * gyro_filtered_;
            accel_filtered_ =
                alpha * s.accel + (Scalar{1.0} - alpha) * accel_filtered_;
        }
        s.gyro  = gyro_filtered_;
        s.accel = accel_filtered_;
    }

    // Step 8 — normal ADC full-scale range. This is always part of the chip
    // model (unlike the time-windowed saturation fault below). Non-finite or
    // non-positive limits are the explicit no-op sentinel.
    const auto clip_axis = [](Scalar value, Scalar limit) noexcept {
        if (!std::isfinite(value) || !std::isfinite(limit) ||
            !(limit > Scalar{0.0})) {
            return value;
        }
        return std::max(-limit, std::min(limit, value));
    };
    for (int axis = 0; axis < 3; ++axis) {
        s.accel(axis) = clip_axis(s.accel(axis), cfg_.accel_limit_m_s2);
        s.gyro(axis) = clip_axis(s.gyro(axis), cfg_.gyro_limit_rad_s);
    }

    // ─────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — Step 8: time-windowed faults
    // (Rule #12 adversarial). The fault layer runs AFTER the
    // bandwidth IIR so the EKF observes the fault on the
    // post-filter sample (consistent with what a real chip would
    // output downstream of its anti-alias filter).
    //
    // J-FAULT.0.4 (Phase 0 final, 2026-06-06) — delegation refactor.
    // The fault logic moved into canonical injector classes:
    //   * ImuGyroStuckFaultInjector — A.1 (latched-axis freeze)
    //   * ImuSaturateFaultInjector  — A.4 (stateless clamp window)
    // The injector apply() methods are byte-identical transliterations
    // of the pre-J-FAULT.0.4 inline blocks (Rule #20 bit-exact
    // preserved by construction — the 5 C++ + 18 Python regression
    // tests in `test_sensor_fault_injection.cpp` + `test_sensors_faults.py`
    // are the parity bar).
    //
    // Order (J-FAULT.1.5 — physical-signal-path order):
    //   1. imu_bias_walk — ADDS DC drift offset (analog-signal domain,
    //      simulates chip degradation accumulating bias over time).
    //   2. gyro_stuck    — REPLACES one gyro axis with its latched
    //      value (chip-failure event; the latched value INCLUDES any
    //      prior bias_walk drift, then the axis no longer drifts —
    //      matches real "stuck sensor" semantics).
    //   3. imu_saturate  — CLAMPS both accel and gyro per axis to the
    //      configured envelope (ADC full-scale-range limit, the final
    //      physical bound on the output).
    //
    // For the legacy A.1 + A.4 tests (which only exercise ONE fault at
    // a time) this reordering is byte-identical to the pre-J-FAULT.1.5
    // pair-order (gyro_stuck → saturate) because each apply() is a
    // no-op when its config is unset. For operator-composed scenarios
    // (e.g. bias_walk + saturate together), the order chosen here
    // matches what a real chip would do: bias drift sits in the
    // analog signal, FSR clipping is the last thing the ADC applies.
    //
    // Each injector's apply() is a no-op when !is_active(t_now), so
    // the legacy isfinite(t_now) gate is now inside the apply()
    // method, not here.
    // ─────────────────────────────────────────────────────────────
    if (imu_bias_walk_inj_) {
        const bool window_active = imu_bias_walk_inj_->is_active(t_now);
        const ImuSample before = s;
        imu_bias_walk_inj_->apply(s, t_now);
        if (window_active) {
            ++imu_bias_walk_window_samples_;
            Scalar max_delta = Scalar{0};
            for (int axis = 0; axis < 3; ++axis) {
                max_delta = std::max(max_delta,
                    std::abs(s.accel(axis) - before.accel(axis)));
                max_delta = std::max(max_delta,
                    std::abs(s.gyro(axis) - before.gyro(axis)));
            }
            if (max_delta > Scalar{0}) {
                ++imu_bias_walk_changed_samples_;
                imu_bias_walk_max_abs_offset_ =
                    std::max(imu_bias_walk_max_abs_offset_, max_delta);
            }
        }
    }
    if (gyro_stuck_inj_)    gyro_stuck_inj_->apply(s, t_now);
    if (imu_saturate_inj_) {
        const bool window_active = imu_saturate_inj_->is_active(t_now);
        const ImuSample before = s;
        imu_saturate_inj_->apply(s, t_now);
        if (window_active) {
            ++imu_saturate_window_samples_;
            std::uint64_t clipped_components = 0;
            Scalar max_delta = Scalar{0};
            for (int axis = 0; axis < 3; ++axis) {
                const Scalar accel_delta =
                    std::abs(s.accel(axis) - before.accel(axis));
                const Scalar gyro_delta =
                    std::abs(s.gyro(axis) - before.gyro(axis));
                if (accel_delta > Scalar{0}) ++clipped_components;
                if (gyro_delta > Scalar{0}) ++clipped_components;
                max_delta = std::max(max_delta, accel_delta);
                max_delta = std::max(max_delta, gyro_delta);
            }
            if (clipped_components > 0) {
                ++imu_saturate_clipped_samples_;
                imu_saturate_clipped_components_ += clipped_components;
                imu_saturate_max_clip_delta_ =
                    std::max(imu_saturate_max_clip_delta_, max_delta);
            }
        }
    }

    if (cfg_.update_rate_hz > Scalar{0.0}) {
        held_sample_ = s;
        have_held_sample_ = true;
    }

    return s;
}

void ImuModel::reset_bandwidth_filter() noexcept {
    gyro_filtered_   = Vector3::Zero();
    accel_filtered_  = Vector3::Zero();
    iir_initialised_ = false;
    held_sample_ = ImuSample{};
    sample_hold_elapsed_s_ = Scalar{0.0};
    have_held_sample_ = false;
}

void ImuModel::reset_fault_state() noexcept {
    // J-FAULT.0.4 / J-FAULT.1.5 — forward to each injector's reset().
    // The gyro_stuck injector clears its latched gyro reading so the
    // next trial samples a fresh "stuck" value on first window crossing;
    // the imu_saturate + imu_bias_walk injectors are stateless so their
    // reset() is a no-op. The fault CONFIGS in cfg_ are unchanged —
    // only per-run latched state is cleared (semantics preserved from
    // the pre-J-FAULT.0.4 reset_fault_state).
    if (gyro_stuck_inj_)    gyro_stuck_inj_->reset();
    if (imu_saturate_inj_)  imu_saturate_inj_->reset();
    if (imu_bias_walk_inj_) imu_bias_walk_inj_->reset();
    imu_saturate_window_samples_ = 0;
    imu_saturate_clipped_samples_ = 0;
    imu_saturate_clipped_components_ = 0;
    imu_saturate_max_clip_delta_ = Scalar{0};
    imu_bias_walk_window_samples_ = 0;
    imu_bias_walk_changed_samples_ = 0;
    imu_bias_walk_max_abs_offset_ = Scalar{0};
}

void ImuModel::step_bias_random_walk(Scalar dt, std::mt19937_64& rng) {
    // Rule #12 NaN-safe: reject the first-tick (dt unknown), non-finite, or
    // non-positive dt without drawing — `!(finite && >0)` rejects NaN too
    // (NaN comparisons are false in IEEE 754).
    if (!(std::isfinite(dt) && dt > Scalar{0.0})) return;
    const Scalar sqrt_dt = std::sqrt(dt);
    // Zarchan Ch.4: random walk = integrated white noise ⇒ per-step increment
    // σ = density·√dt (so the accumulated variance is density²·t, independent
    // of the step size chosen — the discrete equivalent of a continuous
    // bias-instability PSD). Order is gyro x/y/z then accel x/y/z, matching
    // corrupt()'s gyro-first convention. gauss() draws NOTHING when σ ≤ 0, so
    // a zero density advances the RNG by 0 → bit-exact parity for the default
    // static-bias config.
    const Scalar sigma_gyro = cfg_.gyro_bias_rw_density * sqrt_dt;
    gyro_bias_(0) += gauss(rng, sigma_gyro);
    gyro_bias_(1) += gauss(rng, sigma_gyro);
    gyro_bias_(2) += gauss(rng, sigma_gyro);
    const Scalar sigma_accel = cfg_.accel_bias_rw_density * sqrt_dt;
    accel_bias_(0) += gauss(rng, sigma_accel);
    accel_bias_(1) += gauss(rng, sigma_accel);
    accel_bias_(2) += gauss(rng, sigma_accel);
}

}  // namespace jihad::sim::sensor_models
