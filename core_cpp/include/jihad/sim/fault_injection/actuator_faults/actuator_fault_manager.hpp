// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.hpp
//
// J-FAULT.2.1 (Phase 2 sub-session 1, 2026-06-06) — bridge between the
// flight_essential `ActuatorModel` and the design_only fault injectors.
//
// Why a manager class (Rule #6 design)
// ────────────────────────────────────
//
// `jihad::dynamics::ActuatorModel` is **flight_essential** — it lands
// in the firmware binary. The fault injectors are **design_only** — they
// must never reach flight. Putting `unique_ptr<IActuatorFaultInjector>`
// directly on ActuatorModel would force the flight_essential header to
// include design_only types (Rule #6 violation, even with forward
// declaration the destructor of the unique_ptr drags the type in).
//
// Solution: keep ActuatorModel byte-identical (Rule #20 — no signature
// change, no header pollution, no symbol footprint regression) and put
// the fault state in a sibling `ActuatorFaultManager` that lives in
// `core_cpp/src/sim/...` (design_only territory). The Simulator owns
// both: the model executes per-tick deflection physics, the manager
// applies faults to the model BEFORE update() runs.
//
// Lifecycle
// ─────────
//
// * Constructed once at sim setup with the cfg + a reference to the
//   live ActuatorModel.
// * `step(t_now_s)` called by the Simulator AT THE TOP of each tick
//   before `actuator_->update(cmd, dt)`. Dispatches to every armed
//   injector; each injector internally guards on `is_active(t_now)`.
// * `reset()` called between Monte Carlo trials. Releases any jammed
//   fins on the model + clears each injector's internal armed flag so
//   the next trial starts clean (Rule #20 — without reset, fault state
//   leaks across trials).
//
// Single-fault scope today; the manager design intentionally supports
// multiple concurrent faults so Phase 2 B.2 + B.3 + B.4 sub-sessions
// can extend it by adding new `unique_ptr<IActuatorFaultInjector>`
// members + a new `if (cfg.tvc_stuck)` ctor branch + a new
// step() / reset() dispatch line.

#pragma once

#include "jihad/sim/fault_injection/actuator_faults/i_actuator_fault_injector.hpp"
#include "jihad/sim/fault_injection/actuator_faults/i_rcs_fault_injector.hpp"  // J-FAULT.2.4 (B.6 + B.7)
#include "jihad/sim/fault_injection/actuator_faults/i_tvc_fault_injector.hpp"  // J-FAULT.2.2 (B.4)
#include "jihad/sim/fault_injection/actuator_faults/rcs_failed_off_fault_injector.hpp"  // J-FAULT.2.4 (B.7)
#include "jihad/sim/fault_injection/actuator_faults/rcs_stuck_open_fault_injector.hpp"  // J-FAULT.2.4 (B.6)
#include "jihad/sim/fault_injection/actuator_faults/servo_stuck_fault_injector.hpp"
#include "jihad/sim/fault_injection/actuator_faults/servo_runaway_fault_injector.hpp"  // J-FAULT.2.1B
#include "jihad/sim/fault_injection/actuator_faults/servo_rate_limited_fault_injector.hpp"  // J-FAULT.2.1C
#include "jihad/sim/fault_injection/actuator_faults/tvc_stuck_fault_injector.hpp"  // J-FAULT.2.2 (B.4)

#include <memory>
#include <optional>

namespace jihad::dynamics {
class ActuatorModel;
class ColdGasRcsModel;  // J-FAULT.2.4 — forward-decl; full type via rcs_stuck_open_fault_injector.hpp above
class TvcModel;  // J-FAULT.2.2 — forward-decl; full type via tvc_stuck_fault_injector.hpp above
}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

