/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.QNORM Phase D — runtime integration tests for
// `ThreeLoopAutopilot::set_schedule_q_normalised(...)`.
//
// Background
// ----------
// Wave H2 POC (`QNormalisedThreeLoopScheduler`, 2026-06-02) landed the
// scheduler class + 10 unit tests proving the q-invariant storage +
// inverse-q recovery contract. Phase D wires it into the autopilot:
// `compute()` now branches between
//
//   1. q-normalised schedule active → query `params_at(mach, alt, q_dyn)`,
//      override scheduled subset of `p_`.
//   2. Classical schedule active → query `params_at(mach, alt)`, same
//      subset override.
//   3. Neither active → use static `p_` (bit-exact pre-Phase-D path).
//
// `derive_scheduler_air_data` was extended in the same change to populate
// `q_dynamic_pa` from `½·ρ_isa(h)·|nav.vel_ned|²` using the simplified
// barometric density (ρ(h) = 1.225·exp(−max(h,0)/8500)) — the same
// formula `controls_design._isa_density` uses on the Python side so
// design-time `q_design` and runtime `q_dynamic_pa` agree bit-exactly
// when queried at the anchor's (M, h).
//
// Coverage (10 tests):
//   1. NoScheduleByDefault                — both schedules inactive on fresh ctor.
//   2. InstallsValidQSchedule             — set_schedule_q_normalised flips
//                                            q_normalised_scheduling_active()
//                                            true AND auto-disables any
//                                            previously-active classical schedule.
//   3. EmptyQScheduleDisables             — installing an empty
//                                            q-normalised schedule disables
//                                            (mirror of classical-path
//                                            EmptyScheduleDisables).
//   4. QScheduleDisablesClassical         — q-norm installation while
//                                            classical was active flips
//                                            classical off (mutual exclusion).
//   5. ClassicalScheduleDisablesQNormalised
//                                          — symmetric: classical install
//                                            kills active q-norm.
//   6. SwitchingBetweenSchedulesPreservesContract
//                                          — ping-pong between q-norm + classical
//                                            without state corruption.
//   7. AirDataDerivationPopulatesQ        — direct test of the ISA-density
//                                            derivation in scheduler_air_data.hpp
//                                            at the sea-level Mach 0.5 anchor.
//   8. ComputeUsesQNormalisedWhenActive   — NUMERIC PROOF that compute() takes
//                                            the q-normalised branch when active:
//                                            roll-rate response uses recovered
//                                            K_roll = k_roll_star / q_dyn,
//                                            NOT the static p_.K_roll.
//   9. BackwardCompatNoScheduleUsesStatic — without any schedule installed,
//                                            output bit-exactly matches the
//                                            pre-Phase-D static path (Rule #24).
//  10. QNormalisedQClampsAtLaunchPad      — q ≈ 0 (launch pad: zero velocity)
//                                            does not produce NaN/Inf; the
//                                            scheduler's internal q_floor=1 Pa
//                                            clamp keeps the output finite.
//
// @req SR-CTL-Q-NORMALISED-AUTOPILOT-001 — TODO: register in
//   docs/system/SRS.yaml. Tracked under MOCK_DEBT
//   `gain-schedule-q-normalised-scheduler` (J-GS.QNORM Phase D closure).

#include <gtest/gtest.h>

#include "jihad/gnc/q_normalised_three_loop_scheduler.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"

#include <cmath>
#include <limits>
#include <utility>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::gnc::ControlCmd;
using jihad::gnc::derive_scheduler_air_data;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::LqrError;
using jihad::gnc::NavState;
using jihad::gnc::QNormalisedThreeLoopAnchor;
using jihad::gnc::QNormalisedThreeLoopScheduler;
using jihad::gnc::SchedulerAirData;
using jihad::gnc::ThreeLoopAutopilot;
using jihad::gnc::ThreeLoopAutopilotParams;
using jihad::gnc::ThreeLoopScheduler;
using jihad::gnc::ThreeLoopSchedulePoint;

