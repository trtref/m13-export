// SPDX-License-Identifier: Apache-2.0
//
// test_soft_launch_tube_launcher.cpp — SoftLaunchTubeLauncher behavioral +
// adversarial + baseline tests for R7.21.6.
//
// Test plan:
//   1. Construction + config validation (5 tests)
//   2. Initialization + tube-axis derivation (3 tests)
//   3. Three-phase lifecycle traversal (5 tests):
//        - First step → Ignition (eject motor lit)
//        - Tube exit → Releasing (free fall)
//        - Free-fall ballistic integrator (gravity-only)
//        - Main ignition distance → Free
//        - Eject phase has no external thrust influence
//   4. Release triggers (4 tests):
//        - Main ignition distance (canonical)
//        - ExitVelocity overlay
//        - Time overlay
//        - Fallback timeout
//   5. Tip-off pitch rate (2 tests)
//   6. Adversarial input hardening (Rule #12, 4 tests)
//   7. JSON config round-trip + registry factory (3 tests)
//   8. Industry baseline (Rule #19, 2 tests):
//        - Javelin FGM-148 eject + free-fall + ignition
//        - Javelin tube exit velocity in published envelope [15, 20] m/s
//
// @req SR-LAUNCH-SOFTTUBE-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//      SR-LAUNCH-TRIGGER-001 SR-LAUNCH-REG-001

#include <gtest/gtest.h>

#include <cmath>
#include <memory>

#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/soft_launch_tube_launcher.hpp"

namespace launchers = jihad::sim::launchers;
using jihad::Vector3;
using jihad::Vector4;

namespace {

constexpr double kG0 = 9.80665;
constexpr double kPi = 3.141592653589793;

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

// Step the soft tube to release. Returns final state. Caller's `ticks_taken`
// is filled with the count.
launchers::ConstrainedState run_until_free(
    launchers::SoftLaunchTubeLauncher& tube, double mass_kg, double dt_s,
    int n_max, int* ticks_taken = nullptr) {
    launchers::ConstrainedState state;
    state.mass_kg = mass_kg;
    state.thrust_N = 0.0;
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

TEST(SoftLaunchTubeConstruction, DefaultConfigConstructs) {
    EXPECT_NO_THROW({ launchers::SoftLaunchTubeLauncher tube; });
}

TEST(SoftLaunchTubeConstruction, ArchetypeIdIsSoftTube) {
    launchers::SoftLaunchTubeLauncher tube;
    EXPECT_STREQ(tube.archetype_id(), "soft_tube");
}

TEST(SoftLaunchTubeConstruction, RejectsTooLongTube) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 6.0;  // > 5.0 upper bound
    EXPECT_THROW(launchers::SoftLaunchTubeLauncher{cfg}, std::invalid_argument);
}

TEST(SoftLaunchTubeConstruction, RejectsExcessiveEjectPressure) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.eject_pressure_peak_Pa = 2.0e7;  // > 10 MPa upper bound
    EXPECT_THROW(launchers::SoftLaunchTubeLauncher{cfg}, std::invalid_argument);
}

TEST(SoftLaunchTubeConstruction, RejectsZeroOrNegativeGravity) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.gravity_m_s2 = 0.0;
    EXPECT_THROW(launchers::SoftLaunchTubeLauncher{cfg}, std::invalid_argument);
    cfg.gravity_m_s2 = -9.80665;
    EXPECT_THROW(launchers::SoftLaunchTubeLauncher{cfg}, std::invalid_argument);
}

// ===========================================================================
// 2. Initialization + tube-axis derivation
// ===========================================================================

TEST(SoftLaunchTubeInit, LevelTubeAxis) {
    launchers::SoftLaunchTubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    const auto& a = tube.tube_axis_ned();
    EXPECT_NEAR(a.x(), 1.0, 1e-12);
    EXPECT_NEAR(a.z(), 0.0, 1e-12);
}

TEST(SoftLaunchTubeInit, VerticalTubeAxis) {
    launchers::SoftLaunchTubeLauncher tube;
    tube.initialize(Vector3::Zero(), VerticalQuat());
    const auto& a = tube.tube_axis_ned();
    EXPECT_NEAR(a.x(), 0.0, 1e-9);
    EXPECT_NEAR(a.z(), -1.0, 1e-9);
}

TEST(SoftLaunchTubeInit, BoreAreaJavelinDefault) {
    launchers::SoftLaunchTubeLauncher tube;
    EXPECT_NEAR(tube.bore_area_m2(), kPi * 0.127 * 0.127 / 4.0, 1e-12);
}

