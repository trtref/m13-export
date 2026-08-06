// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HW-MPILOT-ETH-PHY-001

#include <cstdint>

#include <gtest/gtest.h>

#include "jihad/platform/stm32/mdio_driver.hpp"

namespace {

namespace mdio = jihad::platform::stm32::mdio;
namespace hal = jihad::hal;

struct MockRegisters {
  std::uint32_t address{0U};
  std::uint32_t data{0U};
  std::uint32_t last_command{0U};
  bool stuck_busy{false};
};

void write_reg(std::uint32_t address, std::uint32_t value, void *user) {
  auto &mock = *static_cast<MockRegisters *>(user);
  if (address == mdio::kEthBaseH7 + mdio::kMacMdioAddressOffset) {
    if ((value & mdio::kAddressBusy) != 0U) {
      mock.last_command = value;
      mock.address = mock.stuck_busy ? value : (value & ~mdio::kAddressBusy);
    } else {
      mock.address = value;
    }
  } else if (address == mdio::kEthBaseH7 + mdio::kMacMdioDataOffset) {
    mock.data = value;
  }
}

std::uint32_t read_reg(std::uint32_t address, void *user) {
  const auto &mock = *static_cast<const MockRegisters *>(user);
  if (address == mdio::kEthBaseH7 + mdio::kMacMdioAddressOffset) {
    return mock.address;
  }
  if (address == mdio::kEthBaseH7 + mdio::kMacMdioDataOffset) {
    return mock.data;
  }
  return 0U;
}

TEST(Stm32H7Mdio, ProgramsClockAndEncodesClause22Read) {
  MockRegisters mock{};
  mock.data = 0x0000C135U;
  mdio::Stm32H7Mdio driver{{}, &write_reg, &read_reg, &mock};

  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  EXPECT_EQ(mock.address & mdio::kAddressClockMask, mdio::kAddressClockDiv124);

  std::uint16_t value = 0U;
  ASSERT_EQ(driver.read(0U, 3U, &value), hal::HalStatus::OK);
  EXPECT_EQ(value, 0xC135U);
  EXPECT_EQ(mock.last_command & mdio::kAddressRegisterMask, 3U << 16U);
  EXPECT_EQ(mock.last_command & mdio::kAddressOperationMask,
            mdio::kAddressOperationRead);
}

TEST(Stm32H7Mdio, EncodesWriteDataAndAddress) {
  MockRegisters mock{};
  mdio::Stm32H7Mdio driver{{}, &write_reg, &read_reg, &mock};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  ASSERT_EQ(driver.write(1U, 4U, 0x01E1U), hal::HalStatus::OK);

  EXPECT_EQ(mock.data, 0x01E1U);
  EXPECT_EQ(mock.last_command & mdio::kAddressPhyMask, 1U << 21U);
  EXPECT_EQ(mock.last_command & mdio::kAddressRegisterMask, 4U << 16U);
  EXPECT_EQ(mock.last_command & mdio::kAddressOperationMask,
            mdio::kAddressOperationWrite);
}

TEST(Stm32H7Mdio, RejectsInvalidInputsAndBoundsBusyWait) {
  MockRegisters mock{};
  mdio::DriverConfig config{};
  config.poll_iteration_limit = 3U;
  mdio::Stm32H7Mdio driver{config, &write_reg, &read_reg, &mock};
  EXPECT_EQ(driver.read(0U, 0U, nullptr), hal::HalStatus::NOT_INITIALIZED);
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);
  std::uint16_t value = 0U;
  EXPECT_EQ(driver.read(32U, 0U, &value), hal::HalStatus::INVALID_PARAM);

  mock.address |= mdio::kAddressBusy;
  mock.stuck_busy = true;
  EXPECT_EQ(driver.read(0U, 0U, &value), hal::HalStatus::TIMEOUT);
}

TEST(Stm32H7Mdio, FailedReinitializationRevokesPriorBusReadiness) {
  MockRegisters mock{};
  mdio::DriverConfig config{};
  config.poll_iteration_limit = 2U;
  mdio::Stm32H7Mdio driver{config, &write_reg, &read_reg, &mock};
  ASSERT_EQ(driver.init(), hal::HalStatus::OK);

  mock.address |= mdio::kAddressBusy;
  mock.stuck_busy = true;
  ASSERT_EQ(driver.init(), hal::HalStatus::TIMEOUT);

  std::uint16_t value = 0U;
  EXPECT_EQ(driver.read(0U, 0U, &value), hal::HalStatus::NOT_INITIALIZED);
}

} // namespace
