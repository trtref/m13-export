/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-AER-ROBUST-001  // adversarial fixture (Rule #12)
// test_aero_envelope_exceeded.cpp — F-AERO-1 (J-R-AERO-1) closure tests.
//
// CATEGORY: design_only (host-only test fixture for flight_essential code)
//
// Closes F-AERO-1: the BoundedGridInterpolator silently clamped Mach / alpha
// to the CSV grid edges (Rule #13 fail-loud violation + Rule #36 fabricated-
// output violation in the aero force path). A vehicle flying at Mach 6 with
// a table capped at Mach 5 got the Mach=5 slice of CN / CM / CA forces
// silently — operators read "Mach 6.0" in telemetry but the underlying aero
// was Mach 5.0.
//
// The fix is conservative by default (Rule #20: legacy Clamp policy preserves
// bit-exact behaviour, so every frozen golden + R2 4-axis parity test stays
// green) and gives operators THREE opt-in escalation tiers:
//   * Clamp           — legacy default; counter never increments
//   * ClampAndCount   — clamps to the edge bit-exact AND increments the
//                       counter (auditable from tools/check_* via pybind)
//   * Reject          — throws std::out_of_range on the first out-of-range
//                       or non-finite axis input (cert pipeline + adversarial
//                       fixtures)
//
// In addition, `AerodynamicsModel::envelope_exceeded_count()` increments
// once per `compute_state()` call whenever `mach_raw > mach_max_` AND
// `apply_high_mach_correction == false` (the smoking-gun pattern at
// `aerodynamics.cpp:544-546`). When the Newtonian high-Mach blend is ON it
// replaces the silent clamp with a physics-grade extrapolation, so those
// calls are intentionally NOT counted (avoids false positives on every
// hypersonic tick).
//
// Rules: #12 (NaN/Inf adversarial), #13 (Reject path = fail-loud),
// #15 (root-cause = policy + counter + log, not a single "throw above
// Mach 5"), #16 (counter reachable from this test = consumer proven),
// #20 (Clamp default = bit-exact preservation), #29 (essential #1 + #6),
// #32 (envelope axes registered in PHYSICAL_ENVELOPE.yaml),
// #36 (silent clamp made auditable).

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <optional>
#include <stdexcept>
#include <vector>

#include "jihad/dynamics/aero_interp.hpp"
#include "jihad/dynamics/aerodynamics.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::AeroState;
using jihad::dynamics::AeroTables;
using jihad::dynamics::BoundedGridInterpolator;
using Policy = BoundedGridInterpolator::OutOfRangePolicy;

// ---------------------------------------------------------------------------
// Bit-exact double comparison (the Clamp policy MUST produce the same bits
// as the pre-J-R-AERO-1 code path — Rule #20 determinism).
// ---------------------------------------------------------------------------
static bool bitwise_equal(double a, double b) {
    std::uint64_t ai;
    std::uint64_t bi;
    std::memcpy(&ai, &a, sizeof(ai));
    std::memcpy(&bi, &b, sizeof(bi));
    return ai == bi;
}

// ---------------------------------------------------------------------------
// Minimal 2-D Mach × alpha interpolator (used for the BoundedGrid tests).
// ---------------------------------------------------------------------------
static BoundedGridInterpolator make_2d_interp() {
    // Mach axis: 0.0, 1.0, 2.0  (max = 2.0)
    // Alpha:     0.0, 5.0, 10.0 (max = 10.0)
    // 3×3 row-major grid: value = mach * 100 + alpha
    return BoundedGridInterpolator(
        {{0.0, 1.0, 2.0}, {0.0, 5.0, 10.0}},
        {  0.0,   5.0,  10.0,
         100.0, 105.0, 110.0,
         200.0, 205.0, 210.0});
}

