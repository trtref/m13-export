// SPDX-License-Identifier: Apache-2.0
//
// test_tube_launcher.cpp — TubeLauncher behavioral + adversarial + baseline
// tests for R7.21.5.
//
// Test plan:
//   1. Construction + config validation (5 tests)
//   2. Initialization + tube-axis derivation (3 tests)
//   3. Step dynamics: pressure pulse, friction, hold-down, hot/cold launch
//      (5 tests)
//   4. Release triggers: Time / ExitVelocity / ChamberPressure / fallback /
//      geometric (5 tests)
//   5. Tip-off pitch rate (3 tests)
//   6. Adversarial input hardening (Rule #12, 4 tests)
//   7. JSON config round-trip + registry factory (4 tests)
//   8. Industry baseline anchors (Rule #19, 3 tests):
//        - Raytheon Stinger FIM-92 brochure (32 m/s @ 250 ms)
//        - Russian RPG-7 published spec (117 m/s muzzle)
//        - Mortar 81mm typical envelope
//   9. Property/sweep test (Hypothesis-style, 1 test): exit velocity
//      monotonically non-decreasing in barrel pressure.
//
// @req SR-LAUNCH-TUBE-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//      SR-LAUNCH-TRIGGER-001 SR-LAUNCH-REG-001

#include <gtest/gtest.h>

#include <cmath>
#include <memory>

#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/tube_launcher.hpp"

namespace launchers = jihad::sim::launchers;
using jihad::Vector3;
using jihad::Vector4;

namespace {

constexpr double kG0 = 9.80665;
constexpr double kPi = 3.141592653589793;

// Quaternion helpers — same convention as test_rail_launcher.cpp.
Vector4 LevelNorthQuat() { return Vector4(1.0, 0.0, 0.0, 0.0); }

Vector4 VerticalQuat() {
    const double c = std::cos(kPi / 4.0);
    const double s = std::sin(kPi / 4.0);
    return Vector4(c, 0.0, s, 0.0);
}

Vector4 ElevationQuat(double elevation_deg) {
    const double half = elevation_deg * kPi / 360.0;
    return Vector4(std::cos(half), 0.0, std::sin(half), 0.0);
}

// Step the tube launcher to release. Returns last state snapshot. Caller's
// `ticks_taken` is filled with the count.
launchers::ConstrainedState run_until_free(launchers::TubeLauncher& tube,
                                           double thrust_N,
                                           double mass_kg,
                                           double dt_s,
                                           int n_max,
                                           int* ticks_taken = nullptr) {
    launchers::ConstrainedState state;
    state.mass_kg = mass_kg;
    state.thrust_N = thrust_N;
    state.quat = tube.site_orient_quat();

    int n = 0;
    bool attached = true;
    double t = 0.0;
    while (attached && n < n_max) {
        attached = tube.step(t, dt_s, state);
        t += dt_s;
        ++n;
    }
    if (ticks_taken) *ticks_taken = n;
    return state;
}

}  // namespace

// ===========================================================================
// 1. Construction + config validation
// ===========================================================================

TEST(TubeLauncherConstruction, DefaultConfigConstructs) {
    EXPECT_NO_THROW({ launchers::TubeLauncher tube; });
}

TEST(TubeLauncherConstruction, ArchetypeIdIsTube) {
    launchers::TubeLauncher tube;
    EXPECT_STREQ(tube.archetype_id(), "tube");
}

TEST(TubeLauncherConstruction, RejectsTooShortTube) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 0.1;  // < 0.3 lower bound
    EXPECT_THROW(launchers::TubeLauncher{cfg}, std::invalid_argument);
}

TEST(TubeLauncherConstruction, RejectsTooSmallBore) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_inner_diameter_m = 0.01;  // < 0.05 lower bound
    EXPECT_THROW(launchers::TubeLauncher{cfg}, std::invalid_argument);
}

