// SPDX-License-Identifier: Apache-2.0
// jihad/mission/targeting_solver.cpp — High-level dispatch implementation.
//
// CATEGORY: design_only

#include "jihad/mission/targeting_solver.hpp"

#include "jihad/mission/area_aim.hpp"
#include "jihad/mission/cruise_planner.hpp"
#include "jihad/mission/data_collection_planner.hpp"
#include "jihad/mission/glide_solver.hpp"
#include "jihad/mission/intercept_solver.hpp"
#include "jihad/mission/trajectory_designer.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <sstream>
#include <utility>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// solver_hash — FNV-1a 64 bit over a canonical text serialization.
// ---------------------------------------------------------------------------
namespace {

constexpr std::uint64_t FNV_OFFSET = 0xcbf29ce484222325ull;
constexpr std::uint64_t FNV_PRIME  = 0x100000001b3ull;

// First-order fraction of ideal staged delta-V realised as inertial burnout
// speed after gravity + drag losses.  One source is shared by reachability,
// cutoff-mass derivation, and burnout-altitude estimation so those three
// outputs cannot silently disagree.
constexpr Scalar kBoostEfficiency = 0.7;

std::uint64_t fnv1a_64(const std::string& s) {
    std::uint64_t h = FNV_OFFSET;
    for (unsigned char c : s) {
        h ^= c;
        h *= FNV_PRIME;
    }
    return h;
}

void append_double(std::ostringstream& os, const char* key, Scalar v) {
    // Use 17 significant digits — round-trip safe for IEEE-754 double.
    os << key << '=' << std::setprecision(17) << v << ';';
}

void append_int(std::ostringstream& os, const char* key, int v) {
    os << key << '=' << v << ';';
}

void serialize_target(std::ostringstream& os, const TargetSpec& t) {
    std::visit([&os](auto&& tgt) {
        using T = std::decay_t<decltype(tgt)>;
        if constexpr (std::is_same_v<T, StationaryTarget>) {
            os << "kind=stationary;";
            append_double(os, "lat", tgt.lat_rad);
            append_double(os, "lon", tgt.lon_rad);
            append_double(os, "alt", tgt.alt_m);
            append_double(os, "cep", tgt.cep_required_m);
        } else if constexpr (std::is_same_v<T, MovingTarget>) {
            os << "kind=moving;";
            append_double(os, "lat0", tgt.init_lat_rad);
            append_double(os, "lon0", tgt.init_lon_rad);
            append_double(os, "alt0", tgt.init_alt_m);
            append_double(os, "spd",  tgt.speed_mps);
            append_double(os, "hdg",  tgt.heading_rad);
        } else if constexpr (std::is_same_v<T, AreaTarget>) {
            os << "kind=area;";
            append_int(os, "shape", static_cast<int>(tgt.shape));
            append_int(os, "ngeom", static_cast<int>(tgt.geometry.size()));
            for (std::size_t i = 0; i < tgt.geometry.size(); ++i) {
                os << "g" << i << '=' << std::setprecision(17)
                   << tgt.geometry[i] << ';';
            }
        } else if constexpr (std::is_same_v<T, CruiseWaypoints>) {
            os << "kind=cruise;";
            append_int(os, "nwp", static_cast<int>(tgt.waypoints_lla.size()));
            append_double(os, "alt", tgt.cruise_alt_m);
            append_double(os, "mach", tgt.cruise_mach);
        } else if constexpr (std::is_same_v<T, DataCollectionGoal>) {
            os << "kind=dc;";
            append_int(os, "test", static_cast<int>(tgt.test_kind));
            append_int(os, "ngoals",
                        static_cast<int>(tgt.measurement_goals.size()));
        }
    }, t);
}

}  // namespace

