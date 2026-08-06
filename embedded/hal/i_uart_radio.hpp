// SPDX-License-Identifier: Apache-2.0
// embedded/hal/i_uart_radio.hpp — UART-attached radio modem abstraction (J-GS.0.1 founding).
//
// @req SR-HAL-001
// @req SR-GS-RADIO-001 (Ground Station Realization, see GROUND_STATION_REALIZATION_PLAN.md §0)
//
// Founding session: J-GS.0.1 (2026-06-29).
// CATEGORY: flight_essential
//
// Design rules (mirror i_serial.hpp + i_comm.hpp + the SiK v3 driver requirements
// from GROUND_STATION_REALIZATION_PLAN.md §3 Phase 1):
//
//   1. Frame-agnostic byte stream over the air. Higher layers (telemetry_v1
//      multiplexer, command receiver) frame on top — same separation as PX4
//      `src/modules/mavlink/mavlink_main.cpp` vs `mavlink_stream.cpp`.
//
//   2. The radio appears to the host as a transparent UART (SiK v3 default
//      behaviour after AT+++ exits command mode). This HAL therefore extends
//      `ISerial`'s byte-stream semantics with radio-specific telemetry that
//      a plain UART cannot offer: RSSI readback, link statistics, AT command
//      set, duty-cycle gating.
//
//   3. All AT commands MUST go through the explicit `enter_command_mode()` /
//      `exit_command_mode()` brackets — a driver bug that leaves the modem in
//      command mode mid-flight would silently drop all telemetry. The mock
//      and the real driver both enforce this.
//
//   4. Endianness-locked little-endian (inherited from the platform we target —
//      Cortex-M7 + x86-64 + ARM64 + ESP32 are all LE; see
//      `embedded/protocols/bridge_v1.hpp::static_assert` for the canonical
//      JIHAD endianness guarantee — Rule #21).
//
//   5. The struct `RadioModemConfig` and `RadioLinkTelemetry` are POD with
//      explicit field sizes. We do NOT pack them — the in-process boundary
//      doesn't require wire-stable layout (the bridge_v1 frames do, and they
//      are guarded separately in `embedded/protocols/`).
//
//   6. Driver lifecycle mirrors the existing IComm pattern (init → send/recv
//      → link_status), plus radio extras (enter/exit command mode, get/set
//      radio config, get radio telemetry).
//
// Cross-references:
//   - GROUND_STATION_REALIZATION_PLAN.md §3 Phase 0 + Phase 1 (foundations + SiK driver)
//   - AGENTS.md §6.1 (driver convention: drivers/<type>/<chip>/<chip>_driver.{hpp,cpp})
//   - AGENTS.md Rule #6 (CATEGORY classification)
//   - AGENTS.md Rule #23 (single source of truth — extends IComm, reuses
//     LinkStatus + SerialConfig from hal_types.hpp)
//   - embedded/protocols/bridge_v1.hpp (wire format this radio transports)

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"
#include "i_comm.hpp"

namespace jihad::hal {

// ---------------------------------------------------------------------------
// Radio modem configuration (operator-facing knobs)
// ---------------------------------------------------------------------------
// SiK v3 defaults (Holybro 915 MHz unit):
//   air_data_rate_kbps = 64   // [2, 4, 8, 16, 19, 24, 32, 48, 64, 96, 128, 192, 250]
//   tx_power_dbm       = 20   // [1..20]; 20 dBm = 100 mW; 30 dBm = 1 W (regulatory)
//   freq_band_mhz      = 915  // ISM in US/Canada/MENA; 433 in EU; 868 in EU LoRa
//   netid              = 25   // 0..499; both ends of the pair must match
//   duty_cycle_pct     = 100  // limit transmit time per minute (regulatory)
//   ecc_enabled        = true // forward error correction (Hamming code)
//   mavlink_framing    = false// SiK has a MAVLink option; JIHAD doesn't use MAVLink
//
// The defaults here MUST match the Holybro factory shipment so a fresh radio
// works without configuration. Tweaks happen via the AT command set, not by
// changing this struct's defaults (Rule #18 + #37 — derive from radio
// capability, do not hardcode operator overrides).
struct RadioModemConfig {
    std::uint32_t air_data_rate_kbps {64};
    std::uint8_t  tx_power_dbm       {20};
    std::uint16_t freq_band_mhz      {915};
    std::uint16_t netid              {25};
    std::uint8_t  duty_cycle_pct     {100};
    bool          ecc_enabled        {true};
    bool          mavlink_framing    {false};   // always false for JIHAD-native protocol
};

// ---------------------------------------------------------------------------
// Radio link telemetry (modem-emitted diagnostics)
// ---------------------------------------------------------------------------
// Read via AT commands; the driver caches the most-recent values and refreshes
// at ~1 Hz so the heartbeat path can broadcast modem health on the wire.
struct RadioLinkTelemetry {
    // Inherited link statistics (reuses hal::LinkStatus from hal_types.hpp).
    LinkStatus  link {};

