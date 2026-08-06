// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina226/registers.hpp
// @req SR-DRV-PWR-001
//
// ─────────────────────────────────────────────────────────────────────
// Texas Instruments INA226 — 36-V high-side current/voltage monitor.
// Vendored verbatim from the M130 PX4 fork
// (`src/drivers/power_monitor/ina226/ina226.h`) — fold of the flat
// `#define`-based register map into a typed namespace following the
// JIHAD R2.3 driver conventions.
//
// Datasheet: SBOS547B / SLOSE32A (rev. June 2018).
//
// On-the-wire byte order: 16-bit registers, **big-endian** — high byte
// first. The driver rebuffs to native via `__builtin_bswap16()` after
// the I²C read.
//
// 7-bit slave address is wiring-dependent: A1[3:0] / A0[3:0] tie pins
// select 16 possible addresses across 0x40–0x4F. Pixhawk 6X wires the
// servo-rail INA226 at 0x41 (default A0=A1=GND); the main-bus INA226
// is at 0x44 (A0=GND, A1=Vs). Both addresses are exposed via
// `kAddrServoRail` / `kAddrMainBus` below — concrete BSPs override
// per-board.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::ina226 {

// ─────────────────────────────────────────────────────────────────────
// I²C addressing (7-bit) and bus speed.
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint8_t kAddrDefault   = 0x41;   // PX4 INA226_BASEADDR
inline constexpr uint8_t kAddrServoRail = 0x41;   // Pixhawk 6X servo rail
inline constexpr uint8_t kAddrMainBus   = 0x44;   // Pixhawk 6X main bus

// INA226 supports up to 400 kHz fast-mode I²C; JIHAD picks 100 kHz
// standard-mode by default for noise margin on FMU long traces.
inline constexpr uint32_t kI2cSpeedHzMax     = 400'000;
inline constexpr uint32_t kI2cSpeedHzDefault = 100'000;

