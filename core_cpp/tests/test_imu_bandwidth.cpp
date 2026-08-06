/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/tests/test_imu_bandwidth.cpp — J-R-SENSOR-2.
//
// CATEGORY: design_only (test fixture)
//
// Coverage:
//   1. Default bandwidth_hz = 0 → output bit-exact identical to the
//      pre-J-R-SENSOR-2 path. Rule #20 parity guard.
//   2. dt = 0 → filter SKIPPED even when bandwidth_hz > 0. The 3-/4-arg
//      legacy overloads delegate with dt=0 so existing call sites
//      remain bit-exact regardless of cfg_.bandwidth_hz. Rule #20.
//   3. Rule #12 NaN-safe: dt = NaN or dt < 0 → filter SKIPPED, no
//      state mutation.
//   4. Step input attenuates per the closed-form 1-pole IIR
//      formula (α = dt / (dt + τ); τ = 1 / (2π · f_c); first sample
//      anchors to truth, subsequent samples converge geometrically).
//   5. Steady-state convergence: holding the input constant drives
//      the filter output to the input value (DC gain = 1).
//
// References:
//   - Bachmann, E., "MEMS Sensors: Bandwidth and Anti-Aliasing",
//     Sensors Magazine §3 (one-pole IIR digital filter design).
//   - Oppenheim & Schafer, "Discrete-Time Signal Processing" §6.4
//     (first-order IIR + RC analog equivalent).
//
// @req SR-SIM-SENSOR-IMU-001

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

using jihad::Scalar;
using jihad::Vector3;
namespace sm = jihad::sim::sensor_models;

namespace {
// Build a noise-free, bias-free ImuConfig with the requested bandwidth.
sm::ImuConfig make_clean_cfg(Scalar bandwidth_hz) {
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x  = cfg.sig_gyro_bias_y  = cfg.sig_gyro_bias_z  = 0.0;
    cfg.bandwidth_hz = bandwidth_hz;
    return cfg;
}
}  // namespace

TEST(ImuBandwidth, DefaultBandwidthZeroIsBitExactWithLegacyPath) {
    // bandwidth_hz = 0 (default) means the IIR is skipped entirely
    // regardless of dt. Output must match a parallel model with the
    // legacy 4-arg overload (no dt) byte-for-byte.
    std::mt19937_64 rng_a(2026);
    std::mt19937_64 rng_b(2026);

    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/0.0);
    // Re-enable noise so the comparison exercises the actual pipeline,
    // not just identity arithmetic.
    cfg.sig_accel_noise = 0.05;
    cfg.sig_gyro_noise  = 0.001;

    sm::ImuModel m_a(cfg, rng_a);
    sm::ImuModel m_b(cfg, rng_b);

    const Vector3 a(1.0, 2.0, 3.0);
    const Vector3 g(0.1, -0.2, 0.05);

    // Drive both for 50 ticks at 1 ms dt. Legacy 3-arg vs new 5-arg
    // (with bandwidth=0) must agree to the last bit.
    for (int i = 0; i < 50; ++i) {
        auto s_legacy = m_a.corrupt(a, g, rng_a);
        auto s_new    = m_b.corrupt(a, g, /*temp_c=*/25.0,
                                    /*dt=*/0.001, rng_b);
        EXPECT_DOUBLE_EQ(s_legacy.gyro(0),  s_new.gyro(0))  << "tick " << i;
        EXPECT_DOUBLE_EQ(s_legacy.gyro(1),  s_new.gyro(1));
        EXPECT_DOUBLE_EQ(s_legacy.gyro(2),  s_new.gyro(2));
        EXPECT_DOUBLE_EQ(s_legacy.accel(0), s_new.accel(0));
        EXPECT_DOUBLE_EQ(s_legacy.accel(1), s_new.accel(1));
        EXPECT_DOUBLE_EQ(s_legacy.accel(2), s_new.accel(2));
    }
}

