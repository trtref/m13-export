// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::math::solve_dare.
//
// Coverage:
//   * Scalar 1×1 closed-form (sanity).
//   * Double integrator vs SciPy reference (4-decimal agreement —
//     SciPy uses Schur, we use fixed-point, so structural identity
//     is what we verify, not bit-exactness).
//   * Symmetry + PSD of the returned P.
//   * Closed-loop spectral radius < 1 (stability of A − BK).
//   * Input validation (non-square / non-symmetric / negative R).
//   * Non-stabilisable pair surfaces as DareConvergenceError.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-002, SR-CTL-LQR-003

#include <gtest/gtest.h>

#include "jihad/math/dare.hpp"

#include <Eigen/Eigenvalues>

#include <cmath>
#include <complex>

#include "scalar_baseline_csv.hpp"

using jihad::math::DareConvergenceError;
using jihad::math::DareInputError;
using jihad::math::DareOptions;
using jihad::math::DareResult;
using jihad::math::DareStatus;
using jihad::math::solve_dare;
using jihad::math::try_solve_dare;
using jihad::Scalar;

namespace {

Eigen::MatrixXd kI(int n) { return Eigen::MatrixXd::Identity(n, n); }

Scalar spectral_radius(const Eigen::MatrixXd& M) {
    Eigen::EigenSolver<Eigen::MatrixXd> es(M);
    Scalar r = 0;
    for (int i = 0; i < es.eigenvalues().size(); ++i) {
        r = std::max(r, std::abs(es.eigenvalues()(i)));
    }
    return r;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Scalar SISO problem with closed-form answer.
// ---------------------------------------------------------------------------
// For x_{k+1} = a x + b u, Q = q, R = r, the DARE simplifies to a
// quadratic in P (cf. Bertsekas 4.4):
//      P = q + a² P − a² P b² P / (r + b² P).
// With a = 1, b = 1, q = 1, r = 1 the analytic solution is
//      P = (1 + √5) / 2  (golden ratio · (1+√5))   → ~1.6180339887
//      K = P / (r + P)                              → ~0.6180339887
TEST(Dare, ScalarClosedForm) {
    Eigen::MatrixXd a(1, 1); a << 1.0;
    Eigen::MatrixXd b(1, 1); b << 1.0;
    Eigen::MatrixXd q(1, 1); q << 1.0;
    Eigen::MatrixXd r(1, 1); r << 1.0;

    auto res = solve_dare(a, b, q, r);
    ASSERT_TRUE(res.converged);

    const Scalar phi = (1.0 + std::sqrt(5.0)) / 2.0;
    EXPECT_NEAR(res.P(0, 0), phi, 1e-8);
    EXPECT_NEAR(res.K(0, 0), phi / (1.0 + phi), 1e-8);
}

// ---------------------------------------------------------------------------
// 2. Double integrator — discrete-time, dt = 0.1 s.
// ---------------------------------------------------------------------------
// SciPy reference (computed offline with scipy.linalg.solve_discrete_are
// for dt=0.1, Q=diag(10,1), R=[[0.1]]):
//   K_ref ≈ [[7.61295797, 4.58493499]]
//   ρ(A − BK) ≈ 0.7613
//
// We accept 1e-3 absolute on K because the SciPy method (Schur) and
// ours (fixed-point) take different stable trajectories to the same
// fixed point.
TEST(Dare, DoubleIntegratorAgainstSciPyReference) {
    const Scalar dt = 0.1;
    Eigen::MatrixXd A(2, 2);  A <<  1.0, dt,
                                    0.0, 1.0;
    Eigen::MatrixXd B(2, 1);  B <<  0.5 * dt * dt,
                                    dt;
    Eigen::MatrixXd Q(2, 2);  Q << 10.0, 0.0,
                                    0.0, 1.0;
    Eigen::MatrixXd R(1, 1);  R <<  0.1;

    DareOptions opts;
    opts.max_iterations = 20000;  // double-integrator converges slow
    opts.tolerance = 1e-12;
    auto res = solve_dare(A, B, Q, R, opts);

    ASSERT_TRUE(res.converged) << "DARE did not converge in "
                                << opts.max_iterations << " iterations";

    EXPECT_NEAR(res.K(0, 0), 7.61295797, 1e-3);
    EXPECT_NEAR(res.K(0, 1), 4.58493499, 1e-3);

    // Closed-loop spectral radius ≈ 0.7613 — the DARE is what makes
    // the marginally-stable double-integrator strictly Schur.
    Eigen::MatrixXd Acl = A - B * res.K;
    EXPECT_LT(spectral_radius(Acl), 1.0 - 1e-3);
}

// ---------------------------------------------------------------------------
// 2b. Frozen continuous-time LQR baseline reached through the shipped DARE.
//
// Bryson-Ho's Q=I, R=1 continuous double integrator has K=[1,sqrt(3)] and
// poles -sqrt(3)/2 +/- 0.5i. The production design chain is discrete, so this
// test samples the plant at dt=0.01, scales the running cost by dt, solves with
// the repository DARE, and maps the closed-loop z poles back through log(z)/dt.
// The DARE gain converges to the CARE fixture as dt -> 0; at 10 ms it is within
// 1%, well inside the fixture's declared 5% tolerance.
// ---------------------------------------------------------------------------
TEST(Dare, DoubleIntegratorConvergesToFrozenCareBaseline) {
    const auto baseline = jihad::test::load_scalar_baseline(
        "lqr_controller/lqr_double_integrator.csv");
    const auto value = [&](const char* metric) {
        return jihad::test::require_baseline_metric(baseline, metric).value;
    };

    constexpr Scalar dt = 0.01;
    Eigen::MatrixXd A(2, 2);
    A << 1.0, dt,
         0.0, 1.0;
    Eigen::MatrixXd B(2, 1);
    B << 0.5 * dt * dt,
         dt;
    Eigen::MatrixXd Q = dt * Eigen::MatrixXd::Identity(2, 2);
    Eigen::MatrixXd R(1, 1);
    R << dt;

    DareOptions opts;
    opts.max_iterations = 100000;
    opts.tolerance = 1e-13;
    const auto result = solve_dare(A, B, Q, R, opts);
    ASSERT_TRUE(result.converged);

    EXPECT_NEAR(result.K(0, 0), value("K_0"), 0.05 * std::abs(value("K_0")));
    EXPECT_NEAR(result.K(0, 1), value("K_1"), 0.05 * std::abs(value("K_1")));

    const Eigen::MatrixXd closed_loop = A - B * result.K;
    const Eigen::EigenSolver<Eigen::MatrixXd> eig(closed_loop);
    ASSERT_EQ(eig.info(), Eigen::Success);
    ASSERT_EQ(eig.eigenvalues().size(), 2);
    const std::complex<Scalar> s0 = std::log(eig.eigenvalues()(0)) / dt;
    EXPECT_NEAR(s0.real(), value("closed_loop_pole_real"), 0.01);
    EXPECT_NEAR(std::abs(s0.imag()), value("closed_loop_pole_imag_abs"), 0.01);
}

// ---------------------------------------------------------------------------
// 3. Returned P is symmetric and positive semi-definite.
// ---------------------------------------------------------------------------
TEST(Dare, SolutionIsSymmetricPsd) {
    Eigen::MatrixXd A(3, 3);  A << 1.0, 0.1, 0.0,
                                    0.0, 1.0, 0.1,
                                    0.0, 0.0, 1.0;
    Eigen::MatrixXd B(3, 1);  B <<  0.0, 0.0, 0.1;
    Eigen::MatrixXd Q = 2.0 * kI(3);
    Eigen::MatrixXd R(1, 1);  R <<  0.5;

    auto res = solve_dare(A, B, Q, R);
    ASSERT_TRUE(res.converged);

    // Symmetry — the solver folds (P+P^T)/2 each step, so this is a
    // tight check.
    EXPECT_TRUE(res.P.isApprox(res.P.transpose(), 1e-10));

    // PSD via SelfAdjoint eigen-decomposition.
    Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> es(res.P);
    ASSERT_EQ(es.info(), Eigen::Success);
    EXPECT_GT(es.eigenvalues().minCoeff(), -1e-9);
}

// ---------------------------------------------------------------------------
// 4. Closed-loop A − BK is Schur (every eigenvalue inside unit disk).
// ---------------------------------------------------------------------------
TEST(Dare, ClosedLoopIsSchur) {
    // Marginally stable A; LQR must move every pole strictly inside |z|=1.
    Eigen::MatrixXd A(2, 2);  A << 1.0, 0.5,
                                    0.0, 1.0;
    Eigen::MatrixXd B(2, 1);  B <<  0.0, 1.0;
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R(1, 1);  R <<  1.0;

    auto res = solve_dare(A, B, Q, R);
    ASSERT_TRUE(res.converged);

    Eigen::MatrixXd Acl = A - B * res.K;
    EXPECT_LT(spectral_radius(Acl), 1.0 - 1e-6);
}

// ---------------------------------------------------------------------------
// 5. Input validation.
// ---------------------------------------------------------------------------
TEST(Dare, RejectsNonSquareA) {
    Eigen::MatrixXd A(2, 3);  A.setZero();
    Eigen::MatrixXd B(2, 1);  B <<  0, 1;
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = kI(1);
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsBRowMismatch) {
    Eigen::MatrixXd A = kI(2);
    Eigen::MatrixXd B(3, 1);  B.setZero();
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = kI(1);
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsAsymmetricR) {
    Eigen::MatrixXd A = kI(2);
    Eigen::MatrixXd B(2, 2); B << 0,1, 1,0;
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R(2, 2); R << 1, 1, 0, 1;  // not symmetric
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsIndefiniteR) {
    Eigen::MatrixXd A = kI(2);
    Eigen::MatrixXd B(2, 2); B << 1,0, 0,1;
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = -kI(2);  // negative definite
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsIndefiniteQBeforeIteration) {
    const Eigen::MatrixXd A = 0.5 * kI(2);
    const Eigen::MatrixXd B = kI(2);
    const Eigen::MatrixXd Q = -kI(2);
    const Eigen::MatrixXd R = kI(2);

    DareResult out;
    const DareStatus status = try_solve_dare(A, B, Q, R, {}, &out);
    EXPECT_EQ(status, DareStatus::QNotPositiveSemidefinite);
    EXPECT_FALSE(out.converged);
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsExtremelyIllConditionedR) {
    const Eigen::MatrixXd A = 0.5 * kI(2);
    const Eigen::MatrixXd B = kI(2);
    const Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = Eigen::MatrixXd::Zero(2, 2);
    R(0, 0) = 1.0;
    R(1, 1) = 1.0e-300;  // cond_2(R) ≈ 1e300

    DareResult out;
    EXPECT_EQ(try_solve_dare(A, B, Q, R, {}, &out),
              DareStatus::RIllConditioned);
    EXPECT_FALSE(out.converged);
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

TEST(Dare, RejectsNonFiniteInputs) {
    Eigen::MatrixXd A = kI(2);
    A(0, 0) = std::nan("");
    Eigen::MatrixXd B(2, 1); B << 0, 1;
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = kI(1);
    EXPECT_THROW(solve_dare(A, B, Q, R), DareInputError);
}

// ---------------------------------------------------------------------------
// 6. Non-stabilisable pair (uncontrollable unstable mode).
// ---------------------------------------------------------------------------
TEST(Dare, NonStabilisablePairFailsConvergence) {
    // x1 mode unstable AND uncontrollable (B has zero in row 0).
    Eigen::MatrixXd A(2, 2);  A << 2.0, 0.0,
                                    0.0, 0.5;  // first eigenvalue = 2 (unstable)
    Eigen::MatrixXd B(2, 1);  B << 0.0, 1.0;   // can't reach x1
    Eigen::MatrixXd Q = kI(2);
    Eigen::MatrixXd R = kI(1);

    DareOptions opts;
    opts.max_iterations = 200;  // keep test fast
    EXPECT_THROW(solve_dare(A, B, Q, R, opts), DareConvergenceError);
}

TEST(Dare, UncontrollablePoleAtOnePointOneNeverReportsSuccess) {
    Eigen::MatrixXd A(2, 2);
    A << 1.1, 0.0,
         0.0, 0.5;
    Eigen::MatrixXd B(2, 1);
    B << 0.0, 1.0;
    const Eigen::MatrixXd Q = kI(2);
    const Eigen::MatrixXd R = kI(1);

    DareResult sentinel;
    sentinel.P = 7.0 * kI(1);
    sentinel.K = 9.0 * kI(1);
    sentinel.iterations = 123;
    sentinel.residual_norm = 456.0;
    sentinel.converged = true;

    const DareStatus status = try_solve_dare(A, B, Q, R, {}, &sentinel);
    EXPECT_EQ(status, DareStatus::PairNotStabilisable);
    // Failure must not publish a partial candidate over the caller's state.
    EXPECT_DOUBLE_EQ(sentinel.P(0, 0), 7.0);
    EXPECT_DOUBLE_EQ(sentinel.K(0, 0), 9.0);
    EXPECT_EQ(sentinel.iterations, 123);
    EXPECT_DOUBLE_EQ(sentinel.residual_norm, 456.0);
    EXPECT_TRUE(sentinel.converged);
}

TEST(Dare, UndetectableUnstableModeNeverReportsSuccess) {
    Eigen::MatrixXd A(1, 1);
    A << 1.1;
    Eigen::MatrixXd B(1, 1);
    B << 1.0;  // controllable, so stabilisability alone is insufficient
    const Eigen::MatrixXd Q = Eigen::MatrixXd::Zero(1, 1);
    const Eigen::MatrixXd R = kI(1);

    DareResult out;
    EXPECT_EQ(try_solve_dare(A, B, Q, R, {}, &out),
              DareStatus::PairNotDetectable);
    EXPECT_FALSE(out.converged);
}

TEST(Dare, SymplecticPencilNearUnitCircleIsRejected) {
    Eigen::MatrixXd A(1, 1);
    A << 1.0;
    Eigen::MatrixXd B(1, 1);
    B << 1.0;
    Eigen::MatrixXd Q(1, 1);
    Q << 1.0e-20;
    const Eigen::MatrixXd R = kI(1);

    DareResult out;
    EXPECT_EQ(try_solve_dare(A, B, Q, R, {}, &out),
              DareStatus::SymplecticPencilNearUnitCircle);
    EXPECT_FALSE(out.converged);
}

TEST(Dare, ReportedResidualIsTheRiccatiEquationResidual) {
    Eigen::MatrixXd A(2, 2);
    A << 1.0, 0.1,
         0.0, 1.0;
    Eigen::MatrixXd B(2, 1);
    B << 0.005, 0.1;
    Eigen::MatrixXd Q(2, 2);
    Q << 10.0, 0.0,
         0.0, 1.0;
    Eigen::MatrixXd R(1, 1);
    R << 0.1;

    const DareResult result = solve_dare(A, B, Q, R);
    const Eigen::MatrixXd residual =
        A.transpose() * result.P * A -
        (A.transpose() * result.P * B) * result.K + Q - result.P;
    EXPECT_NEAR(result.residual_norm, residual.norm(), 1.0e-14);
    EXPECT_LT(spectral_radius(A - B * result.K), 1.0);
}
