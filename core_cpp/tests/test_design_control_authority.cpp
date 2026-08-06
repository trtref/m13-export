// SPDX-License-Identifier: Apache-2.0
// test_design_control_authority.cpp — Sprint 2 GAPS §3 + §7 closure tests.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/design/control_authority.hpp"
#include "jihad/design/design_spec.hpp"

using namespace jihad::design;

// ─── Helpers ────────────────────────────────────────────────────────────────

static DesignSpec make_stable_preset() {
    // Same geometry as test_design_static_margin → SM ≈ 2 cal at full-tank.
    DesignSpec s;
    s.nose.shape           = NoseShape::Ogive;
    s.nose.length_m        = 0.30;
    s.nose.base_diameter_m = 0.155;

    s.body.length_m        = 1.70;
    s.body.diameter_m      = 0.155;

    s.fins_tail.count                = 4;
    s.fins_tail.root_chord_m         = 0.20;
    s.fins_tail.tip_chord_m          = 0.10;
    s.fins_tail.semi_span_m          = 0.12;
    s.fins_tail.sweep_length_m       = 0.05;
    s.fins_tail.position_from_nose_m = 1.78;

    s.has_canard           = false;
    s.mass_dry_kg          = 80.0;
    s.mass_propellant_kg   = 50.0;
    s.xcg_dry_m            = 1.10;
    s.xcg_full_m           = 1.30;
    s.thrust_max_N         = 1900.0;
    s.burn_time_s          = 6.0;
    return s;
}

static FinSetGeom rect_fin() {
    FinSetGeom f;
    f.count                = 4;
    f.root_chord_m         = 0.10;
    f.tip_chord_m          = 0.10;  // rectangular: c̄ = c_r
    f.semi_span_m          = 0.12;
    f.sweep_length_m       = 0.0;
    f.position_from_nose_m = 0.0;
    return f;
}

static FinSetGeom trapez_fin() {
    FinSetGeom f = rect_fin();
    f.root_chord_m = 0.15;
    f.tip_chord_m  = 0.05;
    return f;
}

// ─── Geometry primitives ────────────────────────────────────────────────────

TEST(ControlAuthorityGeom, FinPlanformAreaRectangular) {
    EXPECT_NEAR(fin_planform_area(rect_fin()), 0.10 * 0.12, 1e-12);
}

TEST(ControlAuthorityGeom, FinPlanformAreaTrapezoidal) {
    EXPECT_NEAR(fin_planform_area(trapez_fin()), 0.5 * (0.15 + 0.05) * 0.12, 1e-12);
}

TEST(ControlAuthorityGeom, MacRectangularEqualsChord) {
    EXPECT_NEAR(fin_mean_aerodynamic_chord(rect_fin()), 0.10, 1e-12);
}

TEST(ControlAuthorityGeom, MacTrapezoidalBetweenRootAndTip) {
    const double mac = fin_mean_aerodynamic_chord(trapez_fin());
    EXPECT_GT(mac, trapez_fin().tip_chord_m);
    EXPECT_LT(mac, trapez_fin().root_chord_m);
}

TEST(ControlAuthorityGeom, MacZeroChordsReturnsZero) {
    FinSetGeom degen{};
    degen.root_chord_m = 0.0;
    degen.tip_chord_m  = 0.0;
    EXPECT_EQ(fin_mean_aerodynamic_chord(degen), 0.0);
}

// ─── Per-formula primitives ─────────────────────────────────────────────────

TEST(ControlAuthorityFormulas, HingeMomentScalesLinearly) {
    const double base = hinge_moment_per_fin(50000.0, 0.02, 0.10, 0.1);
    EXPECT_NEAR(hinge_moment_per_fin(100000.0, 0.02, 0.10, 0.1), 2.0 * base, 1e-9);
    EXPECT_NEAR(hinge_moment_per_fin(50000.0, 0.02, 0.10, 0.2), 2.0 * base, 1e-9);
}

TEST(ControlAuthorityFormulas, HingeMomentZeroDeflection) {
    EXPECT_EQ(hinge_moment_per_fin(50000.0, 0.02, 0.10, 0.0), 0.0);
}

TEST(ControlAuthorityFormulas, ControlMomentMatchesFormula) {
    // q·S·d·CN_δ·δ = 50000·0.0177·0.15·2.0·0.05 = 13.275
    const double m = control_moment(50000.0, 0.0177, 0.15, 0.05, 2.0);
    EXPECT_NEAR(m, 13.275, 1e-6);
}

TEST(ControlAuthorityFormulas, CnDeltaZeroSrefIsZero) {
    EXPECT_EQ(cn_delta_approx(20.0, 0.05, 0.0), 0.0);
}

