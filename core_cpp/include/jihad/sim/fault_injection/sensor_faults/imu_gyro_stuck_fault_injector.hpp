// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/imu_gyro_stuck_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A1-GYRO-STUCK-001
//
// J-FAULT.0.4 (Phase 0 final sub-session, 2026-06-06). Canonical home
// for the FAULT_TAXONOMY.yaml::A.1 gyro_stuck fault. Implements
// IImuFaultInjector + IFaultInjector. Latched-state injector: from
// `t_now >= t_start_s` onward, the named gyro axis is FROZEN at the
// value first observed when the fault window opened.
//
// Rule #20 byte-exact contract: the apply() body is a verbatim
// transliteration of the legacy inline block at
// `core_cpp/src/sim/sensor_models/imu_model.cpp:205-220` (J-FAULT.0.4
// pre-fix). The 5 C++ regression tests in
// `core_cpp/tests/test_sensor_fault_injection.cpp` are the parity bar.
//
// State machine:
//   * Construction: latched value = nullopt
//   * Window crossing (t_now >= t_start_s, latched empty): sample s.gyro
//     into latched, then write latched[axis] back over s.gyro[axis]
//   * Subsequent calls inside window: write the SAME latched[axis] back
//     (axis stays frozen — that's the whole fault)
//   * reset(): latched = nullopt (between Monte Carlo trials)
//
// Defensive axis validation: the Pydantic validator caps axis to {0,1,2}
// upstream; the inline `axis >= 0 && axis < 3` guard kept here as a
// safety net + matches the legacy behaviour exactly.

#pragma once

#include <optional>
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"  // ImuGyroStuckFault + ImuSample

namespace jihad::sim::fault_injection::sensor_faults {

class ImuGyroStuckFaultInjector final : public IImuFaultInjector {
public:
    explicit ImuGyroStuckFaultInjector(
        jihad::sim::sensor_models::ImuGyroStuckFault cfg) noexcept
        : cfg_{cfg}, stuck_gyro_truth_{std::nullopt} {}

    void reset() noexcept override {
        // J-SENSOR-FAULT-INJECTION — clear the frozen reading so the
        // next trial samples a new stuck value on its first window
        // crossing. Matches the legacy ImuModel::reset_fault_state()
        // semantics exactly.
        stuck_gyro_truth_.reset();
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Mirrors the legacy gate: `isfinite(t_now) && t_now >= t_start_s`.
        // Note the NaN-safe ordering — `t_now >= ...` is false for NaN
        // in IEEE 754 (Rule #12), so the explicit isfinite() is belt-and-
        // suspenders but matches the legacy intent.
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(jihad::sim::sensor_models::ImuSample& s,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        // Defensive — validator caps axis to {0,1,2} but we guard anyway
        // (matches the legacy `axis >= 0 && axis < 3` check verbatim).
        const int axis = cfg_.axis;
        if (axis < 0 || axis >= 3) return;
        if (!stuck_gyro_truth_.has_value()) {
            // First crossing — sample the live reading and latch.
            stuck_gyro_truth_ = s.gyro;
        }
        s.gyro(axis) = (*stuck_gyro_truth_)(axis);
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "gyro_stuck";  // matches FAULT_TAXONOMY.yaml A.1::name
    }

    [[nodiscard]] std::string describe() const override {
        return "IMU gyro stuck at first-observed value on axis " +
               std::to_string(cfg_.axis) + " from t=" +
               std::to_string(cfg_.t_start_s) + "s";
    }

    // Test/diagnostic accessor — returns the latched value if the window
    // has been entered. Useful for property tests verifying the latch
    // semantics. NOT part of the IImuFaultInjector contract.
    [[nodiscard]] const std::optional<Vector3>& latched_gyro() const noexcept {
        return stuck_gyro_truth_;
    }

private:
    jihad::sim::sensor_models::ImuGyroStuckFault cfg_;
    std::optional<Vector3> stuck_gyro_truth_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
