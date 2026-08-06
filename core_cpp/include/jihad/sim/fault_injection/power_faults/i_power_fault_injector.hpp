// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/i_power_fault_injector.hpp
//
// Phase 8 sub-interface for Category-G Power faults — the SIXTH
// sub-interface family after Phase 1 sensor (A.*), Phase 2 actuator
// (B.*), Phase 3 engine (C.*), Phase 5 separation (D.*), Phase 7
// comms (F.*), and Phase 9 FCS (H.*) — per Rule #24 open-closed.
//
// Phase 8 scope (3 implemented + 1 absorbed into G.1):
//
//   * G.1 battery_sag (J-FAULT.8.1) — battery voltage falls over a
//     window from `v_start_V` to `v_end_V`. Models the real LiPo
//     discharge curve under high-current loads (motor draw +
//     actuator surge). Optionally reduces capacity further via the
//     `cells_failed` parameter — this SUBSUMES taxonomy G.2
//     (`battery_cell_failure`) into G.1 because a failed cell is
//     observable identically to a deeper sag (the FCS reads bus
//     voltage; it does not distinguish "cell failed" from "battery
//     dying" without per-cell telemetry).
//
//   * G.2 bus_undervoltage (J-FAULT.8.2 — taxonomy G.3) — power bus
//     forced to a brownout level for a window. Models a regulator
//     droop or chronic load that holds the bus below the operational
//     threshold (typical 12 V tactical bus → 8 V brownout). Tests
//     the existing INA226 brownout monitor's response (servos to
//     neutral, pyro disarm, beacon emit — see
//     `embedded/drivers/power/ina226_brownout/`).
//
//   * G.3 power_surge (J-FAULT.8.3 — taxonomy G.4) — transient
//     over-voltage spike. Models a capacitive discharge event
//     (motor brake spike, ESD strike, regulator overshoot on load
//     drop). Tests the FCS over-voltage protection path.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator has NO real power bus — these injectors
//     model the OBSERVABLE behaviour as voltage perturbations the
//     FCS would read via INA226. They do NOT actually drive a
//     hardware regulator. The Simulator surfaces the current bus
//     voltage via `power_fault_manager_->bus_voltage_V()` so the
//     embedded twin can replay the voltage trace during HIL.
//
//   * The real INA226 driver (`embedded/drivers/power/ina226/`) +
//     brownout monitor (`embedded/drivers/power/ina226_brownout/`)
//     are HAL-side; wiring the simulator's bus-voltage state into
//     the FCS brownout state-machine is a wider-sweep follow-up
//     (`MOCK_DEBT::power-fault-fcs-brownout-wire-pending`).
//
// UNLIKE the other 4 sub-interfaces
// ─────────────────────────────────
//
//   * Sensor / actuator / engine injectors mutate ONE concrete
//     state type. Power injectors all share the SAME mutation
//     target: an output bus-voltage scalar. That lets us use a
//     SINGLE dispatch method `apply_voltage_perturbation` with
//     three different mutation styles (multiply / force / add)
//     keyed off the injector type — no need for distinct named
//     dispatch methods like FCS uses.
//
//   * The three injectors compose by chaining: the manager runs
//     G.1 (multiplicative sag) first, then G.2 (force-to-brownout
//     can override the sag), then G.3 (additive surge can spike on
//     top of the forced value). The chaining order is deliberate
//     — it matches the physical reality of a battery-fed bus where
//     the regulator's brownout floor dominates whatever the battery
//     does, and a transient surge rides on top of whatever the bus
//     happens to be at that moment.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — `design_only` header; never compiled into flight
//     binary (the embedded INA226 driver + brownout monitor stay
//     entirely in `embedded/drivers/power/...`).
//   * Rule #12 — every override `isfinite()`-guards the time + the
//     caller-owned voltage reference before mutating.
//   * Rule #13 — overrides return false on misconfiguration /
//     pre-window calls; defensive clamps documented inline.
//   * Rule #20 — deterministic given inputs. NO RNG in ANY power
//     injector — each is a closed-form time-keyed perturbation
//     (linear lerp / step / additive). See `seed()` on the manager
//     for the documented zero-RNG contract.
//   * Rule #25 — every Scalar carries a unit suffix (`_s`, `_V`).
//   * Rule #28 — default no-op virtual for `apply_voltage_perturbation`
//     (Liskov non-pure interface — derived classes override only
//     when they need the dispatch).
//   * Rule #30 — every override MUST be a no-op (and return false)
//     when `!is_active(t_now_s)`.
//   * Rule #35 — no author-named identifiers; names are descriptive
//     of the physical fault.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

namespace jihad::sim::fault_injection::power_faults {

class IPowerFaultInjector : public IFaultInjector {
public:
    /// G.1/G.2/G.3 unified dispatch. Override in concrete injectors
    /// to mutate `out_bus_voltage_V` according to the fault's
    /// mechanism (multiply / force / add). Returns true when the
    /// injector was active AND modified the voltage this tick.
    ///
    /// Contract:
    ///   * `t_now_s` is the simulator-time-of-tick (s).
    ///   * `out_bus_voltage_V` is a caller-owned bus voltage in volts.
    ///     The caller MUST pre-populate it with the current effective
    ///     bus voltage (the manager seeds it from `nominal_bus_voltage_V_`
    ///     at the start of each tick, then walks the 3 injectors in
    ///     declared order so each compounds on the prior).
    ///   * On non-finite `t_now_s` OR non-finite `out_bus_voltage_V`
    ///     the implementation returns false WITHOUT mutating (Rule
    ///     #12 — silent NaN propagation would corrupt the manager's
    ///     `current_bus_voltage_V_` accumulator irrecoverably).
    ///
    /// Default: no-op (false). Concrete G.1/G.2/G.3 injectors
    /// override.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_voltage_perturbation(
        Scalar t_now_s, Scalar& out_bus_voltage_V) noexcept {
        (void)t_now_s;
        (void)out_bus_voltage_V;
        return false;
    }

    /// Power fault category — sub-interface owns the override so
    /// concrete derived classes inherit the right tag without each
    /// overriding. Maps to `FaultCategory::Power` = 'G' per the
    /// canonical taxonomy (`FAULT_TAXONOMY.yaml` +
    /// `i_fault_injector.hpp` enum).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Power;
    }
};

}  // namespace jihad::sim::fault_injection::power_faults
