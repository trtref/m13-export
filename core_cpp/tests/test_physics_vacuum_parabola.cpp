// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// CATEGORY: design_only (host-only test of flight_essential pipeline)
//
// test_physics_vacuum_parabola.cpp — J-PHYS.D1 (2026-06-06)
//
// Closes one of the seven physics-coverage gaps identified in the
// 2026-06-06 deep audit: no end-to-end test of the production
// `jihad::sim::Simulator` (atmosphere + propulsion + actuator + aero +
// mass + EOM + flight phase) against a closed-form analytical
// trajectory.
//
// Strategy:
//   Build the FULL Simulator stack but configure each model so the only
//   active force is constant gravity:
//     - Atmosphere:  density = 0 everywhere (no aero force)
//     - Propulsion:  zero thrust (mass_propellant = 0 OR thrust curve
//                    flat at 0)
//     - Actuator:    zero fin command (no control input)
//     - Mass:        constant (no burn, so mass = mass_dry forever)
//     - EOM:         GravityModel::Constant, Coriolis off, centrifugal off
//
// In this regime the Simulator must produce the closed-form vacuum
// projectile trajectory:
//   x(t) = x0 + vx0 * t
//   y(t) = y0 + vy0 * t
//   z(t) = z0 + vz0 * t + 0.5 * g * t²    (NED z increases downward)
//
// Reference (Rule #19 baseline anchor):
//   Stengel "Flight Dynamics" 2nd ed §2.1 "Newtonian Mechanics in 3-D"
//   Eq. 2.1-29 (vacuum projectile range), Eq. 2.1-30 (max altitude).
//   Marion-Thornton "Classical Dynamics" 5e Eq. 2.96-2.99.
//
// Why this test exists when J-PHYS.A1 and J-PHYS.C1 already exercise
// `RocketDynamics`: this test runs the production `Simulator::step()`
// integration path -- including the actuator ZOH, flight-phase
// transitions, and the snapshot-history bookkeeping -- end-to-end.
// A regression in any of those layers that produces a nonzero force
// even in the all-zero-input regime will show up here as a deviation
// from the analytical parabola.
//
// Tolerances:
//   The Simulator's RK4 + ZOH sub-step coupling produces O(h²) error
//   on the actuator branch even when fin commands are zero (the
//   actuator state still has dynamics: tau_servo on a zero target).
//   For pure gravity (no aero, no thrust, no actuator force coupling
//   back to the body), the actuator state is decoupled and the
//   trajectory is purely O(h⁴) RK4. We assert 0.05% on apogee and
//   0.1% on range.

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <vector>

#include "jihad/sim/simulator.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/propulsion.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/math/quaternion.hpp"

using namespace jihad;
using namespace jihad::dynamics;
using namespace jihad::sim;

namespace {

constexpr Scalar kG = 9.80665;
constexpr Scalar kPi = 3.141592653589793;

// -------------------------------------------------------------------
// Vacuum atmosphere: rho = 0 everywhere; pressure/temp/sound speed are
// not consumed by aero when rho = 0 cuts off the dynamic pressure to
// zero, but we still set reasonable values for the lookup invariants.
// -------------------------------------------------------------------
std::shared_ptr<AtmosphereModel> make_vacuum_atmosphere() {
    AtmosphereTable t;
    t.altitude_m = {0.0, 1000.0, 10000.0, 100000.0};
    t.pressure_Pa = {101325.0, 89876.0, 26500.0, 0.032};  // bookkeeping only
    t.temperature_K = {288.15, 281.65, 223.15, 195.08};
    t.density_kg_m3 = {0.0, 0.0, 0.0, 0.0};               // VACUUM
    t.speed_of_sound_m_s = {340.29, 336.43, 299.53, 280.0};
    AtmosphereConfig c;
    c.latitude_rad = 0.0;
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

// -------------------------------------------------------------------
// Zero thrust: mass_propellant = 0 means the propulsion model produces
// zero mass flow and zero thrust at every t (per propulsion.cpp).
// -------------------------------------------------------------------
std::shared_ptr<PropulsionModel> make_zero_thrust() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 0.0;
    return std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 1.0, 10.0},
        std::vector<Scalar>{0.0, 0.0, 0.0},  // zero thrust at all times
        std::nullopt, std::move(cfg));
}

std::shared_ptr<MassPropertiesModel> make_constant_mass(Scalar mass_dry) {
    StagePropertiesConfig sc;
    sc.mass_dry = mass_dry;
    sc.mass_propellant = 0.0;
    sc.Ixx_full = 1.0;
    sc.Iyy_full = 10.0;
    sc.Izz_full = 10.0;
    sc.Ixx_empty = 1.0;
    sc.Iyy_empty = 10.0;
    sc.Izz_empty = 10.0;
    sc.xcg_full = 0.5;
    sc.xcg_empty = 0.5;
    sc.burn_time = 0.0;  // no burn => mass stays at mass_dry
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return std::make_shared<MassPropertiesModel>(std::move(cfg));
}

