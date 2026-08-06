// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/l431_pui/l431_pui_driver.hpp
// @req SR-DRV-017, SR-PROT-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD STM32L431 Power Unit Interface (PUI) driver.
//
// Status:    R2.4.8 (DAL B). Second CAN-bus driver in JIHAD's tactical
//            fleet stack. Sits on the same FDCAN1 bus as XQPOWER
//            (R2.4.1) and STM32 GPIO Group (R2.4.9).
// Protocol:  Single-byte CAN ID 0x010 fire-and-forget (PROTOCOLS.md §2).
// Bus:       CAN 2.0A Standard, 500 kbps, 8N1, 11-bit IDs.
//
// Adapted from M130 deployment:
//   /home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/l431_pui_host.cpp
//   (legacy host port; the protocol bytes are M130-fleet-validated and
//   originate from the legacy DOS PC/104 OC engine that preceded the
//   legacy host port — the host changes, the on-the-wire bytes do not.)
//
// Adaptation summary (per docs/system/PX4_LEVERAGE.md v2 §2.2):
//   * `OC_LOGI/OC_LOGE` legacy host logging glue → optional jihad::log
//   * `extern "C" can_send_frame()` legacy host linkage stub → ICanBus::send_frame
//   * Static module-level state (`l431_pui_initialized`, `power_state`,
//     `commands_sent`, `errors`) → instance fields
//   * `l431_pui_init/power_on/power_off/update/get_power_state` C-shim
//     entry points → JIHAD class methods (no extern "C" needed)
//   * **Watchdog re-emit** added (R2.4.8 enhancement, NOT in M130
//     source): the original code is fire-and-forget with no
//     re-transmission. SR-DRV-017 requires re-emit on timeout to
//     recover from L431 power glitches that drop the last command.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.4.8 entry).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/i_can_bus.hpp"
#include "../../../hal/hal_types.hpp"

#include <cstdint>

namespace jihad::drivers::l431_pui {

// ─────────────────────────────────────────────────────────────────────
// Protocol constants (PROTOCOLS.md §2.2).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t L431_PUI_CAN_ID = 0x010;
inline constexpr uint8_t  CMD_POWER_ON    = 0x01;
inline constexpr uint8_t  CMD_POWER_OFF   = 0x03;

// Watchdog default: re-emit the last command after 5 seconds of silence.
// This is JIHAD-specific behaviour; the M130 reference does NOT re-emit.
inline constexpr uint32_t DEFAULT_WATCHDOG_PERIOD_MS = 5'000;

// ─────────────────────────────────────────────────────────────────────
// Driver counters (POD, telemetry-friendly).
// ─────────────────────────────────────────────────────────────────────
struct L431PuiCounters {
    uint32_t commands_sent {0};
    uint32_t tx_failures   {0};
    uint32_t watchdog_reemit {0};   // total times we re-sent the last cmd
};

// ─────────────────────────────────────────────────────────────────────
// Configuration.
// ─────────────────────────────────────────────────────────────────────
struct L431PuiConfig {
    jihad::hal::ICanBus* bus {nullptr};
    uint32_t watchdog_period_ms {DEFAULT_WATCHDOG_PERIOD_MS};
};

// ─────────────────────────────────────────────────────────────────────
// L431PuiDriver — single 1-byte CAN frame fire-and-forget controller.
//
// API surface intentionally minimal: power_on() / power_off() are the
// hot-path operations; update(now_ms) re-emits the last command if
// the watchdog period has elapsed (called from the JIHAD scheduler).
// ─────────────────────────────────────────────────────────────────────
class L431PuiDriver {
public:
    explicit L431PuiDriver(const L431PuiConfig& cfg) noexcept;

    // Initialise the driver. Does NOT open the bus (the bus is shared
    // with XQPOWER + STM32 GPIO and opened by the orchestrator).
    jihad::hal::HalStatus init() noexcept;

    // Send Power ON command (CAN ID 0x010, 1 byte = 0x01).
    jihad::hal::HalStatus power_on(uint32_t now_ms) noexcept;

    // Send Power OFF command (CAN ID 0x010, 1 byte = 0x03).
    jihad::hal::HalStatus power_off(uint32_t now_ms) noexcept;

    // Periodic heartbeat. Re-emits the last command if watchdog elapsed.
    // Should be called by the JIHAD scheduler at ~1 Hz.
    void update(uint32_t now_ms) noexcept;

    // Local mirror of the last commanded state.
    bool is_power_on() const noexcept { return last_state_on_; }

    bool is_initialised() const noexcept { return initialised_; }
    const L431PuiCounters& counters() const noexcept { return counters_; }

    // ── Pure helpers (test + bench tools) ──────────────────────────
    // Build the canonical 1-byte CAN frame.  `cmd` must be CMD_POWER_ON
    // or CMD_POWER_OFF; any other value is rejected with INVALID_PARAM
    // when send_frame() is called downstream.
    static jihad::hal::CanFrame build_command_frame(uint8_t cmd) noexcept;

private:
    L431PuiConfig    cfg_;
    bool             initialised_      {false};
    uint8_t          last_cmd_         {0};      // 0 = none, else last byte sent
    bool             last_state_on_    {false};
    uint32_t         last_send_ms_     {0};
    L431PuiCounters  counters_         {};

    // Internal: actually transmit (used by power_on/off and update()).
    jihad::hal::HalStatus send_command_(uint8_t cmd, uint32_t now_ms) noexcept;
};

}  // namespace jihad::drivers::l431_pui
