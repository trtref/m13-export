// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the continuous-time symmetric matrix-equation
// solver declared in `jihad/math/lyap_eq.hpp`.
//
// @req SR-MAT-LYAP-001, SR-MAT-LYAP-002
//
// CATEGORY: flight_optional

#include "jihad/math/lyap_eq.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <Eigen/Dense>
#include <Eigen/Eigenvalues>

#include <sstream>

namespace jihad::math {

Eigen::MatrixXd solve_continuous_lyapunov(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& Q,
    Scalar stability_tol) {
    const Eigen::Index n = A.rows();
    if (A.cols() != n) {
        JIHAD_THROW_OR_TRAP(LyapunovError(
            "solve_continuous_lyapunov: A must be square"));
    }
    if (Q.rows() != n || Q.cols() != n) {
        JIHAD_THROW_OR_TRAP(LyapunovError(
            "solve_continuous_lyapunov: Q must have the same shape as A"));
    }
    if (!A.allFinite() || !Q.allFinite()) {
        JIHAD_THROW_OR_TRAP(LyapunovError(
            "solve_continuous_lyapunov: A and Q must be finite"));
    }

    // ------------------------------------------------------------------
    // Stability check — all eigenvalues must have Re < -stability_tol.
    // ------------------------------------------------------------------
    Eigen::EigenSolver<Eigen::MatrixXd> es(A);
    for (Eigen::Index i = 0; i < n; ++i) {
        const Scalar re = es.eigenvalues()(i).real();
        if (!(re < -stability_tol)) {
            std::ostringstream oss;
            oss << "solve_continuous_lyapunov: A is not stable "
                   "(eigenvalue "
                << es.eigenvalues()(i)
                << " has Re ≥ -" << stability_tol << ")";
            JIHAD_THROW_OR_TRAP(LyapunovError(oss.str()));
        }
    }

    // ------------------------------------------------------------------
    // Kronecker-vec form: M · vec(X) = -vec(Q).
    // ------------------------------------------------------------------
    const Eigen::Index n2 = n * n;
    Eigen::MatrixXd M = Eigen::MatrixXd::Zero(n2, n2);

    // I_n ⊗ A — places A on the diagonal blocks.
    for (Eigen::Index k = 0; k < n; ++k) {
        M.block(k * n, k * n, n, n) += A;
    }
    // A ⊗ I_n — block (i, j) is a_ij * I_n.
    for (Eigen::Index i = 0; i < n; ++i) {
        for (Eigen::Index j = 0; j < n; ++j) {
            for (Eigen::Index k = 0; k < n; ++k) {
                M(i * n + k, j * n + k) += A(i, j);
            }
        }
    }

    // vec(Q) is column-major flattening of Q.
    Eigen::VectorXd q_vec(n2);
    for (Eigen::Index j = 0; j < n; ++j) {
        for (Eigen::Index i = 0; i < n; ++i) {
            q_vec(j * n + i) = Q(i, j);
        }
    }

    // Solve M · vec(X) = -vec(Q) via partial-pivot LU.
    Eigen::PartialPivLU<Eigen::MatrixXd> lu(M);
    if (lu.matrixLU().diagonal().cwiseAbs().minCoeff() == Scalar{0}) {
        JIHAD_THROW_OR_TRAP(LyapunovError(
            "solve_continuous_lyapunov: Kronecker matrix is singular "
            "(λ_i + λ_j = 0 for some pair of eigenvalues)"));
    }
    Eigen::VectorXd x_vec = lu.solve(-q_vec);

    // Reshape into (n × n) and symmetrise.
    Eigen::MatrixXd X(n, n);
    for (Eigen::Index j = 0; j < n; ++j) {
        for (Eigen::Index i = 0; i < n; ++i) {
            X(i, j) = x_vec(j * n + i);
        }
    }
    X = Scalar{0.5} * (X + X.transpose());
    return X;
}

}  // namespace jihad::math
