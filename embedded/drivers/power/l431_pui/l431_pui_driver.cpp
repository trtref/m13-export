// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/l431_pui/l431_pui_driver.cpp
// @req SR-DRV-017, SR-PROT-001
//
// JIHAD-adapted STM32L431 PUI power-control driver implementation.
// Protocol bytes (CAN ID 0x010, 1 B = 0x01/0x03) come from
// docs/system/PROTOCOLS.md §2 / can-sd-v022 vendor spec.

#include "l431_pui_driver.hpp"

namespace jihad::drivers::l431_pui {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;

CanFrame L431PuiDriver::build_command_frame(uint8_t cmd) noexcept
{
    CanFrame f{};
    f.id     = L431_PUI_CAN_ID;
    f.dlc    = 1;
    f.data[0] = cmd;
    // Bytes 1..7 stay zero; DLC=1 tells the bus the frame is 1 byte.
    return f;
}

L431PuiDriver::L431PuiDriver(const L431PuiConfig& cfg) noexcept
    : cfg_{cfg}
{
    if (cfg_.watchdog_period_ms == 0) {
        cfg_.watchdog_period_ms = DEFAULT_WATCHDOG_PERIOD_MS;
    }
}

HalStatus L431PuiDriver::init() noexcept
{
    if (initialised_) return HalStatus::OK;
    if (cfg_.bus == nullptr) return HalStatus::NOT_INITIALIZED;
    initialised_ = true;
    return HalStatus::OK;
}

HalStatus L431PuiDriver::send_command_(uint8_t cmd, uint32_t now_ms) noexcept
{
    if (cmd != CMD_POWER_ON && cmd != CMD_POWER_OFF) {
        return HalStatus::INVALID_PARAM;
    }
    const CanFrame f = build_command_frame(cmd);
    const HalStatus rc = cfg_.bus->send_frame(f);
    if (rc == HalStatus::OK) {
        counters_.commands_sent++;
        last_cmd_      = cmd;
        last_state_on_ = (cmd == CMD_POWER_ON);
        last_send_ms_  = now_ms;
    } else {
        counters_.tx_failures++;
    }
    return rc;
}

HalStatus L431PuiDriver::power_on(uint32_t now_ms) noexcept
{
    if (!initialised_ || cfg_.bus == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    return send_command_(CMD_POWER_ON, now_ms);
}

HalStatus L431PuiDriver::power_off(uint32_t now_ms) noexcept
{
    if (!initialised_ || cfg_.bus == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    return send_command_(CMD_POWER_OFF, now_ms);
}

void L431PuiDriver::update(uint32_t now_ms) noexcept
{
    if (!initialised_ || cfg_.bus == nullptr) return;
    if (last_cmd_ == 0) return;  // never sent a command, nothing to re-emit

    // Compute elapsed since last successful send. Use unsigned wrap-safe math.
    const uint32_t elapsed = now_ms - last_send_ms_;
    if (elapsed >= cfg_.watchdog_period_ms) {
        if (send_command_(last_cmd_, now_ms) == HalStatus::OK) {
            counters_.watchdog_reemit++;
        }
    }
}

}  // namespace jihad::drivers::l431_pui
