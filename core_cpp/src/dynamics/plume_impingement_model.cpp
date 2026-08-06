// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-PLUME-001
// CATEGORY: flight_essential
//
// jihad/src/dynamics/plume_impingement_model.cpp — implementation.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not
//     acceptance. `update()` filters non-finite inputs (t_now_s,
//     separated_pos, upper_pos, upper_orient) before any compute so
//     the model never accumulates garbage flux/pressure/heat from a
//     poisoned integrator state.
//   * No matrix solves. The only divisions are:
//       (1) inverse-square (1/d²) guarded by a d > kMinDistance_m
//           floor (1e-3 m) — the closest physically meaningful
//           plume-to-body distance is the nozzle exit plane itself
//           (~1 cm); below the floor we treat the body as "at the
//           nozzle exit" and clamp to the floor's flux/pressure.
//       (2) cos(angle) = (r · axis) / (|r| · |axis|) — guarded by
//           the |r| > 0 + |axis| > 0 (post-normalize check) early
//           returns.
//   * `current_*` accessors return 0.0 / Vector3::Zero() on non-
//     finite cached state so the FDIR's per-tick read never sees
//     garbage even if `update()` was called with poisoned inputs.
//   * Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//     `schedule()` asserts on the post-validated geometry; `update()`
//     asserts on the post-condition that `current_flux_` is finite
//     after the compute.
//
// Approximation (Rule #34):
//   * Inverse-square law `q(d) = q₀/d²` for thermal flux + dynamic
//     pressure within the cone half-angle. The 40 % error budget
//     declared in `APPROXIMATION_REGISTRY.yaml::plume_impingement_
//     inverse_square_cone` captures the nonlinearities (Method-of-
//     Characteristics expansion, particle-laden flow, multi-nozzle
//     interference, expansion-ratio transitions) that full Navier-
//     Stokes CFD would resolve.
//   * Cone geometry uses the upper-stage body -X axis as the plume
//     direction. Real plumes have a finite expansion fan that's
//     wider near the nozzle exit and narrower farther downstream;
//     the constant cone half-angle is a first-order approximation
//     of the time-averaged plume envelope (Sutton & Biblarz §3.6
//     "Nozzle Flow and Performance").

#include "jihad/dynamics/plume_impingement_model.hpp"

#include "jihad/common/assert.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

