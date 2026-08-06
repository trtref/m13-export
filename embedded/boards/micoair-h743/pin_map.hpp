// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/pin_map.hpp — Pin map for MicoAir H743 rev A.
// @req SR-BRD-002, SR-BRD-013, SR-BRD-MICOAIR-H743-001
//
// This file is JIHAD-authored (layer 2.1 per docs/system/PX4_LEVERAGE.md v2).
// Pin numbers are facts about the silicon (LQFP100 STM32H743VIT6 as wired
// on the MicoAir H743 PCB). PX4 distilled these into board_config.h +
// spi.cpp + i2c.cpp; JIHAD reads those files as a silicon datasheet and
// re-encodes the facts into this header in JIHAD-style constexpr.
// No PX4 source code is copied.
//
// PX4-REF (read-only datasheet):
//   <px4-vendor>/PX4-Autopilot/boards/micoair/h743/src/board_config.h
//   <px4-vendor>/PX4-Autopilot/boards/micoair/h743/src/spi.cpp
//   <px4-vendor>/PX4-Autopilot/boards/micoair/h743/src/i2c.cpp
//
// Provenance row: docs/system/PROVENANCE.md §3 row dated 2026-05-17.

#pragma once

#include <cstdint>

namespace jihad::boards::micoair_h743 {

// ─────────────────────────────────────────────────────────────────────
// GPIO Port + pin descriptor.
// Same enum/struct shape as pixhawk-6x for cross-board portability.
// STM32H743VIT6 (LQFP100) bonds out ports A..E + partial F/G/H. Ports
// I/J/K do NOT exist on this package; we still list them in the enum
// for compile-time symmetry with the H753 LQFP176 used by pixhawk-6x.
// ─────────────────────────────────────────────────────────────────────
enum class Port : uint8_t { A, B, C, D, E, F, G, H, I, J, K };

struct PinDesc {
  Port port;
  uint8_t pin; // 0..15
};

// ─────────────────────────────────────────────────────────────────────
// LEDs (PE4/5/6) — push-open-drain, ACTIVE LOW.
// (board_config.h: GPIO_nLED_RED=PE5, GPIO_nLED_GREEN=PE6, GPIO_nLED_BLUE=PE4)
// Note the order vs pixhawk-6x: red/green/blue map to different pins.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc LED_RED{Port::E, 5};   // GPIO_nLED_RED
inline constexpr PinDesc LED_GREEN{Port::E, 6}; // GPIO_nLED_GREEN
inline constexpr PinDesc LED_BLUE{Port::E, 4};  // GPIO_nLED_BLUE

// ─────────────────────────────────────────────────────────────────────
// Sensor SPI bus — only SPI2 is used on MicoAir H743 (vs pixhawk-6x's
// SPI1/2/3/5/6). All three IMU dies share one bus, distinguished by CS.
//
// SPI2 — the sole sensor bus on this board:
//   - BMI088 gyro    CS = PD5  (rotation R6)
//   - BMI088 accel   CS = PD4  (rotation R6)
//   - BMI270         CS = PA15 (rotation R0)
//
// Per-CS rotations are passed to the driver at init time so the same
// PX4 vendored driver code (R2.3.3 BMI088, R2.3.X-bmi270 BMI270) works
// without modification — the rotation is a runtime parameter, not a
// compile-time fixture.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc SPI2_BMI088_GYRO_CS{Port::D, 5};
inline constexpr PinDesc SPI2_BMI088_ACCEL_CS{Port::D, 4};
inline constexpr PinDesc SPI2_BMI270_CS{Port::A, 15};
inline constexpr PinDesc SPI2_SCK{Port::D, 3};
inline constexpr PinDesc SPI2_MISO{Port::C, 2};
inline constexpr PinDesc SPI2_MOSI{Port::C, 3};

// DRDY pins are not exposed on this board for sensor SPI — the driver
// must poll the status register instead of using EXTI. This is recorded
// in board.yaml `sensors.imu_*.drdy: polled`.

// ─────────────────────────────────────────────────────────────────────
// I²C bus — DPS310 baro + IST8310 mag share I²C2 (internal bus).
// External pitot and connector-installed power monitors live on I²C1.
//
// PX4 ref (i2c.cpp):
//   initI2CBusExternal(1)   ← I²C1 = ext (pitot, mag-external if any)
//   initI2CBusInternal(2)   ← I²C2 = internal (DPS310 + IST8310)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint8_t I2C2_DPS310_ADDR =
    0x76; // a=118 in default.px4board (`-a 118`)
inline constexpr uint8_t I2C2_IST8310_ADDR = 0x0E; // standard IST8310 address
inline constexpr PinDesc I2C1_SCL{Port::B, 6};
inline constexpr PinDesc I2C1_SDA{Port::B, 7};
inline constexpr PinDesc I2C2_SCL{Port::B, 10};
inline constexpr PinDesc I2C2_SDA{Port::B, 11};

// External serial connectors. PX4's device aliases are GPS1=/dev/ttyS2
// (USART3) and TELEM1=/dev/ttyS0 (USART1).
inline constexpr PinDesc GPS1_USART3_TX{Port::D, 8};
inline constexpr PinDesc GPS1_USART3_RX{Port::D, 9};
inline constexpr PinDesc TELEM1_USART1_TX{Port::A, 9};
inline constexpr PinDesc TELEM1_USART1_RX{Port::A, 10};

// ─────────────────────────────────────────────────────────────────────
// CAN bus — only CAN1 (FDCAN1) on MicoAir H743. The authored runtime
// configuration must give this single controller exactly one owner.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc FDCAN1_RX{Port::B, 8};
inline constexpr PinDesc FDCAN1_TX{Port::B, 9};

// ─────────────────────────────────────────────────────────────────────
// PWM time-base — 10 outputs (vs pixhawk-6x's 16). Each output is fed
// by one of the H743's TIM1/TIM3/TIM4/TIM8 channels. Per-channel timer
// assignment lives in `timer_config.cpp` of the upstream PX4 board and
// is not exposed at the JIHAD level — the PWM/DShot driver (R2.4.2)
// configures the timer set based on `PWM_DIRECT_CHANNELS` count.
// ─────────────────────────────────────────────────────────────────────
inline constexpr std::uint8_t PWM_DIRECT_CHANNELS = 10U;
inline constexpr PinDesc PWM_CH1{Port::E, 14}; // TIM1_CH4
inline constexpr PinDesc PWM_CH2{Port::E, 13}; // TIM1_CH3
inline constexpr PinDesc PWM_CH3{Port::E, 11}; // TIM1_CH2
inline constexpr PinDesc PWM_CH4{Port::E, 9};  // TIM1_CH1

// ─────────────────────────────────────────────────────────────────────
// Power-supply / control GPIOs — MicoAir H743 has a much simpler power
// tree than Pixhawk 6X (single power input, no dual-redundant rails).
// Battery V/I sense via ADC channels:
//   PC0 = ADC1_INP10 = battery voltage
//   PC1 = ADC1_INP11 = battery current
// (board_config.h §75..81)
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc ADC_BATT_V{Port::C, 0};
inline constexpr PinDesc ADC_BATT_I{Port::C, 1};

// USB OTG_FS VBUS sense — used by the bootloader to detect USB plug-in.
inline constexpr PinDesc USB_OTGFS_VBUS{Port::A, 8};

} // namespace jihad::boards::micoair_h743
