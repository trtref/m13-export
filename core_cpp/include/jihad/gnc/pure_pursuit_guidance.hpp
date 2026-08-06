// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/pure_pursuit_guidance.hpp — Pure Pursuit + Lead Collision
// (Yanushevsky "Modern Missile Guidance", 2nd ed., ch. 3).
//
// Pure Pursuit
// ------------
// The simplest pursuit law: rotate the missile velocity vector to
// align with the target line-of-sight (LOS).  Closes on stationary
// or slow targets but exhibits poor performance on maneuvering
// targets (curved trajectory, high g-load late in flight).
//
//   v̂_cmd = R̂  (where R̂ is the unit LOS vector to target)
//   a_cmd = K · (v̂_cmd · ‖v_m‖ − v_m)
//
// `K` (rad/s) governs how aggressively the velocity is reoriented;
// effective heading-rate gain.
//
// Lead Collision
// --------------
// Predicts the intercept point assuming a constant-velocity target
// over the time-of-flight `T_go = R / V_c`, then applies pursuit to
// the predicted intercept:
//
//   r_int = r_t + v_t · T_go
//   T_go  = ‖r_int − r_m‖ / ‖v_m‖     (iterated 2-3 times)
//
// Lead Collision is exact for non-maneuvering targets — produces a
// straight-line intercept trajectory.  For maneuvering targets it
// falls back to PN-quality performance (single-step lead).
//
// @req SR-GUI-PP-001, SR-GUI-PP-002, SR-GUI-PP-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct PurePursuitConfig {
    // Heading-rate gain (rad/s).  Larger → faster turn but more
    // command magnitude.
    Scalar K = 2.0;

    // Lateral acceleration limit (m/s²).
    Scalar accel_cmd_max = 100.0;

    // Hand-off radius for terminal phase.
    Scalar accept_radius_m = 5.0;

    // If true, predict intercept point (LeadCollision); otherwise
    // pursue the *current* target position.
    bool lead_collision = false;

    // Number of T_go fixed-point iterations.  Lead-Collision converges
    // in 2-3 sweeps for typical missile speeds.
    int lead_iterations = 3;

    // Floor on missile speed below which pursuit is undefined
    // (e.g., on the launch rail).
    Scalar v_m_min = 1.0;

    // Promote to terminal mode when `flight_phase ≥` this value.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// PurePursuitGuidance — implements both pure-pursuit and lead-collision
// modes.  Toggle via `cfg.lead_collision`.
// ---------------------------------------------------------------------------
class PurePursuitGuidance : public GuidanceLaw {
   public:
    explicit PurePursuitGuidance(PurePursuitConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_t_go_ = 0;
        last_intercept_ned_ = Vector3::Zero();
    }

    const char* name() const noexcept override {
        return cfg_.lead_collision ? "lead-collision" : "pure-pursuit";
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

    const PurePursuitConfig& config() const noexcept { return cfg_; }

    // Diagnostics.
    Scalar last_t_go() const noexcept { return last_t_go_; }
    Vector3 last_intercept_ned() const noexcept { return last_intercept_ned_; }

   private:
    PurePursuitConfig cfg_;
    Scalar last_t_go_ = 0;
    Vector3 last_intercept_ned_ = Vector3::Zero();
};

}  // namespace jihad::gnc
