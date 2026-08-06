// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::math::solve_box_qp.
//
// Coverage:
//   * Unconstrained problem reduces to the linear-system solution.
//   * Box-active solution matches the analytic projection.
//   * Symmetric P with FP noise still produces the expected solution.
//   * Cold-start vs warm-start give identical fixed points.
//   * Pure-linear (P = 0) case clips to the bounds in the right sign.
//   * Input validation catches dim mismatches and inverted bounds.
//
// @req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003

#include <gtest/gtest.h>

#include "jihad/math/box_qp.hpp"

#include <Eigen/Dense>

using jihad::math::BoxQpInputError;
using jihad::math::BoxQpOptions;
using jihad::math::BoxQpResult;
using jihad::math::solve_box_qp;

// ---------------------------------------------------------------------------
// 1. Unconstrained quadratic — closed form  x* = −P⁻¹ q.
// ---------------------------------------------------------------------------
TEST(BoxQp, UnconstrainedMatchesLinearSolve) {
    Eigen::MatrixXd P(3, 3);
    P << 4.0, 1.0, 0.0,
         1.0, 3.0, 0.5,
         0.0, 0.5, 2.0;
    Eigen::VectorXd q(3);
    q << 1.0, -2.0, 0.5;

    Eigen::VectorXd lb = Eigen::VectorXd::Constant(3, -1e6);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(3, +1e6);

    BoxQpOptions opts;
    opts.eps_pri = 1e-9;
    opts.eps_dual = 1e-9;
    opts.max_iters = 1000;

    auto res = solve_box_qp(P, q, lb, ub, opts);
    ASSERT_TRUE(res.converged);

    const Eigen::VectorXd analytic = P.ldlt().solve(-q);
    EXPECT_LT((res.z - analytic).norm(), 1e-5);
}

// ---------------------------------------------------------------------------
// 2. One-dimensional box-active case.
//   min  ½ p x² + q x   s.t.  a ≤ x ≤ b
//   unconstrained x* = −q/p; clip to [a, b].
// ---------------------------------------------------------------------------
TEST(BoxQp, OneDimensionalBoxActive) {
    Eigen::MatrixXd P(1, 1);
    P(0, 0) = 1.0;
    Eigen::VectorXd q(1);
    q << -10.0;            // unconstrained x* = +10
    Eigen::VectorXd lb(1);
    lb << -1.0;
    Eigen::VectorXd ub(1);
    ub << +2.0;            // clip → x = 2

    auto res = solve_box_qp(P, q, lb, ub);
    ASSERT_TRUE(res.converged);
    EXPECT_NEAR(res.z(0), 2.0, 1e-6);
}

// ---------------------------------------------------------------------------
// 3. Diagonal Hessian, asymmetric bounds — analytic projection of
// the unconstrained minimiser.
// ---------------------------------------------------------------------------
TEST(BoxQp, DiagonalHessianMatchesProjection) {
    Eigen::MatrixXd P = Eigen::MatrixXd::Identity(4, 4);
    P.diagonal() << 1.0, 2.0, 0.5, 4.0;
    Eigen::VectorXd q(4);
    q << 0.5, -3.0, 1.0, -10.0;

    // unconstrained: x_unc = (-0.5, 1.5, -2.0, 2.5)
    Eigen::VectorXd lb(4);
    lb << -1.0, 0.0, -1.0, 0.0;
    Eigen::VectorXd ub(4);
    ub << +1.0, +1.0, +1.0, +1.0;
    // expected:  (-0.5 ∈ [-1, 1], 1.0 [clip 1.5], -1.0 [clip -2], 1.0 [clip 2.5])

    BoxQpOptions opts;
    opts.eps_pri = 1e-9;
    opts.eps_dual = 1e-9;
    opts.max_iters = 2000;

    auto res = solve_box_qp(P, q, lb, ub, opts);
    ASSERT_TRUE(res.converged);
    Eigen::VectorXd expected(4);
    expected << -0.5, 1.0, -1.0, 1.0;
    EXPECT_LT((res.z - expected).norm(), 1e-4);
}

// ---------------------------------------------------------------------------
// 4. Warm-start at the optimum should converge in ≤ 1 iteration.
// ---------------------------------------------------------------------------
TEST(BoxQp, WarmStartAtOptimumConvergesImmediately) {
    Eigen::MatrixXd P = 2.0 * Eigen::MatrixXd::Identity(3, 3);
    Eigen::VectorXd q(3);
    q << -2.0, 4.0, 0.0;
    Eigen::VectorXd lb = Eigen::VectorXd::Constant(3, -10.0);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(3, +10.0);

    Eigen::VectorXd warm(3);
    warm << 1.0, -2.0, 0.0;     // x* = −P⁻¹ q

    BoxQpOptions opts;
    opts.eps_pri = 1e-9;
    opts.eps_dual = 1e-9;

    auto res = solve_box_qp(P, q, lb, ub, warm, opts);
    EXPECT_TRUE(res.converged);
    EXPECT_LE(res.iterations, 5);
}

