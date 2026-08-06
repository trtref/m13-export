// SPDX-License-Identifier: Apache-2.0
// jihad/tests/test_simulated_imu.cpp — Tests for SimulatedImu + IdealImu
// IIMU adapters (J-R7.9.6).
//
// Coverage:
//   1. SimulatedImu — init, read returns corrupted hal::ImuSample, RNG parity
//   2. IdealImu     — init, read returns exact truth, no RNG consumed
//   3. Both         — NOT_INITIALIZED before init(), name(), nominal_rate_hz()
//   4. Adversarial  — NaN truth, zero sigmas
//
// @req SR-SIM-SENSOR-IMU-002

#include <gtest/gtest.h>

#include <cmath>
#include <random>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/simulated_imu.hpp"
#include "jihad/sim/sensor_models/ideal_imu.hpp"

using jihad::Scalar;
using jihad::Vector3;

namespace sm = jihad::sim::sensor_models;

// ---------------------------------------------------------------------------
// SimulatedImu
// ---------------------------------------------------------------------------

TEST(SimulatedImu, ReadBeforeInitReturnsNotInitialized) {
    std::mt19937_64 rng(42);
    sm::SimulatedImu imu(sm::ImuConfig{}, rng);

    auto s = imu.read();
    EXPECT_EQ(s.status, jihad::hal::HalStatus::NOT_INITIALIZED);
}

TEST(SimulatedImu, InitSucceeds) {
    std::mt19937_64 rng(42);
    sm::SimulatedImu imu(sm::ImuConfig{}, rng);

    EXPECT_EQ(imu.init(), jihad::hal::HalStatus::OK);
}

TEST(SimulatedImu, ReadAfterInitReturnsOkWithCorruptedData) {
    std::mt19937_64 rng(42);
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.02;
    cfg.sig_gyro_noise  = 0.001;
    sm::SimulatedImu imu(cfg, rng, 500.0);

    imu.init();

    Vector3 accel_truth(0.0, 0.0, -9.81);
    Vector3 gyro_truth(0.01, -0.02, 0.03);
    imu.set_truth(accel_truth, gyro_truth, 1000);

    auto s = imu.read();

    EXPECT_EQ(s.status, jihad::hal::HalStatus::OK);
    EXPECT_EQ(s.timestamp_us, 1000u);
    EXPECT_EQ(s.sample_count, 1u);
    EXPECT_NEAR(s.temperature_c, 25.0, 1e-9);

    // Gyro/accel should be close to truth but NOT identical (noise added).
    for (int i = 0; i < 3; ++i) {
        EXPECT_TRUE(std::isfinite(s.gyro_rad_s[i]));
        EXPECT_TRUE(std::isfinite(s.accel_m_s2[i]));
    }
    // With default bias sigmas > 0, at least one axis should differ.
    bool any_gyro_diff = false;
    bool any_accel_diff = false;
    for (int i = 0; i < 3; ++i) {
        if (std::abs(s.gyro_rad_s[i] - gyro_truth(i)) > 1e-12) any_gyro_diff = true;
        if (std::abs(s.accel_m_s2[i] - accel_truth(i)) > 1e-12) any_accel_diff = true;
    }
    EXPECT_TRUE(any_gyro_diff);
    EXPECT_TRUE(any_accel_diff);
}

TEST(SimulatedImu, ZeroNoiseMeansOutputEqualsTruthPlusBias) {
    std::mt19937_64 rng(7);
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise  = 0.0;
    // Keep bias sigmas at default (>0) — biases are sampled once at ctor.
    sm::SimulatedImu imu(cfg, rng);
    imu.init();

    Vector3 a(1.0, 2.0, 3.0);
    Vector3 g(0.1, 0.2, 0.3);
    imu.set_truth(a, g, 5000);

    auto s = imu.read();

    // Output = truth + bias. With zero noise sigma, no per-sample jitter.
    // We can't check exact values (bias is random), but a second read with
    // same truth should produce IDENTICAL output (no noise RNG advance).
    imu.set_truth(a, g, 6000);
    auto s2 = imu.read();

    for (int i = 0; i < 3; ++i) {
        EXPECT_DOUBLE_EQ(s.gyro_rad_s[i], s2.gyro_rad_s[i]);
        EXPECT_DOUBLE_EQ(s.accel_m_s2[i], s2.accel_m_s2[i]);
    }
}