// ===========================================================================
// Test 1 — Default policy is Clamp + counter NEVER increments under Clamp
// ===========================================================================
// Rule #20 — every existing test must remain bit-exact. The Clamp default
// MUST produce the exact same bits as the pre-J-R-AERO-1 implementation
// AND MUST NOT increment the new counter (it is opt-in via ClampAndCount).
TEST(AeroEnvelopeExceeded, ClampPolicyIsDefault_AndCounterNeverIncrements) {
    auto interp = make_2d_interp();
    EXPECT_EQ(interp.out_of_range_policy(), Policy::Clamp);
    EXPECT_EQ(interp.out_of_range_count(), 0u);

    // Out-of-range on BOTH axes (Mach above + alpha above)
    const Scalar y_above = interp(5.0, 20.0);
    EXPECT_TRUE(bitwise_equal(y_above, 210.0))
        << "Clamp must produce the edge value (mach=2, alpha=10 → 210) bit-exact.";
    EXPECT_EQ(interp.out_of_range_count(), 0u)
        << "Clamp policy MUST NOT increment the counter (it is opt-in via ClampAndCount).";

    // Out-of-range below
    const Scalar y_below = interp(-1.0, -2.0);
    EXPECT_TRUE(bitwise_equal(y_below, 0.0))
        << "Clamp must produce the lower edge value (mach=0, alpha=0 → 0) bit-exact.";
    EXPECT_EQ(interp.out_of_range_count(), 0u);
}

// ===========================================================================
// Test 2 — ClampAndCount: clamps bit-exact AND increments counter per axis hit
// ===========================================================================
TEST(AeroEnvelopeExceeded, ClampAndCount_PreservesValue_AndCountsHits) {
    auto interp = make_2d_interp();
    interp.set_out_of_range_policy(Policy::ClampAndCount);
    EXPECT_EQ(interp.out_of_range_policy(), Policy::ClampAndCount);

    // In-range call: no count.
    const Scalar y_in = interp(1.0, 5.0);
    EXPECT_TRUE(bitwise_equal(y_in, 105.0));
    EXPECT_EQ(interp.out_of_range_count(), 0u);

    // Single-axis hit (Mach above only): +1
    const Scalar y_mach_only = interp(5.0, 5.0);
    EXPECT_TRUE(bitwise_equal(y_mach_only, 205.0))  // mach=2, alpha=5
        << "ClampAndCount value MUST match Clamp policy bit-exact.";
    EXPECT_EQ(interp.out_of_range_count(), 1u);

    // Single-axis hit (alpha above only): +1
    const Scalar y_alpha_only = interp(1.0, 20.0);
    EXPECT_TRUE(bitwise_equal(y_alpha_only, 110.0));  // mach=1, alpha=10
    EXPECT_EQ(interp.out_of_range_count(), 2u);

    // Both-axes hit: +2 (one increment per axis is the documented behaviour
    // — the goal is "how many axis hits", not "how many calls").
    const Scalar y_both = interp(5.0, 20.0);
    EXPECT_TRUE(bitwise_equal(y_both, 210.0));
    EXPECT_EQ(interp.out_of_range_count(), 4u);

    // Below-edge also counts.
    const Scalar y_below = interp(-1.0, -2.0);
    EXPECT_TRUE(bitwise_equal(y_below, 0.0));
    EXPECT_EQ(interp.out_of_range_count(), 6u);
}

// ===========================================================================
// Test 3 — Reject policy: out-of-range throws, in-range succeeds
// ===========================================================================
// Rule #13 fail-loud: the operator opted into Reject, so the call must fail
// rather than silently clamp.
TEST(AeroEnvelopeExceeded, RejectPolicy_ThrowsOnOutOfRange_AndSucceedsInRange) {
    auto interp = make_2d_interp();
    interp.set_out_of_range_policy(Policy::Reject);

    // In-range call succeeds and returns the exact same value as Clamp
    // would (the interpolator math is unchanged).
    const Scalar y_in = interp(1.0, 5.0);
    EXPECT_TRUE(bitwise_equal(y_in, 105.0));

    // Out-of-range above (Mach > max): throws std::out_of_range.
    EXPECT_THROW(interp(5.0, 5.0), std::out_of_range);
    EXPECT_THROW(interp(1.0, 20.0), std::out_of_range);

    // Out-of-range below: throws.
    EXPECT_THROW(interp(-1.0, 5.0), std::out_of_range);
    EXPECT_THROW(interp(1.0, -5.0), std::out_of_range);

    // Reject must NOT increment the ClampAndCount counter — the operator
    // sees the exception, not a silent count.
    EXPECT_EQ(interp.out_of_range_count(), 0u);
}

