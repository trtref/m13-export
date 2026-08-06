// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina228/registers.hpp
// @req SR-DRV-INA228-001
//
// ─────────────────────────────────────────────────────────────────────
// Texas Instruments INA228 — 85-V, 20-bit high-side current/voltage/
// power/energy monitor with on-die temperature. NOT an INA226 (16-bit):
// different register map, 24-bit data registers, different LSBs and a
// different calibration constant. The badr3-h753 board mounts one on
// I²C1 (Core/Src/INA226.cpp in the native firmware — file misnamed; the
// class + math are INA228).
//
// Datasheet: SBOS745 (INA228, rev. 2018). On-wire byte order: big-endian
// (MSB first). 16-bit registers return 2 bytes; the four conversion-data
// registers (VSHUNT, VBUS, CURRENT) are 24-bit (3 bytes) with the 20-bit
// result left-justified in bits [23:4]; POWER is 24-bit unsigned (all 24
// bits significant). DIETEMP is 16-bit signed.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::drivers::ina228 {

// ─── I²C addressing (7-bit) + bus speed ─────────────────────────────
// The native firmware straps A0=A1=GND → 7-bit 0x40 (it writes the
// 8-bit form `0x40 << 1 = 0x80` to the ST HAL). The board.yaml note
// recorded 0x41; the firmware value (0x40) is authoritative since it is
// the flight-proven strapping. Left configurable so the BSP confirms it
// from the schematic.
inline constexpr uint8_t kAddrDefault = 0x40;   // A0=A1=GND (native firmware)
inline constexpr uint8_t kAddrA1Vs    = 0x44;   // A1=Vs alt strap

inline constexpr uint32_t kI2cSpeedHzMax     = 400'000;
inline constexpr uint32_t kI2cSpeedHzDefault = 100'000;

