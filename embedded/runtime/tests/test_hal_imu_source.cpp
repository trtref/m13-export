// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_hal_imu_source.cpp
// @req SR-HW-IMU-VOTE-001, SR-RT-FLIGHT-TASKS-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.9 — Tests for the HAL → Runtime adapter (`HalImuSource`).
//
// Coverage:
//   1. Adapter unit tests — mock `hal::IIMU`, drive `latest()`, verify
//      the conversion (gyro/accel arrays → StoredVec3, status → valid
//      flag, timestamp propagation, counters).
//   2. Integration — wire 3 mock IIMUs + 3 HalImuSource + the real
//      `gnc::TripleImuVoter`. Verify the voted output is correct for
//      4 scenarios:
//        a) all three healthy (median ≈ mean of nearby readings)
//        b) one outlier per axis (voter isolates it)
//        c) one driver returns BUS_ERROR (voter excludes channel)
//        d) all three return DEVICE_ABSENT (voter degrades to ALL_FAULTED)
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "jihad/runtime/hal_imu_source.hpp"
#include "jihad/runtime/imu_source.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_imu.hpp"

#include <array>
#include <cstdint>
#include <limits>

using jihad::hal::HalStatus;
using jihad::runtime::HalImuSource;
using jihad::runtime::ImuSample;
using jihad::gnc::FaultCode;
using jihad::gnc::ImuSampleVote;
using jihad::gnc::TripleImuVoter;
using jihad::gnc::VoterConfig;

namespace {

// ─────────────────────────────────────────────────────────────────────
// MockHalImu — programmable IIMU stub for the adapter tests.
// ─────────────────────────────────────────────────────────────────────
class MockHalImu : public jihad::hal::IIMU {
public:
    explicit MockHalImu(const char* nm = "mock-imu") : name_(nm) {}

    HalStatus init() override { ++init_calls_; return HalStatus::OK; }

    jihad::hal::ImuSample read() override {
        ++read_calls_;
        return next_;
    }

    double      nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return name_; }

    void set_status(HalStatus s) noexcept { next_.status = s; }
    void set_gyro(double x, double y, double z) noexcept {
        next_.gyro_rad_s = { x, y, z };
    }
    void set_accel(double x, double y, double z) noexcept {
        next_.accel_m_s2 = { x, y, z };
    }
    void set_temp(double c) noexcept { next_.temperature_c = c; }
    void set_timestamp_us(uint64_t ts) noexcept { next_.timestamp_us = ts; }
    void set_sample_count(uint32_t count) noexcept { next_.sample_count = count; }

    uint32_t init_calls() const noexcept { return init_calls_; }
    uint32_t read_calls() const noexcept { return read_calls_; }

private:
    const char*           name_;
    jihad::hal::ImuSample next_ { {0, 0, 0}, {0, 0, 0}, 0.0, 0, 1, HalStatus::OK };
    uint32_t              init_calls_ {0};
    uint32_t              read_calls_ {0};
};

// Deterministic clock callback for repeatable tests.
double g_test_clock_seconds = 0.0;
double test_clock() noexcept { return g_test_clock_seconds; }

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Unit tests — adapter only.
// ─────────────────────────────────────────────────────────────────────
TEST(HalSampleIdentity, WrapSkipsReservedZero) {
    std::uint32_t counter = std::numeric_limits<std::uint32_t>::max();
    EXPECT_EQ(jihad::hal::next_sample_count(counter), 1U);
    EXPECT_EQ(counter, 1U);
}

TEST(HalImuSource, NullDriverYieldsInvalidSample) {
    HalImuSource src(nullptr);
    const auto s = src.latest();
    EXPECT_FALSE(s.valid);
    EXPECT_FALSE(s.has_accel);
    EXPECT_EQ(src.reads_ok(), 0u);
    EXPECT_EQ(src.reads_failed(), 0u);
    EXPECT_EQ(src.driver_name(), nullptr);
}

TEST(HalImuSource, NameForwardsDriverName) {
    MockHalImu imu("icm45686");
    HalImuSource src(&imu);
    EXPECT_STREQ(src.driver_name(), "icm45686");
}

