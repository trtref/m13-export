// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/baro/dps310/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/barometer/dps310/
//                         Infineon_DPS310_Registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2019)
// JIHAD adaptation  : namespace folded under jihad::drivers::dps310;
//                     register/bit tables preserved verbatim;
//                     Bit0..Bit7 moved into anonymous bits namespace;
//                     CalibrationCoefficients struct preserved.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::dps310 {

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

// Datasheet §6.1 — REV_AND_PROD_ID composite value at register ID (0x0D).
// Production ID = 0x0, Revision ID = 0x1 → packed value 0x10.
inline constexpr uint8_t kRevAndProdId = 0x10;

// I²C 7-bit slave addresses. MicoAir H743 places DPS310 at 0x76
// (= 0x77 with SDO low / SDO connected to GND). Both addresses are
// silicon-valid; the bus enumerator picks one at board.yaml time.
inline constexpr uint8_t kI2cAddr_SDO_LOW  = 0x76;
inline constexpr uint8_t kI2cAddr_SDO_HIGH = 0x77;

// ─────────────────────────────────────────────────────────────────────
// Register map — verbatim from Infineon_DPS310_Registers.hpp.
// ─────────────────────────────────────────────────────────────────────
enum class Register : uint8_t {
    PSR_B2     = 0x00,
    PSR_B1     = 0x01,
    PSR_B0     = 0x02,
    TMP_B2     = 0x03,
    TMP_B1     = 0x04,
    TMP_B0     = 0x05,
    PRS_CFG    = 0x06,
    TMP_CFG    = 0x07,
    MEAS_CFG   = 0x08,
    CFG_REG    = 0x09,

    RESET      = 0x0C,
    ID         = 0x0D,

    COEF       = 0x10,    // c0..c30 span 0x10..0x21 (18 bytes)
    COEF_SRCE  = 0x28,
};

// PRS_CFG bits (Table 8).
enum PRS_CFG_BIT : uint8_t {
    PM_RATE_32HZ = bits::Bit6 | bits::Bit4,    // 101 → 32 samples/sec
    PM_PRC_16    = bits::Bit2,                 // 0100 → 16x oversample (Standard)
};

// TMP_CFG bits (Table 9).
enum TMP_CFG_BIT : uint8_t {
    TMP_EXT       = bits::Bit7,
    TMP_RATE_32HZ = bits::Bit6 | bits::Bit4,
    TMP_PRC_16    = bits::Bit2,
};

// CFG_REG bits — bit-shift required when OSR > 8.
enum CFG_REG_BIT : uint8_t {
    T_SHIFT = bits::Bit3,
    P_SHIFT = bits::Bit2,
};

// MEAS_CFG bits (Table 11).
enum MEAS_CFG_BIT : uint8_t {
    COEF_RDY        = bits::Bit7,
    SENSOR_RDY      = bits::Bit6,
    TMP_RDY         = bits::Bit5,
    PRS_RDY         = bits::Bit4,
    MEAS_CTRL_CONT  = bits::Bit2 | bits::Bit1 | bits::Bit0,   // 111 → continuous P+T
};

// RESET — write 0x09 (0b1001) to generate a soft reset.
enum RESET_BIT : uint8_t {
    SOFT_RST = bits::Bit3 | bits::Bit0,
};

// COEF_SRCE: TMP_COEF_SRCE selects the temperature calibration source.
enum COEF_SRCE_BIT : uint8_t {
    TMP_COEF_SRCE = bits::Bit7,
};

// ─────────────────────────────────────────────────────────────────────
// Calibration coefficients — datasheet §8.11 "Compensation Scale Factors".
// Field widths are per datasheet (12-bit and 20-bit values must be sign-
// extended to int32 after unpacking; see `sign_extend()` in driver).
// ─────────────────────────────────────────────────────────────────────
struct CalibrationCoefficients {
    int32_t c0  {0};    // 12-bit signed
    int32_t c1  {0};    // 12-bit signed
    int32_t c00 {0};    // 20-bit signed
    int32_t c10 {0};    // 20-bit signed
    int16_t c01 {0};
    int16_t c11 {0};
    int16_t c20 {0};
    int16_t c21 {0};
    int16_t c30 {0};
};

// Datasheet Table 9 — scaling factor for 16x oversampling rate.
// JIHAD uses 16x for both P and T (matches PX4 default), so kP = kT.
inline constexpr double kScaleFactor_16x = 253952.0;

}  // namespace jihad::drivers::dps310
