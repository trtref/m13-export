// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/i_tvc_fault_injector.hpp
//
// J-FAULT.2.2 (Phase 2 sub-session B.4, 2026-06-06) — sub-interface for
// Thrust-Vector Control (TVC) fault injection. Sibling of
// `IActuatorFaultInjector` but bound to `TvcModel` instead of
// `ActuatorModel`.
//
// **Why a separate sub-interface (Option A — open-closed, Rule #24)**
// ─────────────────────────────────────────────────────────────────
//
// `IActuatorFaultInjector::apply(ActuatorModel&, t_now_s)` is the
// existing contract for fin servo faults (B.1 servo_stuck +
// B.2 servo_runaway, both shipped in J-FAULT.2.1/2.1B). Extending it
// to take an optional `TvcModel*` would mean either:
//
//   (a) Adding a second method `apply_tvc(TvcModel&, t_now_s)` —
//       which Rule #30 (Liskov) calls out as a smell because every
//       existing injector would then need to implement it as a
//       no-op overload + downcast-style branching everywhere.
//
//   (b) Changing the existing apply() signature to a variant /
//       union — which breaks every concrete injector already in
//       Phase 2 (servo_stuck + servo_runaway) → Rule #20 byte-
//       identical regression risk + Rule #24 violation (a 1-liner
//       servo_rate_limited addition shouldn't ripple through the
//       interface).
//
// **Decision**: open a NEW sub-interface `ITvcFaultInjector` (this
// header). Each fault sub-interface stays tightly bound to ITS
// target model. `IActuatorFaultInjector` keeps its
// `ActuatorModel&` contract; `ITvcFaultInjector` takes `TvcModel&`.
// `ActuatorFaultManager` (the bridge class) dispatches to BOTH
// families — it already owns the `unique_ptr<I*FaultInjector>`
// pattern, and a new `unique_ptr<TvcStuckFaultInjector>` member +
// 4th step/reset branch is the minimal change.
//
// This is the same architectural pattern Phase 1 used for the
// 3 distinct sensor sub-interfaces (IImuFaultInjector +
// IGpsFaultInjector + IMagFaultInjector — extended in J-FAULT.0.4
// + J-FAULT.1.7/1.8 to also include IBaroFaultInjector +
// IPitotFaultInjector). Each model class earns its own sub-
// interface; the manager glues them together.
//
// Rule compliance
// ───────────────
//
// * Rule #6  — design_only header. The flight binary never sees
//   this; the fault is constructed only when the operator opts in
//   via the GncFaultInjectionPanel. Flight builds pass `nullptr`
//   for the manager's TvcModel pointer (no TVC archetype in catalog
//   today — see `core_cpp/include/jihad/dynamics/tvc_model.hpp`
//   for the wider-sweep deferral).
//
// * Rule #13 — `apply()` returns void + the lifecycle never
//   silently swallows errors. Misconfiguration is caught at the
//   Pydantic boundary (`_FaultTvcStuck` validator). The Manager
//   dispatch becomes a no-op when `tvc_model_ == nullptr` — and
//   the audit/log layer (Rule #33 wider-sweep) will surface that
//   case loudly when the operator's `tvc_stuck` block reaches a
//   rocket without a TVC archetype.
//
// * Rule #20 — `apply()` is deterministic given the same
//   `t_now_s` and the same `TvcModel` state. No RNG inside.
//
// * Rule #23 — reuses `IFaultInjector` lifecycle + diagnostics +
//   `FaultCategory::Actuator` (TVC faults are Category B per
//   `FAULT_TAXONOMY.yaml`). The single shared closure pattern
//   in `ActuatorFaultManager::reset` (`release_and_clear`) will
//   gain a sibling `release_tvc_and_clear` that mirrors it —
//   same Rule #23 reuse principle, different target type.
//
// * Rule #24 — extending the actuator-fault family with a new
//   target (TVC ≠ fin servo) lands as a NEW sub-interface, not
//   as a breaking change to the existing `IActuatorFaultInjector`.
//   Adding the 3rd target (RCS) later will open a 3rd sub-
//   interface IRcsFaultInjector by the same pattern.
//
// * Rule #30 — Liskov contract: `apply()` MUST be a no-op when
//   `!is_active(t_now_s)`. Concrete injectors guard with an
//   early return before touching the TVC model.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

// Forward-declare TvcModel — we only need a reference type in the
// apply() signature. The concrete type comes via
// `<jihad/dynamics/tvc_model.hpp>` in the call site + the concrete
// injector header.
namespace jihad::dynamics {
class TvcModel;
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class ITvcFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to the live TvcModel BEFORE the next gimbal
    /// command is honoured. Called from `ActuatorFaultManager::step`
    /// each tick when the manager has a non-null TvcModel reference.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30 Liskov
    /// contract — the base interface guarantees this property).
    ///
    /// The founding tvc_stuck implementation just calls
    /// `tvc.jam_at(pitch, yaw)` on activation — no command vector
    /// access needed. Future TVC faults (e.g. `tvc_null_offset`,
    /// `tvc_rate_limited`) extend this contract.
    virtual void apply(jihad::dynamics::TvcModel& tvc,
                       Scalar t_now_s) noexcept = 0;

    /// Actuator fault category — sub-interface owns the override so
    /// concrete derived classes inherit the right tag without each
    /// overriding individually. TVC faults are taxonomy B (actuator)
    /// per FAULT_TAXONOMY.yaml; the Sensor/Actuator/.../Software
    /// enum mirrors that.
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Actuator;
    }
};

}  // namespace jihad::sim::fault_injection::actuator_faults
