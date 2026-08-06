// SPDX-License-Identifier: Apache-2.0
// test_rt_watchdog_logger.cpp — RtWatchdog + RtLogger tests.
// @req SR-AVL-003 @req SR-RES-003

#include <gtest/gtest.h>

#include <atomic>
#include <thread>
#include <vector>

#include "mock/mock_watchdog.hpp"     // from embedded/mock — Phase 6.5
#include "jihad/rt/rt_watchdog.hpp"
#include "jihad/rt/rt_logger.hpp"
#include "jihad/rt/clock.hpp"

using namespace jihad::rt;

// ---------------------------------------------------------------------------
// RtWatchdog
// ---------------------------------------------------------------------------
TEST(RtWatchdog, RegisterAndKick) {
    jihad::hal::mock::MockWatchdog backend;
    RtWatchdog wd(backend);

    ASSERT_TRUE(wd.register_module("control", 100));
    ASSERT_TRUE(wd.register_module("nav",     500));

    // Duplicate name rejected.
    EXPECT_FALSE(wd.register_module("control", 100));

    EXPECT_TRUE(wd.kick("control"));
    EXPECT_TRUE(wd.kick("nav"));
    EXPECT_FALSE(wd.kick("missing"));

    auto s = wd.stats();
    EXPECT_EQ(s.total_kicks, 2u);
}

TEST(RtWatchdog, TimeoutCallback_FiresOnce_DetectionUnder2ms) {
    jihad::hal::mock::MockWatchdog backend;
    RtWatchdog wd(backend);

    std::atomic<int> cb_count {0};
    auto cb = +[](std::string_view name, void* user) {
        auto* c = static_cast<std::atomic<int>*>(user);
        c->fetch_add(1);
        EXPECT_EQ(name, std::string_view("late"));
    };

    ASSERT_TRUE(wd.register_module("late", /*deadline_ms=*/10, cb, &cb_count));
    backend.enable();

    // The mock requires at least one kick before the edge detector arms.
    ASSERT_TRUE(wd.kick("late"));
    wd.poll_all(0);

    // Now drive the virtual clock 11 ms forward — past the 10 ms deadline.
    wd.poll_all(11'000);

    EXPECT_GE(cb_count.load(), 1);
    auto s = wd.stats();
    EXPECT_GE(s.safe_state_events, 1u);

    // SR-AVL-003 — the surfaced miss latency reflects the time elapsed
    // since the last kick at the moment poll detected the miss.
    Duration_us lat = wd.last_miss_latency_us();
    EXPECT_GE(lat, 10'000u);
    EXPECT_LT(lat, 12'000u);
}

// ---------------------------------------------------------------------------
// RtLogger
// ---------------------------------------------------------------------------
namespace {

struct CapturedLog {
    std::vector<std::string> messages;
};

void capturing_sink(const LogRecord& rec, void* user_data) noexcept
{
    auto* cap = static_cast<CapturedLog*>(user_data);
    cap->messages.emplace_back(rec.message);
}

}  // namespace

TEST(RtLogger, EmitDrainRoundTrip) {
    auto& lg = RtLogger::instance();
    lg.set_min_level(LogLevel::TRACE);

    CapturedLog cap;
    lg.set_sink(&capturing_sink, &cap);

    // Drain anything left over from earlier tests.
    while (lg.drain(64) > 0) {}
    cap.messages.clear();

    JIHAD_LOG_INFO("test", "value=%d", 42);
    JIHAD_LOG_WARN("test", "ratio=%.2f", 0.75);
    JIHAD_LOG_ERROR("test", "boom %s", "now");

    size_t drained = lg.drain();
    EXPECT_EQ(drained, 3u);
    ASSERT_EQ(cap.messages.size(), 3u);
    EXPECT_NE(cap.messages[0].find("value=42"),  std::string::npos);
    EXPECT_NE(cap.messages[1].find("ratio=0.75"), std::string::npos);
    EXPECT_NE(cap.messages[2].find("boom now"),   std::string::npos);
}

TEST(RtLogger, MinLevelFiltersBelow) {
    auto& lg = RtLogger::instance();
    CapturedLog cap;
    lg.set_sink(&capturing_sink, &cap);
    lg.set_min_level(LogLevel::WARN);

    while (lg.drain(64) > 0) {}
    cap.messages.clear();

    JIHAD_LOG(LogLevel::DEBUG, "tag", "ignored");
    JIHAD_LOG_INFO("tag", "also ignored");
    JIHAD_LOG_WARN("tag", "kept");

    lg.drain();
    ASSERT_EQ(cap.messages.size(), 1u);
    EXPECT_NE(cap.messages[0].find("kept"), std::string::npos);
}

TEST(RtLogger, OverflowCountsAsDrop) {
    auto& lg = RtLogger::instance();
    lg.set_min_level(LogLevel::TRACE);
    while (lg.drain(8192) > 0) {}

    uint64_t drops_before = lg.dropped_count();
    // Fill the ring beyond capacity.  Capacity = 1024.
    for (size_t i = 0; i < RtLogger::kCapacity * 2; ++i) {
        JIHAD_LOG(LogLevel::TRACE, "f", "%zu", i);
    }
    EXPECT_GT(lg.dropped_count(), drops_before);
    while (lg.drain(8192) > 0) {}
}
