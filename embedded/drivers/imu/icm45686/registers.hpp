// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/imu/icm45686/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/imu/invensense/icm45686/
//                         InvenSense_ICM45686_registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2023)
// JIHAD adaptation  : namespace renamed to jihad::drivers::icm45686,
//                     `Bit0..Bit7` constants moved into `bits` sub-
//                     namespace, JIHAD-specific direct-data register
//                     enum appended (PX4 uses FIFO-only path; the
//                     direct data registers at 0x00..0x0D are
//                     datasheet-documented but not in PX4's
//                     vendored header — JIHAD R2.3.2 uses them for
//                     the register-polling path to match R2.3.1
//                     architectural choice).
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>
#include <cstddef>

namespace jihad::drivers::icm45686 {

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

// SPI transport constants — vendored verbatim from datasheet.
inline constexpr uint32_t kSpiSpeedHzMax = 24'000'000;   // 24 MHz SPI max
inline constexpr uint8_t  kDirRead       = 0x80;          // address | DIR_READ for reads

// WHOAMI value — datasheet DS-000577 §"WHO_AM_I" register.
inline constexpr uint8_t  kExpectedWhoami = 0xE9;

// Temperature conversion — datasheet §"Temperature data".
inline constexpr double kTempSensitivityLsbPerC = 132.48;
inline constexpr double kTempOffsetC            = 25.0;

// ─────────────────────────────────────────────────────────────────────
// Register map — Bank 0 (vendored verbatim from PX4
// InvenSense_ICM45686_registers.hpp).  PX4's enum class is preserved.
// ─────────────────────────────────────────────────────────────────────
namespace Register {

enum class BANK_0 : uint8_t {
    PWR_MGMT0                 = 0x10,
    FIFO_COUNT_0              = 0x12,
    FIFO_COUNT_1              = 0x13,
    FIFO_DATA                 = 0x14,

    INT1_CONFIG0              = 0x16,
    INT1_CONFIG1              = 0x17,
    INT1_CONFIG2              = 0x18,
    INT1_STATUS0              = 0x19,
    ACCEL_CONFIG0             = 0x1B,
    GYRO_CONFIG0              = 0x1C,
    FIFO_CONFIG0              = 0x1D,
    FIFO_CONFIG1_0            = 0x1E,
    FIFO_CONFIG1_1            = 0x1F,
    FIFO_CONFIG2              = 0x20,
    FIFO_CONFIG3              = 0x21,
    FIFO_CONFIG4              = 0x22,
    RTC_CONFIG                = 0x26,
    DMP_EXT_SEN_ODR_CFG       = 0x27,
    EDMP_APEX_EN0             = 0x29,
    EDMP_APEX_EN1             = 0x2A,
    APEX_BUFFER_MGMT          = 0x2B,
    INTF_CONFIG0              = 0x2C,
    INTF_CONFIG1_OVRD         = 0x2D,
    INTF_AUX_CONFIG           = 0x2E,
    IOC_PAD_SCENARIO          = 0x2F,
    IOC_PAD_SCENARIO_AUX_OVRD = 0x30,
    IOC_PAD_SCENARIO_OVRD     = 0x31,
    DRIVE_CONFIG0             = 0x32,
    DRIVE_CONFIG1             = 0x33,
    DRIVE_CONFIG2             = 0x34,
    INT_APEX_CONFIG1          = 0x3A,
    INT_APEX_STATUS0          = 0x3B,
    INT_APEX_STATUS1          = 0x3C,

    INT2_CONFIG0              = 0x56,
    INT2_CONFIG1              = 0x57,
    INT2_CONFIG2              = 0x58,
    INT2_STATUS0              = 0x59,

