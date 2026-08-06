// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/dwt.cpp
// @req SR-RT-WCET-DWT-001
//
// Cortex-M DWT cycle-counter driver implementation — see dwt.hpp for
// the full contract + PROVENANCE block.

#include "jihad/platform/stm32/dwt.hpp"

namespace jihad::platform::stm32::dwt {

namespace {

// Default real-MMIO writer/reader.  Compiled in only when the toolchain
// is targeting STM32 — on host builds the symbols are inert stubs that
// MUST NOT be reached (any host caller MUST inject a mock; reaching
// these on host is a programming error in the test fixture).
#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t /*addr*/, uint32_t /*value*/, void* /*user*/) noexcept {
    /* no-op on host; flight build provides real MMIO writer */
}
uint32_t default_reader(uint32_t /*addr*/, void* /*user*/) noexcept {
    return 0u;
}
#endif

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

Dwt::Dwt(uint32_t  cpu_hz,
        uint32_t  dwt_base,
        uint32_t  demcr_addr,
        RegWriter writer,
        RegReader reader,
        void*     user) noexcept
    : cpu_hz_(cpu_hz),
      dwt_base_(dwt_base),
      demcr_addr_(demcr_addr),
      writer_(writer != nullptr ? writer : &default_writer),
      reader_(reader != nullptr ? reader : &default_reader),
      user_(user),
      stats_()
{
    stats_.cpu_hz = cpu_hz_;
}

void Dwt::write_reg(uint32_t addr, uint32_t value) noexcept
{
    writer_(addr, value, user_);
}

uint32_t Dwt::read_reg(uint32_t addr) noexcept
{
    return reader_(addr, user_);
}

bool Dwt::enable() noexcept
{
    if (cpu_hz_ == 0u) {
        // Configuration error — refuse to enable a counter the caller
        // cannot interpret.  Bookkeeping unchanged.
        return false;
    }

    // 1. Enable trace subsystem (DEMCR.TRCENA).  Read-modify-write so
    //    we do not clobber other DEMCR bits (MON_EN, VC_HARDERR, etc.)
    //    that a debugger or fault handler may have set.
    const uint32_t demcr = read_reg(demcr_addr_);
    write_reg(demcr_addr_, demcr | kDemcrTrcena);

    // 2. Unlock DWT registers (Cortex-M7 only enforces the lock; M3/M4
    //    ignore the write but the magic is harmless there).
    write_reg(dwt_base_ + kLarOffset, kLarAccessMagic);

    // 3. Zero CYCCNT so the next read starts from a known state.
    write_reg(dwt_base_ + kCyccntOffset, 0u);

    // 4. Set CYCCNTENA in DWT_CTRL.  Read-modify-write so the existing
    //    DWT comparator + sampling configuration is preserved.
    const uint32_t ctrl = read_reg(dwt_base_ + kCtrlOffset);
    write_reg(dwt_base_ + kCtrlOffset, ctrl | kCtrlCyccntena);

    stats_.enables++;
    stats_.enabled = true;
    return true;
}

void Dwt::disable() noexcept
{
    // Clear CYCCNTENA only — leave DEMCR.TRCENA alone so other trace
    // consumers (ITM, ETM) keep working if they were active.
    const uint32_t ctrl = read_reg(dwt_base_ + kCtrlOffset);
    write_reg(dwt_base_ + kCtrlOffset, ctrl & ~kCtrlCyccntena);

    stats_.disables++;
    stats_.enabled = false;
}

uint32_t Dwt::cycles() noexcept
{
    const uint32_t value = read_reg(dwt_base_ + kCyccntOffset);
    stats_.reads++;
    return value;
}

void Dwt::reset_cycles() noexcept
{
    write_reg(dwt_base_ + kCyccntOffset, 0u);
    stats_.resets++;
}

Stats Dwt::stats() const noexcept
{
    return stats_;
}

void Dwt::set_cpu_hz(uint32_t cpu_hz) noexcept
{
    cpu_hz_       = cpu_hz;
    stats_.cpu_hz = cpu_hz;
}

}  // namespace jihad::platform::stm32::dwt
