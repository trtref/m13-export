// SPDX-License-Identifier: Apache-2.0
// jihad/sim/fault_injection/sensor_faults/gps_dropout_fault_injector.hpp
//
// CATEGORY: design_only
// @req SR-FAULT-INJECTOR-BASE-001
// @req SR-FAULT-A2-GPS-DROPOUT-001
//
// J-FAULT.0.4 (Phase 0 final sub-session, 2026-06-06). Canonical home
// for the FAULT_TAXONOMY.yaml::A.2 gps_dropout fault. Implements
// IGpsFaultInjector + IFaultInjector. Stateless window injector: while
// `t in [t_start_s, t_end_s]`, force `is_new = false` so the EKF
// wrapper treats the sample as a missed update and skips its GPS
// fusion. The cached pos/vel stay populated (the legacy
// GpsModel::sample() block already wrote them) so the next call after
// the window naturally produces a fresh fix.
//
// Rule #20 byte-exact contract: the apply() body is a verbatim
// transliteration of the legacy inline block at
// `core_cpp/src/sim/sensor_models/gps_model.cpp:138-143` (J-FAULT.0.4
// pre-fix). No latched state, no RNG draws — pure boolean flip.

#pragma once

#include <cmath>      // std::isfinite
#include <string>
#include <string_view>

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/sensor_faults/i_sensor_fault_injector.hpp"
#include "jihad/sim/sensor_models/gps_model.hpp"  // GpsDropoutFault + GpsSample

namespace jihad::sim::fault_injection::sensor_faults {

class GpsDropoutFaultInjector final : public IGpsFaultInjector {
public:
    explicit GpsDropoutFaultInjector(
        jihad::sim::sensor_models::GpsDropoutFault cfg) noexcept
        : cfg_{cfg} {}

    // Stateless — no latched value to clear.
    void reset() noexcept override {}

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s)
            && t_now_s >= cfg_.t_start_s
            && t_now_s <= cfg_.t_end_s;
    }

    void apply(jihad::sim::sensor_models::GpsSample& sample,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        sample.is_new = false;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "gps_dropout";  // matches FAULT_TAXONOMY.yaml A.2::name
    }

    [[nodiscard]] std::string describe() const override {
        return "GPS dropout window on t=[" +
               std::to_string(cfg_.t_start_s) + "s, " +
               std::to_string(cfg_.t_end_s) + "s]";
    }

private:
    jihad::sim::sensor_models::GpsDropoutFault cfg_;
};

}  // namespace jihad::sim::fault_injection::sensor_faults