namespace {

// ---------------------------------------------------------------------------
// NavState builders — mirror test_controllers_set_schedule.cpp conventions
// so a reader can cross-reference both files.
// ---------------------------------------------------------------------------

// Identity nav: zero everywhere, identity quat, sensed-accel enabled to
// match the autopilot's "use a_meas if has_accel_body" branch.
NavState identity_nav(Scalar t = Scalar{0}) {
    NavState n;
    n.t = t;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    n.accel_body = Vector3::Zero();
    n.has_accel_body = true;
    return n;
}

// Nav at sea-level cruise speed (~Mach 0.5). Matches the test schedule
// helper's anchor at (mach=0.5, alt=0) so the bilinear blend collapses
// to the anchor value (alpha_mach = 0, alpha_alt = 0).
//
// Speed-of-sound at sea-level (ISA): c = sqrt(1.4 * 287.05287 * 288.15)
//                                       ≈ 340.294 m/s
// |vel_ned| = 170.0 m/s → mach = 170.0 / 340.294 ≈ 0.4995 (≈ 0.5)
NavState nav_at_sea_level_mach_0p5() {
    NavState n = identity_nav();
    n.alt = Scalar{0};
    n.vel_ned(0) = Scalar{170.0};
    return n;
}

// ---------------------------------------------------------------------------
// Q-normalised schedule builder.
//
// 2×2 grid at (mach ∈ {0.5, 1.5}) × (alt ∈ {0, 10000}). Anchor gains are
// q-INVARIANT factors (`k_*_star`) — the test asserts the runtime
// recovers physical gains by dividing by the current dynamic pressure.
//
// All four anchors share the SAME q-invariant values so the bilinear
// blend collapses to a single number at any (M, h) — makes the
// "compute() used the q-normalised path" assertions easy to read.
// ---------------------------------------------------------------------------
QNormalisedThreeLoopScheduler build_constant_q_schedule(
    Scalar k_a_star, Scalar k_q_star, Scalar k_d_star, Scalar k_roll_star) {
    std::vector<Scalar> mach_axis{Scalar{0.5}, Scalar{1.5}};
    std::vector<Scalar> alt_axis{Scalar{0}, Scalar{10000}};
    std::vector<QNormalisedThreeLoopAnchor> anchors;
    anchors.reserve(4);
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            QNormalisedThreeLoopAnchor anchor;
            anchor.mach = m;
            anchor.altitude_m = a;
            anchor.k_a_star = k_a_star;
            anchor.k_q_star = k_q_star;
            anchor.k_d_star = k_d_star;
            anchor.k_roll_star = k_roll_star;
            // moment_max_star is divided by q_dyn at query time too —
            // use a large value so the per-axis cap does not mask the
            // physical-gain assertions in test 8 (the moment magnitudes
            // there are well under 1 N·m even un-clamped).
            anchor.moment_max_star =
                Vector3(Scalar{1e9}, Scalar{1e9}, Scalar{1e9});
            anchors.push_back(anchor);
        }
    }
    QNormalisedThreeLoopScheduler s;
    const LqrError err = QNormalisedThreeLoopScheduler::try_from_points(
        std::move(mach_axis), std::move(alt_axis), std::move(anchors), &s);
    EXPECT_EQ(err, LqrError::Ok);
    return s;
}

// Classical schedule with constant scalar gains — used for the
// mutual-exclusion + ping-pong tests so the cases stay symmetric with
// the q-normalised path.
ThreeLoopScheduler build_constant_classical_schedule(Scalar k_a, Scalar k_q,
                                                      Scalar k_d, Scalar k_roll) {
    std::vector<Scalar> mach_axis{Scalar{0.5}, Scalar{1.5}};
    std::vector<Scalar> alt_axis{Scalar{0}, Scalar{10000}};
    std::vector<ThreeLoopSchedulePoint> anchors;
    anchors.reserve(4);
    for (Scalar m : mach_axis) {
        for (Scalar a : alt_axis) {
            ThreeLoopSchedulePoint p;
            p.mach = m;
            p.altitude_m = a;
            p.k_a = k_a;
            p.k_q = k_q;
            p.k_d = k_d;
            p.k_roll = k_roll;
            p.moment_max = Vector3(Scalar{0.5}, Scalar{5.0}, Scalar{5.0});
            anchors.push_back(p);
        }
    }
    return ThreeLoopScheduler(std::move(mach_axis),
                               std::move(alt_axis),
                               std::move(anchors));
}

}  // namespace

