// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_flight_tasks.cpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-TIM-001 SR-TIM-003 SR-TIM-004
// @req SR-BRIDGE-TELEM-006
// @req SR-FPH-PHASE-STATE-001
//
// Verifies `jihad::runtime::register_flight_tasks()` against the POSIX
// scheduler.  The same source compiles + runs against the FreeRTOS
// backend later (Sprint A.6.2) — only the factory call changes.

#include <gtest/gtest.h>

#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstring>
#include <thread>
#include <vector>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/imu_source.hpp"

namespace {

std::atomic<std::uint32_t> g_health_hook_calls{0U};

struct TelemetryCapture {
    std::array<std::uint8_t,
               jihad::protocols::bridge::v1::kNavStateBytes> bytes {};
    std::atomic<std::uint64_t> writes {0};
};

bool capture_telemetry(const std::uint8_t* data, std::size_t len,
                       void* user) noexcept {
    auto* capture = static_cast<TelemetryCapture*>(user);
    if (capture == nullptr || data == nullptr ||
        len != capture->bytes.size()) {
        return false;
    }
    std::memcpy(capture->bytes.data(), data, len);
    capture->writes.fetch_add(1U, std::memory_order_release);
    return true;
}

void counting_health_hook() noexcept {
    g_health_hook_calls.fetch_add(1U, std::memory_order_relaxed);
}

// ---------------------------------------------------------------------------
// MockImuSource — emits a constant body-rate + accel sample at every
// `latest()` call.  Timestamps advance with wall-clock so tests can
// reason about t monotonically.
// ---------------------------------------------------------------------------
class MockImuSource : public jihad::runtime::IImuSource {
public:
    explicit MockImuSource(jihad::Scalar gyro_z_rad_s = 0.05,
                           jihad::Scalar accel_z_m_s2 = -9.81)
        : start_(std::chrono::steady_clock::now())
    {
        sample_.angular_velocity = jihad::gnc::StoredVec3(0.0, 0.0, gyro_z_rad_s);
        sample_.accel_body       = jihad::gnc::StoredVec3(0.0, 0.0, accel_z_m_s2);
        sample_.has_accel        = true;
        sample_.valid            = true;
    }

    jihad::runtime::ImuSample latest() noexcept override
    {
        const auto now = std::chrono::steady_clock::now();
        const auto dt =
            std::chrono::duration_cast<std::chrono::microseconds>(now - start_).count();
        sample_.t = static_cast<jihad::Scalar>(dt) * 1e-6;
        return sample_;
    }

private:
    std::chrono::steady_clock::time_point start_;
    jihad::runtime::ImuSample             sample_ {};
};

class ScriptedImuSource final : public jihad::runtime::IImuSource {
public:
    void set(jihad::Scalar t, jihad::Scalar accel_x_m_s2) noexcept {
        sample_.t = t;
        sample_.angular_velocity = jihad::gnc::StoredVec3::Zero();
        sample_.accel_body =
            jihad::gnc::StoredVec3(accel_x_m_s2, 0.0, -9.80665);
        sample_.has_accel = true;
        sample_.valid = true;
    }

    jihad::runtime::ImuSample latest() noexcept override { return sample_; }

private:
    jihad::runtime::ImuSample sample_ {};
};

class MockSimSnapshotSource : public jihad::runtime::ISimSnapshotSource {
public:
    jihad::gnc::SimSnapshot latest() noexcept override
    {
        jihad::gnc::SimSnapshot snapshot;
        snapshot.quaternion = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        snapshot.angular_velocity = jihad::gnc::StoredVec3(0.0, 0.0, 0.05);
        snapshot.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -9.81);
        snapshot.has_accel_body = true;
        snapshot.flight_phase = 5;
        return snapshot;
    }
};

class RecordingFlightNavigation : public jihad::gnc::NavigationBackend {
public:
    jihad::gnc::NavState update(
        jihad::Scalar /*t*/,
        const jihad::gnc::SimSnapshot& /*snapshot*/) override {
        return {};
    }

    jihad::gnc::NavState update_flight(
        jihad::Scalar t,
        const jihad::gnc::FlightNavInput& input) override {
        calls_.fetch_add(1, std::memory_order_relaxed);
        last_input_phase_.store(input.flight_phase, std::memory_order_relaxed);
        if (input.gps_valid) {
            saw_gps_valid_.store(true, std::memory_order_relaxed);
        } else if (saw_gps_valid_.load(std::memory_order_relaxed)) {
            saw_gps_stale_.store(true, std::memory_order_relaxed);
        }
        if (input.baro_valid) {
            saw_baro_valid_.store(true, std::memory_order_relaxed);
        } else if (saw_baro_valid_.load(std::memory_order_relaxed)) {
            saw_baro_stale_.store(true, std::memory_order_relaxed);
        }
        if (input.mag_valid) {
            saw_mag_valid_.store(true, std::memory_order_relaxed);
        } else if (saw_mag_valid_.load(std::memory_order_relaxed)) {
            saw_mag_stale_.store(true, std::memory_order_relaxed);
        }
        jihad::gnc::NavState state;
        state.t = t;
        state.quat = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        return state;
    }

    bool supports_flight_input() const noexcept override { return true; }
    void reset() override {}
    const char* name() const noexcept override { return "recording-flight-nav"; }

    jihad::gnc::NavigationDiagnostics diagnostics_snapshot() const noexcept override {
        jihad::gnc::NavigationDiagnostics d;
        d.health = jihad::gnc::NavigationHealth::Healthy;
        d.state_valid = true;
        return d;
    }

    uint64_t calls() const noexcept {
        return calls_.load(std::memory_order_relaxed);
    }
    bool saw_gps_valid() const noexcept {
        return saw_gps_valid_.load(std::memory_order_relaxed);
    }
    bool saw_gps_stale() const noexcept {
        return saw_gps_stale_.load(std::memory_order_relaxed);
    }
    bool saw_baro_valid() const noexcept {
        return saw_baro_valid_.load(std::memory_order_relaxed);
    }
    bool saw_baro_stale() const noexcept {
        return saw_baro_stale_.load(std::memory_order_relaxed);
    }
    bool saw_mag_valid() const noexcept {
        return saw_mag_valid_.load(std::memory_order_relaxed);
    }
    bool saw_mag_stale() const noexcept {
        return saw_mag_stale_.load(std::memory_order_relaxed);
    }
    int last_input_phase() const noexcept {
        return last_input_phase_.load(std::memory_order_relaxed);
    }

private:
    std::atomic<uint64_t> calls_ {0};
    std::atomic<bool> saw_gps_valid_ {false};
    std::atomic<bool> saw_gps_stale_ {false};
    std::atomic<bool> saw_baro_valid_ {false};
    std::atomic<bool> saw_baro_stale_ {false};
    std::atomic<bool> saw_mag_valid_ {false};
    std::atomic<bool> saw_mag_stale_ {false};
    std::atomic<int> last_input_phase_ {0};
};

class DiagnosticNavigation final : public jihad::gnc::NavigationBackend {
public:
    jihad::gnc::NavState update(
        jihad::Scalar t,
        const jihad::gnc::SimSnapshot& snapshot) override {
        jihad::gnc::NavState state;
        state.t = t;
        state.pos_ned = snapshot.position;
        state.vel_ned = snapshot.velocity;
        state.quat = snapshot.quaternion;
        return state;
    }

