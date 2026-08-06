// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/pixhawk-6x/pin_map.hpp — Pixhawk 6X (FMUv6X) family pin map.
// @req SR-BRD-002, SR-BRD-013
//
// This file is JIHAD-authored (layer 2.1 per docs/system/PX4_LEVERAGE.md v2).
// Pin numbers are facts about the silicon (LQFP176 STM32H753II as wired on
// the Pixhawk 6X PCB).  PX4 distilled these into board_config.h + spi.cpp;
// JIHAD reads those files as a silicon datasheet and re-encodes the facts
// into this header in JIHAD-style constexpr.  No PX4 source code is copied.
//
// PX4-REF (read-only datasheet):
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/src/board_config.h
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/src/spi.cpp
//   All supported FMU-module sensor-set ids are declared in variants.yaml.
//
// Provenance row: docs/system/PROVENANCE.md §3 row dated 2026-05-10.

#pragma once

#include <cstdint>

namespace jihad::boards::pixhawk_6x {

// ─────────────────────────────────────────────────────────────────────
// GPIO Port + pin descriptor.
//
// STM32H753II exposes ports A..K on the LQFP176 footprint that Pixhawk 6X
// uses; J and K are not bonded out on this package, but we still list
// them in the enum for compile-time symmetry.
// ─────────────────────────────────────────────────────────────────────
enum class Port : uint8_t { A, B, C, D, E, F, G, H, I, J, K };

struct PinDesc {
    Port    port;
    uint8_t pin;        // 0..15
};

// ─────────────────────────────────────────────────────────────────────
// LEDs (PE3/4/5) — push-pull open-drain, ACTIVE LOW (TRACED0..2 muxed
// when the trace connector is enabled; see board_config.h §93..120).
// JIHAD never enables the trace mux, so these stay GPIO-OUT for the
// flight build.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc LED_RED            {Port::E,  3};   // GPIO_nLED_RED
inline constexpr PinDesc LED_GREEN          {Port::E,  4};   // GPIO_nLED_GREEN
inline constexpr PinDesc LED_BLUE           {Port::E,  5};   // GPIO_nLED_BLUE

// nARMED indicator (open-drain output PE6).  Read by external safety
// chain; JIHAD's pyro shield (R2.5) wires this into its arm interlock.
inline constexpr PinDesc ARMED_INDICATOR    {Port::E,  6};   // GPIO_nARMED

// ─────────────────────────────────────────────────────────────────────
// Sensor SPI buses. CS/DRDY nets are shared by the V6X revision tables;
// the silicon part attached to each net is selected only after revision
// detection and WHO_AM_I verification.
//
// SPI1 — ICM20649 / ICM42670P / ICM45686 or IIM42653 by revision.
// SPI2 — ICM42688P / ICM45686 or IIM42653 by revision.
// SPI3 — BMI088 / ICM20649 / ICM45686 or IIM42653 by revision.
// SPI5 — internal FRAM (FM25V02A configuration store).
// SPI6 — external sensor expansion slots (2 devices).
//
// Bus reset GPIOs are listed alongside their bus.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc SPI1_BUS_nRESET    {Port::I, 11};   // bus reset

inline constexpr PinDesc SPI1_ICM20649_CS   {Port::I,  9};   // PX4 stock IMU (DRV_IMU_DEVTYPE_ICM20649)
inline constexpr PinDesc SPI1_ICM20649_DRDY {Port::F,  2};
inline constexpr PinDesc SPI1_SENSOR_CS     {Port::I,  9};
inline constexpr PinDesc SPI1_SENSOR_DRDY   {Port::F,  2};

// SPI2 — ICM-42688P (this is JIHAD's PRIMARY IMU per board.yaml `imu_redundant[0]`)
inline constexpr PinDesc SPI2_BUS_nRESET    {Port::F,  4};
inline constexpr PinDesc SPI2_ICM42688P_CS  {Port::H,  5};   // DRV_IMU_DEVTYPE_ICM42688P
inline constexpr PinDesc SPI2_ICM42688P_DRDY{Port::A, 10};
inline constexpr PinDesc SPI2_SENSOR_CS     {Port::H,  5};
inline constexpr PinDesc SPI2_SENSOR_DRDY   {Port::A, 10};

// SPI3 — BMI088 (gyro + accel are two separate SPI devices on the same
// bus, each with its own CS line).
inline constexpr PinDesc SPI3_BUS_nRESET    {Port::E,  7};
inline constexpr PinDesc SPI3_BMI088_GYRO_CS    {Port::I,  8};
inline constexpr PinDesc SPI3_BMI088_GYRO_DRDY  {Port::I,  7};
inline constexpr PinDesc SPI3_BMI088_ACCEL_CS   {Port::I,  4};
inline constexpr PinDesc SPI3_BMI088_ACCEL_DRDY {Port::I,  6};   // V6X_0 only; V6X_1 omits
inline constexpr PinDesc SPI3_SENSOR_CS          {Port::I,  4};
inline constexpr PinDesc SPI3_SENSOR_DRDY        {Port::I,  7};

// Peripheral alternate-function pins from the pinned PX4 board.h.
inline constexpr PinDesc SPI1_SCK            {Port::A, 5};
inline constexpr PinDesc SPI1_MISO           {Port::G, 9};
inline constexpr PinDesc SPI1_MOSI           {Port::B, 5};
inline constexpr PinDesc SPI2_SCK            {Port::I, 1};
inline constexpr PinDesc SPI2_MISO           {Port::I, 2};
inline constexpr PinDesc SPI2_MOSI           {Port::I, 3};
inline constexpr PinDesc SPI3_SCK            {Port::C, 10};
inline constexpr PinDesc SPI3_MISO           {Port::C, 11};
inline constexpr PinDesc SPI3_MOSI           {Port::B, 2};

// SPI5 — FRAM (32 KB FM25V02A configuration store)
inline constexpr PinDesc SPI5_FRAM_CS       {Port::G,  7};

// SPI6 — external bus, supports 2 chip-selects via expansion connector.
inline constexpr PinDesc SPI6_EXT1_nRESET   {Port::F, 10};
inline constexpr PinDesc SPI6_EXT_DEV0_CS   {Port::I, 10};
inline constexpr PinDesc SPI6_EXT_DEV0_DRDY {Port::D, 11};
inline constexpr PinDesc SPI6_EXT_DEV1_CS   {Port::A, 15};
inline constexpr PinDesc SPI6_EXT_DEV1_DRDY {Port::D, 12};

// ─────────────────────────────────────────────────────────────────────
// I2C buses
// PX4 fmu-v6x i2c.cpp declares I2C1/2/3 external and I2C4 internal.
// Internal barometer + magnetometer therefore live on I2C4; GPS1 compass
// and PM1 use external I2C1, PM2 uses external I2C2.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc I2C2_BMP388_DRDY1  {Port::G,  5};   // GPIO_I2C2_DRDY1_BMP388
inline constexpr PinDesc I2C1_SCL            {Port::B,  8};
inline constexpr PinDesc I2C1_SDA            {Port::B,  9};
inline constexpr PinDesc I2C2_SCL            {Port::F,  1};
inline constexpr PinDesc I2C2_SDA            {Port::F,  0};
inline constexpr PinDesc I2C3_SCL            {Port::A,  8};
inline constexpr PinDesc I2C3_SDA            {Port::H,  8};
inline constexpr PinDesc I2C4_SCL            {Port::F, 14};
inline constexpr PinDesc I2C4_SDA            {Port::F, 15};

// External navigation and telemetry UARTs.
inline constexpr PinDesc GPS1_USART1_TX       {Port::B,  6};
inline constexpr PinDesc GPS1_USART1_RX       {Port::B,  7};
inline constexpr PinDesc TELEM1_UART7_TX       {Port::E,  8};
inline constexpr PinDesc TELEM1_UART7_RX       {Port::F,  6};
inline constexpr PinDesc GPS2_UART8_TX         {Port::E,  1};
inline constexpr PinDesc GPS2_UART8_RX         {Port::E,  0};

// External CAN1 transceiver connection.
inline constexpr PinDesc FDCAN1_TX              {Port::D,  1};
inline constexpr PinDesc FDCAN1_RX              {Port::D,  0};

// Board-family revision detector (PX4 split ADC resistor ladder).
inline constexpr PinDesc HW_VER_REV_DRIVE      {Port::G,  0};
inline constexpr PinDesc HW_VERSION_SENSE      {Port::H,  3};  // ADC3 ch14
inline constexpr PinDesc HW_REVISION_SENSE     {Port::H,  4};  // ADC3 ch15

// ─────────────────────────────────────────────────────────────────────
// PX4IO co-processor link (USART6 @ 1.5 Mbps, half-duplex).
// PX4IO is treated as vendor black-box; JIHAD speaks the IOPacket
// protocol over this link for failsafe PWM out + safety button + RC in.
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc PX4IO_USART6_TX    {Port::C,  6};   // STM32 default AF
inline constexpr PinDesc PX4IO_USART6_RX    {Port::C,  7};

// ─────────────────────────────────────────────────────────────────────
// Power-supply monitor / control GPIOs
// (board_config.h §256..272 — power tree.)
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc nPOWER_IN_A        {Port::G,  1};   // BRICK1 valid
inline constexpr PinDesc nPOWER_IN_B        {Port::G,  2};   // BRICK2 valid
inline constexpr PinDesc nPOWER_IN_C        {Port::G,  3};   // USB valid
inline constexpr PinDesc VDD_5V_PERIPH_nEN  {Port::G,  4};
inline constexpr PinDesc VDD_5V_PERIPH_nOC  {Port::E, 15};
inline constexpr PinDesc VDD_5V_HIPOWER_nEN {Port::G, 10};
inline constexpr PinDesc VDD_5V_HIPOWER_nOC {Port::F, 13};
inline constexpr PinDesc VDD_3V3_SENSORS4_EN{Port::G,  8};
inline constexpr PinDesc VDD_3V3_SD_CARD_EN {Port::C, 13};

// ─────────────────────────────────────────────────────────────────────
// Ethernet (FMUv6X has on-board PHY — used for development bench only;
// flight build leaves it powered-off).
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc ETH_POWER_EN       {Port::G, 15};

// ─────────────────────────────────────────────────────────────────────
// PWM time-base for fin servos: STM32 timers TIM1/3/4/8 fan out to the
// 8 main FMU outputs.  Kept abstract in this header — the PWM driver
// (R2.4.1) consumes the timer enum + channel map.
// ─────────────────────────────────────────────────────────────────────
inline constexpr unsigned PWM_DIRECT_CHANNELS = 9;   // DIRECT_PWM_OUTPUT_CHANNELS
// Exact FMU outputs 1..4 from the pinned PX4 timer_config.cpp table.
// Logical order differs from the timer channel order by board routing.
inline constexpr PinDesc PWM_FMU_CH1            {Port::I,  0}; // TIM5_CH4
inline constexpr PinDesc PWM_FMU_CH2            {Port::H, 12}; // TIM5_CH3
inline constexpr PinDesc PWM_FMU_CH3            {Port::H, 11}; // TIM5_CH2
inline constexpr PinDesc PWM_FMU_CH4            {Port::H, 10}; // TIM5_CH1

// ─────────────────────────────────────────────────────────────────────
// SYNC pin (PE9) — used by JIHAD's R2.6 main scheduler to phase-lock
// IMU sampling with PWM output edges (replaces PX4's `px4_arch_*_sync`).
// ─────────────────────────────────────────────────────────────────────
inline constexpr PinDesc SYNC_PIN           {Port::E,  9};

}  // namespace jihad::boards::pixhawk_6x
