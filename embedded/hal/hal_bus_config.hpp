/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_bus_config.hpp — Per-platform pin / bus / baud assignments.
// @req SR-HAL-001
// @req SR-HAL-004
//
// This header collects all *configurable* hardware identifiers in one place
// so that platform-specific code does not have to hard-code TTY paths,
// SPI device nodes, USB VID/PIDs, or CAN bitrates.
//
// Sources:
//   - H/Hardware_and_Protocols.html (oc_p reference architecture)
//   - H/oc_p/stm32f405rgt6/Core/Inc/main.h (STM32F405 pin map)
//   - H/oc_p/app/src/main/cpp/oc/can_host.cpp (USB-CAN bridge VIDs;
//     legacy host-port filename preserved for provenance — JIHAD targets
//     Linux/Jetson/RPi hosts only)

#pragma once

#include <cstdint>

namespace jihad::hal::config {

// ---------------------------------------------------------------------------
// USB device VID/PID — used by the Linux libusb driver to bind roles.
// ---------------------------------------------------------------------------
struct UsbId { uint16_t vid; uint16_t pid; };

// PL2303 / Prolific — GPS RX + Telemetry TX
constexpr UsbId USB_PL2303          = {0x067B, 0x0000};

// FTDI — fallback EXT_IMU
constexpr UsbId USB_FTDI            = {0x0403, 0x0000};

// CH9102X — EXT_IMU (modern USB-UART bridge IC)
constexpr UsbId USB_CH9102X_55D4    = {0x1A86, 0x55D4};
constexpr UsbId USB_CH9102X_E397    = {0x1A86, 0xE397};

// CANable
constexpr UsbId USB_CANABLE_1D50    = {0x1D50, 0x0000};
constexpr UsbId USB_CANABLE_0483    = {0x0483, 0x0000};

// ---------------------------------------------------------------------------
// Default baud rates by role (per H/Hardware_and_Protocols.html)
// ---------------------------------------------------------------------------
constexpr uint32_t BAUD_GPS_PL2303          = 115200;
constexpr uint32_t BAUD_EXT_IMU_CH9102X     = 38400;
constexpr uint32_t BAUD_TELEMETRY_PL2303    = 115200;

// ---------------------------------------------------------------------------
// CAN bus IDs in use (oc_p baseline; extensible per project)
// ---------------------------------------------------------------------------
namespace can {
constexpr uint32_t ID_APP_TO_PUI       = 0x010;   // App → STM32L431 PUI
constexpr uint32_t ID_L431_TO_APP      = 0x100;   // L431 status → App
constexpr uint32_t ID_APP_TO_L431      = 0x405;   // App → L431 power group cmd
constexpr uint32_t ID_SDO_RX_BASE      = 0x600;   // CANopen SDO request to NodeID
constexpr uint32_t ID_SDO_TX_BASE      = 0x580;   // CANopen SDO response from NodeID
constexpr uint32_t ID_PDO_TPDO1_BASE   = 0x180;   // Servo TPDO1
constexpr uint32_t ID_PDO_TPDO2_BASE   = 0x280;   // Servo TPDO2

// XQPOWER servo NodeIDs (1..4 per H/ docs)
constexpr uint8_t SERVO_NODE_1 = 1;
constexpr uint8_t SERVO_NODE_2 = 2;
constexpr uint8_t SERVO_NODE_3 = 3;
constexpr uint8_t SERVO_NODE_4 = 4;
}  // namespace can

// ---------------------------------------------------------------------------
// Default Linux device paths (overridable at runtime)
// ---------------------------------------------------------------------------
namespace linux_defaults {
constexpr const char* SPI_IMU      = "/dev/spidev0.0";
constexpr const char* I2C_BARO     = "/dev/i2c-1";
constexpr const char* CAN_INTERFACE= "can0";
constexpr const char* UART_GPS     = "/dev/ttyUSB0";
constexpr const char* UART_TELEM   = "/dev/ttyUSB2";
}  // namespace linux_defaults

}  // namespace jihad::hal::config
