// SPDX-License-Identifier: Apache-2.0
//
// test_aircraft_rail_launcher.cpp — AircraftRailLauncher tests for
// R7.21.12.
//
// LAST archetype (#10 of 10) — synthesis of AircraftPylonLauncher's
// carrier-velocity inheritance + RailLauncher's 1-DOF rail traversal.
// Test plan:
//
//   1. Construction + config validation (6 tests)
//   2. Initialization (3 tests)
//   3. Pilot authority gate (3 tests)
//   4. Ignition phase — main motor + rail traversal (5 tests):
//        - Rocket accelerates along rail from carrier velocity
//        - Rail exit geometric primary
//        - ExitVelocity trigger (default 15 m/s)
//        - Velocity is rel-carrier (total NED = carrier + rail)
//        - Banked carrier: rail axis tilts with bank
//   5. Releasing + Free (3 tests)
//   6. Tip-off (2 tests)
//   7. Adversarial input hardening (Rule #12, 5 tests)
//   8. JSON config + registry factory (3 tests)
//   9. Industry baseline anchors (Rule #19, 3 tests):
//        - AIM-9 published exit velocity ≥ 15 m/s relative
//        - AGM-65 Maverick (larger bore, longer burn) config
//        - R-73 Vympel config (Russian variant)
//
// @req SR-LAUNCH-AIRCRAFT-RAIL-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <memory>

#include "jihad/sim/launchers/aircraft_rail_launcher.hpp"
#include "launcher_test_helpers.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/registry.hpp"

namespace launchers = jihad::sim::launchers;
using jihad::Vector3;
using jihad::Vector4;
using jihad::test::LevelNorthQuat;

namespace {

constexpr double kG0 = 9.80665;
constexpr double kPi = 3.141592653589793;

Vector4 IdentityQuat4() { return Vector4(1.0, 0.0, 0.0, 0.0); }

launchers::AircraftRailLauncher::Config MakeAim9Config() {
    launchers::AircraftRailLauncher::Config cfg;
    cfg.carrier_velocity_m_s = 250.0;
    cfg.carrier_heading_deg = 0.0;
    cfg.carrier_pitch_deg = 0.0;
    cfg.carrier_bank_deg = 0.0;
    cfg.rail_length_m = 1.0;
    cfg.bore_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.03;
    cfg.tip_off_time_constant_s = 0.005;
    cfg.chamber_pressure_peak_Pa = 1.0e7;
    cfg.chamber_burn_time_s = 3.0;
    cfg.trigger = {launchers::TriggerKind::ExitVelocity, 15.0, 1.0};
    return cfg;
}

}  // namespace

// ===========================================================================
// 1. Construction + config validation
// ===========================================================================

TEST(AircraftRailConstruction, DefaultConfigConstructs) {
    EXPECT_NO_THROW({ launchers::AircraftRailLauncher rail; });
}

TEST(AircraftRailConstruction, ArchetypeIdIsAircraftRail) {
    launchers::AircraftRailLauncher rail;
    EXPECT_STREQ(rail.archetype_id(), "aircraft_rail");
}

TEST(AircraftRailConstruction, Aim9ConfigConstructs) {
    EXPECT_NO_THROW({ launchers::AircraftRailLauncher rail{MakeAim9Config()}; });
}

