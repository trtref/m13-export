// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/iwdg.hpp
//
// @req SR-HW-WDG-001
//
// STM32H7 Independent Watchdog (IWDG) — JIHAD-authored, Layer 2.1
// (hardware reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1 row 5
// and `docs/system/PROVENANCE.md` §3 (no source code copied; PX4 read
// as silicon datasheet only).
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/src/drivers/drv_watchdog.h`
//       — public C surface: `watchdog_init()`, `watchdog_init_ex()`,
//         `watchdog_pet()`. JIHAD `Iwdg::init` / `Iwdg::refresh` mirror
//         this contract but in C++17 with an injectable RegWriter so
//         host GTest can verify the LOGIC without real MMIO.
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/src/px4/stm/stm32f7/
//      watchdog/iwdg.c`
//       — minimal driver: `putreg32(IWDG_KR_KEY_RELOAD, STM32_IWDG_KR)`
//         pattern + the four key values (0x5555 unlock, 0xAAAA refresh,
//         0xCCCC start, 0x0000 disable). Same key sequence is reused
//         here.
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/stm32h7/stm32_iwdg.c` + `hardware/stm32_wdg.h`
//       — RM0433 §44.4 register layout (KR/PR/RLR offsets, SR busy
//         bits, RLR 12-bit max, 7-step prescaler enum). The reload
//         calculation algorithm here is JIHAD-authored (ceil-div +
//         smallest-prescaler-first). NuttX itself is Apache-2.0 and
//         PX4 is BSD-3-Clause; both are compatible with Apache-2.0
//         outputs but JIHAD's policy (Rule #4 + DAL-A traceability)
//         is to hand-author the safety primitive so the DAL-A reviewer
//         has a single audit surface.
//   * STM32H7 Reference Manual RM0433 §44.4 — register map.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract
// ──────────────────────────────────────────────────────────────────────
//
// This header exposes TWO layers (see `embedded/platform/stm32/README.md`):
//
//   1. Pure LOGIC: `compute_iwdg_registers()` — calculates the optimal
//      (prescaler, reload-counter) pair for a given timeout request.
//      No MMIO. Pure function. Exhaustively GTest-covered on host.
//
//   2. MMIO DRIVER: `class Iwdg` — wraps LOGIC + the four IWDG_KR
//      key sequences (unlock / start / refresh) behind an injectable
//      `RegWriter` accessor. Host tests pass a mock accessor that
//      records the (addr, value) pairs; flight builds use the default
//      accessor that performs `*reinterpret_cast<volatile uint32_t*>`.
//
// ──────────────────────────────────────────────────────────────────────
// IWDG hardware facts (STM32H7 RM0433 §44.4)
// ──────────────────────────────────────────────────────────────────────
//
// * Clock: LSI (Low-Speed Internal RC), nominal 32 kHz (range 30–34 kHz).
// * Prescaler: enum of /4, /8, /16, /32, /64, /128, /256 (PR field 0..6).
// * Reload counter (RLR): 12-bit, 0 .. 4095.
// * Timeout: T = (RLR + 1) × prescaler / f_LSI
// * Range with f_LSI = 32 kHz:
//     min (PR=DIV4,   RLR=0):    125 µs
//     max (PR=DIV256, RLR=4095): 32.768 s
//
// * Key register sequence (KEY = 16-bit field):
//     IWDG_KR = 0x5555 → unlock PR + RLR
//     IWDG_PR = pr_field
//     IWDG_RLR = reload_value
//     IWDG_KR = 0xCCCC → start (one-way — cannot be disabled)
//     IWDG_KR = 0xAAAA → refresh (call before timeout each cycle)
//
// * Register addresses (STM32H7, IWDG1 instance):
//     IWDG1 base = 0x58004800
//     IWDG_KR   = base + 0x00
//     IWDG_PR   = base + 0x04
//     IWDG_RLR  = base + 0x08
//     IWDG_SR   = base + 0x0C (read-only status — busy bits)
//     IWDG_WINR = base + 0x10 (window — unused by JIHAD)

#pragma once

#include <cstdint>

namespace jihad::platform::stm32::iwdg {

// ──────────────────────────────────────────────────────────────────────
// Register-level constants (matched against PX4/NuttX + RM0433 §44.4)
// ──────────────────────────────────────────────────────────────────────

// IWDG1 base address on STM32H7.  STM32H7 dual-core variants additionally
// expose IWDG2 at 0x48004800; JIHAD targets the single-core H743 first.
constexpr uint32_t kIwdgBaseH7 = 0x58004800u;

constexpr uint32_t kKrOffset   = 0x00u;
constexpr uint32_t kPrOffset   = 0x04u;
constexpr uint32_t kRlrOffset  = 0x08u;
constexpr uint32_t kSrOffset   = 0x0Cu;

// IWDG_KR key values.  Datasheet RM0433 Table 528.
constexpr uint32_t kKrKeyUnlock  = 0x5555u;
constexpr uint32_t kKrKeyRefresh = 0xAAAAu;
constexpr uint32_t kKrKeyStart   = 0xCCCCu;

// IWDG_RLR field (12-bit).
constexpr uint32_t kRlrMax = 0x0FFFu;     // 4095 — the maximum reload

// IWDG_SR busy bits — set while a PR/RLR/WINR write is in progress.
constexpr uint32_t kSrPvu = (1u << 0);    // PR update in progress
constexpr uint32_t kSrRvu = (1u << 1);    // RLR update in progress
constexpr uint32_t kSrWvu = (1u << 2);    // WINR update in progress

// Nominal LSI frequency for STM32H7 (Hz). The actual silicon varies by
// ~±10 %; JIHAD's reload-calculation API accepts an override so the
// caller can pass the calibrated value when available.
constexpr uint32_t kLsiHzNominal = 32000u;

// ──────────────────────────────────────────────────────────────────────
// Prescaler enumeration
// ──────────────────────────────────────────────────────────────────────

enum class Prescaler : uint8_t {
    Div4   = 0,
    Div8   = 1,
    Div16  = 2,
    Div32  = 3,
    Div64  = 4,
    Div128 = 5,
    Div256 = 6,
};

// Convert prescaler enum to its numeric divider value.
constexpr uint32_t prescaler_value(Prescaler p) noexcept {
    switch (p) {
        case Prescaler::Div4:   return 4u;
        case Prescaler::Div8:   return 8u;
        case Prescaler::Div16:  return 16u;
        case Prescaler::Div32:  return 32u;
        case Prescaler::Div64:  return 64u;
        case Prescaler::Div128: return 128u;
        case Prescaler::Div256: return 256u;
    }
    return 0u;
}

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC layer — reload calculation
// ──────────────────────────────────────────────────────────────────────

// Request a watchdog timeout.  The implementation picks the smallest
// (prescaler, reload) pair that meets-or-exceeds the requested timeout;
// when an exact representation is not possible, the chosen pair is
// strictly >= requested (never < — under-shooting would mean the
// watchdog could fire before the deadline, an unsafe failure mode).
struct Config {
    uint32_t timeout_ms = 0;                 // requested watchdog timeout
    uint32_t lsi_hz     = kLsiHzNominal;     // measured LSI frequency
};

// Output of the calculation — the register values to program.
struct Registers {
    Prescaler prescaler          = Prescaler::Div4;
    uint16_t  reload             = 0;        // 0 .. 4095
    uint64_t  actual_timeout_us  = 0;        // exact realised timeout (µs)
};

// Compute the optimal register pair for the requested timeout.
//
// Returns true on success and writes the result through `out`.
// Returns false if:
//   * cfg.lsi_hz       == 0  (would divide by zero)
//   * cfg.timeout_ms   == 0  (degenerate — caller should disable
//                              the watchdog instead, not arm a 0-ms one)
//   * cfg.timeout_ms is larger than the maximum representable
//     timeout at /256 prescaler + 4095 reload (≈ 32 s @ 32 kHz LSI).
//
// On overflow, `*out` is left untouched.
//
// Selection rule: smallest prescaler that still permits a 12-bit reload
// to satisfy the request. Smaller prescaler = finer granularity =
// better timing precision for the chosen timeout.
bool compute_registers(const Config& cfg, Registers* out) noexcept;

// Convenience: compute the watchdog timeout (µs) that a given register
// pair would produce — the inverse of `compute_registers`.
constexpr uint64_t timeout_microseconds(Prescaler p, uint16_t reload,
                                        uint32_t lsi_hz) noexcept {
    return (static_cast<uint64_t>(reload) + 1u) * prescaler_value(p)
           * 1'000'000ull / static_cast<uint64_t>(lsi_hz);
}

// Maximum representable timeout (µs) for a given LSI frequency.
constexpr uint64_t max_timeout_microseconds(uint32_t lsi_hz) noexcept {
    return timeout_microseconds(Prescaler::Div256, static_cast<uint16_t>(kRlrMax),
                                lsi_hz);
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer
// ──────────────────────────────────────────────────────────────────────

// Injectable accessors so host tests can mock the MMIO surface without
// touching real STM32 registers.  Real flight build supplies the default
// accessors which do `*reinterpret_cast<volatile uint32_t*>`.
using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

struct Stats {
    uint64_t refreshes               = 0;    // total refresh() calls
    uint32_t configured_timeout_ms   = 0;
    uint64_t actual_timeout_us       = 0;
    Prescaler prescaler              = Prescaler::Div4;
    uint16_t  reload                 = 0;
    bool      started                = false;
};

class Iwdg {
public:
    // Construct with optional MMIO accessors.  If `writer == nullptr`,
    // the driver falls back to the real STM32 MMIO accessor (compiled
    // in only under `JIHAD_HAL_STM32`).  Host tests MUST pass a mock.
    Iwdg(uint32_t base    = kIwdgBaseH7,
         RegWriter writer = nullptr,
         RegReader reader = nullptr,
         void*     user   = nullptr) noexcept;

    // Configure the IWDG for the requested timeout, then start it.
    // After this returns true the watchdog is running and MUST be
    // refreshed at least every `cfg.timeout_ms` milliseconds.
    //
    // Returns false if the configuration is unachievable
    // (see `compute_registers`).  Once started, the IWDG cannot be
    // disabled — this is the STM32 hardware contract.
    bool init(const Config& cfg) noexcept;

    // Refresh ("pet") the watchdog — writes IWDG_KR = 0xAAAA.
    // Constant time, allocation-free, exception-free.  Safe from
    // any context, including ISRs.
    void refresh() noexcept;

    // Inspect the driver's bookkeeping.  Available even before init()
    // (returns zeroed Stats with `started=false`).
    Stats stats() const noexcept;

    // Re-export the chosen register pair for cross-checking + telemetry.
    const Registers& registers() const noexcept { return regs_; }

private:
    void write_reg(uint32_t offset, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t offset) noexcept;

    uint32_t  base_;
    RegWriter writer_;
    RegReader reader_;
    void*     user_;

    Registers regs_;
    Stats     stats_;
};

}  // namespace jihad::platform::stm32::iwdg
