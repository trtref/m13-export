// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/rt/freertos/tests/test_flight_tasks_freertos.cpp
// @req SR-RT-FLIGHT-TASKS-001 SR-RT-BACKEND-FRTOS-001
//
// Sprint A.6.3 — Run the standard flight loop on the
// FreeRTOS-backed scheduler (host stub variant on this build).
//
// The flight-task registrar is backend-agnostic by contract (per
// `register_flight_tasks` docs in `flight_tasks.hpp`).  This test
// confirms that contract holds when the backing scheduler is the
// FreeRTOS factory instead of `make_scheduler()`.
//
// **A.6.3 dual-backend parity**: the 6 expansion tests at the bottom
// mirror `test_flight_tasks.cpp` scenarios on FreeRTOS so any regression
// that affects one backend but not the other is caught by the test set
// drift.  Naming convention: `<Scenario>_OnFreeRtos` to keep grep
// useful when triaging POSIX-vs-FreeRTOS-specific failures.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <thread>
#include <vector>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/freertos/freertos_scheduler.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/imu_source.hpp"

#include "../../../runtime/tests/flight_tasks_physical_test_support.hpp"

using jihad::rt::make_freertos_scheduler;

namespace {

// Minimal IMU source — constant rate, time-stamps with wall clock.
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
        const auto dt  = std::chrono::duration_cast<std::chrono::microseconds>(
                            now - start_).count();
        sample_.t = static_cast<jihad::Scalar>(dt) * 1e-6;
        ++count_;
        return sample_;
    }
    uint64_t count() const noexcept { return count_; }

private:
    std::chrono::steady_clock::time_point start_;
    jihad::runtime::ImuSample sample_{};
    std::atomic<uint64_t> count_{0};
};

// Minimal measured actuator sink — counts writes and publishes a fresh,
// reachable four-channel feedback sample on the physical-test clock.
class CountingActuatorSink : public jihad::runtime::IActuatorSink {
public:
  CountingActuatorSink() : feedback_epoch_(std::chrono::steady_clock::now()) {}

  jihad::runtime::ActuatorApplyResult
  apply(const jihad::gnc::ActuatorCmd & /*cmd*/,
        jihad::hal::Timestamp /*command_timestamp_us*/) noexcept override {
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
    const auto feedback_age =
        std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now() - feedback_epoch_)
            .count();
    out.feedback.timestamp_us =
        static_cast<jihad::hal::Timestamp>(feedback_age > 0 ? feedback_age : 1);
    out.feedback.status = jihad::hal::HalStatus::OK;
    out.last_write_status = jihad::hal::HalStatus::OK;
    return out;
  }
  uint64_t count() const noexcept { return count_; }

private:
  std::atomic<uint64_t> count_{0};
  std::chrono::steady_clock::time_point feedback_epoch_;
};

// Passthrough GNC stack wired through the production sensor-only contract.
// The centralized binding helper prevents required physical collaborators
// from drifting between the smoke and parity scenarios.
struct GncStack {
  jihad::runtime::test_support::FlightInputNavigation nav;
  jihad::gnc::PassthroughGuidance guidance;
  jihad::gnc::PassthroughAutopilot autopilot;
  jihad::gnc::BallisticPassthroughAllocator allocation{
      jihad::Vector4(0.01, -0.01, 0.01, -0.01)};
  jihad::runtime::test_support::FreshGps gps;
  jihad::runtime::test_support::FreshMag mag;
  jihad::dynamics::FlightPhaseManager phase_manager{
      jihad::runtime::test_support::make_flight_phase_config()};

  jihad::runtime::FlightTaskBindings
  bindings(jihad::runtime::IImuSource &imu,
           jihad::runtime::IActuatorSink &actuator_sink) noexcept {
    jihad::runtime::FlightTaskBindings result{};
    result.nav = &nav;
    result.guidance = &guidance;
    result.autopilot = &autopilot;
    result.allocator = &allocation;
    result.imu = &imu;
    result.actuator_sink = &actuator_sink;
    result.gps = &gps;
    result.mag = &mag;
    result.phase_manager = &phase_manager;
    return result;
  }
};

}  // namespace

