// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for Moore-Laub balanced truncation (Stevens.G10) and the
// supporting continuous Lyapunov solver.
//
// @req SR-MAT-LYAP-001, SR-MAT-LYAP-002
// @req SR-DSN-BAL-001, SR-DSN-BAL-002, SR-DSN-BAL-003, SR-DSN-BAL-004

#include <gtest/gtest.h>

#include "jihad/design/balanced_truncation.hpp"
#include "jihad/math/lyap_eq.hpp"

#include <Eigen/Core>
#include <Eigen/Eigenvalues>
#include <Eigen/Cholesky>
#include <Eigen/LU>   // .fullPivLu() — explicit, not via common/types.hpp (Rule #15)
#include <Eigen/SVD>  // .jacobiSvd() — explicit, not via common/types.hpp (Rule #15)

#include <algorithm>
#include <cmath>
#include <limits>

using jihad::design::balanced_truncate;
using jihad::design::BalancedTruncationError;
using jihad::design::BalancedTruncationOptions;
using jihad::design::ModelReductionResult;
using jihad::math::LyapunovError;
using jihad::math::solve_continuous_lyapunov;
using jihad::Scalar;

namespace {

// Compute H∞ norm of (A, B, C, 0) by sampling along jω axis (sufficient
// for a posteriori error checks).  Uses a coarse grid + linear interp.
Scalar h_inf_sample(const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
                     const Eigen::MatrixXd& C, int n_freq = 200) {
    const Eigen::Index n = A.rows();
    Scalar peak = 0;
    for (int k = 0; k < n_freq; ++k) {
        const Scalar w = std::pow(10.0, -3.0 + 6.0 * k / (n_freq - 1));
        std::complex<Scalar> jw(0, w);
        Eigen::MatrixXcd jwI_minus_A =
            jw * Eigen::MatrixXcd::Identity(n, n) - A.cast<std::complex<Scalar>>();
        Eigen::MatrixXcd G =
            C.cast<std::complex<Scalar>>() *
            jwI_minus_A.fullPivLu().solve(B.cast<std::complex<Scalar>>());
        const Scalar mag =
            G.jacobiSvd().singularValues()(0);
        if (mag > peak) peak = mag;
    }
    return peak;
}

}  // namespace

// ---------------------------------------------------------------------------
// Lyapunov solver — coverage.
// ---------------------------------------------------------------------------
TEST(LyapunovSolver, RejectsNonSquareA) {
    Eigen::MatrixXd A(2, 3); A.setZero();
    Eigen::MatrixXd Q(2, 2); Q.setZero();
    EXPECT_THROW(solve_continuous_lyapunov(A, Q), LyapunovError);
}

TEST(LyapunovSolver, RejectsUnstableA) {
    Eigen::Matrix2d A; A << 0, 1, 0, 0;        // double integrator (unstable)
    Eigen::Matrix2d Q = Eigen::Matrix2d::Identity();
    EXPECT_THROW(solve_continuous_lyapunov(A, Q), LyapunovError);
}

TEST(LyapunovSolver, ScalarKnownAnswer) {
    // For 1×1 case: a·x + x·a + q = 0 ⇒ x = -q / (2·a).
    Eigen::MatrixXd A(1, 1); A << -2.0;
    Eigen::MatrixXd Q(1, 1); Q << 4.0;
    const auto X = solve_continuous_lyapunov(A, Q);
    EXPECT_NEAR(X(0, 0), 1.0, 1e-12);          // x = -4 / (2·-2) = 1
}

TEST(LyapunovSolver, TwoByTwoVerifiesResidual) {
    // Stable A; residual ‖A·X + X·Aᵀ + Q‖ must be tiny.
    Eigen::Matrix2d A; A << -1.0, 2.0, 0.0, -3.0;
    Eigen::Matrix2d Q = Eigen::Matrix2d::Identity();
    const Eigen::Matrix2d X = solve_continuous_lyapunov(A, Q);

    const Eigen::Matrix2d residual = A * X + X * A.transpose() + Q;
    EXPECT_LT(residual.cwiseAbs().maxCoeff(), 1e-10);
}

TEST(LyapunovSolver, ResultIsSymmetric) {
    Eigen::Matrix2d A; A << -1.0, 2.0, -0.5, -3.0;
    Eigen::Matrix2d Q = Eigen::Matrix2d::Identity();
    const Eigen::Matrix2d X = solve_continuous_lyapunov(A, Q);
    EXPECT_LT((X - X.transpose()).cwiseAbs().maxCoeff(), 1e-12);
}