std::string compute_solver_hash(const MissionSolverInputs& inputs) {
    std::ostringstream os;
    os << "rocket=" << inputs.rocket_model_id << ';';
    append_int(os, "mtype", static_cast<int>(inputs.mission_type));
    append_double(os, "lat", inputs.launch_site.lat_rad);
    append_double(os, "lon", inputs.launch_site.lon_rad);
    append_double(os, "alt", inputs.launch_site.alt_m);
    append_double(os, "wn",  inputs.launch_site.surface_wind_ned(0));
    append_double(os, "we",  inputs.launch_site.surface_wind_ned(1));
    append_double(os, "wd",  inputs.launch_site.surface_wind_ned(2));
    serialize_target(os, inputs.target);
    append_double(os, "envwn", inputs.env.wind_ned(0));
    append_double(os, "envwe", inputs.env.wind_ned(1));
    append_double(os, "envwd", inputs.env.wind_ned(2));
    append_double(os, "envrho", inputs.env.density_factor);
    append_double(os, "envT",  inputs.env.temperature_offset_K);
    append_double(os, "maxq", inputs.constraints.max_q_pa);
    append_double(os, "maxg", inputs.constraints.max_g);
    append_double(os, "maxh", inputs.constraints.max_heating_w_m2);
    append_double(os, "geor", inputs.constraints.geofence_radius_m);

    // J-GAP18-FIX — include the vehicle's propulsive capability in the hash
    // so that two different vehicles produce different solver fingerprints.
    // Previously only rocket_model_id (catalog name) was hashed, so editing
    // vehicle mass/propulsion left the hash unchanged — a provenance gap.
    append_int(os, "rcap", inputs.rocket.valid ? 1 : 0);
    append_int(os, "rstg", static_cast<int>(inputs.rocket.stages.size()));
    for (std::size_t i = 0; i < inputs.rocket.stages.size(); ++i) {
        const auto& st = inputs.rocket.stages[i];
        append_double(os, "sdry", st.dry_mass_kg);
        append_double(os, "sprop", st.propellant_mass_kg);
        append_double(os, "sisp", st.isp_s);
        append_double(os, "sburn", st.burn_time_s);
    }
    append_double(os, "rpay", inputs.rocket.payload_mass_kg);

    const std::uint64_t h = fnv1a_64(os.str());
    std::ostringstream out;
    out << std::hex << std::setw(16) << std::setfill('0') << h;
    return out.str();
}

// ---------------------------------------------------------------------------
// AimPoint extraction
// ---------------------------------------------------------------------------
AimPoint extract_aim_point(const TargetSpec& target) {
    AimPoint ap;
    std::visit([&ap](auto&& t) {
        using T = std::decay_t<decltype(t)>;
        if constexpr (std::is_same_v<T, StationaryTarget>) {
            ap.lat_rad = t.lat_rad;
            ap.lon_rad = t.lon_rad;
            ap.alt_m = t.alt_m;
            ap.valid = true;
        } else if constexpr (std::is_same_v<T, MovingTarget>) {
            ap.lat_rad = t.init_lat_rad;
            ap.lon_rad = t.init_lon_rad;
            ap.alt_m = t.init_alt_m;
            ap.valid = true;
            ap.reason = "moving target — using initial position";
        } else if constexpr (std::is_same_v<T, AreaTarget>) {
            // Use centroid for circle/rectangle, first vertex for polygon.
            // This is an MVP — Phase 3.5.2 area_aim picks better.
            if (t.geometry.size() >= 2) {
                if (t.shape == AreaShape::Circle ||
                    t.shape == AreaShape::Rectangle) {
                    ap.lat_rad = t.geometry[0];
                    ap.lon_rad = t.geometry[1];
                    ap.alt_m = 0.0;
                    ap.valid = true;
                    ap.reason = "area target — using centroid";
                } else if (t.shape == AreaShape::Polygon) {
                    // Average all vertices.
                    Scalar lat_sum = 0.0, lon_sum = 0.0;
                    int n = 0;
                    for (std::size_t i = 0; i + 1 < t.geometry.size();
                         i += 2) {
                        lat_sum += t.geometry[i];
                        lon_sum += t.geometry[i + 1];
                        ++n;
                    }
                    if (n > 0) {
                        ap.lat_rad = lat_sum / static_cast<Scalar>(n);
                        ap.lon_rad = lon_sum / static_cast<Scalar>(n);
                        ap.alt_m = 0.0;
                        ap.valid = true;
                        ap.reason = "polygon target — using vertex average";
                    } else {
                        ap.reason = "polygon has < 1 vertex";
                    }
                }
            } else {
                ap.reason = "area target geometry too short";
            }
        } else if constexpr (std::is_same_v<T, CruiseWaypoints>) {
            if (!t.waypoints_lla.empty()) {
                const auto& last = t.waypoints_lla.back();
                ap.lat_rad = last(0);
                ap.lon_rad = last(1);
                ap.alt_m = last(2);
                ap.valid = true;
                ap.reason = "cruise mission — using terminal waypoint";
            } else {
                ap.reason = "cruise mission has no waypoints";
            }
        } else if constexpr (std::is_same_v<T, DataCollectionGoal>) {
            ap.reason = "data-collection mission has no aim point";
        }
    }, target);
    return ap;
}

