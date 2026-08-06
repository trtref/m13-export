/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/sdre_sdc_model.hpp — State-Dependent Coefficient (SDC) model
// builder for the SDRE autopilot.
//
// SDRE (Çimen 2008; Mracek & Cloutier 1998) re-expresses the nonlinear
// attitude/rate dynamics as the pointwise semi-linear "State-Dependent
// Coefficient" form
//
//     ẋ = A(x)·x + B(x)·u
//
// and re-solves the Riccati equation at every operating point. This header
// owns the single documented SDC factorisation JIHAD uses (Rule #34 —
// registered in `APPROXIMATION_REGISTRY.yaml::sdre-sdc-parameterization`;
// the factorisation of a nonlinear f(x)=A(x)·x is NON-UNIQUE for n>1
// (Çimen 2008 §2.2), so we pin ONE physical parameterisation rather than
// invent several).
//
// State / input contract (matches the LQR regulator, Rule #23):
//
//     x = [δθ_x, δθ_y, δθ_z, p, q, r]ᵀ ∈ ℝ⁶      // attitude error + body rates
//     u = [M_x, M_y, M_z]ᵀ            ∈ ℝ³      // commanded body moments
//
// Continuous SDC (before Euler discretisation), with the standard aero
// scalings
//
//     eff  = q̄ · S · d              // control-moment effectiveness  (per rad of δ)
//     damp = q̄ · S · d² / (2·V)     // rate-damping scaling          (per rad/s)
//
// A(x) blocks — each term physically justified (Euler's rigid-body
// equations + aerodynamic moments):
//
//   Kinematics (top-right = I): δθ̇ = ω        ⟹ A[0:3, 3:6] = I₃
//   Attitude-diagonal regulariser  A[i,i] = −ε   (i∈{0,1,2}), tiny positive
//     ε — keeps the open-loop poles off the imaginary axis so the Riccati
//     fixed point is well-conditioned (same trick the LQR make_default and
//     the DARE solver rely on).
//   Static aero stiffness (weathercock; roll has none — Cl carries no φ
//     dependence):
//       A[4,1] = Cm_α · eff / Iyy               // pitch attitude → pitch moment
//       A[5,2] = Cn_β · eff / Izz               // yaw   attitude → yaw   moment
//   Rate damping (diagonal of the rate block):
//       A[3,3] = Cl_p · damp / Ixx              // roll  damping
//       A[4,4] = Cm_q · damp / Iyy              // pitch damping
//       A[5,5] = Cn_r · damp / Izz              // yaw   damping
//   Gyroscopic coupling — the SDC factorisation of the bilinear Euler
//     cross terms (Iyy−Izz)qr, (Izz−Ixx)rp, (Ixx−Iyy)pq. We pin the
//     factorisation that attributes each product to its SECOND factor's
//     state column (the documented, non-unique choice, D3):
//       A[3,5] = (Iyy − Izz)·q / Ixx            // (Iyy−Izz)·q·r → coeff on r
//       A[4,5] = (Izz − Ixx)·p / Iyy            // (Izz−Ixx)·r·p → coeff on r
//       A[5,4] = (Ixx − Iyy)·p / Izz            // (Ixx−Iyy)·p·q → coeff on q
//
// B(x) blocks (control-moment effectiveness):
//       B[3,0] = Cl_δ · eff / Ixx
//       B[4,1] = Cm_δ · eff / Iyy
//       B[5,2] = Cn_δ · eff / Izz
//
// Euler first-order discretisation (Rule #34 —
// `sdre-euler-discretization`; adequate at the ~100–1000 Hz control rate,
// dt ≤ 0.01 s):
//
//       A_d = I + A·dt ,   B_d = B·dt
//
// **Adversarial-safe** (Rule #12): a non-positive or non-finite inertia,
// a non-finite q̄/V/dt, or a near-zero airspeed each degrade the affected
// term gracefully — the rate-damping scaling is zeroed when V < a small
// floor (aerodynamic damping vanishes at near-zero airspeed anyway, and
// this avoids the q̄·…/V division blowing up), and a degenerate inertia /
// dt sets `valid = false` so the controller falls back rather than solving
// a Riccati equation on a poisoned model (Rule #13 fail-loud upstream).
//
// **Determinism** (Rule #20): pure function of its arguments — no RNG, no
// clock, no static state.
//
// @req SR-CTL-SDRE-002

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SdcAeroModel — the airframe constants the SDC builder needs. Populated by
// the SDRE controller from its (catalog-derived, Rule #37) params. Kept a
// standalone POD so `build_sdc` is unit-testable without a controller.
// ---------------------------------------------------------------------------
struct SdcAeroModel {
    // Pitch-plane aero moment derivatives.
    Scalar cm_alpha_per_rad = 0;   // static pitch stiffness  (Cm_α)
    Scalar cm_delta_per_rad = 0;   // pitch control effectiveness (Cm_δ)
    Scalar cm_q = 0;               // pitch damping           (Cm_q)
    // Yaw-plane aero moment derivatives.
    Scalar cn_beta_per_rad = 0;    // static yaw stiffness    (Cn_β)
    Scalar cn_delta_per_rad = 0;   // yaw control effectiveness (Cn_δ)
    Scalar cn_r = 0;               // yaw damping             (Cn_r)
    // Roll-plane aero moment derivatives (no static stiffness in roll).
    Scalar cl_delta_per_rad = 0;   // roll control effectiveness (Cl_δ)
    Scalar cl_p = 0;               // roll damping            (Cl_p)
    // Geometry.
    Scalar ref_area_m2 = 0;        // S_ref
    Scalar ref_length_m = 0;       // d_ref
    // Inertia (principal, body frame).
    Scalar Ixx = 0, Iyy = 0, Izz = 0;
    // Attitude-diagonal regulariser (tiny positive ε).
    Scalar attitude_reg_eps = 1.0e-3;
    // Airspeed floor below which aerodynamic damping is zeroed (m/s).
    Scalar airspeed_floor_mps = 1.0;
};

// ---------------------------------------------------------------------------
// SdcMatrices — the discrete (A_d, B_d) pair at one operating point.
//   `valid == false` ⇒ the airframe geometry / inertia / dt was degenerate
//   and the matrices must NOT be fed to the Riccati solver.
// ---------------------------------------------------------------------------
struct SdcMatrices {
    Eigen::Matrix<Scalar, 6, 6> A_d = Eigen::Matrix<Scalar, 6, 6>::Identity();
    Eigen::Matrix<Scalar, 6, 3> B_d = Eigen::Matrix<Scalar, 6, 3>::Zero();
    bool valid = false;
};

// ---------------------------------------------------------------------------
// build_sdc — construct the discrete SDC matrices at the operating point
// (q̄, V, p, q, r) for the airframe `m` and control period `dt`.
//
// Pure + noexcept (Rule #20 / Rule #26). See the file-level comment for the
// full term-by-term derivation and the adversarial-degradation contract.
// ---------------------------------------------------------------------------
SdcMatrices build_sdc(const SdcAeroModel& m, Scalar q_bar_pa,
                      Scalar airspeed_mps, Scalar p, Scalar q, Scalar r,
                      Scalar dt) noexcept;

}  // namespace jihad::gnc
