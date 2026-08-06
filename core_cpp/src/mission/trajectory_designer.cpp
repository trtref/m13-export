// SPDX-License-Identifier: Apache-2.0
// jihad/mission/trajectory_designer.cpp — analytical KPI estimation +
// triplet builder.
//
// CATEGORY: design_only

#include "jihad/mission/trajectory_designer.hpp"
#include "jihad/mission/targeting_solver.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// Approximate KPIs from a Lambert trajectory.
//
// max-Q estimate:
//   * Peak dynamic pressure occurs near 10-15 km altitude on ascent for
//     tactical missiles. We approximate q_max ≈ 0.5 ρ_peak v_peak² where
//     v_peak ≈ 0.85 v_burnout and ρ_peak = 0.4 kg/m³ (≈ 7.5 km ISA).
//
// max-G estimate (rocket-aware):
//   * max( boost axial load, re-entry deceleration ).
//   * Boost = rocket T/W at each stage burnout (Isp·g0·prop/burn ÷ mass·g0) —
//     the channel that makes max-G depend on the ROCKET, not just geometry.
//   * Re-entry = Allen & Eggers (NACA TR 1381, 1958) peak ballistic
//     deceleration V_E²·sin|γ_E|/(2·e·H·g0); β-INDEPENDENT by construction (β
//     sets the peak-g ALTITUDE, not its magnitude), so no ballistic-coefficient
//     term is needed — see the helpers below.
//
// max-heating estimate (W/m²):
//   * Stagnation-point heat flux from Sutton-Graves correlation:
//       q_dot = K · sqrt(ρ / R_n) · v³
//     K ≈ 1.74e-4 (SI), R_n = nose radius (assume 0.05 m), ρ peak at 30 km
//     during reentry.
//
// All approximations are *order-of-magnitude* and intended for pre-Stage-2.10
// constraint screening only. Phase 3.5.2 numerical shooting (deferred) and
// Phase 4 simulator runs produce true KPIs.
// ---------------------------------------------------------------------------
namespace {

// Atmospheric density scale height [m] for the Allen-Eggers entry model. The
// US Standard Atmosphere 1976 density e-folds over ≈ 7-8 km in the troposphere /
// lower stratosphere where ballistic peak-g forms; 7500 m is the standard mean
// used for entry-deceleration estimates.
constexpr Scalar ATMOS_SCALE_HEIGHT_M = 7500.0;
// Euler's number (std::exp(1) is not constexpr before C++26).
constexpr Scalar EULER_E = 2.718281828459045;

// Peak boost axial acceleration [g] from the rocket's real staging — the felt
// load peaks at each stage's burnout (minimum mass that stage still pushes).
// Average thrust per stage F = Isp·g0·prop/burn_time (the same impulse the 6-DOF
// integrates); peak boost-g of stage i = F_i / (mass_at_burnout_i · g0). Returns
// the max over stages, or 0 when the capability is invalid/empty (the caller
// then uses the re-entry term only — no fabricated boost load, Rule #36). Mass
// bookkeeping mirrors `staged_delta_v_mps` (Rule #23).
//
// IEEE 754 audit (Rule #12): every divisor is checked > 0 + finite before use;
// degenerate stages (Isp/prop/burn ≤ 0) contribute 0, never NaN/Inf.
Scalar peak_boost_axial_g(const RocketCapability& cap) {
    if (!cap.valid || cap.stages.empty()) {
        return 0.0;
    }
    Scalar stack_mass_kg = cap.payload_mass_kg;
    for (const auto& stage : cap.stages) {
        stack_mass_kg += stage.dry_mass_kg + stage.propellant_mass_kg;
    }
    if (!std::isfinite(stack_mass_kg) || stack_mass_kg <= 0.0) {
        return 0.0;
    }
    Scalar peak_g = 0.0;
    for (const auto& stage : cap.stages) {
        const Scalar mass_at_burnout_kg = stack_mass_kg - stage.propellant_mass_kg;
        const bool stage_burns =
            std::isfinite(mass_at_burnout_kg) && mass_at_burnout_kg > 0.0 &&
            stage.isp_s > 0.0 && stage.propellant_mass_kg > 0.0 &&
            stage.burn_time_s > 0.0;
        if (stage_burns) {
            const Scalar avg_thrust_n = stage.isp_s * jihad::constants::G0 *
                                        stage.propellant_mass_kg / stage.burn_time_s;
            const Scalar boost_g =
                avg_thrust_n / (mass_at_burnout_kg * jihad::constants::G0);
            if (std::isfinite(boost_g) && boost_g > peak_g) {
                peak_g = boost_g;
            }
        }
        // Jettison this stage's dry mass before the next stage burns.
        Scalar next_stack_kg = mass_at_burnout_kg - stage.dry_mass_kg;
        if (!std::isfinite(next_stack_kg) || next_stack_kg <= 0.0) {
            next_stack_kg = cap.payload_mass_kg;
        }
        stack_mass_kg = next_stack_kg;
    }
    return std::isfinite(peak_g) ? peak_g : 0.0;
}

// Re-entry peak deceleration [g] — Allen & Eggers (NACA TR 1381, 1958): for a
// ballistic (non-lifting) entry the PEAK deceleration is
//   n = V_E² · sin|γ_E| / (2·e·H·g0),
// which is INDEPENDENT of the ballistic coefficient β = m/(Cd·S) — β sets the
// ALTITUDE of peak-g, not its magnitude. So the absence of a β term is correct,
// NOT a gap (Rule #34). The entry state comes from the vacuum arc: horizontal
// speed is conserved (V_h = V_burnout·cos γ_b), vertical speed is gained falling
// from apogee (V_v = √(2·g0·apogee)); thus V_E = √(V_h² + V_v²) and
// sin γ_E = V_v / V_E, so n = V_E·V_v / (2·e·H·g0). Both terms come straight
// from the Lambert solution, so a steeper / faster shape reads higher.
//
// IEEE 754 audit (Rule #12): non-finite / non-positive entry energy → 0.
Scalar reentry_peak_decel_g(const LambertOutput& lam) {
    if (!lam.feasible) {
        return 0.0;
    }
    const Scalar v_horizontal_mps =
        lam.burnout_speed_mps * std::cos(lam.burnout_gamma_rad);
    const Scalar v_vertical_mps =
        std::sqrt(std::max(Scalar{0.0}, 2.0 * jihad::constants::G0 * lam.apogee_m));
    const Scalar v_entry_sq =
        v_horizontal_mps * v_horizontal_mps + v_vertical_mps * v_vertical_mps;
    if (!std::isfinite(v_entry_sq) || v_entry_sq <= 0.0) {
        return 0.0;
    }
    const Scalar n_g = std::sqrt(v_entry_sq) * v_vertical_mps /
                       (2.0 * EULER_E * ATMOS_SCALE_HEIGHT_M * jihad::constants::G0);
    return (std::isfinite(n_g) && n_g > 0.0) ? n_g : 0.0;
}

}  // namespace

