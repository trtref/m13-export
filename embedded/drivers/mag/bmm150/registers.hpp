// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/mag/bmm150/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/magnetometer/bosch/bmm150/
//                         Bosch_BMM150_registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2020-2022)
// JIHAD adaptation  : namespace renamed to jihad::drivers::bmm150,
//                     register table + bit constants preserved
//                     verbatim, `Bit0..Bit7` helpers folded into
//                     anonymous scope to keep global namespace clean.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork)
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::bmm150 {

// I²C transport constants — vendored verbatim from datasheet.
inline constexpr uint32_t kI2cSpeed          = 400'000;   // 400 kHz I²C max
inline constexpr uint8_t  kI2cAddressDefault = 0x10;      // default; alts 0x11/0x12/0x13
inline constexpr uint8_t  kExpectedChipId    = 0x32;

// Datasheet §"Output data" overflow sentinel codes.
inline constexpr int16_t kOverflowXYAxes = -4096;
inline constexpr int16_t kOverflowZAxis  = -16384;

// Sensitivity: BMM150 reports compensated readings in micro-tesla; JIHAD
// surfaces MagSample::field_mgauss in milligauss. 1 µT = 10 mGauss.
inline constexpr double kMgaussPerMicroTesla = 10.0;

namespace bits {
inline constexpr uint8_t Bit0 = (1u << 0);
inline constexpr uint8_t Bit1 = (1u << 1);
inline constexpr uint8_t Bit2 = (1u << 2);
inline constexpr uint8_t Bit3 = (1u << 3);
inline constexpr uint8_t Bit4 = (1u << 4);
inline constexpr uint8_t Bit5 = (1u << 5);
inline constexpr uint8_t Bit6 = (1u << 6);
inline constexpr uint8_t Bit7 = (1u << 7);
}  // namespace bits

// Register map — vendored from Bosch_BMM150_registers.hpp.
enum class Register : uint8_t {
    CHIP_ID       = 0x40,   // chip identification number (= 0x32)

    DATAX_LSB     = 0x42,   // 5-bit LSB of x-axis magnetic field data
    DATAX_MSB     = 0x43,   // 8-bit MSB of x-axis magnetic field data
    DATAY_LSB     = 0x44,   // 5-bit LSB of y-axis magnetic field data
    DATAY_MSB     = 0x45,   // 8-bit MSB of y-axis magnetic field data
    DATAZ_LSB     = 0x46,   // 7-bit LSB of z-axis magnetic field data
    DATAZ_MSB     = 0x47,   // 8-bit MSB of z-axis magnetic field data
    RHALL_LSB     = 0x48,   // 6-bit LSB of hall resistance
    RHALL_MSB     = 0x49,   // 8-bit MSB of hall resistance
    STATUS        = 0x4A,

    POWER_CONTROL = 0x4B,   // power control + soft reset + interface SPI mode
    OP_MODE       = 0x4C,   // operation mode + ODR + self-test

    REPXY         = 0x51,   // number of repetitions for x/y-axis
    REPZ          = 0x52,   // number of repetitions for z-axis

    DIG_X1        = 0x5D,   // trim block start (2 bytes: dig_x1, dig_y1)
    DIG_Z4_LSB    = 0x62,   // trim block (4 bytes: z4_lsb, z4_msb, x2, y2)
    DIG_Z2_LSB    = 0x68,   // trim block (10 bytes: z2/z1/xyz1/z3/xy2/xy1)
};

// POWER_CONTROL — datasheet §"Power Modes".
enum POWER_CONTROL_BIT : uint8_t {
    PWR_SOFT_RESET    = bits::Bit7 | bits::Bit1,   // soft-reset trigger bits (0x82)
    PWR_POWER_CONTROL = bits::Bit0,                // 0 = suspend, 1 = sleep / active
};

// OP_MODE — datasheet §"Operation Modes".
enum OP_MODE_BIT : uint8_t {
    // 5:3 Data rate control — 20 Hz preset (PX4 default).
    OPMODE_ODR_20HZ_SET   = bits::Bit5 | bits::Bit3,
    OPMODE_ODR_20HZ_CLEAR = bits::Bit4,

    // 2:1 Operation mode control.
    OPMODE_SLEEP          = bits::Bit2 | bits::Bit1,   // 0b110 = sleep
    OPMODE_SELF_TEST      = bits::Bit0,
};

// STATUS — datasheet §"Status / data registers".
enum STATUS_BIT : uint8_t {
    STATUS_OVERFLOW = bits::Bit6,   // one or more axes saturated
};

// REPXY — high-accuracy preset nXY = 47, REPXY = 0x17.
enum REPXY_BIT : uint8_t {
    REPXY_HA_SET   = bits::Bit4 | bits::Bit2 | bits::Bit1 | bits::Bit0,
    REPXY_HA_CLEAR = bits::Bit7 | bits::Bit6 | bits::Bit5 | bits::Bit3,
};

// REPZ  — high-accuracy preset nZ = 83, REPZ = 0x52.
enum REPZ_BIT : uint8_t {
    REPZ_HA_SET   = bits::Bit6 | bits::Bit4 | bits::Bit1,
    REPZ_HA_CLEAR = bits::Bit7 | bits::Bit5 | bits::Bit3 | bits::Bit2 | bits::Bit0,
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

}  // namespace jihad::drivers::bmm150
