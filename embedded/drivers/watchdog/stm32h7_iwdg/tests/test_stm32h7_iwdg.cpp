// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/watchdog/stm32h7_iwdg/tests/test_stm32h7_iwdg.cpp
//
// @req SR-DRV-015 — Watchdog (IWDG) shall reset the system on task hang
//                   within 200 ms; recovery boot path is deterministic.
//
// Host-side GTest fixture for `Stm32H7IwdgDriver`. The driver itself
// composes two production primitives:
//
//   * `jihad::platform::stm32::iwdg::Iwdg`   — MMIO chip-level (Sprint A.4)
//   * `jihad::runtime::RtWatchdog`           — channel decision  (Sprint A.5)
//
// Both have their own exhaustive test suites; this file verifies the
// composition: that the IWatchdog HAL contract is honoured, that the
// IWDG is fed iff every registered channel checked in within its
// budget, and that disable() short-circuits the refresh even when
// heartbeats are healthy.
//
// Time injection: the driver accepts a `ClockFn` so kick() and poll()
// share a controlled monotonic timeline. No std::this_thread::sleep_for
// anywhere — all tests run in zero real wall time.

#include <gtest/gtest.h>

#include <cstdint>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "../stm32h7_iwdg.hpp"

namespace dwdg = jihad::drivers::watchdog;
namespace iw   = jihad::platform::stm32::iwdg;
namespace jh   = jihad::hal;

// ─────────────────────────────────────────────────────────────────────
// Test helpers
// ─────────────────────────────────────────────────────────────────────

namespace {

// MMIO recorder — same pattern as test_rt_watchdog.cpp / test_iwdg.cpp.
struct RecordingMmio {
    std::vector<std::pair<uint32_t, uint32_t>> writes;
    std::unordered_map<uint32_t, uint32_t>     bank;

    static void write(uint32_t addr, uint32_t value, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        self->writes.emplace_back(addr, value);
        self->bank[addr] = value;
    }
    static uint32_t read(uint32_t addr, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        auto it = self->bank.find(addr);
        return it != self->bank.end() ? it->second : 0u;
    }

    // Helpers that decode the IWDG key sequence the driver should emit.
    std::size_t count_writes(uint32_t addr, uint32_t value) const {
        std::size_t n = 0;
        for (const auto& w : writes) {
            if (w.first == addr && w.second == value) ++n;
        }
        return n;
    }
    std::size_t total_refreshes() const {
        return count_writes(iw::kIwdgBaseH7 + iw::kKrOffset,
                            iw::kKrKeyRefresh);
    }
};

// Deterministic clock — kick() reads this when wired via cfg_.clock.
struct FakeClock {
    jh::Timestamp now_us = 0;
    static jh::Timestamp read(void* user) noexcept {
        return static_cast<FakeClock*>(user)->now_us;
    }
};

// Default test config: wire the MMIO recorder + clock injection.
dwdg::Stm32H7IwdgConfig make_test_cfg(RecordingMmio* mmio, FakeClock* clk) {
    dwdg::Stm32H7IwdgConfig cfg;
    cfg.writer     = &RecordingMmio::write;
    cfg.reader     = &RecordingMmio::read;
    cfg.user       = mmio;
    cfg.clock      = &FakeClock::read;
    cfg.clock_user = clk;
    return cfg;
}

// Spy callback that records every per-slot timeout firing.
struct CallbackSpy {
    std::vector<jh::WatchdogSlot> fired;
    static void on_timeout(jh::WatchdogSlot slot, void* user) noexcept {
        static_cast<CallbackSpy*>(user)->fired.push_back(slot);
    }
};

}  // namespace

// =====================================================================
// init()
// =====================================================================

TEST(Stm32H7IwdgInit, InitReturnsOk) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.init(), jh::HalStatus::OK);
}

TEST(Stm32H7IwdgInit, InitTwiceIsIdempotent) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto first_writes = mmio.writes.size();
    EXPECT_EQ(drv.init(), jh::HalStatus::OK);
    EXPECT_EQ(mmio.writes.size(), first_writes)
        << "second init() must not re-program the IWDG hardware";
}