// ---------------------------------------------------------------------------
// Constraint check
// ---------------------------------------------------------------------------
std::string check_constraints(const TrajectoryKPIs& kpis,
                                const MissionConstraints& cons) {
    if (kpis.max_q_pa > cons.max_q_pa) {
        return "max-Q exceeds limit";
    }
    if (kpis.max_g > cons.max_g) {
        return "max-G exceeds structural limit";
    }
    if (kpis.max_heating_w_m2 > cons.max_heating_w_m2) {
        return "max-heating exceeds aerothermal limit";
    }
    return "";
}

// ---------------------------------------------------------------------------
// ΔV reachability (SR-MIS-011)
//
// IEEE 754 audit (Rule #12):
// - Every mass ratio is checked finite + > 1 before std::log (log of ≤ 0
//   or non-finite never reaches the accumulator).
// - Degenerate stages (Isp ≤ 0, prop ≤ 0) contribute 0, not NaN.
// - burnout_speed_mps is range-checked (finite, ≥ 0) before division.
// ---------------------------------------------------------------------------
Scalar staged_delta_v_mps(const RocketCapability& cap) {
    if (!cap.valid || cap.stages.empty()) {
        return 0.0;
    }
    // Initial stack = terminal payload + every stage's wet mass.
    Scalar stack_mass_kg = cap.payload_mass_kg;
    for (const auto& stage : cap.stages) {
        stack_mass_kg += stage.dry_mass_kg + stage.propellant_mass_kg;
    }
    if (!std::isfinite(stack_mass_kg) || stack_mass_kg <= 0.0) {
        return 0.0;
    }

    Scalar delta_v_mps = 0.0;
    for (const auto& stage : cap.stages) {
        const Scalar mass_initial_kg = stack_mass_kg;
        const Scalar mass_final_kg = mass_initial_kg - stage.propellant_mass_kg;
        const bool stage_burns =
            std::isfinite(mass_initial_kg) && std::isfinite(mass_final_kg) &&
            mass_initial_kg > 0.0 && mass_final_kg > 0.0 &&
            stage.isp_s > 0.0 && stage.propellant_mass_kg > 0.0;
        if (stage_burns) {
            const Scalar mass_ratio = mass_initial_kg / mass_final_kg;
            if (std::isfinite(mass_ratio) && mass_ratio > 1.0) {
                const Scalar stage_dv_mps =
                    stage.isp_s * jihad::constants::G0 * std::log(mass_ratio);
                if (std::isfinite(stage_dv_mps) && stage_dv_mps > 0.0) {
                    delta_v_mps += stage_dv_mps;
                }
            }
        }
        // Jettison this stage's dry mass before the next stage burns.
        Scalar next_stack_kg = mass_final_kg - stage.dry_mass_kg;
        if (!std::isfinite(next_stack_kg) || next_stack_kg <= 0.0) {
            next_stack_kg = cap.payload_mass_kg;
        }
        stack_mass_kg = next_stack_kg;
    }
    return std::isfinite(delta_v_mps) ? delta_v_mps : 0.0;
}

