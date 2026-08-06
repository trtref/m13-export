// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_watchdog.cpp — Bridge watchdog state-machine tests.
// @req SR-BRIDGE-WATCHDOG-001
// @req SR-BRIDGE-WATCHDOG-002

#include <gtest/gtest.h>

#include <array>
#include <cstdint>

#include "jihad/bridge/watchdog.hpp"

namespace bridge = jihad::bridge;

namespace {

bridge::WatchdogConfig make_cfg(uint64_t timeout_ms) {
    bridge::WatchdogConfig cfg;
    cfg.timeout = std::chrono::milliseconds(timeout_ms);
    return cfg;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, DefaultsAre100msTimeoutAndZeroNeutral)
{
    bridge::Watchdog wd(bridge::WatchdogConfig{});
    EXPECT_EQ(wd.timeout_us(), 100'000u);   // 100 ms
    for (std::size_t i = 0; i < bridge::kFinChannels; ++i) {
        EXPECT_EQ(wd.neutral()[i], 0.0);
    }
    EXPECT_EQ(wd.state(),      bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.trip_count(), 0u);
    EXPECT_EQ(wd.last_command_us(), 0u);
}

TEST(Watchdog, ConfigurableTimeout)
{
    bridge::Watchdog wd(make_cfg(50));
    EXPECT_EQ(wd.timeout_us(), 50'000u);
}

TEST(Watchdog, ConfigurableNeutral)
{
    bridge::WatchdogConfig cfg;
    cfg.neutral_fin_rad = {0.05, -0.10, 0.20, -0.30};
    bridge::Watchdog wd(cfg);
    EXPECT_DOUBLE_EQ(wd.neutral()[0],  0.05);
    EXPECT_DOUBLE_EQ(wd.neutral()[1], -0.10);
    EXPECT_DOUBLE_EQ(wd.neutral()[2],  0.20);
    EXPECT_DOUBLE_EQ(wd.neutral()[3], -0.30);
}

// ─────────────────────────────────────────────────────────────────────
// Lazy init — first observe seeds last_command_us.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, FirstObserveWithFreshSeedsClockAndForwards)
{
    bridge::Watchdog wd(make_cfg(100));
    auto a = wd.observe(true, 1'000);
    EXPECT_EQ(a, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.last_command_us(), 1'000u);
    EXPECT_EQ(wd.trip_count(), 0u);
}

TEST(Watchdog, FirstObserveWithoutFreshAlsoSeedsAndForwardsAsGrace)
{
    bridge::Watchdog wd(make_cfg(100));
    auto a = wd.observe(false, 5'000);
    // Grace period: first tick can never trip.
    EXPECT_EQ(a, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.last_command_us(), 5'000u);
}

TEST(Watchdog, ZeroNowIsAcceptedWithoutFalseTrip)
{
    // Two consecutive calls with now_us == 0 (e.g. steady_clock
    // truncated to integer µs returns the same sample on rapid calls)
    // must not produce an unsigned-underflow false-trip.  We use a
    // separate `initialized_` flag instead of treating last == 0 as
    // sentinel; subsequent zero-delta observations stay Forward.
    bridge::Watchdog wd(make_cfg(100));
    auto a0 = wd.observe(false, 0);
    auto a1 = wd.observe(false, 0);   // same wall_us as previous call
    auto a2 = wd.observe(false, 0);
    EXPECT_EQ(a0, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(a1, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(a2, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.trip_count(), 0u);
    EXPECT_EQ(wd.last_command_us(), 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Steady-state Fresh — fresh commands keep refreshing.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, FreshCommandsKeepStateFreshAndUpdateTimer)
{
    bridge::Watchdog wd(make_cfg(100));
    wd.observe(true, 1'000);
    wd.observe(true, 50'000);
    wd.observe(true, 99'000);
    wd.observe(true, 198'000);   // exactly 99 ms gap — still ≤ 100 ms
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.last_command_us(), 198'000u);
    EXPECT_EQ(wd.trip_count(), 0u);
}

TEST(Watchdog, NoFreshWithinTimeoutWindowStaysFresh)
{
    bridge::Watchdog wd(make_cfg(100));
    wd.observe(true, 1'000);
    auto a = wd.observe(false, 100'000);  // 99 ms gap < 100 ms
    EXPECT_EQ(a, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    EXPECT_EQ(wd.trip_count(), 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Trip — fresh=false beyond timeout.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, NoFreshAfterTimeoutTripsAndOverrides)
{
    bridge::Watchdog wd(make_cfg(100));
    wd.observe(true, 1'000);
    auto a = wd.observe(false, 1'000 + 100'001);  // 100.001 ms gap
    EXPECT_EQ(a, bridge::Watchdog::Action::Override);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Tripped);
    EXPECT_EQ(wd.trip_count(), 1u);
}

TEST(Watchdog, OnlyOneTripOverContinuousIdle)
{
    bridge::Watchdog wd(make_cfg(50));
    wd.observe(true, 1'000);
    // 10 idle ticks at increasing time → only one rising edge.
    for (int i = 0; i < 10; ++i) {
        const uint64_t t = 1'000 + 100'000ull + 1'000ull * i;
        wd.observe(false, t);
    }
    EXPECT_EQ(wd.trip_count(), 1u);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Tripped);
}

TEST(Watchdog, ConsecutiveFreshAfterTripCountsAsRecovery)
{
    bridge::Watchdog wd(make_cfg(50));
    wd.observe(true,  1'000);
    wd.observe(false, 60'000);                  // trip
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Tripped);

    wd.observe(true,  61'000);                  // recovery
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
    // Recovery does NOT increment trip_count.
    EXPECT_EQ(wd.trip_count(), 1u);
}

TEST(Watchdog, TripFreshTripCountsTwo)
{
    bridge::Watchdog wd(make_cfg(50));
    wd.observe(true,  1'000);
    wd.observe(false, 60'000);                  // trip 1
    wd.observe(true,  61'000);                  // recover
    wd.observe(false, 130'000);                 // trip 2
    EXPECT_EQ(wd.trip_count(), 2u);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Tripped);
}

// ─────────────────────────────────────────────────────────────────────
// Boundary — exactly at timeout is treated as in-window (≤, not <).
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, ExactTimeoutBoundaryIsForward)
{
    bridge::Watchdog wd(make_cfg(100));
    wd.observe(true, 1'000);
    // Age exactly 100 ms == timeout, condition is `> timeout` so still Forward.
    auto a = wd.observe(false, 1'000 + 100'000);
    EXPECT_EQ(a, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);
}

TEST(Watchdog, OneMicrosecondPastTimeoutTrips)
{
    bridge::Watchdog wd(make_cfg(100));
    wd.observe(true, 1'000);
    auto a = wd.observe(false, 1'000 + 100'001);
    EXPECT_EQ(a, bridge::Watchdog::Action::Override);
}

// ─────────────────────────────────────────────────────────────────────
// Determinism — two watchdogs with identical config + trace match.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, DeterminismAcrossTwoInstances)
{
    bridge::Watchdog a(make_cfg(50));
    bridge::Watchdog b(make_cfg(50));

    struct Step { bool fresh; uint64_t t; };
    const std::array<Step, 12> trace = {{
        {true,  1'000},
        {false, 10'000},
        {false, 30'000},
        {false, 60'000},   // trip
        {false, 70'000},
        {true,  80'000},   // recover
        {true,  90'000},
        {false, 100'000},
        {false, 200'000},  // trip again
        {true,  210'000},
        {false, 270'000},  // trip 3
        {false, 280'000},
    }};

    for (auto step : trace) {
        const auto aa = a.observe(step.fresh, step.t);
        const auto ab = b.observe(step.fresh, step.t);
        EXPECT_EQ(aa, ab);
        EXPECT_EQ(a.state(),      b.state());
        EXPECT_EQ(a.trip_count(), b.trip_count());
        EXPECT_EQ(a.last_command_us(), b.last_command_us());
    }
    EXPECT_EQ(a.trip_count(), 3u);
}

// ─────────────────────────────────────────────────────────────────────
// reset_for_test rewinds back to lazy-init sentinel.
// ─────────────────────────────────────────────────────────────────────

TEST(Watchdog, ResetForTestRewindsState)
{
    bridge::Watchdog wd(make_cfg(50));
    wd.observe(true,  1'000);
    wd.observe(false, 60'000);  // trip
    EXPECT_EQ(wd.trip_count(), 1u);

    wd.reset_for_test();
    EXPECT_EQ(wd.last_command_us(), 0u);
    EXPECT_EQ(wd.trip_count(),      0u);
    EXPECT_EQ(wd.state(), bridge::Watchdog::State::Fresh);

    // After reset, observe behaves as a fresh ctor.
    auto a = wd.observe(false, 999'999);
    EXPECT_EQ(a, bridge::Watchdog::Action::Forward);
    EXPECT_EQ(wd.last_command_us(), 999'999u);
}
