// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-MASS-001
// CATEGORY: design_only (host-only test of flight_essential MassPropertiesModel)
//
// test_physics_mass_time_varying.cpp — J-PHYS.H4 (2026-06-06)
//
// Closes physics-coverage gap #4 (MassPropertiesModel time-varying
// layer of the J-PHYS.H..N "remaining 80%" sweep).
//
// Five invariants:
//   1. MASS DECREASES MONOTONICALLY during burn (Δm/Δt ≤ 0).
//   2. MASS CONSERVATION: m(t=0) − m(t=burnout) ≈ propellant_mass.
//   3. CG SHIFT IS MONOTONIC (with the linear/gamma curve, CG moves
//      smoothly from full-tank to empty as propellant burns).
//   4. INERTIA INTERPOLATION END-POINT EXACT: I(t=0) == I_full and
//      I(t=burnout) == I_empty (rule out off-by-one errors).
//   5. POST-BURNOUT STATE: m, CG, I are constant for t > burnout
//      (no extrapolation drift).
//
// References (Rule #19 baseline anchors):
//   Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed, §4.2
//     (propellant burn rate + mass tracking).

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/mass_properties.hpp"

using jihad::Matrix3;
using jihad::Scalar;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::MassThrustCurve;
using jihad::dynamics::StagePropertiesConfig;

namespace {

// Build a single-stage MPM with a known propellant burn from t=0 to t=10s.
//   m_dry = 5.0 kg, m_prop = 3.0 kg, thrust = const 100 N for 10 s
//   ⇒ Total impulse = 1000 N·s
//   ⇒ mdot = 3.0/10 = 0.30 kg/s (the auto-generated curve)
//   ⇒ Isp = 100/(0.30 * 9.80665) ≈ 33.99 s
//   ⇒ CG_full = 1.10, CG_empty = 0.90 (CG moves forward as propellant burns)
//   ⇒ Ixx_full = 1.0, Ixx_empty = 0.8, etc.
MassPropertiesModel make_single_stage() {
    StagePropertiesConfig s;
    s.stage_id = 1;
    s.name = "Stage1";
    s.mass_dry = 5.0;
    s.mass_propellant = 3.0;
    s.Ixx_full = 1.0;  s.Ixx_empty = 0.8;
    s.Iyy_full = 2.0;  s.Iyy_empty = 1.6;
    s.Izz_full = 2.0;  s.Izz_empty = 1.6;
    s.xcg_full = 1.10;
    s.xcg_empty = 0.90;
    s.burn_time = 10.0;
    s.has_motor = true;
    s.has_fins = true;
    s.inertia_gamma = 1.0;

    // Constant 100 N thrust for 10 s = 1000 N·s impulse.
    auto curve = std::make_shared<MassThrustCurve>(
        std::vector<Scalar>{0.0, 10.0},
        std::vector<Scalar>{100.0, 100.0},
        std::nullopt,
        /*propellant_mass=*/3.0);
    s.thrust_curve = std::move(curve);

    MassPropertiesConfig cfg;
    cfg.stages = {s};
    return MassPropertiesModel(cfg);
}

}  // namespace

// ===========================================================================
// TEST 1 — Mass decreases monotonically during burn, then stays constant.
// ===========================================================================
TEST(PhysicsMassTimeVarying, MassMonotonicallyDecreasesDuringBurn) {
    auto mp = make_single_stage();

    Scalar m_prev = mp.get_mass(0.0);
    EXPECT_NEAR(m_prev, 8.0, 1e-6)
        << "Initial mass should be m_dry + m_prop = 8.0 kg; got " << m_prev;

    constexpr Scalar dt = 0.1;
    for (Scalar t = dt; t <= 10.0; t += dt) {
        const Scalar m = mp.get_mass(t);
        EXPECT_LE(m, m_prev + 1e-9)
            << "Mass should be monotonically decreasing during burn; "
            << "at t=" << t << ", m=" << m << " > previous " << m_prev;
        m_prev = m;
    }
}

// ===========================================================================
// TEST 2 — Mass conservation: total propellant burned = m_propellant.
// ===========================================================================
TEST(PhysicsMassTimeVarying, MassConservationFromIgnitionToBurnout) {
    auto mp = make_single_stage();

    const Scalar m_initial = mp.get_mass(0.0);
    const Scalar m_burnout = mp.get_mass(10.0);
    const Scalar propellant_burned = m_initial - m_burnout;

    EXPECT_NEAR(propellant_burned, 3.0, 1e-3)
        << "Propellant burned = " << propellant_burned
        << " kg, expected 3.0 kg (mass_propellant). "
           "Mass-flow integration regression.";

    // Final mass = dry mass exactly.
    EXPECT_NEAR(m_burnout, 5.0, 1e-3)
        << "Burnout mass should be m_dry = 5.0 kg; got " << m_burnout;
}

