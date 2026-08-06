// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina226_brownout/ina226_brownout.hpp
//
// @req SR-PWR-BROWNOUT-001  — Brown-out failsafe state machine (Sprint v1.12).
// @req SR-DRV-INA226-BO-001 — INA226 brown-out adapter (J-R2.4.7, this file).
//
// J-R2.4.7 — INA226-driven Brown-out Failsafe Adapter (DAL-A).
//
// ──────────────────────────────────────────────────────────────────────
// What this driver is — and why it exists
// ──────────────────────────────────────────────────────────────────────
//
// `Ina226BrownoutDriver` is the concrete `jihad::runtime::IPwrDriver`
// implementation that bridges the BATTERY-rail INA226 power monitor
// (J-R2.4.3, `jihad::hal::IPower`) to the brown-out state machine
// already shipped in Sprint v1.12 (`jihad::runtime::BrownoutMonitor`).
//
// This adapter is the PX4-style brown-out path:
//
//   * PX4 deliberately does NOT subscribe to the STM32 PVD interrupt
//     for application failsafe. Once VDD (the post-regulator rail)
//     drops below 2.7 V, the regulator has already failed and the MCU
//     is in undefined-behaviour territory — too late for "graceful".
//   * PX4 instead monitors BATTERY voltage upstream of the regulator
//     via an INA226 / power module. Warning at ~4.2 V/cell, Critical
//     at ~3.7 V/cell, with enough headroom to run a controlled safe-
//     state sequence (servos to neutral, telemetry beacon, then
//     optional reset).
//
// JIHAD's BrownoutMonitor was authored against an abstract IPwrDriver
// interface back in Sprint v1.12 so either path could plug in. This
// session ships the INA226 binding — which closes the J-R2.4.7 plan
// row that explicitly asks for "graceful failsafe (servos to neutral,
// telemetry beacon)".
//
// ──────────────────────────────────────────────────────────────────────
// Architecture
// ──────────────────────────────────────────────────────────────────────
//
//   ┌─────────────────────────────────────────────────────────┐
//   │  BrownoutMonitor      (Sprint v1.12, SR-PWR-BROWNOUT-001) │
//   │  - thresholds: warning_mv / critical_mv / hysteresis_mv    │
//   │  - classify_voltage(), should_persist_breadcrumb()         │
//   │  - state machine with hysteresis                           │
//   └────────────┬─────────────────────────┬────────────────────┘
//                │ IPwrDriver              │ IBrownoutBreadcrumbSink
//                ▼                         ▼
//   ┌──────────────────────────────┐  ┌──────────────────────┐
//   │ Ina226BrownoutDriver  (THIS)  │  │ <BBSRAM sink — TBD>  │
//   │  IPower* ina226               │  └──────────────────────┘
//   │  Hooks { servo_neutral,       │
//   │          pyro_disarm,         │
//   │          beacon_emit,         │
//   │          reset_request }      │
//   └──────────────────────────────┘
//                │
//                ▼
//   ┌──────────────────────────────┐
//   │ INA226 driver (J-R2.4.3)      │
//   │  IPower::read() → PowerSample │
//   │  (voltage_v, current_a, ...)  │
//   └──────────────────────────────┘
//
// ──────────────────────────────────────────────────────────────────────
// Graceful-failsafe contract (the J-R2.4.7 plan wording)
// ──────────────────────────────────────────────────────────────────────
//
// On `request_reset()` (called by BrownoutMonitor when the state
// transitions to Critical), the adapter runs the configured hooks IN
// THIS ORDER:
//
//   1. servo_neutral   — drive every fin / TVC channel to its neutral
//                        position. Prevents runaway maneuvers if the
//                        regulator droops further before reset.
//   2. pyro_disarm     — disarm every pyro channel. Prevents premature
//                        ignition / mis-ordered staging if the EMI
//                        triggered by the brown-out glitches a pin.
//   3. beacon_emit     — emit a Critical-state telemetry beacon with
//                        the last good voltage. Gives the ground
//                        station a final breadcrumb before the comms
//                        link dies with the MCU.
//   4. reset_request   — OPTIONAL. Caller may pass nullptr to keep
//                        the safe-state propagated indefinitely (the
//                        tactical-rocket "fly straight until impact"
//                        mode) or wire it to the IWDG-not-fed path
//                        (the IWDG already shipped by J-R2.4.5 will
//                        chip-reset within 200 ms once unfed).
//
// All four hooks accept a single `void* user` pointer for context.
// Any hook that is `nullptr` is skipped — tests verify subsets of the
// sequence without setting up the others.
//
// ──────────────────────────────────────────────────────────────────────
// Bus-error policy
// ──────────────────────────────────────────────────────────────────────
//
// `read_supply_mv()` is called every poll cycle (typically 10 Hz from
// the health task). If the INA226 read fails (bus error, conversion
// timeout, NACK), the adapter returns the LAST GOOD READING instead
// of zero — returning zero would unconditionally classify as Critical
// and trigger a spurious safe-state cascade. This is the same
// philosophy as the BrownoutMonitor's own hysteresis: only act on
// trustworthy data.
//
// The "first read fails before any good read exists" edge case is
// handled by returning `cfg.boot_default_mv` (default 5000 mV — well
// inside Nominal for a 5 V rail) until the bus actually yields data.

#pragma once

#include <atomic>
#include <cstdint>

#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_power.hpp"
#include "jihad/runtime/brownout_monitor.hpp"

