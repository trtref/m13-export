/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/gps_model.cpp — GPS corruption implementation.
//
// CATEGORY: design_only

#include "jihad/sim/sensor_models/gps_model.hpp"

#include <cmath>

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — concrete injector header
// for the gps_dropout fault. Provides the complete IGpsFaultInjector
// type needed by std::unique_ptr's destructor + std::make_unique<...>
// in the GpsModel ctor.
#include "jihad/sim/fault_injection/sensor_faults/gps_dropout_fault_injector.hpp"

// J-FAULT.1.6 (Phase 1 sub-session 2 of 4, 2026-06-06) — concrete
// injector header for the gps_position_jump fault. Same unique_ptr-
// to-complete-type rationale as gps_dropout above.
#include "jihad/sim/fault_injection/sensor_faults/gps_position_jump_fault_injector.hpp"

namespace jihad::sim::sensor_models {

namespace fi_sensor = jihad::sim::fault_injection::sensor_faults;

namespace {

// Rotate a body-frame vector into NED using the Hamilton-convention
// quaternion q = [w, x, y, z] that represents body → NED rotation
// (matching `core_cpp/src/gnc/navigation.cpp:653-664` and the
// jihad/math/quaternion.hpp convention).
//
// Rule #12 NaN-safe: when the quaternion is degenerate (norm < eps)
// the rotation is not well-defined; we return the input UNROTATED
// rather than poisoning the output with NaN.
inline Vector3 rotate_body_to_ned(const Vector4& q,
                                  const Vector3& v_body) noexcept {
    const Scalar n2 = q(0) * q(0) + q(1) * q(1) + q(2) * q(2) + q(3) * q(3);
    if (!(std::isfinite(n2) && n2 > Scalar{1e-18})) {
        return v_body;  // degenerate / NaN attitude → identity rotation
    }
    // Normalise to keep numerical drift from inflating the rotated vector;
    // does NOT change RNG order — this happens before any noise draws.
    const Scalar inv_n = Scalar{1.0} / std::sqrt(n2);
    const Scalar w = q(0) * inv_n;
    const Scalar x = q(1) * inv_n;
    const Scalar y = q(2) * inv_n;
    const Scalar z = q(3) * inv_n;
    // R_body_to_ned standard form (Hamilton, w first); transpose of the
    // R_ned_to_body block used by the EKF22 mag synthesis path.
    const Scalar vx = v_body(0), vy = v_body(1), vz = v_body(2);
    return Vector3(
        (Scalar{1.0} - Scalar{2.0} * (y * y + z * z)) * vx
            + Scalar{2.0} * (x * y - w * z) * vy
            + Scalar{2.0} * (x * z + w * y) * vz,
        Scalar{2.0} * (x * y + w * z) * vx
            + (Scalar{1.0} - Scalar{2.0} * (x * x + z * z)) * vy
            + Scalar{2.0} * (y * z - w * x) * vz,
        Scalar{2.0} * (x * z - w * y) * vx
            + Scalar{2.0} * (y * z + w * x) * vy
            + (Scalar{1.0} - Scalar{2.0} * (x * x + y * y)) * vz);
}

}  // namespace

GpsModel::GpsModel(GpsConfig cfg) : cfg_(cfg) {
    period_ = (cfg_.update_hz > 0.0) ? (1.0 / cfg_.update_hz) : 0.0;
    // J-FAULT.0.4 — build the dropout injector lazily from the config.
    // Null when cfg.dropout_fault is unset (default identity path —
    // sample() will skip the apply() call entirely).
    if (cfg_.dropout_fault.has_value()) {
        dropout_inj_ =
            std::make_unique<fi_sensor::GpsDropoutFaultInjector>(
                *cfg_.dropout_fault);
    }
    // J-FAULT.1.6 — position-jump injector built lazily from the
    // config. Same null-by-default contract — Rule #20 bit-exact when
    // the operator hasn't authored a position_jump_fault block.
    if (cfg_.position_jump_fault.has_value()) {
        position_jump_inj_ =
            std::make_unique<fi_sensor::GpsPositionJumpFaultInjector>(
                *cfg_.position_jump_fault);
    }
}

// J-FAULT.0.4 — out-of-line destructor for unique_ptr-to-incomplete-type.
GpsModel::~GpsModel() = default;

// J-FAULT.1.5 — out-of-line move ctor/op (same reason as the dtor).
GpsModel::GpsModel(GpsModel&&) noexcept            = default;
GpsModel& GpsModel::operator=(GpsModel&&) noexcept = default;

void GpsModel::reset() {
    last_t_.reset();
    last_pos_.reset();
    last_vel_.reset();
    // J-FAULT.0.4 — forward to dropout injector reset(). Stateless
    // today (no-op), but the call site is preserved for Phase 1+
    // stateful GPS faults (multipath, spoofing, ionospheric error).
    if (dropout_inj_) dropout_inj_->reset();
    // J-FAULT.1.6 — forward to position-jump injector reset(). Same
    // stateless contract today (the offset is constant for
    // t >= t_start_s); call site preserved for any future GPS jump
    // variants that need latched state (e.g. ramped jumps).
    if (position_jump_inj_) position_jump_inj_->reset();
}

// Legacy 4-arg overload — delegates to the lever-arm overload with
// identity attitude + zero body rate. When `lever_arm_body_m == 0`
// (the default), the two extra terms vanish identically, so the RNG
// call sequence and output are bit-exact identical to the J-R7.9.5
// implementation (Rule #20).
GpsSample GpsModel::sample(Scalar t,
                           const Vector3& pos_truth,
                           const Vector3& vel_truth,
                           std::mt19937_64& rng) {
    return sample(t, pos_truth, vel_truth, IdentityQuat(), Vector3::Zero(), rng);
}

GpsSample GpsModel::sample(Scalar t,
                           const Vector3& pos_truth,
                           const Vector3& vel_truth,
                           const Vector4& quat_body_to_ned,
                           const Vector3& omega_body,
                           std::mt19937_64& rng) {
    GpsSample out;
    // PARITY: replicates `NoisyTruthNavigation::update` lines 121-134.
    if (period_ > 0.0 && last_t_.has_value() &&
        (t - *last_t_) < period_) {
        // Rate-gated: re-emit the last sample. No RNG calls, no
        // lever-arm recomputation (cached value already includes the
        // arm at sample-grab time).
        out.pos = last_pos_.value_or(Vector3(pos_truth));
        out.vel = last_vel_.value_or(Vector3(vel_truth));
        out.is_new = false;
        return out;
    }

    // J-R-SENSOR-2 — lever-arm correction (Stengel §11). When the
    // antenna sits on a moment arm from the CG it observes:
    //   p_gps = p_cg + R · r_arm
    //   v_gps = v_cg + R · (ω × r_arm)
    // Both terms are zero when `lever_arm_body_m == 0` (legacy default)
    // and so do not perturb the RNG / output (Rule #20 bit-exact).
    Vector3 pos_off = Vector3::Zero();
    Vector3 vel_off = Vector3::Zero();
    const bool has_lever_arm = !(cfg_.lever_arm_body_m.isZero(Scalar{0}));
    if (has_lever_arm) {
        pos_off = rotate_body_to_ned(quat_body_to_ned, cfg_.lever_arm_body_m);
        const Vector3 v_arm_body = omega_body.cross(cfg_.lever_arm_body_m);
        vel_off = rotate_body_to_ned(quat_body_to_ned, v_arm_body);
    }

    // Fresh sample — advances RNG by 6 calls (pos.x, pos.y, pos.z,
    // vel.x, vel.y, vel.z) in that exact order. The RNG sequence
    // is unchanged from the J-R7.9.5 implementation when the lever
    // arm is zero (Rule #20).
    out.pos = pos_truth + pos_off + gauss_vec3(rng, cfg_.sig_pos_noise);
    out.vel = vel_truth + vel_off + gauss_vec3(rng, cfg_.sig_vel_noise);
    out.is_new = true;

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-CALIB-WIRE — GPS measurement latency (first-order lag).
    // A fix received now describes the position τ seconds ago (PVT
    // solution + transport delay). To first order the reported position
    // lags the truth by the along-track distance travelled during τ:
    //   p_reported = p(t − τ) ≈ p(t) − v·τ.
    // Deterministic (no RNG draw), applied AFTER the noise draws so the
    // RNG sequence is bit-exact preserved, and BEFORE caching so a rate-
    // gated re-emit holds the same lagged fix (matches a real receiver
    // holding its last solution between updates). Default latency_s = 0
    // ⇒ no lag (Rule #20 bit-exact). Velocity is unlagged: a first-order
    // GPS-delay model corrupts the POSITION solution, not the Doppler
    // velocity (which the receiver derives from carrier phase — near
    // delay-free). @req SR-SNS-GPS-LATENCY-001
    // ─────────────────────────────────────────────────────────────────
    if (cfg_.latency_s > Scalar{0}) {
        out.pos -= vel_truth * cfg_.latency_s;
    }

    last_t_   = t;
    last_pos_ = out.pos;
    last_vel_ = out.vel;

    // ─────────────────────────────────────────────────────────────────
    // J-FAULT.1.6 — position-jump fault (multipath, Rule #12).
    //
    // Runs BEFORE the dropout injector to match the physical signal
    // path: multipath corrupts the pseudorange BEFORE any downstream
    // chi² / SNR gate decides whether to publish the fix. If both
    // faults are armed in overlapping windows, the jump first shifts
    // `out.pos` by the configured NED offset, then dropout flips
    // `out.is_new = false` so the EKF wrapper rejects the (already-
    // corrupted) sample. Operator gets: jump-alone (no window),
    // dropout-alone (sample suppressed, no corruption visible to EKF),
    // or jump-in-window (corrupted sample suppressed before fusion).
    //
    // The cached `last_pos_` is the CLEAN value (pre-jump), so the
    // next call after t_start_s with no jump configured would emit
    // a clean fix — matches the semantic that the jump is a per-
    // sample injection, not a persistent corruption of state.
    //
    // Rule #20: when no jump_fault is set, position_jump_inj_ is
    // null and this branch is a single null-check overhead — byte-
    // identical output to the pre-J-FAULT.1.6 implementation.
    // ─────────────────────────────────────────────────────────────────
    if (position_jump_inj_) position_jump_inj_->apply(out, t);

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — dropout window (Rule #12 adversarial).
    //
    // J-FAULT.0.4 (Phase 0 final, 2026-06-06) — delegation refactor.
    // The dropout logic moved into GpsDropoutFaultInjector (CATEGORY:
    // design_only, canonical home at
    // core_cpp/include/jihad/sim/fault_injection/sensor_faults/).
    // The injector apply() is byte-identical to the pre-J-FAULT.0.4
    // inline block (Rule #20 bit-exact preserved by construction —
    // the existing test_sensor_fault_injection.cpp `DropoutMakesIsNewFalseInWindow`
    // + `GpsBitExactWithoutDropout` cases are the parity bar).
    //
    // The cached `last_*` values stay populated (we already wrote
    // them above) so the next call after the window naturally produces
    // a fresh fix. RNG sequence preserved (apply() never draws).
    // ─────────────────────────────────────────────────────────────────
    if (dropout_inj_) dropout_inj_->apply(out, t);

    return out;
}

}  // namespace jihad::sim::sensor_models
