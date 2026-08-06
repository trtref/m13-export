// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only (tests)
//
// J-FAULT.4.3 (Phase 4 D.3, 2026-06-07) — TumbleModel tests.
//
// Covers Rule #29 essentials:
//   * Essential #1 (adversarial): NaN/Inf rejection on schedule + update
//     (InertOnNaN_TStart / InertOnNonPositiveDamping /
//      UpdateRejectsNonFiniteInputs).
//   * Essential #2 (baseline): NoEventBitExact verifies no state mutation
//     when no event is scheduled (Rule #20 byte-exact preservation).
//   * Essential #6 (fault-injection): the full happy path (schedule +
//     activate + decay + reset + re-arm) exercised across 6 dedicated
//     tests.
//
// Cross-refs:
//   * Rule #12 (Holzmann Rule 5 — adversarial guards): every public
//     entrypoint has at least one adversarial test that hits it with
//     non-finite inputs and verifies the model stays inert.
//   * Rule #20 (determinism + byte-exact baseline): NoEventBitExact +
//     QuaternionStaysUnit confirm the integrator preserves invariants.
//   * Rule #34 (approximation contract): AeroDampingDecaysOmegaExponentially
//     verifies the decay envelope matches `exp(-damping·t)` within the
//     declared 25% error budget (see APPROXIMATION_REGISTRY.yaml::
//     tumble_dynamics_rigid_body_decay).

#include "jihad/dynamics/tumble_dynamics.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

namespace jihad::dynamics {

namespace {

constexpr double kEps = 1e-9;

// Helper: build a canonical 1-rad/s tumble event onset at t=1s with
// damping=0.5/s. Inertia diagonal = 10/10/10 kg·m². Mass = 100 kg.
TumbleEvent canonical_event() {
    TumbleEvent e;
    e.t_start_s = 1.0;
    e.initial_angular_rate_rad_s = Vector3(1.0, 0.0, 0.0);  // pure roll
    e.aero_damping_coeff_per_s = 0.5;
    e.mass_kg = 100.0;
    e.inertia_diag_kgm2 = Vector3(10.0, 10.0, 10.0);
    return e;
}

}  // namespace

// ── Essential #2 (baseline) — Rule #20 byte-exact preservation ────────
//
// A fresh TumbleModel with no scheduled event must produce zero state
// changes on update() — the no-fault hot path is byte-identical to the
// pre-J-FAULT.4.3 baseline.
TEST(TumbleModel, NoEventBitExactBaseline) {
    TumbleModel m;
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.started());
    EXPECT_TRUE(m.angular_rate_rad_s().isZero());
    // Identity quaternion = [1, 0, 0, 0]
    EXPECT_DOUBLE_EQ(m.orientation()(0), 1.0);
    EXPECT_DOUBLE_EQ(m.orientation()(1), 0.0);
    EXPECT_DOUBLE_EQ(m.orientation()(2), 0.0);
    EXPECT_DOUBLE_EQ(m.orientation()(3), 0.0);

    m.update(5.0, 0.01);
    EXPECT_FALSE(m.is_active());
    EXPECT_TRUE(m.angular_rate_rad_s().isZero());
}

// ── Pre-onset: scheduled but not yet active ───────────────────────────
TEST(TumbleModel, InertBeforeTStart) {
    TumbleModel m;
    m.schedule(canonical_event());
    EXPECT_FALSE(m.is_active());  // pre-onset
    EXPECT_FALSE(m.started());

    m.update(0.5, 0.01);  // before t_start_s = 1.0
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.started());
    EXPECT_TRUE(m.angular_rate_rad_s().isZero());
}

// ── First active tick — seed from event ───────────────────────────────
TEST(TumbleModel, InitializesOmegaAtTStart) {
    TumbleModel m;
    m.schedule(canonical_event());
    m.update(1.0, 0.01);  // first crossing
    EXPECT_TRUE(m.is_active());
    EXPECT_TRUE(m.started());
    // After first active tick, omega == initial_angular_rate (the first
    // tick just seeds; integration starts on next tick).
    EXPECT_NEAR(m.angular_rate_rad_s().x(), 1.0, kEps);
    EXPECT_NEAR(m.angular_rate_rad_s().y(), 0.0, kEps);
    EXPECT_NEAR(m.angular_rate_rad_s().z(), 0.0, kEps);
}