TrajectoryKPIs estimate_kpis_from_lambert(const LambertOutput& lam,
                                          const RocketCapability& rocket) {
    TrajectoryKPIs k;
    if (!lam.feasible) {
        return k;
    }
    k.range_m = lam.ground_range_m;
    k.tof_s   = lam.tof_s;
    k.apogee_m = lam.apogee_m;

    const Scalar v_b = lam.burnout_speed_mps;

    // ---------- Max-Q -------------------------------------------------------
    // Peak dynamic pressure occurs during *ascent* around 7-12 km altitude
    // when the rocket is still accelerating. For tactical class the
    // velocity at max-Q is ~ 30-40 % of burnout velocity.
    constexpr Scalar RHO_PEAK_ASCENT = 0.5;     // kg/m³ at ≈ 7 km
    const Scalar v_q_peak = 0.35 * v_b;
    k.max_q_pa = 0.5 * RHO_PEAK_ASCENT * v_q_peak * v_q_peak;

    // ---------- Max-G: peak structural axial load over the flight -----------
    // The larger of two physically-derived terms (replaces the former
    // apogee-only heuristic that ignored the rocket — Rule #15/#19/#37):
    //   * boost axial load = rocket T/W at each stage burnout (rocket-derived);
    //   * re-entry decel    = Allen-Eggers V_E²·sinγ_E/(2eHg0) (trajectory +
    //                         shape, β-independent — see helper notes).
    // An invalid rocket ⇒ only the re-entry term contributes (Rule #36).
    const Scalar boost_axial_g   = peak_boost_axial_g(rocket);
    const Scalar reentry_decel_g = reentry_peak_decel_g(lam);
    k.max_g = std::max(boost_axial_g, reentry_decel_g);

    // ---------- Max-heating (Sutton-Graves) ---------------------------------
    // q_dot = K · sqrt(ρ / R_n) · V³
    constexpr Scalar K_SUTTON = 1.74e-4;
    constexpr Scalar NOSE_RADIUS_M = 0.05;
    constexpr Scalar RHO_PEAK_REENTRY = 0.05;     // ≈ 30 km altitude
    constexpr Scalar G_SI = jihad::constants::G0;
    const Scalar v_entry = std::sqrt(std::max(Scalar{1.0},
                                v_b * v_b + 2.0 * G_SI * lam.apogee_m * 0.5));
    k.max_heating_w_m2 = K_SUTTON
                          * std::sqrt(RHO_PEAK_REENTRY / NOSE_RADIUS_M)
                          * v_entry * v_entry * v_entry;
    return k;
}