// ===========================================================================
// 1. NoScheduleByDefault — fresh controller has neither schedule active.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, NoScheduleByDefault) {
    ThreeLoopAutopilot ap;
    EXPECT_FALSE(ap.scheduling_active())
        << "default-constructed autopilot must report no classical schedule";
    EXPECT_FALSE(ap.q_normalised_scheduling_active())
        << "default-constructed autopilot must report no q-normalised schedule";
    // Read-only accessors return default-constructed (empty) schedulers
    // so the caller can introspect without UB.
    EXPECT_EQ(ap.q_normalised_schedule().mach_count(), 0);
    EXPECT_EQ(ap.q_normalised_schedule().altitude_count(), 0);
}

// ===========================================================================
// 2. InstallsValidQSchedule — non-empty q-normalised activates the path
//     and (vacuously) leaves classical inactive.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, InstallsValidQSchedule) {
    ThreeLoopAutopilot ap;
    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    EXPECT_TRUE(ap.q_normalised_scheduling_active());
    EXPECT_FALSE(ap.scheduling_active())
        << "classical path must stay inactive — installation does not "
           "spuriously turn it on";
    EXPECT_EQ(ap.q_normalised_schedule().mach_count(), 2);
    EXPECT_EQ(ap.q_normalised_schedule().altitude_count(), 2);
}

// ===========================================================================
// 3. EmptyQScheduleDisables — installing an empty q-normalised schedule
//     clears the active flag.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, EmptyQScheduleDisables) {
    ThreeLoopAutopilot ap;
    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    ASSERT_TRUE(ap.q_normalised_scheduling_active());
    ap.set_schedule_q_normalised(QNormalisedThreeLoopScheduler{});
    EXPECT_FALSE(ap.q_normalised_scheduling_active())
        << "empty q-normalised schedule must disable the path";
    EXPECT_FALSE(ap.scheduling_active())
        << "empty install must NOT spuriously reactivate classical";
}

// ===========================================================================
// 4. QScheduleDisablesClassical — installing a non-empty q-normalised
//     schedule auto-disables an active classical schedule
//     (mutual-exclusion contract documented in the header).
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, QScheduleDisablesClassical) {
    ThreeLoopAutopilot ap;
    // Step 1: install a classical schedule and confirm it activates.
    ap.set_schedule(build_constant_classical_schedule(
        Scalar{2.0}, Scalar{1.0}, Scalar{0.5}, Scalar{0.05}));
    ASSERT_TRUE(ap.scheduling_active());
    ASSERT_FALSE(ap.q_normalised_scheduling_active());

    // Step 2: install a non-empty q-normalised schedule — classical
    // must auto-disable.
    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    EXPECT_TRUE(ap.q_normalised_scheduling_active());
    EXPECT_FALSE(ap.scheduling_active())
        << "q-normalised install must auto-disable an active classical "
           "schedule (mutual-exclusion contract)";
}

// ===========================================================================
// 5. ClassicalScheduleDisablesQNormalised — mirror of test 4:
//     installing a non-empty classical schedule auto-disables an active
//     q-normalised schedule.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, ClassicalScheduleDisablesQNormalised) {
    ThreeLoopAutopilot ap;
    // Step 1: install a q-normalised schedule.
    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    ASSERT_TRUE(ap.q_normalised_scheduling_active());
    ASSERT_FALSE(ap.scheduling_active());

    // Step 2: install a non-empty classical schedule — q-normalised
    // must auto-disable.
    ap.set_schedule(build_constant_classical_schedule(
        Scalar{2.0}, Scalar{1.0}, Scalar{0.5}, Scalar{0.05}));
    EXPECT_TRUE(ap.scheduling_active());
    EXPECT_FALSE(ap.q_normalised_scheduling_active())
        << "classical install must auto-disable an active q-normalised "
           "schedule (mutual-exclusion contract)";
}