// ===========================================================================
// Test 4 — Reset hook zeroes the counter without rebuilding
// ===========================================================================
TEST(AeroEnvelopeExceeded, ResetCounter_ZeroesWithoutRebuildingTheTable) {
    auto interp = make_2d_interp();
    interp.set_out_of_range_policy(Policy::ClampAndCount);

    for (int i = 0; i < 10; ++i) (void)interp(5.0, 20.0);  // 10 calls × 2 hits
    EXPECT_EQ(interp.out_of_range_count(), 20u);

    interp.reset_out_of_range_count();
    EXPECT_EQ(interp.out_of_range_count(), 0u);

    // Policy and table identity are preserved across reset.
    EXPECT_EQ(interp.out_of_range_policy(), Policy::ClampAndCount);
    EXPECT_TRUE(bitwise_equal(interp(1.0, 5.0), 105.0));
    EXPECT_EQ(interp.out_of_range_count(), 0u);
}

// ===========================================================================
// Test 5 — In-range calls never increment the counter (any policy)
// ===========================================================================
// Guard against a regression where a stray `++count` slips into the
// in-range path (would make the counter useless — every call would
// register as "exceeded").
TEST(AeroEnvelopeExceeded, InRangeCall_NeverIncrements_UnderAnyPolicy) {
    auto interp = make_2d_interp();

    for (auto policy : {Policy::Clamp, Policy::ClampAndCount, Policy::Reject}) {
        interp.set_out_of_range_policy(policy);
        interp.reset_out_of_range_count();
        // Sweep the interior of the grid — every call is strictly in-range.
        for (Scalar m = 0.1; m <= 1.9; m += 0.1) {
            for (Scalar a = 0.5; a <= 9.5; a += 0.5) {
                (void)interp(m, a);
            }
        }
        EXPECT_EQ(interp.out_of_range_count(), 0u)
            << "Counter incremented on in-range call under policy "
            << static_cast<int>(policy);
    }
}

