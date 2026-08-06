// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/i_actuator_fault_injector.hpp
//
// Phase 2 sub-interface for Category-B actuator faults (B.1 servo_stuck,
// B.2 servo_runaway, B.3 servo_rate_limited, B.4 tvc_stuck — and the
// permanent-physics B.5 fin_loss which lives in `core_cpp/src/dynamics/`
// NOT here per Rule #6).
//
// First extension of the fault-injector family OUTSIDE the sensor
// sub-domain (Phase 1 = A.1-A.8). The signature differs from the sensor
// sub-interfaces because the actuator state is not a single sample
// struct — it's a stateful object with per-fin commands, current
// positions, rate-limit history, and a jam mask. The injector therefore
// receives a reference to the live `jihad::dynamics::ActuatorModel`.
//
// Design notes
// ────────────
//
// 1. **Founding instance (J-FAULT.2.1, 2026-06-06)** — `servo_stuck`
//    reuses the existing R4.4.3 `jam_fin(idx, angle)` mechanism. The
//    injector is the trigger; the existing dynamics primitive is the
//    mechanism (Rule #23 — reuse the proven path, don't reinvent it).
//
// 2. **B.2 servo_runaway (planned)** — drive commanded deflection to
//    `±delta_max` regardless of input. Can also reuse `jam_fin` (with
//    the mechanical-stop angle as the target) — different config, same
//    mechanism.
//
// 3. **B.3 servo_rate_limited (planned)** — reduce per-fin rate ceiling
//    at runtime. This is a NEW mechanism (the existing `rate_max_` is a
//    single scalar applied to all fins) — adds per-fin `rate_max_per_fin_`
//    state to `ActuatorModel` + the injector sets it.
//
// 4. **B.4 tvc_stuck (planned)** — same pattern as servo_stuck but on
//    a different model (TVC actuator vs fin servo). Will probably need
//    its own sub-interface or a generic `IActuatorFaultInjector` that
//    targets whichever model the concrete injector wires to.
//
// Rule compliance
// ───────────────
//
// * Rule #6 — `design_only` header. The flight binary never sees this
//   file (the fault is constructed only when the operator opts in via
//   the GncFaultInjectionPanel; flight builds pass `nullptr` for the
//   fault injector hook).
//
// * Rule #13 — `apply()` returns void + the injector lifecycle (reset)
//   never silently swallows errors. Misconfiguration is caught at the
//   Pydantic boundary (`_FaultServoStuck` validator), not here.
//
// * Rule #20 — `apply()` is deterministic given the same `t_now_s` and
//   the same actuator state. No RNG inside (sensor noise lives elsewhere).
//
// * Rule #23 — reuses `IFaultInjector` lifecycle + diagnostics. Concrete
//   injectors inherit this sub-interface, not the base directly.
//
// * Rule #30 — Liskov contract: `apply()` MUST be a no-op when
//   `!is_active(t_now_s)`. Concrete injectors guard with an early
//   return before touching the actuator.

#pragma once

#include "jihad/sim/fault_injection/i_fault_injector.hpp"
#include "jihad/common/types.hpp"

// Forward-declare ActuatorModel — we only need a reference type in the
// apply() signature. The concrete type comes via
// `<jihad/dynamics/actuator.hpp>` in the call site + the concrete
// injector header.
namespace jihad::dynamics {
class ActuatorModel;
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class IActuatorFaultInjector : public IFaultInjector {
public:
    /// Apply the fault to the live ActuatorModel mid-`update()`.
    ///
    /// Called from `ActuatorModel::update()` AFTER trim/scale but
    /// BEFORE the rate-limit + saturation pipeline so the injector's
    /// effect (jam, force-to-stop, rate-cap) composes with the
    /// existing per-fin clamps honestly.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30 Liskov
    /// contract — the base interface guarantees this property).
    ///
    /// Implementations that need per-fin command access can take a
    /// non-const reference to the delta_cmd vector via the model's
    /// public command accessor (added in subclass-specific extensions).
    /// The founding servo_stuck implementation just calls
    /// `actuator.jam_fin(idx, angle)` on activation — no command
    /// vector access needed.
    virtual void apply(jihad::dynamics::ActuatorModel& actuator,
                       Scalar t_now_s) noexcept = 0;

    /// Actuator fault category — sub-interface owns the override so
    /// concrete derived classes inherit the right tag without each
    /// overriding individually.
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Actuator;
    }
};

}  // namespace jihad::sim::fault_injection::actuator_faults
