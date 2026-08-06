// SPDX-License-Identifier: Apache-2.0
// @req SR-PHYS-DIST-003
// R4.4.3 — Unit tests for ActuatorModel::jam_fin / release_fin.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/actuator.hpp"

using jihad::Scalar;
using jihad::dynamics::ActuatorConfig;
using jihad::dynamics::ActuatorModel;

namespace {

constexpr Scalar kDeg = 0.017453292519943295;

ActuatorConfig make_cfg() {
    ActuatorConfig cfg;
    cfg.n_actuators = 4;
    cfg.tau_servo   = 0.025;
    cfg.delta_max   = 15.0 * kDeg;
    cfg.delta_min   = -15.0 * kDeg;
    cfg.rate_max    = 300.0 * kDeg;
    return cfg;
}

// Run update() enough times for the first-order lag to settle within
// a few percent of the commanded angle (τ=25 ms, 40 ticks @ dt=5 ms
// covers ~8τ).
void run_until_settled(ActuatorModel& act,
                        const std::vector<Scalar>& cmd,
                        Scalar dt = 0.005, int n = 40) {
    for (int k = 0; k < n; ++k) act.update(cmd, dt);
}

}  // namespace

// ---------------------------------------------------------------------------
// Baseline: no jam on fresh construction
// ---------------------------------------------------------------------------
TEST(ActuatorJam, NoJamOnInit) {
    ActuatorModel act(make_cfg());
    for (int i = 0; i < 4; ++i) {
        EXPECT_FALSE(act.is_jammed(i));
        EXPECT_DOUBLE_EQ(act.jam_angle(i), 0.0);
    }
}

// ---------------------------------------------------------------------------
// Jam holds the fin at target regardless of command
// ---------------------------------------------------------------------------
TEST(ActuatorJam, JammedFinHoldsAngleIgnoringCommand) {
    ActuatorModel act(make_cfg());
    const Scalar hold = 0.1;  // rad (~5.7°)
    act.jam_fin(0, hold);
    EXPECT_TRUE(act.is_jammed(0));
    EXPECT_DOUBLE_EQ(act.jam_angle(0), hold);

    // Drive fin 0 with a command that would normally push it to -10°,
    // fins 1..3 to nominal zero. After settling, fin 0 tracks hold, not
    // the command.
    run_until_settled(act, {-10.0 * kDeg, 0.0, 0.0, 0.0});
    EXPECT_NEAR(act.delta_current()[0], hold, 1e-3);
    EXPECT_NEAR(act.delta_current()[1], 0.0, 1e-3);
    EXPECT_NEAR(act.delta_current()[2], 0.0, 1e-3);
    EXPECT_NEAR(act.delta_current()[3], 0.0, 1e-3);
}

// ---------------------------------------------------------------------------
// Release restores command tracking
// ---------------------------------------------------------------------------
TEST(ActuatorJam, ReleaseRestoresCommandTracking) {
    ActuatorModel act(make_cfg());
    act.jam_fin(0, 0.1);
    run_until_settled(act, {-0.05, 0.0, 0.0, 0.0});
    EXPECT_NEAR(act.delta_current()[0], 0.1, 1e-3);

    // Release and drive a different command → fin 0 retracks.
    act.release_fin(0);
    EXPECT_FALSE(act.is_jammed(0));
    EXPECT_DOUBLE_EQ(act.jam_angle(0), 0.0);

    run_until_settled(act, {-0.05, 0.0, 0.0, 0.0});
    EXPECT_NEAR(act.delta_current()[0], -0.05, 1e-3);
}

// ---------------------------------------------------------------------------
// Jam on one fin does not affect others
// ---------------------------------------------------------------------------
TEST(ActuatorJam, JamIsLocalPerFin) {
    ActuatorModel act(make_cfg());
    act.jam_fin(2, 0.08);

    run_until_settled(act, {0.05, -0.05, -0.05, 0.05});
    EXPECT_NEAR(act.delta_current()[0],  0.05, 1e-3);
    EXPECT_NEAR(act.delta_current()[1], -0.05, 1e-3);
    EXPECT_NEAR(act.delta_current()[2],  0.08, 1e-3);  // jammed
    EXPECT_NEAR(act.delta_current()[3],  0.05, 1e-3);
}

