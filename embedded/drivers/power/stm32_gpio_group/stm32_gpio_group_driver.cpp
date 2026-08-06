// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/stm32_gpio_group/stm32_gpio_group_driver.cpp
// @req SR-DRV-018, SR-PROT-001
//
// State machine:
//   BOOTING_WAIT_BANNER ─0xFF→ READY
//   READY ─send_command()→ COMMAND_PENDING
//   COMMAND_PENDING ─matching ACK→ READY
//                   ─timeout→ DISCONNECTED
//   DISCONNECTED ─0xFF→ READY
//
// All on-the-wire bytes preserved verbatim per PROTOCOLS.md §3 +
// /home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/stm32_gpio_host.cpp.

#include "stm32_gpio_group_driver.hpp"

namespace jihad::drivers::stm32_gpio_group {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;

CanFrame Stm32GpioGroupDriver::build_command_frame(uint8_t cmd) noexcept
{
    CanFrame f{};
    f.id    = TX_CAN_ID;
    f.dlc   = 1;
    f.data[0] = cmd;
    return f;
}

bool Stm32GpioGroupDriver::is_ack_for_(uint8_t cmd, uint8_t resp) noexcept
{
    // Map TX command → expected ACK response (see PROTOCOLS.md §3.3).
    switch (cmd) {
        case CMD_GROUP_A_ON:  return resp == RESP_GROUP_A_FB;
        case CMD_GROUP_B_ON:  return resp == RESP_GROUP_B_FB;
        case CMD_ALL_ON:      return resp == RESP_ALL_ON_ACK;
        case CMD_GROUP_A_OFF: return resp == RESP_GROUP_A_OFF_ACK;
        case CMD_GROUP_B_OFF: return resp == RESP_GROUP_B_OFF_ACK;
        case CMD_ALL_OFF:     return resp == RESP_ALL_OFF_ACK;
        default:              return false;
    }
}

Stm32GpioGroupDriver::Stm32GpioGroupDriver(const Stm32GpioConfig& cfg) noexcept
    : cfg_{cfg}
{
    if (cfg_.response_timeout_ms == 0) {
        cfg_.response_timeout_ms = RESPONSE_TIMEOUT_MS;
    }
}

HalStatus Stm32GpioGroupDriver::init() noexcept
{
    if (initialised_) return HalStatus::OK;
    if (cfg_.bus == nullptr) return HalStatus::NOT_INITIALIZED;
    initialised_ = true;
    state_       = ConnState::BOOTING_WAIT_BANNER;
    return HalStatus::OK;
}

HalStatus Stm32GpioGroupDriver::send_command_(uint8_t cmd, uint32_t now_ms) noexcept
{
    if (!initialised_ || cfg_.bus == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (state_ != ConnState::READY) {
        // Per PROTOCOLS.md §3.5: commands queued until 0xFF banner.
        return HalStatus::BUSY;
    }
    const CanFrame f = build_command_frame(cmd);
    const HalStatus rc = cfg_.bus->send_frame(f);
    if (rc == HalStatus::OK) {
        counters_.commands_sent++;
        last_command_   = cmd;
        command_sent_ms_= now_ms;
        state_          = ConnState::COMMAND_PENDING;
    } else {
        counters_.tx_failures++;
    }
    return rc;
}

HalStatus Stm32GpioGroupDriver::group_a_on (uint32_t t) noexcept { return send_command_(CMD_GROUP_A_ON,  t); }
HalStatus Stm32GpioGroupDriver::group_b_on (uint32_t t) noexcept { return send_command_(CMD_GROUP_B_ON,  t); }
HalStatus Stm32GpioGroupDriver::all_on     (uint32_t t) noexcept { return send_command_(CMD_ALL_ON,      t); }
HalStatus Stm32GpioGroupDriver::group_a_off(uint32_t t) noexcept { return send_command_(CMD_GROUP_A_OFF, t); }
HalStatus Stm32GpioGroupDriver::group_b_off(uint32_t t) noexcept { return send_command_(CMD_GROUP_B_OFF, t); }
HalStatus Stm32GpioGroupDriver::all_off    (uint32_t t) noexcept { return send_command_(CMD_ALL_OFF,     t); }

bool Stm32GpioGroupDriver::process_rx_frame(const CanFrame& f, uint32_t now_ms) noexcept
{
    if (!initialised_) return false;
    if (f.id != RX_CAN_ID) {
        // Not our frame — XQPOWER PDOs (0x180+), L431 PUI echoes, etc.
        return false;
    }
    if (f.dlc < 1) {
        // Empty frame on our ID — count as ignored, but consumed.
        counters_.frames_ignored++;
        return true;
    }
    counters_.responses_received++;
    handle_response_(f.data[0], now_ms);
    return true;
}

void Stm32GpioGroupDriver::handle_response_(uint8_t code, uint32_t now_ms) noexcept
{
    switch (code) {
        case RESP_STARTUP:
            // 0xFF = L431 booted (or rebooted).  Transition to READY
            // from any state, drop pending command if any.
            counters_.banners_seen++;
            state_         = ConnState::READY;
            last_command_  = 0;
            return;

        case RESP_GROUP_A_FB:
        case RESP_GROUP_A_OFF_ACK:
            groups_.group_a_on = (code == RESP_GROUP_A_FB);
            break;
        case RESP_GROUP_B_FB:
        case RESP_GROUP_B_OFF_ACK:
            groups_.group_b_on = (code == RESP_GROUP_B_FB);
            break;
        case RESP_ALL_ON_ACK:
            groups_.group_a_on = true;
            groups_.group_b_on = true;
            break;
        case RESP_ALL_OFF_ACK:
            groups_.group_a_on = false;
            groups_.group_b_on = false;
            break;

        case RESP_ERROR_INVALID:
            counters_.errors_invalid++;
            break;
        case RESP_ERROR_TIMEOUT:
            counters_.errors_timeout++;
            break;

        default:
            counters_.frames_ignored++;
            return;
    }

    // If we were waiting for an ACK and this one matches, return to READY.
    if (state_ == ConnState::COMMAND_PENDING && is_ack_for_(last_command_, code)) {
        last_command_ = 0;
        state_        = ConnState::READY;
    }
    // Last-known timestamp tracking (for status / debug).
    command_sent_ms_ = now_ms;  // only used to bound DISCONNECTED detection
}

void Stm32GpioGroupDriver::update(uint32_t now_ms) noexcept
{
    if (!initialised_) return;
    if (state_ != ConnState::COMMAND_PENDING) return;
    const uint32_t elapsed = now_ms - command_sent_ms_;
    if (elapsed >= cfg_.response_timeout_ms) {
        counters_.timeouts++;
        state_        = ConnState::DISCONNECTED;
        last_command_ = 0;
    }
}

}  // namespace jihad::drivers::stm32_gpio_group