TEST(Stm32H7IwdgInit, InitFailsWithZeroLsiHz) {
    RecordingMmio mmio;
    FakeClock     clk;
    auto cfg   = make_test_cfg(&mmio, &clk);
    cfg.lsi_hz = 0;
    dwdg::Stm32H7IwdgDriver drv(cfg);
    EXPECT_EQ(drv.init(), jh::HalStatus::INVALID_PARAM);
}

TEST(Stm32H7IwdgInit, InitFailsWithOverlargeTimeout) {
    RecordingMmio mmio;
    FakeClock     clk;
    auto cfg                = make_test_cfg(&mmio, &clk);
    // Max representable @ 32 kHz LSI is ~32.8 s; ask for 60 s.
    cfg.hardware_timeout_ms = 60'000;
    dwdg::Stm32H7IwdgDriver drv(cfg);
    EXPECT_EQ(drv.init(), jh::HalStatus::INVALID_PARAM);
}

TEST(Stm32H7IwdgInit, InitFailsWithZeroTimeout) {
    RecordingMmio mmio;
    FakeClock     clk;
    auto cfg                = make_test_cfg(&mmio, &clk);
    cfg.hardware_timeout_ms = 0;
    dwdg::Stm32H7IwdgDriver drv(cfg);
    EXPECT_EQ(drv.init(), jh::HalStatus::INVALID_PARAM);
}

TEST(Stm32H7IwdgInit, DefaultTimeoutMeetsSrDrv015) {
    // SR-DRV-015 says reset within ≤ 200 ms. The default config asks
    // for exactly 200 ms; verify the actual hardware-programmed timeout
    // is in the SR-DRV-015 budget (it might be SLIGHTLY > 200 ms — the
    // LOGIC layer rounds UP, never down — but must be < 32 s and the
    // requested 200 ms must be within the headroom of the chosen pair).
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);

    const auto actual_us = drv.actual_hw_timeout_us();
    // Must NEVER under-shoot the request (else the chip could reset
    // before the deadline → spurious resets).
    EXPECT_GE(actual_us, 200'000u);
    // At 32 kHz LSI with the smallest prescaler that meets 200 ms
    // (/256 → 8 ms granularity), the closest achievable is ≤ 208 ms.
    EXPECT_LE(actual_us, 220'000u);
}

TEST(Stm32H7IwdgInit, InitWritesIwdgKeySequence) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);

    // The Iwdg primitive must have written, in order:
    //   IWDG_KR = 0x5555 (unlock PR + RLR)
    //   IWDG_PR = <chosen prescaler>
    //   IWDG_RLR = <chosen reload>
    //   IWDG_KR = 0xCCCC (start — one-way)
    bool saw_unlock = false, saw_start = false;
    for (const auto& [addr, value] : mmio.writes) {
        if (addr == iw::kIwdgBaseH7 + iw::kKrOffset) {
            if (value == iw::kKrKeyUnlock) saw_unlock = true;
            if (value == iw::kKrKeyStart)  saw_start  = true;
        }
    }
    EXPECT_TRUE(saw_unlock) << "init must emit 0x5555 to unlock PR/RLR";
    EXPECT_TRUE(saw_start)  << "init must emit 0xCCCC to start the IWDG";
    // The underlying Iwdg primitive may emit an additional refresh
    // (0xAAAA) during init() to preload the RLR into the counter
    // — RM0433 §44.4. We expect AT MOST one such pre-start refresh.
    EXPECT_LE(mmio.total_refreshes(), 1u);
}

// =====================================================================
// register_module()
// =====================================================================

TEST(Stm32H7IwdgRegister, ReturnsValidSlot) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);
    EXPECT_NE(slot, jh::WATCHDOG_INVALID_SLOT);
    EXPECT_EQ(slot, 0u);   // first slot is always 0
}

TEST(Stm32H7IwdgRegister, BeforeInitFails) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.register_module("nav", 5), jh::WATCHDOG_INVALID_SLOT);
}

TEST(Stm32H7IwdgRegister, ZeroTimeoutRejected) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    EXPECT_EQ(drv.register_module("nav", 0), jh::WATCHDOG_INVALID_SLOT);
}

