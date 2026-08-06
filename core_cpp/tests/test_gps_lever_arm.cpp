/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/tests/test_gps_lever_arm.cpp — J-R-SENSOR-2.
//
// CATEGORY: design_only (test fixture)
//
// Coverage:
//   1. Default lever_arm == 0 → output bit-identical to the legacy
//      4-arg `sample()` overload (Rule #20 parity guard).
//   2. Stationary rocket with antenna 1 m forward (+x body) and 10 rad/s
//      yaw (+z body) → the cross-product ω × r yields a 10 m/s velocity
//      along +y body (Stengel §11 "Sensor lever arm"). With identity
//      attitude, that body-y maps to NED-east.
//   3. Position offset under identity attitude = the body-frame lever
//      arm itself.
//   4. Rule #12 NaN-safe: a degenerate (zero-norm) quaternion is
//      treated as identity — the model does NOT emit NaN.
//   5. RNG draw count unchanged regardless of lever-arm state
//      (lever-arm correction is deterministic, not stochastic).
//
// References:
//   - Stengel, R.F., "Flight Dynamics", Princeton, 2004,
//     §11 (Sensor Modeling, Lever-Arm Offset Correction).
//
// @req SR-SIM-SENSOR-GPS-001

#include <gtest/gtest.h>

#include <cmath>
#include <random>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/gps_model.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::IdentityQuat;
namespace sm = jihad::sim::sensor_models;

TEST(GpsLeverArm, DefaultZeroLeverArmIsBitExactWithLegacyOverload) {
    // Two parallel models with the same RNG seed: one calls the
    // legacy 4-arg `sample()`, the other calls the new 6-arg
    // overload with non-default attitude + omega. Because the lever
    // arm is zero, both `pos_off` and `vel_off` are identically
    // zero and the RNG draws are byte-for-byte identical — so the
    // outputs must match to the last bit.
    std::mt19937_64 rng_a(2026);
    std::mt19937_64 rng_b(2026);

    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 1.0;
    cfg.sig_vel_noise = 0.1;
    // cfg.lever_arm_body_m defaults to Vector3::Zero()

    sm::GpsModel m_a(cfg);
    sm::GpsModel m_b(cfg);

    const Vector3 pos_truth(100.0, -200.0, -50.0);
    const Vector3 vel_truth(15.0, 5.0, -3.0);
    const Vector4 quat_nontrivial(0.7071068, 0.0, 0.7071068, 0.0);  // 90° y-rotation
    const Vector3 omega_nontrivial(0.1, -0.2, 0.5);

    auto s_legacy = m_a.sample(0.0, pos_truth, vel_truth, rng_a);
    auto s_new    = m_b.sample(0.0, pos_truth, vel_truth,
                               quat_nontrivial, omega_nontrivial, rng_b);

    EXPECT_DOUBLE_EQ(s_legacy.pos(0), s_new.pos(0));
    EXPECT_DOUBLE_EQ(s_legacy.pos(1), s_new.pos(1));
    EXPECT_DOUBLE_EQ(s_legacy.pos(2), s_new.pos(2));
    EXPECT_DOUBLE_EQ(s_legacy.vel(0), s_new.vel(0));
    EXPECT_DOUBLE_EQ(s_legacy.vel(1), s_new.vel(1));
    EXPECT_DOUBLE_EQ(s_legacy.vel(2), s_new.vel(2));
}

TEST(GpsLeverArm, StationaryRocketYawRateProducesLateralVelocity) {
    // Stengel §11 — antenna 1 m FORWARD (+x body), 10 rad/s YAW
    // (+z body). The body-frame velocity offset is
    //   v_arm_body = ω_body × r_arm = (0, 0, 10) × (1, 0, 0) = (0, 10, 0)
    // i.e. 10 m/s along +y body. With identity attitude (body == NED),
    // this appears as +10 m/s in NED-east — a stationary rocket
    // observed by GPS as moving sideways at 10 m/s. That's exactly the
    // signature an INS+GPS integrator must compensate for.
    //
    // Noise is disabled so the test asserts the deterministic
    // contribution exactly.
    std::mt19937_64 rng(42);
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;  // disable noise
    cfg.sig_vel_noise = 0.0;
    cfg.lever_arm_body_m = Vector3(1.0, 0.0, 0.0);  // 1 m forward

    sm::GpsModel m(cfg);

    const Vector3 pos_truth = Vector3::Zero();
    const Vector3 vel_truth = Vector3::Zero();
    const Vector4 quat_identity = IdentityQuat();
    const Vector3 omega_yaw(0.0, 0.0, 10.0);  // 10 rad/s yaw

    auto s = m.sample(0.0, pos_truth, vel_truth,
                      quat_identity, omega_yaw, rng);

    // Position: antenna is at +1 m forward → NED reads +1 m north
    // (identity attitude, body-x → NED-north).
    EXPECT_NEAR(s.pos(0), 1.0, 1e-12);
    EXPECT_NEAR(s.pos(1), 0.0, 1e-12);
    EXPECT_NEAR(s.pos(2), 0.0, 1e-12);

    // Velocity: cross product (0,0,10) × (1,0,0) = (0, 10, 0)
    // → +10 m/s east.
    EXPECT_NEAR(s.vel(0), 0.0, 1e-12);
    EXPECT_NEAR(s.vel(1), 10.0, 1e-12);
    EXPECT_NEAR(s.vel(2), 0.0, 1e-12);
}

