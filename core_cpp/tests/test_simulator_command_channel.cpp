// SPDX-License-Identifier: Apache-2.0
// test_simulator_command_channel.cpp — R4.0 operator-in-the-loop API.
//
// Covers J-R4.0.1 (set_fin_command) + J-R4.0.2 (set_control_mode).
//
// @req SR-UX-060 live commands accepted on a running sim
// @req SR-UX-061 mode switch persists, audit row written

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <memory>

#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::dynamics;
using namespace jihad::sim;

// ===========================================================================
// Minimal sim builder — duplicated from test_simulator.cpp on purpose to
// keep this file self-contained and re-runnable in isolation.
// ===========================================================================
namespace {

std::shared_ptr<AtmosphereModel> make_atmosphere() {
    AtmosphereTable t;
    t.altitude_m = {0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0};
    t.pressure_Pa = {101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032};
    t.temperature_K = {288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08};
    t.density_kg_m3 = {1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7};
    t.speed_of_sound_m_s = {340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0};
    AtmosphereConfig c;
    c.latitude_rad = 24.5 * 0.017453292519943295;
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

std::shared_ptr<PropulsionModel> make_propulsion() {
    PropulsionConfig cfg;
    cfg.propellant_mass = 50.0;
    return std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1, 1.0, 4.0, 5.5, 6.0},
        std::vector<Scalar>{0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0},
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
    return std::make_shared<RocketDynamics>(std::move(cfg), mp);
}

std::shared_ptr<AerodynamicsModel> make_aero() {
    std::vector<Scalar> mach = {0.5, 1.0, 1.5, 2.0, 3.0, 5.0};
    std::vector<Scalar> alpha = {0.0, 5.0, 10.0, 15.0, 20.0};

    auto build_2d = [&](auto f) {
        std::vector<Scalar> v;
        v.reserve(mach.size() * alpha.size());
        for (auto m : mach)
            for (auto a : alpha) v.push_back(f(m, a));
        return v;
    };

    auto ca_v = build_2d([](Scalar m, Scalar a) {
        return 0.30 + 0.20 * std::exp(-((m - 1.0) * (m - 1.0)) / 0.5) - 0.002 * a;
    });
    auto cn_v = build_2d([](Scalar m, Scalar a) {
        return 0.05 * a * (1.5 - 0.1 * m);
    });
    auto cm_v = build_2d([](Scalar m, Scalar a) {
        return -0.04 * a * (1.5 - 0.05 * m);
    });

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

Simulator build_sim_with_actuator(
    std::shared_ptr<ActuatorModel> actuator,
    SimConfig sim_cfg = {}) {
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto phase = make_phase_mgr();
    return Simulator(sim_cfg, dyn, atm, prop, aero, std::move(actuator), phase);
}

Simulator build_default_sim(SimConfig sim_cfg = {}) {
    return build_sim_with_actuator(make_actuator(), sim_cfg);
}

Vector4 vertical_launch_quat() {
    constexpr Scalar half_pi_over_2 = M_PI / 4.0;
    return Vector4(std::cos(half_pi_over_2), 0.0, std::sin(half_pi_over_2), 0.0);
}

}  // namespace

// ===========================================================================
// Defaults + identity
// ===========================================================================

TEST(SimCommandChannel, DefaultModeIsAuto) {
    auto sim = build_default_sim();
    EXPECT_EQ(sim.control_mode(), ControlMode::Auto);
    EXPECT_FALSE(sim.has_fin_override());
}

TEST(SimCommandChannel, ToStringCoversEveryMode) {
    EXPECT_STREQ(to_string(ControlMode::Auto),   "Auto");
    EXPECT_STREQ(to_string(ControlMode::Manual), "Manual");
    EXPECT_STREQ(to_string(ControlMode::Hybrid), "Hybrid");
}

// ===========================================================================
// J-R4.0.1 — set_fin_command + clear_fin_command + clip
// ===========================================================================

TEST(SimCommandChannel, SetFinLatchesOverride) {
    auto sim = build_default_sim();
    EXPECT_FALSE(sim.has_fin_override());
    sim.set_fin_command({0.10, -0.10, 0.10, -0.10});
    EXPECT_TRUE(sim.has_fin_override());

    auto stored = sim.last_fin_override();
    EXPECT_NEAR(stored[0],  0.10, 1e-12);
    EXPECT_NEAR(stored[1], -0.10, 1e-12);
    EXPECT_NEAR(stored[2],  0.10, 1e-12);
    EXPECT_NEAR(stored[3], -0.10, 1e-12);
}

TEST(SimCommandChannel, ClearDropsOverride) {
    auto sim = build_default_sim();
    sim.set_fin_command({0.10, 0.0, 0.0, 0.0});
    ASSERT_TRUE(sim.has_fin_override());
    sim.clear_fin_command();
    EXPECT_FALSE(sim.has_fin_override());
    // Idempotent.
    EXPECT_NO_THROW(sim.clear_fin_command());
    EXPECT_FALSE(sim.has_fin_override());
}

TEST(SimCommandChannel, OverrideIsClippedToHalfPi) {
    auto sim = build_default_sim();
    sim.set_fin_command({+10.0, -10.0, +1.0, -1.0});  // out-of-envelope
    auto stored = sim.last_fin_override();
    constexpr Scalar kHalfPi = 1.5707963267948966;
    EXPECT_NEAR(stored[0],  kHalfPi, 1e-12);
    EXPECT_NEAR(stored[1], -kHalfPi, 1e-12);
    EXPECT_NEAR(stored[2],  1.0,     1e-12);  // within range, unchanged
    EXPECT_NEAR(stored[3], -1.0,     1e-12);
}

// ===========================================================================
// J-R4.0.2 — control_mode resolution + step() respects override
// ===========================================================================

TEST(SimCommandChannel, AutoIgnoresOverride) {
    // Run two sims for one step each: one in Auto with an override
    // latched, one in Auto without an override. Snapshots must match
    // bit-exactly, proving the override is ignored.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;

    auto sim_a = build_default_sim(cfg);
    auto sim_b = build_default_sim(cfg);
    Vector3 vel_init(0.0, 0.0, -50.0);
    const Vector4 quat = vertical_launch_quat();
    sim_a.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_b.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());

