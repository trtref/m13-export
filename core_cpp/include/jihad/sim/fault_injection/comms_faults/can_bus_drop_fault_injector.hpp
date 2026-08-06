// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-CAN-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/comms_faults/can_bus_drop_fault_injector.hpp
//
// F.1 can_bus_drop — J-FAULT.7.1 (Phase 7, 2026-06-07).
//
// Simulates a CAN bus packet-loss event for an operator-defined window
// `[t_start_s, t_end_s]`. When armed, the Simulator marks the chosen
// CAN bus as "down" — every CAN-routed sensor read + actuator command
// routed via that bus is silently dropped during the window.
//
// Observable behaviour (this layer):
//   * `apply_window(t)` returns true when t is inside the window.
//   * `is_can_bus_down(t)` exposes the same state as a const accessor
//     (no side effects) for downstream subsystem queries.
//
// HONEST SCOPE NOTE (Rule #36):
//   * The host simulator does NOT actually drop CAN frames at the
//     driver / HAL level — that happens on the embedded twin where
//     the SocketCAN interface can be administratively brought down.
//   * Today this injector EXPOSES a flag; wiring the flag into the
//     actual CAN-routed callsites (sensor reads + actuator commands
//     gated by `comms_fault_manager_->is_can_bus_down(t)`) is the
//     wider sweep tracked in MOCK_DEBT.
//
// Window semantics:
//   * `t_end_s <= 0` is the "persistent / no end" sentinel (matches
//     the engine combustion_instability convention).
//   * Otherwise the window is the closed interval [t_start_s, t_end_s].
//
// Rule compliance:
//   * Rule #12 — isfinite-guards t_now_s before activation.
//   * Rule #13 — defensive ctor clamps document loud; the operator
//     validator (Pydantic `_FaultCanBusDrop`) is the primary gate.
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
struct CanBusDropFault {
    /// Window start (s, ≥ 0).
    Scalar t_start_s = 0.0;
    /// Window end (s, ≥ 0). Sentinel `0.0` ⇒ persistent (no upper
    /// bound) — matches the engine combustion_instability convention.
    Scalar t_end_s = 0.0;
    /// CAN bus id [0, 4]. The vehicle typically has 2-3 CAN buses
    /// (primary / secondary / payload); the operator picks which to
    /// drop. Clamped to [0, 4] in the Pydantic boundary.
    int bus_id = 0;
};

class CanBusDropFaultInjector final : public ICommsFaultInjector {
public:
    explicit CanBusDropFaultInjector(const CanBusDropFault& cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density ≥ 1 per
        // function). Defensive against a future resolver bug that
        // bypasses the Pydantic validator — the loud refusal lives at
        // the Python boundary (Rule #13), but the C++ injector also
        // refuses internal misconfiguration.
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        JIHAD_ASSERT(cfg_.bus_id >= 0 && cfg_.bus_id <= 4);
    }

    [[nodiscard]] bool apply_window(Scalar t_now_s) noexcept override {
        return is_active(t_now_s);
    }

    /// Const accessor — same predicate as `apply_window` but explicitly
    /// `const noexcept` with no side effects. The downstream
    /// CAN-routed subsystem queries via this hook (the wider sweep
    /// wires it into the actual CAN sensor / actuator callsites).
    [[nodiscard]] bool is_can_bus_down(Scalar t_now_s) const noexcept {
        return is_active(t_now_s);
    }

    void reset() noexcept override { /* stateless — no per-trial state */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // NaN-safe (Rule #12): `NaN >= X` evaluates false in IEEE 754,
        // so a poisoned `t_now_s` short-circuits to "inactive".
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        // t_end_s == 0 ⇒ persistent (sentinel)
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "can_bus_drop";
    }
    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "F.1 can_bus_drop — bus_id=" << cfg_.bus_id
           << " window=[" << cfg_.t_start_s << ", "
           << (cfg_.t_end_s > 0.0 ? std::to_string(cfg_.t_end_s) : "persistent")
           << "]s";
        return os.str();
    }

    [[nodiscard]] const CanBusDropFault& cfg() const noexcept { return cfg_; }

private:
    CanBusDropFault cfg_;
};

}  // namespace jihad::sim::fault_injection::comms_faults
