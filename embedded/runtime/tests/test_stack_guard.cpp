// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_stack_guard.cpp
// @req SR-STACK-GUARD-001

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

#include "jihad/runtime/stack_guard.hpp"

namespace jr = jihad::runtime;

namespace {

// A simulated task stack — heap-allocated 4 KB buffer. Aligned to
// uint32 by `std::aligned_alloc`-style guarantees of std::vector<uint32_t>.
struct FakeStack {
    std::vector<uint32_t> mem;
    jr::TaskStackRegion   region;

    FakeStack(const char* name, uint32_t bytes, uint32_t guard = 64u) {
        mem.assign(bytes / 4u, 0);
        std::strncpy(region.name, name, jr::kStackGuardNameLen - 1);
        region.stack_base = reinterpret_cast<uintptr_t>(mem.data());
        region.stack_size_bytes      = bytes;
        region.protected_guard_bytes = guard;
        region.canary_color          = jr::kDefaultStackCanary;
    }

    // Simulate "task used N bytes" by overwriting the TOP of the stack.
    // SP starts at `stack_base + stack_size` and grows DOWN, so used
    // bytes occupy [base + size - N, base + size).
    void simulate_usage(uint32_t bytes_used) {
        if (bytes_used == 0) return;
        const uint32_t words = bytes_used / 4u;
        for (uint32_t i = 0; i < words; ++i) {
            mem[mem.size() - 1 - i] = 0xCAFEBABEu;
        }
    }
};

}  // namespace

// =====================================================================
// LOGIC — validate_region
// =====================================================================

TEST(StackGuardLogic, ValidateAcceptsAlignedMinSize) {
    FakeStack s("ok", 256, 64);
    EXPECT_TRUE(jr::validate_region(s.region));
}

TEST(StackGuardLogic, ValidateRejectsUnalignedBase) {
    FakeStack s("bad", 256, 64);
    s.region.stack_base += 1u;
    EXPECT_FALSE(jr::validate_region(s.region));
}

TEST(StackGuardLogic, ValidateRejectsZeroSize) {
    jr::TaskStackRegion r{};
    r.stack_base = 0x20000000u;
    r.stack_size_bytes = 0;
    r.protected_guard_bytes = 64;
    EXPECT_FALSE(jr::validate_region(r));
}

TEST(StackGuardLogic, ValidateAcceptsRealistic32BitFlightAddress) {
    // STM32H743 AXI SRAM at 0x24000000 — mimics flight binary layout.
    jr::TaskStackRegion r{};
    std::strncpy(r.name, "flight", jr::kStackGuardNameLen - 1);
    r.stack_base = 0x24000000u;
    r.stack_size_bytes = 4096u;
    r.protected_guard_bytes = 64u;
    EXPECT_TRUE(jr::validate_region(r));
}

TEST(StackGuardLogic, ValidateRejectsTooSmall) {
    FakeStack s("tiny", 64, 64);
    s.region.stack_size_bytes = 32u;
    EXPECT_FALSE(jr::validate_region(s.region));
}

TEST(StackGuardLogic, ValidateRejectsGuardTooLarge) {
    FakeStack s("greedy", 256, 64);
    s.region.protected_guard_bytes = 200u;   // > 256/4
    EXPECT_FALSE(jr::validate_region(s.region));
}

TEST(StackGuardLogic, ValidateRejectsGuardBelowMinimum) {
    FakeStack s("toosmall", 1024, 64);
    s.region.protected_guard_bytes = 16u;    // < kMinProtectedGuardBytes
    EXPECT_FALSE(jr::validate_region(s.region));
}

TEST(StackGuardLogic, ValidateRejectsTopOverflow) {
    jr::TaskStackRegion r{};
    // Pick an address that wraps past UINTPTR_MAX when stack_size is added.
    r.stack_base = static_cast<uintptr_t>(-0x100);  // UINTPTR_MAX - 0xFF
    r.stack_size_bytes = 0x1000u;
    r.protected_guard_bytes = 64u;
    EXPECT_FALSE(jr::validate_region(r));
}

// =====================================================================
// LOGIC — paint + measure round-trip
// =====================================================================

TEST(StackGuardLogic, PaintFillsCanaryExceptGuard) {
    FakeStack s("rt", 256, 64);
    ASSERT_TRUE(jr::paint_stack_canary(s.region));

    // Guard region (first 64/4 = 16 words) untouched.
    for (uint32_t i = 0; i < 16; ++i) EXPECT_EQ(s.mem[i], 0u);

    // Paintable region (next 48 words) coloured.
    for (uint32_t i = 16; i < 64; ++i) {
        EXPECT_EQ(s.mem[i], jr::kDefaultStackCanary);
    }
}

TEST(StackGuardLogic, MeasureFreshCanaryReportsZeroUsed) {
    FakeStack s("fresh", 1024, 64);
    ASSERT_TRUE(jr::paint_stack_canary(s.region));

    auto wm = jr::measure_stack_watermark(s.region);
    EXPECT_EQ(wm.total_bytes, 1024u);
    EXPECT_EQ(wm.free_bytes,  1024u - 64u);
    EXPECT_EQ(wm.used_bytes,  64u);   // guard counts as "used"
    EXPECT_FALSE(wm.exhausted);
}

