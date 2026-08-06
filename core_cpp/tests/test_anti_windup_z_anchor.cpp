/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_anti_windup_z_anchor.cpp — Zarchan Ch.1 §Z-Transforms + Astrom-Murray
// Ch.11 PI integrator step-response anchor for `apply_back_calc`
// (J-R7.CH1.E.1 — Zarchan Ch.1 audit GAP E.1 closure).
//
// Coverage map (Rule #29 essential tests for DAL ≥ B):
//   #1 Adversarial      — caller-side NaN gate prevents integrator poisoning
//   #2 Industry baseline — Astrom-Murray PI integrator + Zarchan Z-step
//   #6 Fault-injection   — saturation drives the back-calc compensation term
//   #9 Reproducibility   — same inputs → bit-identical outputs (Rule #20)
//
// @req SR-CTL-AW-001
//
// CATEGORY: design_only (test fixture)
//
// Pattern reference: test_first_order_iir.cpp::Listing12_FrozenValues_BitExactMatch
// — same "frozen mirror + closed-form Z anchor" idiom, applied to the
// stateless `apply_back_calc` helper instead of the templated FirstOrderIir.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <limits>

#include "jihad/gnc/anti_windup.hpp"

using jihad::Scalar;
using jihad::gnc::apply_back_calc;

namespace {

// ---------------------------------------------------------------------------
// Astrom-Murray + Zarchan Ch.1 closed-form Z anchor (Rule #19 industry baseline)
// ---------------------------------------------------------------------------
//
// Astrom-Murray Ch.11 PI controller, integral channel:
//     xi_dot = K_i * e - K_aw * (u_unsat - u_sat)
//
// With u_unsat == u_sat the back-calc compensation term vanishes, so the
// recursion degenerates to a pure linear discrete integrator:
//     xi_n = xi_{n-1} + T_s * K_i * e_{n-1}
//
// Zarchan Ch.1 §"Z Transforms and Difference Equations" Table 1.2 gives
// the unit-step Z transform  X(z) = z / (z - 1)  and the integrator
// transfer function  G(z) = K_i * T_s / (1 - z^{-1}) , whose product
// inverse-Z is the ramp
//     y_n = K_i * T_s * n     (for unit-step input, xi_0 = 0).
//
// With K_i = 2.0, T_s = 0.01, xi_step = 0.02 per tick. The 50 values below
// mirror core_cpp/tests/baselines/anti_windup/
// back_calc_unsaturated_step_response.csv  byte-for-byte (produced by the
// accumulator path  xi += T_s * K_i  in Python, IEEE 754 binary64). Drift
// > 1e-12 means the update formula or the sign of the back-calc term has
// changed — pinpointed to anti_windup.hpp::apply_back_calc.
constexpr Scalar kBackCalcZFrozen[50] = {
    0.0,                       // n=0  (initial state)
    0.02,                      // n=1
    0.04,                      // n=2
    0.06,
    0.08,
    0.1,                       // n=5
    0.12000000000000001,
    0.14,
    0.16,
    0.18,
    0.19999999999999998,       // n=10
    0.21999999999999997,
    0.23999999999999996,
    0.25999999999999995,
    0.27999999999999997,
    0.3,
    0.32,
    0.34,
    0.36000000000000004,
    0.38000000000000006,
    0.4000000000000001,        // n=20
    0.4200000000000001,
    0.4400000000000001,
    0.46000000000000013,
    0.48000000000000015,
    0.5000000000000001,
    0.5200000000000001,
    0.5400000000000001,
    0.5600000000000002,
    0.5800000000000002,
    0.6000000000000002,        // n=30
    0.6200000000000002,
    0.6400000000000002,
    0.6600000000000003,
    0.6800000000000003,
    0.7000000000000003,
    0.7200000000000003,
    0.7400000000000003,
    0.7600000000000003,
    0.7800000000000004,
    0.8000000000000004,        // n=40
    0.8200000000000004,
    0.8400000000000004,
    0.8600000000000004,
    0.8800000000000004,
    0.9000000000000005,
    0.9200000000000005,
    0.9400000000000005,
    0.9600000000000005,
    0.9800000000000005,        // n=49
};

}  // namespace

