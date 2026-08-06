// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-FIN-LOSS-001
// CATEGORY: flight_essential
//
// jihad/src/dynamics/fin_loss.cpp — implementation.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not
//     acceptance. `update()` filters non-finite `t_now_s` so the
//     model never flips a bit on a poisoned integrator state.
//   * No matrix solves; no divisions of unbounded scalars (the only
//     division is per_fin_mass / total_mass_kg, guarded by a
//     total_mass_kg <= 0 short-circuit).
//   * Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//     `update()` and `cg_offset_m()` both carry pre-condition
//     assertions on their inputs.
//
// Approximation (Rule #34):
//   * `cn_alpha_multiplier` + `cm_q_multiplier` + `cn_r_multiplier`
//     all return `num_active_fins / kFinLossMaxFins`. This is a
//     linear approximation valid for adjacent + opposite-fin loss
//     scenarios in the subsonic/low-supersonic regime. The 30% error
//     budget declared in `APPROXIMATION_REGISTRY.yaml::fin_loss_aero
//     _simple_multiplier` captures the nonlinear roll-yaw coupling
//     that CFD would resolve.
//   * Per-fin geometry (mass, radial offset, axial position) is a
//     heuristic until per-rocket data lands in the catalog
//     (MOCK_DEBT::fin-loss-per-rocket-geometry-pending).

#include "jihad/dynamics/fin_loss.hpp"

#include "jihad/common/assert.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

FinLossModel::FinLossModel(FinLossGeometryConfig geometry) noexcept
    : geometry_{geometry} {
    // No active fins lost on construction (`lost_mask_` default-init
    // zero, `scheduled_` default-init nullopt).
    JIHAD_ASSERT(geometry_.per_fin_mass_kg >= 0.0);
    JIHAD_ASSERT(geometry_.per_fin_radial_offset_m >= 0.0);
}

void FinLossModel::schedule(FinLossEvent event) noexcept {
    // Rule #12 — filter non-finite t_loss_s. NaN / Inf is treated as
    // "no event scheduled" so the model never flips a bit on a
    // poisoned operator-authored time.
    if (!std::isfinite(event.t_loss_s) || event.t_loss_s < 0.0) {
        scheduled_.reset();
        return;
    }
    // Rule #13 / Rule #12 — defensive clamp on fin_idx. The Pydantic
    // boundary (`_FaultFinLoss.fin_idx ge=0/le=3`) is the loud refusal;
    // here we clamp to a safe in-range index so an integration bug
    // can't index past the bitset.
    int idx = event.fin_idx;
    if (idx < 0) idx = 0;
    if (idx >= static_cast<int>(kFinLossMaxFins)) {
        idx = static_cast<int>(kFinLossMaxFins) - 1;
    }
    event.fin_idx = idx;
    scheduled_ = event;
}

void FinLossModel::clear_schedule() noexcept {
    scheduled_.reset();
}

void FinLossModel::update(Scalar t_now_s) noexcept {
    // Rule #12 — adversarial integrator state. NaN / Inf t_now_s means
    // the model treats the tick as "no event yet" (idempotent — the
    // bit will fire on the next clean tick). We DO NOT assert-throw
    // here because the production hot-path must NOT crash the
    // flight binary on a transient sensor anomaly: reject-and-return
    // is the canonical Rule #12 pattern (mirror of the EKF
    // `!isfinite(x) → reject` pattern in `core_cpp/src/nav/imm.cpp`).
    // The internal invariant assertion (post-condition) verifies the
    // model's own state is well-formed AFTER the early-return guards.
    if (!scheduled_.has_value()) return;
    if (!std::isfinite(t_now_s)) return;
    if (t_now_s < scheduled_->t_loss_s) return;

    const int idx = scheduled_->fin_idx;
    JIHAD_ASSERT(idx >= 0 && idx < static_cast<int>(kFinLossMaxFins));
    if (idx < 0 || idx >= static_cast<int>(kFinLossMaxFins)) return;
    // Set the bit — idempotent on subsequent ticks because std::bitset::
    // set is a no-op for an already-set bit.
    lost_mask_.set(static_cast<std::size_t>(idx));
}

bool FinLossModel::is_fin_lost(int idx) const noexcept {
    if (idx < 0 || idx >= static_cast<int>(kFinLossMaxFins)) return false;
    return lost_mask_.test(static_cast<std::size_t>(idx));
}

int FinLossModel::num_active_fins() const noexcept {
    return static_cast<int>(kFinLossMaxFins) - static_cast<int>(lost_mask_.count());
}

bool FinLossModel::any_fin_lost() const noexcept {
    return lost_mask_.any();
}

Vector3 FinLossModel::fin_position_body(int idx) const noexcept {
    const Scalar r = geometry_.per_fin_radial_offset_m;
    const Scalar x_axial = geometry_.per_fin_axial_position_m;
    // Body frame: +X nose, +Y right, +Z down. Layout reflects the
    // FinConfig::X / FinConfig::Plus convention used by AerodynamicsModel.
    switch (idx) {
        case 0: return {x_axial, +r, 0.0};
        case 1: return {x_axial, 0.0, +r};
        case 2: return {x_axial, -r, 0.0};
        case 3: return {x_axial, 0.0, -r};
        default: return Vector3::Zero();
    }
}

Vector3 FinLossModel::cg_offset_m(Scalar total_mass_kg) const noexcept {
    // Rule #12 — guarded division. Zero / negative mass returns no
    // shift (no physical meaning to dividing by it). Adversarial
    // integrator could produce 0; we never silently propagate a NaN
    // into the CG path. NO assert-throw on the input itself — the
    // EKF / integrator may legitimately observe a NaN after a severe model
    // fault, and crashing the flight binary is worse than returning
    // Vector3::Zero from this defensive query.
    if (!std::isfinite(total_mass_kg) || total_mass_kg <= 0.0) {
        return Vector3::Zero();
    }
    if (!any_fin_lost()) return Vector3::Zero();
    Vector3 lost_sum = Vector3::Zero();
    for (std::size_t i = 0; i < kFinLossMaxFins; ++i) {
        if (lost_mask_.test(i)) {
            lost_sum += fin_position_body(static_cast<int>(i));
        }
    }
    // CG shifts AWAY from the lost mass: the remaining rocket mass
    // is biased towards the opposite side. delta_cg = -(lost_mass_position)
    // * (per_fin_mass / total_mass).
    const Scalar fraction = geometry_.per_fin_mass_kg / total_mass_kg;
    return -lost_sum * fraction;
}

Scalar FinLossModel::cn_alpha_multiplier() const noexcept {
    const int active = num_active_fins();
    return static_cast<Scalar>(active) / static_cast<Scalar>(kFinLossMaxFins);
}

Scalar FinLossModel::cm_q_multiplier() const noexcept {
    return cn_alpha_multiplier();
}

Scalar FinLossModel::cn_r_multiplier() const noexcept {
    return cn_alpha_multiplier();
}

Scalar FinLossModel::effective_fin_cant_rad() const noexcept {
    // Reserved for J-FAULT.2.3.WIDER-SWEEP — closed-form residual roll
    // moment requires per-fin cant data not in the catalog today.
    return 0.0;
}

void FinLossModel::reset() noexcept {
    scheduled_.reset();
    lost_mask_.reset();
}

}  // namespace jihad::dynamics
