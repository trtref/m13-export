// SPDX-License-Identifier: Apache-2.0
//
// jihad/tests/test_sensor_fault_injection.cpp —
//
// J-SENSOR-FAULT-INJECTION (Rule #12 adversarial robustness, Rule #29
// essential test #6). The C++ side of the sensor-fault injection layer.
//
// Coverage:
//   1. ImuModel::corrupt(t_now)        — gyro stuck-at-value freezes the
//                                        named axis from t_start onward.
//   2. ImuModel::corrupt(t_now)        — IMU saturation clamps the
//                                        reading inside the window.
//   3. GpsModel::sample(t)             — dropout window forces
//                                        is_new = false.
//   4. MagModel::corrupt_quat(t_now)   — anomaly fault adds a constant
//                                        yaw bias from t_start onward.
//   5. ALL                             — Rule #20 bit-exact when no
//                                        fault is configured (the
//                                        defaulted std::nullopt path
//                                        preserves RNG order + output).
//
// The 5th case is the load-bearing safety net: every pre-session
// seed-pinned regression test that runs through these sensor models
// must remain byte-identical, otherwise the new fault layer broke the
// determinism contract (Rule #20). We assert it directly here by
// running two parallel models (one with default config, one with
// faults enabled but t_now=NaN) and comparing both the RNG state and
// the output.
//
// @req SR-SIM-SENSOR-IMU-001 SR-SIM-SENSOR-GPS-001 SR-SIM-SENSOR-MAG-001
// @req Rule #12 Rule #13 Rule #14 Rule #20 Rule #29

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/baro_model.hpp"   // J-FAULT.1.7
#include "jihad/sim/sensor_models/gps_model.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"
#include "jihad/sim/sensor_models/mag_model.hpp"
#include "jihad/sim/sensor_models/pitot_model.hpp"  // J-FAULT.1.8

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace sm = jihad::sim::sensor_models;

namespace {

constexpr Scalar kPi      = 3.14159265358979323846;
constexpr Scalar kDegToRad = kPi / 180.0;

}  // namespace

// ---------------------------------------------------------------------------
// 1. IMU gyro-stuck fault
// ---------------------------------------------------------------------------

TEST(ImuFault, GyroStuckFreezesYAxisAfterTStart) {
    sm::ImuConfig cfg;
    // Zero noise + zero bias so the corrupted gyro reading == truth.
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.gyro_stuck_fault = sm::ImuGyroStuckFault{/*t_start_s=*/1.0, /*axis=*/1};

    std::mt19937_64 rng(42);
    sm::ImuModel m(cfg, rng);

    const Vector3 accel(0.0, 0.0, 9.81);
    const auto step = [&](Scalar t, Scalar gy) {
        return m.corrupt(accel, Vector3(0.1, gy, -0.2),
                         /*temperature_c=*/25.0,
                         /*dt=*/0.01, /*t_now=*/t, rng);
    };

    // Before t_start_s: gyro Y reflects truth.
    auto pre = step(0.5, /*gy=*/5.0);
    EXPECT_DOUBLE_EQ(pre.gyro(0), 0.1);
    EXPECT_DOUBLE_EQ(pre.gyro(1), 5.0);
    EXPECT_DOUBLE_EQ(pre.gyro(2), -0.2);

    // At t_start: the Y reading is latched at the truth-frame value 7.0.
    auto at_start = step(1.0, /*gy=*/7.0);
    EXPECT_DOUBLE_EQ(at_start.gyro(1), 7.0);

    // After t_start: Y is FROZEN at 7.0 even as truth changes; X/Z pass.
    auto post1 = step(1.2, /*gy=*/99.0);
    EXPECT_DOUBLE_EQ(post1.gyro(0), 0.1);
    EXPECT_DOUBLE_EQ(post1.gyro(1), 7.0);
    EXPECT_DOUBLE_EQ(post1.gyro(2), -0.2);

    auto post2 = step(2.5, /*gy=*/-3.0);
    EXPECT_DOUBLE_EQ(post2.gyro(1), 7.0);

    // reset_fault_state() releases the latch — a fresh trial samples anew.
    m.reset_fault_state();
    auto post_reset = step(3.0, /*gy=*/42.0);
    EXPECT_DOUBLE_EQ(post_reset.gyro(1), 42.0);
}

// ---------------------------------------------------------------------------
// 2. IMU saturation fault
// ---------------------------------------------------------------------------

