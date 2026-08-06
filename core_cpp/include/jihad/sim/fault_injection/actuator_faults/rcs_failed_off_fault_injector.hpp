// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/rcs_failed_off_fault_injector.hpp
//
// B.7 rcs_failed_off — single RCS thruster's valve fails closed (or
// the solenoid driver blows) from `t_start_s` onward. The thruster
// stops responding to ON commands entirely — every commanded fire
// silently does nothing. Tests:
//   * Loss of control authority in the direction served by the failed
//     thruster (typical RCS layouts have 4-12 thrusters arranged in
//     ±X / ±Y / ±Z pairs, so losing one cuts authority in one
//     direction by 50% or completely if no opposing thruster covers it).
//   * The allocator's response to a permanent actuator-loss (Rule #18
//     controller robustness — analogous to losing a fin servo but on
//     the RCS axis).
//   * The propellant-conservation invariant — the failed thruster
//     consumes zero propellant + zero impulse (cumulative firing count
//     stays at the pre-failure value).
//
// J-FAULT.2.4 (Phase 2 sub-session 7, 2026-06-06) — seventh actuator
// fault. REUSES the `ColdGasRcsModel::set_failed_off(idx, true)`
// mechanism (Rule #23 — the injector is the trigger, the model
// primitive is the mechanism). Same reuse pattern as RcsStuckOpen
// (B.6) which reuses `stick_open`, and the J-FAULT.2.1/2.1B/2.2
// founding pattern of `jam_fin` / `jam_at` reuse.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 Liskov contract).
// * At first call with `t_now_s >= t_start_s`: calls
//   `rcs.set_failed_off(cfg.thruster_idx, true)` ONCE. The model's
//   step() output for that thruster then stays at zero thrust + zero
//   mass-flow regardless of incoming commands.
// * Subsequent calls: idempotent — the armed_ flag suppresses
//   re-application.
// * On `reset()`: clears `armed_`. The manager calls
//   `rcs.clear_failed_off(cfg.thruster_idx)` separately so the next
//   Monte Carlo trial starts byte-exact pre-fault.
//
// Config validation happens at the Pydantic boundary
// (`_FaultRcsFailedOff` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the validated input; the Pydantic envelope
// caps `thruster_idx` at [0, 15] (same as `_FaultRcsStuckOpen`).
//
// Composition with rcs_stuck_open (B.6)
// ──────────────────────────────────────
// The model resolves a thruster set to BOTH stuck_open AND failed_off
// by letting failed_off WIN (matches the real hardware case: a blown
// driver is dead even if the valve is mechanically stuck open — no
// propellant reaches the chamber). The operator can arm both faults
// on different thrusters to exercise compound failure scenarios; the
// default UI seeds pick different thruster indices to avoid the
// state-contradiction case.

#pragma once

#include "jihad/dynamics/cold_gas_rcs.hpp"
#include "jihad/sim/fault_injection/actuator_faults/i_rcs_fault_injector.hpp"

#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── RcsFailedOffFault config ──────────────────────────────────────────
//
// Lives in `jihad::dynamics` (Rule #23 packaging — actuator-fault PODs
// cluster with the actuator model). Two fields — no force_N or
// magnitude (the fault IS the absence of thrust):
//   * t_start_s     — activation time (s, ≥ 0 at Pydantic)
//   * thruster_idx  — 0-based RCS thruster index, [0, 15] at Pydantic
//
// IEEE 754 audit (Rule #12):
// - t_start_s clamped finite at Pydantic; injector is_active() rejects
//   non-finite t_now_s defensively.
struct RcsFailedOffFault {
    Scalar t_start_s = Scalar{0};   ///< activation time (s)
    int    thruster_idx = 0;        ///< 0-based RCS thruster index
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class RcsFailedOffFaultInjector final : public IRcsFaultInjector {
public:
    explicit RcsFailedOffFaultInjector(
        jihad::dynamics::RcsFailedOffFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // The manager calls `rcs.clear_failed_off(cfg.thruster_idx)`
        // separately on reset so the next trial can re-arm at t_start.
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // IEEE 754 audit (Rule #12 NaN-safe): explicit self-equality
        // check documents the intent + protects against future refactors.
        if (!(t_now_s == t_now_s)) return false;  // NaN check
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "rcs_failed_off";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "rcs_failed_off: thruster=" << cfg_.thruster_idx
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::ColdGasRcsModel& rcs,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent — only kill once per arm cycle
        rcs.set_failed_off(cfg_.thruster_idx, true);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::RcsFailedOffFault& config()
        const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::RcsFailedOffFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
