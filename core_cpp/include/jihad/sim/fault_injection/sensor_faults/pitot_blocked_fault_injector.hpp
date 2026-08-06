// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/pitot_blocked_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A8-PITOT-BLOCKED-001
//
// J-FAULT.1.8 (Phase 1 sub-session 4 of 4, 2026-06-06). Canonical
// home for the FAULT_TAXONOMY.yaml::A.8 pitot_blocked fault.
// Implements IPitotFaultInjector + IFaultInjector. Stateless
// FORCE-VALUE injector: while `t >= t_start_s`, the sample's
// `diff_pressure_pa` is REPLACED (not added to) with the configured
// `blocked_pressure_pa` value (default 0 = total blockage).
//
// Default value rationale: 0 Pa corresponds to total static-line
// blockage (the pitot can't sense ram pressure, the diff-pressure
// transducer reads zero). The non-zero variant simulates a static-
// port partial blockage that leaves a residual reading decoupled
// from the true dynamic pressure (e.g. an ice plug that fixes the
// reading at the moment of formation).
//
// Rule #20 byte-exact contract: the apply() body is a pure replace
// — no RNG draws, no latched state. Bit-identical to "no fault"
// when t < t_start_s.
//
// Rule #12 NaN-safe: is_active() checks std::isfinite(t_now_s) so a
// NaN time silently no-ops rather than poisoning the sample.

#pragma once

#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/pitot_model.hpp"  // PitotBlockedFault + PitotSample

namespace jihad::sim::fault_injection::sensor_faults {

class PitotBlockedFaultInjector final : public IPitotFaultInjector {
public:
    explicit PitotBlockedFaultInjector(
        jihad::sim::sensor_models::PitotBlockedFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — the blocked value is constant for t >= t_start_s.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s;
    }

    void apply(jihad::sim::sensor_models::PitotSample& sample,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        // FORCE-VALUE: replace (not add) so the true dynamic pressure
        // is fully decoupled from the published reading. The
        // operator's blocked_pressure_pa value becomes the only
        // signal the EKF airspeed channel sees.
        sample.diff_pressure_pa = cfg_.blocked_pressure_pa;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "pitot_blocked";  // matches FAULT_TAXONOMY.yaml A.8::name
    }

    [[nodiscard]] std::string describe() const override {
        return "Pitot static-line blockage — at t=" +
               std::to_string(cfg_.t_start_s) +
               "s, FORCE diff_pressure_pa = " +
               std::to_string(cfg_.blocked_pressure_pa) +
               " Pa (0 = total blockage, non-zero = partial); "
               "persists until end of run.";
    }

private:
    jihad::sim::sensor_models::PitotBlockedFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
