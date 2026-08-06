// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/calibration/gyro_bias.hpp — Gyro bias estimator with temperature comp.
//
// Two-stage estimation:
//
// 1) Static bias (constant offset) — averaged over a still-vehicle window:
//        b₀ = mean(ω_meas)   (vehicle stationary, R · g vertical accel only)
//
// 2) Temperature-compensated bias — fits a per-axis quadratic to the bias
//    as a function of die temperature T (°C):
//        b(T) = b₀ + b₁·T + b₂·T²
//
// The fit is least-squares over (T, ω_meas) pairs collected during a
// thermal soak (e.g. -20°C → +60°C ramp). Stationary detection is the
// caller's responsibility (use a separate is_stationary() check on accel
// magnitude + rotation rate).
//
// Outputs are bias estimates (rad/s), per-axis polynomial coefficients,
// and the residual RMS (rad/s) after fit.
//
// All operations stateless; the GyroBiasEstimator class accumulates samples
// in fixed-size internal buffers and resolves on demand.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <array>
#include <cmath>
#include <cstddef>
#include <vector>

namespace jihad::calibration {

// Physical envelope for IMU die temperature (Rule #32).
// Bosch BMI088 / InvenSense ICM-45686 operating range: -40..+85 °C
// (industrial); -55..+125 °C (mil-grade). 150 °C envelope is the
// outer hull that still keeps the quadratic well-conditioned
// (c2·T² ≤ ~5·c0 for typical MEMS coefficients) and rejects garbage
// like sensor-comm corruption that produces 1e10 readings.
inline constexpr Scalar kGyroDieTempMin_C = -150.0;
inline constexpr Scalar kGyroDieTempMax_C =  150.0;

// ---------------------------------------------------------------------------
// Per-axis quadratic temperature compensation:
//   b_axis(T) = c0 + c1·T + c2·T²
// ---------------------------------------------------------------------------
struct GyroAxisTComp {
    Scalar c0 = 0.0;   // rad/s         (offset at T=0°C)
    Scalar c1 = 0.0;   // rad/s/°C
    Scalar c2 = 0.0;   // rad/s/°C²

    // Evaluate the polynomial.
    //
    // Holzmann Rule 5 / Rule #12 + Rule #32: pre-condition that the
    // temperature is finite AND inside the physical envelope. A garbage
    // 1e10 °C from a corrupt I²C burst would otherwise overflow the
    // quadratic and poison every downstream EKF predict step. Fail
    // loud at the source (Rule #13) instead of relying on the EKF
    // R-floor + LDLT gate to catch the resulting NaN/Inf.
    Scalar evaluate(Scalar temperature_c) const {
        JIHAD_ASSERT(std::isfinite(temperature_c));
        JIHAD_ASSERT(temperature_c >= kGyroDieTempMin_C &&
                     temperature_c <= kGyroDieTempMax_C);
        return c0 + c1 * temperature_c + c2 * temperature_c * temperature_c;
    }
};

// 3-axis bundle (X/Y/Z body-frame).
struct GyroBiasModel {
    GyroAxisTComp x;
    GyroAxisTComp y;
    GyroAxisTComp z;
    Scalar residual_rms = 0.0;   // rad/s — RMS after polynomial fit (all axes)
    int    samples_used = 0;     // count of samples in fit

    // Envelope guard implicit via the per-axis `evaluate()` calls.
    Vector3 evaluate(Scalar temperature_c) const {
        return Vector3(x.evaluate(temperature_c),
                       y.evaluate(temperature_c),
                       z.evaluate(temperature_c));
    }
};

// ---------------------------------------------------------------------------
// Static (constant) bias from a stationary window.
// ---------------------------------------------------------------------------
// `samples` is N×3 (each row = one [ωx, ωy, ωz] sample, rad/s).
// Returns the mean (rad/s). Throws std::invalid_argument if N==0.
Vector3 fit_static_bias(const std::vector<Vector3>& samples);

// ---------------------------------------------------------------------------
// Quadratic T-comp fit per axis (least squares).
// ---------------------------------------------------------------------------
// Inputs:
//   temperatures_c  : N temperatures (°C)
//   gyro_samples    : N x 3 (rad/s)  — gyro readings while *stationary*
//
// Method: closed-form normal equations on per-axis polynomial p(T) = c0 + c1·T + c2·T²
// with the assumption that true ω = 0 during the soak (vehicle stationary
// w.r.t. inertial frame for short window — earth-rate ignored, ~7e-5 rad/s
// is below typical MEMS noise floor for tactical-grade integration).
//
// If N < 3 or the temperature range is degenerate (var(T) < 1e-6 °C²),
// the linear/quadratic terms are zeroed and only c0 (the mean) is fit.
GyroBiasModel fit_t_comp_quadratic(const std::vector<Scalar>& temperatures_c,
                                   const std::vector<Vector3>& gyro_samples);

// ---------------------------------------------------------------------------
// Online accumulator (allocation-free in steady state).
// ---------------------------------------------------------------------------
// Use this in the calibration wizard / preflight check. `add_sample()` is
// safe to call inside an RT loop (no allocation, fixed memory). After
// enough samples are gathered, `resolve()` returns the final model.
class GyroBiasEstimator {
public:
    static constexpr std::size_t kMaxSamples = 4096;

    // Reset all accumulators.
    void reset();

    // Push one sample. Returns false if the buffer is full (caller stops).
    [[nodiscard]] bool add_sample(Scalar temperature_c, const Vector3& gyro_rad_s);

    std::size_t sample_count() const noexcept { return n_; }

    // Compute the model from accumulated samples. Safe to call multiple
    // times; does not modify internal state. Throws std::runtime_error if
    // n == 0.
    GyroBiasModel resolve() const;

private:
    std::array<Scalar, kMaxSamples> temps_{};
    std::array<Vector3, kMaxSamples> gyros_{};
    std::size_t n_ = 0;
};

}  // namespace jihad::calibration
