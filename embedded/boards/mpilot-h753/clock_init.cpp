// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// mPilot H753 clock-tree bring-up.
// @req SR-BRD-005 SR-BRD-013 SR-BRD-MPILOT-H753-001

#include "clock_init.hpp"

namespace jihad::boards::mpilot_h753 {

platform::stm32::clock::ClockConfig make_clock_config() noexcept {
  namespace ck = platform::stm32::clock;
  ck::ClockConfig cfg{};
  cfg.hse_hz = HSE_HZ;
  cfg.pll_m = static_cast<std::uint16_t>(PLL1_M);
  cfg.pll_n = static_cast<std::uint16_t>(PLL1_N);
  cfg.pll_p = static_cast<std::uint16_t>(PLL1_P);
  cfg.pll_q = static_cast<std::uint16_t>(PLL1_Q);
  cfg.pll_r = static_cast<std::uint16_t>(PLL1_R);
  cfg.pll_input_range = ck::PllInputRange::Range8to16;
  cfg.pll_vco = ck::PllVco::Wide;
  cfg.ahb_div = ck::AhbDiv::Div2;
  cfg.apb1_div = ck::ApbDiv::Div2;
  cfg.apb2_div = ck::ApbDiv::Div2;
  cfg.apb3_div = ck::ApbDiv::Div2;
  cfg.apb4_div = ck::ApbDiv::Div2;
  cfg.voltage_scale = ck::VoltageScale::Scale0;
  cfg.overdrive = true;
  cfg.flash_latency_ws = 4U;
  cfg.flash_wrhighfreq = 2U;
  return cfg;
}

int clock_init() noexcept {
#if defined(__ARM_ARCH)
  platform::stm32::clock::ClockTree clock{};
  const auto status = clock.configure(make_clock_config());
  return status == platform::stm32::clock::ClockStatus::Ok
             ? 0
             : 200 + static_cast<int>(status);
#else
  (void)make_clock_config();
  return 0;
#endif
}

std::uint32_t get_sysclk_hz() noexcept { return SYSCLK_HZ; }
std::uint32_t get_hclk_hz() noexcept { return HCLK_HZ; }
std::uint32_t get_pll1q_hz() noexcept { return PLL1Q_HZ; }

} // namespace jihad::boards::mpilot_h753
