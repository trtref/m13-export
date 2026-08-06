// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-MANAGER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/power_fault_manager.hpp
//
// J-FAULT.8.0 (Phase 8 foundation, 2026-06-07) — bridge between the
// flight_essential Simulator + the design_only Power fault injectors.
//
// Mirrors the Phase 9 `FcsFaultManager` structurally: the Simulator
// owns a `unique_ptr<PowerFaultManager>` (null when no faults
// configured ⇒ Rule #20 bit-exact baseline), constructs it AFTER
// `set_power_fault_config` is called, then queries it per-tick at
// ONE hook point:
//
//   * `step(t)` — Walks G.1 → G.2 → G.3 in order, compounding each
//     injector's mutation onto an internal `current_bus_voltage_V_`
//     accumulator that starts the tick at `nominal_bus_voltage_V_`.
//     Order matters (see the chaining doc on each injector):
//       1. G.1 battery_sag — multiplicative scaling toward target.
//       2. G.2 bus_undervoltage — FORCE to brownout floor (overrides
//          whatever G.1 wrote — matches reality where the regulator
//          dropout dominates the battery's intent).
//       3. G.3 power_surge — additive spike on top of whatever the
//          bus is at that tick.
//
//   * `bus_voltage_V()` — query accessor returning the current
//     tick's effective bus voltage. The Simulator (or the parent's
//     FCS-brownout-monitor wiring) reads this after step().
//
//   * `is_brownout(threshold_V)` — convenience accessor mirroring
//     the existing `embedded/drivers/power/ina226_brownout/`
//     classification API. Returns true when the current bus
//     voltage is at or below the threshold.
//
//   * `set_nominal_bus_voltage_V(v)` — caller sets the baseline.
//     Default 12.0 V (typical 4-cell LiPo / 12 V tactical bus);
//     some Mongol-class ground platforms use 24 V buses.
//
// DETERMINISM CONTRACT (Rule #20):
//   * NONE of the 3 power injectors uses an RNG. Every perturbation
//     is a closed-form time-keyed function (linear lerp for G.1,
//     step for G.2, additive pulse for G.3). The manager therefore
//     does NOT own an `std::mt19937_64` — `seed()` returns 0 as a
//     documented zero-RNG marker (see `seed()` docstring below).
//
// Why a manager class (Rule #6 design)
// ────────────────────────────────────
//
// The Simulator is flight_essential — its header MUST NOT depend on
// design_only fault headers. The manager isolates the fault state +
// dispatch in design_only territory; the Simulator only sees an
// opaque `set_power_fault_config` setter + a couple of query
// methods that hide the dispatch detail.
//
// Lifecycle
// ─────────
//
//   * Constructed at sim setup when `cfg.any()` returns true.
//   * `reset()` is called between Monte Carlo trials. Resets the
//     accumulator to nominal AND calls reset() on each injector
//     (all 3 power injectors are stateless today, so reset() is a
//     no-op on them — but the contract MUST be honoured so future
//     stateful injectors plug in cleanly).
//   * Lives as `unique_ptr<PowerFaultManager>` on the Simulator;
//     destroyed at sim teardown.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — every member injector is design_only; this manager
//     transitively design_only (the Simulator's `unique_ptr<>` is
//     forward-declared in the flight header).
//   * Rule #20 — deterministic given the same (t, cfg) inputs; NO
//     RNG anywhere in the dispatch.
//   * Rule #23 — single source for "dispatch all power faults this
//     tick"; no per-injector code duplicated in the Simulator.
//   * Rule #30 — every dispatch is a no-op when the underlying
//     injector is inactive (the injector itself returns false in
//     that case; we never trust the manager to know which window
//     is open).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/power_faults/battery_sag_fault_injector.hpp"
#include "jihad/sim/fault_injection/power_faults/bus_undervoltage_fault_injector.hpp"
#include "jihad/sim/fault_injection/power_faults/power_surge_fault_injector.hpp"

#include <cstdint>
#include <memory>
#include <optional>

namespace jihad::sim::fault_injection::power_faults {

// ── PowerFaultConfig (design_only POD) ──────────────────────────────
struct PowerFaultConfig {
    /// G.1 battery_sag (J-FAULT.8.1) — linear LiPo discharge over
    /// a window. Subsumes taxonomy G.2 (`battery_cell_failure`) via
    /// the `cells_failed` parameter. Pattern: multiplicative scale.
    std::optional<BatterySagFault> battery_sag;

    /// G.2 bus_undervoltage (J-FAULT.8.2 — taxonomy G.3) — bus
    /// forced to brownout level for a window. Pattern: forced step.
    std::optional<BusUndervoltageFault> bus_undervoltage;

    /// G.3 power_surge (J-FAULT.8.3 — taxonomy G.4) — transient
    /// additive spike. Pattern: additive pulse.
    std::optional<PowerSurgeFault> power_surge;

