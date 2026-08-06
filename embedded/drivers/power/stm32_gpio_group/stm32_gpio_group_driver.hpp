// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/stm32_gpio_group/stm32_gpio_group_driver.hpp
// @req SR-DRV-018, SR-PROT-001, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD STM32L431 GPIO Group controller driver.
//
// Status:    R2.4.9 (DAL B). Third CAN-bus driver in the M130 fleet
//            stack (sits alongside XQPOWER and L431 PUI on the shared
//            FDCAN1 bus). Switches PERIPHERAL POWER groups (Group A /
//            Group B) — NOT pyrotechnics.  See PROTOCOLS.md §3.4.
// Protocol:  TX 0x405 / RX 0x100 (PROTOCOLS.md §3).
// Bus:       CAN 2.0A Standard, 500 kbps, 8N1, 11-bit IDs.
//
// Adapted from M130 deployment:
//   /home/yoga/FULL/H/oc_p/app/src/main/cpp/oc/stm32_gpio_host.cpp
//   The on-the-wire bytes are M130-fleet-validated and worked across
//   multiple boards — the host changes, the protocol does not.
//
// State machine:
//   BOOTING_WAIT_BANNER  ── 0xFF received ──▶  READY
//   READY                ── send_command() ──▶ COMMAND_PENDING
//   COMMAND_PENDING      ── matching ACK ─────▶ READY
//                       ── timeout (10 s) ────▶ DISCONNECTED
//   DISCONNECTED         ── 0xFF observed ────▶ READY (reconnect)
//
// Adaptation summary:
//   * `OC_LOG/snprintf` debug glue → optional jihad::log
//   * `static` module-level state → instance fields (per-driver state)
//   * `STM32ResponseCallback` C-style typedef → std::optional callback
//   * `can_set_frame_received_callback` host-side RX path → caller
//     drives `process_rx_frame()` whenever the bus surface returns one
//   * Preserve the 0xFF startup gating + 0xE0/0xE2 error handling +
//     RESPONSE_TIMEOUT_MS = 10000 verbatim per PROTOCOLS.md §3.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.4.9 entry).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/i_can_bus.hpp"
#include "../../../hal/hal_types.hpp"

#include <cstdint>

namespace jihad::drivers::stm32_gpio_group {

// ─────────────────────────────────────────────────────────────────────
// CAN IDs (PROTOCOLS.md §3.1)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t TX_CAN_ID = 0x405;   // App → L431
inline constexpr uint16_t RX_CAN_ID = 0x100;   // L431 → App

// ─────────────────────────────────────────────────────────────────────
// Commands (TX, byte 0)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint8_t CMD_GROUP_A_ON  = 0x01;
inline constexpr uint8_t CMD_GROUP_B_ON  = 0x02;
inline constexpr uint8_t CMD_ALL_ON      = 0x03;
inline constexpr uint8_t CMD_GROUP_A_OFF = 0x04;
inline constexpr uint8_t CMD_GROUP_B_OFF = 0x05;
inline constexpr uint8_t CMD_ALL_OFF     = 0x06;

// ─────────────────────────────────────────────────────────────────────
// Responses (RX, byte 0)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint8_t RESP_GROUP_A_FB    = 0x11;
inline constexpr uint8_t RESP_GROUP_B_FB    = 0x12;
inline constexpr uint8_t RESP_ALL_ON_ACK    = 0x13;
inline constexpr uint8_t RESP_GROUP_A_OFF_ACK = 0x14;
inline constexpr uint8_t RESP_GROUP_B_OFF_ACK = 0x15;
inline constexpr uint8_t RESP_ALL_OFF_ACK   = 0x16;
inline constexpr uint8_t RESP_STARTUP       = 0xFF;
inline constexpr uint8_t RESP_ERROR_INVALID = 0xE0;
inline constexpr uint8_t RESP_ERROR_TIMEOUT = 0xE2;

inline constexpr uint32_t RESPONSE_TIMEOUT_MS = 10'000;

// ─────────────────────────────────────────────────────────────────────
// Connection state.  The driver is unusable until the L431 emits 0xFF.
// ─────────────────────────────────────────────────────────────────────
enum class ConnState : uint8_t {
    BOOTING_WAIT_BANNER = 0,   // start state — must see 0xFF
    READY               = 1,   // banner observed, ready for commands
    COMMAND_PENDING     = 2,   // sent a command, waiting for ACK
    DISCONNECTED        = 3,   // timeout fired, awaiting next 0xFF
};

// ─────────────────────────────────────────────────────────────────────
// Group state mirror (local cache from feedback).
// ─────────────────────────────────────────────────────────────────────
struct GroupStates {
    bool group_a_on {false};
    bool group_b_on {false};
};

// ─────────────────────────────────────────────────────────────────────
// Counters (POD, telemetry-friendly).
// ─────────────────────────────────────────────────────────────────────
struct Stm32GpioCounters {
    uint32_t commands_sent       {0};
    uint32_t responses_received  {0};
    uint32_t banners_seen        {0};
    uint32_t errors_invalid      {0};
    uint32_t errors_timeout      {0};
    uint32_t timeouts            {0};   // host-side: command_pending elapsed > 10 s
    uint32_t tx_failures         {0};
    uint32_t frames_ignored      {0};   // wrong ID
};

struct Stm32GpioConfig {
    jihad::hal::ICanBus* bus              {nullptr};
    uint32_t response_timeout_ms          {RESPONSE_TIMEOUT_MS};
};

// ─────────────────────────────────────────────────────────────────────
// Driver
// ─────────────────────────────────────────────────────────────────────
class Stm32GpioGroupDriver {
public:
    explicit Stm32GpioGroupDriver(const Stm32GpioConfig& cfg) noexcept;

