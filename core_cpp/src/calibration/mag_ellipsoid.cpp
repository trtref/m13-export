// SPDX-License-Identifier: Apache-2.0
// jihad/calibration/mag_ellipsoid.cpp — Magnetometer hard/soft-iron calibration.
//
// CATEGORY: flight_essential
// @req SR-TIM-003 @req SR-PER-005
// Rule #6 (AGENTS.md §1): Hard/soft-iron calibration runs on every boot
// (BIT) and the resulting correction matrix is applied by every mag-aided
// estimator. Ships in every flight binary.

#include "jihad/calibration/mag_ellipsoid.hpp"

#include <Eigen/Dense>
#include <Eigen/Eigenvalues>
#include <cmath>

namespace jihad::calibration {

MagCalibration fit_sphere(const std::vector<Vector3>& samples) {
    MagCalibration cal;
    cal.samples_used = static_cast<int>(samples.size());
    if (samples.size() < 4) {
        cal.well_conditioned = false;
        return cal;
    }
    const std::size_t N = samples.size();

    // Sphere fit (Bourke):  (x - bx)² + (y - by)² + (z - bz)² = R²
    // Expand:  x² + y² + z² = 2·bx·x + 2·by·y + 2·bz·z + (R² - bx² - by² - bz²)
    // Linear LS in (2bx, 2by, 2bz, c):
    //   A = [x  y  z  1],   y_lhs = x² + y² + z²,    θ = (2bx, 2by, 2bz, c)
    using MatXd = Eigen::Matrix<Scalar, Eigen::Dynamic, Eigen::Dynamic>;
    using VecXd = Eigen::Matrix<Scalar, Eigen::Dynamic, 1>;

    MatXd A(N, 4);
    VecXd y(N);
    for (std::size_t i = 0; i < N; ++i) {
        const Vector3& s = samples[i];
        A(i, 0) = s(0); A(i, 1) = s(1); A(i, 2) = s(2); A(i, 3) = 1.0;
        y(i) = s.squaredNorm();
    }

    Eigen::Matrix<Scalar, 4, 1> theta = A.colPivHouseholderQr().solve(y);
    cal.hard_iron_bias = Vector3(0.5 * theta(0), 0.5 * theta(1), 0.5 * theta(2));
    Scalar R2 = theta(3) + cal.hard_iron_bias.squaredNorm();
    cal.field_magnitude = (R2 > 0.0) ? std::sqrt(R2) : 0.0;
    cal.soft_iron_inv = Matrix3::Identity();   // sphere fit assumes no soft-iron

    // Residual RMS.
    Scalar sse = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        Scalar d = (samples[i] - cal.hard_iron_bias).norm() - cal.field_magnitude;
        sse += d * d;
    }
    cal.residual_rms = std::sqrt(sse / static_cast<Scalar>(N));
    cal.well_conditioned = (cal.field_magnitude > 0.0);
    return cal;
}

