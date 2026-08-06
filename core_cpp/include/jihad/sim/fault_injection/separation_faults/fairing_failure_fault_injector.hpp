// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/fairing_failure_fault_injector.hpp
//
// D.6 — fairing_failure: the protective payload fairing's mass-only
// jettison event fails. The upper stage keeps carrying the extra
// 5-15% fairing mass + the bluff-body aerodynamic shape into vacuum
// (where the operator expected the cleaner uppe-stage body to take
// over). The payload also cannot deploy antennas or cameras because
// it is still buttoned inside the fairing.
//
// Hook signature
// ──────────────
//
// Implements `should_suppress_next_separation(t, mode)` — scope-
// matches ONLY the Fairing separation mode. Cold/Hot/DropTank/MIRV/
// Parallel pass through (those have their own injectors or are
// genuine staging that should not be suppressed by a fairing
// failure).
//
// Behaviour
// ─────────
//
// Same one-shot suppression contract as D.5 bolt_failure (the
// fairing event keeps re-triggering on each tick check_separation
// returns true; the injector keeps returning true so the mass-jet
// never executes). The mass timeline continues unchanged from the
// post-burnout cold-coast slope (no -mass_fairing_kg step at the
// scheduled time). The aerodynamic CD stays at the pre-fairing-jet
// value (per_stage_aero_ does not advance because mass_model_'s
// current_stage_idx stays put).

#pragma once

#include "jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp"

#include <cmath>

namespace jihad::dynamics {

struct FairingFailureFault {
    Scalar t_start_s = Scalar{0};
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::separation_faults {

class FairingFailureFaultInjector final : public ISeparationFaultInjector {
public:
    explicit FairingFailureFaultInjector(
        jihad::dynamics::FairingFailureFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override { suppress_count_ = 0; }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        return t_now_s >= static_cast<double>(cfg_.t_start_s);
    }

    [[nodiscard]] bool should_suppress_next_separation(
        double t_now_s,
        jihad::dynamics::SeparationMode mode) const noexcept override {
        if (!is_active(t_now_s)) return false;
        return mode == jihad::dynamics::SeparationMode::Fairing;
    }

    [[nodiscard]] int suppress_count() const noexcept { return suppress_count_; }
    [[nodiscard]] const jihad::dynamics::FairingFailureFault& config() const noexcept {
        return cfg_;
    }
    void note_suppression() noexcept { ++suppress_count_; }

private:
    jihad::dynamics::FairingFailureFault cfg_;
    int suppress_count_ = 0;
};

}  // namespace jihad::sim::fault_injection::separation_faults
