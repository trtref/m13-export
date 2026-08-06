// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/rt/freertos/tests/test_reliability_freertos.cpp
// @req SR-WCET-001 SR-RT-WDG-001 SR-RT-LOGGER-001 SR-HEAP-GUARD-001
//
// Sprint A.5 — Prove the four reliability primitives function
// correctly when the running scheduler is the FreeRTOS backend
// (host stub on this build).
//
// The primitives themselves (WcetMonitor, RtWatchdog, RtLogger,
// HeapGuard) have exhaustive standalone test suites:
//   - test_wcet_monitor.cpp   (16 GTest)
//   - test_rt_watchdog.cpp    (16 GTest)
//   - test_rt_logger.cpp      (10 GTest)
//   - test_heap_guard.cpp     ( 9 GTest)
// This file adds **integration** coverage on top of the FreeRTOS-backed
// `Scheduler` + `register_flight_tasks` stack — it proves the primitives
// see the live tick stream, not just a synthetic stat snapshot.
//
// Why this matters: the POSIX backend uses `std::chrono::steady_clock`
// + a `condition_variable` wait loop.  The FreeRTOS host stub uses a
// `std::thread`-backed `vTaskDelayUntil`.  The two have subtly different
// scheduling envelopes — a primitive that worked against the POSIX
// scheduler stats could mis-fire against the FreeRTOS stub's stats
// without this test catching it.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdint>
#include <thread>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/clock.hpp"
#include "jihad/rt/freertos/freertos_scheduler.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/heap_guard.hpp"
#include "jihad/runtime/imu_source.hpp"
#include "jihad/runtime/rt_logger.hpp"
#include "jihad/runtime/rt_watchdog.hpp"
#include "jihad/runtime/wcet_monitor.hpp"

namespace {

using jihad::rt::make_freertos_scheduler;
using jihad::runtime::HeapGuard;
using jihad::runtime::OnLockedAllocation;
using jihad::runtime::LogRecord;
using jihad::runtime::LogSeverity;
using jihad::runtime::RtLogger;
using jihad::runtime::RtWatchdog;
using jihad::runtime::RtWdgChannelConfig;
using jihad::runtime::WcetBudget;
using jihad::runtime::WcetMonitor;

// ---------------------------------------------------------------------------
// Shared fixture — the four reliability primitives + a FreeRTOS
// scheduler running the standard 5-task flight loop.
// ---------------------------------------------------------------------------
class ReliabilityOnFreeRtos : public ::testing::Test {
protected:
    void SetUp() override {
        sch_ = make_freertos_scheduler();
        jihad::rt::SchedulerConfig scfg;
        scfg.mlockall = false;
        sch_->set_config(scfg);

        imu_  = std::make_unique<StubImuSource>();
        sink_ = std::make_unique<CountingActuatorSink>();
    }

    void TearDown() override {
        if (sch_ != nullptr && sch_->is_running()) {
            sch_->stop();
        }
    }

    // Helper — register the flight tasks against the fixture's
    // scheduler.  Returns the state pointer for further inspection.
    std::unique_ptr<jihad::runtime::FlightLoopState> spin_up() {
        jihad::runtime::FlightTaskBindings b{};
        b.nav           = &nav_;
        b.guidance      = &guidance_;
        b.autopilot     = &autopilot_;
        b.allocator     = &allocation_;
        b.imu           = imu_.get();
        b.actuator_sink = sink_.get();
        b.sim_source    = &sim_source_;
        return jihad::runtime::register_flight_tasks(*sch_, b);
    }

    // Minimal pass-through GNC stack — same shape as
    // test_flight_tasks_freertos.cpp uses for its smoke tests.
    jihad::gnc::TruthNavigation              nav_{false};
    jihad::gnc::PassthroughGuidance          guidance_;
    jihad::gnc::PassthroughAutopilot         autopilot_;
    jihad::gnc::BallisticPassthroughAllocator allocation_{
        jihad::Vector4(0.01, -0.01, 0.01, -0.01)};