    jihad::hal::HalStatus init() noexcept;
    bool is_initialised() const noexcept { return initialised_; }
    bool is_ready() const noexcept { return state_ == ConnState::READY; }
    bool is_disconnected() const noexcept { return state_ == ConnState::DISCONNECTED; }

    ConnState state() const noexcept { return state_; }
    GroupStates groups() const noexcept { return groups_; }
    const Stm32GpioCounters& counters() const noexcept { return counters_; }

    // ── Commands (require state == READY) ─────────────────────────
    jihad::hal::HalStatus group_a_on (uint32_t now_ms) noexcept;
    jihad::hal::HalStatus group_b_on (uint32_t now_ms) noexcept;
    jihad::hal::HalStatus all_on     (uint32_t now_ms) noexcept;
    jihad::hal::HalStatus group_a_off(uint32_t now_ms) noexcept;
    jihad::hal::HalStatus group_b_off(uint32_t now_ms) noexcept;
    jihad::hal::HalStatus all_off    (uint32_t now_ms) noexcept;

    // ── Process a single RX frame (caller drives this from drain_rx) ─
    // Returns true if the frame was consumed (matched RX_CAN_ID).
    bool process_rx_frame(const jihad::hal::CanFrame& f, uint32_t now_ms) noexcept;

    // ── Periodic update — checks for 10 s timeout ──────────────────
    void update(uint32_t now_ms) noexcept;

    // ── Pure helper: build a 1-byte TX command frame (test-friendly) ─
    static jihad::hal::CanFrame build_command_frame(uint8_t cmd) noexcept;

    // ── Test helper: get the last command sent (for ACK matching tests) ─
    uint8_t last_command() const noexcept { return last_command_; }

private:
    Stm32GpioConfig    cfg_;
    bool               initialised_   {false};
    ConnState          state_         {ConnState::BOOTING_WAIT_BANNER};
    GroupStates        groups_        {};
    uint8_t            last_command_  {0};
    uint32_t           command_sent_ms_{0};
    Stm32GpioCounters  counters_      {};

    jihad::hal::HalStatus send_command_(uint8_t cmd, uint32_t now_ms) noexcept;
    void handle_response_(uint8_t code, uint32_t now_ms) noexcept;
    static bool is_ack_for_(uint8_t cmd, uint8_t resp) noexcept;
};

}  // namespace jihad::drivers::stm32_gpio_group
