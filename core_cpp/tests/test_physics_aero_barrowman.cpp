// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-STATIC-MARGIN-001
// CATEGORY: design_only
//
// test_physics_aero_barrowman.cpp — J-PHYS.H2 (2026-06-06)
//
// Closes physics-coverage gap #1 (AerodynamicsModel layer of the
// J-PHYS.H..N "remaining 80%" sweep).
//
// Rather than reconstruct the full runtime AerodynamicsModel
// (which needs Python-loaded CSV tables), we anchor the four
// public Barrowman design-time aero primitives —
// `nose_contribution`, `fins_contribution`, `compute_static_margin_*`
// — directly against the closed-form Barrowman 1967 equations.
//
// These primitives are the design-time aerodynamic foundation used
// throughout JIHAD:
//   * Stage 1.9 traffic-light (stable / marginal / unstable badge)
//   * Rule #18 `tools/compute_rocket_stability.py` classifier
//   * WASM `compute_static_margin_calibers_*` for the wizard
//   * `Page12Frame.vue` live SM badge
//
// References (Rule #19 baseline anchors):
//   Barrowman, J. S. (1967). "The Practical Calculation of the
//     Aerodynamic Characteristics of Slender Finned Vehicles."
//     NASA TM X-73256. Sections 3 (nose), 5 (fins),
//     Eq. 3.7 (conical nose x_cp), Eq. 5.13 (fin CN_α), Eq. 5.18
//     (fin interference K_fb).

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"

using jihad::design::AeroContribution;
using jihad::design::compute_static_margin;
using jihad::design::compute_static_margin_calibers_dry;
using jihad::design::compute_static_margin_calibers_full_tank;
using jihad::design::DesignSpec;
using jihad::design::FinSetGeom;
using jihad::design::fins_contribution;
using jihad::design::nose_contribution;
using jihad::design::NoseConeGeom;
using jihad::design::NoseShape;

namespace {

DesignSpec make_baseline_rocket() {
    // Slender body, valid Barrowman envelope (L/D = 6, small alpha).
    DesignSpec s;
    s.nose.shape = NoseShape::Ogive;
    s.nose.length_m = 0.30;
    s.nose.base_diameter_m = 0.155;
    s.body.length_m = 1.50;
    s.body.diameter_m = 0.155;
    s.fins_tail.count = 4;
    s.fins_tail.root_chord_m = 0.20;
    s.fins_tail.tip_chord_m = 0.10;
    s.fins_tail.semi_span_m = 0.12;
    s.fins_tail.sweep_length_m = 0.05;
    s.fins_tail.position_from_nose_m = 1.70;
    return s;
}

}  // namespace

// ===========================================================================
// TEST 1 — Nose-cone CN_α is 2.0 for every pointed shape (Barrowman §3).
//
// All pointed nose shapes (conical, ogive, parabolic, Von-Karman) in
// the Barrowman model share the same normal-force slope CN_α = 2.0 per
// radian. Only the x_cp differs by shape (this test) — the CN_α MUST
// agree.
// ===========================================================================
TEST(PhysicsAeroBarrowman, NoseConeCnAlphaIsTwo_AllShapes) {
    NoseConeGeom n;
    n.length_m = 0.30;
    n.base_diameter_m = 0.155;

    for (auto shape : {NoseShape::Conical, NoseShape::Ogive,
                        NoseShape::Parabolic, NoseShape::VonKarman}) {
        n.shape = shape;
        const auto c = nose_contribution(n);
        EXPECT_NEAR(c.CN_alpha_per_rad, 2.0, 1e-12)
            << "Barrowman §3 violation: nose CN_α should be 2.0 for shape "
            << static_cast<int>(shape);
    }
}