    // Stub IMU — constant body-rate emitter, time-stamps with wall
    // clock.  Identical to the trio used by test_flight_tasks_freertos.
    class StubImuSource : public jihad::runtime::IImuSource {
    public:
        StubImuSource() : start_(std::chrono::steady_clock::now()) {
            sample_.angular_velocity = jihad::gnc::StoredVec3(0.0, 0.0, 0.05);
            sample_.accel_body       = jihad::gnc::StoredVec3(0.0, 0.0, -9.81);
            sample_.has_accel        = true;
            sample_.valid            = true;
        }
        jihad::runtime::ImuSample latest() noexcept override {
            const auto now = std::chrono::steady_clock::now();
            sample_.t = static_cast<jihad::Scalar>(
                std::chrono::duration_cast<std::chrono::microseconds>(
                    now - start_).count()) * 1e-6;
            return sample_;
        }
    private:
        std::chrono::steady_clock::time_point start_;
        jihad::runtime::ImuSample              sample_{};
    };

    class StubSimSource final : public jihad::runtime::ISimSnapshotSource {
    public:
        jihad::gnc::SimSnapshot latest() noexcept override {
            jihad::gnc::SimSnapshot out;
            out.quaternion = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
            out.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -9.81);
            out.has_accel_body = true;
            out.flight_phase = 5;
            return out;
        }
    };

    class CountingActuatorSink : public jihad::runtime::IActuatorSink {
    public:
        jihad::runtime::ActuatorApplyResult apply(
            const jihad::gnc::ActuatorCmd&,
            jihad::hal::Timestamp) noexcept override {
            ++count_;
            return {jihad::hal::HalStatus::OK, true};
        }
        bool ready() const noexcept override { return true; }
        jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
            return jihad::hal::ServoFeedbackKind::Measured;
        }
        jihad::runtime::ActuatorHealthSnapshot poll_health() noexcept override {
            jihad::runtime::ActuatorHealthSnapshot out;
            out.ready = true;
            out.feedback_kind = jihad::hal::ServoFeedbackKind::Measured;
            out.feedback.reachable.fill(true);
            out.feedback.status = jihad::hal::HalStatus::OK;
            out.last_write_status = jihad::hal::HalStatus::OK;
            return out;
        }
        uint64_t count() const noexcept { return count_; }
    private:
        std::atomic<uint64_t> count_{0};
    };

    std::unique_ptr<jihad::rt::Scheduler>    sch_;
    std::unique_ptr<StubImuSource>           imu_;
    std::unique_ptr<CountingActuatorSink>    sink_;
    StubSimSource                            sim_source_;
};

// Wall-clock helper — microseconds since process start.  Stand-in for
// `Dwt::cycles_to_us(Dwt::cycles())` on the host stub.
uint64_t now_us() noexcept {
    static const auto t0 = std::chrono::steady_clock::now();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now() - t0).count());
}

}  // namespace

// =====================================================================
// 1. WcetMonitor consumes FreeRTOS scheduler stats
// =====================================================================

TEST_F(ReliabilityOnFreeRtos, WcetMonitorPollsFreeRtosSchedulerStats) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    WcetBudget budget;   // defaults: hard_rt 800/200 µs, soft_rt 16/4 ms
    WcetMonitor mon(sch_.get(), budget);

    // Initial poll BEFORE the scheduler runs — must produce a sane
    // report (zero ticks, zero peaks, all_within_budget=true).
    auto rep0 = mon.poll();
    EXPECT_TRUE(rep0.all_within_budget);
    EXPECT_EQ(rep0.hard_rt_peak_iter_us, 0u);
    EXPECT_EQ(rep0.polls_total, 1u);

    ASSERT_TRUE(sch_->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(150));

    auto rep1 = mon.poll();
    EXPECT_EQ(rep1.polls_total, 2u);
    // Hard-RT peak should reflect SOME iteration time after 150 ms
    // — the nav step ran > 100 times.
    EXPECT_GT(rep1.hard_rt_peak_iter_us, 0u);

    sch_->stop();
}

TEST_F(ReliabilityOnFreeRtos, WcetMonitorTracksRunningPeaks) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    WcetMonitor mon(sch_.get(), WcetBudget{});

    ASSERT_TRUE(sch_->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    auto r1 = mon.poll();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    auto r2 = mon.poll();
    sch_->stop();

    // Running peak is monotonic — never decreases between polls.
    EXPECT_GE(r2.hard_rt_peak_iter_us,   r1.hard_rt_peak_iter_us);
    EXPECT_GE(r2.hard_rt_peak_jitter_us, r1.hard_rt_peak_jitter_us);
}

// =====================================================================
// 2. RtWatchdog refreshes on a FreeRTOS-driven flight loop
// =====================================================================