// ---------------------------------------------------------------------------
// Re-jam updates target
// ---------------------------------------------------------------------------
TEST(ActuatorJam, ReJamUpdatesAngle) {
    ActuatorModel act(make_cfg());
    act.jam_fin(1, 0.05);
    EXPECT_DOUBLE_EQ(act.jam_angle(1), 0.05);
    act.jam_fin(1, -0.10);
    EXPECT_TRUE(act.is_jammed(1));
    EXPECT_DOUBLE_EQ(act.jam_angle(1), -0.10);

    run_until_settled(act, {0.0, 0.0, 0.0, 0.0});
    EXPECT_NEAR(act.delta_current()[1], -0.10, 1e-3);
}

// ---------------------------------------------------------------------------
// Jam angle is clamped to deflection limits
// ---------------------------------------------------------------------------
TEST(ActuatorJam, JamAngleClampedToPhysicalLimits) {
    ActuatorModel act(make_cfg());
    act.jam_fin(0, 3.0);   // way above +15° → clamped to +15°
    EXPECT_NEAR(act.jam_angle(0), 15.0 * kDeg, 1e-12);

    act.jam_fin(1, -2.0);  // way below -15° → clamped
    EXPECT_NEAR(act.jam_angle(1), -15.0 * kDeg, 1e-12);
}

// ---------------------------------------------------------------------------
// Out-of-range indices throw
// ---------------------------------------------------------------------------
TEST(ActuatorJam, OutOfRangeThrows) {
    ActuatorModel act(make_cfg());
    EXPECT_THROW(act.jam_fin(-1, 0.1),   std::out_of_range);
    EXPECT_THROW(act.jam_fin(4, 0.1),    std::out_of_range);
    EXPECT_THROW(act.release_fin(-1),    std::out_of_range);
    EXPECT_THROW(act.release_fin(4),     std::out_of_range);
    EXPECT_THROW(act.is_jammed(-1),      std::out_of_range);
    EXPECT_THROW(act.jam_angle(99),      std::out_of_range);
}

// ---------------------------------------------------------------------------
// Non-finite angle rejected
// ---------------------------------------------------------------------------
TEST(ActuatorJam, NonFiniteAngleRejected) {
    ActuatorModel act(make_cfg());
    const Scalar nan = std::nan("");
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(act.jam_fin(0, nan), std::invalid_argument);
    EXPECT_THROW(act.jam_fin(0, inf), std::invalid_argument);
    EXPECT_FALSE(act.is_jammed(0));
}

// ---------------------------------------------------------------------------
// Release on an unjammed fin is idempotent (no-op, no throw)
// ---------------------------------------------------------------------------
TEST(ActuatorJam, ReleaseOnUnjammedIsNoop) {
    ActuatorModel act(make_cfg());
    EXPECT_NO_THROW(act.release_fin(0));
    EXPECT_NO_THROW(act.release_fin(3));
    EXPECT_FALSE(act.is_jammed(0));
}

// ---------------------------------------------------------------------------
// Jam physically traverses at servo rate (no teleport)
// ---------------------------------------------------------------------------
TEST(ActuatorJam, JamTraversesAtServoRate) {
    ActuatorModel act(make_cfg());
    // Tight rate limit to make the traversal observable.
    // Default rate_max = 300°/s; one dt=0.005 allows ~1.5°. Jam at 10°
    // → traversal takes > 6 steps even without the lag.
    const Scalar hold = 10.0 * kDeg;
    act.jam_fin(0, hold);
    act.update({0.0, 0.0, 0.0, 0.0}, 0.005);
    // After first tick fin 0 should have MOVED toward hold but not
    // yet reached it (first-order lag ~11% of step target + rate cap).
    const Scalar d0 = act.delta_current()[0];
    EXPECT_GT(d0, 0.0);
    EXPECT_LT(d0, hold);
}

// ---------------------------------------------------------------------------
// Jam masks accessor returns consistent state
// ---------------------------------------------------------------------------
TEST(ActuatorJam, MasksAccessor) {
    ActuatorModel act(make_cfg());
    act.jam_fin(0, 0.02);
    act.jam_fin(2, -0.03);

    const auto& mask = act.fin_jammed_mask();
    const auto& ang  = act.fin_jam_angles();
    ASSERT_EQ(mask.size(), 4u);
    ASSERT_EQ(ang.size(),  4u);
    EXPECT_TRUE(mask[0]);
    EXPECT_FALSE(mask[1]);
    EXPECT_TRUE(mask[2]);
    EXPECT_FALSE(mask[3]);
    EXPECT_DOUBLE_EQ(ang[0],  0.02);
    EXPECT_DOUBLE_EQ(ang[2], -0.03);
}