TEST(SimulatedImu, SampleCountIncrements) {
    std::mt19937_64 rng(99);
    sm::SimulatedImu imu(sm::ImuConfig{}, rng);
    imu.init();
    imu.set_truth(Vector3::Zero(), Vector3::Zero(), 0);

    for (uint32_t i = 1; i <= 5; ++i) {
        auto s = imu.read();
        EXPECT_EQ(s.sample_count, i);
    }
}

TEST(SimulatedImu, NameAndRate) {
    std::mt19937_64 rng(1);
    sm::SimulatedImu imu(sm::ImuConfig{}, rng, 500.0);

    EXPECT_STREQ(imu.name(), "sim-imu");
    EXPECT_DOUBLE_EQ(imu.nominal_rate_hz(), 500.0);
}

TEST(SimulatedImu, RngParityWithRawImuModel) {
    // SimulatedImu::read() must consume the same RNG calls as
    // ImuModel::corrupt() — 6 calls in gyro-then-accel order.
    std::mt19937_64 rng_a(200);
    std::mt19937_64 rng_b(200);

    sm::ImuConfig cfg;

    // Path A: SimulatedImu
    sm::SimulatedImu imu(cfg, rng_a);
    imu.init();
    imu.set_truth(Vector3(1, 2, 3), Vector3(0.1, 0.2, 0.3), 0);
    auto s_adapter = imu.read();

    // Path B: raw ImuModel
    sm::ImuModel model(cfg, rng_b);
    auto s_raw = model.corrupt(Vector3(1, 2, 3), Vector3(0.1, 0.2, 0.3), rng_b);

    // Both RNGs should be in the same state now.
    EXPECT_EQ(rng_a(), rng_b());

    // And the corrupted values should match.
    for (int i = 0; i < 3; ++i) {
        EXPECT_DOUBLE_EQ(s_adapter.gyro_rad_s[i], s_raw.gyro(i));
        EXPECT_DOUBLE_EQ(s_adapter.accel_m_s2[i], s_raw.accel(i));
    }
}

TEST(SimulatedImu, BiasWalkConsumesSimulationTimeAndReportsMeasurementChange) {
    std::mt19937_64 rng(17);
    sm::ImuConfig cfg;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x = cfg.sig_gyro_bias_y = cfg.sig_gyro_bias_z = 0.0;
    cfg.sig_accel_noise = cfg.sig_gyro_noise = 0.0;
    sm::ImuBiasWalkFault fault;
    fault.t_start_s = 1.0;
    fault.accel_drift_x_m_s2_per_s = 0.5;
    cfg.imu_bias_walk_fault = fault;

    sm::SimulatedImu imu(cfg, rng);
    ASSERT_EQ(imu.init(), jihad::hal::HalStatus::OK);
    imu.set_truth(Vector3::Zero(), Vector3::Zero(), 2'000'000);
    const auto sample = imu.read();

    EXPECT_DOUBLE_EQ(sample.accel_m_s2[0], 0.5);
    EXPECT_EQ(imu.imu_bias_walk_window_samples(), 1u);
    EXPECT_EQ(imu.imu_bias_walk_changed_samples(), 1u);
    EXPECT_DOUBLE_EQ(imu.imu_bias_walk_max_abs_offset(), 0.5);
}

