// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// core_cpp/tests/test_actuator_fault_injection.cpp
//
// J-FAULT.2.1 (Phase 2) — Category-B actuator fault injection.
//
// Covers B.1 servo_stuck (ServoStuckFaultInjector) + B.2 servo_runaway
// (ServoRunawayFaultInjector) + the Rule #20 actuator no-fault baseline.
// The sensor-fault file (test_sensor_fault_injection.cpp) stays focused
// on the A.1-A.8 sensor suite; this file holds the actuator surface so
// the fault-injection inventory references one dedicated CMake target.
//
// Both injectors reuse the proven R4.4.3 `ActuatorModel::jam_fin` path
// (Rule #23): the injector is the trigger, the dynamics primitive is the
// mechanism. The manager (`ActuatorFaultManager`) bridges the
// flight_essential ActuatorModel and the design_only injectors (Rule #6).

#include "jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.hpp"
#include "jihad/sim/fault_injection/actuator_faults/servo_rate_limited_fault_injector.hpp"
#include "jihad/sim/fault_injection/actuator_faults/servo_runaway_fault_injector.hpp"
#include "jihad/sim/fault_injection/actuator_faults/servo_stuck_fault_injector.hpp"
#include "jihad/dynamics/actuator.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <vector>

namespace {

using Scalar = jihad::Scalar;
using jihad::dynamics::ActuatorConfig;
using jihad::dynamics::ActuatorModel;
using jihad::dynamics::ServoRateLimitedFault;
using jihad::dynamics::ServoRunawayFault;
using jihad::dynamics::ServoStuckFault;
using jihad::sim::fault_injection::actuator_faults::ActuatorFaultConfig;
using jihad::sim::fault_injection::actuator_faults::ActuatorFaultManager;

// Default 4-fin servo: ±15° deflection, 300°/s rate, τ = 25 ms.
std::unique_ptr<ActuatorModel> make_actuator() {
    ActuatorConfig cfg;  // n_actuators = 4, delta_max = +15°, delta_min = -15°
    return std::make_unique<ActuatorModel>(cfg);
}

// Drive the servo with a zero command for `n` ticks of `dt` so a jammed
// fin physically traverses to its locked angle (the jam overrides the
// command; the rate-limit + first-order lag pipeline still applies).
void settle(ActuatorModel& a, int n = 200, Scalar dt = 0.01) {
    const std::vector<Scalar> cmd(4, 0.0);
    for (int i = 0; i < n; ++i) a.update(cmd, dt);
}

}  // namespace

// ── B.1 servo_stuck ──────────────────────────────────────────────────

TEST(ServoStuckFault, InertBeforeTStart) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/5.0, /*fin_idx=*/1,
                                      /*jam_angle_rad=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    mgr.step(4.9);  // still before t_start — Rule #30 no-op contract
    EXPECT_FALSE(actuator->is_jammed(1));
}

TEST(ServoStuckFault, JamFinAtTargetAngleAfterTStart) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/1.0, /*fin_idx=*/2,
                                      /*jam_angle_rad=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(1.0);
    EXPECT_TRUE(actuator->is_jammed(2));
    EXPECT_NEAR(actuator->jam_angle(2), 0.1, 1e-9);

    // Commanded zero, but fin 2 traverses to the locked 0.1 rad.
    settle(*actuator);
    EXPECT_NEAR(actuator->delta_current()[2], 0.1, 1e-3);
    // Re-applying on later ticks is idempotent (armed flag guards).
    mgr.step(2.0);
    EXPECT_TRUE(actuator->is_jammed(2));
    EXPECT_NEAR(actuator->jam_angle(2), 0.1, 1e-9);
}

TEST(ServoStuckFault, ResetReleasesJamForMonteCarloIndependence) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/0.0, /*fin_idx=*/1,
                                      /*jam_angle_rad=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    EXPECT_TRUE(actuator->is_jammed(1));

    mgr.reset();  // next Monte Carlo trial starts clean
    EXPECT_FALSE(actuator->is_jammed(1));
}

// ── B.2 servo_runaway ────────────────────────────────────────────────

TEST(ServoRunawayFault, InertBeforeTStart) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_runaway = ServoRunawayFault{/*t_start_s=*/5.0, /*fin_idx=*/0,
                                          /*direction=*/+1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(4.9);
    EXPECT_FALSE(actuator->is_jammed(0));
}

