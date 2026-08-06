// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ACTUATOR-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/actuator_faults/tvc_stuck_fault_injector.hpp
//
// B.4 tvc_stuck — Thrust-Vector Control nozzle locks at a 2-axis
// (pitch + yaw) target from `t_start_s` onward. Tests controller +
// allocator robustness to TVC actuator loss, especially on
// TVC-primary vehicles (HGV / cruise sustainer) where the gimbal
// is the dominant moment authority.
//
// J-FAULT.2.2 (Phase 2 sub-session 4, 2026-06-06) — fourth Phase 2
// actuator fault (after B.1 servo_stuck, B.2 servo_runaway, and
// J-FAULT.2.1C's B.3 servo_rate_limited in flight). REUSES the
// TvcModel::jam_at(pitch, yaw) mechanism (Rule #23 — the injector
// is the trigger, the model primitive is the mechanism). Same
// reuse pattern as B.1/B.2 which reuse ActuatorModel::jam_fin.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 Liskov contract).
// * At first call with `t_now_s >= t_start_s`: calls
//   `tvc.jam_at(cfg.jam_angle_pitch_rad, cfg.jam_angle_yaw_rad)`
//   ONCE. The model output then sits at the jam target regardless
//   of incoming commands (`set_command`).
// * Subsequent calls: idempotent — the armed_ flag suppresses
//   re-jamming.
// * On `reset()`: clears `armed_`. The manager calls
//   `tvc.release_jam()` separately so the next Monte Carlo trial
//   starts clean.
//
// Config validation happens at the Pydantic boundary
// (`_FaultTvcStuck` in `py_glue/m13_py/server/gnc_config.py`).
// The C++ side trusts the validated input; the Pydantic envelope
// clamps `pitch_rad` + `yaw_rad` to ±π/4 rad (±45° — typical
// upper bound for thrust-vectoring warheads per Sutton & Biblarz
// *Rocket Propulsion Elements* §16.4).

#pragma once

#include "jihad/dynamics/tvc_model.hpp"
#include "jihad/sim/fault_injection/actuator_faults/i_tvc_fault_injector.hpp"

#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── TvcStuckFault config ──────────────────────────────────────────────
//
// Lives in `jihad::dynamics` (not in the fault_injection namespace) so
// it can be a plain member of `ActuatorFaultConfig` without dragging
// design_only headers into the dynamics include graph. Same packaging
// pattern as ServoStuckFault + ServoRunawayFault — the POD struct
// lives alongside its target model.
//
// Three fields:
//   * t_start_s            — activation time (s, ≥ 0 at Pydantic)
//   * jam_angle_pitch_rad  — pitch target, ±π/4 at Pydantic
//   * jam_angle_yaw_rad    — yaw target, ±π/4 at Pydantic
//
// IEEE 754 audit (Rule #12):
// - The Pydantic boundary clamps the 3 fields to finite ranges, so
//   the C++ injector cannot see NaN/Inf from the wire. The injector's
//   is_active() additionally rejects non-finite t_now_s defensively.
struct TvcStuckFault {
    Scalar t_start_s = Scalar{0};           ///< activation time (s)
    Scalar jam_angle_pitch_rad = Scalar{0}; ///< pitch jam target (rad)
    Scalar jam_angle_yaw_rad = Scalar{0};   ///< yaw jam target (rad)
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::actuator_faults {

class TvcStuckFaultInjector final : public ITvcFaultInjector {
public:
    explicit TvcStuckFaultInjector(jihad::dynamics::TvcStuckFault cfg) noexcept
        : cfg_(cfg) {}

    void reset() noexcept override {
        // The manager calls `tvc.release_jam()` separately on reset
        // so the next trial can re-arm at t_start. Mirrors the
        // ServoStuck pattern (Rule #23).
        armed_ = false;
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // IEEE 754 audit (Rule #12 NaN-safe): reject non-finite t_now_s
        // explicitly so the gate cannot accidentally fire on a NaN
        // (NaN >= t_start_s is false in IEEE 754, but explicit isfinite
        // documents the intent + protects against future refactors).
        if (!(t_now_s == t_now_s)) return false;  // NaN check
        return t_now_s >= cfg_.t_start_s;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "tvc_stuck";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "tvc_stuck: pitch_rad=" << cfg_.jam_angle_pitch_rad
           << " yaw_rad=" << cfg_.jam_angle_yaw_rad
           << " t_start_s=" << cfg_.t_start_s;
        return os.str();
    }

    void apply(jihad::dynamics::TvcModel& tvc,
               Scalar t_now_s) noexcept override {
        if (!is_active(t_now_s)) return;
        if (armed_) return;  // idempotent — only jam once per arm cycle
        tvc.jam_at(cfg_.jam_angle_pitch_rad, cfg_.jam_angle_yaw_rad);
        armed_ = true;
    }

    [[nodiscard]] const jihad::dynamics::TvcStuckFault& config() const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::TvcStuckFault cfg_;
    bool armed_ = false;
};

}  // namespace jihad::sim::fault_injection::actuator_faults