TEST(ImuBandwidth, DtZeroSkipsFilterEvenWhenBandwidthEnabled) {
    // Legacy 3-/4-arg overloads delegate with dt=0. Even when the
    // operator configures a non-zero bandwidth, the absence of a dt
    // hint MUST keep the filter inert (no state mutation, output = raw
    // pipeline). Otherwise existing call sites would silently regress.
    std::mt19937_64 rng_a(11);
    std::mt19937_64 rng_b(11);

    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/100.0);
    sm::ImuModel m_a(cfg, rng_a);
    sm::ImuModel m_b(cfg, rng_b);

    const Vector3 a(5.0, 0.0, 0.0);
    const Vector3 g(0.0, 0.0, 0.0);

    auto s_no_dt = m_a.corrupt(a, g, rng_a);                       // 3-arg
    auto s_zero  = m_b.corrupt(a, g, /*temp_c=*/25.0, 0.0, rng_b); // 5-arg, dt=0

    EXPECT_DOUBLE_EQ(s_no_dt.accel(0), s_zero.accel(0));
    EXPECT_DOUBLE_EQ(s_no_dt.gyro(0),  s_zero.gyro(0));
    // Output = truth (clean cfg) → 5.0
    EXPECT_DOUBLE_EQ(s_zero.accel(0), 5.0);
}

TEST(ImuBandwidth, NanOrNegativeDtIsNaNSafe) {
    // Rule #12: non-finite or non-positive dt must be a no-op (no
    // state mutation, no poisoned outputs).
    std::mt19937_64 rng(7);
    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/100.0);
    sm::ImuModel m(cfg, rng);

    const Vector3 a(2.0, 0.0, 0.0);
    const Vector3 g = Vector3::Zero();

    auto s_nan = m.corrupt(a, g, /*temp_c=*/25.0,
                           std::numeric_limits<Scalar>::quiet_NaN(), rng);
    auto s_neg = m.corrupt(a, g, /*temp_c=*/25.0, -0.01, rng);
    auto s_zero = m.corrupt(a, g, /*temp_c=*/25.0, 0.0, rng);

    EXPECT_DOUBLE_EQ(s_nan.accel(0),  2.0);   // bypass → truth
    EXPECT_DOUBLE_EQ(s_neg.accel(0),  2.0);
    EXPECT_DOUBLE_EQ(s_zero.accel(0), 2.0);
    EXPECT_TRUE(std::isfinite(s_nan.accel(0)));
}

TEST(ImuBandwidth, StepInputAttenuatesPerOnePoleFormula) {
    // Apply a unit-step input to an IMU with bandwidth = 50 Hz and
    // dt = 1 ms. Track the response across 5 ticks and compare to the
    // closed-form 1-pole IIR cascade:
    //
    //   τ  = 1 / (2π · 50)         ≈ 3.18 ms
    //   α  = dt / (dt + τ)         ≈ 0.001 / (0.001 + 0.00318)
    //                              ≈ 0.2392
    //
    //   y[0] = x  (anchored on first call — transient-free start)
    //   y[n] = α·x + (1-α)·y[n-1]  for n ≥ 1
    //
    // But we apply step (input switches from 0 to 1 at n=0). With
    // first-sample anchor, the FIRST step sample is the step value
    // itself (truth). To exercise the filter, we need an UN-FILTERED
    // sample first to initialise, then step the input. Strategy:
    // call once with x=0 (initialises filter to 0), then step to x=1
    // and watch the geometric convergence.
    std::mt19937_64 rng(0);
    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/50.0);
    sm::ImuModel m(cfg, rng);

    const Scalar dt = 0.001;
    const Scalar fc = 50.0;
    constexpr Scalar two_pi = 2.0 * 3.14159265358979323846;
    const Scalar tau = 1.0 / (two_pi * fc);
    const Scalar alpha = dt / (dt + tau);

    // Tick 0: anchor the filter to truth = 0 along the channel of
    // interest (accel-x). This sets gyro_filtered_/accel_filtered_
    // to (0, *, *) for accel-x.
    auto s0 = m.corrupt(Vector3::Zero(), Vector3::Zero(),
                        /*temp_c=*/25.0, dt, rng);
    EXPECT_DOUBLE_EQ(s0.accel(0), 0.0);

    // Tick 1+: step input = 1.0 m/s² on accel-x. Expected response is
    // a geometric series: y[n] = 1 - (1 - α)^n  (closed-form for step
    // into IIR initialised at 0).
    Scalar expected_y = 0.0;
    const Vector3 a_step(1.0, 0.0, 0.0);
    for (int n = 1; n <= 5; ++n) {
        expected_y = alpha * 1.0 + (1.0 - alpha) * expected_y;
        auto s = m.corrupt(a_step, Vector3::Zero(),
                           /*temp_c=*/25.0, dt, rng);
        // tolerance accounts for FP rounding in the closed-form rederivation
        EXPECT_NEAR(s.accel(0), expected_y, 1e-12)
            << "Tick " << n << ": expected " << expected_y
            << ", got " << s.accel(0);
    }
}