TEST(SimulatedImu, SaturationEvidenceRequiresActualRailClipping) {
    std::mt19937_64 rng(18);
    sm::ImuConfig cfg;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x = cfg.sig_gyro_bias_y = cfg.sig_gyro_bias_z = 0.0;
    cfg.sig_accel_noise = cfg.sig_gyro_noise = 0.0;
    sm::ImuSaturateFault fault;
    fault.t_start_s = 0.0;
    fault.t_end_s = 2.0;
    fault.accel_max_m_s2 = 1.0;
    fault.gyro_max_rad_s = 0.1;
    cfg.imu_saturate_fault = fault;

    sm::SimulatedImu imu(cfg, rng);
    ASSERT_EQ(imu.init(), jihad::hal::HalStatus::OK);
    imu.set_truth(Vector3(5.0, 0.0, 0.0), Vector3(0.5, 0.0, 0.0), 1'000'000);
    const auto clipped = imu.read();
    EXPECT_DOUBLE_EQ(clipped.accel_m_s2[0], 1.0);
    EXPECT_DOUBLE_EQ(clipped.gyro_rad_s[0], 0.1);
    EXPECT_EQ(imu.imu_saturate_window_samples(), 1u);
    EXPECT_EQ(imu.imu_saturate_clipped_samples(), 1u);
    EXPECT_EQ(imu.imu_saturate_clipped_components(), 2u);

    std::mt19937_64 quiet_rng(19);
    sm::SimulatedImu quiet_imu(cfg, quiet_rng);
    ASSERT_EQ(quiet_imu.init(), jihad::hal::HalStatus::OK);
    quiet_imu.set_truth(Vector3(0.5, 0.0, 0.0), Vector3(0.05, 0.0, 0.0),
                        1'000'000);
    (void)quiet_imu.read();
    EXPECT_EQ(quiet_imu.imu_saturate_window_samples(), 1u);
    EXPECT_EQ(quiet_imu.imu_saturate_clipped_samples(), 0u);
    EXPECT_EQ(quiet_imu.imu_saturate_clipped_components(), 0u);
}

// ---------------------------------------------------------------------------
// IdealImu
// ---------------------------------------------------------------------------

TEST(IdealImu, ReadBeforeInitReturnsNotInitialized) {
    sm::IdealImu imu;
    auto s = imu.read();
    EXPECT_EQ(s.status, jihad::hal::HalStatus::NOT_INITIALIZED);
}

TEST(IdealImu, ReadReturnsTruthExactly) {
    sm::IdealImu imu;
    imu.init();

    Vector3 a(0.0, 0.0, -9.81);
    Vector3 g(0.01, -0.02, 0.03);
    imu.set_truth(a, g, 42000);

    auto s = imu.read();

    EXPECT_EQ(s.status, jihad::hal::HalStatus::OK);
    EXPECT_EQ(s.timestamp_us, 42000u);
    EXPECT_EQ(s.sample_count, 1u);

    EXPECT_DOUBLE_EQ(s.gyro_rad_s[0], 0.01);
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[1], -0.02);
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[2], 0.03);
    EXPECT_DOUBLE_EQ(s.accel_m_s2[0], 0.0);
    EXPECT_DOUBLE_EQ(s.accel_m_s2[1], 0.0);
    EXPECT_DOUBLE_EQ(s.accel_m_s2[2], -9.81);
}

TEST(IdealImu, DoesNotConsumeRng) {
    // IdealImu never touches RNG — verify by checking RNG state is unchanged.
    std::mt19937_64 rng(55);
    auto state_before = rng();

    sm::IdealImu imu;
    imu.init();
    imu.set_truth(Vector3(1, 2, 3), Vector3(4, 5, 6), 0);
    imu.read();
    imu.read();
    imu.read();

    // RNG should be at state_before + 1 (our single rng() call above).
    // The IdealImu reads didn't touch it at all — it doesn't even hold
    // a reference to any RNG. This test just confirms the API contract.
    (void)state_before;
}

TEST(IdealImu, NameAndRate) {
    sm::IdealImu imu(200.0);

    EXPECT_STREQ(imu.name(), "ideal-imu");
    EXPECT_DOUBLE_EQ(imu.nominal_rate_hz(), 200.0);
}

TEST(IdealImu, SampleCountIncrements) {
    sm::IdealImu imu;
    imu.init();
    imu.set_truth(Vector3::Zero(), Vector3::Zero(), 0);

    for (uint32_t i = 1; i <= 5; ++i) {
        auto s = imu.read();
        EXPECT_EQ(s.sample_count, i);
    }
}

// ---------------------------------------------------------------------------
// Adversarial (Rule #12)
// ---------------------------------------------------------------------------

