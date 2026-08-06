// SPDX-License-Identifier: Apache-2.0
// altitude_hold_pid.hpp — shared q̄-scheduled altitude-hold PID core.
//
// J-CTRL-ALT-HOLD (2026-07-10, Rule #105 physics-first). Single source of
// truth for the M130 `_altitude_autopilot` altitude PID so that BOTH the
// legacy guidance-embedded path (BoostAltHoldGuidance) AND the control-layer
// path (PIDCascadeAutopilot, J-CTRL-ALT-HOLD) produce BIT-IDENTICAL fin
// commands (Rule #23 reuse, Rule #15 no-drift). Extracting the loop into one
// helper is what lets a catalog migrate its altitude controller from the
// guidance law into the controller WITHOUT changing the closed-loop numbers.
//
// Structure (normalized altitude error, q̄-scheduled P, speed-scaled I,
// q̄-weighted-IIR D, optional inner pitch-rate damping — mirrors
// m130_autopilot.py::_altitude_autopilot exactly):
//   ss      = clamp(v_ref / v_mag, ss_min, ss_max)         speed scaler
//   h_err   = (1 − alt/alt_hold)·err_norm_scale            normalized error
//   P       = clamp(q̄·kp_per_qbar·h_err, ±p_term_clamp)
//   I       = 3·(ki·ss)·clamp(∫(ki·ss)·h_err·dt, ±integral_clamp)
//   D       = q̄-weighted IIR of kd·1.7·dh_err/dt, clamp ±d_term_clamp
//   damp    = k_rate_damp·LPF_β(q_pitch)                   inner rate loop
//   u_cmd   = clamp(P + I + D − damp, ±cmd_limit)
//   δ_fin   = −u_cmd
//
// @req SR-CTL-ALT-HOLD-001
// CATEGORY: flight_essential

#pragma once

#include <algorithm>
#include <cmath>
#include <optional>

#include "jihad/common/types.hpp"

namespace jihad::gnc {

// M130 q̄ tuning unit: q_dyn[Pa] / 1e4 = N/cm² (Rule #19 anchoring — the M130
// reference coefficients are expressed in this unit; see guidance.cpp).
inline constexpr Scalar kAltHoldQbarScalePa = 1.0e4;

// M130 speed scaler ss = clamp(v_ref/vm, ss_min, ss_max). The reference folds
// it into the integral coefficient so the integral gain RISES at low airspeed
// (the launch window where the loft must beat the gravity turn) and SHRINKS at
// high speed (departure guard).
inline constexpr Scalar kAltHoldSsRefSpeedMps = 170.0;
inline constexpr Scalar kAltHoldSsMin = 0.3057554;  // min(0.5, 170/(2·278))
inline constexpr Scalar kAltHoldSsMax = 8.0952381;  // max(2.0, 170/(0.7·30))

// Gains (airframe-specific). Defaults 0 for kp/ki/kd/k_rate_damp ⇒ an inert
// loop (u_cmd == 0) so a controller that has not opted in is bit-identical.
struct AltitudeHoldPidGains {
    Scalar kp_per_qbar = 0.0;         // P per unit norm-err per N/cm² of q̄
    Scalar ki = 0.0;                  // integral coeff (speed-scaled internally)
    Scalar kd = 0.0;                  // derivative coeff
    Scalar err_norm_scale = 1.8;      // normalized altitude-error multiplier
    Scalar integral_clamp = 1.5;      // I accumulator clamp
    Scalar p_term_clamp_rad = 0.15;   // P term clamp
    Scalar d_term_clamp_rad = 0.3;    // D term clamp
    Scalar k_rate_damp = 0.0;         // inner pitch-rate damping (fin rad per rad/s)
    Scalar rate_filter_beta = 0.7;    // IIR pole for LPF(q_pitch)
    Scalar cmd_limit_rad = 0.174533;  // output clamp (10°)
};

// Caller-owned deterministic state (Rule #20 — no hidden statics, no wall
// clock; the caller passes the sim time and owns the integrator).
struct AltitudeHoldPidState {
    Scalar int_accum = 0.0;
    Scalar prev_herror = 0.0;
    Scalar ed_filt = 0.0;
    Scalar pitch_rate_filt = 0.0;
    std::optional<Scalar> last_t_s;

