// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/power/ina226_brownout/ina226_brownout.cpp
//
// @req SR-PWR-BROWNOUT-001
// @req SR-DRV-INA226-BO-001

#include "ina226_brownout.hpp"

#include <cstdint>
#include <limits>

namespace jihad::drivers::power {

using jihad::hal::HalStatus;
using jihad::hal::IPower;
using jihad::hal::PowerSample;
using jihad::runtime::BrownoutState;

namespace {

// Convert a `voltage_v` double sample into a non-negative millivolt
// integer using the caller-supplied scale (default 1000 mV/V). Clamps
// to uint32_t range and rounds half-up. Negative readings (a busted
// sensor sometimes returns small negatives near zero) are clamped to 0.
uint32_t volts_to_mv(double voltage_v, uint32_t mv_per_volt) noexcept {
    if (voltage_v <= 0.0) return 0u;
    const double scaled = voltage_v * static_cast<double>(mv_per_volt);
    constexpr double kMaxU32 = 4'294'967'295.0;  // numeric_limits<uint32_t>::max()
    if (scaled >= kMaxU32) return std::numeric_limits<uint32_t>::max();
    // Round half-up so a 4.9995 V read at 1000 mV/V → 5000 mV, not 4999.
    return static_cast<uint32_t>(scaled + 0.5);
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction
// ─────────────────────────────────────────────────────────────────────
Ina226BrownoutDriver::Ina226BrownoutDriver(IPower*                     ina226,
                                           const Ina226BrownoutConfig& cfg) noexcept
    : ina226_(ina226), cfg_(cfg) {
    // last_valid_mv_ is seeded from the boot default so a read before
    // any successful INA226 sample yields a Nominal-rail value (NOT
    // zero — that would trigger spurious Critical).
    last_valid_mv_.store(cfg_.boot_default_mv, std::memory_order_relaxed);
}

// ──────────────────────────────────────────────────────────────────────────
// Late binding (v1.22): attach the real IPower source after construction.
// See the header documentation for the single-writer contract.
// ──────────────────────────────────────────────────────────────────────────
void Ina226BrownoutDriver::attach_power_source(IPower* p) noexcept {
    ina226_.store(p, std::memory_order_release);
}

IPower* Ina226BrownoutDriver::attached_power_source() const noexcept {
    return ina226_.load(std::memory_order_acquire);
}

// ─────────────────────────────────────────────────────────────────────
// read_supply_mv() — hot path, called on every poll cycle (10 Hz typ.)
// ─────────────────────────────────────────────────────────────────────
uint32_t Ina226BrownoutDriver::read_supply_mv() noexcept {
    // Defensive: a misconfigured driver with nullptr INA226 must NOT
    // synthesise zero (would falsely trigger Critical). Return the
    // last known value or the boot default if nothing has ever been
    // read.
    //
    // v1.22: acquire-load to pair with the release-store in
    // `attach_power_source()`. Until late binding happens, this
    // returns nullptr and we fall through to the safe-default path.
    IPower* const src = ina226_.load(std::memory_order_acquire);
    if (src == nullptr) {
        return last_valid_mv_.load(std::memory_order_relaxed);
    }

    const PowerSample sample = src->read();
    if (sample.status == HalStatus::OK) {
        const uint32_t mv = volts_to_mv(sample.voltage_v, cfg_.mv_per_volt);
        last_valid_mv_.store(mv, std::memory_order_relaxed);
        first_read_done_.store(true, std::memory_order_release);
        return mv;
    }

    // Bus error / timeout — count it for diagnostics, return the LAST
    // good reading so the BrownoutMonitor's hysteresis logic doesn't
    // see a phantom zero.
    bus_error_count_.fetch_add(1, std::memory_order_relaxed);
    return last_valid_mv_.load(std::memory_order_relaxed);
}

// ─────────────────────────────────────────────────────────────────────
// arm_pvd(threshold_mv)
// ─────────────────────────────────────────────────────────────────────
bool Ina226BrownoutDriver::arm_pvd(uint32_t threshold_mv) noexcept {
    // INA226 has alert-pin support (configurable on Alert#), but JIHAD's
    // `IPower` abstraction does NOT expose it (the alert pin is a
    // chip-specific feature, not a generic power-monitor capability).
    // Cache the requested threshold for telemetry / audit and accept —
    // the polled path enforces the deadline via `classify_voltage()`
    // on every read_supply_mv() the BrownoutMonitor performs.
    armed_threshold_mv_.store(threshold_mv, std::memory_order_relaxed);
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// request_reset() — graceful failsafe sequence
// ─────────────────────────────────────────────────────────────────────
//
// Called by BrownoutMonitor on the Nominal/Warning → Critical
// transition. Order matters per the J-R2.4.7 plan wording (servos
// neutral, telemetry beacon):
//
//   1. Drive servos to neutral. Avoids runaway maneuvers if the
//      brown-out is a transient brown-out (rail recovers in < 100 ms).
//   2. Disarm pyro channels. Avoids premature ignition if the
//      brown-out is a regulator failure on a pyro-shared bus.
//   3. Emit a telemetry beacon with the last-known voltage and the
//      Critical state. Last breadcrumb before potential reset.
//   4. (optional) Call the reset hook. nullptr = stay in safe state.
//
// All four steps are bypassed if the corresponding hook is null —
// this lets tests verify subsets of the contract without ceremony.
void Ina226BrownoutDriver::request_reset() noexcept {
    reset_request_count_.fetch_add(1, std::memory_order_relaxed);

    if (cfg_.hooks.servo_neutral != nullptr) {
        cfg_.hooks.servo_neutral(cfg_.hooks.user);
    }
    if (cfg_.hooks.pyro_disarm != nullptr) {
        cfg_.hooks.pyro_disarm(cfg_.hooks.user);
    }
    if (cfg_.hooks.beacon_emit != nullptr) {
        cfg_.hooks.beacon_emit(BrownoutState::Critical,
                               last_valid_mv_.load(std::memory_order_relaxed),
                               cfg_.hooks.user);
    }
    if (cfg_.hooks.reset_request != nullptr) {
        // Integrator may wire this to:
        //   * an explicit MCU reset (NVIC_SystemReset())
        //   * the IWDG-not-fed path (J-R2.4.5 — chip resets within 200 ms)
        //   * nothing — stay in safe state until impact (tactical mode)
        cfg_.hooks.reset_request(cfg_.hooks.user);
        // If the hook never returned, control flow stops here. If it
        // did return (test path or "no actual reset" config), the
        // BrownoutMonitor commits its state-change AFTER us, so the
        // state machine continues normally.
    }
}

}  // namespace jihad::drivers::power
