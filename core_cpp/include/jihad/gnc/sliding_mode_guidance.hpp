// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/sliding_mode_guidance.hpp — Terminal Sliding-Mode Guidance
// (Yanushevsky "Modern Missile Guidance" 2nd ed. ch. 7;
//  Zhou-Mu-Han 2009 "Adaptive sliding-mode guidance").
//
// Why
// ---
// PN/OPN are *optimal* in a quadratic sense for non-maneuvering
// targets but degrade rapidly when the target accelerates beyond
// expectations.  Sliding-mode guidance is *robust* — bounded
// disturbances are rejected exactly once the system enters the
// sliding manifold.
//
// The law
// -------
// Define a sliding surface from LOS-rate (analogous to PN's λ̇):
//
//     s = ω_LOS  ∈ ℝ³
//
// Force `s → 0` with discontinuous control:
//
//     a_cmd = K · sign(s)            (ideal — chattering)
//     a_cmd = K · sat(s / Φ)         (boundary-layer — practical)
//
// where:
//
//   K  = robust-control gain (≥ supremum of disturbance).
//   Φ  = boundary-layer thickness (rad/s).  Smaller → faster but
//        more chatter.  Φ ≈ 0.05 typical.
//   sat(x) = clamp(x, -1, +1).
//
// The acceleration is applied perpendicular to the LOS in the
// `ω_LOS × R̂` direction (matches PN's lateral correction vector).
//
// Robustness theorem
// ------------------
// If `K > sup_{t} |target_accel_perpendicular| · (1 / R)`, then
// the system is reachable — `s → 0` in finite time, and stays there.
// (Yanushevsky Theorem 7.2.)
//
// @req SR-GUI-SMG-001, SR-GUI-SMG-002, SR-GUI-SMG-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct SlidingModeGuidanceConfig {
    // Robust-control gain K (m/s²).  Should exceed the supremum of
    // the lateral disturbance acceleration (e.g., target maneuver).
    Scalar K = 50.0;

    // Boundary-layer thickness Φ (rad/s) — switches sign(s) → sat(s/Φ)
    // to attenuate chattering.  Set to 0 for ideal sliding mode (not
    // recommended for actuators with finite bandwidth).
    Scalar Phi = 0.05;

    // Lateral acceleration limit (m/s²).  Applied after sliding-mode
    // calculation.
    Scalar accel_cmd_max = 100.0;

    // Hand-off radius.
    Scalar accept_radius_m = 5.0;

    // Floor on closing velocity (m/s) for time-to-go.
    Scalar v_c_min = 1.0;

    // Promote to terminal mode at this phase.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// SlidingModeGuidance — terminal-phase robust guidance using the
// LOS-rate sliding surface.
// ---------------------------------------------------------------------------
class SlidingModeGuidance : public GuidanceLaw {
   public:
    explicit SlidingModeGuidance(SlidingModeGuidanceConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_s_ = Vector3::Zero();
        last_boundary_output_ = Vector3::Zero();
        last_chatter_ = false;
        has_runtime_diagnostics_ = false;
    }

    const char* name() const noexcept override {
        return "sliding-mode-guidance";
    }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    const SlidingModeGuidanceConfig& config() const noexcept {
        return cfg_;
    }

    // Diagnostics.
    const Vector3& last_sliding_surface() const noexcept { return last_s_; }
    bool last_was_chattering() const noexcept { return last_chatter_; }
    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::SlidingMode;
        d.has_smc_guidance_diagnostics = has_runtime_diagnostics_;
        d.smc_sliding_surface = last_s_;
        d.smc_boundary_output = last_boundary_output_;
        d.smc_outside_boundary_layer = last_chatter_;
        return d;
    }

   private:
    SlidingModeGuidanceConfig cfg_;
    Vector3 last_s_ = Vector3::Zero();
    Vector3 last_boundary_output_ = Vector3::Zero();
    bool last_chatter_ = false;
    bool has_runtime_diagnostics_ = false;
};

}  // namespace jihad::gnc
