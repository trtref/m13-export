// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/gpio_driver.hpp
//
// @req SR-DRV-GPIO-001
//
// STM32H7 GPIO MMIO driver — JIHAD-authored Layer 2.1 backend that
// satisfies `jihad::hal::IGpio`.  Closes the production gap for:
//
//   * Pyro arming GPIO            (R2.5 — DAL-A interlock layered on top
//                                   via COTS arm switch in series; the
//                                   GPIO is just the «software armed»
//                                   indicator the BSP toggles)
//   * Status LEDs                 (heartbeat, fault, armed, etc.)
//   * Arm-switch sense input      (read external arm signal)
//   * Sensor DRDY / IRQ pins      (data-ready inputs from IMU / baro;
//                                   edge interrupts deferred to
//                                   R2.4-Backends-ext)
//   * Safety-button input         (Pixhawk safety switch)
//   * SPI-NSS lines               (used by `StmSpiDriver` via the
//                                   CsToggler callback the BSP wires
//                                   to a fixed pin)
//
// Pin encoding scheme (caller-side)
//   The IGpio API takes a single `uint32_t pin`.  We pack (port, pin#)
//   into the same word:
//       bits [3:0]   pin index 0..15
//       bits [7:4]   port index 0..10  (A=0, B=1, ..., K=10)
//   Helper macros `make_pin(port, idx)` produce these.  This mirrors
//   the existing `LinuxGpio` packing convention so drivers can address
//   pins identically across backends.
//
// Scope (R2.4-Backends — Phase R2.4-Backends, B.6)
//   * `configure(pin, dir, pull)`: program MODER (input/output) + PUPDR
//     (pull config) + OSPEEDR (medium speed by default) + OTYPER kept
//     at 0 (push-pull). Open-drain mode + alternate-function muxing
//     are out of scope (peripheral CMakeLists assumes alt-func is set
//     by the BSP at boot for the SPI/UART/I²C/CAN pins).
//   * `set(pin, level)`: BSRR atomic write — bit 0..15 sets, bit 16..31
//     resets.  Race-free against ISRs.
//   * `get(pin, *out_level)`: IDR read.
//   * `toggle(pin)`: read IDR, write opposite via BSRR.
//   * `register_interrupt`: deferred to R2.4-Backends-ext (NVIC + EXTI
//     plumbing belongs with the IRQ subsystem).
//
// Provenance: STM32H7 RM0433 §8.4 (GPIO register map): MODER, OTYPER,
// OSPEEDR, PUPDR, IDR, ODR, BSRR, LCKR, AFR[2].

#pragma once

#include "hal/i_gpio.hpp"

#include <cstdint>

