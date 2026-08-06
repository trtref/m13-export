// SPDX-License-Identifier: Apache-2.0
// test_design_ballistic_parity.cpp — Rule #34 truth-source parity for
// estimate_ballistic_3dof() against the full 6-DOF Simulator.
//
// Founded 2026-06-01 (J-R7.36.4 follow-up — closes the declared
// `parity_test: null` gap in
// APPROXIMATION_REGISTRY.yaml::ballistic_estimator_3dof).
//
// WHY THIS EXISTS (Rule #34 + #15):
//   The convergence fixture (test_design_ballistic_convergence.cpp) proves the
//   RK4 estimator converges to ITS OWN fixed point as dt→0. It does NOT prove
//   that fixed point matches the declared truth_source (the 6-DOF Simulator).
//   So the header's "apogee ±5%, max-Q ±5% vs full 6-DOF" claim had no
//   machine-checked evidence — only self-consistency. This file is that
//   missing contract.
//
// METHODOLOGY (isolate exactly what the ±5% claims):
//   The header's "±5% vs full 6-DOF" is the INTEGRATOR + DIMENSIONAL-REDUCTION
//   claim. The exponential-atmosphere / scalar-Cd modelling simplifications are
//   SEPARATELY declared caveats (registry::notes), NOT part of the ±5% number.
//   So the truth Simulator is configured to SHARE the estimator's two
//   declared modelling choices, leaving only the claim under test:
//     - atmosphere: the Simulator's table is built by SAMPLING the estimator's
//       OWN atmo_density()/speed_of_sound() helpers → identical air.
//     - drag: constant axial CA == the estimator's resolved Cd, with the same
//       reference area S_ref = ¼·π·d_body² and no fin drag → identical drag.
//     - vertical launch, zero fin command, constant gravity (both use 9.80665).
//   The ONLY remaining differences are (a) the estimator's 1-D
//   along-trajectory projection vs the Simulator's full 6-DOF state and
//   (b) the integrator step/scheme — exactly the ±5% claim.
//
//   A SECOND test swaps the truth atmosphere for a realistic layered ISA table
//   (drag still matched) to MEASURE the exponential-atmosphere modelling
//   contribution that the registry declares as a caveat — bounded and
//   attributable, never silently assumed.
//
// SCOPE — ASCENT ONLY:
//   Apogee is descent-independent (it is the ascent peak). max-Q is compared
//   over the ASCENT window only (t ≤ t_apogee, measured from the Simulator
//   run) because the two models' DESCENT dynamics are not comparable: the
//   estimator falls as a 1-D point mass on a single axial Cd (drag now opposes
//   v in both directions — J-R7.36.4-FIX), while the matched 6-DOF Simulator
//   descends body-X-up at α≈180° through a clamped aero grid. Both descents
//   are out of the estimator's advisory envelope; the ascent is where the
//   ±5% claim lives.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <memory>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::dynamics;
using namespace jihad::sim;
using jihad::design::BallisticOptions;
using jihad::design::BallisticResult;
using jihad::design::DesignSpec;