TEST(StackGuardLogic, MeasureDetectsUsageFromTop) {
    FakeStack s("used", 1024, 64);
    ASSERT_TRUE(jr::paint_stack_canary(s.region));
    s.simulate_usage(200);

    auto wm = jr::measure_stack_watermark(s.region);
    // Top 200 bytes "used" + 64 bytes guard = 264 used; the canary
    // scan walks UP from base+64, so virgin words count = (1024-64-200)/4 = 190
    EXPECT_EQ(wm.free_bytes, 760u);
    EXPECT_EQ(wm.used_bytes, 264u);
    EXPECT_FALSE(wm.exhausted);
}

TEST(StackGuardLogic, MeasureExhaustedWhenAllOverwritten) {
    FakeStack s("full", 256, 64);
    ASSERT_TRUE(jr::paint_stack_canary(s.region));
    // Overwrite EVERY paint word from the top down (192 bytes = full canary).
    s.simulate_usage(192);

    auto wm = jr::measure_stack_watermark(s.region);
    EXPECT_TRUE(wm.exhausted);
    EXPECT_EQ(wm.free_bytes, 0u);
    EXPECT_EQ(wm.used_bytes, 256u);
}

TEST(StackGuardLogic, SafetyMarginPctMonotonic) {
    FakeStack s("pct", 1024, 64);
    ASSERT_TRUE(jr::paint_stack_canary(s.region));

    auto wm0 = jr::measure_stack_watermark(s.region);
    uint8_t pct0 = jr::compute_safety_margin_pct(wm0);
    EXPECT_GE(pct0, 90u);

    s.simulate_usage(400);
    auto wm1 = jr::measure_stack_watermark(s.region);
    uint8_t pct1 = jr::compute_safety_margin_pct(wm1);
    EXPECT_LT(pct1, pct0);

    s.simulate_usage(950);   // closer to exhausted
    auto wm2 = jr::measure_stack_watermark(s.region);
    uint8_t pct2 = jr::compute_safety_margin_pct(wm2);
    EXPECT_LE(pct2, pct1);
    EXPECT_LT(pct2, 5u);
}

TEST(StackGuardLogic, CustomCanaryColorRoundTrip) {
    FakeStack s("color", 256, 64);
    s.region.canary_color = 0xC0FFEE42u;

    ASSERT_TRUE(jr::paint_stack_canary(s.region));
    auto wm = jr::measure_stack_watermark(s.region);
    EXPECT_FALSE(wm.exhausted);
    EXPECT_EQ(wm.free_bytes, 192u);

    // Verify the actual sentinel pattern.
    EXPECT_EQ(s.mem[16], 0xC0FFEE42u);
}

// =====================================================================
// MANAGER — registration + capacity
// =====================================================================

TEST(StackGuardManager, RegisterAcceptsValidRegion) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    EXPECT_TRUE(m.register_task(s.region));
    EXPECT_EQ(m.task_count(), 1u);
}

TEST(StackGuardManager, RegisterRejectsDuplicateName) {
    jr::StackGuardManager m;
    FakeStack s1("nav", 1024);
    FakeStack s2("nav", 1024);   // same name
    EXPECT_TRUE (m.register_task(s1.region));
    EXPECT_FALSE(m.register_task(s2.region));
    EXPECT_EQ(m.task_count(), 1u);
}

TEST(StackGuardManager, RegisterEnforcesCapacity) {
    jr::StackGuardManager m;
    std::vector<FakeStack> stacks;
    stacks.reserve(jr::kMaxStackGuardTasks + 1);

    for (uint8_t i = 0; i < jr::kMaxStackGuardTasks; ++i) {
        char nm[8]; std::snprintf(nm, sizeof(nm), "t%u", unsigned(i));
        stacks.emplace_back(nm, 1024);
        EXPECT_TRUE(m.register_task(stacks.back().region));
    }
    stacks.emplace_back("overflow", 1024);
    EXPECT_FALSE(m.register_task(stacks.back().region));
    EXPECT_EQ(m.task_count(), jr::kMaxStackGuardTasks);
}

// =====================================================================
// MANAGER — paint + poll
// =====================================================================

TEST(StackGuardManager, PaintAllCanariesCountsRegistered) {
    jr::StackGuardManager m;
    FakeStack a("a", 512);
    FakeStack b("b", 512);
    FakeStack c("c", 512);
    ASSERT_TRUE(m.register_task(a.region));
    ASSERT_TRUE(m.register_task(b.region));
    ASSERT_TRUE(m.register_task(c.region));
    EXPECT_EQ(m.paint_all_canaries(), 3u);
}