// ===========================================================================
// TEST 2 — Nose x_cp matches Barrowman shape-specific fractions.
//
// From the docstring of static_margin.hpp + Barrowman Eq. 3.7-3.11:
//   Conical:   x_cp = 0.666 * L_n
//   Ogive:     x_cp = 0.466 * L_n  (tangent ogive)
//   Parabolic: x_cp = 0.500 * L_n
//   VonKarman: x_cp = 0.500 * L_n  (approximation)
// ===========================================================================
TEST(PhysicsAeroBarrowman, NoseXcpMatchesShapeSpecificFractions) {
    constexpr double L_n = 0.30;
    NoseConeGeom n;
    n.length_m = L_n;
    n.base_diameter_m = 0.155;

    const std::pair<NoseShape, double> cases[] = {
        {NoseShape::Conical,   0.666 * L_n},
        {NoseShape::Ogive,     0.466 * L_n},
        {NoseShape::Parabolic, 0.500 * L_n},
        {NoseShape::VonKarman, 0.500 * L_n},
    };

    for (const auto& kv : cases) {
        n.shape = kv.first;
        const auto c = nose_contribution(n);
        // ±1% of L_n — Barrowman shape coefficients have one-percent
        // precision in the literature.
        EXPECT_NEAR(c.x_cp_m_from_nose, kv.second, 0.01 * L_n)
            << "Nose x_cp mismatch for shape " << static_cast<int>(kv.first)
            << ": got " << c.x_cp_m_from_nose << " m, expected "
            << kv.second << " m.";
    }
}

// ===========================================================================
// TEST 3 — Fin CN_α scales as (semi-span / d_ref)² (Barrowman Eq. 5.13).
//
// Aspect-ratio scaling: doubling the fin semi-span at fixed body diameter
// quadruples CN_α (slender-body lifting theory; the (s/d)² term in Eq.
// 5.13 dominates for the JIHAD slender-rocket envelope).
// ===========================================================================
TEST(PhysicsAeroBarrowman, FinCnAlphaScalesAsAspectRatioSquared) {
    FinSetGeom f;
    f.count = 4;
    f.root_chord_m = 0.20;
    f.tip_chord_m = 0.10;
    f.sweep_length_m = 0.05;
    f.position_from_nose_m = 1.70;
    constexpr double d_ref = 0.155;
    constexpr double body_diameter = 0.155;

    f.semi_span_m = 0.06;
    const auto c1 = fins_contribution(f, body_diameter, d_ref);

    f.semi_span_m = 0.12;
    const auto c2 = fins_contribution(f, body_diameter, d_ref);

    ASSERT_GT(c1.CN_alpha_per_rad, 0.0);
    ASSERT_GT(c2.CN_alpha_per_rad, 0.0);

    // Doubling s at constant d should roughly quadruple CN_α (the (s/d)²
    // term in Barrowman Eq. 5.13 dominates; ±20% slack for the K_fb
    // interference correction).
    const double ratio = c2.CN_alpha_per_rad / c1.CN_alpha_per_rad;
    EXPECT_GT(ratio, 3.2)  // 4.0 × 0.8
        << "Fin CN_α should scale ~ (s/d)² — doubling s gave only "
        << ratio << "x (expected ~4x).";
    EXPECT_LT(ratio, 4.8)  // 4.0 × 1.2
        << "Fin CN_α scaling factor " << ratio
        << " exceeds 4× — interference correction implausibly weak.";
}

// ===========================================================================
// TEST 4 — Fin set with more fins gives proportionally more lift.
//
// Barrowman fin theory: total fin CN_α scales linearly with fin count
// (3 vs 4) given identical fin geometry, because each fin contributes
// independently in the slender-body limit.
// ===========================================================================
TEST(PhysicsAeroBarrowman, MoreFinsGiveProportionallyMoreLift) {
    FinSetGeom f3;
    f3.count = 3;
    f3.root_chord_m = 0.20;
    f3.tip_chord_m = 0.10;
    f3.semi_span_m = 0.12;
    f3.sweep_length_m = 0.05;
    f3.position_from_nose_m = 1.70;

    FinSetGeom f4 = f3;
    f4.count = 4;

    constexpr double d_ref = 0.155;
    const auto c3 = fins_contribution(f3, d_ref, d_ref);
    const auto c4 = fins_contribution(f4, d_ref, d_ref);

    ASSERT_GT(c3.CN_alpha_per_rad, 0.0);

    // 4 fins should give MORE lift than 3 (monotonic), and approximately
    // 4/3 ≈ 1.33x within ±15% slack for interference + non-linearity.
    const double ratio = c4.CN_alpha_per_rad / c3.CN_alpha_per_rad;
    EXPECT_GT(ratio, 1.15)
        << "Adding a 4th fin should add lift — got only "
        << ratio << "x (expected ~1.33x).";
    EXPECT_LT(ratio, 1.55)
        << "4 vs 3 fin ratio " << ratio
        << " > 1.55 (suspiciously much). Linear superposition broken?";
}

