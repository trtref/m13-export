// SPDX-License-Identifier: Apache-2.0
// @req SR-DSN-MULTISTAGE-001
// CATEGORY: design_only (host-only test of flight_essential MassPropertiesModel)
//
// test_physics_staging_dynamics.cpp — J-PHYS.H6 (2026-06-06)
//
// Closes physics-coverage gap #6 (staging dynamics layer of the
// J-PHYS.H..N "remaining 80%" sweep).
//
// Five invariants over multi-stage mass evolution:
//   1. MASS DROP AT SEPARATION equals the separated stage's dry mass.
//   2. POST-SEPARATION CG matches the upper-stage CG (NOT a weighted
//      average that "remembers" the separated lower stage).
//   3. POST-SEPARATION INERTIA matches the upper stage's inertia
//      (catches a regression that keeps the lower stage's I in the
//      tensor).
//   4. SEPARATION TIMING is respected (the discontinuity happens at
//      exactly the configured burnout time, not earlier / later).
//   5. PRE-SEPARATION MASS HISTORY is continuous (no spurious mass
//      jumps in the lower-stage burn phase).
//
// References (Rule #19 baseline anchors):
//   Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed §4.4
//     (multistage rockets: cold/hot staging mass discontinuity).
//   Curtis, "Orbital Mechanics for Engineering Students" 4th ed §11.7
//     (staging dynamics in vacuum).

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
using jihad::dynamics::SeparationMode;
using jihad::dynamics::SeparationTrigger;
using jihad::dynamics::StagePropertiesConfig;

namespace {

// Two-stage rocket:
//   Stage 1 (booster):  m_dry = 20 kg, m_prop = 10 kg, burn 5 s, then separates.
//   Stage 2 (upper):    m_dry =  5 kg, m_prop =  5 kg, burn 5 s, then exhausted.
//
// Total initial: 20 + 10 + 5 + 5 = 40 kg.
// After stage-1 burn:    20 + 0 + 5 + 5 = 30 kg.
// After stage-1 separation (drop 20 kg dry):  0 + 0 + 5 + 5 = 10 kg.
// After stage-2 burn:    0 + 0 + 5 + 0 = 5 kg.
MassPropertiesModel make_two_stage() {
    // ---- Stage 1: booster ----
    StagePropertiesConfig s1;
    s1.stage_id = 1;
    s1.name = "Booster";
    s1.mass_dry = 20.0;
    s1.mass_propellant = 10.0;
    s1.Ixx_full = 1.0;  s1.Ixx_empty = 0.8;
    s1.Iyy_full = 5.0;  s1.Iyy_empty = 4.0;
    s1.Izz_full = 5.0;  s1.Izz_empty = 4.0;
    s1.xcg_full = 1.50;
    s1.xcg_empty = 1.40;
    s1.burn_time = 5.0;
    s1.has_motor = true;
    s1.has_fins = true;
    s1.separation_trigger = SeparationTrigger::Burnout;
    s1.separation_mode = SeparationMode::Cold;
    s1.inertia_gamma = 1.0;
    auto curve1 = std::make_shared<MassThrustCurve>(
        std::vector<Scalar>{0.0, 5.0},
        std::vector<Scalar>{200.0, 200.0},
        std::nullopt,
        /*propellant_mass=*/10.0);
    s1.thrust_curve = std::move(curve1);

    // ---- Stage 2: upper ----
    StagePropertiesConfig s2;
    s2.stage_id = 2;
    s2.name = "Upper";
    s2.mass_dry = 5.0;
    s2.mass_propellant = 5.0;
    s2.Ixx_full = 0.3;  s2.Ixx_empty = 0.2;
    s2.Iyy_full = 1.5;  s2.Iyy_empty = 1.0;
    s2.Izz_full = 1.5;  s2.Izz_empty = 1.0;
    s2.xcg_full = 0.50;
    s2.xcg_empty = 0.40;
    s2.burn_time = 5.0;
    s2.has_motor = true;
    s2.has_fins = false;
    s2.inertia_gamma = 1.0;
    auto curve2 = std::make_shared<MassThrustCurve>(
        std::vector<Scalar>{0.0, 5.0},
        std::vector<Scalar>{100.0, 100.0},
        std::nullopt,
        /*propellant_mass=*/5.0);
    s2.thrust_curve = std::move(curve2);

    MassPropertiesConfig cfg;
    cfg.stages = {s1, s2};
    return MassPropertiesModel(cfg);
}

}  // namespace

// ===========================================================================
// TEST 1 — Initial mass = sum of all stages.
// ===========================================================================
TEST(PhysicsStagingDynamics, InitialMassIsSumOfAllStages) {
    auto mp = make_two_stage();

    const Scalar m_initial = mp.get_mass(0.0);
    const Scalar m_expected = 20.0 + 10.0 + 5.0 + 5.0;  // = 40 kg

    EXPECT_NEAR(m_initial, m_expected, 1e-6)
        << "Initial mass = " << m_initial
        << " kg, expected " << m_expected
        << " kg (sum of dry + propellant for both stages).";

    EXPECT_EQ(mp.num_stages(), 2);
    EXPECT_EQ(mp.current_stage_idx(), 0);
}

