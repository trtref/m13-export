// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for Doyle-Stein LTR (Stevens.G2).
//
// @req SR-DSN-LTR-001, SR-DSN-LTR-002, SR-DSN-LTR-003

#include <gtest/gtest.h>

#include "jihad/design/ltr_recovery.hpp"

#include <Eigen/Core>
#include <Eigen/Eigenvalues>

#include <cmath>

using jihad::design::design_lqg_ltr;
using jihad::design::LtrDesignError;
using jihad::design::LtrResult;
using jihad::design::LtrSpec;
using jihad::Scalar;

namespace {

LtrSpec make_double_integrator(Scalar rho) {
    // Discrete-time double integrator (sampled at dt = 0.01 s).
    LtrSpec spec;
    spec.A = (Eigen::Matrix2d() << 1.0, 0.01, 0.0, 1.0).finished();
    spec.B = (Eigen::Matrix<Scalar, 2, 1>() << 5e-5, 0.01).finished();
    spec.C = (Eigen::Matrix<Scalar, 1, 2>() << 1.0, 0.0).finished();
    spec.Q_lqr = Eigen::Matrix2d::Identity();
    spec.R_lqr = Eigen::Matrix<Scalar, 1, 1>::Identity();
    spec.Q_w   = 0.01 * Eigen::Matrix2d::Identity();
    spec.R_v   = 0.01 * Eigen::Matrix<Scalar, 1, 1>::Identity();
    spec.rho   = rho;
    return spec;
}

}  // namespace

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, RejectsNonSquareA) {
    LtrSpec spec = make_double_integrator(1.0);
    spec.A = Eigen::MatrixXd(2, 3);  spec.A.setZero();
    EXPECT_THROW(design_lqg_ltr(spec), LtrDesignError);
}

TEST(LtrRecovery, RejectsBDimensionMismatch) {
    LtrSpec spec = make_double_integrator(1.0);
    spec.B = Eigen::MatrixXd(3, 1);  spec.B.setZero();
    EXPECT_THROW(design_lqg_ltr(spec), LtrDesignError);
}

TEST(LtrRecovery, RejectsNegativeRho) {
    LtrSpec spec = make_double_integrator(-1.0);
    EXPECT_THROW(design_lqg_ltr(spec), LtrDesignError);
}

TEST(LtrRecovery, RejectsQLqrShapeMismatch) {
    LtrSpec spec = make_double_integrator(1.0);
    spec.Q_lqr = Eigen::MatrixXd(3, 3);  spec.Q_lqr.setIdentity();
    EXPECT_THROW(design_lqg_ltr(spec), LtrDesignError);
}

// ---------------------------------------------------------------------------
// Basic correctness — design completes, gains have right shapes.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, ProducesGainsOfCorrectShape) {
    auto res = design_lqg_ltr(make_double_integrator(1.0));
    EXPECT_EQ(res.K.rows(), 1);
    EXPECT_EQ(res.K.cols(), 2);
    EXPECT_EQ(res.L.rows(), 2);
    EXPECT_EQ(res.L.cols(), 1);
    EXPECT_EQ(res.P.rows(), 2);
    EXPECT_EQ(res.P.cols(), 2);
    EXPECT_EQ(res.M.rows(), 2);
    EXPECT_EQ(res.M.cols(), 2);
    EXPECT_EQ(res.Q_w_aug.rows(), 2);
}

// ---------------------------------------------------------------------------
// Augmentation: Q_w_aug = Q_w + ρ · B · Bᵀ exactly.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, QWAugMatchesFormula) {
    const Scalar rho = 250.0;
    auto spec = make_double_integrator(rho);
    auto res = design_lqg_ltr(spec);

    const Eigen::MatrixXd expected =
        spec.Q_w + rho * spec.B * spec.B.transpose();
    EXPECT_LT((res.Q_w_aug - expected).cwiseAbs().maxCoeff(), 1e-12);
}

// ---------------------------------------------------------------------------
// LTR convergence: as ρ grows, the filter Riccati solution `M` grows
// (more weight on uncertainty in the control direction), which is the
// mechanism by which the LQG loop transfer recovers the LQR's.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, FilterRiccatiGrowsWithRho) {
    auto res_low  = design_lqg_ltr(make_double_integrator(1.0));
    auto res_high = design_lqg_ltr(make_double_integrator(1000.0));
    // M_high should dominate M_low in the Loewner order — easiest check
    // is that its trace is larger.
    EXPECT_GT(res_high.M.trace(), res_low.M.trace());
}

// ---------------------------------------------------------------------------
// LQR gain is independent of ρ — recovery only changes the filter.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, LqrGainIsRhoInvariant) {
    auto res_low  = design_lqg_ltr(make_double_integrator(1.0));
    auto res_high = design_lqg_ltr(make_double_integrator(1000.0));
    EXPECT_LT((res_high.K - res_low.K).cwiseAbs().maxCoeff(), 1e-9);
}

// ---------------------------------------------------------------------------
// Closed-loop A − B·K stable — basic sanity.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, ClosedLoopIsStable) {
    auto res = design_lqg_ltr(make_double_integrator(10.0));
    auto spec = make_double_integrator(10.0);
    const Eigen::MatrixXd A_cl = spec.A - spec.B * res.K;
    Eigen::EigenSolver<Eigen::MatrixXd> es(A_cl);
    for (int i = 0; i < es.eigenvalues().size(); ++i) {
        EXPECT_LT(std::abs(es.eigenvalues()(i)), 1.0)
            << "closed-loop eigenvalue outside unit disc: "
            << es.eigenvalues()(i);
    }
}

// ---------------------------------------------------------------------------
// Filter convergence: A − L·C·A stable (innovations decay).
//
// This is the *prediction* form: the closed loop in the predictor is
// (A − A·L·C) with eigenvalues inside the unit disc.
// ---------------------------------------------------------------------------
TEST(LtrRecovery, ObserverErrorDynamicsStable) {
    auto res = design_lqg_ltr(make_double_integrator(10.0));
    auto spec = make_double_integrator(10.0);
    const Eigen::MatrixXd A_obs =
        spec.A * (Eigen::Matrix2d::Identity() - res.L * spec.C);
    Eigen::EigenSolver<Eigen::MatrixXd> es(A_obs);
    for (int i = 0; i < es.eigenvalues().size(); ++i) {
        EXPECT_LT(std::abs(es.eigenvalues()(i)), 1.0)
            << "observer eigenvalue outside unit disc: "
            << es.eigenvalues()(i);
    }
}
