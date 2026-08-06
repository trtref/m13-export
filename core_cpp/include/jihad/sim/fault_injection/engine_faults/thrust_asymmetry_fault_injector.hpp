// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/engine_faults/thrust_asymmetry_fault_injector.hpp
//
// C.4 thrust asymmetry — multi-nozzle differential producing a body-frame
// side force. Unlike C.2/C.3 (which scale a SCALAR thrust along the body
// X axis), C.4 injects a VECTOR side force on body Y and/or Z that the
// autopilot must trim out via fin/TVC/RCS allocation.
//
// Founding instance for J-FAULT.3.2 (Phase 3 sub-session C.4, 2026-06-06).
// Uses a THIRD dispatch style — `apply_side_force(t, out_force_body_N,
// rng)` on `IEngineFaultInjector` (added in the same session, default
// no-op for all other injectors). The manager accumulates the vector
// each tick into `side_force_body_N_` + the Simulator reads it
// post-evaluate. The Simulator-side body-force consumption is the open
// scope for this sub-session — tracked in
// `MOCK_DEBT.yaml::thrust-asymmetry-simulator-wire-pending` for the
// J-FAULT.3.2-WIRE-SIMULATOR follow-up.
//
// Why a SEPARATE injector (not folded into ThrustScaleFault)
// ───────────────────────────────────────────────────────────
//
// C.2 / C.3 are scalar perturbations on the existing thrust curve —
// they fit cleanly into `set_thrust_scale_override`. C.4 needs a
// distinct mechanism (body-axis force vector) because thrust is a
// scalar magnitude in JIHAD's propulsion model (the thrust vector
// direction is computed by the Simulator from attitude + TVC angles).
// Forcing C.4 through `set_thrust_scale_override` would require
// extending the propulsion source to carry a body-frame thrust vector
// — a much larger change. The cleaner separation: scalar perturbations
// flow through `set_thrust_scale_override` (Pattern A), vector
// perturbations flow through `apply_side_force` accumulator (Pattern C,
// new). Rule #23 (reusability) + Rule #28 (Liskov non-pure interface
// — default no-op) keep the cost minimal.
//
// Realism note: most catalog rockets today are single-nozzle (no
// natural source of true thrust asymmetry from "multi-nozzle
// differential"). C.4 still has value as a TEST of the autopilot's
// trim-out logic — the operator authors a known side-force step (e.g.
// "100 N on body Y") and the test verifies the controller can
// compensate within the acceptance metrics (rise time, settling time,
// cross-coupling — Rule #17). The catalog will gain multi-nozzle
// configurations (clustered SRBs, Falcon-class engine clusters) as
// J-CATALOG.MULTI-NOZZLE lands; C.4 becomes the founding fault for
// that envelope.
//
// Behaviour
// ─────────
//
// * Before `t_start_s`: no-op (Rule #30 contract — `apply_side_force`
//   returns early when `is_active(t_now_s)` is false). is_active()
//   additionally guards on NaN/Inf timestamps (Rule #12).
// * Active window [t_start_s, t_end_s] (t_end_s == 0 ⇒ persistent):
//   adds `(side_force_body_y_N, side_force_body_z_N, 0)` to the
//   accumulator. The X component is always 0 — the engine's primary
//   thrust along body X is the domain of C.2/C.3
//   (set_thrust_scale_override); C.4 is exclusively LATERAL.
// * On `reset()`: nothing to clear locally (the per-tick accumulator
//   is zeroed by the manager at the top of step()).
//
// Config validation happens at the Pydantic boundary
// (`_FaultThrustAsymmetry` in `py_glue/m13_py/server/gnc_config.py`).
// Defensive Holzmann Rule 5 assertions in the ctor catch internal-bug
// bypasses (Rule #12).

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"  // jihad::Vector3
#include "jihad/sim/fault_injection/engine_faults/i_engine_fault_injector.hpp"

#include <cmath>
#include <random>
#include <sstream>
#include <string>
#include <string_view>

namespace jihad::dynamics {

// ── ThrustAsymmetryFault config ────────────────────────────────────────
//
// Lives in `jihad::dynamics` (parallel to `FlameoutFault` + `ThrustScaleFault`
// + `ServoStuckFault` POD placement convention).
//
// 4 fields: window [t_start_s, t_end_s] + side force components on body
// Y and Z axes (in Newtons). The X component is implicit zero — body X
// is the engine's primary thrust axis, scaled by C.2/C.3 not C.4.
//
// Default values (`side_force_*_N = 0`) make a freshly default-constructed
// `ThrustAsymmetryFault` inert — the operator MUST author non-zero
// components to see any effect. This matches the C.7 combustion_
// instability default (`amplitude_pct = 0.10` is non-inert; we deviate
// here because the "natural" tactical-engine asymmetry value is much
// more vehicle-specific than the "tactical longitudinal mode" sinusoid).
struct ThrustAsymmetryFault {
    /// Window start (motor-clock seconds, >= 0).
    Scalar t_start_s = 0.0;

