// SPDX-License-Identifier: Apache-2.0
// test_propulsion_multipliers.cpp — Phase 17 N full (J-MC.PROPULSION.1)
//
// GoogleTest coverage for the Monte Carlo dispersion multipliers added to
// PropulsionConfig: `isp_multiplier` (scales thrust only, leaves mass_flow
// untouched so effective Isp = F / (m_dot · g0) tracks the multiplier
// directly) and `burn_duration_multiplier` (gates both thrust and
// motor_on to zero once the stage clock crosses
// `burn_time * burn_duration_multiplier`).
//
// Rule #20 compliance: default multipliers (1.0) MUST be byte-identical
// to the pre-multiplier evaluate() path — the `NoFault_*` and
// `*_OneZero_BitExactBaseline` tests pin that invariant.
//
// Rule #34 note: `isp_multiplier` is the simplest operator-authored Isp
// dispersion — thrust scales, mass_flow stays put. The small
// chamber-pressure feedback a real motor exhibits when Isp drifts is
// NOT modelled here; the gap is documented in
// APPROXIMATION_REGISTRY.yaml.

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <vector>

#include "jihad/dynamics/propulsion.hpp"
#include "jihad/dynamics/propulsion_source.hpp"

using jihad::dynamics::PropulsionConfig;
using jihad::dynamics::PropulsionInputs;
using jihad::dynamics::PropulsionModel;
using jihad::dynamics::ThrustResult;

// ===========================================================================
// Helpers
// ===========================================================================
namespace {

// Square-plateau / triangle-tail curve:
//   t: 0, 1, 2, 3 s ;  thrust: 1000, 1000, 1000, 0 N
//   total_impulse = 2500 N·s
//   burn_time     = 2.9 s   (find_burn_time returns the linear-interpolated
//                            crossing of 10 % of peak)
//   depletion_time = 3.0 s
// With propellant_mass = 8 kg and no explicit mass_flow data, the model
// builds mass_flow_data = thrust * (8 / 2500) = thrust * 0.0032 kg/s.
constexpr double kPropellantMass = 8.0;

PropulsionModel build_model(double isp_multiplier = 1.0,
                            double burn_duration_multiplier = 1.0) {
    PropulsionConfig cfg;
    cfg.propellant_mass = kPropellantMass;
    cfg.isp_multiplier = isp_multiplier;
    cfg.burn_duration_multiplier = burn_duration_multiplier;
    return PropulsionModel({0.0, 1.0, 2.0, 3.0},
                           {1000.0, 1000.0, 1000.0, 0.0},
                           std::nullopt, cfg);
}

ThrustResult eval_at(const PropulsionModel& m, double t_s) {
    PropulsionInputs in;
    in.t_s = t_s;
    return m.evaluate(in);
}

::testing::AssertionResult ExpectBitsEqual(double actual, double expected) {
    std::uint64_t a_bits;
    std::uint64_t e_bits;
    std::memcpy(&a_bits, &actual, sizeof(a_bits));
    std::memcpy(&e_bits, &expected, sizeof(e_bits));
    if (a_bits == e_bits) return ::testing::AssertionSuccess();
    return ::testing::AssertionFailure()
           << "Bit-mismatch — actual=" << actual << " expected=" << expected;
}

}  // namespace

// ===========================================================================
// Rule #20 baseline — default multipliers must NOT change anything.
// ===========================================================================
TEST(PropulsionMultipliers, NoFault_BitExactWithoutMultipliers) {
    // Model A: multipliers come from the struct defaults.
    PropulsionConfig cfg_default;
    cfg_default.propellant_mass = kPropellantMass;
    PropulsionModel m_default({0.0, 1.0, 2.0, 3.0},
                              {1000.0, 1000.0, 1000.0, 0.0},
                              std::nullopt, cfg_default);
    // Model B: multipliers explicitly set to 1.0 — the same code path the
    // wizard takes when the operator leaves the dispersion knob at zero.
    auto m_explicit = build_model(/*isp=*/1.0, /*burn=*/1.0);

    for (double t : {0.5, 1.0, 1.5, 2.0, 2.5, 2.9, 3.0, 3.5, 5.0}) {
        SCOPED_TRACE("t=" + std::to_string(t));
        const ThrustResult def = eval_at(m_default, t);
        const ThrustResult expl = eval_at(m_explicit, t);
        const ThrustResult legacy = m_default.get_thrust(t);
        EXPECT_TRUE(ExpectBitsEqual(def.thrust, legacy.thrust));
        EXPECT_TRUE(ExpectBitsEqual(def.mass_flow, legacy.mass_flow));
        EXPECT_TRUE(ExpectBitsEqual(expl.thrust, legacy.thrust));
        EXPECT_TRUE(ExpectBitsEqual(expl.mass_flow, legacy.mass_flow));
        EXPECT_EQ(def.motor_on, legacy.motor_on);
        EXPECT_EQ(expl.motor_on, legacy.motor_on);
    }
}