TEST(AircraftRailConstruction, RejectsTooShortRail) {
    auto cfg = MakeAim9Config();
    cfg.rail_length_m = 0.1;  // < 0.3 lower bound
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

TEST(AircraftRailConstruction, RejectsExcessiveBoreDiameter) {
    auto cfg = MakeAim9Config();
    cfg.bore_diameter_m = 1.0;  // > 0.5 upper bound
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

TEST(AircraftRailConstruction, RejectsTooLowChamberPressure) {
    auto cfg = MakeAim9Config();
    cfg.chamber_pressure_peak_Pa = 5.0e5;  // < 1.0e6 lower bound
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 2. Initialization
// ===========================================================================

TEST(AircraftRailInit, CarrierVelocityNorth250mps) {
    auto cfg = MakeAim9Config();
    cfg.carrier_velocity_m_s = 250.0;
    cfg.carrier_heading_deg = 0.0;
    cfg.carrier_pitch_deg = 0.0;

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    const auto& v = rail.carrier_vel_ned();
    EXPECT_NEAR(v.x(), 250.0, 1e-9);
    EXPECT_NEAR(v.y(), 0.0, 1e-9);
    EXPECT_NEAR(v.z(), 0.0, 1e-9);
}

TEST(AircraftRailInit, RailAxisForward) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    // Carrier heading 0° (north) → rail axis = (1, 0, 0).
    const auto& a = rail.rail_axis_ned();
    EXPECT_NEAR(a.x(), 1.0, 1e-9);
    EXPECT_NEAR(a.y(), 0.0, 1e-9);
    EXPECT_NEAR(a.z(), 0.0, 1e-9);
}

TEST(AircraftRailInit, Aim9BoreArea) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    EXPECT_NEAR(rail.bore_area_m2(), kPi * 0.127 * 0.127 / 4.0, 1e-9);
}

// ===========================================================================
// 3. Pilot authority gate
// ===========================================================================

TEST(AircraftRailAuthority, TimeTriggerFiresImmediately) {
    auto cfg = MakeAim9Config();
    cfg.trigger = {launchers::TriggerKind::Time, 0.0, 1.0};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;  // AIM-9M
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.step(0.0, 0.001, state);
    EXPECT_TRUE(rail.is_ignited());
}

TEST(AircraftRailAuthority, ExternalGoTriggers) {
    auto cfg = MakeAim9Config();
    cfg.trigger = {launchers::TriggerKind::ExternalCommand, 0.0, 0.0};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.step(0.0, 0.001, state);
    EXPECT_EQ(rail.status().phase, launchers::LifecyclePhase::Attached);

    rail.set_external_command(true);
    rail.step(0.001, 0.001, state);
    EXPECT_TRUE(rail.is_ignited());
}

TEST(AircraftRailAuthority, FallbackAutoAbort) {
    auto cfg = MakeAim9Config();
    cfg.trigger = {launchers::TriggerKind::ExternalCommand, 0.0, 0.05};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    bool released_via_fallback = false;
    for (int i = 0; i < 200; ++i) {
        const bool attached = rail.step(i * 0.001, 0.001, state);
        if (!attached) { released_via_fallback = true; break; }
    }
    EXPECT_TRUE(released_via_fallback);
}

// ===========================================================================
// 4. Ignition phase — main motor + rail traversal
// ===========================================================================

TEST(AircraftRailIgnition, AcceleratesAlongRail) {
    auto cfg = MakeAim9Config();
    cfg.trigger = {launchers::TriggerKind::Time, 0.0, 1.0};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.step(0.0, 0.001, state);
    ASSERT_TRUE(rail.is_ignited());

    // After 10 ticks (10 ms), rocket should be moving along rail.
    for (int i = 1; i < 10; ++i) rail.step(i * 0.001, 0.001, state);
    EXPECT_GT(rail.velocity_along_rail_m_s(), 0.0);
    EXPECT_GT(rail.rail_distance_m(), 0.0);
}

TEST(AircraftRailIgnition, ExitVelocityTriggerFires) {
    // Default trigger ExitVelocity 15 m/s. With AIM-9 params (10 MPa,
    // 85 kg, 0.127 m bore) the accel is ~1500 m/s². Exit velocity 15
    // m/s reached in ~10 ms.
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    bool released = false;
    for (int i = 0; i < 1000; ++i) {
        const bool attached = rail.step(i * 0.0001, 0.0001, state);
        if (!attached) { released = true; break; }
    }
    EXPECT_TRUE(released);
    EXPECT_GE(rail.exit_velocity_rel_carrier_m_s(), 15.0 - 1.0);
}

TEST(AircraftRailIgnition, RailExitGeometricPrimary) {
    auto cfg = MakeAim9Config();
    cfg.rail_length_m = 0.5;  // short rail — geometric primary fires first
    cfg.trigger = {launchers::TriggerKind::ExitVelocity, 1000.0, 1.0};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    bool released = false;
    for (int i = 0; i < 1000; ++i) {
        const bool attached = rail.step(i * 0.0001, 0.0001, state);
        if (!attached) { released = true; break; }
    }
    EXPECT_TRUE(released);
    EXPECT_GE(rail.rail_distance_m(), 0.5);
}

TEST(AircraftRailIgnition, VelocityIsRelativeToCarrier) {
    auto cfg = MakeAim9Config();
    cfg.carrier_velocity_m_s = 250.0;
    cfg.trigger = {launchers::TriggerKind::Time, 0.0, 1.0};

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    // Drive 5 ticks at dt=0.001.
    for (int i = 0; i < 5; ++i) rail.step(i * 0.001, 0.001, state);

    // Along-rail velocity should be small (gaining), but NED north
    // velocity should be ~250 + along-rail.
    const double v_rail = rail.velocity_along_rail_m_s();
    EXPECT_GT(v_rail, 0.0);
    EXPECT_NEAR(state.vel_ned.x(), 250.0 + v_rail, 0.1);
}

TEST(AircraftRailIgnition, BankedCarrierRailAxis) {
    // 30° right bank: rail axis (carrier +X) is still pointed forward
    // (north) — bank rotates Y and Z, not X. So rail_axis stays the same
    // unless heading or pitch changes.
    auto cfg = MakeAim9Config();
    cfg.carrier_bank_deg = 30.0;

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    const auto& a = rail.rail_axis_ned();
    // Carrier +X axis under pure bank rotation is unchanged.
    EXPECT_NEAR(a.x(), 1.0, 1e-6);
    EXPECT_NEAR(a.y(), 0.0, 1e-6);
    EXPECT_NEAR(a.z(), 0.0, 1e-6);
}

// ===========================================================================
// 5. Releasing + Free
// ===========================================================================

TEST(AircraftRailReleasing, FullLifecycleCompletes) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    bool released = false;
    for (int i = 0; i < 5000; ++i) {
        const bool attached = rail.step(i * 0.0001, 0.0001, state);
        if (!attached) { released = true; break; }
    }
    EXPECT_TRUE(released);
    EXPECT_TRUE(rail.is_released());
}