TEST(ServoRunawayFault, DrivesToPositiveMechanicalStopAfterTStart) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_runaway = ServoRunawayFault{/*t_start_s=*/0.5, /*fin_idx=*/3,
                                          /*direction=*/+1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.5);
    EXPECT_TRUE(actuator->is_jammed(3));
    EXPECT_NEAR(actuator->jam_angle(3), actuator->delta_max(), 1e-9);

    settle(*actuator);
    EXPECT_NEAR(actuator->delta_current()[3], actuator->delta_max(), 1e-3);
}

TEST(ServoRunawayFault, DrivesToNegativeMechanicalStopWhenDirectionNegative) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_runaway = ServoRunawayFault{/*t_start_s=*/0.5, /*fin_idx=*/1,
                                          /*direction=*/-1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.5);
    EXPECT_TRUE(actuator->is_jammed(1));
    EXPECT_NEAR(actuator->jam_angle(1), actuator->delta_min(), 1e-9);

    settle(*actuator);
    EXPECT_NEAR(actuator->delta_current()[1], actuator->delta_min(), 1e-3);
}

TEST(ServoRunawayFault, ResetReleasesJamForMonteCarloIndependence) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_runaway = ServoRunawayFault{/*t_start_s=*/0.0, /*fin_idx=*/2,
                                          /*direction=*/+1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    EXPECT_TRUE(actuator->is_jammed(2));

    mgr.reset();
    EXPECT_FALSE(actuator->is_jammed(2));
}

TEST(ServoRunawayFault, ComposesWithServoStuckOnDifferentFins) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/0.0, /*fin_idx=*/1,
                                      /*jam_angle_rad=*/0.1};
    cfg.servo_runaway = ServoRunawayFault{/*t_start_s=*/0.0, /*fin_idx=*/3,
                                          /*direction=*/+1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    EXPECT_TRUE(actuator->is_jammed(1));
    EXPECT_TRUE(actuator->is_jammed(3));
    EXPECT_NEAR(actuator->jam_angle(1), 0.1, 1e-9);
    EXPECT_NEAR(actuator->jam_angle(3), actuator->delta_max(), 1e-9);

    // The two untouched fins stay free.
    EXPECT_FALSE(actuator->is_jammed(0));
    EXPECT_FALSE(actuator->is_jammed(2));
}

// ── Rule #20 no-fault baseline ───────────────────────────────────────

TEST(NoFault, ActuatorBitExactWithoutFaults) {
    // An empty config means the Simulator never builds a manager. Even
    // if one is built, an empty config must leave the actuator
    // bit-identical to the no-manager baseline across the whole run.
    auto baseline = make_actuator();
    auto faulted = make_actuator();

    ActuatorFaultConfig cfg;  // no servo_stuck, no servo_runaway
    EXPECT_FALSE(cfg.any());
    ActuatorFaultManager mgr(*faulted, cfg);

    const std::vector<Scalar> cmd = {0.05, -0.05, 0.02, -0.02};
    for (int i = 0; i < 100; ++i) {
        const double t = static_cast<double>(i) * 0.01;
        mgr.step(t);
        const auto b = baseline->update(cmd, 0.01);
        const auto f = faulted->update(cmd, 0.01);
        ASSERT_EQ(b, f) << "tick " << i;
    }
}

// ── B.3 servo_rate_limited (J-FAULT.2.1C) ────────────────────────────

TEST(ServoRateLimitedFault, InertBeforeTStart) {
    auto actuator = make_actuator();
    ActuatorFaultConfig cfg;
    cfg.servo_rate_limited = ServoRateLimitedFault{
        /*t_start_s=*/5.0, /*fin_idx=*/2, /*rate_max_rad_s=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    mgr.step(4.9);  // still before t_start — Rule #30 no-op contract
    // The per-fin override is unset, so effective rate == nominal.
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), actuator->rate_max(),
                1e-12);
}

TEST(ServoRateLimitedFault, AppliesReducedRateAfterTStart) {
    auto actuator = make_actuator();
    // Cap fin 2 at 0.1 rad/s (~5.7°/s) — orders of magnitude below the
    // default 300°/s ≈ 5.24 rad/s nominal so the override is
    // unambiguously a degradation.
    const Scalar reduced_rate = 0.1;
    ActuatorFaultConfig cfg;
    cfg.servo_rate_limited = ServoRateLimitedFault{
        /*t_start_s=*/1.0, /*fin_idx=*/2, /*rate_max_rad_s=*/reduced_rate};
    ActuatorFaultManager mgr(*actuator, cfg);

    // Before t_start: unchanged.
    mgr.step(0.5);
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), actuator->rate_max(),
                1e-12);

    // After t_start: override active for fin 2 only.
    mgr.step(1.0);
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), reduced_rate, 1e-12);
    // The other fins must keep the nominal — per-fin scope is the
    // whole point of the new mechanism.
    for (int i = 0; i < 4; ++i) {
        if (i == 2) continue;
        EXPECT_NEAR(actuator->effective_fin_rate_max(i), actuator->rate_max(),
                    1e-12)
            << "fin " << i << " should be unaffected";
    }
}

