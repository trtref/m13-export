// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// mPilot H753 authoritative clock-tree contract.
// @req SR-BRD-005 SR-BRD-013 SR-HW-MPILOT-SENSOR-BUS-001

#pragma once

#include <cstdint>

#include "jihad/platform/stm32/clock.hpp"

namespace jihad::boards::mpilot_h753 {

inline constexpr std::uint32_t HSE_HZ = 16'000'000U;
inline constexpr std::uint32_t HSI_HZ = 64'000'000U;
inline constexpr std::uint32_t PLL1_M = 1U;
inline constexpr std::uint32_t PLL1_N = 60U;
inline constexpr std::uint32_t PLL1_P = 2U;
inline constexpr std::uint32_t PLL1_Q = 8U;
inline constexpr std::uint32_t PLL1_R = 2U;
inline constexpr std::uint32_t PLL1_VCO_HZ =
    (HSE_HZ / PLL1_M) * PLL1_N;
inline constexpr std::uint32_t SYSCLK_HZ = PLL1_VCO_HZ / PLL1_P;
inline constexpr std::uint32_t PLL1Q_HZ = PLL1_VCO_HZ / PLL1_Q;
inline constexpr std::uint32_t HCLK_HZ = SYSCLK_HZ / 2U;
inline constexpr std::uint32_t PCLK1_HZ = HCLK_HZ / 2U;
inline constexpr std::uint32_t PCLK2_HZ = HCLK_HZ / 2U;
inline constexpr std::uint32_t PCLK4_HZ = HCLK_HZ / 2U;

// RCC selector contract programmed by configure_sensor_peripherals():
// SPI1/2/3 <- PLL1Q, SPI5 <- PCLK2, I2C1/2 <- PCLK1, I2C4 <- HSI.
inline constexpr std::uint32_t SPI123_KERNEL_HZ = PLL1Q_HZ;
inline constexpr std::uint32_t SPI5_KERNEL_HZ = PCLK2_HZ;
inline constexpr std::uint32_t I2C12_KERNEL_HZ = PCLK1_HZ;
inline constexpr std::uint32_t I2C4_KERNEL_HZ = HSI_HZ;
inline constexpr std::uint32_t UART_KERNEL_HZ = PCLK1_HZ;

static_assert(SYSCLK_HZ == 480'000'000U,
              "mPilot PLL1 must produce 480 MHz SYSCLK");
static_assert(HCLK_HZ == 240'000'000U,
              "mPilot AHB must run at 240 MHz");
static_assert(PLL1Q_HZ == 120'000'000U,
              "mPilot SPI123 kernel must be the donor-proven 120 MHz");
static_assert(PCLK1_HZ == 120'000'000U && PCLK2_HZ == 120'000'000U &&
                  PCLK4_HZ == 120'000'000U,
              "mPilot peripheral clocks must remain at 120 MHz");

platform::stm32::clock::ClockConfig make_clock_config() noexcept;
int clock_init() noexcept;
std::uint32_t get_sysclk_hz() noexcept;
std::uint32_t get_hclk_hz() noexcept;
std::uint32_t get_pll1q_hz() noexcept;

} // namespace jihad::boards::mpilot_h753