// ===========================================================================
// TEST 5 — Static margin is positive for a tail-controlled slender rocket.
//
// Sanity check: a body with tail fins at the rear has its overall CP
// AFT of the CG (the fins pull it back), giving POSITIVE static margin
// (stable). A tail-only rocket without unusual ballast SHOULD be stable.
// ===========================================================================
TEST(PhysicsAeroBarrowman, BaselineTailRocketIsStaticallyStable) {
    DesignSpec spec = make_baseline_rocket();
    spec.xcg_dry_m = 0.90;        // mid-body
    spec.xcg_full_m = 1.10;       // shifted aft (full propellant)
    spec.mass_dry_kg = 5.0;
    spec.mass_propellant_kg = 3.0;

    const double sm_dry = compute_static_margin_calibers_dry(spec);
    const double sm_full = compute_static_margin_calibers_full_tank(spec);

    EXPECT_GT(sm_dry, 0.5)
        << "Dry SM = " << sm_dry << " calibers — too low for tail-fin "
           "rocket with CG at body mid. Either CP calculation regressed "
           "or fin contribution is way under-estimated.";
    EXPECT_LT(sm_dry, 10.0)
        << "Dry SM = " << sm_dry << " calibers — implausibly high "
           "(typical tactical rockets sit at 1-3 cal).";

    // Full-tank CG sits aft of dry CG; SM should be SMALLER (less stable).
    EXPECT_LT(sm_full, sm_dry)
        << "Full-tank SM (" << sm_full << ") should be < dry SM ("
        << sm_dry << ") because full-tank CG is aft.";
}

// ===========================================================================
// TEST 6 — Canard configuration is destabilising vs tail-only.
//
// Physical principle: a canard adds lift FORWARD of the CG, shifting
// the overall CP forward — REDUCING (or even reversing) static margin
// compared to tail-only. This is the canonical reason canard rockets
// need active stabilization (e.g. AIM-9, Patriot PAC-3 MSE).
// ===========================================================================
TEST(PhysicsAeroBarrowman, CanardShiftsCpForwardReducingStaticMargin) {
    DesignSpec spec = make_baseline_rocket();
    spec.xcg_dry_m = 0.90;
    spec.xcg_full_m = 0.90;
    spec.mass_dry_kg = 5.0;
    spec.mass_propellant_kg = 0.0;  // simplify

    const double sm_tail_only = compute_static_margin_calibers_dry(spec);

    // Add a canard fin set NEAR the nose.
    spec.has_canard = true;
    spec.fins_canard.count = 4;
    spec.fins_canard.root_chord_m = 0.15;
    spec.fins_canard.tip_chord_m = 0.07;
    spec.fins_canard.semi_span_m = 0.08;
    spec.fins_canard.sweep_length_m = 0.03;
    spec.fins_canard.position_from_nose_m = 0.50;

    const double sm_with_canard = compute_static_margin_calibers_dry(spec);

    EXPECT_LT(sm_with_canard, sm_tail_only)
        << "Adding a canard should SHIFT CP FORWARD and REDUCE static "
           "margin (got tail-only SM=" << sm_tail_only
        << ", with canard SM=" << sm_with_canard << ").";
}

// ===========================================================================
// TEST 7 — Static margin is exactly zero at neutral-point CG.
//
// Define a CG that coincides with x_cp; static margin = (x_cp - x_cg)/d
// should be 0 to within rounding. This catches sign errors in either
// CP or CG accounting.
// ===========================================================================
TEST(PhysicsAeroBarrowman, ZeroStaticMarginWhenCgEqualsCp) {
    DesignSpec spec = make_baseline_rocket();
    spec.mass_dry_kg = 5.0;
    spec.mass_propellant_kg = 0.0;
    spec.xcg_dry_m = 0.5;        // sentinel — gets overwritten below
    spec.xcg_full_m = 0.5;

    // First, find the actual x_cp for this geometry.
    const auto result = compute_static_margin(
        spec, /*propellant_full_fraction=*/0.0);
    const double x_cp = result.x_cp_m_from_nose;
    ASSERT_GT(x_cp, 0.0);

    // Now set CG = x_cp exactly.
    spec.xcg_dry_m = x_cp;
    const double sm_at_neutral = compute_static_margin_calibers_dry(spec);

    EXPECT_NEAR(sm_at_neutral, 0.0, 1e-9)
        << "SM should be 0 when CG = x_cp; got " << sm_at_neutral;
}
