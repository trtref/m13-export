// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/drop_tank_failure_fault_injector.hpp
//
// D.7 — drop_tank_failure: a strap-on drop-tank fails to release
// after burnout. The mass-jet event is suppressed, so the spent
// tank's dead mass (and any side-mounted aero) keeps riding the
// upper stage. For asymmetric drop-tank archetypes (a single tank
// on one side) the failure additionally produces a lateral CG
// offset, which the active control loop must absorb.
//
// Hook signature
// ──────────────
//
// Founding (J-FAULT.5, 2026-06-07): hook (a) only,
//   `should_suppress_next_separation`. Mass-only suppression.
//
// J-FAULT.5.WIDER-SWEEP (2026-06-08): adds hook (c)
//   `apply_post_suppression_mass_offset` for the operator-armed
//   lateral CG asymmetry path (Rule #34 advisory_only — the
//   operator authors `cg_offset_y_m`/`cg_offset_z_m` via the
//   wizard or sandbox YAML; the catalog can also seed defaults
//   via the new `drop_tank_geometry` block on stages[i].
//   propulsion).
//
// Scope-matches ONLY the DropTank separation mode; everything
// else passes through.
//
// Behaviour
// ─────────
//
// The mass-only DropTank jettison event is suppressed indefinitely
// (until reset()). The mass timeline does NOT step down by the
// drop-tank's dry mass.
//
// J-FAULT.5.WIDER-SWEEP: when `cg_offset_y_m`/`cg_offset_z_m` are
// non-zero (operator-armed), hook (c) applies a ONE-SHOT call to
// `mass_model.shift_cg(0, cg_offset_y_m, cg_offset_z_m)` on the
// first suppression event after `t_start_s`. The shift is permanent
// (R4.4.2 semantics — reset_cg_shift is NOT called) so the FCS
// sees a constant rolling moment + lateral CG offset for the
// remainder of the trajectory. `reset()` clears the one-shot guard
// so the next Monte Carlo trial starts pre-fault (the cg_shift_
// itself is owned by the MassPropertiesModel and reset there).
//
// Zero offset (default) ⇒ bit-exact pre-WIDER-SWEEP behaviour
// (Rule #20 — every existing test that armed D.7 with
// `DropTankFailureFault{t_start_s = X}` continues to produce the
// same trajectory because hook (c) becomes a no-op).

#pragma once

#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp"

#include <cmath>

namespace jihad::dynamics {

struct DropTankFailureFault {
    Scalar t_start_s = Scalar{0};

    // J-FAULT.5.WIDER-SWEEP (2026-06-08) — lateral CG offset that the
    // FAILED-RELEASE drop-tank introduces on the airframe (body frame,
    // metres). When non-zero, hook (c)
    // `apply_post_suppression_mass_offset` fires ONCE on the first
    // suppression event and accumulates a permanent CG shift via
    // `MassPropertiesModel::shift_cg(0, cg_offset_y_m, cg_offset_z_m)`.
    //
    // Convention:
    //   +Y = right side of the airframe (operator's view from tail)
    //   +Z = downward (body-fixed)
    //
    // Defaults (0, 0) ⇒ no lateral CG shift; mass-only suppression
    // behaves bit-exact to pre-WIDER-SWEEP (Rule #20).
    //
    // Realistic envelope ±2.0 m (tactical drop-tanks: 0.1-0.5 m;
    // cruise/strategic: up to 1.5 m for outboard pylons). Validated
    // at the Pydantic boundary, not in the injector (the injector is
    // a pure mutator).
    Scalar cg_offset_y_m = Scalar{0};
    Scalar cg_offset_z_m = Scalar{0};
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::separation_faults {

class DropTankFailureFaultInjector final : public ISeparationFaultInjector {
public:
    explicit DropTankFailureFaultInjector(
        jihad::dynamics::DropTankFailureFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        suppress_count_ = 0;
        cg_offset_applied_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        return t_now_s >= static_cast<double>(cfg_.t_start_s);
    }

    [[nodiscard]] bool should_suppress_next_separation(
        double t_now_s,
        jihad::dynamics::SeparationMode mode) const noexcept override {
        if (!is_active(t_now_s)) return false;
        return mode == jihad::dynamics::SeparationMode::DropTank;
    }

    /// J-FAULT.5.WIDER-SWEEP (2026-06-08) — hook (c) implementation
    /// for the operator-armed lateral CG asymmetry. Called by the
    /// Simulator AFTER `should_suppress_next_separation` returned
    /// true (i.e. this very tick saw a DropTank suppression).
    ///
    /// ONE-SHOT semantics — the first call mutates the mass model
    /// and sets `cg_offset_applied_`; subsequent calls are no-ops
    /// even if the suppression continues firing every tick. `reset()`
    /// clears the guard for the next Monte Carlo trial.
    ///
    /// Zero offset ⇒ no mutation (the shift_cg call is gated on both
    /// components being non-zero). This preserves Rule #20 bit-exact
    /// for every test that armed D.7 without specifying a CG offset.
    void apply_post_suppression_mass_offset(
        double t_now_s,
        jihad::dynamics::MassPropertiesModel& mass_model) noexcept override {
        if (cg_offset_applied_) return;
        if (!is_active(t_now_s)) return;
        // Bit-exact guard: zero offset is the founding behaviour.
        if (cfg_.cg_offset_y_m == jihad::Scalar{0} &&
            cfg_.cg_offset_z_m == jihad::Scalar{0}) {
            return;
        }
        // Body-X (longitudinal) shift is intentionally zero — a
        // failed-release drop-tank is laterally offset; the
        // longitudinal CG impact is already captured by the mass-only
        // suppression (the dead mass at its nominal axial station).
        mass_model.shift_cg(jihad::Scalar{0},
                            cfg_.cg_offset_y_m,
                            cfg_.cg_offset_z_m);
        cg_offset_applied_ = true;
    }

    [[nodiscard]] int suppress_count() const noexcept { return suppress_count_; }
    [[nodiscard]] bool cg_offset_applied() const noexcept {
        return cg_offset_applied_;
    }
    [[nodiscard]] const jihad::dynamics::DropTankFailureFault& config() const noexcept {
        return cfg_;
    }
    void note_suppression() noexcept { ++suppress_count_; }

private:
    jihad::dynamics::DropTankFailureFault cfg_;
    int suppress_count_ = 0;
    bool cg_offset_applied_ = false;
};

}  // namespace jihad::sim::fault_injection::separation_faults