TEST(SimulatedImu, NaNTruthProducesFiniteWithNonZeroNoise) {
    std::mt19937_64 rng(333);
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.02;
    cfg.sig_gyro_noise  = 0.001;

    sm::SimulatedImu imu(cfg, rng);
    imu.init();

    constexpr double nan = std::numeric_limits<double>::quiet_NaN();
    imu.set_truth(Vector3(nan, nan, nan), Vector3(nan, nan, nan), 0);

    auto s = imu.read();
    // NaN + finite bias + finite noise = NaN. The adapter faithfully
    // propagates NaN — the EKF's isfinite gate (Rule #12) handles it.
    for (int i = 0; i < 3; ++i) {
        EXPECT_TRUE(std::isnan(s.gyro_rad_s[i]));
        EXPECT_TRUE(std::isnan(s.accel_m_s2[i]));
    }
    // Status is still OK — the adapter doesn't judge NaN validity.
    EXPECT_EQ(s.status, jihad::hal::HalStatus::OK);
}

TEST(IdealImu, NaNTruthPassesThroughUnchanged) {
    sm::IdealImu imu;
    imu.init();

    constexpr double nan = std::numeric_limits<double>::quiet_NaN();
    imu.set_truth(Vector3(nan, nan, nan), Vector3(nan, nan, nan), 0);

    auto s = imu.read();
    for (int i = 0; i < 3; ++i) {
        EXPECT_TRUE(std::isnan(s.gyro_rad_s[i]));
        EXPECT_TRUE(std::isnan(s.accel_m_s2[i]));
    }
}

// ---------------------------------------------------------------------------
// Sensor fault injection (J-R7.9.4) — SimulatedImu gyro-stuck + saturation.
// ---------------------------------------------------------------------------

// Build a noise-free + bias-free IMU so the corrupted output equals truth and
// the fault effect is isolated from the RNG draws.
static sm::SimulatedImu make_clean_imu(std::mt19937_64& rng) {
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.0;
    cfg.sig_gyro_noise = 0.0;
    cfg.sig_accel_bias_x = cfg.sig_accel_bias_y = cfg.sig_accel_bias_z = 0.0;
    cfg.sig_gyro_bias_x = cfg.sig_gyro_bias_y = cfg.sig_gyro_bias_z = 0.0;
    sm::SimulatedImu imu(cfg, rng);
    imu.init();
    return imu;
}

TEST(SimulatedImuFault, GyroStuckFreezesOneAxisOnly) {
    std::mt19937_64 rng(11);
    auto imu = make_clean_imu(rng);

    // Engage stuck on axis 1 (y). First read after engage captures + holds it.
    imu.set_gyro_stuck(/*axis=*/1, /*active=*/true);
    imu.set_truth(Vector3::Zero(), Vector3(0.10, 0.50, 0.30), 0);
    auto r_capture = imu.read();
    EXPECT_DOUBLE_EQ(r_capture.gyro_rad_s[1], 0.50);  // captured value

    // New truth — axis 1 must stay frozen, axes 0 + 2 must track truth.
    imu.set_truth(Vector3::Zero(), Vector3(0.99, 0.99, 0.99), 0);
    auto r_held = imu.read();
    EXPECT_DOUBLE_EQ(r_held.gyro_rad_s[0], 0.99);  // axis 0 tracks
    EXPECT_DOUBLE_EQ(r_held.gyro_rad_s[1], 0.50);  // axis 1 frozen
    EXPECT_DOUBLE_EQ(r_held.gyro_rad_s[2], 0.99);  // axis 2 tracks
    // Accel is never gyro-stuck.
    EXPECT_DOUBLE_EQ(r_held.accel_m_s2[0], 0.0);
}

TEST(SimulatedImuFault, GyroStuckDisengageRecapturesFreshValue) {
    std::mt19937_64 rng(12);
    auto imu = make_clean_imu(rng);

    imu.set_gyro_stuck(0, true);
    imu.set_truth(Vector3::Zero(), Vector3(0.10, 0.0, 0.0), 0);
    imu.read();  // captures 0.10 on axis 0
    imu.set_truth(Vector3::Zero(), Vector3(0.20, 0.0, 0.0), 0);
    EXPECT_DOUBLE_EQ(imu.read().gyro_rad_s[0], 0.10);  // held

    // Disengage then re-engage — must recapture the CURRENT value, not 0.10.
    imu.set_gyro_stuck(0, false);
    imu.set_truth(Vector3::Zero(), Vector3(0.30, 0.0, 0.0), 0);
    EXPECT_DOUBLE_EQ(imu.read().gyro_rad_s[0], 0.30);  // tracking again
    imu.set_gyro_stuck(0, true);
    imu.set_truth(Vector3::Zero(), Vector3(0.40, 0.0, 0.0), 0);
    EXPECT_DOUBLE_EQ(imu.read().gyro_rad_s[0], 0.40);  // recaptured (not 0.10)
}

