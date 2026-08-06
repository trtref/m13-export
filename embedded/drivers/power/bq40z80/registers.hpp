// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/bq40z80/registers.hpp
// @req SR-DRV-BMS-001
//
// ─────────────────────────────────────────────────────────────────────
// Texas Instruments BQ40Z80 — multi-cell Li-ion / LiFePO4 battery pack
// fuel gauge + protector.
//
// Authoring note: **NO PX4 reference exists.** PX4 ships only INA226 +
// BAT_RC battery sensor; the SBS register surface itself is industry
// standard so this header is JIHAD-authored against:
//   * SBS Smart Battery Data Specification rev 1.1 (1998).
//   * TI BQ40Z80 Technical Reference Manual SLUUC65 rev. Aug 2023.
//   * TI BQ40Z80 datasheet SLUSDF1A (rev. 2023).
//
// On-the-wire byte order:
//   * SBS standard commands return 16-bit values **little-endian** on
//     the wire — the chip writes byte0 = low, byte1 = high. The driver
//     re-assembles via `le16_to_host()`.
//   * SBS block commands (`ManufacturerName()` etc.) return a
//     length-prefixed byte string: `[N, B0, B1, ..., B(N-1)]`.
//   * `ManufacturerAccess()` is special — write the 16-bit subcommand,
//     then read it back to confirm the chip latched it; for some
//     subcommands the readback returns the queried datum.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::bq40z80 {

// ─────────────────────────────────────────────────────────────────────
// I²C / SMBus slave address. SBS-compliant chips ship at 0x0B per the
// spec ("Smart Battery" address). BQ40Z80 follows this default.
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint8_t  kAddrDefault     = 0x0B;
inline constexpr uint32_t kI2cSpeedHzMax   = 100'000;   // SMBus 1.0 max
inline constexpr uint32_t kI2cSpeedHzDefault = 100'000;

inline constexpr double   kNominalRateHz   = 1.0;       // SOC / fault polling

// ─────────────────────────────────────────────────────────────────────
// SBS standard command codes (SBS rev 1.1 §5.1).
//
// Each command is a 1-byte register pointer that the master writes
// before reading the response. Word commands return 16-bit little-
// endian; block commands return a 1-byte length followed by the data.
// ─────────────────────────────────────────────────────────────────────
enum class SbsCmd : uint8_t {
    MANUFACTURER_ACCESS         = 0x00,   // R/W 16-bit subcommand
    REMAINING_CAPACITY_ALARM    = 0x01,
    REMAINING_TIME_ALARM        = 0x02,
    BATTERY_MODE                = 0x03,
    AT_RATE                     = 0x04,
    AT_RATE_TIME_TO_FULL        = 0x05,
    AT_RATE_TIME_TO_EMPTY       = 0x06,
    AT_RATE_OK                  = 0x07,
    TEMPERATURE                 = 0x08,   // 0.1 K, unsigned 16-bit
    VOLTAGE                     = 0x09,   // mV, unsigned 16-bit
    CURRENT                     = 0x0A,   // mA, signed 16-bit (+ = discharge)
    AVERAGE_CURRENT             = 0x0B,
    MAX_ERROR                   = 0x0C,
    RELATIVE_STATE_OF_CHARGE    = 0x0D,   // %, unsigned 16-bit (0-100)
    ABSOLUTE_STATE_OF_CHARGE    = 0x0E,
    REMAINING_CAPACITY          = 0x0F,   // mAh
    FULL_CHARGE_CAPACITY        = 0x10,   // mAh
    RUN_TIME_TO_EMPTY           = 0x11,
    AVERAGE_TIME_TO_EMPTY       = 0x12,
    AVERAGE_TIME_TO_FULL        = 0x13,
    CHARGING_CURRENT            = 0x14,
    CHARGING_VOLTAGE            = 0x15,
    BATTERY_STATUS              = 0x16,   // 16-bit flags
    CYCLE_COUNT                 = 0x17,
    DESIGN_CAPACITY             = 0x18,
    DESIGN_VOLTAGE              = 0x19,
    SPECIFICATION_INFO          = 0x1A,
    MANUFACTURE_DATE            = 0x1B,
    SERIAL_NUMBER               = 0x1C,
    MANUFACTURER_NAME           = 0x20,   // block read
    DEVICE_NAME                 = 0x21,   // block read
    DEVICE_CHEMISTRY            = 0x22,   // block read

