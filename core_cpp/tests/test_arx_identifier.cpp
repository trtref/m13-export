// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for `fit_arx` (Stevens.G9 — ARX least-squares).
//
// @req SR-DSN-SYSID-001, SR-DSN-SYSID-002, SR-DSN-SYSID-003

#include <gtest/gtest.h>

#include "jihad/design/arx_identifier.hpp"

#include <cmath>
#include <limits>
#include <random>

using jihad::design::ArxFitError;
using jihad::design::ArxResult;
using jihad::design::ArxSpec;
using jihad::design::fit_arx;
using jihad::design::predict_arx;
using jihad::Scalar;

namespace {

// Generate (u, y) from a known ARX model:
//   y[k] = -a₁·y[k-1] − a₂·y[k-2] + b₁·u[k-1] + ε[k]
struct GroundTruth {
    Scalar a1, a2, b1;
    int delay = 1;
};

std::pair<Eigen::VectorXd, Eigen::VectorXd> make_data(
    const GroundTruth& gt, int N, Scalar noise_std, unsigned seed) {
    Eigen::VectorXd u(N), y(N);
    std::mt19937 rng(seed);
    std::normal_distribution<Scalar> u_dist(0, 1);
    std::normal_distribution<Scalar> n_dist(0, noise_std);
    y.setZero();
    for (int k = 0; k < N; ++k) {
        u(k) = u_dist(rng);
    }
    for (int k = 2; k < N; ++k) {
        y(k) = -gt.a1 * y(k-1) - gt.a2 * y(k-2)
                + gt.b1 * u(k - gt.delay) + n_dist(rng);
    }
    return {u, y};
}

}  // namespace

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(Arx, RejectsBadOrders) {
    Eigen::VectorXd u(20), y(20);
    u.setZero(); y.setZero();
    ArxSpec s; s.n_a = 0;
    EXPECT_THROW(fit_arx(u, y, s), ArxFitError);
    s.n_a = 2; s.n_b = -1;
    EXPECT_THROW(fit_arx(u, y, s), ArxFitError);
    s.n_b = 1; s.delay = -1;
    EXPECT_THROW(fit_arx(u, y, s), ArxFitError);
}

TEST(Arx, RejectsSizeMismatch) {
    Eigen::VectorXd u(10), y(11);
    u.setZero(); y.setZero();
    EXPECT_THROW(fit_arx(u, y, ArxSpec{}), ArxFitError);
}

TEST(Arx, RejectsTooFewSamples) {
    Eigen::VectorXd u(2), y(2);
    u.setZero(); y.setZero();
    ArxSpec s; s.n_a = 2; s.n_b = 1;
    EXPECT_THROW(fit_arx(u, y, s), ArxFitError);
}

// Non-finite input (NaN / Inf) must be rejected fail-loud (Rule #13),
// never silently fitted into a NaN model (NaN comparisons would slip
// past the rank-deficiency gate otherwise).
TEST(Arx, RejectsNonFiniteInput) {
    std::mt19937 rng(3);
    std::normal_distribution<Scalar> d(0, 1);
    Eigen::VectorXd u(50), y(50);
    for (int k = 0; k < 50; ++k) { u(k) = d(rng); y(k) = d(rng); }
    ArxSpec s; s.n_a = 2; s.n_b = 1; s.delay = 1;

    Eigen::VectorXd bad_u = u;
    bad_u(10) = std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_THROW(fit_arx(bad_u, y, s), ArxFitError);

    Eigen::VectorXd bad_y = y;
    bad_y(20) = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(fit_arx(u, bad_y, s), ArxFitError);
}

// ---------------------------------------------------------------------------
// Noise-free recovery: should recover (a₁, a₂, b₁) within numerical
// precision.
// ---------------------------------------------------------------------------
TEST(Arx, RecoversTrueParametersNoiseFree) {
    GroundTruth gt; gt.a1 = -0.7; gt.a2 = 0.1; gt.b1 = 0.5; gt.delay = 1;
    auto [u, y] = make_data(gt, 200, /*noise_std=*/0.0, /*seed=*/42);

    ArxSpec s; s.n_a = 2; s.n_b = 1; s.delay = 1;
    auto r = fit_arx(u, y, s);

    EXPECT_NEAR(r.a(0), gt.a1, 1e-6);
    EXPECT_NEAR(r.a(1), gt.a2, 1e-6);
    EXPECT_NEAR(r.b(0), gt.b1, 1e-6);
    EXPECT_GE(r.r_squared, 0.999);
    EXPECT_LE(r.residual_variance, 1e-12);
    EXPECT_GE(r.condition, 1.0);  // cond(ΦᵀΦ) ≥ 1 by definition
}

// ---------------------------------------------------------------------------
// Noisy recovery: should still get within ~1σ of truth at N=2000.
// ---------------------------------------------------------------------------
TEST(Arx, RecoversTrueParametersWithNoise) {
    GroundTruth gt; gt.a1 = -0.7; gt.a2 = 0.1; gt.b1 = 0.5; gt.delay = 1;
    auto [u, y] = make_data(gt, 2000, /*noise_std=*/0.05, /*seed=*/7);

    ArxSpec s; s.n_a = 2; s.n_b = 1; s.delay = 1;
    auto r = fit_arx(u, y, s);

    EXPECT_NEAR(r.a(0), gt.a1, 0.01);
    EXPECT_NEAR(r.a(1), gt.a2, 0.01);
    EXPECT_NEAR(r.b(0), gt.b1, 0.01);
    EXPECT_GE(r.r_squared, 0.95);
}

// ---------------------------------------------------------------------------
// Covariance is symmetric PSD.
// ---------------------------------------------------------------------------
TEST(Arx, CovarianceIsSymmetric) {
    GroundTruth gt; gt.a1 = -0.5; gt.a2 = 0.05; gt.b1 = 0.3;
    auto [u, y] = make_data(gt, 500, /*noise_std=*/0.01, /*seed=*/5);
    auto r = fit_arx(u, y, ArxSpec{});
    const Scalar asym = (r.covariance - r.covariance.transpose())
                              .cwiseAbs().maxCoeff();
    EXPECT_LT(asym, 1e-9);
}

// ---------------------------------------------------------------------------
// Prediction matches data within residual norm.
// ---------------------------------------------------------------------------
TEST(Arx, OneStepPredictionMatchesData) {
    GroundTruth gt; gt.a1 = -0.6; gt.a2 = 0.08; gt.b1 = 0.4;
    auto [u, y] = make_data(gt, 500, /*noise_std=*/0.0, /*seed=*/9);
    ArxSpec s; s.n_a = 2; s.n_b = 1; s.delay = 1;
    auto r = fit_arx(u, y, s);
    Eigen::VectorXd y_hat = predict_arx(u, y, r, s);
    Scalar res = 0;
    for (int k = 2; k < y.size(); ++k) {
        res += (y(k) - y_hat(k)) * (y(k) - y_hat(k));
    }
    res /= (y.size() - 2);
    EXPECT_LT(res, 1e-12);
}

// ---------------------------------------------------------------------------
// Constant input is not exciting → fit fails.
// ---------------------------------------------------------------------------
TEST(Arx, ConstantInputFails) {
    Eigen::VectorXd u(200), y(200);
    u.setOnes(); y.setOnes();    // both constant — Φ rank-deficient
    EXPECT_THROW(fit_arx(u, y, ArxSpec{}), ArxFitError);
}
