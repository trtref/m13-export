/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// test_eom_coriolis_centrifugal.cpp — F-ENV-1 (J-R-ENV-3) closure tests.
//
// CATEGORY: design_only (host-only test fixture for flight_essential code)
//
// Verifies that `RocketDynamics::calculate_derivatives()` correctly injects
// the Earth-rotation apparent accelerations when the new
// `enable_coriolis_force` / `enable_centrifugal_force` flags are set, while
// preserving bit-exact legacy behaviour when both flags are off.
//
// Reference (Rule #19 baseline anchor):
//   Stengel, R. F., "Flight Dynamics", 2nd ed. (2015), §3.3 "The Rotating
//   Earth": Eqs. 3.3-2 (Coriolis = -2·ω⊕ × v) and 3.3-4 (centrifugal =
//   -ω⊕ × (ω⊕ × r)). Same forms as Stevens & Lewis "Aircraft Control and
//   Simulation" 3rd ed., §1.4 "Earth-Rotation Models".
//
// Closed-form predictions used here:
//   * Equator centrifugal magnitude: |a_cf| = ω⊕² · R_E
//     = (7.2921159e-5)² · 6378137 ≈ 0.03392 m/s² (radially OUTWARD).
//   * Vertical ascent at equator: the relevant Coriolis term is in the East
//     direction with magnitude 2·Ω·V_up (Stengel §3.3, equator case). The
//     SIGN is WESTWARD (negative East in NED) because angular momentum is
//     conserved: as the rocket rises its tangential ECEF velocity stays
//     ≈465 m/s while the Earth surface immediately below rotates faster
//     relative to the new ECEF radius, so the rocket "lags" eastward
//     motion → appears to drift west. This is the classical result, e.g.
//     Marion-Thornton "Classical Dynamics" 5e §10.4 Example 10.3.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>

#include "jihad/dynamics/earth_model.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/math/geodesy.hpp"

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::GravityModel;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;
using jihad::dynamics::StateDerivative;
using jihad::math::wgs84::A;
using jihad::math::wgs84::OMEGA_E;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// Minimal RocketDynamicsConfig that does not require a MassPropertiesModel.
// Mass = 100 kg, unit diagonal inertia, ballistic (5 s burn).
static RocketDynamicsConfig make_legacy_config(const Vector3& origin_lla,
                                               GravityModel grav) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = 100.0;
    cfg.mass_propellant = 0.0;
    cfg.Ixx = 1.0;
    cfg.Iyy = 1.0;
    cfg.Izz = 1.0;
    cfg.burn_time = 5.0;
    cfg.gravity_model = grav;
    cfg.origin_lla = origin_lla;
    // Disable inertia-derivative path because the legacy ballistic config has
    // no MassPropertiesModel (Rule #39 — explicit init for downstream
    // determinism).
    cfg.use_inertia_derivative = false;
    return cfg;
}

// Trivial body state: identity attitude (q = [1, 0, 0, 0]), zero ω, zero
// applied body forces/moments. This isolates the gravity + earth-rotation
// terms; the rocket "free-falls" purely under gravity and (when enabled)
// the apparent accelerations.
static void evaluate_at_rest(
    const RocketDynamics& dyn, const Vector3& position_ned,
    const Vector3& velocity_ned, StateDerivative& out) {
    const Vector4 q(1.0, 0.0, 0.0, 0.0);
    const Vector3 omega = Vector3::Zero();
    const Vector3 F_body = Vector3::Zero();
    const Vector3 M_body = Vector3::Zero();
    out = dyn.calculate_derivatives(position_ned, velocity_ned, q, omega,
                                    F_body, M_body, /*mass=*/100.0, /*t=*/0.0);
}

