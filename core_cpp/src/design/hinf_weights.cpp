// SPDX-License-Identifier: Apache-2.0
//
// Implementation of H∞ weight construction + frequency-grid H∞ norm.
//
// @req SR-DSN-HINF-001, SR-DSN-HINF-002, SR-DSN-HINF-003
//
// CATEGORY: design_only

#include "jihad/design/hinf_weights.hpp"

#include <Eigen/Dense>
#include <Eigen/SVD>

#include <cmath>
#include <complex>
#include <sstream>

namespace jihad::design {

StateSpaceLti make_first_order_weight(Scalar K_dc, Scalar K_inf,
                                          Scalar omega_c, WeightShape type) {
    if (!(omega_c > 0)) {
        throw HinfError("make_first_order_weight: omega_c must be > 0");
    }

    // Both shapes share the *same* state-space realisation:
    //
    //     H(s) = (K_inf · s + K_dc · ω_c) / (s + ω_c)
    //          = ω_c · (K_dc − K_inf) / (s + ω_c) + K_inf
    //
    //   H(0)  = K_dc                                 ✓
    //   H(∞)  = K_inf                                ✓
    //
    // The `WeightShape` enum is informational — it tells the caller
    // (and reviewer) the *intent* of the weight, but the realisation
    // is determined entirely by (K_dc, K_inf, ω_c).  Conventionally:
    //
    //   * Low-pass weight:   K_dc > K_inf  (W₁: performance).
    //   * High-pass weight:  K_inf > K_dc  (W₃: robustness).
    (void)type;

    StateSpaceLti s;
    s.A = (Eigen::Matrix<Scalar, 1, 1>() << -omega_c).finished();
    s.B = (Eigen::Matrix<Scalar, 1, 1>()
                << omega_c * (K_dc - K_inf)).finished();
    s.C = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    s.D = (Eigen::Matrix<Scalar, 1, 1>() << K_inf).finished();
    return s;
}

Eigen::MatrixXcd frequency_response(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       Scalar omega) {
    const Eigen::Index n = A.rows();
    if (A.cols() != n) {
        throw HinfError("frequency_response: A must be square");
    }
    if (B.rows() != n) {
        throw HinfError(
            "frequency_response: B.rows() must equal A.rows()");
    }
    if (C.cols() != n) {
        throw HinfError(
            "frequency_response: C.cols() must equal A.rows()");
    }
    if (D.rows() != C.rows() || D.cols() != B.cols()) {
        throw HinfError(
            "frequency_response: D must be C.rows() × B.cols()");
    }

    using cd = std::complex<Scalar>;
    const cd j_omega(0, omega);

    Eigen::MatrixXcd jwI_minus_A =
        Eigen::MatrixXcd::Zero(n, n);
    for (Eigen::Index i = 0; i < n; ++i) {
        for (Eigen::Index k = 0; k < n; ++k) {
            jwI_minus_A(i, k) = -cd(A(i, k), 0);
        }
        jwI_minus_A(i, i) += j_omega;
    }

    Eigen::FullPivLU<Eigen::MatrixXcd> lu(jwI_minus_A);
    if (!lu.isInvertible()) {
        std::ostringstream oss;
        oss << "frequency_response: (jω·I − A) singular at ω = " << omega;
        throw HinfError(oss.str());
    }
    const Eigen::MatrixXcd Bc = B.template cast<cd>();
    const Eigen::MatrixXcd Cc = C.template cast<cd>();
    const Eigen::MatrixXcd Dc = D.template cast<cd>();

    return Cc * lu.solve(Bc) + Dc;
}

HinfNormResult h_inf_norm(const Eigen::MatrixXd& A,
                              const Eigen::MatrixXd& B,
                              const Eigen::MatrixXd& C,
                              const Eigen::MatrixXd& D,
                              const Eigen::VectorXd& omega_grid) {
    if (omega_grid.size() == 0) {
        throw HinfError("h_inf_norm: omega_grid must be non-empty");
    }
    HinfNormResult r;
    r.peak = 0;
    r.peak_omega = omega_grid(0);

    for (Eigen::Index i = 0; i < omega_grid.size(); ++i) {
        const Scalar w = omega_grid(i);
        Eigen::MatrixXcd H = frequency_response(A, B, C, D, w);
        // σ̄(H) is the largest singular value of H.
        Eigen::JacobiSVD<Eigen::MatrixXcd> svd(H);
        const Scalar sigma_max = svd.singularValues()(0);
        if (sigma_max > r.peak) {
            r.peak = sigma_max;
            r.peak_omega = w;
        }
    }
    return r;
}

Eigen::VectorXd logspace(Scalar omega_min, Scalar omega_max, int n) {
    if (!(omega_min > 0) || !(omega_max > omega_min) || n < 2) {
        throw HinfError(
            "logspace: require 0 < omega_min < omega_max and n ≥ 2");
    }
    Eigen::VectorXd grid(n);
    const Scalar log_min = std::log10(omega_min);
    const Scalar log_max = std::log10(omega_max);
    for (int i = 0; i < n; ++i) {
        const Scalar t =
            static_cast<Scalar>(i) / static_cast<Scalar>(n - 1);
        grid(i) = std::pow(Scalar{10}, log_min + t * (log_max - log_min));
    }
    return grid;
}

}  // namespace jihad::design
