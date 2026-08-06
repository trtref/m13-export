// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// mPilot H753 RC06 pin authority.
// @req SR-BRD-002 SR-BRD-013 SR-BRD-MPILOT-H753-001
//
// Facts are transcribed from HW_LIVE_STATUS.md and CUBE_PINOUT_RC06.md in
// the operator-owned goz tree. Bench observations override nominal FMUv6X
// seat names. In particular: LINS is SPI3 (not SPI6), BMM150 is I2C4
// (not SPI4), and the EEPROM is I2C3 address 0x51.

#pragma once

#include <cstdint>

namespace jihad::boards::mpilot_h753 {

enum class Port : std::uint8_t { A, B, C, D, E, F, G, H, I, J, K };

struct PinDesc {
  Port port;
  std::uint8_t pin;
};

// Status indicators.
inline constexpr PinDesc LED_RED{Port::E, 3};
inline constexpr PinDesc LED_GREEN{Port::E, 4};
inline constexpr PinDesc LED_BLUE{Port::E, 5};

// RC06 active-high 3.3 V sensor regulator enables. These are board power
// controls, not optional device pins; every sensor bus is electrically dead
// until they are asserted.
inline constexpr PinDesc VDD_3V3_SENSORS1_EN{Port::I, 11};
inline constexpr PinDesc VDD_3V3_SENSORS2_EN{Port::F, 4};
inline constexpr PinDesc VDD_3V3_SENSORS3_EN{Port::E, 7};
inline constexpr PinDesc VDD_3V3_SENSORS4_EN{Port::G, 8};

// SPI1 — ICM-45686, bench WHOAMI 0xE9.
inline constexpr PinDesc SPI1_SCK{Port::A, 5};
inline constexpr PinDesc SPI1_MISO{Port::G, 9};
inline constexpr PinDesc SPI1_MOSI{Port::B, 5};
inline constexpr PinDesc SPI1_ICM45686_CS{Port::I, 9};
inline constexpr PinDesc SPI1_ICM45686_DRDY{Port::F, 2};

// SPI2 — IIM-42652, bench WHOAMI 0x6F.
inline constexpr PinDesc SPI2_SCK{Port::I, 1};
inline constexpr PinDesc SPI2_MISO{Port::I, 2};
inline constexpr PinDesc SPI2_MOSI{Port::I, 3};
inline constexpr PinDesc SPI2_IIM42652_CS{Port::H, 5};
inline constexpr PinDesc SPI2_IIM42652_INT{Port::A, 10};

// SPI3 — LINS688BF, bench PROD_ID 0x4056.
inline constexpr PinDesc SPI3_SCK{Port::C, 10};
inline constexpr PinDesc SPI3_MISO{Port::C, 11};
inline constexpr PinDesc SPI3_MOSI{Port::B, 2};
inline constexpr PinDesc SPI3_LINS_CS{Port::I, 4};
// The RC06 carries a second select on the same LINS seat. It is not authored
// as a second device, but it must be driven inactive so it cannot contend for
// MISO while CS1 is being probed.
inline constexpr PinDesc SPI3_LINS_CS2{Port::I, 8};
inline constexpr PinDesc SPI3_LINS_DRDY{Port::I, 7};
inline constexpr std::uint32_t LINS_SPI_HZ = 1'000'000U;

// SPI5 — FM25V05 FRAM.
inline constexpr PinDesc SPI5_SCK{Port::F, 7};
inline constexpr PinDesc SPI5_MISO{Port::H, 7};
inline constexpr PinDesc SPI5_MOSI{Port::F, 11};
inline constexpr PinDesc SPI5_FRAM_CS{Port::G, 7};

// I2C buses and measured 7-bit addresses.
inline constexpr PinDesc I2C1_SCL{Port::B, 8};
inline constexpr PinDesc I2C1_SDA{Port::B, 9};
inline constexpr std::uint8_t I2C1_INA228_PM1_ADDR = 0x41U;
// RC06 R118/R119 are both 0.5 mOhm.  A 327.68 A measurement full scale gives
// CURRENT_LSB=625 uA and SHUNT_CAL=4096, preserving the INA228 ADCRANGE=0
// shunt-voltage span instead of inheriting the generic 2 mOhm/30 A defaults.
inline constexpr double INA228_PM1_SHUNT_OHMS = 0.0005;
inline constexpr double INA228_PM1_MEASUREMENT_FULL_SCALE_A = 327.68;

inline constexpr PinDesc I2C2_SCL{Port::F, 1};
inline constexpr PinDesc I2C2_SDA{Port::F, 0};
inline constexpr std::uint8_t I2C2_BMP388_ADDR = 0x76U;
inline constexpr std::uint8_t I2C2_INA228_PM2_ADDR = 0x41U;
inline constexpr double INA228_PM2_SHUNT_OHMS = 0.0005;
inline constexpr double INA228_PM2_MEASUREMENT_FULL_SCALE_A = 327.68;

inline constexpr PinDesc I2C3_SCL{Port::A, 8};
inline constexpr PinDesc I2C3_SDA{Port::H, 8};
inline constexpr std::uint8_t I2C3_EEPROM_24LC64_ADDR = 0x51U;

inline constexpr PinDesc I2C4_SCL{Port::F, 14};
inline constexpr PinDesc I2C4_SDA{Port::F, 15};
inline constexpr std::uint8_t I2C4_BMM150_ADDR = 0x10U;
// BMM150 samples CSB during interface selection. RC06 routes that signal to
// PH15 even though runtime data uses I2C4; keeping it high is required to
// select I2C and mirrors the physically working donor initialization.
inline constexpr PinDesc BMM150_I2C_MODE_CSB{Port::H, 15};
inline constexpr std::uint8_t I2C4_SECURE_ELEMENT_ADDR = 0x48U;

// GPS / CAN.
inline constexpr PinDesc UART5_GPS_RX{Port::D, 2};
inline constexpr PinDesc UART5_GPS_TX{Port::C, 12};
// P6/GPS2 direct 3.3 V TTL route. UART8 is configured only when an authored
// external installation owns this connector; it is not an always-on onboard
// sensor bus.
inline constexpr PinDesc UART8_GPS2_RX{Port::E, 0};
inline constexpr PinDesc UART8_GPS2_TX{Port::E, 1};
inline constexpr PinDesc FDCAN1_RX{Port::D, 0};
inline constexpr PinDesc FDCAN1_TX{Port::D, 1};
inline constexpr PinDesc FDCAN2_RX{Port::B, 12};
inline constexpr PinDesc FDCAN2_TX{Port::B, 13};

// AC160 command and observed feedback ports. USART2 is intentionally absent:
// the pin exists but HW_LIVE_STATUS records that the fourth feedback harness
// is not connected.
inline constexpr PinDesc UART4_SERVO_TX{Port::H, 13};
inline constexpr PinDesc UART4_SERVO_RX{Port::H, 14};
inline constexpr PinDesc USART3_SERVO_TX{Port::D, 8};
inline constexpr PinDesc USART3_SERVO_RX{Port::D, 9};
inline constexpr PinDesc UART7_SERVO_TX{Port::E, 8};
inline constexpr PinDesc UART7_SERVO_RX{Port::F, 6};

// FMU-to-STM32F103 I/O coprocessor link. The F103 owns IO_CH1..6, which
// reach the six signal positions on P9 through R74/R76/R78/R80/R83/R84.
inline constexpr PinDesc USART6_PX4IO_TX{Port::C, 6};
inline constexpr PinDesc USART6_PX4IO_RX{Port::C, 7};

// SDMMC2 — bench write/read verified.
inline constexpr PinDesc SDMMC2_CK{Port::D, 6};
inline constexpr PinDesc SDMMC2_CMD{Port::D, 7};
inline constexpr PinDesc SDMMC2_D0{Port::B, 14};
inline constexpr PinDesc SDMMC2_D1{Port::B, 15};
inline constexpr PinDesc SDMMC2_D2{Port::G, 11};
inline constexpr PinDesc SDMMC2_D3{Port::B, 4};

// RMII Ethernet — the corrected TXD1 pin is PG12, never PB13.
inline constexpr PinDesc ETH_REF_CLK{Port::A, 1};
inline constexpr PinDesc ETH_MDIO{Port::A, 2};
inline constexpr PinDesc ETH_CRS_DV{Port::A, 7};
inline constexpr PinDesc ETH_MDC{Port::C, 1};
inline constexpr PinDesc ETH_RXD0{Port::C, 4};
inline constexpr PinDesc ETH_RXD1{Port::C, 5};
inline constexpr PinDesc ETH_TX_EN{Port::B, 11};
inline constexpr PinDesc ETH_TXD0{Port::G, 13};
inline constexpr PinDesc ETH_TXD1{Port::G, 12};
inline constexpr PinDesc ETH_POWER_EN{Port::G, 15};

// Voltage and source-valid monitoring.
inline constexpr PinDesc VMON_3V3_1{Port::A, 0};
inline constexpr PinDesc VMON_3V3_2{Port::A, 4};
inline constexpr PinDesc VMON_3V3_3{Port::B, 0};
inline constexpr PinDesc VMON_3V3_4{Port::F, 12};
inline constexpr PinDesc VMON_5V{Port::B, 1};
inline constexpr PinDesc POWER_IN_A_N{Port::G, 1};
inline constexpr PinDesc POWER_IN_B_N{Port::G, 2};
inline constexpr PinDesc POWER_IN_C_N{Port::G, 3};

inline constexpr std::uint32_t SENSOR_RATE_HZ = 2'000U;
inline constexpr std::uint32_t GNC_RATE_HZ = 100U;

} // namespace jihad::boards::mpilot_h753
