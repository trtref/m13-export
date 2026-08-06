// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/rt/freertos/tests/test_wcet_trace.cpp
// @req SR-RT-WCET-TRACE-001
//
// Sprint A.4 — host GTest suite for the per-task WCET trace table.
//
// Three layers exercised:
//   1. Registration semantics (capacity, duplicate rejection, name copy).
//   2. Hot-path hooks (switch_in/out → peak/iter/miss bookkeeping +
//      time-travel + unmatched switch_out guards).
//   3. Pure-logic `evaluate_logic` budget enforcement.
//   4. Global registry + C-linkage forwarding.

#include <gtest/gtest.h>

#include <atomic>
#include <cstdint>
#include <thread>

#include "jihad/rt/freertos/wcet_trace.hpp"

namespace wt = jihad::rt::freertos;

// Distinguishable mock handles — only the pointer identity matters.
static int g_handle_a = 0;
static int g_handle_b = 0;
static int g_handle_c = 0;
static int g_handle_d = 0;

void* HA() noexcept { return &g_handle_a; }
void* HB() noexcept { return &g_handle_b; }
void* HC() noexcept { return &g_handle_c; }
void* HD() noexcept { return &g_handle_d; }

// =====================================================================
// REGISTRATION
// =====================================================================

TEST(WcetTraceRegister, RejectsNullHandle) {
    wt::WcetTraceTable table;
    EXPECT_FALSE(table.register_task(nullptr, "nav", 1000));
    EXPECT_EQ(table.count(), 0u);
}

TEST(WcetTraceRegister, AcceptsHandleAndStoresName) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 800));
    EXPECT_EQ(table.count(), 1u);
    EXPECT_GE(table.find_slot(HA()), 0);

    auto rep = table.poll();
    ASSERT_EQ(rep.populated, 1u);
    EXPECT_EQ(rep.slots[0].handle, HA());
    EXPECT_EQ(rep.slots[0].deadline_us, 800u);
    EXPECT_STREQ(rep.slots[0].name, "nav");
}

TEST(WcetTraceRegister, TruncatesLongName) {
    wt::WcetTraceTable table;
    // 16-char cap including NUL → 15 visible chars.
    ASSERT_TRUE(table.register_task(HA(), "an-extremely-very-long-name", 1000));
    auto rep = table.poll();
    EXPECT_STREQ(rep.slots[0].name, "an-extremely-ve");   // 15 chars + NUL
}

TEST(WcetTraceRegister, RejectsDuplicateHandle) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 800));
    EXPECT_FALSE(table.register_task(HA(), "nav-2", 1000));
    EXPECT_EQ(table.count(), 1u);
}

TEST(WcetTraceRegister, FillsCapacityAndRejectsBeyond) {
    wt::WcetTraceTable table;
    int dummies[wt::kMaxTraceTasks];
    for (std::size_t i = 0; i < wt::kMaxTraceTasks; ++i) {
        ASSERT_TRUE(table.register_task(&dummies[i], "t", 1000));
    }
    EXPECT_EQ(table.count(), wt::kMaxTraceTasks);
    int extra;
    EXPECT_FALSE(table.register_task(&extra, "overflow", 1000));
    EXPECT_EQ(table.count(), wt::kMaxTraceTasks);
}

TEST(WcetTraceRegister, FindSlotReturnsMinusOneOnUnknownHandle) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "a", 0));
    EXPECT_EQ(table.find_slot(HB()), -1);
    EXPECT_EQ(table.find_slot(nullptr), -1);
}

// =====================================================================
// HOT-PATH HOOKS
// =====================================================================

TEST(WcetTraceHooks, BasicSwitchInOutComputesIter) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    table.on_task_switched_in (HA(), 1'000);
    table.on_task_switched_out(HA(), 1'400);
    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].last_iter_us,    400u);
    EXPECT_EQ(rep.slots[0].peak_iter_us,    400u);
    EXPECT_EQ(rep.slots[0].iterations,      1u);
    EXPECT_EQ(rep.slots[0].deadline_misses, 0u);
    EXPECT_EQ(rep.slots[0].sum_iter_us,     400u);
}

