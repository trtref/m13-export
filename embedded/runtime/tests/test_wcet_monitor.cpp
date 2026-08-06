// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_wcet_monitor.cpp
// @req SR-WCET-001

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <string>

#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/wcet_monitor.hpp"

namespace jr  = jihad::runtime;
namespace jrt = jihad::rt;

namespace {

// A tiny scripted scheduler — fills in just `stats()` so the monitor
// can exercise its full code path.
class FakeScheduler final : public jrt::Scheduler {
public:
    FakeScheduler() {
        stats_.hard_rt.priority     = jrt::Priority::HARD_RT;
        stats_.soft_rt.priority     = jrt::Priority::SOFT_RT;
        stats_.best_effort.priority = jrt::Priority::BEST_EFFORT;
    }

    // Required overrides — all no-ops; tests only need stats().
    void set_clock(jrt::ISteadyClock& /*clk*/) override {}
    void set_config(const jrt::SchedulerConfig& /*cfg*/) override {}
    bool add_task(jrt::Task /*task*/) override { return false; }
    bool start() override { return true; }
    void stop()  override {}
    bool is_running() const override { return true; }
    const char* name() const override { return "fake_scheduler"; }

    jrt::SchedulerStats stats() const override { return stats_; }

    // Public scripting surface — tests set these before calling poll().
    jrt::SchedulerStats stats_{};
};

}  // namespace

// =====================================================================
// evaluate_logic — pure function tests (no scheduler)
// =====================================================================

TEST(WcetLogic, AllWithinBudgetReturnsTrue) {
    jr::WcetBudget b;
    jr::WcetReport r;
    r.hard_rt_peak_iter_us     = 500;
    r.hard_rt_peak_jitter_us   = 50;
    r.soft_rt_peak_iter_us     = 10'000;
    r.soft_rt_peak_jitter_us   = 1'000;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_TRUE(r.all_within_budget);
    EXPECT_EQ(r.violation_reason[0], '\0');
}

TEST(WcetLogic, HardRtIterPeakOverBudgetFlagged) {
    jr::WcetBudget b;     // hard_rt_iter_max_us = 800
    jr::WcetReport r;
    r.hard_rt_peak_iter_us = 1500;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_FALSE(r.all_within_budget);
    EXPECT_NE(std::strstr(r.violation_reason, "hard_rt iter peak"), nullptr);
    EXPECT_NE(std::strstr(r.violation_reason, "1500"), nullptr);
}

TEST(WcetLogic, HardRtJitterOverBudgetFlagged) {
    jr::WcetBudget b;     // hard_rt_jitter_max_us = 200
    jr::WcetReport r;
    r.hard_rt_peak_jitter_us = 500;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_FALSE(r.all_within_budget);
    EXPECT_NE(std::strstr(r.violation_reason, "hard_rt jitter peak"), nullptr);
}

TEST(WcetLogic, HardRtMissDeltaFlagged) {
    jr::WcetBudget b;
    b.hard_rt_max_misses_per_window = 0;   // strict
    jr::WcetReport r;
    r.hard_rt_misses_delta = 1;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_FALSE(r.all_within_budget);
    EXPECT_NE(std::strstr(r.violation_reason, "hard_rt missed"), nullptr);
}

TEST(WcetLogic, ZeroBudgetDisablesCheck) {
    jr::WcetBudget b;
    b.hard_rt_iter_max_us = 0;   // disabled
    jr::WcetReport r;
    r.hard_rt_peak_iter_us = 999'999;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_TRUE(r.all_within_budget);
}

TEST(WcetLogic, SoftRtAllowsMissesUpToWindow) {
    jr::WcetBudget b;     // soft_rt_max_misses_per_window = 3
    jr::WcetReport r;
    r.soft_rt_misses_delta = 3;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_TRUE(r.all_within_budget);
    r.soft_rt_misses_delta = 4;
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_FALSE(r.all_within_budget);
}

TEST(WcetLogic, FirstViolationWinsReason) {
    jr::WcetBudget b;
    jr::WcetReport r;
    r.hard_rt_peak_iter_us   = 1500;   // first violation
    r.hard_rt_peak_jitter_us = 5000;   // would also violate
    jr::WcetMonitor::evaluate_logic(b, &r);
    EXPECT_FALSE(r.all_within_budget);
    // First violation (iter) recorded.
    EXPECT_NE(std::strstr(r.violation_reason, "iter peak"), nullptr);
    EXPECT_EQ(std::strstr(r.violation_reason, "jitter peak"), nullptr);
}

TEST(WcetLogic, NullReportSafelyIgnored) {
    jr::WcetBudget b;
    jr::WcetMonitor::evaluate_logic(b, nullptr);
    SUCCEED();
}

// =====================================================================
// poll() — full path with FakeScheduler
// =====================================================================

TEST(WcetMonitor, PollUpdatesRunningPeaks) {
    FakeScheduler fs;
    jr::WcetMonitor mon(&fs, jr::WcetBudget{});

    // First poll — large peak.
    fs.stats_.hard_rt.peak_iter_us = 700;
    auto r1 = mon.poll();
    EXPECT_EQ(r1.hard_rt_peak_iter_us, 700u);
    EXPECT_TRUE(r1.all_within_budget);

    // Second poll — smaller peak; running peak must NOT decrease.
    fs.stats_.hard_rt.peak_iter_us = 400;
    auto r2 = mon.poll();
    EXPECT_EQ(r2.hard_rt_peak_iter_us, 700u);
}