// Shared helper — relaxed WcetBudget tuned for the host stub.  The
// default flight budget (800 µs hard-rt iter, 200 µs jitter) is
// designed for STM32H7 @ 480 MHz; the std::thread-backed host stub
// scheduler easily blows it under parallel ctest load (j8).  All
// integration tests that gate on `should_refresh_iwdg` must use this
// budget — strict envelope is reserved for HIL (Sprint A.7).
WcetBudget host_test_budget() noexcept {
    WcetBudget b;
    b.hard_rt_iter_max_us       = 100'000;   // 100 ms
    b.hard_rt_jitter_max_us     =  50'000;
    b.soft_rt_iter_max_us       = 200'000;
    b.soft_rt_jitter_max_us     = 100'000;
    b.hard_rt_max_misses_per_window = 1000;
    b.soft_rt_max_misses_per_window = 1000;
    return b;
}

TEST_F(ReliabilityOnFreeRtos, RtWatchdogTickRefreshesOnHealthyFlight) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    WcetMonitor mon(sch_.get(), host_test_budget());

    // No IWDG driver — we just verify the policy decision.
    RtWatchdog wdg(/*iwdg=*/nullptr);

    // Register a single "nav" channel with a generous 100 ms budget so
    // host scheduling jitter doesn't immediately starve us.
    RtWdgChannelConfig nav_cfg;
    nav_cfg.name           = "nav";
    nav_cfg.max_silence_us = 100'000;
    const int ch = wdg.add_channel(nav_cfg);
    ASSERT_GE(ch, 0);

    ASSERT_TRUE(sch_->start());

    // Simulate nav-task checkpoints for 200 ms at ~50 Hz.  Don't
    // EXPECT every iter to refresh — host CPU contention under
    // parallel ctest can blow even relaxed budgets transiently.  The
    // aggregate `refresh_count() > 5` gate below catches the real
    // regression (watchdog never refreshes) without false positives.
    for (int i = 0; i < 10; ++i) {
        wdg.checkpoint(ch, now_us());
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        const auto rep  = mon.poll();
        (void)wdg.tick(now_us(), rep);
    }
    sch_->stop();

    EXPECT_GT(wdg.refresh_count(), 3u);   // > 30 % refresh rate
    EXPECT_EQ(wdg.starve_count(),  0u);   // no channel-silence starvations
}

TEST_F(ReliabilityOnFreeRtos, RtWatchdogStarvesWhenChannelSilent) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    WcetMonitor mon(sch_.get(), WcetBudget{});
    RtWatchdog wdg(/*iwdg=*/nullptr);

    // Tight 5 ms budget on "nav" — we deliberately never check in.
    RtWdgChannelConfig nav_cfg;
    nav_cfg.name           = "nav";
    nav_cfg.max_silence_us = 5'000;
    const int ch = wdg.add_channel(nav_cfg);
    ASSERT_GE(ch, 0);

    ASSERT_TRUE(sch_->start());

    // Give the bootstrap one full window so the channel is no longer
    // in "never seen" grace — the contract: an unseen-yet channel is
    // tolerated for one max_silence_us window after registration.
    wdg.checkpoint(ch, now_us());            // single check-in to anchor
    std::this_thread::sleep_for(std::chrono::milliseconds(50));

    const auto dec = wdg.tick(now_us(), mon.poll());
    sch_->stop();

    EXPECT_FALSE(dec.should_refresh_iwdg);
    EXPECT_EQ(dec.first_starved_index, ch);
    EXPECT_NE(dec.starved_channel_mask, 0);
    EXPECT_GE(wdg.starve_count(), 1u);
}

TEST_F(ReliabilityOnFreeRtos, RtWatchdogForceStarveBlocksRefresh) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    WcetMonitor mon(sch_.get(), WcetBudget{});
    RtWatchdog wdg(/*iwdg=*/nullptr);

    RtWdgChannelConfig cfg;
    cfg.name           = "nav";
    cfg.max_silence_us = 100'000;
    const int ch = wdg.add_channel(cfg);
    ASSERT_GE(ch, 0);

    ASSERT_TRUE(sch_->start());
    wdg.checkpoint(ch, now_us());
    std::this_thread::sleep_for(std::chrono::milliseconds(10));

    wdg.force_starve("operator e-stop");
    EXPECT_TRUE(wdg.is_force_starved());

    const auto dec = wdg.tick(now_us(), mon.poll());
    sch_->stop();

    EXPECT_FALSE(dec.should_refresh_iwdg);
    EXPECT_TRUE(dec.forced_starve);

    wdg.clear_force_starve();
    EXPECT_FALSE(wdg.is_force_starved());
}

