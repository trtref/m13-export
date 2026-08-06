// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/clock_init.cpp — Clock tree bring-up.
// @req SR-BRD-005, SR-BRD-013
//
// SYSCLK target: 400 MHz (STM32H753, VOS1 — NO overdrive needed).
// Source:        HSE 16 MHz crystal on the custom Badr3 PCB.
// PLL1:          M=2, N=100, P=2 → SYSCLK = 16/2*100/2 = 400 MHz
//                M=2, N=100, Q=10 → 80 MHz (FDCAN kernel clock)
//                M=2, N=100, R=2  → 400 MHz (trace)
// Peripheral divs: AHB=/2 (200 MHz HCLK), APB1..4 = /2 (100 MHz).
//
// Note vs pixhawk-6x / micoair-h743: those reach 480 MHz / VOS0 +
// overdrive (VCO 960 MHz). Badr3 runs the conservative 400 MHz / VOS1
// point (VCO 800 MHz, no overdrive). The shared STM32H7 clock
// configurator (jihad::platform::stm32::clock) already documents THIS
// exact 753 reference in its PROVENANCE note — see clock.hpp.
//
// PROVENANCE (silicon datasheet, read-only): the operator's STM32CubeIDE
// project RCC block (DIVM1=2, DIVN1=100, DIVQ1=10, HSE=16 MHz,
// SYSCLK=400 MHz) in OC753RS-Badr3All_v1.1.ioc + Core/Src/config.cpp.
// JIHAD-authored clock_init() body — no source code copied.
//
// Status: constants + make_clock_config() are authored and host-verified
// (compile-time static_assert + board clock test). Real silicon register
// bit-position confirmation is the same HIL gate as the other H7 boards
// (PENDING_PLAN.md J-R2.1-BADR3). Host build returns 0.

#include <cstdint>

#include "jihad/platform/stm32/clock.hpp"

