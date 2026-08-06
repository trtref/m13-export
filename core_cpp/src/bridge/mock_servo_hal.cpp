// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/mock_servo_hal.cpp — implementation of the
// software-only servo HAL used by the bridge daemon (J-R4.8.2).
// @req SR-BRIDGE-DAEMON-004
//
// CATEGORY: design_only
// (Software-only bench/host mock — never flies. The real flight HALs
//  are RpiPwmHal/StmFdcanHal (R4.7.x); this stand-in is injected by
//  apps/bridge_daemon + the pybind factory + unit tests only. Lives in
//  the jihad_core_design library alongside mock_hal_factory.cpp, so the
//  per-tick std::mutex + command_log push_back here are exempt from the
//  real-time tick budget (Rule #26 applies to flight code only). Moved
//  out of jihad_core_flight in J-R7.39.4 to close bridge-audit M2 — it
//  must NOT reach the ARM image (Rule #6).)

#include "jihad/bridge/mock_servo_hal.hpp"

#include <cmath>

namespace jihad::bridge {

MockServoHal::MockServoHal(MockServoHalConfig cfg)
    : cfg_(cfg),
      drop_rng_(cfg.faults.random_drop_seed)
{
    command_log_.reserve(cfg_.reserve_log_entries);
    last_meas_.fill(0.0);
    last_cmd_.fill(0.0);
}

void MockServoHal::write_command(uint64_t                                seq,
                                 const std::array<double, kFinChannels>& fin_rad,
                                 uint64_t                                wall_time_us) noexcept
{
    // random_drop (J-MFI): a dropped tick means the command never reaches
    // the actuator, so the synthetic plant state is left unchanged this
    // tick (the servo holds its previous position). The PRNG is only
    // drawn when the knob is armed, so the no-fault path is bit-exact.
    bool dropped = false;
    if (cfg_.faults.random_drop && cfg_.faults.random_drop_rate > 0.0f) {
        std::uniform_real_distribution<double> dist(0.0, 1.0);
        dropped = dist(drop_rng_) < static_cast<double>(cfg_.faults.random_drop_rate);
    }

    if (!dropped) {
        // Update synthetic plant state: first-order lag toward command.
        for (std::size_t i = 0; i < kFinChannels; ++i) {
            const double cmd  = fin_rad[i];
            const double lag  = cfg_.lag_factor;
            last_meas_[i] = (1.0 - lag) * cmd + lag * last_meas_[i];
            last_cmd_[i]  = cmd;
        }
    }

    // Append to log under mutex so snapshot_command_log() observers see
    // a consistent vector. The daemon's tick thread is the only writer;
    // contention with snapshot readers is rare. The command is logged
    // even when dropped — the daemon *issued* it; the drop happened at
    // the (mock) HAL boundary.
    {
        std::lock_guard<std::mutex> lock(log_mutex_);
        command_log_.push_back(MockCommandLogEntry{seq, wall_time_us, fin_rad});
    }
    command_count_.fetch_add(1, std::memory_order_release);
}

void MockServoHal::read_feedback(uint64_t /* seq */,
                                 HalFeedback&  out) noexcept
{
    for (std::size_t i = 0; i < kFinChannels; ++i) {
        const double mag    = std::fabs(last_cmd_[i]);
        out.fin_meas_rad[i] = last_meas_[i];
        out.current_a[i]    = mag * cfg_.current_per_rad;
        out.temp_c[i]       = cfg_.ambient_c + mag * cfg_.temp_per_rad;
        out.reachable[i]    = true;
    }
    out.status = 0;  // HalStatus::Ok

    // Fault overrides (J-MFI). No-op when every knob is off → the line
    // above stands and the output is byte-identical to the pre-J-MFI mock.
    apply_faults(command_count_.load(std::memory_order_acquire), out);
}

void MockServoHal::apply_faults(std::size_t tick, HalFeedback& out) noexcept
{
    const ServoFaultKnobs& f = cfg_.faults;
    bool any_fault = false;

    // ── NaN injection: all channels read NaN once engaged ──
    if (f.inject_nan && tick >= f.inject_nan_at_tick) {
        const double nan_v = std::numeric_limits<double>::quiet_NaN();
        for (std::size_t i = 0; i < kFinChannels; ++i) {
            out.fin_meas_rad[i] = nan_v;
        }
        any_fault = true;
    }

    // ── Stuck servo: target channel frozen at stuck_value_rad ──
    if (f.stuck_at_value && tick >= f.stuck_after_tick &&
        f.stuck_channel < kFinChannels) {
        out.fin_meas_rad[f.stuck_channel] = static_cast<double>(f.stuck_value_rad);
        any_fault = true;
    }

    // ── Over-current runaway: target channel current pegged ──
    if (f.over_current_runaway && tick >= f.over_current_after_tick &&
        f.over_current_channel < kFinChannels) {
        out.current_a[f.over_current_channel] =
            static_cast<double>(f.over_current_amps);
        any_fault = true;
    }

    // ── Temperature runaway: target channel temp ramps from ambient ──
    if (f.temperature_runaway && tick >= f.temp_runaway_after_tick &&
        f.temp_runaway_channel < kFinChannels) {
        const double ticks_hot =
            static_cast<double>(tick - f.temp_runaway_after_tick);
        out.temp_c[f.temp_runaway_channel] =
            cfg_.ambient_c +
            ticks_hot * static_cast<double>(f.temp_runaway_dC_per_tick);
        any_fault = true;
    }

    // ── Channel unreachable: target channel reachable flag flips false ──
    if (f.channel_unreachable && tick >= f.unreachable_after_tick &&
        f.unreachable_channel < kFinChannels) {
        out.reachable[f.unreachable_channel] = false;
        any_fault = true;
    }

    // random_drop is applied in write_command (it gates the plant update,
    // not the feedback read), but it still counts as an active fault so a
    // consumer that polls status sees the bench is in a fault mode.
    if (f.random_drop && f.random_drop_rate > 0.0f) {
        any_fault = true;
    }

    if (any_fault) {
        out.status = kMockServoFaultInjectedStatus;
    }
}

std::vector<MockCommandLogEntry>
MockServoHal::snapshot_command_log() const
{
    std::lock_guard<std::mutex> lock(log_mutex_);
    return command_log_;  // deep copy
}

}  // namespace jihad::bridge
