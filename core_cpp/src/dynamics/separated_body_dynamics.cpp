// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-RECONTACT-001
// CATEGORY: flight_essential
//
// jihad/src/dynamics/separated_body_dynamics.cpp — implementation.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not
//     acceptance. `update()` filters non-finite `t_now_s` / `dt_s` /
//     inputs so the model never advances state from a poisoned
//     integrator state. Pattern mirrors `FinLossModel::update` +
//     `PogoModel::update` + the EKF `!isfinite(x) → reject` pattern
//     in `core_cpp/src/nav/imm.cpp`.
//   * `cpa_distance_m()` returns +∞ when no schedule has fired ⇒
//     downstream `< threshold` test is always robust.
//   * No matrix solves; no unbounded divisions. The only division
//     is `force / mass` (Newton's 2nd law), guarded by a `mass > 0`
//     check at `schedule()`-time + a defensive `mass_kg > 0` guard
//     at the integration step (silently no-op on adversarial mass).
//   * Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//     `schedule()` asserts on the post-validated values + `update()`
//     asserts on the post-condition that the integrated state stays
//     finite.
//
// Approximation (Rule #34):
//   * Explicit Euler ballistic propagation with constant CD·A. The
//     20 % error budget declared in `APPROXIMATION_REGISTRY.yaml::
//     recontact_tracking_ballistic_propagation` captures:
//       (a) Constant-CD assumption (tumble-aware drag deferred to D.3
//           wider integration)
//       (b) Zero-wind assumption (truth ambient only — wind profile
//           deferred to Phase 18)
//       (c) No plume impingement coupling (D.2 lives separately)
//   * Sufficient for sandbox exploration of recontact risk. Full
//     coupled 6-DOF + aero + tumble integration deferred to
//     J-FAULT.4.1.WIDER-SWEEP.

#include "jihad/dynamics/separated_body_dynamics.hpp"

#include "jihad/common/assert.hpp"

#include <cmath>

namespace jihad::dynamics {

namespace {
// Standard gravity on the NED +Z axis (Down is positive). Constant
// because the recontact tracking horizon is short (60 s typical) and
// the altitude excursion of the separated body is small relative to
// Earth radius — a constant g is more than adequate within the 20 %
// error budget. Wider sweep (full 6-DOF propagation) can swap to
// gravity_model_->compute(altitude) if needed.
constexpr Scalar kGravity_m_s2 = 9.80665;

// Floor on ambient density. Below this threshold (very high altitude)
// drag becomes negligible + we treat it as zero to avoid
// 0.5 · ρ · v² producing subnormal floating-point noise. Matches the
// dynamics/aerodynamics.cpp convention.
constexpr Scalar kDensityFloor_kg_m3 = 1e-9;
}  // namespace

void SeparatedBodyDynamics::schedule(
    RecontactTrackingEvent event,
    const Vector3& upper_stage_position_at_separation_m,
    const Vector3& upper_stage_velocity_at_separation_m_s) noexcept {
    // Rule #12 / Rule #13 — refuse non-finite or physically
    // meaningless inputs. The Pydantic boundary
    // (`_FaultRecontactTracking`) is the loud refusal; here we
    // silently clear the schedule so the model stays inert (mirror
    // of FinLossModel::schedule + PogoModel::schedule patterns).
    // NaN comparisons evaluate false everywhere, so we need
    // explicit `isfinite` guards before any `<`/`>` test.
    if (!std::isfinite(event.t_separation_s) || event.t_separation_s < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.mass_kg) || event.mass_kg <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.cd_a_m2) || event.cd_a_m2 < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.recontact_threshold_m) ||
        event.recontact_threshold_m <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.max_track_duration_s) ||
        event.max_track_duration_s <= 0.0) {
        scheduled_.reset();
        return;
    }
    // Reject non-finite Δv components defensively. The Pydantic
    // boundary already does this per-component, but a future caller
    // that bypasses the wire (e.g. a host-side test fixture) might
    // pass through garbage — the model stays inert in that case.
    if (!event.initial_delta_v_body_m_s.allFinite()) {
        scheduled_.reset();
        return;
    }
    // Reject non-finite upper-stage state defensively. The Simulator
    // never passes through NaN/Inf in production, but a test could.
    if (!upper_stage_position_at_separation_m.allFinite() ||
        !upper_stage_velocity_at_separation_m_s.allFinite()) {
        scheduled_.reset();
        return;
    }

    // Holzmann Rule 5 — pre-condition assertion (post-validation).
    // Every accepted event has positive mass + non-negative CD·A +
    // positive threshold + positive horizon. The asserts catch a
    // future refactor that bypasses the validation pyramid.
    JIHAD_ASSERT(event.mass_kg > 0.0);
    JIHAD_ASSERT(event.cd_a_m2 >= 0.0);
    JIHAD_ASSERT(event.recontact_threshold_m > 0.0);
    JIHAD_ASSERT(event.max_track_duration_s > 0.0);

    scheduled_ = event;

    // Seed the integration state from the upper stage's current
    // position + velocity. The separated body starts at the SAME
    // position as the upper stage (they were physically attached
    // until t_separation_s) + with the upper stage's velocity plus
    // the operator-authored Δv. Today we treat Δv as world-frame
    // NED (the typical case at staging when the upper stage is
    // near-vertical); when the wider sweep lands a full body-frame
    // transform the caller-side documentation will be updated.
    separated_pos_m_ = upper_stage_position_at_separation_m;
    separated_vel_m_s_ = upper_stage_velocity_at_separation_m_s +
                         event.initial_delta_v_body_m_s;

    // Reset CPA tracking — every fresh schedule restarts the
    // running minimum. Critical for Monte Carlo where a single
    // trial may re-arm the model after a manual clear.
    cpa_min_m_ = std::numeric_limits<Scalar>::infinity();
    cpa_time_s_ = 0.0;
    t_last_update_s_ = 0.0;
    // `initialized_` stays false until update() crosses
    // t_separation_s — the operator may pre-arm before t=0.
    initialized_ = false;
}

