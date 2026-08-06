// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/baro/bmp388/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/barometer/bmp388/bmp388.h
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2019)
// JIHAD adaptation  : flat #defines folded into a typed namespace,
//                     enum classes for register addresses, bit masks
//                     kept as `inline constexpr`.  Calibration POD
//                     layout preserved verbatim.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
//
// Reference: BST-BMP388-DS001-08, Bosch BMP3 Sensor API.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>
#include <cstddef>

namespace jihad::drivers::bmp388 {

// ─── Identification ─────────────────────────────────────────────────
inline constexpr uint8_t kChipIdBmp388 = 0x50;
inline constexpr uint8_t kChipIdBmp390 = 0x60;

// ─── Bus speed limits (datasheet) ───────────────────────────────────
inline constexpr uint32_t kI2cSpeedHzMax = 400'000;    // 400 kHz fast-mode I²C
inline constexpr uint32_t kSpiSpeedHzMax = 10'000'000; // 10 MHz SPI

// Default I²C slave addresses (SDO low / SDO high).
inline constexpr uint8_t kI2cAddressLow  = 0x76;
inline constexpr uint8_t kI2cAddressHigh = 0x77;

// ─── Register addresses ─────────────────────────────────────────────
enum class Register : uint8_t {
    CHIP_ID         = 0x00,
    REV_ID          = 0x01,
    ERR_REG         = 0x02,
    SENS_STATUS     = 0x03,
    DATA_0          = 0x04,   // pressure XLSB
    DATA_1          = 0x05,   // pressure LSB
    DATA_2          = 0x06,   // pressure MSB
    DATA_3          = 0x07,   // temperature XLSB
    DATA_4          = 0x08,   // temperature LSB
    DATA_5          = 0x09,   // temperature MSB
    PWR_CTRL        = 0x1B,
    OSR             = 0x1C,
    ODR             = 0x1D,
    IIR             = 0x1F,
    CALIB_CRC       = 0x30,
    CALIB_DATA      = 0x31,   // 21 bytes of NVM trim data
    CMD             = 0x7E,
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

// ─── Oversampling settings (OSR register) ───────────────────────────
inline constexpr uint8_t kOsrNone = 0x00;
inline constexpr uint8_t kOsr2x   = 0x01;
inline constexpr uint8_t kOsr4x   = 0x02;
inline constexpr uint8_t kOsr8x   = 0x03;
inline constexpr uint8_t kOsr16x  = 0x04;
inline constexpr uint8_t kOsr32x  = 0x05;

// ─── IIR filter coefficients ────────────────────────────────────────
inline constexpr uint8_t kIirDisable    = 0x00;
inline constexpr uint8_t kIirCoeff1     = 0x01;
inline constexpr uint8_t kIirCoeff3     = 0x02;
inline constexpr uint8_t kIirCoeff7     = 0x03;
inline constexpr uint8_t kIirCoeff15    = 0x04;
inline constexpr uint8_t kIirCoeff31    = 0x05;
inline constexpr uint8_t kIirCoeff63    = 0x06;
inline constexpr uint8_t kIirCoeff127   = 0x07;

// ─── ODR (output data rate) — sub-200-Hz only ───────────────────────
inline constexpr uint8_t kOdr200Hz = 0x00;
inline constexpr uint8_t kOdr100Hz = 0x01;
inline constexpr uint8_t kOdr50Hz  = 0x02;
inline constexpr uint8_t kOdr25Hz  = 0x03;

// ─── PWR_CTRL bits ──────────────────────────────────────────────────
inline constexpr uint8_t kPwrPressEn       = 0x01;
inline constexpr uint8_t kPwrTempEn        = 0x02;
inline constexpr uint8_t kPwrModeSleep     = 0x00 << 4;
inline constexpr uint8_t kPwrModeForced    = 0x01 << 4;
inline constexpr uint8_t kPwrModeNormal    = 0x03 << 4;
inline constexpr uint8_t kPwrModeMsk       = 0x30;

// ─── Status bits (SENS_STATUS) ──────────────────────────────────────
inline constexpr uint8_t kStatusCmdReady   = 0x10;
inline constexpr uint8_t kStatusPressDrdy  = 0x20;
inline constexpr uint8_t kStatusTempDrdy   = 0x40;

// ─── ERR_REG bits ───────────────────────────────────────────────────
inline constexpr uint8_t kErrorFatal         = 0x01;
inline constexpr uint8_t kErrorCommand       = 0x02;
inline constexpr uint8_t kErrorConfiguration = 0x04;

// ─── Command register opcodes ───────────────────────────────────────
inline constexpr uint8_t kCmdSoftReset = 0xB6;

// ─── Timing (datasheet §"Self-test" + BMP3-Sensor-API) ──────────────
inline constexpr uint32_t kPostResetWaitUs  = 2'000;     // 2 ms after soft-reset
inline constexpr uint32_t kPostInitWaitUs   = 40'000;    // 40 ms after init
inline constexpr uint32_t kPostSleepWaitUs  = 5'000;     // 5 ms before forced read

// ─── Calibration block (vendored verbatim, packed) ──────────────────
#pragma pack(push, 1)  // allow-portability: I2C burst-read register map; byte layout is the wire contract, sizeof static_assert'd below — MOCK_DEBT::portability-pragma-pack-register-maps
struct CalibrationRaw {
    uint16_t par_t1;
    uint16_t par_t2;
    int8_t   par_t3;

    int16_t  par_p1;
    int16_t  par_p2;
    int8_t   par_p3;
    int8_t   par_p4;
    uint16_t par_p5;
    uint16_t par_p6;
    int8_t   par_p7;
    int8_t   par_p8;
    int16_t  par_p9;
    int8_t   par_p10;
    int8_t   par_p11;
};
#pragma pack(pop)

inline constexpr std::size_t kCalibrationBytes = 21;
static_assert(sizeof(CalibrationRaw) == kCalibrationBytes,
              "CalibrationRaw must be 21 bytes packed");

// ─── Uncompensated sample (3 + 3 bytes, little-endian on wire) ──────
struct UncompensatedSample {
    uint32_t pressure_raw    {0};   // 24-bit
    uint32_t temperature_raw {0};   // 24-bit
};

// Compensated sample — Bosch's integer-math output:
//   pressure_q01_pa : pressure in 1/100 Pa (centi-Pascal)
//   temperature_q001_c : temperature in 1/100 °C
struct CompensatedSample {
    uint64_t pressure_q01_pa    {0};
    int64_t  temperature_q001_c {0};
};

// Atmospheric pressure constants used by the ISA altitude conversion.
inline constexpr double kSeaLevelPa     = 101325.0;
inline constexpr double kIsaLapseRate   = -6.5e-3;   // K/m
inline constexpr double kIsaT0K         = 288.15;
inline constexpr double kIsaGoR         = 0.190'263; // (g·M)/(R·L) for dry air

}  // namespace jihad::drivers::bmp388