// ===========================================================================
// 6. SwitchingBetweenSchedulesPreservesContract — ping-pong q-norm ↔
//     classical N times without state corruption. Each install must
//     leave the other path inactive (the autopilot can hold at most
//     ONE active schedule).
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, SwitchingBetweenSchedulesPreservesContract) {
    ThreeLoopAutopilot ap;

    // Cycle 1: q-norm → classical → q-norm.
    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    EXPECT_TRUE(ap.q_normalised_scheduling_active());
    EXPECT_FALSE(ap.scheduling_active());

    ap.set_schedule(build_constant_classical_schedule(
        Scalar{2.0}, Scalar{1.0}, Scalar{0.5}, Scalar{0.05}));
    EXPECT_TRUE(ap.scheduling_active());
    EXPECT_FALSE(ap.q_normalised_scheduling_active());

    ap.set_schedule_q_normalised(
        build_constant_q_schedule(Scalar{1e3}, Scalar{500}, Scalar{0.5},
                                    Scalar{0.05}));
    EXPECT_TRUE(ap.q_normalised_scheduling_active());
    EXPECT_FALSE(ap.scheduling_active());

    // Cycle 2: q-norm empty → both inactive, classical still empty.
    // Empty install does NOT re-enable the other side.
    ap.set_schedule_q_normalised(QNormalisedThreeLoopScheduler{});
    EXPECT_FALSE(ap.q_normalised_scheduling_active());
    EXPECT_FALSE(ap.scheduling_active())
        << "emptying q-norm must NOT re-enable a previously-deactivated "
           "classical schedule";

    // Cycle 3: classical install after both empty — only classical active.
    ap.set_schedule(build_constant_classical_schedule(
        Scalar{2.0}, Scalar{1.0}, Scalar{0.5}, Scalar{0.05}));
    EXPECT_TRUE(ap.scheduling_active());
    EXPECT_FALSE(ap.q_normalised_scheduling_active());

    // The compute() call below exercises the classical branch one
    // more time — proves the ping-pong did not corrupt the classical
    // scheduler storage (would crash / produce NaN if so).
    const ControlCmd out = ap.compute(identity_nav(), GuidanceCmd{}, 0);
    EXPECT_TRUE(std::isfinite(out.moment_body(0)));
    EXPECT_TRUE(std::isfinite(out.moment_body(1)));
    EXPECT_TRUE(std::isfinite(out.moment_body(2)));
}

// ===========================================================================
// 7. AirDataDerivationPopulatesQ — direct test of the q derivation in
//     `derive_scheduler_air_data` (extended in this change).
//
// At sea-level (h = 0) the simplified barometric density gives
//   ρ(0) = 1.225 · exp(−0 / 8500) = 1.225 kg/m³
// With |vel_ned| = 170 m/s the dynamic pressure is
//   q = 0.5 · 1.225 · 170² = 17701.25 Pa
//
// Mach derivation (independent ISA branch): c(0) ≈ 340.294 m/s, so
// mach = 170 / 340.294 ≈ 0.4995.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, AirDataDerivationPopulatesQ) {
    const NavState nav = nav_at_sea_level_mach_0p5();
    const SchedulerAirData air = derive_scheduler_air_data(nav);

    EXPECT_NEAR(air.altitude_m, 0.0, 1e-12);
    EXPECT_NEAR(air.mach, 0.4995, 0.002)
        << "mach must use ISA-troposphere c at h=0";
    // ρ(0) · ½ · 170² = 0.5 · 1.225 · 28900 = 17701.25 Pa.
    EXPECT_NEAR(air.q_dynamic_pa, 17701.25, 1e-6)
        << "q must use the simplified barometric ρ(0) · ½ · v²";

    // Cross-check at altitude — at h = 8500 m the exponential gives
    // ρ = 1.225 / e ≈ 0.4505 kg/m³, so q = 0.5 · 0.4505 · 170²
    // = 6512.79 Pa. Same |vel_ned| chosen so the only thing changing
    // is the density; isolates the altitude branch.
    NavState nav_alt = nav;
    nav_alt.alt = Scalar{8500.0};
    const SchedulerAirData air_alt = derive_scheduler_air_data(nav_alt);
    const double expected_q_8500m = 0.5 * (1.225 / std::exp(1.0)) * 170.0 * 170.0;
    EXPECT_NEAR(air_alt.q_dynamic_pa, expected_q_8500m, 1e-6);

    // Non-finite altitude must short-circuit to zero (Rule #12).
    NavState nav_nan = nav;
    nav_nan.alt = std::numeric_limits<Scalar>::quiet_NaN();
    const SchedulerAirData air_nan = derive_scheduler_air_data(nav_nan);
    EXPECT_DOUBLE_EQ(air_nan.q_dynamic_pa, 0.0);
    EXPECT_DOUBLE_EQ(air_nan.mach, 0.0);
}

