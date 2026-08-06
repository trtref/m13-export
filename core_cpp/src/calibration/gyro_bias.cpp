// SPDX-License-Identifier: Apache-2.0
// jihad/calibration/gyro_bias.cpp — Static + temperature-compensated gyro bias.
//
// CATEGORY: flight_essential
// @req SR-TIM-003 @req SR-PER-005

#include "jihad/common/no_exceptions.hpp"
#include "jihad/calibration/gyro_bias.hpp"

#include <Eigen/Dense>  // .inverse() — explicit, not via common/types.hpp (Rule #15)
#include <cmath>
#include <stdexcept>

namespace jihad::calibration {

Vector3 fit_static_bias(const std::vector<Vector3>& samples) {
    if (samples.empty()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("fit_static_bias: empty sample set"));
    }
    Vector3 sum = Vector3::Zero();
    for (const auto& s : samples) sum += s;
    return sum / static_cast<Scalar>(samples.size());
}

GyroBiasModel fit_t_comp_quadratic(const std::vector<Scalar>& temperatures_c,
                                   const std::vector<Vector3>& gyro_samples) {
    GyroBiasModel m;
    if (temperatures_c.size() != gyro_samples.size()) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "fit_t_comp_quadratic: temperature/gyro sample count mismatch"));
    }
    const std::size_t N = gyro_samples.size();
    m.samples_used = static_cast<int>(N);
    if (N == 0) return m;

    if (N < 3) {
        // Not enough samples for quadratic fit — fall back to mean.
        Vector3 mean = fit_static_bias(gyro_samples);
        m.x.c0 = mean(0); m.y.c0 = mean(1); m.z.c0 = mean(2);
        Scalar sse = 0.0;
        for (std::size_t i = 0; i < N; ++i) {
            Vector3 res = gyro_samples[i] - mean;
            sse += res.squaredNorm();
        }
        m.residual_rms = std::sqrt(sse / (3.0 * static_cast<Scalar>(N)));
        return m;
    }

    // Check temperature variance — if too small, only fit constant.
    Scalar T_mean = 0.0;
    for (Scalar t : temperatures_c) T_mean += t;
    T_mean /= static_cast<Scalar>(N);
    Scalar T_var = 0.0;
    for (Scalar t : temperatures_c) T_var += (t - T_mean) * (t - T_mean);
    T_var /= static_cast<Scalar>(N);

    if (T_var < 1e-6) {
        // No thermal variation — fall back to static bias.
        Vector3 mean = fit_static_bias(gyro_samples);
        m.x.c0 = mean(0); m.y.c0 = mean(1); m.z.c0 = mean(2);
        Scalar sse = 0.0;
        for (std::size_t i = 0; i < N; ++i) {
            Vector3 res = gyro_samples[i] - mean;
            sse += res.squaredNorm();
        }
        m.residual_rms = std::sqrt(sse / (3.0 * static_cast<Scalar>(N)));
        return m;
    }

    // Quadratic LS:  ω_axis = c0 + c1·T + c2·T²
    // Build N×3 design matrix and solve normal equations.
    using MatXd = Eigen::Matrix<Scalar, Eigen::Dynamic, 3>;
    using VecXd = Eigen::Matrix<Scalar, Eigen::Dynamic, 1>;
    MatXd A(N, 3);
    for (std::size_t i = 0; i < N; ++i) {
        A(i, 0) = 1.0;
        A(i, 1) = temperatures_c[i];
        A(i, 2) = temperatures_c[i] * temperatures_c[i];
    }

    Eigen::Matrix<Scalar, 3, 3> AtA = A.transpose() * A;
    // Rule #12 / Rule #28: the quadratic temperature fit's normal-equations
    // matrix can become ill-conditioned (near-collinear temperatures) and a
    // direct .inverse() would emit NaN coefficients. Solve via LDLT with an
    // info()/PSD check; if the thermal design is degenerate, fall back to the
    // static bias — the same recovery as the no-thermal-variation branch above.
    Eigen::LDLT<Eigen::Matrix<Scalar, 3, 3>> AtA_ldlt(AtA);
    if (AtA_ldlt.info() != Eigen::Success || !AtA_ldlt.isPositive()) {
        Vector3 mean = fit_static_bias(gyro_samples);
        m.x.c0 = mean(0); m.y.c0 = mean(1); m.z.c0 = mean(2);
        Scalar sse_static = 0.0;
        for (std::size_t i = 0; i < N; ++i) {
            Vector3 res = gyro_samples[i] - mean;
            sse_static += res.squaredNorm();
        }
        m.residual_rms = std::sqrt(sse_static / (3.0 * static_cast<Scalar>(N)));
        return m;
    }

    Scalar sse = 0.0;
    GyroAxisTComp* axes[3] = {&m.x, &m.y, &m.z};
    for (int axis = 0; axis < 3; ++axis) {
        VecXd b(N);
        for (std::size_t i = 0; i < N; ++i) b(i) = gyro_samples[i](axis);
        Eigen::Matrix<Scalar, 3, 1> coeffs = AtA_ldlt.solve(A.transpose() * b);
        axes[axis]->c0 = coeffs(0);
        axes[axis]->c1 = coeffs(1);
        axes[axis]->c2 = coeffs(2);

        // Residual contribution.
        for (std::size_t i = 0; i < N; ++i) {
            Scalar pred = coeffs(0) + coeffs(1) * temperatures_c[i]
                        + coeffs(2) * temperatures_c[i] * temperatures_c[i];
            Scalar r = gyro_samples[i](axis) - pred;
            sse += r * r;
        }
    }

    m.residual_rms = std::sqrt(sse / (3.0 * static_cast<Scalar>(N)));
    return m;
}

// ---------------------------------------------------------------------------
// GyroBiasEstimator
// ---------------------------------------------------------------------------
void GyroBiasEstimator::reset() {
    n_ = 0;
}

bool GyroBiasEstimator::add_sample(Scalar temperature_c, const Vector3& gyro_rad_s) {
    if (n_ >= kMaxSamples) return false;
    temps_[n_] = temperature_c;
    gyros_[n_] = gyro_rad_s;
    ++n_;
    return true;
}

GyroBiasModel GyroBiasEstimator::resolve() const {
    if (n_ == 0) {
        JIHAD_THROW_OR_TRAP(std::runtime_error("GyroBiasEstimator::resolve: no samples"));
    }
    std::vector<Scalar> temps(temps_.begin(), temps_.begin() + n_);
    std::vector<Vector3> gyros(gyros_.begin(), gyros_.begin() + n_);
    return fit_t_comp_quadratic(temps, gyros);
}

}  // namespace jihad::calibration