// ===========================================================================
// Test 6 — Adversarial NaN/Inf input (Rule #12 essential #1)
// ===========================================================================
// Reject MUST fail-loud on non-finite input. Clamp / ClampAndCount MUST
// preserve the EXACT legacy behaviour for NaN bit-for-bit (Rule #20) — even
// though the legacy behaviour is itself a silent fail-soft (NaN passes
// `x < min` and `x > max` since IEEE-754 NaN comparisons are always false;
// `std::upper_bound` then returns `end()`, falling into the `t = 1.0`
// branch and the interpolator returns the LAST table value, not NaN). The
// upstream `AerodynamicsModel::compute_state` IEEE-754 guard catches NaN
// at the per-tick boundary (aerodynamics.cpp:342) so production never
// reaches this interpolator path with NaN; this test locks the contract
// that the new policy enum does NOT introduce a NEW behavioural change
// for the legacy Clamp default.
//
// Rule #38 honest note: a separate fail-loud path for the Clamp+NaN
// silent fail-soft is OUT OF SCOPE for J-R-AERO-1 (the session targets
// the ENVELOPE clamp, not the NaN-propagation behaviour). Reject covers
// both today; widening the Clamp default to reject NaN would break the
// "bit-exact preservation" guarantee for any existing test that exercises
// NaN through the interpolator. Tracked indirectly by the existing
// `rejected_inputs = true` flag on AeroState.
TEST(AeroEnvelopeExceeded, AdversarialNanInf_FailLoudUnderReject) {
    auto interp = make_2d_interp();

    // Reject path: NaN and Inf BOTH throw.
    interp.set_out_of_range_policy(Policy::Reject);
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(interp(nan, 5.0), std::out_of_range);
    EXPECT_THROW(interp(5.0, nan), std::out_of_range);
    EXPECT_THROW(interp(inf, 5.0), std::out_of_range);
    EXPECT_THROW(interp(-inf, 5.0), std::out_of_range);
    EXPECT_THROW(interp(5.0, inf), std::out_of_range);

    // Clamp path: NaN does NOT throw, does NOT count, and returns SOME
    // finite value (the legacy `upper_bound`-on-NaN behaviour). The
    // exact value is undefined-by-libstdc++ but MUST be finite; pinning
    // the bits would over-constrain the legacy fail-soft. The point of
    // this test is that the new policy enum did not change anything
    // about the Clamp default's NaN handling (Rule #20).
    interp.set_out_of_range_policy(Policy::Clamp);
    EXPECT_NO_THROW({
        const Scalar y = interp(nan, 5.0);
        // Legacy behaviour: NaN comparisons return false → upper_bound
        // returns end() → locate sets t = 1.0 → interp returns the last
        // axis-row value. Locking that the output is FINITE proves the
        // Reject path is the ONLY new exit; Clamp is unchanged.
        EXPECT_TRUE(std::isfinite(y))
            << "Clamp policy must preserve legacy NaN fail-soft behaviour "
               "(some finite value, not NaN, not throw).";
    });
    EXPECT_EQ(interp.out_of_range_count(), 0u);

    // ClampAndCount path: same finite output, NaN does NOT count as
    // out-of-range (the comparisons against axis bounds are both false
    // for NaN, so the increment branches are not entered).
    interp.set_out_of_range_policy(Policy::ClampAndCount);
    interp.reset_out_of_range_count();
    EXPECT_NO_THROW((void)interp(nan, 5.0));
    EXPECT_EQ(interp.out_of_range_count(), 0u)
        << "NaN under ClampAndCount must not falsely register as "
           "out-of-range (IEEE-754 NaN comparisons are always false).";
}

// ===========================================================================
// Test 7 — 1-D and 3-D overloads also honour the policy
// ===========================================================================
// The Reject path must apply to every operator() overload — not just 2-D.
// Future drivers / mission code may use 1-D (thrust × time) or 3-D
// (Mach × alpha × delta) tables and the same fail-loud guarantee must hold.
TEST(AeroEnvelopeExceeded, PolicyApplies_To_1D_And_3D_Overloads) {
    BoundedGridInterpolator interp_1d({{0.0, 1.0, 2.0}}, {10.0, 20.0, 30.0});
    interp_1d.set_out_of_range_policy(Policy::Reject);
    EXPECT_THROW(interp_1d(5.0), std::out_of_range);
    EXPECT_THROW(interp_1d(-1.0), std::out_of_range);
    EXPECT_NO_THROW((void)interp_1d(1.0));

    BoundedGridInterpolator interp_3d(
        {{0.0, 1.0}, {0.0, 1.0}, {0.0, 1.0}},
        {0.0, 100.0, 10.0, 110.0, 1.0, 101.0, 11.0, 111.0});
    interp_3d.set_out_of_range_policy(Policy::Reject);
    EXPECT_THROW(interp_3d(5.0, 0.5, 0.5), std::out_of_range);
    EXPECT_THROW(interp_3d(0.5, 5.0, 0.5), std::out_of_range);
    EXPECT_THROW(interp_3d(0.5, 0.5, 5.0), std::out_of_range);
    EXPECT_NO_THROW((void)interp_3d(0.5, 0.5, 0.5));

    // ClampAndCount counts per-axis hits in 3-D too.
    interp_3d.set_out_of_range_policy(Policy::ClampAndCount);
    interp_3d.reset_out_of_range_count();
    (void)interp_3d(5.0, 5.0, 5.0);   // 3 axis hits
    EXPECT_EQ(interp_3d.out_of_range_count(), 3u);
}