MagCalibration fit_ellipsoid(const std::vector<Vector3>& samples) {
    MagCalibration cal;
    cal.samples_used = static_cast<int>(samples.size());
    if (samples.size() < 10) {
        // Fall back to sphere fit.
        cal = fit_sphere(samples);
        return cal;
    }

    const std::size_t N = samples.size();

    // General quadric:
    //   a·x² + b·y² + c·z² + 2·d·xy + 2·e·xz + 2·f·yz + 2·g·x + 2·h·y + 2·i·z = 1
    //
    // 9 unknowns. Build N×9 design matrix.
    using MatXd = Eigen::Matrix<Scalar, Eigen::Dynamic, Eigen::Dynamic>;
    using VecXd = Eigen::Matrix<Scalar, Eigen::Dynamic, 1>;

    MatXd D(N, 9);
    VecXd ones = VecXd::Ones(N);
    for (std::size_t i = 0; i < N; ++i) {
        const Vector3& s = samples[i];
        D(i, 0) = s(0) * s(0);
        D(i, 1) = s(1) * s(1);
        D(i, 2) = s(2) * s(2);
        D(i, 3) = 2.0 * s(0) * s(1);
        D(i, 4) = 2.0 * s(0) * s(2);
        D(i, 5) = 2.0 * s(1) * s(2);
        D(i, 6) = 2.0 * s(0);
        D(i, 7) = 2.0 * s(1);
        D(i, 8) = 2.0 * s(2);
    }

    // Solve D · p = 1.
    Eigen::JacobiSVD<MatXd> svd(D, Eigen::ComputeThinU | Eigen::ComputeThinV);

    // Check rank — singular values.
    const auto& sv = svd.singularValues();
    const Scalar smax = sv(0);
    const Scalar smin = sv(sv.size() - 1);
    if (smax <= 0.0 || smin / smax < 1e-9) {
        // Rank-deficient — caller probably swept too narrow a range.
        cal = fit_sphere(samples);
        return cal;
    }

    Eigen::Matrix<Scalar, 9, 1> p = svd.solve(ones);

    // Reconstruct Q (3×3 symmetric), l (3), const = -1 in our parameterization.
    Matrix3 Q;
    Q(0, 0) = p(0); Q(1, 1) = p(1); Q(2, 2) = p(2);
    Q(0, 1) = p(3); Q(1, 0) = p(3);
    Q(0, 2) = p(4); Q(2, 0) = p(4);
    Q(1, 2) = p(5); Q(2, 1) = p(5);
    Vector3 l(p(6), p(7), p(8));

    // Center of ellipsoid: x_c = -Q⁻¹ · l
    Eigen::FullPivLU<Matrix3> lu(Q);
    if (!lu.isInvertible()) {
        cal = fit_sphere(samples);
        return cal;
    }
    Vector3 x_c = -lu.inverse() * l;
    cal.hard_iron_bias = x_c;

    // Translated quadric value at center: -1 - x_c^T·Q·x_c   (since at center,
    // gradient vanishes and Q'_const = const + l·x_c + ... = -1 - x_c^T·Q·x_c)
    Scalar k = 1.0 + l.dot(x_c) + x_c.transpose() * Q * x_c;
    if (k <= 0.0) {
        cal = fit_sphere(samples);
        return cal;
    }

    Matrix3 Q_norm = Q / k;   // Q' such that y^T Q' y = 1 for centered samples.

    // Eigen-decompose: Q_norm = V · diag(λ) · V^T.
    // Soft-iron: m_true = A · (m_meas - b) such that ‖m_true‖ = |B_earth|.
    // From y^T Q' y = 1 and y = m_meas - b, we want ‖A·y‖² = |B|².
    // Compare A^T·A = |B|²·Q_norm   →  A = |B| · √Q_norm  (matrix square root)
    //                                = |B| · V · diag(√λ) · V^T
    // We *don't* know |B| from the fit alone — choose unit normalization,
    // i.e. radius=1, then caller can rescale by a known reference field.
    Eigen::SelfAdjointEigenSolver<Matrix3> eig(Q_norm);
    if (eig.info() != Eigen::Success) {
        cal = fit_sphere(samples);
        return cal;
    }
    Vector3 lambdas = eig.eigenvalues();
    Matrix3 V = eig.eigenvectors();

    if ((lambdas.array() <= 0.0).any()) {
        // Not a positive-definite ellipsoid — fall back.
        cal = fit_sphere(samples);
        return cal;
    }

    // sqrt of eigenvalues (multiplicative inverse of axis lengths).
    Vector3 sqrt_lam(std::sqrt(lambdas(0)),
                     std::sqrt(lambdas(1)),
                     std::sqrt(lambdas(2)));
    Matrix3 sqrtQ = V * sqrt_lam.asDiagonal() * V.transpose();

    // We define soft_iron_inv = sqrtQ. Then apply(m_meas) = sqrtQ · (m_meas - b)
    // produces vectors with ‖·‖ = 1 (sphere of radius 1 in normalized units).
    cal.soft_iron_inv = sqrtQ;

    // Field magnitude is the geometric mean of axis lengths × scaling.
    // Equivalently: average ‖A · (m_meas - b)‖ over samples.
    Scalar sum_norm = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        Vector3 corrected = sqrtQ * (samples[i] - x_c);
        sum_norm += corrected.norm();
    }
    cal.field_magnitude = sum_norm / static_cast<Scalar>(N);

    // Now scale so apply() returns vectors with mean magnitude = field_magnitude.
    // Currently apply gives ~ unit vectors (since fit imposes Q_norm such that
    // ‖sqrtQ · y‖ ≈ 1 for samples). The user wants the field magnitude
    // physically meaningful — but the absolute scale is unknowable from
    // shape alone. We leave field_magnitude as the empirical mean radius
    // (= 1 by construction here) and let the caller multiply by the
    // expected physical magnitude (e.g. from WMM) if desired.

    // Residual RMS in the corrected (sphere) space.
    Scalar sse = 0.0;
    for (std::size_t i = 0; i < N; ++i) {
        Vector3 corrected = sqrtQ * (samples[i] - x_c);
        Scalar d = corrected.norm() - cal.field_magnitude;
        sse += d * d;
    }
    cal.residual_rms = std::sqrt(sse / static_cast<Scalar>(N));
    cal.well_conditioned = true;
    return cal;
}

}  // namespace jihad::calibration
