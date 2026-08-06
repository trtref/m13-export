// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/impact_angle_guidance.hpp — Impact-Angle-Control Guidance
// (Kim & Grider 1973; Ryoo-Cho-Tahk 2005 "Optimal Guidance with Impact
// Angle Constraint").
//
// Why
// ---
// Bunker-busters and shaped-charge warheads require a *specific*
// terminal flight-path angle for maximum effect.  PN/OPN minimise
// miss distance but accept whatever impact angle results from the
// engagement geometry — typically too shallow.
//
// IAC adds an angle constraint to the optimal control problem:
//
//     min ∫ a²(t) dt    s.t.  miss = 0  and  γ_f = γ_desired
//
// Solution (Ryoo et al., closed-form):
//
//     a_cmd = N₁ · V_c · λ̇  +  N₂ · V_c · (γ − γ_d) / T_go
//
// where:
//
//   N₁ = 6     (PN-like base gain)
//   N₂ = 4     (impact-angle correction gain)
//   λ̇   = LOS rate
//   γ   = current flight-path angle
//   γ_d = desired terminal flight-path angle
//   T_go = R / V_c  (time-to-go)
//
// As T_go → 0 the second term blows up — the controller forces the
// impact angle to converge.  Classic two-point boundary value
// problem solved analytically.
//
// In 3D, the impact-angle constraint applies to the *vertical*
// component (pitch) only — yaw uses standard PN.  This implementation
// follows Ryoo's "vertical-plane decoupled" form which works for
// fin-stabilised tactical missiles.
//
// @req SR-GUI-IAC-001, SR-GUI-IAC-002, SR-GUI-IAC-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct ImpactAngleConfig {
    // PN navigation gain (N₁).  Default 6 follows Ryoo's optimal value.
    Scalar N1 = 6.0;

    // Impact-angle correction gain (N₂).  Default 4 — pairs with N₁=6
    // for the closed-form 5th-degree-polynomial trajectory.
    Scalar N2 = 4.0;

    // Desired terminal flight-path angle in the vertical plane (rad).
    // Convention: positive = climbing, negative = diving.
    // Typical bunker-buster: -60° to -85° (steep dive).
    Scalar gamma_desired_rad = -1.4;        // ≈ -80°

    // Floor on T_go to prevent gain blow-up at intercept.
    Scalar t_go_min = 0.05;

    // Closing-velocity floor for time-to-go (m/s).
    Scalar v_c_min = 1.0;

    // Lateral acceleration limit (m/s²).
    Scalar accel_cmd_max = 100.0;

    // Hand-off radius.
    Scalar accept_radius_m = 5.0;

    // Promote to terminal at this phase.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// ImpactAngleGuidance — biased PN with terminal flight-path angle
// constraint.
// ---------------------------------------------------------------------------
class ImpactAngleGuidance : public GuidanceLaw {
   public:
    explicit ImpactAngleGuidance(ImpactAngleConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_t_go_ = 0;
        last_gamma_error_ = 0;
        last_gamma_ = 0;
        last_a_pn_ = Vector3::Zero();
        last_a_iac_ = Vector3::Zero();
        has_runtime_diagnostics_ = false;
        closure_.reset();
    }

    const char* name() const noexcept override { return "impact-angle"; }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    const ImpactAngleConfig& config() const noexcept { return cfg_; }

    // Diagnostics.
    Scalar last_t_go() const noexcept { return last_t_go_; }
    Scalar last_gamma_error() const noexcept { return last_gamma_error_; }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::ImpactAngle;
        d.has_impact_angle_diagnostics = has_runtime_diagnostics_;
        d.impact_gamma_rad = last_gamma_;
        d.impact_gamma_desired_rad = cfg_.gamma_desired_rad;
        d.impact_gamma_error_rad = last_gamma_error_;
        d.impact_pn_accel_ned = last_a_pn_;
        d.impact_correction_accel_ned = last_a_iac_;
        return d;
    }

   private:
    ImpactAngleConfig cfg_;
    Scalar last_t_go_ = 0;
    Scalar last_gamma_error_ = 0;
    Scalar last_gamma_ = 0;
    Vector3 last_a_pn_ = Vector3::Zero();
    Vector3 last_a_iac_ = Vector3::Zero();
    bool has_runtime_diagnostics_ = false;
    // CPA phase tracker (Zarchan Ch.2): coast past closest approach instead of
    // the beam-rider max-g pursuit when receding. See closure_phase.hpp.
    ClosurePhase closure_;
};

}  // namespace jihad::gnc