// ===========================================================================
// isp_multiplier
// ===========================================================================
TEST(PropulsionMultipliers, IspMultiplier_OneZero_BitExactBaseline) {
    auto m = build_model(/*isp=*/1.0);
    for (double t : {0.5, 1.0, 1.5, 2.0, 2.5}) {
        SCOPED_TRACE("t=" + std::to_string(t));
        const ThrustResult e = eval_at(m, t);
        const ThrustResult legacy = m.get_thrust(t);
        EXPECT_TRUE(ExpectBitsEqual(e.thrust, legacy.thrust));
        EXPECT_TRUE(ExpectBitsEqual(e.mass_flow, legacy.mass_flow));
    }
}

TEST(PropulsionMultipliers,
     IspMultiplier_OnePointFive_ThrustScalesMassFlowUnchanged) {
    auto m_base = build_model(/*isp=*/1.0);
    auto m_high = build_model(/*isp=*/1.5);

    constexpr double t = 1.0;  // mid-plateau sample (1000 N nominal)
    const ThrustResult base = eval_at(m_base, t);
    const ThrustResult high = eval_at(m_high, t);

    ASSERT_GT(base.thrust, 0.0) << "Sanity: nominal thrust must be non-zero.";

    // Thrust scales 1.5× exactly (the implementation is a single `*=`).
    EXPECT_NEAR(high.thrust, base.thrust * 1.5, 1e-9);
    // mass_flow is left alone — that's the whole point of the model. Bits
    // must match.
    EXPECT_TRUE(ExpectBitsEqual(high.mass_flow, base.mass_flow));
    // Effective Isp = F / (m_dot · g0) — also scales 1.5× because the
    // numerator scales and the denominator is held.
    const double g0 = PropulsionModel::G0;
    if (high.mass_flow > 0.0) {
        EXPECT_NEAR(high.thrust / (high.mass_flow * g0),
                    base.specific_impulse * 1.5, 1e-9);
    }
}

TEST(PropulsionMultipliers,
     IspMultiplier_PointFive_ThrustScalesDownMassFlowUnchanged) {
    auto m_base = build_model(/*isp=*/1.0);
    auto m_low = build_model(/*isp=*/0.5);

    constexpr double t = 1.0;
    const ThrustResult base = eval_at(m_base, t);
    const ThrustResult low = eval_at(m_low, t);

    ASSERT_GT(base.thrust, 0.0);
    EXPECT_NEAR(low.thrust, base.thrust * 0.5, 1e-9);
    EXPECT_LT(low.thrust, base.thrust);  // sanity: actually went down
    EXPECT_TRUE(ExpectBitsEqual(low.mass_flow, base.mass_flow));
}

// ===========================================================================
// burn_duration_multiplier
// ===========================================================================
TEST(PropulsionMultipliers, BurnDurationMultiplier_OneZero_BitExactBaseline) {
    auto m = build_model(/*isp=*/1.0, /*burn=*/1.0);
    for (double t : {0.5, 1.0, 2.5, 2.9, 3.0, 3.5}) {
        SCOPED_TRACE("t=" + std::to_string(t));
        const ThrustResult e = eval_at(m, t);
        const ThrustResult legacy = m.get_thrust(t);
        EXPECT_TRUE(ExpectBitsEqual(e.thrust, legacy.thrust));
        EXPECT_TRUE(ExpectBitsEqual(e.mass_flow, legacy.mass_flow));
    }
}

TEST(PropulsionMultipliers,
     BurnDurationMultiplier_OnePointOne_ThrustZeroAfterExtended) {
    auto m_base = build_model();
    auto m_long = build_model(/*isp=*/1.0, /*burn=*/1.1);
    const double burn_time = m_base.burn_time();
    ASSERT_GT(burn_time, 0.0)
        << "Sanity: curve has non-zero burn_time (else gating is vacuous).";

    // Just past the extended gate → everything goes to zero.
    const double t_past = burn_time * 1.1 + 1e-3;
    const ThrustResult past = eval_at(m_long, t_past);
    EXPECT_DOUBLE_EQ(past.thrust, 0.0);
    EXPECT_DOUBLE_EQ(past.mass_flow, 0.0);
    EXPECT_FALSE(past.motor_on);

    // Just before the extended gate — still follows the underlying curve
    // (which is what the operator expects when they set multiplier > 1.0:
    // "let the burn play out, do not cut it short").
    const double t_before = burn_time * 1.1 - 1e-3;
    const ThrustResult before = eval_at(m_long, t_before);
    const ThrustResult legacy = m_long.get_thrust(t_before);
    EXPECT_TRUE(ExpectBitsEqual(before.thrust, legacy.thrust));
}

