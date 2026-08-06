// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/rt/freertos/tests/test_freertos_scheduler.cpp
// @req SR-RT-BACKEND-FRTOS-001
// @req SR-TIM-001 (structural — absolute jitter verified in A.7 HIL)
// @req SR-TIM-003 @req SR-TIM-004
//
// Mirrors core_cpp/tests/test_rt_scheduler.cpp (the POSIX suite) but
// runs against the FreeRTOS backend via the host stub.  Every test
// resets the host stub's task registry first to guarantee no cross-
// test leakage.

#include <gtest/gtest.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <string>
#include <thread>

#include "jihad/rt/freertos/freertos_host_stub.hpp"
#include "jihad/rt/freertos/freertos_scheduler.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/rt/task.hpp"

using jihad::rt::make_freertos_scheduler;
using jihad::rt::Priority;
using jihad::rt::Scheduler;
using jihad::rt::SchedulerConfig;
using jihad::rt::Task;

namespace stub = jihad::rt::freertos_host_stub;

// ---------------------------------------------------------------------------
// Test fixture — resets the host stub's global task registry between
// cases so one test's leaks cannot contaminate another.
// ---------------------------------------------------------------------------
class FreeRtosSchedulerTest : public ::testing::Test {
protected:
    void SetUp() override {
        stub::jihad_freertos_host_reset();
    }

    void TearDown() override {
        stub::jihad_freertos_host_reset();
        ASSERT_EQ(0u, stub::jihad_freertos_host_alive_task_count())
            << "Host stub leaked a task across test boundary.";
    }
};

// ---------------------------------------------------------------------------
// 1. Trivial construction + name.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, FactoryReturnsFreeRtosBackend) {
    auto sch = make_freertos_scheduler();
    ASSERT_NE(nullptr, sch);
    EXPECT_STREQ("freertos_scheduler", sch->name());
    EXPECT_FALSE(sch->is_running());
}

// ---------------------------------------------------------------------------
// 2. add_task / validation surface.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, AddTaskRejectsZeroRate) {
    auto sch = make_freertos_scheduler();

    Task bad;
    bad.name = "zero"; bad.rate_hz = 0;
    bad.prio = Priority::SOFT_RT;
    bad.step = []{};
    EXPECT_FALSE(sch->add_task(std::move(bad)));
}

TEST_F(FreeRtosSchedulerTest, AddTaskRejectsNullStep) {
    auto sch = make_freertos_scheduler();

    Task bad;
    bad.name = "no_step"; bad.rate_hz = 100;
    bad.prio = Priority::SOFT_RT;
    // bad.step left null.
    EXPECT_FALSE(sch->add_task(std::move(bad)));
}

TEST_F(FreeRtosSchedulerTest, AddTaskRejectedAfterStart) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task t; t.name = "t"; t.rate_hz = 100;
    t.prio = Priority::SOFT_RT; t.step = []{};
    ASSERT_TRUE(sch->add_task(std::move(t)));
    ASSERT_TRUE(sch->start());

    Task t2; t2.name = "t2"; t2.rate_hz = 100;
    t2.prio = Priority::SOFT_RT; t2.step = []{};
    EXPECT_FALSE(sch->add_task(std::move(t2)));

    sch->stop();
    EXPECT_FALSE(sch->is_running());
}

// ---------------------------------------------------------------------------
// 3. Rate-base validation — mirrors POSIX backend.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, StartRejectsLcmOverCapRates) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task a; a.name = "a"; a.rate_hz = 1000; a.prio = Priority::HARD_RT;
    a.step = []{};
    Task b; b.name = "b"; b.rate_hz = 333;  b.prio = Priority::HARD_RT;
    b.step = []{};

    ASSERT_TRUE(sch->add_task(std::move(a)));
    ASSERT_TRUE(sch->add_task(std::move(b)));
    EXPECT_FALSE(sch->start());
    EXPECT_FALSE(sch->is_running());
}

TEST_F(FreeRtosSchedulerTest, StartAcceptsBoundedLcmRates) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task nav; nav.name = "nav"; nav.rate_hz = 1000; nav.prio = Priority::HARD_RT;
    nav.step = []{};
    Task guidance; guidance.name = "guidance"; guidance.rate_hz = 150;
    guidance.prio = Priority::HARD_RT; guidance.step = []{};
    Task control; control.name = "control"; control.rate_hz = 250;
    control.prio = Priority::HARD_RT; control.step = []{};

    ASSERT_TRUE(sch->add_task(std::move(nav)));
    ASSERT_TRUE(sch->add_task(std::move(guidance)));
    ASSERT_TRUE(sch->add_task(std::move(control)));
    EXPECT_TRUE(sch->start());
    sch->stop();
}

