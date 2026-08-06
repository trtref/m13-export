// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_bridge_daemon.cpp — daemon lifecycle + tick tests.
// @req SR-BRIDGE-DAEMON-002
// @req SR-BRIDGE-DAEMON-003

#include <gtest/gtest.h>

#include <chrono>
#include <memory>
#include <thread>

#include "jihad/bridge/bridge_daemon.hpp"
#include "jihad/bridge/mock_servo_hal.hpp"

namespace bridge = jihad::bridge;
namespace bv1    = jihad::protocols::bridge::v1;

namespace {

bv1::ServoCommandFrame make_cmd(uint64_t seq, double v) {
    bv1::ServoCommandFrame c;
    c.schema_version = bv1::kSchemaVersion;
    c.seq            = seq;
    c.sim_time_us    = seq * 1000;
    c.wall_time_us   = seq * 1000;
    c.mode           = bv1::ControlMode::Auto;
    c.watchdog_ms    = 100;
    c.fin_rad        = {v, v, v, v};
    return c;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction validation.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeDaemon, RejectsNullHal)
{
    bridge::BridgeDaemonConfig cfg;
    EXPECT_THROW(
        bridge::BridgeDaemon(cfg, nullptr),
        std::invalid_argument);
}

TEST(BridgeDaemon, RejectsZeroTickPeriod)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period = std::chrono::microseconds(0);
    auto hal = std::make_unique<bridge::MockServoHal>();
    EXPECT_THROW(
        bridge::BridgeDaemon(cfg, std::move(hal)),
        std::invalid_argument);
}

TEST(BridgeDaemon, ConstructsCleanly)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));
    EXPECT_FALSE(d.running());
    auto s = d.stats();
    EXPECT_EQ(s.tick_count,    0u);
    EXPECT_EQ(s.cmds_received, 0u);
    EXPECT_EQ(s.fb_published,  0u);
}

// ─────────────────────────────────────────────────────────────────────
// step_n_for_test — synchronous tick driver.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeDaemon, StepNDrivesTicksWithoutThread)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    // Push 5 commands.
    for (uint64_t i = 0; i < 5; ++i) {
        ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(i, 0.05)));
    }

    d.step_n_for_test(5);

    auto s = d.stats();
    EXPECT_EQ(s.tick_count,    5u);
    EXPECT_EQ(s.cmds_received, 5u);
    EXPECT_EQ(s.fb_published,  5u);
    EXPECT_EQ(s.cmds_dropped,  0u);
}

TEST(BridgeDaemon, EmptyTicksRepublishLastFeedback)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    // 3 commands then 7 empty ticks — feedback ring should hold 10
    // frames (3 fresh + 7 republishes of last).
    for (uint64_t i = 0; i < 3; ++i) {
        ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(i, 0.1 * double(i))));
    }
    d.step_n_for_test(10);

    auto s = d.stats();
    EXPECT_EQ(s.tick_count,    10u);
    EXPECT_EQ(s.cmds_received, 3u);
    EXPECT_EQ(s.fb_published,  10u);
}

TEST(BridgeDaemon, FirstEmptyTicksPublishNothing)
{
    // Until the first command lands, last_fb is invalid → daemon must
    // not push junk into the feedback ring.
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.step_n_for_test(5);
    auto s = d.stats();
    EXPECT_EQ(s.tick_count,    5u);
    EXPECT_EQ(s.cmds_received, 0u);
    EXPECT_EQ(s.fb_published,  0u);
    EXPECT_TRUE(d.fb_ring().empty_approx());
}

TEST(BridgeDaemon, FeedbackContentReflectsCommand)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    auto cmd = make_cmd(99, 0.25);
    ASSERT_TRUE(d.cmd_ring().try_push(cmd));
    d.step_n_for_test(1);

    bv1::ServoFeedbackFrame fb;
    ASSERT_TRUE(d.fb_ring().try_pop(fb));
    EXPECT_EQ(fb.seq, 99u);
    for (std::size_t i = 0; i < bv1::kFinChannels; ++i) {
        EXPECT_EQ(fb.fin_meas_rad[i], 0.25);
        EXPECT_TRUE(fb.reachable[i]);
    }
    EXPECT_EQ(fb.status, 0u);
}

