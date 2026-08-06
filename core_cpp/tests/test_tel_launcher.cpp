// SPDX-License-Identifier: Apache-2.0
//
// test_tel_launcher.cpp — TelLauncher tests for R7.21.9.
//
// First archetype to use ALL 6 lifecycle states + first with time-
// varying body orientation during Erecting + first with INS alignment
// phase. Test plan:
//
//   1. Construction + config validation (6 tests)
//   2. Initialization (3 tests)
//   3. Authority gate (3 tests)
//   4. Erecting phase — time-varying body quat (4 tests):
//        - Body-X rotates from horizontal toward vertical
//        - Rocket position stays at site origin during erection
//        - Erection progress monotonic 0..1
//        - Erecting → Aligned transition
//   5. Aligned phase (3 tests):
//        - Rocket stationary during INS settle
//        - Aligned → Ignition transition after alignment_time_s
//        - Body quat held at target erection angle
//   6. Ignition phase (3 tests):
//        - Main motor accelerates rocket along rail
//        - Rail exit transitions to Releasing
//        - Body quat unchanged through Ignition
//   7. Releasing + Free (2 tests)
//   8. Tip-off (2 tests)
//   9. Adversarial input hardening (Rule #12, 4 tests)
//  10. JSON config + registry factory (3 tests)
//  11. Industry baseline anchors (Rule #19, 2 tests):
//        - Iskander 9P78-1 full lifecycle in 60-180 s + INS ≤ 10 s
//        - HIMARS-class config completes in tighter window
//
// @req SR-LAUNCH-TEL-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <memory>

#include "jihad/math/quaternion.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/tel_launcher.hpp"
#include "launcher_test_helpers.hpp"

namespace launchers = jihad::sim::launchers;
using jihad::Vector3;
using jihad::Vector4;
using jihad::test::VerticalQuat;

namespace {

constexpr double kG0 = 9.80665;
constexpr double kPi = 3.141592653589793;
constexpr double kDeg2Rad = kPi / 180.0;

// Truck sits on level ground with body-X pointing north (horizontal).
// site_orient_quat = identity.
Vector4 LevelTruckQuat() { return Vector4(1.0, 0.0, 0.0, 0.0); }

launchers::TelLauncher::Config MakeIskanderConfig() {
    launchers::TelLauncher::Config cfg;
    cfg.rail_length_m = 7.0;
    cfg.tube_friction_coefficient = 0.05;
    cfg.tip_off_time_constant_s = 0.010;
    cfg.start_erection_angle_deg = 0.0;
    cfg.target_erection_angle_deg = 90.0;
    cfg.erection_time_s = 90.0;
    cfg.alignment_time_s = 10.0;
    cfg.chamber_pressure_peak_Pa = 5.0e5;
    cfg.chamber_burn_time_s = 3.0;
    cfg.bore_diameter_m = 0.92;
    cfg.trigger = {launchers::TriggerKind::ChamberPressure, 5.0e5, 0.0};
    return cfg;
}

// Reduced-scale config for fast lifecycle tests (10 s erect + 2 s align).
launchers::TelLauncher::Config MakeFastConfig() {
    auto cfg = MakeIskanderConfig();
    cfg.erection_time_s = 10.0;
    cfg.alignment_time_s = 2.0;
    cfg.rail_length_m = 3.0;
    return cfg;
}

}  // namespace

// ===========================================================================
// 1. Construction + config validation
// ===========================================================================

TEST(TelConstruction, DefaultConfigConstructs) {
    EXPECT_NO_THROW({ launchers::TelLauncher tel; });
}

TEST(TelConstruction, ArchetypeIdIsTel) {
    launchers::TelLauncher tel;
    EXPECT_STREQ(tel.archetype_id(), "tel");
}

TEST(TelConstruction, IskanderConfigConstructs) {
    EXPECT_NO_THROW({ launchers::TelLauncher tel{MakeIskanderConfig()}; });
}

