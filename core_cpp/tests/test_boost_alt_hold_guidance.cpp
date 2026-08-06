// SPDX-License-Identifier: Apache-2.0
//
// test_boost_alt_hold_guidance.cpp — J-M130-FIX2 unit tests for
// BoostAltHoldGuidance, the boost-phase climb / altitude-hold law that mirrors
// M130's `_altitude_autopilot` (docs/M130_CRUISE_GAP_REPORT.md §3 fix #2).
//
// The behavioural contract this pins:
//   1. Below the hold altitude ⇒ the law commands nose-UP (climb) — positive
//      elevation relative to a level flight path.
//   2. Above the hold altitude ⇒ the law commands nose-DOWN.
//   3. The proportional authority scales with dynamic pressure q̄ (the M130
//      signature): the SAME altitude error at higher q̄ produces a larger P
//      contribution (verified via the accel-path being altitude-error driven +
//      the attitude climb increasing with speed until the P clamp saturates).
//   4. Airspeed floor ⇒ a stationary / rail-bound vehicle coasts (no command).
//   5. Rule #12 IEEE-754: a non-finite nav state yields a safe coast, never a
//      poisoned command.
//   6. Rule #20 determinism: same inputs → bit-identical outputs across two
//      freshly-constructed laws.
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <optional>

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace {

using jihad::Scalar;
using jihad::gnc::BoostAltHoldConfig;
using jihad::gnc::BoostAltHoldGuidance;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::StoredVec3;
using jihad::gnc::TargetState;

// Nose elevation above the horizon (rad) encoded in a body→NED scalar-first
// quaternion's forward axis. The law builds the command quat from
// bearing+elevation, so we invert: forward_ned = R(q)·[1,0,0], elevation =
// asin(-forward_down).
Scalar elevation_from_quat(const StoredVec3& /*unused*/, const GuidanceCmd& c) {
    const auto& q = c.quat_cmd;
    const Scalar w = q(0), x = q(1), y = q(2), z = q(3);
    // Forward (body +x) rotated to NED. Standard scalar-first rotation.
    const Scalar fx = 1 - 2 * (y * y + z * z);
    const Scalar fy = 2 * (x * y + w * z);
    const Scalar fz = 2 * (x * z - w * y);
    (void)fx;
    (void)fy;
    const Scalar horiz = std::hypot(fx, fy);
    return std::atan2(-fz, std::max(horiz, Scalar{1e-9}));
}

// Level-flight nav at a given altitude + horizontal speed (climbing rate 0).
NavState level_nav(Scalar alt_m, Scalar speed_mps, Scalar t_s = 1.0) {
    NavState nav;
    nav.t = t_s;
    nav.pos_ned = StoredVec3(0.0, 0.0, -alt_m);   // NED down = −altitude
    nav.vel_ned = StoredVec3(speed_mps, 0.0, 0.0);  // due north, level
    nav.quat = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    nav.alt = alt_m;
    return nav;
}

// ---------------------------------------------------------------------------
// 1. Below the hold altitude ⇒ climb command (nose up).
// ---------------------------------------------------------------------------
TEST(BoostAltHold, BelowHoldAltitudeCommandsClimb) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 1500.0;
    BoostAltHoldGuidance law(cfg);
    // Two ticks so the integral + derivative develop (dt > 0).
    const NavState n0 = level_nav(200.0, 250.0, 0.5);
    law.compute(n0, std::nullopt, 1);
    const NavState n1 = level_nav(210.0, 250.0, 0.6);
    const GuidanceCmd c = law.compute(n1, std::nullopt, 1);

    ASSERT_TRUE(c.has_quat_cmd);
    const Scalar elev = elevation_from_quat(n1.vel_ned, c);
    EXPECT_GT(elev, 0.0) << "far below the hold altitude must command nose-up";
    EXPECT_EQ(c.mode, MissionMode::Boost);
    // Accel path pulls UP (a_z more negative than −g in NED down-positive).
    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_LT(c.accel_cmd_ned(2), -9.80665)
        << "below hold altitude the vertical accel must exceed 1g upward";
}

// ---------------------------------------------------------------------------
// 2. Above the hold altitude ⇒ descend command (nose down).
// ---------------------------------------------------------------------------
TEST(BoostAltHold, AboveHoldAltitudeCommandsDescent) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 500.0;
    BoostAltHoldGuidance law(cfg);
    const NavState n0 = level_nav(2000.0, 250.0, 0.5);
    law.compute(n0, std::nullopt, 1);
    const NavState n1 = level_nav(2000.0, 250.0, 0.6);
    const GuidanceCmd c = law.compute(n1, std::nullopt, 1);

    ASSERT_TRUE(c.has_quat_cmd);
    const Scalar elev = elevation_from_quat(n1.vel_ned, c);
    // Above the hold band the P/I terms push the nose down (below the trim α).
    EXPECT_LT(elev, 0.10) << "above the hold altitude must not command a climb";
    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_GT(c.accel_cmd_ned(2), -9.80665)
        << "above hold altitude the upward accel must be less than 1g";
}