// ===========================================================================
// Test 1 — Bit-exact legacy preservation (Rule #20 + Rule #29 essential #9)
// ===========================================================================
// With both `enable_coriolis_force` and `enable_centrifugal_force` set to
// `false` (the defaults), the EOM derivative must be identical to the
// pre-F-ENV-1 implementation. This locks the tactical golden tests against
// silent regression and proves the F-ENV-1 wire path is a pure additive
// extension, not a refactor.
TEST(EomCoriolisCentrifugal, LegacyBitExact_WhenBothFlagsFalse) {
    const Vector3 origin_lla(0.0, 0.0, 0.0);  // equator, prime meridian, MSL
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla,
                                                  GravityModel::Constant);
    ASSERT_FALSE(cfg.enable_coriolis_force);
    ASSERT_FALSE(cfg.enable_centrifugal_force);

    const RocketDynamics dyn(cfg);

    // Sample a non-trivial state (above launch, moving) so the test
    // exercises the same arithmetic paths as a real tick.
    const Vector3 pos_ned(1000.0, 500.0, -10000.0);  // 10 km up, 1 km N, 0.5 km E
    const Vector3 vel_ned(200.0, 50.0, -300.0);      // 300 m/s up, 200 m/s N, 50 E

    StateDerivative deriv;
    evaluate_at_rest(dyn, pos_ned, vel_ned, deriv);

    // Manually reconstruct the legacy expectation: gravity (constant model
    // ⇒ (0, 0, +g₀·m) in NED) divided by mass → acceleration (0, 0, +g₀).
    // Position derivative = velocity. ω̇ = 0 (no applied moments, no ω).
    constexpr Scalar G0 = 9.80665;
    EXPECT_EQ(deriv(0), vel_ned(0));
    EXPECT_EQ(deriv(1), vel_ned(1));
    EXPECT_EQ(deriv(2), vel_ned(2));
    EXPECT_EQ(deriv(3), 0.0);   // No body forces, gravity contributes only on Down
    EXPECT_EQ(deriv(4), 0.0);
    EXPECT_EQ(deriv(5), G0);    // Down acceleration = g₀
}

// ===========================================================================
// Test 2 — Coriolis-only enabled changes derivative for moving body
// ===========================================================================
// Vertical ascent at the equator on the prime meridian. With Coriolis
// enabled, the East component of acceleration must become negative
// (WESTWARD), with magnitude 2·Ω·V_up. With Coriolis disabled it must be
// exactly zero (Test 1 above already verifies the no-effect case).
TEST(EomCoriolisCentrifugal, Coriolis_VerticalAscent_Equator_DriftsWest) {
    const Vector3 origin_lla(0.0, 0.0, 0.0);
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla,
                                                  GravityModel::Constant);
    cfg.enable_coriolis_force = true;
    cfg.enable_centrifugal_force = false;

    const RocketDynamics dyn(cfg);

    const Scalar v_up_m_s = 1000.0;       // realistic boost peak velocity
    const Vector3 pos_ned(0.0, 0.0, 0.0);
    const Vector3 vel_ned(0.0, 0.0, -v_up_m_s);   // straight up (Down < 0)

    StateDerivative deriv;
    evaluate_at_rest(dyn, pos_ned, vel_ned, deriv);

    constexpr Scalar G0 = 9.80665;
    const Scalar a_east_expected = -2.0 * OMEGA_E * v_up_m_s;  // westward

    // North (deriv(3)) should be ~0 at equator (no transverse Coriolis from
    // pure vertical motion in this geometry).
    EXPECT_NEAR(deriv(3), 0.0, 1e-12);
    // East (deriv(4)): pure Coriolis term, westward.
    EXPECT_NEAR(deriv(4), a_east_expected, 1e-12);
    // Down (deriv(5)): gravity unchanged (Coriolis has no Down component for
    // vertical motion at equator).
    EXPECT_NEAR(deriv(5), G0, 1e-12);

    // Sanity: magnitude is ≈ 0.146 m/s² for v=1000 m/s — small, but it
    // integrates over a long flight time to kilometre-scale drift.
    EXPECT_NEAR(std::abs(deriv(4)), 2.0 * OMEGA_E * v_up_m_s, 1e-12);
}

