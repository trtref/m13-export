// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/spin_stabilization.cpp — R3.8.3 implementation.
// @req SR-SPN-001 @req SR-SPN-002 @req SR-SPN-003 @req SR-SPN-004 @req SR-SPN-005
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/physical_envelope.hpp"
#include "jihad/dynamics/spin_stabilization.hpp"

#include <cmath>
#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
const char* spin_verdict_label(SpinVerdict v) noexcept
{
    switch (v) {
        case SpinVerdict::Unstable:     return "unstable";
        case SpinVerdict::Marginal:     return "marginal";
        case SpinVerdict::Stable:       return "stable";
        case SpinVerdict::Insufficient: return "insufficient";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 3, 1>
SpinStabilizationModel::magnus_force_body(Scalar Cyp, Scalar Czp,
                                          Scalar q_pa, Scalar S_ref_m2,
                                          Scalar D_m, Scalar omega_spin_rad_s,
                                          Scalar V_inf_m_s,
                                          Scalar sideslip_rad) noexcept
{
    Eigen::Matrix<Scalar, 3, 1> F;
    F.setZero();

    // Guard: any non-positive geometric / aero quantity → no force.
    if (V_inf_m_s <= 0.0) return F;
    if (q_pa      <= 0.0) return F;
    if (D_m       <= 0.0) return F;
    if (S_ref_m2  <= 0.0) return F;
    if (omega_spin_rad_s == 0.0) return F;             // exact zero → no force

    // Common scalar:
    //   k = q · S_ref · ω_spin · D / V_∞
    const Scalar k = q_pa * S_ref_m2 * omega_spin_rad_s * D_m / V_inf_m_s;

    F[0] = 0.0;
    F[1] =  Cyp * k;
    F[2] = -Czp * k * std::sin(sideslip_rad);
    return F;
}

// ---------------------------------------------------------------------------
Eigen::Matrix<Scalar, 3, 1>
SpinStabilizationModel::precession_omega_body(Scalar I_x_kg_m2,
                                              Scalar omega_spin_rad_s,
                                              Scalar tau_y_Nm,
                                              Scalar tau_z_Nm) noexcept
{
    Eigen::Matrix<Scalar, 3, 1> w;
    w.setZero();

    if (I_x_kg_m2 <= 0.0)         return w;
    if (omega_spin_rad_s == 0.0)  return w;            // exact zero → no precession

    const Scalar H = I_x_kg_m2 * omega_spin_rad_s;     // signed angular momentum

    // Right-hand rule: a +y torque produces +z precession, a +z torque
    // produces -y precession (about a body whose spin axis is +x).
    w[0] = 0.0;
    w[1] = -tau_z_Nm / H;
    w[2] =  tau_y_Nm / H;
    return w;
}

// ---------------------------------------------------------------------------
Scalar SpinStabilizationModel::spin_decay_rate_rad_s2(Scalar Clp, Scalar q_pa,
                                                     Scalar S_ref_m2,
                                                     Scalar D_m,
                                                     Scalar I_x_kg_m2,
                                                     Scalar omega_spin_rad_s) noexcept
{
    if (q_pa      <= 0.0)        return 0.0;
    if (S_ref_m2  <= 0.0)        return 0.0;
    if (D_m       <= 0.0)        return 0.0;
    if (I_x_kg_m2 <= 0.0)        return 0.0;
    if (omega_spin_rad_s == 0.0) return 0.0;

    return (Clp * q_pa * S_ref_m2 * D_m / I_x_kg_m2) * omega_spin_rad_s;
}

// ---------------------------------------------------------------------------
Scalar SpinStabilizationModel::stability_factor_sg(Scalar I_x_kg_m2,
                                                   Scalar I_y_kg_m2,
                                                   Scalar omega_spin_rad_s,
                                                   Scalar q_pa, Scalar S_ref_m2,
                                                   Scalar D_m, Scalar Cma) noexcept
{
    if (omega_spin_rad_s == 0.0) return 0.0;
    if (q_pa     <= 0.0)         return 0.0;
    if (I_y_kg_m2 <= 0.0)        return 0.0;
    if (D_m       <= 0.0)        return 0.0;
    if (S_ref_m2  <= 0.0)        return 0.0;
    if (Cma      <= 0.0)         return 0.0;

    const Scalar H     = I_x_kg_m2 * omega_spin_rad_s;
    const Scalar denom = 4.0 * I_y_kg_m2 * q_pa * S_ref_m2 * D_m * Cma;
    if (denom <= 0.0) return 0.0;                      // belt-and-braces
    return (H * H) / denom;
}

// ---------------------------------------------------------------------------
// Constructor — validates spec and auto-derives reference area when zero.
// ---------------------------------------------------------------------------
SpinStabilizationModel::SpinStabilizationModel(SpinStabilizationSpec spec)
    : spec_(std::move(spec))
{
    if (spec_.body_diameter_m <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: body_diameter_m must be > 0"));
    }
    // J-R7.34.PAGE17-ENVELOPE-FOLLOWUP — Rule #32 closure (extends the
    // half-check above with a full-envelope upper bound on body_diameter
    // + first-time pre-condition checks on magnus + rolling_damping that
    // pre-fix had ZERO validation). The `<= 0.0` throw is kept for the
    // friendlier "forgot to set diameter" message; the envelope helpers
    // reject the adversarial cases (e.g. 5 m diameter from a fuzzer,
    // negative magnus coefficient, positive rolling damping which would
    // GROW the spin rate over time). The asymmetric NEGATIVE bound on
    // rolling damping enforces the McCoy §9.4 sign convention — a
    // positive C_lp produces ṗ = +α·p² (unstable spin growth) which the
    // simplified single-mode spin-decay ODE cannot represent honestly.
    physical_envelope::assert_vehicle_aero_spin_body_diameter_m(
        spec_.body_diameter_m);
    physical_envelope::assert_vehicle_aero_spin_magnus_coefficient(
        spec_.magnus_coeff_y_per_rad);
    physical_envelope::assert_vehicle_aero_spin_magnus_coefficient(
        spec_.magnus_coeff_z_per_rad);
    physical_envelope::assert_vehicle_aero_spin_rolling_damping_coefficient(
        spec_.rolling_damping_coeff);
    if (spec_.I_x_kg_m2 <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: I_x_kg_m2 must be > 0"));
    }
    if (spec_.I_y_kg_m2 <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: I_y_kg_m2 must be > 0"));
    }
    if (spec_.pitching_moment_coeff_alpha <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: pitching_moment_coeff_alpha must be > 0"));
    }
    if (spec_.min_airspeed_m_s <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: min_airspeed_m_s must be > 0"));
    }
    if (spec_.min_spin_rate_rad_s <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: min_spin_rate_rad_s must be > 0"));
    }
    if (spec_.reference_area_m2 < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: reference_area_m2 must be >= 0 "
            "(use 0 to auto-derive from diameter)"));
    }
    if (spec_.reference_area_m2 == 0.0) {
        const Scalar r = 0.5 * spec_.body_diameter_m;
        spec_.reference_area_m2 = jihad::constants::PI * r * r;
    }
    // J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — Rule #13 fail-loud
    // envelope on the Magnus dispersion multiplier. Mirrors the
    // Pydantic [0.1, 10.0] bounds on RunRequest.magnus_multiplier and
    // the AerodynamicsConfig::Magnus_multiplier validator in
    // py_glue/m13_py/server/presets.py. A silent clamp here would
    // hide an out-of-band operator input or a buggy MC dispersion
    // sampler. Default 1.0 keeps every existing constructor bit-exact.
    if (!(spec_.magnus_multiplier >= 0.1 && spec_.magnus_multiplier <= 10.0)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SpinStabilizationSpec: magnus_multiplier must be in [0.1, 10.0] "
            "(default 1.0 ⇒ no scaling; see J-MC.AERO.TIER2.MAGNUS-WIRE)."));
    }
}