    /// True if any injector is configured.
    [[nodiscard]] bool any() const noexcept {
        return battery_sag.has_value() || bus_undervoltage.has_value() ||
               power_surge.has_value();
    }
};

/// Default nominal bus voltage (V) for a 4-cell LiPo / 12 V
/// tactical bus. Operators that target 24 V Mongol-class ground
/// platforms set the override via `set_nominal_bus_voltage_V`.
inline constexpr Scalar kDefaultNominalBusVoltageV = 12.0;

/// Default brownout threshold (V) for the `is_brownout()`
/// convenience accessor. Matches the typical INA226 brownout
/// monitor warning level for a 4-cell LiPo (LVC + small margin).
inline constexpr Scalar kDefaultBrownoutThresholdV = 9.6;

// ── PowerFaultManager ───────────────────────────────────────────────
class PowerFaultManager {
public:
    explicit PowerFaultManager(const PowerFaultConfig& cfg);
    ~PowerFaultManager();

    PowerFaultManager(const PowerFaultManager&) = delete;
    PowerFaultManager& operator=(const PowerFaultManager&) = delete;
    PowerFaultManager(PowerFaultManager&&) = delete;
    PowerFaultManager& operator=(PowerFaultManager&&) = delete;

    /// Per-tick dispatch — walks G.1 → G.2 → G.3 in order so each
    /// injector compounds on the prior. After the call the current
    /// bus voltage is available via `bus_voltage_V()`. Each tick
    /// starts the accumulator at `nominal_bus_voltage_V_` so the
    /// per-tick contribution reflects ONLY this tick's faults.
    void step(Scalar t_now_s) noexcept;

    /// The current effective bus voltage (V) after the most recent
    /// `step()` call. Equal to `nominal_bus_voltage_V_` immediately
    /// after construction / reset (before the first step()).
    [[nodiscard]] Scalar bus_voltage_V() const noexcept {
        return current_bus_voltage_V_;
    }

    /// Convenience accessor for the FCS brownout detection logic:
    /// true when the current bus voltage is at or below the
    /// threshold. Mirrors the API exposed by the embedded
    /// `Ina226BrownoutDriver` so the wider-sweep FCS-wire session
    /// (`MOCK_DEBT::power-fault-fcs-brownout-wire-pending`) can
    /// substitute a real INA226 read for this stub call.
    [[nodiscard]] bool is_brownout(
        Scalar threshold_V = kDefaultBrownoutThresholdV) const noexcept {
        return current_bus_voltage_V_ <= threshold_V;
    }

    /// Override the nominal bus voltage (V) used as the per-tick
    /// starting point of the accumulator. Default 12.0 V; pass
    /// 24.0 V for 6S+ Mongol-class ground platforms. Takes effect
    /// from the next `step()` call (the current
    /// `current_bus_voltage_V_` is not retroactively updated).
    void set_nominal_bus_voltage_V(Scalar v) noexcept {
        nominal_bus_voltage_V_ = v;
    }

    /// Read-only nominal bus voltage (V).
    [[nodiscard]] Scalar nominal_bus_voltage_V() const noexcept {
        return nominal_bus_voltage_V_;
    }

    /// Reset all injectors between Monte Carlo trials. Restores the
    /// accumulator to nominal AND calls reset() on each injector
    /// (no-op today — power injectors are stateless — but the
    /// contract is honoured so future stateful injectors plug in
    /// cleanly). Rule #20 requirement.
    void reset() noexcept;

    /// Deterministic-RNG seed contract — power injectors use NO
    /// RNG (every perturbation is a closed-form time-keyed
    /// function: linear lerp for G.1, step for G.2, additive
    /// pulse for G.3). Returns 0 as the documented "no RNG used"
    /// marker. Mirrors the API exposed by EngineFaultManager so
    /// downstream diagnostic code can treat both managers
    /// uniformly when iterating over the per-category seeds.
    [[nodiscard]] std::uint64_t seed() const noexcept { return 0; }

    // Const accessors for diagnostics + tests.
    [[nodiscard]] const BatterySagFaultInjector* battery_sag() const noexcept {
        return battery_sag_.get();
    }
    [[nodiscard]] const BusUndervoltageFaultInjector* bus_undervoltage()
        const noexcept {
        return bus_undervoltage_.get();
    }
    [[nodiscard]] const PowerSurgeFaultInjector* power_surge() const noexcept {
        return power_surge_.get();
    }

private:
    std::unique_ptr<BatterySagFaultInjector> battery_sag_;
    std::unique_ptr<BusUndervoltageFaultInjector> bus_undervoltage_;
    std::unique_ptr<PowerSurgeFaultInjector> power_surge_;
    Scalar nominal_bus_voltage_V_ = kDefaultNominalBusVoltageV;
    Scalar current_bus_voltage_V_ = kDefaultNominalBusVoltageV;
};

}  // namespace jihad::sim::fault_injection::power_faults