// ---------------------------------------------------------------------------
// 4. Tick-rate accuracy over 500 ms — exercises all three priority
//    classes and verifies that the FreeRTOS-backed cooperative loop
//    fires at the expected multiples.  Generous tolerances (±30 %)
//    because the host stub runs against std::thread under OS jitter.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, TicksFireAtCorrectRates) {
    auto sch = make_freertos_scheduler();

    std::atomic<uint64_t> control_ticks{0};
    std::atomic<uint64_t> nav_ticks{0};
    std::atomic<uint64_t> tlm_ticks{0};

    Task ctrl;
    ctrl.name = "control"; ctrl.rate_hz = 1000;
    ctrl.prio = Priority::HARD_RT;
    ctrl.step = [&]{ control_ticks.fetch_add(1, std::memory_order_relaxed); };

    Task nav;
    nav.name = "nav"; nav.rate_hz = 200;
    nav.prio = Priority::HARD_RT;
    nav.step = [&]{ nav_ticks.fetch_add(1, std::memory_order_relaxed); };

    Task tlm;
    tlm.name = "tlm"; tlm.rate_hz = 50;
    tlm.prio = Priority::SOFT_RT;
    tlm.step = [&]{ tlm_ticks.fetch_add(1, std::memory_order_relaxed); };

    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    ASSERT_TRUE(sch->add_task(std::move(ctrl)));
    ASSERT_TRUE(sch->add_task(std::move(nav)));
    ASSERT_TRUE(sch->add_task(std::move(tlm)));
    ASSERT_TRUE(sch->start());
    EXPECT_TRUE(sch->is_running());

    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto stats = sch->stats();
    sch->stop();
    EXPECT_FALSE(sch->is_running());

    EXPECT_GT(stats.hard_rt.ticks_executed, 0u);
    EXPECT_GT(stats.soft_rt.ticks_executed, 0u);

    // 500 ms @ 1 kHz ≈ 500 ticks.  Generous host tolerance of ±30 %
    // because the stub rides on whatever std::thread the kernel
    // hands us — SR-TIM-002's strict < 100 µs gate is verified in
    // HIL (Sprint A.7), not here.
    EXPECT_NEAR(static_cast<int64_t>(control_ticks.load()), 500, 150);
    EXPECT_NEAR(static_cast<int64_t>(nav_ticks.load()),     100,  30);
    EXPECT_NEAR(static_cast<int64_t>(tlm_ticks.load()),      25,  10);
}

// ---------------------------------------------------------------------------
// 5. Three priority classes all spawn threads — verify via the host
//    stub's alive-count API.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, ThreePriorityClassesAllSpawnTasks) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task hard;
    hard.name = "hard"; hard.rate_hz = 500; hard.prio = Priority::HARD_RT;
    hard.step = []{};

    Task soft;
    soft.name = "soft"; soft.rate_hz = 50; soft.prio = Priority::SOFT_RT;
    soft.step = []{};

    Task best;
    best.name = "best"; best.rate_hz = 10; best.prio = Priority::BEST_EFFORT;
    best.step = []{};

    ASSERT_TRUE(sch->add_task(std::move(hard)));
    ASSERT_TRUE(sch->add_task(std::move(soft)));
    ASSERT_TRUE(sch->add_task(std::move(best)));
    ASSERT_TRUE(sch->start());

    // Let all three threads reach their first vTaskDelayUntil.
    std::this_thread::sleep_for(std::chrono::milliseconds(100));

    EXPECT_EQ(3u, stub::jihad_freertos_host_alive_task_count());

    sch->stop();
    EXPECT_EQ(0u, stub::jihad_freertos_host_alive_task_count());
}

// ---------------------------------------------------------------------------
// 6. Single priority class — only that class spawns a task.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, EmptyPriorityClassesDoNotSpawn) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task only;
    only.name = "only"; only.rate_hz = 100; only.prio = Priority::SOFT_RT;
    only.step = []{};
    ASSERT_TRUE(sch->add_task(std::move(only)));
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(50));

    // Only the SOFT_RT thread should be alive.
    EXPECT_EQ(1u, stub::jihad_freertos_host_alive_task_count());

    sch->stop();
    EXPECT_EQ(0u, stub::jihad_freertos_host_alive_task_count());
}