TEST(PropulsionMultipliers,
     BurnDurationMultiplier_PointNine_ThrustZeroAfterShortened) {
    auto m_base = build_model();
    auto m_short = build_model(/*isp=*/1.0, /*burn=*/0.9);
    const double burn_time = m_base.burn_time();
    ASSERT_GT(burn_time, 0.0);

    // Inside the shortened burn — multiplier must NOT touch the value.
    const double t_inside = burn_time * 0.9 - 1e-2;
    const ThrustResult inside = eval_at(m_short, t_inside);
    const ThrustResult base_inside = eval_at(m_base, t_inside);
    EXPECT_GT(inside.thrust, 0.0);
    EXPECT_TRUE(ExpectBitsEqual(inside.thrust, base_inside.thrust));
    EXPECT_TRUE(inside.motor_on);

    // Past the shortened gate — thrust is forced to zero even though the
    // unmultiplied curve still has thrust at this time (this is the
    // actually-interesting case for shortened-burn dispersion).
    const double t_past = burn_time * 0.9 + 1e-3;
    const ThrustResult past = eval_at(m_short, t_past);
    const ThrustResult base_past = eval_at(m_base, t_past);
    EXPECT_GT(base_past.thrust, 0.0)
        << "Sanity: unmultiplied curve still has thrust at t=" << t_past;
    EXPECT_DOUBLE_EQ(past.thrust, 0.0);
    EXPECT_DOUBLE_EQ(past.mass_flow, 0.0);
    EXPECT_FALSE(past.motor_on);
}

TEST(PropulsionMultipliers, BurnDurationMultiplier_MotorOnAlsoGated) {
    auto m_base = build_model();
    auto m_short = build_model(/*isp=*/1.0, /*burn=*/0.5);
    const double burn_time = m_base.burn_time();
    const double t_past = burn_time * 0.5 + 1e-3;

    const ThrustResult base_past = eval_at(m_base, t_past);
    const ThrustResult short_past = eval_at(m_short, t_past);
    EXPECT_TRUE(base_past.motor_on)
        << "Sanity: legacy motor still on (t < depletion_time).";
    EXPECT_FALSE(short_past.motor_on);
}

// ===========================================================================
// Composition: both multipliers compose without interference.
// ===========================================================================
TEST(PropulsionMultipliers, Composition_IspAndBurn_BothEffectsCompound) {
    auto m_base = build_model();
    auto m_combo = build_model(/*isp=*/1.2, /*burn=*/0.8);
    const double burn_time = m_base.burn_time();

    // Inside the shortened burn: ISP multiplier scales thrust, mass_flow
    // is untouched.
    const double t_inside = burn_time * 0.5;
    const ThrustResult base_inside = eval_at(m_base, t_inside);
    const ThrustResult combo_inside = eval_at(m_combo, t_inside);
    ASSERT_GT(base_inside.thrust, 0.0);
    EXPECT_NEAR(combo_inside.thrust, base_inside.thrust * 1.2, 1e-9);
    EXPECT_TRUE(ExpectBitsEqual(combo_inside.mass_flow,
                                base_inside.mass_flow));
    EXPECT_TRUE(combo_inside.motor_on);

    // Past the shortened gate: both effects collapse to a clean zero.
    const double t_past = burn_time * 0.8 + 1e-3;
    const ThrustResult combo_past = eval_at(m_combo, t_past);
    EXPECT_DOUBLE_EQ(combo_past.thrust, 0.0);
    EXPECT_DOUBLE_EQ(combo_past.mass_flow, 0.0);
    EXPECT_FALSE(combo_past.motor_on);
}

// ===========================================================================
// Surface invariants — make sure the new fields don't leak into legacy
// surfaces that are supposed to stay untouched.
// ===========================================================================
TEST(PropulsionMultipliers, IspMultiplier_DoesNotAffectGetThrust) {
    // get_thrust() is the LEGACY surface used by callers that pre-date the
    // multipliers. It must remain bit-identical to the no-multiplier
    // baseline regardless of what config we hand it.
    auto m_low = build_model(/*isp=*/0.5);
    auto m_high = build_model(/*isp=*/1.5);
    auto m_default = build_model();
    for (double t : {0.5, 1.0, 1.5, 2.0}) {
        SCOPED_TRACE("t=" + std::to_string(t));
        EXPECT_TRUE(ExpectBitsEqual(m_low.get_thrust(t).thrust,
                                    m_default.get_thrust(t).thrust));
        EXPECT_TRUE(ExpectBitsEqual(m_high.get_thrust(t).thrust,
                                    m_default.get_thrust(t).thrust));
    }
}