TEST(TubeLauncherConstruction, RejectsExcessiveBarrelPressure) {
    launchers::TubeLauncher::Config cfg;
    cfg.barrel_pressure_peak_Pa = 1e8;  // > 50 MPa upper bound
    EXPECT_THROW(launchers::TubeLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 2. Initialization + tube-axis derivation
// ===========================================================================

TEST(TubeLauncherInit, LevelTubeAxisPointsAlongNedX) {
    launchers::TubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    const auto& a = tube.tube_axis_ned();
    EXPECT_NEAR(a.x(), 1.0, 1e-12);
    EXPECT_NEAR(a.y(), 0.0, 1e-12);
    EXPECT_NEAR(a.z(), 0.0, 1e-12);
}

TEST(TubeLauncherInit, VerticalTubeAxisPointsUp) {
    launchers::TubeLauncher tube;
    tube.initialize(Vector3::Zero(), VerticalQuat());
    const auto& a = tube.tube_axis_ned();
    EXPECT_NEAR(a.x(), 0.0, 1e-9);
    EXPECT_NEAR(a.z(), -1.0, 1e-9);
}

TEST(TubeLauncherInit, BoreAreaMatchesSchemaDefault) {
    launchers::TubeLauncher tube;
    // Default D = 0.07 m → A = π·D²/4 ≈ 3.848e-3 m²
    EXPECT_NEAR(tube.bore_area_m2(), kPi * 0.07 * 0.07 / 4.0, 1e-12);
}

// ===========================================================================
// 3. Step dynamics: pressure, friction, hold-down, hot/cold launch
// ===========================================================================

TEST(TubeLauncherStep, BarrelPressureDrivesColdLaunch) {
    // Cold launch: thrust=0, only barrel pressure. Stinger-class config.
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.5;
    cfg.tube_inner_diameter_m = 0.07;
    cfg.tube_friction_coefficient = 0.0;            // ideal
    cfg.barrel_pressure_peak_Pa = 1.0e6;            // 1 MPa
    cfg.barrel_burn_time_s = 0.25;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 0.5;
    cfg.trigger.fallback_time_s = 1.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    int n = 0;
    run_until_free(tube, /*thrust=*/0.0, /*mass=*/10.0, 1e-4, 20000, &n);

    // F_pressure = p × A = 1e6 × π·(0.07)²/4 ≈ 3848 N
    // Released either by tube_length=1.5m geometric exit or by Time=0.5s.
    EXPECT_TRUE(tube.is_released());
    EXPECT_GT(tube.velocity_along_tube_m_s(), 0.0);
}

TEST(TubeLauncherStep, HotLaunchAddsThrustToPressure) {
    // Hot launch: thrust ≠ 0 alongside barrel pressure. The two forces add.
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.5;
    cfg.tube_inner_diameter_m = 0.07;
    cfg.tube_friction_coefficient = 0.0;
    cfg.barrel_pressure_peak_Pa = 5.0e5;
    cfg.barrel_burn_time_s = 0.25;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 0.5;
    cfg.trigger.fallback_time_s = 1.0;

    auto v_for_thrust = [&](double thrust_N) {
        launchers::TubeLauncher t{cfg};
        t.initialize(Vector3::Zero(), LevelNorthQuat());
        run_until_free(t, thrust_N, 10.0, 1e-4, 20000);
        return t.velocity_along_tube_m_s();
    };
    EXPECT_GT(v_for_thrust(2000.0), v_for_thrust(0.0));
}

TEST(TubeLauncherStep, HoldDownClampsWithoutPressureOrThrust) {
    launchers::TubeLauncher::Config cfg;
    cfg.barrel_pressure_peak_Pa = 0.0;          // no pressure
    cfg.barrel_burn_time_s = 0.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), VerticalQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 10.0;
    state.thrust_N = 50.0;  // T/W ≈ 0.5 — under unity → hold-down
    state.quat = VerticalQuat();

    for (int i = 0; i < 100; ++i) tube.step(i * 1e-3, 1e-3, state);
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-9);
    EXPECT_NEAR(tube.tube_distance_m(), 0.0, 1e-9);
}

TEST(TubeLauncherStep, FrictionReducesAccelOnTiltedTube) {
    auto run_with_mu = [](double mu) {
        launchers::TubeLauncher::Config cfg;
        cfg.tube_length_m = 1.5;
        cfg.tube_inner_diameter_m = 0.07;
        cfg.tube_friction_coefficient = mu;
        cfg.barrel_pressure_peak_Pa = 2.0e6;
        cfg.barrel_burn_time_s = 0.5;
        cfg.tip_off_time_constant_s = 0.0;
        cfg.trigger.kind = launchers::TriggerKind::Time;
        cfg.trigger.threshold = 1e6;
        cfg.trigger.fallback_time_s = 60.0;

        launchers::TubeLauncher tube{cfg};
        tube.initialize(Vector3::Zero(), ElevationQuat(45.0));
        run_until_free(tube, 0.0, 5.0, 1e-4, 5000);
        return tube.velocity_along_tube_m_s();
    };
    EXPECT_GT(run_with_mu(0.0), run_with_mu(0.5));
}

