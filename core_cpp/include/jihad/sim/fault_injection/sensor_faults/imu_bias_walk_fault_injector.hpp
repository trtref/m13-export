// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/imu_bias_walk_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A5-IMU-BIAS-WALK-001
//
// J-FAULT.1.5 (Phase 1 sensor fault expansion, taxonomy A.5, 2026-06-06).
// Canonical home for the FAULT_TAXONOMY.yaml::A.5 imu_bias_walk fault.
// Implements IImuFaultInjector + IFaultInjector. Stateless deterministic
// linear-drift injector: from `t_now >= t_start_s` onward, six per-axis
// linear drift rates (3 accel + 3 gyro, units m/s²/s and rad/s/s) are
// multiplied by the elapsed-since-t_start to produce a growing bias
// offset that is ADDED on top of the corrupted IMU sample.
//
// Failure mode (per FAULT_TAXONOMY.yaml A.5 description): "Slow drift of
// the accelerometer or gyro bias over time ... Defeats the EKF bias-
// state stationarity assumption." A growing bias defeats any EKF whose
// process noise on the bias state is tuned for a near-stationary
// random walk; the filter is forced to either track the drift slowly
// (consuming velocity-estimate accuracy) or saturate its innovation
// gate.
//
// Model choice: this session ships the DETERMINISTIC LINEAR variant
// (drift = rate · (t_now - t_start_s)) because (a) it captures the
// same EKF stationarity defeat the taxonomy targets, (b) it keeps the
// `IImuFaultInjector::apply(sample, t_now_s)` signature stateless (no
// dt, no rng), and (c) it matches what real chip degradation looks
// like at long timescales (the Allan-variance plot of a degraded
// MEMS chip ramps up linearly past the quantisation knee — bias
// instability turns into bias drift). The true Brownian-random-walk
// variant the taxonomy mentions parenthetically is a future
// J-FAULT.1.5-BROWNIAN follow-up that would extend the sub-interface
// to take (dt, rng) — NOT in scope today.
//
// Rule #20 byte-exact contract: the apply() body is purely additive
// (no clamps, no saturation, no RNG draws). Two consecutive calls
// with the same t_now produce the same offset (deterministic given
// cfg + t_now). The existing 14 C++ sensor-fault tests + 19 Python
// tests stay byte-identical when this injector is not configured
// (default `std::nullopt` ⇒ the unique_ptr stays null ⇒ corrupt()
// skips the apply() call).

#pragma once

#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/imu_model.hpp"  // ImuBiasWalkFault + ImuSample

namespace jihad::sim::fault_injection::sensor_faults {

class ImuBiasWalkFaultInjector final : public IImuFaultInjector {
public:
    explicit ImuBiasWalkFaultInjector(
        jihad::sim::sensor_models::ImuBiasWalkFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — no latched value to clear.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Same NaN-safe gate pattern as the other 4 injectors: explicit
        // isfinite() rejects NaN-poisoned t_now (Rule #12), then the
        // window check is straightforward.
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(jihad::sim::sensor_models::ImuSample& s,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        const Scalar elapsed = t_now_s - cfg_.t_start_s;
        // Per-axis linear drift: bias_offset_axis = rate_axis · elapsed.
        // Added on top of the existing corrupted sample (the noise +
        // bias + scale + bandwidth pipeline already wrote into `s`).
        s.accel(0) += cfg_.accel_drift_x_m_s2_per_s * elapsed;
        s.accel(1) += cfg_.accel_drift_y_m_s2_per_s * elapsed;
        s.accel(2) += cfg_.accel_drift_z_m_s2_per_s * elapsed;
        s.gyro(0)  += cfg_.gyro_drift_x_rad_s_per_s * elapsed;
        s.gyro(1)  += cfg_.gyro_drift_y_rad_s_per_s * elapsed;
        s.gyro(2)  += cfg_.gyro_drift_z_rad_s_per_s * elapsed;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "imu_bias_walk";  // matches FAULT_TAXONOMY.yaml A.5::name
    }

    [[nodiscard]] std::string describe() const override {
        return "IMU bias linear drift from t=" +
               std::to_string(cfg_.t_start_s) + "s " +
               "(accel rates m/s²/s = [" +
               std::to_string(cfg_.accel_drift_x_m_s2_per_s) + ", " +
               std::to_string(cfg_.accel_drift_y_m_s2_per_s) + ", " +
               std::to_string(cfg_.accel_drift_z_m_s2_per_s) + "], " +
               "gyro rates rad/s/s = [" +
               std::to_string(cfg_.gyro_drift_x_rad_s_per_s) + ", " +
               std::to_string(cfg_.gyro_drift_y_rad_s_per_s) + ", " +
               std::to_string(cfg_.gyro_drift_z_rad_s_per_s) + "])";
    }

private:
    jihad::sim::sensor_models::ImuBiasWalkFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
