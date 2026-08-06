// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for `L1AdaptiveController` (Hovakimyan & Cao 2010, ch. 2).
//
// @req SR-CTL-L1A-001, SR-CTL-L1A-002, SR-CTL-L1A-003, SR-CTL-L1A-004

#include <gtest/gtest.h>

#include "jihad/gnc/l1_adaptive_controller.hpp"

#include <Eigen/Core>

#include <cmath>

using jihad::gnc::L1AdaptiveController;
using jihad::gnc::L1AdaptiveError;
using jihad::gnc::L1AdaptiveParams;
using jihad::Scalar;

namespace {

// First-order Hurwitz reference model — convenient for analytic checks:
//     ẋ = −2·x + 1·u,   y = x.
L1AdaptiveParams default_params() {
    L1AdaptiveParams p;
    p.A_m = (Eigen::Matrix<Scalar, 1, 1>() << -2.0).finished();
    p.b   = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.c   = (Eigen::Matrix<Scalar, 1, 1>() << 1.0).finished();
    p.omega_lo = 0.5;
    p.omega_hi = 2.0;
    p.sigma_max = 5.0;
    p.gamma_omega = 100.0;
    p.gamma_sigma = 100.0;
    p.a_s = 5.0;
    p.omega_c_filter = 20.0;
    p.u_max = 10.0;
    p.default_dt = 0.001;
    return p;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Validation: bad bounds raise.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, RejectsBadOmegaBounds) {
    auto p = default_params();
    p.omega_lo = 2.0;  p.omega_hi = 1.0;     // inverted
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);

    p.omega_lo = 0.0;  p.omega_hi = 2.0;     // omega_lo not > 0
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);
}

TEST(L1Adaptive, RejectsBadSigmaMax) {
    auto p = default_params();
    p.sigma_max = -1.0;
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);
}

TEST(L1Adaptive, RejectsNonHurwitzReference) {
    auto p = default_params();
    p.A_m(0, 0) = 1.0;     // unstable
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);
}

TEST(L1Adaptive, RejectsBadDimensions) {
    auto p = default_params();
    p.b = Eigen::VectorXd(2);  p.b << 1, 1;
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);
}

// ---------------------------------------------------------------------------
// 2. Reset clears state.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, ResetRestoresMidpointEstimates) {
    L1AdaptiveController ap(default_params());
    Eigen::VectorXd x(1); x << 1.0;
    for (int k = 0; k < 50; ++k) ap.update(x, /*r=*/0.5, 0.001 * k);
    ap.reset();
    EXPECT_EQ(ap.sigma_hat(), 0.0);
    EXPECT_NEAR(ap.omega_hat(), 1.25, 1e-12);   // (0.5 + 2.0) / 2
    EXPECT_EQ(ap.u_filtered(), 0.0);
    EXPECT_EQ(ap.x_hat()(0), 0.0);
}

// ---------------------------------------------------------------------------
// 3. ω̂ stays inside the projection bounds, *forever*, even with a
//    huge gradient pushing one way.
//
// We force a persistently-positive prediction error and verify ω̂
// never exceeds `omega_hi`.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, OmegaHatStaysInsideBounds) {
    auto p = default_params();
    p.gamma_omega = 1e6;          // huge gain
    L1AdaptiveController ap(p);

    Eigen::VectorXd x(1); x << -10.0;     // big mismatch
    for (int k = 0; k < 1000; ++k) {
        ap.update(x, 1.0, 0.001 * k);
        EXPECT_GE(ap.omega_hat(), p.omega_lo - 1e-9);
        EXPECT_LE(ap.omega_hat(), p.omega_hi + 1e-9);
    }
}

TEST(L1Adaptive, SigmaHatStaysInsideBounds) {
    auto p = default_params();
    p.gamma_sigma = 1e6;
    L1AdaptiveController ap(p);

    Eigen::VectorXd x(1); x << -10.0;
    for (int k = 0; k < 1000; ++k) {
        ap.update(x, 0.0, 0.001 * k);
        EXPECT_GE(ap.sigma_hat(), -p.sigma_max - 1e-9);
        EXPECT_LE(ap.sigma_hat(),  p.sigma_max + 1e-9);
    }
}

// ---------------------------------------------------------------------------
// 4. Saturation: the filtered control respects |u| ≤ u_max even with
//    large reference / disturbance.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, FilteredControlRespectsUMax) {
    auto p = default_params();
    p.u_max = 0.5;
    L1AdaptiveController ap(p);

    Eigen::VectorXd x(1); x << 0.0;
    for (int k = 0; k < 200; ++k) {
        ap.update(x, /*r=*/100.0, 0.001 * k);
        EXPECT_LE(std::abs(ap.u_filtered()), p.u_max + 1e-9);
    }
}

// ---------------------------------------------------------------------------
// 5. Steady-state at zero reference + zero state ⇒ u stays zero.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, ZeroReferenceZeroStateZeroControl) {
    L1AdaptiveController ap(default_params());
    Eigen::VectorXd x(1); x << 0.0;
    for (int k = 0; k < 100; ++k) ap.update(x, 0.0, 0.001 * k);
    EXPECT_NEAR(ap.u_filtered(), 0.0, 1e-3);
}

// ---------------------------------------------------------------------------
// 6. update() with mismatched x size raises.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, UpdateRejectsMismatchedX) {
    L1AdaptiveController ap(default_params());
    Eigen::VectorXd x(2); x << 1, 2;
    EXPECT_THROW(ap.update(x, 0.0, 0.001), L1AdaptiveError);
}

// ---------------------------------------------------------------------------
// 7. cᵀ·A_m⁻¹·b = 0 (zero DC gain) → constructor raises.
// ---------------------------------------------------------------------------
TEST(L1Adaptive, ZeroDcGainRaises) {
    auto p = default_params();
    p.c(0) = 0.0;
    EXPECT_THROW(L1AdaptiveController{p}, L1AdaptiveError);
}