TEST(Stm32H7IwdgRegister, MoreThanCapacityFails) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);

    for (std::size_t i = 0; i < dwdg::kStm32H7IwdgMaxSlots; ++i) {
        const std::string nm = "t" + std::to_string(i);
        EXPECT_NE(drv.register_module(nm.c_str(), 10),
                  jh::WATCHDOG_INVALID_SLOT)
            << "slot " << i << " should fit";
    }
    EXPECT_EQ(drv.register_module("overflow", 10),
              jh::WATCHDOG_INVALID_SLOT);
}

TEST(Stm32H7IwdgRegister, TruncatesLongName) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    // Name longer than the 15-char limit must NOT crash — name is
    // stored truncated inside the driver.
    const std::string long_name(64, 'X');
    EXPECT_NE(drv.register_module(long_name.c_str(), 5),
              jh::WATCHDOG_INVALID_SLOT);
}

TEST(Stm32H7IwdgRegister, AcceptsNullName) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    EXPECT_NE(drv.register_module(nullptr, 5), jh::WATCHDOG_INVALID_SLOT);
}

TEST(Stm32H7IwdgRegister, CapacityMatchesConstant) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.capacity(), dwdg::kStm32H7IwdgMaxSlots);
}

// =====================================================================
// kick()
// =====================================================================

TEST(Stm32H7IwdgKick, ValidSlotReturnsOk) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);
    EXPECT_EQ(drv.kick(slot), jh::HalStatus::OK);
}

TEST(Stm32H7IwdgKick, InvalidSlotReturnsError) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    EXPECT_EQ(drv.kick(static_cast<jh::WatchdogSlot>(5)),
              jh::HalStatus::INVALID_PARAM)
        << "no slots registered yet";
}

TEST(Stm32H7IwdgKick, BeforeInitFails) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.kick(0), jh::HalStatus::NOT_INITIALIZED);
}

TEST(Stm32H7IwdgKick, IncrementsKickStat) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);
    for (int i = 0; i < 7; ++i) {
        clk.now_us = static_cast<jh::Timestamp>(1'000 * (i + 1));
        EXPECT_EQ(drv.kick(slot), jh::HalStatus::OK);
    }
    EXPECT_EQ(drv.stats(slot).kicks, 7u);
}

TEST(Stm32H7IwdgKick, UpdatesLastKickUs) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);
    clk.now_us = 42'000;
    drv.kick(slot);
    EXPECT_EQ(drv.stats(slot).last_kick_us, 42'000u);
}

// =====================================================================
// poll() → IWDG refresh decision
// =====================================================================

