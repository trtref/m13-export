// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003, SR-PER-005, SR-FDI-002
// CATEGORY: design_only

// jihad/gnc/contracts/navigation_backend_contract.hpp
//
//
// Liskov contract for NavigationBackend implementations (Rule #30 — Interface
// Contract Testing). Every class that derives from `jihad::gnc::NavigationBackend`
// (TruthNavigation, NoisyTruthNavigation, EKF15Navigation, UKF15Navigation,
// CKF15Navigation, EKF22Navigation) MUST satisfy each invariant defined here.
//
// The contract is enforced via TYPED_TEST in
// `core_cpp/tests/interfaces/test_navigation_backend_contract.cpp`.
//
// References:
//   - JSF-AV §5 AV Rule 219 — derived inherits base class tests
//   - AGENTS.md Rule #30 — Interface Contract Testing (Liskov Discipline)
//   - AGENTS.md Rule #12 — Adversarial Input Hardening (invariant #8 below)

#pragma once

#include "jihad/gnc/contracts/_common.hpp"
#include "jihad/gnc/navigation.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc::contracts {

// ---------------------------------------------------------------------------
// Tolerances (named constants — Rule #25)
// ---------------------------------------------------------------------------
inline constexpr Scalar kQuatNormToleranceMin = 0.99;        // |q| ≥ 0.99
inline constexpr Scalar kQuatNormToleranceMax = 1.01;        // |q| ≤ 1.01
inline constexpr Scalar kPositionBoundMeters  = 1.0e7;       // |pos_ned| < 10,000 km
inline constexpr Scalar kVelocityBoundMps     = 30000.0;     // |vel_ned| < 30 km/s
inline constexpr Scalar kDeterminismEps       = 1.0e-12;     // bit-identical for noiseless backends

// ---------------------------------------------------------------------------
// NavigationBackend Contract — 10 invariants
// ---------------------------------------------------------------------------
//
// I1. update() returns NavState with t equal to input t.
// I2. quaternion is normalized: kQuatNormToleranceMin ≤ |q| ≤ kQuatNormToleranceMax.
// I3. position bounded: |pos_ned| < kPositionBoundMeters (Earth-fit).
// I4. velocity bounded: |vel_ned| < kVelocityBoundMps (orbital-fit).
// I5. mass non-negative.
// I6. ALL scalar/vector components are finite (no NaN, no Inf).
// I7. After reset(), the next update() with identical input matches the first.
// I8. Adversarial input recovery: after `update(adv_snap)` + `reset()` +
//     `update(good_snap)`, the final NavState is finite (Rule #12).
//     NOTE: Kalman filters do not self-heal from NaN-poisoned covariance
//     mid-flight by design; the FDIR layer must call reset() when innovation
//     gates reject too many measurements. Self-healing without reset() is
//     tracked as a Rule #12 enhancement in MOCK_DEBT::kalman_self_heal_pending.
// I9. name() returns non-null, non-empty cstring.
// I10. Determinism: noiseless backends produce bit-identical output for same input
//      (NoisyTruth excluded — has caller-owned RNG, see Rule #20).
//
// ---------------------------------------------------------------------------

// I2 — quaternion normalized.
inline bool quaternion_is_normalized(const NavState& s) noexcept {
    const Scalar n = std::sqrt(s.quat(0)*s.quat(0) + s.quat(1)*s.quat(1)
                             + s.quat(2)*s.quat(2) + s.quat(3)*s.quat(3));
    return n >= kQuatNormToleranceMin && n <= kQuatNormToleranceMax;
}

// I3 — position bounded.
inline bool position_within_earth_bound(const NavState& s) noexcept {
    return s.pos_ned.norm() < kPositionBoundMeters;
}

// I4 — velocity bounded.
inline bool velocity_within_orbital_bound(const NavState& s) noexcept {
    return s.vel_ned.norm() < kVelocityBoundMps;
}

// I5 — mass non-negative.
inline bool mass_non_negative(const NavState& s) noexcept {
    return s.mass >= 0.0;
}

// I6 — all components finite.
inline bool nav_state_all_finite(const NavState& s) noexcept {
    return std::isfinite(s.t)
        && all_finite_vec3(s.pos_ned)
        && all_finite_vec3(s.vel_ned)
        && all_finite_vec4(s.quat)
        && all_finite_vec3(s.omega_body)
        && all_finite_vec3(s.accel_body)
        && std::isfinite(s.mass)
        && std::isfinite(s.thrust)
        && std::isfinite(s.lat) && std::isfinite(s.lon) && std::isfinite(s.alt);
}

// I9 — name() non-empty.
inline bool has_valid_name(NavigationBackend& backend) noexcept {
    const char* n = backend.name();
    return n != nullptr && n[0] != '\0';
}

// Combined contract check — call from TYPED_TEST to verify all invariants in one shot.
inline ContractViolation check_nav_invariants(const NavState& s) {
    ContractViolation v;
    if (!nav_state_all_finite(s))           v.fail("I6: NavState contains non-finite component");
    if (!quaternion_is_normalized(s))       v.fail("I2: quaternion not normalized (|q| out of [0.99, 1.01])");
    if (!position_within_earth_bound(s))    v.fail("I3: |pos_ned| >= 1e7 m");
    if (!velocity_within_orbital_bound(s))  v.fail("I4: |vel_ned| >= 30 km/s");
    if (!mass_non_negative(s))              v.fail("I5: mass < 0");
    return v;
}

// Build a representative SimSnapshot for tests (canonical inputs).
inline SimSnapshot make_canonical_sim_snapshot() {
    SimSnapshot s;
    s.position = StoredVec3(0.0, 0.0, -1000.0);   // 1 km AGL
    s.velocity = StoredVec3(200.0, 0.0, -50.0);   // climbing
    s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0); // identity attitude
    s.angular_velocity = StoredVec3(0.0, 0.0, 0.0);
    s.mass = 50.0;
    s.thrust = 1000.0;
    return s;
}

// Build adversarial SimSnapshot (Rule #12 fixture).
inline SimSnapshot make_adversarial_sim_snapshot() {
    SimSnapshot s = make_canonical_sim_snapshot();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    s.position = StoredVec3(nan, 0.0, -1000.0);   // NaN injection
    return s;
}

}  // namespace jihad::gnc::contracts
