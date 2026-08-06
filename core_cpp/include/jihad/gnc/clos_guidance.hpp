// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/clos_guidance.hpp — Command Line of Sight / Beam Rider
// (Garnell "Guided Weapon Control Systems" 2nd ed., ch. 9).
//
// What it is
// ----------
// **Command Line of Sight (CLOS)** = the missile is steered to stay
// on the line connecting the launcher (or operator station) to the
// target.  The launcher tracks the target with a radar/optical
// system and commands the missile via uplink to remain on that line.
//
// Three variants
// --------------
// 1. **Manual CLOS** — operator stick → uplink → fin commands
//    (e.g., MCLOS like AT-3 Sagger).  Out of scope here.
//
// 2. **Semi-Auto CLOS (SACLOS)** — operator only tracks the target;
//    the system computes the missile-to-target-line geometry error
//    and corrects automatically.  Most modern beam-riders.
//
// 3. **Beam Rider** — the launcher emits a coded beam pointing at
//    the target; the missile detects beam-offset internally and
//    corrects to centre.  This implementation models variant 2/3
//    interchangeably (kinematics are equivalent).
//
// Geometry
// --------
// Given launcher at L, target at T, missile at M:
//
//   v_LOS = T − L            (line-of-sight direction)
//   v_LM  = M − L            (missile relative to launcher)
//   d_perp = v_LM − (v_LM · v̂_LOS) · v̂_LOS    (perpendicular offset)
//
// The CLOS guidance law is a PD on the perpendicular offset:
//
//   a_cmd = -K_p · d_perp − K_d · ḋ_perp
//
// `ḋ_perp` is computed from the missile velocity component
// perpendicular to the LOS:
//
//   v_perp = v_M − (v_M · v̂_LOS) · v̂_LOS
//
// CLOS works well at short-medium range (≤ 5 km, typical Garnell
// regime).  At longer ranges, kinematic lag becomes a problem (the
// missile lags behind the LOS rate) — at which point the user
// should switch to PN.
//
// @req SR-GUI-CLOS-001, SR-GUI-CLOS-002, SR-GUI-CLOS-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct ClosConfig {
    // PD gains for perpendicular offset error.
    Scalar Kp = 5.0;        // m/s² per metre of offset
    Scalar Kd = 2.5;        // m/s² per (m/s) of offset rate

    // Launcher position in NED-launch frame.  Defaults to origin
    // (which IS the launch point in NED-launch convention).  Provide
    // a non-zero value for relocated emitters (mobile launcher cases).
    Scalar launcher_north_m = 0.0;
    Scalar launcher_east_m  = 0.0;
    Scalar launcher_down_m  = 0.0;

    // Lateral acceleration limit (m/s²).
    Scalar accel_cmd_max = 100.0;

    // Hand-off radius.
    Scalar accept_radius_m = 5.0;

    // Floor on missile speed below which guidance is undefined.
    Scalar v_m_min = 1.0;

    // Promote to terminal mode at this phase.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// ClosGuidance — beam-rider PD on LOS-perpendicular offset.
// ---------------------------------------------------------------------------
class ClosGuidance : public GuidanceLaw {
   public:
    explicit ClosGuidance(ClosConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_d_perp_ = Vector3::Zero();
        last_v_perp_ = Vector3::Zero();
    }

    const char* name() const noexcept override { return "clos"; }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    const ClosConfig& config() const noexcept { return cfg_; }

    // Diagnostics.
    const Vector3& last_d_perp() const noexcept { return last_d_perp_; }
    const Vector3& last_v_perp() const noexcept { return last_v_perp_; }

   private:
    ClosConfig cfg_;
    Vector3 last_d_perp_ = Vector3::Zero();
    Vector3 last_v_perp_ = Vector3::Zero();
};

}  // namespace jihad::gnc
