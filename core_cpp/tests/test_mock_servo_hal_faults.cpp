// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_mock_servo_hal_faults.cpp — J-MFI Phase 2.
// Knob-by-knob unit tests for the bench servo fault-injection knobs
// added to MockServoHalConfig::faults. @req SR-BRIDGE-DAEMON-004
//
// CATEGORY: design_only (the mock + its fault knobs never fly).
//
// Each test arms exactly one knob and asserts (a) the documented
// feedback override engages at the scheduled tick, (b) channels other
// than the targeted one stay nominal, and (c) the status byte flips to
// kMockServoFaultInjectedStatus while the fault is active. The
// NoFaultIsBitIdenticalBaseline test pins the Rule #20 guarantee: a
// default-constructed ServoFaultKnobs leaves every feedback field
// byte-identical to the hand-computed nominal model.
//
// Tick convention: the mock's monotonic command counter is the tick
// clock. The read that follows the Nth write_command observes tick == N
// (1-based). A knob with `*_after_tick = K` engages when tick >= K.

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <vector>

#include "jihad/bridge/mock_servo_hal.hpp"

namespace bridge = jihad::bridge;

namespace {

constexpr std::size_t F = bridge::kFinChannels;

std::array<double, F> make_cmd(double v) {
    std::array<double, F> out;
    out.fill(v);
    return out;
}

// Drive `n` write/read pairs with a constant command; return the final
// feedback. After the call the command counter (tick) equals `n`.
bridge::HalFeedback drive(bridge::MockServoHal& hal, int n, double cmd_v) {
    bridge::HalFeedback fb;
    const auto cmd = make_cmd(cmd_v);
    for (int i = 0; i < n; ++i) {
        hal.write_command(static_cast<uint64_t>(i), cmd,
                          static_cast<uint64_t>(i) * 1000);
        hal.read_feedback(static_cast<uint64_t>(i), fb);
    }
    return fb;
}

// One write/read pair at sequence `seq`; returns the feedback.
bridge::HalFeedback step(bridge::MockServoHal& hal, uint64_t seq, double cmd_v) {
    bridge::HalFeedback fb;
    hal.write_command(seq, make_cmd(cmd_v), seq * 1000);
    hal.read_feedback(seq, fb);
    return fb;
}

}  // namespace

// ── 1. NaN injection ─────────────────────────────────────────────────

TEST(MockServoHalFaults, nan_after_2s_propagates_to_feedback)
{
    bridge::MockServoHalConfig cfg;
    cfg.faults.inject_nan         = true;
    cfg.faults.inject_nan_at_tick = 2000;  // 2 s @ 1 kHz
    bridge::MockServoHal hal(cfg);

    // Before the trigger: nominal finite echo, status Ok.
    auto before = drive(hal, 1999, 0.1);   // tick reaches 1999 < 2000
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_TRUE(std::isfinite(before.fin_meas_rad[i]));
    }
    EXPECT_EQ(before.status, 0u);

    // One more pair → tick 2000 ≥ trigger → NaN on every channel.
    auto after = step(hal, 2000, 0.1);
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_TRUE(std::isnan(after.fin_meas_rad[i]));
    }
    EXPECT_EQ(after.status, bridge::kMockServoFaultInjectedStatus);
}

// ── 2. Stuck servo ───────────────────────────────────────────────────

TEST(MockServoHalFaults, stuck_at_value_channel2_after_3s_freezes_position)
{
    bridge::MockServoHalConfig cfg;
    cfg.faults.stuck_at_value  = true;
    cfg.faults.stuck_channel   = 2;
    cfg.faults.stuck_value_rad = 0.6f;
    cfg.faults.stuck_after_tick = 3000;
    bridge::MockServoHal hal(cfg);

    // Before the trigger: channel 2 echoes the command like any other.
    auto before = drive(hal, 2999, 0.1);
    EXPECT_NEAR(before.fin_meas_rad[2], 0.1, 1e-12);
    EXPECT_EQ(before.status, 0u);

    // At tick 3000: channel 2 freezes at 0.6, others still echo.
    auto at = step(hal, 3000, 0.1);
    // stuck_value_rad is a float; anchor expected to the float→double
    // promotion of 0.6f, not the double literal 0.6 (≈2.4e-8 apart).
    EXPECT_NEAR(at.fin_meas_rad[2], static_cast<double>(0.6f), 1e-12);
    EXPECT_NEAR(at.fin_meas_rad[0], 0.1, 1e-12);
    EXPECT_EQ(at.status, bridge::kMockServoFaultInjectedStatus);

    // Commanding a different value does not move the stuck channel.
    auto moved = step(hal, 3001, -0.3);
    EXPECT_NEAR(moved.fin_meas_rad[2], static_cast<double>(0.6f), 1e-12);
    EXPECT_NEAR(moved.fin_meas_rad[1], -0.3, 1e-12);  // unstuck channel echoes
}

// ── 3. Over-current runaway ──────────────────────────────────────────

TEST(MockServoHalFaults, over_current_runaway_channel1_returns_30A)
{
    bridge::MockServoHalConfig cfg;
    cfg.faults.over_current_runaway  = true;
    cfg.faults.over_current_channel  = 1;
    cfg.faults.over_current_amps     = 30.0f;
    cfg.faults.over_current_after_tick = 0;   // immediate
    bridge::MockServoHal hal(cfg);

    auto fb = step(hal, 0, 0.2);
    // Nominal current for the other channels = |0.2| * 0.5 = 0.1 A.
    EXPECT_NEAR(fb.current_a[0], 0.1, 1e-12);
    EXPECT_NEAR(fb.current_a[2], 0.1, 1e-12);
    // Target channel pegged at the over-current value.
    EXPECT_NEAR(fb.current_a[1], 30.0, 1e-9);
    EXPECT_EQ(fb.status, bridge::kMockServoFaultInjectedStatus);
}