// ---------------------------------------------------------------------------
// Balanced truncation — input validation.
// ---------------------------------------------------------------------------
TEST(BalancedTruncation, RejectsNonSquareA) {
    Eigen::MatrixXd A(2, 3); A.setZero();
    Eigen::MatrixXd B(2, 1); B.setZero();
    Eigen::MatrixXd C(1, 3); C.setZero();
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

TEST(BalancedTruncation, RejectsTargetOrderOutOfRange) {
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 0), BalancedTruncationError);
    EXPECT_THROW(balanced_truncate(A, B, C, 3), BalancedTruncationError);
}

TEST(BalancedTruncation, RejectsUnstableA) {
    Eigen::Matrix2d A; A << 0, 1, 0, 0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 0, 1;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1, 0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

// ---------------------------------------------------------------------------
// Identity reduction (target_order = n) recovers the same I/O behaviour.
//
// We pick a diagonal stable A with B = [1; 1] and C = [1, 1], which is
// trivially minimal (controllable + observable) — this avoids the
// `min_hankel_sv` floor while staying analytically tractable.
// ---------------------------------------------------------------------------
TEST(BalancedTruncation, FullOrderPreservesIO) {
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;

    auto res = balanced_truncate(A, B, C, /*r=*/2);
    EXPECT_EQ(res.reduced_order, 2);
    EXPECT_EQ(res.A_r.rows(), 2);
    EXPECT_EQ(res.A_r.cols(), 2);
    EXPECT_NEAR(res.approximation_error_h_inf, 0.0, 1e-9);

    // Hankel SVs are sorted descending, all > 0 for this minimal system.
    ASSERT_EQ(res.hankel_singular_values.size(), 2u);
    EXPECT_GE(res.hankel_singular_values[0],
              res.hankel_singular_values[1]);
    EXPECT_GT(res.hankel_singular_values[1], 0.0);

    // Closed-loop transfer: H∞ norm should be preserved exactly.
    const Scalar peak_orig = h_inf_sample(A, B, C);
    const Scalar peak_red  = h_inf_sample(res.A_r, res.B_r, res.C_r);
    EXPECT_LT(std::abs(peak_orig - peak_red), 1e-6);
}

// ---------------------------------------------------------------------------
// Fast/slow mode — drop the slowest mode and verify Glover bound holds.
//
// Plant: two decoupled poles at -10 (fast) and -1 (slow), both visible
// from input and output but with very different DC gains.  Reducing to
// r=1 should pick up the higher-Hankel-SV mode.
// ---------------------------------------------------------------------------
TEST(BalancedTruncation, FastSlowReductionGloverBoundHolds) {
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -10.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;

    auto res = balanced_truncate(A, B, C, /*r=*/1);
    EXPECT_EQ(res.reduced_order, 1);
    EXPECT_EQ(res.A_r.rows(), 1);
    EXPECT_GT(res.approximation_error_h_inf, 0.0);

    const Scalar h_inf_err =
        h_inf_sample(A - Eigen::MatrixXd::Zero(2, 2),
                      B, C);  // dummy — recomputed below
    // Build error system numerically — original minus reduced.
    // ‖G − G_r‖_∞ should be ≤ approximation_error_h_inf.
    auto sample_err = [&](Scalar w) {
        std::complex<Scalar> jw(0, w);
        Eigen::Matrix<std::complex<Scalar>, 2, 2> M_orig =
            jw * Eigen::Matrix<std::complex<Scalar>, 2, 2>::Identity()
            - A.cast<std::complex<Scalar>>();
        std::complex<Scalar> g_orig =
            (C.cast<std::complex<Scalar>>() *
              M_orig.fullPivLu().solve(B.cast<std::complex<Scalar>>()))(0, 0);

        Eigen::MatrixXcd M_red =
            jw * Eigen::MatrixXcd::Identity(res.A_r.rows(), res.A_r.rows())
            - res.A_r.cast<std::complex<Scalar>>();
        std::complex<Scalar> g_red =
            (res.C_r.cast<std::complex<Scalar>>() *
              M_red.fullPivLu().solve(res.B_r.cast<std::complex<Scalar>>()))(0, 0);
        return std::abs(g_orig - g_red);
    };

    Scalar peak_err = 0;
    for (int k = 0; k < 200; ++k) {
        const Scalar w = std::pow(10.0, -3.0 + 6.0 * k / 199);
        peak_err = std::max(peak_err, sample_err(w));
    }
    EXPECT_LE(peak_err, res.approximation_error_h_inf + 1e-6)
        << "Glover bound violated: actual=" << peak_err
        << ", bound=" << res.approximation_error_h_inf;

    (void)h_inf_err;
}

// ---------------------------------------------------------------------------
// Hankel singular values are sorted descending.
// ---------------------------------------------------------------------------
TEST(BalancedTruncation, HankelSvsSortedDescending) {
    Eigen::Matrix3d A;
    A << -1, 0.5, 0.0,
          0.0, -2, 0.5,
          0.0,  0,   -5;
    Eigen::Matrix<Scalar, 3, 1> B; B << 1, 1, 1;
    Eigen::Matrix<Scalar, 1, 3> C; C << 1, 0.5, 0.25;
    auto res = balanced_truncate(A, B, C, 2);
    ASSERT_GE(res.hankel_singular_values.size(), 3u);
    for (size_t i = 1; i < res.hankel_singular_values.size(); ++i) {
        EXPECT_GE(res.hankel_singular_values[i - 1],
                  res.hankel_singular_values[i] - 1e-12);
    }
}

// ---------------------------------------------------------------------------
// Adversarial input hardening (Rule #12).
//
// Non-finite entries in A, B or C must be rejected loudly (Rule #13) and
// must never silently propagate into the gramian solve, the σ^(-½)
// division, or the returned state-space.  NaN/Inf reach the solver via the
// `solve_continuous_lyapunov` allFinite() guard (SR-MAT-LYAP-002), which is
// re-thrown as `BalancedTruncationError` (SR-DSN-BAL-004).
// ---------------------------------------------------------------------------
TEST(BalancedTruncationAdversarial, RejectsNanInA) {
    const Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
    Eigen::Matrix2d A; A << -1.0, kNaN, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

TEST(BalancedTruncationAdversarial, RejectsInfInA) {
    const Scalar kInf = std::numeric_limits<Scalar>::infinity();
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -kInf;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

TEST(BalancedTruncationAdversarial, RejectsInfInB) {
    // Inf in B poisons Q = B·Bᵀ → caught by the gramian solve.
    const Scalar kInf = std::numeric_limits<Scalar>::infinity();
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << kInf, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

TEST(BalancedTruncationAdversarial, RejectsNanInC) {
    // NaN in C poisons Cᵀ·C → caught by the observability gramian solve.
    const Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 1.0, 1.0;
    Eigen::Matrix<Scalar, 1, 2> C; C << kNaN, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

// A degenerate (zero) B drives both gramians toward rank deficiency: the
// smallest Hankel σ collapses below `min_hankel_sv`, which must be rejected
// as a non-minimal realisation rather than producing an Inf from σ^(-½).
TEST(BalancedTruncationAdversarial, RejectsNonMinimalFromZeroB) {
    Eigen::Matrix2d A; A << -1.0, 0.0, 0.0, -2.0;
    Eigen::Matrix<Scalar, 2, 1> B; B << 0.0, 0.0;  // uncontrollable
    Eigen::Matrix<Scalar, 1, 2> C; C << 1.0, 1.0;
    EXPECT_THROW(balanced_truncate(A, B, C, 1), BalancedTruncationError);
}

// Post-condition: a successful reduction never returns non-finite entries
// (proves the σ^(-½) division stayed bounded behind the minimality gate).
TEST(BalancedTruncationAdversarial, SuccessfulResultIsAllFinite) {
    Eigen::Matrix3d A;
    A << -1, 0.5, 0.0,
          0.0, -2, 0.5,
          0.0,  0,   -5;
    Eigen::Matrix<Scalar, 3, 1> B; B << 1, 1, 1;
    Eigen::Matrix<Scalar, 1, 3> C; C << 1, 0.5, 0.25;
    auto res = balanced_truncate(A, B, C, 2);
    EXPECT_TRUE(res.A_r.allFinite());
    EXPECT_TRUE(res.B_r.allFinite());
    EXPECT_TRUE(res.C_r.allFinite());
    EXPECT_TRUE(std::isfinite(res.approximation_error_h_inf));
    for (Scalar s : res.hankel_singular_values) {
        EXPECT_TRUE(std::isfinite(s));
    }
}
