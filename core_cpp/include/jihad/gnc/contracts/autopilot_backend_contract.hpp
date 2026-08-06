// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-001, SR-PER-005, SR-CTL-LQR
// CATEGORY: design_only

// jihad/gnc/contracts/autopilot_backend_contract.hpp
//
//
// Liskov contract for AutopilotBackend implementations (Rule #30). Every class
// that derives from `jihad::gnc::AutopilotBackend` (PassthroughAutopilot,
// PIDCascadeAutopilot, PhaseDrivenAutopilot, LqrController,
// NonlinearMpcController, LinearMpcController, HInfController,
// SlidingModeController, IndiAutopilot, ThreeLoopAutopilot) MUST satisfy
// each invariant defined here.
//
// Enforced via TYPED_TEST in
// `core_cpp/tests/interfaces/test_autopilot_backend_contract.cpp`.

#pragma once

#include "jihad/gnc/contracts/_common.hpp"
#include "jihad/gnc/control.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc::contracts {

// ---------------------------------------------------------------------------
// Tolerances (Rule #25 — named constants with citation)
// ---------------------------------------------------------------------------
// Realistic upper bound for body moments — even worst-case 1000 N·m on
// a tactical missile is sane; anything > 1e6 N·m suggests numerical poison.
inline constexpr Scalar kMomentBoundNm  = 1.0e6;
inline constexpr Scalar kForceBoundN    = 1.0e6;

// Standby mode (flight_phase==0) is expected to emit near-zero control —
// integrator may carry small residual, so kStandbyZeroTol allows ~1 N·m.
inline constexpr Scalar kStandbyZeroTol = 1.0;  // N·m

// ---------------------------------------------------------------------------
// AutopilotBackend Contract — 12 invariants
// ---------------------------------------------------------------------------
//
// I1. compute() returns ControlCmd with all components finite.
// I2. |moment_body| ≤ kMomentBoundNm (sanity bound).
// I3. |force_body| ≤ kForceBoundN.
// I4. saturated flag is a valid bool (no UB read).
// I5. If has_rcs_request, rcs_request components all finite.
// I6. compute() does NOT throw (Rule #13 — fail-loud via return, not exception).
// I7. After reset(), internal integrator/state cleared (next compute() with
//     identical input matches the first call's output).
// I8. flight_phase=0 (Standby) → |moment_body| ≤ kStandbyZeroTol AND |force_body| ≤ kStandbyZeroTol
//     (passthrough/zero output expected on the pad).
// I9. Determinism: same (nav, cmd, phase) → same ControlCmd bit-identical
//     (Rule #20).
// I10. Adversarial NaN input (Rule #12) → output finite OR saturated=true.
// I11. Monotonicity: small change in nav (e.g. +1e-6 in pitch error) →
//      bounded change in moment_body (no discontinuity).
// I12. name() returns non-null, non-empty cstring.
//
// ---------------------------------------------------------------------------

// I1 — all output components finite.
inline bool control_cmd_all_finite(const ControlCmd& c) noexcept {
    if (!all_finite_vec3(c.moment_body)) return false;
    if (!all_finite_vec3(c.force_body))  return false;
    if (c.has_rcs_request) {
        for (Eigen::Index i = 0; i < c.rcs_request.size(); ++i) {
            if (!std::isfinite(c.rcs_request(i))) return false;
        }
    }
    return true;
}

// I2 + I3 — magnitudes within sanity bounds.
inline bool control_cmd_within_bounds(const ControlCmd& c) noexcept {
    return c.moment_body.norm() <= kMomentBoundNm
        && c.force_body.norm()  <= kForceBoundN;
}

// I8 — Standby phase emits near-zero output.
inline bool standby_output_near_zero(const ControlCmd& c) noexcept {
    return c.moment_body.norm() <= kStandbyZeroTol
        && c.force_body.norm()  <= kStandbyZeroTol;
}

// I12 — name() non-empty.
inline bool has_valid_name(AutopilotBackend& backend) noexcept {
    const char* n = backend.name();
    return n != nullptr && n[0] != '\0';
}

inline ContractViolation check_autopilot_invariants(const ControlCmd& c) {
    ContractViolation v;
    if (!control_cmd_all_finite(c))   v.fail("I1: ControlCmd contains non-finite component");
    if (!control_cmd_within_bounds(c)) v.fail("I2/I3: moment_body or force_body exceeds sanity bound");
    return v;
}

// Canonical NavState for AutopilotBackend tests.
inline NavState make_autopilot_canonical_nav_state() {
    NavState s;
    s.t = 1.0;
    s.pos_ned = StoredVec3(0.0, 0.0, -1000.0);
    s.vel_ned = StoredVec3(200.0, 0.0, -50.0);
    s.quat = StoredVec4(1.0, 0.0, 0.0, 0.0);
    s.omega_body = StoredVec3(0.0, 0.0, 0.0);
    s.mass = 50.0;
    s.thrust = 1000.0;
    s.flight_phase = 1;  // Boost
    return s;
}

// Canonical GuidanceCmd asking for a small pitch-up moment.
inline GuidanceCmd make_autopilot_canonical_guidance_cmd() {
    GuidanceCmd g;
    g.mode = MissionMode::Boost;
    g.accel_cmd_ned = StoredVec3(0.0, 0.0, -10.0);  // 1g climb
    g.has_accel_cmd = true;
    return g;
}

// Standby state — used to verify I8.
inline NavState make_autopilot_standby_nav_state() {
    NavState s = make_autopilot_canonical_nav_state();
    s.flight_phase = 0;  // Standby
    s.vel_ned = StoredVec3::Zero();
    s.thrust = 0.0;
    return s;
}

inline GuidanceCmd make_autopilot_standby_guidance_cmd() {
    GuidanceCmd g;
    g.mode = MissionMode::Standby;
    return g;
}

// Adversarial input — Rule #12 fixture.
inline NavState make_autopilot_adversarial_nav_state() {
    NavState s = make_autopilot_canonical_nav_state();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    s.pos_ned = StoredVec3(nan, 0.0, -1000.0);
    return s;
}

}  // namespace jihad::gnc::contracts
