// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/mag_anomaly_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A3-MAG-ANOMALY-001
//
// J-FAULT.0.4 (Phase 0 final sub-session, 2026-06-06). Canonical home
// for the FAULT_TAXONOMY.yaml::A.3 mag_anomaly fault. Implements
// IMagFaultInjector + IFaultInjector. Stateless yaw-bias injector:
// from `t_now >= t_start_s` onward, apply a constant yaw-axis
// quaternion bias the EKF observes as an anomaly in the attitude
// estimate.
//
// Hamilton convention: rotation around the body z-axis by angle θ is
// q_anomaly = [cos(θ/2), 0, 0, sin(θ/2)]. The bias is applied OUTSIDE
// the corrupted attitude (q_out = q_anomaly * q_corrupt) so the EKF
// sees a constant heading shift after t_start.
//
// Rule #20 byte-exact contract: the apply() body is a verbatim
// transliteration of the legacy inline block at
// `core_cpp/src/sim/sensor_models/mag_model.cpp:71-86` (J-FAULT.0.4
// pre-fix), including the kQuatNormEps renormalisation guard. The
// anonymous-namespace `quat_mul` helper from mag_model.cpp is
// reproduced verbatim below — same 4-by-4 expansion, same operand
// order, same Vector4 ctor argument order.

#pragma once

#include <cmath>      // std::cos, std::sin, std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/mag_model.hpp"  // MagAnomalyFault

namespace jihad::sim::fault_injection::sensor_faults {

namespace detail {

/// Hamilton-convention quaternion product q_lhs * q_rhs, both
/// [w, x, y, z]. Verbatim copy of the anonymous-namespace helper in
/// `core_cpp/src/sim/sensor_models/mag_model.cpp:20-28` — kept here so
/// the byte-identical guarantee for J-FAULT.0.4 holds at the source-
/// level, not just behaviourally (the two helpers MUST stay in sync;
/// a future maintainer who changes one MUST change both). The
/// regression suite in `test_sensor_fault_injection.cpp` catches any
/// drift.
inline Vector4 quat_mul(const Vector4& a, const Vector4& b) noexcept {
    const Scalar aw = a(0), ax = a(1), ay = a(2), az = a(3);
    const Scalar bw = b(0), bx = b(1), by = b(2), bz = b(3);
    return Vector4(
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw);
}

}  // namespace detail

class MagAnomalyFaultInjector final : public IMagFaultInjector {
public:
    explicit MagAnomalyFaultInjector(
        jihad::sim::sensor_models::MagAnomalyFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — no latched value to clear.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(Vector4& q_attitude, Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        constexpr Scalar deg_to_rad =
            Scalar{3.14159265358979323846} / Scalar{180.0};
        const Scalar half =
            cfg_.magnitude_deg * deg_to_rad * Scalar{0.5};
        const Vector4 q_anomaly(std::cos(half),
                                Scalar{0.0},
                                Scalar{0.0},
                                std::sin(half));
        const Vector4 q_biased = detail::quat_mul(q_anomaly, q_attitude);
        // Renormalise — the bias is unit, the corrupted quat is unit,
        // but Hamilton products on floats can drift in the last bit.
        // kQuatNormEps mirrors the legacy mag_model.cpp threshold; if
        // the product is pathologically small (shouldn't happen given
        // unit inputs), fall through and leave the original q_attitude
        // unchanged so downstream EKF code never gets a near-zero quat.
        const Scalar bn = q_biased.norm();
        if (bn > kQuatNormEps_) {
            q_attitude = q_biased / bn;
        }
        // else: leave q_attitude as-is (legacy behaviour — comment in
        // mag_model.cpp:85 says "Pathological — fall through to the
        // (unbiased) corrupted q").
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "mag_anomaly";  // matches FAULT_TAXONOMY.yaml A.3::name
    }

    [[nodiscard]] std::string describe() const override {
        return "Magnetometer yaw anomaly +" +
               std::to_string(cfg_.magnitude_deg) +
               " deg from t=" + std::to_string(cfg_.t_start_s) + "s";
    }

private:
    jihad::sim::sensor_models::MagAnomalyFault cfg_;
    // Renormalisation epsilon — matches the legacy kQuatNormEps in
    // mag_model.cpp. The value (1e-9) is well below any plausible
    // quaternion norm but above denormal territory.
    static constexpr Scalar kQuatNormEps_ = Scalar{1e-9};
};

}  // namespace jihad::sim::fault_injection::sensor_faults