// ---------------------------------------------------------------------------
// Test 1 — Unsaturated step → exact closed-form Z ramp match (1e-12)
// ---------------------------------------------------------------------------
TEST(AntiWindupZAnchor, BackCalcUnsaturatedStep_AnalyticZMatch) {
    // K_aw = 0  is the trivial way to disable the back-calc term, but the
    // contract is stronger: when u_unsat == u_sat (clamp inactive), the
    // K_aw factor multiplies zero regardless of its magnitude, so the
    // integrator MUST degenerate to a pure Forward Euler discrete
    // integrator. Both forms are exercised below (K_aw = 0 explicitly,
    // and a separate sweep where K_aw is large but the difference is
    // zero) so the test would catch a regression that confused K_aw's
    // role with the difference term's role.
    constexpr Scalar K_i = 2.0;
    constexpr Scalar T_s = 0.01;
    constexpr Scalar K_aw = 0.0;
    constexpr Scalar e_step = 1.0;
    constexpr Scalar error_integrand = K_i * e_step;  // = 2.0

    Scalar xi = 0.0;
    EXPECT_NEAR(xi, kBackCalcZFrozen[0], 1e-12) << "initial state must be exactly 0";

    for (int n = 1; n < 50; ++n) {
        // Pure integrator: u = K_p*e + xi with K_p = 0 means u = xi.
        // Choose u_unsat == u_sat so the back-calc compensation term
        // vanishes — the canonical "clamp inactive" path. Any pair of
        // equal values works; we use the integrator state itself, which
        // is the typical caller pattern.
        const Scalar u_unsat = xi;
        const Scalar u_sat = u_unsat;
        apply_back_calc(xi, error_integrand, u_unsat, u_sat, K_aw, T_s);

        EXPECT_NEAR(xi, kBackCalcZFrozen[n], 1e-12)
            << "Z step-response drift at n = " << n
            << " — see core_cpp/tests/baselines/anti_windup/"
               "back_calc_unsaturated_step_response.csv";
    }

    // Final value matches the closed-form K_i * T_s * 49 = 0.98 (within
    // the 6e-16 round-off the accumulator path inherits — captured in
    // the frozen baseline above).
    EXPECT_NEAR(xi, 0.98, 1e-12) << "closed-form K_i*T_s*49 = 0.98";

    // Re-run with K_aw = 1e6 (huge) to prove the path is K_aw-independent
    // whenever the clamp is inactive. The same frozen values must result.
    constexpr Scalar K_aw_huge = 1.0e6;
    xi = 0.0;
    for (int n = 1; n < 50; ++n) {
        const Scalar u_unsat = xi;
        const Scalar u_sat = u_unsat;
        apply_back_calc(xi, error_integrand, u_unsat, u_sat, K_aw_huge, T_s);
        EXPECT_NEAR(xi, kBackCalcZFrozen[n], 1e-12)
            << "K_aw must be inert when (u_unsat - u_sat) == 0; "
               "regression at n = " << n;
    }
}

