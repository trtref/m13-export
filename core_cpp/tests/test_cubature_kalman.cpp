// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for CubatureKalmanFilter (R3.5.2).
//
// @req SR-EST-CKF-001, SR-EST-CKF-002, SR-EST-CKF-003

#include <gtest/gtest.h>

#include "jihad/gnc/cubature_kalman.hpp"

#include <cmath>

using jihad::gnc::CkfConfig;
using jihad::gnc::CkfError;
using jihad::gnc::CubatureKalmanFilter;
using jihad::Scalar;

namespace {

CkfConfig make_2d_config() {
    CkfConfig c;
    c.n_x = 2;
    c.n_z = 1;
    c.x0 = Eigen::VectorXd::Zero(2);
    c.P0 = Eigen::MatrixXd::Identity(2, 2);
    return c;
}

}  // namespace

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(Ckf, RejectsBadDims) {
    CkfConfig c; c.n_x = 0;
    EXPECT_THROW(CubatureKalmanFilter{c}, CkfError);
    c.n_x = 2; c.n_z = 0;
    EXPECT_THROW(CubatureKalmanFilter{c}, CkfError);
}

TEST(Ckf, RejectsX0Mismatch) {
    CkfConfig c = make_2d_config();
    c.x0 = Eigen::VectorXd::Zero(3);
    EXPECT_THROW(CubatureKalmanFilter{c}, CkfError);
}

TEST(Ckf, RejectsP0WrongShape) {
    CkfConfig c = make_2d_config();
    c.P0 = Eigen::MatrixXd::Zero(3, 3);
    EXPECT_THROW(CubatureKalmanFilter{c}, CkfError);
}

// ---------------------------------------------------------------------------
// Cubature point count = 2n (no central point).
// ---------------------------------------------------------------------------
TEST(Ckf, CubaturePointCountIs2n) {
    CubatureKalmanFilter ckf(make_2d_config());
    EXPECT_EQ(ckf.cubature_point_count(), 4);  // 2*2
}

// ---------------------------------------------------------------------------
// Identity dynamics: predict preserves mean.
// ---------------------------------------------------------------------------
TEST(Ckf, IdentityPredictPreservesMean) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };
    ckf.predict(f, 0.01, Eigen::MatrixXd::Identity(2, 2) * 0.001);
    EXPECT_LT(ckf.state().norm(), 1e-9);
    EXPECT_GT(ckf.covariance().trace(), 2.0);
}

// ---------------------------------------------------------------------------
// Scalar measurement update pulls mean toward z.
// ---------------------------------------------------------------------------
TEST(Ckf, ScalarMeasurementPullsMean) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::VectorXd z(1); z(0) = 5.0;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.01;
    ckf.update(h, z, R);
    EXPECT_GT(ckf.state()(0), 4.0);
    EXPECT_LT(ckf.state()(0), 6.0);
}

// ---------------------------------------------------------------------------
// Covariance always symmetric.
// ---------------------------------------------------------------------------
TEST(Ckf, CovarianceRemainsSymmetric) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar dt) {
        Eigen::VectorXd y = x; y(1) += dt * x(0); return y;
    };
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(2, 2) * 0.001;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.1;
    for (int k = 0; k < 30; ++k) {
        ckf.predict(f, 0.01, Q);
        Eigen::VectorXd z(1); z(0) = std::sin(0.1 * k);
        ckf.update(h, z, R);
        const Scalar asym = (ckf.covariance() - ckf.covariance().transpose())
                                 .cwiseAbs().maxCoeff();
        EXPECT_LT(asym, 1e-9);
    }
}

// ---------------------------------------------------------------------------
// Reset returns to initial state.
// ---------------------------------------------------------------------------
TEST(Ckf, ResetReturnsToInitial) {
    CkfConfig c = make_2d_config();
    c.x0 = (Eigen::VectorXd(2) << 1.0, 2.0).finished();
    CubatureKalmanFilter ckf(c);
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x + Eigen::VectorXd::Ones(2); };
    ckf.predict(f, 0.01, Eigen::MatrixXd::Identity(2, 2) * 0.001);
    EXPECT_GT(ckf.state()(0), 1.5);
    ckf.reset();
    EXPECT_NEAR(ckf.state()(0), 1.0, 1e-12);
    EXPECT_NEAR(ckf.state()(1), 2.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Predict rejects mismatched Q.
// ---------------------------------------------------------------------------
TEST(Ckf, PredictRejectsBadQ) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };
    Eigen::MatrixXd bad_Q = Eigen::MatrixXd::Identity(3, 3);
    EXPECT_THROW(ckf.predict(f, 0.01, bad_Q), CkfError);
}

TEST(Ckf, UpdateRejectsBadZ) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) { Eigen::VectorXd y(1); y(0) = x(0); return y; };
    Eigen::VectorXd bad_z(2);
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1);
    EXPECT_THROW(ckf.update(h, bad_z, R), CkfError);
}

// ---------------------------------------------------------------------------
// Innovation norm reported.
// ---------------------------------------------------------------------------
TEST(Ckf, InnovationNormReported) {
    CubatureKalmanFilter ckf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::VectorXd z(1); z(0) = 10.0;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.1;
    ckf.update(h, z, R);
    EXPECT_GT(ckf.last_innovation_norm(), 5.0);
}

// ---------------------------------------------------------------------------
// Nonlinear measurement: h(x) = x[0]² — converges.
// ---------------------------------------------------------------------------
TEST(Ckf, NonlinearMeasurementConverges) {
    CkfConfig c = make_2d_config();
    c.x0(0) = 3.0;
    c.P0 = Eigen::MatrixXd::Identity(2, 2) * 4.0;
    CubatureKalmanFilter ckf(c);
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0) * x(0); return y;
    };
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };

    Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(2, 2) * 1e-4;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.01;
    Eigen::VectorXd z(1); z(0) = 25.0;
    for (int k = 0; k < 50; ++k) {
        ckf.predict(f, 0.01, Q);
        ckf.update(h, z, R);
    }
    EXPECT_NEAR(std::abs(ckf.state()(0)), 5.0, 0.5);
}

// ---------------------------------------------------------------------------
// 4D filter — point count = 8.
// ---------------------------------------------------------------------------
TEST(Ckf, FourDimensionalCount) {
    CkfConfig c;
    c.n_x = 4; c.n_z = 2;
    c.x0 = Eigen::VectorXd::Zero(4);
    c.P0 = Eigen::MatrixXd::Identity(4, 4);
    CubatureKalmanFilter ckf(c);
    EXPECT_EQ(ckf.cubature_point_count(), 8);   // 2*4
}