namespace {

/// Distance floor (m) for the inverse-square law. Below this distance
/// the body is treated as "at the nozzle exit" and the flux/pressure
/// clamp to the floor's compute. This prevents the singularity at
/// d=0 (where 1/d² → ∞) and the IEEE 754 division-by-zero. The 1 mm
/// floor is well below any physically meaningful plume-to-body
/// geometry (the closest realistic case is the booster's forebody
/// resting against the nozzle exit during a recontact event, which
/// is ~1-10 cm at minimum).
///
/// Rule #25 named constant — magic numbers in physics code get a
/// name + a comment explaining the choice.
constexpr Scalar kMinDistance_m = 1e-3;

/// Floor for the axis magnitude check after quaternion → rotation.
/// In theory the rotation matrix's first column is always unit-norm,
/// but adversarial quaternion inputs (non-normalized, near-zero
/// norm) can produce degenerate axes. We reject axes below this
/// threshold so the cos(angle) compute doesn't divide by zero.
constexpr Scalar kMinAxisNorm = constants::VECTOR_NORM_THRESHOLD;

/// Degrees → radians conversion for the operator-authored
/// half-angle. Inline so the compiler folds it; Rule #25 — named
/// over the literal pi-over-180 magic so the intent is explicit.
constexpr Scalar kDegToRad = constants::PI / 180.0;

/// True iff `v` is component-wise finite. Helper because Eigen's
/// allFinite() exists but the explicit isfinite per component
/// matches the Rule #12 pattern used in fin_loss + pogo + the EKF.
[[nodiscard]] inline bool vec3_is_finite(const Vector3& v) noexcept {
    return std::isfinite(v.x()) && std::isfinite(v.y()) &&
           std::isfinite(v.z());
}

/// No-throw quaternion -> rotation matrix for flight hot paths.
///
/// `math::quaternion_to_rotation_matrix` intentionally throws/traps on
/// degenerate input. PlumeImpingementModel::update() is `noexcept` and is
/// built into ARM/freestanding flight archives with `-fno-exceptions`, so it
/// must reject invalid attitude samples before conversion instead of catching
/// a C++ exception after the fact.
[[nodiscard]] inline bool quaternion_to_rotation_matrix_noexcept(
    const Vector4& q_in,
    Matrix3& R_body_to_world) noexcept {
    if (!std::isfinite(q_in[0]) || !std::isfinite(q_in[1]) ||
        !std::isfinite(q_in[2]) || !std::isfinite(q_in[3])) {
        return false;
    }

    const Scalar q_norm = q_in.norm();
    if (!std::isfinite(q_norm) ||
        q_norm < constants::QUAT_NORM_THRESHOLD) {
        return false;
    }

    const Scalar q0 = q_in(0) / q_norm;
    const Scalar q1 = q_in(1) / q_norm;
    const Scalar q2 = q_in(2) / q_norm;
    const Scalar q3 = q_in(3) / q_norm;

    Matrix3 R;
    R(0, 0) = 1.0 - 2.0 * (q2 * q2 + q3 * q3);
    R(0, 1) = 2.0 * (q1 * q2 - q0 * q3);
    R(0, 2) = 2.0 * (q1 * q3 + q0 * q2);
    R(1, 0) = 2.0 * (q1 * q2 + q0 * q3);
    R(1, 1) = 1.0 - 2.0 * (q1 * q1 + q3 * q3);
    R(1, 2) = 2.0 * (q2 * q3 - q0 * q1);
    R(2, 0) = 2.0 * (q1 * q3 - q0 * q2);
    R(2, 1) = 2.0 * (q2 * q3 + q0 * q1);
    R(2, 2) = 1.0 - 2.0 * (q1 * q1 + q2 * q2);

    if (!R.allFinite()) {
        return false;
    }
    R_body_to_world = R;
    return true;
}

}  // namespace

void PlumeImpingementModel::schedule(
    PlumeImpingementEvent event,
    const Vector3& upper_stage_nozzle_position_world_m) noexcept {
    // Rule #12 / Rule #13 — refuse non-finite or physically
    // meaningless inputs. The Pydantic boundary (`_FaultPlume
    // Impingement`) is the loud refusal; here we silently clear the
    // schedule so the model stays inert (mirror of FinLossModel +
    // PogoModel schedule patterns). NaN comparisons evaluate false
    // everywhere, so we need explicit `isfinite` guards before any
    // `<` / `>` test.
    if (!std::isfinite(event.t_ignition_s) || event.t_ignition_s < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.t_end_s) || event.t_end_s < 0.0) {
        scheduled_.reset();
        return;
    }
    // t_end_s == 0 is the canonical "persist until body exits cone"
    // case (matches the Pogo convention). t_end_s > 0 must be after
    // t_ignition_s — a window in the past is meaningless.
    if (event.t_end_s > 0.0 && event.t_end_s < event.t_ignition_s) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.plume_half_angle_deg) ||
        event.plume_half_angle_deg <= 0.0 ||
        event.plume_half_angle_deg >= 90.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.plume_origin_offset_m) ||
        event.plume_origin_offset_m < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.thermal_flux_at_1m_W_m2) ||
        event.thermal_flux_at_1m_W_m2 <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.dynamic_pressure_at_1m_Pa) ||
        event.dynamic_pressure_at_1m_Pa <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.booster_exposed_area_m2) ||
        event.booster_exposed_area_m2 <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.booster_thermal_limit_W_m2) ||
        event.booster_thermal_limit_W_m2 <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!vec3_is_finite(upper_stage_nozzle_position_world_m)) {
        scheduled_.reset();
        return;
    }
    // Holzmann Rule 5 — pre-condition assertion (post-validation).
    // Every accepted event has a positive half-angle ∈ (0, 90°),
    // positive flux + pressure + area + limit, non-negative offset
    // + t_ignition_s. The asserts catch a future refactor that
    // bypasses the validation pyramid.
    JIHAD_ASSERT(event.t_ignition_s >= 0.0);
    JIHAD_ASSERT(event.plume_half_angle_deg > 0.0);
    JIHAD_ASSERT(event.plume_half_angle_deg < 90.0);
    JIHAD_ASSERT(event.thermal_flux_at_1m_W_m2 > 0.0);
    JIHAD_ASSERT(event.dynamic_pressure_at_1m_Pa > 0.0);
    JIHAD_ASSERT(event.booster_exposed_area_m2 > 0.0);
    JIHAD_ASSERT(event.booster_thermal_limit_W_m2 > 0.0);
    scheduled_ = event;
    nozzle_pos_world_at_ignition_m_ = upper_stage_nozzle_position_world_m;
    // Clear the per-tick cached state on (re-)schedule so the model
    // starts from a clean slate. The cumulative heat is reset because
    // the new schedule represents a new physics event (Monte Carlo
    // trial boundary semantics — mirror of pogo's clear_schedule()).
    current_flux_ = 0.0;
    current_pressure_ = 0.0;
    cumulative_heat_ = 0.0;
    axis_world_ = Vector3::Zero();
    t_last_update_s_.reset();
    in_plume_ = false;
}