// ---------------------------------------------------------------------------
// 1. Smoke test — the five-task flight loop ticks on FreeRTOS scheduler.
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, FiveTasksRunOnFreeRtosScheduler) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    GncStack gnc;
    StubImuSource imu;
    CountingActuatorSink act;

    auto b = gnc.bindings(imu, act);

    auto state = jihad::runtime::register_flight_tasks(*sch, b);
    ASSERT_TRUE(state != nullptr);

    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    EXPECT_GT(imu.count(), 50u)   << "nav task did not run";
    EXPECT_GT(state->guidance_ticks.load(), 5u) << "guidance task did not run";
    EXPECT_GT(act.count(), 10u)   << "control task did not run";
    EXPECT_GT(gnc.nav.flight_update_calls(), 50u);
    EXPECT_EQ(gnc.nav.sim_update_calls(), 0u);
    EXPECT_TRUE(gnc.nav.saw_gps_valid());
    EXPECT_TRUE(gnc.nav.saw_mag_valid());
}

// ---------------------------------------------------------------------------
// 2. Scheduler stats reflect both HARD_RT and SOFT_RT activity.
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, StatsHaveTicksOnBothPriorityClasses) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    GncStack gnc;
    StubImuSource imu;
    CountingActuatorSink act;

    auto b = gnc.bindings(imu, act);

    auto state = jihad::runtime::register_flight_tasks(*sch, b);
    ASSERT_TRUE(state != nullptr);

    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(300));
    const auto stats = sch->stats();
    sch->stop();

    EXPECT_GT(stats.hard_rt.ticks_executed, 50u)
        << "HARD_RT thread didn't run (nav + guidance + control)";
    EXPECT_GT(stats.soft_rt.ticks_executed, 1u)
        << "SOFT_RT thread didn't run (telemetry + health)";
}

// ---------------------------------------------------------------------------
// 3. Stop + restart works on FreeRTOS scheduler.
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, RestartAfterStopResumesTicks) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    GncStack gnc;
    StubImuSource imu;
    CountingActuatorSink act;

    auto b = gnc.bindings(imu, act);

    auto state = jihad::runtime::register_flight_tasks(*sch, b);
    ASSERT_TRUE(state != nullptr);

    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(120));
    const auto first = imu.count();
    sch->stop();
    EXPECT_GT(first, 20u);

    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(120));
    sch->stop();
    EXPECT_GT(imu.count(), first);
}

// =====================================================================
// A.6.3 dual-backend parity — mirror `test_flight_tasks.cpp` scenarios.
// =====================================================================

namespace {

// Bindings helper — declared inside this TU so we don't pollute the
// stub namespace of the smoke-test trio above.
struct DualBackendFixture {
    GncStack             gnc;
    StubImuSource        imu;
    CountingActuatorSink act;

    jihad::runtime::FlightTaskBindings bindings() noexcept {
        return gnc.bindings(imu, act);
    }
};

}  // namespace

// ---------------------------------------------------------------------------
// 4. NullBindings rejection — registrar returns nullptr on FreeRTOS too.
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, RejectsNullBindings_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    DualBackendFixture fx;

    auto b = fx.bindings();
    b.nav = nullptr;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, b));

    b = fx.bindings();
    b.imu = nullptr;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, b));

    b = fx.bindings();
    b.actuator_sink = nullptr;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, b));
}

// ---------------------------------------------------------------------------
// 5. Zero rates rejection.
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, RejectsZeroRates_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    DualBackendFixture fx;

    jihad::runtime::FlightTasksConfig cfg;
    cfg.nav_rate_hz = 0;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, fx.bindings(), cfg));

    cfg = {};
    cfg.guidance_rate_hz = 0;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, fx.bindings(), cfg));

    cfg = {};
    cfg.control_rate_hz = 0;
    EXPECT_EQ(nullptr, jihad::runtime::register_flight_tasks(*sch, fx.bindings(), cfg));
}