// ── ActuatorFaultConfig (design_only POD) ───────────────────────────
//
// Operator-supplied fault configuration for one ActuatorModel. Bundles
// every actuator fault type the wizard can enable. Each field is
// optional + defaults to absent (no-fault baseline = Rule #20 byte
// identical to pre-J-FAULT.2.1 behaviour).
//
// Lives in design_only because `ServoStuckFault` (and the future
// servo_runaway / servo_rate_limited / tvc_stuck cfgs) are design_only
// types — the wizard supplies them only during operator-facing sim
// runs, never during flight.
struct ActuatorFaultConfig {
    std::optional<jihad::dynamics::ServoStuckFault> servo_stuck;
    std::optional<jihad::dynamics::ServoRunawayFault> servo_runaway;  // J-FAULT.2.1B (B.2)
    std::optional<jihad::dynamics::ServoRateLimitedFault> servo_rate_limited;  // J-FAULT.2.1C (B.3)
    std::optional<jihad::dynamics::TvcStuckFault> tvc_stuck;  // J-FAULT.2.2 (B.4)
    std::optional<jihad::dynamics::RcsStuckOpenFault> rcs_stuck_open;  // J-FAULT.2.4 (B.6)
    std::optional<jihad::dynamics::RcsFailedOffFault> rcs_failed_off;  // J-FAULT.2.4 (B.7)

    /// True if any fault is configured. Caller can skip manager
    /// construction entirely when this is false (saves one unique_ptr
    /// allocation + every per-tick `step()` early-return cost on
    /// the no-fault hot path).
    [[nodiscard]] bool any() const noexcept {
        return servo_stuck.has_value() || servo_runaway.has_value() ||
               servo_rate_limited.has_value() || tvc_stuck.has_value() ||
               rcs_stuck_open.has_value() || rcs_failed_off.has_value();
    }
};

// ── ActuatorFaultManager ───────────────────────────────────────────
class ActuatorFaultManager {
public:
    /// Construct from a config + a reference to the live actuator
    /// model. The manager does NOT take ownership of the model — the
    /// Simulator keeps the shared_ptr.
    ///
    /// J-FAULT.2.2 — the TvcModel pointer defaults to nullptr because
    /// the current JIHAD catalog (38/38 rockets per AGENTS.md §6.3
    /// maturity matrix) uses fin-only actuation. When `tvc_model` is
    /// nullptr AND the config carries `tvc_stuck`, the manager skips
    /// the TVC dispatch silently (the operator's intent is captured
    /// at the Pydantic + audit layers; the runtime no-op is honest
    /// for fin-only archetypes). Pass a non-null pointer once a TVC
    /// archetype lands in the catalog (J-FAULT.2.2.WIDER-SWEEP).
    ///
    /// J-FAULT.2.4 — the ColdGasRcsModel pointer defaults to nullptr
    /// because RCS is only attached to exo-atmospheric vehicles +
    /// upper stages + bus platforms. The Simulator passes
    /// `rcs_model_.get()` (which may be nullptr) when constructing
    /// the manager via `set_actuator_fault_config`. When `rcs_model`
    /// is nullptr AND the config carries `rcs_stuck_open` or
    /// `rcs_failed_off`, the manager skips the RCS dispatch silently
    /// — same contract as the TVC path.
    ActuatorFaultManager(jihad::dynamics::ActuatorModel& actuator,
                         const ActuatorFaultConfig& cfg,
                         jihad::dynamics::TvcModel* tvc_model = nullptr,
                         jihad::dynamics::ColdGasRcsModel* rcs_model = nullptr);
    ~ActuatorFaultManager();

    // Non-copyable, non-movable — the back-reference + unique_ptr
    // members make safe move semantics non-trivial, and the Simulator
    // never needs to move this object after construction. Holding a
    // unique_ptr<ActuatorFaultManager> on the Simulator gives identical
    // ownership ergonomics without the move boilerplate.
    ActuatorFaultManager(const ActuatorFaultManager&) = delete;
    ActuatorFaultManager& operator=(const ActuatorFaultManager&) = delete;
    ActuatorFaultManager(ActuatorFaultManager&&) = delete;
    ActuatorFaultManager& operator=(ActuatorFaultManager&&) = delete;