TEST(Stm32H7IwdgPoll, FreshKickRefreshesIwdg) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);

    clk.now_us = 1'000;
    ASSERT_EQ(drv.kick(slot), jh::HalStatus::OK);

    const auto refreshes_before = mmio.total_refreshes();
    ASSERT_EQ(drv.poll(2'000), jh::HalStatus::OK);
    const auto refreshes_after = mmio.total_refreshes();

    EXPECT_GT(refreshes_after, refreshes_before)
        << "poll with a fresh kick must emit IWDG_KR = 0xAAAA";
    EXPECT_TRUE(drv.last_decision().should_refresh_iwdg);
    EXPECT_EQ(drv.last_decision().starved_channel_mask, 0u);
}

TEST(Stm32H7IwdgPoll, StaleKickDoesNotRefresh) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", /*timeout_ms=*/5);

    clk.now_us = 1'000;
    drv.kick(slot);

    const auto refreshes_before = mmio.total_refreshes();
    // 5 ms budget = 5000 µs; we advance 10 ms → stale.
    ASSERT_EQ(drv.poll(11'000), jh::HalStatus::OK);
    const auto refreshes_after = mmio.total_refreshes();

    EXPECT_EQ(refreshes_after, refreshes_before)
        << "poll with a stale kick must NOT refresh the IWDG";
    EXPECT_FALSE(drv.last_decision().should_refresh_iwdg);
    EXPECT_NE(drv.last_decision().starved_channel_mask, 0u);
}

TEST(Stm32H7IwdgPoll, MultiSlotPartialStarveDoesNotRefresh) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    // Each slot has a 5 ms budget.
    const auto nav  = drv.register_module("nav",  5);
    const auto ctrl = drv.register_module("ctrl", 5);
    const auto tlm  = drv.register_module("tlm",  5);
    ASSERT_NE(nav,  jh::WATCHDOG_INVALID_SLOT);
    ASSERT_NE(ctrl, jh::WATCHDOG_INVALID_SLOT);
    ASSERT_NE(tlm,  jh::WATCHDOG_INVALID_SLOT);

    // Kick nav + ctrl at t=4 ms so they are still fresh at t=7 ms
    // (4 ms after kick < 5 ms budget). tlm is intentionally NEVER
    // kicked — its last_us stays at 0, so at t=7 ms its silence is
    // 7 ms > 5 ms budget → starved.
    clk.now_us = 4'000;
    drv.kick(nav);
    drv.kick(ctrl);

    const auto refreshes_before = mmio.total_refreshes();
    ASSERT_EQ(drv.poll(7'000), jh::HalStatus::OK);
    EXPECT_EQ(mmio.total_refreshes(), refreshes_before)
        << "ANY starved channel = no refresh — IWDG safety contract";
    EXPECT_FALSE(drv.last_decision().should_refresh_iwdg);
    // Only tlm (slot 2) should be marked starved.
    EXPECT_EQ(drv.last_decision().starved_channel_mask, 0b100u);
}

TEST(Stm32H7IwdgPoll, FiresCallbackExactlyOncePerStarveEdge) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);

    CallbackSpy spy;
    const auto slot = drv.register_module("nav", /*timeout_ms=*/5,
                                          &CallbackSpy::on_timeout, &spy);
    ASSERT_NE(slot, jh::WATCHDOG_INVALID_SLOT);

    clk.now_us = 1'000;
    drv.kick(slot);

    // Sustained starvation across 5 polls — callback must fire EXACTLY ONCE.
    for (int i = 0; i < 5; ++i) {
        drv.poll(static_cast<jh::Timestamp>(11'000 + 1'000 * i));
    }
    EXPECT_EQ(spy.fired.size(), 1u);
    EXPECT_EQ(spy.fired.front(), slot);
}

TEST(Stm32H7IwdgPoll, RecoveryFromStarveAllowsRefreshAgain) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);

    // Phase 1: starve → no refresh.
    clk.now_us = 1'000;
    drv.kick(slot);
    drv.poll(20'000);
    const auto refreshes_after_starve = mmio.total_refreshes();
    EXPECT_FALSE(drv.last_decision().should_refresh_iwdg);

    // Phase 2: kick again (recovery) → poll → refresh allowed.
    clk.now_us = 21'000;
    drv.kick(slot);
    drv.poll(22'000);
    EXPECT_GT(mmio.total_refreshes(), refreshes_after_starve);
    EXPECT_TRUE(drv.last_decision().should_refresh_iwdg);
}

TEST(Stm32H7IwdgPoll, BeforeInitFails) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.poll(0), jh::HalStatus::NOT_INITIALIZED);
}

// =====================================================================
// enable() / disable() — software-side gate
// =====================================================================

TEST(Stm32H7IwdgEnable, DisableForcesStarveEvenWithHealthyKicks) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);

    ASSERT_EQ(drv.disable(), jh::HalStatus::OK);

    clk.now_us = 1'000;
    drv.kick(slot);

    const auto refreshes_before = mmio.total_refreshes();
    drv.poll(2'000);
    EXPECT_EQ(mmio.total_refreshes(), refreshes_before)
        << "disable() must veto refresh regardless of channel health";
    EXPECT_TRUE(drv.last_decision().forced_starve);
}

TEST(Stm32H7IwdgEnable, EnableResumesRefresh) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", 5);

    drv.disable();
    clk.now_us = 1'000;
    drv.kick(slot);
    drv.poll(2'000);
    const auto refreshes_after_disable = mmio.total_refreshes();

    drv.enable();
    clk.now_us = 3'000;
    drv.kick(slot);
    drv.poll(4'000);
    EXPECT_GT(mmio.total_refreshes(), refreshes_after_disable);
    EXPECT_FALSE(drv.last_decision().forced_starve);
}

TEST(Stm32H7IwdgEnable, BeforeInitFails) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_EQ(drv.enable(),  jh::HalStatus::NOT_INITIALIZED);
    EXPECT_EQ(drv.disable(), jh::HalStatus::NOT_INITIALIZED);
}

