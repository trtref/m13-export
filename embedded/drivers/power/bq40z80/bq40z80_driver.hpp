// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/bq40z80/bq40z80_driver.hpp
// @req SR-DRV-BMS-001 @req SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD BQ40Z80 — multi-cell Li-ion / LiFePO4 battery management driver.
//
// Sensor: Texas Instruments BQ40Z80 — 1-S to 4-S Li-ion / LiFePO4
//         BMS with built-in fuel gauge (Impedance Track), 4-cell
//         monitor, internal protector, AFE, and SBS-compliant
//         host interface.
//
// Bus:    SMBus (electrically I²C) at 100 kHz max, 7-bit slave
//         address 0x0B (SBS-mandated).
//
// Authoring note: **NO PX4 reference exists.** PX4 has no BQ40Z80
// driver — it only ships INA226 + a generic BAT_RC voltage divider.
// This driver is JIHAD-authored against the SBS spec + BQ40Z80 TRM.
//
// Scope reduction by design:
//   * Read-only path (no Data Flash writes / no chemistry config /
//     no security). The pack arrives factory-configured for the
//     specific Li-ion chemistry it ships with.
//   * No SHA-1 / HMAC authentication. Future R3 work needed for
//     pack-binding security.
//   * No SafetyAlert / PFStatus inspection (covered by the basic
//     BatteryStatus flags returned in `BatterySample`).
//   * Returns a single SBS snapshot per `read()` — fault-flag
//     dispatch and SOC alerting belong to a higher-level orchestrator.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_battery.hpp"
#include "../../../hal/i_i2c.hpp"

#include <cstdint>

namespace jihad::drivers::bq40z80 {

// ─────────────────────────────────────────────────────────────────────
// Per-instance configuration.
// ─────────────────────────────────────────────────────────────────────
struct Bq40z80Config {
    // 7-bit SMBus slave address (defaults to the SBS standard 0x0B).
    uint8_t i2c_address = kAddrDefault;

    // Number of cells to read per cycle. BQ40Z80 supports up to 4;
    // accept values 1..4 — values beyond `cells` in the resulting
    // `cell_voltage_v[]` are zero. The pack BSP supplies this from
    // metadata (typical Pixhawk 6X battery is 4-S Li-ion).
    uint8_t cells = 4;

    // Skip the DeviceType MfgAccess probe in `init()`. Useful on
    // packs that have a different IC speaking the same SBS dialect
    // (Texas Instruments BQ40Z50, BQ40Z60 — same surface, different
    // device type word). The driver still talks to them safely.
    bool    skip_device_type_check = false;

    // Friendly pack name. Used in logs + traceability ("main_pack",
    // "aux_pack", ...).
    const char* pack_name = "bq40z80";

    // Optional clock callback for `BatterySample.timestamp_us`.
    uint64_t (*clock_us)() noexcept = nullptr;
};

// ─────────────────────────────────────────────────────────────────────
// Counters POD — exposed for tests + telemetry.
// ─────────────────────────────────────────────────────────────────────
struct Bq40z80Counters {
    uint32_t reads_ok           = 0;
    uint32_t reads_failed       = 0;
    uint32_t bus_errors         = 0;
    uint32_t device_mismatch    = 0;
    uint32_t partial_reads      = 0;   // a sub-read failed but driver published cached value
};

// ─────────────────────────────────────────────────────────────────────
// Bq40z80Driver — concrete `hal::IBattery` implementation.
//
// Lifetime: caller owns the I²C bus; driver does NOT.
// ─────────────────────────────────────────────────────────────────────
class Bq40z80Driver final : public jihad::hal::IBattery {
public:
    Bq40z80Driver(jihad::hal::II2c* bus, Bq40z80Config cfg) noexcept;
    ~Bq40z80Driver() override = default;

    Bq40z80Driver(const Bq40z80Driver&)            = delete;
    Bq40z80Driver& operator=(const Bq40z80Driver&) = delete;

    // ── hal::IBattery ─────────────────────────────────────────────
    jihad::hal::HalStatus     init()              override;
    jihad::hal::BatterySample read()              override;
    double                    nominal_rate_hz()   const override { return kNominalRateHz; }
    const char*               name()              const override { return cfg_.pack_name; }

    // ── Inspection ────────────────────────────────────────────────
    const Bq40z80Counters& counters() const noexcept { return counters_; }
    const Bq40z80Config&   config()   const noexcept { return cfg_; }
    uint16_t               device_type() const noexcept { return device_type_; }

    // ── Manual SBS commands (host tests + diagnostics) ────────────
    // 16-bit word read (most SBS standard commands).
    jihad::hal::HalStatus read_word(SbsCmd cmd, uint16_t& out_value) noexcept;

    // ManufacturerAccess() round-trip: write the subcommand, read
    // back the 16-bit response. Used for DeviceType probing.
    jihad::hal::HalStatus mfg_access(uint16_t subcmd, uint16_t& out_value) noexcept;

private:
    jihad::hal::HalStatus probe_();

    // Returns OK if the read succeeded; otherwise increments
    // `partial_reads` and leaves `out_value` untouched.
    jihad::hal::HalStatus try_read_word_(SbsCmd cmd, uint16_t& out_value) noexcept;

    jihad::hal::II2c*     bus_     {nullptr};
    Bq40z80Config         cfg_     {};
    Bq40z80Counters       counters_{};
    bool                  ready_   {false};
    uint16_t              device_type_ {0};

    jihad::hal::BatterySample last_sample_{};
};

}  // namespace jihad::drivers::bq40z80
