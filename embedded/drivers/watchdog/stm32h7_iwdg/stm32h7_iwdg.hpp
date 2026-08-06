// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/watchdog/stm32h7_iwdg/stm32h7_iwdg.hpp
//
// @req SR-DRV-015  — Watchdog (IWDG) shall reset the system on task hang
//                    within 200 ms; recovery boot path is deterministic.
// @req SR-HAL-001  — IWatchdog HAL interface contract.
// @req SR-FDIR-001 — Per-module heartbeat reporting.
//
// J-R2.4.5 — Production STM32H7 IWDG driver (DAL-A).
//
// ──────────────────────────────────────────────────────────────────────
// What this driver is
// ──────────────────────────────────────────────────────────────────────
//
// `Stm32H7IwdgDriver` is the production `jihad::hal::IWatchdog`
// implementation for STM32H7 flight builds. It composes two existing
// JIHAD primitives so that DAL-A consumers get a single object that
// behaves like the IWatchdog interface promises:
//
//   1. `jihad::platform::stm32::iwdg::Iwdg`   (Sprint A.4, SR-HW-WDG-001)
//      — the MMIO primitive that actually owns IWDG_KR / IWDG_PR / IWDG_RLR
//        and performs the four-key sequence. Pure-LOGIC `compute_registers`
//        is exhaustively tested on host.
//
//   2. `jihad::runtime::RtWatchdog`            (Sprint A.5, SR-RT-WDG-001)
//      — the channel decision wrapper: per-channel atomic heartbeat
//        timestamps, deadline evaluation, IWDG refresh gating. Already
//        knows how to refuse `iwdg.refresh()` when ANY channel starves.
//
// `Stm32H7IwdgDriver` glues them together behind the slot-based
// `IWatchdog` contract: register_module → add channel, kick → checkpoint,
// poll → tick (which auto-feeds the IWDG on a healthy decision).
//
// ──────────────────────────────────────────────────────────────────────
// Why a thin glue driver
// ──────────────────────────────────────────────────────────────────────
//
// Existing call sites in `jihad_hal` and the higher-layer scheduler hand
// out `IWatchdog*`. Without this glue every flight task would have to
// reach into `platform::stm32::iwdg::Iwdg` AND `runtime::RtWatchdog`
// AND coordinate channel ids — three concerns leaking into application
// code. The glue keeps the deadline-budget logic in `RtWatchdog`, the
// chip pet sequence in `Iwdg`, and the slot bookkeeping right here.
//
// Architecture:
//
//     flight_tasks/health_step  ─poll()──▶ Stm32H7IwdgDriver
//             │                                  │
//             │                       ┌──────────┼──────────┐
//             │                       │          │          │
//     nav_step kick(slot=0) ─────────▶│   RtWatchdog       │
//     control_step kick(slot=1) ─────▶│  (decision logic)  │
//     telemetry_step kick(slot=2) ───▶└─────refresh()────▶ Iwdg ──▶ chip
//
// Decision rule (inherited from RtWatchdog):
//   * ANY registered channel starved → IWDG NOT refreshed → chip reset
//     within `init_timeout_ms` (defaults to 200 ms per SR-DRV-015).
//   * `disable()` raises `force_starve_` → IWDG NOT refreshed regardless
//     of channel health (used by emergency stop / arming-disable).
//
// ──────────────────────────────────────────────────────────────────────
// Lifetime contract
// ──────────────────────────────────────────────────────────────────────
//
//   1. Construct the driver (optionally with custom RegWriter/RegReader
//      for host tests, default = real STM32 MMIO).
//   2. Call `init()` — configures the IWDG for 200 ms timeout, starts it,
//      begins accepting `register_module` calls. The IWDG is now armed
//      and the system MUST receive a `poll()` with healthy heartbeats
//      every < 200 ms or the chip will reset.
//   3. Call `register_module(name, timeout_ms, ...)` for each critical
//      flight task. Returns a `WatchdogSlot` to be reused on every kick.
//   4. Each flight task calls `kick(slot)` from its hot loop.
//   5. ONE scheduler task (typically `health_step` @ 10 Hz) calls
//      `poll(now_us)`. This evaluates all channels, refreshes the IWDG
//      iff every channel checked in within its budget.
//
// The IWDG itself is hardware-irreversible — once `init()` succeeds, the
// driver cannot un-arm the chip-level watchdog. `disable()` only stops
// the SOFTWARE-side refresh action; the hardware will reset after the
// configured timeout.

