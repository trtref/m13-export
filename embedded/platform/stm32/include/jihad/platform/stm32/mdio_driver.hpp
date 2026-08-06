// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#pragma once

#include <cstdint>

#include "hal/i_mdio.hpp"

namespace jihad::platform::stm32::mdio {

constexpr std::uint32_t kEthBaseH7 = 0x40028000U;
constexpr std::uint32_t kMacMdioAddressOffset = 0x200U;
constexpr std::uint32_t kMacMdioDataOffset = 0x204U;
constexpr std::uint32_t kAddressPhyMask = 0x03E00000U;
constexpr std::uint32_t kAddressRegisterMask = 0x001F0000U;
constexpr std::uint32_t kAddressClockMask = 0x00000F00U;
constexpr std::uint32_t kAddressClockDiv124 = 0x00000500U;
constexpr std::uint32_t kAddressOperationMask = 0x0000000CU;
constexpr std::uint32_t kAddressOperationWrite = 0x00000004U;
constexpr std::uint32_t kAddressOperationRead = 0x0000000CU;
constexpr std::uint32_t kAddressBusy = 0x00000001U;

using RegWriter = void (*)(std::uint32_t address, std::uint32_t value,
                           void *user);
using RegReader = std::uint32_t (*)(std::uint32_t address, void *user);

struct DriverConfig {
  std::uint32_t peripheral_base{kEthBaseH7};
  std::uint32_t clock_range_bits{kAddressClockDiv124};
  std::uint32_t poll_iteration_limit{100'000U};
};

class Stm32H7Mdio final : public hal::IMdio {
public:
  explicit Stm32H7Mdio(const DriverConfig &config = {},
                       RegWriter writer = nullptr, RegReader reader = nullptr,
                       void *user = nullptr) noexcept;

  hal::HalStatus init() noexcept override;
  hal::HalStatus read(std::uint8_t phy_address, std::uint8_t register_address,
                      std::uint16_t *value) noexcept override;
  hal::HalStatus write(std::uint8_t phy_address, std::uint8_t register_address,
                       std::uint16_t value) noexcept override;
  const char *name() const noexcept override { return "stm32h7-eth-mdio"; }

private:
  hal::HalStatus wait_idle() noexcept;
  std::uint32_t read_reg(std::uint32_t offset) const noexcept;
  void write_reg(std::uint32_t offset, std::uint32_t value) noexcept;
  std::uint32_t command(std::uint8_t phy_address, std::uint8_t register_address,
                        std::uint32_t operation) const noexcept;

  DriverConfig config_{};
  RegWriter writer_{nullptr};
  RegReader reader_{nullptr};
  void *user_{nullptr};
  bool initialized_{false};
};

} // namespace jihad::platform::stm32::mdio
