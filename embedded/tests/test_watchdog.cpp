// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_watchdog.cpp — IWatchdog contract + Mock + Linux behaviour.
// @req SR-HAL-001
// @req SR-FDIR-001

#include <atomic>
#include <chrono>
#include <thread>
#include <gtest/gtest.h>

#include "embedded/hal/hal_factory.hpp"
#include "embedded/mock/mock_watchdog.hpp"
#include "embedded/linux/linux_watchdog.hpp"

using namespace jihad::hal;
using namespace jihad::hal::mock;
using namespace jihad::hal::linux_impl;

// ---------------------------------------------------------------------------
// MockWatchdog — deterministic time-driven coverage.
// ---------------------------------------------------------------------------

TEST(MockWatchdog, RegisterAndKick)
{
    MockWatchdog wd;
    wd.init();
    wd.enable();

    auto slot = wd.register_module("ekf", /*timeout_ms*/100);
    ASSERT_NE(slot, WATCHDOG_INVALID_SLOT);
    EXPECT_EQ(wd.kick(slot), HalStatus::OK);

    auto st = wd.stats(slot);
    EXPECT_EQ(st.kicks, 1u);
    EXPECT_EQ(st.missed_deadlines, 0u);
    EXPECT_EQ(st.timeout_ms, 100u);
}

TEST(MockWatchdog, MissedDeadlineFiresCallbackOnce)
{
    MockWatchdog wd;
    wd.init();
    wd.enable();

    static std::atomic<int> callbacks {0};
    callbacks.store(0);
    auto on_to = [](WatchdogSlot, void*) { callbacks.fetch_add(1); };
    auto slot  = wd.register_module("guidance", /*timeout_ms*/50, on_to, nullptr);

    wd.kick(slot);                 // kick at t=0
    wd.advance_time(40 * 1000);    // 40 ms — within budget
    wd.poll(wd.current_time_us());
    EXPECT_EQ(callbacks.load(), 0);

    wd.advance_time(20 * 1000);    // total 60 ms — overshoot
    wd.poll(wd.current_time_us());
    EXPECT_EQ(callbacks.load(), 1);

    // Polling again without re-kick must NOT spam the callback.
    wd.advance_time(20 * 1000);
    wd.poll(wd.current_time_us());
    EXPECT_EQ(callbacks.load(), 1);

    auto st = wd.stats(slot);
    EXPECT_EQ(st.missed_deadlines, 1u);
}

TEST(MockWatchdog, KickReArmsAfterMiss)
{
    MockWatchdog wd;
    wd.init();
    wd.enable();

    static std::atomic<int> hits {0};
    hits.store(0);
    auto cb = [](WatchdogSlot, void*) { hits.fetch_add(1); };
    auto slot = wd.register_module("ctrl", 50, cb);

    wd.kick(slot);
    wd.advance_time(80 * 1000);    // miss
    wd.poll(wd.current_time_us());
    EXPECT_EQ(hits.load(), 1);

    wd.kick(slot);                 // re-arm
    wd.advance_time(80 * 1000);    // miss again
    wd.poll(wd.current_time_us());
    EXPECT_EQ(hits.load(), 2);
}

TEST(MockWatchdog, DisabledNeverFires)
{
    MockWatchdog wd;
    wd.init();
    static std::atomic<int> hits {0}; hits.store(0);
    auto slot = wd.register_module("alloc", 10,
                                   [](WatchdogSlot, void*) { hits.fetch_add(1); });
    wd.kick(slot);
    wd.advance_time(1'000'000);    // 1 second
    wd.poll(wd.current_time_us());
    EXPECT_EQ(hits.load(), 0);

    wd.enable();
    wd.poll(wd.current_time_us());
    EXPECT_EQ(hits.load(), 1);
}

TEST(MockWatchdog, CapacityIsBounded)
{
    MockWatchdog wd;
    wd.init();
    for (std::size_t i = 0; i < wd.capacity(); ++i) {
        EXPECT_NE(wd.register_module("x", 100), WATCHDOG_INVALID_SLOT);
    }
    EXPECT_EQ(wd.register_module("overflow", 100), WATCHDOG_INVALID_SLOT);
}

// ---------------------------------------------------------------------------
// LinuxWatchdog — exercise the atomic-storage + miss-edge logic.
// ---------------------------------------------------------------------------

TEST(LinuxWatchdog, KickAndPoll)
{
    LinuxWatchdog wd;
    wd.init();
    wd.enable();

    auto slot = wd.register_module("nav", 20);
    ASSERT_NE(slot, WATCHDOG_INVALID_SLOT);
    EXPECT_EQ(wd.kick(slot), HalStatus::OK);

    auto st = wd.stats(slot);
    EXPECT_EQ(st.kicks, 1u);
    EXPECT_EQ(st.missed_deadlines, 0u);
}

TEST(LinuxWatchdog, RealTimeMissedDeadline)
{
    LinuxWatchdog wd;
    wd.init();
    wd.enable();

    static std::atomic<int> hits {0}; hits.store(0);
    auto slot = wd.register_module("rt", /*timeout_ms*/30,
                                   [](WatchdogSlot, void*) { hits.fetch_add(1); });

    wd.kick(slot);
    std::this_thread::sleep_for(std::chrono::milliseconds(80));   // overshoot

    // Poll twice: the second poll must be idempotent (no double-fire).
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    Timestamp now = static_cast<Timestamp>(ts.tv_sec * 1000000ULL + ts.tv_nsec / 1000ULL);
    wd.poll(now);
    wd.poll(now);
    EXPECT_GE(hits.load(), 1);
    EXPECT_LE(hits.load(), 1);
}

TEST(LinuxWatchdog, BackgroundPollerThread)
{
    LinuxWatchdog wd;
    wd.init();
    wd.enable();

    static std::atomic<int> hits {0}; hits.store(0);
    auto slot = wd.register_module("bg", /*timeout_ms*/15,
                                   [](WatchdogSlot, void*) { hits.fetch_add(1); });
    wd.kick(slot);
    wd.start_poller_thread(/*period_ms*/5);

    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    wd.stop_poller_thread();
    EXPECT_GE(hits.load(), 1);   // thread reaped at least one timeout
}

// ---------------------------------------------------------------------------
// Bundle integration — every platform exposes a usable IWatchdog.
// ---------------------------------------------------------------------------

TEST(WatchdogBundle, EveryPlatformProvidesOne)
{
    for (auto pid : {PlatformId::MOCK, PlatformId::LINUX,
                     PlatformId::STM32_F4}) {
        auto b = create_hal(pid);
        ASSERT_NE(b.watchdog.get(), nullptr) << "platform " << static_cast<int>(pid);
        EXPECT_EQ(b.watchdog->init(), HalStatus::OK);
        EXPECT_GE(b.watchdog->capacity(), 4u);
    }
}
