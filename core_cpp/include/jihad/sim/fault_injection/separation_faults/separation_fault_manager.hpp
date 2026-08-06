// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/separation_fault_manager.hpp
//
// J-FAULT.5 (Phase 5, 2026-06-07) — bridge between the operator's
// authored SeparationFaultConfig and the runtime injectors. Mirrors
// the ActuatorFaultManager + EngineFaultManager bridge classes in
// shape (Rule #23 — same `step()` / `reset()` / `any()` API; same
// optional unique_ptr-per-injector storage; same Liskov-safe
// dispatch).
//
// The Simulator owns the manager via unique_ptr and consults it at
// two well-defined points each tick:
//   * BEFORE `mass_model_->execute_separation`:
//       `should_suppress_next_separation(t_now, mode)` — returns true
//       if ANY armed injector wants to suppress the upcoming
//       separation event. The Simulator obeys + records the
//       suppression in the relevant injectors' counters.
//   * AFTER `mass_model_->execute_separation` succeeds:
//       `apply_post_separation_kick(t_now, state, mass)` — fans out
//       to every armed injector that has a post-separation kick
//       hook. The state vector mutation is in-place.
//
// The `any()` short-circuit lets the Simulator skip both hooks
// entirely on the no-fault hot path (Rule #20 bit-exact baseline).

#pragma once

#include "jihad/sim/fault_injection/separation_faults/asymmetric_separation_fault_injector.hpp"
#include "jihad/sim/fault_injection/separation_faults/bolt_failure_fault_injector.hpp"
#include "jihad/sim/fault_injection/separation_faults/drop_tank_failure_fault_injector.hpp"
#include "jihad/sim/fault_injection/separation_faults/fairing_failure_fault_injector.hpp"
#include "jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp"

#include <memory>
#include <optional>

namespace jihad::sim::fault_injection::separation_faults {

/// SeparationFaultConfig — what the Pydantic layer passes in as the
/// operator-authored bundle. All four fields are independent; the
/// operator can arm any subset (e.g. only D.4 asymmetric kick + D.6
/// fairing failure on the same run). `any()` is the explicit short-
/// circuit predicate the Simulator uses to skip the dispatch on the
/// no-fault hot path.
struct SeparationFaultConfig {
    std::optional<jihad::dynamics::AsymmetricSeparationFault> asymmetric;     // D.4
    std::optional<jihad::dynamics::BoltFailureFault>          bolt_failure;   // D.5
    std::optional<jihad::dynamics::FairingFailureFault>       fairing_failure; // D.6
    std::optional<jihad::dynamics::DropTankFailureFault>      drop_tank_failure; // D.7

    [[nodiscard]] bool any() const noexcept {
        return asymmetric.has_value() || bolt_failure.has_value() ||
               fairing_failure.has_value() || drop_tank_failure.has_value();
    }
};

class SeparationFaultManager {
public:
    explicit SeparationFaultManager(const SeparationFaultConfig& cfg) {
        if (cfg.asymmetric.has_value()) {
            asymmetric_ = std::make_unique<AsymmetricSeparationFaultInjector>(
                *cfg.asymmetric);
        }
        if (cfg.bolt_failure.has_value()) {
            bolt_failure_ = std::make_unique<BoltFailureFaultInjector>(
                *cfg.bolt_failure);
        }
        if (cfg.fairing_failure.has_value()) {
            fairing_failure_ = std::make_unique<FairingFailureFaultInjector>(
                *cfg.fairing_failure);
        }
        if (cfg.drop_tank_failure.has_value()) {
            drop_tank_failure_ = std::make_unique<DropTankFailureFaultInjector>(
                *cfg.drop_tank_failure);
        }
    }

    ~SeparationFaultManager() = default;

    SeparationFaultManager(const SeparationFaultManager&) = delete;
    SeparationFaultManager& operator=(const SeparationFaultManager&) = delete;
    SeparationFaultManager(SeparationFaultManager&&) = delete;
    SeparationFaultManager& operator=(SeparationFaultManager&&) = delete;