TEST(TubeLauncherStep, BarrelPressureZeroAfterBurnTime) {
    launchers::TubeLauncher::Config cfg;
    cfg.barrel_pressure_peak_Pa = 1.0e6;
    cfg.barrel_burn_time_s = 0.1;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 10.0;
    state.thrust_N = 0.0;
    state.quat = LevelNorthQuat();

    // Tick 1 (t=0): phase Attached→Ignition. p_now = peak.
    tube.step(0.0, 1e-3, state);
    EXPECT_NEAR(tube.current_barrel_pressure_Pa(), 1.0e6, 1e-3);

    // After burn time elapsed: p=0.
    for (int i = 1; i < 200; ++i) tube.step(i * 1e-3, 1e-3, state);
    EXPECT_DOUBLE_EQ(tube.current_barrel_pressure_Pa(), 0.0);
}

// ===========================================================================
// 4. Release triggers
// ===========================================================================

TEST(TubeLauncherRelease, TimeTriggerFires) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 25.0;
    cfg.tube_inner_diameter_m = 0.07;
    cfg.barrel_pressure_peak_Pa = 1.0e5;
    cfg.barrel_burn_time_s = 1.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 0.3;
    cfg.trigger.fallback_time_s = 1.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    int n = 0;
    run_until_free(tube, 0.0, 10.0, 1e-3, 1000, &n);
    EXPECT_TRUE(tube.is_released());
    EXPECT_NEAR(n, 300, 2);
}

TEST(TubeLauncherRelease, ExitVelocityTriggerFires) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 25.0;
    cfg.tube_inner_diameter_m = 0.07;
    cfg.barrel_pressure_peak_Pa = 2.0e6;
    cfg.barrel_burn_time_s = 1.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 5.0;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 0.0, 10.0, 1e-4, 50000);

    EXPECT_TRUE(tube.is_released());
    EXPECT_GE(tube.velocity_along_tube_m_s(), 5.0 - 1e-3);
}

TEST(TubeLauncherRelease, ChamberPressureTriggerFires) {
    // ChamberPressure trigger: fires when current p(t) >= threshold. With
    // a peak of 1e6 and threshold 5e5, primary fires on the very first tick
    // (because p_now = peak from t=0 to t=burn_time).
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 25.0;
    cfg.barrel_pressure_peak_Pa = 1.0e6;
    cfg.barrel_burn_time_s = 1.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::ChamberPressure;
    cfg.trigger.threshold = 5.0e5;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    int n = 0;
    run_until_free(tube, 0.0, 10.0, 1e-3, 100, &n);
    EXPECT_TRUE(tube.is_released());
    EXPECT_LE(n, 2);
}

TEST(TubeLauncherRelease, FallbackFiresWhenPrimaryNeverHits) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 25.0;
    cfg.barrel_pressure_peak_Pa = 1.0e3;  // tiny — won't trigger ChamberPressure
    cfg.barrel_burn_time_s = 1.0;
    cfg.trigger.kind = launchers::TriggerKind::ChamberPressure;
    cfg.trigger.threshold = 1.0e9;        // unreachable
    cfg.trigger.fallback_time_s = 0.5;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    int n = 0;
    run_until_free(tube, 0.0, 10.0, 1e-3, 1000, &n);
    EXPECT_TRUE(tube.is_released());
    EXPECT_NEAR(n, 500, 2);
}

TEST(TubeLauncherRelease, GeometricExitFiresAtTubeLength) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;            // very short tube
    cfg.tube_inner_diameter_m = 0.07;
    cfg.barrel_pressure_peak_Pa = 5.0e6;
    cfg.barrel_burn_time_s = 1.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 0.0, 5.0, 1e-4, 100000);

    EXPECT_TRUE(tube.is_released());
    EXPECT_GE(tube.tube_distance_m(), 0.5 - 1e-3);
}

// ===========================================================================
// 5. Tip-off
// ===========================================================================