// ---------------------------------------------------------------------------
// 6. SinkCount bounded by control ticks (mirror of POSIX test 4).
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, SinkCountBoundedByControlTicks_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    DualBackendFixture fx;
    auto state = jihad::runtime::register_flight_tasks(*sch, fx.bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    const auto control_ticks = state->control_ticks.load();
    EXPECT_LE(fx.act.count(), control_ticks)
        << "Sink applies cannot exceed control task firings.";
    EXPECT_GT(fx.act.count(), 0u);
}

// ---------------------------------------------------------------------------
// 7. ControlNotStarved (mirror of POSIX test 5).
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, ControlNotStarved_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    DualBackendFixture fx;
    auto state = jihad::runtime::register_flight_tasks(*sch, fx.bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    const auto total   = state->control_ticks.load();
    const auto starved = state->control_starved.load();
    ASSERT_GT(total, 0u);
    // 5 % POSIX gate is too tight for the FreeRTOS host stub which can
    // wedge longer on std::thread acquisition.  Use a 20 % ceiling
    // for the host-stub backend; the real HIL gate lives in Sprint A.7.
    EXPECT_LT(static_cast<double>(starved) / static_cast<double>(total), 0.20)
        << "starved=" << starved << " total=" << total;
}

// ---------------------------------------------------------------------------
// 8. NoExcessiveDeadlineMisses (mirror of POSIX test 6).
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, NoExcessiveDeadlineMisses_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    DualBackendFixture fx;
    auto state = jihad::runtime::register_flight_tasks(*sch, fx.bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto stats = sch->stats();
    sch->stop();

    const auto total  = stats.hard_rt.ticks_executed;
    const auto missed = stats.hard_rt.deadline_misses;
    ASSERT_GT(total, 0u);
    // Same 50 % generous host gate as POSIX — strict gate is A.7 HIL.
    EXPECT_LT(static_cast<double>(missed) / static_cast<double>(total), 0.50)
        << "miss_ratio = " << missed << "/" << total;
}

// ---------------------------------------------------------------------------
// 9. NavSnapshot version advances (mirror of POSIX test 7).
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, NavSnapshotVersionAdvances_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    DualBackendFixture fx;
    auto state = jihad::runtime::register_flight_tasks(*sch, fx.bindings());
    ASSERT_NE(nullptr, state);

    EXPECT_EQ(0u, state->nav_snapshot.version());
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(80));
    const uint32_t v_mid = state->nav_snapshot.version();
    std::this_thread::sleep_for(std::chrono::milliseconds(80));
    const uint32_t v_end = state->nav_snapshot.version();
    sch->stop();

    EXPECT_GT(v_mid, 0u);
    EXPECT_GT(v_end, v_mid);
}

// ---------------------------------------------------------------------------
// 10. Registration on running scheduler is rejected (mirror of POSIX test 9).
// ---------------------------------------------------------------------------
TEST(FlightTasksFreeRtos, RegistrationOnRunningSchedulerIsRejected_OnFreeRtos) {
    auto sch = make_freertos_scheduler();
    jihad::rt::SchedulerConfig scfg;
    scfg.mlockall = false;
    sch->set_config(scfg);

    DualBackendFixture fx;
    auto first = jihad::runtime::register_flight_tasks(*sch, fx.bindings());
    ASSERT_NE(nullptr, first);
    ASSERT_TRUE(sch->start());

    // Second registration while running MUST fail — add_task() rejects
    // post-start in the scheduler contract; the registrar surfaces that
    // as a clean nullptr.
    DualBackendFixture fx2;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, fx2.bindings()));

    sch->stop();
}
