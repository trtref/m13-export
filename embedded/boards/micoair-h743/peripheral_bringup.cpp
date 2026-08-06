// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include "peripheral_bringup.hpp"

#include "pin_map.hpp"

namespace jihad::boards::micoair_h743 {
namespace {

constexpr std::uint32_t kRccBase = 0x58024400U;
constexpr std::uint32_t kRccD2Ccip1r = kRccBase + 0x4CU;
constexpr std::uint32_t kRccAhb4Enr = kRccBase + 0xE0U;
constexpr std::uint32_t kRccApb1lEnr = kRccBase + 0xE8U;
constexpr std::uint32_t kRccApb1hEnr = kRccBase + 0xECU;
constexpr std::uint32_t kRccApb2Enr = kRccBase + 0xF0U;

constexpr std::uint32_t kGpioABase = 0x58020000U;
constexpr std::uint32_t kGpioPortStride = 0x400U;
constexpr std::uint32_t kGpioModer = 0x00U;
constexpr std::uint32_t kGpioOtyper = 0x04U;
constexpr std::uint32_t kGpioOspeedr = 0x08U;
constexpr std::uint32_t kGpioPupdr = 0x0CU;
constexpr std::uint32_t kGpioAfrLow = 0x20U;
constexpr std::uint32_t kGpioAfrHigh = 0x24U;

constexpr std::uint32_t kGpioClocks =
    (1U << 0U) | (1U << 1U) | (1U << 2U) | (1U << 3U) | (1U << 4U);
constexpr std::uint32_t kApb1lClocks = (1U << 14U) | // SPI2
                                       (1U << 18U) | // USART3 / GPS1
                                       (1U << 21U) | // I2C1 external
                                       (1U << 22U);  // I2C2 internal
constexpr std::uint32_t kFdcanClock = 1U << 8U;
constexpr std::uint32_t kApb2Clocks =
    (1U << 0U) | // TIM1, first four PWM outputs
    (1U << 4U);  // USART1 / TELEM1
constexpr std::uint32_t kFdcanClockSelectMask = 3U << 28U;
// STM32H743 D2CCIP1R.FDCANSEL encoding: 00=HSE, 01=PLL1Q, 10=PLL2Q.
// The driver timing below is authored for the board's 8 MHz HSE.
constexpr std::uint32_t kFdcanClockSelectHse = 0U;

struct PinConfiguration {
  PinDesc pin;
  std::uint8_t alternate_function;
  std::uint8_t output_type;
  std::uint8_t speed;
  std::uint8_t pull;
  std::uint8_t mode;
};

constexpr PinConfiguration kPeripheralPins[] = {
    {SPI2_SCK, 5U, 0U, 3U, 0U, 2U},
    {SPI2_MISO, 5U, 0U, 3U, 0U, 2U},
    {SPI2_MOSI, 5U, 0U, 3U, 0U, 2U},
    {I2C1_SCL, 4U, 1U, 0U, 1U, 2U},
    {I2C1_SDA, 4U, 1U, 0U, 1U, 2U},
    {I2C2_SCL, 4U, 1U, 0U, 1U, 2U},
    {I2C2_SDA, 4U, 1U, 0U, 1U, 2U},
    {GPS1_USART3_TX, 7U, 0U, 3U, 0U, 2U},
    {GPS1_USART3_RX, 7U, 0U, 3U, 0U, 2U},
    {TELEM1_USART1_TX, 7U, 0U, 3U, 0U, 2U},
    {TELEM1_USART1_RX, 7U, 0U, 3U, 0U, 2U},
    {FDCAN1_TX, 9U, 0U, 3U, 0U, 2U},
    {FDCAN1_RX, 9U, 0U, 3U, 0U, 2U},
    {PWM_CH1, 1U, 0U, 3U, 0U, 2U},
    {PWM_CH2, 1U, 0U, 3U, 0U, 2U},
    {PWM_CH3, 1U, 0U, 3U, 0U, 2U},
    {PWM_CH4, 1U, 0U, 3U, 0U, 2U},
};

bool set_mask(const PeripheralMmioAccess &access, std::uint32_t address,
              std::uint32_t mask) noexcept {
  const std::uint32_t requested = access.read(address, access.user) | mask;
  access.write(address, requested, access.user);
  return (access.read(address, access.user) & mask) == mask;
}

bool set_field(const PeripheralMmioAccess &access, std::uint32_t address,
               std::uint32_t mask, std::uint32_t bits) noexcept {
  const std::uint32_t current = access.read(address, access.user);
  const std::uint32_t requested = (current & ~mask) | (bits & mask);
  access.write(address, requested, access.user);
  return (access.read(address, access.user) & mask) == (bits & mask);
}

PeripheralBringupStatus
configure_pin(const PeripheralMmioAccess &access,
              const PinConfiguration &configuration) noexcept {
  const auto port = static_cast<std::uint32_t>(configuration.pin.port);
  const auto pin = static_cast<std::uint32_t>(configuration.pin.pin);
  if (port > static_cast<std::uint32_t>(Port::H) || pin > 15U ||
      configuration.alternate_function > 15U ||
      configuration.output_type > 1U || configuration.speed > 3U ||
      configuration.pull > 2U || configuration.mode > 3U) {
    return PeripheralBringupStatus::InvalidPinConfiguration;
  }
  const std::uint32_t base = kGpioABase + port * kGpioPortStride;
  const std::uint32_t one_bit_mask = 1U << pin;
  if (!set_field(access, base + kGpioOtyper, one_bit_mask,
                 static_cast<std::uint32_t>(configuration.output_type)
                     << pin)) {
    return PeripheralBringupStatus::GpioOutputTypeReadbackFailed;
  }
  const std::uint32_t shift2 = pin * 2U;
  const std::uint32_t mask2 = 3U << shift2;
  if (!set_field(access, base + kGpioOspeedr, mask2,
                 static_cast<std::uint32_t>(configuration.speed) << shift2)) {
    return PeripheralBringupStatus::GpioSpeedReadbackFailed;
  }
  if (!set_field(access, base + kGpioPupdr, mask2,
                 static_cast<std::uint32_t>(configuration.pull) << shift2)) {
    return PeripheralBringupStatus::GpioPullReadbackFailed;
  }
  if (configuration.mode == 2U) {
    const std::uint32_t shift4 = (pin & 7U) * 4U;
    const std::uint32_t mask4 = 0xFU << shift4;
    const std::uint32_t afr = base + (pin < 8U ? kGpioAfrLow : kGpioAfrHigh);
    if (!set_field(access, afr, mask4,
                   static_cast<std::uint32_t>(configuration.alternate_function)
                       << shift4)) {
      return PeripheralBringupStatus::GpioAlternateFunctionReadbackFailed;
    }
  }
  if (!set_field(access, base + kGpioModer, mask2,
                 static_cast<std::uint32_t>(configuration.mode) << shift2)) {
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
configure_board_peripherals(const PeripheralMmioAccess &access) noexcept {
  if (access.write == nullptr || access.read == nullptr) {
    return PeripheralBringupStatus::InvalidAccessors;
  }
  if (!set_mask(access, kRccAhb4Enr, kGpioClocks)) {
    return PeripheralBringupStatus::RccAhb4ReadbackFailed;
  }
  if (!set_mask(access, kRccApb1lEnr, kApb1lClocks)) {
    return PeripheralBringupStatus::RccApb1lReadbackFailed;
  }
  if (!set_mask(access, kRccApb1hEnr, kFdcanClock)) {
    return PeripheralBringupStatus::RccApb1hReadbackFailed;
  }
  if (!set_mask(access, kRccApb2Enr, kApb2Clocks)) {
    return PeripheralBringupStatus::RccApb2ReadbackFailed;
  }
  if (!set_field(access, kRccD2Ccip1r, kFdcanClockSelectMask,
                 kFdcanClockSelectHse)) {
    return PeripheralBringupStatus::FdcanClockSelectReadbackFailed;
  }
  for (const auto &pin : kPeripheralPins) {
    const auto status = configure_pin(access, pin);
    if (status != PeripheralBringupStatus::Ok)
      return status;
  }
  return PeripheralBringupStatus::Ok;
}

PeripheralBringupStatus board_peripheral_bringup() noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  const PeripheralMmioAccess access{&direct_write, &direct_read, nullptr};
  return configure_board_peripherals(access);
#else
  return PeripheralBringupStatus::MmioUnavailable;
#endif
}

} // namespace jihad::boards::micoair_h743