// @req SR-MIS-014
Scalar estimate_mass_at_cutoff_kg(Scalar burnout_speed_mps,
                                  const RocketCapability& cap) {
    // IEEE 754 audit (Rule #12): reject every non-finite/negative mass,
    // propellant, Isp, and speed before it reaches log/exp/division.  The
    // legacy scalar wire uses 0.0 as an explicit unavailable sentinel.
    if (!cap.valid || cap.stages.empty() ||
        !std::isfinite(burnout_speed_mps) || burnout_speed_mps < 0.0 ||
        !std::isfinite(cap.payload_mass_kg) || cap.payload_mass_kg < 0.0) {
        return 0.0;
    }

    Scalar stack_mass_kg = cap.payload_mass_kg;
    for (const auto& stage : cap.stages) {
        if (!std::isfinite(stage.dry_mass_kg) || stage.dry_mass_kg < 0.0 ||
            !std::isfinite(stage.propellant_mass_kg) ||
            stage.propellant_mass_kg < 0.0) {
            return 0.0;
        }
        stack_mass_kg += stage.dry_mass_kg + stage.propellant_mass_kg;
    }
    if (!std::isfinite(stack_mass_kg) || stack_mass_kg <= 0.0) {
        return 0.0;
    }

    Scalar remaining_dv_mps = burnout_speed_mps / kBoostEfficiency;
    if (!std::isfinite(remaining_dv_mps) || remaining_dv_mps < 0.0) {
        return 0.0;
    }
    if (remaining_dv_mps <= 0.0) {
        return stack_mass_kg;
    }

    for (std::size_t i = 0; i < cap.stages.size(); ++i) {
        const auto& stage = cap.stages[i];
        const Scalar mass_after_full_burn_kg =
            stack_mass_kg - stage.propellant_mass_kg;
        if (!std::isfinite(mass_after_full_burn_kg) ||
            mass_after_full_burn_kg <= 0.0) {
            return 0.0;
        }

        Scalar stage_dv_mps = 0.0;
        if (stage.propellant_mass_kg > 0.0) {
            if (!std::isfinite(stage.isp_s) || stage.isp_s <= 0.0) {
                return 0.0;
            }
            const Scalar mass_ratio =
                stack_mass_kg / mass_after_full_burn_kg;
            if (!std::isfinite(mass_ratio) || mass_ratio <= 1.0) {
                return 0.0;
            }
            stage_dv_mps =
                stage.isp_s * jihad::constants::G0 * std::log(mass_ratio);
            if (!std::isfinite(stage_dv_mps) || stage_dv_mps <= 0.0) {
                return 0.0;
            }
        }

        // Cutoff occurs inside this stage.  Invert Tsiolkovsky to retain the
        // unburned propellant, then clamp away round-off at either boundary.
        if (remaining_dv_mps <= stage_dv_mps) {
            const Scalar exponent =
                remaining_dv_mps / (stage.isp_s * jihad::constants::G0);
            const Scalar cutoff_mass_kg = stack_mass_kg * std::exp(-exponent);
            if (!std::isfinite(cutoff_mass_kg)) {
                return 0.0;
            }
            return std::clamp(cutoff_mass_kg,
                              mass_after_full_burn_kg,
                              stack_mass_kg);
        }
        remaining_dv_mps -= stage_dv_mps;

        // A later stage burns only after this stage's dry structure is
        // jettisoned.  On the last stage there is nowhere left to get the
        // requested delta-V, so the mass is unavailable rather than a made-up
        // dry-mass answer paired with an unreachable velocity.
        if (i + 1U >= cap.stages.size()) {
            return 0.0;
        }
        stack_mass_kg = mass_after_full_burn_kg - stage.dry_mass_kg;
        if (!std::isfinite(stack_mass_kg) || stack_mass_kg <= 0.0) {
            return 0.0;
        }
    }
    return 0.0;
}

