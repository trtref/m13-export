// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi088/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/imu/bosch/bmi088/
//                         {Bosch_BMI088_Accelerometer_Registers.hpp,
//                          Bosch_BMI088_Gyroscope_Registers.hpp}
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2020-2021)
// JIHAD adaptation  : both PX4 register namespaces folded under
//                     jihad::drivers::bmi088::{accel,gyro}, Bit0..Bit7
//                     moved into anonymous bits namespace, register
//                     tables preserved verbatim.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
//
// ─── Architectural note: dual-chip device ──────────────────────────────
// BMI088 is a **dual-chip IMU**: a separate accelerometer die and gyro
// die share the same package but expose two independent SPI interfaces
// (different CS lines, different register address spaces, different
// WHO_AM_I values, different soft-reset opcodes). PX4 reflects this
// with two driver classes (`BMI088_Accelerometer` + `BMI088_Gyroscope`).
// JIHAD merges them under one `Bmi088Driver` that owns **two `ISpi`
// instances** (one per CS line). The register namespaces here keep
// the two register spaces strictly disjoint.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::bmi088 {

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

// Shared transport constants.
inline constexpr uint32_t kSpiSpeedHzMax = 10'000'000;   // 10 MHz max (datasheet)
inline constexpr uint8_t  kDirRead       = 0x80;

// ─────────────────────────────────────────────────────────────────────
// Accelerometer chip — Bosch BMI088 (and pin-compatible BMI090L).
// ─────────────────────────────────────────────────────────────────────
namespace accel {

inline constexpr uint8_t kId088  = 0x1E;
inline constexpr uint8_t kId090L = 0x1A;

enum class Register : uint8_t {
    ACC_CHIP_ID        = 0x00,

    ACC_X_LSB          = 0x12,   // burst-read window start
    ACC_X_MSB          = 0x13,
    ACC_Y_LSB          = 0x14,
    ACC_Y_MSB          = 0x15,
    ACC_Z_LSB          = 0x16,
    ACC_Z_MSB          = 0x17,

    TEMP_MSB           = 0x22,
    TEMP_LSB           = 0x23,

    ACC_CONF           = 0x40,
    ACC_RANGE          = 0x41,

    INT1_IO_CONF       = 0x53,
    INT2_IO_CONF       = 0x54,
    INT1_INT2_MAP_DATA = 0x58,

    ACC_PWR_CONF       = 0x7C,
    ACC_PWR_CTRL       = 0x7D,
    ACC_SOFTRESET      = 0x7E,
};

// ACC_CONF (0x40): [7:4]=acc_bwp, [3:0]=acc_odr.
enum ACC_CONF_BIT : uint8_t {
    acc_bwp_Normal = bits::Bit7 | bits::Bit5,   // Normal filter setting
    acc_odr_1600   = bits::Bit3 | bits::Bit2,   // 1600 Hz
    acc_odr_800    = bits::Bit3 | bits::Bit1,   // 800 Hz
    acc_odr_400    = bits::Bit3 | bits::Bit0,   // 400 Hz
};

// ACC_RANGE (0x41).
enum ACC_RANGE_BIT : uint8_t {
    acc_range_3g  = 0,
    acc_range_6g  = bits::Bit0,
    acc_range_12g = bits::Bit1,
    acc_range_24g = bits::Bit1 | bits::Bit0,   // ±24 g (BMI088 max)
};

// ACC_PWR_CONF (0x7C): 0x00 = active, 0x03 = suspend.
enum ACC_PWR_CONF_BIT : uint8_t {
    acc_pwr_active   = 0x00,
    acc_pwr_save     = 0x03,
};

// ACC_PWR_CTRL (0x7D): 0x04 = accelerometer enabled.
enum ACC_PWR_CTRL_BIT : uint8_t {
    acc_enable  = 0x04,
};

// Soft-reset magic byte (write to ACC_SOFTRESET 0x7E).
inline constexpr uint8_t kSoftResetMagic = 0xB6;

// Datasheet "ACC SPI dummy byte" quirk: every accelerometer SPI read
// returns a dummy byte before the actual register value. The first
// transaction after CS assertion is therefore: [reg|DIR_READ, dummy,
// data0, data1, ...]. Two extra bytes precede each payload byte.
inline constexpr uint8_t kSpiDummyBytes = 1;

}  // namespace accel

// ─────────────────────────────────────────────────────────────────────
// Gyroscope chip — Bosch BMG250 (BMI088 gyro die).
// ─────────────────────────────────────────────────────────────────────
namespace gyro {

inline constexpr uint8_t kId = 0x0F;

enum class Register : uint8_t {
    GYRO_CHIP_ID      = 0x00,

    RATE_X_LSB        = 0x02,
    RATE_X_MSB        = 0x03,
    RATE_Y_LSB        = 0x04,
    RATE_Y_MSB        = 0x05,
    RATE_Z_LSB        = 0x06,
    RATE_Z_MSB        = 0x07,

    GYRO_RANGE        = 0x0F,
    GYRO_BANDWIDTH    = 0x10,

    GYRO_SOFTRESET    = 0x14,
    GYRO_INT_CTRL     = 0x15,
    INT3_INT4_IO_CONF = 0x16,
    INT3_INT4_IO_MAP  = 0x18,
};

// GYRO_RANGE (0x0F).
enum GYRO_RANGE_BIT : uint8_t {
    gyro_range_2000_dps = 0x00,
    gyro_range_1000_dps = 0x01,
    gyro_range_500_dps  = 0x02,
    gyro_range_250_dps  = 0x03,
    gyro_range_125_dps  = 0x04,
};

// GYRO_BANDWIDTH (0x10) — preset table.
enum GYRO_BANDWIDTH_BIT : uint8_t {
    gyro_bw_2000_532_Hz = 0x00,   // ODR 2000 Hz, BW 532 Hz
    gyro_bw_2000_230_Hz = 0x01,
    gyro_bw_1000_116_Hz = 0x02,
    gyro_bw_400_47_Hz   = 0x03,
    gyro_bw_200_23_Hz   = 0x04,
    gyro_bw_100_12_Hz   = 0x05,
};

// Soft-reset magic byte (write to GYRO_SOFTRESET 0x14).
inline constexpr uint8_t kSoftResetMagic = 0xB6;

// Gyro chip does NOT have the accel dummy-byte quirk.
inline constexpr uint8_t kSpiDummyBytes = 0;

}  // namespace gyro

inline constexpr uint8_t reg_addr(accel::Register r) noexcept {
    return static_cast<uint8_t>(r);
}
inline constexpr uint8_t reg_addr(gyro::Register r) noexcept {
    return static_cast<uint8_t>(r);
}

}  // namespace jihad::drivers::bmi088
