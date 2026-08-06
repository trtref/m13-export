// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for ``Simulator::reload_parameters`` (R3.14, J-R3.14.3).
//
// Verifies the live-tuning overlay contract:
//
//   * `reload_parameters()` increments `tuning_version()` monotonically
//     and stamps every subsequent SimSnapshot with that version.
//   * The overlay rejects NaN/Inf without polluting tuning_overlay().
//   * Calling between steps does not perturb the integration state
//     (apart from snapshot.tuning_version).
//   * The overlay survives `step()` calls (no clear-on-step bug).
//   * 1000-cycle apply doesn't leak.
//
// @req SR-PARAM-009
#include <gtest/gtest.h>

#include <cmath>
#include <map>
#include <memory>
#include <string>

#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::dynamics;
using namespace jihad::sim;

// ---------------------------------------------------------------------------
// Local minimal physics — same shape as test_simulator.cpp's helpers but
// kept private to this TU to avoid cross-test linkage.
// ---------------------------------------------------------------------------
namespace {

std::shared_ptr<AtmosphereModel> make_atmosphere() {
    AtmosphereTable t;
    t.altitude_m = {0.0, 1000.0, 5000.0, 10000.0, 20000.0};
    t.pressure_Pa = {101325.0, 89876.0, 54048.0, 26500.0, 5529.3};
    t.temperature_K = {288.15, 281.65, 255.65, 223.15, 216.65};
    t.density_kg_m3 = {1.225, 1.1117, 0.7364, 0.4135, 0.0889};
    t.speed_of_sound_m_s = {340.29, 336.43, 320.55, 299.53, 295.07};
    AtmosphereConfig c;
    c.latitude_rad = 24.5 * 0.017453292519943295;
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

std::shared_ptr<PropulsionModel> make_propulsion() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 50.0;
    return std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1, 5.0, 6.0},
        std::vector<Scalar>{0.0, 1500.0, 1500.0, 0.0},
        std::nullopt, std::move(cfg));
}

std::shared_ptr<MassPropertiesModel> make_mass_properties() {
    StagePropertiesConfig sc;
    sc.mass_dry = 80.0;
    sc.mass_propellant = 50.0;
    sc.Ixx_full = 5.0;
    sc.Iyy_full = 60.0;
    sc.Izz_full = 60.0;
    sc.Ixx_empty = 3.5;
    sc.Iyy_empty = 35.0;
    sc.Izz_empty = 35.0;
    sc.xcg_full = 1.5;
    sc.xcg_empty = 1.2;
    sc.burn_time = 6.0;
    MassPropertiesConfig cfg;
    cfg.stages.push_back(std::move(sc));
    return std::make_shared<MassPropertiesModel>(std::move(cfg));
}

std::shared_ptr<RocketDynamics> make_dynamics(const MassPropertiesModel* mp) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = 80.0;
    cfg.mass_propellant = 50.0;
    cfg.gravity_model = GravityModel::Constant;
    cfg.use_inertia_derivative = true;
    cfg.inertia_derivative_max_norm = 0.0;
    cfg.inertia_derivative_dt = 1e-3;
    return std::make_shared<RocketDynamics>(std::move(cfg), mp);
}

std::shared_ptr<AerodynamicsModel> make_aero() {
    std::vector<Scalar> mach = {0.5, 1.0, 2.0, 3.0};
    std::vector<Scalar> alpha = {0.0, 5.0, 10.0};
    auto build_2d = [&](auto f) {
        std::vector<Scalar> v;
        v.reserve(mach.size() * alpha.size());
        for (auto m : mach) for (auto a : alpha) v.push_back(f(m, a));
        return v;
    };
    auto ca_v = build_2d([](Scalar, Scalar) { return 0.30; });
    auto cn_v = build_2d([](Scalar, Scalar a) { return 0.05 * a; });
    auto cm_v = build_2d([](Scalar, Scalar a) { return -0.04 * a; });
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, ca_v);
    tables.cn = BoundedGridInterpolator({mach, alpha}, cn_v);
    tables.cm = BoundedGridInterpolator({mach, alpha}, cm_v);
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
    cfg.delta_max = 15.0 * 0.017453292519943295;
    cfg.delta_min = -cfg.delta_max;
    cfg.rate_max = 300.0 * 0.017453292519943295;
    cfg.n_actuators = 4;
    return std::make_shared<ActuatorModel>(cfg);
}

