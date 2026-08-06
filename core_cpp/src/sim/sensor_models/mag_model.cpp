/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/mag_model.cpp — Quaternion perturbation.
//
// CATEGORY: design_only

#include "jihad/sim/sensor_models/mag_model.hpp"

#include <cmath>
#include <limits>

// J-FAULT.0.4 (Phase 0 final, 2026-06-06) — concrete injector header
// for the mag_anomaly fault. Provides the complete IMagFaultInjector
// type needed by std::unique_ptr's destructor + std::make_unique<...>.
// The injector carries its own quat_mul helper (verbatim copy of the
// anonymous-namespace helper that USED to live here pre-J-FAULT.0.4);
// the helper is no longer needed in this translation unit because the
// fault block delegates entirely to the injector apply().
#include "jihad/sim/fault_injection/sensor_faults/mag_anomaly_fault_injector.hpp"

namespace jihad::sim::sensor_models {

namespace fi_sensor = jihad::sim::fault_injection::sensor_faults;

MagModel::MagModel(MagConfig cfg) : cfg_(cfg) {
    // J-FAULT.0.4 — build the anomaly injector lazily from the config.
    // Null when cfg.anomaly_fault is unset (default identity path —
    // corrupt_quat will skip the apply() call and stay byte-identical
    // to the legacy 2-arg overload via the NaN gate).
    if (cfg_.anomaly_fault.has_value()) {
        anomaly_inj_ =
            std::make_unique<fi_sensor::MagAnomalyFaultInjector>(
                *cfg_.anomaly_fault);
    }
}

// J-FAULT.0.4 — out-of-line destructor for unique_ptr-to-incomplete-type.
MagModel::~MagModel() = default;

// J-FAULT.1.5 — out-of-line move ctor/op (same reason as the dtor).
MagModel::MagModel(MagModel&&) noexcept            = default;
MagModel& MagModel::operator=(MagModel&&) noexcept = default;

Vector4 MagModel::corrupt_quat(const Vector4& quat_truth,
                               std::mt19937_64& rng) {
    // Legacy 2-arg form — delegates with `t_now = NaN`, which skips
    // the fault layer entirely (J-SENSOR-FAULT-INJECTION Rule #20
    // bit-exact for the original NoisyTruthNavigation::update path).
    return corrupt_quat(quat_truth,
                        /*t_now=*/std::numeric_limits<Scalar>::quiet_NaN(),
                        rng);
}

Vector4 MagModel::corrupt_quat(const Vector4& quat_truth,
                               Scalar t_now,
                               std::mt19937_64& rng) {
    // PARITY: replicates `NoisyTruthNavigation::update` lines 137-147.
    // 4 sequential `gauss` calls (w, x, y, z) — NOT a `gauss_vec3` over
    // a Vector3, since the quaternion is 4-component.
    Vector4 q = quat_truth;
    q(0) += gauss(rng, cfg_.sig_quat_noise);
    q(1) += gauss(rng, cfg_.sig_quat_noise);
    q(2) += gauss(rng, cfg_.sig_quat_noise);
    q(3) += gauss(rng, cfg_.sig_quat_noise);
    const Scalar n = q.norm();
    Vector4 q_corrupt = (n > kQuatNormEps) ? Vector4(q / n) : quat_truth;

    // ─────────────────────────────────────────────────────────────────
    // J-SENSOR-FAULT-INJECTION — heading anomaly (Rule #12 adversarial).
    //
    // J-FAULT.0.4 (Phase 0 final, 2026-06-06) — delegation refactor.
    // The anomaly logic moved into MagAnomalyFaultInjector (canonical
    // home at core_cpp/include/jihad/sim/fault_injection/sensor_faults/).
    // The injector apply() is a verbatim transliteration of the pre-
    // J-FAULT.0.4 inline block, including the Hamilton quat_mul helper
    // (kept inside the injector namespace `detail`), the kQuatNormEps
    // renormalisation guard, and the pathological-norm fall-through to
    // the unbiased q_corrupt. The test_sensor_fault_injection.cpp
    // `AnomalyAddsConstantYawBiasAfterTStart` + `MagQuatBitExactBetweenOverloadsWithoutAnomaly`
    // cases are the byte-identical parity bar.
    //
    // Mutates q_corrupt in place when the fault is active; leaves it
    // unchanged otherwise (the apply() is a no-op when !is_active or
    // when the post-multiply norm is pathological).
    // ─────────────────────────────────────────────────────────────────
    if (anomaly_inj_) anomaly_inj_->apply(q_corrupt, t_now);

    return q_corrupt;
}

Vector3 MagModel::corrupt_field(const Vector3& field_body_nt_truth,
                                std::mt19937_64& rng) const {
    // J-R-SENSOR-2 — Renaudin et al. 2010 full mag-sensor model:
    //
    //   m_measured = soft_iron · (m_truth + hard_iron_body_nt) + n_noise
    //
    // Order matters: hard-iron is the DC bias added IN the same frame
    // as the truth (body frame), THEN the soft-iron matrix maps to
    // sensor frame (per-axis scale + cross-axis coupling), THEN white
    // noise is added. Identity soft-iron + zero hard-iron + zero
    // sig_field_noise ⇒ pure passthrough with ZERO RNG draws
    // (gauss_vec3 → gauss → skips σ≤0), preserving determinism for
    // callers who only opted into legacy corrupt_quat.
    const Vector3 with_hard_iron = field_body_nt_truth + cfg_.hard_iron_body_nt;
    const Vector3 mapped         = cfg_.soft_iron * with_hard_iron;
    const Vector3 noise          = gauss_vec3(rng, cfg_.sig_field_noise);
    return mapped + noise;
}

}  // namespace jihad::sim::sensor_models