// ===========================================================================
// Test 3 — Centrifugal-only at rest on equator surface
// ===========================================================================
// A stationary body at the equator should feel a centrifugal acceleration
// pointing radially OUTWARD with magnitude ω⊕²·R_E ≈ 0.03392 m/s². In our
// launch-fixed NED at (lat=0, lon=0), the radially-outward ECEF direction
// (+X_ECEF) maps to **Up** in NED (i.e. negative Down).
TEST(EomCoriolisCentrifugal, Centrifugal_AtRest_Equator_RadiallyOutward) {
    const Vector3 origin_lla(0.0, 0.0, 0.0);
    // Use J2 gravity (true Newtonian, NOT effective) so the centrifugal
    // addition is physically correct rather than double-counting (see config
    // header comment). The Coriolis/centrifugal helpers themselves do not
    // depend on the gravity model — this test isolates the centrifugal sign
    // and magnitude.
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla, GravityModel::J2);
    cfg.enable_coriolis_force = false;
    cfg.enable_centrifugal_force = true;

    const RocketDynamics dyn(cfg);

    const Vector3 pos_ned = Vector3::Zero();   // at launch origin = surface
    const Vector3 vel_ned = Vector3::Zero();   // at rest

    StateDerivative deriv;
    evaluate_at_rest(dyn, pos_ned, vel_ned, deriv);

    const Scalar a_cf_expected = OMEGA_E * OMEGA_E * A;  // ≈ 0.03392 m/s²

    // North component: ~0 (centrifugal has no N component for a body on the
    // equator: ω⊕ is parallel to Earth's polar axis, r is in equatorial
    // plane, so a_cf lies entirely in the equatorial plane).
    EXPECT_NEAR(deriv(3), 0.0, 1e-10);
    // East component: ~0 for the same geometric reason at (0,0,0).
    EXPECT_NEAR(deriv(4), 0.0, 1e-10);
    // Down component should DECREASE by a_cf_expected (centrifugal points
    // UP at the equator → negative D contribution adds to the +g gravity).
    // Compare against the J2 gravity baseline at this point (recomputed
    // here for clarity), not against G0.
    RocketDynamicsConfig cfg_legacy =
        make_legacy_config(origin_lla, GravityModel::J2);
    const RocketDynamics dyn_legacy(cfg_legacy);
    StateDerivative deriv_legacy;
    evaluate_at_rest(dyn_legacy, pos_ned, vel_ned, deriv_legacy);

    EXPECT_NEAR(deriv(5) - deriv_legacy(5), -a_cf_expected, 1e-10)
        << "Centrifugal should reduce the Down derivative by ω²R at equator.";
}

// ===========================================================================
// Test 4 — Both flags ON: linear superposition (independent additive terms)
// ===========================================================================
// Enabling both flags should equal (legacy + Coriolis-only delta +
// centrifugal-only delta). Verifies the wire is purely additive without
// hidden cross-terms.
TEST(EomCoriolisCentrifugal, BothFlags_AddIndependently) {
    const Vector3 origin_lla(0.0, 0.0, 0.0);
    const Vector3 pos_ned(0.0, 0.0, -5000.0);
    const Vector3 vel_ned(100.0, 0.0, -200.0);

    // Baseline
    RocketDynamicsConfig cfg0 = make_legacy_config(origin_lla, GravityModel::J2);
    StateDerivative d0;
    evaluate_at_rest(RocketDynamics(cfg0), pos_ned, vel_ned, d0);

    // Coriolis only
    RocketDynamicsConfig cfg_cor = cfg0;
    cfg_cor.enable_coriolis_force = true;
    StateDerivative d_cor;
    evaluate_at_rest(RocketDynamics(cfg_cor), pos_ned, vel_ned, d_cor);

    // Centrifugal only
    RocketDynamicsConfig cfg_cf = cfg0;
    cfg_cf.enable_centrifugal_force = true;
    StateDerivative d_cf;
    evaluate_at_rest(RocketDynamics(cfg_cf), pos_ned, vel_ned, d_cf);

    // Both
    RocketDynamicsConfig cfg_both = cfg0;
    cfg_both.enable_coriolis_force = true;
    cfg_both.enable_centrifugal_force = true;
    StateDerivative d_both;
    evaluate_at_rest(RocketDynamics(cfg_both), pos_ned, vel_ned, d_both);

    // The vel_dot block (indices 3..5) must satisfy linear superposition.
    for (int i = 3; i <= 5; ++i) {
        const Scalar delta_cor = d_cor(i) - d0(i);
        const Scalar delta_cf  = d_cf(i)  - d0(i);
        const Scalar predicted = d0(i) + delta_cor + delta_cf;
        EXPECT_NEAR(d_both(i), predicted, 1e-12)
            << "Component " << i
            << ": Coriolis + centrifugal must be linearly additive.";
    }
}

