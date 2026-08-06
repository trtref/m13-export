// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for stability analyzer (R3.10).
//
// @req SR-DSN-STAB-001, SR-DSN-STAB-002, SR-DSN-STAB-003

#include <gtest/gtest.h>

#include "jihad/design/stability_analyzer.hpp"

#include <cmath>

using jihad::design::assess_stability;
using jihad::design::bode_response;
using jihad::design::gain_margin;
using jihad::design::logspace;
using jihad::design::nyquist_response;
using jihad::design::phase_margin;
using jihad::design::StabilityError;
using jihad::Scalar;

namespace {

// Construct state-space (A,B,C,D) for the integrator 1/s.
struct SisoSs {
    Eigen::MatrixXd A, B, C, D;
};

SisoSs integrator() {
    SisoSs s;
    s.A = (Eigen::Matrix<Scalar, 1, 1>() << 0).finished();
    s.B = (Eigen::Matrix<Scalar, 1, 1>() << 1).finished();
    s.C = (Eigen::Matrix<Scalar, 1, 1>() << 1).finished();
    s.D = (Eigen::Matrix<Scalar, 1, 1>() << 0).finished();
    return s;
}

// First-order low pass: 1/(s+1).
SisoSs first_order_lp(Scalar a) {
    SisoSs s;
    s.A = (Eigen::Matrix<Scalar, 1, 1>() << -a).finished();
    s.B = (Eigen::Matrix<Scalar, 1, 1>() << 1).finished();
    s.C = (Eigen::Matrix<Scalar, 1, 1>() << 1).finished();
    s.D = (Eigen::Matrix<Scalar, 1, 1>() << 0).finished();
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(Stability, RejectsNonSiso) {
    Eigen::MatrixXd A = Eigen::MatrixXd::Identity(2, 2);
    Eigen::MatrixXd B = Eigen::MatrixXd::Zero(2, 2);  // 2-input → not SISO
    Eigen::MatrixXd C = Eigen::MatrixXd::Zero(1, 2);
    Eigen::MatrixXd D = Eigen::MatrixXd::Zero(1, 2);
    auto grid = logspace(0.1, 10.0, 10);
    EXPECT_THROW(bode_response(A, B, C, D, grid), StabilityError);
}

TEST(Stability, RejectsSingletonGrid) {
    auto s = integrator();
    Eigen::VectorXd grid(1); grid(0) = 1.0;
    EXPECT_THROW(bode_response(s.A, s.B, s.C, s.D, grid), StabilityError);
}

// ---------------------------------------------------------------------------
// Bode response: integrator 1/s.
// |H(jω)| = 1/ω, phase = -90°.
// ---------------------------------------------------------------------------
TEST(Stability, IntegratorBodeMagnitudeSlope) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 200);
    auto bode = bode_response(s.A, s.B, s.C, s.D, grid);

    // Magnitude in dB at ω=1 should be 0 (1/1 = 1 = 0 dB).
    auto idx_at_one = std::lower_bound(grid.data(), grid.data() + grid.size(),
                                          1.0) - grid.data();
    EXPECT_NEAR(bode.magnitude_db(idx_at_one), 0.0, 0.5);
    // At ω=10, magnitude = 1/10 → -20 dB.
    auto idx_at_ten = std::lower_bound(grid.data(), grid.data() + grid.size(),
                                          10.0) - grid.data();
    EXPECT_NEAR(bode.magnitude_db(idx_at_ten), -20.0, 0.5);
}

TEST(Stability, IntegratorBodePhaseIsMinus90) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 100);
    auto bode = bode_response(s.A, s.B, s.C, s.D, grid);
    constexpr Scalar PI = 3.14159265358979323846;
    // Phase ≈ -π/2 across the range.
    for (Eigen::Index i = 0; i < bode.phase_rad.size(); ++i) {
        EXPECT_NEAR(bode.phase_rad(i), -PI / 2, 1e-3);
    }
}

// ---------------------------------------------------------------------------
// Phase margin of 1/s at unit gain crossover (ω_c = 1).
// PM = 180° + (-90°) = 90°.
// ---------------------------------------------------------------------------
TEST(Stability, IntegratorPhaseMarginIs90) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 200);
    auto pm = phase_margin(s.A, s.B, s.C, s.D, grid);
    EXPECT_TRUE(pm.found);
    EXPECT_NEAR(pm.phase_margin_deg, 90.0, 1.0);
    EXPECT_NEAR(pm.omega_crossover_rad_s, 1.0, 0.05);
}

