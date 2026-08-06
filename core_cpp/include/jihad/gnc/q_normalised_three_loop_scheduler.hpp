/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/q_normalised_three_loop_scheduler.hpp — Mach × altitude
// bilinear gain selector for the Garnell three-loop autopilot that
// stores Q-INVARIANT gain factors (k_a*, k_q*, k_d*, k_roll*) and
// divides by the current dynamic pressure at runtime.
//
//
// **What this class does (vs the classical `ThreeLoopScheduler`):**
// Each anchor holds `(k_a_star, k_q_star, k_d_star, k_roll_star)` where
// `k_*_star ≡ K_* · q_design` and `q_design = ½ρ(h_anchor)·V(M_anchor)²`
// is the dynamic pressure at which the anchor was synthesised. At
// runtime the caller supplies the current measured `q_dynamic_pa`
// and the scheduler returns the un-normalised
// `ThreeLoopAutopilotParams` via per-axis division:
//
//     K_a    = k_a*    / max(q_dynamic_pa, q_floor)
//     K_q    = k_q*    / max(q_dynamic_pa, q_floor)
//     K_d    = k_d*    / max(q_dynamic_pa, q_floor)
//     K_roll = k_roll* / max(q_dynamic_pa, q_floor)
//
// The motivation is documented in `docs/Q_NORMALISED_SCHEDULER_DESIGN.md`
// (J-GS.5.2-CRUISE-FOLLOWUP Wave H2): three-loop scalar gains scale as
// `~q̄` across cruise / SAM / SRBM / HGV envelopes (`q̄` varies 30×–120×),
// so adjacent-anchor differences trip the Lipschitz CI gate. Storing the
// `q_design`-multiplied factor flattens the schedule by ~50× and lets the
// runtime recover the physical gain by a single divide.
//
// **Scope (POC only):** this header lands the C++ class + the noexcept
// factory + the bilinear query. It is NOT registered with any controller,
// NOT exposed to Python, and NOT consumed by any rocket today. Migration
// is a multi-session sequence (Phases B–F in the design doc).
//
// **Reuse policy (Rule #23):** every error code returned is the existing
// `LqrError` enum — `q_normalised_three_loop_scheduler.cpp` does not
// declare a parallel error type. The output value type is the existing
// `ThreeLoopAutopilotParams` — identical to what `ThreeLoopScheduler::
// params_at` returns, so consumer code is interchangeable.
//
// **Adversarial guard (Rule #12):** `q_dynamic_pa < 0`, NaN, or Inf
// fail-stop via `JIHAD_ASSERT`. A clamp to `q_floor = 1.0 Pa` handles
// the legitimate `q ≈ 0` launch-pad condition (the controller has no
// useful authority there anyway).
//
// @req SR-CTL-Q-NORMALISED-SCHED-001 — J-GS.5.2-CRUISE-FOLLOWUP H2
// (this is a placeholder SR; formal registration in `docs/system/SRS.yaml`
// happens with the Phase D controller wire-up, tracked in
// `MOCK_DEBT::gain-schedule-q-normalised-scheduler`).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/lqr_error.hpp"                  // Rule #23: reuse noexcept-status enum
#include "jihad/gnc/three_loop_autopilot_params.hpp" // ThreeLoopAutopilotParams (output type)

#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// One anchor in the q-normalised 2-D schedule.
//
// `mach` and `altitude_m` are diagnostic labels (the active grid is the
// `mach_axis` / `altitude_axis` supplied to the constructor). The four
// `k_*_star` fields are q-invariant gain factors — see the class header
// for the definition. `moment_max_star` follows the same q-invariant
// convention (multiplied by `q_design` before storage; recovered by
// `/ q_dynamic_pa` at query time).
//
// Default `moment_max_star` is the q-invariant equivalent of
// `ThreeLoopAutopilotParams::moment_max{0.5, 5.0, 5.0}` at a nominal
// `q_design = 1 Pa` — i.e. the same numeric value. The constructor
// caller MUST set this field per anchor whenever a real schedule is
// built; the default exists so the test harness can build minimal
// anchors quickly.
// ---------------------------------------------------------------------------
struct QNormalisedThreeLoopAnchor {
    Scalar mach = 0;
    Scalar altitude_m = 0;

    // Q-INVARIANT factors. Units: physical gain · Pa.
    //   k_a_star    = K_a    · q_design (rad·s·Pa / (m·s²))
    //   k_q_star    = K_q    · q_design (N·m·Pa / (rad/s))
    //   k_d_star    = K_d    · q_design (N·m·Pa / (rad/s))
    //   k_roll_star = K_roll · q_design (N·m·Pa / (rad/s))
    Scalar k_a_star = 0;
    Scalar k_q_star = 0;
    Scalar k_d_star = 0;
    Scalar k_roll_star = 0;

