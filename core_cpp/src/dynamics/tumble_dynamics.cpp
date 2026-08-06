// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-TUMBLE-001
// CATEGORY: flight_essential
//
// jihad/src/dynamics/tumble_dynamics.cpp — implementation.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not
//     acceptance. `update()` filters non-finite `t_now_s` / `dt_s`
//     so the model never advances state from a poisoned integrator.
//     Pattern mirrors `FinLossModel::update` + `PogoModel::update`
//     + `SeparatedBodyDynamics::update` + the EKF `!isfinite(x) →
//     reject` pattern in `core_cpp/src/nav/imm.cpp`.
//   * No matrix solves; no unbounded divisions. The quaternion
//     normalisation guards against degenerate (near-zero) norm by
//     skipping the divide + leaving the previous orientation
//     unchanged (Rule #12).
//   * Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//     `schedule()` asserts on post-validated values + `update()`
//     asserts on the post-condition that omega + quaternion stay
//     finite after the integration step.
//
// Approximation (Rule #34):
//   * Linear damping ODE `omega_dot = -damping * omega` integrated
//     with explicit Euler + Hamilton quaternion kinematics. The
//     25 % error budget declared in `APPROXIMATION_REGISTRY.yaml::
//     tumble_dynamics_rigid_body_decay` captures:
//       (a) Diagonal-inertia assumption (cross-products Ixy/Ixz/Iyz
//           dropped — real tumble has precession + nutation modes
//           that need Euler's equations with cross terms)
//       (b) Linear-damping assumption (real aero damping is
//           nonlinear in ω + altitude + Mach)
//       (c) No external torques (real tumble has aerodynamic
//           moments from asymmetric drag — wider sweep adds CFD-
//           informed moments)
//   * Sufficient for sandbox exploration of:
//       - Tumble decay envelope (operator can estimate when the
//         residual angular rate falls below a threshold)
//       - Plume impingement direction (D.2 model can consume the
//         quaternion to compute the booster's exposed face)
//   * Full 6-DOF Euler's equations + nonlinear aero coupling
//     deferred to J-FAULT.4.3.WIDER-SWEEP.

#include "jihad/dynamics/tumble_dynamics.hpp"

#include "jihad/common/assert.hpp"

#include <cmath>

namespace jihad::dynamics {

namespace {
// Threshold below which a quaternion norm is considered degenerate.
// Below this we skip the normalise() to avoid divide-by-zero +
// preserve the previous orientation. Matches the
// `core_cpp/include/jihad/common/types.hpp::constants::
// QUAT_NORM_THRESHOLD` (1e-10) — declared local because the
// quaternion math header is not pulled in by this TU.
constexpr Scalar kQuatNormFloor = 1e-10;
}  // namespace

void TumbleModel::schedule(TumbleEvent event) noexcept {
    // Rule #12 / Rule #13 — refuse non-finite or physically
    // meaningless inputs. The Pydantic boundary (`_FaultTumble`)
    // is the loud refusal; here we silently clear the schedule so
    // the model stays inert (mirror of FinLossModel::schedule +
    // PogoModel::schedule + SeparatedBodyDynamics::schedule
    // patterns). NaN comparisons evaluate false everywhere, so we
    // need explicit `isfinite` guards before any `<`/`>` test.
    if (!std::isfinite(event.t_start_s) || event.t_start_s < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.aero_damping_coeff_per_s) ||
        event.aero_damping_coeff_per_s < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.mass_kg) || event.mass_kg <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!event.initial_angular_rate_rad_s.allFinite()) {
        scheduled_.reset();
        return;
    }
    if (!event.inertia_diag_kgm2.allFinite() ||
        event.inertia_diag_kgm2.x() <= 0.0 ||
        event.inertia_diag_kgm2.y() <= 0.0 ||
        event.inertia_diag_kgm2.z() <= 0.0) {
        scheduled_.reset();
        return;
    }

    // Holzmann Rule 5 — pre-condition assertion (post-validation).
    JIHAD_ASSERT(event.aero_damping_coeff_per_s >= 0.0);
    JIHAD_ASSERT(event.mass_kg > 0.0);
    JIHAD_ASSERT(event.inertia_diag_kgm2.x() > 0.0);
    JIHAD_ASSERT(event.inertia_diag_kgm2.y() > 0.0);
    JIHAD_ASSERT(event.inertia_diag_kgm2.z() > 0.0);

    scheduled_ = event;
    // Integration state stays zeroed until update() crosses t_start_s
    // and seeds omega_body_ from event.initial_angular_rate_rad_s.
    omega_body_.setZero();
    q_body_to_world_ = IdentityQuat();
    t_last_update_s_ = 0.0;
    started_ = false;
}

void TumbleModel::clear_schedule() noexcept {
    scheduled_.reset();
    omega_body_.setZero();
    q_body_to_world_ = IdentityQuat();
    t_last_update_s_ = 0.0;
    started_ = false;
}