namespace {

// ─────────────────────────────────────────────────────────────────────────────
// Replicate the estimator's own drag-model resolution so the Simulator's
// constant axial CA is bit-identical to the Cd the estimator integrates with.
// (Mirrors estimate_ballistic_3dof: Cd from fineness unless cd_override > 0;
//  S_ref = ¼·π·d_body².)
// ─────────────────────────────────────────────────────────────────────────────
double resolved_cd(const DesignSpec& spec) {
    const double d_ref = jihad::design::reference_diameter_m(spec);
    const double total_L = jihad::design::total_length_m(spec);
    const double fineness = (d_ref > 0.0) ? total_L / d_ref : 10.0;
    return jihad::design::estimate_cd_from_fineness(fineness);
}

double resolved_sref(const DesignSpec& spec) {
    const double d_ref = jihad::design::reference_diameter_m(spec);
    return 0.25 * jihad::constants::PI * d_ref * d_ref;
}

// Atmosphere table that REPRODUCES the estimator's exponential air, sampled
// from the estimator's own helpers so the two models breathe identical density
// and speed of sound (only ρ and a affect the trajectory; pressure is made
// self-consistent and never altitude-corrects the motor — nozzle_exit_area=0).
std::shared_ptr<AtmosphereModel> make_estimator_matched_atmosphere(
    double max_alt_m) {
    constexpr double kGammaAir = 1.4;
    constexpr double kRAir = 287.058;  // matches speed_of_sound() in the estimator
    const double cap = std::max(max_alt_m * 1.5, 2000.0);

    AtmosphereTable t;
    for (double h = 0.0; h <= cap + 1.0; h += 200.0) {
        const double rho = jihad::design::atmo_density(h);
        const double a = jihad::design::speed_of_sound(h);
        const double temp = (a * a) / (kGammaAir * kRAir);  // inverse of a=√(γRT)
        const double pressure = rho * kRAir * temp;          // ideal gas
        t.altitude_m.push_back(h);
        t.density_kg_m3.push_back(rho);
        t.speed_of_sound_m_s.push_back(a);
        t.temperature_K.push_back(temp);
        t.pressure_Pa.push_back(pressure);
    }
    AtmosphereConfig c;
    c.latitude_rad = 0.0;  // gravity comes from the Constant model, not this
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

// A realistic layered-ISA table (independent of the estimator's exp model) to
// quantify the declared exponential-atmosphere caveat.
std::shared_ptr<AtmosphereModel> make_isa_atmosphere() {
    AtmosphereTable t;
    t.altitude_m = {0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0};
    t.pressure_Pa = {101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032};
    t.temperature_K = {288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08};
    t.density_kg_m3 = {1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7};
    t.speed_of_sound_m_s = {340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0};
    AtmosphereConfig c;
    c.latitude_rad = 0.0;
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

std::shared_ptr<PropulsionModel> make_propulsion(const DesignSpec& spec) {
    PropulsionConfig cfg;
    cfg.propellant_mass = spec.mass_propellant_kg;
    cfg.nozzle_exit_area = 0.0;  // no altitude correction → constant thrust
    // Constant thrust over [0, burn_t]; mass flow auto-generated thrust-
    // proportional, so ∫mdot dt = propellant_mass over the burn → LINEAR
    // depletion, matching the estimator's mass_at(t).
    return std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, spec.burn_time_s},
        std::vector<Scalar>{spec.thrust_max_N, spec.thrust_max_N},
        std::nullopt, std::move(cfg));
}

std::shared_ptr<MassPropertiesModel> make_mass_properties(const DesignSpec& spec) {
    StagePropertiesConfig sc;
    sc.mass_dry = spec.mass_dry_kg;
    sc.mass_propellant = spec.mass_propellant_kg;
    // Inertias + CG are irrelevant to a vertical, zero-AoA, non-rotating run;
    // give plausible non-zero values so the model validates.
    sc.Ixx_full = 5.0;
    sc.Iyy_full = 60.0;
    sc.Izz_full = 60.0;
    sc.Ixx_empty = 3.5;
    sc.Iyy_empty = 35.0;
    sc.Izz_empty = 35.0;
    sc.xcg_full = spec.xcg_full_m;
    sc.xcg_empty = spec.xcg_dry_m;
    sc.burn_time = spec.burn_time_s;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return std::make_shared<MassPropertiesModel>(std::move(cfg));
}

std::shared_ptr<RocketDynamics> make_dynamics(const DesignSpec& spec,
                                              const MassPropertiesModel* mp) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = spec.mass_dry_kg;
    cfg.mass_propellant = spec.mass_propellant_kg;
    cfg.gravity_model = GravityModel::Constant;  // 9.80665, matches estimator G0
    cfg.use_inertia_derivative = true;
    cfg.inertia_derivative_max_norm = 0.0;
    cfg.inertia_derivative_dt = 1e-3;
    return std::make_shared<RocketDynamics>(std::move(cfg), mp);
}

