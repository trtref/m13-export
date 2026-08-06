// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/baro/icp201xx/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/barometer/invensense/icp201xx/
//                         Inven_Sense_ICP201XX_registers.hpp
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2022)
// JIHAD adaptation  : namespace renamed to jihad::drivers::icp201xx,
//                     Arabic-source references stripped, header made
//                     standalone (no PX4 platform headers).
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork)
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::icp201xx {

// I²C transport constants — vendored verbatim from datasheet.
inline constexpr uint32_t kI2cMaxHz          = 400'000;   // ICP-201xx supports 100 kHz / 400 kHz
inline constexpr uint32_t kI2cTypicalHz      = 100'000;   // PX4 default; conservative for long bus runs
inline constexpr uint8_t  kI2cAddressDefault = 0x63;
inline constexpr uint8_t  kExpectedDeviceId  = 0x63;

// Acceptable VERSION register values (per datasheet Rev 1.4):
// * 0x00 → A1 silicon (requires OTP boot-up sequence)
// * 0xB2 → B2 silicon (OTP boot-up not required)
inline constexpr uint8_t kVersionA1 = 0x00;
inline constexpr uint8_t kVersionB2 = 0xB2;

// Register map (0xC0..0xFA range) — PX4 ICP201XX Register enum kept as-is.
enum class Register : uint8_t {
    EMPTY                 = 0x00,
    TRIM1_MSB             = 0x05,
    TRIM2_LSB             = 0x06,
    TRIM2_MSB             = 0x07,
    DEVICE_ID             = 0x0C,
    OTP_MTP_OTP_CFG1      = 0xAC,
    OTP_MTP_MR_LSB        = 0xAD,
    OTP_MTP_MR_MSB        = 0xAE,
    OTP_MTP_MRA_LSB       = 0xAF,
    OTP_MTP_MRA_MSB       = 0xB0,
    OTP_MTP_MRB_LSB       = 0xB1,
    OTP_MTP_MRB_MSB       = 0xB2,
    OTP_MTP_OTP_ADDR      = 0xB5,
    OTP_MTP_OTP_CMD       = 0xB6,
    OTP_MTP_RD_DATA       = 0xB8,
    OTP_MTP_OTP_STATUS    = 0xB9,
    OTP_DEBUG2            = 0xBC,
    MASTER_LOCK           = 0xBE,
    OTP_MTP_OTP_STATUS2   = 0xBF,
    MODE_SELECT           = 0xC0,
    INTERRUPT_STATUS      = 0xC1,
    INTERRUPT_MASK        = 0xC2,
    FIFO_CONFIG           = 0xC3,
    FIFO_FILL             = 0xC4,
    SPI_MODE              = 0xC5,
    PRESS_ABS_LSB         = 0xC7,
    PRESS_ABS_MSB         = 0xC8,
    PRESS_DELTA_LSB       = 0xC9,
    PRESS_DELTA_MSB       = 0xCA,
    DEVICE_STATUS         = 0xCD,
    I3C_INFO              = 0xCE,
    VERSION               = 0xD3,
    FIFO_BASE             = 0xFA,
};

inline constexpr uint8_t reg_addr(Register r) noexcept {
    return static_cast<uint8_t>(r);
}

}  // namespace jihad::drivers::icp201xx