TEST(WcetTraceHooks, PeakIsRunningMaximum) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    // Three iterations: 400 µs, 600 µs, 350 µs.  Peak = 600.
    table.on_task_switched_in (HA(), 0);
    table.on_task_switched_out(HA(), 400);
    table.on_task_switched_in (HA(), 1'000);
    table.on_task_switched_out(HA(), 1'600);
    table.on_task_switched_in (HA(), 2'000);
    table.on_task_switched_out(HA(), 2'350);

    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,   3u);
    EXPECT_EQ(rep.slots[0].peak_iter_us, 600u);
    EXPECT_EQ(rep.slots[0].last_iter_us, 350u);
    EXPECT_EQ(rep.slots[0].sum_iter_us,  400u + 600u + 350u);
}

TEST(WcetTraceHooks, DeadlineMissesCountedWhenIterExceedsBudget) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 500));   // 500 µs budget

    // 400 µs (ok) → 600 µs (miss) → 700 µs (miss) → 300 µs (ok).
    table.on_task_switched_in (HA(),     0); table.on_task_switched_out(HA(),     400);
    table.on_task_switched_in (HA(), 1'000); table.on_task_switched_out(HA(), 1'600);
    table.on_task_switched_in (HA(), 2'000); table.on_task_switched_out(HA(), 2'700);
    table.on_task_switched_in (HA(), 3'000); table.on_task_switched_out(HA(), 3'300);

    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,      4u);
    EXPECT_EQ(rep.slots[0].deadline_misses, 2u);
}

TEST(WcetTraceHooks, ZeroDeadlineDisablesMissCheck) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "test", 0));   // 0 = disabled

    table.on_task_switched_in (HA(),       0);
    table.on_task_switched_out(HA(), 5'000'000);   // 5 s — definitely huge
    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,      1u);
    EXPECT_EQ(rep.slots[0].deadline_misses, 0u);
}

TEST(WcetTraceHooks, UnregisteredHandleIgnored) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    // Random other handle — typical FreeRTOS IDLE / Tmr Svc.
    table.on_task_switched_in (HB(),     0);
    table.on_task_switched_out(HB(), 5'000);

    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations, 0u);   // HA() untouched
}

TEST(WcetTraceHooks, UnmatchedSwitchOutIsNoOp) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    // switch_out without prior switch_in — must NOT corrupt counters.
    table.on_task_switched_out(HA(), 5'000);
    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,   0u);
    EXPECT_EQ(rep.slots[0].peak_iter_us, 0u);
}

TEST(WcetTraceHooks, TimeTravelClearsSwitchInStamp) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    table.on_task_switched_in (HA(), 10'000);
    table.on_task_switched_out(HA(),  5'000);   // backward — should be ignored
    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations, 0u);

    // The stamp was cleared, so a fresh in/out pair works.
    table.on_task_switched_in (HA(), 20'000);
    table.on_task_switched_out(HA(), 20'300);
    rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,   1u);
    EXPECT_EQ(rep.slots[0].peak_iter_us, 300u);
}

TEST(WcetTraceHooks, DuplicateSwitchOutIsNoOp) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    table.on_task_switched_in (HA(), 0);
    table.on_task_switched_out(HA(), 400);
    table.on_task_switched_out(HA(), 800);   // duplicate (no in between)

    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations, 1u);   // still just the one
    EXPECT_EQ(rep.slots[0].last_iter_us, 400u);
}

TEST(WcetTraceHooks, ResetStatsClearsCountersKeepsRegistration) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    for (int i = 0; i < 5; ++i) {
        table.on_task_switched_in (HA(), static_cast<uint64_t>(i) * 1'000);
        table.on_task_switched_out(HA(), static_cast<uint64_t>(i) * 1'000 + 400);
    }
    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations, 5u);

    table.reset_stats();
    rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,      0u);
    EXPECT_EQ(rep.slots[0].peak_iter_us,    0u);
    EXPECT_EQ(rep.slots[0].deadline_misses, 0u);
    EXPECT_EQ(rep.slots[0].sum_iter_us,     0u);

    // Registration preserved — handle still found.
    EXPECT_GE(table.find_slot(HA()), 0);
    EXPECT_EQ(table.count(), 1u);
}

TEST(WcetTraceHooks, PollIncrementsPollsTotal) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));
    EXPECT_EQ(table.poll().polls_total, 1u);
    EXPECT_EQ(table.poll().polls_total, 2u);
    EXPECT_EQ(table.poll().polls_total, 3u);
}

// =====================================================================
// PURE-LOGIC EVALUATOR
// =====================================================================

TEST(WcetTraceEvaluate, NoViolationWhenWithinBudget) {
    wt::PerTaskWcetReport rep;
    rep.populated = 2;
    rep.slots[0].peak_iter_us    = 400;
    rep.slots[0].deadline_misses = 0;
    rep.slots[1].peak_iter_us    = 200;
    rep.slots[1].deadline_misses = 0;

    uint64_t budgets[2] = {1000, 1000};
    wt::PerTaskViolation v;
    EXPECT_FALSE(wt::WcetTraceTable::evaluate_logic(rep, 0, budgets, &v));
    EXPECT_FALSE(v.any_violation);
}