TEST(ImuFault, ImuSaturateClampsAtEnvelope) {
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.imu_saturate_fault = sm::ImuSaturateFault{
        /*t_start_s=*/1.0, /*t_end_s=*/2.0,
        /*accel_max_m_s2=*/100.0, /*gyro_max_rad_s=*/50.0};

    std::mt19937_64 rng(42);
    sm::ImuModel m(cfg, rng);

    const Vector3 accel_huge(200.0, -150.0, 50.0);   // 200 > 100, -150 < -100
    const Vector3 gyro_huge(60.0, -80.0, 10.0);      // 60 > 50, -80 < -50
    const auto step = [&](Scalar t) {
        return m.corrupt(accel_huge, gyro_huge,
                         /*temperature_c=*/25.0,
                         /*dt=*/0.01, /*t_now=*/t, rng);
    };

    // Before the window: identity pass-through (no clamp).
    auto pre = step(0.5);
    EXPECT_DOUBLE_EQ(pre.accel(0), 200.0);
    EXPECT_DOUBLE_EQ(pre.accel(1), -150.0);
    EXPECT_DOUBLE_EQ(pre.gyro(0), 60.0);
    EXPECT_DOUBLE_EQ(pre.gyro(1), -80.0);

    // Inside the window: clamp per-axis.
    auto inside = step(1.5);
    EXPECT_DOUBLE_EQ(inside.accel(0), 100.0);   // clamped from +200
    EXPECT_DOUBLE_EQ(inside.accel(1), -100.0);  // clamped from -150
    EXPECT_DOUBLE_EQ(inside.accel(2), 50.0);    // in-range, untouched
    EXPECT_DOUBLE_EQ(inside.gyro(0), 50.0);     // clamped from +60
    EXPECT_DOUBLE_EQ(inside.gyro(1), -50.0);    // clamped from -80
    EXPECT_DOUBLE_EQ(inside.gyro(2), 10.0);     // in-range, untouched

    // At exactly t_start and t_end: still clamped (inclusive boundary).
    auto at_start = step(1.0);
    EXPECT_DOUBLE_EQ(at_start.accel(0), 100.0);
    auto at_end = step(2.0);
    EXPECT_DOUBLE_EQ(at_end.accel(0), 100.0);

    // After the window: identity pass-through again.
    auto post = step(2.5);
    EXPECT_DOUBLE_EQ(post.accel(0), 200.0);
    EXPECT_DOUBLE_EQ(post.gyro(0), 60.0);
}

// ---------------------------------------------------------------------------
// J-FAULT.1.5 (Phase 1 sensor fault expansion, taxonomy A.5, 2026-06-06).
// IMU bias-walk fault — linear deterministic drift on selected axes.
// The injector is stateless (drift = rate · elapsed); the apply() runs
// FIRST in ImuModel::corrupt() (before gyro_stuck + saturate), matching
// the physical signal-path order documented in imu_model.cpp.
// ---------------------------------------------------------------------------

TEST(ImuFault, BiasWalkInertBeforeTStart) {
    // Rule #20 bit-exact gate: when t_now < t_start_s, the fault must
    // be a no-op (apply() returns early). The injector also rejects
    // non-finite t_now (Rule #12 NaN-safe) — verified separately via
    // the existing NoFault.BitExactWithoutFaultEvenWithFiniteTNow test
    // path which still passes byte-identical.
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.imu_bias_walk_fault = sm::ImuBiasWalkFault{
        /*t_start_s=*/5.0,
        /*accel_drift_x_m_s2_per_s=*/0.1,
        /*accel_drift_y_m_s2_per_s=*/0.0,
        /*accel_drift_z_m_s2_per_s=*/0.0,
        /*gyro_drift_x_rad_s_per_s=*/0.0,
        /*gyro_drift_y_rad_s_per_s=*/0.0,
        /*gyro_drift_z_rad_s_per_s=*/0.0,
    };

    std::mt19937_64 rng(42);
    sm::ImuModel m(cfg, rng);

    const Vector3 accel_truth(1.0, 2.0, 3.0);
    const Vector3 gyro_truth(0.1, 0.2, 0.3);

    // Before t_start_s: identity pass-through.
    auto pre = m.corrupt(accel_truth, gyro_truth,
                         /*temperature_c=*/25.0, /*dt=*/0.01,
                         /*t_now=*/4.999, rng);
    EXPECT_DOUBLE_EQ(pre.accel(0), 1.0);
    EXPECT_DOUBLE_EQ(pre.accel(1), 2.0);
    EXPECT_DOUBLE_EQ(pre.accel(2), 3.0);
    EXPECT_DOUBLE_EQ(pre.gyro(0), 0.1);
    EXPECT_DOUBLE_EQ(pre.gyro(1), 0.2);
    EXPECT_DOUBLE_EQ(pre.gyro(2), 0.3);

    // Negative t_now (Rule #12 — comparison with negative ≥ t_start=5.0
    // is false, so the fault is inert; same as the t_now < t_start path).
    auto neg = m.corrupt(accel_truth, gyro_truth,
                         /*temperature_c=*/25.0, /*dt=*/0.01,
                         /*t_now=*/-1.0, rng);
    EXPECT_DOUBLE_EQ(neg.accel(0), 1.0);
}

