// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/igc_guidance.hpp — Integrated Guidance & Control (IGC)
// (Shtessel "Sliding Mode Control and Observation" 2014, ch. 5;
//  Menon-Ohlmeyer 2001 "Integrated Design of Agile Missile Guidance
//  and Autopilot Systems").
//
// Why IGC
// -------
// Traditional separation: guidance commands `a_cmd` (lateral accel),
// autopilot inverts vehicle dynamics to produce δ_fin.  Inner-loop
// bandwidth must be ≥ 5× outer-loop, otherwise control surface
// dynamics destabilise the engagement.
//
// IGC merges the two layers into a single optimal-control problem:
//
//     min  [ x_kin' Q_kin x_kin  +  x_dyn' Q_dyn x_dyn  +  u' R u ]
//     s.t.  ẋ = A·x + B·u
//
// The state augments kinematic (LOS rate, miss distance) and
// dynamic (body rate, AoA) variables; the input is *directly* the
// control surface deflection.  The QP solution gives `δ_fin` in one
// step — no inner-loop autopilot.
//
// What this module computes
// -------------------------
// For v1 we provide the **analytic unconstrained quadratic**
// solution — equivalent to LQR on the augmented state.  This is
// sufficient to demonstrate the IGC composition and provides a
// state feedback law:
//
//     u = -K_igc · x_aug
//
// where x_aug = [LOS rate; miss-perp; body angular rate; AoA].
// `K_igc` is supplied by the caller (computed offline via DARE on
// the augmented system).  Constrained QP (with Q-α and δ_max
// constraints) is the next-version upgrade.
//
// Output
// ------
// The compute step returns:
//
//   * `accel_cmd_ned` — equivalent translational accel command
//                        (for sim composition with R3 actuator stack)
//   * `angular_accel_cmd_body` — body-frame angular acceleration
//                                  (for INDI compatibility)
//
// @req SR-GUI-IGC-001, SR-GUI-IGC-002, SR-GUI-IGC-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Core>

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct IgcConfig {
    // Augmented state feedback gain matrix.  Shape: (3 × 6).
    //
    // Row layout:    rows 0-2 = body angular acceleration command (3D).
    // Column layout: cols 0-1 = LOS-rate (yaw, pitch components),
    //                cols 2-3 = miss perpendicular (yaw-plane, pitch-plane),
    //                cols 4-5 = body angular rate (yaw, pitch).
    //
    // If the matrix is empty, we fall back to a simple PN-augmented
    // form `a_cmd = N·V_c·λ̇`; the body angular-acceleration channel is
    // derived from the velocity-rotation RATE required by that command via
    // the first-order rate-tracking law below (see `rate_loop_tau_s`).
    Eigen::MatrixXd K_igc;

    // PN navigation gain when fallback is active (no K_igc supplied).
    Scalar N = 4.0;

    // Lateral acceleration limit (m/s²).
    Scalar accel_cmd_max = 100.0;

    // Angular acceleration limit (rad/s²).
    Scalar angular_accel_max = 10.0;

    // Hand-off radius.
    Scalar accept_radius_m = 5.0;

    // Floor on closing velocity (m/s) for time-to-go.
    Scalar v_c_min = 1.0;

    // Rate-tracking time constant (s) used to convert a desired body angular
    // RATE ω_des (rad/s — the velocity-rotation rate the translational
    // command implies, ω = v × a / |v|²) into the body angular ACCELERATION
    // command (rad/s²) the INDI/NDI inner loop consumes:
    //   ω̇_cmd = (ω_des − ω_body) / rate_loop_tau_s.
    // Without this conversion the two channels differ by one time derivative
    // (a rad/s quantity on a rad/s² wire — the pre-fix unit bug). 0.2 s ≈ a
    // 5 rad/s rate loop, the conventional inner-loop bandwidth for a
    // fin-stabilised tactical airframe.
    Scalar rate_loop_tau_s = 0.2;

    // Promote to terminal mode.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// IgcGuidance — single-step augmented LQR-equivalent guidance.
// ---------------------------------------------------------------------------
class IgcGuidance : public GuidanceLaw {
   public:
    explicit IgcGuidance(IgcConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_x_aug_.setZero();
        last_predicted_miss_ = Vector3::Zero();
        has_runtime_diagnostics_ = false;
        closure_.reset();
    }

    const char* name() const noexcept override { return "igc"; }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed |
                    GuidanceOutputDomain::AngularAccelerationBody,
                GuidanceInputNavigation | GuidanceInputTarget,
                // The two fields are equivalent realizations for different
                // inner-loop families, not simultaneous requirements. The
                // controller selects exactly one before execution.
                GuidanceOutputComposition::Alternatives,
                GuidanceOutputDomain::AccelerationNed};
    }

    const IgcConfig& config() const noexcept { return cfg_; }

    // Diagnostics.
    const Eigen::VectorXd& last_x_aug() const noexcept { return last_x_aug_; }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::Igc;
        d.has_igc_diagnostics = has_runtime_diagnostics_;
        d.igc_predicted_miss_ned = last_predicted_miss_;
        for (std::size_t i = 0; i < d.igc_augmented_state.size(); ++i) {
            d.igc_augmented_state[i] = last_x_aug_(static_cast<Eigen::Index>(i));
        }
        return d;
    }

   private:
    IgcConfig cfg_;
    Eigen::VectorXd last_x_aug_ = Eigen::VectorXd::Zero(6);
    Vector3 last_predicted_miss_ = Vector3::Zero();
    bool has_runtime_diagnostics_ = false;
    // CPA phase tracker (Zarchan Ch.2): coast past closest approach instead of
    // the beam-rider max-g pursuit when receding. See closure_phase.hpp.
    ClosurePhase closure_;
};

}  // namespace jihad::gnc