TEST(WcetMonitor, MissDeltaIsComputedAgainstPreviousPoll) {
    FakeScheduler fs;
    jr::WcetMonitor mon(&fs, jr::WcetBudget{});

    fs.stats_.hard_rt.deadline_misses = 0;
    auto r1 = mon.poll();
    EXPECT_EQ(r1.hard_rt_misses_delta, 0u);

    fs.stats_.hard_rt.deadline_misses = 5;
    auto r2 = mon.poll();
    EXPECT_EQ(r2.hard_rt_misses_delta, 5u);
    EXPECT_EQ(r2.hard_rt_misses_total, 5u);

    // No new miss between polls.
    auto r3 = mon.poll();
    EXPECT_EQ(r3.hard_rt_misses_delta, 0u);
    EXPECT_EQ(r3.hard_rt_misses_total, 5u);
}

TEST(WcetMonitor, CallbackFiresOnViolation) {
    FakeScheduler fs;

    struct Counter { int n = 0; jr::WcetReport last; };
    Counter c;

    jr::WcetMonitor mon(&fs, jr::WcetBudget{},
        [](const jr::WcetReport& r, void* u) noexcept {
            auto* cnt = static_cast<Counter*>(u);
            cnt->last = r;
            cnt->n++;
        }, &c);

    // Within budget — no callback.
    fs.stats_.hard_rt.peak_iter_us = 500;
    mon.poll();
    EXPECT_EQ(c.n, 0);

    // Over budget — callback fires once.
    fs.stats_.hard_rt.peak_iter_us = 2000;
    mon.poll();
    EXPECT_EQ(c.n, 1);
    EXPECT_FALSE(c.last.all_within_budget);
    EXPECT_EQ(mon.violation_count(), 1u);

    // Stays over budget — callback fires each poll (caller's choice
    // to debounce).
    mon.poll();
    EXPECT_EQ(c.n, 2);
    EXPECT_EQ(mon.violation_count(), 2u);
}

TEST(WcetMonitor, ResetClearsPeaksButKeepsBudget) {
    FakeScheduler fs;
    jr::WcetMonitor mon(&fs, jr::WcetBudget{});

    fs.stats_.hard_rt.peak_iter_us = 700;
    mon.poll();
    EXPECT_EQ(mon.last_report().hard_rt_peak_iter_us, 700u);
    EXPECT_EQ(mon.budget().hard_rt_iter_max_us, 800u);

    mon.reset();
    EXPECT_EQ(mon.last_report().hard_rt_peak_iter_us, 0u);
    EXPECT_EQ(mon.budget().hard_rt_iter_max_us, 800u);

    // After reset the scheduler's peak is still 700 → next poll picks it up.
    auto r = mon.poll();
    EXPECT_EQ(r.hard_rt_peak_iter_us, 700u);
}

TEST(WcetMonitor, SetBudgetAppliesOnNextPoll) {
    FakeScheduler fs;
    jr::WcetBudget tight;
    tight.hard_rt_iter_max_us = 50;
    jr::WcetMonitor mon(&fs, tight);

    fs.stats_.hard_rt.peak_iter_us = 100;
    auto r1 = mon.poll();
    EXPECT_FALSE(r1.all_within_budget);

    // Relax budget — next poll passes.
    jr::WcetBudget relaxed;
    relaxed.hard_rt_iter_max_us = 1000;
    mon.set_budget(relaxed);
    auto r2 = mon.poll();
    EXPECT_TRUE(r2.all_within_budget);
}

TEST(WcetMonitor, NullSchedulerStillEvaluatesAgainstBudget) {
    jr::WcetBudget tight;
    tight.hard_rt_iter_max_us = 50;
    jr::WcetMonitor mon(nullptr, tight);

    auto r = mon.poll();
    // No scheduler → no fresh peaks → starts at zero → always within budget.
    EXPECT_TRUE(r.all_within_budget);
    EXPECT_EQ(r.polls_total, 1u);
}

TEST(WcetMonitor, PollsTotalIncrementsMonotonically) {
    FakeScheduler fs;
    jr::WcetMonitor mon(&fs, jr::WcetBudget{});
    for (int i = 1; i <= 7; ++i) {
        auto r = mon.poll();
        EXPECT_EQ(r.polls_total, static_cast<uint64_t>(i));
    }
}

TEST(WcetMonitor, DeadlineMissesDecreasingIsTreatedAsZeroDelta) {
    // Schedulers that re-init (stop + start) can reset miss counters.
    // The delta computation must not under-flow.
    FakeScheduler fs;
    jr::WcetMonitor mon(&fs, jr::WcetBudget{});
    fs.stats_.hard_rt.deadline_misses = 10;
    mon.poll();
    fs.stats_.hard_rt.deadline_misses = 2;   // scheduler reset
    auto r = mon.poll();
    EXPECT_EQ(r.hard_rt_misses_delta, 0u);
}