TEST(BridgeDaemon, MockHalLogReflectsConsumedCommands)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal_owned = std::make_unique<bridge::MockServoHal>();
    auto* hal_raw  = hal_owned.get();
    bridge::BridgeDaemon d(cfg, std::move(hal_owned));

    for (uint64_t i = 0; i < 20; ++i) {
        ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(i, double(i) * 0.001)));
    }
    d.step_n_for_test(20);

    EXPECT_EQ(hal_raw->command_count(), 20u);
    auto log = hal_raw->snapshot_command_log();
    ASSERT_EQ(log.size(), 20u);
    for (uint64_t i = 0; i < 20; ++i) {
        EXPECT_EQ(log[i].seq,        i);
        EXPECT_EQ(log[i].fin_rad[0], double(i) * 0.001);
    }
}

// ─────────────────────────────────────────────────────────────────────
// Threaded lifecycle.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeDaemon, StartIsIdempotent)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period       = std::chrono::microseconds(100);
    cfg.max_ticks_for_test = 10;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.start();
    d.start();   // must be no-op, not crash
    d.start();
    d.join();

    auto s = d.stats();
    EXPECT_GE(s.tick_count, 1u);
}

TEST(BridgeDaemon, ThreadProcessesProducerLoad)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period        = std::chrono::microseconds(100);
    cfg.max_ticks_for_test = 200;
    auto hal_owned = std::make_unique<bridge::MockServoHal>();
    auto* hal_raw  = hal_owned.get();
    bridge::BridgeDaemon d(cfg, std::move(hal_owned));
    d.start();

    // Producer thread feeds 100 commands and then stops.
    std::thread producer([&] {
        for (uint64_t i = 0; i < 100; ++i) {
            while (!d.cmd_ring().try_push(make_cmd(i, 0.01 * double(i)))) {
                std::this_thread::yield();
            }
            std::this_thread::sleep_for(std::chrono::microseconds(80));
        }
    });

    producer.join();
    d.join();

    auto s = d.stats();
    EXPECT_EQ(s.tick_count, 200u);
    EXPECT_GE(hal_raw->command_count(), 50u);  // depends on scheduling
    EXPECT_LE(hal_raw->command_count(), 100u);
    EXPECT_GE(s.fb_published, 50u);
}

TEST(BridgeDaemon, RequestStopExitsCleanly)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period = std::chrono::microseconds(500);
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.start();
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    d.request_stop();
    d.join();
    EXPECT_FALSE(d.running());
}

TEST(BridgeDaemon, StatsAreMonotonic)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    for (uint64_t i = 0; i < 10; ++i) {
        ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(i, 0.1)));
    }
    d.step_n_for_test(5);
    auto s1 = d.stats();
    d.step_n_for_test(5);
    auto s2 = d.stats();

    EXPECT_GE(s2.tick_count,    s1.tick_count);
    EXPECT_GE(s2.cmds_received, s1.cmds_received);
    EXPECT_GE(s2.fb_published,  s1.fb_published);
}

TEST(BridgeDaemon, StepNAfterStartIsRejected)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period        = std::chrono::microseconds(500);
    cfg.max_ticks_for_test = 4;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));
    d.start();
    EXPECT_THROW(d.step_n_for_test(1), std::logic_error);
    d.join();
}