TEST(ServoRateLimitedFault, ResetClearsRateForMonteCarloIndependence) {
    auto actuator = make_actuator();
    const Scalar nominal = actuator->rate_max();
    ActuatorFaultConfig cfg;
    cfg.servo_rate_limited = ServoRateLimitedFault{
        /*t_start_s=*/0.0, /*fin_idx=*/2, /*rate_max_rad_s=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), 0.1, 1e-12);

    mgr.reset();
    // After reset the next Monte Carlo trial starts with nominal rate
    // restored on every fin (no override leakage).
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(actuator->effective_fin_rate_max(i), nominal, 1e-12)
            << "fin " << i;
    }
}

TEST(ServoRateLimitedFault, ComposesWithServoStuckOnDifferentFins) {
    // Arm BOTH B.1 (jam fin 0) + B.3 (throttle fin 2). Verifies the
    // manager dispatches every armed injector each tick AND the
    // separate release closures coexist (jam path via release_fin,
    // rate-cap path via clear_fin_rate_max). The composition pins
    // the worst-case operator scenario (2 different fin degradations
    // simultaneously, Rule #18).
    auto actuator = make_actuator();
    const Scalar nominal = actuator->rate_max();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/0.0, /*fin_idx=*/0,
                                      /*jam_angle_rad=*/0.1};
    cfg.servo_rate_limited = ServoRateLimitedFault{
        /*t_start_s=*/0.0, /*fin_idx=*/2, /*rate_max_rad_s=*/0.1};
    ActuatorFaultManager mgr(*actuator, cfg);

    mgr.step(0.0);

    // Fin 0: jammed at +5.7° (B.1 effect).
    EXPECT_TRUE(actuator->is_jammed(0));
    EXPECT_NEAR(actuator->jam_angle(0), 0.1, 1e-9);
    // Fin 2: rate cap active (B.3 effect).
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), 0.1, 1e-12);
    // Untouched fins (1 + 3) stay free + at nominal rate.
    EXPECT_FALSE(actuator->is_jammed(1));
    EXPECT_FALSE(actuator->is_jammed(3));
    EXPECT_NEAR(actuator->effective_fin_rate_max(1), nominal, 1e-12);
    EXPECT_NEAR(actuator->effective_fin_rate_max(3), nominal, 1e-12);

    // Reset both — the manager's release closures handle the two
    // mechanisms independently (release_fin for B.1, clear_fin_rate_max
    // for B.3). Pins the Rule #23 generic helper.
    mgr.reset();
    EXPECT_FALSE(actuator->is_jammed(0));
    EXPECT_NEAR(actuator->effective_fin_rate_max(2), nominal, 1e-12);
}

TEST(NoFault, RateCapBitExactWithoutFaults) {
    // Rule #20 baseline specifically for the per-fin rate cap path: an
    // empty config + manager must yield the SAME deflection trajectory
    // as a no-manager actuator across many ticks. Covers the new
    // `effective_fin_rate_max()` wire in `update()` — must collapse
    // to the nominal `rate_max_` when no override is set.
    auto baseline = make_actuator();
    auto faulted = make_actuator();

    // Sanity check: with no fault the per-fin effective equals nominal
    // on every fin from construction onward.
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(baseline->effective_fin_rate_max(i), baseline->rate_max(),
                    1e-12);
        EXPECT_NEAR(faulted->effective_fin_rate_max(i), faulted->rate_max(),
                    1e-12);
    }

    ActuatorFaultConfig cfg;  // no servo_rate_limited (no override)
    EXPECT_FALSE(cfg.any());
    ActuatorFaultManager mgr(*faulted, cfg);

    // A non-trivial command that exercises the rate-limit path so any
    // accidental override would show up as a delta_current divergence.
    const std::vector<Scalar> cmd = {0.20, -0.20, 0.18, -0.18};
    for (int i = 0; i < 200; ++i) {
        const double t = static_cast<double>(i) * 0.005;
        mgr.step(t);
        const auto b = baseline->update(cmd, 0.005);
        const auto f = faulted->update(cmd, 0.005);
        ASSERT_EQ(b, f) << "tick " << i;
        ASSERT_EQ(baseline->rate_limited(), faulted->rate_limited())
            << "tick " << i;
    }
}