    // Moment saturation (roll, pitch, yaw) in N·m — the PHYSICAL maximum
    // moment the fins can produce at this design point. Unlike the four
    // k_*_star gains, this is NOT divided by q at query time because
    // fin authority scales WITH q (M_max = q·S·d·|Cm_δ|·δ_max). The
    // field is named `moment_max_star` for binary layout compatibility
    // with the JTLQ format but its semantic is "design-point moment_max,
    // bilinearly interpolated at runtime without q-division".
    Vector3 moment_max_star{0.5, 5.0, 5.0};

    std::string label;
};

// ---------------------------------------------------------------------------
// QNormalisedThreeLoopScheduler — q-normalised sibling of
// `ThreeLoopScheduler`. Same row-major layout
// (`anchors[i_mach * altitude_count + i_alt]`), same bilinear
// interpolation, same noexcept-factory pattern. The only API difference
// is that `params_at` takes a third argument `q_dynamic_pa`.
//
// Construction is via the noexcept `try_from_points` factory only —
// there is no throwing constructor, so the class compiles cleanly on
// the `mcu` profile (Rule #8). Host tests that want to construct
// quickly can use the noexcept-default ctor + a successful
// `try_from_points` call.
// ---------------------------------------------------------------------------
class QNormalisedThreeLoopScheduler {
   public:
    QNormalisedThreeLoopScheduler() noexcept = default;

    // Noexcept factory — validates axes + anchors without throwing,
    // returns the existing `LqrError` enum on every failure mode the
    // classical `ThreeLoopScheduler::try_from_points` reports.
    //
    // Contract (Rule #23 — semantically identical to the classical
    // factory; tests can share the same validation matrix):
    //   * `out != nullptr`                                       (else NullOutput)
    //   * Both axes non-empty                                    (else ScheduleEmpty)
    //   * `anchors.size() == mach_axis.size() * altitude_axis.size()` (else BadKShape)
    //   * Each axis strictly increasing                          (BadKShape / DuplicateMach)
    //   * Every axis value finite                                (else NonFiniteAnchor)
    //   * Every anchor's four `k_*_star` + `moment_max_star`
    //     are finite                                             (else NonFiniteAnchor)
    //
    // On success the scheduler owns the moved-in axes and anchors.
    // On failure `*out` is left untouched.
    static LqrError try_from_points(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<QNormalisedThreeLoopAnchor> anchors,
        QNormalisedThreeLoopScheduler* out) noexcept;

    // The KEY interface — caller supplies the CURRENT dynamic pressure
    // from air data. Returns a fully-formed `ThreeLoopAutopilotParams`
    // with the four `K_*` gains and the 3-axis `moment_max` already
    // divided by `max(q_dynamic_pa, q_floor)`. The non-scheduled fields
    // (`T_a`, `K_i_a`, `accel_int_clamp`, `default_dt`) inherit the
    // struct defaults.
    //
    // Adversarial inputs (Rule #12 fail-stop):
    //   * `mach` or `altitude_m` NaN/Inf → JIHAD_ASSERT (matches the
    //     classical scheduler: a NaN here is upstream sensor poisoning,
    //     not a recoverable runtime condition).
    //   * `q_dynamic_pa < 0` → JIHAD_ASSERT (unphysical).
    //   * `q_dynamic_pa` NaN/Inf → JIHAD_ASSERT.
    //   * `q_dynamic_pa < q_floor` → clamped to `q_floor = 1.0 Pa`
    //     (legitimate launch-pad condition; the controller has no
    //     useful authority there anyway).
    //
    // Pre-condition: the scheduler is non-empty. Querying an empty
    // (default-constructed) scheduler is a logic error and fail-stops.
    ThreeLoopAutopilotParams params_at(Scalar mach,
                                        Scalar altitude_m,
                                        Scalar q_dynamic_pa) const;

    // ── Read-only accessors ────────────────────────────────────────
    const std::vector<Scalar>& mach_axis() const noexcept { return mach_axis_; }
    const std::vector<Scalar>& altitude_axis() const noexcept {
        return altitude_axis_;
    }
    const std::vector<QNormalisedThreeLoopAnchor>& anchors() const noexcept {
        return anchors_;
    }
    int mach_count() const noexcept {
        return static_cast<int>(mach_axis_.size());
    }
    int altitude_count() const noexcept {
        return static_cast<int>(altitude_axis_.size());
    }
    bool empty() const noexcept { return mach_axis_.empty(); }

   private:
    std::vector<Scalar> mach_axis_;
    std::vector<Scalar> altitude_axis_;
    std::vector<QNormalisedThreeLoopAnchor> anchors_;  // row-major (mach outer, alt inner)
};

}  // namespace jihad::gnc