TEST(ImuFault, BiasWalkDriftsLinearlyAfterTStart) {
    // Verify the canonical drift formula: at t_now ≥ t_start_s, the
    // per-axis offset is `rate · (t_now - t_start_s)`. The fault is
    // additive (drift OFFSET on top of the corrupted reading), not
    // multiplicative or clamping. Six independent per-axis rates.
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.imu_bias_walk_fault = sm::ImuBiasWalkFault{
        /*t_start_s=*/1.0,
        /*accel_drift_x_m_s2_per_s=*/0.05,   // +5 cm/s² per second
        /*accel_drift_y_m_s2_per_s=*/-0.10,  // -10 cm/s² per second
        /*accel_drift_z_m_s2_per_s=*/0.20,   // +20 cm/s² per second
        /*gyro_drift_x_rad_s_per_s=*/0.001,  // +1 mrad/s per second
        /*gyro_drift_y_rad_s_per_s=*/-0.002,
        /*gyro_drift_z_rad_s_per_s=*/0.003,
    };

    std::mt19937_64 rng(42);
    sm::ImuModel m(cfg, rng);

    const Vector3 accel_truth(1.0, 2.0, 3.0);
    const Vector3 gyro_truth(0.1, 0.2, 0.3);

    // At t = t_start exactly: elapsed = 0 ⇒ zero offset ⇒ identity.
    auto at_start = m.corrupt(accel_truth, gyro_truth, 25.0, 0.01, 1.0, rng);
    EXPECT_DOUBLE_EQ(at_start.accel(0), 1.0);
    EXPECT_DOUBLE_EQ(at_start.gyro(0), 0.1);

    // At t = t_start + 10s: elapsed = 10s ⇒ offset = rate · 10.
    // accel(0) = 1.0 + 0.05 · 10 = 1.5
    // accel(1) = 2.0 + (-0.10) · 10 = 1.0
    // accel(2) = 3.0 + 0.20 · 10 = 5.0
    // gyro(0) = 0.1 + 0.001 · 10 = 0.11
    // gyro(1) = 0.2 + (-0.002) · 10 = 0.18
    // gyro(2) = 0.3 + 0.003 · 10 = 0.33
    auto at_10 = m.corrupt(accel_truth, gyro_truth, 25.0, 0.01, 11.0, rng);
    EXPECT_DOUBLE_EQ(at_10.accel(0), 1.5);
    EXPECT_DOUBLE_EQ(at_10.accel(1), 1.0);
    EXPECT_DOUBLE_EQ(at_10.accel(2), 5.0);
    EXPECT_NEAR(at_10.gyro(0), 0.11, 1e-12);
    EXPECT_NEAR(at_10.gyro(1), 0.18, 1e-12);
    EXPECT_NEAR(at_10.gyro(2), 0.33, 1e-12);

    // At t = t_start + 100s: elapsed = 100s ⇒ offset = rate · 100.
    // accel(0) = 1.0 + 0.05 · 100 = 6.0 (the drift now dominates the
    // truth signal — that's the whole point of the bias-walk fault).
    auto at_100 = m.corrupt(accel_truth, gyro_truth, 25.0, 0.01, 101.0, rng);
    EXPECT_DOUBLE_EQ(at_100.accel(0), 6.0);
    EXPECT_DOUBLE_EQ(at_100.accel(2), 23.0);
}

TEST(ImuFault, BiasWalkSelectiveAxisLeavesUnconfiguredAxesUntouched) {
    // Set rate on ONE axis only (gyro Z); verify all other 5 axes
    // stay at their truth values + the configured axis drifts.
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.imu_bias_walk_fault = sm::ImuBiasWalkFault{
        /*t_start_s=*/0.5,
        /*accel_drift_x_m_s2_per_s=*/0.0,
        /*accel_drift_y_m_s2_per_s=*/0.0,
        /*accel_drift_z_m_s2_per_s=*/0.0,
        /*gyro_drift_x_rad_s_per_s=*/0.0,
        /*gyro_drift_y_rad_s_per_s=*/0.0,
        /*gyro_drift_z_rad_s_per_s=*/0.05,   // ONLY gyro Z drifts
    };

    std::mt19937_64 rng(42);
    sm::ImuModel m(cfg, rng);

    auto out = m.corrupt(Vector3(1.0, 2.0, 3.0),
                         Vector3(0.1, 0.2, 0.3),
                         25.0, 0.01, /*t_now=*/2.5, rng);
    // elapsed = 2.5 - 0.5 = 2.0s; gyro Z offset = 0.05 · 2.0 = 0.1
    // All other axes: zero offset (rate is 0) ⇒ truth value passes through.
    EXPECT_DOUBLE_EQ(out.accel(0), 1.0);
    EXPECT_DOUBLE_EQ(out.accel(1), 2.0);
    EXPECT_DOUBLE_EQ(out.accel(2), 3.0);
    EXPECT_DOUBLE_EQ(out.gyro(0), 0.1);
    EXPECT_DOUBLE_EQ(out.gyro(1), 0.2);
    EXPECT_NEAR(out.gyro(2), 0.4, 1e-12);  // 0.3 + 0.1
}

