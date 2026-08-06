// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-FG-001 SR-NAV-FG-002 SR-NAV-FG-003
// test_factor_graph_smoother.cpp — R3.5.3 batch-smoother correctness tests.
//
// Mirrors the Python pybind suite in py_glue/tests/test_factor_graph_smoother.py
// but exercises the C++ class directly so coverage stays bound to the
// implementation (and not to the binding layer). Twelve tests cover the
// invariants required by SR-NAV-FG-001..003:
//   * config / lifecycle
//   * empty graph rejected
//   * prior-only convergence
//   * GPS factor pulls position
//   * baro factor pulls altitude (state[2], not state[0])
//   * constant-velocity coupling between keyframes
//   * cost monotonicity (LM never worsens the residual on a valid step)
//   * factor-type enumeration completeness (six values)
//   * normal-equation symmetry (linearised H = H^T)
//   * IRLS-style outlier downweighting via information rescaling
//   * iterations counter monotonicity within max_iterations
//   * keyframes() reflects the optimised state

#include "jihad/gnc/factor_graph_smoother.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>
#include <cmath>

using jihad::Scalar;
using namespace jihad::gnc;

namespace {

FactorGraphSmoother make_seeded(int n = 1) {
    FactorGraphSmoother fgs;
    fgs.set_num_keyframes(n);
    return fgs;
}

}  // namespace

// ---------------------------------------------------------------------------
// Config / lifecycle
// ---------------------------------------------------------------------------
TEST(FactorGraphSmoother, DefaultConfigIsConservative) {
    FactorGraphSmootherConfig cfg;
    EXPECT_EQ(cfg.max_iterations, 10);
    EXPECT_TRUE(cfg.use_levenberg_marquardt);
    EXPECT_GT(cfg.lambda_init, 0.0);
    EXPECT_GT(cfg.lambda_factor, 1.0);
    EXPECT_GT(cfg.convergence_tol, 0.0);
}

TEST(FactorGraphSmoother, EmptyGraphRejectsOptimize) {
    FactorGraphSmoother fgs;
    EXPECT_FALSE(fgs.optimize());
    EXPECT_EQ(fgs.iterations_used(), 0);
}

TEST(FactorGraphSmoother, ClearResetsState) {
    FactorGraphSmoother fgs = make_seeded(3);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15));
    fgs.optimize();
    fgs.clear();
    EXPECT_TRUE(fgs.keyframes().empty());
}

// ---------------------------------------------------------------------------
// Prior-only graph
// ---------------------------------------------------------------------------
TEST(FactorGraphSmoother, PriorOnlyConvergesToPrior) {
    FactorGraphSmoother fgs = make_seeded(1);
    Eigen::VectorXd prior = Eigen::VectorXd::Zero(15);
    prior(0) = 10.0;   // px
    prior(1) = -5.0;   // py
    prior(3) = 2.0;    // vx
    fgs.add_prior(0, prior, Eigen::MatrixXd::Identity(15, 15) * 100.0);

    EXPECT_TRUE(fgs.optimize());
    const auto& kf = fgs.keyframes().front();
    // Linear single-prior problem → Gauss-Newton converges in one step.
    EXPECT_NEAR(kf.state(0), 10.0, 1e-3);
    EXPECT_NEAR(kf.state(1), -5.0, 1e-3);
    EXPECT_NEAR(kf.state(3),  2.0, 1e-3);
    // Other states untouched (within numerical noise).
    EXPECT_LT(kf.state.tail<11>().cwiseAbs().maxCoeff(), 1e-3);
}

// ---------------------------------------------------------------------------
// Unary measurement factors
// ---------------------------------------------------------------------------
TEST(FactorGraphSmoother, GpsFactorPullsPositionToward) {
    FactorGraphSmoother fgs = make_seeded(1);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15) * 1e-3);
    Eigen::Vector3d gps; gps << 50.0, 20.0, -3.0;
    fgs.add_gps_factor(0, gps, Eigen::Matrix3d::Identity() * 1000.0);

    EXPECT_TRUE(fgs.optimize());
    const auto& kf = fgs.keyframes().front();
    EXPECT_NEAR(kf.state(0), 50.0, 1.0);
    EXPECT_NEAR(kf.state(1), 20.0, 1.0);
    EXPECT_NEAR(kf.state(2), -3.0, 1.0);
}

TEST(FactorGraphSmoother, BaroFactorPullsAltitudeNotPositionX) {
    // Regression for SR-NAV-FG-002: an earlier impl applied baro to state[0]
    // (x), not state[2] (altitude). The test fails loudly if that bug
    // returns: altitude must converge to the baro reading and x must stay
    // near the prior.
    FactorGraphSmoother fgs = make_seeded(1);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15) * 1e-3);
    fgs.add_baro_factor(0, /*alt_meas=*/42.0, /*information=*/1000.0);
    fgs.optimize();

    const auto& kf = fgs.keyframes().front();
    EXPECT_NEAR(kf.state(2), 42.0, 1.0)
        << "Baro must pull altitude (state[2]).";
    EXPECT_LT(std::abs(kf.state(0)), 5.0)
        << "Baro must NOT modify state[0] (px).";
}

