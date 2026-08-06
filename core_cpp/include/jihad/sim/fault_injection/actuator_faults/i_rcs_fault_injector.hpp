// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/i_rcs_fault_injector.hpp
//
// J-FAULT.2.4 (Phase 2 sub-session B.6 + B.7, 2026-06-06) — sub-interface
// for Reaction-Control-System (RCS) thruster fault injection. Third
// sibling of `IActuatorFaultInjector` (after `ITvcFaultInjector` from
// J-FAULT.2.2), bound to `ColdGasRcsModel` instead of `ActuatorModel`
// or `TvcModel`.
//
// **Why a separate sub-interface (Option A — open-closed, Rule #24)**
// ─────────────────────────────────────────────────────────────────
//
// `IActuatorFaultInjector::apply(ActuatorModel&, t_now_s)` is the
// existing contract for fin servo faults (B.1 servo_stuck +
// B.2 servo_runaway + B.3 servo_rate_limited). `ITvcFaultInjector::
// apply(TvcModel&, t_now_s)` is the J-FAULT.2.2 sibling for TVC
// faults (B.4 tvc_stuck). RCS faults need a third sub-interface
// because:
//
//   * `ColdGasRcsModel` is a third distinct target model (per-thruster
//     boolean command + tank state + Isp + nozzle geometry), NOT a
//     fin servo or a single 2-axis gimbal.
//
//   * Extending either existing sub-interface to take an optional
//     `ColdGasRcsModel*` would mean adding a second apply() method on
//     EVERY existing injector (Rule #30 Liskov: would force a no-op
//     overload on the 4 existing actuator + TVC injectors and force
//     downcast-style branching everywhere).
//
// **Decision**: open a NEW sub-interface `IRcsFaultInjector` (this
// header). Each fault sub-interface stays tightly bound to ITS target
// model. `ActuatorFaultManager` (the bridge class) dispatches to ALL
// three families — it already owns the `unique_ptr<I*FaultInjector>`
// pattern, and adding two new `unique_ptr<Rcs*FaultInjector>` members
// + 2 step/reset branches is the minimal change. This mirrors the
// Phase 1 design choice of 5 distinct sub-interfaces for the 5 sensor
// model families (IImuFaultInjector + IGpsFaultInjector +
// IMagFaultInjector + IBaroFaultInjector + IPitotFaultInjector).
//
// Rule compliance
// ───────────────
//
// * Rule #6  — design_only header. The flight binary never sees this;
//   the fault is constructed only when the operator opts in via the
//   GncFaultInjectionPanel. Flight builds pass `nullptr` for the
//   manager's RCS model pointer when the rocket has no RCS attached
//   (the wide majority — only exo-atmospheric vehicles + bus
//   platforms instantiate ColdGasRcsModel today; see
//   `core_cpp/include/jihad/sim/simulator.hpp::attach_rcs_model`).
//
// * Rule #13 — `apply()` returns void + the lifecycle never silently
//   swallows errors. Misconfiguration is caught at the Pydantic
//   boundary (`_FaultRcsStuckOpen` + `_FaultRcsFailedOff` validators
//   in `py_glue/m13_py/server/gnc_config.py`). The Manager dispatch
//   becomes a no-op when `rcs_model_ == nullptr` — and the audit/log
//   layer (Rule #33 wider-sweep) will surface that case loudly when
//   the operator's `rcs_stuck_open` or `rcs_failed_off` block reaches
//   a rocket without an RCS archetype.
//
// * Rule #20 — `apply()` is deterministic given the same `t_now_s` and
//   the same `ColdGasRcsModel` state. No RNG inside (sensor noise lives
//   in `core_cpp/src/sim/sensor_models/`, not here).
//
// * Rule #23 — reuses `IFaultInjector` lifecycle + diagnostics +
//   `FaultCategory::Actuator` (RCS faults are Category B per
//   `FAULT_TAXONOMY.yaml`). The fault state primitives on
//   `ColdGasRcsModel` (`stick_open` / `release_stuck_open` /
//   `set_failed_off` / `clear_failed_off` / `reset_fault_state`)
//   mirror the `ActuatorModel::jam_fin` / `release_fin` /
//   `reset_fault_state` pattern from J-FAULT.2.1 — the injector is the
//   trigger, the model primitive is the mechanism (the same Rule #23
//   reuse principle the founding Phase 2 sub-session established).
//
// * Rule #24 — extending the actuator-fault family with a new target
//   (RCS ≠ fin servo ≠ TVC nozzle) lands as a NEW sub-interface, not
//   as a breaking change to any existing `I*FaultInjector`. Adding a
//   4th actuator-family target later (e.g. parachute deploy, fin
//   release) would open a 4th sub-interface by the same pattern.
//
// * Rule #30 — Liskov contract: `apply()` MUST be a no-op when
//   `!is_active(t_now_s)`. Concrete injectors guard with an early
//   return before touching the RCS model.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

// Forward-declare ColdGasRcsModel — we only need a reference type in the
// apply() signature. The concrete type comes via
// `<jihad/dynamics/cold_gas_rcs.hpp>` in the call site + the concrete
// injector header.
namespace jihad::dynamics {
class ColdGasRcsModel;
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class IRcsFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to the live ColdGasRcsModel BEFORE the next
    /// command vector is consumed. Called from
    /// `ActuatorFaultManager::step` each tick when the manager has a
    /// non-null ColdGasRcsModel reference.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30 Liskov
    /// contract — the base interface guarantees this property).
    ///
    /// The founding rcs_stuck_open implementation calls
    /// `rcs.stick_open(idx, force_N)` on activation; rcs_failed_off
    /// calls `rcs.set_failed_off(idx, true)`. Both are idempotent —
    /// each injector carries an internal `armed_` flag so re-applying
    /// every tick is a cheap test+early-return (matches the J-FAULT.2.1
    /// + J-FAULT.2.2 idempotency contract).
    virtual void apply(jihad::dynamics::ColdGasRcsModel& rcs,
                       Scalar t_now_s) noexcept = 0;

    /// Actuator fault category — sub-interface owns the override so
    /// concrete derived classes inherit the right tag without each
    /// overriding individually. RCS faults are taxonomy B (actuator)
    /// per FAULT_TAXONOMY.yaml; the Sensor/Actuator/.../Software
    /// enum mirrors that.
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Actuator;
    }
};

}  // namespace jihad::sim::fault_injection::actuator_faults
