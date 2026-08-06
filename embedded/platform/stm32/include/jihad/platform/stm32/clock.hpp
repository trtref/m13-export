// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/clock.hpp
//
// @req SR-BRD-005, SR-BRD-013
//
// STM32H7 clock-tree configurator — JIHAD-authored, Layer 2.1 (hardware
// reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1 and
// `docs/system/PROVENANCE.md` §3. No source code is copied; the register
// addresses + bit-field layouts are silicon facts dictated by ST.
//
// PROVENANCE — silicon-datasheet references consulted (read-only):
//   * STM32H7 Reference Manual RM0433 §8 (RCC) + §6.8 (PWR VOS) +
//     §4.3.8 (FLASH_ACR latency / WRHIGHFREQ) + §12 (SYSCFG_PWRCR ODEN).
//     The authoritative spec for every constant below.
//   * PX4-Autopilot boards/px4/fmu-v6x/nuttx-config/include/board.h
//     (STM32_PLLCFG_PLL1{M,N,P,Q,R} block + 480 MHz / VOS0 + overdrive
//     target). Read as a datasheet — no code copied.
//   * A flight-proven STM32H753 reference (custom board, HSE=16 MHz,
//     ST-HAL `SystemClock_Config`) cross-checked the bring-up SEQUENCE
//     SHAPE (PWR supply -> VOS -> wait VOSRDY -> PLL -> FLASH latency ->
//     SYSCLK switch), the PLL input-range selection (VCIRANGE_3 for a
//     16 MHz PLL input) and PLLVCOSEL=WIDE. That reference runs at
//     400 MHz / VOS1 (no overdrive), so it does NOT cover the VOS0 + ODEN
//     step required for 480 MHz — that step follows PX4/RM0433 and is a
//     HIL-verification target (see note below).
//
// ──────────────────────────────────────────────────────────────────────
// HIL-verification status (Rule #2 — Hardware-First)
// ──────────────────────────────────────────────────────────────────────
// The LOGIC layer (`compute_registers`) + the MMIO sequence + the
// bounded ready-bit polls are host-tested in
// `embedded/platform/stm32/tests/test_stm32h7_clock.cpp`. The host tests
// verify (a) every register value against the documented RM0433 encoding,
// (b) the ordering invariants (FLASH latency BEFORE the SYSCLK switch;
// PLL configured BEFORE PLL1ON), and (c) fail-loud timeout behaviour.
//
// The exact silicon bit positions still require a logic-analyser pass on
// a real board before flashing production firmware — that is the R2.2.6
// HIL bench session, tracked in `docs/system/MOCK_DEBT.yaml`
// (`clock-register-hil-pending`). This file moves the clock bring-up from
// "empty stub" to "implemented + host-verified, HIL-pending".
//
// ──────────────────────────────────────────────────────────────────────
// Design contract (two layers — same split as iwdg.hpp / mpu.hpp)
// ──────────────────────────────────────────────────────────────────────
//
//   1. Pure LOGIC: `compute_registers(const ClockConfig&, ClockRegisters*)`
//      — converts a board's PLL/divider/voltage description into the raw
//      RCC/PWR/FLASH register values. No MMIO. Validates ranges and
//      returns false on a malformed config (Rule #13 fail-loud).
//
//   2. MMIO DRIVER: `class ClockTree` — wraps LOGIC + the boot sequence
//      behind injectable RegWriter/RegReader accessors. Host tests pass a
//      recording/simulating mock; the flight build uses the default
//      accessor that performs `*reinterpret_cast<volatile uint32_t*>`.
//      Every ready-bit poll is bounded (Rule #26 — Holzmann loop bounds)
//      and a timeout returns a distinct ClockStatus (Rule #13 fail-loud).
//
// This driver is shared by every STM32H7 board (Rule #23 — reusability):
// pixhawk-6x (HSE 16 MHz, N=60) and micoair-h743 (HSE 8 MHz, N=120) both
// feed it a board-specific `ClockConfig` and reach the same 960 MHz VCO /
// 480 MHz SYSCLK / 240 MHz HCLK operating point.

#pragma once