TEST(ControlAuthorityFormulas, CnDeltaGrowsWithFinArea) {
    const double small = cn_delta_approx(20.0, 0.02, 0.0177);
    const double large = cn_delta_approx(20.0, 0.08, 0.0177);
    EXPECT_GT(large, small);
}

TEST(ControlAuthorityFormulas, TrimZeroAlpha) {
    EXPECT_EQ(trim_deflection(15.0, 2.0, 0.0, 1.5), 0.0);
}

TEST(ControlAuthorityFormulas, TrimMatchesHandCalc) {
    // δ = CN_α · α · SM / CN_δ
    EXPECT_NEAR(trim_deflection(15.0, 2.0, 0.1, 1.5),
                (15.0 * 0.1 * 1.5) / 2.0, 1e-9);
}

TEST(ControlAuthorityFormulas, TrimDegenerateCnDeltaReturnsZero) {
    EXPECT_EQ(trim_deflection(15.0, 0.0, 0.087, 1.5), 0.0);
    EXPECT_EQ(trim_deflection(15.0, 1e-12, 0.087, 1.5), 0.0);
}

TEST(ControlAuthorityFormulas, MarginZeroTrimIsOne) {
    EXPECT_NEAR(maneuvering_margin(0.0, DEFAULT_DELTA_MAX_RAD), 1.0, 1e-12);
}

TEST(ControlAuthorityFormulas, MarginSaturatedIsZero) {
    EXPECT_NEAR(maneuvering_margin(DEFAULT_DELTA_MAX_RAD, DEFAULT_DELTA_MAX_RAD),
                0.0, 1e-12);
}

TEST(ControlAuthorityFormulas, MarginClampedAboveMax) {
    EXPECT_EQ(maneuvering_margin(2.0 * DEFAULT_DELTA_MAX_RAD, DEFAULT_DELTA_MAX_RAD), 0.0);
}

TEST(ControlAuthorityFormulas, MarginSymmetric) {
    EXPECT_NEAR(maneuvering_margin(0.1, 0.5),
                maneuvering_margin(-0.1, 0.5), 1e-12);
}

TEST(ControlAuthorityFormulas, NMaxAeroMatchesFormula) {
    const double n = n_max_aero_limited(50000.0, 0.0177, 1.5, 50.0);
    EXPECT_NEAR(n, (50000.0 * 0.0177 * 1.5) / (50.0 * G0), 1e-6);
}

TEST(ControlAuthorityFormulas, NMaxAeroZeroMass) {
    EXPECT_EQ(n_max_aero_limited(50000.0, 0.0177, 1.5, 0.0), 0.0);
}

TEST(ControlAuthorityFormulas, NMaxActuatorClampsNegativeAvail) {
    EXPECT_EQ(n_max_actuator_limited(50000.0, 0.0177, 2.0, -0.1, 50.0), 0.0);
}

// ─── Top-level evaluator ────────────────────────────────────────────────────

TEST(ControlAuthorityFull, StablePresetReturnsFinite) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    const auto r = compute_control_authority(s, opts);
    EXPECT_TRUE(std::isfinite(r.trim_deflection_rad));
    EXPECT_TRUE(std::isfinite(r.hinge_moment_Nm));
    EXPECT_TRUE(std::isfinite(r.control_moment_Nm));
    EXPECT_TRUE(std::isfinite(r.n_max_aero_g));
    EXPECT_TRUE(std::isfinite(r.n_max_actuator_g));
    EXPECT_GT(r.n_max_aero_g, 0.0);
    EXPECT_FALSE(r.authority_saturated);
}

TEST(ControlAuthorityFull, DegenerateSpecReturnsZero) {
    DesignSpec empty{};  // q_max not given → q=0 → bail out
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 0.0;
    const auto r = compute_control_authority(empty, opts);
    EXPECT_EQ(r.trim_deflection_rad, 0.0);
    EXPECT_EQ(r.n_max_aero_g, 0.0);
    EXPECT_FALSE(r.authority_saturated);
}

TEST(ControlAuthorityFull, NMaxAchievableIsMinOfThree) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    // Sprint 3 §6.3: tie down the structural axis so the test is deterministic.
    opts.lateral_g_limit          = 18.0;
    opts.structural_safety_factor = 1.5;
    const auto r = compute_control_authority(s, opts);
    EXPECT_DOUBLE_EQ(r.n_max_achievable_g,
                     std::min({r.n_max_aero_g,
                               r.n_max_actuator_g,
                               r.n_max_structural_g}));
}

// ─── Sprint 3 §6.3 — Structural g-limit → guidance n_max clamp ──────────────

