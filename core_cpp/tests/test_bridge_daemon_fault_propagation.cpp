// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_bridge_daemon_fault_propagation.cpp — J-MFI Phase 3.
// Integration: a ServoFaultKnobs fault armed on the MockServoHal must
// survive the BridgeDaemon tick loop and surface in the published
// bv1::ServoFeedbackFrame — the frame every downstream consumer (WS
// relay, /api/bridge/status, the Page-6.4 actuator sweep) reads.
// @req SR-BRIDGE-DAEMON-002 SR-BRIDGE-DAEMON-004
//
// CATEGORY: design_only.
//
// Plan-vs-reality (Rule #38): the J-MFI plan named an `ActuatorVoter`
// raising `ActuatorAnomaly::*` as the Phase-3 integration boundary. No
// such class exists in the codebase — the bench MockServoHal feedback is
// consumed by BridgeDaemon::step (bridge_daemon.cpp), which copies every
// HalFeedback field straight into the outbound ServoFeedbackFrame. That
// frame IS the real integration boundary, so these tests assert the
// fault reaches it. The on-board flight-side voter imagined by the plan lives
// in a different stack (embedded IServo) and is out of scope here.
//
// Tick convention: BridgeDaemon::step pops one command, writes it to the
// HAL, then reads HAL feedback. After K Forward ticks the mock's command
// counter is K, so a knob with `*_after_tick = T` engages in the
// published frame for the tick where the counter reaches T.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <memory>
#include <vector>

#include "jihad/bridge/bridge_daemon.hpp"
#include "jihad/bridge/mock_servo_hal.hpp"

namespace bridge = jihad::bridge;
namespace bv1    = jihad::protocols::bridge::v1;

namespace {

constexpr std::size_t F = bv1::kFinChannels;

bv1::ServoCommandFrame make_cmd(uint64_t seq, double v) {
    bv1::ServoCommandFrame c;
    c.schema_version = bv1::kSchemaVersion;
    c.seq            = seq;
    c.sim_time_us    = seq * 1000;
    c.wall_time_us   = seq * 1000;
    c.mode           = bv1::ControlMode::Auto;
    c.watchdog_ms    = 100;            // stays in Forward with 1 cmd/tick
    c.fin_rad        = {v, v, v, v};
    return c;
}

// Build a daemon owning a MockServoHal configured with `faults`, push N
// commands (seq 1..N, value = seq when ramp==true, else constant cmd_v),
// step N Forward ticks, and return every published feedback frame.
std::vector<bv1::ServoFeedbackFrame>
run(const bridge::ServoFaultKnobs& faults, int n, double cmd_v, bool ramp) {
    bridge::MockServoHalConfig mcfg;
    mcfg.faults = faults;
    auto hal = std::make_unique<bridge::MockServoHal>(mcfg);

    bridge::BridgeDaemonConfig cfg;
    bridge::BridgeDaemon d(cfg, std::move(hal));

    for (int i = 1; i <= n; ++i) {
        const double v = ramp ? static_cast<double>(i) : cmd_v;
        EXPECT_TRUE(d.cmd_ring().try_push(make_cmd(static_cast<uint64_t>(i), v)));
    }
    d.step_n_for_test(static_cast<std::size_t>(n));

    std::vector<bv1::ServoFeedbackFrame> frames;
    bv1::ServoFeedbackFrame fb;
    while (d.fb_ring().try_pop(fb)) frames.push_back(fb);
    return frames;
}

}  // namespace

// ── Baseline: a clean daemon publishes no-fault feedback ─────────────

TEST(BridgeDaemonFaultProp, NoFaultPublishesCleanFeedback)
{
    auto frames = run(bridge::ServoFaultKnobs{}, 5, 0.1, /*ramp=*/false);
    ASSERT_EQ(frames.size(), 5u);
    for (const auto& fb : frames) {
        EXPECT_EQ(fb.status, 0u);
        for (std::size_t i = 0; i < F; ++i) {
            EXPECT_EQ(fb.fin_meas_rad[i], 0.1);
            EXPECT_TRUE(fb.reachable[i]);
        }
    }
}

// ── 1. NaN reaches the published frame ───────────────────────────────

TEST(BridgeDaemonFaultProp, NanFaultReachesFeedbackFrame)
{
    bridge::ServoFaultKnobs f;
    f.inject_nan         = true;
    f.inject_nan_at_tick = 0;   // immediate
    auto frames = run(f, 1, 0.1, false);
    ASSERT_EQ(frames.size(), 1u);
    for (std::size_t i = 0; i < F; ++i) {
        EXPECT_TRUE(std::isnan(frames[0].fin_meas_rad[i]));
    }
    EXPECT_EQ(frames[0].status, bridge::kMockServoFaultInjectedStatus);
}

// ── 2. Stuck (time-triggered) reaches the published frame ────────────

