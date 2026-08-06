// SPDX-License-Identifier: Apache-2.0
// test_rt_wcet_heap.cpp — WcetMonitor + HeapGuard tests.
// @req SR-RES-001 @req SR-RES-003

#include <gtest/gtest.h>

#include <thread>
#include <vector>

#include "jihad/rt/wcet_monitor.hpp"
#include "jihad/rt/heap_guard.hpp"

using namespace jihad::rt;

// ---------------------------------------------------------------------------
// WcetMonitor
// ---------------------------------------------------------------------------
TEST(RtWcet, RecordAndSnapshot) {
    auto& mon = WcetMonitor::instance();
    mon.reset();

    size_t id = mon.slot_for("test_a");
    ASSERT_LT(id, WcetMonitor::kMaxTasks);

    mon.record(id, 50,    1000);
    mon.record(id, 5000,  1000);   // deadline miss
    mon.record(id, 500,   1000);

    auto s = mon.snapshot(id);
    EXPECT_EQ(s.count, 3u);
    EXPECT_EQ(s.deadline_misses, 1u);
    EXPECT_EQ(s.min_us, 50u);
    EXPECT_EQ(s.max_us, 5000u);
    EXPECT_NEAR(s.mean_us(), (50.0 + 5000.0 + 500.0) / 3.0, 0.01);
}

TEST(RtWcet, BinDistribution) {
    auto& mon = WcetMonitor::instance();
    mon.reset();
    size_t id = mon.slot_for("bins");

    mon.record(id, 5);          // bin 0  (<10us)
    mon.record(id, 50);         // bin 1
    mon.record(id, 500);        // bin 2
    mon.record(id, 5000);       // bin 3
    mon.record(id, 50'000);     // bin 4
    mon.record(id, 500'000);    // bin 5

    auto s = mon.snapshot(id);
    EXPECT_EQ(s.bins[0], 1u);
    EXPECT_EQ(s.bins[1], 1u);
    EXPECT_EQ(s.bins[2], 1u);
    EXPECT_EQ(s.bins[3], 1u);
    EXPECT_EQ(s.bins[4], 1u);
    EXPECT_EQ(s.bins[5], 1u);
}

TEST(RtWcet, ScopeMeasuresDuration) {
    auto& mon = WcetMonitor::instance();
    mon.reset();

    {
        WcetMonitor::Scope s("scope_test");
        std::this_thread::sleep_for(std::chrono::microseconds(200));
    }

    size_t id = mon.slot_for("scope_test");
    auto stats = mon.snapshot(id);
    EXPECT_EQ(stats.count, 1u);
    EXPECT_GE(stats.last_us, 100u);     // platform jitter
    EXPECT_LT(stats.last_us, 50'000u);
}

TEST(RtWcet, ConcurrentRecordsAreLockFree) {
    auto& mon = WcetMonitor::instance();
    mon.reset();
    size_t id = mon.slot_for("conc");

    constexpr int kThreads = 4;
    constexpr int kEach    = 50'000;
    std::vector<std::thread> ts;
    for (int t = 0; t < kThreads; ++t) {
        ts.emplace_back([&] {
            for (int i = 0; i < kEach; ++i) mon.record(id, 100);
        });
    }
    for (auto& th : ts) th.join();

    auto s = mon.snapshot(id);
    EXPECT_EQ(s.count, static_cast<uint64_t>(kThreads * kEach));
}

// ---------------------------------------------------------------------------
// HeapGuard
// ---------------------------------------------------------------------------
TEST(RtHeapGuard, ScopeDepthTracks) {
    auto& g = HeapGuard::instance();
    g.reset();

    EXPECT_EQ(HeapGuard::current_depth(), 0);
    {
        HeapGuard::NoAllocScope a("outer");
        EXPECT_EQ(HeapGuard::current_depth(), 1);
        {
            HeapGuard::NoAllocScope b("inner");
            EXPECT_EQ(HeapGuard::current_depth(), 2);
        }
        EXPECT_EQ(HeapGuard::current_depth(), 1);
    }
    EXPECT_EQ(HeapGuard::current_depth(), 0);

    auto stats = g.stats();
    EXPECT_EQ(stats.scopes_observed, 2u);
}

TEST(RtHeapGuard, ViolationsCountedInsideScope) {
    auto& g = HeapGuard::instance();
    g.reset();

    {
        HeapGuard::NoAllocScope s("hot");
        for (int i = 0; i < 10; ++i) g.note_allocation();
    }
    // Outside scope.
    for (int i = 0; i < 5; ++i) g.note_allocation();

    auto stats = g.stats();
    EXPECT_EQ(stats.total_allocs, 15u);
    EXPECT_EQ(stats.total_violations, 10u);
}

TEST(RtHeapGuard, ScopesDoNotLeakAcrossThreads) {
    auto& g = HeapGuard::instance();
    g.reset();

    std::thread t([] {
        EXPECT_EQ(HeapGuard::current_depth(), 0);
        HeapGuard::NoAllocScope s("worker");
        EXPECT_EQ(HeapGuard::current_depth(), 1);
    });
    t.join();
    EXPECT_EQ(HeapGuard::current_depth(), 0);
}
