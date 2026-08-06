// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/host_replay/host_replay.cpp
// @req SR-FLIGHT-PACKAGE-002
// @req SR-BEN-001
//
// J-PIPELINE.E2E.HOST-REPLAY-HARNESS (Phase 7.2). See host_replay.hpp.

#include "host_replay.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <limits>
#include <thread>

#include "jihad/gnc/types.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/imu_source.hpp"

namespace jihad::bench {

namespace {

// ---------------------------------------------------------------------------
// ReplayImuSource — emits canned samples in order. Each `latest()` call
// advances one sample and clamps at the last (so the nav task keeps a
// valid stream even after the canned data is exhausted). Advancing by
// call (not wall-clock) makes the VALUE stream reproducible run-to-run.
// ---------------------------------------------------------------------------
class ReplayImuSource final : public runtime::IImuSource {
public:
    explicit ReplayImuSource(const std::vector<CannedImuSample>& s) noexcept
        : samples_(s) {}

    runtime::ImuSample latest() noexcept override {
        runtime::ImuSample out;
        if (samples_.empty()) {
            out.valid = false;
            return out;
        }
        const std::size_t n   = samples_.size();
        const std::size_t cur = idx_.fetch_add(1, std::memory_order_relaxed);
        const CannedImuSample& s = samples_[cur < n ? cur : n - 1];
        out.t                = s.t;
        out.angular_velocity = gnc::StoredVec3(s.gyro[0], s.gyro[1], s.gyro[2]);
        out.accel_body       = gnc::StoredVec3(s.accel[0], s.accel[1], s.accel[2]);
        out.has_accel        = s.has_accel;
        out.valid            = true;
        return out;
    }

private:
    const std::vector<CannedImuSample>& samples_;
    std::atomic<std::size_t>            idx_{0};
};

// ---------------------------------------------------------------------------
// RecordingActuatorSink — captures the first `cap` control commands.
// Pre-sized buffers + an atomic write index keep `apply()` allocation-free
// on the HARD_RT thread (Rule #2). Commands beyond `cap` are dropped (the
// harness stops the scheduler once `cap` is reached anyway).
// ---------------------------------------------------------------------------
class RecordingActuatorSink final : public runtime::IActuatorSink {
public:
    explicit RecordingActuatorSink(std::size_t cap) noexcept
        : cap_(cap), fin_(cap, 0.0), tvc_p_(cap, 0.0), tvc_y_(cap, 0.0) {}

    runtime::ActuatorApplyResult apply(
        const gnc::ActuatorCmd& cmd,
        hal::Timestamp) noexcept override {
        const std::size_t i = count_.fetch_add(1, std::memory_order_acq_rel);
        if (i < cap_) {
            fin_[i]   = static_cast<double>(cmd.fin_deflections(0));
            tvc_p_[i] = static_cast<double>(cmd.tvc_gimbal(0));
            tvc_y_[i] = static_cast<double>(cmd.tvc_gimbal(1));
        }
        return {hal::HalStatus::OK, true};
    }
    bool ready() const noexcept override { return true; }
    hal::ServoFeedbackKind feedback_kind() const noexcept override {
        return hal::ServoFeedbackKind::Measured;
    }
    runtime::ActuatorHealthSnapshot poll_health() noexcept override {
        runtime::ActuatorHealthSnapshot out;
        out.ready = true;
        out.feedback_kind = hal::ServoFeedbackKind::Measured;
        out.feedback.reachable.fill(true);
        out.feedback.status = hal::HalStatus::OK;
        out.last_write_status = hal::HalStatus::OK;
        return out;
    }

    std::size_t count() const noexcept {
        return count_.load(std::memory_order_acquire);
    }