// ─── Register map (datasheet Table 7-9) ─────────────────────────────
enum class Register : uint8_t {
    CONFIG       = 0x00,   // 16-bit: RST/RSTACC/CONVDLY/TEMPCOMP/ADCRANGE
    ADC_CONFIG   = 0x01,   // 16-bit: MODE/VBUSCT/VSHCT/VTCT/AVG
    SHUNT_CAL    = 0x02,   // 16-bit: 15-bit calibration value
    SHUNT_TEMPCO = 0x03,   // 16-bit
    VSHUNT       = 0x04,   // 24-bit signed (20-bit in [23:4])
    VBUS         = 0x05,   // 24-bit unsigned (20-bit in [23:4])
    DIETEMP      = 0x06,   // 16-bit signed
    CURRENT      = 0x07,   // 24-bit signed (20-bit in [23:4])
    POWER        = 0x08,   // 24-bit unsigned
    DIAG_ALRT    = 0x0B,   // 16-bit status/alert flags
    MANUFACTURER_ID = 0x3E,  // 16-bit = 0x5449 ("TI")
    DEVICE_ID       = 0x3F,  // 16-bit = DIEID[15:4]=0x228, REV[3:0]
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

inline constexpr std::size_t reg_width_bytes(Register r) noexcept {
    return (r == Register::VSHUNT || r == Register::VBUS ||
            r == Register::CURRENT || r == Register::POWER)
               ? 3u : 2u;
}

// ─── Identification (probe) ─────────────────────────────────────────
inline constexpr uint16_t kMfgIdTi      = 0x5449;   // 'TI' ASCII (reg 0x3E)
inline constexpr uint16_t kDieIdIna228  = 0x228;    // DEVICE_ID[15:4] (reg 0x3F)

// ─── CONFIG register (0x00) bit fields ──────────────────────────────
inline constexpr uint16_t kCfgRst      = 1u << 15;  // full reset (self-clears)
inline constexpr uint16_t kCfgRstAcc   = 1u << 14;  // reset energy/charge accumulators
inline constexpr uint16_t kCfgAdcRange = 1u << 4;   // 0 = ±163.84 mV, 1 = ±40.96 mV
inline constexpr uint16_t kCfgDefault  = 0x0000;    // ADCRANGE=0, no temp-comp, no delay

// ─── ADC_CONFIG register (0x01) bit fields ──────────────────────────
// MODE[15:12] | VBUSCT[11:9] | VSHCT[8:6] | VTCT[5:3] | AVG[2:0]
enum class Mode : uint16_t {
    SHUTDOWN          = 0x0,
    CONT_BUS_SHUNT_TEMP = 0xF,   // continuous bus + shunt + temperature
};
// Conversion-time codes (datasheet Table 7-5): 0=50µs … 5=1052µs … 7=4120µs.
enum class ConvTime : uint16_t {
    T_50US = 0, T_84US = 1, T_150US = 2, T_280US = 3,
    T_540US = 4, T_1052US = 5, T_2074US = 6, T_4120US = 7,
};
// Averaging codes (datasheet Table 7-6): 0=1 … 2=16 … 7=1024.
enum class Avg : uint16_t {
    A_1 = 0, A_4 = 1, A_16 = 2, A_64 = 3,
    A_128 = 4, A_256 = 5, A_512 = 6, A_1024 = 7,
};

inline constexpr uint16_t make_adc_config(Mode mode, ConvTime vbusct,
                                          ConvTime vshct, ConvTime vtct,
                                          Avg avg) noexcept {
    return static_cast<uint16_t>(
        (static_cast<uint16_t>(mode)   << 12) |
        (static_cast<uint16_t>(vbusct) << 9)  |
        (static_cast<uint16_t>(vshct)  << 6)  |
        (static_cast<uint16_t>(vtct)   << 3)  |
        (static_cast<uint16_t>(avg)));
}

// Default cookbook: continuous bus+shunt+temp, 1052 µs each, 16-sample
// average → ~20 Hz effective rate (mirrors the INA226 driver's ~10 Hz
// engineering choice, a touch faster on the 20-bit part).
inline constexpr uint16_t kAdcCfgDefault = make_adc_config(
    Mode::CONT_BUS_SHUNT_TEMP,
    ConvTime::T_1052US, ConvTime::T_1052US, ConvTime::T_1052US,
    Avg::A_16);

inline constexpr double kNominalRateHz = 20.0;

// ─── DIAG_ALRT (0x0B) status flags ──────────────────────────────────
inline constexpr uint16_t kDiagMathOverflow = 1u << 9;  // MATHOF
inline constexpr uint16_t kDiagConvReady     = 1u << 1;  // CNVRF

// ─── Scaling constants (datasheet §7.5 "Calculations") ──────────────
// Bus voltage LSB              = 195.3125 µV  (always positive)
// Shunt voltage LSB (ADCRANGE0)= 312.5 nV     (×0.25 if ADCRANGE=1)
// Die temperature LSB          = 7.8125 m°C
// Power LSB                    = 3.2 × CURRENT_LSB
// CURRENT_LSB                  = MaxExpectedI / 2^19
// SHUNT_CAL                    = 13107.2e6 × CURRENT_LSB × R_shunt
//                               (×4 if ADCRANGE=1)
inline constexpr double kBusVoltageLsbV    = 195.3125e-6;
inline constexpr double kShuntVoltageLsbV  = 312.5e-9;
inline constexpr double kDieTempLsbC       = 7.8125e-3;
inline constexpr double kPowerLsbFactor    = 3.2;
inline constexpr double kCurrentDivisor    = 524288.0;   // 2^19
inline constexpr double kShuntCalConst     = 13107.2e6;
inline constexpr uint16_t kShuntCalMax     = 0x7FFF;     // 15-bit field

inline constexpr double kMaxExpectedAmps   = 30.0;       // native firmware default
inline constexpr double kShuntOhmsDefault  = 0.002;      // 2 mΩ (native firmware)

inline constexpr double current_lsb_amps(double max_expected_amps) noexcept {
    return max_expected_amps / kCurrentDivisor;
}

// SHUNT_CAL value (15-bit) for a given current_lsb (A/bit) and shunt (Ω),
// ADCRANGE = 0. Returns 0 on invalid inputs or overflow (fail-loud caller).
inline constexpr uint16_t shunt_cal_reg(double current_lsb,
                                        double r_shunt_ohms) noexcept {
    if (!(current_lsb > 0.0) || !(r_shunt_ohms > 0.0)) return 0;
    const double v = kShuntCalConst * current_lsb * r_shunt_ohms;
    if (!(v > 0.0) || v > static_cast<double>(kShuntCalMax)) return 0;
    return static_cast<uint16_t>(static_cast<uint32_t>(v));
}

}  // namespace jihad::drivers::ina228