ReachabilityResult check_reachability(Scalar burnout_speed_mps,
                                      const RocketCapability& cap) {
    ReachabilityResult result;
    if (!cap.valid || cap.stages.empty()) {
        // No capability supplied → no verdict. reachable stays true so the
        // solver never reports a fabricated "unreachable" (Rule #36).
        result.checked = false;
        result.reachable = true;
        return result;
    }
    result.checked = true;
    result.achievable_dv_mps = staged_delta_v_mps(cap);

    // Boost efficiency: fraction of ideal ΔV that survives gravity + drag
    // losses on a tactical near-vertical ascent. 0.7 is a standard first-order
    // rocket-sizing value (required ΔV ≈ 1.43 × burnout speed). The Stage-4
    // 6-DOF run is authoritative; this only screens gross infeasibility.
    if (!std::isfinite(burnout_speed_mps) || burnout_speed_mps < 0.0) {
        result.reachable = false;
        result.reason = "reachability undetermined: invalid burnout speed";
        return result;
    }
    result.required_dv_mps = burnout_speed_mps / kBoostEfficiency;
    result.margin_mps = result.achievable_dv_mps - result.required_dv_mps;
    result.reachable =
        std::isfinite(result.margin_mps) && result.margin_mps >= 0.0;
    if (!result.reachable) {
        std::ostringstream os;
        os << "insufficient delta-V: rocket ~"
           << static_cast<long long>(result.achievable_dv_mps)
           << " m/s, needs ~" << static_cast<long long>(result.required_dv_mps)
           << " m/s (reachability screen)";
        result.reason = os.str();
    }
    return result;
}

Scalar estimate_burnout_altitude_m(const RocketCapability& cap,
                                   Scalar ground_range_m) {
    // Physical clamp window: a few tens of metres (a near-surface tactical
    // cutoff) up to ~200 km (high-altitude ICBM staging). Outside this the
    // value would be unphysical for any rocket in the fleet.
    constexpr Scalar kMinBurnoutAltM = 50.0;
    constexpr Scalar kMaxBurnoutAltM = 200000.0;
    // Boost efficiency: fraction of ideal ΔV realised as burnout speed (same
    // value the reachability screen uses).
    // Mean vertical climb fraction over the burn (near-vertical tactical boost).
    constexpr Scalar kBoostVerticalFraction = 0.9;

    if (cap.valid) {
        const Scalar burnout_speed_mps =
            staged_delta_v_mps(cap) * kBoostEfficiency;
        Scalar burn_time_s = 0.0;
        for (const auto& stage : cap.stages) {
            if (std::isfinite(stage.burn_time_s) && stage.burn_time_s > 0.0) {
                burn_time_s += stage.burn_time_s;
            }
        }
        // h ≈ ½·v_burnout·t_burn·(vertical fraction): the area under a linear
        // 0 → v_burnout speed ramp, projected onto the vertical.
        const Scalar h_m =
            0.5 * burnout_speed_mps * burn_time_s * kBoostVerticalFraction;
        if (std::isfinite(h_m) && h_m > 0.0) {
            return std::clamp(h_m, kMinBurnoutAltM, kMaxBurnoutAltM);
        }
    }

    // Fallback (no capability resolved): scale with range so a short-range shot
    // gets a realistic LOW burnout rather than inheriting a 50 km default.
    const Scalar h_m = 0.04 * ground_range_m;
    if (!std::isfinite(h_m)) {
        return kMinBurnoutAltM;
    }
    return std::clamp(h_m, kMinBurnoutAltM, kMaxBurnoutAltM);
}