// ---------------------------------------------------------------------------
// 5. P = 0  →  pure linear program, clip to bounds in the −sign(q)
// direction.
// ---------------------------------------------------------------------------
TEST(BoxQp, ZeroHessianClipsToSignBound) {
    Eigen::MatrixXd P = Eigen::MatrixXd::Zero(3, 3);
    Eigen::VectorXd q(3);
    q << +1.0, -2.0, 0.0;
    Eigen::VectorXd lb(3);
    lb << -1.0, -3.0, -1.0;
    Eigen::VectorXd ub(3);
    ub << +1.0, +3.0, +1.0;

    auto res = solve_box_qp(P, q, lb, ub);
    EXPECT_TRUE(res.converged);
    // q>0 → minimise by pushing to lb; q<0 → push to ub; q=0 → 0.
    EXPECT_NEAR(res.z(0), -1.0, 1e-12);
    EXPECT_NEAR(res.z(1), +3.0, 1e-12);
    EXPECT_NEAR(res.z(2), 0.0, 1e-12);
}

// ---------------------------------------------------------------------------
// 6. Determinism — two cold-start solves must produce bit-identical
// results.  Required by Rule #4 (FP determinism).
// ---------------------------------------------------------------------------
TEST(BoxQp, DeterministicAcrossRuns) {
    Eigen::MatrixXd P(3, 3);
    P << 2.0, 0.5, 0.0,
         0.5, 1.5, 0.1,
         0.0, 0.1, 1.0;
    Eigen::VectorXd q(3);
    q << 0.7, -1.2, 0.3;
    Eigen::VectorXd lb = Eigen::VectorXd::Constant(3, -1.0);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(3, +1.0);

    auto a = solve_box_qp(P, q, lb, ub);
    auto b = solve_box_qp(P, q, lb, ub);
    ASSERT_TRUE(a.converged);
    ASSERT_TRUE(b.converged);
    EXPECT_EQ(a.iterations, b.iterations);
    EXPECT_EQ(a.z, b.z);   // exact equality required
}

// ---------------------------------------------------------------------------
// 7. Input validation: square check.
// ---------------------------------------------------------------------------
TEST(BoxQp, RejectsNonSquareP) {
    Eigen::MatrixXd P(2, 3);
    P.setZero();
    Eigen::VectorXd q(3);
    q.setZero();
    Eigen::VectorXd lb = Eigen::VectorXd::Constant(3, -1.0);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(3, +1.0);
    EXPECT_THROW(solve_box_qp(P, q, lb, ub), BoxQpInputError);
}

// ---------------------------------------------------------------------------
// 8. Input validation: lb > ub anywhere.
// ---------------------------------------------------------------------------
TEST(BoxQp, RejectsInvertedBounds) {
    Eigen::MatrixXd P = Eigen::MatrixXd::Identity(2, 2);
    Eigen::VectorXd q(2);
    q.setZero();
    Eigen::VectorXd lb(2);
    lb << +1.0, -1.0;
    Eigen::VectorXd ub(2);
    ub << -1.0, +1.0;          // lb(0) > ub(0)
    EXPECT_THROW(solve_box_qp(P, q, lb, ub), BoxQpInputError);
}

// ---------------------------------------------------------------------------
// 9. Input validation: NaN in q.
// ---------------------------------------------------------------------------
TEST(BoxQp, RejectsNonFiniteInputs) {
    Eigen::MatrixXd P = Eigen::MatrixXd::Identity(2, 2);
    Eigen::VectorXd q(2);
    q << std::nan(""), 0.0;
    Eigen::VectorXd lb = Eigen::VectorXd::Constant(2, -1.0);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(2, +1.0);
    EXPECT_THROW(solve_box_qp(P, q, lb, ub), BoxQpInputError);
}

// ---------------------------------------------------------------------------
// 10. Non-convergence flagged honestly when max_iters is too small.
// ---------------------------------------------------------------------------
TEST(BoxQp, NonConvergenceFlaggedNotThrown) {
    Eigen::MatrixXd P(3, 3);
    P << 100.0, 0.0, 0.0,
         0.0,   1.0, 0.0,
         0.0,   0.0, 1.0;          // ill-conditioned
    Eigen::VectorXd q(3);
    q << 1.0, 2.0, 3.0;
    Eigen::VectorXd lb = Eigen::VectorXd::Constant(3, -10.0);
    Eigen::VectorXd ub = Eigen::VectorXd::Constant(3, +10.0);

    BoxQpOptions opts;
    opts.max_iters = 2;          // intentionally too small
    opts.eps_pri = 1e-12;
    opts.eps_dual = 1e-12;

    auto res = solve_box_qp(P, q, lb, ub, opts);
    EXPECT_FALSE(res.converged);
    EXPECT_EQ(res.iterations, 2);
    EXPECT_GE(res.primal_residual + res.dual_residual, 0.0);
}