// ---------------------------------------------------------------------------
// 7. init + shutdown hooks — fire exactly once per task.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, InitAndShutdownHooksCalledOnce) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    std::atomic<int> init_calls{0};
    std::atomic<int> shutdown_calls{0};
    std::atomic<int> step_calls{0};

    Task t;
    t.name = "lifecycle"; t.rate_hz = 500; t.prio = Priority::SOFT_RT;
    t.init     = [&]{ init_calls.fetch_add(1, std::memory_order_relaxed); };
    t.shutdown = [&]{ shutdown_calls.fetch_add(1, std::memory_order_relaxed); };
    t.step     = [&]{ step_calls.fetch_add(1, std::memory_order_relaxed); };

    ASSERT_TRUE(sch->add_task(std::move(t)));
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    EXPECT_EQ(1, init_calls.load());
    EXPECT_EQ(1, shutdown_calls.load());
    EXPECT_GT(step_calls.load(), 0);
}

// ---------------------------------------------------------------------------
// 8. Double stop() is idempotent.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, DoubleStopIsIdempotent) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task t; t.name = "t"; t.rate_hz = 100; t.prio = Priority::SOFT_RT;
    t.step = []{};
    ASSERT_TRUE(sch->add_task(std::move(t)));
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(50));

    sch->stop();
    EXPECT_FALSE(sch->is_running());
    sch->stop();                        // no-op, must not crash
    EXPECT_FALSE(sch->is_running());
}

// ---------------------------------------------------------------------------
// 9. Destruction while running triggers stop() automatically.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, DestructorStopsIfStillRunning) {
    {
        auto sch = make_freertos_scheduler();
        SchedulerConfig cfg; cfg.mlockall = false;
        sch->set_config(cfg);

        Task t; t.name = "t"; t.rate_hz = 100; t.prio = Priority::SOFT_RT;
        t.step = []{};
        ASSERT_TRUE(sch->add_task(std::move(t)));
        ASSERT_TRUE(sch->start());
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        // No explicit stop() — destructor must handle it.
    }
    // If the destructor had leaked a thread, TearDown's alive-count
    // assertion would fail.
    SUCCEED();
}

// ---------------------------------------------------------------------------
// 10. Stats snapshot surface.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, StatsSnapshotSurfaceIsSane) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task ctrl;
    ctrl.name = "control"; ctrl.rate_hz = 1000; ctrl.prio = Priority::HARD_RT;
    ctrl.step = []{};
    ASSERT_TRUE(sch->add_task(std::move(ctrl)));
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    auto s = sch->stats();
    sch->stop();

    EXPECT_EQ(Priority::HARD_RT, s.hard_rt.priority);
    EXPECT_EQ(Priority::SOFT_RT, s.soft_rt.priority);
    EXPECT_EQ(Priority::BEST_EFFORT, s.best_effort.priority);
    EXPECT_GT(s.hard_rt.ticks_executed, 0u);
    EXPECT_GT(s.start_time_us, 0u);
    EXPECT_GE(s.now_us, s.start_time_us);
    // peak_jitter is always recorded; it may be 0 for a very quiet
    // system but is never negative (unsigned type).
    EXPECT_GE(s.hard_rt.peak_jitter_us, 0u);
    // CI-friendly ceiling — 50 ms.  Strict < 100 µs gate is HIL.
    EXPECT_LT(s.hard_rt.peak_jitter_us, 50000u);
}

// ---------------------------------------------------------------------------
// 11. Task with overrunning step() counts a deadline miss.
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, DeadlineMissIsCounted) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    Task slow;
    slow.name = "slow"; slow.rate_hz = 100;
    slow.deadline_us = 1000;            // 1 ms budget, step sleeps 5 ms
    slow.prio = Priority::SOFT_RT;
    slow.step = []{
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    };
    ASSERT_TRUE(sch->add_task(std::move(slow)));
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(150));
    auto s = sch->stats();
    sch->stop();

    EXPECT_GT(s.soft_rt.deadline_misses, 0u);
}

// ---------------------------------------------------------------------------
// 12. Restart after stop() works (fresh task set).
// ---------------------------------------------------------------------------
TEST_F(FreeRtosSchedulerTest, CanRestartAfterStop) {
    auto sch = make_freertos_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sch->set_config(cfg);

    std::atomic<uint64_t> ticks{0};
    Task t; t.name = "t"; t.rate_hz = 200; t.prio = Priority::SOFT_RT;
    t.step = [&]{ ticks.fetch_add(1, std::memory_order_relaxed); };

    ASSERT_TRUE(sch->add_task(std::move(t)));
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    const auto first_run = ticks.load();
    sch->stop();
    EXPECT_GT(first_run, 0u);

    // start() again uses the still-registered tasks and must resume.
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    const auto second_run = ticks.load();
    sch->stop();

    EXPECT_GT(second_run, first_run);
}