TEST(TelConstruction, RejectsExcessiveRail) {
    auto cfg = MakeIskanderConfig();
    cfg.rail_length_m = 50.0;
    EXPECT_THROW(launchers::TelLauncher{cfg}, std::invalid_argument);
}

TEST(TelConstruction, RejectsTooShortErection) {
    auto cfg = MakeIskanderConfig();
    cfg.erection_time_s = 5.0;
    EXPECT_THROW(launchers::TelLauncher{cfg}, std::invalid_argument);
}

TEST(TelConstruction, RejectsTargetAngleBelowStart) {
    auto cfg = MakeIskanderConfig();
    cfg.start_erection_angle_deg = 45.0;
    cfg.target_erection_angle_deg = 30.0;  // < start
    EXPECT_THROW(launchers::TelLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 2. Initialization
// ===========================================================================

TEST(TelInit, StartsHorizontal) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());
    EXPECT_NEAR(tel.erection_angle_deg(), 0.0, 1e-9);

    // Body-X = first column of R(quat). For identity quat + 0° pitch,
    // body-X = (1, 0, 0) in NED (pointing north, horizontal).
    const auto& axis = tel.rail_axis_ned();
    EXPECT_NEAR(axis.x(), 1.0, 1e-9);
    EXPECT_NEAR(axis.z(), 0.0, 1e-9);
}

TEST(TelInit, IskanderBoreArea) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    EXPECT_NEAR(tel.bore_area_m2(), kPi * 0.92 * 0.92 / 4.0, 1e-9);
}

TEST(TelInit, StartsInAttachedWithNoGo) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());
    EXPECT_EQ(tel.status().phase, launchers::LifecyclePhase::Attached);
    EXPECT_FALSE(tel.external_command_received());
    EXPECT_NEAR(tel.erection_progress(), 0.0, 1e-9);
}

// ===========================================================================
// 3. Authority gate
// ===========================================================================

TEST(TelAuthority, StaysInAttachedWithoutGo) {
    auto cfg = MakeFastConfig();
    cfg.trigger.fallback_time_s = 0.0;  // no fallback

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    for (int i = 0; i < 100; ++i) tel.step(i * 0.1, 0.1, state);
    EXPECT_EQ(tel.status().phase, launchers::LifecyclePhase::Attached);
}

TEST(TelAuthority, GoTriggersErecting) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    tel.step(0.0, 0.1, state);
    EXPECT_TRUE(tel.is_erecting());
}

TEST(TelAuthority, TimeTriggerAuthority) {
    auto cfg = MakeFastConfig();
    cfg.trigger = {launchers::TriggerKind::Time, 0.5, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    // No external GO — Time trigger fires at 0.5 s.
    bool reached_erecting = false;
    for (int i = 0; i < 20; ++i) {
        tel.step(i * 0.1, 0.1, state);
        if (tel.is_erecting()) { reached_erecting = true; break; }
    }
    EXPECT_TRUE(reached_erecting);
}

// ===========================================================================
// 4. Erecting phase — time-varying body orientation
// ===========================================================================

TEST(TelErecting, BodyRotatesHorizontalToVertical) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    tel.step(0.0, 0.1, state);
    ASSERT_TRUE(tel.is_erecting());

    // Drive halfway through Erecting (5 s of 10 s).
    for (int i = 1; i <= 50; ++i) tel.step(i * 0.1, 0.1, state);

    // Angle should be ~45° at halfway.
    EXPECT_NEAR(tel.erection_angle_deg(), 45.0, 2.0);

    // Body-X axis should be roughly halfway between north (1,0,0) and
    // up (0,0,-1).
    const auto& axis = tel.rail_axis_ned();
    EXPECT_NEAR(axis.x(), std::cos(45.0 * kDeg2Rad), 0.05);
    EXPECT_NEAR(axis.z(), -std::sin(45.0 * kDeg2Rad), 0.05);
}