TEST(HalImuSource, OkStatusProducesValidSample) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_gyro(0.1, -0.2, 0.3);
    imu.set_accel(0.0, 0.0, 9.80665);
    imu.set_timestamp_us(123'456);
    HalImuSource src(&imu);

    const auto s = src.latest();
    EXPECT_TRUE(s.valid);
    EXPECT_TRUE(s.has_accel);
    EXPECT_NEAR(s.angular_velocity(0),  0.1, 1e-12);
    EXPECT_NEAR(s.angular_velocity(1), -0.2, 1e-12);
    EXPECT_NEAR(s.angular_velocity(2),  0.3, 1e-12);
    EXPECT_NEAR(s.accel_body(0),  0.0,      1e-12);
    EXPECT_NEAR(s.accel_body(1),  0.0,      1e-12);
    EXPECT_NEAR(s.accel_body(2),  9.80665,  1e-12);
    EXPECT_NEAR(s.t, 0.123456, 1e-9);
    EXPECT_EQ(src.reads_ok(), 1u);
    EXPECT_EQ(src.reads_failed(), 0u);
}

TEST(HalImuSource, ZeroTimestampFallsBackToClock) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_timestamp_us(0);
    g_test_clock_seconds = 42.5;
    HalImuSource src(&imu, &test_clock);

    const auto s = src.latest();
    EXPECT_TRUE(s.valid);
    EXPECT_NEAR(s.t, 42.5, 1e-12);
}

TEST(HalImuSource, CachedZeroTimestampIsNotRestampedAndExpires) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_timestamp_us(0);
    imu.set_sample_count(7U);
    g_test_clock_seconds = 10.0;
    HalImuSource src(&imu, &test_clock);

    const auto first = src.latest();
    ASSERT_TRUE(first.valid);
    EXPECT_DOUBLE_EQ(first.t, 10.0);

    g_test_clock_seconds = 10.001;
    const auto cached = src.latest();
    EXPECT_TRUE(cached.valid);
    EXPECT_DOUBLE_EQ(cached.t, first.t);
    EXPECT_EQ(src.samples_duplicate(), 1U);

    g_test_clock_seconds = 10.004;
    const auto stale = src.latest();
    EXPECT_FALSE(stale.valid);
    EXPECT_DOUBLE_EQ(stale.t, first.t);
    EXPECT_EQ(src.samples_stale(), 1U);

    imu.set_sample_count(8U);
    g_test_clock_seconds = 10.005;
    const auto recovered = src.latest();
    EXPECT_TRUE(recovered.valid);
    EXPECT_DOUBLE_EQ(recovered.t, 10.005);
    EXPECT_EQ(src.samples_new(), 2U);
}

TEST(HalImuSource, ZeroSampleCountFailsClosed) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_sample_count(0U);
    g_test_clock_seconds = 3.0;
    HalImuSource src(&imu, &test_clock);

    EXPECT_FALSE(src.latest().valid);
    EXPECT_EQ(src.samples_invalid_identity(), 1U);
}

TEST(HalImuSource, RegressedSequenceFailsClosed) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_sample_count(10U);
    g_test_clock_seconds = 5.0;
    HalImuSource src(&imu, &test_clock);
    ASSERT_TRUE(src.latest().valid);

    imu.set_sample_count(9U);
    g_test_clock_seconds = 5.001;
    EXPECT_FALSE(src.latest().valid);
    EXPECT_EQ(src.samples_regressed(), 1U);
}

TEST(HalImuSource, AdvancedCountWithRepeatedTimestampFailsClosed) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_sample_count(10U);
    imu.set_timestamp_us(5'000'000U);
    g_test_clock_seconds = 5.0;
    HalImuSource src(&imu, &test_clock);
    ASSERT_TRUE(src.latest().valid);

    imu.set_sample_count(11U);
    g_test_clock_seconds = 5.001;
    EXPECT_FALSE(src.latest().valid);
    EXPECT_EQ(src.samples_regressed(), 1U);
}

TEST(HalImuSource, CachedCountWithChangedTimestampFailsClosed) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    imu.set_sample_count(10U);
    imu.set_timestamp_us(5'000'000U);
    g_test_clock_seconds = 5.0;
    HalImuSource src(&imu, &test_clock);
    ASSERT_TRUE(src.latest().valid);

    imu.set_timestamp_us(5'001'000U);
    g_test_clock_seconds = 5.001;
    EXPECT_FALSE(src.latest().valid);
    EXPECT_EQ(src.samples_regressed(), 1U);
    EXPECT_EQ(src.samples_duplicate(), 0U);
}