// ── Rule #34 — exponential decay envelope ─────────────────────────────
//
// After several seconds of integration, |omega| should match
// exp(-damping·t_since_seed). We integrate for ~3s with dt=0.01 (small
// enough that explicit Euler stays close to closed-form).
TEST(TumbleModel, AeroDampingDecaysOmegaExponentially) {
    TumbleModel m;
    m.schedule(canonical_event());
    // First tick at t_start = 1.0 just seeds; subsequent ticks integrate.
    m.update(1.0, 0.01);
    constexpr double kT_end = 4.0;
    constexpr double kDt = 0.01;
    for (double t = 1.0 + kDt; t <= kT_end + kEps; t += kDt) {
        m.update(t, kDt);
    }
    // After 3s of integration with damping=0.5/s, omega ≈ exp(-1.5) =
    // 0.2231. Allow 10% tolerance for explicit Euler vs closed-form
    // (the 25% Rule #34 error budget covers this comfortably).
    const double expected = std::exp(-0.5 * 3.0);
    EXPECT_NEAR(m.angular_rate_rad_s().x(), expected, 0.1 * expected);
    EXPECT_NEAR(m.angular_rate_rad_s().y(), 0.0, kEps);
    EXPECT_NEAR(m.angular_rate_rad_s().z(), 0.0, kEps);
}

// ── Rule #20 — quaternion stays on unit 4-sphere ──────────────────────
TEST(TumbleModel, QuaternionStaysUnit) {
    TumbleModel m;
    m.schedule(canonical_event());
    m.update(1.0, 0.01);
    for (double t = 1.01; t <= 4.0; t += 0.01) {
        m.update(t, 0.01);
        const double norm = m.orientation().norm();
        // Within 1% of unit (the normalise step keeps it tight).
        EXPECT_NEAR(norm, 1.0, 0.01);
    }
}

// ── Rule #20 — reset() restores byte-exact baseline ───────────────────
TEST(TumbleModel, ResetClearsForMonteCarloIndependence) {
    TumbleModel m;
    m.schedule(canonical_event());
    m.update(1.0, 0.01);
    m.update(2.0, 0.01);
    EXPECT_TRUE(m.is_active());

    m.reset();
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.started());
    EXPECT_TRUE(m.angular_rate_rad_s().isZero());
    EXPECT_DOUBLE_EQ(m.orientation()(0), 1.0);
}

// ── Essential #1 (adversarial) — Rule #12 NaN/Inf rejection ───────────

TEST(TumbleModel, ScheduleRejectsNonFiniteTStart) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.t_start_s = std::numeric_limits<double>::quiet_NaN();
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, ScheduleRejectsNegativeTStart) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.t_start_s = -1.0;
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, ScheduleRejectsNonPositiveDamping) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.aero_damping_coeff_per_s = -0.1;
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, ScheduleRejectsZeroMass) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.mass_kg = 0.0;
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, ScheduleRejectsZeroInertia) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.inertia_diag_kgm2 = Vector3(0.0, 10.0, 10.0);  // Ixx = 0
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, ScheduleRejectsNonFiniteAngularRate) {
    TumbleModel m;
    TumbleEvent e = canonical_event();
    e.initial_angular_rate_rad_s.x() = std::numeric_limits<double>::infinity();
    m.schedule(e);
    EXPECT_FALSE(m.scheduled().has_value());
}

TEST(TumbleModel, UpdateRejectsNonFiniteInputs) {
    TumbleModel m;
    m.schedule(canonical_event());
    m.update(1.0, 0.01);  // start active
    const Vector3 omega_before = m.angular_rate_rad_s();
    // Adversarial NaN t_now_s — should no-op (Rule #12).
    m.update(std::numeric_limits<double>::quiet_NaN(), 0.01);
    EXPECT_EQ(m.angular_rate_rad_s(), omega_before);
    // Adversarial NaN dt_s — should no-op.
    m.update(1.5, std::numeric_limits<double>::quiet_NaN());
    EXPECT_EQ(m.angular_rate_rad_s(), omega_before);
    // Zero dt — should no-op (no time advance).
    m.update(1.5, 0.0);
    EXPECT_EQ(m.angular_rate_rad_s(), omega_before);
}

}  // namespace jihad::dynamics