#pragma once

#include <array>
#include <atomic>
#include <cstdint>

#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_watchdog.hpp"
#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/runtime/rt_watchdog.hpp"

namespace jihad::drivers::watchdog {

// Slot capacity for this driver. RtWatchdog hard-codes 8 channels
// (`kRtWdgMaxChannels`); this driver mirrors that so slots and channels
// map 1:1 with no surprise truncation.
constexpr std::size_t kStm32H7IwdgMaxSlots =
    jihad::runtime::kRtWdgMaxChannels;

// Default hardware timeout — chosen to satisfy SR-DRV-015 (≤ 200 ms).
// Internally translated into the smallest (prescaler, reload) pair that
// meets-or-exceeds 200 ms at the nominal 32 kHz LSI clock.
constexpr uint32_t kStm32H7IwdgDefaultHwTimeoutMs = 200u;

// Clock source — kick() needs to record a timestamp; the default reads
// the JIHAD steady clock (CLOCK_MONOTONIC on Linux, DWT on STM32H7).
// Tests pass a callable that returns a deterministic monotonic value.
using ClockFn = jihad::hal::Timestamp (*)(void* user);

struct Stm32H7IwdgConfig {
    // Address of the IWDG1 peripheral. Default matches the STM32H743
    // / H753 (and therefore both Pixhawk 6X and MicoAir H743).
    uint32_t iwdg_base = jihad::platform::stm32::iwdg::kIwdgBaseH7;

    // Hardware IWDG timeout in ms. The chip will reset this long after
    // the last successful refresh, regardless of software state.
    uint32_t hardware_timeout_ms = kStm32H7IwdgDefaultHwTimeoutMs;

    // LSI clock estimate in Hz. The STM32H7 LSI is 32 kHz ± 10 %; pass
    // a calibrated value (measured against HSE) when available.
    uint32_t lsi_hz = jihad::platform::stm32::iwdg::kLsiHzNominal;

    // Injectable MMIO accessors. Leave at default (nullptr) for real
    // flight builds; host tests pass mock function pointers that record
    // every (addr, value) pair instead of touching physical MMIO.
    jihad::platform::stm32::iwdg::RegWriter writer = nullptr;
    jihad::platform::stm32::iwdg::RegReader reader = nullptr;
    void*                                   user   = nullptr;

    // Optional clock injection. If nullptr, kick() reads
    // `jihad::rt::now_us()` directly (the production path). Tests
    // supply a stub that returns a controlled value so kick + poll
    // share a deterministic timeline.
    ClockFn clock      = nullptr;
    void*   clock_user = nullptr;
};

// Per-slot bookkeeping. Held in a fixed-size array so registration is
// O(1) and no allocation ever happens after construction.
//
// `in_use` is atomic so a flight task calling `stats()` concurrently
// with `register_module()` sees a coherent value (true OR false, never
// torn). The rest of the fields (name, callback, timeout) are written
// EXACTLY ONCE during registration and never mutated afterwards — they
// don't need atomicity because the publish-once happens-before the
// in_use=true store via release/acquire ordering on in_use.
struct Stm32H7IwdgSlot {
    std::atomic<bool>               in_use         {false};
    char                            name[16]       {};
    uint32_t                        timeout_ms     {0};
    jihad::hal::WatchdogTimeoutCallback callback   {nullptr};
    void*                           user_data      {nullptr};

    std::atomic<uint64_t>           kicks          {0};
    std::atomic<uint64_t>           missed         {0};
    std::atomic<jihad::hal::Timestamp> last_kick_us {0};
    std::atomic<jihad::hal::Timestamp> last_miss_us {0};