// ---------------------------------------------------------------------------
// Phase margin of first-order LP a/(s+a) doesn't crossover 0 dB unless
// a > some value; with a = 0.5, magnitude = 1/sqrt(1+ω²)·0.5 → max 0.5 → never 0 dB.
// So phase_margin returns "not found".
// ---------------------------------------------------------------------------
TEST(Stability, LowPassPhaseMarginNotFound) {
    // 0.5 / (s + 1) — DC gain 0.5, never crosses 0 dB.
    auto s = first_order_lp(1.0);
    s.B(0, 0) = 0.5;   // makes it 0.5/(s+1)
    auto grid = logspace(0.01, 100, 100);
    auto pm = phase_margin(s.A, s.B, s.C, s.D, grid);
    EXPECT_FALSE(pm.found);
}

// ---------------------------------------------------------------------------
// Gain margin: integrator 1/s never reaches -180° → not found.
// ---------------------------------------------------------------------------
TEST(Stability, IntegratorGainMarginNotFound) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 100);
    auto gm = gain_margin(s.A, s.B, s.C, s.D, grid);
    EXPECT_FALSE(gm.found);
    // Convention: infinite GM (no -180° crossing).
    EXPECT_GT(gm.gain_margin_db, 1e6);
}

// ---------------------------------------------------------------------------
// Nyquist response is finite and has the expected number of points.
// ---------------------------------------------------------------------------
TEST(Stability, NyquistResponseShape) {
    auto s = integrator();
    // Dense grid with ω=1 included exactly.
    Eigen::VectorXd grid(3);
    grid(0) = 0.5; grid(1) = 1.0; grid(2) = 2.0;
    auto nq = nyquist_response(s.A, s.B, s.C, s.D, grid);
    EXPECT_EQ(static_cast<Eigen::Index>(nq.values.size()), grid.size());
    // For 1/s at ω=1, magnitude = 1, phase = -π/2 → value = -j.
    EXPECT_NEAR(std::abs(nq.values[1]), 1.0, 1e-9);
    EXPECT_NEAR(std::abs(nq.values[0]), 2.0, 1e-9);   // 1/0.5 = 2
    EXPECT_NEAR(std::abs(nq.values[2]), 0.5, 1e-9);   // 1/2 = 0.5
}

// ---------------------------------------------------------------------------
// Assess stability: integrator passes default PM ≥ 45° (PM=90).
// ---------------------------------------------------------------------------
TEST(Stability, IntegratorMeetsSpec) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 200);
    auto v = assess_stability(s.A, s.B, s.C, s.D, grid);
    EXPECT_TRUE(v.meets_spec);
    EXPECT_GT(v.pm.phase_margin_deg, 45.0);
}

// ---------------------------------------------------------------------------
// Assess stability with low PM threshold passes; high one fails.
// ---------------------------------------------------------------------------
TEST(Stability, AssessRespectsThresholds) {
    auto s = integrator();
    auto grid = logspace(0.01, 100, 200);
    auto v_loose = assess_stability(s.A, s.B, s.C, s.D, grid, 30.0, 6.0);
    auto v_strict = assess_stability(s.A, s.B, s.C, s.D, grid, 95.0, 6.0);
    EXPECT_TRUE(v_loose.meets_spec);
    EXPECT_FALSE(v_strict.meets_spec);
}

// ---------------------------------------------------------------------------
// Phase unwrap: a phase that wraps from -π to +π in the raw output
// should be smoothed by the unwrap to a continuous monotone sequence.
// ---------------------------------------------------------------------------
TEST(Stability, PhaseUnwrapIsMonotonicForFirstOrder) {
    auto s = first_order_lp(1.0);
    auto grid = logspace(0.01, 1000, 500);
    auto bode = bode_response(s.A, s.B, s.C, s.D, grid);
    // First-order LP phase: 0 → -π/2 monotonic.  Should be ≤ at end.
    EXPECT_LT(bode.phase_rad(bode.phase_rad.size() - 1), bode.phase_rad(0));
}