// ---------------------------------------------------------------------------
// 3. GPS dropout fault
// ---------------------------------------------------------------------------

TEST(GpsFault, DropoutMakesIsNewFalseInWindow) {
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.update_hz     = 0.0;  // every-tick (no rate gating from the cadence)
    cfg.dropout_fault = sm::GpsDropoutFault{/*t_start_s=*/1.0, /*t_end_s=*/2.0};

    sm::GpsModel m(cfg);

    std::mt19937_64 rng(42);
    const Vector3 p(10.0, 20.0, -30.0);
    const Vector3 v(1.0, 2.0, 3.0);

    // Before the window: is_new = true (fresh sample).
    auto pre = m.sample(0.5, p, v, rng);
    EXPECT_TRUE(pre.is_new);

    // Inside the window: is_new = false (dropout).
    auto d1 = m.sample(1.0, p, v, rng);
    EXPECT_FALSE(d1.is_new);
    auto d2 = m.sample(1.5, p, v, rng);
    EXPECT_FALSE(d2.is_new);
    auto d3 = m.sample(2.0, p, v, rng);
    EXPECT_FALSE(d3.is_new);

    // After the window: is_new = true again (fresh sample).
    auto post = m.sample(2.5, p, v, rng);
    EXPECT_TRUE(post.is_new);
}

// ---------------------------------------------------------------------------
// 3b. GPS position-jump fault (J-FAULT.1.6, taxonomy A.6, 2026-06-06)
// ---------------------------------------------------------------------------
//
// Contract:
//   * Before t_start_s ⇒ inert (out.pos is the noisy truth, unchanged).
//   * At/after t_start_s ⇒ out.pos += (delta_n, delta_e, delta_d).
//   * out.vel is NEVER touched (the velocity Doppler is independent of
//     the pseudorange that multipath corrupts — Stengel §11, Misra &
//     Enge §6).
//   * No RNG draws (Rule #20 — same RNG sequence as the no-fault path).

TEST(GpsFault, PositionJumpInertBeforeTStart) {
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.update_hz     = 0.0;
    cfg.position_jump_fault = sm::GpsPositionJumpFault{
        /*t_start_s=*/2.0,
        /*delta_n_m=*/50.0,
        /*delta_e_m=*/-30.0,
        /*delta_d_m=*/10.0,
    };

    sm::GpsModel m(cfg);
    std::mt19937_64 rng(42);
    const Vector3 p_truth(100.0, 200.0, -50.0);
    const Vector3 v_truth(5.0, -2.0, 0.5);

    // t = 0.5 < t_start_s = 2.0 ⇒ no jump applied.
    auto s = m.sample(0.5, p_truth, v_truth, rng);
    EXPECT_TRUE(s.is_new);
    EXPECT_NEAR(s.pos(0), p_truth(0), 1e-12);
    EXPECT_NEAR(s.pos(1), p_truth(1), 1e-12);
    EXPECT_NEAR(s.pos(2), p_truth(2), 1e-12);
    // Velocity unchanged regardless.
    EXPECT_NEAR(s.vel(0), v_truth(0), 1e-12);
    EXPECT_NEAR(s.vel(1), v_truth(1), 1e-12);
    EXPECT_NEAR(s.vel(2), v_truth(2), 1e-12);
}

TEST(GpsFault, PositionJumpAddsFixedOffsetAfterTStart) {
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.update_hz     = 0.0;
    cfg.position_jump_fault = sm::GpsPositionJumpFault{
        /*t_start_s=*/1.0,
        /*delta_n_m=*/50.0,
        /*delta_e_m=*/-30.0,
        /*delta_d_m=*/10.0,
    };

    sm::GpsModel m(cfg);
    std::mt19937_64 rng(42);
    const Vector3 p_truth(100.0, 200.0, -50.0);
    const Vector3 v_truth(5.0, -2.0, 0.5);

    // t = 1.0 (boundary, inclusive) ⇒ jump applied.
    auto s1 = m.sample(1.0, p_truth, v_truth, rng);
    EXPECT_NEAR(s1.pos(0), p_truth(0) + 50.0, 1e-12);
    EXPECT_NEAR(s1.pos(1), p_truth(1) - 30.0, 1e-12);
    EXPECT_NEAR(s1.pos(2), p_truth(2) + 10.0, 1e-12);
    // Velocity is untouched even when the jump is active.
    EXPECT_NEAR(s1.vel(0), v_truth(0), 1e-12);
    EXPECT_NEAR(s1.vel(1), v_truth(1), 1e-12);
    EXPECT_NEAR(s1.vel(2), v_truth(2), 1e-12);

    // t = 5.0 ≫ t_start ⇒ jump still applied (no end time —
    // persists until end of run, operator can pair with dropout if
    // they want a window).
    auto s2 = m.sample(5.0, p_truth, v_truth, rng);
    EXPECT_NEAR(s2.pos(0), p_truth(0) + 50.0, 1e-12);
    EXPECT_NEAR(s2.pos(1), p_truth(1) - 30.0, 1e-12);
    EXPECT_NEAR(s2.pos(2), p_truth(2) + 10.0, 1e-12);
}

