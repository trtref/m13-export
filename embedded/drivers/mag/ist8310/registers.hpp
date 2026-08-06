// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/mag/ist8310/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/magnetometer/isentek/ist8310/
//                         iSentek_IST8310_registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2020)
// JIHAD adaptation  : namespace renamed to jihad::drivers::ist8310,
//                     register table preserved verbatim,
//                     `Bit0..Bit7` helpers folded into anonymous
//                     scope to keep the global namespace clean.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork)
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::ist8310 {

// I²C transport constants — vendored verbatim from datasheet.
inline constexpr uint32_t kI2cSpeed          = 400'000;   // 400 kHz I²C serial interface (max)
inline constexpr uint8_t  kI2cAddressDefault = 0x0E;      // primary address (also 0x0C..0x0F)
inline constexpr uint8_t  kExpectedDeviceId  = 0x10;      // value in WAI register on boot

// PX4 documents the chip occasionally boots on a non-default I²C
// address (0x0C..0x0F). Probe sweeps the full range with a soft-reset
// command on each candidate.
inline constexpr uint8_t kAltAddrLo = 0x0C;
inline constexpr uint8_t kAltAddrHi = 0x0F;

// Sensitivity: datasheet "16-bit resolution mode" = 1320 LSB/Gauss.
// JIHAD reports MagSample::field_mgauss in milligauss; the conversion
// factor lives here so tests can reason about it without re-deriving.
inline constexpr double kLsbPerGauss     = 1320.0;
inline constexpr double kMilligaussPerLsb = 1000.0 / kLsbPerGauss;   // ≈ 0.7576 mG/LSB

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

// Register map — vendored from iSentek_IST8310_registers.hpp.
enum class Register : uint8_t {
    WAI        = 0x00,   // Who-Am-I (= 0x10)

    STAT1      = 0x02,   // Status Register 1
    DATAXL     = 0x03,
    DATAXH     = 0x04,
    DATAYL     = 0x05,
    DATAYH     = 0x06,
    DATAZL     = 0x07,
    DATAZH     = 0x08,
    STAT2      = 0x09,   // Status Register 2
    CNTL1      = 0x0A,   // Control Setting Register 1
    CNTL2      = 0x0B,   // Control Setting Register 2
    STR        = 0x0C,   // Self-Test Register
    CNTL3      = 0x0D,   // Control Setting Register 3

    TEMPL      = 0x1C,   // Temperature Sensor Output Register (Low Byte)
    TEMPH      = 0x1D,   // Temperature Sensor Output Register (High Byte)

    TCCNTL     = 0x40,   // Temperature Compensation Control register
    AVGCNTL    = 0x41,   // Average Control Register
    PDCNTL     = 0x42,   // Pulse Duration Control Register
};

// STAT1
enum STAT1_BIT : uint8_t {
    STAT1_DOR  = bits::Bit1,   // Data overrun
    STAT1_DRDY = bits::Bit0,   // Data ready
};

// CNTL1 (operating-mode setting)
enum CNTL1_BIT : uint8_t {
    CNTL1_MODE_SINGLE_MEASUREMENT = bits::Bit0,
};

// CNTL2 (soft-reset / POR)
enum CNTL2_BIT : uint8_t {
    CNTL2_SRST = bits::Bit0,
};

// CNTL3 (sensor output resolution adjustment)
enum CNTL3_BIT : uint8_t {
    CNTL3_Z_16BIT = bits::Bit6,
    CNTL3_Y_16BIT = bits::Bit5,
    CNTL3_X_16BIT = bits::Bit4,
};

// AVGCNTL (average count per axis)
enum AVGCNTL_BIT : uint8_t {
    AVGCNTL_Y_16TIMES_SET    = bits::Bit5,   // 16× average → ODR_max ≈ 166 Hz
    AVGCNTL_Y_16TIMES_CLEAR  = bits::Bit4 | bits::Bit3,

    AVGCNTL_XZ_16TIMES_SET   = bits::Bit2,
    AVGCNTL_XZ_16TIMES_CLEAR = bits::Bit1 | bits::Bit0,
};

// PDCNTL (pulse duration)
enum PDCNTL_BIT : uint8_t {
    PDCNTL_PULSE_NORMAL = bits::Bit7 | bits::Bit6,   // datasheet "please use this setting"
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

}  // namespace jihad::drivers::ist8310