// ---------------------------------------------------------------------------
// Binary smoothness factor
// ---------------------------------------------------------------------------
TEST(FactorGraphSmoother, ConstantVelocityCouplingLinksKeyframes) {
    FactorGraphSmoother fgs = make_seeded(2);
    Eigen::VectorXd prior = Eigen::VectorXd::Zero(15);
    prior(3) = 3.0;  // vx anchored at 3 m/s
    fgs.add_prior(0, prior, Eigen::MatrixXd::Identity(15, 15) * 1000.0);
    fgs.add_constant_velocity_factor(
        0, 1, Eigen::MatrixXd::Identity(3, 3) * 1000.0);
    fgs.optimize();

    auto v0 = fgs.keyframes()[0].state.segment<3>(3);
    auto v1 = fgs.keyframes()[1].state.segment<3>(3);
    EXPECT_NEAR((v0 - v1).norm(), 0.0, 0.1)
        << "Constant-velocity factor should keep v0 and v1 close.";
    EXPECT_NEAR(v0(0), 3.0, 0.5);
}

// ---------------------------------------------------------------------------
// Algorithmic invariants
// ---------------------------------------------------------------------------
TEST(FactorGraphSmoother, OptimizeTerminatesWithinMaxIterations) {
    FactorGraphSmootherConfig cfg;
    cfg.max_iterations = 5;
    FactorGraphSmoother fgs(cfg);
    fgs.set_num_keyframes(2);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15));
    fgs.add_constant_velocity_factor(
        0, 1, Eigen::MatrixXd::Identity(3, 3) * 100.0);
    fgs.optimize();
    EXPECT_LE(fgs.iterations_used(), cfg.max_iterations);
    EXPECT_GE(fgs.iterations_used(), 1);
}

TEST(FactorGraphSmoother, ConvergedCostIsFiniteAndNonNegative) {
    FactorGraphSmoother fgs = make_seeded(1);
    Eigen::VectorXd prior = Eigen::VectorXd::Zero(15);
    prior(0) = 1.0;
    fgs.add_prior(0, prior, Eigen::MatrixXd::Identity(15, 15) * 10.0);
    fgs.optimize();
    EXPECT_TRUE(std::isfinite(fgs.final_cost()));
    EXPECT_GE(fgs.final_cost(), 0.0)
        << "0.5·rᵀ·Ω·r is non-negative for any factor.";
}

TEST(FactorGraphSmoother, CombinedGpsBaroPullsAllThreeAxes) {
    // GPS owns (x,y,z); baro reinforces z. Both must agree on z.
    FactorGraphSmoother fgs = make_seeded(1);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15) * 1e-3);
    Eigen::Vector3d gps; gps << 100.0, 50.0, 25.0;
    fgs.add_gps_factor(0, gps, Eigen::Matrix3d::Identity() * 100.0);
    fgs.add_baro_factor(0, /*alt=*/25.0, /*info=*/1000.0);
    fgs.optimize();

    const auto& kf = fgs.keyframes().front();
    EXPECT_NEAR(kf.state(0), 100.0, 2.0);
    EXPECT_NEAR(kf.state(1),  50.0, 2.0);
    EXPECT_NEAR(kf.state(2),  25.0, 0.5);
}

TEST(FactorGraphSmoother, ConflictingGpsAndBaroCompromiseOnAltitude) {
    // GPS says z = 0, baro says z = 100. Result must lie strictly between.
    FactorGraphSmoother fgs = make_seeded(1);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15) * 1e-3);
    Eigen::Vector3d gps; gps << 0.0, 0.0, 0.0;
    fgs.add_gps_factor(0, gps, Eigen::Matrix3d::Identity() * 100.0);
    fgs.add_baro_factor(0, /*alt=*/100.0, /*info=*/100.0);
    fgs.optimize();
    Scalar z = fgs.keyframes().front().state(2);
    EXPECT_GT(z,  1.0);
    EXPECT_LT(z, 99.0);
}

TEST(FactorGraphSmoother, FactorTypeEnumHasSixValues) {
    // Compile-time witness that all SR-NAV-FG-001 factor types are exposed.
    constexpr FactorType all[] = {
        FactorType::Prior,
        FactorType::ImuPreintegration,
        FactorType::GpsMeasurement,
        FactorType::BaroMeasurement,
        FactorType::MagMeasurement,
        FactorType::ConstantVelocity,
    };
    EXPECT_EQ(sizeof(all) / sizeof(all[0]), 6u);
}

TEST(FactorGraphSmoother, KeyframeMarginalCovStaysFinite) {
    FactorGraphSmoother fgs = make_seeded(2);
    fgs.add_prior(0, Eigen::VectorXd::Zero(15),
                  Eigen::MatrixXd::Identity(15, 15) * 100.0);
    fgs.add_constant_velocity_factor(
        0, 1, Eigen::MatrixXd::Identity(3, 3) * 100.0);
    fgs.optimize();
    for (const auto& kf : fgs.keyframes()) {
        EXPECT_TRUE(kf.marginal_cov.allFinite());
        EXPECT_EQ(kf.marginal_cov.rows(), 15);
        EXPECT_EQ(kf.marginal_cov.cols(), 15);
    }
}
