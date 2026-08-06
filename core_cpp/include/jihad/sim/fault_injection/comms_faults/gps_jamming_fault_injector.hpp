// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-GPS-JAM-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/gps_jamming_fault_injector.hpp
//
// F.5 gps_jamming — J-FAULT.7.5 (Phase 7, 2026-06-07).
//
// Simulates a GPS signal-blocking event: during the operator-defined
// window `[t_start_s, t_end_s]` GPS degrades to "no fix" — the
// navigation backend's GPS update reads `is_gps_jammed(t) == true`
// and skips the measurement entirely. Tests whether the EKF survives
// extended GPS outages via dead-reckoning + barometric/IMU fusion.
//
// Observable behaviour (this layer):
//   * `apply_window(t)` returns true when GPS is jammed for this tick.
//   * `is_gps_jammed(t)` exposes the same state as a const accessor;
//     the navigation backend's GPS-update gate reads this hook.
//
// `jamming_strength` field:
//   * TODAY a flag (≥ 0.5 → fully jammed, < 0.5 → not jammed). The
//     `apply_window` predicate returns true ONLY when both
//     `is_active(t)` AND `jamming_strength >= 0.5`.
//   * RESERVED for future progressive degradation (e.g.
//     `jamming_strength = 0.7` ⇒ 70% of GPS measurements rejected,
//     30% pass through but with inflated covariance). The wider
//     sweep would extend the GPS update gate to consume a per-tick
//     probability rather than a binary flag.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator does NOT actually block the GPS RF signal —
//     it sets a flag the EKF reads. On the embedded twin the u-blox
//     module would report a "no fix" status that the driver
//     translates into a skipped GPS update.
//   * Wiring the flag into the actual nav-backend GPS-update path
//     (EKF15/22/UKF15 + factor_graph skip when the flag is set) is
//     the wider sweep tracked in MOCK_DEBT.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #13 — defensive ctor clamps document loud.
//   * Rule #20 — deterministic: same (cfg, t) ⇒ same activation.
//   * Rule #30 — apply_window returns false when !is_active.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/comms_faults/i_comms_fault_injector.hpp"

#include <cmath>
#include <cstdint>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::comms_faults {

/// POD config (operator-supplied).
struct GpsJammingFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, ≥ 0). Sentinel `0.0` ⇒ persistent.
    Scalar t_end_s = 0.0;
    /// Jamming strength [0.0, 1.0]. Today binary: `≥ 0.5` ⇒ jammed.
    /// Reserved for future progressive degradation (per-tick
    /// rejection probability proportional to strength).
    Scalar jamming_strength = 1.0;
};

class GpsJammingFaultInjector final : public ICommsFaultInjector {
public:
    explicit GpsJammingFaultInjector(const GpsJammingFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12).
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        JIHAD_ASSERT(cfg_.jamming_strength >= 0.0 &&
                     cfg_.jamming_strength <= 1.0);
    }

    [[nodiscard]] bool apply_window(Scalar t_now_s) noexcept override {
        return is_gps_jammed(t_now_s);
    }

    /// Const accessor — the navigation backend's GPS update gate
    /// reads this hook to decide whether to skip the measurement this
    /// tick. Returns true ONLY when both `is_active(t)` AND
    /// `jamming_strength >= 0.5` (binary threshold pending wider
    /// sweep for progressive degradation).
    [[nodiscard]] bool is_gps_jammed(Scalar t_now_s) const noexcept {
        if (!is_active(t_now_s)) return false;
        return cfg_.jamming_strength >= Scalar{0.5};
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "gps_jamming";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "F.5 gps_jamming — strength=" << cfg_.jamming_strength
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_end_s > 0.0 ? std::to_string(cfg_.t_end_s) : "persistent")
           << "]s";
        return os.str();
    }

    [[nodiscard]] const GpsJammingFault& cfg() const noexcept { return cfg_; }

private:
    GpsJammingFault cfg_;
};

}  // namespace jihad::sim::fault_injection::comms_faults
