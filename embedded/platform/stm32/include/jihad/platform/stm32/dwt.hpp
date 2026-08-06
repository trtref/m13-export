// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/dwt.hpp
//
// @req SR-RT-WCET-DWT-001
//
// Cortex-M Data Watchpoint and Trace (DWT) cycle-counter driver —
// JIHAD-authored, Layer 2.1 (hardware reference) per
// `docs/system/PX4_LEVERAGE.md` v2 §2.1 (PX4 / NuttX read as silicon
// datasheet only; no source code copied).
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/armv7-m/dwt.h`
//       — register map for DWT block: `DWT_BASE = 0xE0001000`,
//         `DWT_CTRL = +0x0000`, `DWT_CYCCNT = +0x0004`,
//         `DWT_LAR = +0x0FB0`, lock-access magic `0xC5ACCE55`.
//         Same constants are RE-DERIVED here from ARMv7-M ARM §C1.8
//         rather than copied. (NuttX is Apache-2.0 — license-compatible —
//         but JIHAD policy: hand-author DAL-B+ safety primitives so the
//         reviewer has a single audit surface.)
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/armv7-m/arm_perf.c`
//       — initialisation sequence: set `NVIC_DEMCR.TRCENA` (bit 24),
//         write `0xC5ACCE55` to `ITM_LAR/DWT_LAR`, set
//         `DWT_CTRL.CYCCNTENA` (bit 0). JIHAD `Dwt::enable()` mirrors
//         the same 3-step sequence in the same order; the LOGIC layer
//         exposes the conversion math (cycles ↔ µs ↔ ns) tested in
//         exhaustive isolation.
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/src/px4/stm/stm32_common/
//      board_critmon/board_critmon.c`
//       — PX4-side critmon module that consumes `DWT_CYCCNT` for
//         per-task execution-time measurement. JIHAD's
//         `WcetTraceTable` (SR-RT-WCET-TRACE-001) is the analogous
//         consumer for the FreeRTOS port.
//   * ARM Architecture Reference Manual ARMv7-M §C1.8 + §C1.10 —
//         DWT specification + DEMCR layout.
//   * ARM Cortex-M7 Devices Generic User Guide DDI0489 §10 — DWT
//         register descriptions.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract
// ──────────────────────────────────────────────────────────────────────
//
// This header exposes TWO layers (same shape as `iwdg.hpp` / `mpu.hpp` /
// `fault_dump.hpp`):
//
//   1. Pure LOGIC: `compute_us_from_cycles()` / `compute_cycles_from_us()`
//      / `CycleSpan` — wraparound-safe cycle math + cycle ↔ time
//      conversion. No MMIO. Exhaustively GTest-covered on host.
//
//   2. MMIO DRIVER: `class Dwt` — enables the cycle counter via the
//      DEMCR/LAR/CTRL three-step sequence, reads CYCCNT, and exposes
//      lifetime bookkeeping (`enables`, `disables`, `resets`, `reads`).
//      Host tests inject a mock `RegWriter`/`RegReader` pair that
//      records the (addr, value) sequence; flight builds use the
//      default accessor that performs `*reinterpret_cast<volatile uint32_t*>`.
//
// ──────────────────────────────────────────────────────────────────────
// DWT hardware facts (ARMv7-M ARM §C1.8 + Cortex-M7 DDI0489 §10)
// ──────────────────────────────────────────────────────────────────────
//
// * `DWT_CYCCNT` is a 32-bit free-running counter clocked at the same
//   rate as the CPU.  At 480 MHz (STM32H7 max) it wraps every
//   2^32 / 480e6 ≈ 8.95 s.  Production callers MUST compute deltas
//   using unsigned subtraction (which is wraparound-safe by the C++
//   standard for unsigned integer arithmetic — §6.9.1/4) and
//   re-snapshot at least once per wrap window.
//
// * Three-step enable sequence:
//     CoreDebug->DEMCR |= TRCENA            (enable trace subsystem)
//     DWT->LAR = 0xC5ACCE55                 (unlock DWT for write)
//     DWT->CTRL |= CYCCNTENA                (start cycle counter)
//
//   On debugger-attached boots, DEMCR.TRCENA may already be set and
//   the LAR may already grant access; the sequence is idempotent.
//
// * Register addresses (Cortex-M private peripheral bus):
//     DWT base   = 0xE0001000
//     DWT_CTRL   = base + 0x0000   (R/W)
//     DWT_CYCCNT = base + 0x0004   (R/W, but writes are usually 0)
//     DWT_LAR    = base + 0x0FB0   (W/O — Lock Access)
//     DEMCR      = 0xE000EDFC      (R/W — Debug Exception & Monitor)
//
// * Bit fields:
//     DEMCR.TRCENA       = bit 24
//     DWT_CTRL.CYCCNTENA = bit  0
//     DWT_LAR_ACCESS     = 0xC5ACCE55 (any other value = revoke)