TEST(TelErecting, RocketStationaryDuringErection) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 1.0e6;  // huge — must be ignored
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 50; ++i) tel.step(i * 0.1, 0.1, state);
    ASSERT_TRUE(tel.is_erecting());

    EXPECT_NEAR(tel.rail_distance_m(), 0.0, 1e-12);
    EXPECT_NEAR(tel.velocity_along_rail_m_s(), 0.0, 1e-12);
    EXPECT_NEAR(state.pos_ned.norm(), 0.0, 1e-9);
}

TEST(TelErecting, ProgressMonotonic) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    tel.step(0.0, 0.1, state);

    double prev = tel.erection_progress();
    for (int i = 1; i < 100; ++i) {
        tel.step(i * 0.1, 0.1, state);
        if (!tel.is_erecting()) break;
        const double p = tel.erection_progress();
        EXPECT_GE(p, prev);
        EXPECT_LE(p, 1.0);
        prev = p;
    }
}

TEST(TelErecting, TransitionsToAlignedAtCompletion) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    bool reached_aligned = false;
    for (int i = 0; i < 200; ++i) {
        tel.step(i * 0.1, 0.1, state);
        if (tel.is_aligning()) { reached_aligned = true; break; }
    }
    EXPECT_TRUE(reached_aligned);
    EXPECT_NEAR(tel.erection_angle_deg(), 90.0, 1e-6);
}

// ===========================================================================
// 5. Aligned phase
// ===========================================================================

TEST(TelAligned, RocketStationaryDuringINS) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    int i = 0;
    while (!tel.is_aligning() && i < 500) {
        tel.step(i * 0.1, 0.1, state);
        ++i;
    }
    ASSERT_TRUE(tel.is_aligning());

    EXPECT_NEAR(tel.rail_distance_m(), 0.0, 1e-12);
    EXPECT_NEAR(state.pos_ned.norm(), 0.0, 1e-9);
}

TEST(TelAligned, TransitionsToIgnitionAfterAlignmentTime) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    // Drive through Attached + Erecting + Aligned (10 + 2 = 12 s).
    bool reached_ignition = false;
    for (int i = 0; i < 200; ++i) {
        tel.step(i * 0.1, 0.1, state);
        if (tel.is_ignited()) { reached_ignition = true; break; }
    }
    EXPECT_TRUE(reached_ignition);
}

TEST(TelAligned, BodyQuatHeldAtTargetAngle) {
    launchers::TelLauncher tel{MakeFastConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 150; ++i) {
        tel.step(i * 0.1, 0.1, state);
        if (tel.is_aligning()) break;
    }
    ASSERT_TRUE(tel.is_aligning());

    const double angle_before = tel.erection_angle_deg();
    for (int i = 150; i < 170; ++i) tel.step(i * 0.1, 0.1, state);
    EXPECT_NEAR(tel.erection_angle_deg(), angle_before, 1e-9);
}

// ===========================================================================
// 6. Ignition phase — main motor + rail traversal
// ===========================================================================

TEST(TelIgnition, MainMotorAccelerates) {
    // Moderate pressure so the rocket doesn't exit the rail in a single
    // tick. With p=5e5 Pa × A_bore (0.665 m²) = 3.32e5 N over 3800 kg =
    // 87.4 m/s² → exit time sqrt(2·10/87.4) = 0.48 s. So with rail_len=10
    // and dt=0.001, we have ~480 ticks of Ignition before release.
    auto cfg = MakeFastConfig();
    cfg.rail_length_m = 10.0;
    cfg.chamber_pressure_peak_Pa = 5.0e5;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    // Drive uniform dt through Attached + Erecting (10 s) + Aligned (2 s).
    const double dt = 0.001;
    int i = 0;
    while (!tel.is_ignited() && i < 100000) {
        tel.step(i * dt, dt, state);
        ++i;
    }
    ASSERT_TRUE(tel.is_ignited());

    // Now measure 10 ticks (10 ms) of Ignition.
    const double v_start = tel.velocity_along_rail_m_s();
    for (int k = 0; k < 10; ++k) {
        tel.step((i + k) * dt, dt, state);
    }
    const double v_end = tel.velocity_along_rail_m_s();
    EXPECT_GT(v_end, v_start);
}