TEST(TubeLauncherTipOff, ZeroForVerticalTube) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.5;
    cfg.barrel_pressure_peak_Pa = 1.0e6;
    cfg.barrel_burn_time_s = 0.25;
    cfg.tip_off_time_constant_s = 0.02;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 1.0;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), VerticalQuat());
    run_until_free(tube, 0.0, 5.0, 1e-4, 50000);
    ASSERT_TRUE(tube.is_released());

    auto evt = tube.compute_release_event();
    EXPECT_NEAR(evt.tip_off_omega_body.norm(), 0.0, 1e-9);
}

TEST(TubeLauncherTipOff, NonZeroForLevelTube) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.5;
    cfg.tube_friction_coefficient = 0.0;
    cfg.barrel_pressure_peak_Pa = 1.0e6;
    cfg.barrel_burn_time_s = 0.25;
    cfg.tip_off_time_constant_s = 0.02;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 1.0;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 0.0, 5.0, 1e-4, 50000);
    ASSERT_TRUE(tube.is_released());

    auto evt = tube.compute_release_event();
    // ω_pitch = g0 × τ = 9.80665 × 0.02 ≈ 0.1961 rad/s
    EXPECT_NEAR(evt.tip_off_omega_body.y(), kG0 * 0.02, 1e-6);
    EXPECT_NEAR(evt.tip_off_omega_body.x(), 0.0, 1e-12);
    EXPECT_NEAR(evt.tip_off_omega_body.z(), 0.0, 1e-12);
}

TEST(TubeLauncherTipOff, SmallerThanRailForSameElevation) {
    // Tubes have less tip-off than rails (default τ = 0.02 < 0.05 rail).
    // This is an architectural invariant — verified by comparing default τ.
    launchers::TubeLauncher::Config cfg;
    EXPECT_LT(cfg.tip_off_time_constant_s, 0.05);
    EXPECT_GE(cfg.tip_off_time_constant_s, 0.0);
}

// ===========================================================================
// 6. Adversarial input hardening (Rule #12)
// ===========================================================================

TEST(TubeLauncherAdversarial, NaNMassFreezesProjectile) {
    launchers::TubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = std::nan("");
    state.thrust_N = 5000.0;

    EXPECT_TRUE(tube.step(0.0, 1e-3, state));
    EXPECT_NEAR(state.vel_ned.norm(), 0.0, 1e-12);
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-12);
}

TEST(TubeLauncherAdversarial, NaNThrustClampedToZero) {
    launchers::TubeLauncher::Config cfg;
    cfg.barrel_pressure_peak_Pa = 0.0;  // disable pressure too
    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 100.0;
    state.thrust_N = std::nan("");

    tube.step(0.0, 1e-3, state);
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-9);
}

TEST(TubeLauncherAdversarial, NegativeThrustClampedToZero) {
    launchers::TubeLauncher::Config cfg;
    cfg.barrel_pressure_peak_Pa = 0.0;
    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 100.0;
    state.thrust_N = -1000.0;

    tube.step(0.0, 1e-3, state);
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-9);
}

TEST(TubeLauncherAdversarial, ZeroDtThrows) {
    launchers::TubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 10.0;
    state.thrust_N = 1000.0;

    EXPECT_THROW(tube.step(0.0, 0.0, state), std::invalid_argument);
}

// ===========================================================================
// 7. JSON config round-trip + registry factory
// ===========================================================================

TEST(TubeLauncherJson, EmptyJsonUsesDefaults) {
    auto cfg = launchers::TubeLauncher::parse_config(nlohmann::json::object());
    EXPECT_DOUBLE_EQ(cfg.tube_length_m, 1.5);
    EXPECT_DOUBLE_EQ(cfg.tube_inner_diameter_m, 0.07);
    EXPECT_DOUBLE_EQ(cfg.barrel_pressure_peak_Pa, 1.0e6);
    EXPECT_DOUBLE_EQ(cfg.barrel_burn_time_s, 0.25);
}