TEST(HalImuSource, NonOkStatusYieldsInvalidSample) {
    MockHalImu imu;
    imu.set_status(HalStatus::BUS_ERROR);
    g_test_clock_seconds = 7.0;
    HalImuSource src(&imu, &test_clock);

    const auto s = src.latest();
    EXPECT_FALSE(s.valid);
    EXPECT_NEAR(s.t, 7.0, 1e-12);   // stamped even on failure
    EXPECT_EQ(src.reads_ok(), 0u);
    EXPECT_EQ(src.reads_failed(), 1u);
}

TEST(HalImuSource, EachStatusMapsToValidFalse) {
    MockHalImu imu;
    HalImuSource src(&imu);
    const HalStatus failures[] = {
        HalStatus::NOT_INITIALIZED,
        HalStatus::DEVICE_ABSENT,
        HalStatus::BUS_ERROR,
        HalStatus::CRC_ERROR,
        HalStatus::TIMEOUT,
        HalStatus::INVALID_PARAM,
    };
    for (auto st : failures) {
        imu.set_status(st);
        EXPECT_FALSE(src.latest().valid) << "status=" << static_cast<int>(st);
    }
    EXPECT_EQ(src.reads_failed(), sizeof(failures) / sizeof(failures[0]));
}

TEST(HalImuSource, MultipleReadsReuseSameDriver) {
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    HalImuSource src(&imu);
    for (int i = 0; i < 10; ++i) (void)src.latest();
    EXPECT_EQ(imu.read_calls(), 10u);
    EXPECT_EQ(src.reads_ok(), 10u);
}