// ── 4. Temperature runaway ───────────────────────────────────────────

TEST(MockServoHalFaults, temperature_runaway_channel0_ramps_at_1C_per_tick)
{
    bridge::MockServoHalConfig cfg;
    cfg.faults.temperature_runaway     = true;
    cfg.faults.temp_runaway_channel    = 0;
    cfg.faults.temp_runaway_dC_per_tick = 1.0f;
    cfg.faults.temp_runaway_after_tick = 100;
    bridge::MockServoHal hal(cfg);

    // Drive to tick 150 → 50 ticks past the trigger.
    auto fb = drive(hal, 150, 0.1);
    // Target channel: ambient (25) + 50 * 1.0 = 75 °C.
    EXPECT_NEAR(fb.temp_c[0], 75.0, 1e-9);
    // Non-target channel: nominal ambient + |0.1| * 10 = 26 °C.
    EXPECT_NEAR(fb.temp_c[1], 26.0, 1e-9);
    EXPECT_EQ(fb.status, bridge::kMockServoFaultInjectedStatus);

    // At the trigger tick exactly, ticks_hot == 0 → temp == ambient.
    bridge::MockServoHal hal2(cfg);
    auto at_trigger = drive(hal2, 100, 0.1);
    EXPECT_NEAR(at_trigger.temp_c[0], 25.0, 1e-9);
}

// ── 5. Channel unreachable ───────────────────────────────────────────

TEST(MockServoHalFaults, channel_unreachable_returns_false_for_target)
{
    bridge::MockServoHalConfig cfg;
    cfg.faults.channel_unreachable   = true;
    cfg.faults.unreachable_channel   = 3;
    cfg.faults.unreachable_after_tick = 0;   // immediate
    bridge::MockServoHal hal(cfg);

    auto fb = step(hal, 0, 0.05);
    EXPECT_FALSE(fb.reachable[3]);
    EXPECT_TRUE(fb.reachable[0]);
    EXPECT_TRUE(fb.reachable[1]);
    EXPECT_TRUE(fb.reachable[2]);
    EXPECT_EQ(fb.status, bridge::kMockServoFaultInjectedStatus);
}

// ── 6. Random drop (deterministic, seeded) ───────────────────────────

TEST(MockServoHalFaults, random_drop_with_seed_42_drops_deterministically)
{
    auto mk = [](uint32_t seed) {
        bridge::MockServoHalConfig c;
        c.faults.random_drop      = true;
        c.faults.random_drop_rate = 0.5f;
        c.faults.random_drop_seed = seed;
        return c;
    };

    bridge::MockServoHal a(mk(42));
    bridge::MockServoHal b(mk(42));

    constexpr int N = 500;
    std::vector<double> stream_a(N), stream_b(N);
    int drops = 0;
    for (int i = 0; i < N; ++i) {
        // Strictly increasing command so a held (dropped) tick is visible
        // as fin_meas != command.
        const double cmd_v = static_cast<double>(i);
        auto fa = step(a, static_cast<uint64_t>(i), cmd_v);
        auto fb = step(b, static_cast<uint64_t>(i), cmd_v);
        stream_a[i] = fa.fin_meas_rad[0];
        stream_b[i] = fb.fin_meas_rad[0];
        if (std::fabs(fa.fin_meas_rad[0] - cmd_v) > 1e-9) ++drops;
    }

    // Same seed → byte-identical drop sequence (Rule #20 reproducibility).
    for (int i = 0; i < N; ++i) {
        EXPECT_EQ(stream_a[i], stream_b[i]);
    }
    // Genuinely drops some but not all at rate 0.5 over 500 ticks.
    EXPECT_GT(drops, 0);
    EXPECT_LT(drops, N);

    // A different seed yields a different drop pattern.
    bridge::MockServoHal c(mk(7));
    bool differs = false;
    for (int i = 0; i < N; ++i) {
        auto fc = step(c, static_cast<uint64_t>(i), static_cast<double>(i));
        if (fc.fin_meas_rad[0] != stream_a[i]) { differs = true; }
    }
    EXPECT_TRUE(differs);
}

// ── Rule #20 baseline: default knobs ⇒ byte-identical nominal model ──

TEST(MockServoHalFaults, NoFaultIsBitIdenticalBaseline)
{
    bridge::MockServoHalConfig cfg;   // faults default-off
    cfg.current_per_rad = 0.7;
    cfg.temp_per_rad    = 12.0;
    cfg.ambient_c       = 21.0;
    bridge::MockServoHal hal(cfg);

    bridge::HalFeedback fb;
    for (int i = 0; i < 300; ++i) {
        const double v = std::sin(static_cast<double>(i) * 0.01);
        hal.write_command(static_cast<uint64_t>(i), make_cmd(v),
                          static_cast<uint64_t>(i) * 1000);
        hal.read_feedback(static_cast<uint64_t>(i), fb);
        const double mag = std::fabs(v);
        for (std::size_t k = 0; k < F; ++k) {
            EXPECT_EQ(fb.fin_meas_rad[k], v);              // lag 0 → echo
            EXPECT_EQ(fb.current_a[k],    mag * 0.7);
            EXPECT_EQ(fb.temp_c[k],       21.0 + mag * 12.0);
            EXPECT_TRUE(fb.reachable[k]);
        }
        EXPECT_EQ(fb.status, 0u);
    }
}