    void reset() override {}
    const char* name() const noexcept override { return "diagnostic-nav"; }
    jihad::gnc::NavigationDiagnostics diagnostics_snapshot()
        const noexcept override {
        jihad::gnc::NavigationDiagnostics diagnostics;
        diagnostics.health = jihad::gnc::NavigationHealth::Degraded;
        diagnostics.failure_reason =
            jihad::gnc::NavigationFailureReason::InvalidGpsMeasurement;
        diagnostics.reset_count = 7U;
        diagnostics.state_valid = true;
        return diagnostics;
    }
};

class FailedCarrierNavigation final : public jihad::gnc::NavigationBackend {
public:
    jihad::gnc::NavState update(
        jihad::Scalar /*t*/,
        const jihad::gnc::SimSnapshot& /*snapshot*/) override {
        return {};
    }
    jihad::gnc::NavState update_flight(
        jihad::Scalar /*t*/,
        const jihad::gnc::FlightNavInput& /*input*/) override {
        // Deliberately reproduce the former estimator carrier defect. The
        // runtime must bind failure diagnostics to the sampled transaction,
        // even when a backend returns a zero-valued NavState carrier.
        return {};
    }
    bool supports_flight_input() const noexcept override { return true; }
    void reset() override {}
    const char* name() const noexcept override { return "failed-carrier-nav"; }
    jihad::gnc::NavigationDiagnostics diagnostics_snapshot()
        const noexcept override {
        jihad::gnc::NavigationDiagnostics d;
        d.health = jihad::gnc::NavigationHealth::Failed;
        d.failure_reason =
            jihad::gnc::NavigationFailureReason::InvalidImuMeasurement;
        d.reset_count = 4U;
        d.state_valid = false;
        return d;
    }
};

class CountingGps : public jihad::hal::IGPS {
public:
    jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
    jihad::hal::GpsFix read() override {
        reads_.fetch_add(1, std::memory_order_relaxed);
        jihad::hal::GpsFix fix;
        fix.lat_deg = 0.0;
        fix.lon_deg = 0.0;
        fix.alt_msl_m = 0.0;
        fix.hdop = 1.0;
        fix.vdop = 1.0;
        fix.sats_used = 10;
        fix.fix_type = jihad::hal::GpsFixType::FIX_3D;
        fix.timestamp_us = 123000U;  // deliberately frozen cached fix
        fix.status = jihad::hal::HalStatus::OK;
        return fix;
    }
    double nominal_rate_hz() const override { return 10.0; }
    const char* name() const override { return "counting-gps"; }
    uint64_t reads() const noexcept {
        return reads_.load(std::memory_order_relaxed);
    }
private:
    std::atomic<uint64_t> reads_ {0};
};

class CountingMag : public jihad::hal::IMag {
public:
    jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
    jihad::hal::MagSample read() override {
        reads_.fetch_add(1, std::memory_order_relaxed);
        jihad::hal::MagSample sample;
        sample.field_mgauss = {200.0, 0.0, 400.0};
        sample.sample_count = 77U; // deliberately frozen cached sample
        sample.status = jihad::hal::HalStatus::OK;
        return sample;
    }
    double nominal_rate_hz() const override { return 50.0; }
    const char* name() const override { return "counting-mag"; }
    uint64_t reads() const noexcept {
        return reads_.load(std::memory_order_relaxed);
    }
private:
    std::atomic<uint64_t> reads_ {0};
};

class CountingBaro : public jihad::hal::IBaro {
public:
    jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
    jihad::hal::BaroSample read() override {
        reads_.fetch_add(1, std::memory_order_relaxed);
        jihad::hal::BaroSample sample;
        sample.altitude_m = 120.0;
        sample.sample_count = 42U; // deliberately frozen cached sample
        sample.status = jihad::hal::HalStatus::OK;
        return sample;
    }
    double nominal_rate_hz() const override { return 20.0; }
    const char* name() const override { return "counting-baro"; }
    uint64_t reads() const noexcept {
        return reads_.load(std::memory_order_relaxed);
    }

private:
    std::atomic<uint64_t> reads_ {0};
};

class ContradictoryBaro : public jihad::hal::IBaro {
public:
    jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
    jihad::hal::BaroSample read() override {
        jihad::hal::BaroSample sample;
        sample.altitude_m = 120.0;
        sample.sample_count = ++sample_count_;
        sample.timestamp_us = 123'000U; // illegal: frozen while count advances
        sample.status = jihad::hal::HalStatus::OK;
        return sample;
    }
    double nominal_rate_hz() const override { return 20.0; }
    const char* name() const override { return "contradictory-baro"; }

private:
    std::uint32_t sample_count_ {0U};
};

// ---------------------------------------------------------------------------
// RecordingActuatorSink — captures every command + atomically counts
// applies.  The control task is single-writer so the deque grows in
// order; tests inspect `count()` (atomic) for race-free observation
// and `last()` (under mutex) for spot-check inspection.
// ---------------------------------------------------------------------------
class RecordingActuatorSink : public jihad::runtime::IActuatorSink {
public:
    jihad::runtime::ActuatorApplyResult apply(
        const jihad::gnc::ActuatorCmd& cmd,
        jihad::hal::Timestamp command_timestamp_us) noexcept override
    {
        last_ = cmd;
        last_command_timestamp_us_ = command_timestamp_us;
        count_.fetch_add(1, std::memory_order_release);
        jihad::hal::HalStatus status = write_status_;
        if (fail_next_write_) {
            status = next_write_status_;
            fail_next_write_ = false;
        }
        return {status, true};
    }
    bool ready() const noexcept override { return ready_; }
    jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
        return feedback_kind_;
    }
    jihad::runtime::ActuatorHealthSnapshot poll_health() noexcept override {
        jihad::runtime::ActuatorHealthSnapshot out;
        out.ready = ready_;
        out.feedback_kind = feedback_kind_;
        out.feedback = feedback_;
        if (out.feedback.timestamp_us == 0U) {
            out.feedback.timestamp_us = last_command_timestamp_us_;
        }
        out.last_write_status = write_status_;
        return out;
    }

    void set_ready(bool ready) noexcept { ready_ = ready; }
    void set_feedback_kind(jihad::hal::ServoFeedbackKind kind) noexcept {
        feedback_kind_ = kind;
    }
    void set_write_status(jihad::hal::HalStatus status) noexcept {
        write_status_ = status;
    }
    void fail_next_write(jihad::hal::HalStatus status) noexcept {
        next_write_status_ = status;
        fail_next_write_ = true;
    }
    void set_feedback(const jihad::hal::ServoFeedback& feedback) noexcept {
        feedback_ = feedback;
    }

    uint64_t count() const noexcept { return count_.load(std::memory_order_acquire); }
    const jihad::gnc::ActuatorCmd& last() const noexcept { return last_; }

private:
    std::atomic<uint64_t>      count_ {0};
    jihad::gnc::ActuatorCmd    last_  {};
    bool ready_ {true};
    jihad::hal::ServoFeedbackKind feedback_kind_ {
        jihad::hal::ServoFeedbackKind::Measured};
    jihad::hal::HalStatus write_status_ {jihad::hal::HalStatus::OK};
    jihad::hal::HalStatus next_write_status_ {jihad::hal::HalStatus::OK};
    bool fail_next_write_ {false};
    jihad::hal::Timestamp last_command_timestamp_us_ {0U};
    jihad::hal::ServoFeedback feedback_ = [] {
        jihad::hal::ServoFeedback out;
        out.reachable.fill(true);
        out.status = jihad::hal::HalStatus::OK;
        return out;
    }();
};