void PlumeImpingementModel::clear() noexcept {
    scheduled_.reset();
    nozzle_pos_world_at_ignition_m_ = Vector3::Zero();
    axis_world_ = Vector3::Zero();
    current_flux_ = 0.0;
    current_pressure_ = 0.0;
    cumulative_heat_ = 0.0;
    t_last_update_s_.reset();
    in_plume_ = false;
}

void PlumeImpingementModel::update(
    Scalar t_now_s,
    const Vector3& separated_body_pos_world_m,
    const Vector3& upper_stage_pos_world_m,
    const Vector4& upper_stage_orientation_world) noexcept {
    // Rule #12 — adversarial integrator state. NaN / Inf in any
    // input means the model treats the tick as a no-op (we do NOT
    // assert-throw because the production hot-path must NOT crash
    // the flight binary on a transient sensor anomaly; reject-and-
    // return is the canonical Rule #12 pattern — mirror of
    // `FinLossModel::update` + `PogoModel::update` + the EKF
    // `!isfinite(x) → reject` pattern in `core_cpp/src/nav/imm.cpp`).
    if (!scheduled_.has_value()) {
        // Inert — clear any stale per-tick state.
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        return;
    }
    if (!std::isfinite(t_now_s)) return;
    if (!vec3_is_finite(separated_body_pos_world_m)) {
        // No valid separated body to impinge on. Mirror of the
        // D.1-not-wired sentinel pattern — the Simulator can pass
        // a non-finite vector when no recontact tracker is attached
        // and the model gracefully treats this tick as inactive.
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        // We still advance t_last_update_s_ so the next valid tick
        // starts with a fresh dt baseline (no spurious dt jump from
        // the previous valid tick to the next valid tick across an
        // inactive period).
        t_last_update_s_ = t_now_s;
        return;
    }
    if (!vec3_is_finite(upper_stage_pos_world_m)) {
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        t_last_update_s_ = t_now_s;
        return;
    }
    // Quaternion: explicit per-component isfinite check (Rule #12).
    // The no-throw rotation helper below also checks the norm against
    // constants::QUAT_NORM_THRESHOLD so a near-zero attitude sample is
    // rejected without relying on C++ exceptions in the flight archive.
    const Vector4& q = upper_stage_orientation_world;
    if (!std::isfinite(q[0]) || !std::isfinite(q[1]) ||
        !std::isfinite(q[2]) || !std::isfinite(q[3])) {
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        t_last_update_s_ = t_now_s;
        return;
    }

    const PlumeImpingementEvent& evt = *scheduled_;

    // Activation window: t_now_s >= t_ignition_s AND (t_end_s == 0
    // OR t_now_s <= t_end_s). The end-time semantics match the
    // Pogo convention (0 = persistent).
    const bool armed = (t_now_s >= evt.t_ignition_s) &&
                       (evt.t_end_s <= 0.0 || t_now_s <= evt.t_end_s);
    if (!armed) {
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        t_last_update_s_ = t_now_s;
        return;
    }

    // Compute the plume axis: the upper stage's body -X direction
    // expressed in world coordinates. The rotation matrix's first
    // column is body +X in world; we negate to get body -X (rearward,
    // exhaust direction). This path is no-throw by construction:
    // ARM/freestanding builds compile with `-fno-exceptions`, so a
    // defensive exception handler here would be a build break, not a
    // recovery path.
    Matrix3 R_body_to_world;
    if (!quaternion_to_rotation_matrix_noexcept(q, R_body_to_world)) {
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        t_last_update_s_ = t_now_s;
        return;
    }
    const Vector3 body_minus_x_world = -R_body_to_world.col(0);
    const Scalar axis_norm = body_minus_x_world.norm();
    if (!std::isfinite(axis_norm) || axis_norm < kMinAxisNorm) {
        // Degenerate axis — skip this tick.
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        t_last_update_s_ = t_now_s;
        return;
    }
    const Vector3 axis = body_minus_x_world / axis_norm;

    // Compute the plume cone apex: the nozzle exit plane position in
    // world coordinates. The live upper-stage pos + orient gives the
    // current nozzle position (offset behind the CG along body -X).
    // We deliberately recompute this every tick (NOT use the cached
    // nozzle_pos_world_at_ignition_m_) because the upper stage moves
    // during the burn — the plume cone apex MUST track the live
    // nozzle exit, not the frozen ignition-time position. The cached
    // ignition position is preserved for telemetry / diagnostics.
    const Vector3 origin =
        upper_stage_pos_world_m + axis * evt.plume_origin_offset_m;

    // Displacement from cone apex to separated body.
    const Vector3 r = separated_body_pos_world_m - origin;
    const Scalar d_full = r.norm();
    if (!std::isfinite(d_full) || d_full <= 0.0) {
        // Body at the cone apex — degenerate. Clamp the distance to
        // the floor and treat the body as "inside the plume on
        // axis" (the inverse-square law would diverge otherwise).
        current_flux_ = evt.thermal_flux_at_1m_W_m2 / (kMinDistance_m * kMinDistance_m);
        current_pressure_ = evt.dynamic_pressure_at_1m_Pa / (kMinDistance_m * kMinDistance_m);
        in_plume_ = true;
        axis_world_ = axis;
        // Cumulative heat integration: only after the first update
        // (t_last_update_s_ has a value) so the first tick doesn't
        // accumulate from a spurious dt = 0.
        if (t_last_update_s_.has_value()) {
            const Scalar dt = t_now_s - *t_last_update_s_;
            if (std::isfinite(dt) && dt > 0.0) {
                cumulative_heat_ += current_flux_ * dt;
            }
        }
        t_last_update_s_ = t_now_s;
        return;
    }

    // Axis projection: positive ⇒ body is behind the upper stage
    // (in the plume direction); negative ⇒ body is in front (outside
    // the rear-facing plume).
    const Scalar axial_projection = r.dot(axis);
    if (axial_projection <= 0.0) {
        // Body is forward of the upper stage — outside the plume by
        // definition.
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        axis_world_ = axis;  // cache anyway for next-tick force compute
        t_last_update_s_ = t_now_s;
        return;
    }

    // Cone test: the angle between the displacement vector and the
    // plume axis must be ≤ half_angle. Using cos(angle) avoids the
    // acos compute on every tick — we compare cos(angle) ≥ cos(half_
    // angle). Since 0 < angle < 90° in the valid case (axial_projection
    // > 0 already), cos is monotonically decreasing so the comparison
    // direction flips: smaller angle ⇒ larger cos.
    const Scalar cos_angle = axial_projection / d_full;
    const Scalar half_angle_rad = evt.plume_half_angle_deg * kDegToRad;
    const Scalar cos_half_angle = std::cos(half_angle_rad);
    if (!std::isfinite(cos_angle) || !std::isfinite(cos_half_angle) ||
        cos_angle < cos_half_angle) {
        // Outside the cone.
        current_flux_ = 0.0;
        current_pressure_ = 0.0;
        in_plume_ = false;
        axis_world_ = axis;
        t_last_update_s_ = t_now_s;
        return;
    }

    // Inside the cone — apply the inverse-square law. Distance is
    // measured along the cone axis (the axial projection) so the
    // flux at d = 1m on-axis matches the operator's declared
    // `thermal_flux_at_1m_W_m2`. Using the axial projection (not the
    // full |r|) means a body at angle θ from the axis still sees the
    // same flux as a body directly on-axis at the same axial distance
    // — a simplification of the real plume's off-axis flux profile,
    // captured in the 40% Rule #34 error budget.
    //
    // The d_effective floor protects against d → 0 (body at nozzle
    // exit). The floor's flux is the maximum any body can experience
    // in this model.
    const Scalar d_effective = std::max(axial_projection, kMinDistance_m);
    const Scalar inv_d2 = 1.0 / (d_effective * d_effective);
    const Scalar new_flux = evt.thermal_flux_at_1m_W_m2 * inv_d2;
    const Scalar new_pressure = evt.dynamic_pressure_at_1m_Pa * inv_d2;

    // Holzmann Rule 5 — post-condition. The flux/pressure compute
    // is closed-form; non-finite indicates a bug (cos_half_angle
    // out of expected range, etc).
    JIHAD_ASSERT(std::isfinite(new_flux));
    JIHAD_ASSERT(std::isfinite(new_pressure));
    JIHAD_ASSERT(new_flux >= 0.0);
    JIHAD_ASSERT(new_pressure >= 0.0);

    current_flux_ = new_flux;
    current_pressure_ = new_pressure;
    in_plume_ = true;
    axis_world_ = axis;

    // Cumulative heat integration. Only after the first update
    // (t_last_update_s_ has a value) — the first tick is a sample,
    // not an integration interval. Mirror of the Pogo "t_active_s_"
    // optional sentinel pattern.
    if (t_last_update_s_.has_value()) {
        const Scalar dt = t_now_s - *t_last_update_s_;
        if (std::isfinite(dt) && dt > 0.0) {
            cumulative_heat_ += current_flux_ * dt;
        }
    }
    t_last_update_s_ = t_now_s;
}

