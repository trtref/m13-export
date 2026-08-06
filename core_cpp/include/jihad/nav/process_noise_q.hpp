// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/nav/process_noise_q.hpp — Shared error-state process-noise (Q) builder.
//
//
// Single source of truth for the discrete process-noise covariance Q added in
// EKF15 / EKF22 / UKF15 / CKF15 predict() (Rule #23 — the 4-line block was
// copy-pasted across all four filters). J-R7.64 replaces the diagonal-only
// approximation with the EXACT continuous-white-noise-acceleration (CWNA) van
// Loan discretization for the position-velocity block:
//
//   Q[pos,pos] = φ_a·dt³/3   Q[pos,vel] = Q[vel,pos] = φ_a·dt²/2   Q[vel,vel] = φ_a·dt
//
// where φ_a = accel_noise_density² is the white-acceleration PSD. A white
// acceleration drives BOTH velocity (its 1st integral) AND position (its 2nd
// integral) with the exact cross-coupling above. Derivation (van Loan):
//   Q_d = ∫₀^dt e^{Fτ} G φ_a Gᵀ e^{Fᵀτ} dτ  with F=[[0,1],[0,0]], G=[0,1]ᵀ
//       = φ_a · [[dt³/3, dt²/2], [dt²/2, dt]].
// References: Bar-Shalom, *Estimation with Applications to Tracking and
// Navigation*, §6.2.2 (eq 6.2.3-7); Brown & Hwang, *Introduction to Random
// Signals*, §5.4.
//
// The PREVIOUS form kept only Q[vel,vel]=φ_a·dt and dropped the pos + cross
// terms (position covariance grew only through the F·P·Fᵀ coupling). That is
// exact as dt→0 but a growing under-estimate of position covariance at coarse
// dt — not a dt bug, a model simplification, now completed. This is the CWNA
// (PSD-based) form, consistent with the existing φ_a·dt velocity term — NOT the
// DWNA per-step-variance form (dt⁴/4, dt³/2, dt²) used by the kinematic
// `gnc/mht_tracker.cpp` target tracker (which parameterises q as a per-step
// acceleration variance, not a PSD; mixing the two would be inconsistent).
//
// Attitude is the 1st integral of gyro white noise (there is no 2nd-integral
// attitude state) ⇒ Q[att,att]=φ_g·dt with no cross-coupling. Biases are
// random walks (φ_rw·dt).
//
// IEEE 754 audit (Rule #12):
// - Pure arithmetic on finite φ, dt ⇒ finite Q (no division by a variable, no
//   matrix solve, no NaN path). The caller floors/validates dt before calling.
// - PSD by construction: the 2×2 pos-vel sub-block has determinant
//   φ_a²·dt⁴/12 ≥ 0 and trace > 0, so it is PSD; the diagonal att/bias terms
//   are ≥ 0. Symmetric by construction (the two cross blocks are equal).
// dt-safety (Rule #20): every entry is φ·dtⁿ with φ a dt-independent PSD, so
//   the injected covariance scales correctly with the integration step (no F16
//   regression — same property the previous φ_a·dt term had).
// Rule #25: φ_a unit = (m/s²)²/Hz; φ_g = (rad/s)²/Hz; named intermediates.
//
// @req SR-TIM-003 SR-PER-005 SR-NAV-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// Add the 15-state error-state process noise into the top-left 15×15 block of
// Q (CWNA position-velocity block + attitude + gyro/accel bias random walks).
// Templated on Dim so EKF15/UKF15/CKF15 (Dim=15) and EKF22 (Dim=22 — the caller
// adds the mag/baro extras afterwards) share the identical core. Q must be
// zero-initialised by the caller; the block writes are additive so they compose
// with any caller-added extras. dt is assumed > 0 (the filters return early on
// dt ≤ 0 before reaching this).
template <int Dim>
inline void add_error_state_process_noise(
    Eigen::Matrix<Scalar, Dim, Dim>& Q, const ProcessNoise& pn, Scalar dt) {
    static_assert(Dim >= kEkf15Dim,
                  "Q must hold at least the 15-state error block");
    const Scalar phi_a = pn.accel_noise_density * pn.accel_noise_density;
    const Scalar phi_g = pn.gyro_noise_density * pn.gyro_noise_density;
    const Scalar phi_bg = pn.gyro_bias_random_walk * pn.gyro_bias_random_walk;
    const Scalar phi_ba = pn.accel_bias_random_walk * pn.accel_bias_random_walk;
    const Scalar dt2 = dt * dt;
    const Scalar dt3 = dt2 * dt;
    const Matrix3 I3 = Matrix3::Identity();

    // CWNA position-velocity block (white-acceleration PSD φ_a).
    Q.template block<3, 3>(IDX_POS, IDX_POS) += I3 * (phi_a * dt3 / 3.0);
    Q.template block<3, 3>(IDX_POS, IDX_VEL) += I3 * (phi_a * dt2 / 2.0);
    Q.template block<3, 3>(IDX_VEL, IDX_POS) += I3 * (phi_a * dt2 / 2.0);
    Q.template block<3, 3>(IDX_VEL, IDX_VEL) += I3 * (phi_a * dt);

    // Attitude (gyro white noise — 1st integral, no cross-coupling).
    Q.template block<3, 3>(IDX_ATT, IDX_ATT) += I3 * (phi_g * dt);

    // Gyro + accel bias random walks.
    Q.template block<3, 3>(IDX_BG, IDX_BG) += I3 * (phi_bg * dt);
    Q.template block<3, 3>(IDX_BA, IDX_BA) += I3 * (phi_ba * dt);
}

}  // namespace jihad::nav