namespace jihad::boards::badr3_h753 {

// ─────────────────────────────────────────────────────────────────────
// Clock-tree constants — single source of truth (cross-checked against
// board.yaml `clock_tree:` block).
// ─────────────────────────────────────────────────────────────────────
inline constexpr std::uint32_t HSE_HZ      = 16'000'000u;

inline constexpr std::uint32_t PLL1_M      = 2;       // DIVM1 → 8 MHz PLL input
inline constexpr std::uint32_t PLL1_N      = 100;     // DIVN1 → 800 MHz VCO
inline constexpr std::uint32_t PLL1_P      = 2;       // PLL1P → SYSCLK = 400 MHz
inline constexpr std::uint32_t PLL1_Q      = 10;      // PLL1Q → 80 MHz (FDCAN)
inline constexpr std::uint32_t PLL1_R      = 2;       // PLL1R → 400 MHz (trace)

inline constexpr std::uint32_t PLL1_VCO_HZ = (HSE_HZ / PLL1_M) * PLL1_N;   // 800 MHz
inline constexpr std::uint32_t SYSCLK_HZ   = PLL1_VCO_HZ / PLL1_P;         // 400 MHz
inline constexpr std::uint32_t PLL1Q_HZ    = PLL1_VCO_HZ / PLL1_Q;         // 80 MHz
inline constexpr std::uint32_t PLL1R_HZ    = PLL1_VCO_HZ / PLL1_R;         // 400 MHz

inline constexpr std::uint32_t AHB_DIV     = 2;
inline constexpr std::uint32_t APB_DIV     = 2;

inline constexpr std::uint32_t HCLK_HZ     = SYSCLK_HZ / AHB_DIV;          // 200 MHz (D1)
inline constexpr std::uint32_t PCLK1_HZ    = HCLK_HZ   / APB_DIV;          // 100 MHz
inline constexpr std::uint32_t PCLK2_HZ    = HCLK_HZ   / APB_DIV;          // 100 MHz
inline constexpr std::uint32_t PCLK3_HZ    = HCLK_HZ   / APB_DIV;          // 100 MHz
inline constexpr std::uint32_t PCLK4_HZ    = HCLK_HZ   / APB_DIV;          // 100 MHz

// Compile-time sanity asserts — the PLL math MUST yield the Badr3
// 400 MHz / 200 MHz / 80 MHz operating point.
static_assert(PLL1_VCO_HZ == 800'000'000u,
              "Badr3 H753 PLL1 VCO must be 800 MHz (16/2*100)");
static_assert(SYSCLK_HZ == 400'000'000u,
              "Badr3 H753 PLL1 math must produce 400 MHz SYSCLK");
static_assert(HCLK_HZ == 200'000'000u,
              "HCLK (AXI bus) must be 200 MHz at AHB=/2");
static_assert(PLL1Q_HZ == 80'000'000u,
              "PLL1Q must produce 80 MHz for the FDCAN kernel clock");

// ─────────────────────────────────────────────────────────────────────
// FLASH wait states + AXI parameters — STM32H7 RM0433 §4.3.8 Table 17.
// At 200 MHz HCLK with VOS1 (140 < HCLK ≤ 210 MHz) the H7 needs 2 wait
// states + WRHIGHFREQ = 2. (Differs from pixhawk-6x/micoair which run
// 240 MHz HCLK / VOS0 → 4 WS.)
// ─────────────────────────────────────────────────────────────────────
inline constexpr std::uint32_t FLASH_LATENCY_WS = 2;
inline constexpr std::uint32_t FLASH_PRG_DELAY  = 2;

// ─────────────────────────────────────────────────────────────────────
// Map the board clock constants onto the shared STM32H7 configurator
// (Rule #23). Differs from pixhawk-6x/micoair only in HSE/N math, the
// 8 MHz PLL input range, VOS1 (no overdrive), and 2 FLASH wait states.
// @req SR-BRD-005
// ─────────────────────────────────────────────────────────────────────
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
    cfg.pll_vco          = ck::PllVco::Wide;               // 800 MHz VCO
    cfg.ahb_div          = ck::AhbDiv::Div2;               // HCLK = 200 MHz
    cfg.apb1_div         = ck::ApbDiv::Div2;
    cfg.apb2_div         = ck::ApbDiv::Div2;
    cfg.apb3_div         = ck::ApbDiv::Div2;
    cfg.apb4_div         = ck::ApbDiv::Div2;
    cfg.voltage_scale    = ck::VoltageScale::Scale1;       // 400 MHz — no overdrive
    cfg.overdrive        = false;                          // VOS1, ODEN not needed
    cfg.flash_latency_ws = static_cast<std::uint8_t>(FLASH_LATENCY_WS);
    cfg.flash_wrhighfreq = static_cast<std::uint8_t>(FLASH_PRG_DELAY);
    return cfg;
}

// @req SR-BRD-005
int clock_init() noexcept
{
#if defined(__ARM_ARCH)
    // Flight build: drive the real clock tree via the shared configurator.
    // Register encodings + ready-bit timings verified on the bench before
    // flashing (Rule #2; PENDING_PLAN.md J-R2.1-BADR3).
    namespace ck = platform::stm32::clock;
    ck::ClockTree clk;
    const ck::ClockStatus st = clk.configure(make_clock_config());
    return (st == ck::ClockStatus::Ok) ? 0 : (200 + static_cast<int>(st));
#else
    // Host build: no silicon. Configurator LOGIC + sequence are exercised
    // by embedded/platform/stm32/tests/test_stm32h7_clock.cpp and the
    // board clock test.
    (void)make_clock_config();
    return 0;
#endif
}

std::uint32_t get_sysclk_hz() noexcept { return SYSCLK_HZ; }
std::uint32_t get_hclk_hz()   noexcept { return HCLK_HZ; }
std::uint32_t get_pll1q_hz()  noexcept { return PLL1Q_HZ; }

}  // namespace jihad::boards::badr3_h753
