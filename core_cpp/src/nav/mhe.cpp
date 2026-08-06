// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-004 @req SR-PER-005
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12, J-ESTHARDEN — mirrors the EKF15 discipline):
//   - All external inputs (ImuSample / GpsMeas / Ekf15 prior) are
//     finite-checked at the add_measurement gate BEFORE the node enters the
//     horizon, so a NaN/Inf measurement can never reach the residual or the
//     projected-gradient descent (it cannot poison the descent). This is the
//     root-cause fix: the finite-check is upstream of every residual/gradient.
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - The legacy clamp_() masked a NaN with the lower bound AFTER the gradient
//     had already consumed it; that path is now unreachable because the input
//     gate rejects non-finite nodes first (the clamp only ever sees finite
//     values, so good runs are bit-for-bit unchanged — Rule #20).
//   - solve_qp_ validates the (freshly-read) Ekf15 prior used as the clamp
//     reference and falls back to the finite per-node snapshot if it has gone
//     non-finite, then guards the emitted state, so the output NavStateInternal
//     is always finite.
//   - Inline assertion density ≥ 1 per hot-path function (Holzmann Rule 5).
//   - Rejected inputs increment MheDiagnostics::rejections_total (fail-loud,
//     Rule #13) so an upstream sensor / filter fault is observable.

#include "jihad/nav/mhe.hpp"

#include <algorithm>
#include <cmath>

#include "jihad/common/assert.hpp"
#include "jihad/nav/ekf15.hpp"