// ── B.4 tvc_stuck (J-FAULT.2.2) ──────────────────────────────────────
//
// DIFFERENT target model from B.1-B.3 (TvcModel stub vs fin
// ActuatorModel). The manager constructs the injector unconditionally
// so the operator's intent reaches diagnostics, but the runtime
// dispatch on the live model needs a non-null TvcModel* — passed via
// the manager's 3rd ctor argument. The fin-only `make_actuator()` helper
// above is the typical no-TVC case (tvc_model defaults to nullptr); the
// `make_tvc()` helper here covers the TVC-equipped archetype path.

#include "jihad/dynamics/tvc_model.hpp"

namespace {
using jihad::dynamics::TvcModel;
using jihad::dynamics::TvcStuckFault;

std::unique_ptr<TvcModel> make_tvc() {
    return std::make_unique<TvcModel>();
}
}  // namespace

TEST(TvcStuckFault, InertBeforeTStart) {
    auto actuator = make_actuator();
    auto tvc = make_tvc();
    ActuatorFaultConfig cfg;
    cfg.tvc_stuck = TvcStuckFault{/*t_start_s=*/3.0,
                                  /*jam_angle_pitch_rad=*/0.1,
                                  /*jam_angle_yaw_rad=*/-0.05};
    ActuatorFaultManager mgr(*actuator, cfg, tvc.get());

    mgr.step(0.0);
    mgr.step(2.9);  // still before t_start — Rule #30 no-op contract
    EXPECT_FALSE(tvc->is_jammed());
    EXPECT_EQ(tvc->current_pitch_rad(), Scalar{0});
    EXPECT_EQ(tvc->current_yaw_rad(), Scalar{0});
}

TEST(TvcStuckFault, JamsAtTargetAngleAfterTStart) {
    auto actuator = make_actuator();
    auto tvc = make_tvc();
    ActuatorFaultConfig cfg;
    cfg.tvc_stuck = TvcStuckFault{/*t_start_s=*/1.0,
                                  /*jam_angle_pitch_rad=*/0.05,
                                  /*jam_angle_yaw_rad=*/-0.02};
    ActuatorFaultManager mgr(*actuator, cfg, tvc.get());

    // Operator commands a different gimbal angle BEFORE the fault arms.
    tvc->set_command(0.3, 0.2);
    mgr.step(0.5);
    EXPECT_FALSE(tvc->is_jammed());
    EXPECT_NEAR(tvc->current_pitch_rad(), 0.3, 1e-12);
    EXPECT_NEAR(tvc->current_yaw_rad(), 0.2, 1e-12);

    // At t = t_start the gimbal jams to the fault's 2-axis target —
    // commands keep arriving but the output sits at the jam target.
    mgr.step(1.0);
    EXPECT_TRUE(tvc->is_jammed());
    EXPECT_NEAR(tvc->current_pitch_rad(), 0.05, 1e-12);
    EXPECT_NEAR(tvc->current_yaw_rad(), -0.02, 1e-12);

    // Subsequent commands have no effect on the output (the jam shadows
    // the command); re-applying on later ticks is idempotent (armed_
    // flag guards against re-jamming).
    tvc->set_command(0.4, 0.3);
    mgr.step(2.0);
    EXPECT_TRUE(tvc->is_jammed());
    EXPECT_NEAR(tvc->current_pitch_rad(), 0.05, 1e-12);
    EXPECT_NEAR(tvc->current_yaw_rad(), -0.02, 1e-12);
}

TEST(TvcStuckFault, ResetReleasesJamForMonteCarloIndependence) {
    auto actuator = make_actuator();
    auto tvc = make_tvc();
    ActuatorFaultConfig cfg;
    cfg.tvc_stuck = TvcStuckFault{/*t_start_s=*/0.0,
                                  /*jam_angle_pitch_rad=*/0.1,
                                  /*jam_angle_yaw_rad=*/0.05};
    ActuatorFaultManager mgr(*actuator, cfg, tvc.get());

    mgr.step(0.0);
    EXPECT_TRUE(tvc->is_jammed());

    // Reset releases the jam + clears the injector's armed flag so the
    // next Monte Carlo trial starts byte-clean. Commands flow through
    // freely after reset.
    mgr.reset();
    EXPECT_FALSE(tvc->is_jammed());
    tvc->set_command(0.2, -0.1);
    EXPECT_NEAR(tvc->current_pitch_rad(), 0.2, 1e-12);
    EXPECT_NEAR(tvc->current_yaw_rad(), -0.1, 1e-12);
}