TEST(ImuBandwidth, SteadyStateConvergesToInput) {
    // Hold a constant input for 1000 ticks. The 1-pole IIR has unity
    // DC gain so the output must converge arbitrarily close to truth.
    std::mt19937_64 rng(1);
    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/100.0);
    sm::ImuModel m(cfg, rng);

    // Anchor to zero, then hold input at (3.7, -2.1, 9.8).
    (void)m.corrupt(Vector3::Zero(), Vector3::Zero(),
                    /*temp_c=*/25.0, 0.001, rng);
    const Vector3 a_const(3.7, -2.1, 9.8);
    const Vector3 g_const(0.05, -0.03, 0.02);

    sm::ImuSample s;
    for (int n = 0; n < 1000; ++n) {
        s = m.corrupt(a_const, g_const, /*temp_c=*/25.0, 0.001, rng);
    }

    // After 1000 ticks at 100 Hz cutoff + 1 ms dt → (1-α)^1000 with
    // α ≈ 0.385 → (0.615)^1000 ≈ 0 (well below 1e-200 → underflow).
    // Anything tighter than 1e-9 is overkill; lock at 1e-9.
    EXPECT_NEAR(s.accel(0),  3.7, 1e-9);
    EXPECT_NEAR(s.accel(1), -2.1, 1e-9);
    EXPECT_NEAR(s.accel(2),  9.8, 1e-9);
    EXPECT_NEAR(s.gyro(0),  0.05, 1e-9);
    EXPECT_NEAR(s.gyro(1), -0.03, 1e-9);
    EXPECT_NEAR(s.gyro(2),  0.02, 1e-9);
}

TEST(ImuBandwidth, ResetClearsFilterState) {
    // After reset the next call must anchor again rather than carry
    // over the previous filter memory.
    std::mt19937_64 rng(13);
    sm::ImuConfig cfg = make_clean_cfg(/*bandwidth_hz=*/50.0);
    sm::ImuModel m(cfg, rng);

    // Initialise the filter to some non-zero memory.
    for (int i = 0; i < 10; ++i) {
        (void)m.corrupt(Vector3(5.0, 0.0, 0.0), Vector3::Zero(),
                        /*temp_c=*/25.0, 0.001, rng);
    }
    // Now reset; first call after reset anchors to TRUTH again.
    m.reset_bandwidth_filter();
    auto s = m.corrupt(Vector3(2.0, 0.0, 0.0), Vector3::Zero(),
                       /*temp_c=*/25.0, 0.001, rng);
    EXPECT_DOUBLE_EQ(s.accel(0), 2.0)  // anchored to truth = 2.0, no memory
        << "Filter retained memory across reset";
}