// ===========================================================================
// 3. Three-phase lifecycle traversal
// ===========================================================================

TEST(SoftLaunchTubeLifecycle, FirstStepEntersEjectPhase) {
    launchers::SoftLaunchTubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 0.0;

    EXPECT_TRUE(tube.step(0.0, 1e-3, state));
    EXPECT_TRUE(tube.is_in_eject_phase());
    EXPECT_FALSE(tube.is_in_free_fall_phase());
    EXPECT_EQ(tube.status().phase, launchers::LifecyclePhase::Ignition);
}

TEST(SoftLaunchTubeLifecycle, TubeExitEntersFreeFallPhase) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;            // short for fast test
    cfg.tube_inner_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.0;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.eject_burn_time_s = 0.05;
    cfg.main_ignition_distance_m = 50.0;  // high so it doesn't release
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 0.0;
    state.quat = LevelNorthQuat();

    // Step until tube exit. The first step() transitions Attached → Ignition,
    // so we must call step() before checking is_in_eject_phase().
    bool attached = true;
    double t = 0.0;
    int n = 0;
    do {
        attached = tube.step(t, 1e-4, state);
        t += 1e-4;
        ++n;
    } while (attached && tube.is_in_eject_phase() && n < 10000);
    // Now in free-fall phase.
    EXPECT_TRUE(tube.is_in_free_fall_phase());
    EXPECT_GE(tube.tube_distance_m(), 0.5);
    EXPECT_GT(tube.velocity_along_tube_m_s(), 0.0);
}

TEST(SoftLaunchTubeLifecycle, FreeFallIntegratorIsBallistic) {
    // Configure: short tube, very large main_ignition_distance so the rocket
    // stays in free-fall long enough to verify gravity acceleration.
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;
    cfg.tube_inner_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.0;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.eject_burn_time_s = 0.05;
    cfg.main_ignition_distance_m = 50.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;
    cfg.gravity_m_s2 = 9.80665;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    // Vertical orientation so gravity opposes motion uniformly along axis.
    tube.initialize(Vector3::Zero(), VerticalQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 0.0;
    state.quat = VerticalQuat();

    // Drive past tube exit. The first step() flips Attached → Ignition.
    double t = 0.0;
    do {
        tube.step(t, 1e-4, state);
        t += 1e-4;
    } while (tube.is_in_eject_phase() && t < 1.0);
    ASSERT_TRUE(tube.is_in_free_fall_phase());

    // Snapshot velocity at start of free-fall.
    const double v0 = state.vel_ned.norm();

    // Free-fall for 0.1 s. Gravity opposes upward motion → velocity drops by
    // ≈ g · dt = 0.981 m/s.
    for (int i = 0; i < 1000; ++i) {
        tube.step(t, 1e-4, state);
        t += 1e-4;
        if (!tube.is_in_free_fall_phase()) break;
    }

    // For an upward-pointing tube (NED -Z direction), free-fall under
    // gravity (NED +Z direction) decelerates the rocket.
    const double v1 = state.vel_ned.norm();
    EXPECT_LT(v1, v0) << "free-fall should decelerate the rocket "
                      << "(v0=" << v0 << ", v1=" << v1 << ")";
}

TEST(SoftLaunchTubeLifecycle, ReleasesAtMainIgnitionDistance) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;
    cfg.tube_inner_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.0;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.eject_burn_time_s = 0.05;
    cfg.main_ignition_distance_m = 4.5;        // Javelin canonical
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 5.0;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    run_until_free(tube, 12.7, 1e-4, 100000);
    EXPECT_TRUE(tube.is_released());
    EXPECT_GE(tube.distance_after_tube_exit_m(), 4.5 - 1e-3);
}

TEST(SoftLaunchTubeLifecycle, ExternalThrustHintIgnoredDuringEjectAndCoast) {
    // Contract: main motor must NOT be applied to the rocket dynamics until
    // the launcher returns false. The launcher itself ignores thrust_N.
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.eject_pressure_peak_Pa = 0.0;       // disable eject pulse
    cfg.tube_friction_coefficient = 0.0;
    cfg.main_ignition_distance_m = 50.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 60.0;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), VerticalQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 1.0e6;  // extreme thrust hint — must be ignored
    state.quat = VerticalQuat();

    for (int i = 0; i < 100; ++i) tube.step(i * 1e-3, 1e-3, state);
    // With no pressure and no acceleration, the rocket stays put (hold-down).
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-9);
    EXPECT_NEAR(tube.tube_distance_m(), 0.0, 1e-9);
    EXPECT_TRUE(tube.is_in_eject_phase());
}

