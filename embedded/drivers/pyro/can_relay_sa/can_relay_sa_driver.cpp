// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/pyro/can_relay_sa/can_relay_sa_driver.cpp
// @req SR-DRV-PYRO-001
//
// Re-authored from the badr3-h753 native firmware (Core/Src/CTRL.cpp +
// ctrl.h). Completes + hardens the operator's two-key S&A design. See
// header for the defect list this fixes and the DAL-A safety scope.

#include "can_relay_sa_driver.hpp"

namespace jihad::drivers::can_relay_sa {

using jihad::hal::HalStatus;
using jihad::hal::PyroChannelStatus;

CanRelaySaDriver::CanRelaySaDriver(jihad::hal::ICanBus* relay_bus,
                                   jihad::hal::IGpio* feedback_gpio,
                                   CanRelaySaConfig cfg) noexcept
    : bus_(relay_bus), gpio_(feedback_gpio), cfg_(cfg) {}

// ─── Transport helpers ───────────────────────────────────────────────
HalStatus CanRelaySaDriver::send_cmd_(RelayCmd cmd) noexcept {
    if (bus_ == nullptr) return HalStatus::NOT_INITIALIZED;
    jihad::hal::CanFrame frame{};
    frame.id       = cfg_.relay_can_id;
    frame.extended = false;
    frame.remote   = false;
    frame.dlc      = kCanDlc;
    frame.data[0]  = cmd_byte(cmd);
    const auto st = bus_->send_frame(frame);
    if (st != HalStatus::OK) counters_.bus_errors += 1;
    return st;
}

bool CanRelaySaDriver::read_line_(uint32_t pin, bool active_high,
                                  HalStatus& io) noexcept {
    if (gpio_ == nullptr) { io = HalStatus::NOT_INITIALIZED; return false; }
    bool level = false;
    io = gpio_->get(pin, &level);
    if (io != HalStatus::OK) return false;
    return level == active_high;
}

bool CanRelaySaDriver::channel_continuity_ok_(uint8_t channel,
                                              HalStatus& io) noexcept {
    const PyroChannelConfig& c = cfg_.channels[channel];
    return read_line_(c.continuity_pin, c.continuity_active_high, io);
}

// ─── Bring-up: configure feedback lines, drive every channel SAFE ────
HalStatus CanRelaySaDriver::init() {
    ready_ = false;
    counters_ = CanRelaySaCounters{};
    for (uint8_t i = 0; i < kMaxChannels; ++i) state_[i] = ChannelState{};

    if (bus_ == nullptr || gpio_ == nullptr || cfg_.clock_us == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (cfg_.num_channels == 0 || cfg_.num_channels > kMaxChannels) {
        return HalStatus::INVALID_PARAM;
    }

    for (uint8_t ch = 0; ch < cfg_.num_channels; ++ch) {
        const PyroChannelConfig& c = cfg_.channels[ch];
        auto st = gpio_->configure(c.feedback_pin,
                                   jihad::hal::GpioDirection::INPUT,
                                   jihad::hal::GpioPull::NONE);
        if (st != HalStatus::OK) return st;
        st = gpio_->configure(c.continuity_pin,
                              jihad::hal::GpioDirection::INPUT,
                              jihad::hal::GpioPull::NONE);
        if (st != HalStatus::OK) return st;

        // Power-on safe state: both lines OFF on every channel.
        st = send_cmd_(c.safe_off);
        if (st != HalStatus::OK) return st;
        st = send_cmd_(c.cmd_off);
        if (st != HalStatus::OK) return st;
    }

    ready_ = true;
    return HalStatus::OK;
}

// ─── Arm: key #1 (Safe line) — gated on continuity ───────────────────
HalStatus CanRelaySaDriver::arm(uint8_t channel) {
    if (!ready_)                       return HalStatus::NOT_INITIALIZED;
    if (channel >= cfg_.num_channels)  return HalStatus::INVALID_PARAM;
    ChannelState& s = state_[channel];
    if (s.fired)                       return HalStatus::INVALID_PARAM;  // needs power-cycle/reset

    HalStatus io = HalStatus::OK;
    if (!channel_continuity_ok_(channel, io)) {
        if (io != HalStatus::OK) return io;          // GPIO read fault
        counters_.continuity_fail += 1;
        return HalStatus::DEVICE_ABSENT;             // open bridgewire / no squib
    }

    const auto st = send_cmd_(cfg_.channels[channel].safe_on);
    if (st != HalStatus::OK) return st;

    s.arm_time_us  = cfg_.clock_us();
    s.last_event_us = s.arm_time_us;
    s.armed        = true;
    counters_.arms += 1;
    return HalStatus::OK;
}

// ─── Disarm: drop both lines (idempotent) ────────────────────────────
HalStatus CanRelaySaDriver::disarm(uint8_t channel) {
    if (!ready_)                       return HalStatus::NOT_INITIALIZED;
    if (channel >= cfg_.num_channels)  return HalStatus::INVALID_PARAM;

    auto st = send_cmd_(cfg_.channels[channel].cmd_off);
    if (st != HalStatus::OK) return st;
    st = send_cmd_(cfg_.channels[channel].safe_off);
    if (st != HalStatus::OK) return st;

    ChannelState& s = state_[channel];
    s.armed         = false;
    s.last_event_us = cfg_.clock_us();
    counters_.disarms += 1;
    return HalStatus::OK;
}

// ─── Fire: key #2 (Cmd line) — full S&A gate + feedback confirm ──────
HalStatus CanRelaySaDriver::fire(uint8_t channel) {
    if (!ready_)                       return HalStatus::NOT_INITIALIZED;
    if (channel >= cfg_.num_channels)  return HalStatus::INVALID_PARAM;
    ChannelState& s = state_[channel];

    if (!s.armed) { counters_.fire_not_armed += 1; return HalStatus::INVALID_PARAM; }
    if (s.fired)  { counters_.double_fire += 1;    return HalStatus::INVALID_PARAM; }

    // Arm-window: a too-old arm is auto-disarmed (Rule #26 / safety).
    const uint64_t now = cfg_.clock_us();
    if (now - s.arm_time_us > cfg_.arm_window_us) {
        counters_.arm_window_expired += 1;
        (void)disarm(channel);
        return HalStatus::TIMEOUT;
    }

    // Continuity must still be good at the instant of fire.
    HalStatus io = HalStatus::OK;
    if (!channel_continuity_ok_(channel, io)) {
        if (io != HalStatus::OK) return io;
        counters_.continuity_fail += 1;
        (void)disarm(channel);
        return HalStatus::DEVICE_ABSENT;
    }

    // Issue the Cmd line. Once this succeeds the charge may fire, so the
    // channel is marked fired regardless of the subsequent confirm.
    const auto st = send_cmd_(cfg_.channels[channel].cmd_on);
    if (st != HalStatus::OK) return st;
    s.fired         = true;
    s.last_event_us = now;
    counters_.fires += 1;

    // Confirm the relay actually closed via the feedback line (fixes the
    // native firmware's disabled read-back). Bounded poll — never spins.
    const PyroChannelConfig& c = cfg_.channels[channel];
    for (uint8_t attempt = 0; attempt < kMaxConfirmReads; ++attempt) {
        const bool closed = read_line_(c.feedback_pin, c.feedback_active_high, io);
        if (io != HalStatus::OK) return io;
        if (closed) return HalStatus::OK;
    }
    counters_.fire_unconfirmed += 1;
    return HalStatus::BUS_ERROR;   // command sent but never confirmed
}

// ─── Status ──────────────────────────────────────────────────────────
PyroChannelStatus CanRelaySaDriver::status(uint8_t channel) {
    PyroChannelStatus s{};
    s.channel_id = channel;
    if (!ready_ || channel >= cfg_.num_channels) {
        s.status = HalStatus::NOT_INITIALIZED;
        return s;
    }
    const ChannelState& cs = state_[channel];
    HalStatus io = HalStatus::OK;
    s.continuity_ok = channel_continuity_ok_(channel, io);
    s.armed         = cs.armed;
    s.fired         = cs.fired;
    s.last_event_us = cs.last_event_us;
    s.status        = (io == HalStatus::OK) ? HalStatus::OK : io;
    return s;
}

bool CanRelaySaDriver::is_armed(uint8_t channel) const noexcept {
    return (channel < cfg_.num_channels) && state_[channel].armed;
}
bool CanRelaySaDriver::is_fired(uint8_t channel) const noexcept {
    return (channel < cfg_.num_channels) && state_[channel].fired;
}

}  // namespace jihad::drivers::can_relay_sa
