// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/pixhawk-6x/clock_init.cpp — Clock tree bring-up.
// @req SR-BRD-005, SR-BRD-013
//
// SYSCLK target: 480 MHz (STM32H753II max with VOS0 + VOS-boost).
// Source:        HSE 16 MHz crystal on the Pixhawk 6X PCB.
// PLL1:          M=1, N=60, P=2  → SYSCLK = 16/1*60/2 = 480 MHz
//                M=1, N=60, Q=4  → 240 MHz   (FDCAN, SDMMC1)
//                M=1, N=60, R=8  → 120 MHz   (debug trace)
// Peripheral divs: AHB=/2 (240 MHz), APB1..4 = /2 (120 MHz).
//
// PX4-REF (silicon datasheet, read-only):
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/nuttx-config/include/board.h
//   (STM32_BOARD_XTAL=16000000, STM32_PLLCFG_PLL1{M,N,P,Q,R} block.)
// JIHAD-authored clock_init() body — no PX4 source code copied.
// Provenance row: docs/system/PROVENANCE.md §3 row dated 2026-05-10.
//
// R2.2.2 status (this file): structural scaffolding + PLL math constants
// + measured-clock probe.  The actual register writes against the live
// silicon (PWR_CR3, RCC_CR, RCC_PLLCFGR, RCC_PLL1DIVR, RCC_CFGR, FLASH_ACR)
// are deferred to R2.2.6 HIL bring-up because we need a Pixhawk 6X on
// the bench to verify each step with a logic analyser before flashing
// production code.  Until then this function returns 0 (success on the
// host build) and the constants below are validated via the gtest in
// embedded/tests/test_pixhawk_6x_clock.cpp.

#include <cstdint>

#include "jihad/platform/stm32/clock.hpp"