// ===========================================================================
// 8. ComputeUsesQNormalisedWhenActive — NUMERIC PROOF the q-normalised
//     branch runs.
//
// Strategy: pick the ROLL axis because its compute() output is the
// algebraically simplest of the three lateral axes:
//   moment(0) = -K_roll · omega(0)            (no integrator, no lead)
//
// Setup:
//   * Static params:  K_roll = 999.0 (deliberately large).
//   * Schedule:       k_roll_star = 0.05 (q-invariant).
//   * NavState:       sea-level, |v| = 170 m/s, omega(0) = 1.0 rad/s.
//
// Air-data derivation (test 7 verifies these numbers): q ≈ 17701.25 Pa.
// Recovered scheduled K_roll = 0.05 / 17701.25 ≈ 2.825 × 10⁻⁶.
//
// Predicted moment(0):
//   * Static-path:    -999.0 · 1.0 = -999.0 (clamped to -moment_max
//                      if moment_max < 999 — we use moment_max = 1e9
//                      everywhere to keep the comparison un-clamped).
//   * Scheduled-path: -2.825 × 10⁻⁶ · 1.0 = -2.825 × 10⁻⁶.
//
// A 8-order-of-magnitude difference is unambiguous proof that
// compute() used the q-normalised branch (the static and scheduled
// paths cannot collide on this number under any combination of
// rounding).
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, ComputeUsesQNormalisedWhenActive) {
    // Static p_: K_roll = 999 (everything else 0 so other axes vanish).
    ThreeLoopAutopilotParams p;
    p.K_a = Scalar{0};
    p.K_q = Scalar{0};
    p.K_d = Scalar{0};
    p.K_roll = Scalar{999.0};
    p.T_a = Scalar{0};
    p.K_i_a = Scalar{0};
    p.accel_int_clamp = Scalar{1e9};
    p.moment_max = Vector3(Scalar{1e9}, Scalar{1e9}, Scalar{1e9});
    ThreeLoopAutopilot ap(p);

    NavState nav = nav_at_sea_level_mach_0p5();
    nav.omega_body = Vector3(Scalar{1.0}, Scalar{0}, Scalar{0});  // +1 rad/s roll

    // Baseline — static path (no schedule). moment(0) = -999 · 1 = -999.
    const ControlCmd baseline = ap.compute(nav, GuidanceCmd{}, 0);
    EXPECT_NEAR(baseline.moment_body(0), -999.0, 1e-9)
        << "static path must use p_.K_roll = 999";

    // Install q-normalised schedule whose k_roll_star = 0.05.
    // At sea-level Mach 0.5, q ≈ 17701.25 Pa, so recovered K_roll
    // ≈ 0.05 / 17701.25 ≈ 2.825 × 10⁻⁶ — 8 orders of magnitude smaller
    // than the static path.
    ap.set_schedule_q_normalised(build_constant_q_schedule(
        Scalar{1e3}, Scalar{500}, Scalar{0.5}, Scalar{0.05}));
    ASSERT_TRUE(ap.q_normalised_scheduling_active());

    const ControlCmd scheduled = ap.compute(nav, GuidanceCmd{}, 0);

    // The exact algebra:
    //   q = 0.5 · 1.225 · 170² = 17701.25
    //   K_roll = 0.05 / 17701.25 = 2.82461...e-6
    //   moment(0) = -K_roll · 1 = -2.82461e-6
    const double q_expected = 0.5 * 1.225 * 170.0 * 170.0;
    const double k_roll_expected = 0.05 / q_expected;
    const double moment0_expected = -k_roll_expected * 1.0;
    EXPECT_NEAR(scheduled.moment_body(0), moment0_expected, 1e-12)
        << "q-normalised path must use K_roll = k_roll_star / q_dyn = "
        << k_roll_expected;

    // Sanity: scheduled output differs from static by many orders of
    // magnitude (this is what kills any compiler-induced regression
    // that quietly drops the q-normalised branch — a non-finite or
    // off-by-q² output would be caught here too).
    EXPECT_GT(std::abs(baseline.moment_body(0) - scheduled.moment_body(0)),
              100.0)
        << "scheduled output must differ from static by orders of magnitude";
}

