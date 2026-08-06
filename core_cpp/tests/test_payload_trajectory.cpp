// SPDX-License-Identifier: Apache-2.0
// J-R7.11.9 Phase F.9 Session 1 — PayloadTrajectory + fan-Δv tests.
//
// @req SR-DSN-MULTISTAGE-MIRV-001

#include "jihad/sim/payload_trajectory.hpp"

#include <gtest/gtest.h>
#include <cmath>

using jihad::Scalar;
using jihad::Vector3;
using jihad::sim::PayloadTrajectory;
using jihad::sim::compute_mirv_fan_dv;
using jihad::sim::kMirvPayloadMin;
using jihad::sim::kMirvPayloadMax;

namespace {

// ============================================================================
// PayloadTrajectory — spawn behaviour
// ============================================================================

TEST(PayloadTrajectory, DefaultConstructedYieldsInactivePayload) {
    PayloadTrajectory p;
    EXPECT_FALSE(p.active);
    EXPECT_FALSE(p.impacted);
}

TEST(PayloadTrajectory, SpawnAppliesOffsetVelocity) {
    const Vector3 parent_pos(100.0, 200.0, -5000.0);     // 5 km altitude
    const Vector3 parent_vel(800.0, 0.0, -10.0);          // 800 m/s east-ish
    const Vector3 dv_offset(0.0, 50.0, 0.0);              // 50 m/s lateral
    auto p = PayloadTrajectory::spawn(
        "Payload 1", parent_pos, parent_vel, dv_offset, /*mass=*/100.0);

    EXPECT_EQ(p.name, "Payload 1");
    EXPECT_TRUE(p.active);
    EXPECT_FALSE(p.impacted);
    EXPECT_EQ(p.mass, 100.0);
    EXPECT_NEAR(p.pos_ned.x(), 100.0, 1e-9);
    EXPECT_NEAR(p.pos_ned.y(), 200.0, 1e-9);
    EXPECT_NEAR(p.pos_ned.z(), -5000.0, 1e-9);
    EXPECT_NEAR(p.vel_ned.x(), 800.0, 1e-9);  // parent x preserved
    EXPECT_NEAR(p.vel_ned.y(), 50.0, 1e-9);   // dv applied
    EXPECT_NEAR(p.vel_ned.z(), -10.0, 1e-9);
}

// ============================================================================
// PayloadTrajectory — propagation
// ============================================================================

TEST(PayloadTrajectory, StepInactivePayloadIsNoOp) {
    PayloadTrajectory p;  // active=false by default
    p.pos_ned = Vector3(0, 0, -1000);
    const auto pos_before = p.pos_ned;
    p.step(/*dt=*/0.1, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_EQ(p.pos_ned, pos_before);
}

TEST(PayloadTrajectory, StepVacuumGravityOnly) {
    // Spawn at 10 km altitude with zero velocity. Free-fall in vacuum is a
    // quadratic in time, so classical RK4 is EXACT for any dt:
    //   after 1 s, vel.z = g*1 = 9.80665, pos.z displacement = 0.5*g*1² = 4.903.
    // (The previous Euler integrator reported 9.80665 m of drop — 2x the true
    //  value — which is exactly the inaccuracy Zarchan Ch.1 warns about.)
    auto p = PayloadTrajectory::spawn(
        "test", Vector3(0, 0, -10000.0), Vector3::Zero(),
        Vector3::Zero(), /*mass=*/100.0);
    const Scalar dt = 1.0;
    p.step(dt, /*rho=*/0.0, /*cd_a=*/0.5);  // rho=0 → no drag
    EXPECT_NEAR(p.vel_ned.z(), 9.80665, 1e-6);
    EXPECT_NEAR(p.pos_ned.z(), -10000.0 + 0.5 * 9.80665, 1e-6);
}

TEST(PayloadTrajectory, StepWithDragSlowsHorizontalVelocity) {
    // High-velocity horizontal flight at sea level — drag should decelerate
    // noticeably. Use a realistic sim dt (0.01 s): at dt=1 s the drag ODE is
    // far too stiff for any explicit integrator to resolve meaningfully.
    auto p = PayloadTrajectory::spawn(
        "test", Vector3(0, 0, -100.0), Vector3(1000.0, 0, 0),
        Vector3::Zero(), /*mass=*/100.0);
    const Scalar v_before = p.vel_ned.x();
    p.step(/*dt=*/0.01, /*rho=*/1.225, /*cd_a=*/0.5);
    // Decel ≈ 3062 m/s² at 1000 m/s → ~30 m/s drop in 0.01 s.
    EXPECT_LT(p.vel_ned.x(), v_before);
    EXPECT_GT(p.vel_ned.x(), 0.0);  // one realistic step does not reverse it
}

TEST(PayloadTrajectory, Rk4ConvergesUnderStepHalving) {
    // Zarchan Ch.1 step-size rule: halving dt must change the answer by a
    // shrinking amount. RK4 is 4th-order, so the error vs a fine reference
    // drops ~16x per halving (well below the ~2x of first-order Euler).
    auto integrate = [](double dt) {
        auto p = PayloadTrajectory::spawn(
            "c", Vector3(0, 0, -20000.0), Vector3(600.0, 0.0, -50.0),
            Vector3::Zero(), /*mass=*/80.0);
        const double total = 5.0;
        const int n = static_cast<int>(std::llround(total / dt));
        for (int k = 0; k < n; ++k) p.step(dt, /*rho=*/0.4, /*cd_a=*/0.6);
        return p.pos_ned;
    };
    const Vector3 coarse = integrate(0.04);
    const Vector3 fine = integrate(0.02);
    const Vector3 ref = integrate(0.0025);
    const double e_coarse = (coarse - ref).norm();
    const double e_fine = (fine - ref).norm();
    EXPECT_LT(e_fine, e_coarse);          // converges
    EXPECT_LT(e_fine, 0.2 * e_coarse);    // high-order (not first-order Euler)
}

TEST(PayloadTrajectory, ImpactLatchesWhenAltitudeCrossesZero) {
    // Spawn near ground with downward velocity → should impact in 1
    // step at dt=1s.
    auto p = PayloadTrajectory::spawn(
        "test", Vector3(0, 0, -5.0), Vector3(0, 0, 100.0),
        Vector3::Zero(), /*mass=*/100.0);
    EXPECT_TRUE(p.active);
    p.step(/*dt=*/1.0, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_FALSE(p.active);
    EXPECT_TRUE(p.impacted);
    EXPECT_GE(p.impact_pos_ned.z(), 0.0);
}

TEST(PayloadTrajectory, ImpactDoesNotLatchOnUpwardCrossing) {
    // Defensive: don't latch impact if z=0 but velocity is upward
    // (ascending through launch altitude). The check requires
    // pos.z >= 0 AND vel.z > 0 (i.e. downward in NED).
    auto p = PayloadTrajectory::spawn(
        "test", Vector3(0, 0, 0.0), Vector3(0, 0, -500.0),
        Vector3::Zero(), /*mass=*/100.0);
    p.step(/*dt=*/0.1, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_FALSE(p.impacted);
    EXPECT_TRUE(p.active);
}

// ============================================================================
// compute_mirv_fan_dv — fan deployment pattern
// ============================================================================

TEST(MirvFanDv, ReturnsExpectedCount) {
    const Vector3 bus_vel(1000.0, 0, 0);
    auto dvs = compute_mirv_fan_dv(3, bus_vel, 5.0, M_PI / 18.0);
    ASSERT_EQ(dvs.size(), 3u);
}

TEST(MirvFanDv, MagnitudesMatch) {
    const Vector3 bus_vel(1000.0, 0, 0);
    const Scalar dv_mag = 7.0;
    auto dvs = compute_mirv_fan_dv(5, bus_vel, dv_mag, M_PI / 12.0);
    for (const auto& dv : dvs) {
        EXPECT_NEAR(dv.norm(), dv_mag, 1e-6);
    }
}

TEST(MirvFanDv, FanIsHorizontalGivenHorizontalBusVelocity) {
    // Bus flying east (NED x-axis), fan should spread north-south
    // (NED y-axis) — i.e. ZERO z-component for every payload's dv.
    const Vector3 bus_vel(1000.0, 0, 0);
    auto dvs = compute_mirv_fan_dv(3, bus_vel, 5.0, M_PI / 18.0);
    for (const auto& dv : dvs) {
        EXPECT_NEAR(dv.z(), 0.0, 1e-6);
    }
}

TEST(MirvFanDv, CenterPayloadAlignsWithBusVelocity) {
    // For odd count, the middle payload's dv direction matches the
    // bus velocity direction (theta=0 in the fan).
    const Vector3 bus_vel(0, 1000.0, 0);  // north
    auto dvs = compute_mirv_fan_dv(5, bus_vel, 5.0, M_PI / 6.0);
    const auto& mid = dvs[2];  // index 2 of 5 = center
    // cos(0)*bus_hat + sin(0)*y_hat = bus_hat. Bus is northward,
    // bus_hat = (0,1,0). So middle dv = (0, 5, 0).
    EXPECT_NEAR(mid.y(), 5.0, 1e-6);
    EXPECT_NEAR(mid.x(), 0.0, 1e-6);
    EXPECT_NEAR(mid.z(), 0.0, 1e-6);
}

TEST(MirvFanDv, FanEndpointsSymmetric) {
    // For count=3 with theta in [-half, +half], dv[0] + dv[2] should
    // have y-component zero (symmetric about the bus direction).
    const Vector3 bus_vel(1000.0, 0, 0);  // east
    auto dvs = compute_mirv_fan_dv(3, bus_vel, 5.0, M_PI / 12.0);
    const Scalar sum_y = dvs[0].y() + dvs[2].y();
    EXPECT_NEAR(sum_y, 0.0, 1e-6);
}

TEST(MirvFanDv, EmptyOnZeroCount) {
    auto dvs = compute_mirv_fan_dv(0, Vector3(1000, 0, 0), 5.0, M_PI / 12.0);
    EXPECT_TRUE(dvs.empty());
}

}  // namespace