    void reset() {
        int_accum = 0.0;
        prev_herror = 0.0;
        ed_filt = 0.0;
        pitch_rate_filt = 0.0;
        last_t_s.reset();
    }
};

// Convert dynamic pressure [Pa] into the M130 q̄ tuning unit (N/cm²).
inline Scalar alt_hold_qbar_unit(Scalar q_dynamic_pa) {
    return std::isfinite(q_dynamic_pa)
               ? std::max(q_dynamic_pa, Scalar{0}) / kAltHoldQbarScalePa
               : Scalar{0};
}

// One PID tick. Returns the pitch fin command u_cmd [rad]; δ_fin = −u_cmd.
//   t        sim time [s] (state owns last_t_s → dt; deterministic clock)
//   alt_now  current altitude [m MSL]
//   alt_hold target hold altitude [m MSL] (caller guarantees > 0)
//   v_mag    airspeed magnitude [m/s] (for the ss speed scaler)
//   q_pitch  body pitch rate [rad/s] (inner rate-damp loop)
//   q_kgf    dynamic pressure in the M130 unit (alt_hold_qbar_unit())
inline Scalar altitude_hold_pid_compute(const AltitudeHoldPidGains& g,
                                        AltitudeHoldPidState& s, Scalar t,
                                        Scalar alt_now, Scalar alt_hold,
                                        Scalar v_mag, Scalar q_pitch,
                                        Scalar q_kgf) {
    const Scalar ss =
        std::clamp(kAltHoldSsRefSpeedMps / std::max(v_mag, Scalar{1e-4}),
                   kAltHoldSsMin, kAltHoldSsMax);
    const Scalar ki_eff = g.ki * ss;

    const Scalar h_error =
        std::isfinite(alt_now)
            ? (Scalar{1.0} - alt_now / alt_hold) * g.err_norm_scale
            : Scalar{0};
    const Scalar dt_s = (s.last_t_s.has_value() && t > *s.last_t_s)
                            ? (t - *s.last_t_s)
                            : Scalar{0};
    s.last_t_s = t;

    s.int_accum += ki_eff * h_error * dt_s;
    s.int_accum = std::clamp(s.int_accum, -g.integral_clamp, g.integral_clamp);

    Scalar ep = q_kgf * g.kp_per_qbar * h_error;
    ep = std::clamp(ep, -g.p_term_clamp_rad, g.p_term_clamp_rad);

    const Scalar ei = Scalar{3.0} * ki_eff * s.int_accum;

    Scalar ed = Scalar{0};
    if (dt_s > Scalar{1e-9}) {
        ed = g.kd * Scalar{1.7} * (h_error - s.prev_herror) / dt_s;
    }
    if (!std::isfinite(ed)) ed = Scalar{0};
    s.ed_filt = (ed + q_kgf * s.ed_filt) / (q_kgf + Scalar{1.0});
    s.ed_filt = std::clamp(s.ed_filt, -g.d_term_clamp_rad, g.d_term_clamp_rad);
    s.prev_herror = h_error;

    const Scalar qp = std::isfinite(q_pitch) ? q_pitch : Scalar{0};
    s.pitch_rate_filt =
        g.rate_filter_beta * s.pitch_rate_filt +
        (Scalar{1.0} - g.rate_filter_beta) * qp;
    const Scalar u_rate_damp = g.k_rate_damp * s.pitch_rate_filt;

    Scalar u_cmd = ep + ei + s.ed_filt - u_rate_damp;
    u_cmd = std::clamp(u_cmd, -g.cmd_limit_rad, g.cmd_limit_rad);
    return u_cmd;
}

}  // namespace jihad::gnc
