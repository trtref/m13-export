// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for UnscentedKalmanFilter (R3.5.1).
//
// @req SR-EST-UKF-001, SR-EST-UKF-002, SR-EST-UKF-003

#include <gtest/gtest.h>

#include "jihad/gnc/unscented_kalman.hpp"

#include <cmath>

using jihad::gnc::UkfConfig;
using jihad::gnc::UkfError;
using jihad::gnc::UnscentedKalmanFilter;
using jihad::Scalar;

namespace {

UkfConfig make_2d_config() {
    UkfConfig c;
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
TEST(Ukf, RejectsBadDims) {
    UkfConfig c; c.n_x = 0;
    EXPECT_THROW(UnscentedKalmanFilter{c}, UkfError);
    c.n_x = 2; c.n_z = 0;
    EXPECT_THROW(UnscentedKalmanFilter{c}, UkfError);
}

TEST(Ukf, RejectsX0Mismatch) {
    UkfConfig c = make_2d_config();
    c.x0 = Eigen::VectorXd::Zero(3);   // wrong size
    EXPECT_THROW(UnscentedKalmanFilter{c}, UkfError);
}

TEST(Ukf, RejectsP0WrongShape) {
    UkfConfig c = make_2d_config();
    c.P0 = Eigen::MatrixXd::Zero(3, 3);
    EXPECT_THROW(UnscentedKalmanFilter{c}, UkfError);
}

TEST(Ukf, RejectsBadAlpha) {
    UkfConfig c = make_2d_config();
    c.alpha = 0;
    EXPECT_THROW(UnscentedKalmanFilter{c}, UkfError);
}

// ---------------------------------------------------------------------------
// Sigma-point weights sum to 1 (mean weights).
// ---------------------------------------------------------------------------
TEST(Ukf, MeanWeightsSumToOne) {
    UnscentedKalmanFilter ukf(make_2d_config());
    Scalar sum = 0;
    for (Eigen::Index i = 0; i < ukf.weights_mean().size(); ++i) {
        sum += ukf.weights_mean()(i);
    }
    // α=1e-3 makes individual weights ~1e6 in magnitude → catastrophic
    // cancellation limits achievable precision to ~1e-9.
    EXPECT_NEAR(sum, 1.0, 1e-8);
}

// ---------------------------------------------------------------------------
// Sigma-point count = 2n+1.
// ---------------------------------------------------------------------------
TEST(Ukf, SigmaPointCountIs2nPlus1) {
    UnscentedKalmanFilter ukf(make_2d_config());
    EXPECT_EQ(ukf.sigma_point_count(), 5);  // 2*2+1
}

// ---------------------------------------------------------------------------
// Linear identity dynamics: predict with f(x)=x preserves the mean.
// ---------------------------------------------------------------------------
TEST(Ukf, IdentityPredictPreservesMean) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };
    ukf.predict(f, 0.01, Eigen::MatrixXd::Identity(2, 2) * 0.001);
    // Mean stays at x0=zero (f is identity).
    EXPECT_LT(ukf.state().norm(), 1e-9);
    // Covariance grew by Q per tick.
    EXPECT_GT(ukf.covariance().trace(), 2.0);  // P0.trace()=2
}

// ---------------------------------------------------------------------------
// Linear measurement: h(x) = x[0].  Update should pull mean toward z.
// ---------------------------------------------------------------------------
TEST(Ukf, ScalarMeasurementPullsMean) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::VectorXd z(1); z(0) = 5.0;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.01;
    ukf.update(h, z, R);
    // x[0] should move toward 5 (Kalman gain ≈ 1).
    EXPECT_GT(ukf.state()(0), 4.0);
    EXPECT_LT(ukf.state()(0), 6.0);
}

// ---------------------------------------------------------------------------
// Covariance always symmetric PSD after update.
// ---------------------------------------------------------------------------
TEST(Ukf, CovarianceRemainsSymmetric) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar dt) {
        Eigen::VectorXd y = x; y(1) += dt * x(0);  // double-integrator-like
        return y;
    };
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(2, 2) * 0.001;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.1;
    for (int k = 0; k < 50; ++k) {
        ukf.predict(f, 0.01, Q);
        Eigen::VectorXd z(1); z(0) = std::sin(0.1 * k);
        ukf.update(h, z, R);
        // Symmetry check.
        const Scalar asym = (ukf.covariance() - ukf.covariance().transpose())
                                 .cwiseAbs().maxCoeff();
        EXPECT_LT(asym, 1e-9);
    }
}

