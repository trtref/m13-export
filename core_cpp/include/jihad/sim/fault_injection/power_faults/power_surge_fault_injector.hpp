// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-SURGE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/power_faults/power_surge_fault_injector.hpp
//
// G.3 power_surge — J-FAULT.8.3 (Phase 8, 2026-06-07).
// Maps to taxonomy G.4 (FAULT_TAXONOMY.yaml::categories.G.entries[3]).
//
// Mechanism (transient additive spike)
// ────────────────────────────────────
//
//   Beginning at `t_start_s` and lasting `duration_s` seconds, the
//   bus voltage is increased by `surge_magnitude_V`. After the
//   window the bus returns to its pre-spike value (the addition
//   is transient — the injector is otherwise stateless). Default
//   parameters model a typical capacitive discharge event:
//
//     * duration_s        = 10 ms (capacitor empties through the
//                            inductive load almost instantly).
//     * surge_magnitude_V = +4.0 V on a 12 V bus (a 33% overshoot —
//                            within the EMI envelope a properly-
//                            designed regulator should survive,
//                            but at the edge of TVS-clamp territory).
//
// Common physical causes:
//   * Motor brake spike — when the BLDC ESC dumps stored inductive
//     energy back into the bus on rapid deceleration.
//   * ESD strike — operator handling without ESD wrist strap;
//     ground-station umbilical disconnect under load.
//   * Regulator overshoot — buck converter responds slowly to a
//     sudden load drop (warhead jettison, fairing separation), the
//     output cap discharges, and the regulator's PWM duty cycle
//     temporarily overshoots when load returns.
//
// Behaviour vs G.1/G.2 (the chaining order matters):
//   * G.1 runs FIRST  — sags the bus voltage multiplicatively.
//   * G.2 runs SECOND — overrides with brownout level if armed.
//   * G.3 runs THIRD  — adds a transient spike ON TOP of whatever
//     the bus voltage was after G.1 + G.2. This matches reality:
//     a capacitive spike rides on top of the current bus, whatever
//     it happens to be at that microsecond.
//
// Why add (not multiply, not force)
// ─────────────────────────────────
//
//   A real surge is the bus voltage spiking by a specific NUMBER
//   of volts (the capacitor's stored energy / load impedance). It
//   does NOT scale with the underlying voltage — a 4 V spike on a
//   12 V bus produces 16 V; the same spike on a sagging 9 V bus
//   produces 13 V. Additive modelling captures this physical
//   reality; multiplicative or forced modelling would not.
//
// HONEST SCOPE (Rule #36):
//   * No real surge waveform (rise time, decay tail) is modelled —
//     this is a square pulse for `duration_s`. A real capacitive
//     surge has an exponential decay tail; modelling that fidelity
//     is `MOCK_DEBT::power-fault-surge-waveform-pending` and not
//     required for the FCS over-voltage protection test (the FCS
//     reacts to the peak, which the square pulse captures).
//
// Rule compliance:
//   * Rule #12 — isfinite-guards (t, v) before any mutation.
//   * Rule #20 — deterministic, NO RNG (closed-form additive pulse).
//   * Rule #25 — all Scalars carry `_s`/`_V` suffix.
//   * Rule #30 — apply_voltage_perturbation is a no-op + returns
//     false when `!is_active(t_now_s)`.
//   * Rule #32 — defensive envelope: duration_s ∈ [0.001, 1.0]
//     (1 ms to 1 second spike — anything shorter is sub-millisecond
//     EMI which the regulator's input filter typically absorbs;
//     anything longer is not really "transient"). surge_magnitude_V
//     ∈ [0.0, 20.0] V (20 V on a 12 V bus = catastrophic, fries
//     downstream regulators).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/power_faults/i_power_fault_injector.hpp"

#include <algorithm>
#include <cmath>
#include <string>
#include <string_view>

namespace jihad::sim::fault_injection::power_faults {

/// POD config (operator-supplied).
struct PowerSurgeFault {
    /// Mission time (s) at which the spike begins.
    Scalar t_start_s = 0.0;
    /// Spike duration (s). Default 0.01 s = 10 ms = typical
    /// capacitive discharge event into an inductive load.
    /// Defensive envelope: [0.001, 1.0] s.
    Scalar duration_s = 0.01;
    /// Voltage added to the bus during the spike (V). Default
    /// +4.0 V models a 33% overshoot on a 12 V bus — the upper
    /// edge of what a properly-clamped TVS network should absorb.
    /// Defensive envelope: [0.0, 20.0] V.
    Scalar surge_magnitude_V = 4.0;
};

class PowerSurgeFaultInjector final : public IPowerFaultInjector {
public:
    explicit PowerSurgeFaultInjector(const PowerSurgeFault& cfg) noexcept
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
        // Defensive envelope (Pydantic boundary primary). Negative
        // surge magnitude is the bus_undervoltage injector's
        // territory; we clamp at zero here (a "negative spike" is
        // semantically a sag, not a surge).
        const Scalar magnitude =
            std::clamp(cfg_.surge_magnitude_V, Scalar{0.0}, Scalar{20.0});
        // Additive perturbation: the spike rides on top of whatever
        // the bus voltage was at this microsecond.
        out_bus_voltage_V += magnitude;
        return true;
    }

    void reset() noexcept override { /* stateless — no flags to clear */ }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        if (!std::isfinite(t_now_s)) {
            return false;
        }
        // Defensive clamp on the duration matching the published
        // envelope; non-positive duration ⇒ never active.
        const Scalar duration =
            std::clamp(cfg_.duration_s, Scalar{0.001}, Scalar{1.0});
        if (cfg_.duration_s <= Scalar{0.0}) {
            return false;
        }
        return t_now_s >= cfg_.t_start_s &&
               t_now_s < (cfg_.t_start_s + duration);
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "power_surge";
    }
    [[nodiscard]] std::string describe() const override {
        return std::string("G.3 power_surge — +") +
               std::to_string(cfg_.surge_magnitude_V) + "V spike for " +
               std::to_string(cfg_.duration_s) + "s at t_start_s=" +
               std::to_string(cfg_.t_start_s) + "s";
    }

    [[nodiscard]] const PowerSurgeFault& cfg() const noexcept { return cfg_; }

private:
    PowerSurgeFault cfg_;
};

}  // namespace jihad::sim::fault_injection::power_faults