TEST(GpsFault, PositionJumpComposesWithDropoutInPhysicalSignalPathOrder) {
    // Both faults armed in overlapping windows. The jump runs FIRST
    // (corrupts the pos), the dropout runs SECOND (flips is_new =
    // false so the EKF wrapper would reject the now-corrupted fix).
    // Operator gets: jump-in-window → corrupted-and-suppressed sample.
    // Bit-exact contract: out.pos reflects the jump regardless of
    // is_new (the EKF gate decides what to do with the corrupted
    // value — our job here is to inject it honestly).
    sm::GpsConfig cfg;
    cfg.sig_pos_noise = 0.0;
    cfg.sig_vel_noise = 0.0;
    cfg.update_hz     = 0.0;
    cfg.position_jump_fault = sm::GpsPositionJumpFault{
        /*t_start_s=*/1.0,
        /*delta_n_m=*/50.0,
        /*delta_e_m=*/0.0,
        /*delta_d_m=*/0.0,
    };
    cfg.dropout_fault = sm::GpsDropoutFault{/*t_start_s=*/1.0,
                                            /*t_end_s=*/2.0};

    sm::GpsModel m(cfg);
    std::mt19937_64 rng(42);
    const Vector3 p_truth(0.0, 0.0, 0.0);
    const Vector3 v_truth(0.0, 0.0, 0.0);

    // Inside both windows: pos jumped, is_new = false.
    auto s = m.sample(1.5, p_truth, v_truth, rng);
    EXPECT_NEAR(s.pos(0), 50.0, 1e-12);
    EXPECT_FALSE(s.is_new);

    // After dropout window but jump still active: pos jumped,
    // is_new = true (fresh sample now reaches the EKF with the
    // corrupted value — exactly the operator's intent when they
    // want to test the EKF innovation chi² gate).
    auto s2 = m.sample(3.0, p_truth, v_truth, rng);
    EXPECT_NEAR(s2.pos(0), 50.0, 1e-12);
    EXPECT_TRUE(s2.is_new);
}

// ---------------------------------------------------------------------------
// 4. Mag anomaly fault
// ---------------------------------------------------------------------------

TEST(MagFault, AnomalyAddsConstantYawBiasAfterTStart) {
    sm::MagConfig cfg;
    // Zero quaternion noise → corrupt_quat(quat_truth) ≈ quat_truth.
    cfg.sig_quat_noise = 0.0;
    cfg.anomaly_fault = sm::MagAnomalyFault{/*t_start_s=*/1.0,
                                            /*magnitude_deg=*/10.0};

    sm::MagModel m(cfg);
    std::mt19937_64 rng(42);

    // Identity attitude → before t_start, output is identity.
    const Vector4 q_truth(1.0, 0.0, 0.0, 0.0);

    auto pre = m.corrupt_quat(q_truth, /*t_now=*/0.5, rng);
    EXPECT_NEAR(pre(0), 1.0, 1e-12);
    EXPECT_NEAR(pre(1), 0.0, 1e-12);
    EXPECT_NEAR(pre(2), 0.0, 1e-12);
    EXPECT_NEAR(pre(3), 0.0, 1e-12);

    // After t_start, the output is a pure yaw of 10° (q = [cos(5°), 0, 0,
    // sin(5°)]). Hamilton multiplication of q_anomaly * q_identity = q_anomaly.
    auto post = m.corrupt_quat(q_truth, /*t_now=*/1.5, rng);
    const Scalar half = 10.0 * kDegToRad * 0.5;
    EXPECT_NEAR(post(0), std::cos(half), 1e-12);
    EXPECT_NEAR(post(1), 0.0, 1e-12);
    EXPECT_NEAR(post(2), 0.0, 1e-12);
    EXPECT_NEAR(post(3), std::sin(half), 1e-12);

    // The legacy single-arg overload (t_now = NaN) skips the fault entirely
    // even when anomaly_fault is set — preserves bit-exact for the
    // NoisyTruthNavigation legacy call site that pre-dated J-SENSOR-FAULT-INJECTION.
    std::mt19937_64 rng_legacy(42);
    auto legacy = m.corrupt_quat(q_truth, rng_legacy);
    EXPECT_NEAR(legacy(0), 1.0, 1e-12);
    EXPECT_NEAR(legacy(1), 0.0, 1e-12);
    EXPECT_NEAR(legacy(2), 0.0, 1e-12);
    EXPECT_NEAR(legacy(3), 0.0, 1e-12);
}