// ---------------------------------------------------------------------------
// Test 2 — Saturated step recovers after clamp clears (Rule #12 adversarial)
// ---------------------------------------------------------------------------
TEST(AntiWindupZAnchor, SaturatedStepRecoversAfterClampClear) {
    // Standard PI controller: u = K_p * e + xi. Plant clamps at ±0.5.
    // K_aw > 0 detunes the integrator while the clamp is active so it
    // stops winding up (Astrom-Murray Ch.11). Without K_aw, the
    // integrator would run away to K_i * dt * N = 4.0 over 200 ticks
    // at e = 1.0 — the parallel no-AW path proves it does.
    constexpr Scalar K_p = 1.0;
    constexpr Scalar K_i = 2.0;
    constexpr Scalar K_aw = 0.5;
    constexpr Scalar dt = 0.01;
    constexpr Scalar u_max = 0.5;
    constexpr int kPhase1Ticks = 200;
    constexpr int kPhase2Ticks = 200;

    Scalar xi_aw = 0.0;       // back-calc active
    Scalar xi_no_aw = 0.0;    // K_aw = 0 for comparison (no anti-windup)

    // -----------------------------------------------------------------------
    // Phase 1: large step (e = 1.0) drives the controller hard into
    // saturation for 200 ticks (2 sec). With AW the integrator should
    // be bounded; without AW it grows linearly toward K_i*dt*200 = 4.0.
    // -----------------------------------------------------------------------
    for (int k = 0; k < kPhase1Ticks; ++k) {
        constexpr Scalar e = 1.0;

        // AW path
        const Scalar u_unsat = K_p * e + xi_aw;
        const Scalar u_sat = std::clamp(u_unsat, -u_max, u_max);
        apply_back_calc(xi_aw, K_i * e, u_unsat, u_sat, K_aw, dt);

        // No-AW parallel
        const Scalar u_unsat_naw = K_p * e + xi_no_aw;
        const Scalar u_sat_naw = std::clamp(u_unsat_naw, -u_max, u_max);
        apply_back_calc(xi_no_aw, K_i * e, u_unsat_naw, u_sat_naw,
                        /*K_aw=*/0.0, dt);
    }

    // Sanity: no-AW path is the K_i*dt*N runaway (4.0 exactly).
    EXPECT_NEAR(xi_no_aw, 4.0, 1e-12)
        << "no-AW path must wind up to K_i*dt*N (proves the scenario "
           "actually saturated)";

    // Anti-windup must significantly bound the wind-up. Empirical value
    // for these gains is ~2.22 (see Python sim in J-R7.CH1.E.1 notes);
    // the assertion gives margin while still catching a "K_aw inert"
    // regression.
    EXPECT_LT(xi_aw, 3.0)
        << "with K_aw=0.5 the integrator must be detuned vs the 4.0 "
           "no-AW runaway (Astrom-Murray Ch.11 back-calc contract)";
    EXPECT_LT(xi_aw, xi_no_aw)
        << "AW path must be strictly less wound up than no-AW";

    const Scalar xi_aw_end_phase1 = xi_aw;
    const Scalar xi_naw_end_phase1 = xi_no_aw;

    // -----------------------------------------------------------------------
    // Phase 2: command drops to e = 0. The back-calc compensator should
    // discharge the integrator toward the clamp limit; the no-AW path
    // stays stuck at the wound-up value because nothing pulls it back.
    // -----------------------------------------------------------------------
    for (int k = 0; k < kPhase2Ticks; ++k) {
        constexpr Scalar e = 0.0;

        const Scalar u_unsat = K_p * e + xi_aw;
        const Scalar u_sat = std::clamp(u_unsat, -u_max, u_max);
        apply_back_calc(xi_aw, K_i * e, u_unsat, u_sat, K_aw, dt);

        const Scalar u_unsat_naw = K_p * e + xi_no_aw;
        const Scalar u_sat_naw = std::clamp(u_unsat_naw, -u_max, u_max);
        apply_back_calc(xi_no_aw, K_i * e, u_unsat_naw, u_sat_naw,
                        /*K_aw=*/0.0, dt);
    }

    // After 200 ticks of e=0 the no-AW integrator is still at 4.0 because
    // the saturation difference (u_unsat - u_sat) is multiplied by 0 ·
    // K_aw, so nothing drains it.
    EXPECT_NEAR(xi_no_aw, xi_naw_end_phase1, 1e-12)
        << "no-AW path cannot discharge — it stays at the wound-up value";

    // The AW path discharges exponentially with time constant
    // tau = 1/(K_aw·dt_per_sec) = 1/(0.5·1) = 2 sec. After 200 ticks
    // (2 sec) it has decayed roughly one e-fold (empirical ~1.13).
    EXPECT_LT(xi_aw, xi_aw_end_phase1)
        << "AW path must monotonically discharge during phase 2";
    EXPECT_LT(xi_aw, 2.0)
        << "AW path should have noticeably discharged by t=4 sec";

    // The recovery gap is what the test actually proves: AW state is
    // strictly closer to the clamp limit than the no-AW state, which
    // would still trigger giant overshoot if the command flipped sign.
    const Scalar aw_gap = std::abs(xi_aw - u_max);
    const Scalar naw_gap = std::abs(xi_no_aw - u_max);
    EXPECT_LT(aw_gap, naw_gap)
        << "AW must be closer to the clamp limit than no-AW — the whole "
           "point of back-calculation tracking";

    // Honest disclosure: the integrator does not converge to exactly
    // u_max in 200 ticks; full convergence with K_aw=0.5 needs ~3200
    // ticks (Astrom-Murray Ch.11 tau = 1/(K_aw)). The test asserts the
    // direction and gap, not the steady-state value.
}