// =====================================================================
// 3. RtLogger drained from a BEST_EFFORT-class consumer thread
// =====================================================================

TEST_F(ReliabilityOnFreeRtos, RtLoggerEmittedFromTaskAndDrainedConcurrently) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    RtLogger<64> logger;

    // Producer thread — emits 100 records at ~1 kHz mimicking a flight
    // task.  Runs in parallel with the scheduler.
    std::atomic<bool> producer_done{false};
    std::thread producer([&]() {
        for (int i = 0; i < 100; ++i) {
            logger.emit(now_us(),
                        /*source_id=*/1, /*event_id=*/static_cast<uint32_t>(i),
                        LogSeverity::Trace, /*p0=*/i, /*p1=*/i * 10);
            std::this_thread::sleep_for(std::chrono::microseconds(500));
        }
        producer_done.store(true, std::memory_order_release);
    });

    ASSERT_TRUE(sch_->start());

    // Consumer drains while the flight loop is running.
    std::vector<LogRecord> drained;
    drained.reserve(128);
    while (!producer_done.load(std::memory_order_acquire) || !logger.empty()) {
        LogRecord rec;
        while (logger.drain(&rec)) {
            drained.push_back(rec);
        }
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }

    producer.join();
    sch_->stop();

    EXPECT_GT(drained.size(), 0u);

    // FIFO order — event_ids are monotonically increasing.
    for (std::size_t i = 1; i < drained.size(); ++i) {
        EXPECT_GE(drained[i].event_id, drained[i - 1].event_id);
    }

    // Counters consistent: produced ≥ consumed; consumed == drained.
    EXPECT_GE(logger.produced(), logger.consumed());
    EXPECT_EQ(logger.consumed(), static_cast<uint64_t>(drained.size()));
    EXPECT_EQ(logger.size(), 0u);
}

TEST_F(ReliabilityOnFreeRtos, RtLoggerOverflowDropsRecordsWithoutBlocking) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(sch_->start());

    RtLogger<4> logger;   // tiny capacity to force overflow quickly

    // Emit 50 records as fast as possible — only 4 fit, the rest drop.
    for (int i = 0; i < 50; ++i) {
        logger.emit(now_us(),
                    /*source_id=*/1, /*event_id=*/static_cast<uint32_t>(i),
                    LogSeverity::Trace);
    }
    sch_->stop();

    EXPECT_EQ(logger.size(), 4u);
    EXPECT_GE(logger.dropped(), 46u);
    EXPECT_EQ(logger.produced() + logger.dropped(), 50u);
}

// =====================================================================
// 4. HeapGuard tracks + lockout works alongside the FreeRTOS scheduler
// =====================================================================

TEST_F(ReliabilityOnFreeRtos, HeapGuardTracksAllocationsFromFlightContext) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    HeapGuard guard;
    guard.set_policy(OnLockedAllocation::Ignore);

    ASSERT_TRUE(sch_->start());

    // Simulate ~50 "allocations" the flight code might do during boot
    // — the guard is passive (host build does NOT override global new),
    // so we call it directly.  This matches how driver init code on
    // STM32 will invoke it from `install_global_hooks(&guard)` paths.
    for (int i = 0; i < 50; ++i) {
        ASSERT_TRUE(guard.on_allocate(64 * (i + 1)));
    }
    for (int i = 0; i < 10; ++i) {
        guard.on_deallocate(64);
    }
    sch_->stop();

    const auto s = guard.stats();
    EXPECT_EQ(s.allocations,   50u);
    EXPECT_EQ(s.deallocations, 10u);
    EXPECT_GT(s.bytes_alloc,   s.bytes_free);
    EXPECT_FALSE(s.locked);
    EXPECT_FALSE(s.tripped);
}

TEST_F(ReliabilityOnFreeRtos, HeapGuardLockoutTripsOnPostInitAllocation) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    HeapGuard guard;
    guard.set_policy(OnLockedAllocation::Trip);

    ASSERT_TRUE(sch_->start());

    // Pre-lock allocations succeed silently.
    ASSERT_TRUE(guard.on_allocate(128));
    ASSERT_TRUE(guard.on_allocate(256));

    guard.lock();
    EXPECT_TRUE(guard.is_locked());

    // Post-lock allocation under Trip policy: succeeds BUT sets the
    // sticky tripped flag.
    ASSERT_TRUE(guard.on_allocate(64));
    ASSERT_TRUE(guard.on_allocate(64));

    sch_->stop();

    const auto s = guard.stats();
    EXPECT_TRUE(s.locked);
    EXPECT_TRUE(s.tripped);
    EXPECT_EQ(s.locked_attempts, 2u);
}