// ---------------------------------------------------------------------------
// design_ballistic_triplet
// ---------------------------------------------------------------------------
std::vector<TrajectorySolution> design_ballistic_triplet(
    const DesignerInput& in) {

    LambertInput li;
    li.launch_lat_rad = in.launch_lat_rad;
    li.launch_lon_rad = in.launch_lon_rad;
    li.launch_alt_m   = in.launch_alt_m;
    li.impact_lat_rad = in.impact_lat_rad;
    li.impact_lon_rad = in.impact_lon_rad;
    li.impact_alt_m   = in.impact_alt_m;
    li.burnout_altitude_m = in.burnout_altitude_m;
    li.range_tol_m = 200.0;  // allow-hardcoded-physics: Lambert solver convergence tolerance (Rule #25 numeric, not a derived physical output)

    LambertTriplet trip = solve_lambert_triplet(li);

    auto build = [&in](const LambertOutput& lam, TrajectoryShape shape) {
        TrajectorySolution s;
        s.shape = shape;
        if (!lam.feasible) {
            s.feasible = false;
            s.infeasibility_reason = lam.reason.empty()
                ? "lambert infeasible" : lam.reason;
            return s;
        }
        s.kpis = estimate_kpis_from_lambert(lam, in.rocket);
        s.launch = burnout_to_launch_params(lam, in.payload_mass_kg);

        // ΔV reachability — does THIS rocket have the propulsive budget to
        // reach the burnout speed this shape demands? Records the margin on
        // the solution even when reachable so the UI shows real numbers.
        const ReachabilityResult reach =
            check_reachability(lam.burnout_speed_mps, in.rocket);
        s.dv_checked = reach.checked;
        s.achievable_dv_mps = reach.achievable_dv_mps;
        s.required_dv_mps = reach.required_dv_mps;
        s.dv_margin_mps = reach.margin_mps;

        // Feasibility = the rocket can reach it (real, rocket-based) AND it
        // respects mission constraints. Reachability is the primary verdict:
        // a rocket that physically cannot get there is infeasible regardless
        // of constraints (the "rocket dynamics determine the trajectory"
        // wiring). When no capability was supplied (dv_checked == false) the
        // gate is skipped and only constraints apply (no fabricated verdict).
        if (reach.checked && !reach.reachable) {
            s.feasible = false;
            s.infeasibility_reason = reach.reason;
            return s;
        }
        const std::string viol = check_constraints(s.kpis, in.constraints);
        if (!viol.empty()) {
            s.feasible = false;
            s.infeasibility_reason = viol;
        } else {
            s.feasible = true;
        }
        return s;
    };

    std::vector<TrajectorySolution> out;
    out.push_back(build(trip.lofted,    TrajectoryShape::Lofted));
    out.push_back(build(trip.min_energy, TrajectoryShape::MinEnergy));
    out.push_back(build(trip.depressed, TrajectoryShape::Depressed));
    return out;
}

}  // namespace jihad::mission