    /// Window end (motor-clock seconds, >= 0). `t_end_s == 0` is the
    /// persistent / no-end-time sentinel.
    Scalar t_end_s = 0.0;

    /// Body-Y side force component (Newtons). Positive = +Y body axis
    /// (typically right-wing-up convention in JIHAD's body frame).
    /// Default 0 = inert until the operator authors a real value.
    Scalar side_force_body_y_N = 0.0;

    /// Body-Z side force component (Newtons). Positive = +Z body axis
    /// (typically nose-down convention in JIHAD's body frame).
    Scalar side_force_body_z_N = 0.0;
};

}  // namespace jihad::dynamics

namespace jihad::sim::fault_injection::engine_faults {

class ThrustAsymmetryFaultInjector final : public IEngineFaultInjector {
public:
    explicit ThrustAsymmetryFaultInjector(
        jihad::dynamics::ThrustAsymmetryFault cfg) noexcept
        : cfg_(cfg) {
        // Holzmann Rule 5 inline assertions (Rule #12 density >= 1 per
        // function). Defensive against a future resolver bug bypassing
        // the Pydantic validator.
        JIHAD_ASSERT(std::isfinite(cfg_.t_start_s));
        JIHAD_ASSERT(cfg_.t_start_s >= 0.0);
        JIHAD_ASSERT(std::isfinite(cfg_.t_end_s));
        JIHAD_ASSERT(cfg_.t_end_s >= 0.0);
        JIHAD_ASSERT(cfg_.t_end_s == 0.0 || cfg_.t_end_s >= cfg_.t_start_s);
        // Side force components must be finite. Magnitude is not
        // bounded here (the Pydantic boundary clamps to a realistic
        // envelope ±1e6 N — far above any tactical motor; the C++
        // defends against NaN/Inf poisoning the accumulator).
        JIHAD_ASSERT(std::isfinite(cfg_.side_force_body_y_N));
        JIHAD_ASSERT(std::isfinite(cfg_.side_force_body_z_N));
    }

    void reset() noexcept override {
        // Stateless injector — the per-tick accumulator is zeroed by
        // EngineFaultManager::step() at the top, so nothing to clear
        // here for Monte Carlo independence (Rule #20).
    }

    [[nodiscard]] bool is_active(double t_now_s) const noexcept override {
        // Rule #12 NaN-safe.
        if (!std::isfinite(t_now_s)) return false;
        if (t_now_s < cfg_.t_start_s) return false;
        if (cfg_.t_end_s > 0.0 && t_now_s > cfg_.t_end_s) return false;
        return true;
    }

    [[nodiscard]] std::string_view name() const noexcept override {
        return "thrust_asymmetry";
    }

    [[nodiscard]] std::string describe() const override {
        std::ostringstream os;
        os << "thrust_asymmetry:"
           << " t_start_s=" << cfg_.t_start_s
           << " t_end_s=" << cfg_.t_end_s
           << " side_force_body_y_N=" << cfg_.side_force_body_y_N
           << " side_force_body_z_N=" << cfg_.side_force_body_z_N
           << " (multi-nozzle differential → body-frame lateral force "
              "the autopilot must trim via fin/TVC/RCS)";
        return os.str();
    }

    // J-FAULT.3.2 (C.4) — apply_side_force (Pattern C — new dispatch
    // style for vector-output injectors). The default `apply_modulation`
    // (Pattern B) + `apply` (Pattern A) inherits no-ops from the base —
    // this injector contributes ONLY to the body-frame side-force
    // accumulator, never to the scalar thrust multiplier or engine
    // state.
    void apply_side_force(Scalar t_now_s,
                          jihad::Vector3& out_side_force_body_N,
                          std::mt19937_64& rng) noexcept override {
        // Rule #30 Liskov: no-op when inactive.
        if (!is_active(t_now_s)) return;
        (void)rng;  // C.4 is deterministic — no RNG draws (the operator
                    // authors the side force directly, no noise component
                    // unlike C.7 combustion_instability).
        // The X component is left untouched — body X is the engine's
        // primary thrust axis, scaled by C.2/C.3 (ThrustScaleFault) not
        // C.4. C.4 is exclusively LATERAL.
        out_side_force_body_N.y() += cfg_.side_force_body_y_N;
        out_side_force_body_N.z() += cfg_.side_force_body_z_N;
    }

    [[nodiscard]] const jihad::dynamics::ThrustAsymmetryFault& config() const noexcept {
        return cfg_;
    }

private:
    jihad::dynamics::ThrustAsymmetryFault cfg_;
};

}  // namespace jihad::sim::fault_injection::engine_faults
