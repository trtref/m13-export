/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/three_loop_autopilot.hpp — Garnell three-loop autopilot.
//
// Garnell's classic missile autopilot (Garnell, *Guided Weapon Control
// Systems*, 1980, ch. 7) — three nested feedback loops on each lateral
// axis (pitch / yaw):
//
//     ┌──────────────────────────────── outer (acceleration) ──────────┐
//     │                  ┌────────────── middle (rate) ──────┐          │
//     │ a_cmd  ─►  ⊕ ─►  K_a + K_i/s + K_a·T_a·s  ─►  q_cmd  │          │
//     │           ▲                                          │          │
//     │           │                                          ▼          │
//     │       a_meas                                  ⊕ ──► K_q ──► δ ─┴── plant
//     │                                                ▲                   │
//     │                                                │                   │
//     │                                          q_meas + K_d (damping) ◄──┘
//
// Compared to the existing `PIDCascadeAutopilot` (which is a generic
// accel→attitude→rate cascade), this controller:
//
//   * Sums proportional + integral + lead terms in the **acceleration
//     loop** (Garnell §7.4) — closed loop tracks step accel without
//     attitude bookkeeping.
//   * Treats roll as an independent rate damper (skid-to-turn assumption,
//     standard for symmetric tactical missiles).
//   * Has *no* attitude feedback at all — δ comes straight from
//     (q_cmd − ω) and a damping (−K_d·ω) term, the "ω feedback" that
//     gives the loop its open-loop pole pair near the flight-control
//     frequency.
//
// The class is intentionally simple: gains are scalar (radial symmetry
// across pitch / yaw — the common assumption for a tactical missile in
// linear flight regime).  Mach-scheduled gains will plug in via the
// existing `LqrScheduler` pattern in a follow-up session; v1 ships
// fixed-gain so the wizard's `availability="available"` claim becomes
// true today (closes the vaporware gap flagged in `VAPORWARE_AUDIT.md`).
//
// @req SR-CTL-TLP-001, SR-CTL-TLP-002, SR-CTL-TLP-003

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
// J-GS.1.6 — ThreeLoopAutopilotParams was moved to its own header so
// ThreeLoopScheduler can depend on the params struct without sucking
// in the full ThreeLoopAutopilot class. This breaks the cycle that
// would otherwise occur when both controller and scheduler co-locate
// in this file (controller → scheduler → params → controller).
// Rule #23: one Params definition, two consumers (controller + scheduler).
#include "jihad/gnc/q_normalised_three_loop_scheduler.hpp"
#include "jihad/gnc/three_loop_autopilot_params.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"
#include "jihad/gnc/types.hpp"

#include <optional>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// ThreeLoopAutopilot
// ---------------------------------------------------------------------------
class ThreeLoopAutopilot : public AutopilotBackend {
   public:
    explicit ThreeLoopAutopilot(ThreeLoopAutopilotParams params = {});

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "three-loop"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AccelerationNed;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AccelerationNed;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    const ThreeLoopAutopilotParams& params() const noexcept { return p_; }

    // Diagnostics (read-only) — useful for HIL test plots.
    const Vector3& accel_integrator() const noexcept { return accel_int_; }
    const Vector3& last_accel_error() const noexcept { return last_accel_err_; }