#pragma once

#include <cstdint>

namespace jihad::platform::stm32::dwt {

// ──────────────────────────────────────────────────────────────────────
// Register-level constants (re-derived from ARMv7-M ARM §C1.8)
// ──────────────────────────────────────────────────────────────────────

// DWT block base address on every Cortex-M3/M4/M7/M33 SoC.
constexpr uint32_t kDwtBase = 0xE0001000u;

// Register offsets within the DWT block.
constexpr uint32_t kCtrlOffset   = 0x000u;   // DWT_CTRL
constexpr uint32_t kCyccntOffset = 0x004u;   // DWT_CYCCNT
constexpr uint32_t kLarOffset    = 0xFB0u;   // DWT_LAR

// Debug Exception and Monitor Control Register (System Control Block).
// Not part of the DWT block but required to enable trace subsystem.
constexpr uint32_t kDemcrAddr = 0xE000EDFCu;

// Bit masks.
constexpr uint32_t kDemcrTrcena      = (1u << 24);   // enable trace
constexpr uint32_t kCtrlCyccntena    = (1u << 0);    // enable cycle counter

// Lock Access magic — any other value revokes write access.
constexpr uint32_t kLarAccessMagic   = 0xC5ACCE55u;

// Nominal CPU clock for STM32H743 at full PLL.  Callers MUST override
// when the real silicon runs at a different frequency (RM0433 §8.5).
constexpr uint32_t kCpuHzH743Nominal = 480'000'000u;

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC layer — cycle math
// ──────────────────────────────────────────────────────────────────────

// Convert a cycle count to microseconds at the given CPU frequency.
// Uses 64-bit intermediate math so a 32-bit `cycles` × 1'000'000 does
// not overflow (max product = 2^32 × 10^6 ≈ 4.3e15 ≪ 2^64).
//
// Returns 0 when `cpu_hz == 0` so the helper is safe to call with an
// uninitialised driver.
constexpr uint64_t compute_us_from_cycles(uint32_t cycles,
                                          uint32_t cpu_hz) noexcept {
    if (cpu_hz == 0u) return 0u;
    return (static_cast<uint64_t>(cycles) * 1'000'000ull)
           / static_cast<uint64_t>(cpu_hz);
}

// Convert a cycle count to nanoseconds.  Same overflow guarantees;
// nanosecond precision matters at 480 MHz where one cycle ≈ 2.08 ns.
constexpr uint64_t compute_ns_from_cycles(uint32_t cycles,
                                          uint32_t cpu_hz) noexcept {
    if (cpu_hz == 0u) return 0u;
    return (static_cast<uint64_t>(cycles) * 1'000'000'000ull)
           / static_cast<uint64_t>(cpu_hz);
}

// Reverse direction — caller asks "how many cycles fit in X µs at this
// clock?".  Truncates toward zero (caller may need to round up for
// budgets).  Returns 0 when `cpu_hz == 0` or `us == 0`.
constexpr uint32_t compute_cycles_from_us(uint64_t us,
                                          uint32_t cpu_hz) noexcept {
    if (cpu_hz == 0u || us == 0u) return 0u;
    const uint64_t product = us * static_cast<uint64_t>(cpu_hz);
    const uint64_t cycles  = product / 1'000'000ull;
    if (cycles > 0xFFFFFFFFull) return 0xFFFFFFFFu;   // saturate, never wrap
    return static_cast<uint32_t>(cycles);
}

// CycleSpan — captures a (begin, end) pair of CYCCNT snapshots and
// computes the wraparound-safe delta.  CYCCNT is 32-bit and wraps
// every ~8.95 s at 480 MHz; callers measuring intervals shorter than
// the wrap period get a correct unsigned delta even when `end < begin`
// in the integer sense (which means the counter wrapped once).
//
// Intervals longer than one wrap (≈ 8.95 s) cannot be disambiguated
// from CYCCNT alone — the consumer (`WcetTraceTable`, `WcetMonitor`)
// MUST poll often enough to never miss a wrap.  At 1 Hz polling the
// wrap is detected statistically; at 50 Hz health task polling the
// wrap is impossible to miss (8.95 s / 0.02 s = 447 polls per wrap).
struct CycleSpan {
    uint32_t begin_cycles = 0u;
    uint32_t end_cycles   = 0u;

    // Wraparound-safe delta using unsigned subtraction.  At most one
    // wrap is assumed; the result fits in 32 bits.
    constexpr uint32_t delta_cycles() const noexcept {
        return end_cycles - begin_cycles;
    }

    // True if the integer comparison `end < begin` holds — meaning
    // exactly one CYCCNT wrap happened during the span.  Useful for
    // telemetry / sanity tests.  Not an error indication.
    constexpr bool wrapped_once() const noexcept {
        return end_cycles < begin_cycles;
    }

    // Convenience: delta directly in microseconds at `cpu_hz`.
    constexpr uint64_t delta_us(uint32_t cpu_hz) const noexcept {
        return compute_us_from_cycles(delta_cycles(), cpu_hz);
    }

    // Convenience: delta directly in nanoseconds.
    constexpr uint64_t delta_ns(uint32_t cpu_hz) const noexcept {
        return compute_ns_from_cycles(delta_cycles(), cpu_hz);
    }
};

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer
// ──────────────────────────────────────────────────────────────────────

// Injectable accessors — host tests pass mocks that record (addr,
// value) pairs in a vector; flight builds pass `nullptr` (which falls
// back to the real `volatile uint32_t*` MMIO accessor, compiled in
// only under `JIHAD_HAL_STM32`).
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

// Bookkeeping snapshot.
struct Stats {
    uint64_t enables  = 0u;   // successful `enable()` calls
    uint64_t disables = 0u;   // successful `disable()` calls
    uint64_t resets   = 0u;   // `reset_cycles()` calls
    uint64_t reads    = 0u;   // `cycles()` calls (telemetry)
    uint32_t cpu_hz   = 0u;   // active CPU frequency
    bool     enabled  = false;
};

class Dwt {
public:
    // Construct with optional MMIO accessors.  If `writer == nullptr`,
    // the driver falls back to the real STM32 MMIO accessor (compiled
    // in only under `JIHAD_HAL_STM32`).  Host tests MUST pass a mock.
    //
    // `dwt_base` defaults to the standard `0xE0001000`.  Override only
    // for unusual Cortex-M variants (none observed in the JIHAD board
    // catalog — Pixhawk 6X / Nucleo-H743 / CUAV X7+ / ARK V6X all use
    // the standard base).
    //
    // `demcr_addr` defaults to `0xE000EDFC`.  Override only for SCB
    // variants (Cortex-M3 vs M7 differ in non-essential bits but not
    // in the TRCENA bit position).
    Dwt(uint32_t  cpu_hz     = kCpuHzH743Nominal,
        uint32_t  dwt_base   = kDwtBase,
        uint32_t  demcr_addr = kDemcrAddr,
        RegWriter writer     = nullptr,
        RegReader reader     = nullptr,
        void*     user       = nullptr) noexcept;

    // Three-step enable sequence:
    //   1. DEMCR.TRCENA := 1
    //   2. DWT_LAR      := 0xC5ACCE55  (unlock)
    //   3. DWT_CYCCNT   := 0           (reset)
    //   4. DWT_CTRL.CYCCNTENA := 1
    //
    // Returns false when `cpu_hz_ == 0` (configuration error — caller
    // forgot to specify the running CPU frequency).  Idempotent —
    // subsequent calls just bump the `enables` counter.
    bool enable() noexcept;

    // Clear DWT_CTRL.CYCCNTENA.  DEMCR.TRCENA is left alone (other
    // trace consumers like ITM may still need it).  Idempotent.
    void disable() noexcept;

    // Read the current 32-bit cycle count.  Exactly one volatile MMIO
    // read on hardware; on host the mock returns whatever value was
    // last installed via `host_set_cyccnt()` (see RegReader mock).
    // Safe from any context including ISRs (noexcept, allocation-free,
    // no critical section).
    uint32_t cycles() noexcept;

    // Zero DWT_CYCCNT.  Caller usually clears at the start of a long
    // measurement window so the wrap horizon is freshly reset.
    void reset_cycles() noexcept;

    // Inspect bookkeeping.  Available even before `enable()` (returns
    // zeros + `enabled=false`).
    Stats stats() const noexcept;

    // Tell the driver about a new CPU frequency (e.g. after PLL
    // reconfiguration).  Does NOT touch the counter — the next
    // `cycles()` still returns the running count; downstream consumers
    // use the new `cpu_hz` for their conversion.
    void set_cpu_hz(uint32_t cpu_hz) noexcept;
    uint32_t cpu_hz() const noexcept { return cpu_hz_; }

    bool is_enabled() const noexcept { return stats_.enabled; }

private:
    void     write_reg(uint32_t addr, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t addr) noexcept;

    uint32_t  cpu_hz_;
    uint32_t  dwt_base_;
    uint32_t  demcr_addr_;
    RegWriter writer_;
    RegReader reader_;
    void*     user_;

    Stats     stats_;
};

}  // namespace jihad::platform::stm32::dwt
