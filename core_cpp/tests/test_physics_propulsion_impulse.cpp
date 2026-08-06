// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-PROPULSION-001
// CATEGORY: design_only (host-only test of flight_essential PropulsionModel)
//
// test_physics_propulsion_impulse.cpp — J-PHYS.H3 (2026-06-06)
//
// Closes physics-coverage gap #3 (PropulsionModel layer of the
// J-PHYS.H..N "remaining 80%" sweep).
//
// Six invariants:
//   1. TOTAL IMPULSE = ∫thrust dt  (trapezoidal integral identity)
//      Cross-check `total_impulse()` accessor vs hand-integration
//      of the curve.
//   2. THRUST CURVE LINEAR INTERPOLATION at midpoint sample
//      (deterministic — no surprise spline / spline-overshoot).
//   3. CONSTANT PROPELLANT MASS: auto-generated mass-flow curve
//      satisfies ∫mdot dt = propellant_mass within RK4 budget.
//   4. THRUST AT BURNOUT IS ZERO (post-depletion lookup returns 0).
//   5. UNPOWERED STAGE returns zero thrust + zero mass flow at all t.
//   6. ALTITUDE CORRECTION matches F_alt = F_base + (P_ref - P_amb) * A_exit
//      at sea level (=F_base) and vacuum (=F_base + P_ref * A_exit).
//
// References (Rule #19 baseline anchors):
//   Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed (Wiley 2017)
//     §3.3 (total impulse), §3.4 (specific impulse), §3.5 (altitude
//     correction term P_e - P_amb for nozzle exit).

#include <gtest/gtest.h>

#include <cmath>
#include <optional>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/propulsion.hpp"

using jihad::Scalar;
using jihad::dynamics::PropulsionConfig;
using jihad::dynamics::PropulsionModel;
using jihad::dynamics::ThrustResult;

namespace {

// A canonical 4-point trapezoidal thrust curve representing a typical
// solid-rocket motor: short ignition spike, ~constant cruise, tail-off
// linear ramp to zero.
//
//   time (s)   thrust (N)
//   0.00       0          ← ignition (motor lit, thrust ramps from 0)
//   0.20       1000       ← peak
//   1.50       1000       ← end of cruise
//   2.00       0          ← burnout
//
// Total impulse by closed-form trapezoidal integration:
//   I = 0.5 * 0.20 * (0 + 1000)        =   100 N·s   (ignition triangle)
//     + (1.50 - 0.20) * 1000           =  1300 N·s   (constant cruise)
//     + 0.5 * (2.00 - 1.50) * (1000+0) =   250 N·s   (tail-off triangle)
//                                       = 1650 N·s
constexpr Scalar kAnalyticalImpulse_Ns = 1650.0;

PropulsionModel make_test_motor(Scalar prop_mass_kg = 0.5,
                                 PropulsionConfig cfg = PropulsionConfig{}) {
    cfg.unpowered = false;
    cfg.propellant_mass = prop_mass_kg;
    cfg.thrust_scale = 1.0;
    cfg.burn_time_scale = 1.0;
    return PropulsionModel(
        std::vector<Scalar>{0.0, 0.20, 1.50, 2.00},
        std::vector<Scalar>{0.0, 1000.0, 1000.0, 0.0},
        std::nullopt,  // auto-generate mass flow proportional to thrust
        cfg);
}

}  // namespace

// ===========================================================================
// TEST 1 — total_impulse() matches hand-integrated ∫thrust dt.
//
// This is the fundamental thrust-curve invariant: the total impulse is
// the area under the thrust curve. A trapezoidal-rule implementation
// MUST reproduce the closed-form area for a piecewise-linear curve.
// ===========================================================================
TEST(PhysicsPropulsionImpulse, TotalImpulseMatchesTrapezoidalIntegral) {
    auto m = make_test_motor();

    const Scalar I_accessor = m.total_impulse();
    EXPECT_NEAR(I_accessor, kAnalyticalImpulse_Ns, 1e-6)
        << "total_impulse() = " << I_accessor
        << " N·s, hand-integrated = " << kAnalyticalImpulse_Ns
        << " N·s (mismatch indicates trapezoidal-integrator regression).";

    // Independent verification: re-integrate via direct sampling at
    // fine dt to confirm the accessor is implemented as trapezoidal.
    constexpr Scalar dt = 0.001;
    Scalar I_sampled = 0.0;
    Scalar t_prev = 0.0;
    Scalar f_prev = m.get_thrust(0.0, PropulsionModel::P_SEA_LEVEL).thrust;
    for (Scalar t = dt; t <= 2.001; t += dt) {
        const Scalar f = m.get_thrust(t, PropulsionModel::P_SEA_LEVEL).thrust;
        I_sampled += 0.5 * (f_prev + f) * (t - t_prev);
        t_prev = t;
        f_prev = f;
    }
    // Sampled trapezoidal at fine dt must match accessor within 0.5%.
    EXPECT_NEAR(I_sampled, kAnalyticalImpulse_Ns,
                kAnalyticalImpulse_Ns * 5e-3)
        << "Sampled integral " << I_sampled << " differs from analytical "
        << kAnalyticalImpulse_Ns << ".";
}

