// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-001, SR-PER-005
// CATEGORY: design_only

// jihad/gnc/contracts/guidance_law_contract.hpp
//
//
// Liskov contract for GuidanceLaw implementations (Rule #30). Every class
// that derives from `jihad::gnc::GuidanceLaw` (14 derived classes:
// PassthroughGuidance, BallisticGuidance, PitchProgramGuidance,
// Waypoint3DGuidance, ProportionalNavigationGuidance, AugmentedPnGuidance,
// PhaseDrivenGuidance, IgcGuidance, ClosGuidance, ImpactAngleGuidance,
// SlidingModeGuidance, BangBangGuidance, PurePursuitGuidance,
// OptimalPnGuidance) MUST satisfy each invariant defined here.
//
// Enforced via TYPED_TEST in
// `core_cpp/tests/interfaces/test_guidance_law_contract.cpp`.

#pragma once

#include "jihad/gnc/contracts/_common.hpp"
#include "jihad/gnc/guidance.hpp"

#include <cmath>
#include <limits>
#include <optional>

namespace jihad::gnc::contracts {

// ---------------------------------------------------------------------------
// Tolerances (Rule #25)
// ---------------------------------------------------------------------------
inline constexpr Scalar kAccelCmdBoundMps2     = 1000.0;   // 100g worst-case
inline constexpr Scalar kOmegaCmdBoundRadps    = 50.0;     // ~2865 deg/s (extreme)
inline constexpr Scalar kThrustCmdBoundN       = 1.0e6;    // 1 MN worst-case
inline constexpr Scalar kQuatNormTolMinGuid    = 0.99;
inline constexpr Scalar kQuatNormTolMaxGuid    = 1.01;

// ---------------------------------------------------------------------------
// GuidanceLaw Contract — 10 invariants
// ---------------------------------------------------------------------------
//
// I1. compute() returns GuidanceCmd with all "has_X = true" components finite.
// I2. If has_accel_cmd, |accel_cmd_ned| ≤ kAccelCmdBoundMps2.
// I3. If has_quat_cmd, quaternion normalized within [0.99, 1.01].
// I4. If has_omega_cmd, |omega_cmd| ≤ kOmegaCmdBoundRadps.
// I5. If has_thrust_cmd, 0 ≤ thrust_cmd ≤ kThrustCmdBoundN.
// I6. mode is one of the 7 valid MissionMode enum values.
// I7. compute() does NOT throw (Rule #13).
// I8. After reset(), internal phase/state cleared.
// I9. No target + needed (e.g. PN without target) → returns Standby OR Coast
//     (no NaN, no garbage commands).
// I10. Adversarial input (Rule #12): NaN in NavState OR missing target → output
//      still satisfies I1-I6.
// I11. name() returns non-null, non-empty cstring.
// I12. Determinism (Rule #20): same (nav, target, phase) → same GuidanceCmd.
//
// ---------------------------------------------------------------------------

// I1 + I2 + I3 + I4 + I5 — combined finite + bound check on all populated fields.
inline bool guidance_cmd_all_valid(const GuidanceCmd& g) noexcept {
    if (g.has_accel_cmd) {
        if (!all_finite_vec3(g.accel_cmd_ned)) return false;
        if (g.accel_cmd_ned.norm() > kAccelCmdBoundMps2) return false;
    }
    if (g.has_quat_cmd) {
        if (!all_finite_vec4(g.quat_cmd)) return false;
        const Scalar n = g.quat_cmd.norm();
        if (n < kQuatNormTolMinGuid || n > kQuatNormTolMaxGuid) return false;
    }
    if (g.has_omega_cmd) {
        if (!all_finite_vec3(g.omega_cmd)) return false;
        if (g.omega_cmd.norm() > kOmegaCmdBoundRadps) return false;
    }
    if (g.has_thrust_cmd) {
        if (!std::isfinite(g.thrust_cmd)) return false;
        if (g.thrust_cmd < 0.0 || g.thrust_cmd > kThrustCmdBoundN) return false;
    }
    if (g.has_los_los_rate) {
        if (!all_finite_vec3(g.los_los_rate)) return false;
    }
    if (g.has_time_to_go) {
        if (!std::isfinite(g.time_to_go)) return false;
    }
    if (g.has_angular_accel_cmd) {
        if (!all_finite_vec3(g.angular_accel_cmd_body)) return false;
    }
    return true;
}

// I6 — mode is valid enum value.
inline bool mode_is_valid(const GuidanceCmd& g) noexcept {
    switch (g.mode) {
        case MissionMode::Standby:
        case MissionMode::Boost:
        case MissionMode::Midcourse:
        case MissionMode::Terminal:
        case MissionMode::Intercept:
        case MissionMode::Coast:
        case MissionMode::Recovery:
            return true;
        default:
            return false;
    }
}

// I11 — name() non-empty.
inline bool has_valid_name(GuidanceLaw& law) noexcept {
    const char* n = law.name();
    return n != nullptr && n[0] != '\0';
}

inline ContractViolation check_guidance_invariants(const GuidanceCmd& g) {
    ContractViolation v;
    if (!mode_is_valid(g))         v.fail("I6: MissionMode is not a valid enum value");
    if (!guidance_cmd_all_valid(g)) v.fail("I1-I5: GuidanceCmd has invalid/out-of-bound field");
    return v;
}

// Canonical NavState for guidance tests (post-boost, heading to target).
inline NavState make_guidance_canonical_nav_state() {
    NavState s;
    s.t = 5.0;
    s.pos_ned = StoredVec3(1000.0, 0.0, -2000.0);  // 1 km downrange, 2 km up
    s.vel_ned = StoredVec3(300.0, 0.0, 50.0);
    s.quat = StoredVec4(1.0, 0.0, 0.0, 0.0);
    s.omega_body = StoredVec3(0.0, 0.0, 0.0);
    s.accel_body = StoredVec3::Zero();
    s.has_accel_body = true;
    s.air_data.altitude_msl_m = 2000.0;
    s.air_data.density_kg_m3 = 1.0;
    s.air_data.speed_of_sound_mps = 330.0;
    s.air_data.q_dynamic_pa = 0.5 * 300.0 * 300.0;
    s.air_data.mach = 300.0 / 330.0;
    s.air_data.source = AirDataSource::ProfileDensityGroundSpeed;
    s.air_data.valid = true;
    s.mass = 40.0;
    s.thrust = 0.0;  // coast
    s.flight_phase = 4;  // Midcourse
    return s;
}

// Canonical target — stationary 10 km downrange, 1 km altitude.
inline TargetState make_guidance_canonical_target() {
    TargetState t;
    t.pos_ned_launch = StoredVec3(10000.0, 0.0, -1000.0);
    t.has_pos_ned_launch = true;
    t.vel_ned = StoredVec3::Zero();
    t.moving = false;
    return t;
}

// Moving target — used for PN/AugmentedPN tests.
inline TargetState make_guidance_moving_target() {
    TargetState t = make_guidance_canonical_target();
    t.vel_ned = StoredVec3(20.0, 0.0, 0.0);  // 20 m/s cross
    t.moving = true;
    return t;
}

// Adversarial input — NaN in nav.
inline NavState make_guidance_adversarial_nav_state() {
    NavState s = make_guidance_canonical_nav_state();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    s.pos_ned = StoredVec3(nan, 0.0, -2000.0);
    return s;
}

}  // namespace jihad::gnc::contracts