// Deterministic scheduler used for cross-rate hand-off tests. It captures the
// registered task callables and lets the test execute an exact nav/guidance/
// control ordering without host-thread timing races.
class ManualScheduler final : public jihad::rt::Scheduler {
public:
    void set_clock(jihad::rt::ISteadyClock& /*clock*/) override {}
    void set_config(
        const jihad::rt::SchedulerConfig& /*config*/) override {}

    bool add_task(jihad::rt::Task task) override {
        if (running_) {
            return false;
        }
        for (const auto& existing : tasks_) {
            if (existing.name == task.name) {
                return false;
            }
        }
        tasks_.push_back(std::move(task));
        return true;
    }

    bool start() override {
        running_ = true;
        return true;
    }

    void stop() override { running_ = false; }
    jihad::rt::SchedulerStats stats() const override { return {}; }
    bool is_running() const override { return running_; }
    const char* name() const override { return "manual-test"; }

    bool run(const char* task_name) {
        for (auto& task : tasks_) {
            if (task.name == task_name) {
                task.step();
                return true;
            }
        }
        return false;
    }

private:
    std::vector<jihad::rt::Task> tasks_;
    bool running_ {false};
};

// ---------------------------------------------------------------------------
// Standard fixture — wires TruthNavigation + Passthrough guidance +
// PassthroughAutopilot + BallisticPassthroughAllocator for a fully
// deterministic loop with no aerodynamic q_dyn dependency.
// ---------------------------------------------------------------------------
class FlightTasksTest : public ::testing::Test {
protected:
    void SetUp() override
    {
        nav_      = std::make_unique<jihad::gnc::TruthNavigation>(false);
        guidance_ = std::make_unique<jihad::gnc::PassthroughGuidance>();
        autopilot_ = std::make_unique<jihad::gnc::PassthroughAutopilot>();
        // BallisticPassthroughAllocator emits a constant fin pattern
        // regardless of ControlCmd — useful so we can confirm "control
        // dispatched something" without depending on the controller's
        // moment computation.
        allocator_ = std::make_unique<jihad::gnc::BallisticPassthroughAllocator>(
            jihad::Vector4(0.01, -0.01, 0.01, -0.01));
        imu_      = std::make_unique<MockImuSource>();
        sink_     = std::make_unique<RecordingActuatorSink>();
        sim_source_ = std::make_unique<MockSimSnapshotSource>();
    }

    jihad::runtime::FlightTaskBindings make_bindings() noexcept
    {
        jihad::runtime::FlightTaskBindings b;
        b.nav            = nav_.get();
        b.guidance       = guidance_.get();
        b.autopilot      = autopilot_.get();
        b.allocator      = allocator_.get();
        b.imu            = imu_.get();
        b.actuator_sink  = sink_.get();
        b.sim_source     = sim_source_.get();
        b.flight_phase   = 0;
        return b;
    }

    std::unique_ptr<jihad::gnc::NavigationBackend>      nav_;
    std::unique_ptr<jihad::gnc::GuidanceLaw>            guidance_;
    std::unique_ptr<jihad::gnc::AutopilotBackend>       autopilot_;
    std::unique_ptr<jihad::gnc::ActuatorAllocator>      allocator_;
    std::unique_ptr<MockImuSource>                      imu_;
    std::unique_ptr<RecordingActuatorSink>              sink_;
    std::unique_ptr<MockSimSnapshotSource>               sim_source_;
};

class RuntimeDirectFinGuidance final : public jihad::gnc::GuidanceLaw {
public:
    jihad::gnc::GuidanceCmd compute(
        const jihad::gnc::NavState&,
        const std::optional<jihad::gnc::TargetState>&,
        int) override {
        ++calls;
        jihad::gnc::GuidanceCmd command;
        command.mode = jihad::gnc::MissionMode::Terminal;
        command.fin_cmd_direct =
            jihad::gnc::StoredVec4(0.31, -0.32, 0.33, -0.34);
        command.has_fin_cmd_direct = true;
        // These twins prove that firmware receives the same canonical command
        // as ClosedLoopRunner rather than merely copying every raw field.
        command.accel_cmd_ned = jihad::gnc::StoredVec3(5.0, 6.0, 7.0);
        command.has_accel_cmd = true;
        command.alt_setpoint_m = 1200.0;
        command.has_alt_setpoint = true;
        return command;
    }

    jihad::gnc::GuidanceExecutionContract execution_contract()
        const noexcept override {
        return {jihad::gnc::GuidanceReferenceEpoch::SegmentEntry,
                jihad::gnc::GuidancePreactivationPolicy::None,
                jihad::gnc::GuidanceResetPolicy::MissionStart,
                jihad::gnc::GuidanceOutputDomain::DirectFin,
                jihad::gnc::GuidanceInputNavigation,
                jihad::gnc::GuidanceOutputComposition::Single,
                jihad::gnc::GuidanceOutputDomain::DirectFin};
    }

    int calls {0};
};

class RuntimeCountingAutopilot final : public jihad::gnc::AutopilotBackend {
public:
    jihad::gnc::ControlCmd compute(
        const jihad::gnc::NavState&,
        const jihad::gnc::GuidanceCmd&,
        int) override {
        ++calls;
        return {};
    }

    int calls {0};
};

class RuntimeCountingAllocator final : public jihad::gnc::ActuatorAllocator {
public:
    jihad::gnc::ActuatorCmd allocate(
        const jihad::gnc::ControlCmd&,
        const jihad::gnc::NavState&) override {
        ++calls;
        return {};
    }

    int calls {0};
};

}  // namespace

using jihad::rt::Priority;
using jihad::rt::SchedulerConfig;

// ---------------------------------------------------------------------------
// 1. Null bindings → registrar returns nullptr.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, RejectsNullBindings) {
    auto sch = jihad::rt::make_scheduler();
    auto bindings = make_bindings();

    bindings.nav = nullptr;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, bindings));

    bindings = make_bindings();
    bindings.imu = nullptr;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, bindings));

    bindings = make_bindings();
    bindings.actuator_sink = nullptr;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, bindings));

    bindings = make_bindings();
    bindings.sim_source = nullptr;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, bindings))
        << "production path must reject truth navigation and absent aiding sensors";
}

TEST_F(FlightTasksTest, RejectsActuatorSinkWithoutReadyDriver) {
    auto sch = jihad::rt::make_scheduler();
    sink_->set_ready(false);
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, make_bindings()));
}

// ---------------------------------------------------------------------------
// 2. Zero rate in config → registrar returns nullptr.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, RejectsZeroRates) {
    auto sch = jihad::rt::make_scheduler();

    jihad::runtime::FlightTasksConfig cfg;
    cfg.nav_rate_hz = 0;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, make_bindings(), cfg));

    cfg = {};
    cfg.guidance_rate_hz = 0;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, make_bindings(), cfg));

    cfg = {};
    cfg.control_rate_hz = 0;
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, make_bindings(), cfg));
}