    // Edge-trigger flag so a sustained starvation fires the callback
    // exactly ONCE per starve event (not on every poll).
    std::atomic<bool>               miss_reported  {false};
};

class Stm32H7IwdgDriver final : public jihad::hal::IWatchdog {
public:
    // Construct with optional custom config. Default config arms the
    // IWDG for 200 ms at the nominal 32 kHz LSI on the STM32H7 IWDG1.
    explicit Stm32H7IwdgDriver(const Stm32H7IwdgConfig& cfg = {}) noexcept;

    // Non-copyable, non-movable — owns hardware state.
    Stm32H7IwdgDriver(const Stm32H7IwdgDriver&)            = delete;
    Stm32H7IwdgDriver& operator=(const Stm32H7IwdgDriver&) = delete;

    // ─── IWatchdog contract ────────────────────────────────────────
    jihad::hal::HalStatus init() override;
    jihad::hal::WatchdogSlot register_module(
        const char*                          name,
        uint32_t                             timeout_ms,
        jihad::hal::WatchdogTimeoutCallback  on_timeout = nullptr,
        void*                                user_data  = nullptr) override;
    jihad::hal::HalStatus kick(jihad::hal::WatchdogSlot slot) override;
    jihad::hal::HalStatus enable()  override;
    jihad::hal::HalStatus disable() override;
    jihad::hal::HalStatus poll(jihad::hal::Timestamp now_us) override;
    jihad::hal::WatchdogStats stats(jihad::hal::WatchdogSlot slot) const override;
    std::size_t capacity() const override { return kStm32H7IwdgMaxSlots; }
    const char* name()     const override { return "stm32h7-iwdg"; }

    // ─── Driver-specific accessors (for telemetry + DAL-A audit) ───

    // Snapshot of the underlying RtWatchdog decision computed during the
    // most recent `poll()`. Useful for FDIR reporters.
    jihad::runtime::RtWdgDecision last_decision() const noexcept {
        return last_decision_;
    }

    // Total number of times `poll()` decided to refresh the IWDG since
    // `init()`. Mirrors `RtWatchdog::refresh_count()` for telemetry.
    uint64_t refresh_count() const noexcept { return rt_wdg_.refresh_count(); }

    // Total starvation events seen by the inner RtWatchdog.
    uint64_t starve_count()  const noexcept { return rt_wdg_.starve_count(); }

    // Actual hardware timeout that the IWDG was programmed for (the
    // `compute_registers` LOGIC layer picks the smallest representable
    // value that still meets the request — never under-shoots).
    uint64_t actual_hw_timeout_us() const noexcept {
        return iwdg_.stats().actual_timeout_us;
    }

    // Read-only view of the underlying MMIO driver for advanced
    // telemetry (prescaler choice, register pair, refresh counter).
    const jihad::platform::stm32::iwdg::Iwdg& iwdg() const noexcept {
        return iwdg_;
    }

private:
    // Translate the IWatchdog slot api to RtWatchdog channel ids (1:1).
    int slot_to_channel_(jihad::hal::WatchdogSlot slot) const noexcept;

    Stm32H7IwdgConfig                                  cfg_;
    jihad::platform::stm32::iwdg::Iwdg                 iwdg_;
    jihad::runtime::RtWatchdog                         rt_wdg_;
    std::array<Stm32H7IwdgSlot, kStm32H7IwdgMaxSlots>  slots_{};
    std::size_t                                        slot_count_  {0};
    bool                                               initialised_ {false};
    bool                                               enabled_     {false};

    // Caches the most recent decision so callers can poll it without
    // re-running tick(). Updated atomically inside poll().
    jihad::runtime::RtWdgDecision                      last_decision_{};

    // No mutex: the IWatchdog contract requires registration to
    // complete before kicks/polls begin (single-threaded boot phase),
    // and the per-slot `in_use` atomic guarantees publish/observe
    // happens-before for the non-atomic fields written during
    // registration. Works on both std::thread hosts and bare-metal
    // ARM where std::mutex is unavailable.
};

}  // namespace jihad::drivers::watchdog