TEST(HalImuSource, AdapterDoesNotCallDriverInit) {
    // The adapter contract says init() lives in the boot path, not the
    // hot path. Constructing + reading must not invoke driver init().
    MockHalImu imu;
    imu.set_status(HalStatus::OK);
    HalImuSource src(&imu);
    (void)src.latest();
    EXPECT_EQ(imu.init_calls(), 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Integration — three mock drivers + three HalImuSource + the real
// `gnc::TripleImuVoter`.
// ─────────────────────────────────────────────────────────────────────
namespace {

struct VoterFixture {
    MockHalImu imu_a, imu_b, imu_c;
    HalImuSource src_a, src_b, src_c;
    TripleImuVoter voter;

    VoterFixture()
        : imu_a("ICM-42688P"),
          imu_b("ICM-45686"),
          imu_c("BMI088"),
          src_a(&imu_a),
          src_b(&imu_b),
          src_c(&imu_c),
          voter(make_relaxed_config()) {
        // Pre-set all three to OK so the voter sees real samples.
        imu_a.set_status(HalStatus::OK);
        imu_b.set_status(HalStatus::OK);
        imu_c.set_status(HalStatus::OK);
    }

    static VoterConfig make_relaxed_config() noexcept {
        VoterConfig cfg{};
        // Relax stuck-detection so we can test single-cycle inputs
        // without triggering the variance heuristic during the
        // initial window-fill.
        cfg.stuck_window_samples = 1'000'000;   // effectively disable for unit tests
        cfg.drift_window_samples = 1'000'000;
        cfg.stale_timeout_us     = 1'000'000;   // 1 s — generous
        return cfg;
    }

    jihad::gnc::VoterOutput run_one_cycle(double now_s) noexcept {
        const ImuSample sa = src_a.latest();
        const ImuSample sb = src_b.latest();
        const ImuSample sc = src_c.latest();
        // Convert to the voter's POD shape — mirrors what
        // flight_tasks.cpp::to_voter_sample() does.
        auto to_vote = [](const ImuSample& s) {
            ImuSampleVote v;
            v.t = s.t;
            v.gyro_body[0]  = s.angular_velocity(0);
            v.gyro_body[1]  = s.angular_velocity(1);
            v.gyro_body[2]  = s.angular_velocity(2);
            v.accel_body[0] = s.accel_body(0);
            v.accel_body[1] = s.accel_body(1);
            v.accel_body[2] = s.accel_body(2);
            v.valid         = s.valid;
            return v;
        };
        return voter.update(now_s,
                            to_vote(sa),
                            to_vote(sb),
                            to_vote(sc));
    }
};

}  // namespace

TEST(HalImuSourceVoter, ThreeHealthyAgreeOnMedian) {
    VoterFixture f;
    // All three see nearly identical gyro/accel.
    f.imu_a.set_gyro(0.10, 0.00, 0.00);
    f.imu_b.set_gyro(0.11, 0.00, 0.00);
    f.imu_c.set_gyro(0.09, 0.00, 0.00);
    f.imu_a.set_accel(0.0, 0.0, 9.80);
    f.imu_b.set_accel(0.0, 0.0, 9.81);
    f.imu_c.set_accel(0.0, 0.0, 9.82);

    const auto vo = f.run_one_cycle(0.001);
    EXPECT_EQ(vo.fault_code, FaultCode::None);
    EXPECT_EQ(vo.num_valid, 3);
    // Coordinate-wise median of {0.10, 0.11, 0.09} = 0.10.
    EXPECT_NEAR(vo.gyro[0], 0.10, 1e-12);
    // Coordinate-wise median of {9.80, 9.81, 9.82} = 9.81.
    EXPECT_NEAR(vo.accel[2], 9.81, 1e-12);
}

TEST(HalImuSourceVoter, OneOutlierIsExcludedByMedian) {
    VoterFixture f;
    // imu_a and imu_b agree; imu_c reports a saturated gyro_x.
    f.imu_a.set_gyro(0.20, 0.00, 0.00);
    f.imu_b.set_gyro(0.21, 0.00, 0.00);
    f.imu_c.set_gyro(99.0, 0.00, 0.00);   // huge outlier
    f.imu_a.set_accel(0.0, 0.0, 9.80);
    f.imu_b.set_accel(0.0, 0.0, 9.80);
    f.imu_c.set_accel(0.0, 0.0, 9.80);

    const auto vo = f.run_one_cycle(0.001);
    // Median of {0.20, 0.21, 99.0} = 0.21 — outlier rejected.
    EXPECT_NEAR(vo.gyro[0], 0.21, 1e-12);
    EXPECT_EQ(vo.num_valid, 3);   // all 3 fed in; isolation is via median, not via num_valid
}

TEST(HalImuSourceVoter, BusErrorOnOneDriverExcludesChannel) {
    VoterFixture f;
    f.imu_a.set_status(HalStatus::OK);
    f.imu_b.set_status(HalStatus::OK);
    f.imu_c.set_status(HalStatus::BUS_ERROR);   // adapter → valid=false

    f.imu_a.set_gyro(0.10, 0.0, 0.0);
    f.imu_b.set_gyro(0.20, 0.0, 0.0);
    // imu_c's gyro doesn't matter — adapter discards on non-OK status.

    const auto vo = f.run_one_cycle(0.001);
    EXPECT_EQ(vo.num_valid, 2);
    // 2-valid path: voter falls back to mean of a + b → 0.15.
    EXPECT_NEAR(vo.gyro[0], 0.15, 1e-12);
}

TEST(HalImuSourceVoter, AllThreeFailedYieldsAllFaulted) {
    VoterFixture f;
    f.imu_a.set_status(HalStatus::DEVICE_ABSENT);
    f.imu_b.set_status(HalStatus::DEVICE_ABSENT);
    f.imu_c.set_status(HalStatus::DEVICE_ABSENT);

    const auto vo = f.run_one_cycle(0.001);
    EXPECT_EQ(vo.num_valid, 0);
    EXPECT_EQ(vo.fault_code, FaultCode::AllFaulted);
}

TEST(HalImuSourceVoter, AdapterCountersTrackVoterPath) {
    VoterFixture f;
    f.imu_a.set_status(HalStatus::OK);
    f.imu_b.set_status(HalStatus::OK);
    f.imu_c.set_status(HalStatus::BUS_ERROR);

    for (int i = 0; i < 5; ++i) (void)f.run_one_cycle(0.001 * (i + 1));

    EXPECT_EQ(f.src_a.reads_ok(),     5u);
    EXPECT_EQ(f.src_a.reads_failed(), 0u);
    EXPECT_EQ(f.src_b.reads_ok(),     5u);
    EXPECT_EQ(f.src_b.reads_failed(), 0u);
    EXPECT_EQ(f.src_c.reads_ok(),     0u);
    EXPECT_EQ(f.src_c.reads_failed(), 5u);
}