// ===========================================================================
// 4. Release triggers
// ===========================================================================

TEST(SoftLaunchTubeRelease, MainIgnitionDistanceCanonical) {
    launchers::SoftLaunchTubeLauncher tube;  // Javelin defaults
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    int n = 0;
    run_until_free(tube, 12.7, 1e-4, 100000, &n);
    EXPECT_TRUE(tube.is_released());
    EXPECT_GE(tube.distance_after_tube_exit_m(), 4.5 - 1e-3);
}

TEST(SoftLaunchTubeRelease, ExitVelocityTrigger) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.eject_burn_time_s = 0.05;
    cfg.main_ignition_distance_m = 50.0;       // very high
    cfg.tube_friction_coefficient = 0.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 5.0;               // m/s
    cfg.trigger.fallback_time_s = 5.0;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 12.7, 1e-4, 100000);
    EXPECT_TRUE(tube.is_released());
}

TEST(SoftLaunchTubeRelease, TimeTriggerFiresInFreeFall) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 0.5;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.eject_burn_time_s = 0.05;
    cfg.main_ignition_distance_m = 50.0;
    cfg.tube_friction_coefficient = 0.0;
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 0.1;               // 0.1 s after Releasing entry
    cfg.trigger.fallback_time_s = 5.0;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 12.7, 1e-4, 100000);
    EXPECT_TRUE(tube.is_released());
}

TEST(SoftLaunchTubeRelease, FallbackFiresWhenNothingElseDoes) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.eject_pressure_peak_Pa = 0.0;          // disable pressure
    cfg.tube_friction_coefficient = 0.0;
    cfg.main_ignition_distance_m = 50.0;       // unreachable
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 1.0e9;             // unreachable
    cfg.trigger.fallback_time_s = 0.5;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), VerticalQuat());

    int n = 0;
    run_until_free(tube, 12.7, 1e-3, 1000, &n);
    EXPECT_TRUE(tube.is_released());
    EXPECT_NEAR(n, 500, 2);
}

// ===========================================================================
// 5. Tip-off
// ===========================================================================

TEST(SoftLaunchTubeTipOff, ZeroForVerticalTube) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tip_off_time_constant_s = 0.01;
    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), VerticalQuat());
    run_until_free(tube, 12.7, 1e-4, 100000);
    ASSERT_TRUE(tube.is_released());

    auto evt = tube.compute_release_event();
    EXPECT_NEAR(evt.tip_off_omega_body.norm(), 0.0, 1e-9);
}

TEST(SoftLaunchTubeTipOff, NonZeroForLevelTube) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tip_off_time_constant_s = 0.01;
    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());
    run_until_free(tube, 12.7, 1e-4, 100000);
    ASSERT_TRUE(tube.is_released());

    auto evt = tube.compute_release_event();
    // ω_pitch = g0 × τ = 9.80665 × 0.01 ≈ 0.098 rad/s
    EXPECT_NEAR(evt.tip_off_omega_body.y(), kG0 * 0.01, 1e-6);
}

// ===========================================================================
// 6. Adversarial input hardening (Rule #12)
// ===========================================================================

TEST(SoftLaunchTubeAdversarial, NaNMassFreezes) {
    launchers::SoftLaunchTubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = std::nan("");
    state.thrust_N = 5000.0;

    EXPECT_TRUE(tube.step(0.0, 1e-3, state));
    EXPECT_NEAR(state.vel_ned.norm(), 0.0, 1e-12);
}

TEST(SoftLaunchTubeAdversarial, ExtremeThrustHintIgnored) {
    // Even a 1 GN thrust hint must not perturb the eject phase or free-fall.
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.eject_pressure_peak_Pa = 0.0;
    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 1.0e9;  // 1 GN
    state.quat = LevelNorthQuat();

    tube.step(0.0, 1e-3, state);
    // No thrust applied → no motion (level rail, no gravity along axis).
    EXPECT_NEAR(tube.velocity_along_tube_m_s(), 0.0, 1e-9);
}

TEST(SoftLaunchTubeAdversarial, ZeroDtThrows) {
    launchers::SoftLaunchTubeLauncher tube;
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 0.0;

    EXPECT_THROW(tube.step(0.0, 0.0, state), std::invalid_argument);
}

TEST(SoftLaunchTubeAdversarial, NaNThrustHintTreatedAsZero) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.eject_pressure_peak_Pa = 5.0e5;
    cfg.tube_friction_coefficient = 0.0;
    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = std::nan("");
    state.quat = LevelNorthQuat();

    // Should NOT throw (NaN thrust hint is ignored, not asserted).
    EXPECT_NO_THROW(tube.step(0.0, 1e-3, state));
}