TEST_F(FlightTasksTest, SharedExecutivePreservesDirectFinStageOrderAndConfig) {
    ManualScheduler scheduler;
    RuntimeDirectFinGuidance direct_guidance;
    RuntimeCountingAutopilot counting_autopilot;
    RuntimeCountingAllocator counting_allocator;
    auto bindings = make_bindings();
    bindings.guidance = &direct_guidance;
    bindings.autopilot = &counting_autopilot;
    bindings.allocator = &counting_allocator;
    bindings.boot_epoch = 17u;
    bindings.boot_epoch_valid = true;

    auto state = jihad::runtime::register_flight_tasks(scheduler, bindings);
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(state->flight_executive.has_value());
    EXPECT_DOUBLE_EQ(
        state->flight_executive->config().navigation_period_s, 0.001);
    EXPECT_DOUBLE_EQ(
        state->flight_executive->config().guidance_period_s, 0.01);
    EXPECT_DOUBLE_EQ(
        state->flight_executive->config().control_period_s, 0.004);
    ASSERT_TRUE(scheduler.run("nav_step"));
    ASSERT_TRUE(scheduler.run("guidance_step"));

    jihad::runtime::GuidanceCmdSnapshot guidance_snapshot;
    ASSERT_TRUE(state->guidance_snapshot.load(guidance_snapshot));
    ASSERT_TRUE(guidance_snapshot.valid);
    EXPECT_EQ(guidance_snapshot.active_domains,
              jihad::gnc::GuidanceOutputDomain::DirectFin);
    EXPECT_EQ(guidance_snapshot.active_composition,
              jihad::gnc::GuidanceOutputComposition::Single);
    EXPECT_TRUE(guidance_snapshot.has_fin_cmd_direct);
    EXPECT_FALSE(guidance_snapshot.has_accel_cmd);
    EXPECT_FALSE(guidance_snapshot.has_alt_setpoint);
    EXPECT_EQ(guidance_snapshot.boot_epoch, 17u);
    EXPECT_TRUE(guidance_snapshot.boot_epoch_valid);

    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_EQ(direct_guidance.calls, 1);
    EXPECT_EQ(counting_autopilot.calls, 0);
    EXPECT_EQ(counting_allocator.calls, 0);
    EXPECT_EQ(state->pipeline_rejections.load(), 0U);
    EXPECT_TRUE(state->control_produced_cmd.load());
    EXPECT_EQ(sink_->last().fin_deflections,
              jihad::gnc::StoredVec4(0.31, -0.32, 0.33, -0.34));
}

TEST_F(FlightTasksTest,
       FailedNonNeutralWriteIsNotProducedAndImmediatelyNeutralizes) {
    ManualScheduler scheduler;
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 1.25;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.valid = true;
    state->nav_snapshot.store(nav);

    jihad::runtime::GuidanceCmdSnapshot guidance;
    guidance.nav_sample_time_s = nav.t;
    guidance.valid = true;
    state->guidance_snapshot.store(guidance);

    sink_->fail_next_write(jihad::hal::HalStatus::BUS_ERROR);
    ASSERT_TRUE(scheduler.run("control_step"));

    EXPECT_TRUE(state->control_computed_cmd.load());
    EXPECT_FALSE(state->control_produced_cmd.load());
    EXPECT_EQ(state->actuator_write_attempts.load(), 2U);
    EXPECT_EQ(state->actuator_command_failures.load(), 1U);
    EXPECT_EQ(state->actuator_commands_accepted.load(), 1U);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
    EXPECT_EQ(state->actuator_neutralization_failures.load(), 0U);
    EXPECT_EQ(state->actuator_fdir_state.load(),
              jihad::runtime::ActuatorFdirState::CommandWriteFailed);
    EXPECT_EQ(sink_->count(), 2U);
    EXPECT_EQ(sink_->last().fin_deflections, jihad::Vector4::Zero());
}

TEST_F(FlightTasksTest, FailedNeutralWriteIsLatchedAndNeverCountedAsNeutralized) {
    ManualScheduler scheduler;
    sink_->set_write_status(jihad::hal::HalStatus::TIMEOUT);
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    // No navigation snapshot exists, so control's only legal output is
    // neutral. The injected HAL timeout must remain visible.
    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_EQ(state->neutralized_control_ticks.load(), 0U);
    EXPECT_EQ(state->actuator_command_failures.load(), 1U);
    EXPECT_EQ(state->actuator_neutralization_failures.load(), 1U);
    EXPECT_EQ(state->last_actuator_write_status.load(),
              jihad::hal::HalStatus::TIMEOUT);
    EXPECT_EQ(state->actuator_fdir_state.load(),
              jihad::runtime::ActuatorFdirState::NeutralWriteFailed);
}

TEST_F(FlightTasksTest, HealthFeedbackFaultLatchesFdirBeforeNormalControl) {
    ManualScheduler scheduler;
    jihad::hal::ServoFeedback feedback;
    feedback.reachable = {true, true, false, true};
    feedback.status = jihad::hal::HalStatus::OK;
    feedback.timestamp_us = 900'000U;
    sink_->set_feedback(feedback);
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 1.0;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.valid = true;
    state->nav_snapshot.store(nav);
    jihad::runtime::GuidanceCmdSnapshot guidance;
    guidance.nav_sample_time_s = nav.t;
    guidance.valid = true;
    state->guidance_snapshot.store(guidance);

    ASSERT_TRUE(scheduler.run("health_step"));
    EXPECT_EQ(state->actuator_feedback_polls.load(), 0U)
        << "health task only schedules the serialized HAL poll";
    ASSERT_TRUE(scheduler.run("control_step"));

    EXPECT_EQ(state->actuator_feedback_polls.load(), 1U);
    EXPECT_EQ(state->actuator_feedback_failures.load(), 1U);
    EXPECT_EQ(state->actuator_reachable_mask.load(), 0x0BU);
    EXPECT_EQ(state->actuator_fdir_state.load(),
              jihad::runtime::ActuatorFdirState::ChannelUnreachable);
    EXPECT_FALSE(state->control_computed_cmd.load());
    EXPECT_FALSE(state->control_produced_cmd.load());
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
    EXPECT_EQ(sink_->last().fin_deflections, jihad::Vector4::Zero());
}

TEST_F(FlightTasksTest, ProductionAidingUsesSensorRateAndCachedGpsExpires) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc;
    sc.mlockall = false;
    sch->set_config(sc);

    RecordingFlightNavigation flight_nav;
    CountingGps gps;
    CountingBaro baro;
    CountingMag mag;
    jihad::dynamics::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    jihad::dynamics::FlightPhaseManager phase_manager(phase_cfg);

    auto bindings = make_bindings();
    bindings.nav = &flight_nav;
    bindings.sim_source = nullptr;
    bindings.gps = &gps;
    bindings.baro = &baro;
    bindings.mag = &mag;
    bindings.phase_manager = &phase_manager;
    bindings.launch_lat_rad = 0.0;
    bindings.launch_lon_rad = 0.0;
    bindings.launch_alt_m = 0.0;
    bindings.magnetic_declination_rad = 0.0;

    sink_->set_feedback_kind(jihad::hal::ServoFeedbackKind::CommandEcho);
    EXPECT_EQ(nullptr,
              jihad::runtime::register_flight_tasks(*sch, bindings))
        << "physical flight must not equate command echo with fin motion";
    sink_->set_feedback_kind(jihad::hal::ServoFeedbackKind::Measured);

    auto state = jihad::runtime::register_flight_tasks(*sch, bindings);
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(450));
    sch->stop();

    EXPECT_GT(flight_nav.calls(), 100U);
    EXPECT_TRUE(flight_nav.saw_gps_valid());
    EXPECT_TRUE(flight_nav.saw_gps_stale())
        << "a cached GPS fix must not be re-stamped as a new solution";
    EXPECT_TRUE(flight_nav.saw_baro_valid());
    EXPECT_TRUE(flight_nav.saw_baro_stale())
        << "a cached barometer sample must expire without a new sample_count";
    EXPECT_TRUE(flight_nav.saw_mag_valid());
    EXPECT_TRUE(flight_nav.saw_mag_stale())
        << "a cached magnetometer sample must expire without a new sample_count";
    EXPECT_EQ(state->alignment_sample_count, 1U)
        << "one cached magnetometer sample must contribute to alignment once";
    EXPECT_FALSE(state->alignment_valid)
        << "a repeated cached magnetometer sample cannot complete alignment";
    EXPECT_LE(gps.reads(), 7U) << "GPS I/O must not execute at nav rate";
    EXPECT_LE(baro.reads(), 14U) << "baro I/O must not execute at nav rate";
    EXPECT_LE(mag.reads(), 30U) << "mag I/O must not execute at nav rate";
}