    // Live gain trace (J-GNC-GAINTRACE) — the 4 scheduled gains ACTUALLY
    // applied last tick: [K_a, K_q, K_d, K_roll]. When a 2-D (or q-normalised)
    // schedule is installed these vary with Mach / altitude / q̄ each tick, so
    // the live time-history proves the schedule is being traversed; with no
    // schedule they equal the static `p_` gains (a flat, honest trace).
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::ThreeLoop;
        d.has_active_gains = true;
        d.active_gain_count = 4;
        d.active_gains[0] = last_gains_[0];
        d.active_gains[1] = last_gains_[1];
        d.active_gains[2] = last_gains_[2];
        d.active_gains[3] = last_gains_[3];
        return d;
    }

    // ---------------------------------------------------------------------
    // J-GS.1.6 — install a 2-D (Mach × altitude) gain schedule.
    //
    // After this call, `compute()` queries `schedule.params_at(mach,
    // altitude_m)` each tick and overrides the **scheduled subset**
    // of `ThreeLoopAutopilotParams` — specifically `K_a`, `K_q`,
    // `K_d`, `K_roll`, and `moment_max` — while preserving the non-
    // scheduled fields (`T_a`, `K_i_a`, `accel_int_clamp`,
    // `default_dt`) from the construction-time `p_`. The non-scheduled
    // fields are typically integrator tuning + lead time constants
    // that the offline batch-design tool (J-GS.1.4) does NOT vary
    // across (Mach, altitude) cells — they live on a slower time
    // scale than the scheduled feedback gains.
    //
    // Pass a default-constructed (empty) `ThreeLoopScheduler` to
    // disable scheduling and revert to the construction-time `p_`.
    // Activation: a schedule with empty axes (`mach_count() == 0`
    // OR `altitude_count() == 0`) is treated as "no schedule".
    //
    // `noexcept` — `std::vector<…>::operator=(std::vector&&)` is
    // noexcept; no allocation; safe to call at boot or between
    // flight phases (NOT inside the tick body).
    //
    // @req SR-CTL-TLP-SCHED-RUNTIME-001 (registered in docs/system/SRS.yaml
    //   — J-R7.SR-BACKFILL-2)
    // ---------------------------------------------------------------------
    void set_schedule(ThreeLoopScheduler schedule) noexcept;

    // True iff a non-empty schedule is currently installed.
    bool scheduling_active() const noexcept { return scheduling_active_; }

    // Read-only access to the installed schedule (default-constructed
    // when no schedule is active).
    const ThreeLoopScheduler& schedule() const noexcept { return scheduler_; }

    // ---------------------------------------------------------------------
    // J-GS.QNORM Phase D — install a Q-NORMALISED 2-D gain schedule.
    //
    // The q-normalised schedule stores each anchor's gains as
    // `k_*_star = K_* · q_design` (q-invariant factors) and recovers
    // the physical `K_*` at runtime by dividing by the CURRENT dynamic
    // pressure (`q_dynamic_pa` from `derive_scheduler_air_data`). This
    // flattens the schedule ~50× on cruise / SAM / SRBM / HGV envelopes
    // (`q̄` varies 30×–120×) so adjacent-anchor differences stop tripping
    // the Lipschitz CI gate. See `docs/Q_NORMALISED_SCHEDULER_DESIGN.md`
    // (J-GS.5.2-CRUISE-FOLLOWUP Wave H2 design proposal).
    //
    // After this call, `compute()` queries
    // `q_normalised_scheduler_.params_at(mach, altitude_m, q_dynamic_pa)`
    // each tick and overrides the **scheduled subset** of
    // `ThreeLoopAutopilotParams` — `K_a`, `K_q`, `K_d`, `K_roll`, and
    // `moment_max` — while preserving the non-scheduled fields (`T_a`,
    // `K_i_a`, `accel_int_clamp`, `default_dt`) from the construction-
    // time `p_`. Same param-override contract as the classical
    // `set_schedule` — the two schedules are TWO REPRESENTATIONS of the
    // same scheduled-subset, never both active at once.
    //
    // **Mutual exclusion with `set_schedule(ThreeLoopScheduler)`**
    // (Rule #38 honest disclosure): a controller can hold at most ONE
    // active schedule. Installing a non-empty q-normalised schedule
    // automatically disables any classical schedule that was previously
    // installed, and vice versa. The disabled-side `scheduler_` /
    // `q_normalised_scheduler_` storage is preserved so the operator
    // can swap back without rebuilding from anchors — the
    // `*_scheduling_active_` boolean is the actual gate. Pass a
    // default-constructed (empty) `QNormalisedThreeLoopScheduler` to
    // disable q-normalised scheduling AND leave the classical schedule
    // (if any) untouched in its previously-active state.
    //
    // **Backward compatibility** (Rule #24): existing
    // `set_schedule(ThreeLoopScheduler)` is preserved bit-exactly — no
    // existing test that uses it needs to change. The q-normalised
    // path is strictly additive: a controller that never calls
    // `set_schedule_q_normalised` behaves identically to its pre-Phase-D
    // self.
    //
    // `noexcept` — `std::move`-assignment on
    // `QNormalisedThreeLoopScheduler` is noexcept (the type holds only
    // `std::vector<Scalar>` + `std::vector<QNormalisedThreeLoopAnchor>`,
    // both of which move-noexcept). Safe to call at boot or between
    // flight phases (NOT inside the tick body — that would conflict
    // with the q-normalised path's own use of the active scheduler).
    //
    // @req SR-CTL-Q-NORMALISED-AUTOPILOT-001 (registered in
    //   docs/system/SRS.yaml — J-R7.SR-BACKFILL-2)
    // ---------------------------------------------------------------------
    void set_schedule_q_normalised(
        QNormalisedThreeLoopScheduler schedule) noexcept;

    // True iff a non-empty q-normalised schedule is currently installed.
    bool q_normalised_scheduling_active() const noexcept {
        return q_normalised_scheduling_active_;
    }

    // Read-only access to the installed q-normalised schedule
    // (default-constructed when no schedule is active).
    const QNormalisedThreeLoopScheduler& q_normalised_schedule() const noexcept {
        return q_normalised_scheduler_;
    }

   private:
    ThreeLoopAutopilotParams p_;
    Vector3 accel_int_      = Vector3::Zero();
    Vector3 last_accel_err_ = Vector3::Zero();
    std::optional<Scalar> last_t_;

    // J-GNC-GAINTRACE (2026-07-15) — the four scheduled gains actually applied
    // on the last compute() tick: [K_a, K_q, K_d, K_roll]. Defaults match the
    // ThreeLoopAutopilotParams defaults so a pre-first-tick snapshot is sane;
    // overwritten each tick with the (possibly scheduled) applied values.
    std::array<Scalar, 4> last_gains_{1.0, 1.0, 0.5, 0.05};

    // J-GS.1.6 — optional classical 2-D scheduler. Empty (default-
    // constructed) means "use static p_". The non-scheduled fields of
    // ThreeLoopAutopilotParams (T_a, K_i_a, accel_int_clamp,
    // default_dt) always come from `p_` — the scheduler only
    // overrides {K_a, K_q, K_d, K_roll, moment_max}.
    ThreeLoopScheduler scheduler_;
    bool scheduling_active_ = false;

    // J-GS.QNORM Phase D — optional Q-NORMALISED 2-D scheduler. Same
    // param-override contract as the classical scheduler, additionally
    // takes the current `q_dynamic_pa` to recover physical gains from
    // q-invariant `k_*_star` storage. Mutually exclusive with the
    // classical path — see `set_schedule_q_normalised` docs.
    QNormalisedThreeLoopScheduler q_normalised_scheduler_;
    bool q_normalised_scheduling_active_ = false;
};

}  // namespace jihad::gnc
