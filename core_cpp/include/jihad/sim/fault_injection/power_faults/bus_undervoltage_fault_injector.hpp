// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-BUS-UNDERVOLTAGE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/bus_undervoltage_fault_injector.hpp
//
// G.2 bus_undervoltage — J-FAULT.8.2 (Phase 8, 2026-06-07).
// Maps to taxonomy G.3 (FAULT_TAXONOMY.yaml::categories.G.entries[2]).
//
// Mechanism (window-based force)
// ──────────────────────────────
//
//   During the window [t_start_s, t_end_s] the bus voltage is
//   FORCED to `v_brownout_V` (default 8.0 V — typical brownout
//   threshold for a 12 V tactical bus, where the regulator can no
//   longer maintain its 5 V/3.3 V rails reliably). This is a
//   step-change, NOT a multiplicative scaling — models a regulator
//   droop or chronic load that holds the bus below the operational
//   threshold regardless of what the battery is doing.
//
//   Behaviour vs G.1 battery_sag (the chaining order matters):
//     * G.1 runs FIRST — sags the bus voltage multiplicatively.
//     * G.2 runs SECOND — if armed, OVERRIDES whatever G.1 wrote
//       with the brownout level. This matches reality: even a
//       healthy battery cannot push current through a failing
//       regulator, so the bus voltage is dictated by the weakest
//       link in the chain.
//
// Why force (not multiply)
// ────────────────────────
//
//   A real bus-undervoltage event is the bus collapsing onto a
//   specific threshold (the regulator's dropout voltage). It is NOT
//   a percentage drop. Modelling it as a forced step is the only
//   way to test the FCS brownout state machine's reaction to a
//   chronic under-voltage condition; a multiplicative scaling
//   would never quite hit the threshold cleanly.
//
// HONEST SCOPE (Rule #36):
//   * The host simulator has no real regulator — this is a forced
//     voltage observation, not a physical droop. The embedded
//     INA226 brownout monitor (`embedded/drivers/power/ina226_brownout/`)
//     reacts identically to either, so for testing the FCS
//     response the force model is sufficient.
//   * If the operator sets `v_brownout_V = 0.0` the injector
//     models a TOTAL bus collapse — the most catastrophic case.
//     The downstream FCS should treat this as an immediate
//     emergency-safe transition.
//
// Rule compliance:
//   * Rule #12 — isfinite-guards (t, v) before any mutation.
//   * Rule #20 — deterministic, NO RNG (closed-form step).
//   * Rule #25 — all Scalars carry `_s`/`_V` suffix.
//   * Rule #30 — apply_voltage_perturbation is a no-op + returns
//     false when `!is_active(t_now_s)`.
//   * Rule #32 — defensive envelope: v_brownout_V ∈ [0.0, 12.0]
//     (force-to-zero is the catastrophic case; > 12 V would not be
//     "undervoltage" — that's the surge injector G.3's job).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/power_faults/i_power_fault_injector.hpp"

#include <algorithm>
#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::power_faults {

/// POD config (operator-supplied).
struct BusUndervoltageFault {
    /// Mission time (s) at which the bus collapses to v_brownout_V.
    Scalar t_start_s = 0.0;
    /// Mission time (s) at which the bus recovers. MUST be >
    /// t_start_s. Defensive clamp: if t_end_s ≤ t_start_s the
    /// injector returns false (no-op).
    Scalar t_end_s = 1.0;
    /// Forced bus voltage (V) during the window. Default 8.0 V
    /// matches the typical brownout threshold for a 12 V tactical
    /// bus (regulator dropout near 7.5-8.0 V for common LDO + buck
    /// converters). Defensive envelope: [0.0, 12.0] V.
    Scalar v_brownout_V = 8.0;
};

class BusUndervoltageFaultInjector final : public IPowerFaultInjector {
public:
    explicit BusUndervoltageFaultInjector(
        const BusUndervoltageFault& cfg) noexcept
        : cfg_(cfg) {}

    [[nodiscard]] bool apply_voltage_perturbation(
        Scalar t_now_s, Scalar& out_bus_voltage_V) noexcept override {
        // Rule #12 — refuse to mutate on non-finite inputs.
        if (!std::isfinite(t_now_s) || !std::isfinite(out_bus_voltage_V)) {
            return false;
        }
        if (!is_active(t_now_s)) {
            return false;
        }
        // Defensive envelope (Pydantic boundary primary). 0 V is a
        // legitimate catastrophic case (total bus collapse); the
        // upper bound of 12 V is the canonical tactical-bus nominal
        // — anything above that is the surge injector's territory.
        const Scalar v_forced =
            std::clamp(cfg_.v_brownout_V, Scalar{0.0}, Scalar{12.0});
        // FORCE the voltage — not multiply, not add. This step
        // models the regulator dropout: the bus voltage IS the
        // brownout threshold during the window, regardless of what
        // the battery side or upstream injectors said.
        out_bus_voltage_V = v_forced;
        return true;
    }

    void reset() noexcept override { /* stateless — no flags to clear */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        return std::isfinite(t_now_s) && t_now_s >= cfg_.t_start_s &&
               t_now_s <= cfg_.t_end_s && cfg_.t_end_s > cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "bus_undervoltage";
    }
    [[nodiscard]] std::string describe() const override {
        return std::string("G.2 bus_undervoltage — bus forced to ") +
               std::to_string(cfg_.v_brownout_V) + "V over [" +
               std::to_string(cfg_.t_start_s) + "s, " +
               std::to_string(cfg_.t_end_s) + "s]";
    }

    [[nodiscard]] const BusUndervoltageFault& cfg() const noexcept {
        return cfg_;
    }

private:
    BusUndervoltageFault cfg_;
};

}  // namespace jihad::sim::fault_injection::power_faults