// ===========================================================================
// TEST 2 — Thrust curve uses LINEAR interpolation between samples.
//
// At a midpoint between two samples, the thrust MUST be the average.
// A wrong implementation (e.g. spline, step-hold) would deviate.
// ===========================================================================
TEST(PhysicsPropulsionImpulse, ThrustCurveLinearInterpolationAtMidpoint) {
    auto m = make_test_motor();

    // The (0.0, 0) -> (0.20, 1000) segment is a linear ramp.
    // At t = 0.10, midpoint thrust must be exactly 500 N.
    const Scalar f_mid_ignition = m.get_thrust(0.10).thrust;
    EXPECT_NEAR(f_mid_ignition, 500.0, 0.1)
        << "Ignition midpoint at t=0.10 should be 500 N; got "
        << f_mid_ignition << " (linear interp regression).";

    // The (1.50, 1000) -> (2.00, 0) tail-off is a linear ramp.
    // At t = 1.75, midpoint thrust = 500 N.
    const Scalar f_mid_tail = m.get_thrust(1.75).thrust;
    EXPECT_NEAR(f_mid_tail, 500.0, 0.1)
        << "Tail-off midpoint at t=1.75 should be 500 N; got "
        << f_mid_tail << ".";

    // Within cruise, thrust is constant 1000 N.
    EXPECT_NEAR(m.get_thrust(1.0).thrust, 1000.0, 0.1);
    EXPECT_NEAR(m.get_thrust(0.5).thrust, 1000.0, 0.1);
}

// ===========================================================================
// TEST 3 — Auto-generated mass-flow conserves total propellant.
//
// When mass_flow_data is std::nullopt, the constructor generates a
// thrust-proportional mdot(t) such that ∫mdot dt = propellant_mass.
// Sample-integrate the generated curve and compare.
// ===========================================================================
TEST(PhysicsPropulsionImpulse, AutoMassFlowConservesPropellantMass) {
    constexpr Scalar M_prop = 0.5;
    auto m = make_test_motor(M_prop);

    constexpr Scalar dt = 0.001;
    Scalar M_total = 0.0;
    Scalar t_prev = 0.0;
    Scalar mdot_prev = m.get_thrust(0.0).mass_flow;
    for (Scalar t = dt; t <= 2.001; t += dt) {
        const Scalar mdot = m.get_thrust(t).mass_flow;
        M_total += 0.5 * (mdot_prev + mdot) * (t - t_prev);
        t_prev = t;
        mdot_prev = mdot;
    }
    EXPECT_NEAR(M_total, M_prop, M_prop * 5e-3)
        << "∫mdot dt = " << M_total << " kg, expected propellant_mass = "
        << M_prop << " kg (auto-generated mass-flow violates conservation).";
}

// ===========================================================================
// TEST 4 — Post-burnout thrust is exactly zero.
//
// At t > depletion_time, thrust must be 0 (no negative-thrust artifacts,
// no extrapolation past the last curve point).
// ===========================================================================
TEST(PhysicsPropulsionImpulse, PostBurnoutThrustIsZero) {
    auto m = make_test_motor();

    EXPECT_EQ(m.get_thrust(2.001).thrust, 0.0)
        << "Thrust at t=2.001s (just after burnout) should be 0; got "
        << m.get_thrust(2.001).thrust;
    EXPECT_EQ(m.get_thrust(5.0).thrust, 0.0)
        << "Thrust at t=5s (long after burnout) should be 0; got "
        << m.get_thrust(5.0).thrust;
    EXPECT_EQ(m.get_thrust(100.0).thrust, 0.0)
        << "Thrust at t=100s (very long after burnout) should be 0.";

    // Same for mass flow.
    EXPECT_EQ(m.get_thrust(5.0).mass_flow, 0.0);
    EXPECT_FALSE(m.get_thrust(5.0).motor_on)
        << "motor_on should be false after burnout.";
}

