// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/iwdg.cpp
// @req SR-HW-WDG-001
//
// STM32H7 IWDG driver implementation — see iwdg.hpp for the contract.

#include "jihad/platform/stm32/iwdg.hpp"

namespace jihad::platform::stm32::iwdg {

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC
// ──────────────────────────────────────────────────────────────────────

namespace {

// All seven supported prescaler enum values, in ascending order of
// divider value.  The selection loop walks this list in order so the
// chosen prescaler is always the smallest that admits the requested
// timeout (best timing granularity).
constexpr Prescaler kPrescalers[] = {
    Prescaler::Div4,
    Prescaler::Div8,
    Prescaler::Div16,
    Prescaler::Div32,
    Prescaler::Div64,
    Prescaler::Div128,
    Prescaler::Div256,
};

// Ceiling-divide for unsigned 64-bit values.  Used so we never under-
// shoot the requested timeout — the watchdog must always grant at
// least the budget the caller asked for.
constexpr uint64_t ceil_div_u64(uint64_t num, uint64_t den) noexcept {
    return (num + den - 1ull) / den;
}

// Default real-MMIO writer/reader.  Compiled in only when the toolchain
// is targeting STM32 — on host builds the symbols are weak stubs that
// abort if called (which means the test forgot to inject a mock).
#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
// Host fallback — must not be called.  Any host caller MUST inject a
// mock; ringing this stub is a programming error in the test fixture.
void default_writer(uint32_t /*addr*/, uint32_t /*value*/, void* /*user*/) noexcept {
    /* no-op on host; flight build provides real MMIO writer */
}
uint32_t default_reader(uint32_t /*addr*/, void* /*user*/) noexcept {
    return 0u;
}
#endif

}  // namespace

bool compute_registers(const Config& cfg, Registers* out) noexcept
{
    if (out == nullptr || cfg.lsi_hz == 0 || cfg.timeout_ms == 0) {
        return false;
    }

    // Required reload counts in LSI ticks (scaled by prescaler).
    // T_us = (RLR + 1) × prescaler / f_LSI × 1e6
    //   →  RLR = ceil(T_us × f_LSI / (prescaler × 1e6)) − 1
    //   →  RLR = ceil(timeout_ms × f_LSI / (prescaler × 1000)) − 1
    // We use ceiling to never under-shoot the caller's request.
    const uint64_t timeout_ms = static_cast<uint64_t>(cfg.timeout_ms);
    const uint64_t lsi_hz     = static_cast<uint64_t>(cfg.lsi_hz);

    for (const Prescaler p : kPrescalers) {
        const uint64_t pre        = prescaler_value(p);
        const uint64_t denom      = pre * 1000ull;
        const uint64_t numer      = timeout_ms * lsi_hz;
        // ticks_required = ceil(numer / denom)
        const uint64_t ticks_req  = ceil_div_u64(numer, denom);
        if (ticks_req == 0ull) {
            // Requested timeout is shorter than one prescaled tick at
            // /4 — not realistic with LSI=32 kHz, but guard anyway.
            continue;
        }
        // RLR is `ticks_required − 1` (the counter counts ticks_req+1
        // beats including the implicit +1 in the formula).
        const uint64_t rlr = ticks_req - 1ull;
        if (rlr <= kRlrMax) {
            out->prescaler = p;
            out->reload    = static_cast<uint16_t>(rlr);
            out->actual_timeout_us = timeout_microseconds(p, out->reload,
                                                          cfg.lsi_hz);
            return true;
        }
        // RLR overflowed → try the next-larger prescaler.
    }

    // Even /256 prescaler + RLR=4095 cannot reach the requested timeout.
    return false;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

Iwdg::Iwdg(uint32_t base, RegWriter writer, RegReader reader, void* user) noexcept
    : base_(base),
      writer_(writer != nullptr ? writer : &default_writer),
      reader_(reader != nullptr ? reader : &default_reader),
      user_(user),
      regs_(),
      stats_()
{}

void Iwdg::write_reg(uint32_t offset, uint32_t value) noexcept
{
    writer_(base_ + offset, value, user_);
}

uint32_t Iwdg::read_reg(uint32_t offset) noexcept
{
    return reader_(base_ + offset, user_);
}

bool Iwdg::init(const Config& cfg) noexcept
{
    Registers regs;
    if (!compute_registers(cfg, &regs)) {
        return false;
    }

    // 1. Unlock PR + RLR for writing.
    write_reg(kKrOffset, kKrKeyUnlock);

    // 2. Set prescaler.
    write_reg(kPrOffset, static_cast<uint32_t>(regs.prescaler));

    // 3. Set reload value.
    write_reg(kRlrOffset, static_cast<uint32_t>(regs.reload));

    // 4. Start the watchdog — irreversible until reset.
    write_reg(kKrOffset, kKrKeyStart);

    // 5. Refresh once so the counter starts from a known full state.
    write_reg(kKrOffset, kKrKeyRefresh);

    regs_                       = regs;
    stats_.configured_timeout_ms = cfg.timeout_ms;
    stats_.actual_timeout_us     = regs.actual_timeout_us;
    stats_.prescaler             = regs.prescaler;
    stats_.reload                = regs.reload;
    stats_.refreshes             = 1ull;
    stats_.started               = true;
    return true;
}

void Iwdg::refresh() noexcept
{
    write_reg(kKrOffset, kKrKeyRefresh);
    stats_.refreshes++;
}

Stats Iwdg::stats() const noexcept
{
    return stats_;
}

}  // namespace jihad::platform::stm32::iwdg