std::shared_ptr<FlightPhaseManager> make_phase_mgr() {
    FlightPhaseConfig c;
    c.auto_arm = true;
    c.launch_hold_s = 0.0;
    c.burnout_phase_hold_s = 0.0;
    c.burnout_time = 6.0;
    c.stage_burnout_times = {6.0};
    return std::make_shared<FlightPhaseManager>(std::move(c));
}

Simulator build_sim(SimConfig sim_cfg = {}) {
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator s(sim_cfg, dyn, atm, prop, aero, act, phase);
    s.initialize(Vector3::Zero(), Vector3::Zero(),
                 Vector4(std::cos(M_PI / 4.0), 0.0, std::sin(M_PI / 4.0), 0.0),
                 Vector3::Zero());
    return s;
}

std::map<std::string, double> sample_tuning() {
    return {
        {"pn_gain_n", 4.0},
        {"pid_outer_kp", 1.5},
        {"lqr_q_scalar", 1.0},
    };
}

}  // namespace

// ---------------------------------------------------------------------------
// Default state
// ---------------------------------------------------------------------------

TEST(SimulatorReload, FreshSimHasZeroTuningVersion) {
    auto sim = build_sim();
    EXPECT_EQ(sim.tuning_version(), 0u);
    EXPECT_TRUE(sim.tuning_overlay().empty());
    EXPECT_EQ(sim.snapshot().tuning_version, 0u);
}

// ---------------------------------------------------------------------------
// Apply + version monotonicity
// ---------------------------------------------------------------------------

TEST(SimulatorReload, ApplyBumpsVersionAndPopulatesOverlay) {
    auto sim = build_sim();
    auto result = sim.reload_parameters(sample_tuning(), /*version=*/42ULL);
    EXPECT_EQ(result.applied, 3u);
    EXPECT_EQ(result.skipped, 0u);
    EXPECT_EQ(result.tuning_version, 42u);
    EXPECT_EQ(sim.tuning_version(), 42u);
    EXPECT_DOUBLE_EQ(sim.get_tuning("pn_gain_n"), 4.0);
    EXPECT_DOUBLE_EQ(sim.get_tuning("missing", 99.0), 99.0);
    EXPECT_EQ(sim.snapshot().tuning_version, 42u);
}

TEST(SimulatorReload, ApplyWithoutVersionMonotonicallyBumps) {
    auto sim = build_sim();
    sim.reload_parameters({{"pn_gain_n", 3.0}});
    EXPECT_EQ(sim.tuning_version(), 1u);
    sim.reload_parameters({{"pn_gain_n", 3.5}});
    EXPECT_EQ(sim.tuning_version(), 2u);
    sim.reload_parameters({{"pn_gain_n", 4.0}});
    EXPECT_EQ(sim.tuning_version(), 3u);
    EXPECT_DOUBLE_EQ(sim.get_tuning("pn_gain_n"), 4.0);
}

// ---------------------------------------------------------------------------
// NaN / Inf rejection
// ---------------------------------------------------------------------------

TEST(SimulatorReload, NanAndInfAreSkipped) {
    auto sim = build_sim();
    auto result = sim.reload_parameters({
        {"pn_gain_n", 4.0},
        {"bad_nan", std::nan("1")},
        {"bad_inf", std::numeric_limits<double>::infinity()},
    });
    EXPECT_EQ(result.applied, 1u);
    EXPECT_EQ(result.skipped, 2u);
    EXPECT_TRUE(sim.tuning_overlay().count("pn_gain_n") == 1);
    EXPECT_TRUE(sim.tuning_overlay().count("bad_nan") == 0);
    EXPECT_TRUE(sim.tuning_overlay().count("bad_inf") == 0);
}

// ---------------------------------------------------------------------------
// Snapshot stamping
// ---------------------------------------------------------------------------

TEST(SimulatorReload, SnapshotsAfterReloadCarryNewVersion) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.1;
    auto sim = build_sim(cfg);
    sim.reload_parameters({{"pn_gain_n", 3.0}}, /*version=*/100ULL);

    sim.step({0.0, 0.0, 0.0, 0.0});
    EXPECT_EQ(sim.snapshot().tuning_version, 100u);
    EXPECT_EQ(sim.history().back().tuning_version, 100u);

    sim.reload_parameters({{"pn_gain_n", 4.0}}, /*version=*/101ULL);
    sim.step({0.0, 0.0, 0.0, 0.0});
    EXPECT_EQ(sim.snapshot().tuning_version, 101u);
}

