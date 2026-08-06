// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/clock.cpp
// @req SR-BRD-005, SR-BRD-013
//
// STM32H7 clock-tree configurator implementation. See clock.hpp for the
// contract, the RM0433 provenance, and the HIL-verification status note.

#include "jihad/platform/stm32/clock.hpp"

namespace jihad::platform::stm32::clock {

// ──────────────────────────────────────────────────────────────────────
// Default real-MMIO accessors. Compiled in only when cross-compiling for
// STM32 — on host builds these are inert stubs (the test MUST inject a
// mock; a host caller of configure() without a mock will simply time out
// on the first ready-bit poll, which is the correct fail-loud behaviour).
// ──────────────────────────────────────────────────────────────────────
namespace {

#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(std::uint32_t addr, std::uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile std::uint32_t*>(addr) = value;
}
std::uint32_t default_reader(std::uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile std::uint32_t*>(addr);
}
#else
void default_writer(std::uint32_t /*addr*/, std::uint32_t /*value*/, void* /*user*/) noexcept {
    /* host build: no MMIO. Tests inject a mock accessor. */
}
std::uint32_t default_reader(std::uint32_t /*addr*/, void* /*user*/) noexcept {
    return 0u;
}
#endif

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC — config -> raw register values.
// ──────────────────────────────────────────────────────────────────────
bool compute_registers(const ClockConfig& cfg, ClockRegisters* out) noexcept {
    if (out == nullptr) {
        return false;
    }
    // Range checks (Rule #13 fail-loud — a bad PLL config must not be
    // silently truncated into a register field).
    if (cfg.pll_m == 0u || cfg.pll_m > 63u) {
        return false;
    }
    if (cfg.pll_n < 4u || cfg.pll_n > 512u) {
        return false;
    }
    if (cfg.pll_p == 0u || cfg.pll_p > 128u) {
        return false;
    }
    if (cfg.pll_q == 0u || cfg.pll_q > 128u) {
        return false;
    }
    if (cfg.pll_r == 0u || cfg.pll_r > 128u) {
        return false;
    }
    if (cfg.flash_latency_ws > kAcrLatencyMask) {
        return false;
    }

    const std::uint32_t m = cfg.pll_m;
    const std::uint32_t n = cfg.pll_n;
    const std::uint32_t p = cfg.pll_p;
    const std::uint32_t q = cfg.pll_q;
    const std::uint32_t r = cfg.pll_r;

    // RCC_PLLCKSELR: PLL source = HSE, DIVM1 = m.
    out->pllckselr = kPllSrcHse | (m << kPllDivM1Shift);

    // RCC_PLLCFGR: input range + VCO range + enable P/Q/R outputs.
    out->pllcfgr =
        (static_cast<std::uint32_t>(cfg.pll_input_range) << kPllCfgrRgeShift) |
        (static_cast<std::uint32_t>(cfg.pll_vco)        << kPllCfgrVcoselShift) |
        kPllCfgrDivP1En | kPllCfgrDivQ1En | kPllCfgrDivR1En;

    // RCC_PLL1DIVR: every field stores (divider − 1).
    out->pll1divr =
        ((n - 1u) << kPll1DivrN1Shift) |
        ((p - 1u) << kPll1DivrP1Shift) |
        ((q - 1u) << kPll1DivrQ1Shift) |
        ((r - 1u) << kPll1DivrR1Shift);

    // RCC_D1CFGR: AHB prescaler (HPRE) + APB3 prescaler (D1PPRE). D1CPRE
    // (CPU prescaler) stays /1 → field 0.
    out->d1cfgr =
        (static_cast<std::uint32_t>(cfg.ahb_div)  << kD1cfgrHpreShift) |
        (static_cast<std::uint32_t>(cfg.apb3_div) << kD1cfgrD1ppreShift);

    // RCC_D2CFGR: APB1 (D2PPRE1) + APB2 (D2PPRE2).
    out->d2cfgr =
        (static_cast<std::uint32_t>(cfg.apb1_div) << kD2cfgrD2ppre1Shift) |
        (static_cast<std::uint32_t>(cfg.apb2_div) << kD2cfgrD2ppre2Shift);

    // RCC_D3CFGR: APB4 (D3PPRE).
    out->d3cfgr =
        (static_cast<std::uint32_t>(cfg.apb4_div) << kD3cfgrD3ppreShift);

    // FLASH_ACR: wait states + programming-delay (WRHIGHFREQ).
    out->flash_acr =
        (static_cast<std::uint32_t>(cfg.flash_latency_ws) << kAcrLatencyShift) |
        (static_cast<std::uint32_t>(cfg.flash_wrhighfreq) << kAcrWrHighFreqShift);

    // PWR_D3CR VOS field, pre-shifted into [15:14]. (Scale0 == Scale1
    // encoding; overdrive is what distinguishes them — see configure().)
    out->d3cr_vos =
        (static_cast<std::uint32_t>(cfg.voltage_scale) & 0x3u) << kD3crVosShift;

    return true;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

ClockTree::ClockTree(RegWriter writer, RegReader reader, void* user) noexcept
    : writer_(writer != nullptr ? writer : &default_writer),
      reader_(reader != nullptr ? reader : &default_reader),
      user_(user),
      regs_() {}

void ClockTree::write_reg(std::uint32_t addr, std::uint32_t value) noexcept {
    writer_(addr, value, user_);
}

std::uint32_t ClockTree::read_reg(std::uint32_t addr) noexcept {
    return reader_(addr, user_);
}

bool ClockTree::wait_bit_set(std::uint32_t addr, std::uint32_t mask) noexcept {
    // Statically bounded poll (Rule #26 — no unbounded `while` in flight
    // code). Boot-time only (runs once before the scheduler starts), so a
    // busy-poll here is not a tick-hot-path blocking call.
    for (std::uint32_t i = 0; i < kMaxPollIterations; ++i) {
        if ((read_reg(addr) & mask) == mask) {
            return true;
        }
    }
    return false;
}

bool ClockTree::wait_field_eq(std::uint32_t addr, std::uint32_t mask,
                              std::uint32_t expected) noexcept {
    for (std::uint32_t i = 0; i < kMaxPollIterations; ++i) {
        if ((read_reg(addr) & mask) == expected) {
            return true;
        }
    }
    return false;
}

ClockStatus ClockTree::configure(const ClockConfig& cfg) noexcept {
    ClockRegisters regs;
    if (!compute_registers(cfg, &regs)) {
        return ClockStatus::BadConfig;
    }

    // 1. Supply config: select the internal LDO (PWR_CR3.LDOEN). Read-
    //    modify-write to preserve the reset-value supply bits.
    write_reg(kPwrCr3Addr, read_reg(kPwrCr3Addr) | kCr3LdoEn);

    // 2. Voltage scaling: program VOS field. For VOS0 (480 MHz) we also
    //    enable the SYSCFG overdrive (ODEN) — Scale0 and Scale1 share the
    //    same VOS encoding (0b11), overdrive is the differentiator.
    write_reg(kPwrD3crAddr,
              (read_reg(kPwrD3crAddr) & ~kD3crVosMask) | regs.d3cr_vos);
    if (cfg.overdrive) {
        write_reg(kSyscfgPwrcrAddr, read_reg(kSyscfgPwrcrAddr) | kPwrcrOden);
    }

    // 2b. Wait for the regulator to settle at the requested scale.
    if (!wait_bit_set(kPwrD3crAddr, kD3crVosRdy)) {
        return ClockStatus::VosTimeout;
    }
    if (cfg.overdrive) {
        if (!wait_bit_set(kPwrCsr1Addr, kCsr1ActVosRdy)) {
            return ClockStatus::OverdriveTimeout;
        }
    }

    // 3. Enable HSE and wait for it to stabilise.
    write_reg(kRccCrAddr, read_reg(kRccCrAddr) | kCrHseOn);
    if (!wait_bit_set(kRccCrAddr, kCrHseRdy)) {
        return ClockStatus::HseTimeout;
    }

    // 4. Program PLL1 (source/M, then ranges/enables, then dividers).
    //    PLL1 MUST be off here — it is (we have not set PLL1ON yet).
    write_reg(kRccPllckselrAddr, regs.pllckselr);
    write_reg(kRccPllcfgrAddr,   regs.pllcfgr);
    write_reg(kRccPll1divrAddr,  regs.pll1divr);

    // 5. Enable PLL1 and wait for lock.
    write_reg(kRccCrAddr, read_reg(kRccCrAddr) | kCrPll1On);
    if (!wait_bit_set(kRccCrAddr, kCrPll1Rdy)) {
        return ClockStatus::Pll1Timeout;
    }

    // 6. FLASH wait states — MUST be set BEFORE switching SYSCLK to the
    //    faster PLL output, otherwise the core fetches garbage from flash
    //    immediately after the switch (RM0433 §4.3.8).
    write_reg(kFlashAcrAddr, regs.flash_acr);

    // 7. Bus prescalers (AHB + APB1..4). Set before the switch so the
    //    peripheral domains never momentarily overclock.
    write_reg(kRccD1cfgrAddr, regs.d1cfgr);
    write_reg(kRccD2cfgrAddr, regs.d2cfgr);
    write_reg(kRccD3cfgrAddr, regs.d3cfgr);

    // 8. Switch SYSCLK to PLL1 and confirm via SWS.
    write_reg(kRccCfgrAddr,
              (read_reg(kRccCfgrAddr) & ~kCfgrSwMask) | kCfgrSwPll1);
    if (!wait_field_eq(kRccCfgrAddr, kCfgrSwsMask, kCfgrSwsPll1)) {
        return ClockStatus::SwsTimeout;
    }

    regs_ = regs;
    return ClockStatus::Ok;
}

}  // namespace jihad::platform::stm32::clock
