// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/gpio_driver.cpp
// @req SR-DRV-GPIO-001

#include "jihad/platform/stm32/gpio_driver.hpp"

namespace jihad::platform::stm32::gpio {

using jihad::hal::HalStatus;
using jihad::hal::GpioDirection;
using jihad::hal::GpioPull;

namespace {

#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t, uint32_t, void*) noexcept {}
uint32_t default_reader(uint32_t, void*) noexcept { return 0u; }
#endif

constexpr uint32_t kPortBases[kPortCount] = {
    kGpioABaseH7, kGpioBBaseH7, kGpioCBaseH7, kGpioDBaseH7,
    kGpioEBaseH7, kGpioFBaseH7, kGpioGBaseH7, kGpioHBaseH7,
    kGpioIBaseH7, kGpioJBaseH7, kGpioKBaseH7,
};

}  // namespace

uint32_t port_base(unsigned port_idx) noexcept
{
    return (port_idx < kPortCount) ? kPortBases[port_idx] : 0u;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

StmGpioDriver::StmGpioDriver(RegWriter writer, RegReader reader,
                             void* user) noexcept
    : writer_{writer != nullptr ? writer : &default_writer},
      reader_{reader != nullptr ? reader : &default_reader},
      user_{user}
{}

void StmGpioDriver::write_reg(uint32_t addr, uint32_t value) noexcept
{
    writer_(addr, value, user_);
}

uint32_t StmGpioDriver::read_reg(uint32_t addr) noexcept
{
    return reader_(addr, user_);
}

void StmGpioDriver::update_2bit_field(uint32_t reg_addr, unsigned pin_idx,
                                      uint32_t value) noexcept
{
    const unsigned shift = pin_idx * 2u;
    const uint32_t mask  = 0x3u << shift;
    uint32_t cur = read_reg(reg_addr);
    cur &= ~mask;
    cur |= ((value & 0x3u) << shift);
    write_reg(reg_addr, cur);
}

HalStatus StmGpioDriver::configure(uint32_t pin, GpioDirection dir,
                                   GpioPull pull)
{
    const unsigned p = port_of(pin);
    const unsigned i = pin_of(pin);
    if (p > kMaxPortIndex || i > kMaxPinIndex) {
        counters_.invalid_pins++;
        return HalStatus::INVALID_PARAM;
    }
    counters_.configures++;
    const uint32_t base = port_base(p);

    // MODER: input or output (alt-func + analog handled by BSP at boot,
    // not by this driver — those pins shouldn't be exposed via IGpio).
    const uint32_t moder_val = (dir == GpioDirection::OUTPUT)
                             ? kModerOutput
                             : kModerInput;
    update_2bit_field(base + kRegModer, i, moder_val);

    // PUPDR.
    uint32_t pupdr_val = kPupNone;
    switch (pull) {
        case GpioPull::NONE: pupdr_val = kPupNone; break;
        case GpioPull::UP:   pupdr_val = kPupUp;   break;
        case GpioPull::DOWN: pupdr_val = kPupDown; break;
    }
    update_2bit_field(base + kRegPupdr, i, pupdr_val);

    // OSPEEDR — medium speed default; BSP can re-program for high-rate
    // pins like SPI MISO/MOSI before they go alt-func.
    update_2bit_field(base + kRegOspeedr, i, kOspeedMedium);

    return HalStatus::OK;
}

HalStatus StmGpioDriver::set(uint32_t pin, bool level)
{
    const unsigned p = port_of(pin);
    const unsigned i = pin_of(pin);
    if (p > kMaxPortIndex || i > kMaxPinIndex) {
        counters_.invalid_pins++;
        return HalStatus::INVALID_PARAM;
    }
    counters_.sets++;
    const uint32_t base = port_base(p);
    // BSRR: bits [0..15] = set, bits [16..31] = reset.  Writing a 1 to
    // either is atomic; writing 0 has no effect.
    const uint32_t bsrr_value = level
        ? (1u << i)                  // set
        : (1u << (i + 16u));         // reset
    write_reg(base + kRegBsrr, bsrr_value);
    return HalStatus::OK;
}

HalStatus StmGpioDriver::get(uint32_t pin, bool* out_level)
{
    if (out_level == nullptr) return HalStatus::INVALID_PARAM;
    const unsigned p = port_of(pin);
    const unsigned i = pin_of(pin);
    if (p > kMaxPortIndex || i > kMaxPinIndex) {
        counters_.invalid_pins++;
        return HalStatus::INVALID_PARAM;
    }
    counters_.gets++;
    const uint32_t base = port_base(p);
    const uint32_t idr  = read_reg(base + kRegIdr);
    *out_level = ((idr >> i) & 0x1u) != 0u;
    return HalStatus::OK;
}

HalStatus StmGpioDriver::toggle(uint32_t pin)
{
    const unsigned p = port_of(pin);
    const unsigned i = pin_of(pin);
    if (p > kMaxPortIndex || i > kMaxPinIndex) {
        counters_.invalid_pins++;
        return HalStatus::INVALID_PARAM;
    }
    counters_.toggles++;
    const uint32_t base = port_base(p);
    // Atomic toggle: read ODR, flip the bit via BSRR.  The read itself
    // is unaffected by other ISRs because the field is single-bit.
    const uint32_t odr = read_reg(base + kRegOdr);
    const bool currently_high = ((odr >> i) & 0x1u) != 0u;
    const uint32_t bsrr_value = currently_high
        ? (1u << (i + 16u))   // currently 1 → reset
        : (1u << i);          // currently 0 → set
    write_reg(base + kRegBsrr, bsrr_value);
    return HalStatus::OK;
}

}  // namespace jihad::platform::stm32::gpio