TEST(WcetTraceEvaluate, PeakIterBudgetExceededDetected) {
    wt::PerTaskWcetReport rep;
    rep.populated = 2;
    rep.slots[0].peak_iter_us = 400;
    rep.slots[1].peak_iter_us = 1500;   // > budget

    uint64_t budgets[2] = {1000, 1000};
    wt::PerTaskViolation v;
    EXPECT_TRUE(wt::WcetTraceTable::evaluate_logic(rep, 0, budgets, &v));
    EXPECT_TRUE(v.any_violation);
    EXPECT_EQ(v.offending_slot, 1u);
    EXPECT_EQ(v.cause, wt::PerTaskViolation::kPeakIterBudget);
}

TEST(WcetTraceEvaluate, ZeroBudgetDisablesPeakCheck) {
    wt::PerTaskWcetReport rep;
    rep.populated = 1;
    rep.slots[0].peak_iter_us = 1'000'000;   // very high

    uint64_t budgets[1] = {0};   // 0 = disabled
    wt::PerTaskViolation v;
    EXPECT_FALSE(wt::WcetTraceTable::evaluate_logic(rep, 0, budgets, &v));
}

TEST(WcetTraceEvaluate, DeadlineMissesAggregated) {
    wt::PerTaskWcetReport rep;
    rep.populated = 3;
    rep.slots[0].deadline_misses = 2;
    rep.slots[1].deadline_misses = 3;
    rep.slots[2].deadline_misses = 1;

    wt::PerTaskViolation v;
    // Tolerate up to 5 total → 6 should trip.
    EXPECT_TRUE(wt::WcetTraceTable::evaluate_logic(rep, 5, nullptr, &v));
    EXPECT_EQ(v.cause, wt::PerTaskViolation::kDeadlineMisses);
    EXPECT_EQ(v.offending_slot, wt::kMaxTraceTasks);   // aggregate sentinel
}

TEST(WcetTraceEvaluate, NullOutViolationRefused) {
    wt::PerTaskWcetReport rep;
    rep.populated = 1;
    EXPECT_FALSE(wt::WcetTraceTable::evaluate_logic(rep, 0, nullptr, nullptr));
}

// =====================================================================
// GLOBAL REGISTRY + C-linkage forwarding
// =====================================================================

TEST(WcetTraceGlobal, InstalledTableReturnsNullWhenUnset) {
    wt::clear_global_table();
    EXPECT_EQ(wt::installed_table(), nullptr);
}

TEST(WcetTraceGlobal, InstallAndClear) {
    wt::WcetTraceTable table;
    wt::install_global_table(&table);
    EXPECT_EQ(wt::installed_table(), &table);

    wt::clear_global_table();
    EXPECT_EQ(wt::installed_table(), nullptr);
}

TEST(WcetTraceGlobal, CLinkageEntryPointsForwardToInstalledTable) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));
    wt::install_global_table(&table);

    // Simulate `traceTASK_SWITCHED_IN/OUT(pxCurrentTCB)` invocations.
    ::jihad_wcet_trace_switched_in (HA(), 0);
    ::jihad_wcet_trace_switched_out(HA(), 400);

    auto rep = table.poll();
    EXPECT_EQ(rep.slots[0].iterations,   1u);
    EXPECT_EQ(rep.slots[0].last_iter_us, 400u);

    wt::clear_global_table();
}

TEST(WcetTraceGlobal, CLinkageEntryPointsAreNoOpWithoutInstall) {
    wt::clear_global_table();
    // MUST NOT crash even when no table is installed.
    ::jihad_wcet_trace_switched_in (HA(), 0);
    ::jihad_wcet_trace_switched_out(HA(), 400);
    SUCCEED();
}

// =====================================================================
// CONCURRENT SMOKE — single writer (hot path) + concurrent poller
// =====================================================================

TEST(WcetTraceConcurrent, PollerNeverObservesPartialUpdateUnderLoad) {
    wt::WcetTraceTable table;
    ASSERT_TRUE(table.register_task(HA(), "nav", 1000));

    std::atomic<bool> stop{false};
    std::thread writer([&]() {
        uint64_t t = 0;
        while (!stop.load(std::memory_order_acquire)) {
            table.on_task_switched_in (HA(), t);
            table.on_task_switched_out(HA(), t + 400);
            t += 1'000;
        }
    });

    std::thread poller([&]() {
        for (int i = 0; i < 100; ++i) {
            auto rep = table.poll();
            // Two invariants that must hold under any race:
            //   1. iterations >= 0 (uint64 — always true).
            //   2. peak_iter_us is never above the largest single iter
            //      we ever observed (= 400 µs in this test).
            EXPECT_LE(rep.slots[0].peak_iter_us, 400u);
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
    });

    poller.join();
    stop.store(true, std::memory_order_release);
    writer.join();
}
