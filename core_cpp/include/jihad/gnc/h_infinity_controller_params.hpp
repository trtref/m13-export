/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/h_infinity_controller_params.hpp — LTI realisation +
// saturation bounds for the H∞ autopilot.
//
//
// **Why a separate header** (J-GS.1.6 / Rule #23 reuse): same
// cycle-break rationale as
// `jihad/gnc/three_loop_autopilot_params.hpp` — `HinfScheduler`
// returns `HInfControllerParams` from its `params_at(...)` query,
// so it depends on the params struct. Once `HInfController` gained
// `set_schedule(HinfScheduler)` (a value member of the scheduler
// type), the scheduler header had to be included from the
// controller header too — and the scheduler header was already
// including the controller header for the params struct. Cycle.
//
// Extracting the params struct here gives both consumers
// (controller + scheduler) a single non-cyclic source of truth:
//
//     h_infinity_controller_params.hpp   (this file)
//        ↑                       ↑
//        |                       |
//        |   hinf_scheduler.hpp ─┐
//        |                       |
//        └─── h_infinity_controller.hpp ←┘
//
// The struct holds the discrete-time LTI controller realisation
// (A_K, B_K, C_K, D_K) plus per-axis moment saturation, all of
// which are produced by an offline H∞ synthesis (LQG/LTR baseline
// via `jihad::design::design_lqg_ltr`, or MATLAB hinfsyn, etc.).

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// HInfControllerParams — discrete-time LTI controller realisation +
// per-axis moment saturation. Consumed by HInfController (the
// flight-side runtime) and HinfScheduler (the design-time
// bilinear-interp container).
// ---------------------------------------------------------------------------
struct HInfControllerParams {
    // Discrete-time LTI controller realisation:
    //     x_K[k+1] = A_K · x_K[k] + B_K · e[k]
    //     u[k]     = C_K · x_K[k] + D_K · e[k]
    // Caller-supplied (any synthesis); the default factory below
    // builds an LQG/LTR baseline for the canonical 6-state plant.
    Eigen::MatrixXd A_K;     // n_K × n_K
    Eigen::MatrixXd B_K;     // n_K × 6
    Eigen::MatrixXd C_K;     // 3   × n_K
    Eigen::MatrixXd D_K;     // 3   × 6

    // Per-axis moment saturation (roll, pitch, yaw) — same shape as
    // LqrController so the wizard keeps a single `moment_max` knob.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // Build an LQG/LTR baseline controller for the canonical 6-state
    // unit-inertia attitude+rate plant. `rho` is the LTR recovery
    // parameter (Doyle-Stein 1979); rho → ∞ asymptotically matches
    // LQR loop transfer. Default rho = 100.0 gives a controller
    // that is robust without being numerically pathological.
    //
    // Defined out-of-line in h_infinity_controller.cpp so this
    // header stays lightweight (no design/ltr_recovery.hpp pull-in).
    //
    // CATEGORY note: `make_lqg_default` lives in the design_only TU
    // `h_infinity_controller_design.cpp` (it runs the DARE/LQG-LTR
    // synthesis — Rule #6, Rule #8: not flight-linkable). The flight
    // binary MUST NOT call it.
    static HInfControllerParams make_lqg_default(Scalar dt = Scalar{0.01},
                                                   Scalar rho = Scalar{100.0});

    // Flight-safe noexcept factory: returns the *precomputed* output of
    // `make_lqg_default(0.01, 100.0)` baked as constants, so the flight
    // binary constructs the canonical 6-state H∞ controller WITHOUT the
    // design_only DARE/LQG-LTR solver (Rule #6 "gains pre-computed").
    // The baked constants are bit-for-bit identical to the sim's runtime
    // make_lqg_default(0.01, 100.0) (Rule #20/#101) — a parity test
    // enforces it. Regenerate with tools/gen_hinf_flight_default.py.
    // Defined out-of-line in the flight TU
    // h_infinity_controller_flight_default.cpp.
    static HInfControllerParams make_flight_default() noexcept;
};

}  // namespace jihad::gnc