// ===========================================================================
// Test 8 — AerodynamicsModel::envelope_exceeded_count REGRESSION for the
// `aerodynamics.cpp:544-546` smoking gun (`mach = min(mach_raw, 5)` with
// `apply_high_mach_correction == false`)
// ===========================================================================
// Reproduces the exact silent-clamp condition the user reported. The aero
// table tops out at Mach 5; a vehicle flying at Mach 6 with the high-Mach
// correction OFF gets the Mach=5 slice of CN / CM / CA silently. The
// counter MUST fire — that proves the audit hook is live in the production
// hot path (Rule #16 reach: the counter is consumed by a real test).

// Build a tiny aero model where mach_max ≈ 2.0 so we can drive Mach > 2
// without needing the full Mach=5 fleet table loaded.
static AerodynamicsModel make_tiny_aero_model() {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    // High-Mach correction OFF: the silent clamp path is active. This is
    // the exact configuration the smoking-gun bug fires under.
    cfg.apply_high_mach_correction = false;

    std::vector<Scalar> mach_axis = {0.0, 1.0, 2.0};   // mach_max = 2.0
    std::vector<Scalar> alpha_axis = {0.0, 5.0, 10.0};
    // 3×3 zero grid is enough — we only care about the counter, not forces.
    std::vector<Scalar> zero_grid(9, 0.0);
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    tables.cn = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    tables.cm = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

TEST(AeroEnvelopeExceeded, AerodynamicsModel_CountsSilentClamp_WhenMachAboveMaxAndCorrectionOff) {
    auto model = make_tiny_aero_model();
    ASSERT_FALSE(model.config().apply_high_mach_correction);
    ASSERT_EQ(model.envelope_exceeded_count(), 0u);
    const Scalar mach_max = model.mach_max();
    ASSERT_NEAR(mach_max, 2.0, 1e-9);

    // Identity attitude (body axes = NED). Place all velocity on body +X.
    const Vector4 q(1.0, 0.0, 0.0, 0.0);
    const Vector3 omega = Vector3::Zero();
    const std::array<Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    constexpr Scalar sound_speed = 340.0;

    // Tick 1: Mach 1.5 — strictly in range. Counter MUST stay at 0.
    {
        const Vector3 vel_ned(1.5 * sound_speed, 0.0, 0.0);
        const Scalar V = vel_ned.norm();
        const Scalar q_dyn = 0.5 * 1.225 * V * V;
        AeroState s = model.compute_state(vel_ned, omega, q, q_dyn, 1.225, ctrl,
                                          /*motor_on=*/false, sound_speed);
        EXPECT_FALSE(s.rejected_inputs);
        EXPECT_NEAR(s.mach_raw, 1.5, 1e-9);
        EXPECT_NEAR(s.mach, 1.5, 1e-9);
        EXPECT_EQ(model.envelope_exceeded_count(), 0u)
            << "In-range Mach must NOT increment the silent-clamp counter.";
    }

    // Tick 2: Mach 6.0 — silently clamped to mach_max=2. Counter MUST fire.
    {
        const Vector3 vel_ned(6.0 * sound_speed, 0.0, 0.0);
        const Scalar V = vel_ned.norm();
        const Scalar q_dyn = 0.5 * 1.225 * V * V;
        AeroState s = model.compute_state(vel_ned, omega, q, q_dyn, 1.225, ctrl,
                                          /*motor_on=*/false, sound_speed);
        EXPECT_FALSE(s.rejected_inputs);
        EXPECT_NEAR(s.mach_raw, 6.0, 1e-9);
        EXPECT_NEAR(s.mach, mach_max, 1e-9)
            << "AeroState::mach must equal mach_max under the silent clamp.";
        EXPECT_EQ(model.envelope_exceeded_count(), 1u)
            << "Silent clamp (mach_raw > mach_max && correction OFF) MUST increment.";
    }

    // Tick 3: Mach 7.0 — another silent clamp. Counter cumulates.
    {
        const Vector3 vel_ned(7.0 * sound_speed, 0.0, 0.0);
        const Scalar V = vel_ned.norm();
        const Scalar q_dyn = 0.5 * 1.225 * V * V;
        (void)model.compute_state(vel_ned, omega, q, q_dyn, 1.225, ctrl,
                                  /*motor_on=*/false, sound_speed);
        EXPECT_EQ(model.envelope_exceeded_count(), 2u);
    }

    // Reset clears the counter without touching the model identity.
    model.reset_envelope_exceeded_count();
    EXPECT_EQ(model.envelope_exceeded_count(), 0u);
}

// ===========================================================================
// Test 9 — When high-Mach correction is ON, the silent-clamp path is replaced
// by Newtonian extrapolation, so the counter MUST NOT fire (avoids false
// positives on every hypersonic tick)
// ===========================================================================
TEST(AeroEnvelopeExceeded, AerodynamicsModel_DoesNotCount_WhenHighMachCorrectionOn) {
    auto model = make_tiny_aero_model();
    // Override the config: enable the Newtonian high-Mach correction.
    // (Re-build via a fresh model since AerodynamicsConfig is held by value.)
    AerodynamicsConfig cfg2 = model.config();
    cfg2.apply_high_mach_correction = true;
    AeroTables tables2;
    std::vector<Scalar> mach_axis = {0.0, 1.0, 2.0};
    std::vector<Scalar> alpha_axis = {0.0, 5.0, 10.0};
    std::vector<Scalar> zero_grid(9, 0.0);
    tables2.ca = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    tables2.cn = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    tables2.cm = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    AerodynamicsModel model_hi(std::move(cfg2), std::move(tables2));
    ASSERT_TRUE(model_hi.config().apply_high_mach_correction);
    ASSERT_EQ(model_hi.envelope_exceeded_count(), 0u);

    const Vector4 q(1.0, 0.0, 0.0, 0.0);
    const Vector3 omega = Vector3::Zero();
    const std::array<Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    constexpr Scalar sound_speed = 340.0;

    // Mach 6: correction is ON → blended Newtonian extrapolation, NOT a
    // silent clamp. Counter MUST stay 0.
    const Vector3 vel_ned(6.0 * sound_speed, 0.0, 0.0);
    const Scalar V = vel_ned.norm();
    const Scalar q_dyn = 0.5 * 1.225 * V * V;
    (void)model_hi.compute_state(vel_ned, omega, q, q_dyn, 1.225, ctrl,
                                 /*motor_on=*/false, sound_speed);
    EXPECT_EQ(model_hi.envelope_exceeded_count(), 0u)
        << "When apply_high_mach_correction is ON, mach_raw > mach_max is "
           "handled by the Newtonian blend, not a silent clamp — the counter "
           "MUST NOT fire (avoids false positives on every hypersonic tick).";
}

// ===========================================================================
// Test 10/11 — J-HMA-XOVER (root-cause fix): the modified-Newtonian blend
// cross-over follows the rocket's OWN table Mach ceiling, not a fleet-wide
// hard-coded Mach 5.
// ===========================================================================
// The original report's residual gap: the correction was gated on a hard
// `mach_raw > 5`, while most tables top out at Mach 3-4. A vehicle flown
// between its table ceiling and Mach 5 therefore STILL edge-clamped even with
// the correction enabled. The fix lets `AerodynamicsConfig::mach_high_
// correction_crossover` move the blend start to the table ceiling so the
// Newtonian estimate takes over exactly where the table stops being valid.

// Build a model with a NON-zero, Mach-rising CA grid (so the blend visibly
// changes CA) and a table ceiling of Mach 2. `crossover` is forwarded to the
// config (nullopt ⇒ legacy hard-coded Mach 5).
static AerodynamicsModel make_ca_model(std::optional<Scalar> crossover) {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.apply_high_mach_correction = true;       // correction ON for both cases
    cfg.high_mach_cone_half_angle_deg = 12.0;    // default slender cone
    cfg.mach_high_correction_crossover = crossover;

    std::vector<Scalar> mach_axis = {0.0, 1.0, 2.0};   // mach_max = 2.0
    std::vector<Scalar> alpha_axis = {0.0, 5.0, 10.0};
    // CA rises with Mach so the Mach=2 edge slice (CA≈0.30) is clearly distinct
    // from the slender-body Newtonian estimate (Cp_max·sin²12° ≈ 0.08).
    // Row-major [mach][alpha]; alpha-flat within each Mach row.
    std::vector<Scalar> ca_grid = {0.10, 0.10, 0.10,
                                   0.20, 0.20, 0.20,
                                   0.30, 0.30, 0.30};
    std::vector<Scalar> zero_grid(9, 0.0);
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach_axis, alpha_axis}, ca_grid);
    tables.cn = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    tables.cm = BoundedGridInterpolator({mach_axis, alpha_axis}, zero_grid);
    return AerodynamicsModel(std::move(cfg), std::move(tables));
}

