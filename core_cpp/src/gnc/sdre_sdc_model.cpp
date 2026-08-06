/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
//
// sdre_sdc_model.cpp — State-Dependent Coefficient (SDC) matrix builder.
// See jihad/gnc/sdre_sdc_model.hpp for the full derivation, the pinned
// (non-unique) factorisation choice, and the adversarial-degradation
// contract.
//
// @req SR-CTL-SDRE-002

#include "jihad/gnc/sdre_sdc_model.hpp"

#include <cmath>

namespace jihad::gnc {

SdcMatrices build_sdc(const SdcAeroModel& m, Scalar q_bar_pa,
                      Scalar airspeed_mps, Scalar p, Scalar q, Scalar r,
                      Scalar dt) noexcept {
    SdcMatrices out;  // A_d = I, B_d = 0, valid = false by default.

    // --- Degeneracy gates (Rule #12 / Rule #13 upstream) ---------------
    // A non-positive or non-finite inertia, or a non-positive / non-finite
    // dt, poisons every division below. Refuse to build (valid stays
    // false) so the controller falls back rather than solving a Riccati
    // equation on garbage.
    if (!(m.Ixx > Scalar{0}) || !(m.Iyy > Scalar{0}) ||
        !(m.Izz > Scalar{0}) || !std::isfinite(m.Ixx) ||
        !std::isfinite(m.Iyy) || !std::isfinite(m.Izz)) {
        return out;
    }
    if (!(dt > Scalar{0}) || !std::isfinite(dt)) {
        return out;
    }
    // Non-finite operating point ⇒ cannot form a meaningful model.
    if (!std::isfinite(q_bar_pa) || !std::isfinite(airspeed_mps) ||
        !std::isfinite(p) || !std::isfinite(q) || !std::isfinite(r)) {
        return out;
    }

    const Scalar S = m.ref_area_m2;
    const Scalar d = m.ref_length_m;
    // Clamp q̄ to be non-negative — a negative dynamic pressure is
    // unphysical and would flip every aero-moment sign.
    const Scalar q_bar = q_bar_pa > Scalar{0} ? q_bar_pa : Scalar{0};

    // Control-moment effectiveness and rate-damping scalings.
    const Scalar eff = q_bar * S * d;  // per rad of control deflection
    // Rate damping ∝ q̄·S·d²/(2V). Aerodynamic damping vanishes at
    // near-zero airspeed; zero it below the floor to avoid the /V blow-up
    // (and because q̄ itself → 0 there physically).
    Scalar damp = Scalar{0};
    if (airspeed_mps > m.airspeed_floor_mps) {
        damp = q_bar * S * d * d / (Scalar{2} * airspeed_mps);
    }

    // --- Continuous SDC A(x) -------------------------------------------
    Eigen::Matrix<Scalar, 6, 6> A = Eigen::Matrix<Scalar, 6, 6>::Zero();

    // Kinematics: δθ̇ = ω  ⟹  top-right 3×3 block = I.
    A(0, 3) = Scalar{1};
    A(1, 4) = Scalar{1};
    A(2, 5) = Scalar{1};

    // Attitude-diagonal regulariser (tiny negative ε; magnitude taken
    // from a non-negative eps to avoid an accidental sign flip).
    const Scalar eps = std::isfinite(m.attitude_reg_eps) &&
                               m.attitude_reg_eps > Scalar{0}
                           ? m.attitude_reg_eps
                           : Scalar{0};
    A(0, 0) = -eps;
    A(1, 1) = -eps;
    A(2, 2) = -eps;

    // Static aero stiffness (weathercock). Roll has none.
    A(4, 1) = m.cm_alpha_per_rad * eff / m.Iyy;  // pitch attitude → pitch moment
    A(5, 2) = m.cn_beta_per_rad * eff / m.Izz;   // yaw   attitude → yaw   moment

    // Rate damping (diagonal of the rate block).
    A(3, 3) = m.cl_p * damp / m.Ixx;  // roll  damping
    A(4, 4) = m.cm_q * damp / m.Iyy;  // pitch damping
    A(5, 5) = m.cn_r * damp / m.Izz;  // yaw   damping

    // Gyroscopic coupling — pinned SDC factorisation (D3): each bilinear
    // Euler product attributed to its second factor's state column.
    A(3, 5) = (m.Iyy - m.Izz) * q / m.Ixx;  // (Iyy−Izz)·q·r → coeff on r
    A(4, 5) = (m.Izz - m.Ixx) * p / m.Iyy;  // (Izz−Ixx)·r·p → coeff on r
    A(5, 4) = (m.Ixx - m.Iyy) * p / m.Izz;  // (Ixx−Iyy)·p·q → coeff on q

    // --- Continuous SDC B(x) -------------------------------------------
    Eigen::Matrix<Scalar, 6, 3> B = Eigen::Matrix<Scalar, 6, 3>::Zero();
    B(3, 0) = m.cl_delta_per_rad * eff / m.Ixx;  // roll  control
    B(4, 1) = m.cm_delta_per_rad * eff / m.Iyy;  // pitch control
    B(5, 2) = m.cn_delta_per_rad * eff / m.Izz;  // yaw   control

    // --- Euler first-order discretisation ------------------------------
    out.A_d = Eigen::Matrix<Scalar, 6, 6>::Identity() + A * dt;
    out.B_d = B * dt;

    // Final finiteness check — an overflow anywhere above (e.g. absurd
    // eff × 1/I) must not reach the solver.
    if (!out.A_d.allFinite() || !out.B_d.allFinite()) {
        out.A_d = Eigen::Matrix<Scalar, 6, 6>::Identity();
        out.B_d = Eigen::Matrix<Scalar, 6, 3>::Zero();
        out.valid = false;
        return out;
    }

    out.valid = true;
    return out;
}

}  // namespace jihad::gnc
