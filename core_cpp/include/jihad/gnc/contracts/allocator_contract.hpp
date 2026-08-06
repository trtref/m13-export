// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: design_only

// jihad/gnc/contracts/allocator_contract.hpp
//
//
// Liskov contract for ActuatorAllocator implementations (Rule #30). Every class
// that derives from `jihad::gnc::ActuatorAllocator` (BallisticPassthroughAllocator,
// FinAllocator, TVCAllocator, RCSAllocator, BlendedAllocator,
// PhaseDrivenAllocator) MUST satisfy each invariant defined here.
//
// Enforced via TYPED_TEST in
// `core_cpp/tests/interfaces/test_actuator_allocator_contract.cpp`.

#pragma once

#include "jihad/gnc/contracts/_common.hpp"
#include "jihad/gnc/allocation.hpp"

#include <cmath>
#include <limits>

namespace jihad::gnc::contracts {

// ---------------------------------------------------------------------------
// Tolerances (Rule #25)
// ---------------------------------------------------------------------------
inline constexpr Scalar kFinDeflectionBoundRad = 1.0;     // ~57° — beyond any reasonable design
inline constexpr Scalar kTvcGimbalBoundRad     = 0.5;     // ~28.6° — beyond any TVC actuator
inline constexpr Scalar kRcsPulseBoundN        = 1.0e4;   // 10 kN per thruster max

// ---------------------------------------------------------------------------
// ActuatorAllocator Contract — 8 invariants
// ---------------------------------------------------------------------------
//
// I1. allocate() returns ActuatorCmd with all components finite.
// I2. fin_deflections within sanity bound: each component
//     |delta| ≤ kFinDeflectionBoundRad (allocator-specific tighter bounds
//     enforced by the implementation, not here).
// I3. tvc_gimbal within sanity bound: each component ≤ kTvcGimbalBoundRad.
// I4. If rcs_pulses non-empty, all components finite and bounded by kRcsPulseBoundN.
// I5. Zero ControlCmd → output near-zero (≤ kAllocatorZeroTol component-wise),
//     EXCEPT BallisticPassthroughAllocator which emits a fixed bias.
// I6. Adversarial NaN ControlCmd (Rule #12) → output still finite (allocator
//     either saturates or zeros out — NEVER propagates NaN).
// I7. name() returns non-null, non-empty cstring.
// I8. Determinism (Rule #20): same (ctrl, nav) → same ActuatorCmd bit-identical.
//
// ---------------------------------------------------------------------------

inline constexpr Scalar kAllocatorZeroTol = 1.0e-9;  // near-zero check

// I1 — all output components finite.
inline bool actuator_cmd_all_finite(const ActuatorCmd& a) noexcept {
    if (!all_finite_vec4(a.fin_deflections)) return false;
    if (!std::isfinite(a.tvc_gimbal(0)) || !std::isfinite(a.tvc_gimbal(1))) return false;
    for (Eigen::Index i = 0; i < a.rcs_pulses.size(); ++i) {
        if (!std::isfinite(a.rcs_pulses(i))) return false;
    }
    return true;
}

// I2 — fin deflections within sanity bound.
inline bool fins_within_sanity_bound(const ActuatorCmd& a) noexcept {
    for (int i = 0; i < 4; ++i) {
        if (std::abs(a.fin_deflections(i)) > kFinDeflectionBoundRad) return false;
    }
    return true;
}

// I3 — TVC within sanity bound.
inline bool tvc_within_sanity_bound(const ActuatorCmd& a) noexcept {
    return std::abs(a.tvc_gimbal(0)) <= kTvcGimbalBoundRad
        && std::abs(a.tvc_gimbal(1)) <= kTvcGimbalBoundRad;
}

// I4 — RCS bounded.
inline bool rcs_within_sanity_bound(const ActuatorCmd& a) noexcept {
    for (Eigen::Index i = 0; i < a.rcs_pulses.size(); ++i) {
        if (std::abs(a.rcs_pulses(i)) > kRcsPulseBoundN) return false;
    }
    return true;
}

// I7 — name() non-empty.
inline bool has_valid_name(ActuatorAllocator& alloc) noexcept {
    const char* n = alloc.name();
    return n != nullptr && n[0] != '\0';
}

inline ContractViolation check_allocator_invariants(const ActuatorCmd& a) {
    ContractViolation v;
    if (!actuator_cmd_all_finite(a))    v.fail("I1: ActuatorCmd contains non-finite component");
    if (!fins_within_sanity_bound(a))   v.fail("I2: fin_deflection > 1.0 rad sanity bound");
    if (!tvc_within_sanity_bound(a))    v.fail("I3: tvc_gimbal > 0.5 rad sanity bound");
    if (!rcs_within_sanity_bound(a))    v.fail("I4: rcs_pulse > 10 kN sanity bound");
    return v;
}

// Canonical ControlCmd — moderate pitch-up moment, no force, no RCS.
inline ControlCmd make_allocator_canonical_control_cmd() {
    ControlCmd c;
    c.moment_body = StoredVec3(0.0, 10.0, 0.0);  // 10 N·m pitch
    c.force_body = StoredVec3::Zero();
    c.saturated = false;
    return c;
}

// Canonical NavState for allocator tests.
inline NavState make_allocator_canonical_nav_state() {
    NavState s;
    s.t = 5.0;
    s.pos_ned = StoredVec3(0.0, 0.0, -2000.0);
    s.vel_ned = StoredVec3(300.0, 0.0, 0.0);
    s.quat = StoredVec4(1.0, 0.0, 0.0, 0.0);
    s.mass = 40.0;
    s.thrust = 0.0;
    s.flight_phase = 4;
    return s;
}

// Zero ControlCmd — for I5 check.
inline ControlCmd make_allocator_zero_control_cmd() {
    ControlCmd c;
    c.moment_body = StoredVec3::Zero();
    c.force_body = StoredVec3::Zero();
    c.saturated = false;
    return c;
}

// Adversarial input — NaN in moment.
inline ControlCmd make_allocator_adversarial_control_cmd() {
    ControlCmd c = make_allocator_canonical_control_cmd();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    c.moment_body = StoredVec3(nan, 10.0, 0.0);
    return c;
}

}  // namespace jihad::gnc::contracts