TEST(TubeLauncherJson, ParsesAllFields) {
    nlohmann::json j = {
        {"tube_length_m", 0.99},                  // RPG-7 tube
        {"tube_inner_diameter_m", 0.04},
        {"tube_friction_coefficient", 0.08},
        {"barrel_pressure_peak_Pa", 1.1e7},
        {"barrel_burn_time_s", 0.05},
        {"tip_off_time_constant_s", 0.015},
        {"trigger", {
            {"kind", "chamber_pressure"},
            {"threshold", 5.0e5},
            {"fallback_time_s", 0.3},
        }},
    };
    auto cfg = launchers::TubeLauncher::parse_config(j);
    EXPECT_DOUBLE_EQ(cfg.tube_length_m, 0.99);
    EXPECT_DOUBLE_EQ(cfg.tube_inner_diameter_m, 0.04);
    EXPECT_DOUBLE_EQ(cfg.tube_friction_coefficient, 0.08);
    EXPECT_DOUBLE_EQ(cfg.barrel_pressure_peak_Pa, 1.1e7);
    EXPECT_DOUBLE_EQ(cfg.barrel_burn_time_s, 0.05);
    EXPECT_DOUBLE_EQ(cfg.tip_off_time_constant_s, 0.015);
    EXPECT_EQ(cfg.trigger.kind, launchers::TriggerKind::ChamberPressure);
    EXPECT_DOUBLE_EQ(cfg.trigger.threshold, 5.0e5);
    EXPECT_DOUBLE_EQ(cfg.trigger.fallback_time_s, 0.3);
}

TEST(TubeLauncherJson, RegistryFactoryCreatesTube) {
    launchers::force_link_launcher_registrations();
    auto& reg = launchers::launcher_registry();
    ASSERT_TRUE(reg.has("tube"));

    nlohmann::json j = {
        {"tube_length_m", 1.5},
        {"tube_inner_diameter_m", 0.07},
        {"barrel_pressure_peak_Pa", 1.0e6},
    };
    auto launcher = reg.create("tube", j);
    ASSERT_NE(launcher, nullptr);
    EXPECT_STREQ(launcher->archetype_id(), "tube");
}

TEST(TubeLauncherJson, RegistryListIncludesTube) {
    launchers::force_link_launcher_registrations();
    const auto entries = launchers::launcher_registry().list();
    bool found = false;
    for (const auto& e : entries) {
        if (e.id == "tube") { found = true; break; }
    }
    EXPECT_TRUE(found);
}

// ===========================================================================
// 8. Industry baseline anchors (Rule #19)
// ===========================================================================
//
// Anchor #1: Raytheon Stinger FIM-92 brochure (LAU-26 launch tube)
//   - Mass at launch:    ~10.1 kg
//   - Tube length:       1.52 m
//   - Tube inner D:      ~0.07 m (70 mm)
//   - Bore area:         π · 0.07² / 4 ≈ 3.85e-3 m²
//   - Published muzzle:  ≈ 32 m/s after the ejection-motor burn (~250 ms)
//
// Energy-balance prediction with frictionless tube and constant pressure
// equal to F/A:
//
//     F_pressure = m · v² / (2 · L)
//                = 10.1 · 32² / (2 · 1.52)
//                = 3398 N
//     p_required = F / A = 3398 / 3.85e-3 ≈ 0.882 MPa
//
// Anchor #2: Russian RPG-7 booster published muzzle = 117 m/s.
//
//   - Mass at launch:    ~2.0 kg (warhead + booster)
//   - Tube length:       0.99 m
//   - Tube inner D:      0.04 m (40 mm)
//   - Bore area:         π · 0.04² / 4 ≈ 1.26e-3 m²
//   - Energy balance:    F = 2.0 · 117² / (2 · 0.99) ≈ 13830 N
//                        p = 13830 / 1.26e-3 ≈ 11.0 MPa
//
// Both predictions sit inside PHYSICAL_ENVELOPE bounds (≤ 50 MPa).

TEST(TubeLauncherBaseline, StingerLau26ExitVelocityMatchesEnergyBalance) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.52;
    cfg.tube_inner_diameter_m = 0.07;
    cfg.tube_friction_coefficient = 0.0;
    cfg.barrel_pressure_peak_Pa = 0.882e6;       // back-solved from energy balance
    cfg.barrel_burn_time_s = 0.5;                // long enough to cover tube traverse
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    const double mass = 10.1;
    const double dt = 1e-5;
    run_until_free(tube, /*thrust=*/0.0, mass, dt, 200000);

    ASSERT_TRUE(tube.is_released());
    EXPECT_GE(tube.tube_distance_m(), 1.52);

    // Energy balance: v² = 2 · F · L / m, F = p · A
    const double bore_area = kPi * 0.07 * 0.07 / 4.0;
    const double F = cfg.barrel_pressure_peak_Pa * bore_area;
    const double v_predicted = std::sqrt(2.0 * F * cfg.tube_length_m / mass);

    EXPECT_NEAR(tube.velocity_along_tube_m_s(), v_predicted, 1.0)
        << "v_predicted = " << v_predicted << " m/s, "
        << "v_simulated = " << tube.velocity_along_tube_m_s() << " m/s";

    // Sanity: must be in Stinger-reported envelope [25, 40] m/s.
    EXPECT_GE(tube.velocity_along_tube_m_s(), 25.0);
    EXPECT_LE(tube.velocity_along_tube_m_s(), 40.0);
}

