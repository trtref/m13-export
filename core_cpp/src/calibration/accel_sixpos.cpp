// SPDX-License-Identifier: Apache-2.0
// jihad/calibration/accel_sixpos.cpp — 6-position accelerometer calibration.
//
// CATEGORY: flight_essential
// @req SR-TIM-003 @req SR-PER-005

#include "jihad/common/no_exceptions.hpp"
#include "jihad/calibration/accel_sixpos.hpp"

#include <Eigen/Dense>  // .inverse() — design-time fit, not hot path (Rule #12 scope)
#include <cmath>
#include <stdexcept>

namespace jihad::calibration {

AccelCalibration fit_six_position(const std::vector<AccelPose>& poses,
                                  Scalar gravity_magnitude) {
    AccelCalibration cal;
    if (poses.size() < 6) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "fit_six_position: need at least 6 poses"));
    }
    const std::size_t N = poses.size();
    cal.poses_used = static_cast<int>(N);

    // Model:  a_meas = M⁻¹ · g_body + b
    // where g_body = R_body_to_ned^T · [0, 0, +g]_ned (gravity expressed in body)
    //
    // We unknowns are (M⁻¹ as 3×3 = 9 params) + (b as 3 params) = 12 unknowns.
    //
    // Stack 3·N equations:
    //   [a_meas_x, a_meas_y, a_meas_z] = M⁻¹ · g_body + b
    //
    // Re-arrange as one big LS: A · θ = y where θ = [vec(M⁻¹), b]^T.
    // For each pose i, we have 3 equations (one per body-axis):
    //   a_meas_i,j = sum_k M⁻¹_jk · g_body_i,k + b_j
    //
    // Layout θ (12 elements):
    //   θ = [M⁻¹_00 M⁻¹_01 M⁻¹_02  M⁻¹_10 ... M⁻¹_22  b_0 b_1 b_2]

    using MatXd = Eigen::Matrix<Scalar, Eigen::Dynamic, Eigen::Dynamic>;
    using VecXd = Eigen::Matrix<Scalar, Eigen::Dynamic, 1>;

    const Eigen::Index n_eq = 3 * static_cast<Eigen::Index>(N);
    MatXd A = MatXd::Zero(n_eq, 12);
    VecXd y = VecXd::Zero(n_eq);

    const Vector3 g_ned(0.0, 0.0, gravity_magnitude);

    for (std::size_t i = 0; i < N; ++i) {
        // gravity in body frame: g_body = R_body_to_ned^T · g_ned
        const Vector3 g_body = poses[i].orientation_body_to_ned.transpose() * g_ned;

        for (int j = 0; j < 3; ++j) {  // body axis row
            const Eigen::Index row = static_cast<Eigen::Index>(3 * i + j);

            // M⁻¹ column block: M⁻¹_jk · g_body_k
            for (int k = 0; k < 3; ++k) {
                A(row, 3 * j + k) = g_body(k);
            }
            // bias entry
            A(row, 9 + j) = 1.0;

            y(row) = poses[i].accel_meas(j);
        }
    }

    // Solve A · θ = y in least-squares sense via SVD (numerically stable).
    Eigen::JacobiSVD<MatXd> svd(A, Eigen::ComputeThinU | Eigen::ComputeThinV);
    VecXd theta = svd.solve(y);

    Matrix3 M_inv;
    for (int j = 0; j < 3; ++j) {
        for (int k = 0; k < 3; ++k) {
            M_inv(j, k) = theta(3 * j + k);
        }
    }
    cal.bias = Vector3(theta(9), theta(10), theta(11));

    // Recover M from M_inv. Rule #13 fail-loud at source: a degenerate
    // pose set (≥ 2 identical orientations, or all poses confined to a
    // plane) produces an ill-conditioned M_inv whose .inverse() explodes
    // to NaN/Inf. Without this guard the failure surfaces only at the
    // CalibratedImu ctor (which rejects a non-finite M) — far from the
    // root cause "degenerate calibration poses". We rank-check via
    // FullPivLU (the numerically stable pivot path Eigen recommends for
    // singularity tests) and reject loudly with an operator-actionable
    // message.
    //
    // Also catches the SVD-already-NaN case: if `theta` itself carries
    // NaN/Inf (because the input poses contained NaN measurements), the
    // M_inv built from it is non-finite — caught here at the source
    // instead of leaking into cal.M.
    if (!M_inv.allFinite()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "fit_six_position: SVD solve produced non-finite M_inv "
            "(input poses likely contained NaN/Inf measurements)"));
    }
    Eigen::FullPivLU<Matrix3> M_inv_lu(M_inv);
    if (!M_inv_lu.isInvertible()) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "fit_six_position: M_inv is rank-deficient "
            "(input poses are degenerate — provide 6 orthogonal "
            "orientations spanning ±X, ±Y, ±Z body axes)"));
    }
    cal.M = M_inv_lu.inverse();

    // Compute residual RMS.
    VecXd residuals = A * theta - y;
    cal.residual_rms = std::sqrt(residuals.squaredNorm() /
                                  static_cast<Scalar>(n_eq));

    return cal;
}

std::array<Matrix3, 6> canonical_six_orientations() {
    // We define each pose by R_body_to_ned such that gravity (NED z=down)
    // appears along the indicated body axis when at rest.
    //
    // Pose 1: nose-up         → body +X aligned with NED -z (up)
    //                        → R rotates body +X to NED -z
    //   Body axes in NED:     X→up(=-D), Y→E, Z→N
    //   R_body_to_ned cols    = [body axes expressed in NED]
    //                         X_ned = (0, 0, -1)
    //                         Y_ned = (0, 1, 0)
    //                         Z_ned = (1, 0, 0)
    //
    // We provide 6 simple right-handed rotations that align ±X/±Y/±Z body
    // with ±D (NED). The exact convention doesn't matter for the fit, so
    // long as caller uses the same R for the corresponding measured pose.

    // All 6 orientations are valid right-handed rotations (det = +1).
    // For each pose, gravity in body frame g_body = R^T · [0,0,g]_NED
    // points along ±X, ±Y, or ±Z body axis.
    std::array<Matrix3, 6> R;

    // Pose 0: 90° rotation about Y → body X points down  →  gravity on body +X
    R[0] << 0, 0, -1,
            0, 1,  0,
            1, 0,  0;
    // Pose 1: -90° rotation about Y → body X points up   →  gravity on body -X
    R[1] << 0, 0,  1,
            0, 1,  0,
           -1, 0,  0;
    // Pose 2: 90° rotation about X → body Y points down  →  gravity on body +Y
    R[2] << 1, 0,  0,
            0, 0, -1,
            0, 1,  0;
    // Pose 3: -90° rotation about X → body Y points up   →  gravity on body -Y
    R[3] << 1,  0, 0,
            0,  0, 1,
            0, -1, 0;
    // Pose 4: 180° rotation about X → body Z points up   →  gravity on body -Z
    R[4] << 1,  0,  0,
            0, -1,  0,
            0,  0, -1;
    // Pose 5: identity (default upright)                 →  gravity on body +Z
    R[5] = Matrix3::Identity();

    return R;
}

}  // namespace jihad::calibration