    // sim_a has a non-trivial override but mode=Auto → must be ignored.
    sim_a.set_fin_command({0.20, 0.20, -0.20, -0.20});
    ASSERT_EQ(sim_a.control_mode(), ControlMode::Auto);

    const std::array<Scalar, 4> caller{0.0, 0.0, 0.0, 0.0};
    sim_a.step(caller);
    sim_b.step(caller);

    const auto& sa = sim_a.snapshot();
    const auto& sb = sim_b.snapshot();
    EXPECT_NEAR(sa.fin_deflections(0), sb.fin_deflections(0), 1e-12);
    EXPECT_NEAR(sa.fin_deflections(1), sb.fin_deflections(1), 1e-12);
    EXPECT_NEAR(sa.fin_deflections(2), sb.fin_deflections(2), 1e-12);
    EXPECT_NEAR(sa.fin_deflections(3), sb.fin_deflections(3), 1e-12);
    EXPECT_NEAR(sa.pos_ned(0), sb.pos_ned(0), 1e-12);
    EXPECT_NEAR(sa.pos_ned(2), sb.pos_ned(2), 1e-12);
}

TEST(SimCommandChannel, ManualOverridesCallerCommand) {
    // Build two sims: A runs Manual+override, B runs Auto with the same
    // override applied as a *normal* caller command. Their actuator
    // positions must match because Manual feeds the override into the
    // exact same code path the Auto caller would.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;

    auto sim_manual = build_default_sim(cfg);
    auto sim_auto   = build_default_sim(cfg);
    Vector3 vel_init(0.0, 0.0, -50.0);
    const Vector4 quat = vertical_launch_quat();
    sim_manual.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_auto.initialize  (Vector3::Zero(), vel_init, quat, Vector3::Zero());

    const std::array<Scalar, 4> override_cmd{0.05, -0.05, 0.05, -0.05};
    sim_manual.set_control_mode(ControlMode::Manual);
    sim_manual.set_fin_command(override_cmd);

    // sim_auto is given a *different* caller command — it must not affect
    // sim_manual's behaviour, because Manual ignores the caller.
    const std::array<Scalar, 4> distractor{0.20, 0.20, 0.20, 0.20};
    sim_manual.step(distractor);
    sim_auto.step(override_cmd);

    const auto& sm = sim_manual.snapshot();
    const auto& sa = sim_auto.snapshot();
    EXPECT_NEAR(sm.fin_deflections(0), sa.fin_deflections(0), 1e-12);
    EXPECT_NEAR(sm.fin_deflections(1), sa.fin_deflections(1), 1e-12);
    EXPECT_NEAR(sm.fin_deflections(2), sa.fin_deflections(2), 1e-12);
    EXPECT_NEAR(sm.fin_deflections(3), sa.fin_deflections(3), 1e-12);
}

