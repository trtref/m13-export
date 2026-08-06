/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/mag_model.hpp — Simulation-only attitude/mag
// corruption.
//
// (inherited from navigation.cpp; demotion plan in sensor_model_common.hpp)
//
// J-R7.9.5 — Extracted from `NoisyTruthNavigation`. Models the
// downstream effect of magnetometer noise as a small additive
// perturbation to the body→NED quaternion followed by
// renormalisation. The legacy field name `sig_quat_noise` is kept
// because the perturbation acts directly on the quaternion (the
// attitude estimate is what consumers see), not on the raw
// magnetic-field vector — that finer grained model lives in J-R7.9.6
// when we add second-order bandwidth dynamics.
//
// This is NOT the magnetometer driver. A real driver
// (`embedded/drivers/mag/<chip>/...`) reads µT samples from I2C.
//
// @req SR-SIM-SENSOR-MAG-001 (DAL B — closes design_only orphan)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/sensor_model_common.hpp"

#include <memory>   // J-FAULT.0.4 — unique_ptr to forward-declared injector
#include <optional>
#include <random>

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — forward declare the
// IMagFaultInjector so MagModel can hold a std::unique_ptr<...>
// member. Concrete header included in mag_model.cpp.
namespace jihad::sim::fault_injection::sensor_faults {
class IMagFaultInjector;
}  // namespace jihad::sim::fault_injection::sensor_faults

namespace jihad::sim::sensor_models {

/// J-SENSOR-FAULT-INJECTION — magnetometer heading-bias fault (Rule #12).
/// At `t_now >= t_start_s` a constant yaw-axis quaternion perturbation of
/// `magnitude_deg` degrees is applied to the corrupted quaternion. Models a
/// magnetic anomaly (ferrous mass nearby, soft-iron mis-calibration during
/// boost) that shows up as a sudden heading bias. No envelope on direction
/// — operator chooses the sign; ±180° caps wrap to the same heading.
struct MagAnomalyFault {
    Scalar t_start_s     = 0.0;
    Scalar magnitude_deg = 0.0;
};

struct MagConfig {
    Scalar sig_quat_noise = 5e-4;   // rad (attitude-equivalent perturbation)

    // ─────────────────────────────────────────────────────────────────
    // J-R-SENSOR-2 — Realistic body-frame magnetic-field corruption
    // (Renaudin, V., Afzal, M.H., Lachapelle, G. — "Complete Triaxis
    // Magnetometer Calibration in the Magnetic Domain", Journal of
    // Sensors, 2010). Operates on the raw magnetic-field vector (nT),
    // independent from the legacy quaternion proxy `sig_quat_noise`.
    //
    // The full sensor measurement model is:
    //
    //   m_measured = A · (m_truth + b_hard) + n_noise
    //
    // where
    //   A        = soft_iron 3x3 (per-axis scale + cross-axis coupling
    //              from local-field distortion; identity ⇒ no soft-iron).
    //   b_hard   = hard_iron_body_nt (DC bias from permanent magnets
    //              on the mount frame — steel screws, magnetised
    //              solenoids, etc; zero ⇒ no hard-iron).
    //   n_noise  = gauss_vec3(rng, sig_field_noise) — independent
    //              white field noise per axis.
    //
    // All defaults preserve the legacy `corrupt_quat` behaviour bit-
    // exact (Rule #20): `corrupt_field` is a SEPARATE method, callers
    // who never use it (i.e. the legacy NoisyTruthNavigation path)
    // see no behavioural change.
    // ─────────────────────────────────────────────────────────────────
    Matrix3 soft_iron      = Matrix3::Identity();   // dimensionless 3x3
    Vector3 hard_iron_body_nt = Vector3::Zero();   // nT, body frame
    Scalar  sig_field_noise   = 0.0;               // nT, per-axis white noise

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — heading-bias anomaly (Rule #12).
    // Default std::nullopt ⇒ identity pipeline + bit-exact RNG sequence
    // (Rule #20). When set, the corrupt_quat() overload that takes a
    // `t_now` applies a yaw rotation of `magnitude_deg` (Hamilton-
    // convention quaternion multiplication q_out = q_anomaly * q_corrupt)
    // when `t_now >= t_start_s`. The legacy single-arg overload (no
    // `t_now`) passes NaN and skips the fault entirely.
    // ─────────────────────────────────────────────────────────────────
    std::optional<MagAnomalyFault> anomaly_fault;
};

// ---------------------------------------------------------------------------
// MagModel — quaternion perturbation (legacy) + body-frame field
// distortion (J-R-SENSOR-2).
//
// `corrupt_quat(quat_truth, rng)` advances the RNG by 4 calls in
// fixed order: w, x, y, z. The output is renormalised; if the
// perturbed norm collapses below `1e-9` the original truth quaternion
// is returned (matches `NoisyTruthNavigation::update` lines 137-147).
//
// `corrupt_field(field_body_nt, rng)` applies soft-iron + hard-iron
// distortion + optional white noise. Advances RNG by 3 calls (x/y/z)
// ONLY when `sig_field_noise > 0` — otherwise it draws nothing
// (gauss() skips σ≤0), so a model with default coefficients is a
// pure pass-through. Renormalisation does NOT apply (the output is a
// magnetic-field vector in nT, not a unit quaternion).
// ---------------------------------------------------------------------------
class MagModel {
public:
    /// J-FAULT.0.4 — if `cfg.anomaly_fault` is set, the MagAnomalyFault
    /// Injector is constructed here and called by the fault-aware
    /// corrupt_quat(t_now,...) overload instead of the pre-J-FAULT.0.4
    /// inline block. Public API (legacy ctor sig, two corrupt_quat
    /// overloads, corrupt_field) preserved — Pydantic resolver +
    /// Python tests stay byte-identical.
    explicit MagModel(MagConfig cfg);