    void harvest(HostReplayResult& out) const noexcept {
        const std::size_t n = std::min(count(), cap_);
        out.fin_commands.assign(fin_.begin(), fin_.begin() + n);
        out.tvc_pitch.assign(tvc_p_.begin(), tvc_p_.begin() + n);
        out.tvc_yaw.assign(tvc_y_.begin(), tvc_y_.begin() + n);
    }

private:
    std::size_t              cap_;
    std::vector<double>      fin_;
    std::vector<double>      tvc_p_;
    std::vector<double>      tvc_y_;
    std::atomic<std::size_t> count_{0};
};

}  // namespace

HostReplayResult run_host_replay(
    runtime::FlightTaskBindings        bindings,
    const std::vector<CannedImuSample>& samples,
    const HostReplayConfig&             cfg) noexcept
{
    HostReplayResult result;

    if (samples.empty()) {
        result.error = "host-replay: empty canned IMU sample stream";
        return result;
    }
    if (cfg.max_control_samples == 0) {
        result.error = "host-replay: max_control_samples must be > 0";
        return result;
    }
    const auto valid_rate = [](double value) noexcept {
        if (!std::isfinite(value) || value < 1.0 ||
            value > static_cast<double>(
                std::numeric_limits<std::uint32_t>::max())) {
            return false;
        }
        const auto converted = static_cast<std::uint32_t>(value);
        return static_cast<double>(converted) == value;
    };
    if (!valid_rate(cfg.nav_rate_hz) ||
        !valid_rate(cfg.guidance_rate_hz) ||
        !valid_rate(cfg.control_rate_hz)) {
        result.error =
            "host-replay: scheduler rates must be finite positive integers";
        return result;
    }

    ReplayImuSource       imu(samples);
    RecordingActuatorSink sink(cfg.max_control_samples);

    // Inject the replay plumbing; the caller-supplied GNC chain stays.
    bindings.imu           = &imu;
    bindings.actuator_sink = &sink;

    runtime::FlightTasksConfig tasks_cfg;
    tasks_cfg.nav_rate_hz      = static_cast<uint32_t>(cfg.nav_rate_hz);
    tasks_cfg.guidance_rate_hz = static_cast<uint32_t>(cfg.guidance_rate_hz);
    tasks_cfg.control_rate_hz  = static_cast<uint32_t>(cfg.control_rate_hz);

    auto sch = rt::make_scheduler();
    if (!sch) {
        result.error = "host-replay: make_scheduler() returned null";
        return result;
    }
    rt::SchedulerConfig sc;
    sc.mlockall         = false;   // host process lacks CAP_IPC_LOCK
    sc.set_thread_names = false;
    sch->set_config(sc);

    auto state = runtime::register_flight_tasks(*sch, bindings, tasks_cfg);
    if (!state) {
        result.error =
            "host-replay: register_flight_tasks rejected the bindings "
            "(a required nav/guidance/autopilot/allocator pointer is null)";
        return result;
    }

    if (!sch->start()) {
        result.error = "host-replay: scheduler failed to start";
        return result;
    }

    const auto deadline = std::chrono::steady_clock::now() +
                          std::chrono::milliseconds(cfg.wallclock_budget_ms);
    while (sink.count() < cfg.max_control_samples &&
           std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    sch->stop();

    sink.harvest(result);
    result.nav_ticks      = state->nav_ticks.load(std::memory_order_acquire);
    result.guidance_ticks = state->guidance_ticks.load(std::memory_order_acquire);
    result.control_ticks  = state->control_ticks.load(std::memory_order_acquire);
    result.neutralized_control_ticks =
        state->neutralized_control_ticks.load(std::memory_order_acquire);
    runtime::NavStateSnapshot nav_snap;
    if (state->nav_snapshot.load(nav_snap) && nav_snap.valid) {
        result.last_nav_valid = true;
        result.last_nav_t = static_cast<double>(nav_snap.t);
        for (std::size_t i = 0; i < 3; ++i) {
            result.last_nav_pos_ned[i] = static_cast<double>(nav_snap.pos_ned[i]);
            result.last_nav_vel_ned[i] = static_cast<double>(nav_snap.vel_ned[i]);
        }
    }
    result.ok             = true;
    return result;
}

}  // namespace jihad::bench