TEST_F(FlightTasksTest, StaleMeasuredFeedbackLatchesPhysicalActuatorFdir) {
    ManualScheduler scheduler;
    RecordingFlightNavigation flight_nav;
    CountingGps gps;
    CountingBaro baro;
    CountingMag mag;
    jihad::dynamics::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    jihad::dynamics::FlightPhaseManager phase_manager(phase_cfg);

    auto bindings = make_bindings();
    bindings.nav = &flight_nav;
    bindings.sim_source = nullptr;
    bindings.gps = &gps;
    bindings.baro = &baro;
    bindings.mag = &mag;
    bindings.phase_manager = &phase_manager;
    bindings.launch_lat_rad = 0.0;
    bindings.launch_lon_rad = 0.0;
    bindings.launch_alt_m = 0.0;
    bindings.magnetic_declination_rad = 0.0;

    jihad::hal::ServoFeedback feedback;
    feedback.reachable.fill(true);
    feedback.status = jihad::hal::HalStatus::OK;
    feedback.timestamp_us = 1'000'000U;
    sink_->set_feedback(feedback);

    auto state = jihad::runtime::register_flight_tasks(
        scheduler, bindings);
    ASSERT_NE(state, nullptr);
    jihad::runtime::NavStateSnapshot nav;
    nav.t = 2.0;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.valid = true;
    state->nav_snapshot.store(nav);

    EXPECT_EQ(state->actuator_feedback_polls.load(), 0U);
    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_EQ(state->actuator_fdir_state.load(),
              jihad::runtime::ActuatorFdirState::FeedbackStale);
    EXPECT_EQ(state->actuator_feedback_polls.load(), 1U)
        << "the physical path must validate feedback before its first command";
    EXPECT_EQ(state->actuator_feedback_failures.load(), 1U);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
}

TEST_F(FlightTasksTest, ContradictoryAidingIdentityLatchesFault) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc;
    sc.mlockall = false;
    sch->set_config(sc);

    RecordingFlightNavigation flight_nav;
    CountingGps gps;
    ContradictoryBaro baro;
    CountingMag mag;
    jihad::dynamics::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    jihad::dynamics::FlightPhaseManager phase_manager(phase_cfg);

    auto bindings = make_bindings();
    bindings.nav = &flight_nav;
    bindings.sim_source = nullptr;
    bindings.gps = &gps;
    bindings.baro = &baro;
    bindings.mag = &mag;
    bindings.phase_manager = &phase_manager;
    bindings.launch_lat_rad = 0.0;
    bindings.launch_lon_rad = 0.0;
    bindings.launch_alt_m = 0.0;
    bindings.magnetic_declination_rad = 0.0;

    auto state = jihad::runtime::register_flight_tasks(*sch, bindings);
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(130));
    sch->stop();

    EXPECT_TRUE(state->baro_source_identity_fault)
        << "advancing sample_count with a frozen timestamp must fail loud";
}

// ---------------------------------------------------------------------------
// 3. Successful registration returns a non-null FlightLoopState and
//    actually starts ticking.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, RegisterAndRun_500ms) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);

    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    sch->stop();

    const auto nav_ticks       = state->nav_ticks.load();
    const auto guidance_ticks  = state->guidance_ticks.load();
    const auto control_ticks   = state->control_ticks.load();
    const auto telemetry_ticks = state->telemetry_ticks.load();
    const auto health_ticks    = state->health_ticks.load();

    // 500 ms @ 1 kHz ≈ 500 nav ticks (±30 % host tolerance).
    EXPECT_NEAR(static_cast<int64_t>(nav_ticks),       500, 150);
    // 500 ms @ 100 Hz ≈ 50 guidance ticks.
    EXPECT_NEAR(static_cast<int64_t>(guidance_ticks),   50,  20);
    // 500 ms @ 250 Hz ≈ 125 control ticks.
    EXPECT_NEAR(static_cast<int64_t>(control_ticks),   125,  40);
    // 500 ms @ 50 Hz ≈ 25 telemetry ticks.
    EXPECT_NEAR(static_cast<int64_t>(telemetry_ticks),  25,  10);
    // 500 ms @ 10 Hz ≈ 5 health ticks.
    EXPECT_NEAR(static_cast<int64_t>(health_ticks),      5,   3);

    // Sink received a command — the full IMU → nav → control →
    // allocator → sink path executed end-to-end.
    EXPECT_TRUE(state->control_produced_cmd.load());
    EXPECT_GT(sink_->count(), 0u);
}

TEST_F(FlightTasksTest, OptionalBoardHealthHookRunsAtHealthRate) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc;
    sc.mlockall = false;
    sch->set_config(sc);

    g_health_hook_calls.store(0U, std::memory_order_relaxed);
    auto bindings = make_bindings();
    bindings.health_hook = &counting_health_hook;
    auto state = jihad::runtime::register_flight_tasks(*sch, bindings);
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(350));
    sch->stop();

    const auto health_ticks = state->health_ticks.load();
    EXPECT_GT(health_ticks, 0U);
    EXPECT_EQ(g_health_hook_calls.load(std::memory_order_relaxed), health_ticks);
}

TEST_F(FlightTasksTest, TelemetryPublishesNavigationHealthWithSampleIdentity) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc;
    sc.mlockall = false;
    sch->set_config(sc);

    DiagnosticNavigation diagnostic_nav;
    TelemetryCapture capture;
    auto bindings = make_bindings();
    bindings.nav = &diagnostic_nav;
    bindings.telemetry_writer = &capture_telemetry;
    bindings.telemetry_writer_user = &capture;

    auto state = jihad::runtime::register_flight_tasks(*sch, bindings);
    ASSERT_NE(state, nullptr);
    state->nav_failed_ticks.store(42U, std::memory_order_relaxed);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(160));
    sch->stop();

    ASSERT_GT(capture.writes.load(std::memory_order_acquire), 0U);
    EXPECT_EQ(state->telemetry_frames_sent.load(), capture.writes.load());
    EXPECT_EQ(state->telemetry_send_failures.load(), 0U);
    EXPECT_EQ(state->telemetry_unavailable_ticks.load(), 0U);

    const auto decoded = jihad::protocols::bridge::v1::decode_nav_state(
        capture.bytes.data(), capture.bytes.size());
    ASSERT_TRUE(decoded.has_value());
    EXPECT_GT(decoded->sample_time_us, 0U);
    EXPECT_EQ(decoded->nav_health,
              static_cast<std::uint8_t>(
                  jihad::gnc::NavigationHealth::Degraded));
    EXPECT_EQ(decoded->failure_reason,
              static_cast<std::uint8_t>(
                  jihad::gnc::NavigationFailureReason::InvalidGpsMeasurement));
    EXPECT_TRUE(decoded->state_valid);
    EXPECT_EQ(decoded->flight_phase, 5U);
    EXPECT_EQ(decoded->reset_count, 7U);
    EXPECT_EQ(decoded->nav_failed_ticks, 42U);
}

