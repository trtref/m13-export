// SPDX-License-Identifier: Apache-2.0
// @req SR-GUI-CPA-001
// CATEGORY: flight_optional

// jihad/gnc/closure_phase.hpp — Closest-point-of-approach (CPA) phase tracker.
//
//
// Shared by every target-homing guidance law that carries a "not closing"
// (beam-rider) fallback: ProportionalNavigationGuidance / AugmentedPnGuidance,
// OptimalPnGuidance, ImpactAngleGuidance, IgcGuidance.
//
// Why this exists (Zarchan, "Tactical and Strategic Missile Guidance" Ch.2):
// the textbook 2-D engagement TERMINATES at the closing-velocity sign change —
// that instant IS the closest point of approach (CPA) and the range there is
// the miss distance. A 6-DOF closed-loop simulation cannot stop integrating,
// so the homing law itself must resolve the engagement at CPA: once the
// missile has been closing and the closing velocity then drops to/below the
// closing threshold, the engagement is past CPA and the law must COAST (zero
// lateral command) instead of thrashing the airframe at max-g along the LOS
// toward a now-receding target.
//
// The shared discriminator is `has_begun_closing()`:
//   * before any closure (pure acquisition) → the law's existing beam-rider
//     (bias toward the target to establish a collision course) is legitimate;
//   * after closure has begun, a non-closing tick means the engagement reached
//     or passed CPA → coast. The flag is NOT a permanent latch: PN resumes
//     automatically if the closing velocity recovers, so a transient dip on a
//     maneuvering target does not abandon a still-winnable intercept.
//
// IEEE 754 audit (Rule #12):
// - `update()` guards `isfinite(range_m)` before touching `min_range_m`, so a
//   NaN/Inf range leaves the running miss distance untouched.
// - `closing_now` is computed by the caller from its own comparison (e.g.
//   `V_c > 0`); a NaN closing velocity yields `false` in IEEE 754, so a
//   poisoned tick never falsely marks the engagement as closing.
// - The flag is monotone false→true, so repeated identical compute() calls are
//   idempotent (Rule #20 determinism / Rule #30 contract invariant I12).

#pragma once

#include "jihad/common/types.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc {

// Stateful per-engagement CPA tracker. Caller-owned (one instance per
// guidance-law object); reset() restores the initial state. Zero allocation,
// no recursion, no blocking — safe on the guidance hot path (Rule #26).
struct ClosurePhase {
    // Closest approach achieved so far (running miss distance), metres.
    // Infinity until the first finite range is observed.
    Scalar min_range_m = std::numeric_limits<Scalar>::infinity();

    // True once the engagement has begun closing at least one tick. Monotone
    // false→true within an engagement; cleared only by reset().
    bool was_closing = false;

    // Feed the current range + whether the missile is closing on this tick.
    // `closing_now` is the caller's own closing predicate (PN: V_c > 0;
    // OPN/IGC/impact-angle: V_c >= v_c_min) so each law keeps a single source
    // of truth for its closing threshold.
    void update(Scalar range_m, bool closing_now) noexcept {
        if (std::isfinite(range_m) && range_m < min_range_m) {
            min_range_m = range_m;
        }
        if (closing_now) {
            was_closing = true;
        }
    }

    // Selects the not-closing fallback: false → acquisition (beam-rider),
    // true → post-CPA coast.
    bool has_begun_closing() const noexcept { return was_closing; }

    void reset() noexcept {
        min_range_m = std::numeric_limits<Scalar>::infinity();
        was_closing = false;
    }
};

}  // namespace jihad::gnc
