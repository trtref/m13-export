// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/seeker_gimbal.hpp — shared gimbal mechanical-envelope gate.
//
//
// PURPOSE: a single source of truth (Rule #23) for the gimbal-stabilised
// seeker's acquisition gate. A strap-down seeker is limited by its optical
// field-of-view cone; a GIMBALLED seeker mechanically points its boresight AT
// the line-of-sight, so the binding limit becomes the gimbal's TRAVEL envelope
// (az/el mechanical stops), not the optical FOV. The gimbal can track a target
// anywhere inside that (usually much wider) az/el box.
//
// Both the post-run tactical analyser (jihad::gnc::SeekerModel::measure) and the
// LIVE in-the-loop seeker (jihad::sim::sensor_models::SeekerLosModel, the
// ClosedLoopRunner tick) consume this so a gimballed seeker's authored travel
// limits govern the report AND the simulated intercept with IDENTICAL geometry
// (no copy-paste drift — Rule #15 / Rule #23).
//
// The az/el decomposition reuses the canonical `los_unit_to_az_el` (Rule #23 —
// gimbal_control.hpp, an inline pure helper; NOT the throwing
// step_gimbal_control). The full stateful per-tick gimbal slew dynamics
// (GimbalControlLoop) remain the post-run telemetry path; the in-loop gate is
// the same "is the LOS inside the travel envelope?" test SeekerModel uses.
//
// IEEE 754 audit (Rule #12): a non-finite az/el (from a degenerate body-frame
//   LOS) REJECTS — never spuriously acquires.
// Rule #20 determinism: pure function, no state, no RNG, no wall clock.
// Rule #21 portability: atan2 / sqrt (via los_unit_to_az_el) only.
// Rule #25 self-documenting: unit-suffixed angle limits.
//
// @req SR-SEE-GIMBAL-001 the gimballed seeker shall gate acquisition on the
//                 body-frame LOS lying inside the gimbal az/el travel envelope.
// @req SR-SIM-SEEKER-LOS-007 the LIVE gimballed seeker shall reuse the SAME
//                 envelope gate as the post-run analyser.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gimbal_control.hpp"  // los_unit_to_az_el (inline, pure)

#include <cmath>

namespace jihad::gnc {

// Gimbal mechanical-envelope gate. True when the body-frame LOS unit vector's
// (az, el) lie within the gimbal travel limits [±az_limit, ±el_limit]. The
// gimbal points the boresight at the LOS, so being inside the envelope means
// the seeker can mechanically acquire (the optical FOV cone is superseded).
// NaN-safe (Rule #12): a non-finite az/el rejects (mirrors SeekerModel, whose
// los is a validated unit vector so finite in the nominal path).
inline bool gimbal_within_envelope(Scalar los_body_x, Scalar los_body_y,
                                   Scalar los_body_z, Scalar az_limit_rad,
                                   Scalar el_limit_rad) noexcept {
    const AzEl ae = los_unit_to_az_el(los_body_x, los_body_y, los_body_z);
    if (!std::isfinite(ae.az_rad) || !std::isfinite(ae.el_rad)) {
        return false;
    }
    return std::fabs(ae.az_rad) <= az_limit_rad &&
           std::fabs(ae.el_rad) <= el_limit_rad;
}

}  // namespace jihad::gnc