namespace jihad::platform::stm32::gpio {

// ──────────────────────────────────────────────────────────────────────
// GPIO port base addresses (STM32H7 RM0433 §1.4.2).  Pixhawk 6X uses
// ports A..K depending on the board variant.
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kGpioABaseH7 = 0x58020000u;
constexpr uint32_t kGpioBBaseH7 = 0x58020400u;
constexpr uint32_t kGpioCBaseH7 = 0x58020800u;
constexpr uint32_t kGpioDBaseH7 = 0x58020C00u;
constexpr uint32_t kGpioEBaseH7 = 0x58021000u;
constexpr uint32_t kGpioFBaseH7 = 0x58021400u;
constexpr uint32_t kGpioGBaseH7 = 0x58021800u;
constexpr uint32_t kGpioHBaseH7 = 0x58021C00u;
constexpr uint32_t kGpioIBaseH7 = 0x58022000u;
constexpr uint32_t kGpioJBaseH7 = 0x58022400u;
constexpr uint32_t kGpioKBaseH7 = 0x58022800u;

constexpr unsigned kPortCount      = 11;
constexpr unsigned kPinsPerPort    = 16;
constexpr unsigned kMaxPortIndex   = 10;   // K
constexpr unsigned kMaxPinIndex    = 15;

// ──────────────────────────────────────────────────────────────────────
// Register offsets within a GPIO port (RM0433 §8.4.1).
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t kRegModer   = 0x00u;
constexpr uint32_t kRegOtyper  = 0x04u;
constexpr uint32_t kRegOspeedr = 0x08u;
constexpr uint32_t kRegPupdr   = 0x0Cu;
constexpr uint32_t kRegIdr     = 0x10u;
constexpr uint32_t kRegOdr     = 0x14u;
constexpr uint32_t kRegBsrr    = 0x18u;

// MODER bit values (2 bits per pin).
constexpr uint32_t kModerInput  = 0x0u;
constexpr uint32_t kModerOutput = 0x1u;
constexpr uint32_t kModerAlt    = 0x2u;
constexpr uint32_t kModerAnalog = 0x3u;

// OSPEEDR bit values (2 bits per pin).
constexpr uint32_t kOspeedLow      = 0x0u;
constexpr uint32_t kOspeedMedium   = 0x1u;
constexpr uint32_t kOspeedHigh     = 0x2u;
constexpr uint32_t kOspeedVeryHigh = 0x3u;

// PUPDR bit values (2 bits per pin).
constexpr uint32_t kPupNone = 0x0u;
constexpr uint32_t kPupUp   = 0x1u;
constexpr uint32_t kPupDown = 0x2u;

// ──────────────────────────────────────────────────────────────────────
// Pin packing — port (4 bits) | index (4 bits)
// ──────────────────────────────────────────────────────────────────────
constexpr uint32_t make_pin(unsigned port_idx, unsigned pin_idx) noexcept
{
    return ((port_idx & 0xFu) << 4) | (pin_idx & 0xFu);
}

constexpr unsigned port_of(uint32_t packed) noexcept
{
    return (packed >> 4) & 0xFu;
}

constexpr unsigned pin_of(uint32_t packed) noexcept
{
    return packed & 0xFu;
}

// Convert a packed pin id to its GPIO port base address.
uint32_t port_base(unsigned port_idx) noexcept;

// ──────────────────────────────────────────────────────────────────────
// MMIO accessors
// ──────────────────────────────────────────────────────────────────────
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

struct Counters {
    uint32_t configures   {0};
    uint32_t sets         {0};
    uint32_t gets         {0};
    uint32_t toggles      {0};
    uint32_t invalid_pins {0};
};

class StmGpioDriver final : public jihad::hal::IGpio {
public:
    StmGpioDriver(RegWriter writer = nullptr,
                  RegReader reader = nullptr,
                  void*     user   = nullptr) noexcept;

    ~StmGpioDriver() override = default;

    // ── IGpio contract ────────────────────────────────────────────
    jihad::hal::HalStatus configure(uint32_t pin,
                                    jihad::hal::GpioDirection dir,
                                    jihad::hal::GpioPull pull) override;
    jihad::hal::HalStatus set(uint32_t pin, bool level) override;
    jihad::hal::HalStatus get(uint32_t pin, bool* out_level) override;
    jihad::hal::HalStatus toggle(uint32_t pin) override;

    jihad::hal::HalStatus register_interrupt(uint32_t /*pin*/,
                                             jihad::hal::GpioEdge /*edge*/,
                                             jihad::hal::GpioCallback /*cb*/,
                                             void* /*user_data*/) override
    {
        // Deferred to R2.4-Backends-ext (NVIC + EXTI plumbing).
        return jihad::hal::HalStatus::NOT_SUPPORTED;
    }

    jihad::hal::HalStatus unregister_interrupt(uint32_t /*pin*/) override
    {
        return jihad::hal::HalStatus::NOT_SUPPORTED;
    }

    const char* name() const override { return "stm32h7-gpio"; }

    // ── Telemetry / test helpers ──────────────────────────────────
    const Counters& counters() const noexcept { return counters_; }

private:
    void     write_reg(uint32_t addr, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t addr) noexcept;

    // Read-modify-write a 2-bit field (MODER / OSPEEDR / PUPDR).
    void update_2bit_field(uint32_t reg_addr, unsigned pin_idx,
                           uint32_t value) noexcept;

    RegWriter writer_;
    RegReader reader_;
    void*     user_;
    Counters  counters_{};
};

}  // namespace jihad::platform::stm32::gpio
