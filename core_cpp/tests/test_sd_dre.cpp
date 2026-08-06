// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::math::sd_dre (fixed-size SD-DARE kernel).
//
// Coverage:
//   * Parity: sd_dre_solve<6,3> matches the dynamic try_solve_dare on the
//     SAME LTI (A,B,Q,R) — the fixed-size and dynamic-size surfaces converge
//     to the same P/K (Rule #23).
//   * Kleinman warm-start converges in FEWER iterations when seeded with a
//     near-solution P than a cold Q seed (the property Path B relies on).
//   * A warm-start capped at a small max_iter returns IterationCapExceeded
//     (not converged) but still bounds the iteration count (Rule #26).
//   * Non-stabilisable pair (zero B) never converges within the cap.
//   * Adversarial: null output, non-finite input, R not positive-definite
//     each return the specific DareStatus and leave *out untouched.
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-004

#include <gtest/gtest.h>

#include "jihad/math/dare.hpp"
#include "jihad/math/sd_dre.hpp"

#include <cmath>
#include <limits>

using jihad::Scalar;
using jihad::math::DareOptions;
using jihad::math::DareResult;
using jihad::math::DareStatus;
using jihad::math::kleinman_refine;
using jihad::math::sd_dre_solve;
using jihad::math::SdDreSolution;
using jihad::math::try_solve_dare;

namespace {

// A well-posed 6-state attitude/rate LTI (double-integrator-like) that both
// solvers can handle: A = [[I, dt·I],[0, I]], B = [[0],[dt·I]].
struct Lti6x3 {
    Eigen::Matrix<Scalar, 6, 6> A = Eigen::Matrix<Scalar, 6, 6>::Identity();
    Eigen::Matrix<Scalar, 6, 3> B = Eigen::Matrix<Scalar, 6, 3>::Zero();
    Eigen::Matrix<Scalar, 6, 6> Q = Eigen::Matrix<Scalar, 6, 6>::Identity();
    Eigen::Matrix<Scalar, 3, 3> R = Eigen::Matrix<Scalar, 3, 3>::Identity();
    explicit Lti6x3(Scalar dt = Scalar{0.01}) {
        A.block<3, 3>(0, 3) = dt * Eigen::Matrix3d::Identity();
        B.block<3, 3>(3, 0) = dt * Eigen::Matrix3d::Identity();
        Q(0, 0) = Q(1, 1) = Q(2, 2) = Scalar{2.0};
        R *= Scalar{0.1};
    }
};

}  // namespace

// ---------------------------------------------------------------------------
// Parity with the dynamic-size kernel.
// ---------------------------------------------------------------------------
TEST(SdDre, MatchesDynamicDareOnLti) {
    const Lti6x3 m;
    DareOptions opts;  // defaults (max 5000, tol 1e-10)

    // Fixed-size kernel, cold seed = Q.
    SdDreSolution<6, 3> sol;
    auto st_fixed = sd_dre_solve<6, 3>(m.A, m.B, m.Q, m.R, m.Q, opts, &sol);
    ASSERT_EQ(st_fixed, DareStatus::Ok);
    ASSERT_TRUE(sol.converged);

    // Dynamic-size reference.
    DareResult ref;
    auto st_dyn = try_solve_dare(Eigen::MatrixXd(m.A), Eigen::MatrixXd(m.B),
                                 Eigen::MatrixXd(m.Q), Eigen::MatrixXd(m.R),
                                 opts, &ref);
    ASSERT_EQ(st_dyn, DareStatus::Ok);

    // P and K must agree to solver tolerance (both use the identical
    // fixed-point recursion + regulariser).
    EXPECT_LT((sol.P - ref.P).norm(), 1e-6);
    EXPECT_LT((sol.K - ref.K).norm(), 1e-6);
}

