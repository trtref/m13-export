// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-BRD-002 SR-BRD-013 SR-HW-MPILOT-SENSOR-BUS-001
//
// Hardware authority:
//   * goz/.../firmware/target/Core/Src/core_msp.c
//   * STM32H753 CMSIS stm32h753xx.h
//
// This file intentionally does not depend on STM32 HAL. The exact RCC/GPIO
// MMIO contract is small, deterministic, host-testable, and read back after
// every write.

#include "peripheral_bringup.hpp"

#include <cstddef>
#include <cstdint>

#include "pin_map.hpp"

namespace jihad::boards::mpilot_h753 {
namespace {

// STM32H753 CMSIS: RCC_BASE = D3_AHB1PERIPH_BASE + 0x4400.
constexpr std::uint32_t kRccBase = 0x58024400U;
constexpr std::uint32_t kRccAhb1Enr = kRccBase + 0xD8U;
constexpr std::uint32_t kRccAhb4Enr = kRccBase + 0xE0U;
constexpr std::uint32_t kRccApb1lEnr = kRccBase + 0xE8U;
constexpr std::uint32_t kRccApb1hEnr = kRccBase + 0xECU;
constexpr std::uint32_t kRccApb2Enr = kRccBase + 0xF0U;
constexpr std::uint32_t kRccApb4Enr = kRccBase + 0xF4U;
constexpr std::uint32_t kEthernetClockMask =
    (1U << 15U) | (1U << 16U) | (1U << 17U);
constexpr std::uint32_t kSyscfgClockEnable = 1U << 1U;
constexpr std::uint32_t kSyscfgPmcr = 0x58000404U;
constexpr std::uint32_t kSyscfgEthernetInterfaceMask = 0x00E00000U;
constexpr std::uint32_t kSyscfgEthernetRmii = 0x00800000U;
constexpr std::uint32_t kRccD2Ccip1r = kRccBase + 0x50U;
constexpr std::uint32_t kRccD2Ccip2r = kRccBase + 0x54U;
constexpr std::uint32_t kRccD3Ccipr = kRccBase + 0x58U;
constexpr std::uint32_t kSpi123AndSpi45ClockSelectMask =
    (7U << 12U) | (7U << 16U);
constexpr std::uint32_t kSpi123Pll1QAndSpi45Pclk2 = 0U;
constexpr std::uint32_t kI2c123ClockSelectMask = 3U << 12U;
constexpr std::uint32_t kI2c123ClockSelectPclk1 = 0U;
constexpr std::uint32_t kI2c4ClockSelectMask = 3U << 8U;
constexpr std::uint32_t kI2c4ClockSelectHsi = 2U << 8U;
constexpr std::uint32_t kFdcanClockSelectMask = 3U << 28U;
constexpr std::uint32_t kFdcanClockSelectHse = 0U << 28U;
constexpr std::uint32_t kFdcanEnable = 1U << 8U;

// GPIO clocks A/B/C/D/E/F/G/H/I. GPIOE is required by SENSORS3_EN PE7.
constexpr std::uint32_t kRccAhb4SensorGpioMask =
    (1U << 0U) | (1U << 1U) | (1U << 2U) | (1U << 3U) | (1U << 4U) |
    (1U << 5U) | (1U << 6U) | (1U << 7U) | (1U << 8U);
// SPI2/SPI3, UART5 and I2C1/I2C2.
constexpr std::uint32_t kRccApb1lSensorMask =
    (1U << 14U) | (1U << 15U) | (1U << 20U) | (1U << 21U) | (1U << 22U);
// SPI1/SPI5.
constexpr std::uint32_t kRccApb2SensorMask = (1U << 12U) | (1U << 20U);
// I2C4.
constexpr std::uint32_t kRccApb4SensorMask = (1U << 7U);

constexpr std::uint32_t kGpioABase = 0x58020000U;
constexpr std::uint32_t kGpioPortStride = 0x400U;
constexpr std::uint32_t kGpioModer = 0x00U;
constexpr std::uint32_t kGpioOtyper = 0x04U;
constexpr std::uint32_t kGpioOspeedr = 0x08U;
constexpr std::uint32_t kGpioPupdr = 0x0CU;
constexpr std::uint32_t kGpioOdr = 0x14U;
constexpr std::uint32_t kGpioAfrLow = 0x20U;
constexpr std::uint32_t kGpioAfrHigh = 0x24U;

constexpr std::uint32_t kModeAlternate = 2U;
constexpr std::uint32_t kModeOutput = 1U;
constexpr std::uint32_t kOutputPushPull = 0U;
constexpr std::uint32_t kOutputOpenDrain = 1U;
constexpr std::uint32_t kSpeedLow = 0U;
constexpr std::uint32_t kSpeedVeryHigh = 3U;
constexpr std::uint32_t kPullNone = 0U;
constexpr std::uint32_t kPullUp = 1U;

struct PinConfiguration {
  PinDesc pin;
  std::uint8_t alternate_function;
  std::uint8_t output_type;
  std::uint8_t speed;
  std::uint8_t pull;
};

// SPI/UART pins are AF push-pull/no-pull/very-high. I2C1/2 are AF
// open-drain/no-pull/very-high. I2C4 is the donor-proven exception:
// AF open-drain/pull-up/low-speed for its 100 kHz bus.
constexpr PinConfiguration kSensorPins[] = {
    {SPI1_SCK, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI1_MISO, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI1_MOSI, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI2_SCK, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI2_MISO, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI2_MOSI, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI3_SCK, 6U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI3_MISO, 6U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI3_MOSI, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI5_SCK, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI5_MISO, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {SPI5_MOSI, 5U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {I2C1_SCL, 4U, kOutputOpenDrain, kSpeedVeryHigh, kPullNone},
    {I2C1_SDA, 4U, kOutputOpenDrain, kSpeedVeryHigh, kPullNone},
    {I2C2_SCL, 4U, kOutputOpenDrain, kSpeedVeryHigh, kPullNone},
    {I2C2_SDA, 4U, kOutputOpenDrain, kSpeedVeryHigh, kPullNone},
    {I2C4_SCL, 4U, kOutputOpenDrain, kSpeedLow, kPullUp},
    {I2C4_SDA, 4U, kOutputOpenDrain, kSpeedLow, kPullUp},
    {UART5_GPS_RX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {UART5_GPS_TX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

constexpr PinConfiguration kSeekerPins[] = {
    {UART8_GPS2_RX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {UART8_GPS2_TX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

static_assert(sizeof(kSensorPins) / sizeof(kSensorPins[0]) == 20U,
              "mPilot sensor-bus pin table must remain complete");

constexpr PinDesc kSensorRailEnablePins[] = {
    VDD_3V3_SENSORS1_EN,
    VDD_3V3_SENSORS2_EN,
    VDD_3V3_SENSORS3_EN,
    VDD_3V3_SENSORS4_EN,
};
static_assert(sizeof(kSensorRailEnablePins) /
                      sizeof(kSensorRailEnablePins[0]) ==
                  4U,
              "mPilot must enable all four populated sensor rails");

constexpr PinDesc kSensorIdleHighPins[] = {
    SPI3_LINS_CS2,
    BMM150_I2C_MODE_CSB,
};
static_assert(sizeof(kSensorIdleHighPins) / sizeof(kSensorIdleHighPins[0]) ==
                  2U,
              "mPilot must hold both donor-proven sensor selects inactive");

constexpr PinConfiguration kActuatorPins[] = {
    {UART4_SERVO_TX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {UART4_SERVO_RX, 8U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {USART3_SERVO_TX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {USART3_SERVO_RX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {UART7_SERVO_TX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {UART7_SERVO_RX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

constexpr PinConfiguration kFdcan1Pins[] = {
    {FDCAN1_RX, 9U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {FDCAN1_TX, 9U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

constexpr PinConfiguration kFdcan2Pins[] = {
    {FDCAN2_RX, 9U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {FDCAN2_TX, 9U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

constexpr PinConfiguration kPx4IoPins[] = {
    {USART6_PX4IO_TX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {USART6_PX4IO_RX, 7U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

constexpr PinConfiguration kEthernetRmiiPins[] = {
    {ETH_REF_CLK, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_MDIO, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_CRS_DV, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_MDC, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_RXD0, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_RXD1, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_TX_EN, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_TXD0, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
    {ETH_TXD1, 11U, kOutputPushPull, kSpeedVeryHigh, kPullNone},
};

static_assert(sizeof(kEthernetRmiiPins) / sizeof(kEthernetRmiiPins[0]) == 9U,
              "mPilot RMII pin table must remain complete");

static_assert(sizeof(kActuatorPins) / sizeof(kActuatorPins[0]) == 6U,
              "mPilot AC160 UART pin table must remain complete");

bool set_mask_and_verify(const PeripheralMmioAccess &access,
                         std::uint32_t address, std::uint32_t mask) noexcept {
  const std::uint32_t requested = access.read(address, access.user) | mask;
  access.write(address, requested, access.user);
  return (access.read(address, access.user) & mask) == mask;
}

bool update_field_and_verify(const PeripheralMmioAccess &access,
                             std::uint32_t address, std::uint32_t mask,
                             std::uint32_t requested_bits) noexcept {
  const std::uint32_t current = access.read(address, access.user);
  const std::uint32_t requested = (current & ~mask) | (requested_bits & mask);
  access.write(address, requested, access.user);
  return (access.read(address, access.user) & mask) == (requested_bits & mask);
}

PeripheralBringupStatus
configure_pin(const PeripheralMmioAccess &access,
              const PinConfiguration &configuration) noexcept {
  const auto port_index = static_cast<std::uint32_t>(configuration.pin.port);
  const auto pin_index = static_cast<std::uint32_t>(configuration.pin.pin);
  if (port_index > static_cast<std::uint32_t>(Port::I) || pin_index > 15U ||
      configuration.alternate_function > 15U ||
      configuration.output_type > 1U || configuration.speed > 3U ||
      configuration.pull > 2U) {
    return PeripheralBringupStatus::InvalidPinConfiguration;
  }

  const std::uint32_t base = kGpioABase + (port_index * kGpioPortStride);
  const std::uint32_t bit_mask = 1U << pin_index;
  if (!update_field_and_verify(
          access, base + kGpioOtyper, bit_mask,
          static_cast<std::uint32_t>(configuration.output_type) << pin_index)) {
    return PeripheralBringupStatus::GpioOutputTypeReadbackFailed;
  }

  const std::uint32_t two_bit_shift = pin_index * 2U;
  const std::uint32_t two_bit_mask = 3U << two_bit_shift;
  if (!update_field_and_verify(access, base + kGpioOspeedr, two_bit_mask,
                               static_cast<std::uint32_t>(configuration.speed)
                                   << two_bit_shift)) {
    return PeripheralBringupStatus::GpioSpeedReadbackFailed;
  }
  if (!update_field_and_verify(access, base + kGpioPupdr, two_bit_mask,
                               static_cast<std::uint32_t>(configuration.pull)
                                   << two_bit_shift)) {
    return PeripheralBringupStatus::GpioPullReadbackFailed;
  }

  const std::uint32_t af_shift = (pin_index & 7U) * 4U;
  const std::uint32_t af_mask = 0xFU << af_shift;
  const std::uint32_t af_register =
      base + (pin_index < 8U ? kGpioAfrLow : kGpioAfrHigh);
  if (!update_field_and_verify(
          access, af_register, af_mask,
          static_cast<std::uint32_t>(configuration.alternate_function)
              << af_shift)) {
    return PeripheralBringupStatus::GpioAlternateFunctionReadbackFailed;
  }

  // MODER is written last so the pin enters alternate-function mode only
  // after its electrical and mux fields are fully defined.
  if (!update_field_and_verify(access, base + kGpioModer, two_bit_mask,
                               kModeAlternate << two_bit_shift)) {
    return PeripheralBringupStatus::GpioModeReadbackFailed;
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_high_output(const PeripheralMmioAccess &access,
                      PinDesc pin) noexcept {
  const auto port_index = static_cast<std::uint32_t>(pin.port);
  const auto pin_index = static_cast<std::uint32_t>(pin.pin);
  if (port_index > static_cast<std::uint32_t>(Port::I) || pin_index > 15U) {
    return PeripheralBringupStatus::InvalidPinConfiguration;
  }
  const std::uint32_t base = kGpioABase + (port_index * kGpioPortStride);
  const std::uint32_t bit_mask = 1U << pin_index;
  const std::uint32_t two_bit_shift = pin_index * 2U;
  const std::uint32_t two_bit_mask = 3U << two_bit_shift;

  // Set the inactive input latch high before changing MODER to output so the
  // active-high PHY rail cannot see a low-going glitch.
  if (!set_mask_and_verify(access, base + kGpioOdr, bit_mask)) {
    return PeripheralBringupStatus::GpioOutputDataReadbackFailed;
  }
  if (!update_field_and_verify(access, base + kGpioOtyper, bit_mask,
                               kOutputPushPull << pin_index)) {
    return PeripheralBringupStatus::GpioOutputTypeReadbackFailed;
  }
  if (!update_field_and_verify(access, base + kGpioOspeedr, two_bit_mask,
                               kSpeedLow << two_bit_shift)) {
    return PeripheralBringupStatus::GpioSpeedReadbackFailed;
  }
  if (!update_field_and_verify(access, base + kGpioPupdr, two_bit_mask,
                               kPullNone << two_bit_shift)) {
    return PeripheralBringupStatus::GpioPullReadbackFailed;
  }
  if (!update_field_and_verify(access, base + kGpioModer, two_bit_mask,
                               kModeOutput << two_bit_shift)) {
    return PeripheralBringupStatus::GpioModeReadbackFailed;
  }
  return PeripheralBringupStatus::Ok;
}

#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
void direct_write(std::uint32_t address, std::uint32_t value, void *) noexcept {
  *reinterpret_cast<volatile std::uint32_t *>(address) = value;
}

std::uint32_t direct_read(std::uint32_t address, void *) noexcept {
  return *reinterpret_cast<volatile std::uint32_t *>(address);
}
#endif

} // namespace

PeripheralBringupStatus
configure_sensor_peripherals(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  if (!set_mask_and_verify(access, kRccAhb4Enr, kRccAhb4SensorGpioMask)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }

  // The exact RC06 donor powers its four sensor banks from active-high
  // regulator enables PI11/PF4/PE7/PG8. ODR is raised before MODER by
  // configure_high_output(), so no low-going power glitch is introduced.
  for (const auto pin : kSensorRailEnablePins) {
    const auto status = configure_high_output(access, pin);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  // These are electrical mode/contension controls, not selectable devices:
  // PI8 deasserts LINS CS2 and PH15 selects BMM150's I2C interface. Configure
  // both before the first bus transaction exactly as the working donor does.
  for (const auto pin : kSensorIdleHighPins) {
    const auto status = configure_high_output(access, pin);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  // Make every kernel source explicit before enabling its peripheral gate.
  // The values match the RC06 donor firmware and prevent a reset-default or
  // bootloader residue from silently changing the physical bus frequency.
  if (!update_field_and_verify(access, kRccD2Ccip1r,
                               kSpi123AndSpi45ClockSelectMask,
                               kSpi123Pll1QAndSpi45Pclk2) ||
      !update_field_and_verify(access, kRccD2Ccip2r,
                               kI2c123ClockSelectMask,
                               kI2c123ClockSelectPclk1) ||
      !update_field_and_verify(access, kRccD3Ccipr,
                               kI2c4ClockSelectMask,
                               kI2c4ClockSelectHsi)) {
    return PeripheralBringupStatus::SensorKernelClockSelectReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb1lEnr, kRccApb1lSensorMask)) {
    return PeripheralBringupStatus::RccApb1lReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb2Enr, kRccApb2SensorMask)) {
    return PeripheralBringupStatus::RccApb2ReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb4Enr, kRccApb4SensorMask)) {
    return PeripheralBringupStatus::RccApb4ReadbackFailed;
  }

  for (const auto &configuration : kSensorPins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_seeker_peripheral(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  // GPIOE and UART8 (RCC_APB1LENR bit 31), sourced from the RC06 GPS2/P6
  // connector route. This dedicated path prevents optional equipment from
  // being enabled during fixed onboard sensor bring-up.
  if (!set_mask_and_verify(access, kRccAhb4Enr, 1U << 4U)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb1lEnr, 1U << 31U)) {
    return PeripheralBringupStatus::RccApb1lReadbackFailed;
  }
  for (const auto &configuration : kSeekerPins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_actuator_peripherals(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  // GPIO D/E/F/H and USART3/UART4/UART7 on APB1L. RM0433 RCC_APB1LENR:
  // USART3EN bit 18, UART4EN bit 19, UART7EN bit 30.
  constexpr std::uint32_t kActuatorGpioMask =
      (1U << 3U) | (1U << 4U) | (1U << 5U) | (1U << 7U);
  constexpr std::uint32_t kActuatorUartMask =
      (1U << 18U) | (1U << 19U) | (1U << 30U);
  if (!set_mask_and_verify(access, kRccAhb4Enr, kActuatorGpioMask)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb1lEnr, kActuatorUartMask)) {
    return PeripheralBringupStatus::RccApb1lReadbackFailed;
  }
  for (const auto &configuration : kActuatorPins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_fdcan1_peripheral(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  if (!set_mask_and_verify(access, kRccAhb4Enr, 1U << 3U)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!update_field_and_verify(access, kRccD2Ccip1r, kFdcanClockSelectMask,
                               kFdcanClockSelectHse)) {
    return PeripheralBringupStatus::FdcanClockSelectReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb1hEnr, kFdcanEnable)) {
    return PeripheralBringupStatus::RccApb1hReadbackFailed;
  }
  for (const auto &configuration : kFdcan1Pins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_fdcan2_peripheral(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  // PB12/PB13 are the donor-sourced FDCAN2 RX/TX pair. FDCAN1 and FDCAN2
  // share the kernel clock selection and APB1H clock gate, but retain
  // independent peripheral registers and message-RAM partitions.
  if (!set_mask_and_verify(access, kRccAhb4Enr, 1U << 1U)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!update_field_and_verify(access, kRccD2Ccip1r, kFdcanClockSelectMask,
                               kFdcanClockSelectHse)) {
    return PeripheralBringupStatus::FdcanClockSelectReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb1hEnr, kFdcanEnable)) {
    return PeripheralBringupStatus::RccApb1hReadbackFailed;
  }
  for (const auto &configuration : kFdcan2Pins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_ethernet_phy_peripheral(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  // GPIO A/B/C/G, SYSCFG and all three ETH1 clocks are source-backed STM32H753
  // requirements for the RC06 RMII fabric.
  constexpr std::uint32_t kEthernetGpioMask =
      (1U << 0U) | (1U << 1U) | (1U << 2U) | (1U << 6U);
  if (!set_mask_and_verify(access, kRccAhb4Enr, kEthernetGpioMask)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb4Enr, kSyscfgClockEnable)) {
    return PeripheralBringupStatus::RccApb4ReadbackFailed;
  }
  if (!update_field_and_verify(access, kSyscfgPmcr,
                               kSyscfgEthernetInterfaceMask,
                               kSyscfgEthernetRmii)) {
    return PeripheralBringupStatus::SyscfgEthernetModeReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccAhb1Enr, kEthernetClockMask)) {
    return PeripheralBringupStatus::RccAhb1ReadbackFailed;
  }

  auto status = configure_high_output(access, ETH_POWER_EN);
  if (status != PeripheralBringupStatus::Ok) {
    return status;
  }
  for (const auto &configuration : kEthernetRmiiPins) {
    status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus
configure_px4io_peripheral(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }

  // GPIOC and USART6 on APB2 (RM0433 RCC_APB2ENR USART6EN bit 5).
  if (!set_mask_and_verify(access, kRccAhb4Enr, 1U << 2U)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!set_mask_and_verify(access, kRccApb2Enr, 1U << 5U)) {
    return PeripheralBringupStatus::RccApb2ReadbackFailed;
  }
  for (const auto &configuration : kPx4IoPins) {
    const auto status = configure_pin(access, configuration);
    if (status != PeripheralBringupStatus::Ok) {
      return status;
    }
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus sensor_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_sensor_peripherals(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus seeker_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_seeker_peripheral(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus actuator_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_actuator_peripherals(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus px4io_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_px4io_peripheral(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus fdcan1_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_fdcan1_peripheral(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus fdcan2_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_fdcan2_peripheral(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

PeripheralBringupStatus ethernet_phy_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_ethernet_phy_peripheral(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

} // namespace jihad::boards::mpilot_h753