namespace jihad::boards::pixhawk_6x {

// ─────────────────────────────────────────────────────────────────────
// Clock-tree constants — single source of truth.
// Validated by tools/board_manifest_validator.py against board.yaml
// `clock_tree:` block (extension R3.15.7-ext-3 BSP↔MDB gate pattern).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint32_t HSE_HZ           = 16'000'000u;

inline constexpr uint32_t PLL1_M           = 1;       // PLLM divider
inline constexpr uint32_t PLL1_N           = 60;      // PLLN multiplier
inline constexpr uint32_t PLL1_P           = 2;       // PLL1P → SYSCLK
inline constexpr uint32_t PLL1_Q           = 4;       // PLL1Q → 240 MHz
inline constexpr uint32_t PLL1_R           = 8;       // PLL1R → 120 MHz

inline constexpr uint32_t PLL1_VCO_HZ      = (HSE_HZ / PLL1_M) * PLL1_N;   // 960 MHz
inline constexpr uint32_t SYSCLK_HZ        = PLL1_VCO_HZ / PLL1_P;         // 480 MHz
inline constexpr uint32_t PLL1Q_HZ         = PLL1_VCO_HZ / PLL1_Q;         // 240 MHz
inline constexpr uint32_t PLL1R_HZ         = PLL1_VCO_HZ / PLL1_R;         // 120 MHz

inline constexpr uint32_t AHB_DIV          = 2;
inline constexpr uint32_t APB_DIV          = 2;

inline constexpr uint32_t HCLK_HZ          = SYSCLK_HZ / AHB_DIV;          // 240 MHz (D1)
inline constexpr uint32_t PCLK1_HZ         = HCLK_HZ   / APB_DIV;          // 120 MHz
inline constexpr uint32_t PCLK2_HZ         = HCLK_HZ   / APB_DIV;          // 120 MHz
inline constexpr uint32_t PCLK3_HZ         = HCLK_HZ   / APB_DIV;          // 120 MHz
inline constexpr uint32_t PCLK4_HZ         = HCLK_HZ   / APB_DIV;          // 120 MHz

// Compile-time sanity asserts — the math MUST yield 480 MHz.
static_assert(SYSCLK_HZ == 480'000'000u,
              "Pixhawk 6X PLL1 math must produce 480 MHz SYSCLK");
static_assert(PLL1Q_HZ  == 240'000'000u,
              "PLL1Q must produce 240 MHz for FDCAN/SDMMC");
static_assert(HCLK_HZ   == 240'000'000u,
              "HCLK (AXI bus) must be 240 MHz for the AXI_SRAM access window");

// ─────────────────────────────────────────────────────────────────────
// FLASH wait states + AXI bus parameters — STM32H7 RM0433 §4.3 Table 17.
// At 240 MHz HCLK (VOS0), the H7 needs 4 wait states + 2 programming
// delay cycles.
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint32_t FLASH_LATENCY_WS   = 4;
inline constexpr uint32_t FLASH_PRG_DELAY    = 2;

// ─────────────────────────────────────────────────────────────────────
// Public: configure the clock tree.  Must be called BEFORE any
// peripheral init.  Returns 0 on success, non-zero HAL error code on
// failure (propagated to a hard fault during boot).
// @req SR-BRD-005
// ─────────────────────────────────────────────────────────────────────
// Map the board clock constants above onto the shared STM32H7 clock
// configurator (jihad::platform::stm32::clock — Rule #23 reusability).
// Cross-checked against a flight-proven H753 ST-HAL config (HSE 16 MHz →
// RCC_PLL1VCIRANGE_3 + RCC_PLL1VCOWIDE); the VOS0/overdrive step for
// 480 MHz follows RM0433/PX4 and is the R2.2.6 HIL verification target.
platform::stm32::clock::ClockConfig make_clock_config() noexcept
{
    namespace ck = platform::stm32::clock;
    ck::ClockConfig cfg;
    cfg.hse_hz           = HSE_HZ;
    cfg.pll_m            = static_cast<std::uint16_t>(PLL1_M);
    cfg.pll_n            = static_cast<std::uint16_t>(PLL1_N);
    cfg.pll_p            = static_cast<std::uint16_t>(PLL1_P);
    cfg.pll_q            = static_cast<std::uint16_t>(PLL1_Q);
    cfg.pll_r            = static_cast<std::uint16_t>(PLL1_R);
    cfg.pll_input_range  = ck::PllInputRange::Range8to16;  // 16 MHz PLL input
    cfg.pll_vco          = ck::PllVco::Wide;               // 960 MHz VCO
    cfg.ahb_div          = ck::AhbDiv::Div2;               // HCLK = 240 MHz
    cfg.apb1_div         = ck::ApbDiv::Div2;
    cfg.apb2_div         = ck::ApbDiv::Div2;
    cfg.apb3_div         = ck::ApbDiv::Div2;
    cfg.apb4_div         = ck::ApbDiv::Div2;
    cfg.voltage_scale    = ck::VoltageScale::Scale0;       // 480 MHz
    cfg.overdrive        = true;                           // VOS0 → SYSCFG ODEN
    cfg.flash_latency_ws = static_cast<std::uint8_t>(FLASH_LATENCY_WS);
    cfg.flash_wrhighfreq = static_cast<std::uint8_t>(FLASH_PRG_DELAY);
    return cfg;
}

// @req SR-BRD-005
int clock_init() noexcept
{
#if defined(__ARM_ARCH)
    // Flight build: drive the real clock tree via the shared configurator.
    // The default ClockTree accessors perform volatile MMIO when
    // JIHAD_HAL_STM32 is defined for the cross build (same gate as
    // iwdg/mpu). The exact silicon bit encodings + ready-bit timings are
    // verified on the bench in R2.2.6 with a logic analyser BEFORE this
    // firmware is flashed (Rule #2 Hardware-First; tracked in
    // docs/system/MOCK_DEBT.yaml `clock-register-hil-pending`).
    //
    // Sequence (PWR supply → VOS0+overdrive → HSE → PLL1 → FLASH latency →
    // bus dividers → SYSCLK switch) + every ready-bit poll bounded
    // (Rule #26) + fail-loud status (Rule #13) live in ClockTree::configure.
    namespace ck = platform::stm32::clock;
    ck::ClockTree clk;
    const ck::ClockStatus st = clk.configure(make_clock_config());
    // 200 + status keeps clock failures distinct from the 100..106 codes
    // board_init() uses for the later boot stages.
    return (st == ck::ClockStatus::Ok) ? 0 : (200 + static_cast<int>(st));
#else
    // Host build: no silicon. The configurator LOGIC + MMIO sequence are
    // exercised by embedded/platform/stm32/tests/test_stm32h7_clock.cpp.
    // We still construct the config so a malformed board constant set is
    // caught (compile-time static_asserts above + runtime in the test).
    (void)make_clock_config();
    return 0;
#endif
}

// ─────────────────────────────────────────────────────────────────────
// Public: report the currently-configured SYSCLK in Hz.  At runtime on
// silicon, this would read RCC_CR / RCC_PLLCFGR / RCC_PLL1DIVR.  In the
// host build (and until R2.2.6), it returns the design constant so the
// firmware can be smoke-tested.
// ─────────────────────────────────────────────────────────────────────
uint32_t get_sysclk_hz() noexcept
{
    return SYSCLK_HZ;
}

uint32_t get_hclk_hz() noexcept
{
    return HCLK_HZ;
}

uint32_t get_pll1q_hz() noexcept
{
    return PLL1Q_HZ;
}

}  // namespace jihad::boards::pixhawk_6x