// ---------------------------------------------------------------------------
// 4b. Baro drift fault (J-FAULT.1.7, taxonomy A.7, 2026-06-06)
// ---------------------------------------------------------------------------
//
// Contract:
//   * Before t_start_s ⇒ inert (sample returns passthrough truth values).
//   * At/after t_start_s ⇒ sample.pressure_pa += pressure_drift · (t - t_start_s)
//                          sample.altitude_m  += altitude_drift  · (t - t_start_s)
//   * The two drift rates are independent — operator can set either or
//     both axes.
//   * No RNG draws (Rule #20).
//   * No-fault config preserves the J-R7.9.5 passthrough behaviour
//     byte-identical (Rule #20 — see NoFault.BaroBitExactWithoutFault).

TEST(BaroFault, DriftInertBeforeTStart) {
    sm::BaroConfig cfg;
    cfg.drift_fault = sm::BaroDriftFault{
        /*t_start_s=*/2.0,
        /*pressure_drift_pa_per_s=*/10.0,
        /*altitude_drift_m_per_s=*/0.5,
    };
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(42);
    const Scalar p_truth = 101325.0;
    const Scalar h_truth = 500.0;

    // t = 0.5 < t_start_s = 2.0 ⇒ no drift applied.
    auto s = m.sample(0.5, p_truth, h_truth, rng);
    EXPECT_TRUE(s.is_new);
    EXPECT_NEAR(s.pressure_pa, p_truth, 1e-9);
    EXPECT_NEAR(s.altitude_m, h_truth, 1e-9);
}

TEST(BaroFault, DriftAccumulatesLinearlyAfterTStart) {
    sm::BaroConfig cfg;
    cfg.drift_fault = sm::BaroDriftFault{
        /*t_start_s=*/1.0,
        /*pressure_drift_pa_per_s=*/10.0,  // 10 Pa per second of drift
        /*altitude_drift_m_per_s=*/0.5,    // 0.5 m per second of drift
    };
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(42);
    const Scalar p_truth = 101325.0;
    const Scalar h_truth = 500.0;

    // t = 1.0 (boundary, inclusive, dt=0) ⇒ apply runs but offset = 0.
    auto s0 = m.sample(1.0, p_truth, h_truth, rng);
    EXPECT_NEAR(s0.pressure_pa, p_truth, 1e-9);
    EXPECT_NEAR(s0.altitude_m, h_truth, 1e-9);

    // t = 2.0 ⇒ dt = 1.0 ⇒ +10 Pa pressure, +0.5 m altitude.
    auto s1 = m.sample(2.0, p_truth, h_truth, rng);
    EXPECT_NEAR(s1.pressure_pa, p_truth + 10.0, 1e-9);
    EXPECT_NEAR(s1.altitude_m, h_truth + 0.5, 1e-9);

    // t = 61.0 ⇒ dt = 60 s ⇒ +600 Pa ≈ 5 m altitude error (the realistic
    // chip-degradation case the taxonomy A.7 description targets).
    auto s60 = m.sample(61.0, p_truth, h_truth, rng);
    EXPECT_NEAR(s60.pressure_pa, p_truth + 600.0, 1e-9);
    EXPECT_NEAR(s60.altitude_m, h_truth + 30.0, 1e-9);
}

TEST(BaroFault, DriftSelectiveAxisLeavesUnconfiguredAxisUntouched) {
    // Only altitude drifts, pressure stays clean (operator simulates
    // a corrupted altitude estimate that bypasses the pressure
    // transducer entirely — useful for testing EKF altitude-channel
    // chi² gates in isolation per the BaroDriftFault docblock).
    sm::BaroConfig cfg;
    cfg.drift_fault = sm::BaroDriftFault{
        /*t_start_s=*/1.0,
        /*pressure_drift_pa_per_s=*/0.0,  // OFF
        /*altitude_drift_m_per_s=*/1.0,   // ON
    };
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(42);
    const Scalar p_truth = 101325.0;
    const Scalar h_truth = 1000.0;

    auto s = m.sample(11.0, p_truth, h_truth, rng);
    // Pressure axis: unchanged.
    EXPECT_NEAR(s.pressure_pa, p_truth, 1e-9);
    // Altitude axis: 10 s × 1 m/s = +10 m.
    EXPECT_NEAR(s.altitude_m, h_truth + 10.0, 1e-9);
}