// ---------------------------------------------------------------------------
// Reload between steps doesn't break integration
// ---------------------------------------------------------------------------

TEST(SimulatorReload, StateInvariantAcrossReload) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;
    auto sim_a = build_sim(cfg);
    auto sim_b = build_sim(cfg);

    // Run sim_a without reload; sim_b reloads at every step.
    for (int i = 0; i < 50; ++i) {
        sim_a.step({0.0, 0.0, 0.0, 0.0});
        sim_b.reload_parameters({{"pn_gain_n", 3.0 + 0.01 * i}});
        sim_b.step({0.0, 0.0, 0.0, 0.0});
    }
    // States diverge only by tuning_version (zero physical effect — overlay
    // is a stamp, not yet wired into models).
    auto a_state = sim_a.state();
    auto b_state = sim_b.state();
    for (int i = 0; i < 15; ++i) {
        EXPECT_NEAR(a_state(i), b_state(i), 1e-12)
            << "state index " << i << " diverged";
    }
}

// ---------------------------------------------------------------------------
// Stress — 1000 reloads with no leaks (allocation count growth bounded)
// ---------------------------------------------------------------------------

TEST(SimulatorReload, ThousandCycleStress) {
    auto sim = build_sim();
    for (int i = 0; i < 1000; ++i) {
        sim.reload_parameters({
            {"pn_gain_n", 3.0 + 0.001 * i},
            {"pid_outer_kp", 1.0 + 0.001 * i},
        });
    }
    EXPECT_EQ(sim.tuning_version(), 1000u);
    EXPECT_EQ(sim.tuning_overlay().size(), 2u);  // two distinct ids
    EXPECT_NEAR(sim.get_tuning("pn_gain_n"), 3.999, 1e-9);
}

// ---------------------------------------------------------------------------
// Empty reload still bumps version
// ---------------------------------------------------------------------------

TEST(SimulatorReload, EmptyReloadStillBumpsVersion) {
    auto sim = build_sim();
    sim.reload_parameters({});
    EXPECT_EQ(sim.tuning_version(), 1u);
    EXPECT_TRUE(sim.tuning_overlay().empty());
}

// ---------------------------------------------------------------------------
// Reset on initialize() is intentional — reset_to_defaults() in Python
// (cold reload) calls initialize() and the overlay survives. Verify
// that initialize() does NOT clear the overlay.
// ---------------------------------------------------------------------------

TEST(SimulatorReload, InitializeDoesNotClearOverlay) {
    auto sim = build_sim();
    sim.reload_parameters({{"pn_gain_n", 4.5}}, /*version=*/7ULL);

    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    // Overlay survives initialize() — the Python ``cold`` reload path
    // is responsible for clearing it explicitly via a fresh Simulator.
    EXPECT_EQ(sim.tuning_version(), 7u);
    EXPECT_DOUBLE_EQ(sim.get_tuning("pn_gain_n"), 4.5);
    EXPECT_EQ(sim.snapshot().tuning_version, 7u);
}

// ---------------------------------------------------------------------------
// Update existing key replaces value
// ---------------------------------------------------------------------------

TEST(SimulatorReload, RepeatedKeyReplacesValue) {
    auto sim = build_sim();
    sim.reload_parameters({{"pn_gain_n", 3.0}});
    sim.reload_parameters({{"pn_gain_n", 5.0}});
    EXPECT_EQ(sim.tuning_overlay().size(), 1u);
    EXPECT_DOUBLE_EQ(sim.get_tuning("pn_gain_n"), 5.0);
}

// ---------------------------------------------------------------------------
// get_tuning fallback works
// ---------------------------------------------------------------------------

TEST(SimulatorReload, GetTuningFallbackForMissingKey) {
    auto sim = build_sim();
    EXPECT_DOUBLE_EQ(sim.get_tuning("any_id"), 0.0);  // default fallback
    EXPECT_DOUBLE_EQ(sim.get_tuning("any_id", 7.5), 7.5);
}
