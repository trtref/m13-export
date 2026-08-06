// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/pin_map.hpp — Pin map for Badr3 H753 rev 1.1.
// @req SR-BRD-002, SR-BRD-013
//
// JIHAD-authored. Pin numbers are silicon facts about the STM32H753II as
// wired on the custom Badr3 PCB. They are transcribed (read-only) from the
// operator's STM32CubeIDE project pin labels:
//   ../../../../753RS/753RS/OC753RS-Badr3All_v1.1/OC753RS-Badr3All_v1.1.ioc
//       ← GPIO_Label + Signal for every bonded pin (full transcription)
//   ../../../../753RS/753RS/OC753RS-Badr3All_v1.1/Core/Src/FM25V05.cpp
//   ../../../../753RS/753RS/OC753RS-Badr3All_v1.1/Core/Src/BMP388.cpp
//   ../../../../753RS/753RS/OC753RS-Badr3All_v1.1/Core/Src/config.cpp
// No source code is copied — only the pin/address facts.
//
// Same enum/struct shape as pixhawk-6x / micoair-h743 for cross-board
// portability.

#pragma once

#include <cstdint>

namespace jihad::boards::badr3_h753 {

// ─────────────────────────────────────────────────────────────────────
// GPIO Port + pin descriptor. STM32H753II (LQFP/UFBGA-176) bonds out
// ports A..K, so all are valid on this package.
// ─────────────────────────────────────────────────────────────────────
enum class Port : std::uint8_t { A, B, C, D, E, F, G, H, I, J, K };

struct PinDesc {
    Port         port;
    std::uint8_t pin;        // 0..15
};

// ═════════════════════════════════════════════════════════════════════
// SPI buses (5×). SCK/MISO/MOSI are peripheral alternate functions; the
// chip-select lines are software-driven GPIO outputs (labels SPn_CSm).
// ═════════════════════════════════════════════════════════════════════

// SPI1 — sensor bus.  CS1 = PI9 (SP1_CS1).
inline constexpr PinDesc SPI1_SCK            {Port::A,  5};   // SPI1_SCK
inline constexpr PinDesc SPI1_MISO           {Port::G,  9};   // SPI1_MISO
inline constexpr PinDesc SPI1_MOSI           {Port::B,  5};   // SPI1_MOSI
inline constexpr PinDesc SPI1_SENSOR_CS1     {Port::I,  9};   // SP1_CS1

// SPI2 — sensor bus.  CS1 = PH5, data-ready DRDY2 = PA10.
inline constexpr PinDesc SPI2_SCK            {Port::I,  1};   // SPI2_SCK
inline constexpr PinDesc SPI2_MISO           {Port::I,  2};   // SPI2_MISO
inline constexpr PinDesc SPI2_MOSI           {Port::I,  3};   // SPI2_MOSI
inline constexpr PinDesc SPI2_SENSOR_CS1     {Port::H,  5};   // SP2_CS1
inline constexpr PinDesc SPI2_SENSOR_DRDY2   {Port::A, 10};   // SP2_DRDY2 (GPIO_Input)

// SPI3 — sensor bus.  Two chip-selects: CS1 = PI4, CS2 = PI8.
inline constexpr PinDesc SPI3_SCK            {Port::C, 10};   // SPI3_SCK
inline constexpr PinDesc SPI3_MISO           {Port::C, 11};   // SPI3_MISO
inline constexpr PinDesc SPI3_MOSI           {Port::B,  2};   // SPI3_MOSI
inline constexpr PinDesc SPI3_SENSOR_CS1     {Port::I,  4};   // SP3_CS1
inline constexpr PinDesc SPI3_SENSOR_CS2     {Port::I,  8};   // SP3_CS2

// SPI4 — sensor bus.  CS1 = PH15.
inline constexpr PinDesc SPI4_SCK            {Port::E, 12};   // SPI4_SCK
inline constexpr PinDesc SPI4_MISO           {Port::E, 13};   // SPI4_MISO
inline constexpr PinDesc SPI4_MOSI           {Port::E, 14};   // SPI4_MOSI
inline constexpr PinDesc SPI4_SENSOR_CS1     {Port::H, 15};   // SP4_CS1

// SPI5 — FRAM bus (FM25V05).  CS = PG7 (label FRAM_CS), used by
// Core/Src/FM25V05.cpp (hspi5) as a CRC-checked key-value config store.
inline constexpr PinDesc SPI5_SCK            {Port::F,  7};   // SPI5_SCK
inline constexpr PinDesc SPI5_MISO           {Port::H,  7};   // SPI5_MISO
inline constexpr PinDesc SPI5_MOSI           {Port::F, 11};   // SPI5_MOSI
inline constexpr PinDesc SPI5_FRAM_CS        {Port::G,  7};   // FRAM_CS

// NOTE on the SPI sensor chip-selects: SP1_CS1 / SP2_CS1 / SP3_CS1 /
// SP3_CS2 / SP4_CS1 + SP2_DRDY2 are almost certainly IMUs (the board also
// carries 4 sensor power-enable lines, sensor1..4_en below), but the exact
// part numbers are NOT yet confirmed from the schematic, so board.yaml
// declares no imu_* sensor entry (Rule #2 / Rule #36). The pins themselves
// are facts and are recorded here for the bring-up session.

// ═════════════════════════════════════════════════════════════════════
// I²C buses (2×).
//   I²C1 (PB8/PB9)  → INA228 power monitor @ 0x40 (A0=A1=GND; HIL pending)
//   I²C2 (PF1/PF0)  → BMP388 baro @ 0x76 (BMP388.cpp; chip-id 0x50)
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc I2C1_SCL            {Port::B,  8};   // I2C1_SCL
inline constexpr PinDesc I2C1_SDA            {Port::B,  9};   // I2C1_SDA
inline constexpr PinDesc I2C2_SCL            {Port::F,  1};   // I2C2_SCL
inline constexpr PinDesc I2C2_SDA            {Port::F,  0};   // I2C2_SDA

inline constexpr std::uint8_t I2C2_BMP388_ADDR = 0x76;   // 7-bit baro address
inline constexpr std::uint8_t I2C1_INA228_ADDR = 0x40;   // A0=A1=GND (native firmware authority)

// ═════════════════════════════════════════════════════════════════════
// FDCAN buses (2×). FDCAN1 + FDCAN2 — actuator-latch / inter-board CAN.
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc FDCAN1_RX           {Port::D,  0};   // FDCAN1_RX
inline constexpr PinDesc FDCAN1_TX           {Port::D,  1};   // FDCAN1_TX
inline constexpr PinDesc FDCAN2_RX           {Port::B, 12};   // FDCAN2_RX
inline constexpr PinDesc FDCAN2_TX           {Port::B, 13};   // FDCAN2_TX

// ═════════════════════════════════════════════════════════════════════
// USART / UART (8×). Pinout transcribed from the .ioc. Only USART1 has a
// confirmed role (the 4 rudder/fin servo links + feedback, Core/Src/
// FB_ACT.cpp). The remaining ports are routed through UartRingbuffer_multi
// (GPS / seeker / telemetry / div-box); their per-function mapping is NOT
// yet confirmed, so no role is claimed here beyond the raw pinout.
// ═════════════════════════════════════════════════════════════════════
// USART1 — rudder/actuator feedback link (FB_ACT.cpp).
inline constexpr PinDesc USART1_TX           {Port::B,  6};   // USART1_TX
inline constexpr PinDesc USART1_RX           {Port::B,  7};   // USART1_RX
// USART2 — with hardware flow control (RTS/CTS).
inline constexpr PinDesc USART2_TX           {Port::D,  5};   // USART2_TX
inline constexpr PinDesc USART2_RX           {Port::A,  3};   // USART2_RX
inline constexpr PinDesc USART2_RTS          {Port::D,  4};   // USART2_RTS
inline constexpr PinDesc USART2_CTS          {Port::D,  3};   // USART2_CTS
// USART3.
inline constexpr PinDesc USART3_TX           {Port::D,  8};   // USART3_TX
inline constexpr PinDesc USART3_RX           {Port::D,  9};   // USART3_RX
// UART4.
inline constexpr PinDesc UART4_TX            {Port::H, 13};   // UART4_TX
inline constexpr PinDesc UART4_RX            {Port::H, 14};   // UART4_RX
// UART5 — with hardware flow control (RTS/CTS).
inline constexpr PinDesc UART5_TX            {Port::C, 12};   // UART5_TX
inline constexpr PinDesc UART5_RX            {Port::D,  2};   // UART5_RX
inline constexpr PinDesc UART5_RTS           {Port::C,  8};   // UART5_RTS
inline constexpr PinDesc UART5_CTS           {Port::C,  9};   // UART5_CTS
// USART6.
inline constexpr PinDesc USART6_TX           {Port::C,  6};   // USART6_TX
inline constexpr PinDesc USART6_RX           {Port::C,  7};   // USART6_RX
// UART7 — with hardware flow control (RTS/CTS).
inline constexpr PinDesc UART7_TX            {Port::E,  8};   // UART7_TX
inline constexpr PinDesc UART7_RX            {Port::F,  6};   // UART7_RX
inline constexpr PinDesc UART7_RTS           {Port::F,  8};   // UART7_RTS
inline constexpr PinDesc UART7_CTS           {Port::E, 10};   // UART7_CTS
// UART8.
inline constexpr PinDesc UART8_TX            {Port::E,  1};   // UART8_TX
inline constexpr PinDesc UART8_RX            {Port::E,  0};   // UART8_RX

// ═════════════════════════════════════════════════════════════════════
// USB OTG FS — device/debug port (PA9 VBUS sense, PA11 DM, PA12 DP).
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc USB_OTG_FS_VBUS     {Port::A,  9};   // USB_OTG_FS_VBUS
inline constexpr PinDesc USB_OTG_FS_DM       {Port::A, 11};   // USB_OTG_FS_DM
inline constexpr PinDesc USB_OTG_FS_DP       {Port::A, 12};   // USB_OTG_FS_DP

// ═════════════════════════════════════════════════════════════════════
// Ethernet — LAN8742 PHY (Drivers/BSP/Components/lan8742). Only TX_EN and
// TXD1 carry explicit .ioc labels in this revision; the remaining RMII
// signals (REF_CLK / CRS_DV / RXD0 / RXD1 / TXD0 / MDC / MDIO) are NOT
// labeled here, so the Ethernet pinout is PARTIAL until the schematic
// confirms the full RMII map. Eth_PWR_EN gates the PHY supply.
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc ETH_TX_EN           {Port::B, 11};   // ETH_TX_EN
inline constexpr PinDesc ETH_TXD1            {Port::G, 12};   // ETH_TXD1
inline constexpr PinDesc ETH_PWR_EN          {Port::G, 15};   // Eth_PWR_EN (PHY supply enable)

// ═════════════════════════════════════════════════════════════════════
// Status LEDs (active level per board schematic — TBD).
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc LED_RED             {Port::E,  3};   // LED_RED
inline constexpr PinDesc LED_GREEN           {Port::E,  4};   // LED_GREEN
inline constexpr PinDesc LED_BLUE            {Port::E,  5};   // LED_BLUE

// ═════════════════════════════════════════════════════════════════════
// Sensor power-enable GPIOs (4×). Each gates the supply to one sensor
// slot, corroborating the 4-5 SPI sensor chip-selects above.
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc SENSOR1_EN          {Port::I, 11};   // sensor1_en
inline constexpr PinDesc SENSOR2_EN          {Port::F,  4};   // sensor2_en
inline constexpr PinDesc SENSOR3_EN          {Port::E,  7};   // sensor3_en
inline constexpr PinDesc SENSOR4_EN          {Port::G,  8};   // sensor4_en

// ═════════════════════════════════════════════════════════════════════
// Power-rail enable GPIOs. nVDD_5V_HIPOWER_EN + nVDD_5V_PERIPH_7 gate the
// 5 V rails (active level per schematic — the leading 'n' suggests
// active-low, TBD). The INA228 on I²C1 monitors the main rail.
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc VDD_5V_HIPOWER_EN   {Port::G, 10};   // nVDD_5V_HIPOWER_EN
inline constexpr PinDesc VDD_5V_PERIPH_EN    {Port::G,  4};   // nVDD_5V_PERIPH_7

// ═════════════════════════════════════════════════════════════════════
// Timer-strobe GPIOs — outputs labeled after timers (sync / strobe pulses
// driven from the TIM4/5/12 time-bases, not PWM-to-pin alternate funcs).
// ═════════════════════════════════════════════════════════════════════
inline constexpr PinDesc TIM6_STROBE_H1      {Port::D, 14};   // TIM6_S_H1
inline constexpr PinDesc TIM7_STROBE_H       {Port::H,  6};   // TIM7_S_H
inline constexpr PinDesc TIM_CH2_STROBE      {Port::H,  9};   // tim_ch2

// Unlabeled general-purpose output (role TBD from schematic).
inline constexpr PinDesc GPIO_OUT_PC13       {Port::C, 13};   // GPIO_Output (label TBD)

}  // namespace jihad::boards::badr3_h753