// Constant axial CA == the estimator's resolved Cd; zero lift / moment so the
// vertical launch stays vertical and the only force is matched axial drag.
std::shared_ptr<AerodynamicsModel> make_matched_aero(const DesignSpec& spec) {
    const double cd = resolved_cd(spec);
    const double d_ref = jihad::design::reference_diameter_m(spec);

    std::vector<Scalar> mach = {0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0};
    std::vector<Scalar> alpha = {0.0, 5.0, 10.0, 15.0, 20.0};
    std::vector<Scalar> ca_v(mach.size() * alpha.size(), cd);   // constant Cd
    std::vector<Scalar> cn_v(mach.size() * alpha.size(), 0.0);  // no lift
    std::vector<Scalar> cm_v(mach.size() * alpha.size(), 0.0);  // no moment

    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, ca_v);
    tables.cn = BoundedGridInterpolator({mach, alpha}, cn_v);
    tables.cm = BoundedGridInterpolator({mach, alpha}, cm_v);

    AerodynamicsConfig cfg;
    cfg.S_ref = resolved_sref(spec);
    cfg.L_ref = d_ref;
    cfg.D_body = d_ref;
    cfg.compute_fin_drag = false;
    return std::make_shared<AerodynamicsModel>(std::move(cfg), std::move(tables));
}

std::shared_ptr<ActuatorModel> make_actuator() {
    ActuatorConfig cfg;
    cfg.tau_servo = 0.025;
    cfg.delta_max = 15.0 * 0.017453292519943295;
    cfg.delta_min = -cfg.delta_max;
    cfg.rate_max = 300.0 * 0.017453292519943295;
    cfg.n_actuators = 4;
    return std::make_shared<ActuatorModel>(cfg);
}

std::shared_ptr<FlightPhaseManager> make_phase_mgr(const DesignSpec& spec) {
    FlightPhaseConfig c;
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.0;
    c.burnout_time = spec.burn_time_s;
    c.stage_burnout_times = {spec.burn_time_s};
    return std::make_shared<FlightPhaseManager>(std::move(c));
}

// Vertical-launch quaternion (body +X up in NED), shared with test_simulator.
Vector4 vertical_launch_quat() {
    constexpr Scalar half_pi_over_2 = M_PI / 4.0;  // pitch 90° → half-angle 45°
    return Vector4(std::cos(half_pi_over_2), 0.0, std::sin(half_pi_over_2), 0.0);
}

struct SimAscent {
    double apogee_m = 0.0;
    double t_apogee_s = 0.0;
    double ascent_max_q_pa = 0.0;
};

// Build + run a vertical 6-DOF flight on the given (matched) atmosphere and
// return the apogee + the max-Q over the ASCENT window only.
SimAscent run_sim(const DesignSpec& spec,
                  const std::shared_ptr<AtmosphereModel>& atm) {
    auto prop = make_propulsion(spec);
    auto mp = make_mass_properties(spec);
    auto dyn = make_dynamics(spec, mp.get());
    auto aero = make_matched_aero(spec);
    auto act = make_actuator();
    auto phase = make_phase_mgr(spec);

    SimConfig cfg;
    cfg.dt = 0.005;            // finer than the estimator default (0.05)
    cfg.duration = 400.0;      // ample for the full up-and-down
    cfg.history_min_dt = 0.01;
    cfg.stop_on_ground_impact = true;

    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp);
    sim.initialize(Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
                   Vector3::Zero());
    sim.run(nullptr);  // zero fin command — pure ballistic vertical

    SimAscent out;
    for (const auto& s : sim.history()) {
        if (s.altitude > out.apogee_m) {
            out.apogee_m = s.altitude;
            out.t_apogee_s = s.t;
        }
    }
    for (const auto& s : sim.history()) {
        if (s.t <= out.t_apogee_s && s.dynamic_pressure > out.ascent_max_q_pa) {
            out.ascent_max_q_pa = s.dynamic_pressure;
        }
    }
    return out;
}