void TumbleModel::update(Scalar t_now_s, Scalar dt_s) noexcept {
    // Rule #12 — adversarial integrator state. NaN / Inf inputs
    // mean the model treats the tick as a no-op (mirror of
    // FinLossModel / PogoModel / SeparatedBodyDynamics patterns).
    if (!scheduled_.has_value()) return;
    if (!std::isfinite(t_now_s)) return;
    if (!std::isfinite(dt_s) || dt_s <= 0.0) return;

    const TumbleEvent& evt = *scheduled_;

    // Pre-onset — wait for the tumble event to fire.
    if (t_now_s < evt.t_start_s) {
        t_last_update_s_ = t_now_s;
        return;
    }

    // First active tick — seed the integration state from the event.
    // This happens exactly once per scheduled event. The omega_body_
    // is set to the operator-authored initial rate; the quaternion
    // stays at identity (we treat the tumble onset as the start of
    // the body's orientation history).
    if (!started_) {
        omega_body_ = evt.initial_angular_rate_rad_s;
        // q_body_to_world_ stays at IdentityQuat from schedule().
        started_ = true;
        t_last_update_s_ = t_now_s;
        return;  // First tick just seeds — next tick advances.
    }

    // ── Linear damping ODE: omega_dot = -damping * omega ──────────
    //
    // Explicit Euler step on the angular rate. The diagonal-inertia
    // assumption means each body axis decays independently — the
    // cross-product coupling (real Euler's equations) is OUT OF
    // SCOPE per Rule #34 contract.
    const Scalar damping = evt.aero_damping_coeff_per_s;
    const Vector3 omega_dot = -damping * omega_body_;
    omega_body_ += omega_dot * dt_s;

    // ── Quaternion kinematics: q_dot = 0.5 * q ⊗ (0, omega) ───────
    //
    // Compute the time derivative of the quaternion (Hamilton
    // convention: scalar-first [w, x, y, z]). The formula
    // q_dot = 0.5 * q * omega_quat where omega_quat = (0, ωx, ωy, ωz)
    // is the standard rigid-body kinematics for body-frame ω.
    //
    // For Hamilton quaternion product q1 * q2:
    //   w = q1.w*q2.w - q1.x*q2.x - q1.y*q2.y - q1.z*q2.z
    //   x = q1.w*q2.x + q1.x*q2.w + q1.y*q2.z - q1.z*q2.y
    //   y = q1.w*q2.y - q1.x*q2.z + q1.y*q2.w + q1.z*q2.x
    //   z = q1.w*q2.z + q1.x*q2.y - q1.y*q2.x + q1.z*q2.w
    //
    // With q2 = (0, ωx, ωy, ωz), the formulas simplify (q2.w = 0)
    // and the resulting q_dot has these components.
    const Scalar qw = q_body_to_world_(0);
    const Scalar qx = q_body_to_world_(1);
    const Scalar qy = q_body_to_world_(2);
    const Scalar qz = q_body_to_world_(3);
    const Scalar wx = omega_body_.x();
    const Scalar wy = omega_body_.y();
    const Scalar wz = omega_body_.z();

    Vector4 q_dot;
    q_dot(0) = 0.5 * (-qx * wx - qy * wy - qz * wz);
    q_dot(1) = 0.5 * (qw * wx + qy * wz - qz * wy);
    q_dot(2) = 0.5 * (qw * wy - qx * wz + qz * wx);
    q_dot(3) = 0.5 * (qw * wz + qx * wy - qy * wx);

    // Explicit Euler step on the quaternion.
    q_body_to_world_ += q_dot * dt_s;

    // Normalise — keep the quaternion on the unit 4-sphere.
    // Skip the divide if the norm is degenerately small (would
    // produce NaN/Inf). This guard is defensive; under normal
    // operation the quaternion never strays far from unit.
    const Scalar norm = q_body_to_world_.norm();
    if (norm > kQuatNormFloor) {
        q_body_to_world_ /= norm;
    }
    // Else: preserve the previous orientation — better than a
    // NaN-poisoned quaternion (Rule #12 — never propagate non-
    // finite state).

    // Holzmann Rule 5 — post-condition assertion. By construction
    // omega + quaternion stay finite after this step. The asserts
    // catch a future refactor that introduces a NaN-producing op.
    JIHAD_ASSERT(omega_body_.allFinite());
    JIHAD_ASSERT(q_body_to_world_.allFinite());

    t_last_update_s_ = t_now_s;
}

bool TumbleModel::is_active() const noexcept {
    if (!scheduled_.has_value()) return false;
    if (!started_) return false;
    return true;
}

void TumbleModel::reset() noexcept {
    scheduled_.reset();
    omega_body_.setZero();
    q_body_to_world_ = IdentityQuat();
    t_last_update_s_ = 0.0;
    started_ = false;
}

}  // namespace jihad::dynamics
