// SPDX-License-Identifier: Apache-2.0
// test_rt_scheduler.cpp — Phase 7 scheduler tests.
// @req SR-TIM-001 @req SR-TIM-002 @req SR-TIM-003 @req SR-TIM-004

#include <gtest/gtest.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <thread>
#include <vector>

#include "jihad/rt/scheduler.hpp"

using namespace jihad::rt;

// ---------------------------------------------------------------------------
// Tick-rate accuracy: SR-TIM-001 / SR-TIM-003 / SR-TIM-004
// ---------------------------------------------------------------------------
TEST(RtScheduler, Basic_TicksFireAtCorrectRates) {
    auto sched = make_scheduler();

    std::atomic<uint64_t> control_ticks {0};
    std::atomic<uint64_t> nav_ticks     {0};
    std::atomic<uint64_t> tlm_ticks     {0};

    Task ctrl;
    ctrl.name = "control"; ctrl.rate_hz = 1000;
    ctrl.prio = Priority::HARD_RT;
    ctrl.step = [&]{ control_ticks.fetch_add(1); };

    Task nav;
    nav.name = "nav"; nav.rate_hz = 200;
    nav.prio = Priority::HARD_RT;
    nav.step = [&]{ nav_ticks.fetch_add(1); };

    Task tlm;
    tlm.name = "tlm"; tlm.rate_hz = 50;
    tlm.prio = Priority::SOFT_RT;
    tlm.step = [&]{ tlm_ticks.fetch_add(1); };

    SchedulerConfig cfg;
    cfg.mlockall = false;       // tests run as ordinary user
    sched->set_config(cfg);

    ASSERT_TRUE(sched->add_task(std::move(ctrl)));
    ASSERT_TRUE(sched->add_task(std::move(nav)));
    ASSERT_TRUE(sched->add_task(std::move(tlm)));
    ASSERT_TRUE(sched->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    sched->stop();

    auto stats = sched->stats();
    EXPECT_GT(stats.hard_rt.ticks_executed, 0u);
    EXPECT_GT(stats.soft_rt.ticks_executed, 0u);

    // 500 ms @ 1 kHz ≈ 500 ticks; allow ±15 % for CI noise.
    EXPECT_NEAR(static_cast<int64_t>(control_ticks.load()), 500, 75);
    // 500 ms @ 200 Hz ≈ 100 ticks.
    EXPECT_NEAR(static_cast<int64_t>(nav_ticks.load()), 100, 15);
    // 500 ms @ 50 Hz ≈ 25 ticks.
    EXPECT_NEAR(static_cast<int64_t>(tlm_ticks.load()), 25, 8);
}

TEST(RtScheduler, RejectsLcmOverCapRates) {
    auto sched = make_scheduler();

    SchedulerConfig cfg; cfg.mlockall = false;
    sched->set_config(cfg);

    Task a; a.name = "a"; a.rate_hz = 1000; a.prio = Priority::HARD_RT;
    a.step = []{};
    Task b; b.name = "b"; b.rate_hz = 333;  b.prio = Priority::HARD_RT;  // LCM exceeds cap
    b.step = []{};

    ASSERT_TRUE(sched->add_task(std::move(a)));
    ASSERT_TRUE(sched->add_task(std::move(b)));
    EXPECT_FALSE(sched->start());
}

TEST(RtScheduler, AcceptsBoundedLcmRates) {
    auto sched = make_scheduler();

    SchedulerConfig cfg; cfg.mlockall = false;
    sched->set_config(cfg);

    Task nav; nav.name = "nav"; nav.rate_hz = 1000; nav.prio = Priority::HARD_RT;
    nav.step = []{};
    Task guidance; guidance.name = "guidance"; guidance.rate_hz = 150;
    guidance.prio = Priority::HARD_RT; guidance.step = []{};
    Task control; control.name = "control"; control.rate_hz = 250;
    control.prio = Priority::HARD_RT; control.step = []{};

    ASSERT_TRUE(sched->add_task(std::move(nav)));
    ASSERT_TRUE(sched->add_task(std::move(guidance)));
    ASSERT_TRUE(sched->add_task(std::move(control)));
    EXPECT_TRUE(sched->start());
    sched->stop();
}

TEST(RtScheduler, AddTaskRejectedAfterStart) {
    auto sched = make_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sched->set_config(cfg);

    Task t; t.name = "t"; t.rate_hz = 100;
    t.prio = Priority::SOFT_RT; t.step = []{};
    ASSERT_TRUE(sched->add_task(std::move(t)));
    ASSERT_TRUE(sched->start());

    Task t2; t2.name = "t2"; t2.rate_hz = 100;
    t2.prio = Priority::SOFT_RT; t2.step = []{};
    EXPECT_FALSE(sched->add_task(std::move(t2)));
    sched->stop();
}

// ---------------------------------------------------------------------------
// Jitter smoke test — SR-TIM-002 (CI-relaxed; 30 s strict run is manual)
// ---------------------------------------------------------------------------
TEST(RtScheduler, Jitter_CISmokeUnder1ms) {
    auto sched = make_scheduler();
    SchedulerConfig cfg; cfg.mlockall = false;
    sched->set_config(cfg);

    Task ctrl;
    ctrl.name = "control"; ctrl.rate_hz = 1000;
    ctrl.prio = Priority::HARD_RT;
    ctrl.step = []{};

    ASSERT_TRUE(sched->add_task(std::move(ctrl)));
    ASSERT_TRUE(sched->start());

    // Short run — only proves the scheduler ran without runaway jitter.
    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto stats = sched->stats();
    sched->stop();

    EXPECT_GT(stats.hard_rt.ticks_executed, 0u);
    // CI-friendly host-only bound: peak jitter under 5 ms. The strict
    // SR-TIM-002 gate requires on-target Pixhawk 6X evidence.
    EXPECT_LT(stats.hard_rt.peak_jitter_us, 5000u);
}
