// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/baro_drift_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A7-BARO-DRIFT-001
//
// J-FAULT.1.7 (Phase 1 sub-session 3 of 4, 2026-06-06). Canonical
// home for the FAULT_TAXONOMY.yaml::A.7 baro_drift fault. Implements
// IBaroFaultInjector + IFaultInjector. Stateless linear-drift
// injector: while `t >= t_start_s`, adds
//   `pressure_drift_pa_per_s · (t_now - t_start_s)`  to sample.pressure_pa
//   `altitude_drift_m_per_s  · (t_now - t_start_s)`  to sample.altitude_m
//
// The two rates are independent so the operator can simulate either
// (a) a drifting pressure transducer (pressure_drift only) — the
// realistic chip-degradation case where the EKF inverts the bias
// along with its atmosphere model, or (b) a corrupted altitude
// estimate (altitude_drift only) — useful for testing EKF altitude-
// channel chi² gates in isolation.
//
// Rule #20 byte-exact contract: the apply() body is a pure additive
// scalar offset on two fields — no RNG draws, no latched state.
// Bit-identical to "no fault" when t < t_start_s OR when both
// drift rates are zero (latter is rejected at the Pydantic
// boundary by `_at_least_one_rate_nonzero` per Rule #13 mirror).
//
// Rule #12 NaN-safe: is_active() checks std::isfinite(t_now_s) so a
// NaN time silently no-ops rather than poisoning the sample.

#pragma once

#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/baro_model.hpp"  // BaroDriftFault + BaroSample

namespace jihad::sim::fault_injection::sensor_faults {

class BaroDriftFaultInjector final : public IBaroFaultInjector {
public:
    explicit BaroDriftFaultInjector(
        jihad::sim::sensor_models::BaroDriftFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — the drift is a deterministic function of (t, cfg).
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(jihad::sim::sensor_models::BaroSample& sample,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        const Scalar dt = t_now_s - cfg_.t_start_s;
        sample.pressure_pa += cfg_.pressure_drift_pa_per_s * dt;
        sample.altitude_m  += cfg_.altitude_drift_m_per_s  * dt;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "baro_drift";  // matches FAULT_TAXONOMY.yaml A.7::name
    }

    [[nodiscard]] std::string describe() const override {
        return "Barometer linear drift — at t=" +
               std::to_string(cfg_.t_start_s) +
               "s, add (pressure_drift=" +
               std::to_string(cfg_.pressure_drift_pa_per_s) +
               " Pa/s, altitude_drift=" +
               std::to_string(cfg_.altitude_drift_m_per_s) +
               " m/s) · (t - t_start_s) to baro sample; persists until "
               "end of run.";
    }

private:
    jihad::sim::sensor_models::BaroDriftFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
