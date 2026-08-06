// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/imu/bmi270/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/imu/bosch/bmi270/
//                         Bosch_BMI270_registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2022)
// JIHAD adaptation  : namespace folded under jihad::drivers::bmi270;
//                     register table preserved verbatim; Bit0..Bit7
//                     moved into anonymous bits namespace; PX4
//                     enum class FIFO::Header preserved.
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
//
// ─── Architectural note: config-blob load ─────────────────────────────
// BMI270 differs from BMI088 in that it requires a ~8 KB initialization
// blob be loaded into the device's INIT_DATA window during bring-up.
// PX4 ships this blob inline in BMI270.cpp as
// `maximum_fifo_config_file[]`. JIHAD treats the blob as a
// **caller-injected pointer + length** (Bmi270Config::config_blob /
// config_blob_size) so the LOGIC layer is testable on hosts without
// shipping the binary blob in JIHAD's tree. Production firmware passes
// the verbatim PX4 blob; tests pass a 16-byte fixture.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::bmi270 {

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

// WHO_AM_I value programmed into CHIP_ID register.
inline constexpr uint8_t kChipId = 0x24;

// ─────────────────────────────────────────────────────────────────────
// Register map — verbatim from Bosch_BMI270_registers.hpp.
// ─────────────────────────────────────────────────────────────────────
enum class Register : uint8_t {
    CHIP_ID            = 0x00,
    ERR_REG            = 0x02,
    STATUS             = 0x03,

    // Data window — 6-byte burst from ACC_X_LSB returns accel + gyro.
    ACC_X_LSB          = 0x0C,
    GYR_X_LSB          = 0x12,
    SENSORTIME_0       = 0x18,

    EVENT              = 0x1B,
    INTERNAL_STATUS    = 0x21,
    TEMP_LSB           = 0x22,        // datasheet swaps LSB/MSB vs other Bosch parts
    TEMP_MSB           = 0x23,
    FIFO_LENGTH_0      = 0x24,
    FIFO_LENGTH_1      = 0x25,
    FIFO_DATA          = 0x26,

    ACC_CONF           = 0x40,
    ACC_RANGE          = 0x41,
    GYR_CONF           = 0x42,
    GYR_RANGE          = 0x43,

    FIFO_DOWNS         = 0x45,
    FIFO_WTM_0         = 0x46,
    FIFO_WTM_1         = 0x47,
    FIFO_CONFIG_0      = 0x48,
    FIFO_CONFIG_1      = 0x49,

    INT1_IO_CTRL       = 0x53,
    INT_MAP_DATA       = 0x58,
    INIT_CTRL          = 0x59,        // PX4 spelling: CONFIG1 → INIT_CTRL (1 byte)
    INIT_ADDR_0        = 0x5B,        // 4-bit halfwords
    INIT_ADDR_1        = 0x5C,
    INIT_DATA          = 0x5E,        // window the config blob streams through

    PWR_CONF           = 0x7C,
    PWR_CTRL           = 0x7D,
    CMD                = 0x7E,
};

// ACC_CONF (0x40): [7:4]=acc_bwp, [3:0]=acc_odr.
enum ACC_CONF_BIT : uint8_t {
    acc_bwp_Normal = bits::Bit7 | bits::Bit5,        // Filter setting normal
    acc_odr_1600   = bits::Bit3 | bits::Bit2,        // 1600 Hz (PX4 default)
    acc_odr_800    = bits::Bit3 | bits::Bit1,        // 800 Hz
    acc_odr_400    = bits::Bit3 | bits::Bit0,        // 400 Hz
};

// ACC_RANGE (0x41).
enum ACC_RANGE_BIT : uint8_t {
    acc_range_2g   = 0,
    acc_range_4g   = bits::Bit0,
    acc_range_8g   = bits::Bit1,
    acc_range_16g  = bits::Bit1 | bits::Bit0,
};

// GYR_CONF (0x42).
enum GYR_CONF_BIT : uint8_t {
    gyr_odr_1k6 = bits::Bit3 | bits::Bit2,
    gyr_odr_3k2 = bits::Bit3 | bits::Bit2 | bits::Bit0,
    gyr_flt_mode_normal = bits::Bit5,
    gyr_noise_hp = bits::Bit6,
    gyr_flt_hp   = bits::Bit7,
};

// GYR_RANGE (0x43): [2:0] = gyr_range. PX4 selects 2000 dps.
enum GYR_RANGE_BIT : uint8_t {
    gyr_range_2000_dps =  0,
    gyr_range_1000_dps =  bits::Bit0,
    gyr_range_500_dps  =  bits::Bit1,
    gyr_range_250_dps  =  bits::Bit1 | bits::Bit0,
    gyr_range_125_dps  =  bits::Bit2,
};

// PWR_CTRL (0x7D).
enum PWR_CTRL_BIT : uint8_t {
    aux_en   = bits::Bit0,
    gyr_en   = bits::Bit1,
    acc_en   = bits::Bit2,
    temp_en  = bits::Bit3,
};

// PWR_CONF (0x7C). Setting bit0 = adv_pwr_save (advanced power save).
// PX4 disables this during config blob load (0x00) and re-enables
// only when the firmware explicitly opts in.
enum PWR_CONF_BIT : uint8_t {
    adv_pwr_save = bits::Bit0,
    fifo_self_wakeup = bits::Bit1,
    fup_en = bits::Bit2,
};

// INT1_IO_CTRL (0x53) — datasheet §"INT1/INT2 I/O".
enum INT1_IO_CTRL_BIT : uint8_t {
    int1_lvl = bits::Bit1,
    int1_od  = bits::Bit2,
    int1_out = bits::Bit3,
    int1_in  = bits::Bit4,
};

// INT_MAP_DATA (0x58) — map data-ready to INT1.
enum INT_MAP_DATA_BIT : uint8_t {
    int1_drdy  = bits::Bit2,
    int1_fwm   = bits::Bit1,
    int1_ffull = bits::Bit0,
    int2_drdy  = bits::Bit6,
    int2_fwm   = bits::Bit5,
    int2_ffull = bits::Bit4,
};

// CMD (0x7E) opcode set used during init.
enum CMD_OPCODE : uint8_t {
    cmd_softreset = 0xB6,    // datasheet — full chip soft reset
};

// INTERNAL_STATUS (0x21) — bit[0] init_ok set after config blob loaded.
enum INTERNAL_STATUS_BIT : uint8_t {
    init_ok          = bits::Bit0,
    message_init_err = bits::Bit5,
    message_drv_err  = bits::Bit6,
};

}  // namespace jihad::drivers::bmi270