TEST(AircraftRailReleasing, ReleaseEventComputed) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        if (!rail.step(i * 0.0001, 0.0001, state)) break;
    }
    ASSERT_TRUE(rail.is_released());

    auto evt = rail.compute_release_event();
    // Level carrier (no pitch/bank) → rail axis horizontal → cos_angle
    // between down and rail = 0 → no along-rail gravity, but sin_angle = 1
    // → g_perp = g. Wait — for a HORIZONTAL rail, gravity perpendicular
    // is full g. So ω = g · τ = 9.81 · 0.005 = 0.049 rad/s.
    EXPECT_NEAR(evt.tip_off_omega_body.y(), kG0 * 0.005, 1e-6);
}

TEST(AircraftRailReleasing, NEDVelocityIsCarrierPlusRail) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        if (!rail.step(i * 0.0001, 0.0001, state)) break;
    }
    ASSERT_TRUE(rail.is_released());

    // Final NED velocity ≈ 250 + 15 = 265 m/s (carrier + ExitVelocity).
    EXPECT_GT(state.vel_ned.x(), 250.0);
    EXPECT_LT(state.vel_ned.x(), 280.0);
}

// ===========================================================================
// 6. Tip-off
// ===========================================================================

TEST(AircraftRailTipOff, FormulaMatchesCarlucci) {
    // For horizontal rail (no pitch/bank), sin_angle = 1, so ω = g · τ.
    auto cfg = MakeAim9Config();
    cfg.tip_off_time_constant_s = 0.005;

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        if (!rail.step(i * 0.0001, 0.0001, state)) break;
    }
    ASSERT_TRUE(rail.is_released());

    auto evt = rail.compute_release_event();
    EXPECT_NEAR(evt.tip_off_omega_body.y(), kG0 * 0.005, 1e-6);
}

TEST(AircraftRailTipOff, ZeroForVerticalRail) {
    // 90° pitch up → rail axis vertical = NED -Z → cos_angle = -1,
    // sin_angle = 0 → ω = 0.
    auto cfg = MakeAim9Config();
    cfg.carrier_pitch_deg = 90.0;

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        if (!rail.step(i * 0.0001, 0.0001, state)) break;
    }
    ASSERT_TRUE(rail.is_released());

    auto evt = rail.compute_release_event();
    EXPECT_NEAR(evt.tip_off_omega_body.norm(), 0.0, 1e-6);
}