    // BQ40Z80 extension: per-cell voltages.
    // (Reference: TRM §13.7 "DA Status 1".)
    CELL_VOLTAGE_4              = 0x3C,   // mV, unsigned
    CELL_VOLTAGE_3              = 0x3D,
    CELL_VOLTAGE_2              = 0x3E,
    CELL_VOLTAGE_1              = 0x3F,

    // BQ40Z80 extension: SOH.
    STATE_OF_HEALTH             = 0x4F,   // %, unsigned
};

inline constexpr uint8_t cmd(SbsCmd c) noexcept {
    return static_cast<uint8_t>(c);
}

// ─────────────────────────────────────────────────────────────────────
// ManufacturerAccess() subcommands used by the driver (TRM §12).
// The full list is hundreds of entries; the driver only needs:
//   * DEVICE_TYPE  (probe / identification)
//   * FW_VERSION   (telemetry, optional)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t kMfgAccDeviceType = 0x0001;
inline constexpr uint16_t kMfgAccFwVersion  = 0x0002;

// BQ40Z80 returns 0x4800 in the lower 16 bits of the DEVICE_TYPE
// readback (TRM §12.1.1, "Device Type = 0x4800"). The upper 16 bits
// of the 32-bit MAC return value are reserved.
inline constexpr uint16_t kDeviceTypeBq40z80 = 0x4800;

// ─────────────────────────────────────────────────────────────────────
// BatteryStatus flags (SBS rev 1.1 §5.1.13).
//
// Bits [3:0]  ErrorCode (0 = ok, 1 = busy, 2 = reservedCmd, ...).
// Bits [7:4]  Modes:
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t kBsErrorMask         = 0x000F;
inline constexpr uint16_t kBsFullyDischarged   = 1u << 4;
inline constexpr uint16_t kBsFullyCharged      = 1u << 5;
inline constexpr uint16_t kBsDischarging       = 1u << 6;
inline constexpr uint16_t kBsInitialized       = 1u << 7;

inline constexpr uint16_t kBsRemainingTimeAlrm = 1u << 8;
inline constexpr uint16_t kBsRemainingCapAlrm  = 1u << 9;
inline constexpr uint16_t kBsTerminateDischarg = 1u << 11;
inline constexpr uint16_t kBsOverTempAlarm     = 1u << 12;
inline constexpr uint16_t kBsTerminateCharge   = 1u << 14;
inline constexpr uint16_t kBsOverChargedAlarm  = 1u << 15;

// ─────────────────────────────────────────────────────────────────────
// Unit conversion constants (SBS rev 1.1 §5.1).
// ─────────────────────────────────────────────────────────────────────
inline constexpr double  kKelvinOffsetC   = 273.15;     // 0 °C in K
inline constexpr double  kTempLsbK        = 0.1;        // 0.1 K / LSB
inline constexpr double  kVoltLsbV        = 1e-3;       // mV → V
inline constexpr double  kCellVoltLsbV    = 1e-3;       // mV → V
inline constexpr double  kCurrentLsbA     = 1e-3;       // mA → A
inline constexpr double  kCapacityLsbMah  = 1.0;        // mAh as-is
inline constexpr double  kSocLsbPercent   = 1.0;        // already %

// Temperature conversion: register is 0.1 K → °C = (raw * 0.1) - 273.15.
inline constexpr double temperature_to_c(uint16_t raw) noexcept {
    return static_cast<double>(raw) * kTempLsbK - kKelvinOffsetC;
}

// Convert the SBS little-endian byte pair into a host-native uint16_t.
inline constexpr uint16_t le16_to_host(uint8_t lo, uint8_t hi) noexcept {
    return static_cast<uint16_t>(static_cast<uint16_t>(hi) << 8 | lo);
}

// Pack a host-native 16-bit subcommand for ManufacturerAccess() into
// the 2-byte SBS little-endian wire format.
inline constexpr void host_to_le16(uint16_t v, uint8_t out[2]) noexcept {
    out[0] = static_cast<uint8_t>(v & 0xFF);
    out[1] = static_cast<uint8_t>(v >> 8);
}

}  // namespace jihad::drivers::bq40z80