void SeparatedBodyDynamics::clear_schedule() noexcept {
    scheduled_.reset();
    separated_pos_m_.setZero();
    separated_vel_m_s_.setZero();
    cpa_min_m_ = std::numeric_limits<Scalar>::infinity();
    cpa_time_s_ = 0.0;
    t_last_update_s_ = 0.0;
    initialized_ = false;
}

void SeparatedBodyDynamics::update(
    Scalar t_now_s,
    Scalar dt_s,
    const Vector3& upper_stage_pos_m,
    const Vector3& upper_stage_vel_m_s,
    Scalar ambient_density_kg_m3) noexcept {
    // Rule #12 — adversarial integrator state. NaN / Inf inputs mean
    // the model treats the tick as a no-op (we do NOT assert-throw
    // because the production hot-path must NOT crash the flight
    // binary on a transient sensor anomaly; reject-and-return is
    // the canonical Rule #12 pattern — mirror of FinLossModel /
    // PogoModel + the EKF `!isfinite(x) → reject` pattern).
    if (!scheduled_.has_value()) return;
    if (!std::isfinite(t_now_s)) return;
    if (!std::isfinite(dt_s) || dt_s <= 0.0) return;
    if (!std::isfinite(ambient_density_kg_m3)) return;
    if (!upper_stage_pos_m.allFinite() || !upper_stage_vel_m_s.allFinite()) {
        return;
    }

    const RecontactTrackingEvent& evt = *scheduled_;

    // Pre-onset — wait for the separation event to fire.
    if (t_now_s < evt.t_separation_s) {
        // Bookkeeping: record the last seen time so the first
        // crossing tick can detect the transition.
        t_last_update_s_ = t_now_s;
        return;
    }

    // Track horizon expired — keep the final CPA snapshot for
    // telemetry but stop integrating. `initialized_` stays true so
    // recontact_warning() still returns a meaningful answer based
    // on the running-minimum captured during the active window.
    const Scalar t_since_sep = t_now_s - evt.t_separation_s;
    if (t_since_sep > evt.max_track_duration_s) {
        return;
    }

    // First active tick — `initialized_` becomes true. The
    // integration seed was already set in schedule() so this tick
    // computes the CPA at separation (which is 0 m because they
    // were at the same position) + advances the first dt.
    if (!initialized_) {
        initialized_ = true;
    }

    // ── Ballistic integration: explicit Euler with drag + gravity ──
    //
    // Drag force magnitude: F_drag = 0.5 · ρ · |v|² · CD·A
    // Direction: opposite to velocity (assume zero wind for now —
    // the wider sweep will add a wind profile + relative airspeed).
    // Acceleration: a = F_total / m = (F_drag + F_gravity) / m
    //
    // Gravity is world-frame +Z (NED Down is positive — NOT the
    // physics-textbook convention where +Z is up). The separated
    // body falls (acceleration toward +Z) under gravity, slows
    // down due to drag opposing motion, eventually reaches terminal
    // velocity if the integration horizon is long enough.

    const Scalar mass = evt.mass_kg;
    // Defensive guard against an adversarial mutation of the
    // scheduled event between schedule() (which already checked
    // mass > 0) + this tick. If somehow mass slipped to zero or
    // negative, no-op the tick — the Rule #12 reject-and-return
    // discipline.
    if (!(mass > 0.0)) return;

    // Drag force. Floor the density to avoid subnormal noise at
    // very high altitudes (where atmospheric drag is negligible
    // anyway — the body becomes purely gravity-driven).
    const Scalar density =
        (ambient_density_kg_m3 > kDensityFloor_kg_m3 ? ambient_density_kg_m3
                                                    : 0.0);
    const Vector3 v_rel_air = separated_vel_m_s_;  // zero wind
    const Scalar v_mag = v_rel_air.norm();
    Vector3 drag_accel_m_s2 = Vector3::Zero();
    if (density > 0.0 && v_mag > 0.0 && evt.cd_a_m2 > 0.0) {
        const Scalar drag_force_mag =
            0.5 * density * v_mag * v_mag * evt.cd_a_m2;
        // Drag opposes the velocity unit vector. Guard against
        // division by zero on v_mag — already checked above, but
        // explicit for clarity.
        drag_accel_m_s2 = -(drag_force_mag / mass) * (v_rel_air / v_mag);
    }

    // Gravity (NED Down is positive Z).
    const Vector3 gravity_accel_m_s2(0.0, 0.0, kGravity_m_s2);

    const Vector3 total_accel_m_s2 = drag_accel_m_s2 + gravity_accel_m_s2;

    // Explicit Euler step.
    separated_vel_m_s_ += total_accel_m_s2 * dt_s;
    separated_pos_m_ += separated_vel_m_s_ * dt_s;

    // Holzmann Rule 5 — post-condition assertion. By construction
    // the integrated state stays finite (we filtered all inputs at
    // the top of this function). The asserts catch a future
    // refactor that introduces a NaN-producing operation.
    JIHAD_ASSERT(separated_pos_m_.allFinite());
    JIHAD_ASSERT(separated_vel_m_s_.allFinite());

    // ── CPA running minimum ────────────────────────────────────────
    //
    // Compute the distance to the upper stage + update the running
    // minimum if smaller. Rule #12 — defensive NaN guard on the
    // computed distance (the inputs are already finite but a
    // catastrophic cancellation could in theory produce a non-
    // finite norm — we never silently propagate that into the gate).
    const Vector3 delta = separated_pos_m_ - upper_stage_pos_m;
    const Scalar dist_m = delta.norm();
    if (std::isfinite(dist_m) && dist_m < cpa_min_m_) {
        cpa_min_m_ = dist_m;
        cpa_time_s_ = t_now_s;
    }

    t_last_update_s_ = t_now_s;
}

