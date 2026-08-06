// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/gnc/gravity_comp.hpp — Shared gravity-compensation term for guidance laws.
//
// @req SR-PER-001, SR-GUI-OPN-002
//
// Single source of truth (Rule #23) for the gravity-compensation term that a
// guidance law adds to its acceleration command. Extracted after the J-R7.45
// sign fix landed in ProportionalNavigationGuidance but NOT in OptimalPnGuidance:
// the block was copy-pasted, so the fix drifted and OptimalPn kept the pre-fix
// `+g_perp` sign — commanding the missile DOWNWARD and doubling the gravity drop
// (Rule #15 root cause). With the sign living in ONE place it cannot drift again.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::gnc {

// Returns the line-of-sight-perpendicular SPECIFIC-FORCE term that a guidance
// law must ADD to its acceleration command to cancel gravity.
//
// Why the term is the NEGATED LOS-perp gravity vector (not +g_perp):
//   The autopilot regulates SPECIFIC FORCE — `accel_body = forces_body / mass`
//   EXCLUDES gravity, which the equations of motion apply separately
//   (equations_of_motion.cpp: `total_forces_ned = forces_ned + gravity_ned`).
//   Gravity pulls DOWN (+Z in NED), so to hold against it the missile must
//   command an UPWARD (−Z) specific force. Adding `+g_perp` instead commands
//   the missile DOWNWARD and doubles the drop (the pre-J-R7.45 bug).
//
// Only the LOS-perpendicular component is returned: the LOS-aligned part is
// range error, not crossrange miss, and is handled by the closing dynamics.
//
// `los_unit` must be the unit line-of-sight vector (R̂). `gravity_magnitude`
// is the local gravity magnitude in m/s²; the returned vector is m/s².
inline Vector3 gravity_compensation_accel(Scalar gravity_magnitude,
                                          const Vector3& los_unit) {
    const Vector3 g_ned(Scalar{0}, Scalar{0}, gravity_magnitude);  // +Z = down
    const Vector3 g_perp = g_ned - g_ned.dot(los_unit) * los_unit;
    return -g_perp;  // command UPWARD specific force (J-R7.45 sign)
}

}  // namespace jihad::gnc