TEST_F(FlightTasksTest, MissingTelemetryTransportIsCountedNotFaked) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc;
    sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(state, nullptr);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    EXPECT_EQ(state->telemetry_frames_sent.load(), 0U);
    EXPECT_GT(state->telemetry_unavailable_ticks.load(), 0U);
}

TEST_F(FlightTasksTest, EqualTimeFailureEdgeIsTelemeteredExactlyOnce) {
    ManualScheduler scheduler;
    TelemetryCapture capture;
    auto bindings = make_bindings();
    bindings.telemetry_writer = &capture_telemetry;
    bindings.telemetry_writer_user = &capture;
    auto state = jihad::runtime::register_flight_tasks(scheduler, bindings);
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 8.5;
    nav.flight_phase = static_cast<int>(
        jihad::dynamics::FlightPhase::PoweredAscent);
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.valid = true;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("telemetry_step"));
    ASSERT_EQ(capture.writes.load(std::memory_order_acquire), 1U);

    // The same physical sample causes a failure. Preserve its timestamp, but
    // publish the changed diagnostic identity instead of dropping the edge as
    // a duplicate or fabricating a receipt-time sample.
    nav.nav_health = jihad::gnc::NavigationHealth::Failed;
    nav.nav_failure_reason =
        jihad::gnc::NavigationFailureReason::InvalidImuMeasurement;
    nav.nav_reset_count = 1U;
    nav.valid = false;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("telemetry_step"));
    ASSERT_EQ(capture.writes.load(std::memory_order_acquire), 2U);

    const auto failed = jihad::protocols::bridge::v1::decode_nav_state(
        capture.bytes.data(), capture.bytes.size());
    ASSERT_TRUE(failed.has_value());
    EXPECT_EQ(failed->sample_time_us, 8'500'000U);
    EXPECT_EQ(failed->flight_phase, static_cast<std::uint8_t>(
        jihad::dynamics::FlightPhase::PoweredAscent));
    EXPECT_EQ(failed->nav_health, static_cast<std::uint8_t>(
        jihad::gnc::NavigationHealth::Failed));
    EXPECT_FALSE(failed->state_valid);

    ASSERT_TRUE(scheduler.run("telemetry_step"));
    EXPECT_EQ(capture.writes.load(std::memory_order_acquire), 2U);
    EXPECT_EQ(state->telemetry_duplicate_sample_ticks.load(), 1U);
}

TEST_F(FlightTasksTest,
       FailedZeroCarrierKeepsSampleTimeAndPhaseThroughTelemetry) {
    ManualScheduler scheduler;
    FailedCarrierNavigation failed_nav;
    ScriptedImuSource scripted_imu;
    CountingGps gps;
    CountingBaro baro;
    CountingMag mag;
    TelemetryCapture capture;
    jihad::dynamics::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    jihad::dynamics::FlightPhaseManager phase_manager(phase_cfg);

    auto bindings = make_bindings();
    bindings.nav = &failed_nav;
    bindings.imu = &scripted_imu;
    bindings.sim_source = nullptr;
    bindings.gps = &gps;
    bindings.baro = &baro;
    bindings.mag = &mag;
    bindings.phase_manager = &phase_manager;
    bindings.launch_lat_rad = 0.0;
    bindings.launch_lon_rad = 0.0;
    bindings.launch_alt_m = 0.0;
    bindings.magnetic_declination_rad = 0.0;
    bindings.telemetry_writer = &capture_telemetry;
    bindings.telemetry_writer_user = &capture;

    auto state = jihad::runtime::register_flight_tasks(scheduler, bindings);
    ASSERT_NE(state, nullptr);
    scripted_imu.set(4.75, 0.0);
    ASSERT_TRUE(scheduler.run("nav_step"));

    jihad::runtime::NavStateSnapshot snapshot;
    ASSERT_TRUE(state->nav_snapshot.load(snapshot));
    EXPECT_DOUBLE_EQ(snapshot.t, 4.75);
    EXPECT_EQ(snapshot.flight_phase, static_cast<int>(
        jihad::dynamics::FlightPhase::Armed));
    EXPECT_FALSE(snapshot.valid);
    EXPECT_EQ(snapshot.nav_health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(phase_manager.phase(), jihad::dynamics::FlightPhase::SafeMode);

    ASSERT_TRUE(scheduler.run("telemetry_step"));
    ASSERT_EQ(capture.writes.load(std::memory_order_acquire), 1U);
    const auto frame = jihad::protocols::bridge::v1::decode_nav_state(
        capture.bytes.data(), capture.bytes.size());
    ASSERT_TRUE(frame.has_value());
    EXPECT_EQ(frame->sample_time_us, 4'750'000U);
    EXPECT_EQ(frame->flight_phase, static_cast<std::uint8_t>(
        jihad::dynamics::FlightPhase::Armed));
    EXPECT_EQ(frame->nav_health, static_cast<std::uint8_t>(
        jihad::gnc::NavigationHealth::Failed));
    EXPECT_FALSE(frame->state_valid);

    // The failing sample remains causally bound to Armed, while the manager
    // latches SafeMode for the next transaction. That next phase identity is
    // carried intact to navigation, guidance/control gating, and telemetry.
    scripted_imu.set(4.751, 0.0);
    ASSERT_TRUE(scheduler.run("nav_step"));
    ASSERT_TRUE(state->nav_snapshot.load(snapshot));
    EXPECT_EQ(snapshot.flight_phase, static_cast<int>(
        jihad::dynamics::FlightPhase::SafeMode));
    EXPECT_EQ(snapshot.phase_epoch, 1U);
    EXPECT_EQ(snapshot.phase_transition_reason,
              jihad::dynamics::FlightPhaseTransitionReason::NavigationFailure);
    EXPECT_DOUBLE_EQ(snapshot.phase_start_time_s, 4.75);

    const auto applied_before = sink_->count();
    ASSERT_TRUE(scheduler.run("guidance_step"));
    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_GT(sink_->count(), applied_before);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);

    ASSERT_TRUE(scheduler.run("telemetry_step"));
    const auto safe_frame = jihad::protocols::bridge::v1::decode_nav_state(
        capture.bytes.data(), capture.bytes.size());
    ASSERT_TRUE(safe_frame.has_value());
    EXPECT_EQ(safe_frame->flight_phase,
              jihad::protocols::bridge::v1::kSafeModeFlightPhaseRaw);
    EXPECT_EQ(safe_frame->phase_start_time_us, 4'750'000U);
    EXPECT_EQ(safe_frame->phase_epoch, 1U);
    EXPECT_EQ(safe_frame->phase_transition_reason, static_cast<std::uint8_t>(
        jihad::dynamics::FlightPhaseTransitionReason::NavigationFailure));
}