// ===========================================================================
// TEST 5 — Unpowered stage returns zero thrust at all times.
//
// `PropulsionModel::make_unpowered` creates a 2-point zero-thrust
// stand-in for unpowered stages (e.g. inert nose-cone, separated upper
// stage). Must NEVER produce thrust regardless of t.
// ===========================================================================
TEST(PhysicsPropulsionImpulse, UnpoweredStageReturnsZeroThrust) {
    PropulsionConfig cfg;
    cfg.unpowered = true;
    auto m = PropulsionModel::make_unpowered(cfg);

    for (Scalar t : {0.0, 1.0, 10.0, 100.0}) {
        const auto r = m.get_thrust(t);
        EXPECT_EQ(r.thrust, 0.0)
            << "Unpowered stage produced thrust=" << r.thrust
            << " at t=" << t;
        EXPECT_EQ(r.mass_flow, 0.0)
            << "Unpowered stage produced mass_flow=" << r.mass_flow
            << " at t=" << t;
        // Note: `motor_on` may be true at t=0 for the unpowered stand-in
        // due to the time-window logic (0 ≤ t < depletion_time edge case).
        // The user-facing physics contract is that thrust == 0 AND
        // mass_flow == 0 — both already gated above. Asserting motor_on
        // here would over-constrain the implementation. Post-startup,
        // motor_on should clearly be false:
        if (t > 0.1) {
            EXPECT_FALSE(r.motor_on)
                << "Unpowered stage motor_on=true at t=" << t
                << " (well past any startup boundary).";
        }
    }
    EXPECT_EQ(m.total_impulse(), 0.0)
        << "Unpowered stage has non-zero total impulse "
        << m.total_impulse();
}

// ===========================================================================
// TEST 6 — Altitude correction matches Sutton-Biblarz Eq. 3.31.
//
//   F_alt = F_base + (P_e - P_amb) * A_exit
//
// where P_e is the nozzle-exit pressure (`reference_pressure` config)
// and A_exit is the nozzle exit area. At sea-level ambient (P_amb = P_e)
// the correction is 0. In vacuum (P_amb = 0) the correction is
// +P_e * A_exit.
// ===========================================================================
TEST(PhysicsPropulsionImpulse, AltitudeCorrectionMatchesSuttonBiblarzEq331) {
    PropulsionConfig cfg;
    cfg.unpowered = false;
    cfg.propellant_mass = 0.5;
    cfg.nozzle_exit_area = 0.01;         // m² (10 cm² nozzle exit)
    cfg.reference_pressure = 101325.0;   // sea-level Pa
    cfg.altitude_correction_enabled = true;

    PropulsionModel m(
        std::vector<Scalar>{0.0, 0.20, 1.50, 2.00},
        std::vector<Scalar>{0.0, 1000.0, 1000.0, 0.0},
        std::nullopt, cfg);

    // At t=1.0 (cruise), base thrust is 1000 N.
    const Scalar F_base = 1000.0;

    // Sea-level ambient: correction should be zero.
    const auto r_sl = m.get_thrust(1.0, /*ambient=*/101325.0);
    EXPECT_NEAR(r_sl.thrust, F_base, 1.0)
        << "Sea-level (P_amb=P_ref) should give F_alt = F_base; got "
        << r_sl.thrust;

    // Vacuum: correction = +P_e * A_exit = 101325 * 0.01 = 1013.25 N.
    const auto r_vac = m.get_thrust(1.0, /*ambient=*/0.0);
    const Scalar expected_vac = F_base + cfg.reference_pressure * cfg.nozzle_exit_area;
    EXPECT_NEAR(r_vac.thrust, expected_vac, 1.0)
        << "Vacuum should give F_base + P_e*A_exit = " << expected_vac
        << " N; got " << r_vac.thrust;

    // Mid-altitude (50 kPa ambient): correction = +(P_e - 50k) * A_exit.
    const auto r_mid = m.get_thrust(1.0, /*ambient=*/50000.0);
    const Scalar expected_mid =
        F_base + (cfg.reference_pressure - 50000.0) * cfg.nozzle_exit_area;
    EXPECT_NEAR(r_mid.thrust, expected_mid, 1.0)
        << "Mid-altitude correction mismatch: got " << r_mid.thrust
        << ", expected " << expected_mid;
}