// Estimator apogee (uncapped) + ascent-only max-Q (capped at the Simulator's
// apogee time, so the estimator's drag-free descent never contaminates max-Q).
struct EstAscent {
    double apogee_m = 0.0;
    double ascent_max_q_pa = 0.0;
};

EstAscent run_estimator(const DesignSpec& spec, double t_apogee_sim_s) {
    EstAscent out;
    out.apogee_m = jihad::design::estimate_ballistic_3dof(spec).apogee_m;

    BallisticOptions cap{};
    cap.max_t_s = t_apogee_sim_s + 0.5;  // reach own apogee; no descent q built up
    out.ascent_max_q_pa =
        jihad::design::estimate_ballistic_3dof(spec, cap).max_q_pa;
    return out;
}

// Declared-regime specs: vertical, subsonic..low-supersonic, single stage.
DesignSpec base_spec() {
    DesignSpec s{};
    s.nose.shape = jihad::design::NoseShape::Ogive;
    s.nose.length_m = 0.30;
    s.nose.base_diameter_m = 0.155;
    s.body.length_m = 1.50;
    s.body.diameter_m = 0.155;
    s.fins_tail.count = 4;
    s.fins_tail.root_chord_m = 0.20;
    s.fins_tail.tip_chord_m = 0.10;
    s.fins_tail.semi_span_m = 0.12;
    s.fins_tail.sweep_length_m = 0.05;
    s.fins_tail.position_from_nose_m = 1.60;
    s.has_canard = false;
    s.mass_dry_kg = 80.0;
    s.mass_propellant_kg = 50.0;
    s.xcg_dry_m = 1.20;
    s.xcg_full_m = 1.50;
    s.thrust_max_N = 1900.0;
    s.burn_time_s = 6.0;
    return s;
}

struct NamedSpec {
    const char* name;
    DesignSpec spec;
};

std::vector<NamedSpec> regime_specs() {
    std::vector<NamedSpec> out;

    {  // T/W ≈ 1.49 — marginal tactical liftoff
        out.push_back({"tactical_tw1p5", base_spec()});
    }
    {  // T/W ≈ 2.4 — comfortable subsonic ascent
        DesignSpec s = base_spec();
        s.thrust_max_N = 3000.0;
        out.push_back({"midthrust_tw2p4", s});
    }
    {  // longer burn, more propellant — still subsonic..low-supersonic
        DesignSpec s = base_spec();
        s.thrust_max_N = 2600.0;
        s.mass_propellant_kg = 70.0;
        s.burn_time_s = 8.0;
        out.push_back({"longburn", s});
    }
    return out;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────────────
// PRIMARY CONTRACT — the integrator + 1-D-reduction fidelity claim (±5%).
//
// With drag + atmosphere + gravity held identical, the only error between the
// reduced-order estimator and the full 6-DOF Simulator is the dimensional
// reduction (1-D vertical projection) and the integrator. This is exactly the
// header's "RK4 vs full 6-DOF: apogee ±5%, max-Q ±5%" claim.
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticParity, MatchedPhysicsApogeeWithinBudget) {
    // Contract pinned to the MEASURED fidelity (Rule #34: the test is the
    // contract, not a loose "passes at the declared number"). Measured apogee
    // agreement is ~0.34–0.39% across the regime; this 1.5% guard catches any
    // real drift while comfortably proving the declared ±5% header claim.
    constexpr double kApogeeBudget = 0.015;

    for (const auto& ns : regime_specs()) {
        const SimAscent sim = run_sim(ns.spec,
            make_estimator_matched_atmosphere(/*max_alt_m=*/30000.0));
        ASSERT_GT(sim.apogee_m, 50.0) << ns.name << ": rocket did not lift off";

        const EstAscent est = run_estimator(ns.spec, sim.t_apogee_s);

        const double apogee_rel =
            std::abs(est.apogee_m - sim.apogee_m) / sim.apogee_m;
        std::printf("[MEASURE apogee] %-16s est=%.2f sim=%.2f rel=%.4f\n",
                    ns.name, est.apogee_m, sim.apogee_m, apogee_rel);
        EXPECT_LT(apogee_rel, kApogeeBudget)
            << ns.name << ": apogee est=" << est.apogee_m
            << " sim=" << sim.apogee_m << " rel=" << apogee_rel;
    }
}