TEST(SimCommandChannel, ManualWithoutOverrideUsesCaller) {
    // Manual mode with no latched override must fall back to the caller
    // command — otherwise the loop would freeze the actuator.
    auto sim_manual = build_default_sim();
    auto sim_auto   = build_default_sim();
    Vector3 vel_init(0.0, 0.0, -50.0);
    const Vector4 quat = vertical_launch_quat();
    sim_manual.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_auto.initialize  (Vector3::Zero(), vel_init, quat, Vector3::Zero());

    sim_manual.set_control_mode(ControlMode::Manual);
    ASSERT_FALSE(sim_manual.has_fin_override());

    const std::array<Scalar, 4> caller{0.07, 0.0, 0.0, 0.0};
    sim_manual.step(caller);
    sim_auto.step(caller);

    EXPECT_NEAR(sim_manual.snapshot().fin_deflections(0),
                sim_auto.snapshot().fin_deflections(0), 1e-12);
}

TEST(SimCommandChannel, HybridAddsOverrideToCaller) {
    // Hybrid: effective = caller + override (per axis), then clipped.
    // Verify by running a third sim in Auto with the pre-summed command.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;

    auto sim_hybrid = build_default_sim(cfg);
    auto sim_auto   = build_default_sim(cfg);
    Vector3 vel_init(0.0, 0.0, -50.0);
    const Vector4 quat = vertical_launch_quat();
    sim_hybrid.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_auto.initialize  (Vector3::Zero(), vel_init, quat, Vector3::Zero());

    const std::array<Scalar, 4> caller   {0.03, -0.03,  0.03, -0.03};
    const std::array<Scalar, 4> override_{0.02,  0.02, -0.02, -0.02};
    const std::array<Scalar, 4> summed   {0.05, -0.01,  0.01, -0.05};

    sim_hybrid.set_control_mode(ControlMode::Hybrid);
    sim_hybrid.set_fin_command(override_);
    sim_hybrid.step(caller);
    sim_auto.step(summed);

    const auto& sh = sim_hybrid.snapshot();
    const auto& sa = sim_auto.snapshot();
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(sh.fin_deflections(i),
                    sa.fin_deflections(i), 1e-12)
            << "axis " << i;
    }
}

TEST(SimCommandChannel, ModeSwitchPersistsAcrossSteps) {
    // Switching mode mid-flight must hold across subsequent steps.
    auto sim = build_default_sim();
    Vector3 vel_init(0.0, 0.0, -50.0);
    sim.initialize(Vector3::Zero(), vel_init,
                   vertical_launch_quat(), Vector3::Zero());

    sim.set_control_mode(ControlMode::Hybrid);
    EXPECT_EQ(sim.control_mode(), ControlMode::Hybrid);
    for (int i = 0; i < 50; ++i) {
        sim.step({0.0, 0.0, 0.0, 0.0});
        EXPECT_EQ(sim.control_mode(), ControlMode::Hybrid);
    }
}

// ===========================================================================
// run() loop honours the same rules as direct step()
// ===========================================================================

TEST(SimCommandChannel, RunLoopRespectsManualOverride) {
    // run() in Manual + override should behave like calling step() with
    // the override on every tick. We assert the final altitude matches.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = false;

    auto sim_run  = build_default_sim(cfg);
    auto sim_step = build_default_sim(cfg);
    Vector3 vel_init(0.0, 0.0, -100.0);
    const Vector4 quat = vertical_launch_quat();
    sim_run.initialize (Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_step.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());

    const std::array<Scalar, 4> ov{0.05, 0.05, -0.05, -0.05};
    sim_run.set_control_mode(ControlMode::Manual);
    sim_run.set_fin_command(ov);
    sim_run.run([](const SimSnapshot&) {
        // Caller command is ignored in Manual; pass anything.
        return std::array<Scalar, 4>{0.0, 0.0, 0.0, 0.0};
    });

    while (sim_step.step(ov)) { /* drain */ }

    EXPECT_NEAR(sim_run.snapshot().pos_ned(2),
                sim_step.snapshot().pos_ned(2), 1e-9);
    EXPECT_NEAR(sim_run.time(), sim_step.time(), 1e-12);
}
