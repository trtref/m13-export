// SPDX-License-Identifier: Apache-2.0
// cross_stage_coupling.cpp — Cross-stage coupling checker (N7, SR-UX-041).
//
// CATEGORY: design_only

#include "jihad/design/cross_stage_coupling.hpp"
#include "jihad/design/static_margin.hpp"
#include "jihad/design/tw_ratio.hpp"
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/actuator_sizing.hpp"
#include <cmath>

namespace jihad::design {

// Shorthand
using V = CouplingViolation;

static constexpr double G0 = 9.80665;
static constexpr double PI = 3.14159265358979323846;

std::vector<CouplingViolation> check_couplings(
    const DesignSpec& vehicle,
    const MissionSummary& mission,
    const GncSummary& gnc)
{
    std::vector<V> out;

    // Precompute common values
    const double sm_full = compute_static_margin_calibers_full_tank(vehicle);
    const double sm_dry  = compute_static_margin_calibers_dry(vehicle);
    const double tw_lo   = compute_tw_ratio_liftoff(vehicle);
    const double fineness = (vehicle.nose.length_m + vehicle.body.length_m)
                          / vehicle.body.diameter_m;

    // ── R01: GNC bandwidth requires minimum static margin ───────────────
    // High-bandwidth autopilot (> 5 Hz) needs SM ≥ 1.5 cal for stability.
    if (gnc.control_bandwidth_hz > 5.0 && sm_full < 1.5) {
        out.push_back({
            "R01", "vehicle", "gnc",
            "Autopilot bandwidth > 5 Hz requires static margin >= 1.5 cal "
            "(current: " + std::to_string(sm_full) + " cal)",
            Severity::Error, sm_full, 1.5
        });
    }

    // ── R02: Dry static margin must stay positive ───────────────────────
    if (sm_dry < 0.5) {
        out.push_back({
            "R02", "vehicle", "gnc",
            "Dry static margin < 0.5 cal — vehicle may tumble after burnout "
            "(current: " + std::to_string(sm_dry) + " cal)",
            Severity::Warn, sm_dry, 0.5
        });
    }

    // ── R03: Vertical launch requires T/W ≥ 1.5 ────────────────────────
    if (mission.launch_angle_deg >= 80.0 && tw_lo < 1.5) {
        out.push_back({
            "R03", "vehicle", "mission",
            "Near-vertical launch (>= 80 deg) requires T/W >= 1.5 "
            "(current: " + std::to_string(tw_lo) + ")",
            Severity::Error, tw_lo, 1.5
        });
    }

    // ── R04: Angled launch with low T/W ─────────────────────────────────
    if (mission.launch_angle_deg < 80.0 && tw_lo < 1.2) {
        out.push_back({
            "R04", "vehicle", "mission",
            "Angled launch requires T/W >= 1.2 (current: "
            + std::to_string(tw_lo) + ")",
            Severity::Error, tw_lo, 1.2
        });
    }

    // ── R05: Terminal guidance (PN/APN) requires a target ───────────────
    if (gnc.has_guidance_terminal && !mission.has_target) {
        out.push_back({
            "R05", "mission", "gnc",
            "Terminal guidance (PN/APN) configured but no target in mission",
            Severity::Error, 0.0, 1.0
        });
    }

    // ── R06: Terminal guidance on stationary target — PN unnecessary ────
    if (gnc.has_guidance_terminal && mission.has_target && !mission.target_moving) {
        out.push_back({
            "R06", "mission", "gnc",
            "PN/APN guidance on stationary target — consider waypoint guidance instead",
            Severity::Info, 0.0, 0.0
        });
    }

    // ── R07: Canard control requires has_canard in vehicle ──────────────
    if (gnc.uses_canards && !vehicle.has_canard) {
        out.push_back({
            "R07", "vehicle", "gnc",
            "GNC expects canard actuation but vehicle has no canards",
            Severity::Error, 0.0, 1.0
        });
    }

    // ── R08: Low fineness ratio + high T/W = structural risk ────────────
    if (fineness < 8.0 && tw_lo > 8.0) {
        out.push_back({
            "R08", "vehicle", "vehicle",
            "Low fineness (" + std::to_string(fineness)
            + ") with high T/W (" + std::to_string(tw_lo)
            + ") — high bending stress risk",
            Severity::Warn, fineness, 8.0
        });
    }

    // ── R09: Very high fineness = structural flexibility ────────────────
    if (fineness > 18.0) {
        out.push_back({
            "R09", "vehicle", "gnc",
            "Fineness > 18 — aeroelastic effects may limit control bandwidth",
            Severity::Warn, fineness, 18.0
        });
    }

    // ── R10: PN gain too high for the available static margin ───────────
    if (gnc.has_guidance_terminal && gnc.pn_gain > 4.0 && sm_full < 2.0) {
        out.push_back({
            "R10", "vehicle", "gnc",
            "PN gain > 4 with SM < 2 cal — risk of saturation / divergence",
            Severity::Warn, sm_full, 2.0
        });
    }

    // ── R11: No fins configured ─────────────────────────────────────────
    if (vehicle.fins_tail.count < 3 && !vehicle.has_canard) {
        out.push_back({
            "R11", "vehicle", "gnc",
            "Vehicle has < 3 tail fins and no canards — insufficient control authority",
            Severity::Error, static_cast<double>(vehicle.fins_tail.count), 3.0
        });
    }

    // ── R12: Range exceeds ballistic capability ─────────────────────────
    if (mission.has_target && mission.target_range_m > 0.0) {
        BallisticOptions opt;
        opt.launch_angle_deg = mission.launch_angle_deg;
        auto br = estimate_ballistic_3dof(vehicle, opt);
        // Rough ground range ≈ apogee × sin(2θ) / sin(θ) for ballistic
        double theta = mission.launch_angle_deg * PI / 180.0;
        double est_range = (theta > 0.01 && theta < PI / 2.0 - 0.01)
            ? br.apogee_m * std::sin(2.0 * theta)
            : 0.0;
        if (est_range > 0.0 && mission.target_range_m > est_range * 1.5) {
            out.push_back({
                "R12", "vehicle", "mission",
                "Target range (" + std::to_string(mission.target_range_m)
                + " m) exceeds estimated ballistic range ("
                + std::to_string(est_range) + " m)",
                Severity::Warn, mission.target_range_m, est_range
            });
        }
    }

    // ── R13: Blended allocation requires canard surfaces (GAPS §1.6) ────────
    // 'blended' fin+TVC mixers split the commanded moment between two effector
    // classes. With tail-only fins there is no second effector, so 'blended'
    // degenerates to 'fins' and the mixer weights are undefined.
    if (gnc.allocation_backend == "blended" && !vehicle.has_canard) {
        out.push_back({
            "R13", "vehicle", "gnc",
            "Blended allocation backend requires canard surfaces — vehicle "
            "has tail-only fins, so the 'blended' mixer degenerates to 'fins'. "
            "Pick a different allocation in Stage 3.5 OR add canards in Stage 1.3.",
            Severity::Error, 0.0, 1.0
        });
    }

    // ── R14: Statically unstable vehicle paired with passive guidance (§5.4) ─
    // Passive guidance backends (passive / open-loop / drag-brake) issue no
    // fin commands, so an unstable vehicle (SM_dry < 1.0 cal) cannot recover
    // from divergent attitude.
    if (!gnc.passive_guidance_backend.empty() && sm_dry < 1.0) {
        out.push_back({
            "R14", "vehicle", "gnc",
            "Static margin (dry) " + std::to_string(sm_dry) + " cal is below "
            "the 1.0 cal stability threshold AND guidance backend '"
            + gnc.passive_guidance_backend + "' is passive — vehicle cannot "
            "recover from divergent attitude. Move CG forward / fins aft, or "
            "switch to a closed-loop guidance backend (PN, APN, MPC, …) in Stage 3.3.",
            Severity::Error, sm_dry, 1.0
        });
    }

    // ── R15: Guidance demands more g than the airframe can deliver (§7.2) ────
    // Severity = Warn because guidance saturation degrades CEP gracefully —
    // the controller clamps to δ_max rather than going divergent.
    if (gnc.n_demanded_g > 0.0 && gnc.n_achievable_g > 0.0
        && gnc.n_demanded_g > gnc.n_achievable_g) {
        out.push_back({
            "R15", "vehicle", "gnc",
            "Guidance commands up to " + std::to_string(gnc.n_demanded_g)
            + " g but airframe can only deliver "
            + std::to_string(gnc.n_achievable_g)
            + " g at max-Q. Controller will saturate; expect miss-distance "
            "growth proportional to the overage.",
            Severity::Warn, gnc.n_demanded_g, gnc.n_achievable_g
        });
    }

    // ── R16: Actuator torque vs hinge moment (Sprint 3, §4.3 + §8) ─────────
    // The selected fin servo must be able to hold the trim hinge moment with
    // a static safety factor of 1.5 (MIL-HDBK-516 §A.4). Fires only when
    // both numbers are present — a missing actuator pick or zero hinge moment
    // means the wizard isn't yet in a position to compare.
    if (gnc.hinge_moment_per_fin_Nm > 0.0
        && gnc.actuator_torque_max_Nm > 0.0) {
        const double sf = (gnc.actuator_torque_safety_factor > 0.0)
                            ? gnc.actuator_torque_safety_factor
                            : DEFAULT_TORQUE_SAFETY_FACTOR;
        const double required_torque =
            required_actuator_torque_Nm(gnc.hinge_moment_per_fin_Nm, sf);
        if (gnc.actuator_torque_max_Nm < required_torque) {
            out.push_back({
                "R16", "vehicle", "vehicle",
                "Selected actuator stall torque ("
                + std::to_string(gnc.actuator_torque_max_Nm)
                + " N·m) is below the required "
                + std::to_string(required_torque)
                + " N·m (= "
                + std::to_string(sf)
                + " × hinge moment "
                + std::to_string(gnc.hinge_moment_per_fin_Nm)
                + " N·m). Pick a larger actuator in Stage 1.4 or reduce "
                "fin chord/area in Stage 1.3 so the hinge demand drops.",
                Severity::Error,
                gnc.actuator_torque_max_Nm,
                required_torque
            });
        }
    }

    // ── R17: Actuator slew rate vs control-loop bandwidth (Sprint 3, §4.3) ─
    // The actuator's no-load slew rate must clear the demand the controller
    // can put on it at full deflection: rate ≥ δ_max · ω_act_required,
    // where ω_act_required = bw_ratio · 2π · BW_control.
    if (gnc.control_bandwidth_hz > 0.0
        && gnc.actuator_rate_max_dps > 0.0
        && gnc.actuator_delta_max_deg > 0.0) {
        const double omega_req_rad_s =
            required_actuator_bandwidth_rad_s(gnc.control_bandwidth_hz,
                                              DEFAULT_BANDWIDTH_RATIO);
        const double required_rate =
            required_actuator_rate_dps(gnc.actuator_delta_max_deg,
                                       omega_req_rad_s);
        if (required_rate > 0.0
            && gnc.actuator_rate_max_dps < required_rate) {
            out.push_back({
                "R17", "vehicle", "gnc",
                "Selected actuator slew rate ("
                + std::to_string(gnc.actuator_rate_max_dps)
                + " deg/s) is below the required "
                + std::to_string(required_rate)
                + " deg/s for an autopilot bandwidth of "
                + std::to_string(gnc.control_bandwidth_hz)
                + " Hz (5× bandwidth-separation rule at full ±"
                + std::to_string(gnc.actuator_delta_max_deg)
                + "° deflection). Pick a faster actuator OR lower the "
                "control-loop bandwidth in Stage 3.4.",
                Severity::Error,
                gnc.actuator_rate_max_dps,
                required_rate
            });
        }
    }

    return out;
}

}  // namespace jihad::design
