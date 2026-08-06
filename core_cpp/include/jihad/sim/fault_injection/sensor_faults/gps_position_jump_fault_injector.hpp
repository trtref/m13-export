// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/gps_position_jump_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A6-GPS-POSITION-JUMP-001
//
// J-FAULT.1.6 (Phase 1 sub-session 2 of 4, 2026-06-06). Canonical home
// for the FAULT_TAXONOMY.yaml::A.6 gps_position_jump fault. Implements
// IGpsFaultInjector + IFaultInjector. Stateless position-offset
// injector: while `t >= t_start_s`, add a fixed NED offset
// `(delta_n_m, delta_e_m, delta_d_m)` to `sample.pos`. The velocity
// is unaffected (a real receiver computes velocity from
// carrier-phase change, not from differentiating position, so
// multipath corrupting the pseudorange typically does NOT bleed
// into vel — Stengel §11 / Misra & Enge §6).
//
// Rule #20 byte-exact contract: the apply() body is a pure additive
// offset — no RNG draws, no latched state. Bit-identical to "no
// fault" when t < t_start_s OR when all three deltas are zero.
//
// Rule #12 NaN-safe: is_active() checks std::isfinite(t_now_s) so a
// NaN time silently no-ops rather than poisoning the sample.

#pragma once

#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/gps_model.hpp"  // GpsPositionJumpFault + GpsSample

namespace jihad::sim::fault_injection::sensor_faults {

class GpsPositionJumpFaultInjector final : public IGpsFaultInjector {
public:
    explicit GpsPositionJumpFaultInjector(
        jihad::sim::sensor_models::GpsPositionJumpFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — the offset is constant for t >= t_start_s.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(jihad::sim::sensor_models::GpsSample& sample,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        // Pure additive NED offset. The velocity component of the
        // sample is intentionally untouched (see header docblock).
        sample.pos(0) += cfg_.delta_n_m;
        sample.pos(1) += cfg_.delta_e_m;
        sample.pos(2) += cfg_.delta_d_m;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "gps_position_jump";  // matches FAULT_TAXONOMY.yaml A.6::name
    }

    [[nodiscard]] std::string describe() const override {
        return "GPS position jump (multipath simulation) — at t=" +
               std::to_string(cfg_.t_start_s) + "s, add NED offset (" +
               std::to_string(cfg_.delta_n_m) + ", " +
               std::to_string(cfg_.delta_e_m) + ", " +
               std::to_string(cfg_.delta_d_m) + ") m to GPS position; " +
               "velocity unaffected. Persists until end of run.";
    }

private:
    jihad::sim::sensor_models::GpsPositionJumpFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