#include <cstdint>

namespace jihad::platform::stm32::clock {

// ──────────────────────────────────────────────────────────────────────
// Register addresses (STM32H7 RM0433). Absolute, like mpu.hpp.
// ──────────────────────────────────────────────────────────────────────

// RCC — Reset and Clock Control (RM0433 §8.7).
inline constexpr std::uint32_t kRccBase        = 0x58024400u;
inline constexpr std::uint32_t kRccCrAddr      = kRccBase + 0x00u;  // RCC_CR
inline constexpr std::uint32_t kRccCfgrAddr    = kRccBase + 0x10u;  // RCC_CFGR
inline constexpr std::uint32_t kRccD1cfgrAddr  = kRccBase + 0x18u;  // RCC_D1CFGR
inline constexpr std::uint32_t kRccD2cfgrAddr  = kRccBase + 0x1Cu;  // RCC_D2CFGR
inline constexpr std::uint32_t kRccD3cfgrAddr  = kRccBase + 0x20u;  // RCC_D3CFGR
inline constexpr std::uint32_t kRccPllckselrAddr = kRccBase + 0x28u;  // RCC_PLLCKSELR
inline constexpr std::uint32_t kRccPllcfgrAddr   = kRccBase + 0x2Cu;  // RCC_PLLCFGR
inline constexpr std::uint32_t kRccPll1divrAddr  = kRccBase + 0x30u;  // RCC_PLL1DIVR

// PWR — Power control (RM0433 §6.8).
inline constexpr std::uint32_t kPwrBase     = 0x58024800u;
inline constexpr std::uint32_t kPwrCr3Addr  = kPwrBase + 0x0Cu;  // PWR_CR3 (supply config)
inline constexpr std::uint32_t kPwrD3crAddr = kPwrBase + 0x18u;  // PWR_D3CR (VOS + VOSRDY)
inline constexpr std::uint32_t kPwrCsr1Addr = kPwrBase + 0x04u;  // PWR_CSR1 (ACTVOSRDY)

// FLASH — embedded flash interface (RM0433 §4.9.1).
inline constexpr std::uint32_t kFlashBase    = 0x52002000u;
inline constexpr std::uint32_t kFlashAcrAddr = kFlashBase + 0x00u;  // FLASH_ACR

// SYSCFG — system configuration (RM0433 §12.3). PWRCR.ODEN gates VOS0.
inline constexpr std::uint32_t kSyscfgBase     = 0x58000400u;
inline constexpr std::uint32_t kSyscfgPwrcrAddr = kSyscfgBase + 0x04u;  // SYSCFG_PWRCR

// ──────────────────────────────────────────────────────────────────────
// Bit fields (RM0433).
// ──────────────────────────────────────────────────────────────────────

// RCC_CR.
inline constexpr std::uint32_t kCrHseOn   = (1u << 16);
inline constexpr std::uint32_t kCrHseRdy  = (1u << 17);
inline constexpr std::uint32_t kCrPll1On  = (1u << 24);
inline constexpr std::uint32_t kCrPll1Rdy = (1u << 25);

// RCC_CFGR — system clock switch.
inline constexpr std::uint32_t kCfgrSwMask  = 0x7u;        // SW   [2:0]
inline constexpr std::uint32_t kCfgrSwsMask = 0x7u << 3;   // SWS  [5:3]
inline constexpr std::uint32_t kCfgrSwPll1  = 0x3u;        // SW = PLL1
inline constexpr std::uint32_t kCfgrSwsPll1 = 0x3u << 3;   // SWS = PLL1

// RCC_PLLCKSELR.
inline constexpr std::uint32_t kPllSrcShift   = 0u;        // PLLSRC [1:0]
inline constexpr std::uint32_t kPllSrcHse     = 0x2u;      // 0b10 = HSE
inline constexpr std::uint32_t kPllDivM1Shift = 4u;        // DIVM1 [9:4]

// RCC_PLLCFGR.
inline constexpr std::uint32_t kPllCfgrVcoselShift = 1u;   // PLL1VCOSEL bit 1 (0=wide)
inline constexpr std::uint32_t kPllCfgrRgeShift    = 2u;   // PLL1RGE [3:2]
inline constexpr std::uint32_t kPllCfgrDivP1En     = (1u << 16);
inline constexpr std::uint32_t kPllCfgrDivQ1En     = (1u << 17);
inline constexpr std::uint32_t kPllCfgrDivR1En     = (1u << 18);

// RCC_PLL1DIVR. Each field stores (divider − 1).
inline constexpr std::uint32_t kPll1DivrN1Shift = 0u;   // DIVN1 [8:0]
inline constexpr std::uint32_t kPll1DivrP1Shift = 9u;   // DIVP1 [15:9]
inline constexpr std::uint32_t kPll1DivrQ1Shift = 16u;  // DIVQ1 [22:16]
inline constexpr std::uint32_t kPll1DivrR1Shift = 24u;  // DIVR1 [30:24]

// RCC_D1CFGR / D2CFGR / D3CFGR.
inline constexpr std::uint32_t kD1cfgrHpreShift   = 0u;   // HPRE   [3:0]
inline constexpr std::uint32_t kD1cfgrD1ppreShift = 4u;   // D1PPRE [6:4] (APB3)
inline constexpr std::uint32_t kD2cfgrD2ppre1Shift = 4u;  // D2PPRE1 [6:4] (APB1)
inline constexpr std::uint32_t kD2cfgrD2ppre2Shift = 8u;  // D2PPRE2 [10:8] (APB2)
inline constexpr std::uint32_t kD3cfgrD3ppreShift = 4u;   // D3PPRE [6:4] (APB4)

// PWR_D3CR.
inline constexpr std::uint32_t kD3crVosShift = 14u;        // VOS [15:14]
inline constexpr std::uint32_t kD3crVosMask  = 0x3u << 14;
inline constexpr std::uint32_t kD3crVosRdy   = (1u << 13); // VOSRDY

// PWR_CR3 — supply configuration. LDOEN selects the internal LDO.
inline constexpr std::uint32_t kCr3LdoEn = (1u << 1);

// PWR_CSR1 — ACTVOSRDY confirms the overdrive (VOS0) transition.
inline constexpr std::uint32_t kCsr1ActVosRdy = (1u << 13);

// SYSCFG_PWRCR.ODEN — enables the VOS0 overdrive (480 MHz path).
inline constexpr std::uint32_t kPwrcrOden = (1u << 0);

// FLASH_ACR.
inline constexpr std::uint32_t kAcrLatencyShift    = 0u;   // LATENCY    [3:0]
inline constexpr std::uint32_t kAcrLatencyMask     = 0xFu;
inline constexpr std::uint32_t kAcrWrHighFreqShift = 4u;   // WRHIGHFREQ [5:4]

// ──────────────────────────────────────────────────────────────────────
// Encoded bus-divider values (RM0433 §8.7.6/.7/.8).
//   HPRE  (AHB): 0b1000=/2, 0b1001=/4, 0b1010=/8 ...
//   xPPRE (APB): 0b100=/2,  0b101=/4,  0b110=/8 ...
// We model only the dividers JIHAD uses today (/1 and /2). Adding more is
// a single enum entry (Rule #24 — extensible).
// ──────────────────────────────────────────────────────────────────────
enum class AhbDiv : std::uint8_t { Div1 = 0x0u, Div2 = 0x8u };
enum class ApbDiv : std::uint8_t { Div1 = 0x0u, Div2 = 0x4u };

// PLL1 input-frequency range (PLLCFGR.PLL1RGE, RM0433 §8.7.10).
//   The value selected MUST match the actual HSE/M PLL input frequency.
//   A 16 MHz PLL input → Range8to16; an 8 MHz input → Range4to8.
enum class PllInputRange : std::uint8_t {
    Range1to2  = 0x0u,
    Range2to4  = 0x1u,
    Range4to8  = 0x2u,
    Range8to16 = 0x3u,
};

// PLL1 VCO range (PLLCFGR.PLL1VCOSEL). Wide covers our 960 MHz VCO.
enum class PllVco : std::uint8_t { Wide = 0u, Medium = 1u };

// Voltage scaling (PWR_D3CR.VOS, RM0433 §6.8.6). On rev-V STM32H743/753,
// Scale0 (480 MHz) is Scale1 + the SYSCFG ODEN overdrive (`overdrive`
// flag below); the VOS field encoding for Scale0 and Scale1 is identical
// (0b11) — overdrive is what distinguishes them.
enum class VoltageScale : std::uint8_t {
    Scale3 = 0x1u,   // VOS = 0b01
    Scale2 = 0x2u,   // VOS = 0b10
    Scale1 = 0x3u,   // VOS = 0b11
    Scale0 = 0x3u,   // VOS = 0b11 + overdrive (see ClockConfig.overdrive)
};

// ──────────────────────────────────────────────────────────────────────
// Board-supplied clock description.
// ──────────────────────────────────────────────────────────────────────
struct ClockConfig {
    std::uint32_t hse_hz = 0;        // crystal frequency (documentation /
                                     // cross-check; not written to a reg)