    WHO_AM_I                  = 0x72,
    REG_MISC2                 = 0x7F,
};

}  // namespace Register

// ───── BANK_0 register bits — vendored verbatim ─────────────────────

// PWR_MGMT0 (0x10).
enum PWR_MGMT0_BIT : uint8_t {
    PWR_GYRO_MODE_LOW_NOISE  = bits::Bit3 | bits::Bit2,   // 11: gyro low-noise
    PWR_ACCEL_MODE_LOW_NOISE = bits::Bit1 | bits::Bit0,   // 11: accel low-noise
};

// INT1_STATUS0 (0x19).
enum INT1_STATUS0_BIT : uint8_t {
    INT1_STATUS_RESET_DONE    = bits::Bit7,
    INT1_STATUS_AUX1_AGC      = bits::Bit6,
    INT1_STATUS_AP_AGC_RDY    = bits::Bit5,
    INT1_STATUS_AP_FSYNC      = bits::Bit4,
    INT1_STATUS_AP_AUX1_DRDY  = bits::Bit3,
    INT1_STATUS_AP_DRDY       = bits::Bit2,   // data-ready
    INT1_STATUS_FIFO_THS      = bits::Bit1,
    INT1_STATUS_FIFO_FULL     = bits::Bit0,
};

// ACCEL_CONFIG0 (0x1B).
enum ACCEL_CONFIG0_BIT : uint8_t {
    ACCEL_FS_32G_SET    = 0,
    ACCEL_FS_32G_CLEAR  = bits::Bit6 | bits::Bit5 | bits::Bit4,
    ACCEL_FS_16G_SET    = bits::Bit4,
    ACCEL_FS_16G_CLEAR  = bits::Bit6 | bits::Bit5,
    ACCEL_FS_8G_SET     = bits::Bit5,
    ACCEL_FS_8G_CLEAR   = bits::Bit6 | bits::Bit4,
    ACCEL_ODR_6400_SET  = bits::Bit0 | bits::Bit1,
    ACCEL_ODR_6400_CLEAR= bits::Bit2,
    ACCEL_ODR_3200_SET  = bits::Bit2,
    ACCEL_ODR_3200_CLEAR= bits::Bit0 | bits::Bit1,
    ACCEL_ODR_1600_SET  = bits::Bit2 | bits::Bit0,
    ACCEL_ODR_1600_CLEAR= bits::Bit1,
    ACCEL_ODR_800_SET   = bits::Bit2 | bits::Bit1,
    ACCEL_ODR_800_CLEAR = bits::Bit0,
};

// GYRO_CONFIG0 (0x1C).
enum GYRO_CONFIG0_BIT : uint8_t {
    GYRO_FS_4000_SET    = 0,
    GYRO_FS_4000_CLEAR  = bits::Bit7 | bits::Bit6 | bits::Bit5 | bits::Bit4,
    GYRO_FS_2000_SET    = bits::Bit4,
    GYRO_FS_2000_CLEAR  = bits::Bit7 | bits::Bit6 | bits::Bit5,
    GYRO_FS_1000_SET    = bits::Bit5,
    GYRO_FS_1000_CLEAR  = bits::Bit7 | bits::Bit6 | bits::Bit4,
    GYRO_ODR_6400_SET   = bits::Bit0 | bits::Bit1,
    GYRO_ODR_6400_CLEAR = bits::Bit2,
    GYRO_ODR_3200_SET   = bits::Bit2,
    GYRO_ODR_3200_CLEAR = bits::Bit0 | bits::Bit1,
    GYRO_ODR_1600_SET   = bits::Bit2 | bits::Bit0,
    GYRO_ODR_1600_CLEAR = bits::Bit1,
    GYRO_ODR_800_SET    = bits::Bit2 | bits::Bit1,
    GYRO_ODR_800_CLEAR  = bits::Bit0,
};

// REG_MISC2 (0x7F).
enum REG_MISC2_BIT : uint8_t {
    REG_MISC2_SOFT_RST = bits::Bit1,   // 1 → triggers soft reset
};

// ─────────────────────────────────────────────────────────────────────
// JIHAD-specific addendum — direct data registers (datasheet DS-000577
// §"User Register Map", addresses 0x00..0x0D). PX4's vendored header
// does not include these because the upstream driver uses the FIFO
// path exclusively. JIHAD R2.3.2 uses register polling (same choice
// as R2.3.1 / ICM-42688P) so the addresses live here, tagged as a
// JIHAD addition — not part of the vendored verbatim PX4 content.
//
// Layout: each axis is a 16-bit signed value packed as (high, low)
// in big-endian order on the wire (high byte at the lower address).
// ─────────────────────────────────────────────────────────────────────
enum class DataRegister : uint8_t {
    ACCEL_DATA_X1 = 0x00,   // high byte
    ACCEL_DATA_X0 = 0x01,   // low byte
    ACCEL_DATA_Y1 = 0x02,
    ACCEL_DATA_Y0 = 0x03,
    ACCEL_DATA_Z1 = 0x04,
    ACCEL_DATA_Z0 = 0x05,
    GYRO_DATA_X1  = 0x06,
    GYRO_DATA_X0  = 0x07,
    GYRO_DATA_Y1  = 0x08,
    GYRO_DATA_Y0  = 0x09,
    GYRO_DATA_Z1  = 0x0A,
    GYRO_DATA_Z0  = 0x0B,
    TEMP_DATA1    = 0x0C,   // high byte (16-bit signed temp)
    TEMP_DATA0    = 0x0D,
};

inline constexpr uint8_t  kDataWindowStart = 0x00;
inline constexpr std::size_t kDataWindowBytes = 14;   // accel(6) + gyro(6) + temp(2)

inline constexpr uint8_t reg_addr(Register::BANK_0 r) noexcept {
    return static_cast<uint8_t>(r);
}
inline constexpr uint8_t reg_addr(DataRegister r) noexcept {
    return static_cast<uint8_t>(r);
}

}  // namespace jihad::drivers::icm45686
