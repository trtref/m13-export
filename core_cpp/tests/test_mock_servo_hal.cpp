// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_mock_servo_hal.cpp — software-only servo HAL tests.
// @req SR-BRIDGE-DAEMON-004

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>

#include "jihad/bridge/mock_servo_hal.hpp"

namespace bridge = jihad::bridge;

namespace {

constexpr std::size_t F = bridge::kFinChannels;

std::array<double, F> make_cmd(double v) {
    std::array<double, F> out;
    out.fill(v);
    return out;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Default config sanity.
// ─────────────────────────────────────────────────────────────────────

TEST(MockServoHal, DefaultConfigKnobs)
{
    bridge::MockServoHal hal;
    EXPECT_EQ(hal.platform_name(), "mock_servo_hal");
    EXPECT_EQ(hal.config().lag_factor,      0.0);
    EXPECT_EQ(hal.config().current_per_rad, 0.5);
    EXPECT_EQ(hal.config().temp_per_rad,    10.0);
    EXPECT_EQ(hal.config().ambient_c,       25.0);
    EXPECT_EQ(hal.command_count(), 0u);
    EXPECT_TRUE(hal.snapshot_command_log().empty());
}

// ─────────────────────────────────────────────────────────────────────
// write_command appends to the log.
// ─────────────────────────────────────────────────────────────────────

TEST(MockServoHal, WriteCommandAppendsToLog)
{
    bridge::MockServoHal hal;
    auto cmd = make_cmd(0.05);
    hal.write_command(7, cmd, 12345);
    EXPECT_EQ(hal.command_count(), 1u);
    auto log = hal.snapshot_command_log();
    ASSERT_EQ(log.size(), 1u);
    EXPECT_EQ(log[0].seq,          7u);
    EXPECT_EQ(log[0].wall_time_us, 12345u);
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_EQ(log[0].fin_rad[i], 0.05);
    }
}

TEST(MockServoHal, MultipleWritesPreserveOrder)
{
    bridge::MockServoHal hal;
    for (uint64_t i = 0; i < 50; ++i) {
        hal.write_command(i, make_cmd(double(i) * 0.01), i * 1000);
    }
    auto log = hal.snapshot_command_log();
    ASSERT_EQ(log.size(), 50u);
    for (uint64_t i = 0; i < 50; ++i) {
        EXPECT_EQ(log[i].seq,          i);
        EXPECT_EQ(log[i].wall_time_us, i * 1000);
        EXPECT_EQ(log[i].fin_rad[0],   double(i) * 0.01);
    }
}

// ─────────────────────────────────────────────────────────────────────
// read_feedback default behaviour (lag_factor=0 → bit-exact echo).
// ─────────────────────────────────────────────────────────────────────

TEST(MockServoHal, ZeroLagEchoesCommand)
{
    bridge::MockServoHal hal;
    auto cmd = make_cmd(0.123);
    hal.write_command(1, cmd, 0);

    bridge::HalFeedback fb;
    hal.read_feedback(1, fb);
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_EQ(fb.fin_meas_rad[i], 0.123);
        EXPECT_TRUE(fb.reachable[i]);
    }
    EXPECT_EQ(fb.status, 0u);
}

TEST(MockServoHal, CurrentScalesWithMagnitude)
{
    bridge::MockServoHalConfig cfg;
    cfg.current_per_rad = 2.0;
    bridge::MockServoHal hal(cfg);

    std::array<double, F> cmd = {0.1, -0.2, 0.3, -0.4};
    hal.write_command(0, cmd, 0);

    bridge::HalFeedback fb;
    hal.read_feedback(0, fb);
    EXPECT_NEAR(fb.current_a[0], 0.2, 1e-12);
    EXPECT_NEAR(fb.current_a[1], 0.4, 1e-12);
    EXPECT_NEAR(fb.current_a[2], 0.6, 1e-12);
    EXPECT_NEAR(fb.current_a[3], 0.8, 1e-12);
}