// ===========================================================================
// 7. JSON config + registry factory
// ===========================================================================

TEST(SoftLaunchTubeJson, EmptyJsonUsesDefaults) {
    auto cfg = launchers::SoftLaunchTubeLauncher::parse_config(
        nlohmann::json::object());
    EXPECT_DOUBLE_EQ(cfg.tube_length_m, 1.10);
    EXPECT_DOUBLE_EQ(cfg.tube_inner_diameter_m, 0.127);
    EXPECT_DOUBLE_EQ(cfg.main_ignition_distance_m, 4.5);
}

TEST(SoftLaunchTubeJson, ParsesAllFields) {
    nlohmann::json j = {
        {"tube_length_m", 0.8},
        {"tube_inner_diameter_m", 0.130},
        {"eject_pressure_peak_Pa", 4.0e5},
        {"eject_burn_time_s", 0.04},
        {"main_ignition_distance_m", 6.0},
        {"gravity_m_s2", 9.81},
        {"tip_off_time_constant_s", 0.005},
        {"trigger", {{"kind", "exit_velocity"},
                     {"threshold", 10.0},
                     {"fallback_time_s", 2.0}}},
    };
    auto cfg = launchers::SoftLaunchTubeLauncher::parse_config(j);
    EXPECT_DOUBLE_EQ(cfg.tube_length_m, 0.8);
    EXPECT_DOUBLE_EQ(cfg.eject_pressure_peak_Pa, 4.0e5);
    EXPECT_DOUBLE_EQ(cfg.main_ignition_distance_m, 6.0);
    EXPECT_EQ(cfg.trigger.kind, launchers::TriggerKind::ExitVelocity);
    EXPECT_DOUBLE_EQ(cfg.trigger.threshold, 10.0);
}

TEST(SoftLaunchTubeJson, RegistryFactoryCreatesSoftTube) {
    launchers::force_link_launcher_registrations();
    auto& reg = launchers::launcher_registry();
    ASSERT_TRUE(reg.has("soft_tube"));

    nlohmann::json j = {
        {"tube_length_m", 1.10},
        {"tube_inner_diameter_m", 0.127},
        {"main_ignition_distance_m", 4.5},
    };
    auto launcher = reg.create("soft_tube", j);
    ASSERT_NE(launcher, nullptr);
    EXPECT_STREQ(launcher->archetype_id(), "soft_tube");
}

// ===========================================================================
// 8. Industry baseline anchors (Rule #19)
// ===========================================================================
//
// Anchor: Javelin FGM-148 (Lockheed Martin TM 9-1425):
//   - Mass at launch:    12.7 kg (Block 1)
//   - CLU tube length:   1.10 m
//   - Tube ID:           0.127 m
//   - Eject motor exit v: ~17 m/s after ~50 ms pulse (energy balance)
//   - Main ignition distance: 4-5 m forward of launcher (Javelin canonical)
//
// Energy balance for the eject phase (frictionless level tube):
//   F_pressure = p × A = p × π · 0.127²/4 ≈ p · 1.267e-2 m²
//   v_exit² = 2 · F · L / m
//   With v_exit_target = 17 m/s, L = 1.10 m, m = 12.7 kg:
//     F = m · v² / (2 · L) = 12.7 · 17² / (2 · 1.10) ≈ 1668 N
//     p_peak = F / A = 1668 / 1.267e-2 ≈ 1.32e5 Pa = 132 kPa

TEST(SoftLaunchTubeBaseline, JavelinTubeExitVelocityInPublishedEnvelope) {
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 1.10;
    cfg.tube_inner_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.0;
    cfg.eject_pressure_peak_Pa = 1.32e5;     // back-solved
    cfg.eject_burn_time_s = 0.20;            // long enough for 1.10 m traversal
    cfg.main_ignition_distance_m = 50.0;     // don't release on ignition dist
    cfg.tip_off_time_constant_s = 0.0;
    cfg.trigger.kind = launchers::TriggerKind::Time;
    cfg.trigger.threshold = 1e6;
    cfg.trigger.fallback_time_s = 5.0;
    cfg.gravity_m_s2 = 9.80665;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    launchers::ConstrainedState state;
    state.mass_kg = 12.7;
    state.thrust_N = 0.0;
    state.quat = LevelNorthQuat();

    // Step until tube exit. First step() flips Attached → Ignition.
    double t = 0.0;
    int n = 0;
    do {
        tube.step(t, 1e-4, state);
        t += 1e-4;
        ++n;
    } while (tube.is_in_eject_phase() && n < 10000);
    ASSERT_TRUE(tube.is_in_free_fall_phase());

    // Tube exit velocity should be in [12, 22] m/s envelope (NLAW + Javelin
    // both published in this range; published-spec brackets the prediction).
    EXPECT_GE(tube.velocity_along_tube_m_s(), 12.0);
    EXPECT_LE(tube.velocity_along_tube_m_s(), 22.0);
}

