/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/bang_bang_guidance.hpp — Bang-Bang RCS Guidance
// (Wertz "Spacecraft Attitude Determination and Control" §18.6).
//
// The problem
// -----------
// Cold-gas RCS (reaction control system) thrusters are *discrete* —
// they fire at full thrust or not at all (binary).  A continuous
// acceleration command from PN/OPN cannot drive them directly.
//
// Bang-Bang law
// -------------
// Define a switching surface from PD-control on relative position:
//
//     s(t)  =  ẏ + λ · y         (sliding-surface form)
//
// where (y, ẏ) are the LOS-perpendicular relative-position and rate.
// Three-state output:
//
//     u  =  +U_max   if s > +ε       (fire +)
//           −U_max   if s < −ε       (fire −)
//           0        if |s| < ε      (dead-zone, conserves fuel)
//
// `ε` is the dead-zone width — wider ε → less limit cycle but slower
// convergence.  Wertz §18.6.3 recommends `ε ≈ 0.02 · U_max / λ` for
// minimum-fuel performance.
//
// Pulse-width modulation
// ----------------------
// Real cold-gas valves have a minimum-on time `t_min` (typically 5-20 ms).
// To extend the dynamic range below the minimum impulse, this class
// reports the *commanded* binary signal and the *fractional* on-time
// for a pulse-width-modulator caller:
//
//     u_continuous = K · s            (proportional input to PWM)
//     u_pwm        = sign(u_cont) · U_max for fraction `|u_cont| / U_max`
//
// @req SR-GUI-BB-001, SR-GUI-BB-002, SR-GUI-BB-003

#pragma once

#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct BangBangConfig {
    // Sliding-surface gain (s = ẏ + λ·y).  Higher → more aggressive
    // approach to switching surface.
    Scalar lambda = 0.5;

    // RCS thrust acceleration magnitude when firing (m/s²).
    Scalar U_max = 20.0;

    // Dead-zone width on the switching surface (m/s).  Larger → less
    // chattering but worse settling.
    Scalar epsilon = 0.4;

    // Hand-off radius.
    Scalar accept_radius_m = 5.0;

    // Below this missile speed the guidance is undefined.
    Scalar v_m_min = 1.0;

    // Promote to terminal mode at or above this phase.
    int terminal_phase_threshold = 11;
};

// ---------------------------------------------------------------------------
// Discrete output state per axis.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding BangBangAxisState requires:
//   - bang_bang_guidance.cpp (compute branches + dead-band logic)
//   - test_bang_bang_guidance.cpp + RCS telemetry consumers
//   - DAL B reviewer pass (drives discrete thruster fire commands)
// Rationale: 3 states cover the only physically realisable RCS-thruster
// outputs per axis — Off, positive fire, negative fire. The integer
// values (-1, 0, +1) ARE the command sign convention; renumbering breaks
// downstream sign math.
enum class BangBangAxisState : int {
    Off = 0,
    PlusFire = +1,
    MinusFire = -1,
};

// ---------------------------------------------------------------------------
// Bang-Bang RCS guidance — outputs both the saturated continuous
// acceleration command (for the simulator's actuator model) and the
// per-axis discrete state (for telemetry / valve schedulers).
// ---------------------------------------------------------------------------
class BangBangGuidance : public GuidanceLaw {
   public:
    explicit BangBangGuidance(BangBangConfig cfg = {});

    GuidanceCmd compute(const NavState& nav,
                          const std::optional<TargetState>& target,
                          int flight_phase) override;

    void reset() override {
        last_axis_state_ = {BangBangAxisState::Off,
                              BangBangAxisState::Off,
                              BangBangAxisState::Off};
        last_switching_surface_ = Vector3::Zero();
    }

    const char* name() const noexcept override { return "bang-bang"; }

    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation | GuidanceInputTarget,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }

    const BangBangConfig& config() const noexcept { return cfg_; }

    // Diagnostics — last per-axis discrete state.
    using AxisStates = std::array<BangBangAxisState, 3>;
    const AxisStates& last_axis_state() const noexcept {
        return last_axis_state_;
    }
    const Vector3& last_switching_surface() const noexcept {
        return last_switching_surface_;
    }

    GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        GuidanceDiagnostics d;
        d.kind = GuidanceDiagnosticKind::BangBang;
        d.has_bang_bang_diagnostics = true;
        d.bang_bang_switching_surface = last_switching_surface_;
        for (std::size_t i = 0; i < d.bang_bang_axis_state.size(); ++i) {
            d.bang_bang_axis_state[i] = static_cast<int>(last_axis_state_[i]);
        }
        return d;
    }

   private:
    BangBangConfig cfg_;
    AxisStates last_axis_state_ = {BangBangAxisState::Off,
                                       BangBangAxisState::Off,
                                       BangBangAxisState::Off};
    Vector3 last_switching_surface_ = Vector3::Zero();
};

}  // namespace jihad::gnc