TEST_F(ReliabilityOnFreeRtos, HeapGuardForbidPolicyDeniesPostLock) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    HeapGuard guard;
    guard.set_policy(OnLockedAllocation::Forbid);

    ASSERT_TRUE(sch_->start());

    ASSERT_TRUE(guard.on_allocate(32));
    guard.lock();

    // Forbid → on_allocate returns false (caller must handle nullptr).
    EXPECT_FALSE(guard.on_allocate(64));
    EXPECT_FALSE(guard.on_allocate(128));

    sch_->stop();

    const auto s = guard.stats();
    EXPECT_TRUE(s.tripped);
    EXPECT_EQ(s.locked_attempts, 2u);
}

// =====================================================================
// 5. Full integration — all four primitives wired together
// =====================================================================

TEST_F(ReliabilityOnFreeRtos, FourPrimitivesIntegratedAcrossFreeRtosFlightLoop) {
    auto state = spin_up();
    ASSERT_NE(state, nullptr);

    // Use the relaxed host-stub WCET budget (helper above).  Strict
    // flight budgets enforced in HIL (Sprint A.7).
    WcetMonitor mon (sch_.get(), host_test_budget());
    RtWatchdog  wdg (/*iwdg=*/nullptr);
    RtLogger<32> logger;
    HeapGuard   guard;
    guard.set_policy(OnLockedAllocation::Trip);

    // Wire RtWatchdog with three representative channels from the JIHAD
    // 5-task flight loop priority breakdown.
    RtWdgChannelConfig nav_cfg{"nav", 200'000};
    RtWdgChannelConfig ctl_cfg{"control", 500'000};
    RtWdgChannelConfig tlm_cfg{"telemetry", 1'000'000};
    const int ch_nav = wdg.add_channel(nav_cfg);
    const int ch_ctl = wdg.add_channel(ctl_cfg);
    const int ch_tlm = wdg.add_channel(tlm_cfg);
    ASSERT_GE(ch_nav, 0);
    ASSERT_GE(ch_ctl, 0);
    ASSERT_GE(ch_tlm, 0);

    ASSERT_TRUE(sch_->start());

    // Run for 300 ms, simulating health-task polling at ~100 Hz.
    // We do NOT EXPECT every iteration to refresh — under parallel
    // ctest load (j8) host scheduling jitter can blow even the
    // 100 ms host budget on a single sample.  The aggregate
    // refresh-count gate below is the real assertion; per-iter checks
    // would make this test flaky on contention.  HIL (Sprint A.7)
    // enforces the strict envelope.
    for (int i = 0; i < 30; ++i) {
        const auto t = now_us();
        wdg.checkpoint(ch_nav, t);
        wdg.checkpoint(ch_ctl, t);
        wdg.checkpoint(ch_tlm, t);

        const auto rep = mon.poll();
        (void)wdg.tick(t, rep);

        logger.emit(t, /*source=*/1, /*event=*/static_cast<uint32_t>(i),
                    LogSeverity::Trace,
                    /*p0=*/static_cast<int64_t>(wdg.refresh_count()),
                    /*p1=*/0);
        guard.on_allocate(8);   // simulated tiny trace alloc

        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    sch_->stop();

    // WCET monitor saw all 30 polls.
    EXPECT_GE(mon.last_report().polls_total, 30u);

    // Watchdog refreshed the MAJORITY of iterations.  Under heavy host
    // load (parallel ctest, low-cpu CI runners), WCET budget transient
    // spikes can drop the refresh count; require ≥ 50 % which still
    // catches "watchdog never refreshes" (real bug) vs "host scheduling
    // had a hiccup" (false positive).
    EXPECT_GE(wdg.refresh_count(), 15u)
        << "wdg refresh count too low — pipeline gating on every iter?";

    // Logger captured at least the majority of emissions.
    EXPECT_GE(logger.produced(), 15u);

    // Heap guard accounted for the trace allocs.
    EXPECT_GE(guard.stats().allocations, 15u);
}