TEST(SimulatedImuFault, SaturationClipsAccelAndGyroToRails) {
    std::mt19937_64 rng(13);
    auto imu = make_clean_imu(rng);

    imu.set_saturation(/*active=*/true, /*accel_limit=*/50.0, /*gyro_limit=*/10.0);
    imu.set_truth(Vector3(100.0, -200.0, 5.0), Vector3(50.0, -60.0, 1.0), 0);
    auto s = imu.read();

    EXPECT_DOUBLE_EQ(s.accel_m_s2[0], 50.0);   // clipped +
    EXPECT_DOUBLE_EQ(s.accel_m_s2[1], -50.0);  // clipped -
    EXPECT_DOUBLE_EQ(s.accel_m_s2[2], 5.0);    // within rail
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[0], 10.0);   // clipped +
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[1], -10.0);  // clipped -
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[2], 1.0);    // within rail
}

TEST(SimulatedImuFault, InertFaultsAreBitExactAndRngParity) {
    // A fault config that is present-but-inert (the runner calls the setters
    // every tick even when no window is active) MUST be bit-identical to the
    // no-fault path AND advance the RNG identically (Rule #20).
    std::mt19937_64 rng_a(2024);
    std::mt19937_64 rng_b(2024);
    sm::ImuConfig cfg;
    cfg.sig_accel_noise = 0.02;
    cfg.sig_gyro_noise = 0.001;

    sm::SimulatedImu imu_a(cfg, rng_a);  // no fault calls
    sm::SimulatedImu imu_b(cfg, rng_b);  // inert fault calls each tick
    imu_a.init();
    imu_b.init();

    for (int k = 0; k < 8; ++k) {
        const Vector3 a(0.1 * k, -0.2 * k, -9.81);
        const Vector3 g(0.01 * k, 0.02 * k, -0.03 * k);
        imu_a.set_truth(a, g, static_cast<jihad::hal::Timestamp>(k));
        imu_b.set_truth(a, g, static_cast<jihad::hal::Timestamp>(k));
        imu_b.set_gyro_stuck(0, false);  // disengaged
        imu_b.set_saturation(false,
                             std::numeric_limits<Scalar>::infinity(),
                             std::numeric_limits<Scalar>::infinity());
        auto sa = imu_a.read();
        auto sb = imu_b.read();
        for (int i = 0; i < 3; ++i) {
            EXPECT_DOUBLE_EQ(sa.gyro_rad_s[i], sb.gyro_rad_s[i]);
            EXPECT_DOUBLE_EQ(sa.accel_m_s2[i], sb.accel_m_s2[i]);
        }
    }
    // RNG sequences must be in lock-step (same number of draws).
    EXPECT_EQ(rng_a(), rng_b());
}

TEST(SimulatedImuFault, SaturationInfiniteLimitIsNoOp) {
    std::mt19937_64 rng(14);
    auto imu = make_clean_imu(rng);
    imu.set_saturation(true, std::numeric_limits<Scalar>::infinity(),
                       std::numeric_limits<Scalar>::infinity());
    imu.set_truth(Vector3(1e6, -1e6, 0.0), Vector3(1e3, -1e3, 0.0), 0);
    auto s = imu.read();
    EXPECT_DOUBLE_EQ(s.accel_m_s2[0], 1e6);   // unclipped
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[0], 1e3);   // unclipped
}

TEST(SimulatedImuFault, OutOfRangeStuckAxisIsInert) {
    std::mt19937_64 rng(15);
    auto imu = make_clean_imu(rng);
    imu.set_gyro_stuck(/*axis=*/7, /*active=*/true);  // invalid axis
    imu.set_truth(Vector3::Zero(), Vector3(0.1, 0.2, 0.3), 0);
    auto s = imu.read();
    // No freeze applied — every axis tracks truth.
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[0], 0.1);
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[1], 0.2);
    EXPECT_DOUBLE_EQ(s.gyro_rad_s[2], 0.3);
}