// ---------------------------------------------------------------------------
// 3. Dynamic-pressure scaling — higher q̄ ⇒ stronger proportional climb.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, ProportionalAuthorityScalesWithDynamicPressure) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 3000.0;
    cfg.p_term_clamp_rad = 10.0;  // lift the P clamp so scaling is observable
    cfg.cmd_limit_rad = 10.0;     // and the total-command clamp (else both saturate)

    auto climb_at_speed = [&](Scalar speed) {
        BoostAltHoldGuidance law(cfg);
        const NavState n0 = level_nav(500.0, speed, 0.5);
        law.compute(n0, std::nullopt, 1);
        const NavState n1 = level_nav(500.0, speed, 0.6);
        const GuidanceCmd c = law.compute(n1, std::nullopt, 1);
        return elevation_from_quat(n1.vel_ned, c);
    };

    const Scalar slow = climb_at_speed(120.0);   // low q̄
    const Scalar fast = climb_at_speed(320.0);   // high q̄
    EXPECT_GT(fast, slow)
        << "the M130 signature: climb authority grows with dynamic pressure";
}

// ---------------------------------------------------------------------------
// 4. Airspeed floor ⇒ coast (rail-launch safety gate).
// ---------------------------------------------------------------------------
TEST(BoostAltHold, BelowAirspeedFloorCoasts) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 1000.0;
    cfg.min_airspeed_mps = 20.0;
    BoostAltHoldGuidance law(cfg);
    const NavState n = level_nav(0.0, 2.0, 0.01);  // barely moving on the rail
    const GuidanceCmd c = law.compute(n, std::nullopt, 0);
    EXPECT_EQ(c.mode, MissionMode::Coast);
    EXPECT_FALSE(c.has_quat_cmd);
    EXPECT_FALSE(c.has_accel_cmd);
}

// ---------------------------------------------------------------------------
// 5. Rule #12 — non-finite nav state ⇒ safe coast (no poisoned command).
// ---------------------------------------------------------------------------
TEST(BoostAltHold, NonFiniteNavCoastsSafely) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 1000.0;
    BoostAltHoldGuidance law(cfg);
    NavState n = level_nav(500.0, 250.0, 0.5);
    n.vel_ned = StoredVec3(std::numeric_limits<Scalar>::quiet_NaN(), 0.0, 0.0);
    const GuidanceCmd c = law.compute(n, std::nullopt, 1);
    EXPECT_EQ(c.mode, MissionMode::Coast);
    EXPECT_FALSE(c.has_quat_cmd);
}

// ---------------------------------------------------------------------------
// 6. Rule #20 — determinism: two fresh laws, same inputs → identical output.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, DeterministicAcrossFreshInstances) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 2000.0;

    auto run = [&]() {
        BoostAltHoldGuidance law(cfg);
        const NavState n0 = level_nav(300.0, 280.0, 0.5);
        law.compute(n0, std::nullopt, 1);
        const NavState n1 = level_nav(340.0, 280.0, 0.6);
        return law.compute(n1, std::nullopt, 1);
    };
    const GuidanceCmd a = run();
    const GuidanceCmd b = run();
    ASSERT_TRUE(a.has_quat_cmd && b.has_quat_cmd);
    EXPECT_DOUBLE_EQ(a.quat_cmd(0), b.quat_cmd(0));
    EXPECT_DOUBLE_EQ(a.quat_cmd(1), b.quat_cmd(1));
    EXPECT_DOUBLE_EQ(a.quat_cmd(2), b.quat_cmd(2));
    EXPECT_DOUBLE_EQ(a.quat_cmd(3), b.quat_cmd(3));
    ASSERT_TRUE(a.has_accel_cmd && b.has_accel_cmd);
    EXPECT_DOUBLE_EQ(a.accel_cmd_ned(2), b.accel_cmd_ned(2));
}

// ---------------------------------------------------------------------------
// 7. name() contract — the registry id.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, ReportsRegisteredName) {
    BoostAltHoldGuidance law;
    EXPECT_STREQ(law.name(), "boost-alt-hold");
}