// ---------------------------------------------------------------------------
// Test 3 — NaN input gated at the caller (Rule #12 adversarial #1)
// ---------------------------------------------------------------------------
TEST(AntiWindupZAnchor, AdversarialNaNInputRejected) {
    // apply_back_calc is a stateless `noexcept` helper — by design it
    // does not validate its arithmetic inputs (mirrors the bare
    // arithmetic primitive contract). Rule #12 essential test #1
    // therefore documents the recommended DAL ≥ B caller pattern:
    // gate non-finite inputs BEFORE calling the helper, exactly as
    // `FirstOrderIir<T>::update` does internally for the templated
    // filter case. Every PID/PI controller in core_cpp/src/gnc/ that
    // drives this helper inherits this contract.
    constexpr Scalar K_p = 1.0;
    constexpr Scalar K_i = 2.0;
    constexpr Scalar K_aw = 0.5;
    constexpr Scalar dt = 0.01;
    constexpr Scalar u_max = 0.5;

    Scalar xi = 0.0;
    // Seed with a few finite ticks to establish a known good state.
    for (int k = 0; k < 5; ++k) {
        constexpr Scalar e = 1.0;
        const Scalar u_unsat = K_p * e + xi;
        const Scalar u_sat = std::clamp(u_unsat, -u_max, u_max);
        apply_back_calc(xi, K_i * e, u_unsat, u_sat, K_aw, dt);
    }
    ASSERT_TRUE(std::isfinite(xi))
        << "precondition: seed phase must leave xi finite";
    const Scalar pre_nan_state = xi;

    // -----------------------------------------------------------------------
    // Inject NaN error. The recommended caller-side gate (Rule #12 +
    // Rule #13 fail-loud) rejects non-finite inputs BEFORE the helper
    // touches the state. With the gate in place, state is untouched.
    // -----------------------------------------------------------------------
    constexpr Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    int rejected = 0;
    {
        const Scalar e_bad = nan;
        const Scalar u_unsat = K_p * /*e*/ 0.0 + xi;
        const Scalar u_sat = std::clamp(u_unsat, -u_max, u_max);
        if (std::isfinite(e_bad)) {
            apply_back_calc(xi, K_i * e_bad, u_unsat, u_sat, K_aw, dt);
        } else {
            ++rejected;
            // Caller policy: skip the integrator update + (in production)
            // raise an FDIR flag / increment a rejected_count counter.
            // The point of this test is that xi REMAINS finite when the
            // gate is honoured.
        }
    }
    EXPECT_EQ(rejected, 1) << "the NaN gate must fire exactly once";
    EXPECT_TRUE(std::isfinite(xi))
        << "with caller-side NaN gate, xi must stay finite";
    EXPECT_EQ(xi, pre_nan_state)
        << "gated NaN must leave xi at the pre-injection state (no "
           "partial update)";

    // -----------------------------------------------------------------------
    // Recovery: feed a finite error after the rejection. The integrator
    // must advance normally — the rejection above did not corrupt the
    // accumulator.
    // -----------------------------------------------------------------------
    constexpr Scalar e_good = 1.0;
    const Scalar u_unsat = K_p * e_good + xi;
    const Scalar u_sat = std::clamp(u_unsat, -u_max, u_max);
    apply_back_calc(xi, K_i * e_good, u_unsat, u_sat, K_aw, dt);
    EXPECT_TRUE(std::isfinite(xi))
        << "post-rejection finite input must produce a finite update";
    EXPECT_NE(xi, pre_nan_state)
        << "integrator must advance after a finite input post-rejection";

    // -----------------------------------------------------------------------
    // Honest disclosure (Rule #38): if a caller bypasses the gate and
    // hands NaN directly to apply_back_calc, the integrator becomes NaN
    // (the helper does not, and is not contracted to, guard arithmetic).
    // The check below documents that observed behaviour so a future
    // refactor cannot silently break the caller contract.
    // -----------------------------------------------------------------------
    Scalar xi_bypass = pre_nan_state;
    apply_back_calc(xi_bypass, /*error=*/nan, /*u_unsat=*/0.0,
                    /*u_sat=*/0.0, K_aw, dt);
    EXPECT_TRUE(std::isnan(xi_bypass))
        << "without the gate, NaN poisons xi — documents the caller "
           "contract (Rule #12 + Rule #38 honest disclosure)";
}