// ---------------------------------------------------------------------------
// Stateless evaluation
// ---------------------------------------------------------------------------
SpinStabilizationState
SpinStabilizationModel::evaluate(const SpinStabilizationInputs& in) const
{
    SpinStabilizationState s;

    const bool airspeed_ok = (in.airspeed_m_s    >= spec_.min_airspeed_m_s);
    const bool spinrate_ok = (std::abs(in.omega_spin_rad_s)
                              >= spec_.min_spin_rate_rad_s);

    // ---- Magnus -----------------------------------------------------------
    // J-MC.AERO.TIER2.MAGNUS-WIRE (2026-06-07) — apply the dispersion
    // multiplier uniformly on (C_Y_p, C_Z_p) just before evaluating
    // the static helper. The static helper keeps its raw-coefficient
    // signature (bit-exact for any caller probing it directly), and
    // the wire is local to this evaluate() call. Multiplier=1.0 ⇒
    // bit-exact pre-J-MC.AERO.TIER2.MAGNUS-WIRE (Rule #20).
    if (airspeed_ok) {
        s.magnus_force_body_N = magnus_force_body(
            spec_.magnus_coeff_y_per_rad * spec_.magnus_multiplier,
            spec_.magnus_coeff_z_per_rad * spec_.magnus_multiplier,
            in.dynamic_pressure_pa,
            spec_.reference_area_m2,
            spec_.body_diameter_m,
            in.omega_spin_rad_s,
            in.airspeed_m_s,
            in.sideslip_rad);
    }
    // else: zero (already initialised)

    // ---- Precession -------------------------------------------------------
    if (spinrate_ok) {
        s.precession_omega_body_rad_s = precession_omega_body(
            spec_.I_x_kg_m2,
            in.omega_spin_rad_s,
            in.applied_torque_y_Nm,
            in.applied_torque_z_Nm);
    }

    // ---- Spin decay -------------------------------------------------------
    s.spin_decay_rate_rad_s2 = spin_decay_rate_rad_s2(
        spec_.rolling_damping_coeff,
        in.dynamic_pressure_pa,
        spec_.reference_area_m2,
        spec_.body_diameter_m,
        spec_.I_x_kg_m2,
        in.omega_spin_rad_s);

    // ---- Stability factor -------------------------------------------------
    if (airspeed_ok && spinrate_ok) {
        s.stability_factor_sg = stability_factor_sg(
            spec_.I_x_kg_m2,
            spec_.I_y_kg_m2,
            in.omega_spin_rad_s,
            in.dynamic_pressure_pa,
            spec_.reference_area_m2,
            spec_.body_diameter_m,
            spec_.pitching_moment_coeff_alpha);
    }

    return s;
}

// ---------------------------------------------------------------------------
// Verdict — Murphy ladder + Insufficient bypass
// ---------------------------------------------------------------------------
SpinVerdict
SpinStabilizationModel::verdict(const SpinStabilizationInputs& in,
                                const SpinStabilizationState& s) const noexcept
{
    if (in.airspeed_m_s < spec_.min_airspeed_m_s)
        return SpinVerdict::Insufficient;
    if (std::abs(in.omega_spin_rad_s) < spec_.min_spin_rate_rad_s)
        return SpinVerdict::Insufficient;

    // Sg = 0 with the floors satisfied means the dynamic-pressure or aero
    // coefficient inputs are degenerate (e.g. q ≤ 0).  Treat as Insufficient
    // rather than reporting a misleading "Unstable".
    if (s.stability_factor_sg <= 0.0)
        return SpinVerdict::Insufficient;

    if (s.stability_factor_sg < 1.0) return SpinVerdict::Unstable;
    if (s.stability_factor_sg < 2.0) return SpinVerdict::Marginal;
    return SpinVerdict::Stable;
}

}  // namespace jihad::dynamics