// ---------------------------------------------------------------------------
// Reset returns to initial state.
// ---------------------------------------------------------------------------
TEST(Ukf, ResetReturnsToInitial) {
    UkfConfig c = make_2d_config();
    c.x0 = (Eigen::VectorXd(2) << 1.0, 2.0).finished();
    UnscentedKalmanFilter ukf(c);
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x + Eigen::VectorXd::Ones(2); };
    ukf.predict(f, 0.01, Eigen::MatrixXd::Identity(2, 2) * 0.001);
    EXPECT_GT(ukf.state()(0), 1.5);
    ukf.reset();
    EXPECT_NEAR(ukf.state()(0), 1.0, 1e-12);
    EXPECT_NEAR(ukf.state()(1), 2.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Predict rejects mismatched Q size.
// ---------------------------------------------------------------------------
TEST(Ukf, PredictRejectsBadQ) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };
    Eigen::MatrixXd bad_Q = Eigen::MatrixXd::Identity(3, 3);
    EXPECT_THROW(ukf.predict(f, 0.01, bad_Q), UkfError);
}

TEST(Ukf, UpdateRejectsBadZ) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) { Eigen::VectorXd y(1); y(0) = x(0); return y; };
    Eigen::VectorXd bad_z(2); bad_z.setZero();
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1);
    EXPECT_THROW(ukf.update(h, bad_z, R), UkfError);
}

// ---------------------------------------------------------------------------
// Innovation norm exposed and updates after each measurement.
// ---------------------------------------------------------------------------
TEST(Ukf, InnovationNormReported) {
    UnscentedKalmanFilter ukf(make_2d_config());
    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0); return y;
    };
    Eigen::VectorXd z(1); z(0) = 10.0;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.1;
    ukf.update(h, z, R);
    EXPECT_GT(ukf.last_innovation_norm(), 5.0);
}

// ---------------------------------------------------------------------------
// Nonlinear measurement: h(x) = x[0]² (squared).  UKF should still
// converge to the right answer through enough updates.
// ---------------------------------------------------------------------------
TEST(Ukf, NonlinearMeasurementConverges) {
    UkfConfig c = make_2d_config();
    c.x0(0) = 3.0;            // initial guess
    c.x0(1) = 0;
    c.P0 = Eigen::MatrixXd::Identity(2, 2) * 4.0;   // large uncertainty
    UnscentedKalmanFilter ukf(c);

    auto h = [](const Eigen::VectorXd& x) {
        Eigen::VectorXd y(1); y(0) = x(0) * x(0); return y;
    };
    auto f = [](const Eigen::VectorXd& x, Scalar) { return x; };

    Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(2, 2) * 1e-4;
    Eigen::MatrixXd R = Eigen::MatrixXd::Identity(1, 1) * 0.01;
    Eigen::VectorXd z(1);

    // True state has x[0] = 5.0; z = x[0]² = 25.
    z(0) = 25.0;
    for (int k = 0; k < 50; ++k) {
        ukf.predict(f, 0.01, Q);
        ukf.update(h, z, R);
    }
    // |x[0]| should converge near 5.
    EXPECT_NEAR(std::abs(ukf.state()(0)), 5.0, 0.5);
}

// ---------------------------------------------------------------------------
// 4D state — ensure scaling works for higher dim.
// ---------------------------------------------------------------------------
TEST(Ukf, FourDimensionalConfig) {
    UkfConfig c;
    c.n_x = 4;
    c.n_z = 2;
    c.x0 = Eigen::VectorXd::Zero(4);
    c.P0 = Eigen::MatrixXd::Identity(4, 4);
    UnscentedKalmanFilter ukf(c);
    EXPECT_EQ(ukf.sigma_point_count(), 9);  // 2*4+1
    auto f = [](const Eigen::VectorXd& x, Scalar dt) {
        Eigen::VectorXd y = x;
        y(0) += dt * x(2);    // pos += dt·vel
        y(1) += dt * x(3);
        return y;
    };
    Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(4, 4) * 1e-3;
    EXPECT_NO_THROW(ukf.predict(f, 0.01, Q));
}