static Scalar ca_at_mach(AerodynamicsModel& model, Scalar mach) {
    const Vector4 q(1.0, 0.0, 0.0, 0.0);
    const Vector3 omega = Vector3::Zero();
    const std::array<Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    constexpr Scalar sound_speed = 340.0;
    const Vector3 vel_ned(mach * sound_speed, 0.0, 0.0);
    const Scalar V = vel_ned.norm();
    const Scalar q_dyn = 0.5 * 1.225 * V * V;
    AeroState s = model.compute_state(vel_ned, omega, q, q_dyn, 1.225, ctrl,
                                      /*motor_on=*/false, sound_speed);
    return s.CA;
}

TEST(AeroEnvelopeExceeded, HighMachCrossover_TableCeiling_EngagesBelowMach5) {
    // Legacy: no crossover override ⇒ blend starts at the hard-coded Mach 5.
    auto legacy = make_ca_model(std::nullopt);
    // Fixed: crossover = the table's own ceiling (Mach 2).
    auto fixed = make_ca_model(Scalar(2.0));
    ASSERT_NEAR(legacy.mach_max(), 2.0, 1e-9);
    ASSERT_NEAR(fixed.mach_max(), 2.0, 1e-9);

    // --- In-table (Mach 1.5): the crossover is irrelevant; both bit-exact. ---
    const Scalar ca_in_legacy = ca_at_mach(legacy, 1.5);
    const Scalar ca_in_fixed = ca_at_mach(fixed, 1.5);
    EXPECT_TRUE(bitwise_equal(ca_in_legacy, ca_in_fixed))
        << "Below the table ceiling the correction never fires, so moving the "
           "crossover must be bit-exact (Rule #20).";

    // --- Mach 3 (between the Mach-2 table ceiling and the legacy Mach-5
    //     crossover): the legacy model still edge-clamps (CA = the Mach-2
    //     slice ≈ 0.30); the fixed model blends in the Newtonian estimate,
    //     pulling CA DOWN for a slender body. This is the whole fix. ---
    const Scalar ca3_legacy = ca_at_mach(legacy, 3.0);
    const Scalar ca3_fixed = ca_at_mach(fixed, 3.0);
    EXPECT_NEAR(ca3_legacy, 0.30, 1e-9)
        << "Legacy (crossover=Mach 5) still edge-clamps CA to the Mach-2 slice "
           "at Mach 3 — the residual gap the fix closes.";
    EXPECT_LT(ca3_fixed, ca3_legacy)
        << "With crossover = table ceiling, the Newtonian blend engages at "
           "Mach 3 and reduces the slender-body CA below the clamped edge.";
    EXPECT_FALSE(bitwise_equal(ca3_legacy, ca3_fixed))
        << "The crossover fix MUST change the Mach-3 axial force.";
}