// ===========================================================================
// 9. BackwardCompatNoScheduleUsesStatic — without ANY schedule
//     installed, output bit-exactly matches the pre-Phase-D static
//     path (Rule #24 backward compat).
//
// We re-assert one of the existing test_three_loop_autopilot
// invariants (ZeroCommandZeroStateZeroMoment) here so a regression in
// the Phase-D branch shim surfaces in THIS file too.
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, BackwardCompatNoScheduleUsesStatic) {
    ThreeLoopAutopilot ap;
    ASSERT_FALSE(ap.scheduling_active());
    ASSERT_FALSE(ap.q_normalised_scheduling_active());

    // Zero state, zero command → zero moment (the existing
    // ZeroCommandZeroStateZeroMoment fixture).
    const ControlCmd out = ap.compute(identity_nav(), GuidanceCmd{}, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);

    // Roll-rate response uses default p_.K_roll = 0.05 — bit-exact
    // match to the existing test_three_loop_autopilot
    // RollRateDampingSignIsNegative fixture's expected value.
    NavState n = identity_nav();
    n.omega_body = Vector3(Scalar{2.0}, Scalar{0}, Scalar{0});
    const ControlCmd roll = ap.compute(n, GuidanceCmd{}, 0);
    EXPECT_NEAR(roll.moment_body(0), -0.1, 1e-9)
        << "static-K path: moment(0) = -K_roll · omega_x = -0.05 · 2.0 = -0.1";
}

// ===========================================================================
// 10. QNormalisedQClampsAtLaunchPad — q ≈ 0 (zero velocity on the
//      launch pad) is clamped to q_floor = 1 Pa internally by the
//      scheduler. The autopilot must produce a finite output (no
//      NaN/Inf), letting the moment_max gate handle the saturation
//      naturally.
//
// At v=0, h=0:
//   ρ(0) = 1.225 kg/m³
//   q    = 0.5 · 1.225 · 0² = 0 Pa
// The scheduler clamps to q_floor = 1 Pa, so:
//   K_roll = k_roll_star / 1.0 = 0.05  (very large recovered gain)
//   moment(0) = -0.05 · omega(0)
// Finite for any finite omega — this test exercises a 1 rad/s spin so
// the output is non-zero and unambiguous (proves we ran through the
// scheduler, not a NaN-poisoning short-circuit).
// ===========================================================================

TEST(ThreeLoopAutopilotQNormalised, QNormalisedQClampsAtLaunchPad) {
    ThreeLoopAutopilot ap;
    ap.set_schedule_q_normalised(build_constant_q_schedule(
        Scalar{1e3}, Scalar{500}, Scalar{0.5}, Scalar{0.05}));
    ASSERT_TRUE(ap.q_normalised_scheduling_active());

    // Launch-pad nav: zero altitude, zero velocity → q = 0 → q_floor.
    NavState nav = identity_nav();
    nav.alt = Scalar{0};
    nav.vel_ned = Vector3::Zero();
    nav.omega_body = Vector3(Scalar{1.0}, Scalar{0}, Scalar{0});  // 1 rad/s roll

    // Sanity: confirm air-data derivation produces q = 0 (the
    // scheduler will then clamp internally).
    const SchedulerAirData air = derive_scheduler_air_data(nav);
    EXPECT_DOUBLE_EQ(air.q_dynamic_pa, 0.0);
    EXPECT_DOUBLE_EQ(air.mach, 0.0);

    const ControlCmd out = ap.compute(nav, GuidanceCmd{}, 0);

    // All-axis finiteness — Rule #12 contract: a launch-pad query
    // must NOT produce NaN/Inf.
    EXPECT_TRUE(std::isfinite(out.moment_body(0)));
    EXPECT_TRUE(std::isfinite(out.moment_body(1)));
    EXPECT_TRUE(std::isfinite(out.moment_body(2)));

    // With q clamped to 1 Pa, recovered K_roll = 0.05 / 1 = 0.05.
    // moment(0) = -K_roll · omega(0) = -0.05 · 1 = -0.05.
    // (moment_max_star is 1e9 so per-axis cap recovers as 1e9 too —
    // unsaturated.)
    EXPECT_NEAR(out.moment_body(0), -0.05, 1e-9)
        << "launch-pad: K_roll recovered from clamped q_floor = 1 Pa, "
           "so moment(0) = -0.05 · 1.0";
    EXPECT_FALSE(out.saturated)
        << "moment_max_star = 1e9 ⇒ effective moment_max = 1e9 (q_floor), "
           "no saturation on a 0.05 N·m output";
}