TEST(TelIgnition, RailExitTransitionsToReleasing) {
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.rail_length_m = 2.0;  // very short rail for fast exit
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        tel.step(i * 0.01, 0.01, state);
        if (tel.is_released()) break;
    }
    EXPECT_TRUE(tel.is_released());
    EXPECT_GE(tel.rail_distance_m(), 2.0 - 0.5);
}

TEST(TelIgnition, BodyQuatHeldDuringRailClimb) {
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 130; ++i) tel.step(i * 0.1, 0.1, state);
    ASSERT_TRUE(tel.is_ignited());

    const auto angle_at_ign = tel.erection_angle_deg();
    for (int i = 130; i < 140; ++i) tel.step(i * 0.01, 0.01, state);
    EXPECT_NEAR(tel.erection_angle_deg(), angle_at_ign, 1e-9);
}

// ===========================================================================
// 7. Releasing + Free
// ===========================================================================

TEST(TelReleasing, FullLifecycleCompletes) {
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.rail_length_m = 2.0;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    bool released = false;
    for (int i = 0; i < 10000; ++i) {
        const bool attached = tel.step(i * 0.01, 0.01, state);
        if (!attached) { released = true; break; }
    }
    EXPECT_TRUE(released);
    EXPECT_TRUE(tel.is_released());
}

TEST(TelReleasing, ReleaseEventContainsTipOff) {
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.rail_length_m = 2.0;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 10000; ++i) {
        if (!tel.step(i * 0.01, 0.01, state)) break;
    }
    ASSERT_TRUE(tel.is_released());

    auto evt = tel.compute_release_event();
    // Vertical erection → g_perp = 0 → omega = 0.
    EXPECT_NEAR(evt.tip_off_omega_body.norm(), 0.0, 1e-9);
}

// ===========================================================================
// 8. Tip-off
// ===========================================================================

TEST(TelTipOff, ZeroForVerticalErection) {
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.rail_length_m = 2.0;
    cfg.target_erection_angle_deg = 90.0;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 10000; ++i) {
        if (!tel.step(i * 0.01, 0.01, state)) break;
    }
    ASSERT_TRUE(tel.is_released());

    auto evt = tel.compute_release_event();
    EXPECT_NEAR(evt.tip_off_omega_body.norm(), 0.0, 1e-9);
}

TEST(TelTipOff, NonZeroForPartialErection) {
    // 60° erection → rail tilted from vertical by 30° → g_perp non-zero.
    auto cfg = MakeFastConfig();
    cfg.chamber_pressure_peak_Pa = 5.0e6;
    cfg.rail_length_m = 2.0;
    cfg.target_erection_angle_deg = 60.0;
    cfg.trigger = {launchers::TriggerKind::Time, 100.0, 0.0};

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    for (int i = 0; i < 10000; ++i) {
        if (!tel.step(i * 0.01, 0.01, state)) break;
    }
    ASSERT_TRUE(tel.is_released());

    auto evt = tel.compute_release_event();
    // sin(30°) = 0.5, omega = g · 0.5 · 0.01 ≈ 0.049 rad/s.
    const double expected = kG0 * 0.5 * 0.010;
    EXPECT_NEAR(evt.tip_off_omega_body.y(), expected, 1e-4);
}

// ===========================================================================
// 9. Adversarial input hardening (Rule #12)
// ===========================================================================

TEST(TelAdversarial, NaNMassFreezes) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = std::nan("");
    state.thrust_N = 5.0e5;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    EXPECT_TRUE(tel.step(0.0, 0.1, state));
    EXPECT_NEAR(state.vel_ned.norm(), 0.0, 1e-12);
}

TEST(TelAdversarial, ZeroDtThrows) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    EXPECT_THROW(tel.step(0.0, 0.0, state), std::invalid_argument);
}

TEST(TelAdversarial, RejectsZeroGravity) {
    auto cfg = MakeIskanderConfig();
    cfg.gravity_m_s2 = 0.0;
    EXPECT_THROW(launchers::TelLauncher{cfg}, std::invalid_argument);
}