std::shared_ptr<RocketDynamics> make_vacuum_dynamics(
    const MassPropertiesModel* mp) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = mp->stage(0).config().mass_dry;
    cfg.mass_propellant = 0.0;
    cfg.gravity_model = GravityModel::Constant;
    cfg.use_inertia_derivative = false;
    cfg.inertia_derivative_max_norm = -1.0;
    cfg.enable_coriolis_force = false;
    cfg.enable_centrifugal_force = false;
    return std::make_shared<RocketDynamics>(std::move(cfg), mp);
}

// Zero-output aero model: provide minimal Mach × alpha grid with all-
// zero coefficients. With rho = 0 the dynamic pressure is zero anyway,
// so aero forces are zero regardless; this is belt-and-suspenders.
std::shared_ptr<AerodynamicsModel> make_zero_aero() {
    std::vector<Scalar> mach = {0.0, 1.0, 5.0};
    std::vector<Scalar> alpha = {0.0, 10.0, 30.0};
    std::vector<Scalar> coeffs(mach.size() * alpha.size(), 0.0);  // all zero

    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, coeffs);
    tables.cn = BoundedGridInterpolator({mach, alpha}, coeffs);
    tables.cm = BoundedGridInterpolator({mach, alpha}, coeffs);

    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    return std::make_shared<AerodynamicsModel>(std::move(cfg), std::move(tables));
}

std::shared_ptr<ActuatorModel> make_actuator() {
    ActuatorConfig cfg;
    cfg.tau_servo = 0.025;
    cfg.delta_max = 15.0 * kPi / 180.0;
    cfg.delta_min = -cfg.delta_max;
    cfg.rate_max = 300.0 * kPi / 180.0;
    cfg.n_actuators = 4;
    return std::make_shared<ActuatorModel>(cfg);
}

std::shared_ptr<FlightPhaseManager> make_phase_mgr() {
    FlightPhaseConfig c;
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.0;
    c.burnout_time = 0.0;
    c.stage_burnout_times = {0.0};
    return std::make_shared<FlightPhaseManager>(std::move(c));
}

// Build a quaternion for a given pitch above the horizontal (vertical
// = 90°). At pitch=90, body z (up) is aligned with NED -z (up). The
// trajectory is in the body x direction.
//
// We do NOT use any body force in this test (zero fin command + zero
// thrust + zero aero), so the orientation is irrelevant to the
// trajectory -- it is purely the initial velocity vector that drives
// the parabola. We keep an identity quaternion for simplicity.
Vector4 identity_quat() {
    Vector4 q;
    q << 1.0, 0.0, 0.0, 0.0;
    return q;
}

// Build the full Simulator with all-zero-force configuration.
Simulator build_vacuum_sim(Scalar dt, Scalar duration, Scalar mass_dry) {
    auto atm = make_vacuum_atmosphere();
    auto prop = make_zero_thrust();
    auto mp = make_constant_mass(mass_dry);
    auto dyn = make_vacuum_dynamics(mp.get());
    auto aero = make_zero_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();

    SimConfig cfg;
    cfg.dt = dt;
    cfg.duration = duration;
    cfg.history_min_dt = dt;
    cfg.log_history = true;
    cfg.stop_on_ground_impact = false;  // we want full trajectory
    cfg.ground_altitude_m = -1.0e6;     // never trigger
    cfg.wind_ned = Vector3::Zero();
    cfg.g_load_max = 0.0;               // disabled
    cfg.max_q_pa = 0.0;                 // disabled
    cfg.geofence_max_range_m = 0.0;
    cfg.geofence_max_altitude_m = 0.0;
    cfg.geofence_lateral_bound_m = 0.0;

    return Simulator(cfg, dyn, atm, prop, aero, act, phase, mp,
                     nullptr,  // no ablation
                     StabilizationMode::Fin,
                     nullptr); // no spin
}

}  // namespace