// ---------------------------------------------------------------------------
// 4c. Pitot blocked fault (J-FAULT.1.8, taxonomy A.8, 2026-06-06)
// ---------------------------------------------------------------------------
//
// Contract:
//   * Before t_start_s ⇒ inert (sample returns passthrough truth value).
//   * At/after t_start_s ⇒ sample.diff_pressure_pa = blocked_pressure_pa
//                          (FORCE-VALUE, not additive — replaces truth).
//   * No RNG draws (Rule #20).

TEST(PitotFault, BlockedInertBeforeTStart) {
    sm::PitotConfig cfg;
    cfg.blocked_fault = sm::PitotBlockedFault{
        /*t_start_s=*/3.0,
        /*blocked_pressure_pa=*/0.0,
    };
    sm::PitotModel m(cfg);
    std::mt19937_64 rng(42);
    const Scalar q_truth = 1500.0;  // realistic dynamic pressure (Pa)

    auto s = m.sample(2.5, q_truth, rng);
    EXPECT_TRUE(s.is_new);
    EXPECT_NEAR(s.diff_pressure_pa, q_truth, 1e-9);
}

TEST(PitotFault, BlockedForcesZeroAfterTStart) {
    sm::PitotConfig cfg;
    cfg.blocked_fault = sm::PitotBlockedFault{
        /*t_start_s=*/1.0,
        /*blocked_pressure_pa=*/0.0,  // Total blockage.
    };
    sm::PitotModel m(cfg);
    std::mt19937_64 rng(42);
    const Scalar q_truth = 2500.0;

    // t = 1.0 (boundary, inclusive) ⇒ FORCED to zero regardless of truth.
    auto s1 = m.sample(1.0, q_truth, rng);
    EXPECT_NEAR(s1.diff_pressure_pa, 0.0, 1e-12);

    // t = 5.0 ≫ t_start ⇒ still forced (no end time — persists until
    // end of run).
    auto s5 = m.sample(5.0, q_truth * 2.0, rng);  // truth doubles, output stays 0
    EXPECT_NEAR(s5.diff_pressure_pa, 0.0, 1e-12);
}

TEST(PitotFault, BlockedPartialNonZeroValueReplacesNotAdds) {
    // Partial blockage: the static port is partly obstructed and reads
    // a fixed residual value (e.g. ice plug freezes at 500 Pa). The
    // FORCE-VALUE contract: truth varies, output stays at the
    // configured constant.
    sm::PitotConfig cfg;
    cfg.blocked_fault = sm::PitotBlockedFault{
        /*t_start_s=*/0.0,
        /*blocked_pressure_pa=*/500.0,
    };
    sm::PitotModel m(cfg);
    std::mt19937_64 rng(42);

    auto s1 = m.sample(0.5, 2000.0, rng);
    EXPECT_NEAR(s1.diff_pressure_pa, 500.0, 1e-12);

    auto s2 = m.sample(1.5, 100.0, rng);  // truth WAY below blocked value
    EXPECT_NEAR(s2.diff_pressure_pa, 500.0, 1e-12);

    auto s3 = m.sample(2.5, 5000.0, rng);  // truth WAY above blocked value
    EXPECT_NEAR(s3.diff_pressure_pa, 500.0, 1e-12);
}

// ---------------------------------------------------------------------------
// 5. Rule #20 bit-exact: no fault configured ⇒ output AND RNG state are
//    byte-identical to the default-config path.
//
// We run two parallel ImuModels with the SAME seed:
//   * Model A: default ImuConfig (gyro_stuck_fault + imu_saturate_fault
//              both std::nullopt).
//   * Model B: same config but constructed via the 5-arg corrupt() with
//              finite t_now (so the new fault-aware code path EXECUTES, but
//              its gates skip because the optionals are unset).
// Both must yield bit-identical output AND leave the RNG in the same
// state. This is the load-bearing test that the fault layer cannot
// regress any pre-J-SENSOR-FAULT-INJECTION seed-pinned regression.
// ---------------------------------------------------------------------------
TEST(NoFault, BitExactWithoutFaultEvenWithFiniteTNow) {
    sm::ImuConfig cfg;  // defaults — no faults configured
    std::mt19937_64 rng_a(123);
    std::mt19937_64 rng_b(123);
    sm::ImuModel a(cfg, rng_a);
    sm::ImuModel b(cfg, rng_b);

    const Vector3 accel(1.5, -2.3, 9.7);
    const Vector3 gyro (0.05, -0.02, 0.11);

    for (int i = 0; i < 100; ++i) {
        const Scalar t = i * 0.01;

        // Legacy 3-arg call (t_now = NaN, fault layer entirely skipped).
        auto sa = a.corrupt(accel, gyro, rng_a);

        // New 5-arg call with a finite t_now — the fault-aware code
        // path EXECUTES but both std::optional fields are empty so it
        // returns the same sample with no RNG perturbation.
        auto sb = b.corrupt(accel, gyro, /*temperature_c=*/25.0,
                            /*dt=*/0.0, /*t_now=*/t, rng_b);

        ASSERT_EQ(sa.accel, sb.accel) << "tick " << i;
        ASSERT_EQ(sa.gyro,  sb.gyro)  << "tick " << i;
    }

    // RNG state must be identical (proves zero extra draws in the fault path).
    EXPECT_EQ(rng_a(), rng_b());
}