// ===========================================================================
// TEST 3 — CG shifts monotonically from full-tank to empty.
//
// With xcg_full=1.10 and xcg_empty=0.90, CG should move from 1.10 → 0.90
// monotonically as propellant burns.
// ===========================================================================
TEST(PhysicsMassTimeVarying, CgShiftIsMonotonicDuringBurn) {
    auto mp = make_single_stage();

    const Scalar cg0 = mp.get_cg_location(0.0);
    const Scalar cg_end = mp.get_cg_location(10.0);

    // The CG reported by get_cg_location depends on the model's combined
    // (stage + propellant + dry) interpolation. We expect:
    //   * cg0 is closer to xcg_full
    //   * cg_end is closer to xcg_empty
    //   * cg_end is FORWARD of cg0 (because xcg_empty < xcg_full)
    EXPECT_LT(cg_end, cg0)
        << "CG should move FORWARD as propellant burns "
           "(xcg_full=1.10 > xcg_empty=0.90); got cg(0)=" << cg0
        << ", cg(10)=" << cg_end;

    // Monotonic check.
    Scalar cg_prev = cg0;
    constexpr Scalar dt = 0.1;
    for (Scalar t = dt; t <= 10.0; t += dt) {
        const Scalar cg = mp.get_cg_location(t);
        EXPECT_LE(cg, cg_prev + 1e-6)
            << "CG should monotonically decrease (move forward) during burn; "
            << "at t=" << t << ", cg=" << cg << " > previous " << cg_prev;
        cg_prev = cg;
    }
}

// ===========================================================================
// TEST 4 — Inertia at t=0 matches I_full and at t=burnout matches I_empty.
//
// End-point exactness: catches off-by-one in the interpolation or
// wrong-direction sign in the fraction calculation.
// ===========================================================================
TEST(PhysicsMassTimeVarying, InertiaEndpointsExact) {
    auto mp = make_single_stage();

    const Matrix3 I0 = mp.get_inertia_matrix(0.0);
    const Matrix3 I_end = mp.get_inertia_matrix(10.0);

    EXPECT_NEAR(I0(0, 0), 1.0, 1e-3)
        << "Ixx(t=0) should be Ixx_full = 1.0; got " << I0(0, 0);
    EXPECT_NEAR(I0(1, 1), 2.0, 1e-3)
        << "Iyy(t=0) should be Iyy_full = 2.0; got " << I0(1, 1);
    EXPECT_NEAR(I0(2, 2), 2.0, 1e-3)
        << "Izz(t=0) should be Izz_full = 2.0; got " << I0(2, 2);

    EXPECT_NEAR(I_end(0, 0), 0.8, 1e-3)
        << "Ixx(burnout) should be Ixx_empty = 0.8; got " << I_end(0, 0);
    EXPECT_NEAR(I_end(1, 1), 1.6, 1e-3)
        << "Iyy(burnout) should be Iyy_empty = 1.6.";
    EXPECT_NEAR(I_end(2, 2), 1.6, 1e-3)
        << "Izz(burnout) should be Izz_empty = 1.6.";

    // Off-diagonal terms should be zero (we set Ixy/Ixz/Iyz = 0).
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            if (i == j) continue;
            EXPECT_NEAR(I0(i, j), 0.0, 1e-9);
            EXPECT_NEAR(I_end(i, j), 0.0, 1e-9);
        }
    }
}

// ===========================================================================
// TEST 5 — Post-burnout mass + CG + inertia are constant.
//
// After burnout, no propellant remains to be burned; everything must
// freeze at the empty-tank values. Catches an extrapolation regression.
// ===========================================================================
TEST(PhysicsMassTimeVarying, PostBurnoutStateIsConstant) {
    auto mp = make_single_stage();

    const Scalar m_burnout = mp.get_mass(10.0);
    const Scalar cg_burnout = mp.get_cg_location(10.0);
    const Matrix3 I_burnout = mp.get_inertia_matrix(10.0);

    // Sample at t = 15, 30, 100 s — all should match burnout exactly.
    for (Scalar t : {15.0, 30.0, 100.0}) {
        const Scalar m = mp.get_mass(t);
        const Scalar cg = mp.get_cg_location(t);
        const Matrix3 I = mp.get_inertia_matrix(t);

        EXPECT_NEAR(m, m_burnout, 1e-9)
            << "Mass at t=" << t << " differs from burnout: " << m
            << " vs " << m_burnout << " (extrapolation regression).";
        EXPECT_NEAR(cg, cg_burnout, 1e-9)
            << "CG at t=" << t << " differs from burnout: " << cg
            << " vs " << cg_burnout;
        for (int i = 0; i < 3; ++i) {
            EXPECT_NEAR(I(i, i), I_burnout(i, i), 1e-9)
                << "I[" << i << "][" << i << "] at t=" << t
                << " differs from burnout.";
        }
    }
}