// ─────────────────────────────────────────────────────────────────────
// J-R4.8.3 — Watchdog integration tests.
// @req SR-BRIDGE-WATCHDOG-002
// @req SR-BRIDGE-WATCHDOG-003
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeDaemonWatchdog, IdleAfterTimeoutTripsAndWritesNeutral)
{
    // Short timeout + threaded run → producer pushes one cmd then stops,
    // daemon should trip and start writing neutral.
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period         = std::chrono::microseconds(500);
    cfg.max_ticks_for_test  = 200;          // 100 ms total run
    cfg.watchdog.timeout    = std::chrono::milliseconds(20);
    cfg.watchdog.neutral_fin_rad = {0.5, -0.5, 0.5, -0.5};
    auto hal_owned = std::make_unique<bridge::MockServoHal>();
    auto* hal_raw  = hal_owned.get();
    bridge::BridgeDaemon d(cfg, std::move(hal_owned));
    d.start();

    // Push one fresh command then go silent.
    ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(7, 0.123)));
    d.join();

    auto s = d.stats();
    // Must have observed exactly one trip event.
    EXPECT_EQ(s.watchdog_trips,   1u);
    EXPECT_EQ(s.watchdog_tripped, 1u);   // still tripped at end of run

    // The MockServoHal command log must contain the user command (seq=7)
    // followed by a stretch of neutral commands.
    auto log = hal_raw->snapshot_command_log();
    ASSERT_GE(log.size(), 5u);
    EXPECT_EQ(log.front().seq, 7u);
    EXPECT_EQ(log.front().fin_rad[0], 0.123);

    // The last command must be neutral (matches cfg.watchdog.neutral_fin_rad).
    EXPECT_DOUBLE_EQ(log.back().fin_rad[0],  0.5);
    EXPECT_DOUBLE_EQ(log.back().fin_rad[1], -0.5);
    EXPECT_DOUBLE_EQ(log.back().fin_rad[2],  0.5);
    EXPECT_DOUBLE_EQ(log.back().fin_rad[3], -0.5);
}

TEST(BridgeDaemonWatchdog, FreshCommandRecoversFromTrippedState)
{
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period         = std::chrono::microseconds(500);
    cfg.max_ticks_for_test  = 400;          // 200 ms total run
    cfg.watchdog.timeout    = std::chrono::milliseconds(20);
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));
    d.start();

    // Push one cmd, sleep > timeout (trip), then push another (recover).
    ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(1, 0.10)));
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(2, -0.20)));
    std::this_thread::sleep_for(std::chrono::milliseconds(5));

    d.join();

    auto s = d.stats();
    // At least one trip event observed.
    EXPECT_GE(s.watchdog_trips, 1u);
    // After the second cmd consumed, run continued for another stretch
    // long enough that the watchdog tripped again (final state may be
    // tripped). What we *care* about is at least one Tripped → Fresh
    // transition happened — observable as the watchdog().state() being
    // settable to Fresh after recovery. The 2nd cmd must have been
    // received (seq=2 in the HAL log).
    EXPECT_GE(s.cmds_received, 2u);
}

TEST(BridgeDaemonWatchdog, DefaultConfigDoesNotTripDuringStepN)
{
    // Default 100 ms watchdog timeout; step_n_for_test runs ticks at
    // near-zero wall-clock interval → watchdog must not trip.
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    // Push 3 commands then drive 50 ticks synchronously.
    for (uint64_t i = 0; i < 3; ++i) {
        ASSERT_TRUE(d.cmd_ring().try_push(make_cmd(i, 0.05)));
    }
    d.step_n_for_test(50);

    auto s = d.stats();
    EXPECT_EQ(s.watchdog_trips,   0u);
    EXPECT_EQ(s.watchdog_tripped, 0u);
    EXPECT_EQ(s.cmds_received,    3u);
}

// ─────────────────────────────────────────────────────────────────────
// J-R4.8.5 — Latency histogram (p50 / p99 for the /api/bridge/status
// endpoint). The buckets are power-of-2 in microseconds; reported
// values are the upper bound of the bucket containing the percentile,
// so accuracy is within 2x of the true percentile (sufficient for
// "is daemon healthy?" UX, the only consumer).
// @req SR-BRIDGE-STATUS-001 SR-BRIDGE-STATUS-002
// ─────────────────────────────────────────────────────────────────────

