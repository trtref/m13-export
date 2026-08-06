// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for H∞ weight construction + H∞ norm (Stevens.G3).
//
// @req SR-DSN-HINF-001, SR-DSN-HINF-002, SR-DSN-HINF-003

#include <gtest/gtest.h>

#include "jihad/design/hinf_weights.hpp"

#include <cmath>

using jihad::design::frequency_response;
using jihad::design::h_inf_norm;
using jihad::design::HinfError;
using jihad::design::logspace;
using jihad::design::make_first_order_weight;
using jihad::design::WeightShape;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// logspace.
// ---------------------------------------------------------------------------
TEST(HinfWeights, LogspaceShape) {
    auto grid = logspace(0.1, 100.0, 4);
    EXPECT_EQ(grid.size(), 4);
    EXPECT_NEAR(grid(0), 0.1,  1e-9);
    EXPECT_NEAR(grid(3), 100.0, 1e-9);
    // Geometric step
    EXPECT_NEAR(grid(1) / grid(0), grid(2) / grid(1), 1e-9);
}

TEST(HinfWeights, LogspaceRejectsBadInputs) {
    EXPECT_THROW(logspace(0.0, 100.0, 4), HinfError);
    EXPECT_THROW(logspace(100.0, 1.0, 4), HinfError);
    EXPECT_THROW(logspace(1.0, 100.0, 1), HinfError);
}

// ---------------------------------------------------------------------------
// make_first_order_weight: low-pass DC gain & high-frequency gain.
// ---------------------------------------------------------------------------
TEST(HinfWeights, LowPassWeightDcAndInfinityGains) {
    auto w = make_first_order_weight(/*K_dc=*/100.0, /*K_inf=*/0.5,
                                        /*omega_c=*/1.0, WeightShape::LowPass);
    auto H_dc  = frequency_response(w, 1e-6);
    auto H_inf = frequency_response(w, 1e6);
    EXPECT_NEAR(std::abs(H_dc(0, 0)),  100.0, 1e-3);
    EXPECT_NEAR(std::abs(H_inf(0, 0)),   0.5, 1e-3);
}

// ---------------------------------------------------------------------------
// High-pass: dc gain low, infinity gain high.
// ---------------------------------------------------------------------------
TEST(HinfWeights, HighPassWeightDcAndInfinityGains) {
    auto w = make_first_order_weight(/*K_dc=*/0.5, /*K_inf=*/100.0,
                                        /*omega_c=*/1.0, WeightShape::HighPass);
    auto H_dc  = frequency_response(w, 1e-6);
    auto H_inf = frequency_response(w, 1e6);
    EXPECT_NEAR(std::abs(H_dc(0, 0)),    0.5, 1e-3);
    EXPECT_NEAR(std::abs(H_inf(0, 0)), 100.0, 1e-3);
}

// ---------------------------------------------------------------------------
// At the corner ω = ω_c, the magnitude should be ~ midpoint of dc/inf
// (within 3 dB of either, depending on the asymptote).
// ---------------------------------------------------------------------------
TEST(HinfWeights, CornerFrequencyMagnitude) {
    const Scalar omega_c = 5.0;
    auto w = make_first_order_weight(10.0, 0.1, omega_c, WeightShape::LowPass);
    auto H = frequency_response(w, omega_c);
    const Scalar mag = std::abs(H(0, 0));
    // Bode-magnitude at corner ≈ √(K_dc² + K_inf²)/√2 ≈ 7.07.
    EXPECT_GT(mag, 1.0);
    EXPECT_LT(mag, 12.0);
}

// ---------------------------------------------------------------------------
// h_inf_norm: peak should be at ω = 0 for a low-pass weight with
// K_dc > K_inf.
// ---------------------------------------------------------------------------
TEST(HinfWeights, LowPassPeakAtLowFrequency) {
    auto w = make_first_order_weight(50.0, 0.1, 1.0, WeightShape::LowPass);
    auto grid = logspace(1e-3, 1e3, 200);
    auto r = h_inf_norm(w, grid);
    EXPECT_NEAR(r.peak, 50.0, 1e-1);
    EXPECT_LT(r.peak_omega, 1e-2);
}

// ---------------------------------------------------------------------------
// h_inf_norm: peak at ω → ∞ for a high-pass weight with K_inf > K_dc.
// ---------------------------------------------------------------------------
TEST(HinfWeights, HighPassPeakAtHighFrequency) {
    auto w = make_first_order_weight(0.1, 50.0, 1.0, WeightShape::HighPass);
    auto grid = logspace(1e-3, 1e3, 200);
    auto r = h_inf_norm(w, grid);
    EXPECT_NEAR(r.peak, 50.0, 1e-1);
    EXPECT_GT(r.peak_omega, 1e2);
}

// ---------------------------------------------------------------------------
// frequency_response: dimension-mismatch raises.
// ---------------------------------------------------------------------------
TEST(HinfWeights, DimensionMismatchRaises) {
    Eigen::MatrixXd A(2, 3); A.setZero();
    Eigen::MatrixXd B(2, 1); B.setZero();
    Eigen::MatrixXd C(1, 2); C.setZero();
    Eigen::MatrixXd D(1, 1); D.setZero();
    EXPECT_THROW(frequency_response(A, B, C, D, 1.0), HinfError);
}

// ---------------------------------------------------------------------------
// h_inf_norm: empty grid raises.
// ---------------------------------------------------------------------------
TEST(HinfWeights, EmptyGridRaises) {
    auto w = make_first_order_weight(1.0, 1.0, 1.0, WeightShape::LowPass);
    Eigen::VectorXd empty;
    EXPECT_THROW(h_inf_norm(w, empty), HinfError);
}

// ---------------------------------------------------------------------------
// Constant gain (ω_c → ∞) — magnitude is K_dc at all frequencies.
// Skip — would require ω_c to be infinite; check static instead.
// ---------------------------------------------------------------------------
TEST(HinfWeights, AsymptoticBehaviour) {
    // Below the corner, low-pass behaves like its DC gain.
    auto w = make_first_order_weight(20.0, 0.5, 100.0, WeightShape::LowPass);
    // At ω = 1 (well below corner=100), magnitude ≈ 20.
    auto H1 = frequency_response(w, 1.0);
    EXPECT_NEAR(std::abs(H1(0, 0)), 20.0, 0.5);
    // At ω = 1e6 (well above corner), magnitude ≈ 0.5.
    auto H2 = frequency_response(w, 1e6);
    EXPECT_NEAR(std::abs(H2(0, 0)), 0.5, 0.01);
}
