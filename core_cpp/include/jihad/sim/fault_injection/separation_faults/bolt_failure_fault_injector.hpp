// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-SEPARATION-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/separation_faults/bolt_failure_fault_injector.hpp
//
// D.5 — bolt_failure: one or more pyro bolts on the separation ring
// FAIL TO FIRE (electrical no-go, wet powder, broken wire). The
// stages stay physically connected — a "hung stage" condition in the
// launch literature.
//
// Hook signature
// ──────────────
//
// Implements `should_suppress_next_separation(t, mode)` (hook (a)).
// When activated, returns true for any non-Fairing / non-DropTank
// separation mode (Cold/Hot/MIRV/Parallel) — these are the cold/hot
// staging events where the bolts physically connect the two stages.
// Fairing + DropTank failures have their own dedicated injectors
// (D.6 + D.7) because the failure mode + the operator's mental model
// + the physical mechanism differ.
//
// Behaviour after suppression
// ───────────────────────────
//
// When this injector suppresses a cold/hot separation, the
// Simulator's check_separation/execute_separation pair becomes a
// no-op for the rest of the run (the same pending event keeps re-
// triggering but the injector keeps suppressing). The upper stage's
// mass + propellant timeline therefore stays fused with the lower
// stage's — when the upper engine ignites it pushes the entire stack
// + the propellant accounting (drag, total mass, CG) keeps the lower
// stage included.
//
// This is exactly what the operator wants to test:
//   * Does the FCS detect the missing separation (e.g. by comparing
//     measured vs. expected acceleration)?
//   * Does the FDIR escalate to range-safety / self-destruct in time?
//   * Does the guidance loop recognise it cannot reach the target
//     with the extra mass?
//
// Scope guard
// ───────────
//
// The injector only suppresses separations after t_start_s. Pre-
// onset, it returns false from both hooks (Rule #30 Liskov contract).

#pragma once

#include "jihad/sim/fault_injection/separation_faults/i_separation_fault_injector.hpp"

#include <cmath>

namespace jihad::dynamics {

struct BoltFailureFault {
    Scalar t_start_s = Scalar{0};
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::separation_faults {

class BoltFailureFaultInjector final : public ISeparationFaultInjector {
public:
    explicit BoltFailureFaultInjector(
        jihad::dynamics::BoltFailureFault cfg) noexcept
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
        // Scope: only cold/hot/MIRV/Parallel staging events. Fairing
        // + DropTank have their own injectors (D.6 + D.7) so this
        // injector does NOT scope-match them.
        using jihad::dynamics::SeparationMode;
        return mode == SeparationMode::Cold ||
               mode == SeparationMode::Hot ||
               mode == SeparationMode::MIRV ||
               mode == SeparationMode::Parallel;
    }

    [[nodiscard]] int suppress_count() const noexcept { return suppress_count_; }
    [[nodiscard]] const jihad::dynamics::BoltFailureFault& config() const noexcept {
        return cfg_;
    }

    /// Called by the manager after the Simulator confirms the
    /// suppression took effect (so tests + diagnostics can observe
    /// how many events were suppressed across the run).
    void note_suppression() noexcept { ++suppress_count_; }

private:
    jihad::dynamics::BoltFailureFault cfg_;
    int suppress_count_ = 0;
};

}  // namespace jihad::sim::fault_injection::separation_faults