// ---------------------------------------------------------------------------
// 8. reset() restores the configured hold altitude + clears controller state.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, ResetRestoresConfiguredAltitudeAndClearsState) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 1200.0;
    BoostAltHoldGuidance law(cfg);
    const NavState n0 = level_nav(300.0, 250.0, 0.5);
    law.compute(n0, std::nullopt, 1);
    const NavState n1 = level_nav(320.0, 250.0, 0.6);
    const GuidanceCmd before = law.compute(n1, std::nullopt, 1);

    law.reset();
    // Re-run the identical two-tick sequence: reset must reproduce the first
    // pass bit-for-bit (integrator + derivative filter cleared, altitude
    // re-pinned to the configured 1200 m).
    law.compute(n0, std::nullopt, 1);
    const GuidanceCmd after = law.compute(n1, std::nullopt, 1);
    ASSERT_TRUE(before.has_quat_cmd && after.has_quat_cmd);
    EXPECT_DOUBLE_EQ(before.quat_cmd(0), after.quat_cmd(0));
    EXPECT_DOUBLE_EQ(before.quat_cmd(2), after.quat_cmd(2));
}

// ---------------------------------------------------------------------------
// 9. J-BOOST-ALT-HOLD-DATUM (Rule #2/#41/#101) — the configured hold altitude
//    is AGL (above the launch site). When nav.alt is MSL (long-range / ECEF nav
//    path) the law adds launch_alt_m so the setpoint is referenced to the SAME
//    datum as the feedback. Founding-defect regression: a 200 m AGL loft at a
//    2255 m site was read as 200 m MSL ⇒ −2055 m error ⇒ a hard nose-down dive.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, MslDatumReferencesHoldToLaunchSite) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 200.0;   // 200 m ABOVE the launch site (AGL)
    cfg.launch_alt_m = 2255.0;     // surveyed pad MSL altitude
    cfg.nav_alt_is_msl = true;     // long-range / ECEF nav feeds MSL nav.alt
    BoostAltHoldGuidance law(cfg);
    // Just off the rail, at the pad altitude expressed as MSL, climbing.
    const NavState n0 = level_nav(2255.0, 200.0, 0.5);
    law.compute(n0, std::nullopt, 1);
    const NavState n1 = level_nav(2256.0, 200.0, 0.6);
    const GuidanceCmd c = law.compute(n1, std::nullopt, 1);

    ASSERT_TRUE(c.has_quat_cmd);
    const Scalar elev = elevation_from_quat(n1.vel_ned, c);
    EXPECT_GT(elev, 0.0) << "MSL feedback at the pad must climb toward site+200 m, "
                            "not dive toward 200 m MSL (the founding defect)";
    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_LT(c.accel_cmd_ned(2), -9.80665)
        << "below the resolved (site+hold) altitude ⇒ >1g upward";
}

// ---------------------------------------------------------------------------
// 10. MSL datum — above the RESOLVED (site+hold) altitude commands descent, so
//     the loft still terminates at the right ceiling (site+200 m), not runaway.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, MslDatumDescendsAboveResolvedHold) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 200.0;
    cfg.launch_alt_m = 2255.0;
    cfg.nav_alt_is_msl = true;
    BoostAltHoldGuidance law(cfg);
    // 300 m above the resolved 2455 m hold ⇒ must command descent.
    const NavState n0 = level_nav(2755.0, 250.0, 0.5);
    law.compute(n0, std::nullopt, 1);
    const NavState n1 = level_nav(2755.0, 250.0, 0.6);
    const GuidanceCmd c = law.compute(n1, std::nullopt, 1);

    ASSERT_TRUE(c.has_accel_cmd);
    EXPECT_GT(c.accel_cmd_ned(2), -9.80665)
        << "above the resolved hold altitude ⇒ <1g upward (descent)";
}