// ─────────────────────────────────────────────────────────────────────
// Register map (PX4 INA226_REG_* verbatim).
// ─────────────────────────────────────────────────────────────────────
enum class Register : uint8_t {
    CONFIGURATION  = 0x00,
    SHUNTVOLTAGE   = 0x01,
    BUSVOLTAGE     = 0x02,
    POWER          = 0x03,
    CURRENT        = 0x04,
    CALIBRATION    = 0x05,
    MASKENABLE     = 0x06,
    ALERTLIMIT     = 0x07,
    MFG_ID         = 0xFE,
    MFG_DIEID      = 0xFF,
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

// ─────────────────────────────────────────────────────────────────────
// Manufacturer / die signature (read by `probe()`).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t kMfgIdTi   = 0x5449;   // 'TI' ASCII
inline constexpr uint16_t kMfgDieIna = 0x2260;   // INA226 die ID

// ─────────────────────────────────────────────────────────────────────
// Configuration register bit fields (16-bit).
// MODE — bits [2:0]
// VSHCT — bits [5:3]   (shunt-voltage conversion time)
// VBUSCT — bits [8:6]  (bus-voltage conversion time)
// AVG — bits [11:9]    (number of internal averages)
// RST — bit  [15]      (soft reset, self-clears)
// ─────────────────────────────────────────────────────────────────────

// Operating mode (bits [2:0])
enum class Mode : uint16_t {
    SHUTDOWN          = 0u << 0,
    SHUNT_TRIG        = 1u << 0,
    BUS_TRIG          = 2u << 0,
    SHUNT_BUS_TRIG    = 3u << 0,
    ADC_OFF           = 4u << 0,
    SHUNT_CONT        = 5u << 0,
    BUS_CONT          = 6u << 0,
    SHUNT_BUS_CONT    = 7u << 0,
};

// Conversion-time codes (datasheet Table 7-2).
//   Each conversion takes the indicated time + ~70 µs of overhead.
enum class ConvTime : uint16_t {
    T_140US   = 0,
    T_204US   = 1,
    T_332US   = 2,
    T_588US   = 3,
    T_1100US  = 4,
    T_2116US  = 5,
    T_4156US  = 6,
    T_8244US  = 7,
};

// Averages — 1..1024 sample boxcar (datasheet Table 7-3).
enum class Avg : uint16_t {
    A_1    = 0,
    A_4    = 1,
    A_16   = 2,
    A_64   = 3,
    A_128  = 4,
    A_256  = 5,
    A_512  = 6,
    A_1024 = 7,
};

inline constexpr uint16_t kCfgRst = 1u << 15;

// Pack a configuration value from typed fields.
inline constexpr uint16_t make_config(Mode mode, ConvTime vshct,
                                      ConvTime vbusct, Avg avg) noexcept {
    return static_cast<uint16_t>(mode)
         | (static_cast<uint16_t>(vshct)  << 3)
         | (static_cast<uint16_t>(vbusct) << 6)
         | (static_cast<uint16_t>(avg)    << 9);
}

// PX4-compatible default cookbook used as the JIHAD R2.4.3 baseline:
//   * Mode  = continuous shunt+bus
//   * VSHCT = 588 µs (good noise/throughput tradeoff)
//   * VBUSCT = 588 µs
//   * AVG   = 64 (bandwidth ≈ 13 Hz @ 588µs+588µs each axis × 64)
inline constexpr uint16_t kCfgDefault = make_config(Mode::SHUNT_BUS_CONT,
                                                    ConvTime::T_588US,
                                                    ConvTime::T_588US,
                                                    Avg::A_64);

// PX4 picks 10 Hz as the engineering sample rate.
inline constexpr double kNominalRateHz = 10.0;

// ─────────────────────────────────────────────────────────────────────
// MASK/ENABLE register flags (status bits).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint16_t kMaskLatch    = 1u << 0;   // LEN
inline constexpr uint16_t kMaskApol     = 1u << 1;
inline constexpr uint16_t kMaskOverflow = 1u << 2;   // OVF — math overflow
inline constexpr uint16_t kMaskCnvr     = 1u << 3;   // CVRF — conversion ready (legacy bit)
inline constexpr uint16_t kMaskAffectFn = 1u << 4;
inline constexpr uint16_t kMaskCnvrEn   = 1u << 10;  // CNVR — conversion-ready enable

// ─────────────────────────────────────────────────────────────────────
// Datasheet calibration / scaling constants.
//
// LSB equations from datasheet §7.5.1 ("Calculating Returned Values"):
//   * Bus voltage LSB        = 1.25 mV          (kBusVoltageLsbV)
//   * Shunt voltage LSB      = 2.5 µV           (kShuntVoltageLsbV)
//   * Current LSB            = MaxExpectedI / 2^15
//   * Power LSB              = 25 × Current LSB
//   * CAL register value     = trunc(0.00512 / (Current LSB × R_shunt))
//
// PX4 ships defaults assuming a 500 µΩ shunt and a 164 A full-scale
// current (an 11-bit-effective dynamic range — datasheet shows 16-bit
// signed so we use 2^15 in the denominator). These match the M130 BSP
// shunt resistor stuffing.
// ─────────────────────────────────────────────────────────────────────
inline constexpr double kBusVoltageLsbV   = 1.25e-3;
inline constexpr double kShuntVoltageLsbV = 2.5e-6;
inline constexpr double kInternalConst    = 0.00512;
inline constexpr double kDnMax            = 32768.0;        // 2^15
inline constexpr double kMaxExpectedAmps  = 164.0;
inline constexpr double kShuntOhmsDefault = 0.0005;          // 500 µΩ

// Compute the current LSB (A per bit) for a given full-scale current.
inline constexpr double current_lsb_amps(double max_expected_amps) noexcept {
    return max_expected_amps / kDnMax;
}

// CAL register value for given current_lsb (A/bit) and shunt (Ω).
//   trunc(0.00512 / (LSB * R_shunt))
inline constexpr uint16_t calibration_reg(double current_lsb,
                                          double r_shunt_ohms) noexcept {
    if (current_lsb <= 0.0 || r_shunt_ohms <= 0.0) return 0;
    const double v = kInternalConst / (current_lsb * r_shunt_ohms);
    if (!(v > 0.0) || v > 65535.0) return 0;
    return static_cast<uint16_t>(static_cast<uint32_t>(v));
}

}  // namespace jihad::drivers::ina226