// ===========================================================================
// TEST 2 — Pre-separation mass history is continuous + monotonically
// decreasing during stage-1 burn.
// ===========================================================================
TEST(PhysicsStagingDynamics, PreSeparationMassHistoryContinuous) {
    auto mp = make_two_stage();

    Scalar m_prev = mp.get_mass(0.0);
    constexpr Scalar dt = 0.05;
    for (Scalar t = dt; t < 5.0; t += dt) {
        const Scalar m = mp.get_mass(t);
        // Monotonic.
        EXPECT_LE(m, m_prev + 1e-9)
            << "Mass non-monotonic at t=" << t
            << ": " << m << " > previous " << m_prev;
        // No spurious jumps > 1 kg between adjacent samples (mdot ~ 2 kg/s
        // × 0.05 s = 0.1 kg per step typical).
        EXPECT_LT(std::abs(m_prev - m), 1.0)
            << "Mass jumped by " << (m_prev - m) << " kg between "
            << (t - dt) << " and " << t << " (continuous integration broken).";
        m_prev = m;
    }
}

// ===========================================================================
// TEST 3 — Separation drops the lower stage's DRY mass exactly.
//
// Mass just before t=5 (end of stage 1 burn): 20 + 0 + 5 + 5 = 30 kg.
// After execute_separation, mass should be:    0 +  0 + 5 + 5 = 10 kg.
// Drop = 20 kg = stage1.mass_dry.
// ===========================================================================
TEST(PhysicsStagingDynamics, SeparationDropsLowerStageDryMass) {
    auto mp = make_two_stage();

    // Sample mass at t = 4.999 (just before burnout).
    const Scalar m_pre_burnout = mp.get_mass(4.999);
    EXPECT_NEAR(m_pre_burnout, 30.0, 0.2)
        << "Mass just before stage-1 burnout should be "
        << "(20 dry + ~0 prop) + 5 + 5 = 30 kg; got " << m_pre_burnout;

    // Execute the separation at burnout time.
    const bool separated = mp.execute_separation(5.0);
    EXPECT_TRUE(separated)
        << "execute_separation at burnout time should succeed.";

    // After separation, mass should be just the upper stage = 10 kg.
    const Scalar m_post = mp.get_mass(5.0);
    EXPECT_NEAR(m_post, 10.0, 1e-3)
        << "Post-separation mass should be upper stage = 5 + 5 = 10 kg; "
        << "got " << m_post << ". Difference = "
        << (m_post - 10.0) << " kg.";

    EXPECT_EQ(mp.current_stage_idx(), 1)
        << "After separation, current stage should be 1 (upper).";
}

// ===========================================================================
// TEST 4 — Post-separation CG is the upper stage's CG (not a weighted
// average that "remembers" the dropped stage).
// ===========================================================================
TEST(PhysicsStagingDynamics, PostSeparationCgIsUpperStageOnly) {
    auto mp = make_two_stage();
    mp.execute_separation(5.0);

    const Scalar cg_post = mp.get_cg_location(5.0);

    // Upper stage CG at full propellant = 0.50 m.
    EXPECT_NEAR(cg_post, 0.50, 0.05)
        << "Post-separation CG should be upper-stage xcg_full = 0.50 m; "
        << "got " << cg_post << " m. A wrong implementation might "
        << "average with the dropped stage's CG = 1.50 m, giving a CG "
        << "around 1.0 m.";
}

// ===========================================================================
// TEST 5 — Post-separation inertia matches the upper stage only.
//
// Upper stage Ixx_full = 0.3 kg·m², Iyy_full = Izz_full = 1.5 kg·m².
// The dropped booster's I (1.0, 5.0, 5.0) must NOT contribute to the
// post-separation inertia tensor.
// ===========================================================================
TEST(PhysicsStagingDynamics, PostSeparationInertiaIsUpperStageOnly) {
    auto mp = make_two_stage();
    mp.execute_separation(5.0);

    const Matrix3 I_post = mp.get_inertia_matrix(5.0);

    EXPECT_NEAR(I_post(0, 0), 0.3, 0.05)
        << "Post-separation Ixx should be upper stage's Ixx_full = 0.3; "
        << "got " << I_post(0, 0) << ". If implementation accidentally "
           "summed booster Ixx=1.0, would be ~1.3.";
    EXPECT_NEAR(I_post(1, 1), 1.5, 0.05)
        << "Post-separation Iyy should be upper stage's Iyy_full = 1.5; "
        << "got " << I_post(1, 1);
    EXPECT_NEAR(I_post(2, 2), 1.5, 0.05);
}

// ===========================================================================
// TEST 6 — check_separation enforces burnout-timing discipline.
//
// API contract: `execute_separation(t)` is fire-and-forget (just runs
// the separation logic). The TIMING gate lives in `check_separation(t)`
// which returns true only when the separation trigger has fired. This
// test verifies that the caller can RELY ON `check_separation` to refuse
// premature separation requests.
// ===========================================================================
TEST(PhysicsStagingDynamics, CheckSeparationEnforcesBurnoutTiming) {
    auto mp = make_two_stage();

    // Stage 1 burns until t=5, so check_separation should return false
    // BEFORE that and true AT/AFTER it (SeparationTrigger::Burnout).
    EXPECT_FALSE(mp.check_separation(0.0))
        << "check_separation at t=0 should be false (stage 1 just lit).";
    EXPECT_FALSE(mp.check_separation(2.0))
        << "check_separation at t=2 should be false (stage 1 still burning).";
    EXPECT_FALSE(mp.check_separation(4.9))
        << "check_separation at t=4.9 should be false (just before burnout).";

    // At t=5 (burnout), check_separation should return true.
    EXPECT_TRUE(mp.check_separation(5.0))
        << "check_separation at t=5 (burnout time) should be true.";
    EXPECT_TRUE(mp.check_separation(10.0))
        << "check_separation after burnout should still be true.";
}