TEST(AeroEnvelopeExceeded, HighMachCrossover_NulloptPreservesLegacyMach5) {
    // A nullopt crossover must reproduce the legacy hard-coded Mach-5 behaviour
    // exactly: no blend at Mach 3 (CA = clamped edge), blend at Mach 6.
    auto legacy = make_ca_model(std::nullopt);
    const Scalar ca3 = ca_at_mach(legacy, 3.0);
    const Scalar ca6 = ca_at_mach(legacy, 6.0);
    EXPECT_NEAR(ca3, 0.30, 1e-9)
        << "Mach 3 < legacy crossover 5 ⇒ pure edge clamp (CA = Mach-2 slice).";
    EXPECT_LT(ca6, 0.30)
        << "Mach 6 > legacy crossover 5 ⇒ Newtonian blend reduces slender CA.";
}

// ===========================================================================
// Test 12 — J-HMA-XOVER safety floor: a SUB-Mach-1 cross-over must NOT trap
// `cp_max_modified_newtonian` (which requires Mach >= 1). The cross-over is
// clamped to >= 1 so the Newtonian blend never fires in its invalid domain.
// ===========================================================================
// Regression for the review finding: a vehicle whose aero table ceiling is
// subsonic would pass a < 1 cross-over; pre-fix, flying transonically (between
// that ceiling and Mach 1) engaged the blend and trapped on the Mach < 1
// pre-condition. The >= 1 clamp keeps the blend out of the subsonic regime.
TEST(AeroEnvelopeExceeded, HighMachCrossover_SubMach1_DoesNotTrapTheNewtonianModel) {
    // Pass a deliberately subsonic cross-over (0.5). The model's table still
    // tops at Mach 2, but the point is the cross-over value, not the table.
    auto model = make_ca_model(Scalar(0.5));
    ASSERT_TRUE(model.config().apply_high_mach_correction);

    // Mach 0.7 — between the (unclamped) 0.5 cross-over and the Mach-1 floor.
    // Pre-fix this engaged the blend and called cp_max_modified_newtonian(0.7),
    // which traps (mach < 1). With the floor it must NOT blend and NOT trap;
    // CA is the in-table interpolated value.
    Scalar ca_transonic = 0.0;
    EXPECT_NO_THROW({ ca_transonic = ca_at_mach(model, 0.7); })
        << "A sub-Mach-1 cross-over must be floored to 1 so the Newtonian "
           "blend never fires below Mach 1 (where cp_max traps).";
    EXPECT_TRUE(std::isfinite(ca_transonic));
    EXPECT_GT(ca_transonic, 0.0);

    // Mach 1.5 — above the floor; the blend MAY fire but cp_max is called with
    // Mach >= 1, so it must remain finite and not trap.
    Scalar ca_supersonic = 0.0;
    EXPECT_NO_THROW({ ca_supersonic = ca_at_mach(model, 1.5); });
    EXPECT_TRUE(std::isfinite(ca_supersonic));
    EXPECT_GT(ca_supersonic, 0.0);
}