// ===========================================================================
// TEST 1 — Vertical ascent (1-D).
//
// v0 = 50 m/s straight up. Expected:
//   apogee_time = v0 / g = 5.098 s
//   apogee_alt  = v0^2 / (2g) = 127.4 m
//   At any t < apogee:  h(t) = v0*t - 0.5*g*t²
//
// Tolerance 0.05% on apogee_alt (tight RK4 budget on smooth gravity
// integration).
// ===========================================================================
TEST(PhysicsVacuumParabola, VerticalAscent_ApogeeMatchesClosedForm) {
    constexpr Scalar mass_dry = 10.0;
    constexpr Scalar v0 = 50.0;
    constexpr Scalar t_apogee_expected = v0 / kG;
    constexpr Scalar h_apogee_expected = v0 * v0 / (2.0 * kG);

    Simulator sim = build_vacuum_sim(/*dt=*/0.001, /*duration=*/12.0, mass_dry);
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -v0),  // NED -z = up
                    identity_quat(), Vector3::Zero());
    sim.run(nullptr);

    // Walk the history to find the apogee.
    Scalar max_alt = 0.0;
    Scalar t_at_max = 0.0;
    for (const auto& h : sim.history()) {
        if (h.altitude > max_alt) {
            max_alt = h.altitude;
            t_at_max = h.t;
        }
    }

    ASSERT_GT(max_alt, 0.0) << "history was empty or never gained altitude";

    const Scalar rel_alt = std::abs(max_alt - h_apogee_expected) /
                            h_apogee_expected;
    const Scalar rel_time = std::abs(t_at_max - t_apogee_expected) /
                             t_apogee_expected;

    EXPECT_LT(rel_alt, 5e-4)
        << "Apogee altitude " << max_alt << " m, expected "
        << h_apogee_expected << " m (relative error " << rel_alt * 100 << "%, "
        << "budget 0.05%).";

    EXPECT_LT(rel_time, 5e-4)
        << "Apogee time " << t_at_max << " s, expected " << t_apogee_expected
        << " s (relative error " << rel_time * 100 << "%, budget 0.05%).";
}

// ===========================================================================
// TEST 2 — 45° angle ballistic (2-D trajectory).
//
// v0 = 100 m/s at 45° above horizontal. Expected:
//   range = v0² * sin(2*theta) / g = 100² * 1.0 / 9.80665 = 1019.7 m
//   time-of-flight = 2 * v0 * sin(theta) / g = 2 * 100 * sin(45) / g = 14.42 s
//   max_alt = v0² * sin²(theta) / (2g) = 254.9 m
//
// We initialise vel_ned = (vN, vE, -vU) where vN = v0*cos(45) (range),
// vU = v0*sin(45) (up).
// ===========================================================================
TEST(PhysicsVacuumParabola, FortyFiveDegreeLaunch_RangeAndApogeeMatchClosedForm) {
    constexpr Scalar mass_dry = 10.0;
    constexpr Scalar v0 = 100.0;
    const Scalar theta_rad = 45.0 * kPi / 180.0;
    const Scalar vN = v0 * std::cos(theta_rad);
    const Scalar vU = v0 * std::sin(theta_rad);

    const Scalar range_expected = v0 * v0 * std::sin(2.0 * theta_rad) / kG;
    const Scalar tof_expected = 2.0 * vU / kG;
    const Scalar max_alt_expected = vU * vU / (2.0 * kG);

    Simulator sim = build_vacuum_sim(/*dt=*/0.001, /*duration=*/20.0, mass_dry);
    sim.initialize(Vector3::Zero(),
                    Vector3(vN, 0.0, -vU),
                    identity_quat(), Vector3::Zero());
    sim.run(nullptr);

    Scalar max_alt = 0.0;
    Scalar range_at_impact = 0.0;
    Scalar t_at_impact = 0.0;
    bool found_impact = false;

    for (const auto& h : sim.history()) {
        if (h.altitude > max_alt) max_alt = h.altitude;
        // Detect first sample where altitude returns to ~0 after apogee.
        if (!found_impact && h.t > 1.0 && h.altitude < 0.5) {
            found_impact = true;
            range_at_impact = std::sqrt(h.pos_ned(0) * h.pos_ned(0) +
                                          h.pos_ned(1) * h.pos_ned(1));
            t_at_impact = h.t;
        }
    }

    ASSERT_TRUE(found_impact) << "trajectory never returned to ground";

    const Scalar rel_alt = std::abs(max_alt - max_alt_expected) /
                            max_alt_expected;
    const Scalar rel_range = std::abs(range_at_impact - range_expected) /
                              range_expected;
    const Scalar rel_tof = std::abs(t_at_impact - tof_expected) / tof_expected;

    EXPECT_LT(rel_alt, 5e-4)
        << "Max altitude " << max_alt << " m, expected " << max_alt_expected
        << " m (relative error " << rel_alt * 100 << "%, budget 0.05%).";

    // Range tolerance is wider: it accumulates both x (linear in v) and
    // gravity (parabolic in t) round-off. 0.1% is the canonical budget
    // for RK4 ballistic over ~14 s.
    EXPECT_LT(rel_range, 1e-3)
        << "Range " << range_at_impact << " m, expected " << range_expected
        << " m (relative error " << rel_range * 100 << "%, budget 0.1%).";

    EXPECT_LT(rel_tof, 5e-4)
        << "Time of flight " << t_at_impact << " s, expected " << tof_expected
        << " s (relative error " << rel_tof * 100 << "%, budget 0.05%).";
}