// ===========================================================================
// Test 5 — Coriolis at the North Pole: vertical motion has no E component
// ===========================================================================
// At the pole, ω⊕ is parallel to the +Down axis of the local NED frame.
// Vertical velocity is also along the Down axis, so ω⊕ × v = 0 and the
// Coriolis acceleration is exactly zero. Horizontal motion at the pole
// produces full-magnitude horizontal Coriolis. This catches frame-rotation
// bugs that would only show up at high latitude.
TEST(EomCoriolisCentrifugal, Coriolis_NorthPole_VerticalMotion_Zero) {
    const Vector3 origin_lla(M_PI / 2.0, 0.0, 0.0);  // north pole, sea level
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla,
                                                  GravityModel::Constant);
    cfg.enable_coriolis_force = true;

    const RocketDynamics dyn(cfg);

    const Vector3 pos_ned = Vector3::Zero();
    const Vector3 vel_ned_up(0.0, 0.0, -500.0);
    StateDerivative deriv_up;
    evaluate_at_rest(dyn, pos_ned, vel_ned_up, deriv_up);

    // At pole, vertical motion ⇒ no horizontal Coriolis (ω ∥ v_vertical).
    EXPECT_NEAR(deriv_up(3), 0.0, 1e-10);
    EXPECT_NEAR(deriv_up(4), 0.0, 1e-10);

    // Horizontal motion at the pole DOES feel Coriolis (it deflects right
    // in the Northern hemisphere). Eastward motion → southward (negative N).
    const Vector3 vel_ned_east(0.0, 200.0, 0.0);
    StateDerivative deriv_east;
    evaluate_at_rest(dyn, pos_ned, vel_ned_east, deriv_east);

    // Expected magnitude: 2·Ω·V_east ≈ 2·7.29e-5·200 ≈ 0.0292 m/s²
    const Scalar a_horiz_expected = 2.0 * OMEGA_E * 200.0;
    EXPECT_GT(std::abs(deriv_east(3)) + std::abs(deriv_east(4)),
              0.5 * a_horiz_expected)
        << "Horizontal motion at the pole should produce O(2ΩV) Coriolis.";
}