TEST(BridgeDaemonFaultProp, StuckFaultEngagesMidStreamInFeedback)
{
    bridge::ServoFaultKnobs f;
    f.stuck_at_value  = true;
    f.stuck_channel   = 2;
    f.stuck_value_rad = 0.6f;
    f.stuck_after_tick = 3;
    auto frames = run(f, 5, 0.1, false);
    ASSERT_EQ(frames.size(), 5u);
    // Ticks 1,2 (< 3): channel 2 echoes the command.
    EXPECT_NEAR(frames[0].fin_meas_rad[2], 0.1, 1e-12);
    EXPECT_NEAR(frames[1].fin_meas_rad[2], 0.1, 1e-12);
    EXPECT_EQ(frames[1].status, 0u);
    // Ticks 3,4,5 (>= 3): channel 2 frozen, others still echo.
    for (int k = 2; k < 5; ++k) {
        EXPECT_NEAR(frames[k].fin_meas_rad[2], static_cast<double>(0.6f), 1e-12);
        EXPECT_NEAR(frames[k].fin_meas_rad[0], 0.1, 1e-12);
        EXPECT_EQ(frames[k].status, bridge::kMockServoFaultInjectedStatus);
    }
}

// ── 3. Over-current reaches the published frame ──────────────────────

TEST(BridgeDaemonFaultProp, OverCurrentFaultReachesFeedbackFrame)
{
    bridge::ServoFaultKnobs f;
    f.over_current_runaway   = true;
    f.over_current_channel   = 1;
    f.over_current_amps      = 30.0f;
    f.over_current_after_tick = 0;
    auto frames = run(f, 1, 0.2, false);
    ASSERT_EQ(frames.size(), 1u);
    EXPECT_NEAR(frames[0].current_a[1], 30.0, 1e-9);
    EXPECT_NEAR(frames[0].current_a[0], 0.1, 1e-12);   // nominal |0.2|*0.5
    EXPECT_EQ(frames[0].status, bridge::kMockServoFaultInjectedStatus);
}

// ── 4. Temperature runaway reaches the published frame ───────────────

TEST(BridgeDaemonFaultProp, TempRunawayRampsInFeedbackFrame)
{
    bridge::ServoFaultKnobs f;
    f.temperature_runaway     = true;
    f.temp_runaway_channel    = 0;
    f.temp_runaway_dC_per_tick = 1.0f;
    f.temp_runaway_after_tick = 2;
    auto frames = run(f, 5, 0.1, false);
    ASSERT_EQ(frames.size(), 5u);
    // Tick 5: ambient 25 + (5-2)*1 = 28 °C on the target channel.
    EXPECT_NEAR(frames[4].temp_c[0], 28.0, 1e-9);
    EXPECT_NEAR(frames[4].temp_c[1], 26.0, 1e-9);   // nominal 25 + 0.1*10
    EXPECT_EQ(frames[4].status, bridge::kMockServoFaultInjectedStatus);
}

// ── 5. Channel unreachable reaches the published frame ───────────────

TEST(BridgeDaemonFaultProp, UnreachableFaultReachesFeedbackFrame)
{
    bridge::ServoFaultKnobs f;
    f.channel_unreachable   = true;
    f.unreachable_channel   = 3;
    f.unreachable_after_tick = 0;
    auto frames = run(f, 1, 0.05, false);
    ASSERT_EQ(frames.size(), 1u);
    EXPECT_FALSE(frames[0].reachable[3]);
    EXPECT_TRUE(frames[0].reachable[0]);
    EXPECT_EQ(frames[0].status, bridge::kMockServoFaultInjectedStatus);
}

// ── 6. Random drop is deterministic through the daemon ───────────────

TEST(BridgeDaemonFaultProp, RandomDropDeterministicThroughDaemon)
{
    bridge::ServoFaultKnobs f;
    f.random_drop      = true;
    f.random_drop_rate = 0.5f;
    f.random_drop_seed = 42;

    auto a = run(f, 200, 0.0, /*ramp=*/true);
    auto b = run(f, 200, 0.0, /*ramp=*/true);
    ASSERT_EQ(a.size(), 200u);
    ASSERT_EQ(b.size(), 200u);

    int drops = 0;
    for (int i = 0; i < 200; ++i) {
        // command value == seq (ramp); a held value reveals a dropped tick.
        const double expected = static_cast<double>(a[i].seq);
        if (std::fabs(a[i].fin_meas_rad[0] - expected) > 1e-9) ++drops;
        // Same seed → byte-identical published stream (Rule #20).
        EXPECT_EQ(a[i].fin_meas_rad[0], b[i].fin_meas_rad[0]);
        EXPECT_EQ(a[i].status, bridge::kMockServoFaultInjectedStatus);
    }
    EXPECT_GT(drops, 0);
    EXPECT_LT(drops, 200);
}
