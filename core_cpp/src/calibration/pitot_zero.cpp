// SPDX-License-Identifier: Apache-2.0
// jihad/calibration/pitot_zero.cpp — Pitot zero offset calibration.
//
// CATEGORY: flight_essential
// @req SR-TIM-003 @req SR-PER-005

#include "jihad/common/no_exceptions.hpp"
#include "jihad/calibration/pitot_zero.hpp"

#include <cmath>
#include <stdexcept>

namespace jihad::calibration {

PitotZeroCalibration fit_zero_offset(const std::vector<Scalar>& q_samples_pa) {
    PitotZeroCalibration cal;
    if (q_samples_pa.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("fit_zero_offset: empty sample set"));
    }
    const std::size_t N = q_samples_pa.size();
    cal.samples_used = static_cast<int>(N);

    Scalar sum = 0.0;
    for (Scalar q : q_samples_pa) sum += q;
    const Scalar mean = sum / static_cast<Scalar>(N);
    cal.offset_pa = mean;

    Scalar sse = 0.0;
    for (Scalar q : q_samples_pa) {
        const Scalar d = q - mean;
        sse += d * d;
    }
    cal.noise_sigma_pa = (N > 1) ? std::sqrt(sse / static_cast<Scalar>(N - 1)) : 0.0;
    cal.has_temperature_fit = false;
    return cal;
}

PitotZeroCalibration fit_zero_offset_with_temperature(
    const std::vector<Scalar>& q_samples_pa,
    const std::vector<Scalar>& temperatures_c) {
    if (q_samples_pa.size() != temperatures_c.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "fit_zero_offset_with_temperature: size mismatch"));
    }
    if (q_samples_pa.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "fit_zero_offset_with_temperature: empty sample set"));
    }

    const std::size_t N = q_samples_pa.size();

    if (N < 2) {
        return fit_zero_offset(q_samples_pa);
    }

    // Compute temperature variance to decide if linear fit is meaningful.
    Scalar T_mean = 0.0;
    for (Scalar t : temperatures_c) T_mean += t;
    T_mean /= static_cast<Scalar>(N);
    Scalar T_ss = 0.0;
    for (Scalar t : temperatures_c) T_ss += (t - T_mean) * (t - T_mean);
    Scalar T_var = T_ss / static_cast<Scalar>(N);

    if (T_var < 1e-3) {
        return fit_zero_offset(q_samples_pa);
    }

    // Linear LS:  q = a + b·T
    //   b = Σ(T - T_mean)·(q - q_mean) / Σ(T - T_mean)²
    //   a = q_mean - b·T_mean
    Scalar q_mean = 0.0;
    for (Scalar q : q_samples_pa) q_mean += q;
    q_mean /= static_cast<Scalar>(N);

    Scalar num = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        num += (temperatures_c[i] - T_mean) * (q_samples_pa[i] - q_mean);
    }
    const Scalar slope = num / T_ss;
    const Scalar intercept = q_mean - slope * T_mean;

    PitotZeroCalibration cal;
    cal.offset_pa = intercept;
    cal.offset_slope_pa_per_c = slope;
    cal.has_temperature_fit = true;
    cal.samples_used = static_cast<int>(N);

    // Residual sigma (post-fit).
    Scalar sse = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        Scalar pred = intercept + slope * temperatures_c[i];
        Scalar r = q_samples_pa[i] - pred;
        sse += r * r;
    }
    cal.noise_sigma_pa = (N > 2)
        ? std::sqrt(sse / static_cast<Scalar>(N - 2))
        : 0.0;
    return cal;
}

}  // namespace jihad::calibration
