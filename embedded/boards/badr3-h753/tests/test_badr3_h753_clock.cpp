// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/boards/badr3-h753/tests/test_badr3_h753_clock.cpp
// @req SR-BRD-005, SR-BRD-013
//
// Host test for the Badr3 H753 clock layer. The PLL math is already
// guarded at compile time by static_assert in clock_init.cpp; this test
// covers the runtime accessors + confirms make_clock_config() produces a
// ClockConfig the shared configurator's pure LOGIC layer accepts.

#include <cstdint>

#include <gtest/gtest.h>

#include "jihad/platform/stm32/clock.hpp"

// The board clock functions live in the board OBJECT library. Forward
// declare them here (no board header is published, matching the other
// H7 boards).
namespace jihad::boards::badr3_h753 {
jihad::platform::stm32::clock::ClockConfig make_clock_config() noexcept;
std::uint32_t get_sysclk_hz() noexcept;
std::uint32_t get_hclk_hz() noexcept;
std::uint32_t get_pll1q_hz() noexcept;
}  // namespace jihad::boards::badr3_h753

namespace badr = jihad::boards::badr3_h753;
namespace ck = jihad::platform::stm32::clock;

TEST(Badr3H753Clock, OperatingPointIs400MHz)
{
    EXPECT_EQ(badr::get_sysclk_hz(), 400'000'000u);
    EXPECT_EQ(badr::get_hclk_hz(), 200'000'000u);
    EXPECT_EQ(badr::get_pll1q_hz(), 80'000'000u);  // FDCAN kernel clock
}

TEST(Badr3H753Clock, ConfigMatchesIocDerivation)
{
    const ck::ClockConfig cfg = badr::make_clock_config();
    EXPECT_EQ(cfg.hse_hz, 16'000'000u);
    EXPECT_EQ(cfg.pll_m, 2u);
    EXPECT_EQ(cfg.pll_n, 100u);
    EXPECT_EQ(cfg.pll_p, 2u);
    EXPECT_EQ(cfg.pll_q, 10u);
    EXPECT_EQ(cfg.pll_r, 2u);
    EXPECT_EQ(cfg.pll_input_range, ck::PllInputRange::Range4to8);  // 8 MHz input
    EXPECT_EQ(cfg.pll_vco, ck::PllVco::Wide);                      // 800 MHz VCO
    EXPECT_FALSE(cfg.overdrive);                                   // 400 MHz / VOS1
    EXPECT_EQ(cfg.flash_latency_ws, 2u);                          // 200 MHz HCLK, VOS1
}

TEST(Badr3H753Clock, SharedConfiguratorAcceptsConfig)
{
    // The pure LOGIC layer must accept the Badr3 config and encode it
    // (Rule #13 fail-loud: a malformed config would return false).
    ck::ClockRegisters regs{};
    EXPECT_TRUE(ck::compute_registers(badr::make_clock_config(), &regs));
}