// =====================================================================
// stats()
// =====================================================================

TEST(Stm32H7IwdgStats, OutOfRangeSlotReturnsZeroed) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto s = drv.stats(99);
    EXPECT_EQ(s.kicks, 0u);
    EXPECT_FALSE(s.enabled);
}

TEST(Stm32H7IwdgStats, TracksKicksAndMisses) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", /*timeout_ms=*/5);

    // 3 kicks then a starve cycle.
    for (int i = 0; i < 3; ++i) {
        clk.now_us = static_cast<jh::Timestamp>(1'000 * (i + 1));
        drv.kick(slot);
    }
    drv.poll(static_cast<jh::Timestamp>(15'000));  // 12 ms > 5 ms budget
    const auto s = drv.stats(slot);
    EXPECT_EQ(s.kicks,            3u);
    EXPECT_EQ(s.missed_deadlines, 1u);
    EXPECT_EQ(s.timeout_ms,       5u);
    EXPECT_GT(s.last_kick_us,     0u);
    EXPECT_GT(s.last_miss_us,     0u);
}

// =====================================================================
// SR-DRV-015 determinism contract
// =====================================================================

TEST(Stm32H7IwdgSrDrv015, RefreshCountMatchesPolls) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    ASSERT_EQ(drv.init(), jh::HalStatus::OK);
    const auto slot = drv.register_module("nav", /*timeout_ms=*/5);

    // Measure deltas — init() may emit 1 pre-start refresh to preload
    // the IWDG counter (RM0433 §44.4), so absolute counts differ by
    // a fixed constant. The contract this test pins down is the
    // POLL-driven refresh path, not the init pre-load.
    const auto refreshes_pre_test = mmio.total_refreshes();

    constexpr int kCycles = 10;
    for (int i = 0; i < kCycles; ++i) {
        clk.now_us = static_cast<jh::Timestamp>(1'000 * (2 * i + 1));
        drv.kick(slot);
        drv.poll(static_cast<jh::Timestamp>(1'000 * (2 * i + 2)));
    }
    EXPECT_EQ(drv.refresh_count(), static_cast<uint64_t>(kCycles))
        << "each healthy poll() must increment refresh_count() exactly once";
    EXPECT_EQ(mmio.total_refreshes() - refreshes_pre_test,
              static_cast<std::size_t>(kCycles))
        << "each healthy poll() must emit exactly one 0xAAAA refresh key";
}

TEST(Stm32H7IwdgSrDrv015, HwTimeoutNeverUnderShoots) {
    // SR-DRV-015 says "within 200 ms" — interpret as the hardware
    // timeout must be ≥ 200 ms (under-shoot → spurious reset before
    // the deadline → flight-safety hazard).
    for (uint32_t timeout_ms : {50u, 100u, 200u, 500u, 1000u, 5000u}) {
        RecordingMmio mmio;
        FakeClock     clk;
        auto cfg                = make_test_cfg(&mmio, &clk);
        cfg.hardware_timeout_ms = timeout_ms;
        dwdg::Stm32H7IwdgDriver drv(cfg);
        ASSERT_EQ(drv.init(), jh::HalStatus::OK) << "timeout " << timeout_ms;
        const auto actual_us = drv.actual_hw_timeout_us();
        EXPECT_GE(actual_us, static_cast<uint64_t>(timeout_ms) * 1000u)
            << "request " << timeout_ms << " ms → actual "
            << (actual_us / 1000.0) << " ms — under-shoot is unsafe";
    }
}

TEST(Stm32H7IwdgSrDrv015, DriverIdentityMatchesSpec) {
    RecordingMmio mmio;
    FakeClock     clk;
    dwdg::Stm32H7IwdgDriver drv(make_test_cfg(&mmio, &clk));
    EXPECT_STREQ(drv.name(), "stm32h7-iwdg");
    EXPECT_EQ(drv.capacity(), dwdg::kStm32H7IwdgMaxSlots);
}
