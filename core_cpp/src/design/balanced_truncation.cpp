// SPDX-License-Identifier: Apache-2.0
//
// Implementation of Moore (1981) balanced truncation.  See header for
// the algorithm references.
//
// @req SR-DSN-BAL-001, SR-DSN-BAL-002, SR-DSN-BAL-003, SR-DSN-BAL-004
//
// CATEGORY: design_only

#include "jihad/design/balanced_truncation.hpp"

#include "jihad/math/lyap_eq.hpp"

#include <Eigen/Cholesky>
#include <Eigen/Dense>
#include <Eigen/SVD>

#include <algorithm>
#include <cmath>
#include <numeric>
#include <sstream>

namespace jihad::design {

ModelReductionResult balanced_truncate(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
    const Eigen::MatrixXd& C, int target_order,
    BalancedTruncationOptions options) {
    // ------------------------------------------------------------------
    // 0. Dimension validation.
    // ------------------------------------------------------------------
    const Eigen::Index n = A.rows();
    if (A.cols() != n) {
        throw BalancedTruncationError("balanced_truncate: A must be square");
    }
    if (B.rows() != n) {
        throw BalancedTruncationError(
            "balanced_truncate: B.rows() must equal A.rows()");
    }
    if (C.cols() != n) {
        throw BalancedTruncationError(
            "balanced_truncate: C.cols() must equal A.rows()");
    }
    if (target_order < 1 || target_order > n) {
        std::ostringstream oss;
        oss << "balanced_truncate: target_order " << target_order
            << " out of range [1, " << n << "]";
        throw BalancedTruncationError(oss.str());
    }

    // ------------------------------------------------------------------
    // 1. Gramians from continuous Lyapunov.
    //    A · P_c + P_c · Aᵀ + B · Bᵀ = 0
    //    Aᵀ · P_o + P_o · A + Cᵀ · C = 0
    // ------------------------------------------------------------------
    Eigen::MatrixXd P_c, P_o;
    try {
        P_c = jihad::math::solve_continuous_lyapunov(
            A, B * B.transpose(), options.stability_tol);
        P_o = jihad::math::solve_continuous_lyapunov(
            A.transpose(), C.transpose() * C, options.stability_tol);
    } catch (const jihad::math::LyapunovError& e) {
        throw BalancedTruncationError(
            std::string("balanced_truncate: gramian solve failed: ") +
            e.what());
    }

    // ------------------------------------------------------------------
    // 2. Square-root factors (NOT Cholesky):  P_c = L_c · L_cᵀ;
    //    P_o = L_o · L_oᵀ.  See header step 2.
    // ------------------------------------------------------------------
    auto psd_sqrt_factor = [](const Eigen::MatrixXd& P) -> Eigen::MatrixXd {
        // Symmetric eigendecomposition + clamp instead of LLT: a gramian
        // is theoretically PSD but numerically carries tiny negative
        // eigenvalues (~1e-15 round-off) that make a strict Cholesky
        // throw.  The factor L = V · √max(d,0) satisfies L · Lᵀ = P
        // (since L · Lᵀ = V · d · Vᵀ = P); it is NOT lower-triangular,
        // which is irrelevant for the SVD in step 3.
        Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> es(P);
        Eigen::VectorXd d = es.eigenvalues().cwiseMax(Scalar{0});
        return es.eigenvectors() * d.cwiseSqrt().asDiagonal();
    };
    const Eigen::MatrixXd L_c = psd_sqrt_factor(P_c);
    const Eigen::MatrixXd L_o = psd_sqrt_factor(P_o);

    // ------------------------------------------------------------------
    // 3. SVD of L_oᵀ · L_c = U · Σ · Vᵀ.
    //    Hankel singular values σ_i = Σ.diagonal()[i].
    // ------------------------------------------------------------------
    Eigen::JacobiSVD<Eigen::MatrixXd> svd(
        L_o.transpose() * L_c,
        Eigen::ComputeThinU | Eigen::ComputeThinV);
    const Eigen::VectorXd sigma = svd.singularValues();
    const Eigen::MatrixXd U = svd.matrixU();
    const Eigen::MatrixXd V = svd.matrixV();

    // Minimality check: smallest σ must exceed `min_hankel_sv`.
    if (sigma(sigma.size() - 1) < options.min_hankel_sv) {
        std::ostringstream oss;
        oss << "balanced_truncate: realization is not minimal — smallest "
               "Hankel singular value is "
            << sigma(sigma.size() - 1) << " < " << options.min_hankel_sv
            << "; extract a minimal realization first";
        throw BalancedTruncationError(oss.str());
    }

    // ------------------------------------------------------------------
    // 4. Balancing transformation:
    //      T     = L_c · V · Σ^(-½)
    //      T_inv = Σ^(-½) · Uᵀ · L_oᵀ
    // ------------------------------------------------------------------
    const Eigen::VectorXd sigma_sqrt_inv =
        sigma.cwiseSqrt().cwiseInverse();
    const Eigen::MatrixXd T =
        L_c * V * sigma_sqrt_inv.asDiagonal();
    const Eigen::MatrixXd T_inv =
        sigma_sqrt_inv.asDiagonal() * U.transpose() * L_o.transpose();

    // ------------------------------------------------------------------
    // 5. Truncate.
    // ------------------------------------------------------------------
    const int r = target_order;
    const Eigen::MatrixXd T_r     = T.leftCols(r);
    const Eigen::MatrixXd T_inv_r = T_inv.topRows(r);

    ModelReductionResult result;
    result.A_r = T_inv_r * A * T_r;
    result.B_r = T_inv_r * B;
    result.C_r = C * T_r;
    result.reduced_order = r;

    result.hankel_singular_values.reserve(static_cast<size_t>(sigma.size()));
    for (Eigen::Index i = 0; i < sigma.size(); ++i) {
        result.hankel_singular_values.push_back(sigma(i));
    }

    // 6. Glover (1984) error bound.
    Scalar tail = 0;
    for (Eigen::Index i = r; i < sigma.size(); ++i) {
        tail += sigma(i);
    }
    result.approximation_error_h_inf = Scalar{2} * tail;

    return result;
}

}  // namespace jihad::design