    /// Apply every armed fault to the underlying ActuatorModel. Called
    /// BEFORE `actuator.update()` each tick. The injector internally
    /// guards on `is_active(t_now_s)`, so this is cheap when no fault
    /// has activated yet.
    void step(double t_now_s) noexcept;

    /// Release any jammed fins + clear every injector's armed flag.
    /// Called between Monte Carlo trials to guarantee independence.
    void reset() noexcept;

    /// Const accessors for diagnostics + tests. Returns nullptr if the
    /// corresponding fault is not configured.
    [[nodiscard]] const ServoStuckFaultInjector* servo_stuck() const noexcept {
        return servo_stuck_.get();
    }
    [[nodiscard]] const ServoRunawayFaultInjector* servo_runaway() const noexcept {
        return servo_runaway_.get();
    }
    [[nodiscard]] const ServoRateLimitedFaultInjector* servo_rate_limited()
        const noexcept {
        return servo_rate_limited_.get();
    }
    [[nodiscard]] const TvcStuckFaultInjector* tvc_stuck() const noexcept {
        return tvc_stuck_.get();
    }
    [[nodiscard]] const RcsStuckOpenFaultInjector* rcs_stuck_open() const noexcept {
        return rcs_stuck_open_.get();
    }
    [[nodiscard]] const RcsFailedOffFaultInjector* rcs_failed_off() const noexcept {
        return rcs_failed_off_.get();
    }

    /// J-FAULT.2.2 — true iff the manager has a non-null TvcModel
    /// pointer (i.e. the host vehicle exposes a TVC nozzle). Used by
    /// tests + audit logging to distinguish "operator configured
    /// tvc_stuck but the rocket has no TVC" from "operator omitted
    /// tvc_stuck entirely". The first case is silent today (no-op
    /// dispatch); the second case is the no-fault baseline.
    [[nodiscard]] bool has_tvc_model() const noexcept {
        return tvc_model_ != nullptr;
    }

    /// J-FAULT.2.4 — true iff the manager has a non-null ColdGasRcsModel
    /// pointer (i.e. the host vehicle exposes an RCS thruster array).
    /// Used by tests + audit logging to distinguish "operator configured
    /// rcs_stuck_open / rcs_failed_off but the rocket has no RCS" from
    /// "operator omitted both rcs faults entirely". The first case is
    /// silent today (no-op dispatch); the second case is the no-fault
    /// baseline. Same contract as `has_tvc_model`.
    [[nodiscard]] bool has_rcs_model() const noexcept {
        return rcs_model_ != nullptr;
    }

private:
    jihad::dynamics::ActuatorModel& actuator_;
    jihad::dynamics::TvcModel* tvc_model_;  // J-FAULT.2.2 — nullable; nullptr ⇒ fin-only host
    jihad::dynamics::ColdGasRcsModel* rcs_model_;  // J-FAULT.2.4 — nullable; nullptr ⇒ no RCS host
    std::unique_ptr<ServoStuckFaultInjector> servo_stuck_;
    std::unique_ptr<ServoRunawayFaultInjector> servo_runaway_;  // J-FAULT.2.1B
    std::unique_ptr<ServoRateLimitedFaultInjector> servo_rate_limited_;  // J-FAULT.2.1C
    std::unique_ptr<TvcStuckFaultInjector> tvc_stuck_;  // J-FAULT.2.2 (B.4)
    std::unique_ptr<RcsStuckOpenFaultInjector> rcs_stuck_open_;  // J-FAULT.2.4 (B.6)
    std::unique_ptr<RcsFailedOffFaultInjector> rcs_failed_off_;  // J-FAULT.2.4 (B.7)
};

}  // namespace jihad::sim::fault_injection::actuator_faults