    /// J-FAULT.0.4 — out-of-line destructor for unique_ptr-to-incomplete
    /// (IMagFaultInjector). Body in mag_model.cpp.
    ~MagModel();

    /// J-FAULT.1.5 — copy DELETED (unique_ptr); move declared out-of-line.
    MagModel(const MagModel&)            = delete;
    MagModel& operator=(const MagModel&) = delete;
    MagModel(MagModel&&) noexcept;
    MagModel& operator=(MagModel&&) noexcept;

    /// Legacy single-arg overload — delegates to the fault-aware form
    /// with `t_now = NaN`, which skips the fault layer entirely (Rule
    /// #20 bit-exact for callers that never carry a time stamp).
    ///
    /// J-FAULT.0.4 — `const` qualifier DROPPED. Rationale: the
    /// fault-aware overload now delegates to an IMagFaultInjector
    /// whose apply() is non-const so future stateful mag faults
    /// (Phase 1+ hard-iron drift) can accumulate state. The legacy
    /// const claim was already misleading — corrupt_quat advances the
    /// caller-owned RNG via gauss() draws, so it was never logically
    /// const (the technical compile-time const only meant "this->cfg_
    /// isn't mutated", which is still true). No caller in the codebase
    /// treats MagModel as const (verified by grep), so this is a
    /// non-breaking change.
    Vector4 corrupt_quat(const Vector4& quat_truth,
                         std::mt19937_64& rng);

    /// J-SENSOR-FAULT-INJECTION — fault-aware overload. Runs the
    /// existing quaternion perturbation pipeline (4 RNG draws on the
    /// w/x/y/z components), then if `cfg_.anomaly_fault` is set AND
    /// `t_now >= t_start_s`, multiplies the result by a yaw-axis
    /// quaternion of `magnitude_deg`. When `t_now` is non-finite OR
    /// `anomaly_fault` is unset, this overload is bit-identical to
    /// the legacy single-arg form (Rule #20).
    ///
    /// J-FAULT.0.4 — same const-drop rationale as above.
    Vector4 corrupt_quat(const Vector4& quat_truth,
                         Scalar t_now,
                         std::mt19937_64& rng);

    /// J-R-SENSOR-2 — corrupt a body-frame mag-field vector. The
    /// returned value is `soft_iron · (truth + hard_iron_body_nt)
    /// + white_noise(sig_field_noise)`.
    Vector3 corrupt_field(const Vector3& field_body_nt_truth,
                          std::mt19937_64& rng) const;

    const MagConfig& config() const noexcept { return cfg_; }

private:
    static constexpr Scalar kQuatNormEps = 1e-9;
    MagConfig cfg_;

    // J-FAULT.0.4 — anomaly injector built lazily from
    // cfg_.anomaly_fault. Null when no fault config is set (the
    // default identity path — corrupt_quat will skip the apply()
    // call entirely and the output stays bit-identical to the
    // legacy 2-arg overload via the existing NaN gate).
    std::unique_ptr<jihad::sim::fault_injection::sensor_faults::IMagFaultInjector>
        anomaly_inj_;
};

}  // namespace jihad::sim::sensor_models