// ===========================================================================
// 7. Adversarial input hardening (Rule #12)
// ===========================================================================

TEST(AircraftRailAdversarial, NaNMassFreezes) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = std::nan("");
    state.thrust_N = 1.0e6;
    state.quat = rail.rocket_quat();

    EXPECT_TRUE(rail.step(0.0, 0.001, state));
    EXPECT_NEAR(state.vel_ned.norm(), 0.0, 1e-12);
}

TEST(AircraftRailAdversarial, ZeroDtThrows) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    EXPECT_THROW(rail.step(0.0, 0.0, state), std::invalid_argument);
}

TEST(AircraftRailAdversarial, RejectsZeroGravity) {
    auto cfg = MakeAim9Config();
    cfg.gravity_m_s2 = 0.0;
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

TEST(AircraftRailAdversarial, RejectsExcessiveCarrierVelocity) {
    auto cfg = MakeAim9Config();
    cfg.carrier_velocity_m_s = 2000.0;
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

TEST(AircraftRailAdversarial, RejectsExcessiveChamberPressure) {
    auto cfg = MakeAim9Config();
    cfg.chamber_pressure_peak_Pa = 1.0e8;  // > 5.0e7 upper bound
    EXPECT_THROW(launchers::AircraftRailLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 8. JSON config + registry factory
// ===========================================================================

TEST(AircraftRailJson, ParsesAim9Config) {
    nlohmann::json j = {
        {"carrier_velocity_m_s", 250.0},
        {"carrier_heading_deg", 0.0},
        {"rail_length_m", 1.0},
        {"bore_diameter_m", 0.127},
        {"chamber_pressure_peak_Pa", 1.0e7},
    };
    auto cfg = launchers::AircraftRailLauncher::parse_config(j);
    EXPECT_DOUBLE_EQ(cfg.rail_length_m, 1.0);
    EXPECT_DOUBLE_EQ(cfg.bore_diameter_m, 0.127);
}

TEST(AircraftRailJson, ParsesExitVelocityTrigger) {
    nlohmann::json j = {
        {"carrier_velocity_m_s", 250.0},
        {"rail_length_m", 1.0},
        {"trigger", {{"kind", "exit_velocity"},
                     {"threshold", 15.0},
                     {"fallback_time_s", 1.0}}},
    };
    auto cfg = launchers::AircraftRailLauncher::parse_config(j);
    EXPECT_EQ(cfg.trigger.kind, launchers::TriggerKind::ExitVelocity);
    EXPECT_DOUBLE_EQ(cfg.trigger.threshold, 15.0);
}

TEST(AircraftRailJson, RegistryFactoryCreatesDalB) {
    launchers::force_link_launcher_registrations();
    auto& reg = launchers::launcher_registry();
    ASSERT_TRUE(reg.has("aircraft_rail"));

    nlohmann::json j = {
        {"carrier_velocity_m_s", 250.0},
        {"rail_length_m", 1.0},
    };
    auto launcher = reg.create("aircraft_rail", j);
    ASSERT_NE(launcher, nullptr);
    EXPECT_STREQ(launcher->archetype_id(), "aircraft_rail");

    const auto entries = reg.list();
    auto it = std::find_if(entries.begin(), entries.end(),
        [](const auto& m) { return m.id == "aircraft_rail"; });
    ASSERT_NE(it, entries.end());
    EXPECT_EQ(it->dal, ::jihad::gnc::DalLevel::B);
}

// ===========================================================================
// 9. Industry baseline anchors (Rule #19)
// ===========================================================================

TEST(AircraftRailBaseline, Aim9ExitVelocityEnvelope) {
    launchers::AircraftRailLauncher rail{MakeAim9Config()};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 85.0;  // AIM-9M
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    for (int i = 0; i < 5000; ++i) {
        if (!rail.step(i * 0.0001, 0.0001, state)) break;
    }
    ASSERT_TRUE(rail.is_released());

    // NAVAIR published: AIM-9 exits at ~15 m/s relative to carrier.
    // Our trigger fires at 15.0 m/s → exit velocity ≥ 15.
    EXPECT_GE(rail.exit_velocity_rel_carrier_m_s(), 15.0 - 1.0);
}

TEST(AircraftRailBaseline, Agm65MaverickConfig) {
    // AGM-65 Maverick: 0.305 m bore, ~20 MPa, ~210 kg, longer burn.
    auto cfg = MakeAim9Config();
    cfg.bore_diameter_m = 0.305;
    cfg.chamber_pressure_peak_Pa = 2.0e7;
    cfg.chamber_burn_time_s = 5.0;
    cfg.rail_length_m = 1.5;

    launchers::AircraftRailLauncher rail{cfg};
    EXPECT_NEAR(rail.bore_area_m2(), kPi * 0.305 * 0.305 / 4.0, 1e-9);
}

TEST(AircraftRailBaseline, R73VympelConfig) {
    // R-73: 0.170 m bore, ~85 kg, MiG-29 launcher rail.
    auto cfg = MakeAim9Config();
    cfg.bore_diameter_m = 0.170;
    cfg.chamber_pressure_peak_Pa = 1.2e7;
    cfg.chamber_burn_time_s = 4.0;

    launchers::AircraftRailLauncher rail{cfg};
    rail.initialize(Vector3::Zero(), IdentityQuat4());

    launchers::ConstrainedState state;
    state.mass_kg = 105.0;  // R-73 mass
    state.thrust_N = 0.0;
    state.quat = rail.rocket_quat();

    rail.set_external_command(true);
    bool released = false;
    for (int i = 0; i < 5000; ++i) {
        const bool attached = rail.step(i * 0.0001, 0.0001, state);
        if (!attached) { released = true; break; }
    }
    EXPECT_TRUE(released);
}

// ===========================================================================
// 9. Property test (J-R7.21.20a)
// ===========================================================================

TEST(AircraftRailProperty, ExitVelocityMonotonicInRailLength) {
    auto exit_vel = [](double L) {
        launchers::AircraftRailLauncher::Config cfg;
        cfg.rail_length_m = L;
        cfg.tube_friction_coefficient = 0.0;
        cfg.tip_off_time_constant_s = 0.0;
        cfg.carrier_velocity_m_s = 250.0;
        cfg.trigger.kind = launchers::TriggerKind::Time;
        cfg.trigger.threshold = 1e6;
        cfg.trigger.fallback_time_s = 60.0;

        launchers::AircraftRailLauncher rail{cfg};
        rail.initialize(Vector3::Zero(), LevelNorthQuat());
        rail.set_external_command(true);

        launchers::ConstrainedState state{};
        state.mass_kg = 85.0;
        state.thrust_N = 2e4;
        state.chamber_pressure_Pa = 1e7;
        double t = 0.0;
        const double dt = 1e-5;
        while (rail.step(t, dt, state) && t < 5.0) { t += dt; }
        return rail.compute_release_event().exit_velocity_error.norm();
    };

    double prev = 0.0;
    for (double L : {0.5, 1.0, 1.5, 2.0, 3.0}) {
        const double v = exit_vel(L);
        EXPECT_GE(v, prev) << "rail_length=" << L << " did not increase v";
        prev = v;
    }
}

// ===========================================================================
// 10. Reproducibility test (J-R7.21.20a, Rule #20)
// ===========================================================================

TEST(AircraftRailReproducibility, BitIdenticalDualRun) {
    auto run_once = []() {
        launchers::AircraftRailLauncher::Config cfg;
        launchers::AircraftRailLauncher rail{cfg};
        rail.initialize(Vector3::Zero(), LevelNorthQuat());
        rail.set_external_command(true);

        launchers::ConstrainedState state{};
        state.mass_kg = 85.0;
        state.thrust_N = 2e4;
        state.chamber_pressure_Pa = 1e7;
        double t = 0.0;
        const double dt = 1e-4;
        while (rail.step(t, dt, state) && t < 3.0) { t += dt; }
        return std::make_pair(state, rail.compute_release_event());
    };

    auto [s1, e1] = run_once();
    auto [s2, e2] = run_once();

    EXPECT_EQ(s1.pos_ned, s2.pos_ned);
    EXPECT_EQ(s1.vel_ned, s2.vel_ned);
    EXPECT_DOUBLE_EQ(e1.release_time_s, e2.release_time_s);
    EXPECT_EQ(e1.tip_off_omega_body, e2.tip_off_omega_body);
}
