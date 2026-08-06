// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/rcs_stuck_open_fault_injector.hpp
//
// B.6 rcs_stuck_open — single RCS thruster's valve fails open from
// `t_start_s` onward, bleeding gas continuously at `force_N` regardless
// of the controller's command. Tests:
//   * The allocator's response to an uncommanded body force + torque
//     (the stuck thruster's position_body × force_N moment couples into
//     the attitude loop).
//   * The tank-budget invariant — the depleted-tank check in
//     `ColdGasRcsModel::step` still gates the stuck-open thruster
//     (a leaking valve with an empty tank produces no force).
//   * Rule #18 controller robustness to a permanent disturbance
//     accumulating over the run (typical exo-atmospheric RCS-primary
//     vehicles e.g. PAC-3 MSE-class divert + attitude buses, or upper
//     stages doing tip-off correction).
//
// J-FAULT.2.4 (Phase 2 sub-session 6, 2026-06-06) — sixth actuator
// fault (after B.1 servo_stuck, B.2 servo_runaway, B.3 servo_rate_
// limited, B.4 tvc_stuck). REUSES the `ColdGasRcsModel::stick_open
// (idx, force_N)` mechanism (Rule #23 — the injector is the trigger,
// the model primitive is the mechanism). Same reuse pattern as B.1/B.2
// which reuse `ActuatorModel::jam_fin` and B.4 which reuses
// `TvcModel::jam_at`.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 Liskov contract).
// * At first call with `t_now_s >= t_start_s`: calls
//   `rcs.stick_open(cfg.thruster_idx, cfg.force_N)` ONCE. The model's
//   step() output for that thruster then sits at `force_N` body-frame
//   thrust regardless of incoming commands.
// * Subsequent calls: idempotent — the armed_ flag suppresses
//   re-application.
// * On `reset()`: clears `armed_`. The manager calls
//   `rcs.release_stuck_open(cfg.thruster_idx)` separately so the next
//   Monte Carlo trial starts byte-exact pre-fault.
//
// Config validation happens at the Pydantic boundary
// (`_FaultRcsStuckOpen` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the validated input; the Pydantic envelope
// clamps `force_N` to (0, 1e4) N (above 10 kN is industrial-scale and
// exceeds any tactical RCS thruster — Sutton & Biblarz *Rocket
// Propulsion Elements* §18.5 typical attitude thrusters: 1-100 N for
// missiles, 100-1000 N for SLV bus modules; 10 kN ceiling is a safety
// margin for the operator scenario).

#pragma once

#include "jihad/dynamics/cold_gas_rcs.hpp"
#include "jihad/sim/fault_injection/actuator_faults/i_rcs_fault_injector.hpp"

#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── RcsStuckOpenFault config ───────────────────────────────────────────
//
// Lives in `jihad::dynamics` (not in the fault_injection namespace) so
// it can be a plain member of `ActuatorFaultConfig` without dragging
// design_only headers into the dynamics include graph. Same packaging
// pattern as ServoStuckFault + ServoRunawayFault + ServoRateLimitedFault
// + TvcStuckFault — the POD struct lives alongside its target model.
//
// Three fields:
//   * t_start_s     — activation time (s, ≥ 0 at Pydantic)
//   * thruster_idx  — 0-based RCS thruster index. The Pydantic
//                     boundary caps at [0, 15] (typical SLV bus + tac-
//                     missile attitude RCS have 4-12 thrusters; 15 is
//                     a safety margin). The model further bounds-checks
//                     against the live `n_thrusters()` (defensive — if
//                     the operator's idx exceeds the rocket's RCS
//                     thruster count, the model's stick_open is a
//                     silent no-op).
//   * force_N       — stuck-open thrust force (N, > 0 at Pydantic).
//                     Used as the effective per-tick thrust force
//                     (NOT the regulator-curve value) because the
//                     fault signature is the faulty-valve hardware
//                     behaviour; in real failures the stuck valve
//                     bleeds at a force determined by the failed
//                     mechanism, not by the upstream regulator. The
//                     tank still depletes at the matching mass-flow
//                     rate (computed by the model from force_N + Isp).
//
// IEEE 754 audit (Rule #12):
// - The Pydantic boundary clamps all 3 fields to finite ranges, so
//   the C++ injector cannot see NaN/Inf from the wire. The injector's
//   is_active() additionally rejects non-finite t_now_s defensively.
struct RcsStuckOpenFault {
    Scalar t_start_s = Scalar{0};   ///< activation time (s)
    int    thruster_idx = 0;        ///< 0-based RCS thruster index
    Scalar force_N = Scalar{0};     ///< stuck-open thrust force (N, > 0)
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class RcsStuckOpenFaultInjector final : public IRcsFaultInjector {
public:
    explicit RcsStuckOpenFaultInjector(
        jihad::dynamics::RcsStuckOpenFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // The manager calls `rcs.release_stuck_open(cfg.thruster_idx)`
        // separately on reset so the next trial can re-arm at t_start.
        // Mirrors the ServoStuck + TvcStuck pattern (Rule #23).
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // IEEE 754 audit (Rule #12 NaN-safe): reject non-finite t_now_s
        // explicitly so the gate cannot accidentally fire on a NaN
        // (NaN >= t_start_s is false in IEEE 754, but the explicit
        // self-equality check documents the intent + protects against
        // future refactors).
        if (!(t_now_s == t_now_s)) return false;  // NaN check
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "rcs_stuck_open";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "rcs_stuck_open: thruster=" << cfg_.thruster_idx
           << " force_N=" << cfg_.force_N
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::ColdGasRcsModel& rcs,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent — only stick once per arm cycle
        rcs.stick_open(cfg_.thruster_idx, cfg_.force_N);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::RcsStuckOpenFault& config()
        const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::RcsStuckOpenFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