TEST(MockServoHal, TempIsAmbientPlusMagnitudeScaled)
{
    bridge::MockServoHalConfig cfg;
    cfg.ambient_c    = 20.0;
    cfg.temp_per_rad = 100.0;
    bridge::MockServoHal hal(cfg);

    auto cmd = make_cmd(-0.5);
    hal.write_command(0, cmd, 0);

    bridge::HalFeedback fb;
    hal.read_feedback(0, fb);
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_NEAR(fb.temp_c[i], 20.0 + 0.5 * 100.0, 1e-12);
    }
}

// ─────────────────────────────────────────────────────────────────────
// First-order lag filters the measured angle toward the command.
// ─────────────────────────────────────────────────────────────────────

TEST(MockServoHal, NonZeroLagDelaysMeasured)
{
    bridge::MockServoHalConfig cfg;
    cfg.lag_factor = 0.5;
    bridge::MockServoHal hal(cfg);

    // Step input from 0 to 1 — measured should ramp up at 50 % per tick.
    bridge::HalFeedback fb;
    auto cmd = make_cmd(1.0);

    hal.write_command(0, cmd, 0);
    hal.read_feedback(0, fb);
    EXPECT_NEAR(fb.fin_meas_rad[0], 0.5, 1e-12);  // 0.5 * 1 + 0.5 * 0

    hal.write_command(1, cmd, 0);
    hal.read_feedback(1, fb);
    EXPECT_NEAR(fb.fin_meas_rad[0], 0.75, 1e-12);  // 0.5 * 1 + 0.5 * 0.5

    hal.write_command(2, cmd, 0);
    hal.read_feedback(2, fb);
    EXPECT_NEAR(fb.fin_meas_rad[0], 0.875, 1e-12);
}

// ─────────────────────────────────────────────────────────────────────
// Determinism — two instances driven identically produce identical logs.
// ─────────────────────────────────────────────────────────────────────

TEST(MockServoHal, DeterminismAcrossTwoInstances)
{
    auto drive = [](bridge::MockServoHal& hal,
                    std::vector<bridge::HalFeedback>& fbs) {
        bridge::HalFeedback fb;
        for (uint64_t i = 0; i < 200; ++i) {
            std::array<double, F> cmd = {
                std::sin(double(i) * 0.01),
                std::cos(double(i) * 0.01),
                std::sin(double(i) * 0.02),
                std::cos(double(i) * 0.02)};
            hal.write_command(i, cmd, i * 1000);
            hal.read_feedback(i, fb);
            fbs.push_back(fb);
        }
    };

    bridge::MockServoHal a;
    bridge::MockServoHal b;
    std::vector<bridge::HalFeedback> fbs_a, fbs_b;
    drive(a, fbs_a);
    drive(b, fbs_b);

    ASSERT_EQ(fbs_a.size(), fbs_b.size());
    for (std::size_t k = 0; k < fbs_a.size(); ++k) {
        for (std::size_t i = 0; i < F; ++i) {
            EXPECT_EQ(fbs_a[k].fin_meas_rad[i], fbs_b[k].fin_meas_rad[i]);
            EXPECT_EQ(fbs_a[k].current_a[i],    fbs_b[k].current_a[i]);
            EXPECT_EQ(fbs_a[k].temp_c[i],       fbs_b[k].temp_c[i]);
        }
    }

    auto la = a.snapshot_command_log();
    auto lb = b.snapshot_command_log();
    ASSERT_EQ(la.size(), lb.size());
    for (std::size_t i = 0; i < la.size(); ++i) {
        EXPECT_EQ(la[i].seq,          lb[i].seq);
        EXPECT_EQ(la[i].wall_time_us, lb[i].wall_time_us);
        EXPECT_EQ(la[i].fin_rad,      lb[i].fin_rad);
    }
}