namespace jihad::nav {

namespace {

// Clamp a scalar into [lo, hi] — deterministic, no branches on NaN.
inline Scalar clamp_(Scalar x, Scalar lo, Scalar hi) {
    return std::max(lo, std::min(x, hi));
}

// Convert a scalar-first quaternion [w,x,y,z] to a rotation matrix
// (body→NED).  Matches jihad::math::quaternion_to_rotation_matrix.
Matrix3 quat_to_R_(const Vector4& q) {
    const Scalar w = q(0), x = q(1), y = q(2), z = q(3);
    Matrix3 R;
    R << 1.0 - 2.0 * (y*y + z*z),   2.0 * (x*y - w*z),         2.0 * (x*z + w*y),
         2.0 * (x*y + w*z),         1.0 - 2.0 * (x*x + z*z),   2.0 * (y*z - w*x),
         2.0 * (x*z - w*y),         2.0 * (y*z + w*x),         1.0 - 2.0 * (x*x + y*y);
    return R;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction
// ---------------------------------------------------------------------------
Mhe::Mhe(MheConfig cfg) : cfg_(std::move(cfg)) {
    if (cfg_.horizon_length < 2) cfg_.horizon_length = 2;
}

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
void Mhe::initialize() {
    horizon_.clear();
    diag_ = {};
}

void Mhe::set_horizon_length(int n) {
    cfg_.horizon_length = std::max(2, n);
    horizon_.clear();
}

void Mhe::set_physical_bounds(const MhePhysicalBounds& b) {
    cfg_.bounds = b;
}

void Mhe::set_prior_source(const Ekf15* eskf) {
    prior_ = eskf;
}

// ---------------------------------------------------------------------------
// Fill prior from Ekf15 (or fallback zeros/identity).
// ---------------------------------------------------------------------------
void Mhe::fill_prior_(MheHorizonNode& node) const {
    if (prior_) {
        const NavStateInternal& s = prior_->state();
        node.position = s.pos_ned;
        node.velocity = s.vel_ned;
        node.attitude = s.quat_body_to_ned;
    } else {
        node.position = Vector3::Zero();
        node.velocity = Vector3::Zero();
        node.attitude = Vector4(1, 0, 0, 0);
    }
}

// ---------------------------------------------------------------------------
// Add measurement
// ---------------------------------------------------------------------------
void Mhe::add_measurement(const ImuSample& imu,
                          Scalar dt,
                          const GpsMeas* gps) {
    JIHAD_ASSERT(cfg_.horizon_length >= 2);  // ctor invariant (Holzmann R5)

    // Rule #12 (root-cause): reject malformed inputs at the gate so a NaN/Inf
    // can never enter the horizon and poison the projected-gradient descent.
    // The finite-check here runs BEFORE any residual/gradient — those only ever
    // touch horizon nodes, all of which are now finite by construction.
    // `!isfinite(dt)` (not `dt > 0`) so a NaN dt is rejected, not accepted via
    // the IEEE-754 `NaN > 0 == false` slip.
    if (!std::isfinite(dt) ||
        !imu.accel_m_s2.allFinite() ||
        !imu.gyro_rad_s.allFinite() ||
        (gps != nullptr &&
         (!gps->pos_ned.allFinite() || !gps->vel_ned.allFinite()))) {
        ++diag_.rejections_total;
        return;
    }

    MheHorizonNode node;
    node.dt = dt;
    fill_prior_(node);

    // Rule #12: the prior copied from the Ekf15 source can itself be non-finite
    // if an upstream filter diverged. Reject the node so the horizon stays
    // clean rather than smoothing around a NaN prior.
    if (!node.position.allFinite() || !node.velocity.allFinite() ||
        !node.attitude.allFinite()) {
        ++diag_.rejections_total;
        return;
    }

    node.accel_body = imu.accel_m_s2;
    node.gyro_body  = imu.gyro_rad_s;

    if (gps != nullptr) {
        node.has_gps      = true;
        node.gps_position = gps->pos_ned;
        node.gps_velocity = gps->vel_ned;
    } else {
        node.has_gps = false;
    }

    horizon_.push_back(node);
    while (static_cast<int>(horizon_.size()) > cfg_.horizon_length) {
        horizon_.pop_front();
    }
}

// ---------------------------------------------------------------------------
// Estimate (entry point)
// ---------------------------------------------------------------------------
void Mhe::estimate(NavStateInternal& out) {
    JIHAD_ASSERT(cfg_.horizon_length >= 2);  // ctor invariant (Holzmann R5)
    diag_.horizon_size = static_cast<int>(horizon_.size());

    if (horizon_.empty()) {
        // No data — return prior if available, else a zeroed state.
        if (prior_) {
            out = prior_->state();
        } else {
            out = NavStateInternal{};
        }
        diag_.last_iterations   = 0;
        diag_.last_max_gradient = 0.0;
        diag_.converged         = true;
        return;
    }

    if (horizon_.size() < 2) {
        const MheHorizonNode& latest = horizon_.back();
        out.pos_ned          = latest.position;
        out.vel_ned          = latest.velocity;
        out.quat_body_to_ned = latest.attitude;
        diag_.last_iterations   = 0;
        diag_.last_max_gradient = 0.0;
        diag_.converged         = true;
        return;
    }

    solve_qp_(out);
}

// ---------------------------------------------------------------------------
// Solve QP via projected gradient descent (matches legacy algorithm).
// ---------------------------------------------------------------------------
void Mhe::solve_qp_(NavStateInternal& out) {
    const int N = static_cast<int>(horizon_.size());
    JIHAD_ASSERT(N >= 2);  // estimate() guarantees this branch (Holzmann R5)

    // Snapshot of the initial (prior) pos/vel for the prior-penalty term.
    // These are the priors that came from the Ekf15 at add_measurement time.
    std::vector<Vector3> prior_pos(N);
    std::vector<Vector3> prior_vel(N);
    for (int k = 0; k < N; ++k) {
        prior_pos[k] = horizon_[k].position;
        prior_vel[k] = horizon_[k].velocity;
    }

    // Reference position for the pos-deviation feasibility clamp.
    // Same convention as legacy: clamp around the *current* Ekf15 prior
    // (or around node.position if no prior source).
    Vector3 ref_pos = Vector3::Zero();
    bool have_ref = false;
    if (prior_) {
        // Rule #12: the prior is read FRESH here (the Ekf15 may have updated
        // since add_measurement). If it has gone non-finite, do NOT use it as
        // the clamp centre — fall back to the per-node finite snapshot below
        // (have_ref stays false) so the feasibility clamp stays well-defined.
        const Vector3 rp = prior_->state().pos_ned;
        if (rp.allFinite()) {
            ref_pos = rp;
            have_ref = true;
        }
    }

    diag_.converged = false;
    diag_.last_iterations = 0;

    Scalar max_grad = 0.0;
    for (int iter = 0; iter < cfg_.max_iterations; ++iter) {
        max_grad = 0.0;

        for (int k = 0; k < N; ++k) {
            Vector3 grad_pos = Vector3::Zero();
            Vector3 grad_vel = Vector3::Zero();

            // Prior term: w_prior * (x_k - x_k_prior).
            grad_pos += cfg_.w_prior * (horizon_[k].position - prior_pos[k]);
            grad_vel += cfg_.w_prior * (horizon_[k].velocity - prior_vel[k]);

            // Process-model term (k > 0): x_k should track f(x_{k-1}).
            if (k > 0) {
                const Vector3 r_pos = residual_pos_(horizon_[k-1], horizon_[k]);
                const Vector3 r_vel = residual_vel_(horizon_[k-1], horizon_[k]);

                grad_pos += cfg_.w_process * r_pos;
                grad_vel += cfg_.w_process * r_vel;

                // Back-propagate to prev node (matches legacy behavior:
                // update x_{k-1} with a half-gradient step in the opposite
                // direction).
                horizon_[k-1].position -= cfg_.gradient_step * cfg_.w_process * (-r_pos);
                horizon_[k-1].velocity -= cfg_.gradient_step * cfg_.w_process * (-r_vel);
            }

            // Measurement term (GPS only, pos+vel).
            if (horizon_[k].has_gps) {
                grad_pos += cfg_.w_measurement * (horizon_[k].position - horizon_[k].gps_position);
                grad_vel += cfg_.w_measurement * (horizon_[k].velocity - horizon_[k].gps_velocity);
            }

            // Gradient-descent step.
            horizon_[k].position -= cfg_.gradient_step * grad_pos;
            horizon_[k].velocity -= cfg_.gradient_step * grad_vel;

            // Track convergence norm (∞-norm).
            max_grad = std::max(max_grad, grad_pos.lpNorm<Eigen::Infinity>());
            max_grad = std::max(max_grad, grad_vel.lpNorm<Eigen::Infinity>());

            // Project onto feasible set.
            const Vector3 ref = have_ref ? ref_pos : prior_pos[k];
            project_feasible_(horizon_[k], ref);
        }

        diag_.last_iterations = iter + 1;
        diag_.last_max_gradient = max_grad;

        if (max_grad < cfg_.gradient_tol) {
            diag_.converged = true;
            break;
        }
    }

    const MheHorizonNode& latest = horizon_.back();
    out.pos_ned          = latest.position;
    out.vel_ned          = latest.velocity;
    out.quat_body_to_ned = latest.attitude;  // attitude passthrough (prior)

    // Rule #12 / Rule #13: finite-output guard. With a finite horizon (input
    // gate) and finite feasibility bounds this never fires on a valid run
    // (bit-exact, Rule #20); it only catches a pathological clamp config that
    // let the descent overflow. Fall back to the finite per-node snapshot.
    if (!out.pos_ned.allFinite() || !out.vel_ned.allFinite() ||
        !out.quat_body_to_ned.allFinite()) {
        out.pos_ned          = prior_pos.back();
        out.vel_ned          = prior_vel.back();
        out.quat_body_to_ned = Vector4(1, 0, 0, 0);
        ++diag_.rejections_total;
    }

    if (prior_) {
        // Only adopt the prior's bias / time when finite — an upstream
        // divergence must not leak a NaN bias into the smoothed output.
        const NavStateInternal& ps = prior_->state();
        if (ps.gyro_bias.allFinite())  out.gyro_bias  = ps.gyro_bias;
        if (ps.accel_bias.allFinite()) out.accel_bias = ps.accel_bias;
        if (std::isfinite(ps.t))       out.t          = ps.t;
    }

    JIHAD_ASSERT(out.pos_ned.allFinite() && out.vel_ned.allFinite());  // post (R5)
}

// ---------------------------------------------------------------------------
// Feasibility projection
// ---------------------------------------------------------------------------
void Mhe::project_feasible_(MheHorizonNode& node, const Vector3& prior_pos) const {
    // Holzmann R5 / Rule #12: solve_qp_ guarantees the clamp centre is finite
    // (validated fresh prior, else the finite per-node snapshot) so the clamp
    // interval [prior±dev] is always well-defined.
    JIHAD_ASSERT(prior_pos.allFinite());
    const MhePhysicalBounds& b = cfg_.bounds;

    // Position: clamp deviation from prior (pointwise per axis).
    for (int i = 0; i < 3; ++i) {
        node.position(i) = clamp_(
            node.position(i),
            prior_pos(i) - b.max_position_dev(i),
            prior_pos(i) + b.max_position_dev(i));
    }
    // Velocity: absolute clamp.
    for (int i = 0; i < 3; ++i) {
        node.velocity(i) = clamp_(
            node.velocity(i), -b.max_velocity(i), b.max_velocity(i));
    }
    // Gyro / accel (proxy for attitude rate and specific-force).
    for (int i = 0; i < 3; ++i) {
        node.gyro_body(i) = clamp_(
            node.gyro_body(i), -b.max_angular_rate(i), b.max_angular_rate(i));
        node.accel_body(i) = clamp_(
            node.accel_body(i), -b.max_accel(i), b.max_accel(i));
    }
}

// ---------------------------------------------------------------------------
// Process residuals (constant-accel kinematic model in NED).
// ---------------------------------------------------------------------------
Vector3 Mhe::residual_pos_(const MheHorizonNode& prev,
                           const MheHorizonNode& curr) const {
    JIHAD_ASSERT(std::isfinite(prev.dt));  // dt validated at the input gate (R5)
    const Matrix3 R = quat_to_R_(prev.attitude);
    const Vector3 predicted =
        prev.position
        + prev.velocity * prev.dt
        + 0.5 * R * prev.accel_body * prev.dt * prev.dt;
    return curr.position - predicted;
}

Vector3 Mhe::residual_vel_(const MheHorizonNode& prev,
                           const MheHorizonNode& curr) const {
    JIHAD_ASSERT(std::isfinite(prev.dt));  // dt validated at the input gate (R5)
    const Matrix3 R = quat_to_R_(prev.attitude);
    // NED gravity is +down (positive Z). Legacy used a z-up convention with
    // negative sign; we unify on NED z-down here.
    const Vector3 predicted =
        prev.velocity
        + R * prev.accel_body * prev.dt
        + cfg_.gravity_ned * prev.dt;
    return curr.velocity - predicted;
}

}  // namespace jihad::nav