TEST(GpsLeverArm, NonTrivialAttitudeRotatesArmIntoNed) {
    // 180° yaw quaternion (rotation about body-z = NED-down for
    // a level vehicle). body-x → -NED-north. So an antenna at
    // (+1, 0, 0) in body reads (-1, 0, 0) in NED.
    std::mt19937_64 rng(11);
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.lever_arm_body_m = Vector3(1.0, 0.0, 0.0);

    sm::GpsModel m(cfg);

    // q_180_yaw = (cos(π/2), 0, 0, sin(π/2)) = (0, 0, 0, 1)
    const Vector4 q_180_yaw(0.0, 0.0, 0.0, 1.0);
    const Vector3 omega_zero = Vector3::Zero();

    auto s = m.sample(0.0, Vector3::Zero(), Vector3::Zero(),
                      q_180_yaw, omega_zero, rng);

    EXPECT_NEAR(s.pos(0), -1.0, 1e-12);
    EXPECT_NEAR(s.pos(1),  0.0, 1e-12);
    EXPECT_NEAR(s.pos(2),  0.0, 1e-12);
    // No omega → no velocity contribution.
    EXPECT_NEAR(s.vel(0), 0.0, 1e-12);
    EXPECT_NEAR(s.vel(1), 0.0, 1e-12);
    EXPECT_NEAR(s.vel(2), 0.0, 1e-12);
}

TEST(GpsLeverArm, DegenerateQuaternionDoesNotPoisonOutput) {
    // Rule #12 NaN-safe: a zero-norm quaternion is degenerate (cannot
    // build a rotation). The model treats it as identity — the
    // output position equals truth + body-frame arm UNROTATED + noise.
    // No NaN must escape.
    std::mt19937_64 rng(7);
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.lever_arm_body_m = Vector3(1.0, 2.0, 3.0);

    sm::GpsModel m(cfg);

    const Vector4 q_zero = Vector4::Zero();          // degenerate
    auto s = m.sample(0.0, Vector3::Zero(), Vector3::Zero(),
                      q_zero, Vector3::Zero(), rng);

    // Fallback rotation = identity → pos == lever_arm directly.
    EXPECT_NEAR(s.pos(0), 1.0, 1e-12);
    EXPECT_NEAR(s.pos(1), 2.0, 1e-12);
    EXPECT_NEAR(s.pos(2), 3.0, 1e-12);
    EXPECT_TRUE(std::isfinite(s.pos(0)));
    EXPECT_TRUE(std::isfinite(s.pos(1)));
    EXPECT_TRUE(std::isfinite(s.pos(2)));
    EXPECT_TRUE(std::isfinite(s.vel(0)));
    EXPECT_TRUE(std::isfinite(s.vel(1)));
    EXPECT_TRUE(std::isfinite(s.vel(2)));
}

TEST(GpsLeverArm, RngDrawCountIndependentOfLeverArm) {
    // The lever-arm correction is purely deterministic (rotation +
    // cross-product on caller-supplied state). It must NOT consume
    // any extra RNG calls — otherwise enabling the feature would
    // break seed-pinned Monte-Carlo trials that locked the per-
    // sample noise sequence.
    std::mt19937_64 rng_off(99);
    std::mt19937_64 rng_on(99);

    sm::GpsConfig cfg_off;
    cfg_off.sig_pos_noise = 1.0;
    cfg_off.sig_vel_noise = 0.1;
    // lever_arm defaults to zero

    sm::GpsConfig cfg_on = cfg_off;
    cfg_on.lever_arm_body_m = Vector3(0.5, -0.3, 0.1);

    sm::GpsModel m_off(cfg_off);
    sm::GpsModel m_on(cfg_on);

    const Vector3 pos_truth(1.0, 2.0, 3.0);
    const Vector3 vel_truth(0.1, 0.2, 0.3);
    const Vector4 quat = IdentityQuat();
    const Vector3 omega(0.05, -0.07, 0.02);

    (void)m_off.sample(0.0, pos_truth, vel_truth, quat, omega, rng_off);
    (void)m_on .sample(0.0, pos_truth, vel_truth, quat, omega, rng_on);

    // Both RNGs must have advanced by exactly 6 (pos.x/y/z + vel.x/y/z).
    EXPECT_EQ(rng_off(), rng_on());
}
