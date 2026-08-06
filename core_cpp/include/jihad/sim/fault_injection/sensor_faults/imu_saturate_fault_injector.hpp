// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/imu_saturate_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A4-IMU-SATURATE-001
//
// J-FAULT.0.4 (Phase 0 final sub-session, 2026-06-06). Canonical home
// for the FAULT_TAXONOMY.yaml::A.4 imu_saturate fault. Implements
// IImuFaultInjector + IFaultInjector. Stateless clamp injector: while
// `t_now in [t_start_s, t_end_s]`, both accel and gyro are clamped to
// the configured tactical-missile envelope.
//
// Rule #20 byte-exact contract: the apply() body is a verbatim
// transliteration of the legacy inline block at
// `core_cpp/src/sim/sensor_models/imu_model.cpp:224-234` (J-FAULT.0.4
// pre-fix). No latched state, no RNG draws — pure clamp.

#pragma once

#include <algorithm>  // std::clamp
#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"  // ImuSaturateFault + ImuSample

namespace jihad::sim::fault_injection::sensor_faults {

class ImuSaturateFaultInjector final : public IImuFaultInjector {
public:
    explicit ImuSaturateFaultInjector(
        jihad::sim::sensor_models::ImuSaturateFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — no latched value to clear.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Mirrors the legacy gate: `isfinite(t_now) && t_now in
        // [t_start_s, t_end_s]`. NaN-safe via isfinite() (Rule #12).
        return std::isfinite(t_now_s)
            && t_now_s >= cfg_.t_start_s
            && t_now_s <= cfg_.t_end_s;
    }

    void apply(jihad::sim::sensor_models::ImuSample& s,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        for (int i = 0; i < 3; ++i) {
            s.accel(i) = std::clamp(s.accel(i),
                                    -cfg_.accel_max_m_s2,
                                    cfg_.accel_max_m_s2);
            s.gyro(i)  = std::clamp(s.gyro(i),
                                    -cfg_.gyro_max_rad_s,
                                    cfg_.gyro_max_rad_s);
        }
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "imu_saturate";  // matches FAULT_TAXONOMY.yaml A.4::name
    }

    [[nodiscard]] std::string describe() const override {
        return "IMU saturation clamp on t=[" +
               std::to_string(cfg_.t_start_s) + "s, " +
               std::to_string(cfg_.t_end_s) + "s] " +
               "(accel ±" + std::to_string(cfg_.accel_max_m_s2) +
               " m/s², gyro ±" + std::to_string(cfg_.gyro_max_rad_s) +
               " rad/s)";
    }

private:
    jihad::sim::sensor_models::ImuSaturateFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