    // PLL1 dividers: VCO = hse_hz / m * n ; SYSCLK = VCO / p.
    std::uint16_t pll_m = 0;         // 1 .. 63
    std::uint16_t pll_n = 0;         // 4 .. 512
    std::uint16_t pll_p = 0;         // even (or 1); 1 .. 128
    std::uint16_t pll_q = 0;         // 1 .. 128
    std::uint16_t pll_r = 0;         // 1 .. 128

    PllInputRange pll_input_range = PllInputRange::Range8to16;
    PllVco        pll_vco         = PllVco::Wide;

    AhbDiv ahb_div  = AhbDiv::Div2;  // HCLK  = SYSCLK / 2
    ApbDiv apb1_div = ApbDiv::Div2;  // PCLK1
    ApbDiv apb2_div = ApbDiv::Div2;  // PCLK2
    ApbDiv apb3_div = ApbDiv::Div2;  // PCLK3 (D1PPRE)
    ApbDiv apb4_div = ApbDiv::Div2;  // PCLK4 (D3PPRE)

    VoltageScale  voltage_scale = VoltageScale::Scale0;
    bool          overdrive     = true;   // set SYSCFG ODEN for VOS0/480 MHz

    std::uint8_t  flash_latency_ws = 4;   // FLASH_ACR.LATENCY wait states
    std::uint8_t  flash_wrhighfreq = 2;   // FLASH_ACR.WRHIGHFREQ prog delay
};

// ──────────────────────────────────────────────────────────────────────
// Raw register values produced by the LOGIC layer.
// ──────────────────────────────────────────────────────────────────────
struct ClockRegisters {
    std::uint32_t pllckselr = 0;   // RCC_PLLCKSELR (PLLSRC + DIVM1)
    std::uint32_t pllcfgr   = 0;   // RCC_PLLCFGR   (RGE + VCOSEL + DIVxEN)
    std::uint32_t pll1divr  = 0;   // RCC_PLL1DIVR  (N1/P1/Q1/R1)
    std::uint32_t d1cfgr    = 0;   // RCC_D1CFGR    (HPRE + D1PPRE)
    std::uint32_t d2cfgr    = 0;   // RCC_D2CFGR    (D2PPRE1 + D2PPRE2)
    std::uint32_t d3cfgr    = 0;   // RCC_D3CFGR    (D3PPRE)
    std::uint32_t flash_acr = 0;   // FLASH_ACR     (LATENCY + WRHIGHFREQ)
    std::uint32_t d3cr_vos  = 0;   // PWR_D3CR VOS field, pre-shifted into [15:14]
};

// Validate + encode `cfg` into raw register values. Returns false (and
// leaves *out unchanged) on a malformed config (Rule #13 fail-loud):
//   * out == nullptr
//   * pll_m == 0 or pll_m > 63
//   * pll_n < 4 or pll_n > 512
//   * pll_p / pll_q / pll_r == 0 or > 128
//   * flash_latency_ws > 15 (FLASH_ACR.LATENCY is 4 bits)
bool compute_registers(const ClockConfig& cfg, ClockRegisters* out) noexcept;

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer
// ──────────────────────────────────────────────────────────────────────

using RegWriter = void (*)(std::uint32_t addr, std::uint32_t value, void* user);
using RegReader = std::uint32_t (*)(std::uint32_t addr, void* user);

// Max ready-bit poll iterations before declaring a timeout (Rule #26 —
// every loop is statically bounded). At ~480 MHz a few thousand spins is
// far longer than any real RCC ready latency (HSE startup ≈ ms, PLL lock
// ≈ µs); this constant is a safety ceiling, not a tuned delay.
inline constexpr std::uint32_t kMaxPollIterations = 100000u;

// Outcome of configure(). CLOSED-ENUM (Rule #24): adding a status requires
// updating every `switch` over ClockStatus (currently only the board
// clock_init() error-code mapping + the test). Rationale: the boot path
// must map each failure to a distinct LED/return code; a new failure mode
// is an architectural change, not a casual extension.
enum class ClockStatus : std::uint8_t {
    Ok          = 0,
    BadConfig   = 1,   // compute_registers rejected the ClockConfig
    VosTimeout  = 2,   // PWR_D3CR.VOSRDY never asserted
    OverdriveTimeout = 3,  // PWR_CSR1.ACTVOSRDY never asserted (VOS0)
    HseTimeout  = 4,   // RCC_CR.HSERDY never asserted
    Pll1Timeout = 5,   // RCC_CR.PLL1RDY never asserted
    SwsTimeout  = 6,   // RCC_CFGR.SWS never switched to PLL1
};

class ClockTree {
public:
    // Construct with optional MMIO accessors. If `writer == nullptr` the
    // driver falls back to the real STM32 MMIO accessor (compiled in only
    // under JIHAD_HAL_STM32 + __ARM_ARCH). Host tests MUST inject a mock.
    explicit ClockTree(RegWriter writer = nullptr,
                       RegReader reader = nullptr,
                       void*     user   = nullptr) noexcept;