TEST(TelAdversarial, RejectsExcessivePressure) {
    auto cfg = MakeIskanderConfig();
    cfg.chamber_pressure_peak_Pa = 2.0e8;
    EXPECT_THROW(launchers::TelLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 10. JSON config + registry factory
// ===========================================================================

TEST(TelJson, ParsesIskanderConfig) {
    nlohmann::json j = {
        {"rail_length_m", 7.0},
        {"erection_time_s", 90.0},
        {"alignment_time_s", 10.0},
        {"chamber_pressure_peak_Pa", 5.0e5},
        {"bore_diameter_m", 0.92},
    };
    auto cfg = launchers::TelLauncher::parse_config(j);
    EXPECT_DOUBLE_EQ(cfg.rail_length_m, 7.0);
    EXPECT_DOUBLE_EQ(cfg.erection_time_s, 90.0);
    EXPECT_DOUBLE_EQ(cfg.bore_diameter_m, 0.92);
}

TEST(TelJson, ParsesChamberPressureTrigger) {
    nlohmann::json j = {
        {"rail_length_m", 7.0},
        {"erection_time_s", 90.0},
        {"trigger", {{"kind", "chamber_pressure"},
                     {"threshold", 5.0e5},
                     {"fallback_time_s", 5.0}}},
    };
    auto cfg = launchers::TelLauncher::parse_config(j);
    EXPECT_EQ(cfg.trigger.kind, launchers::TriggerKind::ChamberPressure);
    EXPECT_DOUBLE_EQ(cfg.trigger.threshold, 5.0e5);
}

TEST(TelJson, RegistryFactoryCreatesDalB) {
    launchers::force_link_launcher_registrations();
    auto& reg = launchers::launcher_registry();
    ASSERT_TRUE(reg.has("tel"));

    nlohmann::json j = {
        {"rail_length_m", 7.0},
        {"erection_time_s", 90.0},
    };
    auto launcher = reg.create("tel", j);
    ASSERT_NE(launcher, nullptr);
    EXPECT_STREQ(launcher->archetype_id(), "tel");

    const auto entries = reg.list();
    auto it = std::find_if(entries.begin(), entries.end(),
        [](const auto& m) { return m.id == "tel"; });
    ASSERT_NE(it, entries.end());
    EXPECT_EQ(it->dal, ::jihad::gnc::DalLevel::B);
}

// ===========================================================================
// 11. Industry baseline anchors (Rule #19)
// ===========================================================================
//
// Iskander 9P78-1 (SS-26 Stone) — IISS Military Balance 2018:
//   - Erection time:      ~90 s
//   - INS alignment:      ~10 s
//   - Total deploy time:  100-110 s from convoy to ready-to-launch
//   - Tolerance:          ±15% on erection per LAUNCHER_TAXONOMY §6.2

TEST(TelBaseline, IskanderDeployTimeInEnvelope) {
    launchers::TelLauncher tel{MakeIskanderConfig()};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 3800.0;
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    double t_aligned = -1.0;
    double t_ignited = -1.0;
    for (int i = 0; i < 12000; ++i) {  // 120 s @ 10 ms
        const double t = i * 0.01;
        tel.step(t, 0.01, state);
        if (tel.is_aligning() && t_aligned < 0.0) t_aligned = t;
        if (tel.is_ignited() && t_ignited < 0.0) {
            t_ignited = t;
            break;
        }
    }
    // Published 90 s ± 15% = [76.5, 103.5] s for erection alone.
    EXPECT_GE(t_aligned, 76.5);
    EXPECT_LE(t_aligned, 103.5);
    // Total deploy = erection + alignment = 100 s ± 15%.
    EXPECT_GE(t_ignited, 85.0);
    EXPECT_LE(t_ignited, 115.0);
}

TEST(TelBaseline, HimarsClassFasterEnvelope) {
    auto cfg = MakeIskanderConfig();
    cfg.erection_time_s = 30.0;  // HIMARS
    cfg.alignment_time_s = 5.0;
    cfg.rail_length_m = 5.0;
    cfg.bore_diameter_m = 0.227;  // 9-inch GMLRS pod
    cfg.chamber_pressure_peak_Pa = 5.0e5;

    launchers::TelLauncher tel{cfg};
    tel.initialize(Vector3::Zero(), LevelTruckQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 300.0;  // GMLRS rocket mass
    state.thrust_N = 0.0;
    state.quat = LevelTruckQuat();

    tel.set_external_command(true);
    double t_ignited = -1.0;
    for (int i = 0; i < 5000; ++i) {
        const double t = i * 0.01;
        tel.step(t, 0.01, state);
        if (tel.is_ignited()) {
            t_ignited = t;
            break;
        }
    }
    // HIMARS deploys in 30 + 5 = 35 s ± 15%.
    EXPECT_GE(t_ignited, 30.0);
    EXPECT_LE(t_ignited, 40.0);
}

// ===========================================================================
// 9. Property test (J-R7.21.20a)
// ===========================================================================

TEST(TelProperty, ExitVelocityMonotonicInRailLength) {
    auto exit_vel_for_length = [](double L) {
        launchers::TelLauncher::Config cfg;
        cfg.rail_length_m = L;
        cfg.tube_friction_coefficient = 0.0;
        cfg.tip_off_time_constant_s = 0.0;
        // erection_time_s >= 10.0 and alignment_time_s are launcher
        // invariants (realistic TEL timescales); use valid minima.
        cfg.erection_time_s = 10.0;
        cfg.alignment_time_s = 2.0;
        cfg.trigger.kind = launchers::TriggerKind::Time;
        cfg.trigger.threshold = 1e6;
        cfg.trigger.fallback_time_s = 60.0;

        launchers::TelLauncher tel{cfg};
        tel.initialize(Vector3::Zero(), VerticalQuat());
        tel.set_external_command(true);

        launchers::ConstrainedState state{};
        state.mass_kg = 3800.0;
        state.thrust_N = 1e5;
        state.chamber_pressure_Pa = 6e5;
        double t = 0.0;
        const double dt = 1e-4;
        while (tel.step(t, dt, state) && t < 60.0) { t += dt; }
        return std::abs(state.vel_ned.z());
    };

    double prev = 0.0;
    for (double L : {2.0, 4.0, 7.0, 10.0, 15.0}) {
        const double v = exit_vel_for_length(L);
        EXPECT_GE(v, prev) << "rail_length=" << L << " did not increase v";
        prev = v;
    }
}

// ===========================================================================
// 10. Reproducibility test (J-R7.21.20a, Rule #20)
// ===========================================================================

TEST(TelReproducibility, BitIdenticalDualRun) {
    auto run_once = []() {
        launchers::TelLauncher::Config cfg;
        // Valid TEL timescales (erection_time_s >= 10.0 invariant).
        cfg.erection_time_s = 10.0;
        cfg.alignment_time_s = 2.0;
        launchers::TelLauncher tel{cfg};
        tel.initialize(Vector3::Zero(), VerticalQuat());
        tel.set_external_command(true);

        launchers::ConstrainedState state{};
        state.mass_kg = 3800.0;
        state.thrust_N = 1e5;
        state.chamber_pressure_Pa = 6e5;
        double t = 0.0;
        const double dt = 1e-3;
        // Cap must exceed erection (10 s) + alignment (2 s) + rail travel.
        while (tel.step(t, dt, state) && t < 30.0) { t += dt; }
        return std::make_pair(state, tel.compute_release_event());
    };

    auto [s1, e1] = run_once();
    auto [s2, e2] = run_once();

    EXPECT_EQ(s1.pos_ned, s2.pos_ned);
    EXPECT_EQ(s1.vel_ned, s2.vel_ned);
    EXPECT_DOUBLE_EQ(e1.release_time_s, e2.release_time_s);
}