TEST(BallisticParity, MatchedPhysicsAscentMaxQWithinBudget) {
    // Measured ascent max-Q agreement is ~0.03–0.09%; this 1% guard is a tight
    // regression contract far under the declared ±5%.
    constexpr double kMaxQBudget = 0.01;

    for (const auto& ns : regime_specs()) {
        const SimAscent sim = run_sim(ns.spec,
            make_estimator_matched_atmosphere(/*max_alt_m=*/30000.0));
        ASSERT_GT(sim.ascent_max_q_pa, 1.0)
            << ns.name << ": no ascent dynamic pressure developed";

        const EstAscent est = run_estimator(ns.spec, sim.t_apogee_s);

        const double maxq_rel =
            std::abs(est.ascent_max_q_pa - sim.ascent_max_q_pa) /
            sim.ascent_max_q_pa;
        std::printf("[MEASURE max-Q]  %-16s est=%.1f sim=%.1f rel=%.4f\n",
                    ns.name, est.ascent_max_q_pa, sim.ascent_max_q_pa, maxq_rel);
        EXPECT_LT(maxq_rel, kMaxQBudget)
            << ns.name << ": max-Q est=" << est.ascent_max_q_pa
            << " sim=" << sim.ascent_max_q_pa << " rel=" << maxq_rel;
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// CAVEAT QUANTIFICATION — the declared exponential-atmosphere modelling error.
//
// Same matched drag/gravity, but the truth Simulator now breathes a realistic
// layered ISA instead of the estimator's exponential air. The residual is the
// exponential-atmosphere caveat the registry declares as a dominant error
// source. This is NOT the ±5% claim — it is the wider, attributable bound that
// makes the modelling simplification honest (Rule #34: measured, not assumed).
// ─────────────────────────────────────────────────────────────────────────────
TEST(BallisticParity, ExpAtmosphereCaveatBoundedVsRealisticISA) {
    // The point is to MEASURE the declared exp-atmosphere caveat, not to claim
    // ±5% against a different atmosphere model. Measured: ~0.4% in the
    // low-altitude subsonic regime (exp ≈ ISA near the ground), growing to
    // ~2.1% at a ~9 km apogee as the two density profiles diverge. This 5%
    // bound is the attributable contract: the exp-atmosphere simplification
    // stays a single-digit-% effect up through the troposphere.
    constexpr double kCaveatBound = 0.05;

    // In-regime specs PLUS a high-apogee spec that drives the rocket into the
    // upper troposphere/tropopause, where exp and ISA densities diverge — so
    // the test actually exercises the caveat instead of only the near-ground
    // band where the two models agree.
    std::vector<NamedSpec> specs = regime_specs();
    {
        DesignSpec s = base_spec();
        s.thrust_max_N = 9000.0;  // high apogee → exp/ISA atmosphere diverges
        s.burn_time_s = 6.0;
        specs.push_back({"highapogee", s});
    }

    for (const auto& ns : specs) {
        const SimAscent sim_isa = run_sim(ns.spec, make_isa_atmosphere());
        ASSERT_GT(sim_isa.apogee_m, 50.0) << ns.name << ": no liftoff on ISA";

        const EstAscent est = run_estimator(ns.spec, sim_isa.t_apogee_s);

        const double apogee_rel =
            std::abs(est.apogee_m - sim_isa.apogee_m) / sim_isa.apogee_m;
        std::printf("[MEASURE ISA]    %-16s est=%.2f sim_isa=%.2f rel=%.4f\n",
                    ns.name, est.apogee_m, sim_isa.apogee_m, apogee_rel);
        EXPECT_LT(apogee_rel, kCaveatBound)
            << ns.name << ": exp-atmosphere caveat apogee est=" << est.apogee_m
            << " sim_isa=" << sim_isa.apogee_m << " rel=" << apogee_rel;
    }
}
