// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#include "jihad/platform/stm32/mdio_driver.hpp"

namespace jihad::platform::stm32::mdio {
namespace {

void default_writer(std::uint32_t address, std::uint32_t value,
                    void *) noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  *reinterpret_cast<volatile std::uint32_t *>(address) = value;
#else
  (void)address;
  (void)value;
#endif
}

std::uint32_t default_reader(std::uint32_t address, void *) noexcept {
#if defined(JIHAD_HAL_STM32) &&                                                \
    (defined(__ARM_ARCH) || defined(__ARM_ARCH_7EM__))
  return *reinterpret_cast<volatile std::uint32_t *>(address);
#else
  (void)address;
  return 0U;
#endif
}

} // namespace

Stm32H7Mdio::Stm32H7Mdio(const DriverConfig &config, RegWriter writer,
                         RegReader reader, void *user) noexcept
    : config_{config}, writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader}, user_{user} {}

std::uint32_t Stm32H7Mdio::read_reg(std::uint32_t offset) const noexcept {
  return reader_(config_.peripheral_base + offset, user_);
}

void Stm32H7Mdio::write_reg(std::uint32_t offset,
                            std::uint32_t value) noexcept {
  writer_(config_.peripheral_base + offset, value, user_);
}

hal::HalStatus Stm32H7Mdio::wait_idle() noexcept {
  if (config_.poll_iteration_limit == 0U) {
    return hal::HalStatus::INVALID_PARAM;
  }
  for (std::uint32_t iteration = 0U; iteration < config_.poll_iteration_limit;
       ++iteration) {
    if ((read_reg(kMacMdioAddressOffset) & kAddressBusy) == 0U) {
      return hal::HalStatus::OK;
    }
  }
  return hal::HalStatus::TIMEOUT;
}

hal::HalStatus Stm32H7Mdio::init() noexcept {
  initialized_ = false;
  if ((config_.clock_range_bits & ~kAddressClockMask) != 0U ||
      config_.poll_iteration_limit == 0U) {
    return hal::HalStatus::INVALID_PARAM;
  }
  const auto idle = wait_idle();
  if (idle != hal::HalStatus::OK) {
    return idle;
  }
  const std::uint32_t current = read_reg(kMacMdioAddressOffset);
  const std::uint32_t requested =
      (current & ~kAddressClockMask) | config_.clock_range_bits;
  write_reg(kMacMdioAddressOffset, requested);
  if ((read_reg(kMacMdioAddressOffset) & kAddressClockMask) !=
      config_.clock_range_bits) {
    return hal::HalStatus::BUS_ERROR;
  }
  initialized_ = true;
  return hal::HalStatus::OK;
}

std::uint32_t Stm32H7Mdio::command(std::uint8_t phy_address,
                                   std::uint8_t register_address,
                                   std::uint32_t operation) const noexcept {
  return config_.clock_range_bits |
         (static_cast<std::uint32_t>(phy_address) << 21U) |
         (static_cast<std::uint32_t>(register_address) << 16U) | operation |
         kAddressBusy;
}

hal::HalStatus Stm32H7Mdio::read(std::uint8_t phy_address,
                                 std::uint8_t register_address,
                                 std::uint16_t *value) noexcept {
  if (!initialized_) {
    return hal::HalStatus::NOT_INITIALIZED;
  }
  if (value == nullptr || phy_address > 31U || register_address > 31U) {
    return hal::HalStatus::INVALID_PARAM;
  }
  const auto idle = wait_idle();
  if (idle != hal::HalStatus::OK) {
    return idle;
  }
  write_reg(kMacMdioAddressOffset,
            command(phy_address, register_address, kAddressOperationRead));
  const auto completion = wait_idle();
  if (completion != hal::HalStatus::OK) {
    return completion;
  }
  *value = static_cast<std::uint16_t>(read_reg(kMacMdioDataOffset) & 0xFFFFU);
  return hal::HalStatus::OK;
}

hal::HalStatus Stm32H7Mdio::write(std::uint8_t phy_address,
                                  std::uint8_t register_address,
                                  std::uint16_t value) noexcept {
  if (!initialized_) {
    return hal::HalStatus::NOT_INITIALIZED;
  }
  if (phy_address > 31U || register_address > 31U) {
    return hal::HalStatus::INVALID_PARAM;
  }
  const auto idle = wait_idle();
  if (idle != hal::HalStatus::OK) {
    return idle;
  }
  write_reg(kMacMdioDataOffset, static_cast<std::uint32_t>(value));
  write_reg(kMacMdioAddressOffset,
            command(phy_address, register_address, kAddressOperationWrite));
  return wait_idle();
}

} // namespace jihad::platform::stm32::mdio