TEST_F(FlightTasksTest, PhaseTransitionBecomesVisibleOnNextNavTick) {
    ManualScheduler scheduler;
    RecordingFlightNavigation flight_nav;
    ScriptedImuSource scripted_imu;
    CountingGps gps;
    CountingBaro baro;
    CountingMag mag;
    jihad::dynamics::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    phase_cfg.launch_hold_s = 0.0;
    jihad::dynamics::FlightPhaseManager phase_manager(phase_cfg);

    auto bindings = make_bindings();
    bindings.nav = &flight_nav;
    bindings.imu = &scripted_imu;
    bindings.sim_source = nullptr;
    bindings.gps = &gps;
    bindings.baro = &baro;
    bindings.mag = &mag;
    bindings.phase_manager = &phase_manager;
    bindings.launch_lat_rad = 0.0;
    bindings.launch_lon_rad = 0.0;
    bindings.launch_alt_m = 0.0;
    bindings.magnetic_declination_rad = 0.0;

    auto state = jihad::runtime::register_flight_tasks(scheduler, bindings);
    ASSERT_NE(state, nullptr);

    scripted_imu.set(1.0, 3.0 * 9.80665);
    ASSERT_TRUE(scheduler.run("nav_step"));
    jihad::runtime::NavStateSnapshot first;
    ASSERT_TRUE(state->nav_snapshot.load(first));
    EXPECT_EQ(flight_nav.last_input_phase(), static_cast<int>(
        jihad::dynamics::FlightPhase::Armed));
    EXPECT_EQ(first.flight_phase, static_cast<int>(
        jihad::dynamics::FlightPhase::Armed));
    EXPECT_EQ(phase_manager.phase(), jihad::dynamics::FlightPhase::Launch);

    // Guidance between the two nav ticks observes the same phase navigation
    // and the sensor matrix consumed for t=1.0.
    ASSERT_TRUE(scheduler.run("guidance_step"));

    scripted_imu.set(1.001, 3.0 * 9.80665);
    ASSERT_TRUE(scheduler.run("nav_step"));
    jihad::runtime::NavStateSnapshot second;
    ASSERT_TRUE(state->nav_snapshot.load(second));
    EXPECT_EQ(flight_nav.last_input_phase(), static_cast<int>(
        jihad::dynamics::FlightPhase::Launch));
    EXPECT_EQ(second.flight_phase, static_cast<int>(
        jihad::dynamics::FlightPhase::Launch));
    EXPECT_EQ(phase_manager.phase(),
              jihad::dynamics::FlightPhase::PoweredAscent);
}

// ---------------------------------------------------------------------------
// 4. Sink count is non-decreasing and bounded by control task ticks.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, SinkCountBoundedByControlTicks) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    const auto control_ticks = state->control_ticks.load();
    EXPECT_LE(sink_->count(), control_ticks)
        << "Sink applies cannot exceed control task firings.";
    // And it must have fired SOMETHING (not just early-returned on
    // missing nav snapshot for the full duration).
    EXPECT_GT(sink_->count(), 0u);
}

// ---------------------------------------------------------------------------
// 5. NavSnapshot is published — control task does not starve forever.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, ControlNotStarved) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    // Some early-tick starvation is OK (nav may not have written
    // before the first control tick fires) but it must not be > 5 %
    // of total control invocations.
    const auto total    = state->control_ticks.load();
    const auto starved  = state->control_starved.load();
    ASSERT_GT(total, 0u);
    EXPECT_LT(static_cast<double>(starved) / static_cast<double>(total), 0.05)
        << "starved=" << starved << " total=" << total;
}

// @req SR-RT-FLIGHT-TASKS-001
TEST_F(FlightTasksTest, PreResetGuidanceIsRejectedUntilNewGenerationPublishes) {
    ManualScheduler scheduler;
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 1.0;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.nav_reset_count = 4U;
    nav.valid = true;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("guidance_step"));

    jihad::runtime::GuidanceCmdSnapshot old_guidance;
    ASSERT_TRUE(state->guidance_snapshot.load(old_guidance));
    ASSERT_TRUE(old_guidance.valid);
    EXPECT_DOUBLE_EQ(old_guidance.nav_sample_time_s, nav.t);
    EXPECT_EQ(old_guidance.nav_reset_count, nav.nav_reset_count);

    // Navigation fails and is explicitly reset/reinitialized entirely before
    // the next guidance tick. Control runs first at its faster cadence.
    nav.t = 1.002;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.nav_failure_reason = jihad::gnc::NavigationFailureReason::None;
    nav.nav_reset_count = 5U;
    nav.valid = true;
    state->nav_snapshot.store(nav);

    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_FALSE(state->control_produced_cmd.load());
    EXPECT_EQ(state->stale_guidance_rejections.load(), 1U);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
    EXPECT_EQ(sink_->count(), 1U);

    // The next guidance tick consumes the recovered state and publishes the
    // new generation. Authority may then resume.
    ASSERT_TRUE(scheduler.run("guidance_step"));
    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_TRUE(state->control_produced_cmd.load());
    EXPECT_EQ(state->stale_guidance_rejections.load(), 1U);
    EXPECT_EQ(sink_->count(), 2U);

    // A newer navigation sample in the same generation may continue using
    // the held guidance command (the intended multi-rate zero-order hold).
    nav.t = 1.004;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_EQ(state->stale_guidance_rejections.load(), 1U);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
    EXPECT_EQ(sink_->count(), 3U);
}

// @req SR-RT-FLIGHT-TASKS-001
TEST_F(FlightTasksTest, InvalidNavigationClearsHeldGuidanceSnapshot) {
    ManualScheduler scheduler;
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 2.0;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.nav_reset_count = 8U;
    nav.valid = true;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("guidance_step"));

    jihad::runtime::GuidanceCmdSnapshot guidance;
    ASSERT_TRUE(state->guidance_snapshot.load(guidance));
    ASSERT_TRUE(guidance.valid);

    nav.t = 2.001;
    nav.nav_health = jihad::gnc::NavigationHealth::Failed;
    nav.nav_failure_reason =
        jihad::gnc::NavigationFailureReason::InvalidImuMeasurement;
    nav.nav_reset_count = 9U;
    nav.valid = false;
    state->nav_snapshot.store(nav);
    ASSERT_TRUE(scheduler.run("guidance_step"));

    ASSERT_TRUE(state->guidance_snapshot.load(guidance));
    EXPECT_FALSE(guidance.valid);
    EXPECT_DOUBLE_EQ(guidance.nav_sample_time_s, -1.0);
    EXPECT_EQ(guidance.nav_reset_count, 0U);
}

// @req SR-RT-FLIGHT-TASKS-001
TEST_F(FlightTasksTest, FutureDatedGuidanceSnapshotIsRejected) {
    ManualScheduler scheduler;
    auto state = jihad::runtime::register_flight_tasks(
        scheduler, make_bindings());
    ASSERT_NE(state, nullptr);

    jihad::runtime::NavStateSnapshot nav;
    nav.t = 3.0;
    nav.flight_phase = 5;
    nav.nav_health = jihad::gnc::NavigationHealth::Healthy;
    nav.nav_reset_count = 12U;
    nav.valid = true;
    state->nav_snapshot.store(nav);

    jihad::runtime::GuidanceCmdSnapshot guidance;
    guidance.nav_sample_time_s = 3.001;
    guidance.nav_reset_count = nav.nav_reset_count;
    guidance.valid = true;
    state->guidance_snapshot.store(guidance);

    ASSERT_TRUE(scheduler.run("control_step"));
    EXPECT_FALSE(state->control_produced_cmd.load());
    EXPECT_EQ(state->stale_guidance_rejections.load(), 1U);
    EXPECT_EQ(state->neutralized_control_ticks.load(), 1U);
    EXPECT_EQ(sink_->count(), 1U);
}

