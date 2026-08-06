/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/three_loop_autopilot_params.hpp — tunable parameters for
// the Garnell three-loop missile autopilot.
//
//
// **Why a separate header** (J-GS.1.6 / Rule #23 reuse):
// `ThreeLoopScheduler` (jihad/gnc/three_loop_scheduler.hpp) returns
// `ThreeLoopAutopilotParams` from its `params_at(mach, altitude_m)`
// query, so it needs the struct definition. Keeping the params in
// the controller header (jihad/gnc/three_loop_autopilot.hpp) was
// fine before J-GS.1.6 — only the controller used the type. Once
// the controller gained `set_schedule(ThreeLoopScheduler)` (a value
// member of the scheduler type), the scheduler header had to be
// included from the controller header too — and the scheduler
// header was already including the controller header for the
// params struct. Cycle.
//
// Extracting the params struct here gives both consumers
// (controller + scheduler) a single non-cyclic source of truth.
// The dependency graph becomes:
//
//     three_loop_autopilot_params.hpp   (this file)
//        ↑                  ↑
//        |                  |
//        |   three_loop_scheduler.hpp  ──┐
//        |                                |
//        └──── three_loop_autopilot.hpp ←─┘
//
// — strictly acyclic, matches Rule #23 (one definition, multiple
// consumers).
//
// Defaults reproduce a generic tactical missile in the M~1 regime;
// the numbers come from Zarchan (*Tactical and Strategic Missile
// Guidance*, 6th ed., §13.3) for a dual-Mach 0.7 / 1.5 design point.
// Real vehicles override these via `ThreeLoopScheduler`-style anchor
// points (J-GS.1.6 runtime integration).

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// ThreeLoopAutopilotParams — tunable scalar gains + saturation bounds.
// ---------------------------------------------------------------------------
struct ThreeLoopAutopilotParams {
    // ── Acceleration (outer) loop ──────────────────────────────────────
    Scalar K_a   = 1.0;     // proportional accel gain (rad·s/m·s²)
    Scalar T_a   = 0.0;     // accel-error lead time constant (s) — 0 disables
    Scalar K_i_a = 0.0;     // accel integrator gain — 0 disables
    Scalar accel_int_clamp = 1.0;  // anti-windup bound on |∫a_err·dt|

    // ── Rate-command limiter (rad/s) ───────────────────────────────────
    // Bounds the acceleration-loop rate demand (q_cmd) BEFORE it enters the
    // rate loop. Mirrors PIDCascadeParams::omega_cmd_max. Without it, a step
    // acceleration command (e.g. PN hand-off, or PN at low q̄ near apogee)
    // produces q_cmd = K_a·accel_err ≈ 18 rad/s — a physically-impossible body
    // rate — which pins the moment at moment_max, over-drives the body rate,
    // and triggers a growing bang-bang limit-cycle → departure (Rule #104 root
    // cause, reproduced J-3LOOP-QCMD-FIX: omega_y → 35.6 rad/s @ t=11.7 on
    // Qabthah1 pn-biased). Textbook: Zarchan §13, Garnell §7.4 both limit the
    // commanded rate. Same 5 rad/s default as the PID cascade for consistency.
    Scalar q_cmd_max = 5.0;

    // ── q̄-scheduled acceleration authority (M130 Acc_sat pattern) ──────
    // Caps the lateral acceleration COMMAND to Acc_sat = coeff · q̄ before the
    // outer loop forms its error. At low q̄ (e.g. apogee coast, Mach 0.3) the
    // airframe can physically deliver only a_max ≈ q̄·S·CN_max/m of normal
    // acceleration; a PN command of 2 g there is ~5× unachievable, so the loop
    // commands max moment every tick, drives the vehicle past departure α, and
    // tumbles even with a bounded q_cmd (the residual departure after the
    // accel-feedback + q_cmd fixes). Capping the command by q̄ keeps the demand
    // inside the achievable envelope so the missile flies near-ballistic at low
    // q̄ instead of departing. Mirrors m130_autopilot Acc_sat = q/2 (apc_limit
    // scaled by dynamic pressure). Coefficient is airframe-specific
    // (≈ S_ref·CN_max/mass), so it is catalog-derived (Rule #37); 0 ⇒ disabled
    // (bit-exact legacy, Rule #20). Unit: (m/s²)/Pa.
    Scalar accel_authority_qbar_coeff = 0.0;
    // Floor on Acc_sat (m/s²) so a near-zero q̄ tick (launch rail, vertical
    // apogee) still permits a minimum maneuver command instead of freezing the
    // fins. Only used when accel_authority_qbar_coeff > 0.
    Scalar accel_authority_floor_mps2 = 5.0;

    // ── Rate (middle) loop ─────────────────────────────────────────────
    Scalar K_q = 1.0;       // rate proportional gain (N·m/(rad/s))

    // ── Damping (inner) loop ───────────────────────────────────────────
    Scalar K_d = 0.5;       // rate damping gain (N·m/(rad/s))

    // ── Roll axis (independent rate damper, skid-to-turn) ──────────────
    Scalar K_roll = 0.05;   // roll-rate damping gain

    // ── Saturation per axis (roll, pitch, yaw) — same shape as PID ─────
    Vector3 moment_max{0.5, 5.0, 5.0};

    // ── Default fallback dt when nav.t is absent (first call) ──────────
    Scalar default_dt = 0.001;
};

}  // namespace jihad::gnc