// ---------------------------------------------------------------------------
// Burnout → LaunchParams
// ---------------------------------------------------------------------------
LaunchParams burnout_to_launch_params(const LambertOutput& lam,
                                       Scalar mass_at_cutoff) {
    LaunchParams lp;
    // Tower pitch (angle from vertical) ≈ π/2 − γ_burnout for a vertical
    // tower at sea level. This is a coarse mapping — the trajectory_designer
    // (Phase 3.5.2) refines this once propulsion + atmosphere are
    // co-simulated.
    lp.pitch_rad = jihad::constants::PI / 2.0 - lam.burnout_gamma_rad;
    lp.azimuth_rad = lam.burnout_azimuth_rad;
    lp.initial_speed_mps = 0.0;
    lp.t_cutoff_s = 0.0;             // filled by boost_cutoff (3.5.3)
    lp.v_cutoff_mps = lam.burnout_speed_mps;
    lp.gamma_cutoff_rad = lam.burnout_gamma_rad;
    lp.mass_at_cutoff_kg = mass_at_cutoff;
    return lp;
}

// ---------------------------------------------------------------------------
// Per-mission-type dispatch — delegates to the specialized solvers in
// 3.5.2.
// ---------------------------------------------------------------------------
namespace {

std::vector<TrajectorySolution> solve_ballistic_dispatch(
    const MissionSolverInputs& in, const std::string& hash) {
    std::vector<TrajectorySolution> out;
    const AimPoint aim = extract_aim_point(in.target);
    if (!aim.valid) {
        TrajectorySolution sol;
        sol.solver_hash = hash;
        sol.feasible = false;
        sol.infeasibility_reason = aim.reason.empty()
            ? "no valid aim point" : aim.reason;
        out.push_back(sol);
        return out;
    }

    DesignerInput d;
    d.launch_lat_rad = in.launch_site.lat_rad;
    d.launch_lon_rad = in.launch_site.lon_rad;
    d.launch_alt_m   = in.launch_site.alt_m;
    d.impact_lat_rad = aim.lat_rad;
    d.impact_lon_rad = aim.lon_rad;
    d.impact_alt_m   = aim.alt_m;
    // Burnout altitude (where boost ends → coast begins) derived from the
    // rocket (or range-scaled fallback) — NOT the former hardcoded 50 km, which
    // produced ~50 km apogees for short tactical shots. @req SR-MIS-013
    const Scalar ground_range_m = great_circle_range_m(
        in.launch_site.lat_rad, in.launch_site.lon_rad,
        aim.lat_rad, aim.lon_rad);
    d.burnout_altitude_m = estimate_burnout_altitude_m(in.rocket, ground_range_m);
    d.constraints = in.constraints;
    // Wire the rocket's real propulsive capability so the designer can run the
    // ΔV reachability gate per shape (the "rocket dynamics drive feasibility"
    // path). When the capability carries a payload mass, use it for the max-G
    // estimate instead of the 100 kg default.
    d.rocket = in.rocket;
    if (in.rocket.valid && in.rocket.payload_mass_kg > 0.0) {
        d.payload_mass_kg = in.rocket.payload_mass_kg;
    }

    out = design_ballistic_triplet(d);
    for (auto& s : out) s.solver_hash = hash;
    return out;
}

std::vector<TrajectorySolution> solve_intercept_dispatch(
    const MissionSolverInputs& in, const std::string& hash) {
    std::vector<TrajectorySolution> out;
    if (!std::holds_alternative<MovingTarget>(in.target)) {
        TrajectorySolution s;
        s.solver_hash = hash;
        s.feasible = false;
        s.infeasibility_reason = "intercept requires a moving target";
        out.push_back(s);
        return out;
    }
    InterceptInput ii;
    ii.launch_site = in.launch_site;
    ii.target = std::get<MovingTarget>(in.target);
    ii.constraints = in.constraints;
    InterceptSolution res = solve_intercept(ii);
    res.traj.solver_hash = hash;
    if (!res.feasible && res.traj.infeasibility_reason.empty()) {
        res.traj.infeasibility_reason = res.reason;
    }
    out.push_back(res.traj);
    return out;
}

std::vector<TrajectorySolution> solve_cruise_dispatch(
    const MissionSolverInputs& in, const std::string& hash) {
    std::vector<TrajectorySolution> out;
    if (!std::holds_alternative<CruiseWaypoints>(in.target)) {
        TrajectorySolution s;
        s.solver_hash = hash;
        s.feasible = false;
        s.infeasibility_reason = "cruise requires a CruiseWaypoints target";
        out.push_back(s);
        return out;
    }
    CruiseInput ci;
    ci.launch_site = in.launch_site;
    ci.waypoints   = std::get<CruiseWaypoints>(in.target);
    ci.constraints = in.constraints;
    auto plan = plan_cruise(ci);
    plan.traj.solver_hash = hash;
    out.push_back(plan.traj);
    return out;
}

std::vector<TrajectorySolution> solve_glide_dispatch(
    const MissionSolverInputs& in, const std::string& hash) {
    std::vector<TrajectorySolution> out;
    if (!std::holds_alternative<StationaryTarget>(in.target)) {
        TrajectorySolution s;
        s.solver_hash = hash;
        s.feasible = false;
        s.infeasibility_reason = "glide requires a StationaryTarget";
        out.push_back(s);
        return out;
    }
    GlideInput gi;
    gi.launch_site = in.launch_site;
    gi.target      = std::get<StationaryTarget>(in.target);
    gi.constraints = in.constraints;
    auto sol = solve_glide(gi);
    sol.solver_hash = hash;
    out.push_back(sol);
    return out;
}

std::vector<TrajectorySolution> solve_data_collection_dispatch(
    const MissionSolverInputs& in, const std::string& hash) {
    DataCollectionInput dc;
    dc.launch_site = in.launch_site;
    dc.constraints = in.constraints;
    if (std::holds_alternative<DataCollectionGoal>(in.target)) {
        dc.goal = std::get<DataCollectionGoal>(in.target);
    } else {
        dc.goal.test_kind = DataCollectionKind::FullEnvelope;
    }
    auto out = plan_data_collection(dc);
    for (auto& s : out) s.solver_hash = hash;
    return out;
}

}  // namespace