bool PlumeImpingementModel::is_active() const noexcept {
    if (!scheduled_.has_value()) return false;
    if (!t_last_update_s_.has_value()) return false;
    if (!std::isfinite(*t_last_update_s_)) return false;
    const PlumeImpingementEvent& evt = *scheduled_;
    if (*t_last_update_s_ < evt.t_ignition_s) return false;
    if (evt.t_end_s > 0.0 && *t_last_update_s_ > evt.t_end_s) return false;
    return true;
}

bool PlumeImpingementModel::separated_body_in_plume() const noexcept {
    return in_plume_;
}

Scalar PlumeImpingementModel::current_thermal_flux_W_m2() const noexcept {
    if (!std::isfinite(current_flux_)) return 0.0;
    return current_flux_;
}

Scalar PlumeImpingementModel::current_dynamic_pressure_Pa() const noexcept {
    if (!std::isfinite(current_pressure_)) return 0.0;
    return current_pressure_;
}

Scalar PlumeImpingementModel::cumulative_heat_load_J_m2() const noexcept {
    if (!std::isfinite(cumulative_heat_)) return 0.0;
    return cumulative_heat_;
}

bool PlumeImpingementModel::thermal_limit_exceeded() const noexcept {
    if (!scheduled_.has_value()) return false;
    if (!in_plume_) return false;
    if (!std::isfinite(current_flux_)) return false;
    return current_flux_ > scheduled_->booster_thermal_limit_W_m2;
}

Vector3 PlumeImpingementModel::plume_force_on_body_N() const noexcept {
    if (!scheduled_.has_value()) return Vector3::Zero();
    if (!in_plume_) return Vector3::Zero();
    if (!std::isfinite(current_pressure_)) return Vector3::Zero();
    if (!vec3_is_finite(axis_world_)) return Vector3::Zero();
    const Scalar magnitude =
        current_pressure_ * scheduled_->booster_exposed_area_m2;
    if (!std::isfinite(magnitude)) return Vector3::Zero();
    return axis_world_ * magnitude;
}

void PlumeImpingementModel::reset() noexcept {
    clear();
}

}  // namespace jihad::dynamics