    // Radio-specific extras.
    double      modem_temp_c        {0.0};   // SiK reports via AT+S6
    double      radio_noise_dbm     {-120.0};// background noise floor
    double      remote_rssi_dbm     {-120.0};// the other end's RSSI of US
    std::uint16_t tx_buffer_used    {0};     // bytes pending in modem queue
    std::uint16_t tx_buffer_cap     {0};     // total modem TX buffer size
    std::uint32_t freq_actual_mhz   {0};     // hop centre — confirms FHSS active
    Timestamp   last_refresh_us     {0};
};

// ---------------------------------------------------------------------------
// IUartRadio — radio-aware extension of IComm
// ---------------------------------------------------------------------------
// Implementations:
//   - embedded/drivers/comms/sik_v3/sik_v3_driver.{hpp,cpp}     (J-GS.1.x, Phase 1)
//   - embedded/drivers/comms/rfd900x/rfd900x_driver.{hpp,cpp}   (deferred, v2.0)
//   - embedded/mock/mock_uart_radio.hpp                          (J-GS.0.2, host tests)
//
// Threading:
//   - send() / recv() / link_telemetry() are safe to call from the RT scheduler.
//     The driver internally moves UART I/O off the RT path (DMA + ring buffer).
//   - enter_command_mode() / exit_command_mode() / set_modem_config() are
//     management-only — MUST be called outside the tick loop (init phase only).
//   - get_modem_config() is read-only and safe from any thread.
class IUartRadio : public IComm {
public:
    ~IUartRadio() override = default;

    // -----------------------------------------------------------------------
    // Lifecycle (extends IComm::init)
    // -----------------------------------------------------------------------
    // Open the UART, apply the SerialConfig, probe the modem with AT+++,
    // confirm we got an "OK" response, query the firmware version, then
    // exit command mode so byte-stream send/recv works. Idempotent: a
    // second init() reuses the open port.
    virtual HalStatus init(const char* uart_port, const SerialConfig& uart_cfg) = 0;

    // Force-close. After this, send/recv return NOT_INITIALIZED.
    virtual HalStatus shutdown() = 0;

    // -----------------------------------------------------------------------
    // Command-mode bracket (one-shot — MUST be paired)
    // -----------------------------------------------------------------------
    // Send AT+++ + wait for "OK". Disables byte-stream until exit_command_mode()
    // is called. Returns TIMEOUT if the modem doesn't ACK within 1.5 seconds
    // (this is the SiK guard time; doc'd in the data sheet).
    virtual HalStatus enter_command_mode() = 0;

    // Send ATO + verify pass-through resumed. Returns TIMEOUT if modem
    // doesn't return to byte-stream within 500 ms.
    virtual HalStatus exit_command_mode() = 0;

    // -----------------------------------------------------------------------
    // Modem configuration (must be in command mode)
    // -----------------------------------------------------------------------
    // Read all radio parameters. Cached after init; doesn't re-query unless
    // refresh_from_modem=true.
    virtual HalStatus get_modem_config(RadioModemConfig* out, bool refresh_from_modem) = 0;

    // Write radio parameters to the modem (AT&W + AT&Z reboot cycle).
    // Returns NOT_SUPPORTED if any field is outside the modem's capability
    // (e.g. tx_power_dbm > 20 on a non-1W board). Returns BUSY if not in
    // command mode.
    virtual HalStatus set_modem_config(const RadioModemConfig& cfg) = 0;

    // -----------------------------------------------------------------------
    // Live link telemetry (refreshed at driver-internal cadence)
    // -----------------------------------------------------------------------
    // Returns the most-recent cached snapshot. The driver refreshes RSSI +
    // noise + buffer levels at ~1 Hz from the modem's internal AT+S reports.
    // Safe to call at any rate — does not stall the RT path.
    virtual HalStatus link_telemetry(RadioLinkTelemetry* out) = 0;

    // -----------------------------------------------------------------------
    // IComm overrides — frame-agnostic byte stream
    // -----------------------------------------------------------------------
    // init() default-args version (closes the IComm::init() pure virtual via
    // the explicit-args overload above).
    HalStatus init() override final {
        return HalStatus::INVALID_PARAM;   // must use the (port, cfg) overload
    }

    // The remaining IComm::send / recv / link_status / role / name are
    // implementation-supplied by the concrete driver.
};

}  // namespace jihad::hal
