// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.cpp
//
// J-FAULT.2.1 founding implementation. See header for design rationale.

#include "jihad/sim/fault_injection/actuator_faults/actuator_fault_manager.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/cold_gas_rcs.hpp"  // J-FAULT.2.4 — ColdGasRcsModel::release_stuck_open / clear_failed_off in reset()
#include "jihad/dynamics/tvc_model.hpp"  // J-FAULT.2.2 — TvcModel::release_jam in reset()

namespace jihad::sim::fault_injection::actuator_faults {

ActuatorFaultManager::ActuatorFaultManager(
    jihad::dynamics::ActuatorModel& actuator,
    const ActuatorFaultConfig& cfg,
    jihad::dynamics::TvcModel* tvc_model,
    jihad::dynamics::ColdGasRcsModel* rcs_model)
    : actuator_(actuator),
      tvc_model_(tvc_model),
      rcs_model_(rcs_model) {
    if (cfg.servo_stuck.has_value()) {
        servo_stuck_ = std::make_unique<ServoStuckFaultInjector>(*cfg.servo_stuck);
    }
    if (cfg.servo_runaway.has_value()) {
        servo_runaway_ = std::make_unique<ServoRunawayFaultInjector>(*cfg.servo_runaway);
    }
    if (cfg.servo_rate_limited.has_value()) {
        // J-FAULT.2.1C — B.3 servo_rate_limited. UNLIKE B.1 + B.2
        // (which reuse R4.4.3 jam_fin), this injector uses a NEW
        // per-fin rate cap mechanism on ActuatorModel that does NOT
        // share the jam reset path — `reset()` below uses a different
        // closure (`clear_override_and_reset`) accordingly.
        servo_rate_limited_ = std::make_unique<ServoRateLimitedFaultInjector>(
            *cfg.servo_rate_limited);
    }
    if (cfg.tvc_stuck.has_value()) {
        // J-FAULT.2.2 — B.4 tvc_stuck. ALWAYS construct the injector
        // even when `tvc_model_ == nullptr` so the operator's intent
        // survives in `tvc_stuck()` accessor + the audit/log layer can
        // surface the "configured but no TVC archetype" case loudly.
        // The actual dispatch in step() guards on tvc_model_ != nullptr.
        tvc_stuck_ = std::make_unique<TvcStuckFaultInjector>(*cfg.tvc_stuck);
    }
    if (cfg.rcs_stuck_open.has_value()) {
        // J-FAULT.2.4 — B.6 rcs_stuck_open. Same contract as B.4
        // tvc_stuck: ALWAYS construct the injector so the operator's
        // intent survives in the accessor + audit log; dispatch in
        // step() guards on rcs_model_ != nullptr. Fin-only archetypes
        // see the injector but no live RCS mutation.
        rcs_stuck_open_ = std::make_unique<RcsStuckOpenFaultInjector>(
            *cfg.rcs_stuck_open);
    }
    if (cfg.rcs_failed_off.has_value()) {
        // J-FAULT.2.4 — B.7 rcs_failed_off. Same contract.
        rcs_failed_off_ = std::make_unique<RcsFailedOffFaultInjector>(
            *cfg.rcs_failed_off);
    }
}

ActuatorFaultManager::~ActuatorFaultManager() = default;

void ActuatorFaultManager::step(double t_now_s) noexcept {
    if (servo_stuck_) servo_stuck_->apply(actuator_, t_now_s);
    if (servo_runaway_) servo_runaway_->apply(actuator_, t_now_s);
    if (servo_rate_limited_) servo_rate_limited_->apply(actuator_, t_now_s);
    // J-FAULT.2.2 — TVC dispatch. Silent no-op when the host vehicle
    // has no TVC archetype (tvc_model_ == nullptr) — the catalog today
    // is 38/38 fin-only per AGENTS.md §6.3, so the typical sandbox run
    // hits this path. The injector itself is still constructed (so
    // tvc_stuck() accessor reflects the operator's intent + the audit
    // log can flag the mismatch); only the live model mutation is
    // skipped.
    if (tvc_stuck_ && tvc_model_) tvc_stuck_->apply(*tvc_model_, t_now_s);
    // J-FAULT.2.4 — RCS dispatch. Silent no-op when the host vehicle
    // has no RCS archetype (rcs_model_ == nullptr) — same contract as
    // the TVC path. The injector is still constructed so the audit
    // log + accessor surface the operator's intent honestly even when
    // the live model mutation is skipped.
    if (rcs_stuck_open_ && rcs_model_) rcs_stuck_open_->apply(*rcs_model_, t_now_s);
    if (rcs_failed_off_ && rcs_model_) rcs_failed_off_->apply(*rcs_model_, t_now_s);
}

void ActuatorFaultManager::reset() noexcept {
    // Helper closure releases an actuator-side override by fin index
    // then resets the injector's armed flag. Rule #23 — generic over
    // BOTH the release callable AND the injector type, so jam-based
    // injectors (B.1 + B.2) reuse the same template with
    // `actuator_.release_fin` while the rate-cap injector (B.3) uses
    // `actuator_.clear_fin_rate_max`. Caught silently because reset()
    // runs between trials and a throw here would poison Monte Carlo
    // aggregation. The index guard below makes the release call
    // exception-free for ARM `-fno-exceptions` builds.
    auto release_and_clear = [this](int idx, auto release_fn,
                                    auto& inj) noexcept {
        if (idx >= 0 && idx < actuator_.n_actuators()) {
            (actuator_.*release_fn)(idx);
        }
        inj->reset();
    };

    // Jam-based injectors (B.1 + B.2) — release_fin clears fin_jammed_.
    if (servo_stuck_) {
        release_and_clear(servo_stuck_->config().fin_idx,
                          &jihad::dynamics::ActuatorModel::release_fin,
                          servo_stuck_);
    }
    if (servo_runaway_) {
        release_and_clear(servo_runaway_->config().fin_idx,
                          &jihad::dynamics::ActuatorModel::release_fin,
                          servo_runaway_);
    }
    // Rate-cap injector (B.3, J-FAULT.2.1C) — clear_fin_rate_max
    // restores the nominal `rate_max_` for the named fin.
    if (servo_rate_limited_) {
        release_and_clear(servo_rate_limited_->config().fin_idx,
                          &jihad::dynamics::ActuatorModel::clear_fin_rate_max,
                          servo_rate_limited_);
    }

    // J-FAULT.2.2 — B.4 tvc_stuck. UNLIKE B.1-B.3 (fin-indexed
    // release_and_clear template), the TVC has no per-fin index — it's
    // a single 2-axis gimbal. The release path is therefore a direct
    // `tvc_model_->release_jam()` + `tvc_stuck_->reset()`. Guard on
    // tvc_model_ != nullptr because fin-only archetypes never built
    // a non-null TvcModel pointer (operator authored tvc_stuck against
    // a rocket without a TVC archetype — the audit row carries that).
    if (tvc_stuck_) {
        if (tvc_model_ != nullptr) {
            tvc_model_->release_jam();  // noexcept by contract
        }
        tvc_stuck_->reset();
    }

    // J-FAULT.2.4 — B.6 rcs_stuck_open + B.7 rcs_failed_off. The RCS
    // model exposes per-thruster release primitives (release_stuck_open
    // + clear_failed_off) — same shape as ActuatorModel::release_fin
    // for the jam-based actuator injectors. Guard on rcs_model_ !=
    // nullptr because fin-only archetypes (the catalog majority today)
    // never built a non-null ColdGasRcsModel pointer. The release
    // primitives are noexcept + bounds-check internally — no try/catch
    // needed.
    if (rcs_stuck_open_) {
        if (rcs_model_ != nullptr) {
            rcs_model_->release_stuck_open(
                rcs_stuck_open_->config().thruster_idx);
        }
        rcs_stuck_open_->reset();
    }
    if (rcs_failed_off_) {
        if (rcs_model_ != nullptr) {
            rcs_model_->clear_failed_off(
                rcs_failed_off_->config().thruster_idx);
        }
        rcs_failed_off_->reset();
    }
}

}  // namespace jihad::sim::fault_injection::actuator_faults