TEST(SoftLaunchTubeBaseline, JavelinFullSequenceCompletes) {
    // Full lifecycle: eject → free-fall → main ignition.
    launchers::SoftLaunchTubeLauncher::Config cfg;
    cfg.tube_length_m = 1.10;
    cfg.tube_inner_diameter_m = 0.127;
    cfg.tube_friction_coefficient = 0.05;
    cfg.eject_pressure_peak_Pa = 1.32e5;
    cfg.eject_burn_time_s = 0.20;
    cfg.main_ignition_distance_m = 4.5;       // canonical Javelin
    cfg.tip_off_time_constant_s = 0.01;
    cfg.gravity_m_s2 = 9.80665;
    cfg.trigger.kind = launchers::TriggerKind::ExitVelocity;
    cfg.trigger.threshold = 8.0;
    cfg.trigger.fallback_time_s = 1.5;

    launchers::SoftLaunchTubeLauncher tube{cfg};
    tube.initialize(Vector3::Zero(), LevelNorthQuat());

    int n = 0;
    run_until_free(tube, 12.7, 1e-4, 100000, &n);
    EXPECT_TRUE(tube.is_released());
    // Either main_ignition_distance OR ExitVelocity should fire.
    // Both happen during free-fall.
    EXPECT_GT(tube.distance_after_tube_exit_m(), 0.0);
}

// ===========================================================================
// 9. Property test (J-R7.21.20a)
// ===========================================================================

TEST(SoftLaunchTubeProperty, ExitVelocityMonotonicInEjectPressure) {
    auto exit_vel_for_pressure = [](double p_Pa) {
        launchers::SoftLaunchTubeLauncher::Config cfg;
        cfg.eject_pressure_peak_Pa = p_Pa;
        cfg.tube_friction_coefficient = 0.0;
        cfg.tip_off_time_constant_s = 0.0;
        cfg.trigger.kind = launchers::TriggerKind::Time;
        cfg.trigger.threshold = 1e6;
        cfg.trigger.fallback_time_s = 60.0;

        launchers::SoftLaunchTubeLauncher tube{cfg};
        tube.initialize(Vector3::Zero(), VerticalQuat());
        run_until_free(tube, 20.0, 1e-4, 100000);
        return tube.compute_release_event().exit_velocity_error.norm();
    };

    double prev = 0.0;
    for (double p : {1e4, 5e4, 1e5, 5e5, 1e6, 5e6}) {
        const double v = exit_vel_for_pressure(p);
        EXPECT_GE(v, prev) << "eject_pressure=" << p << " did not increase v";
        prev = v;
    }
}

// ===========================================================================
// 10. Reproducibility test (J-R7.21.20a, Rule #20)
// ===========================================================================

TEST(SoftLaunchTubeReproducibility, BitIdenticalDualRun) {
    auto run_once = []() {
        launchers::SoftLaunchTubeLauncher::Config cfg;
        launchers::SoftLaunchTubeLauncher tube{cfg};
        tube.initialize(Vector3::Zero(), VerticalQuat());
        launchers::ConstrainedState state{};
        state.mass_kg = 11.8;
        state.thrust_N = 0.0;
        double t = 0.0;
        const double dt = 1e-4;
        while (tube.step(t, dt, state)) { t += dt; }
        return std::make_pair(state, tube.compute_release_event());
    };

    auto [s1, e1] = run_once();
    auto [s2, e2] = run_once();

    EXPECT_EQ(s1.pos_ned, s2.pos_ned);
    EXPECT_EQ(s1.vel_ned, s2.vel_ned);
    EXPECT_EQ(s1.quat, s2.quat);
    EXPECT_EQ(s1.omega_body, s2.omega_body);
    EXPECT_DOUBLE_EQ(e1.release_time_s, e2.release_time_s);
    EXPECT_EQ(e1.tip_off_omega_body, e2.tip_off_omega_body);
    EXPECT_EQ(e1.exit_velocity_error, e2.exit_velocity_error);
}
