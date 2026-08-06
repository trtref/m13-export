// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp
//
// J-FAULT.5 (Phase 5, 2026-06-07) — separation fault injection sub-
// interface. FOURTH sub-interface family in the IFaultInjector tree
// (after Phase 1 sensor, Phase 2 actuator, Phase 3 engine — per Rule
// #24 open-closed). Hosts the 4 separation-event pathology classes:
//
//   * D.4 asymmetric_separation — pyro bolts fire at slightly
//     different times causing an unintended angular kick on the upper
//     stage at the separation event.
//   * D.5 bolt_failure         — one or more pyro bolts fail to fire
//     (hung-stage condition); the separation event is suppressed
//     entirely so the stages remain physically connected.
//   * D.6 fairing_failure      — the protective payload fairing's
//     mass-jettison event is suppressed; the upper stage continues
//     to carry the extra mass + drag.
//   * D.7 drop_tank_failure    — the drop-tank mass-jettison event is
//     suppressed; the spent tank stays attached.
//
// Architectural shape
// ───────────────────
//
// Unlike the sensor / actuator / engine sub-interfaces (which call
// `apply(model, t)` to MUTATE the underlying model state every tick),
// separation-fault injectors are EVENT-TIME predicates. The Simulator
// already drives separation via `mass_model_->check_separation(t, alt,
// v)` + `mass_model_->execute_separation(t)`. The injectors hook in at
// TWO points:
//
//   (a) `should_suppress_next_separation(t_now_s, next_separation_mode)`
//       — called BEFORE execute_separation. Returns true ⇒ the
//       Simulator skips the separation entirely (D.5/D.6/D.7).
//
//   (b) `apply_post_separation_kick(t_now_s, state, mass_kg)` — called
//       AFTER execute_separation succeeded. Mutates the angular rate
//       portion of the state vector (D.4 asymmetric_separation).
//
// This split keeps the dispatch surface small — most injectors only
// implement one of the two hooks (D.4 only implements (b); D.5/D.6/D.7
// only implement (a)). Default implementations on the interface
// return false / no-op so a sub-class only overrides what it needs.
//
// Rule #20 byte-exact contract
// ────────────────────────────
//
// When the manager has zero injectors armed, both hooks are skipped
// entirely by the Simulator (the `any()` short-circuit on
// SeparationFaultConfig). Pre-J-FAULT.5 callers and any caller
// passing an empty SeparationFaultConfig get bit-exact pre-fault
// behaviour.
//
// IEEE 754 audit (Rule #12)
// ─────────────────────────
//
// Every concrete injector validates `is_active(t_now_s)` with an
// explicit `std::isfinite` guard so the gate cannot fire on a NaN
// timestamp (the NaN-poisoning anti-pattern from R7.6.x).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/mass_properties.hpp"

#include <Eigen/Dense>

#include <cstddef>

namespace jihad::sim::fault_injection::separation_faults {

/// Local alias for the simulator's 15-element state vector. Mirrors
/// `jihad::sim::StateVector` (defined in `jihad/sim/simulator.hpp`)
/// but declared here to avoid pulling the full Simulator header into
/// every injector translation unit. Layout matches Simulator::state_:
///   [pos(0..2), vel(3..5), quat(6..9), omega(10..12),
///    mass(13), spare(14)]
using SeparationStateVector = Eigen::Matrix<jihad::Scalar, 15, 1>;

class ISeparationFaultInjector {
public:
    virtual ~ISeparationFaultInjector() = default;

    /// Reset for the next Monte Carlo trial. The injector clears its
    /// armed_ flag so the next trial starts pre-fault.
    virtual void reset() noexcept = 0;

    /// Returns true if the given time is past `t_start_s` AND the
    /// injector's own envelope conditions are met. Pure-query — no
    /// side effects. NaN/Inf timestamps return false (Rule #12).
    [[nodiscard]] virtual bool is_active(double t_now_s) const noexcept = 0;

    /// Hook (a) — called by the Simulator BEFORE invoking
    /// `mass_model_->execute_separation(t)`. Returns true to suppress
    /// the upcoming separation entirely (D.5/D.6/D.7 use this hook).
    ///
    /// @param t_now_s            current simulator time (s)
    /// @param separation_mode    the separation_mode of the next
    ///                           pending stage (Cold/Hot/Fairing/
    ///                           DropTank/MIRV/Parallel). The injector
    ///                           uses this to scope-match — e.g. a
    ///                           fairing-failure injector only
    ///                           suppresses Fairing events, never
    ///                           Cold staging.
    /// @return true ⇒ the Simulator skips execute_separation; false ⇒
    ///         lets the separation proceed normally.
    ///
    /// Default: returns false (i.e. an injector that only implements
    /// hook (b) does not suppress separations).
    [[nodiscard]] virtual bool should_suppress_next_separation(
        double t_now_s,
        jihad::dynamics::SeparationMode separation_mode) const noexcept {
        (void)t_now_s;
        (void)separation_mode;
        return false;
    }

    /// Hook (b) — called by the Simulator AFTER a separation event
    /// has succeeded. Mutates the angular rate portion of the state
    /// vector to inject a roll/pitch/yaw kick (D.4 uses this).
    ///
    /// The default no-op signature lets D.5/D.6/D.7 inherit without
    /// implementing it (they only need hook (a)).
    ///
    /// @param t_now_s   current simulator time (s)
    /// @param state     full 15-element state vector (mutated in-place);
    ///                  layout: [pos(0..2), vel(3..5), quat(6..9),
    ///                  omega(10..12), mass(13), spare(14)]
    /// @param mass_kg   current vehicle mass after separation (kg) —
    ///                  used by some injectors to scale the kick.
    virtual void apply_post_separation_kick(double t_now_s,
                                            SeparationStateVector& state,
                                            jihad::Scalar mass_kg) noexcept {
        (void)t_now_s;
        (void)state;
        (void)mass_kg;
    }

    /// Hook (c) — J-FAULT.5.WIDER-SWEEP (2026-06-08) — called by the
    /// Simulator AFTER `should_suppress_next_separation` returned true
    /// (i.e. a D.5/D.6/D.7 injector vetoed the separation). Lets the
    /// injector mutate the MassPropertiesModel in response to the
    /// suppression — used today by D.7 drop_tank_failure to apply a
    /// one-shot lateral CG offset (the failed-release tank sits
    /// asymmetrically on one side of the airframe, shifting the CG
    /// off-axis and producing a constant rolling moment the FCS must
    /// absorb).
    ///
    /// The hook is invoked EVERY tick that suppression fires — the
    /// injector itself is responsible for the one-shot guard so the
    /// CG offset accumulates exactly once per Monte Carlo trial
    /// (reset() clears the guard for the next trial).
    ///
    /// Default no-op: D.5 (bolt_failure) and D.6 (fairing_failure)
    /// inherit it because their pathology is symmetric mass-only.
    /// D.7 overrides it when its `cg_offset_y_m`/`cg_offset_z_m`
    /// config is non-zero (zero ⇒ bit-exact pre-WIDER-SWEEP behaviour,
    /// Rule #20).
    ///
    /// @param t_now_s     current simulator time (s)
    /// @param mass_model  reference to the live MassPropertiesModel
    ///                    (the injector calls `shift_cg(dx, dy, dz)`
    ///                    to accumulate a permanent lateral offset).
    virtual void apply_post_suppression_mass_offset(
        double t_now_s,
        jihad::dynamics::MassPropertiesModel& mass_model) noexcept {
        (void)t_now_s;
        (void)mass_model;
    }
};

}  // namespace jihad::sim::fault_injection::separation_faults