// ---------------------------------------------------------------------------
// 6. Deadline miss budget — nav task must hit its 800 µs deadline.
//    On a non-RT host this can flake; we assert a generous ceiling
//    so the strict <100 µs gate is reserved for HIL (Sprint A.7).
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, NoExcessiveDeadlineMisses) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());

    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto stats = sch->stats();
    sch->stop();

    // Generous host tolerance — < 50 % deadline misses on HARD_RT.
    // Strict gate is in HIL.  This still catches "the EKF blew up
    // and step() now takes 10 ms" regressions.
    const auto total  = stats.hard_rt.ticks_executed;
    const auto missed = stats.hard_rt.deadline_misses;
    ASSERT_GT(total, 0u);
    EXPECT_LT(static_cast<double>(missed) / static_cast<double>(total), 0.50)
        << "miss_ratio = " << missed << "/" << total;
}

// ---------------------------------------------------------------------------
// 7. The NavStateSnapshot seqlock version progresses while running.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, NavSnapshotVersionAdvances) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);

    EXPECT_EQ(0u, state->nav_snapshot.version());
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    const uint32_t v_mid = state->nav_snapshot.version();
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    const uint32_t v_end = state->nav_snapshot.version();
    sch->stop();

    EXPECT_GT(v_mid, 0u);
    EXPECT_GT(v_end, v_mid);
}

// ---------------------------------------------------------------------------
// 8. Snapshot content is sensible — quaternion is unit, t > 0.
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, NavSnapshotPayloadIsSensible) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    ASSERT_NE(nullptr, state);
    ASSERT_TRUE(sch->start());
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    jihad::runtime::NavStateSnapshot snap;
    ASSERT_TRUE(state->nav_snapshot.load(snap));
    EXPECT_TRUE(snap.valid);
    EXPECT_GT(snap.t, 0.0);
    const double qnorm = std::sqrt(snap.quat[0] * snap.quat[0] +
                                   snap.quat[1] * snap.quat[1] +
                                   snap.quat[2] * snap.quat[2] +
                                   snap.quat[3] * snap.quat[3]);
    EXPECT_NEAR(qnorm, 1.0, 1e-9);
    // Mock IMU emits a constant body-z rate.
    EXPECT_NEAR(snap.omega_body[2], 0.05, 1e-9);
    // Simulation/replay phase must survive the navigation adapter. Truth and
    // estimator backends are not required to copy this non-kinematic field.
    EXPECT_EQ(snap.flight_phase, 5);
    // The flight runtime, not a simulation oracle, maintains the scheduler
    // predecessor required by laws that explicitly consume q[n-1].
    EXPECT_TRUE(snap.has_previous_q_dynamic_pa);
    EXPECT_TRUE(std::isfinite(snap.previous_q_dynamic_pa));
    EXPECT_GE(snap.previous_q_dynamic_pa, 0.0);
}

// ---------------------------------------------------------------------------
// 9. add_task rejection mid-registration → registrar returns nullptr
//    cleanly (scheduler is in a sane state to retry later).
// ---------------------------------------------------------------------------
TEST_F(FlightTasksTest, RegistrationOnRunningSchedulerIsRejected) {
    auto sch = jihad::rt::make_scheduler();
    SchedulerConfig sc; sc.mlockall = false;
    sch->set_config(sc);

    // Pre-start the scheduler with a stand-in task.
    jihad::rt::Task pre;
    pre.name = "pre"; pre.rate_hz = 100;
    pre.prio = Priority::SOFT_RT;
    pre.step = []{};
    ASSERT_TRUE(sch->add_task(std::move(pre)));
    ASSERT_TRUE(sch->start());

    // add_task() will be rejected because the scheduler is running.
    auto state = jihad::runtime::register_flight_tasks(*sch, make_bindings());
    EXPECT_EQ(nullptr, state);

    sch->stop();
}

// ---------------------------------------------------------------------------
// 10. apply_sensor_phase_mask (J-PIPELINE.E2E.8.2, Gap #1) — the board twin
//     of the sim ClosedLoopRunner's per-phase aiding-sensor gate. Pure
//     deterministic unit tests (no scheduler) — the masking LOGIC must mirror
//     gnc::SensorPhaseMask::row_for_phase EXACTLY (Rule #23).
// ---------------------------------------------------------------------------
namespace {
jihad::runtime::SensorPhaseMatrix make_authored_matrix() noexcept {
    // boost: gps OFF, baro/mag ON; coast: all ON; terminal: gps ON, baro OFF.
    jihad::runtime::SensorPhaseMatrix m;
    m.present = 1;
    m.boost    = {/*gps*/0, /*baro*/1, /*mag*/1, 0};
    m.coast    = {/*gps*/1, /*baro*/1, /*mag*/1, 0};
    m.terminal = {/*gps*/1, /*baro*/0, /*mag*/1, 0};
    return m;
}
}  // namespace

TEST(SensorPhaseMaskTest, AbsentMatrixIsNoOpAllOnLegacy) {
    // present == 0 (default-constructed, matches the legacy zero `reserved`)
    // ⇒ every aiding flag stays default-true (Rule #20 bit-exact).
    jihad::gnc::SimSnapshot snap;  // all *_available default true
    jihad::runtime::SensorPhaseMatrix m;  // present == 0
    jihad::runtime::apply_sensor_phase_mask(snap, m, /*flight_phase=*/0);
    EXPECT_TRUE(snap.gps_available);
    EXPECT_TRUE(snap.baro_available);
    EXPECT_TRUE(snap.mag_available);
}

TEST(SensorPhaseMaskTest, BoostPhaseGatesGpsOff) {
    jihad::gnc::SimSnapshot snap;
    const auto m = make_authored_matrix();
    // flight_phase 0..5 ⇒ boost bucket (gps OFF).
    jihad::runtime::apply_sensor_phase_mask(snap, m, /*flight_phase=*/0);
    EXPECT_FALSE(snap.gps_available);
    EXPECT_TRUE(snap.baro_available);
    EXPECT_TRUE(snap.mag_available);
}

TEST(SensorPhaseMaskTest, PhaseBucketRangesMirrorSimMask) {
    const auto m = make_authored_matrix();
    // boost [0,5]: gps off
    for (int p : {0, 3, 5}) {
        jihad::gnc::SimSnapshot s;
        jihad::runtime::apply_sensor_phase_mask(s, m, p);
        EXPECT_FALSE(s.gps_available) << "phase " << p << " should be boost";
    }
    // coast [6,10]: all on
    for (int p : {6, 8, 10}) {
        jihad::gnc::SimSnapshot s;
        jihad::runtime::apply_sensor_phase_mask(s, m, p);
        EXPECT_TRUE(s.gps_available);
        EXPECT_TRUE(s.baro_available);
        EXPECT_TRUE(s.mag_available) << "phase " << p << " should be coast";
    }
    // terminal [11+]: baro off
    for (int p : {11, 13, 14, 255}) {
        jihad::gnc::SimSnapshot s;
        jihad::runtime::apply_sensor_phase_mask(s, m, p);
        EXPECT_FALSE(s.baro_available) << "phase " << p << " should be terminal";
        EXPECT_TRUE(s.gps_available);
    }
}