// ---------------------------------------------------------------------------
// 11. Flat-NED datum, sea-level site — launch_alt_m = 0 keeps every sea-level
//     flat catalog BIT-IDENTICAL to the pre-datum law (Rule #20). (An ELEVATED
//     flat site is intentionally NOT bit-identical anymore: the air-data MSL
//     offset corrects its ISA density to the true site air — see test 12.)
// ---------------------------------------------------------------------------
TEST(BoostAltHold, FlatSeaLevelSiteBitIdentical) {
    BoostAltHoldConfig cfg_legacy;
    cfg_legacy.hold_altitude_m = 200.0;
    cfg_legacy.nav_alt_is_msl = false;   // launch_alt_m left at default (unset)
    BoostAltHoldConfig cfg_zero = cfg_legacy;
    cfg_zero.launch_alt_m = 0.0;         // surveyed sea-level site
    BoostAltHoldGuidance law_legacy(cfg_legacy);
    BoostAltHoldGuidance law_zero(cfg_zero);

    const NavState n0 = level_nav(50.0, 250.0, 0.5);
    const NavState n1 = level_nav(60.0, 250.0, 0.6);
    law_legacy.compute(n0, std::nullopt, 1);
    law_zero.compute(n0, std::nullopt, 1);
    const GuidanceCmd a = law_legacy.compute(n1, std::nullopt, 1);
    const GuidanceCmd b = law_zero.compute(n1, std::nullopt, 1);

    ASSERT_TRUE(a.has_quat_cmd && b.has_quat_cmd);
    EXPECT_DOUBLE_EQ(a.quat_cmd(0), b.quat_cmd(0));
    EXPECT_DOUBLE_EQ(a.quat_cmd(2), b.quat_cmd(2));
    ASSERT_TRUE(a.has_accel_cmd && b.has_accel_cmd);
    EXPECT_DOUBLE_EQ(a.accel_cmd_ned(2), b.accel_cmd_ned(2));
    EXPECT_DOUBLE_EQ(a.alt_datum_m, 0.0);
    EXPECT_DOUBLE_EQ(a.air_alt_msl_offset_m, 0.0);
    EXPECT_DOUBLE_EQ(b.air_alt_msl_offset_m, 0.0);
}

// ---------------------------------------------------------------------------
// 12. Frame invariance (J-BOOST-ALT-HOLD-DATUM density fix, Rule #20/#105) —
//     the SAME physical state seen through the flat view (pad-relative
//     nav.alt=100, site 2255 m) and the MSL view (nav.alt=2355) must produce
//     BIT-IDENTICAL commands: both loops run in AGL (100 m) and both air-data
//     lookups run at true MSL (2355 m). 100+2255=2355 is exact in FP, so
//     EXPECT_DOUBLE_EQ is legitimate. This is the guarantee the user set:
//     control computes from the TRUE altitude regardless of nav frame.
// ---------------------------------------------------------------------------
TEST(BoostAltHold, FlatAndMslViewsOfSameStateBitIdentical) {
    BoostAltHoldConfig cfg_flat;
    cfg_flat.hold_altitude_m = 200.0;
    cfg_flat.launch_alt_m = 2255.0;
    cfg_flat.nav_alt_is_msl = false;   // flat view: nav.alt is pad-relative
    BoostAltHoldConfig cfg_msl = cfg_flat;
    cfg_msl.nav_alt_is_msl = true;     // MSL view: nav.alt is true MSL
    BoostAltHoldGuidance law_flat(cfg_flat);
    BoostAltHoldGuidance law_msl(cfg_msl);

    // Same physical state: 100 m above a 2255 m pad, then 110 m.
    law_flat.compute(level_nav(100.0, 250.0, 0.5), std::nullopt, 1);
    law_msl.compute(level_nav(2355.0, 250.0, 0.5), std::nullopt, 1);
    const GuidanceCmd a = law_flat.compute(level_nav(110.0, 250.0, 0.6),
                                           std::nullopt, 1);
    const GuidanceCmd b = law_msl.compute(level_nav(2365.0, 250.0, 0.6),
                                          std::nullopt, 1);

    ASSERT_TRUE(a.has_quat_cmd && b.has_quat_cmd);
    EXPECT_DOUBLE_EQ(a.quat_cmd(0), b.quat_cmd(0));
    EXPECT_DOUBLE_EQ(a.quat_cmd(2), b.quat_cmd(2));
    ASSERT_TRUE(a.has_accel_cmd && b.has_accel_cmd);
    EXPECT_DOUBLE_EQ(a.accel_cmd_ned(2), b.accel_cmd_ned(2));
    ASSERT_TRUE(a.has_fin_cmd_direct == b.has_fin_cmd_direct);
    if (a.has_fin_cmd_direct) {
        for (int i = 0; i < 4; ++i) {
            EXPECT_DOUBLE_EQ(a.fin_cmd_direct(i), b.fin_cmd_direct(i));
        }
    }
    // The dual datums: flat subtracts 0 / adds 2255; MSL subtracts 2255 / adds 0.
    EXPECT_DOUBLE_EQ(a.alt_datum_m, 0.0);
    EXPECT_DOUBLE_EQ(a.air_alt_msl_offset_m, 2255.0);
    EXPECT_DOUBLE_EQ(b.alt_datum_m, 2255.0);
    EXPECT_DOUBLE_EQ(b.air_alt_msl_offset_m, 0.0);
    // Same AGL setpoint either way.
    EXPECT_DOUBLE_EQ(a.alt_setpoint_m, b.alt_setpoint_m);
}

}  // namespace
