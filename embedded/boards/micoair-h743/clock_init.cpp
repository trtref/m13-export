// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/clock_init.cpp — Clock tree bring-up.
// @req SR-BRD-005, SR-BRD-013, SR-BRD-MICOAIR-H743-001
//
// SYSCLK target: 480 MHz (STM32H743 max with VOS0 + VOS-boost).
// Source:        HSE 8 MHz crystal on the MicoAir H743 PCB.
// PLL1:          M=1, N=120, P=2 → SYSCLK = 8/1*120/2 = 480 MHz
//                M=1, N=120, Q=4 → 240 MHz (SDMMC)
//                M=1, N=120, R=8 → 120 MHz (debug trace)
// Peripheral divs: AHB=/2 (240 MHz), APB1..4 = /2 (120 MHz).
// FDCAN kernel:  HSE directly = 8 MHz (D2CCIP1R.FDCANSEL=00).
//
// Note vs pixhawk-6x: same final SYSCLK (480 MHz) but different PLL math —
//   Pixhawk: HSE=16 MHz, N=60 → VCO = 960 MHz
//   MicoAir: HSE=8  MHz, N=120 → VCO = 960 MHz (identical VCO!)
// The peripheral dividers and FLASH wait states are therefore identical;
// only the PLL multiplier differs. This is the entire reason JIHAD can
// share the same R2.4-Backends (FDCAN/I²C/SPI/UART/GPIO/PWM) across both
// boards without per-board backend forks — peripherals see the same
// 240/120 MHz feeds regardless of which crystal frequency feeds the PLL.
//
// PX4-REF (silicon datasheet, read-only):
//   <px4-vendor>/PX4-Autopilot/boards/micoair/h743/nuttx-config/include/board.h
//   (STM32_BOARD_XTAL=8000000, STM32_PLLCFG_PLL1{M,N} = DIVM1(1) | N1(120))
// JIHAD-authored clock_init() body — no PX4 source code copied.
// Provenance row: docs/system/PROVENANCE.md §3 row dated 2026-05-17.
//
// Host builds validate the clock configuration without MMIO. ARM builds call
// the production STM32H7 configurator; board/HIL measurement remains the
// physical-validation gate.

#include <cstdint>

#include "jihad/platform/stm32/clock.hpp"

namespace jihad::boards::micoair_h743 {

// ─────────────────────────────────────────────────────────────────────
// Clock-tree constants — single source of truth.
// Validated by tools/board_manifest_validator.py against board.yaml
// `clock_tree:` block (extension R3.15.7-ext-3 BSP↔MDB gate pattern).
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint32_t HSE_HZ           = 8'000'000u;        // ← differs from pixhawk-6x

inline constexpr uint32_t PLL1_M           = 1;       // PLLM divider
inline constexpr uint32_t PLL1_N           = 120;     // ← differs from pixhawk-6x (was 60)
inline constexpr uint32_t PLL1_P           = 2;       // PLL1P → SYSCLK
inline constexpr uint32_t PLL1_Q           = 4;       // PLL1Q → 240 MHz
inline constexpr uint32_t PLL1_R           = 8;       // PLL1R → 120 MHz

inline constexpr uint32_t PLL1_VCO_HZ      = (HSE_HZ / PLL1_M) * PLL1_N;   // 960 MHz (same VCO target as pixhawk-6x)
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

// Compile-time sanity asserts — the math MUST yield 480 MHz, identical
// to pixhawk-6x. The whole point of the per-board clock_init.cpp split
// is to absorb the HSE difference and present the same downstream
// frequencies to the rest of the system.
static_assert(SYSCLK_HZ == 480'000'000u,
              "MicoAir H743 PLL1 math must produce 480 MHz SYSCLK");
static_assert(PLL1Q_HZ  == 240'000'000u,
              "PLL1Q must produce 240 MHz for SDMMC");
static_assert(HCLK_HZ   == 240'000'000u,
              "HCLK (AXI bus) must be 240 MHz for the AXI_SRAM access window");
static_assert(PLL1_VCO_HZ == 960'000'000u,
              "PLL1 VCO must be 960 MHz — same as pixhawk-6x for peripheral feed parity");

// ─────────────────────────────────────────────────────────────────────
// FLASH wait states + AXI bus parameters — STM32H7 RM0433 §4.3 Table 17.
// At 240 MHz HCLK (VOS0), the H7 needs 4 wait states + 2 programming
// delay cycles. (Identical to pixhawk-6x — same HCLK, same silicon family.)
// ─────────────────────────────────────────────────────────────────────
inline constexpr uint32_t FLASH_LATENCY_WS   = 4;
inline constexpr uint32_t FLASH_PRG_DELAY    = 2;

// ─────────────────────────────────────────────────────────────────────
// Public: configure the clock tree. Must be called BEFORE any peripheral
// init. Returns 0 on success, non-zero HAL error code on failure
// (propagated to a hard fault during boot).
// @req SR-BRD-005, SR-BRD-MICOAIR-H743-001
// ─────────────────────────────────────────────────────────────────────
// Map the board clock constants onto the shared STM32H7 configurator
// (jihad::platform::stm32::clock — Rule #23). Identical to pixhawk-6x
// except HSE=8 MHz / N=120 and the PLL input range (8 MHz / M=1 →
// VCIRANGE 4..8 MHz). HIL-verify the input-range choice at the 8 MHz
// boundary in R2.2.6.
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
    cfg.pll_input_range  = ck::PllInputRange::Range4to8;   // 8 MHz PLL input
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

// @req SR-BRD-005, SR-BRD-MICOAIR-H743-001
int clock_init() noexcept
{
#if defined(__ARM_ARCH)
    // Flight build: drive the real clock tree via the shared configurator.
    // Register encodings + ready-bit timings verified on the bench in
    // R2.2.6 before flashing (Rule #2; MOCK_DEBT `clock-register-hil-pending`).
    namespace ck = platform::stm32::clock;
    ck::ClockTree clk;
    const ck::ClockStatus st = clk.configure(make_clock_config());
    return (st == ck::ClockStatus::Ok) ? 0 : (200 + static_cast<int>(st));
#else
    // Host build: no silicon. Configurator LOGIC + sequence are exercised
    // by embedded/platform/stm32/tests/test_stm32h7_clock.cpp.
    (void)make_clock_config();
    return 0;
#endif
}

// ─────────────────────────────────────────────────────────────────────
// Public: report the currently-configured SYSCLK in Hz.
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

}  // namespace jihad::boards::micoair_h743
