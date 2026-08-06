// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_rt_watchdog.cpp
// @req SR-RT-WDG-001

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <utility>
#include <vector>

#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/runtime/rt_watchdog.hpp"
#include "jihad/runtime/wcet_monitor.hpp"

namespace jr  = jihad::runtime;
namespace iw  = jihad::platform::stm32::iwdg;

namespace {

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
};

jr::WcetReport ok_wcet() {
    jr::WcetReport r;
    r.all_within_budget = true;
    return r;
}

jr::WcetReport bad_wcet() {
    jr::WcetReport r;
    r.all_within_budget = false;
    return r;
}

}  // namespace

// =====================================================================
// evaluate_decision — pure logic
// =====================================================================

TEST(RtWdgLogic, AllOkRefreshesIwdg) {
    jr::RtWdgChannelState chans[2] = {};
    chans[0].name = "nav";   chans[0].max_silence_us = 5000;
    chans[0].last_checkpoint_us = 900;
    chans[1].name = "ctrl";  chans[1].max_silence_us = 2000;
    chans[1].last_checkpoint_us = 950;

    auto d = jr::RtWatchdog::evaluate_decision(chans, 2, ok_wcet(),
                                               /*forced=*/false,
                                               /*now=*/1000);
    EXPECT_TRUE(d.should_refresh_iwdg);
    EXPECT_EQ(d.starved_channel_mask, 0u);
    EXPECT_EQ(d.first_starved_index, -1);
    EXPECT_FALSE(d.wcet_blocking);
    EXPECT_FALSE(d.forced_starve);
}