// ===========================================================================
// Test 10 — Adversarial NaN/Inf at the AerodynamicsModel boundary already
// hits the existing IEEE-754 guard (`rejected_inputs = true`), so the
// envelope counter MUST stay at zero — the rejected path returns before
// reaching the mach computation
// ===========================================================================
// This locks the contract that the new audit hook does not falsely
// count rejected (poisoned) inputs as envelope violations.
TEST(AeroEnvelopeExceeded, AerodynamicsModel_NaNInputs_DoNotCountAsEnvelopeExceed) {
    auto model = make_tiny_aero_model();
    const Vector4 q(1.0, 0.0, 0.0, 0.0);
    const Vector3 omega = Vector3::Zero();
    const std::array<Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};
    constexpr Scalar sound_speed = 340.0;

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Vector3 vel_nan(nan, 0.0, 0.0);
    AeroState s = model.compute_state(vel_nan, omega, q, /*q_dyn=*/100.0,
                                      /*rho=*/1.225, ctrl, /*motor_on=*/false,
                                      sound_speed);
    EXPECT_TRUE(s.rejected_inputs)
        << "Existing IEEE-754 guard MUST flag rejected inputs.";
    EXPECT_EQ(model.envelope_exceeded_count(), 0u)
        << "Rejected inputs MUST NOT count as envelope violations — the "
           "compute_state IEEE-754 guard returns BEFORE the mach clamp.";
}