// ---------------------------------------------------------------------------
// Top-level solve()
// ---------------------------------------------------------------------------
std::vector<TrajectorySolution> solve(const MissionSolverInputs& inputs) {
    const std::string hash = compute_solver_hash(inputs);

    std::vector<TrajectorySolution> result;

    if (inputs.rocket_model_id.empty()) {
        return result;
    }

    switch (inputs.mission_type) {
        case MissionType::Ballistic:
            result = solve_ballistic_dispatch(inputs, hash);
            break;
        case MissionType::Glide:
            result = solve_glide_dispatch(inputs, hash);
            break;
        case MissionType::Cruise:
            result = solve_cruise_dispatch(inputs, hash);
            break;
        case MissionType::Intercept:
            result = solve_intercept_dispatch(inputs, hash);
            break;
        case MissionType::DataCollection:
            result = solve_data_collection_dispatch(inputs, hash);
            break;
    }

    // One mass truth for every mission type.  Specialized solvers historically
    // carried unrelated 100 kg / 0 kg placeholders; the top-level dispatcher
    // now derives the cutoff stack from the same rocket + requested burnout
    // speed used by the reachability screen.  Invalid/unreachable capability
    // remains the explicit 0.0 unavailable sentinel (never a nominal mass).
    for (auto& solution : result) {
        solution.launch.mass_at_cutoff_kg = estimate_mass_at_cutoff_kg(
            solution.launch.v_cutoff_mps, inputs.rocket);
    }
    return result;
}

}  // namespace jihad::mission