TEST(StackGuardManager, PollUpdatesStatsHighWaterMark) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));
    ASSERT_EQ(m.paint_all_canaries(), 1u);

    m.poll(1000);
    auto s0 = m.stats_for("nav");
    EXPECT_TRUE(s0.valid);
    EXPECT_GE(s0.safety_margin_pct, 90u);
    EXPECT_EQ(s0.poll_count, 1u);
    EXPECT_EQ(s0.last_poll_us, 1000u);

    // Use some stack, poll again — HWM grows.
    s.simulate_usage(300);
    m.poll(2000);
    auto s1 = m.stats_for("nav");
    EXPECT_EQ(s1.poll_count, 2u);
    EXPECT_GT(s1.high_water_mark_bytes, s0.high_water_mark_bytes);

    // Free some stack (impossible in reality, but proves HWM is sticky).
    // Repaint and verify HWM stays.
    ASSERT_TRUE(jr::paint_stack_canary(s.region));
    m.poll(3000);
    auto s2 = m.stats_for("nav");
    EXPECT_EQ(s2.high_water_mark_bytes, s1.high_water_mark_bytes);
}

TEST(StackGuardManager, StatsForUnknownReturnsInvalid) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));
    auto bad = m.stats_for("does_not_exist");
    EXPECT_FALSE(bad.valid);
}

TEST(StackGuardManager, StatsAllReturnsAllRegistered) {
    jr::StackGuardManager m;
    FakeStack a("nav", 1024);
    FakeStack b("ctl", 1024);
    ASSERT_TRUE(m.register_task(a.region));
    ASSERT_TRUE(m.register_task(b.region));
    ASSERT_EQ(m.paint_all_canaries(), 2u);
    m.poll(500);

    jr::PerTaskStackStats out[jr::kMaxStackGuardTasks];
    uint8_t n = m.stats_all(out);
    EXPECT_EQ(n, 2u);
    EXPECT_STREQ(out[0].name, "nav");
    EXPECT_STREQ(out[1].name, "ctl");
}

// =====================================================================
// MANAGER — overflow hook + sticky state
// =====================================================================

TEST(StackGuardManager, OverflowHookFiresWithMatchingName) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));

    static thread_local std::pair<std::string, uintptr_t> captured;
    captured = {"", 0};
    m.install_overflow_hook(+[](const char* n, uintptr_t a) noexcept {
        captured = {std::string(n ? n : ""), a};
    });

    m.on_overflow_detected("nav", static_cast<uintptr_t>(0xCAFEBABEu));
    EXPECT_EQ(captured.first, "nav");
    EXPECT_EQ(captured.second, static_cast<uintptr_t>(0xCAFEBABEu));
    EXPECT_EQ(m.total_overflow_trips(), 1u);
    EXPECT_EQ(m.stats_for("nav").overflow_trips, 1u);
}

TEST(StackGuardManager, OverflowFromUnknownTaskStillRecorded) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));

    m.on_overflow_detected("ghost", static_cast<uintptr_t>(0x1234u));
    EXPECT_EQ(m.total_overflow_trips(), 1u);
    EXPECT_EQ(m.stats_for("nav").overflow_trips, 0u);

    char last[jr::kStackGuardNameLen];
    m.last_overflow_task(last);
    EXPECT_STREQ(last, "ghost");
}

TEST(StackGuardManager, ResetClearsAll) {
    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));
    m.on_overflow_detected("nav", static_cast<uintptr_t>(0x100u));

    m.reset();
    EXPECT_EQ(m.task_count(), 0u);
    EXPECT_EQ(m.total_overflow_trips(), 0u);
    EXPECT_EQ(m.overflow_hook(), nullptr);
}

// =====================================================================
// Global registration + C-linkage shim
// =====================================================================

TEST(StackGuardGlobal, InstallActiveRoundTrip) {
    auto* prev = jr::install_global_stack_guard_manager(nullptr);
    jr::StackGuardManager m1;
    EXPECT_EQ(jr::install_global_stack_guard_manager(&m1), nullptr);
    EXPECT_EQ(jr::get_active_stack_guard_manager(), &m1);
    jr::StackGuardManager m2;
    EXPECT_EQ(jr::install_global_stack_guard_manager(&m2), &m1);
    EXPECT_EQ(jr::get_active_stack_guard_manager(), &m2);
    jr::install_global_stack_guard_manager(prev);
}

TEST(StackGuardGlobal, CLinkageShimForwardsToActive) {
    auto* prev = jr::install_global_stack_guard_manager(nullptr);

    jr::StackGuardManager m;
    FakeStack s("nav", 1024);
    ASSERT_TRUE(m.register_task(s.region));
    jr::install_global_stack_guard_manager(&m);

    jihad_stack_overflow_trip("nav", static_cast<uintptr_t>(0xBEEFu));
    EXPECT_EQ(m.total_overflow_trips(), 1u);
    EXPECT_EQ(m.stats_for("nav").overflow_trips, 1u);

    // No-op when no active manager.
    jr::install_global_stack_guard_manager(nullptr);
    jihad_stack_overflow_trip("nav", static_cast<uintptr_t>(0u));   // must not crash
    EXPECT_EQ(m.total_overflow_trips(), 1u);

    jr::install_global_stack_guard_manager(prev);
}