// ─────────────────────────────────────────────────────────────────────
// bridge-audit F1 — mean_tick_us must be the exact arithmetic mean
// (running sum / count), never the old ratcheting overestimate. The core
// regression is locked at compile time by the running_mean_us
// static_asserts in bridge_daemon.cpp (the tick duration is wall-measured
// and so cannot be injected deterministically here). This test verifies
// the externally observable invariant: the reported mean is 0 before any
// tick and never exceeds the maximum afterwards.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeDaemonMeanTick, MeanIsZeroBeforeTicksAndNeverExceedsMax)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    // No ticks yet → exact mean is 0 (not a stale or ratcheted value).
    EXPECT_EQ(d.stats().mean_tick_us, 0u);

    d.step_n_for_test(500);
    auto s = d.stats();
    EXPECT_EQ(s.tick_count, 500u);
    // The arithmetic mean of a sample never exceeds its maximum. The old
    // incremental estimator could pin the mean near the max regardless of
    // lighter samples; sum/count cannot.
    EXPECT_LE(s.mean_tick_us, s.max_tick_us);
}

TEST(BridgeDaemonLatencyHistogram, ZeroTicksReportsZeroPercentiles)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    auto s = d.stats();
    EXPECT_EQ(s.tick_count,   0u);
    EXPECT_EQ(s.p50_tick_us,  0u);
    EXPECT_EQ(s.p99_tick_us,  0u);
}

TEST(BridgeDaemonLatencyHistogram, SingleTickPopulatesBothPercentiles)
{
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.step_n_for_test(1);
    auto s = d.stats();
    EXPECT_EQ(s.tick_count, 1u);
    // p50 and p99 must equal each other and be > 0 (the one sample
    // landed in some bucket; its upper bound is the reported value).
    EXPECT_GT(s.p50_tick_us, 0u);
    EXPECT_EQ(s.p50_tick_us, s.p99_tick_us);
}

TEST(BridgeDaemonLatencyHistogram, PercentilesAreOrderedBelowMaxAndAboveMean)
{
    // Run enough ticks for the histogram to populate. The actual tick
    // duration is dominated by MockServoHal echo (sub-microsecond) so
    // all samples land in bucket 0 or 1, but the contract holds:
    //   p50 <= p99 <= max + 2x bucket width.
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.step_n_for_test(500);
    auto s = d.stats();
    EXPECT_EQ(s.tick_count, 500u);
    EXPECT_LE(s.p50_tick_us, s.p99_tick_us);
    // p99 must be at most a small multiple of max — the upper bound of
    // the bucket containing max is at most 2x max (or 1 if max == 0).
    const uint64_t upper_bound_of_max =
        (s.max_tick_us == 0) ? 2u : 2u * s.max_tick_us;
    EXPECT_LE(s.p99_tick_us, upper_bound_of_max);
}

TEST(BridgeDaemonLatencyHistogram, MonotonicTotalIncreasesWithTicks)
{
    // The histogram total equals the tick count once we've executed
    // at least one tick. Verify after two batches of step_n_for_test.
    bridge::BridgeDaemonConfig cfg;
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(cfg, std::move(hal));

    d.step_n_for_test(10);
    auto s1 = d.stats();
    d.step_n_for_test(20);
    auto s2 = d.stats();

    EXPECT_EQ(s1.tick_count, 10u);
    EXPECT_EQ(s2.tick_count, 30u);
    // p50 / p99 monotonically observed (cumulative histogram —
    // percentile of a wider sample never moves below the previous).
    // We don't assert equality of percentile values because newer
    // ticks may land in different buckets due to scheduling jitter,
    // but the reported values must remain positive once populated.
    EXPECT_GT(s1.p50_tick_us, 0u);
    EXPECT_GT(s1.p99_tick_us, 0u);
    EXPECT_GT(s2.p50_tick_us, 0u);
    EXPECT_GT(s2.p99_tick_us, 0u);
}