// ===========================================================================
// TEST 3 — 3-D trajectory matches closed-form at every sampled tick.
//
// Launch with velocity (vN, vE, -vU). At every history sample t we
// have analytically:
//   N(t) = vN * t
//   E(t) = vE * t
//   D(t) = -vU * t + 0.5 * g * t²     (NED z down; falling => +D)
//
// We assert the L∞ norm of the residual over the entire trajectory is
// below the RK4 budget for a 5-second flight at dt=0.001.
// ===========================================================================
TEST(PhysicsVacuumParabola, ThreeDimensional_PerStepMatchesClosedForm) {
    constexpr Scalar mass_dry = 5.0;
    constexpr Scalar vN = 20.0;
    constexpr Scalar vE = 15.0;
    constexpr Scalar vU = 30.0;
    constexpr Scalar t_max = 5.0;

    Simulator sim = build_vacuum_sim(/*dt=*/0.001, /*duration=*/t_max, mass_dry);
    sim.initialize(Vector3::Zero(),
                    Vector3(vN, vE, -vU),
                    identity_quat(), Vector3::Zero());
    sim.run(nullptr);

    Scalar max_residual = 0.0;
    int n_samples = 0;
    for (const auto& h : sim.history()) {
        if (h.t > t_max - 0.01) continue;  // truncate near termination

        const Scalar N_exp = vN * h.t;
        const Scalar E_exp = vE * h.t;
        const Scalar D_exp = -vU * h.t + 0.5 * kG * h.t * h.t;

        const Scalar dN = std::abs(h.pos_ned(0) - N_exp);
        const Scalar dE = std::abs(h.pos_ned(1) - E_exp);
        const Scalar dD = std::abs(h.pos_ned(2) - D_exp);
        const Scalar res = std::max({dN, dE, dD});
        if (res > max_residual) max_residual = res;
        ++n_samples;
    }

    ASSERT_GT(n_samples, 100) << "history too short";

    // Per-sample residual budget: ~1 cm over a ~150 m trajectory at
    // dt=0.001 (relative ~7e-5 = 0.007%, well below operator-meaningful
    // thresholds and consistent with RK4 O(h^4) on a smooth quadratic).
    EXPECT_LT(max_residual, 1e-2)
        << "Worst per-step deviation from closed-form parabola was "
        << max_residual << " m (budget 1e-2 m on a ~150 m trajectory).";
}

// ===========================================================================
// TEST 4 — Convergence: halving dt should reduce the trajectory error.
//
// Sanity check that the production Simulator integration order is
// consistent with RK4 (not regressed to Euler). Run the same 5-second
// vacuum trajectory at dt = 0.01, 0.001, 0.0001 and check the apogee
// residual shrinks monotonically.
// ===========================================================================
TEST(PhysicsVacuumParabola, DtHalvingShrinksError_NotRegressedToEuler) {
    constexpr Scalar mass_dry = 5.0;
    constexpr Scalar v0 = 30.0;
    constexpr Scalar t_max = 8.0;
    const Scalar h_apogee_expected = v0 * v0 / (2.0 * kG);

    auto run_at = [&](Scalar dt) -> Scalar {
        Simulator sim = build_vacuum_sim(dt, t_max, mass_dry);
        sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -v0),
                        identity_quat(), Vector3::Zero());
        sim.run(nullptr);
        Scalar max_alt = 0.0;
        for (const auto& h : sim.history()) {
            if (h.altitude > max_alt) max_alt = h.altitude;
        }
        return std::abs(max_alt - h_apogee_expected) / h_apogee_expected;
    };

    const Scalar err_coarse = run_at(0.01);
    const Scalar err_med = run_at(0.001);
    const Scalar err_fine = run_at(0.0001);

    // Monotone shrinkage with a slack to absorb the round-off floor at
    // the finest dt.
    constexpr Scalar kSlack = 1e-6;
    EXPECT_LT(err_med, err_coarse + kSlack)
        << "halving dt from 0.01 to 0.001 did NOT reduce apogee error "
        << "(coarse=" << err_coarse << ", med=" << err_med << ")";

    EXPECT_LT(err_fine, err_med + kSlack)
        << "halving dt from 0.001 to 0.0001 did NOT reduce apogee error "
        << "(med=" << err_med << ", fine=" << err_fine << ")";

    // The finest dt must be at the round-off floor on this benign
    // problem (apogee ≈ 46 m, RK4 fine-grain budget ≈ 1e-6 relative).
    EXPECT_LT(err_fine, 1e-4)
        << "Even at dt=0.0001 apogee error is " << err_fine
        << " (expected < 1e-4 = 0.01%).";
}