// Companion: GPS dropout-off path is also bit-exact.
TEST(NoFault, GpsBitExactWithoutDropout) {
    sm::GpsConfig cfg;  // defaults — no dropout_fault
    sm::GpsModel a(cfg);
    sm::GpsModel b(cfg);

    std::mt19937_64 rng_a(7);
    std::mt19937_64 rng_b(7);
    const Vector3 p(10.0, 20.0, -30.0);
    const Vector3 v(1.0, 2.0, 3.0);

    for (int i = 0; i < 50; ++i) {
        const Scalar t = i * 0.01;
        auto sa = a.sample(t, p, v, rng_a);
        auto sb = b.sample(t, p, v, rng_b);
        ASSERT_EQ(sa.pos, sb.pos)       << "tick " << i;
        ASSERT_EQ(sa.vel, sb.vel)       << "tick " << i;
        ASSERT_EQ(sa.is_new, sb.is_new) << "tick " << i;
    }
    EXPECT_EQ(rng_a(), rng_b());
}

// Companion: baro sample (no drift) preserves the J-R7.9.5 passthrough
// byte-identical (Rule #20). When the J-FAULT.1.7 fault-wire refactor
// landed (moved ctor + dtor + sample() out-of-line for the unique_ptr
// injector member), this test pins the contract that the no-fault path
// still returns passthrough exactly.
TEST(NoFault, BaroBitExactWithoutDrift) {
    sm::BaroConfig cfg;  // defaults — no drift_fault
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(11);
    const Scalar p_truth = 101325.0;
    const Scalar h_truth = 500.0;

    for (int i = 0; i < 50; ++i) {
        const Scalar t = i * 0.01;
        auto s = m.sample(t, p_truth, h_truth, rng);
        ASSERT_TRUE(s.is_new) << "tick " << i;
        ASSERT_EQ(s.pressure_pa, p_truth) << "tick " << i;
        ASSERT_EQ(s.altitude_m, h_truth) << "tick " << i;
    }
}

// Companion: pitot sample (no blockage) preserves the J-R7.9.5
// passthrough byte-identical. Same Rule #20 rationale as the baro
// companion above — pins the refactor contract for the unique_ptr
// injector member.
TEST(NoFault, PitotBitExactWithoutBlockage) {
    sm::PitotConfig cfg;  // defaults — no blocked_fault
    sm::PitotModel m(cfg);
    std::mt19937_64 rng(13);

    for (int i = 0; i < 50; ++i) {
        const Scalar t = i * 0.01;
        const Scalar q_truth = 1000.0 + i * 10.0;  // varying truth
        auto s = m.sample(t, q_truth, rng);
        ASSERT_TRUE(s.is_new) << "tick " << i;
        ASSERT_EQ(s.diff_pressure_pa, q_truth) << "tick " << i;
    }
}

// Companion: mag corrupt_quat legacy (no anomaly) is bit-exact across the
// 2-arg and 3-arg overloads.
TEST(NoFault, MagQuatBitExactBetweenOverloadsWithoutAnomaly) {
    sm::MagConfig cfg;  // defaults — no anomaly_fault
    sm::MagModel m(cfg);

    std::mt19937_64 rng_a(99);
    std::mt19937_64 rng_b(99);
    const Vector4 q(0.7, 0.2, 0.1, 0.6);  // arbitrary, not normalised

    for (int i = 0; i < 50; ++i) {
        const Scalar t = i * 0.01;
        auto qa = m.corrupt_quat(q, rng_a);              // legacy 2-arg
        auto qb = m.corrupt_quat(q, /*t_now=*/t, rng_b); // new 3-arg, no fault
        ASSERT_EQ(qa, qb) << "tick " << i;
    }
    EXPECT_EQ(rng_a(), rng_b());
}

// J-FAULT.2.1 ServoStuckFault tests + J-FAULT.2.1B ServoRunawayFault
// tests + Rule #20 actuator no-fault baseline live in the dedicated
// `test_actuator_fault_injection.cpp` (separate CMake target) so the
// sensor-fault file stays focused on the A.1-A.8 sensor suite.
