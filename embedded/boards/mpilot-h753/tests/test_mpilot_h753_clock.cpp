// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-BRD-005 SR-BRD-013

#include <cstdint>

#include <gtest/gtest.h>

#include "../clock_init.hpp"

namespace brd = jihad::boards::mpilot_h753;
namespace ck = jihad::platform::stm32::clock;

TEST(MpilotH753Clock, OperatingPointIs480Mhz) {
  EXPECT_EQ(brd::get_sysclk_hz(), 480'000'000U);
  EXPECT_EQ(brd::get_hclk_hz(), 240'000'000U);
  EXPECT_EQ(brd::get_pll1q_hz(), 120'000'000U);
  EXPECT_EQ(brd::SPI123_KERNEL_HZ, 120'000'000U);
  EXPECT_EQ(brd::SPI5_KERNEL_HZ, 120'000'000U);
  EXPECT_EQ(brd::I2C12_KERNEL_HZ, 120'000'000U);
  EXPECT_EQ(brd::I2C4_KERNEL_HZ, 64'000'000U);
}

TEST(MpilotH753Clock, ConfigMatchesBenchClockAuthority) {
  const auto config = brd::make_clock_config();
  EXPECT_EQ(config.hse_hz, 16'000'000U);
  EXPECT_EQ(config.pll_m, 1U);
  EXPECT_EQ(config.pll_n, 60U);
  EXPECT_EQ(config.pll_p, 2U);
  EXPECT_EQ(config.pll_q, 8U);
  EXPECT_EQ(config.pll_r, 2U);
  EXPECT_EQ(config.voltage_scale, ck::VoltageScale::Scale0);
  EXPECT_TRUE(config.overdrive);
}

TEST(MpilotH753Clock, SharedConfiguratorAcceptsConfig) {
  ck::ClockRegisters registers{};
  EXPECT_TRUE(ck::compute_registers(brd::make_clock_config(), &registers));
}