TEST(ControlAuthorityFull, StructuralLimitClampsAchievableG) {
    // For the stable preset (130 kg, Ø=0.155) at q=200kPa the aero-limited
    // number lands near 4.4 g, so any structural cap below that MUST bind.
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 200000.0;
    opts.lateral_g_limit          = 3.0;  // tight structural ceiling
    opts.structural_safety_factor = 1.5;  // → 2.0 g
    const auto r = compute_control_authority(s, opts);
    EXPECT_NEAR(r.n_max_structural_g, 3.0 / 1.5, 1e-9);
    EXPECT_DOUBLE_EQ(r.n_max_achievable_g, r.n_max_structural_g);
    EXPECT_TRUE(r.structural_limited);
    // Sanity: structural must be the smallest of the three.
    EXPECT_LE(r.n_max_structural_g, r.n_max_aero_g);
    EXPECT_LE(r.n_max_structural_g, r.n_max_actuator_g);
}

TEST(ControlAuthorityFull, StructuralLimitDormantWhenSlack) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    // 100 g lateral cap is well above any aero/actuator number for this preset.
    opts.lateral_g_limit          = 100.0;
    opts.structural_safety_factor = 1.5;
    const auto r = compute_control_authority(s, opts);
    EXPECT_FALSE(r.structural_limited);
    EXPECT_DOUBLE_EQ(r.n_max_achievable_g,
                     std::min(r.n_max_aero_g, r.n_max_actuator_g));
}

TEST(ControlAuthorityFull, StructuralLimitFallsBackToDefault) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    // Caller does NOT provide lateral_g_limit → expect default 18 g, sf 1.5.
    const auto r = compute_control_authority(s, opts);
    EXPECT_NEAR(r.n_max_structural_g,
                DEFAULT_STRUCTURAL_LATERAL_G_LIMIT
                  / DEFAULT_STRUCTURAL_SAFETY_FACTOR,
                1e-9);
}

TEST(ControlAuthorityFormulas, NMaxStructuralMatchesFormula) {
    EXPECT_NEAR(n_max_structural_limited(18.0, 1.5), 12.0, 1e-9);
    EXPECT_NEAR(n_max_structural_limited(30.0, 2.0), 15.0, 1e-9);
}

TEST(ControlAuthorityFormulas, NMaxStructuralDegenerateReturnsZero) {
    EXPECT_EQ(n_max_structural_limited(0.0, 1.5), 0.0);
    EXPECT_EQ(n_max_structural_limited(-10.0, 1.5), 0.0);
}

TEST(ControlAuthorityFormulas, NMaxStructuralFallsBackToDefaultSF) {
    EXPECT_NEAR(n_max_structural_limited(18.0, 0.0),
                18.0 / DEFAULT_STRUCTURAL_SAFETY_FACTOR, 1e-9);
}

TEST(ControlAuthorityFull, TrimDegMatchesRadConversion) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    const auto r = compute_control_authority(s, opts);
    EXPECT_NEAR(r.trim_deflection_deg,
                r.trim_deflection_rad * 180.0 / 3.14159265358979323846, 1e-9);
}

TEST(ControlAuthorityFull, HighDemandTriggersSaturation) {
    auto s = make_stable_preset();
    // Push CG forward → SM grows → trim angle exceeds 70 % of δ_max.
    s.xcg_dry_m  = 0.30;
    s.xcg_full_m = 0.30;
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    const auto r = compute_control_authority(s, opts);
    EXPECT_TRUE(r.authority_saturated);
    EXPECT_GT(std::abs(r.trim_deflection_rad),
              AUTHORITY_SATURATION_THRESHOLD * r.delta_max_rad);
}

TEST(ControlAuthorityFull, MassOverrideHonoured) {
    const auto s = make_stable_preset();
    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    const auto base = compute_control_authority(s, opts);

    opts.mass_kg_override = 4.0 * (s.mass_dry_kg + s.mass_propellant_kg);
    const auto heavier = compute_control_authority(s, opts);
    // n_max ∝ 1/m → 4× mass should give ~1/4 the aero-limited acceleration.
    EXPECT_NEAR(heavier.n_max_aero_g, base.n_max_aero_g / 4.0, 1e-4);
}

TEST(ControlAuthorityFull, CanardSpecPicksCanardFins) {
    auto s = make_stable_preset();
    s.has_canard = true;
    // Drastically smaller canard area → trim deflection larger than tail-only.
    s.fins_canard.count                = 4;
    s.fins_canard.root_chord_m         = 0.05;
    s.fins_canard.tip_chord_m          = 0.05;
    s.fins_canard.semi_span_m          = 0.06;
    s.fins_canard.sweep_length_m       = 0.0;
    s.fins_canard.position_from_nose_m = 0.4;

    ControlAuthorityOptions opts{};
    opts.q_max_pa = 50000.0;
    const auto canard = compute_control_authority(s, opts);

    s.has_canard = false;
    const auto tail = compute_control_authority(s, opts);

    EXPECT_GT(std::abs(canard.trim_deflection_rad),
              std::abs(tail.trim_deflection_rad));
}