// ---------------------------------------------------------------------------
// Warm-start converges faster than a cold seed.
// ---------------------------------------------------------------------------
TEST(SdDre, WarmStartConvergesFaster) {
    const Lti6x3 m;
    DareOptions opts;

    // Cold solve from Q → record its converged P + iteration count.
    SdDreSolution<6, 3> cold;
    auto st_cold = sd_dre_solve<6, 3>(m.A, m.B, m.Q, m.R, m.Q, opts, &cold);
    ASSERT_EQ(st_cold, DareStatus::Ok);
    ASSERT_TRUE(cold.converged);

    // Warm-start seeded with the (already converged) P should converge in far
    // fewer iterations than the cold solve did.
    SdDreSolution<6, 3> warm;
    auto st_warm = kleinman_refine<6, 3>(m.A, m.B, m.Q, m.R, cold.P, 50,
                                         opts.tolerance, opts.regulariser_eps,
                                         &warm);
    ASSERT_EQ(st_warm, DareStatus::Ok);
    ASSERT_TRUE(warm.converged);
    EXPECT_LE(warm.iterations, cold.iterations);
    EXPECT_LE(warm.iterations, 3);  // seeded at the fixed point → ~1 step
    EXPECT_LT((warm.P - cold.P).norm(), 1e-8);
}

// ---------------------------------------------------------------------------
// A tiny cap returns IterationCapExceeded (bounded, Rule #26).
// ---------------------------------------------------------------------------
TEST(SdDre, TinyCapReportsNotConverged) {
    const Lti6x3 m;
    DareOptions opts;

    SdDreSolution<6, 3> sol;
    // Cold seed + cap of 2 iterations → cannot converge from Q, must report
    // IterationCapExceeded AND stop at exactly the cap.
    const DareStatus st = kleinman_refine<6, 3>(
        m.A, m.B, m.Q, m.R, m.Q, 2, opts.tolerance, opts.regulariser_eps,
        &sol);
    EXPECT_EQ(st, DareStatus::IterationCapExceeded);
    EXPECT_FALSE(sol.converged);
    EXPECT_LE(sol.iterations, 2);
    // The partial P must still be finite so the caller can carry it forward.
    EXPECT_TRUE(sol.P.allFinite());
}

// ---------------------------------------------------------------------------
// Non-stabilisable pair (B = 0) never converges within the cap.
// ---------------------------------------------------------------------------
TEST(SdDre, NonStabilisablePairFailsToConverge) {
    Lti6x3 m;
    m.B.setZero();  // no control authority → (A,B) not stabilisable
    // Make A genuinely non-contracting so P grows without bound.
    m.A(3, 3) = m.A(4, 4) = m.A(5, 5) = Scalar{1.05};
    DareOptions opts;
    opts.max_iterations = 200;

    SdDreSolution<6, 3> sol;
    const DareStatus st = sd_dre_solve<6, 3>(m.A, m.B, m.Q, m.R, m.Q,
                                             opts, &sol);
    // With B=0 the Riccati update reduces to P = AᵀPA + Q which diverges for
    // |A|>1 → never within tolerance. Either the cap or a non-finite residual
    // surfaces; both are non-Ok.
    EXPECT_NE(st, DareStatus::Ok);
    EXPECT_FALSE(sol.converged);
}

// ---------------------------------------------------------------------------
// Adversarial input handling (Rule #12).
// ---------------------------------------------------------------------------
TEST(SdDre, NullOutputRejected) {
    const Lti6x3 m;
    DareOptions opts;
    const auto st = sd_dre_solve<6, 3>(m.A, m.B, m.Q, m.R, m.Q, opts,
                                       nullptr);
    EXPECT_EQ(st, DareStatus::NullOutput);
}

TEST(SdDre, NonFiniteInputRejected) {
    Lti6x3 m;
    m.A(0, 0) = std::numeric_limits<Scalar>::quiet_NaN();
    DareOptions opts;
    SdDreSolution<6, 3> sol;
    const SdDreSolution<6, 3> untouched = sol;
    const auto st = sd_dre_solve<6, 3>(m.A, m.B, m.Q, m.R, m.Q, opts, &sol);
    EXPECT_EQ(st, DareStatus::NonFiniteInputs);
    // *out left untouched on the failure path.
    EXPECT_EQ(sol.iterations, untouched.iterations);
    EXPECT_TRUE((sol.P - untouched.P).isZero());
}

TEST(SdDre, RNotPositiveDefiniteRejected) {
    const Lti6x3 m;
    Eigen::Matrix<Scalar, 3, 3> R_bad = Eigen::Matrix<Scalar, 3, 3>::Zero();
    R_bad(0, 0) = -1.0;  // negative diagonal → not PD
    DareOptions opts;
    SdDreSolution<6, 3> sol;
    const auto st = sd_dre_solve<6, 3>(m.A, m.B, m.Q, R_bad, m.Q, opts,
                                       &sol);
    EXPECT_EQ(st, DareStatus::RNotPositiveDefinite);
}