TEST(TubeLauncherBaseline, Rpg7BoosterExitVelocityInPublishedEnvelope) {
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 0.99;
    cfg.tube_inner_diameter_m = 0.04;
    cfg.tube_friction_coefficient = 0.0;
    cfg.barrel_pressure_peak_Pa = 11.0e6;
    cfg.barrel_burn_time_s = 0.05;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::TubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    const double mass = 2.0;
    run_until_free(tube, 0.0, mass, 1e-6, 1000000);

    ASSERT_TRUE(tube.is_released());

    // Sanity: must be in RPG-7 published envelope [100, 130] m/s.
    EXPECT_GE(tube.velocity_along_tube_m_s(), 100.0);
    EXPECT_LE(tube.velocity_along_tube_m_s(), 130.0);
}

TEST(TubeLauncherBaseline, Mortar81mmEnvelope) {
    // 81 mm mortar: published muzzle ≈ 250 m/s (M252 / 2B14). Tube length
    // 1.27 m. Just verify config validates within PHYSICAL_ENVELOPE.
    launchers::TubeLauncher::Config cfg;
    cfg.tube_length_m = 1.27;
    cfg.tube_inner_diameter_m = 0.081;
    cfg.barrel_pressure_peak_Pa = 25.0e6;
    cfg.barrel_burn_time_s = 0.005;
    EXPECT_NO_THROW(launchers::TubeLauncher{cfg});
}

// ===========================================================================
// 9. Property/sweep test
// ===========================================================================

TEST(TubeLauncherProperty, ExitVelocityMonotonicInBarrelPressure) {
    auto exit_vel_for_pressure = [](double p_peak) {
        launchers::TubeLauncher::Config cfg;
        cfg.tube_length_m = 1.5;
        cfg.tube_inner_diameter_m = 0.07;
        cfg.tube_friction_coefficient = 0.0;
        cfg.barrel_pressure_peak_Pa = p_peak;
        cfg.barrel_burn_time_s = 0.5;
        cfg.tip_off_time_constant_s = 0.0;
        cfg.trigger.kind = launchers::TriggerKind::Time;
        cfg.trigger.threshold = 1e6;
        cfg.trigger.fallback_time_s = 60.0;

        launchers::TubeLauncher tube{cfg};
        tube.initialize(Vector3::Zero(), LevelNorthQuat());
        run_until_free(tube, 0.0, 10.0, 1e-4, 100000);
        return tube.velocity_along_tube_m_s();
    };

    double prev = 0.0;
    for (double p : {1.0e5, 5.0e5, 1.0e6, 5.0e6, 1.0e7, 2.0e7}) {
        const double v = exit_vel_for_pressure(p);
        EXPECT_GT(v, prev) << "p_peak=" << p << " did not increase v";
        prev = v;
    }
}

// ===========================================================================
// 10. Reproducibility test (J-R7.21.20a, Rule #20)
// ===========================================================================

TEST(TubeLauncherReproducibility, BitIdenticalDualRun) {
    auto run_once = []() {
        launchers::TubeLauncher::Config cfg;
        launchers::TubeLauncher tube{cfg};
        tube.initialize(Vector3::Zero(), VerticalQuat());

        launchers::ConstrainedState state{};
        state.mass_kg = 10.0;
        state.thrust_N = 5000.0;
        state.chamber_pressure_Pa = 1e6;
        double t = 0.0;
        const double dt = 1e-4;
        int ticks = 0;
        while (tube.step(t, dt, state) && ticks < 50000) { t += dt; ++ticks; }
        return std::make_pair(state, tube.compute_release_event());
    };

    auto [s1, e1] = run_once();
    auto [s2, e2] = run_once();

    EXPECT_EQ(s1.pos_ned, s2.pos_ned);
    EXPECT_EQ(s1.vel_ned, s2.vel_ned);
    EXPECT_DOUBLE_EQ(e1.release_time_s, e2.release_time_s);
    EXPECT_EQ(e1.tip_off_omega_body, e2.tip_off_omega_body);
}