namespace jihad::drivers::power {

// ─────────────────────────────────────────────────────────────────────
// Hook callbacks for the graceful-failsafe sequence.
// ─────────────────────────────────────────────────────────────────────
using ServoNeutralHook = void (*)(void* user) noexcept;
using PyroDisarmHook   = void (*)(void* user) noexcept;
using BeaconEmitHook   = void (*)(jihad::runtime::BrownoutState state,
                                  uint32_t                       voltage_mv,
                                  void*                          user) noexcept;
using ResetRequestHook = void (*)(void* user) noexcept;

struct Ina226BrownoutHooks {
    ServoNeutralHook servo_neutral = nullptr;
    PyroDisarmHook   pyro_disarm   = nullptr;
    BeaconEmitHook   beacon_emit   = nullptr;
    ResetRequestHook reset_request = nullptr;
    void*            user          = nullptr;
};

struct Ina226BrownoutConfig {
    Ina226BrownoutHooks hooks{};

    // INA226 IPower::read() returns voltage in volts (double). Multiply
    // by this scale to convert to the millivolts the BrownoutMonitor
    // expects. Default = 1000 (1 V → 1000 mV). Exposed so a degenerate
    // mock (returns 5.0 == 5 mV when the test wants 5 V == 5000 mV) is
    // easy to wire — tests just pass the scale they need.
    uint32_t mv_per_volt = 1000;

    // First-read fallback. Returned by read_supply_mv() until the
    // INA226 yields its first OK sample. Default 5000 mV ≈ Nominal
    // for a 5 V rail; downstream BrownoutMonitor treats it as healthy
    // and does NOT trigger spurious safe-state.
    uint32_t boot_default_mv = 5000;
};

// ─────────────────────────────────────────────────────────────────────
// Driver class.
// ─────────────────────────────────────────────────────────────────────
class Ina226BrownoutDriver final : public jihad::runtime::IPwrDriver {
public:
    Ina226BrownoutDriver(jihad::hal::IPower*        ina226,
                         const Ina226BrownoutConfig& cfg = {}) noexcept;

    // Non-copyable, non-movable — owns external integration state.
    Ina226BrownoutDriver(const Ina226BrownoutDriver&)            = delete;
    Ina226BrownoutDriver& operator=(const Ina226BrownoutDriver&) = delete;

    // ─── IPwrDriver contract ───────────────────────────────────────
    uint32_t read_supply_mv() noexcept override;
    bool     arm_pvd(uint32_t threshold_mv) noexcept override;
    void     request_reset() noexcept override;

    // ─── Late binding (v1.22 — board-level integration scaffold) ──
    //
    // Boards may construct this driver with a null `ina226` (e.g.
    // when `sensor_buses_init()` hasn't yet brought up the I²C bus
    // that talks to the chip) and attach the real `IPower` source
    // later. While `ina226_` is null the driver returns
    // `cfg.boot_default_mv` from `read_supply_mv()` — Nominal voltage
    // — which keeps the BrownoutMonitor's state machine in the
    // Nominal state without firing spurious safe-state cascades.
    //
    // Single-writer contract: this method MUST be called from a
    // single thread, typically from `sensor_buses_init()` exactly
    // once after the INA226 has been opened + initialised. Concurrent
    // calls with non-null `p` would race the acquire/release ordering
    // — flight code must obey the contract.
    //
    // Atomic with release ordering: pairs with the acquire load in
    // `read_supply_mv()`. Safe to call while the BrownoutMonitor is
    // already polling — the next poll cycle sees the new source.
    void attach_power_source(jihad::hal::IPower* p) noexcept;

    // Returns the currently-bound `IPower*` (atomically, with
    // acquire ordering). Useful for tests + telemetry that want to
    // confirm late binding actually happened. Returns nullptr until
    // `attach_power_source()` is called.
    jihad::hal::IPower* attached_power_source() const noexcept;

    // ─── Adapter-specific accessors (telemetry + DAL-A audit) ──────

    // The threshold that the BrownoutMonitor armed us at (typically
    // `BrownoutThresholds::warning_mv`). Latched on `arm_pvd()`.
    uint32_t armed_threshold_mv() const noexcept {
        return armed_threshold_mv_.load(std::memory_order_relaxed);
    }

    // Last successful INA226 read (mV). Updated atomically on every
    // OK sample. Useful for telemetry that wants to display the rail
    // voltage even when the bus blips.
    uint32_t last_valid_mv() const noexcept {
        return last_valid_mv_.load(std::memory_order_relaxed);
    }

    // Total `request_reset()` invocations. Should be small (ideally 0)
    // in flight. Audit signal for post-flight log review.
    uint32_t reset_request_count() const noexcept {
        return reset_request_count_.load(std::memory_order_relaxed);
    }

    // Total bus-error samples observed by read_supply_mv(). High count
    // = bus quality issue (loose connector, noise, ESD).
    uint32_t bus_error_count() const noexcept {
        return bus_error_count_.load(std::memory_order_relaxed);
    }

private:
    // v1.22: `ina226_` is now atomic to support late binding via
    // `attach_power_source()` (board-level integration scaffold).
    // Loaded with acquire ordering on every `read_supply_mv()` call;
    // stored with release ordering exactly once from
    // `sensor_buses_init()`. The single-writer contract documented on
    // `attach_power_source()` means we don't need a CAS — a plain
    // store is sufficient.
    std::atomic<jihad::hal::IPower*> ina226_;
    Ina226BrownoutConfig cfg_;

    std::atomic<uint32_t> armed_threshold_mv_  {0};
    std::atomic<uint32_t> last_valid_mv_       {0};
    std::atomic<uint32_t> reset_request_count_ {0};
    std::atomic<uint32_t> bus_error_count_     {0};
    std::atomic<bool>     first_read_done_     {false};
};

}  // namespace jihad::drivers::power
