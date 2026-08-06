// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/optimal_pn_guidance.hpp — Optimal Proportional Navigation
// (Bryson & Ho 1969, ch. 14; Ben-Asher & Yaesh 1998).
//
// The problem
// -----------
// Classical PN: a_cmd = N · V_c · λ̇  with N ∈ [3, 5] heuristic.
//
// Optimal PN: derived from quadratic optimal control on the linearised
// pursuit equations with a quadratic miss-distance cost.  For a non-
// maneuvering target, the optimal navigation gain is *time-varying*:
//
//     a_cmd(t)  =  (N' / T_go²) · ZEM(t)
//
// where
//
//     N'      = 3                 (constant-velocity target)
//     T_go    = R / V_c            (time-to-go estimate)
//     ZEM(t)  = y(t) + ẏ(t)·T_go    (zero-effort miss)
//
// `y` is the relative miss component perpendicular to the
// instantaneous line-of-sight.  When R → 0 (T_go → 0), the gain
// blows up — the implementation freezes the guidance command at
// `T_go ≤ T_go_min`.
//
// Maneuvering target extension
// ----------------------------
// If `use_apn=true` the controller adds the quadratic-target term:
//
//     ZEM(t)  =  y + ẏ·T_go + ½·a_T·T_go²
//
// Source of `a_T` (do NOT mis-document — Rule #14/#15): `a_T` is read
// directly from `TargetState.accel_ned`, resolved to the command instant by
// `target_state_at()`. OPN is STATELESS with respect to target acceleration —
// it does NOT instantiate or run a `TargetTracker`. In the closed-loop
// simulator `accel_ned` is the truth target acceleration; in flight it must be
// populated by the upstream target-state estimator (no in-tree flight-grade
// target-acceleration estimator exists yet — documented guidance gap, shared
// with AugmentedPnGuidance).
//
// Closes the `optimal-pn` catalog entry which would otherwise drop
// into vaporware (R3.4.1).
//
// @req SR-GUI-OPN-001, SR-GUI-OPN-002, SR-GUI-OPN-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Tunable parameters.
// ---------------------------------------------------------------------------
struct OptimalPnConfig {
    // Optimal navigation gain: 3 for constant-velocity target,
    // 5 for first-order acceleration target, 6 for second-order, etc.
    Scalar N_prime = 3.0;

    // Lateral acceleration limit (m/s²).
    Scalar accel_cmd_max = 100.0;

    // Hand-off radius for terminal phase.
    Scalar accept_radius_m = 5.0;

    // Maneuvering-target switch — adds the ½·a_T·T_go² ZEM term using
    // TargetState.accel_ned (no TargetTracker; see header note). Off = CV ZEM.
    bool use_apn = false;

    // Floor on T_go to prevent gain blow-up at intercept.
    Scalar t_go_min = 0.05;          // seconds

    // Floor on closing speed (m/s) below which T_go is undefined.
    Scalar v_c_min = 1.0;

    // Gravity compensation — when active, adds the shared specific-force term
    // (gravity_comp.hpp) that commands UPWARD to cancel the gravity drop
    // (J-R7.45 sign; the EOM applies gravity separately).
    bool gravity_compensation = false;
    Scalar gravity_magnitude = 9.80665;

    // Promote to terminal mode when flight_phase ≥ this value.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// OptimalPnGuidance — fixed-N' time-varying optimal PN.
// ---------------------------------------------------------------------------
class OptimalPnGuidance : public GuidanceLaw {
   public:
    explicit OptimalPnGuidance(OptimalPnConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        closure_.reset();
    }

    const char* name() const noexcept override { return "optimal-pn"; }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    const OptimalPnConfig& config() const noexcept { return cfg_; }

    // Diagnostics (read-only) — exposed for tests + telemetry.
    Scalar last_t_go()    const noexcept { return last_t_go_; }
    Vector3 last_zem()     const noexcept { return last_zem_; }
    Scalar last_v_c()     const noexcept { return last_v_c_; }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::OptimalPn;
        d.has_opn_diagnostics = true;
        d.opn_t_go = last_t_go_;
        d.opn_closing_speed = last_v_c_;
        d.opn_zem = last_zem_;
        return d;
    }

   private:
    OptimalPnConfig cfg_;
    Scalar last_t_go_ = 0;
    Vector3 last_zem_ = Vector3::Zero();
    Scalar last_v_c_  = 0;
    // CPA phase tracker (Zarchan Ch.2): coast past closest approach instead of
    // the beam-rider max-g pursuit when receding. See closure_phase.hpp.
    ClosurePhase closure_;
};

}  // namespace jihad::gnc