// ===========================================================================
// Test 6 — Adversarial: enabling the flags does not corrupt finite outputs
// ===========================================================================
// Rule #12 (Adversarial Input Hardening): the new code path must not
// produce NaN/Inf on any well-formed state, and must not amplify input
// noise to non-finite outputs. Inputs near zero (rest-at-launch) are the
// classical edge case for cross-product math.
TEST(EomCoriolisCentrifugal, Adversarial_AllOutputsFinite_AtRestEdgeCase) {
    const Vector3 origin_lla(0.5, 0.3, 100.0);   // realistic mid-latitude
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla, GravityModel::J2);
    cfg.enable_coriolis_force = true;
    cfg.enable_centrifugal_force = true;

    const RocketDynamics dyn(cfg);

    // Edge case 1: exactly at launch origin, at rest.
    StateDerivative d_rest;
    evaluate_at_rest(dyn, Vector3::Zero(), Vector3::Zero(), d_rest);
    for (int i = 0; i < 13; ++i) {
        EXPECT_TRUE(std::isfinite(d_rest(i)))
            << "Rest-at-origin index " << i << " produced non-finite output.";
    }

    // Edge case 2: very small numbers (sub-meter, sub-mm/s).
    StateDerivative d_small;
    evaluate_at_rest(dyn, Vector3(1e-6, -2e-6, 3e-7),
                     Vector3(-1e-9, 1e-9, -1e-10), d_small);
    for (int i = 0; i < 13; ++i) {
        EXPECT_TRUE(std::isfinite(d_small(i)))
            << "Sub-meter index " << i << " produced non-finite output.";
    }

    // Edge case 3: realistic high-altitude long-range cruise (200 km up,
    // Mach 5 horizontal). Should produce finite, bounded accelerations.
    StateDerivative d_cruise;
    evaluate_at_rest(dyn, Vector3(0.0, 0.0, -200000.0),
                     Vector3(1700.0, 0.0, 0.0), d_cruise);
    for (int i = 0; i < 13; ++i) {
        EXPECT_TRUE(std::isfinite(d_cruise(i)))
            << "Cruise index " << i << " produced non-finite output.";
        // Sanity envelope: no individual derivative should be insane
        // (Rule #32-style physical envelope spot-check). At 200 km / Mach 5,
        // total acceleration should easily fit within 100 m/s² (~10 g).
        if (i >= 3 && i <= 5) {
            EXPECT_LT(std::abs(d_cruise(i)), 100.0)
                << "Cruise vel_dot index " << i << " exceeded 100 m/s²: "
                << d_cruise(i);
        }
    }
}

// ===========================================================================
// Test 7 — Coriolis magnitude matches Stengel §3.3 closed form
// ===========================================================================
// For a body moving with velocity (V_N, 0, 0) [pure North] at latitude φ on
// the surface, the Coriolis acceleration on the East axis is +2·Ω·V_N·sin(φ)
// (deflects East in the Northern hemisphere, "to the right" of motion).
// At lat = 45°, this is √2·Ω·V_N. This anchors the implementation against a
// textbook formula.
TEST(EomCoriolisCentrifugal, Coriolis_NorthwardMotion_Mid_Latitude_Magnitude) {
    const Scalar lat_rad = M_PI / 4.0;  // 45° N
    const Vector3 origin_lla(lat_rad, 0.0, 0.0);
    RocketDynamicsConfig cfg = make_legacy_config(origin_lla,
                                                  GravityModel::Constant);
    cfg.enable_coriolis_force = true;

    const RocketDynamics dyn(cfg);

    const Scalar v_north_m_s = 500.0;
    const Vector3 vel_ned(v_north_m_s, 0.0, 0.0);
    StateDerivative deriv;
    evaluate_at_rest(dyn, Vector3::Zero(), vel_ned, deriv);

    // Closed form: a_E = 2·Ω·V_N·sin(φ). The Down component also has a
    // -2·Ω·V_N·cos(φ) contribution we don't check here.
    const Scalar a_east_expected = 2.0 * OMEGA_E * v_north_m_s
                                   * std::sin(lat_rad);

    // Subtract the legacy baseline to isolate the Coriolis contribution.
    RocketDynamicsConfig cfg_legacy = cfg;
    cfg_legacy.enable_coriolis_force = false;
    StateDerivative deriv_legacy;
    evaluate_at_rest(RocketDynamics(cfg_legacy), Vector3::Zero(), vel_ned,
                     deriv_legacy);

    const Scalar a_east_actual = deriv(4) - deriv_legacy(4);
    EXPECT_NEAR(a_east_actual, a_east_expected, 1e-10)
        << "Northward motion at 45°N should produce a_E = √2·Ω·V_N eastward.";
}