TEST(RtWdgLogic, ChannelSilenceBeyondBudgetStarves) {
    jr::RtWdgChannelState chans[1] = {};
    chans[0].name = "nav"; chans[0].max_silence_us = 1000;
    chans[0].last_checkpoint_us = 5'000;
    // 9000 us elapsed since last checkpoint > 1000 us budget.
    auto d = jr::RtWatchdog::evaluate_decision(chans, 1, ok_wcet(),
                                               false, /*now=*/14'000);
    EXPECT_FALSE(d.should_refresh_iwdg);
    EXPECT_EQ(d.starved_channel_mask, 1u);
    EXPECT_EQ(d.first_starved_index, 0);
}

TEST(RtWdgLogic, MultipleChannelsFirstStarvedReported) {
    jr::RtWdgChannelState chans[3] = {};
    chans[0].name = "a"; chans[0].max_silence_us = 1000;
    chans[0].last_checkpoint_us = 9'000;        // OK (silence = 1000, == budget; > rejects)
    chans[1].name = "b"; chans[1].max_silence_us = 1000;
    chans[1].last_checkpoint_us = 1'000;        // STARVED (silence = 9000)
    chans[2].name = "c"; chans[2].max_silence_us = 1000;
    chans[2].last_checkpoint_us = 500;          // STARVED (silence = 9500)

    auto d = jr::RtWatchdog::evaluate_decision(chans, 3, ok_wcet(),
                                               false, /*now=*/10'000);
    EXPECT_FALSE(d.should_refresh_iwdg);
    // bits 1 and 2 set.
    EXPECT_EQ(d.starved_channel_mask, 0b00000110u);
    EXPECT_EQ(d.first_starved_index, 1);
}

TEST(RtWdgLogic, NeverCheckedInBootstrapAllowance) {
    jr::RtWdgChannelState chans[1] = {};
    chans[0].name = "tlm"; chans[0].max_silence_us = 5000;
    chans[0].last_checkpoint_us = 0;   // never seen yet

    // Within the bootstrap window — should NOT starve.
    auto d1 = jr::RtWatchdog::evaluate_decision(chans, 1, ok_wcet(),
                                                false, /*now=*/4000);
    EXPECT_TRUE(d1.should_refresh_iwdg);

    // Beyond the bootstrap window — should starve.
    auto d2 = jr::RtWatchdog::evaluate_decision(chans, 1, ok_wcet(),
                                                false, /*now=*/10'000);
    EXPECT_FALSE(d2.should_refresh_iwdg);
}

TEST(RtWdgLogic, WcetBlockingPreventsRefreshEvenIfChannelsOk) {
    jr::RtWdgChannelState chans[1] = {};
    chans[0].name = "nav"; chans[0].max_silence_us = 5000;
    chans[0].last_checkpoint_us = 9000;

    auto d = jr::RtWatchdog::evaluate_decision(chans, 1, bad_wcet(),
                                               false, /*now=*/10'000);
    EXPECT_FALSE(d.should_refresh_iwdg);
    EXPECT_TRUE(d.wcet_blocking);
    EXPECT_EQ(d.starved_channel_mask, 0u);
}

TEST(RtWdgLogic, ForcedStarvePreventsRefresh) {
    jr::RtWdgChannelState chans[1] = {};
    chans[0].name = "ctrl"; chans[0].max_silence_us = 5000;
    chans[0].last_checkpoint_us = 9000;

    auto d = jr::RtWatchdog::evaluate_decision(chans, 1, ok_wcet(),
                                               /*forced=*/true,
                                               /*now=*/10'000);
    EXPECT_FALSE(d.should_refresh_iwdg);
    EXPECT_TRUE(d.forced_starve);
}

TEST(RtWdgLogic, ZeroBudgetChannelIsAlwaysOk) {
    jr::RtWdgChannelState chans[1] = {};
    chans[0].name = "disabled"; chans[0].max_silence_us = 0;
    chans[0].last_checkpoint_us = 0;
    auto d = jr::RtWatchdog::evaluate_decision(chans, 1, ok_wcet(),
                                               false, /*now=*/999'999'999);
    EXPECT_TRUE(d.should_refresh_iwdg);
}

TEST(RtWdgLogic, NullChannelsPointerIsSafe) {
    auto d = jr::RtWatchdog::evaluate_decision(nullptr, 0, ok_wcet(),
                                               false, 1000);
    EXPECT_TRUE(d.should_refresh_iwdg);
}

// =====================================================================
// RtWatchdog state + tick + IWDG refresh wiring
// =====================================================================

TEST(RtWatchdog, AddChannelReturnsSequentialIndex) {
    jr::RtWatchdog wdg;
    EXPECT_EQ(wdg.add_channel({"a", 1000}), 0);
    EXPECT_EQ(wdg.add_channel({"b", 2000}), 1);
    EXPECT_EQ(wdg.add_channel({"c", 3000}), 2);
    EXPECT_EQ(wdg.channel_count(), 3u);
}

TEST(RtWatchdog, AddChannelOverflowReturnsMinusOne) {
    jr::RtWatchdog wdg;
    for (std::size_t i = 0; i < jr::kRtWdgMaxChannels; ++i) {
        EXPECT_NE(wdg.add_channel({"x", 1000}), -1);
    }
    EXPECT_EQ(wdg.add_channel({"overflow", 1000}), -1);
}

TEST(RtWatchdog, CheckpointUpdatesChannelState) {
    jr::RtWatchdog wdg;
    int id = wdg.add_channel({"nav", 5000});
    wdg.checkpoint(id, 123'456);

    jr::RtWdgChannelState state;
    ASSERT_TRUE(wdg.read_channel(id, &state));
    EXPECT_EQ(state.last_checkpoint_us, 123'456u);
    EXPECT_EQ(state.checkpoints, 1u);

    wdg.checkpoint(id, 124'000);
    ASSERT_TRUE(wdg.read_channel(id, &state));
    EXPECT_EQ(state.last_checkpoint_us, 124'000u);
    EXPECT_EQ(state.checkpoints, 2u);
}

TEST(RtWatchdog, CheckpointOutOfRangeIsIgnored) {
    jr::RtWatchdog wdg;
    int id = wdg.add_channel({"nav", 1000});
    wdg.checkpoint(/*channel_id=*/-1, 1000);   // silently ignored
    wdg.checkpoint(/*channel_id=*/99, 1000);   // silently ignored

    jr::RtWdgChannelState s;
    ASSERT_TRUE(wdg.read_channel(id, &s));
    EXPECT_EQ(s.checkpoints, 0u);
}

TEST(RtWatchdog, TickRefreshesIwdgWhenHealthy) {
    RecordingMmio mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &mmio);
    iw::Config cfg;
    cfg.timeout_ms = 200;
    cfg.lsi_hz = iw::kLsiHzNominal;
    ASSERT_TRUE(iwdg.init(cfg));
    const auto init_writes = mmio.writes.size();   // 5 writes from init()

    jr::RtWatchdog wdg(&iwdg);
    int id = wdg.add_channel({"nav", 5000});
    wdg.checkpoint(id, 9000);

    auto d = wdg.tick(/*now_us=*/10'000, ok_wcet());
    EXPECT_TRUE(d.should_refresh_iwdg);
    EXPECT_EQ(mmio.writes.size(), init_writes + 1u);
    EXPECT_EQ(mmio.writes.back().first,  iw::kIwdgBaseH7 + iw::kKrOffset);
    EXPECT_EQ(mmio.writes.back().second, iw::kKrKeyRefresh);
    EXPECT_EQ(wdg.refresh_count(), 1u);
    EXPECT_EQ(wdg.starve_count(),  0u);
}

TEST(RtWatchdog, TickDoesNotRefreshWhenStarved) {
    RecordingMmio mmio;
    iw::Iwdg iwdg(iw::kIwdgBaseH7, &RecordingMmio::write,
                  &RecordingMmio::read, &mmio);
    iw::Config cfg; cfg.timeout_ms = 200; cfg.lsi_hz = iw::kLsiHzNominal;
    ASSERT_TRUE(iwdg.init(cfg));
    const auto init_writes = mmio.writes.size();

    jr::RtWatchdog wdg(&iwdg);
    int id = wdg.add_channel({"nav", 1000});
    wdg.checkpoint(id, 1000);

    auto d = wdg.tick(/*now_us=*/10'000, ok_wcet());   // silence = 9000 > 1000
    EXPECT_FALSE(d.should_refresh_iwdg);
    EXPECT_EQ(mmio.writes.size(), init_writes);   // no new refresh
    EXPECT_EQ(wdg.refresh_count(), 0u);
    EXPECT_EQ(wdg.starve_count(),  1u);
}

TEST(RtWatchdog, ForceStarvePersistsUntilCleared) {
    jr::RtWatchdog wdg;
    int id = wdg.add_channel({"nav", 5000});
    wdg.checkpoint(id, 9000);

    wdg.force_starve("emergency");
    EXPECT_TRUE(wdg.is_force_starved());

    auto d = wdg.tick(/*now_us=*/10'000, ok_wcet());
    EXPECT_FALSE(d.should_refresh_iwdg);
    EXPECT_TRUE(d.forced_starve);
    EXPECT_EQ(wdg.starve_count(), 1u);

    wdg.clear_force_starve();
    EXPECT_FALSE(wdg.is_force_starved());

    wdg.checkpoint(id, 10'000);
    auto d2 = wdg.tick(/*now_us=*/11'000, ok_wcet());
    EXPECT_TRUE(d2.should_refresh_iwdg);
    EXPECT_EQ(wdg.refresh_count(), 1u);
}

TEST(RtWatchdog, NullIwdgPointerStillUpdatesCounters) {
    jr::RtWatchdog wdg(nullptr);
    int id = wdg.add_channel({"nav", 5000});
    wdg.checkpoint(id, 9000);

    auto d = wdg.tick(/*now_us=*/10'000, ok_wcet());
    EXPECT_TRUE(d.should_refresh_iwdg);
    EXPECT_EQ(wdg.refresh_count(), 1u);
}