TEST(TvcStuckFault, ComposesWithServoStuckOnFinAndTvc) {
    // Arm BOTH B.1 (jam fin 1) + B.4 (jam TVC gimbal). Verifies the
    // manager dispatches both injectors each tick on DISTINCT target
    // models — fin actuator + TVC nozzle. The composition pins the
    // worst-case scenario for a TVC-equipped vehicle (1 fin + the
    // gimbal both lost simultaneously, Rule #18).
    auto actuator = make_actuator();
    auto tvc = make_tvc();
    ActuatorFaultConfig cfg;
    cfg.servo_stuck = ServoStuckFault{/*t_start_s=*/0.0, /*fin_idx=*/1,
                                      /*jam_angle_rad=*/0.08};
    cfg.tvc_stuck = TvcStuckFault{/*t_start_s=*/0.0,
                                  /*jam_angle_pitch_rad=*/-0.04,
                                  /*jam_angle_yaw_rad=*/0.03};
    ActuatorFaultManager mgr(*actuator, cfg, tvc.get());

    mgr.step(0.0);

    // Fin 1: jammed at +0.08 rad (B.1 effect).
    EXPECT_TRUE(actuator->is_jammed(1));
    EXPECT_NEAR(actuator->jam_angle(1), 0.08, 1e-9);
    // TVC: jammed at (-0.04, +0.03) rad (B.4 effect).
    EXPECT_TRUE(tvc->is_jammed());
    EXPECT_NEAR(tvc->current_pitch_rad(), -0.04, 1e-12);
    EXPECT_NEAR(tvc->current_yaw_rad(), 0.03, 1e-12);
    // The other fins stay free (no B.1/B.2/B.3 on those indices).
    EXPECT_FALSE(actuator->is_jammed(0));
    EXPECT_FALSE(actuator->is_jammed(2));
    EXPECT_FALSE(actuator->is_jammed(3));

    // Reset releases BOTH the fin jam + the TVC jam — pins the shared
    // release semantics in `ActuatorFaultManager::reset` (Rule #23
    // closure + the new TVC release branch coexist).
    mgr.reset();
    EXPECT_FALSE(actuator->is_jammed(1));
    EXPECT_FALSE(tvc->is_jammed());
}

TEST(NoFault, TvcBitExactWithoutFaults) {
    // Rule #20 baseline specifically for the TVC path: an empty config
    // + manager (with or without a TVC pointer) must yield a byte-
    // identical gimbal trajectory to the no-manager baseline. Covers
    // the new TvcStuckFaultInjector wire — must collapse to no-op when
    // the config carries no tvc_stuck block.
    auto actuator = make_actuator();
    auto baseline_tvc = make_tvc();
    auto faulted_tvc = make_tvc();

    ActuatorFaultConfig cfg;  // no fault at all
    EXPECT_FALSE(cfg.any());
    ActuatorFaultManager mgr(*actuator, cfg, faulted_tvc.get());

    // Drive both gimbals with the same command sequence. The faulted
    // path (with a manager) must produce a byte-identical output to
    // the baseline (no manager, direct command).
    struct Cmd {
        Scalar pitch;
        Scalar yaw;
    };
    constexpr Cmd cmds[] = {{0.05, 0.0},   {0.10, -0.02}, {0.15, -0.05},
                            {0.10, -0.03}, {0.00, 0.00},  {-0.05, 0.02}};
    for (std::size_t i = 0; i < std::size(cmds); ++i) {
        const double t = static_cast<double>(i) * 0.01;
        mgr.step(t);

        baseline_tvc->set_command(cmds[i].pitch, cmds[i].yaw);
        faulted_tvc->set_command(cmds[i].pitch, cmds[i].yaw);

        ASSERT_EQ(baseline_tvc->current_pitch_rad(),
                  faulted_tvc->current_pitch_rad())
            << "tick " << i;
        ASSERT_EQ(baseline_tvc->current_yaw_rad(),
                  faulted_tvc->current_yaw_rad())
            << "tick " << i;
        ASSERT_FALSE(baseline_tvc->is_jammed()) << "tick " << i;
        ASSERT_FALSE(faulted_tvc->is_jammed()) << "tick " << i;
    }
}