bool SeparatedBodyDynamics::is_active() const noexcept {
    if (!scheduled_.has_value()) return false;
    if (!initialized_) return false;
    // After the track horizon expires the model is no longer
    // ACTIVELY integrating — it's preserving the final state for
    // telemetry. is_active() returns false in that state so the
    // Simulator can choose to detach (or leave the model attached
    // for the next reset). The CPA + recontact_warning() still
    // return meaningful values after the horizon expires.
    const RecontactTrackingEvent& evt = *scheduled_;
    const Scalar t_since_sep = t_last_update_s_ - evt.t_separation_s;
    if (t_since_sep > evt.max_track_duration_s) return false;
    return true;
}

bool SeparatedBodyDynamics::recontact_warning() const noexcept {
    if (!scheduled_.has_value()) return false;
    // Before ANY update() has fired, cpa_min_m_ is +∞ which is not
    // less than any finite threshold ⇒ false (correct — no recontact
    // can have occurred before integration started). After the first
    // active update() the comparison becomes meaningful.
    return std::isfinite(cpa_min_m_) &&
           cpa_min_m_ < scheduled_->recontact_threshold_m;
}

void SeparatedBodyDynamics::reset() noexcept {
    scheduled_.reset();
    separated_pos_m_.setZero();
    separated_vel_m_s_.setZero();
    cpa_min_m_ = std::numeric_limits<Scalar>::infinity();
    cpa_time_s_ = 0.0;
    t_last_update_s_ = 0.0;
    initialized_ = false;
}

}  // namespace jihad::dynamics