    // Run the full clock-tree bring-up sequence (boot-time, called once):
    //   1. PWR supply (LDO) + voltage scale (+ overdrive for VOS0)
    //   2. wait VOSRDY (+ ACTVOSRDY when overdrive)
    //   3. HSE on -> wait HSERDY
    //   4. program PLL1 (PLLCKSELR / PLLCFGR / PLL1DIVR)
    //   5. PLL1 on -> wait PLL1RDY
    //   6. FLASH latency (BEFORE the SYSCLK switch — else the core
    //      fetches garbage after the switch)
    //   7. bus dividers (D1/D2/D3CFGR)
    //   8. switch SYSCLK to PLL1 -> wait SWS == PLL1
    //
    // Returns ClockStatus::Ok on success, or the first failure encountered
    // (Rule #13 fail-loud — no silent fall-through).
    ClockStatus configure(const ClockConfig& cfg) noexcept;

    // The encoded register values from the last successful configure()
    // (for telemetry + cross-checking). Zeroed before the first call.
    const ClockRegisters& registers() const noexcept { return regs_; }

private:
    void          write_reg(std::uint32_t addr, std::uint32_t value) noexcept;
    std::uint32_t read_reg(std::uint32_t addr) noexcept;

    // Bounded poll: spin until (read(addr) & mask) == mask, up to
    // kMaxPollIterations. Returns true on success, false on timeout.
    // Use for single-bit ready flags (VOSRDY / HSERDY / PLL1RDY / ...).
    bool wait_bit_set(std::uint32_t addr, std::uint32_t mask) noexcept;

    // Bounded poll: spin until (read(addr) & mask) == expected, up to
    // kMaxPollIterations. Use for multi-bit field equality (e.g. SWS,
    // where the field must equal exactly PLL1 — not just have its bits
    // set). Returns true on success, false on timeout.
    bool wait_field_eq(std::uint32_t addr, std::uint32_t mask,
                       std::uint32_t expected) noexcept;

    RegWriter      writer_;
    RegReader      reader_;
    void*          user_;
    ClockRegisters regs_;
};

}  // namespace jihad::platform::stm32::clock