    /// Hook (a) dispatch. Returns true if ANY armed injector wants
    /// to suppress the upcoming separation event (D.5/D.6/D.7). The
    /// Simulator calls this BEFORE invoking execute_separation and
    /// skips the actual separation if true is returned. Increments
    /// the matching injector's suppress_count_ for diagnostics.
    [[nodiscard]] bool should_suppress_next_separation(
        double t_now_s, jihad::dynamics::SeparationMode mode) noexcept {
        bool suppressed = false;
        if (bolt_failure_ &&
            bolt_failure_->should_suppress_next_separation(t_now_s, mode)) {
            bolt_failure_->note_suppression();
            suppressed = true;
        }
        if (fairing_failure_ &&
            fairing_failure_->should_suppress_next_separation(t_now_s, mode)) {
            fairing_failure_->note_suppression();
            suppressed = true;
        }
        if (drop_tank_failure_ &&
            drop_tank_failure_->should_suppress_next_separation(t_now_s, mode)) {
            drop_tank_failure_->note_suppression();
            suppressed = true;
        }
        return suppressed;
    }

    /// Hook (b) dispatch. Called AFTER a separation event has
    /// succeeded; fans out the post-separation kick to every armed
    /// injector that has one (today only D.4 asymmetric).
    void apply_post_separation_kick(double t_now_s,
                                    SeparationStateVector& state,
                                    jihad::Scalar mass_kg) noexcept {
        if (asymmetric_) {
            asymmetric_->apply_post_separation_kick(t_now_s, state, mass_kg);
        }
    }

    /// Hook (c) dispatch — J-FAULT.5.WIDER-SWEEP (2026-06-08).
    /// Called by the Simulator AFTER `should_suppress_next_separation`
    /// returned true, so each armed suppression injector can mutate
    /// the mass model in response. Today only D.7 drop_tank_failure
    /// uses this hook (operator-armed lateral CG offset); D.5/D.6
    /// inherit the default no-op because their pathology is symmetric.
    ///
    /// Bit-exact baseline (Rule #20): when neither D.5/D.6/D.7 is
    /// armed (drop_tank_failure_ == nullptr branch short-circuits)
    /// the dispatch is a single null-check; when D.7 is armed but its
    /// `cg_offset_y_m`/`cg_offset_z_m` are zero, the injector's
    /// internal guard short-circuits before calling shift_cg.
    void apply_post_suppression_mass_offset(
        double t_now_s,
        jihad::dynamics::MassPropertiesModel& mass_model) noexcept {
        if (drop_tank_failure_) {
            drop_tank_failure_->apply_post_suppression_mass_offset(
                t_now_s, mass_model);
        }
    }

    /// Clear every injector's armed flag so the next Monte Carlo
    /// trial starts pre-fault. Mirrors ActuatorFaultManager::reset.
    void reset() noexcept {
        if (asymmetric_) asymmetric_->reset();
        if (bolt_failure_) bolt_failure_->reset();
        if (fairing_failure_) fairing_failure_->reset();
        if (drop_tank_failure_) drop_tank_failure_->reset();
    }

    // ── Const accessors ───────────────────────────────────────────
    [[nodiscard]] const AsymmetricSeparationFaultInjector* asymmetric()
        const noexcept { return asymmetric_.get(); }
    [[nodiscard]] const BoltFailureFaultInjector* bolt_failure()
        const noexcept { return bolt_failure_.get(); }
    [[nodiscard]] const FairingFailureFaultInjector* fairing_failure()
        const noexcept { return fairing_failure_.get(); }
    [[nodiscard]] const DropTankFailureFaultInjector* drop_tank_failure()
        const noexcept { return drop_tank_failure_.get(); }

private:
    std::unique_ptr<AsymmetricSeparationFaultInjector> asymmetric_;       // D.4
    std::unique_ptr<BoltFailureFaultInjector>          bolt_failure_;     // D.5
    std::unique_ptr<FairingFailureFaultInjector>       fairing_failure_;  // D.6
    std::unique_ptr<DropTankFailureFaultInjector>      drop_tank_failure_;// D.7
};

}  // namespace jihad::sim::fault_injection::separation_faults
