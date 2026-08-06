/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_simulator.cpp — End-to-end ballistic flight scenarios.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <utility>

#include "jihad/sim/simulator.hpp"

#include "jihad/common/physical_envelope.hpp"  // J-R7.72 integration-step helper
#include "jihad/dynamics/air_breathing_deck.hpp"  // J-PROP.B live-engine ABI test
#include "jihad/gnc/types.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"
#include "jihad/sim/cpa_bracket.hpp"
#include "jihad/sim/default_sim_factory.hpp"

using namespace jihad;
using namespace jihad::dynamics;
using namespace jihad::sim;

// ===========================================================================
// Helpers — build a minimal but realistic single-stage rocket.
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

class DiagnosticPropulsionSource final : public IPropulsionSource {
  public:
    explicit DiagnosticPropulsionSource(ThrustResult result)
        : result_(result) {}

    ThrustResult evaluate(const PropulsionInputs&) const override {
        return result_;
    }

    bool is_air_breathing() const noexcept override { return false; }

    const char* propulsion_kind() const noexcept override {
        return "diagnostic-test";
    }

  private:
    ThrustResult result_;
};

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

std::shared_ptr<AerodynamicsModel> make_aero(
    bool include_launcher_support_caa = false,
    Scalar cp_shift_m = Scalar{0}) {
    // Synthetic 2-D tables (Mach × alpha_deg) sized so the rocket flies sanely.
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
    if (include_launcher_support_caa) {
        tables.launcher_support_caa = BoundedGridInterpolator(
            {
                std::vector<Scalar>{0.0, 10.0},
                std::vector<Scalar>{1.0e2, 1.0e10},
            },
            std::vector<Scalar>{0.42, 0.42, 0.42, 0.42});
    }

    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    cfg.CP_shift_m = cp_shift_m;
    return std::make_shared<AerodynamicsModel>(std::move(cfg), std::move(tables));
}

std::shared_ptr<AerodynamicsModel> make_zero_aero() {
    const std::vector<Scalar> mach = {0.0, 10.0};
    const std::vector<Scalar> alpha = {0.0, 10.0};
    const std::vector<Scalar> zeros(4U, Scalar{0});
    AeroTables tables;
    tables.ca = BoundedGridInterpolator({mach, alpha}, zeros);
    tables.cn = BoundedGridInterpolator({mach, alpha}, zeros);
    tables.cm = BoundedGridInterpolator({mach, alpha}, zeros);
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.compute_fin_drag = false;
    return std::make_shared<AerodynamicsModel>(
        std::move(cfg), std::move(tables));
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
    return std::make_shared<FlightPhaseManager>(std::move(c));
}

Simulator build_default_sim(SimConfig sim_cfg = {}) {
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    // RocketDynamics uses the explicit non-owning constructor in this legacy
    // fixture, so the returned Simulator must retain the backing mass model.
    // Omitting it leaves dyn->mass_model_ dangling as soon as this helper
    // returns (caught by the Verify ASan campaign).
    return Simulator(sim_cfg, dyn, atm, prop, aero, act, phase, mp);
}

Simulator build_diagnostic_propulsion_sim(ThrustResult result) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    auto mass = make_mass_properties();
    return Simulator(
        cfg,
        make_dynamics(mass.get()),
        make_atmosphere(),
        std::make_shared<DiagnosticPropulsionSource>(result),
        make_aero(),
        make_actuator(),
        make_phase_mgr(),
        mass);
}

class OneTickLauncher final : public launchers::ILauncherModel {
  public:
    OneTickLauncher() = default;

    explicit OneTickLauncher(bool use_free_body_specific_force)
        : use_free_body_specific_force_(use_free_body_specific_force) {}

    explicit OneTickLauncher(
        launchers::ReleaseIntegratorContinuation continuation) {
        release_event_.integrator_continuation = std::move(continuation);
    }

    const char* archetype_id() const noexcept override {
        return "test_one_tick_launcher";
    }

    void initialize(const Vector3&, const Vector4&) override {
        status_ = launchers::LauncherStatus{};
        step_count_ = 0U;
        thrust_time_integral_N_s_ = Scalar{0};
    }

    bool step(Scalar t_s, Scalar dt_s,
              launchers::ConstrainedState& state) override {
        ++step_count_;
        thrust_time_integral_N_s_ += state.thrust_N * dt_s;
        state.use_free_body_specific_force_for_accelerometer =
            use_free_body_specific_force_;
        last_state_ = state;
        status_.phase = launchers::LifecyclePhase::Free;
        status_.t_phase_start_s = t_s;
        status_.t_in_phase_s = 0.0;
        status_.is_attached = false;
        (void)dt_s;
        return false;
    }

    const launchers::ConstrainedState& last_state() const noexcept {
        return last_state_;
    }

    std::size_t step_count() const noexcept { return step_count_; }

    Scalar thrust_time_integral_N_s() const noexcept {
        return thrust_time_integral_N_s_;
    }

    launchers::LauncherStatus status() const noexcept override {
        return status_;
    }

    const launchers::ReleaseTrigger& release_trigger()
        const noexcept override {
        return trigger_;
    }

    launchers::ReleaseEvent compute_release_event() const override {
        return release_event_;
    }

  private:
    launchers::LauncherStatus status_{};
    launchers::ReleaseTrigger trigger_{};
    launchers::ReleaseEvent release_event_{};
    launchers::ConstrainedState last_state_{};
    bool use_free_body_specific_force_ = false;
    std::size_t step_count_ = 0U;
    Scalar thrust_time_integral_N_s_ = Scalar{0};
};

Simulator build_constant_burnout_sim(
    SimConfig cfg, Scalar dry_mass_kg, Scalar propellant_mass_kg,
    Scalar thrust_N, Scalar burnout_time_s) {
    StagePropertiesConfig stage;
    stage.mass_dry = dry_mass_kg;
    stage.mass_propellant = propellant_mass_kg;
    stage.Ixx_full = 2.0;
    stage.Iyy_full = 20.0;
    stage.Izz_full = 20.0;
    stage.Ixx_empty = 2.0;
    stage.Iyy_empty = 20.0;
    stage.Izz_empty = 20.0;
    stage.xcg_full = 1.0;
    stage.xcg_empty = 1.0;
    stage.burn_time = burnout_time_s;
    stage.has_motor = true;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {stage};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

    PropulsionConfig propulsion_cfg;
    propulsion_cfg.propellant_mass = propellant_mass_kg;
    auto propulsion = std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, burnout_time_s},
        std::vector<Scalar>{thrust_N, thrust_N},
        std::vector<Scalar>{0.0, 0.0},
        std::move(propulsion_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = dry_mass_kg;
    dynamics_cfg.mass_propellant = propellant_mass_kg;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics = std::make_shared<RocketDynamics>(
        dynamics_cfg, mass.get());

    return Simulator(
        cfg, dynamics, make_atmosphere(), propulsion, make_zero_aero(),
        make_actuator(), make_phase_mgr(), mass);
}

Simulator build_ecef_sim(
    SimConfig sim_cfg, const Vector3& origin_lla,
    GravityModel gravity_model = GravityModel::J2,
    std::shared_ptr<FlightPhaseManager> phase = nullptr) {
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = 80.0;
    dynamics_cfg.mass_propellant = 50.0;
    dynamics_cfg.gravity_model = gravity_model;
    dynamics_cfg.origin_lla = origin_lla;
    dynamics_cfg.enable_coriolis_force = true;
    dynamics_cfg.enable_centrifugal_force = true;
    dynamics_cfg.frame_honest_gravity = true;
    dynamics_cfg.use_inertia_derivative = true;
    dynamics_cfg.inertia_derivative_max_norm = 0.0;
    dynamics_cfg.inertia_derivative_dt = 1e-3;
    auto dyn = std::make_shared<RocketDynamics>(
        std::move(dynamics_cfg),
        std::static_pointer_cast<const MassPropertiesModel>(mp));
    auto aero = make_aero();
    auto act = make_actuator();
    if (!phase) {
        phase = make_phase_mgr();
    }
    return Simulator(sim_cfg, dyn, atm, prop, aero, act, phase);
}

}  // namespace

// ===========================================================================
// Construction & validation
// ===========================================================================
TEST(Simulator, RejectsNullModels) {
    SimConfig cfg;
    EXPECT_THROW(Simulator(cfg, nullptr, nullptr, nullptr, nullptr, nullptr,
                            nullptr),
                 std::invalid_argument);
}

TEST(Simulator, RejectsZeroDt) {
    SimConfig cfg;
    cfg.dt = 0.0;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    EXPECT_THROW(Simulator(cfg, dyn, atm, prop, aero, act, phase),
                 std::invalid_argument);
}

TEST(SimulatorReferenceSeparationPulse, RejectsUnauthorizedOrHalfAuthoredPulse) {
    SimConfig unauthorized;
    unauthorized.reference_separation_pulse_enabled = true;
    unauthorized.reference_separation_pulse_duration_s = 0.04;
    unauthorized.reference_separation_pulse_force_body_N =
        Vector3(10000.0, 0.0, 0.0);
    EXPECT_THROW(build_default_sim(unauthorized), std::invalid_argument);

    SimConfig disabled_with_payload;
    disabled_with_payload.reference_separation_pulse_duration_s = 0.04;
    disabled_with_payload.reference_separation_pulse_force_body_N =
        Vector3(10000.0, 0.0, 0.0);
    EXPECT_THROW(build_default_sim(disabled_with_payload),
                 std::invalid_argument);
}

TEST(SimulatorSeparationDevice, RejectsAbsolutePulseWithoutStageEventOwner) {
    SimConfig cfg;
    SeparationDeviceConfig device;
    device.stage_index = 0;
    device.thruster_count = 4;
    device.force_per_thruster_N = 2500.0;
    device.duration_s = 0.04;
    device.axial_cant_deg = 0.0;
    device.ring_station_from_nose_m = 4.219;
    device.ring_radius_m = 0.1985;
    device.clocking_offset_deg = 45.0;
    cfg.separation_devices = {device};

    EXPECT_THROW(build_default_sim(cfg), std::invalid_argument);
}

TEST(SimulatorSeparationDevice,
     GncPushActivatesPulseAndItSurvivesStageCursorHandoff) {
    StagePropertiesConfig booster;
    booster.mass_dry = 20.0;
    booster.mass_propellant = 5.0;
    booster.Ixx_full = 2.0;
    booster.Iyy_full = 20.0;
    booster.Izz_full = 20.0;
    booster.Ixx_empty = 1.5;
    booster.Iyy_empty = 12.0;
    booster.Izz_empty = 12.0;
    booster.xcg_full = 1.0;
    booster.xcg_empty = 0.8;
    booster.burn_time = 1.0;
    booster.has_motor = true;
    booster.separation_trigger = SeparationTrigger::Burnout;
    booster.gnc_separation_logic.enabled = true;
    booster.gnc_separation_logic.minimum_stage_elapsed_s = 0.0;
    booster.gnc_separation_logic.elapsed_time_enabled = true;
    booster.gnc_separation_logic.elapsed_time_at_least_s = 0.02;

    StagePropertiesConfig warhead;
    warhead.mass_dry = 10.0;
    warhead.mass_propellant = 0.0;
    warhead.Ixx_full = 1.0;
    warhead.Iyy_full = 5.0;
    warhead.Izz_full = 5.0;
    warhead.Ixx_empty = 1.0;
    warhead.Iyy_empty = 5.0;
    warhead.Izz_empty = 5.0;
    warhead.xcg_full = 0.4;
    warhead.xcg_empty = 0.4;
    warhead.burn_time = 0.0;
    warhead.has_motor = false;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {booster, warhead};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = 30.0;
    dynamics_cfg.mass_propellant = 5.0;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics =
        std::make_shared<RocketDynamics>(dynamics_cfg, mass.get());

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.08;
    cfg.stop_on_ground_impact = false;
    SeparationDeviceConfig device;
    device.stage_index = 0;
    device.thruster_count = 4;
    device.force_per_thruster_N = 2500.0;
    device.duration_s = 0.04;
    device.axial_cant_deg = 0.0;
    device.ring_station_from_nose_m = 1.0;
    device.ring_radius_m = 0.1;
    cfg.separation_devices = {device};

    Simulator sim(cfg, dynamics, make_atmosphere(), make_propulsion(),
                  make_aero(), make_actuator(), make_phase_mgr(), mass);
    sim.initialize(Vector3(0.0, 0.0, -1000.0), Vector3::Zero(),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    std::map<int, Scalar> force_by_centisecond;
    std::map<int, int> stage_by_centisecond;
    while (sim.time() < 0.07) {
        ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
        const SimSnapshot& snap = sim.snapshot();
        const int centisecond =
            static_cast<int>(std::llround(snap.t * 100.0));
        force_by_centisecond[centisecond] =
            snap.separation_device_force_body_N(0);
        stage_by_centisecond[centisecond] = snap.current_stage;
    }

    ASSERT_EQ(mass->current_stage_idx(), 1);
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(1), 0.0);      // condition not met
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(2), 0.0);      // pre-event state
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(3), 10000.0);  // GNC Push + handoff
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4), 10000.0);  // inside pulse
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(5), 10000.0);  // inside pulse
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(6), 0.0);      // exact end
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(7), 0.0);      // above end
    EXPECT_EQ(stage_by_centisecond.at(3), 1)
        << "the device must remain active after the stage cursor advances";
}

TEST(SimulatorReferenceSeparationPulse, IsSeparateFromMotorThrustAndBounded) {
    SimConfig cfg;
    cfg.reference_compatibility_authorized = true;
    cfg.reference_separation_pulse_enabled = true;
    cfg.reference_separation_pulse_start_s = 0.0;
    cfg.reference_separation_pulse_duration_s = 0.04;
    cfg.reference_separation_pulse_force_body_N =
        Vector3(10000.0, 0.0, 0.0);
    auto sim = build_default_sim(cfg);
    sim.initialize(
        Vector3::Zero(), Vector3::Zero(),
        Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero(), 130.0);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot snap = sim.snapshot();
    EXPECT_GT(snap.thrust, 0.0);
    EXPECT_EQ(
        snap.separation_device_force_body_N,
        Vector3(10000.0, 0.0, 0.0));
    EXPECT_EQ(
        snap.forces_body,
        Vector3(10000.0 + snap.thrust, 0.0, 0.0));
}

TEST(SimulatorReferenceSeparationPulse,
     UsesAuthoredTickSemanticsAtStartAndEnd) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 46.0;
    cfg.stop_on_ground_impact = false;
    cfg.reference_compatibility_authorized = true;
    cfg.reference_separation_pulse_enabled = true;
    cfg.reference_separation_pulse_start_s = 45.71;
    cfg.reference_separation_pulse_duration_s = 0.04;
    cfg.reference_separation_pulse_force_body_N =
        Vector3(10000.0, 0.0, 0.0);
    auto sim = build_default_sim(cfg);
    sim.initialize(
        Vector3(0.0, 0.0, -100000.0), Vector3::Zero(),
        Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero(), 130.0);

    std::map<int, Scalar> force_by_centisecond;
    while (sim.time() < 45.77) {
        ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
        const SimSnapshot& snap = sim.snapshot();
        if (snap.t >= 45.69) {
            const int centisecond =
                static_cast<int>(std::llround(snap.t * 100.0));
            force_by_centisecond[centisecond] =
                snap.separation_device_force_body_N(0);
        }
    }

    ASSERT_GE(force_by_centisecond.size(), 8u);
    // Public snapshots are endpoint-boundary records: the diagnostic belongs
    // to the same t/pos/vel/quat boundary it is stamped with.
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4571), 10000.0); // exact start
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4572), 10000.0); // above start
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4573), 10000.0); // inside
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4574), 10000.0); // below end
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4575), 0.0);     // exact end
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4576), 0.0);     // above end
    EXPECT_DOUBLE_EQ(force_by_centisecond.at(4577), 0.0);     // above end
}

TEST(SimulatorSnapshot,
     FreeFlightEndpointSnapshotUsesEndpointForcesAndSpecificForce) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    constexpr Scalar half_pi_over_2 = M_PI / 4.0;
    sim.initialize(Vector3(0.0, 0.0, -1000.0), Vector3::Zero(),
                   Vector4(std::cos(half_pi_over_2), 0.0,
                           std::sin(half_pi_over_2), 0.0),
                   Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot snap = sim.snapshot();

    EXPECT_NEAR(snap.t, cfg.dt, 1e-15);
    EXPECT_GT(snap.thrust, 0.0)
        << "snapshot must not publish the t=0 k1 thrust at the t=dt boundary";
    ASSERT_TRUE(snap.has_executed_specific_force_body);
    ASSERT_GT(snap.mass, 0.0);
    EXPECT_TRUE(snap.executed_specific_force_body_m_s2.isApprox(
        snap.forces_body / snap.mass, 1e-14))
        << "GNC accel_body authority must share the same endpoint boundary "
           "as forces_body/mass";
}

TEST(SimulatorMotorDiagnostic,
     ZeroBaseThrustAtIgnitionIsNotAnExecutionAnomaly) {
    auto sim = build_diagnostic_propulsion_sim(
        ThrustResult{0.0, 0.0, 0.0, 0.0, 0.0, true});
    sim.initialize(Vector3(0.0, 0.0, -1000.0), Vector3::Zero(),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_TRUE(sim.snapshot().motor_on);
    EXPECT_FALSE(sim.snapshot().motor_anomaly);
}

TEST(SimulatorMotorDiagnostic,
     PositiveBaseThrustWithMissingExecutionIsAnAnomaly) {
    auto sim = build_diagnostic_propulsion_sim(
        ThrustResult{0.0, 1000.0, 0.0, 0.0, 0.0, true});
    sim.initialize(Vector3(0.0, 0.0, -1000.0), Vector3::Zero(),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_TRUE(sim.snapshot().motor_on);
    EXPECT_TRUE(sim.snapshot().motor_anomaly);
}

// ===========================================================================
// J-R7.72 — Zarchan Ch.5 dynamic integration-step adequacy (native-caller path)
//
// The static [1e-6, 0.1] dt envelope admits steps that violate the Ch.5
// dt <= tau_fastest/2 (RK4) rule. The server warns via
// collect_integration_step_warnings, but the native-caller / pybind path bypassed
// it entirely — so the Simulator now computes a queryable diagnostic at ctor.
// Default actuator tau = 0.025 s => max_dt = 0.0125 s.
// ===========================================================================
TEST(SimulatorIntegrationStep, FlagsCoarseStepVsServoLag) {
    SimConfig cfg;
    cfg.dt = 0.02;  // inside the static envelope, but > tau/2 = 0.0125
    auto sim = build_default_sim(cfg);
    EXPECT_FALSE(sim.integration_step_adequate());
    EXPECT_NEAR(sim.integration_step_tau_fastest_s(), 0.025, 1e-12);
    EXPECT_NEAR(sim.integration_step_recommended_max_dt_s(), 0.0125, 1e-12);
}

TEST(SimulatorIntegrationStep, AcceptsAdequateStep) {
    SimConfig cfg;
    cfg.dt = 0.01;  // <= tau/2 = 0.0125
    auto sim = build_default_sim(cfg);
    EXPECT_TRUE(sim.integration_step_adequate());
}

TEST(SimulatorIntegrationStep, AdequacyHelperTreatsUnknownTauAsAdequate) {
    // Rule #12 — a non-positive / non-finite tau means "no fast mode to bind
    // against" => adequate (no fabricated failure).
    EXPECT_TRUE(physical_envelope::integration_step_adequate(0.1, 0.0));
    EXPECT_TRUE(physical_envelope::integration_step_adequate(0.1, -1.0));
    EXPECT_FALSE(physical_envelope::integration_step_adequate(0.02, 0.025));
    EXPECT_TRUE(physical_envelope::integration_step_adequate(0.01, 0.025));
    EXPECT_NEAR(physical_envelope::integration_step_recommended_max_dt_s(0.025),
                0.0125, 1e-12);
}

// J-R7.72 — the airframe short-period fold-in (the last deferred fast mode).
TEST(SimulatorIntegrationStep, CmAlphaSlopeMatchesTable) {
    // make_aero(): cm = -0.04·α·(1.5 - 0.05·m). The near-trim slope at m=1 is
    // -0.04·1.45 per deg → per rad. cm_alpha_per_rad must reproduce it.
    auto aero = make_aero();
    const Scalar expected_per_rad =
        -0.04 * (1.5 - 0.05 * 1.0) * 57.29577951308232;
    EXPECT_NEAR(aero->cm_alpha_per_rad(1.0), expected_per_rad, 1e-6);
}

TEST(SimulatorIntegrationStep, AirframeShortPeriodTrackedAndFolded) {
    // A flight that develops dynamic pressure makes the Simulator track a finite
    // airframe short-period ω_af = √|C_mα·q̄·S·D/I_yy|; the dt-adequacy getter
    // folds it: τ_fastest = min(τ_servo, 1/ω_af).
    SimConfig cfg;
    cfg.dt = 0.001;     // adequate vs the servo (0.0125) → isolates the fold-in
    cfg.duration = 1.0;
    auto sim = build_default_sim(cfg);
    // Vertical-launch quat (pitch 90°), inlined — the named helper is defined
    // later in this TU. Initial upward velocity ≈ Mach 1.5 so q̄ develops at once.
    const Vector4 up_quat(std::cos(M_PI / 4.0), 0.0, std::sin(M_PI / 4.0), 0.0);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -500.0), up_quat,
                   Vector3::Zero());
    EXPECT_EQ(sim.airframe_short_period_peak_omega_rad_s(), 0.0);  // pre-run: none
    sim.run(nullptr);
    const Scalar omega = sim.airframe_short_period_peak_omega_rad_s();
    EXPECT_GT(omega, 0.0);                 // the airframe mode was tracked at max-Q
    EXPECT_TRUE(std::isfinite(omega));
    const Scalar expected_tau_fastest = std::min(Scalar{0.025}, Scalar{1} / omega);
    EXPECT_NEAR(sim.integration_step_tau_fastest_s(), expected_tau_fastest, 1e-9);
}

TEST(SimulatorIntegrationStep, IdealActuatorStillFoldsInObservedAirframeMode) {
    SimConfig cfg;
    cfg.dt = 0.001;
    cfg.duration = 1.0;

    auto mass = make_mass_properties();
    ActuatorConfig actuator_cfg;
    actuator_cfg.tau_servo = 0.025;
    actuator_cfg.delta_max = 15.0 * 0.017453292519943295;
    actuator_cfg.delta_min = -actuator_cfg.delta_max;
    actuator_cfg.rate_max = 300.0 * 0.017453292519943295;
    actuator_cfg.n_actuators = 4;
    actuator_cfg.ideal_dynamics = true;
    Simulator sim(
        cfg, make_dynamics(mass.get()), make_atmosphere(), make_propulsion(),
        make_aero(), std::make_shared<ActuatorModel>(actuator_cfg),
        make_phase_mgr(), mass);

    // No fabricated near-zero servo time constant is used for ideal dynamics.
    EXPECT_EQ(sim.integration_step_tau_fastest_s(), 0.0);
    const Vector4 up_quat(
        std::cos(M_PI / 4.0), 0.0, std::sin(M_PI / 4.0), 0.0);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -500.0), up_quat,
                   Vector3::Zero());
    sim.run(nullptr);

    const Scalar omega = sim.airframe_short_period_peak_omega_rad_s();
    ASSERT_GT(omega, 0.0);
    EXPECT_NEAR(sim.integration_step_tau_fastest_s(), Scalar{1} / omega, 1e-9);
}

// ===========================================================================
// J-R7.59 — Launch-site altitude → atmosphere MSL offset (Page 2.2 Finding #2)
// ===========================================================================
TEST(Simulator, RejectsOutOfEnvelopeLaunchAltitude) {
    // Rule #32 — launch-site altitude is bounded [-500, 10000] m, mirroring the
    // wire-side LaunchSiteSpec.alt_m Pydantic field. A native caller that
    // bypasses the server validator must still be rejected at construction
    // (JIHAD_ASSERT → std::invalid_argument).
    SimConfig cfg;
    cfg.launch_altitude_m = 99999.0;  // > 10 000 m ceiling
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    EXPECT_THROW(Simulator(cfg, dyn, atm, prop, aero, act, phase),
                 std::invalid_argument);
}

TEST(Simulator, LaunchAltitudeShiftsAtmosphereNotReportedAltitude) {
    const Vector4 identity_quat(1.0, 0.0, 0.0, 0.0);

    // Legacy default (sea-level launch): atmosphere queried at MSL 0.
    SimConfig cfg0;
    auto sim0 = build_default_sim(cfg0);
    sim0.initialize(Vector3::Zero(), Vector3::Zero(), identity_quat,
                    Vector3::Zero());
    const SimSnapshot snap0 = sim0.snapshot();

    // Same rocket launched from a 5 km plateau: atmosphere queried at MSL 5000.
    SimConfig cfg_hi;
    cfg_hi.launch_altitude_m = 5000.0;
    auto sim_hi = build_default_sim(cfg_hi);
    sim_hi.initialize(Vector3::Zero(), Vector3::Zero(), identity_quat,
                      Vector3::Zero());
    const SimSnapshot snap_hi = sim_hi.snapshot();

    // 1. The REPORTED altitude stays pad-relative (NED origin == pad), so
    //    ground-impact + apogee semantics are unchanged by the offset.
    EXPECT_DOUBLE_EQ(snap0.altitude, 0.0);
    EXPECT_DOUBLE_EQ(snap_hi.altitude, 0.0);

    // 2. The ATMOSPHERE the rocket flies through is the high-site air: the pad
    //    density drops from the sea-level table node (1.225) to the 5 km node
    //    (0.7364). This is the whole point — a high-altitude launch is modelled
    //    with the correct thinner air instead of the pre-fix sea-level density.
    EXPECT_NEAR(snap0.density, 1.225, 1e-6);
    EXPECT_NEAR(snap_hi.density, 0.7364, 1e-6);
    EXPECT_LT(snap_hi.density, snap0.density);
    // Temperature + speed of sound shift to the MSL value too.
    EXPECT_LT(snap_hi.temperature, snap0.temperature);
    EXPECT_LT(snap_hi.speed_of_sound, snap0.speed_of_sound);
}

TEST(Simulator, LaunchAltitudeZeroIsBitExactSeaLevel) {
    // Rule #20 — the default 0.0 offset (x + 0 == x) leaves the legacy path
    // bit-identical: the initial atmosphere is the sea-level table node.
    const Vector4 identity_quat(1.0, 0.0, 0.0, 0.0);
    SimConfig cfg;  // launch_altitude_m defaults to 0.0
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(), identity_quat,
                   Vector3::Zero());
    const SimSnapshot snap = sim.snapshot();
    EXPECT_NEAR(snap.density, 1.225, 1e-9);
    EXPECT_DOUBLE_EQ(snap.altitude, 0.0);
}

// Helper — quaternion for vertical launch: pitch the body +X axis upward in
// NED (so thrust along body +X drives the rocket toward -Z = up).  pitch=+90°
// uses the standard ZYX (yaw-pitch-roll) Hamilton convention shared with
// quaternion_utils.py.
Vector4 vertical_launch_quat() {
    constexpr Scalar half_pi_over_2 = M_PI / 4.0;  // pitch = 90° → half = 45°
    return Vector4(std::cos(half_pi_over_2), 0.0, std::sin(half_pi_over_2), 0.0);
}

// ===========================================================================
// Vertical launch — no fins, no wind.  Sanity-check trajectory.
// ===========================================================================
TEST(Simulator, VerticalLaunchReachesAltitude) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 30.0;
    cfg.history_min_dt = 0.05;
    cfg.stop_on_ground_impact = true;

    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());

    sim.run(nullptr);  // no control → zero fin commands

    const auto& hist = sim.history();
    ASSERT_GT(hist.size(), 50u);

    // Find peak altitude.
    Scalar max_alt = 0.0;
    Scalar peak_t = 0.0;
    for (const auto& s : hist) {
        if (s.altitude > max_alt) {
            max_alt = s.altitude;
            peak_t = s.t;
        }
    }
    // Synthetic 1.9 kN motor / 130 kg with very high CA (drag-heavy synthetic
    // table): rocket lifts off and reaches ~100–200 m before drag + gravity
    // dominate.  Real-world tuning happens via parity tests, not this fixture.
    EXPECT_GT(max_alt, 50.0);
    EXPECT_GT(peak_t, 3.0);   // peak after several seconds of climb
    EXPECT_LT(peak_t, 25.0);  // and before max time
}

TEST(Simulator, MassDropsDuringBurn) {
    auto sim = build_default_sim();
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());

    Scalar mass_at_zero = sim.snapshot().mass;
    for (int i = 0; i < 100; ++i) sim.step({0.0, 0.0, 0.0, 0.0});  // ~1s
    Scalar mass_at_one = sim.snapshot().mass;

    EXPECT_LT(mass_at_one, mass_at_zero);
    EXPECT_GT(mass_at_zero, 100.0);  // started ~130 kg
    EXPECT_GT(mass_at_one, 70.0);    // shouldn't drop below dry too fast
}

TEST(Simulator, PrescribedFuelMassIsIndependentOfIntegratorStep) {
    const auto build = [](Scalar dt) {
        StagePropertiesConfig stage;
        stage.mass_dry = 20.0;
        stage.mass_propellant = 0.008;
        stage.Ixx_full = 2.0;
        stage.Iyy_full = 20.0;
        stage.Izz_full = 20.0;
        stage.Ixx_empty = 1.5;
        stage.Iyy_empty = 12.0;
        stage.Izz_empty = 12.0;
        stage.xcg_full = 1.0;
        stage.xcg_empty = 0.8;
        stage.burn_time = 0.006;
        stage.has_motor = true;

        MassPropertiesConfig mass_cfg;
        mass_cfg.stages = {stage};
        auto mass =
            std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

        PropulsionConfig propulsion_cfg;
        propulsion_cfg.propellant_mass = stage.mass_propellant;
        auto propulsion = std::make_shared<PropulsionModel>(
            std::vector<Scalar>{
                0.0, 0.001, 0.002, 0.003, 0.004, 0.005, 0.006},
            std::vector<Scalar>{
                100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 0.0},
            std::vector<Scalar>{0.0, 2.0, 1.0, 3.0, 0.5, 1.5, 0.0},
            std::move(propulsion_cfg));

        RocketDynamicsConfig dynamics_cfg;
        dynamics_cfg.mass_dry = stage.mass_dry;
        dynamics_cfg.mass_propellant = stage.mass_propellant;
        dynamics_cfg.gravity_model = GravityModel::Constant;
        auto dynamics = std::make_shared<RocketDynamics>(
            dynamics_cfg, mass.get());

        SimConfig cfg;
        cfg.dt = dt;
        cfg.duration = 0.02;
        cfg.stop_on_ground_impact = false;
        cfg.log_history = true;

        auto sim = std::make_unique<Simulator>(
            cfg, dynamics, make_atmosphere(), propulsion, make_aero(),
            make_actuator(), make_phase_mgr(), mass);
        sim->initialize(
            Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
            vertical_launch_quat(), Vector3::Zero(),
            stage.mass_dry + stage.mass_propellant);
        return sim;
    };

    // The table spacing is 0.001 s. Exercise a smaller, equal, and five-times
    // larger integrator step at the same physical t=0.005 s boundary.
    for (const Scalar dt : {0.0005, 0.001, 0.005}) {
        auto sim = build(dt);
        const int steps_to_5ms =
            static_cast<int>(std::llround(0.005 / dt));
        for (int i = 0; i < steps_to_5ms; ++i) {
            ASSERT_TRUE(sim->step({0.0, 0.0, 0.0, 0.0}));
        }
        EXPECT_NEAR(sim->time(), 0.005, 1e-15);
        EXPECT_NEAR(sim->snapshot().mass, 20.00075, 1e-13);
        EXPECT_NEAR(sim->state()(14), 0.00725, 1e-15);
        EXPECT_NEAR(
            sim->snapshot().stage_propellant_remaining_kg, 0.00075, 1e-15);

        while (sim->time() < 0.01 - 1e-15) {
            ASSERT_TRUE(sim->step({0.0, 0.0, 0.0, 0.0}));
        }
        EXPECT_NEAR(sim->snapshot().mass, 20.0, 1e-13);
        EXPECT_NEAR(sim->state()(14), 0.008, 1e-15);
        EXPECT_DOUBLE_EQ(
            sim->snapshot().stage_propellant_remaining_kg, 0.0);
    }
}

TEST(Simulator, LivePropulsionRetainsDynamicFuelIntegration) {
    SimConfig cfg;
    cfg.dt = 0.005;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    auto live_source = std::make_shared<DiagnosticPropulsionSource>(
        ThrustResult{0.0, 0.0, 0.0, 2.0, 0.0, true});
    sim.set_propulsion_source(live_source);
    sim.initialize(
        Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
        vertical_launch_quat(), Vector3::Zero(), 130.0);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_NEAR(sim.snapshot().mass, 129.99, 1e-13);
    EXPECT_NEAR(sim.state()(14), 0.01, 1e-15);
}

TEST(Simulator, BurnoutEventSplitsEveryFreeFlightIntegrator) {
    constexpr Scalar kDryMassKg = 100.0;
    constexpr Scalar kPropellantMassKg = 0.001;
    constexpr Scalar kThrustN = 1000.0;
    constexpr Scalar kBurnoutTimeS = 0.025;
    constexpr Scalar kOuterStepS = 0.04;

    const auto run_one_step = [](IntegratorKind kind,
                                 std::uint32_t rk4_continuous_substeps,
                                 Scalar thrust_N, Scalar burnout_time_s,
                                 Scalar outer_step_s) {
        StagePropertiesConfig stage;
        stage.mass_dry = kDryMassKg;
        stage.mass_propellant = kPropellantMassKg;
        stage.Ixx_full = 2.0;
        stage.Iyy_full = 20.0;
        stage.Izz_full = 20.0;
        stage.Ixx_empty = 2.0;
        stage.Iyy_empty = 20.0;
        stage.Izz_empty = 20.0;
        stage.xcg_full = 1.0;
        stage.xcg_empty = 1.0;
        stage.burn_time = burnout_time_s;
        stage.has_motor = true;

        MassPropertiesConfig mass_cfg;
        mass_cfg.stages = {stage};
        auto mass =
            std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

        PropulsionConfig propulsion_cfg;
        propulsion_cfg.propellant_mass = kPropellantMassKg;
        auto propulsion = std::make_shared<PropulsionModel>(
            std::vector<Scalar>{0.0, burnout_time_s},
            std::vector<Scalar>{thrust_N, thrust_N},
            std::vector<Scalar>{0.0, 0.0},
            std::move(propulsion_cfg));

        RocketDynamicsConfig dynamics_cfg;
        dynamics_cfg.mass_dry = kDryMassKg;
        dynamics_cfg.mass_propellant = kPropellantMassKg;
        dynamics_cfg.gravity_model = GravityModel::Constant;
        auto dynamics = std::make_shared<RocketDynamics>(
            dynamics_cfg, mass.get());

        SimConfig cfg;
        cfg.dt = outer_step_s;
        cfg.duration = Scalar{2} * outer_step_s;
        cfg.stop_on_ground_impact = false;
        cfg.log_history = false;
        cfg.integrator_kind = kind;
        cfg.rk4_continuous_substeps = rk4_continuous_substeps;

        Simulator sim(cfg, dynamics, make_atmosphere(), propulsion,
                      make_zero_aero(), make_actuator(), make_phase_mgr(),
                      mass);
        sim.initialize(Vector3::Zero(), Vector3::Zero(),
                       vertical_launch_quat(), Vector3::Zero(),
                       kDryMassKg + kPropellantMassKg);
        EXPECT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
        return std::pair<SimSnapshot, Scalar>{sim.snapshot(), sim.time()};
    };

    struct IntegratorCase {
        IntegratorKind kind;
        std::uint32_t rk4_continuous_substeps;
    };
    const std::array<IntegratorCase, 4> integrators = {
        IntegratorCase{IntegratorKind::Rk4, 1},
        IntegratorCase{IntegratorKind::Rk4, 4},
        IntegratorCase{IntegratorKind::FixedEuler, 1},
        IntegratorCase{IntegratorKind::Rk45, 1},
    };
    const Scalar expected_delta_v_m_s =
        kThrustN * kBurnoutTimeS /
        (kDryMassKg + kPropellantMassKg);
    for (const IntegratorCase &integrator : integrators) {
        const auto powered = run_one_step(
            integrator.kind, integrator.rk4_continuous_substeps, kThrustN,
            kBurnoutTimeS, kOuterStepS);
        const auto coast = run_one_step(
            integrator.kind, integrator.rk4_continuous_substeps, Scalar{0},
            kBurnoutTimeS, kOuterStepS);
        const Scalar measured_delta_v_m_s =
            (powered.first.vel_ned - coast.first.vel_ned).norm();
        EXPECT_NEAR(measured_delta_v_m_s, expected_delta_v_m_s, 2e-8)
            << "integrator=" << to_string(integrator.kind)
            << ", rk4_continuous_substeps="
            << integrator.rk4_continuous_substeps;
        EXPECT_DOUBLE_EQ(powered.first.mass, kDryMassKg)
            << "integrator=" << to_string(integrator.kind);
        EXPECT_DOUBLE_EQ(powered.first.thrust, Scalar{0})
            << "post-burnout output must be a dry coast; integrator="
            << to_string(integrator.kind);
        EXPECT_DOUBLE_EQ(powered.second, kOuterStepS)
            << "integrator=" << to_string(integrator.kind);
    }
}

TEST(Simulator, BurnoutEventSplitsLauncherOwnedTick) {
    constexpr Scalar kDryMassKg = 100.0;
    constexpr Scalar kPropellantMassKg = 0.001;
    constexpr Scalar kThrustN = 1000.0;
    constexpr Scalar kBurnoutTimeS = 0.025;
    constexpr Scalar kOuterStepS = 0.04;

    SimConfig cfg;
    cfg.dt = kOuterStepS;
    cfg.duration = Scalar{2} * kOuterStepS;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = false;
    Simulator sim = build_constant_burnout_sim(
        cfg, kDryMassKg, kPropellantMassKg, kThrustN, kBurnoutTimeS);
    auto launcher = std::make_unique<OneTickLauncher>();
    OneTickLauncher* capture = launcher.get();
    sim.attach_launcher_model(std::move(launcher));
    sim.initialize(
        Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
        Vector3::Zero(), kDryMassKg + kPropellantMassKg);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_EQ(capture->step_count(), 2U);
    EXPECT_NEAR(
        capture->thrust_time_integral_N_s(),
        kThrustN * kBurnoutTimeS, 1e-12);
    EXPECT_DOUBLE_EQ(capture->last_state().thrust_N, Scalar{0});
    EXPECT_DOUBLE_EQ(sim.snapshot().thrust, Scalar{0});
    EXPECT_DOUBLE_EQ(sim.snapshot().mass, kDryMassKg);
    EXPECT_DOUBLE_EQ(sim.time(), kOuterStepS);
}

TEST(Simulator, BurnoutEventSplitsLegacyGillReleaseContinuation) {
    constexpr Scalar kDryMassKg = 100.0;
    constexpr Scalar kPropellantMassKg = 0.001;
    constexpr Scalar kThrustN = 1000.0;
    constexpr Scalar kOuterStepS = 0.04;
    constexpr Scalar kBurnoutTimeS = 0.06;

    SimConfig cfg;
    cfg.dt = kOuterStepS;
    cfg.duration = Scalar{4} * kOuterStepS;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = false;
    cfg.integrator_kind = IntegratorKind::Rk4;
    cfg.rk4_continuous_substeps = 1U;

    launchers::ReleaseIntegratorContinuation continuation;
    continuation.mode =
        launchers::ReleaseIntegratorContinuationMode::LegacyGillOutputPhase;
    continuation.memory.old_derivative_valid = true;

    Simulator sim = build_constant_burnout_sim(
        cfg, kDryMassKg, kPropellantMassKg, kThrustN, kBurnoutTimeS);
    sim.attach_launcher_model(
        std::make_unique<OneTickLauncher>(continuation));
    sim.initialize(
        Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
        Vector3::Zero(), kDryMassKg + kPropellantMassKg);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_TRUE(sim.launcher_released());
    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_DOUBLE_EQ(sim.time(), Scalar{2} * kOuterStepS);
    EXPECT_DOUBLE_EQ(sim.snapshot().mass, kDryMassKg);
    EXPECT_DOUBLE_EQ(sim.snapshot().thrust, Scalar{0});
    EXPECT_NO_THROW(sim.step({0.0, 0.0, 0.0, 0.0}));
}

TEST(Simulator, LegacyOutputBoundaryUsesRawFloatingClockAtBurnout) {
    constexpr Scalar kDryMassKg = 100.0;
    constexpr Scalar kPropellantMassKg = 1.0;
    constexpr Scalar kThrustN = 1000.0;
    constexpr Scalar kOuterStepS = 0.01;
    const Scalar authored_burnout_s =
        std::nextafter(Scalar{0.03}, Scalar{0.0});

    SimConfig cfg;
    cfg.dt = kOuterStepS;
    cfg.duration = 0.06;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = false;
    cfg.integrator_kind = IntegratorKind::Rk4;
    cfg.rk4_continuous_substeps = 1U;
    cfg.legacy_output_boundary_propulsion = true;

    launchers::ReleaseIntegratorContinuation continuation;
    continuation.mode =
        launchers::ReleaseIntegratorContinuationMode::LegacyGillOutputPhase;
    continuation.memory.old_derivative_valid = true;

    Simulator sim = build_constant_burnout_sim(
        cfg, kDryMassKg, kPropellantMassKg, kThrustN,
        authored_burnout_s);
    sim.attach_launcher_model(
        std::make_unique<OneTickLauncher>(continuation));
    sim.initialize(
        Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
        Vector3::Zero(), kDryMassKg + kPropellantMassKg);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    ASSERT_DOUBLE_EQ(sim.time(), 0.03);
    EXPECT_GT(sim.snapshot().mass, kDryMassKg);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_DOUBLE_EQ(sim.time(), 0.04);
    EXPECT_DOUBLE_EQ(sim.snapshot().mass, kDryMassKg);
    EXPECT_DOUBLE_EQ(sim.snapshot().thrust, Scalar{0});
}

TEST(Simulator, RoundedBurnoutEndpointSnapsWithoutOneTickDelay) {
    constexpr Scalar kDryMassKg = 20.0;
    constexpr Scalar kPropellantMassKg = 1.0;
    constexpr Scalar kOuterStepS = 0.04;
    constexpr Scalar kRoundedGapS = 4.08e-13;
    constexpr Scalar kAuthoredBurnoutS = kOuterStepS + kRoundedGapS;

    StagePropertiesConfig stage;
    stage.mass_dry = kDryMassKg;
    stage.mass_propellant = kPropellantMassKg;
    stage.Ixx_full = 2.0;
    stage.Iyy_full = 20.0;
    stage.Izz_full = 20.0;
    stage.Ixx_empty = 1.5;
    stage.Iyy_empty = 12.0;
    stage.Izz_empty = 12.0;
    stage.xcg_full = 1.0;
    stage.xcg_empty = 0.8;
    stage.burn_time = kAuthoredBurnoutS;
    stage.has_motor = true;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {stage};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));
    PropulsionConfig propulsion_cfg;
    propulsion_cfg.propellant_mass = kPropellantMassKg;
    auto propulsion = std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, kAuthoredBurnoutS},
        std::vector<Scalar>{1000.0, 1000.0},
        std::vector<Scalar>{0.0, 0.0},
        std::move(propulsion_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = kDryMassKg;
    dynamics_cfg.mass_propellant = kPropellantMassKg;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics = std::make_shared<RocketDynamics>(
        dynamics_cfg, mass.get());

    SimConfig cfg;
    cfg.dt = kOuterStepS;
    cfg.duration = 0.08;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = false;
    cfg.integrator_kind = IntegratorKind::Rk4;
    Simulator sim(cfg, dynamics, make_atmosphere(), propulsion,
                  make_zero_aero(), make_actuator(), make_phase_mgr(), mass);
    sim.initialize(Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
                   Vector3::Zero(), kDryMassKg + kPropellantMassKg);

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_DOUBLE_EQ(sim.time(), kAuthoredBurnoutS);
    EXPECT_DOUBLE_EQ(sim.snapshot().mass, kDryMassKg);
    EXPECT_DOUBLE_EQ(sim.snapshot().thrust, Scalar{0});
}

TEST(Simulator, PrescribedMassFlowReachesDryEndpointWithoutProjection) {
    StagePropertiesConfig stage;
    stage.mass_dry = 20.0;
    stage.mass_propellant = 5.0;
    stage.Ixx_full = 2.0;
    stage.Iyy_full = 20.0;
    stage.Izz_full = 20.0;
    stage.Ixx_empty = 1.5;
    stage.Iyy_empty = 12.0;
    stage.Izz_empty = 12.0;
    stage.xcg_full = 1.0;
    stage.xcg_empty = 0.8;
    stage.burn_time = 0.2;
    stage.has_motor = true;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {stage};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

    PropulsionConfig propulsion_cfg;
    propulsion_cfg.propellant_mass = stage.mass_propellant;
    auto propulsion = std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1, 0.2},
        std::vector<Scalar>{1000.0, 1000.0, 1000.0},
        // Exact table integral: 25 kg/s × 0.2 s = 5 kg.
        std::vector<Scalar>{25.0, 25.0, 25.0},
        std::move(propulsion_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = stage.mass_dry;
    dynamics_cfg.mass_propellant = stage.mass_propellant;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics = std::make_shared<RocketDynamics>(
        dynamics_cfg, mass.get());

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.25;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = true;

    Simulator sim(cfg, dynamics, make_atmosphere(), propulsion, make_aero(),
                  make_actuator(), make_phase_mgr(), mass);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                   vertical_launch_quat(), Vector3::Zero(),
                   stage.mass_dry + stage.mass_propellant);
    sim.run(nullptr);

    EXPECT_DOUBLE_EQ(sim.snapshot().mass, stage.mass_dry);
}

TEST(Simulator, Rk45SplitsNominalBurnoutBeforeDryMassProjection) {
    StagePropertiesConfig stage;
    stage.mass_dry = 20.0;
    stage.mass_propellant = 5.0;
    stage.Ixx_full = 2.0;
    stage.Iyy_full = 20.0;
    stage.Izz_full = 20.0;
    stage.Ixx_empty = 1.5;
    stage.Iyy_empty = 12.0;
    stage.Izz_empty = 12.0;
    stage.xcg_full = 1.0;
    stage.xcg_empty = 0.8;
    stage.burn_time = 0.2;
    stage.has_motor = true;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {stage};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

    PropulsionConfig propulsion_cfg;
    propulsion_cfg.propellant_mass = stage.mass_propellant;
    auto propulsion = std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1, 0.2},
        std::vector<Scalar>{1000.0, 1000.0, 1000.0},
        std::vector<Scalar>{25.0, 25.0, 25.0},
        std::move(propulsion_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = stage.mass_dry;
    dynamics_cfg.mass_propellant = stage.mass_propellant;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics = std::make_shared<RocketDynamics>(
        dynamics_cfg, mass.get());

    SimConfig cfg;
    cfg.dt = 0.03;
    cfg.duration = 0.24;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = true;
    cfg.integrator_kind = IntegratorKind::Rk45;

    Simulator sim(cfg, dynamics, make_atmosphere(), propulsion, make_aero(),
                  make_actuator(), make_phase_mgr(), mass);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                   vertical_launch_quat(), Vector3::Zero(),
                   stage.mass_dry + stage.mass_propellant);

    EXPECT_NO_THROW(sim.run(nullptr));
    EXPECT_DOUBLE_EQ(sim.snapshot().mass, stage.mass_dry);
    EXPECT_NEAR(sim.time(), cfg.duration, cfg.dt + 1e-9);
}

TEST(Simulator, FlightPhaseAdvances) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 30.0;
    cfg.stop_on_ground_impact = true;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());

    int initial_phase = sim.flight_phase();
    sim.run(nullptr);
    int final_phase = sim.flight_phase();

    // Phase manager must have at least progressed past initial state.
    EXPECT_GE(final_phase, initial_phase);
    // The synthetic motor + drag-heavy aero terminate the run on ground
    // impact before burnout sometimes; just confirm we left the pad.
    EXPECT_GE(final_phase, static_cast<int>(FlightPhase::Armed));
}

// ===========================================================================
// Closed-loop control — apply small fin commands, verify they propagate.
// ===========================================================================
TEST(Simulator, FinCommandAffectsAngularState) {
    // The synthetic aero fixture in this test file does NOT include fin
    // contribution to CN/CM (no fin tables are wired), so fins translate to
    // body-rate disturbances only via the actuator path.  We therefore check
    // that fin commands change the actuator state, which is the input to the
    // production aero model in real configurations.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    auto sim_no_fin = build_default_sim(cfg);
    auto sim_with_fin = build_default_sim(cfg);

    Vector3 vel_init(0.0, 0.0, -50.0);   // launching straight up (NED -Z)
    const Vector4 quat = vertical_launch_quat();

    sim_no_fin.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());
    sim_with_fin.initialize(Vector3::Zero(), vel_init, quat, Vector3::Zero());

    while (sim_no_fin.step({0.0, 0.0, 0.0, 0.0}) &&
           sim_with_fin.step({0.10, 0.10, -0.10, -0.10})) {  // pitch up
    }

    const auto& s_a = sim_no_fin.snapshot();
    const auto& s_b = sim_with_fin.snapshot();

    // Fins must be at different deflections.
    EXPECT_FALSE(s_a.fin_deflections.isApprox(s_b.fin_deflections, 1e-3));
    // And the commanded deflection must be non-zero in the controlled run.
    EXPECT_GT(s_b.fin_deflections.cwiseAbs().maxCoeff(), 0.05);
}

TEST(Simulator, RunRespectsDuration) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.5;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    // Allow up to one dt of FP slop — RK4 accumulates 0.01 × 250 ≈ 2.5 with
    // O(eps) drift; that's fine for orchestration purposes.
    EXPECT_NEAR(sim.time(), 2.5, cfg.dt + 1e-9);
}

TEST(Simulator, InterruptibleRunHonorsPreCancelledTokenWithoutAdvancing) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.5;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    RunCancellationToken cancellation;
    cancellation.request_cancel();

    EXPECT_FALSE(sim.run_interruptible(nullptr, cancellation));
    EXPECT_DOUBLE_EQ(sim.time(), 0.0);
    EXPECT_TRUE(cancellation.cancellation_requested());
}

TEST(Simulator, HistoryCapturesSnapshots) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.history_min_dt = 0.1;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    // 1s / 0.1s ≈ 10 entries (allow ±2).
    EXPECT_GE(sim.history().size(), 8u);
    EXPECT_LE(sim.history().size(), 12u);
}

// ===========================================================================
// Energy guard — falling rocket should not gain speed past terminal velocity
// in this synthetic setup (drag dominates).  Coarse sanity check.
// ===========================================================================
TEST(Simulator, RocketDoesNotEscapeAltitude) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 60.0;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    // After 60 s of drag, rocket should have either fallen back or been still
    // at meaningful (non-negative) altitude.  We just check it didn't escape.
    EXPECT_LT(sim.snapshot().altitude, 200000.0);
}

// ===========================================================================
// R3.8.8 — TPS ablation integration
// ---------------------------------------------------------------------------
// Locks the contract that an attached ``AblationModel`` (a) is invoked
// each step with the correct Sutton-Graves flux + stagnation T, (b)
// accumulates mass loss + recession + CG shift over time, and (c) feeds
// its CG shift back into the ``MassPropertiesModel`` only as a per-tick
// delta (not the full cumulative history every tick).
//
// @req SR-AER-ABL-003
// ===========================================================================

namespace {

// Carbon-carbon TPS spec mirroring the test_ablation_model fixtures.
std::shared_ptr<AblationModel> make_carbon_ablation() {
    AblationMaterial mat;
    mat.heat_of_ablation_J_kg = 2.0e7;
    mat.density_kg_m3 = 1750.0;
    mat.efficiency = 0.7;
    mat.mode = AblationMode::Sublimation;

    AblationGeometry geom;
    geom.x_nose_m = 1.5;             // matches make_mass_properties xcg_full
    geom.exposed_area_m2 = 0.01;
    geom.total_mass_initial_kg = 130.0;  // 80 dry + 50 prop

    return std::make_shared<AblationModel>(mat, geom);
}

Simulator build_sim_with_ablation(SimConfig sim_cfg = {}) {
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    auto abl = make_carbon_ablation();
    return Simulator(sim_cfg, dyn, atm, prop, aero, act, phase, mp, abl);
}

}  // namespace

TEST(SimulatorAblation, NullAblationKeepsLegacyTrajectoryBitExact) {
    // Two simulators with identical configs — one with ablation=nullptr
    // (legacy 8-arg path) and one omitting it entirely (default 7-arg).
    // The ablation hook must be a strict no-op when no model is given.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;

    auto sim_legacy = build_default_sim(cfg);     // 7-arg path
    sim_legacy.initialize(Vector3::Zero(), Vector3::Zero(),
                          vertical_launch_quat(), Vector3::Zero());
    sim_legacy.run(nullptr);

    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim_explicit(cfg, dyn, atm, prop, aero, act, phase, mp, nullptr);
    sim_explicit.initialize(Vector3::Zero(), Vector3::Zero(),
                            vertical_launch_quat(), Vector3::Zero());
    sim_explicit.run(nullptr);

    // The 7-arg ctor passes nullptr for mass_model too, so its CG never
    // shifts; the 9-arg path here also passes nullptr ablation. Final
    // altitude must be within a fp tolerance.
    EXPECT_NEAR(sim_legacy.snapshot().altitude,
                sim_explicit.snapshot().altitude, 1e-9);
}

TEST(SimulatorAblation, AblationStateIsAdvancedEveryTick) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;

    auto sim = build_sim_with_ablation(cfg);
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -2500.0),    // Mach ~7 vertical
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    const auto abl = sim.ablation_model();
    ASSERT_NE(abl, nullptr);
    // 1 s of carbon-carbon ablation at hypersonic Mach must produce
    // *some* mass loss and recession. The exact value depends on the
    // density profile + Sutton-Graves flux; we keep the bound loose.
    EXPECT_GT(abl->state().simulation_time_s, 0.99);
    EXPECT_GT(abl->state().mass_loss_kg, 0.0);
    EXPECT_GT(abl->state().recession_m, 0.0);
}

TEST(SimulatorAblation,
     PerStageOnlyConfigActivatesImmediatelyAndConsumesStageRadius) {
    // The rocket-level constructor handle is deliberately null. The per-stage
    // setter must activate stage 0 immediately (not wait for separation), and
    // its authored nose radius must drive Sutton-Graves. With identical flight
    // state, q_stag and therefore mass loss scale as 1/sqrt(R_n).
    const auto run_with_radius = [](Scalar nose_radius_m) {
        SimConfig cfg;
        cfg.dt = 0.01;
        cfg.duration = 0.5;

        auto mp = make_mass_properties();
        auto abl = make_carbon_ablation();
        Simulator sim(cfg, make_dynamics(mp.get()), make_atmosphere(),
                      make_propulsion(), make_aero(), make_actuator(),
                      make_phase_mgr(), mp, nullptr);
        sim.set_per_stage_ablation_models(
            {abl}, {nose_radius_m}, {0.005},
            {AblationMaterialKind::CarbonCarbon});
        sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -2500.0),
                       vertical_launch_quat(), Vector3::Zero());
        sim.run(nullptr);

        EXPECT_EQ(sim.ablation_model(), abl);
        EXPECT_EQ(sim.active_ablation_stage_idx(), 0);
        EXPECT_DOUBLE_EQ(sim.active_ablation_nose_radius_m(), nose_radius_m);
        EXPECT_DOUBLE_EQ(sim.active_ablation_tps_thickness_m(), 0.005);
        EXPECT_EQ(sim.active_ablation_material_kind(),
                  AblationMaterialKind::CarbonCarbon);
        return abl->state().mass_loss_kg;
    };

    const Scalar sharp_mass_loss = run_with_radius(0.02);
    const Scalar blunt_mass_loss = run_with_radius(0.20);
    EXPECT_GT(blunt_mass_loss, 0.0);
    EXPECT_GT(sharp_mass_loss, blunt_mass_loss * 2.5)
        << "A tenfold per-stage nose-radius change must materially alter "
           "Sutton-Graves heating (expected ratio near sqrt(10)).";
}

TEST(SimulatorAblation, RejectsMisalignedPerStageThermalMetadata) {
    SimConfig cfg;
    auto mp = make_mass_properties();
    Simulator sim(cfg, make_dynamics(mp.get()), make_atmosphere(),
                  make_propulsion(), make_aero(), make_actuator(),
                  make_phase_mgr(), mp, nullptr);
    EXPECT_THROW(
        sim.set_per_stage_ablation_models(
            {make_carbon_ablation()}, {0.02, 0.20}, {0.005},
            {AblationMaterialKind::CarbonCarbon}),
        std::invalid_argument);
}

TEST(SimulatorAblation, CgShiftIsAppliedAsDeltaNotCumulativePerTick) {
    // The bug-that-could-have-been: a naive implementation would call
    // mass_model_->shift_cg(state.cg_shift_x_m, ...) every tick, which
    // accumulates the integrated history N times. Over 100 ticks the
    // CG would migrate by 100× the physical value.
    //
    // The contract: after the run, the mass model's cg_shift must
    // equal the ablation model's cumulative cg_shift_x_m to within
    // a fp tolerance — exactly one application of the value.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;

    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    auto abl = make_carbon_ablation();
    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp, abl);
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -2500.0),   // Mach ~7
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    const Scalar abl_shift = abl->state().cg_shift_x_m;
    const Scalar mass_shift_x = mp->cg_shift().x();
    EXPECT_NEAR(abl_shift, mass_shift_x, 1e-12);
}

TEST(SimulatorAblation, NoMotionBelowSubsonicLeavesAblationIdle) {
    // At low airspeed the Sutton-Graves flux ≈ 0 → no ablation. The
    // model still advances simulation_time_s, but mass_loss must
    // remain zero (the inputs are well below the charring threshold).
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;

    auto sim = build_sim_with_ablation(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    // No initial velocity → barely moves under thrust ramp-up.
    sim.run(nullptr);

    const auto abl = sim.ablation_model();
    ASSERT_NE(abl, nullptr);
    // Sublimation-mode carbon: with the airspeed barely above zero (the
    // rocket spends most of the half-second under thrust ramp-up before
    // it really moves) Sutton-Graves returns ~ 0. We allow ≤ 1 microgram
    // of cumulative mass loss to absorb the inevitable single-precision
    // residuals (q ∝ V³ — even V = 1 m/s gives a non-zero flux).
    EXPECT_LT(abl->state().mass_loss_kg, 1e-6);
}

TEST(SimulatorAblation, RejectsNonPositiveNoseRadius) {
    SimConfig cfg;
    cfg.nose_radius_m = 0.0;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    EXPECT_THROW(Simulator(cfg, dyn, atm, prop, aero, act, phase, mp,
                            make_carbon_ablation()),
                 std::invalid_argument);

    cfg.nose_radius_m = -0.05;
    EXPECT_THROW(Simulator(cfg, dyn, atm, prop, aero, act, phase, mp,
                            make_carbon_ablation()),
                 std::invalid_argument);
}

// ---------------------------------------------------------------------------
// J-AUDIT-C8 / F-ABL-1 regression guard — per-stage ablation swap must
// unwind the jettisoned stage's cumulative CG offset from
// ``mass_model_->cg_shift_`` at swap time. Pre-fix the shift persisted
// forever, polluting the surviving stack's inertia moment for every
// subsequent tick.
// ---------------------------------------------------------------------------
TEST(SimulatorAblation, PerStageSwapUnwindsPreviousStageCgShift) {
    // Two-stage rocket. Stage 1 burns for 1.0 s so separation fires
    // early and the test stays cheap. Each stage carries its own
    // AblationModel; the invariant we assert is purely book-keeping:
    // after the swap, ``mass_model_->cg_shift_.x()`` MUST equal the
    // *currently-active* AblationModel's cumulative ``cg_shift_x_m``
    // (a strict cross-stage extension of SR-AER-ABL-003). Before the
    // fix the mass model still carried Stage-1's booster residue.
    StagePropertiesConfig s1;
    s1.mass_dry = 80.0;
    s1.mass_propellant = 50.0;
    s1.Ixx_full = 5.0;  s1.Iyy_full = 60.0;  s1.Izz_full = 60.0;
    s1.Ixx_empty = 3.5; s1.Iyy_empty = 35.0; s1.Izz_empty = 35.0;
    s1.xcg_full = 1.5;  s1.xcg_empty = 1.2;
    s1.burn_time = 1.0;
    s1.has_motor = true;
    s1.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig s2;
    s2.mass_dry = 30.0;
    s2.mass_propellant = 10.0;
    s2.Ixx_full = 2.0;  s2.Iyy_full = 20.0;  s2.Izz_full = 20.0;
    s2.Ixx_empty = 1.5; s2.Iyy_empty = 12.0; s2.Izz_empty = 12.0;
    s2.xcg_full = 0.8;  s2.xcg_empty = 0.6;
    s2.burn_time = 3.0;
    s2.has_motor = true;

    MassPropertiesConfig mp_cfg;
    mp_cfg.stages = {s1, s2};
    auto mp = std::make_shared<MassPropertiesModel>(std::move(mp_cfg));

    // Distinct per-stage ablation geometries so a silent swap-miss
    // would show up as a mismatched cg_shift_x_m too.
    AblationMaterial mat;
    mat.heat_of_ablation_J_kg = 2.0e7;
    mat.density_kg_m3 = 1750.0;
    mat.efficiency = 0.7;
    mat.mode = AblationMode::Sublimation;

    AblationGeometry geom1;
    geom1.x_nose_m = 1.5;
    geom1.exposed_area_m2 = 0.01;
    geom1.total_mass_initial_kg = 130.0;
    auto abl1 = std::make_shared<AblationModel>(mat, geom1);

    AblationGeometry geom2;
    geom2.x_nose_m = 0.8;
    geom2.exposed_area_m2 = 0.005;
    geom2.total_mass_initial_kg = 40.0;
    auto abl2 = std::make_shared<AblationModel>(mat, geom2);

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.5;  // 1.0 s Stage-1 boost + 0.5 s post-separation

    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp, abl1);
    sim.set_per_stage_ablation_models({abl1, abl2});
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -2500.0),   // Mach ~7 upward
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    ASSERT_EQ(mp->current_stage_idx(), 1)
        << "test setup precondition: Stage-1 burnout separation must "
           "fire within the sim duration";
    EXPECT_NE(abl1->state().cg_shift_x_m, 0.0)
        << "test setup precondition: Stage-1 ablation must produce a "
           "nonzero CG shift at hypersonic Mach (sign is physics-defined "
           "— nose ablation shifts CG rearward, i.e. negative in this "
           "coordinate).";

    // Post-fix invariant: mass_model_'s cg_shift equals ONLY the
    // currently-active ablation model's cumulative shift. Any residue
    // from the jettisoned Stage-1 has been unwound at swap time.
    const Scalar mass_shift_x = mp->cg_shift().x();
    const Scalar active_shift_x = abl2->state().cg_shift_x_m;
    EXPECT_NEAR(mass_shift_x, active_shift_x, 1e-12)
        << "F-ABL-1 regression: mass_model_->cg_shift_.x() = "
        << mass_shift_x << " diverges from the currently-active ablation "
        << "model's cumulative shift = " << active_shift_x
        << ". Stage-1 residue (" << abl1->state().cg_shift_x_m
        << ") leaked past the separation swap.";

    // Sign-agnostic sharper guard: pre-fix ``mass_shift_x`` would be
    // (abl1 + abl2), so ``|mass_shift_x - active_shift_x| ≈ |abl1|``.
    // Post-fix the residue is zero. The half-|abl1| threshold catches
    // a partial regression where the unwind fires but drops a factor.
    EXPECT_LT(std::abs(mass_shift_x - active_shift_x),
              std::abs(abl1->state().cg_shift_x_m) * 0.5)
        << "F-ABL-1 regression (partial): |mass - active| = "
        << std::abs(mass_shift_x - active_shift_x)
        << " exceeds half of |Stage-1 cumulative| = "
        << std::abs(abl1->state().cg_shift_x_m) * 0.5
        << ", suggesting the unwind step did not fully reverse the "
        << "booster's ablation-owned contribution.";
}

TEST(SimulatorStructural, PerStageGeometrySwapsAtSeparation) {
    StagePropertiesConfig booster;
    booster.mass_dry = 80.0;
    booster.mass_propellant = 50.0;
    booster.Ixx_full = 5.0;  booster.Iyy_full = 60.0;  booster.Izz_full = 60.0;
    booster.Ixx_empty = 3.5; booster.Iyy_empty = 35.0; booster.Izz_empty = 35.0;
    booster.xcg_full = 1.5;  booster.xcg_empty = 1.2;
    booster.burn_time = 1.0;
    booster.has_motor = true;
    booster.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig upper;
    upper.mass_dry = 30.0;
    upper.mass_propellant = 10.0;
    upper.Ixx_full = 2.0;  upper.Iyy_full = 20.0;  upper.Izz_full = 20.0;
    upper.Ixx_empty = 1.5; upper.Iyy_empty = 12.0; upper.Izz_empty = 12.0;
    upper.xcg_full = 0.8;  upper.xcg_empty = 0.6;
    upper.burn_time = 3.0;
    upper.has_motor = true;

    MassPropertiesConfig mp_cfg;
    mp_cfg.stages = {booster, upper};
    auto mp = std::make_shared<MassPropertiesModel>(std::move(mp_cfg));

    dynamics::StructuralSpec booster_spec;
    booster_spec.wall_thickness_m = 0.002;
    booster_spec.tube_outer_radius_m = 0.065;
    auto booster_model = std::make_shared<dynamics::StructuralModel>(
        std::move(booster_spec));
    dynamics::StructuralSpec upper_spec;
    upper_spec.wall_thickness_m = 0.004;
    upper_spec.tube_outer_radius_m = 0.040;
    auto upper_model = std::make_shared<dynamics::StructuralModel>(
        std::move(upper_spec));

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.5;
    cfg.history_min_dt = 0.0;
    Simulator sim(cfg, make_dynamics(mp.get()), make_atmosphere(),
                  make_propulsion(), make_aero(), make_actuator(),
                  make_phase_mgr(), mp);
    sim.set_per_stage_structural_models({booster_model, upper_model});
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                   vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    ASSERT_EQ(mp->current_stage_idx(), 1);
    const auto& snap = sim.snapshot();
    EXPECT_TRUE(snap.structural_enabled);
    EXPECT_EQ(snap.structural_stage_index, 1);
    EXPECT_DOUBLE_EQ(snap.structural_wall_thickness_m, 0.004);
    EXPECT_DOUBLE_EQ(snap.structural_outer_radius_m, 0.040);
    EXPECT_TRUE(snap.structural_estimate_advisory);
    EXPECT_FALSE(snap.structural_margin_available);

    bool saw_separation_row = false;
    bool saw_clean_upper_stage_row = false;
    for (const auto& row : sim.history()) {
        if (row.stage_separation_event) {
            saw_separation_row = true;
            EXPECT_FALSE(row.structural_enabled)
                << "separation row must not mix pre-handoff resultants with "
                   "post-handoff geometry";
        } else if (saw_separation_row && row.structural_enabled
                   && row.structural_stage_index == 1) {
            saw_clean_upper_stage_row = true;
        }
    }
    EXPECT_TRUE(saw_separation_row);
    EXPECT_TRUE(saw_clean_upper_stage_row);
}

TEST(SimulatorStructural, NullUpperStageDisablesBoosterModelAtSeparation) {
    StagePropertiesConfig booster;
    booster.mass_dry = 80.0;
    booster.mass_propellant = 50.0;
    booster.Ixx_full = 5.0;  booster.Iyy_full = 60.0;  booster.Izz_full = 60.0;
    booster.Ixx_empty = 3.5; booster.Iyy_empty = 35.0; booster.Izz_empty = 35.0;
    booster.xcg_full = 1.5;  booster.xcg_empty = 1.2;
    booster.burn_time = 1.0;
    booster.has_motor = true;
    booster.separation_trigger = SeparationTrigger::Burnout;
    StagePropertiesConfig upper = booster;
    upper.mass_dry = 30.0;
    upper.mass_propellant = 10.0;
    upper.burn_time = 3.0;
    upper.separation_trigger = SeparationTrigger::Burnout;

    MassPropertiesConfig mp_cfg;
    mp_cfg.stages = {booster, upper};
    auto mp = std::make_shared<MassPropertiesModel>(std::move(mp_cfg));
    dynamics::StructuralSpec spec;
    spec.wall_thickness_m = 0.002;
    spec.tube_outer_radius_m = 0.065;
    auto booster_model = std::make_shared<dynamics::StructuralModel>(
        std::move(spec));

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.5;
    Simulator sim(cfg, make_dynamics(mp.get()), make_atmosphere(),
                  make_propulsion(), make_aero(), make_actuator(),
                  make_phase_mgr(), mp);
    sim.set_per_stage_structural_models({booster_model, nullptr});
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                   vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    ASSERT_EQ(mp->current_stage_idx(), 1);
    EXPECT_FALSE(sim.has_structural_model());
    EXPECT_FALSE(sim.snapshot().structural_enabled);
    EXPECT_EQ(sim.snapshot().structural_stage_index, -1);
}

// ---------------------------------------------------------------------------
// Multi-stage configuration handoff: once a passive coast/warhead stage is
// active, no tail of the detached booster's merged propulsion curve may act
// on it.  The separation row must also survive history rate limiting.
// ---------------------------------------------------------------------------
TEST(SimulatorMultiStage, PassiveUpperStageRejectsBoosterTailAfterSeparation) {
    StagePropertiesConfig booster;
    booster.mass_dry = 20.0;
    booster.mass_propellant = 5.0;
    booster.Ixx_full = 2.0;
    booster.Iyy_full = 20.0;
    booster.Izz_full = 20.0;
    booster.Ixx_empty = 1.5;
    booster.Iyy_empty = 12.0;
    booster.Izz_empty = 12.0;
    booster.xcg_full = 1.0;
    booster.xcg_empty = 0.8;
    booster.burn_time = 0.2;
    booster.has_motor = true;
    booster.separation_trigger = SeparationTrigger::Burnout;

    StagePropertiesConfig warhead;
    warhead.mass_dry = 10.0;
    warhead.mass_propellant = 0.0;
    warhead.Ixx_full = 1.0;
    warhead.Iyy_full = 5.0;
    warhead.Izz_full = 5.0;
    warhead.Ixx_empty = 1.0;
    warhead.Iyy_empty = 5.0;
    warhead.Izz_empty = 5.0;
    warhead.xcg_full = 0.4;
    warhead.xcg_empty = 0.4;
    warhead.burn_time = 0.0;
    warhead.has_motor = false;

    MassPropertiesConfig mass_cfg;
    mass_cfg.stages = {booster, warhead};
    auto mass = std::make_shared<MassPropertiesModel>(std::move(mass_cfg));

    // Deliberately keep the shared curve producing thrust well past the
    // booster separation time.  This reproduces the catalog tail-off leak.
    PropulsionConfig propulsion_cfg;
    propulsion_cfg.propellant_mass = 5.0;
    auto propulsion = std::make_shared<PropulsionModel>(
        std::vector<Scalar>{0.0, 0.1, 1.0},
        std::vector<Scalar>{1000.0, 1000.0, 1000.0},
        std::nullopt, std::move(propulsion_cfg));

    RocketDynamicsConfig dynamics_cfg;
    dynamics_cfg.mass_dry = 30.0;
    dynamics_cfg.mass_propellant = 5.0;
    dynamics_cfg.gravity_model = GravityModel::Constant;
    auto dynamics = std::make_shared<RocketDynamics>(dynamics_cfg, mass.get());

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.6;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = true;
    cfg.history_min_dt = 0.5;  // event occurs between ordinary buckets

    Simulator sim(cfg, dynamics, make_atmosphere(), propulsion, make_aero(),
                  make_actuator(), make_phase_mgr(), mass);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                   vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    ASSERT_EQ(mass->current_stage_idx(), 1);
    const auto& final = sim.snapshot();
    EXPECT_EQ(final.current_stage, 1);
    EXPECT_DOUBLE_EQ(final.mass, warhead.mass_dry);
    EXPECT_DOUBLE_EQ(final.thrust, 0.0);
    EXPECT_DOUBLE_EQ(final.mass_flow, 0.0);
    EXPECT_FALSE(final.motor_on);

    const auto& history = sim.history();
    const auto event_it = std::find_if(
        history.begin(), history.end(),
        [](const SimSnapshot& sample) { return sample.stage_separation_event; });
    EXPECT_NE(event_it, history.end())
        << "separation event was dropped by history rate limiting";
}

// ===========================================================================
// R3.8.9 — Spin stabilization integration
// ---------------------------------------------------------------------------
// Locks the contract that an attached ``SpinStabilizationModel`` (a) is
// invoked each step with the correct (q_dyn, V_air, β, ω_spin) inputs,
// (b) injects Magnus body-frame side-force into the EOM, (c) integrates
// spin decay forward-Euler each tick, (d) surfaces Sg telemetry, and
// (e) keeps the legacy Fin-mode trajectory bit-exact when no spin model
// is attached.
//
// @req SR-AER-SPIN-005
// ===========================================================================

namespace {

// 5"/127mm artillery-shell-style spin spec (BRL-1216 anchor).
//
// Real values: C_lp ≈ -0.001 to -0.005 for slender shells; the larger
// magnitude (-0.05) is reserved for the deliberate-overdamping test
// (`SpinOmegaClampsAtZero`).
std::shared_ptr<SpinStabilizationModel> make_artillery_spin_spec() {
    SpinStabilizationSpec spec;
    spec.name                          = "127mm_test";
    spec.body_diameter_m               = 0.127;
    spec.reference_area_m2             = 0.0;          // auto-derive π D²/4
    spec.I_x_kg_m2                     = 0.05;
    spec.I_y_kg_m2                     = 0.50;
    spec.magnus_coeff_y_per_rad        = 0.30;
    spec.magnus_coeff_z_per_rad        = 0.30;
    spec.pitching_moment_coeff_alpha   = 2.5;
    // Realistic rolling damping for a 127 mm shell. With this value
    // and q ≈ 100 kPa the decay rate is ~ 1 % per second of dwell at
    // ω = 600 rad/s — what you actually see in fielded artillery.
    spec.rolling_damping_coeff         = -0.001;
    return std::make_shared<SpinStabilizationModel>(spec);
}

Simulator build_sim_with_spin(SimConfig sim_cfg = {}) {
    // Seed a sensible default ONLY when the caller didn't supply one.
    // Otherwise the helper would silently overwrite test scenarios that
    // exercise specific spin-rate values.
    if (sim_cfg.initial_spin_rate_rad_s == 0.0) {
        sim_cfg.initial_spin_rate_rad_s = 600.0;       // ≈ 95 Hz default
    }
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    auto spin = make_artillery_spin_spec();
    return Simulator(sim_cfg, dyn, atm, prop, aero, act, phase, mp,
                      /*ablation=*/nullptr,
                      StabilizationMode::Spin, spin);
}

}  // namespace

TEST(SimulatorSpin, FinModeWithoutSpinModelIsLegacyBitExact) {
    // Two simulators with identical configs — one is the legacy 7-arg
    // path, the other is the new 11-arg path with mode=Fin and
    // spin_model=nullptr. They must produce identical trajectories.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;

    auto sim_legacy = build_default_sim(cfg);
    sim_legacy.initialize(Vector3::Zero(), Vector3::Zero(),
                          vertical_launch_quat(), Vector3::Zero());
    sim_legacy.run(nullptr);

    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim_explicit(cfg, dyn, atm, prop, aero, act, phase, mp,
                            /*ablation=*/nullptr,
                            StabilizationMode::Fin, nullptr);
    sim_explicit.initialize(Vector3::Zero(), Vector3::Zero(),
                            vertical_launch_quat(), Vector3::Zero());
    sim_explicit.run(nullptr);

    EXPECT_NEAR(sim_legacy.snapshot().altitude,
                sim_explicit.snapshot().altitude, 1e-9);
    EXPECT_EQ(sim_explicit.stabilization_mode(), StabilizationMode::Fin);
    EXPECT_EQ(sim_explicit.spin_model(), nullptr);
    EXPECT_EQ(sim_explicit.spin_omega_rad_s(), 0.0);
}

TEST(SimulatorSpin, SpinModeRequiresSpinModel) {
    // mode == Spin without a model = misconfiguration. Fail fast at
    // construction so a Rule #1 violation cannot ship silently.
    SimConfig cfg;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();

    EXPECT_THROW(
        Simulator(cfg, dyn, atm, prop, aero, act, phase, mp,
                  /*ablation=*/nullptr, StabilizationMode::Spin, nullptr),
        std::invalid_argument);
}

TEST(SimulatorSpin, NegativeInitialSpinRateRejected) {
    SimConfig cfg;
    cfg.initial_spin_rate_rad_s = -1.0;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    EXPECT_THROW(
        Simulator(cfg, dyn, atm, prop, aero, act, phase, mp,
                  /*ablation=*/nullptr, StabilizationMode::Spin,
                  make_artillery_spin_spec()),
        std::invalid_argument);
}

TEST(SimulatorSpin, InitializeSeedsSpinOmegaFromConfig) {
    SimConfig cfg;
    cfg.initial_spin_rate_rad_s = 314.0;
    auto sim = build_sim_with_spin(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    EXPECT_DOUBLE_EQ(sim.spin_omega_rad_s(), 314.0);
}

TEST(SimulatorSpin, SpinDecayAndSgAreIntegratedEachTick) {
    // Spin decay scales with C_lp · q · S_ref · D / I_x. The synthetic
    // make_artillery_spin_spec uses C_lp = -0.05 (toward the high end
    // of real shells, which sit at -0.005 to -0.01) so we keep the
    // duration short to avoid overshoot through zero — a separate test
    // (`SpinOmegaClampsAtZero`) covers the deliberate-overdamping case.
    //
    // 0.5 s at vertical Mach 1.5 launch gives q ≈ 100 kPa, which yields
    // a few-percent reduction in spin rate over the window: enough to
    // assert measurable decay without saturating the integrator.
    SimConfig cfg;
    cfg.dt = 0.005;
    cfg.duration = 0.5;
    cfg.initial_spin_rate_rad_s = 600.0;

    auto sim = build_sim_with_spin(cfg);
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -500.0),     // ≈ Mach 1.5 vertical
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    EXPECT_LT(sim.spin_omega_rad_s(), 600.0)
        << "spin rate must decay under negative C_lp";
    EXPECT_GT(sim.spin_omega_rad_s(), 0.0)
        << "spin rate must not collapse to zero in 0.5 s of moderate q";
    // Murphy Sg should be a positive finite number (≥ 0); whether it
    // clears the 2.0 stable threshold depends on q × C_Mα × geometry —
    // the synthetic aero here is approximate, so we don't fix a band.
    EXPECT_GE(sim.spin_stability_factor_sg(), 0.0);
    EXPECT_TRUE(std::isfinite(sim.spin_stability_factor_sg()));
}

TEST(SimulatorSpin, MagnusForceShiftsTrajectoryFromFinBaseline) {
    // The Rule #1 invariant: Spin mode with non-zero spin must change
    // the integrated trajectory vs the Fin baseline. Magnus force on a
    // spinning body in cross-wind generates a body-Y/Z side force that
    // shows up as lateral position drift over the 3 s flight.
    SimConfig cfg;
    cfg.dt = 0.005;
    cfg.duration = 3.0;
    cfg.initial_spin_rate_rad_s = 800.0;
    cfg.wind_ned = Vector3(5.0, 0.0, 0.0);   // 5 m/s NED-N wind to seed β

    // Fin baseline (legacy path).
    auto sim_fin = build_default_sim(cfg);
    sim_fin.initialize(Vector3::Zero(),
                        Vector3(0.0, 0.0, -1500.0),
                        vertical_launch_quat(), Vector3::Zero());
    sim_fin.run(nullptr);

    // Spin variant.
    auto sim_spin = build_sim_with_spin(cfg);
    sim_spin.initialize(Vector3::Zero(),
                         Vector3(0.0, 0.0, -1500.0),
                         vertical_launch_quat(), Vector3::Zero());
    sim_spin.run(nullptr);

    // Compare final NED positions. The spin Magnus + decay path must
    // diverge from the fin baseline by more than fp noise — we floor at
    // 1 mm cumulative position delta over 3 s.
    const Vector3 pos_fin = sim_fin.snapshot().pos_ned;
    const Vector3 pos_spin = sim_spin.snapshot().pos_ned;
    const Scalar delta = (pos_spin - pos_fin).norm();
    EXPECT_GT(delta, 1e-3)
        << "Spin Magnus force never reached the integrator: |Δpos| = "
        << delta << " m";
}

TEST(SimulatorSpin, SpinOmegaClampsAtZero) {
    // Verify the forward-Euler spin integrator clamps at 0 rather than
    // flipping sign (which would physically mean reverse spin and corrupt
    // the Magnus side force). The sign-flip is a *numerical* artefact that
    // appears whenever the per-tick decay factor dt·|C_lp|·q·S·D/I_x > 1.
    //
    // We force it with PHYSICALLY-ADMISSIBLE coefficients (Rule #32): C_lp
    // sits at the envelope edge -1.0 (the strongest damping the
    // `assert_vehicle_aero_spin_rolling_damping_coefficient` guard permits),
    // and the violent overshoot comes from the *combination* of a tiny
    // I_x (1e-4) and extreme sea-level dynamic pressure (1500 m/s launch →
    // q ≈ 1.4 MPa), which alone drive dt·|C_lp|·q·S·D/I_x ≈ 2e5 ≫ 1.
    // (A pre-Rule-#32 version used C_lp = -10.0, 10× outside the [-1,0]
    // envelope — the guard now correctly rejects that unphysical shortcut.)
    SpinStabilizationSpec spec;
    spec.body_diameter_m         = 0.127;
    spec.reference_area_m2       = 0.0;
    spec.I_x_kg_m2               = 1e-4;     // very small → fast decay
    spec.I_y_kg_m2               = 0.50;
    spec.magnus_coeff_y_per_rad  = 0.0;
    spec.magnus_coeff_z_per_rad  = 0.0;
    spec.pitching_moment_coeff_alpha = 2.5;
    spec.rolling_damping_coeff   = -1.0;     // envelope-max damping (Rule #32)
    auto spin = std::make_shared<SpinStabilizationModel>(spec);

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.initial_spin_rate_rad_s = 50.0;

    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp,
                   /*ablation=*/nullptr, StabilizationMode::Spin, spin);
    sim.initialize(Vector3::Zero(),
                    Vector3(0.0, 0.0, -1500.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    EXPECT_GE(sim.spin_omega_rad_s(), 0.0)
        << "spin rate must be clamped at 0, not flip negative";
}

TEST(SimulatorSpin, ToStringMapsAllFourModes) {
    EXPECT_STREQ(jihad::sim::to_string(StabilizationMode::Fin),  "fin");
    EXPECT_STREQ(jihad::sim::to_string(StabilizationMode::Spin), "spin");
    EXPECT_STREQ(jihad::sim::to_string(StabilizationMode::Tvc),  "tvc");
    EXPECT_STREQ(jihad::sim::to_string(StabilizationMode::Rcs),  "rcs");
}

// ===========================================================================
// R3.x — Variable wind profile + G-load envelope integration
// ---------------------------------------------------------------------------
// Locks the contract that (a) an atmosphere with ``wind_table_enabled``
// is consumed by the simulator and produces a non-zero v_air shift, and
// (b) ``cfg.g_load_max`` strictly records a violation when the body-frame
// specific force exceeds the ceiling without stopping the run, while
// ``g_load_max <= 0`` keeps
// the legacy bit-exact path.
//
// @req SR-AER-WIND-001 SR-CONS-GLOAD-001
// ===========================================================================

namespace {

// Build an atmosphere with a 3-node wind profile: 0 m/s at SL, 30 m/s
// NED-N at 5 km, 60 m/s NED-N at 20 km. Wraps the canonical fixture.
std::shared_ptr<AtmosphereModel> make_atmosphere_with_wind() {
    AtmosphereTable t;
    t.altitude_m         = {0.0, 1000.0, 5000.0, 10000.0, 20000.0,
                            50000.0, 100000.0};
    t.pressure_Pa        = {101325.0, 89876.0, 54048.0, 26500.0, 5529.3,
                            79.78, 0.032};
    t.temperature_K      = {288.15, 281.65, 255.65, 223.15, 216.65,
                            270.65, 195.08};
    t.density_kg_m3      = {1.225, 1.1117, 0.7364, 0.4135, 0.0889,
                            0.001027, 5.6e-7};
    t.speed_of_sound_m_s = {340.29, 336.43, 320.55, 299.53, 295.07,
                            329.80, 280.0};
    // Wind: 0 m/s at SL, ramp to 30 m/s NED-N at 5 km, 60 m/s at 20 km.
    t.wind_north_m_s     = {0.0, 5.0, 30.0, 45.0, 60.0, 0.0, 0.0};
    t.wind_east_m_s      = {0.0, 0.0,  0.0,  0.0,  0.0, 0.0, 0.0};
    t.wind_down_m_s      = {0.0, 0.0,  0.0,  0.0,  0.0, 0.0, 0.0};
    t.has_wind = true;
    AtmosphereConfig c;
    c.latitude_rad = 24.5 * 0.017453292519943295;
    c.wind_table_enabled = true;
    return std::make_shared<AtmosphereModel>(std::move(t), c);
}

Simulator build_default_sim_with_wind(SimConfig sim_cfg = {}) {
    auto atm = make_atmosphere_with_wind();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    return Simulator(sim_cfg, dyn, atm, prop, aero, act, phase, mp);
}

}  // namespace

TEST(SimulatorWind, ProfileSeenFlagDefaultsFalse) {
    // Without a wind table, ``wind_profile_seen()`` must remain false
    // even after running for a full second. Default-built sim uses the
    // canonical no-wind atmosphere.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_FALSE(sim.wind_profile_seen())
        << "no wind in atmosphere should keep the flag false";
    EXPECT_DOUBLE_EQ(sim.last_wind_ned_total_n(), 0.0);
    EXPECT_DOUBLE_EQ(sim.last_wind_ned_total_e(), 0.0);
    EXPECT_DOUBLE_EQ(sim.last_wind_ned_total_d(), 0.0);
}

TEST(SimulatorWind, ProfileSeenFlagFlipsTrueWhenTableActive) {
    // Atmosphere with a wind table → flag should become true within
    // the first few ticks (the rocket is at altitude > 0 so the
    // interpolated wind is non-zero).
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim_with_wind(cfg);
    sim.initialize(Vector3(0.0, 0.0, -100.0),  // 100 m altitude
                    Vector3(0.0, 0.0, -50.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.wind_profile_seen())
        << "wind table should activate the flag";
    // At ~100 m the interpolated north wind is ~0.5 m/s; we just check
    // the magnitude is non-zero.
    EXPECT_GT(std::abs(sim.last_wind_ned_total_n()), 0.0);
}

TEST(SimulatorWind, WindProfileShiftsTrajectory) {
    // Two simulators — one with wind table, one without. The wind
    // should bend the trajectory laterally over a 3 s flight.
    SimConfig cfg;
    cfg.dt = 0.005;
    cfg.duration = 3.0;
    cfg.stop_on_ground_impact = false;

    auto sim_no_wind = build_default_sim(cfg);
    sim_no_wind.initialize(Vector3::Zero(),
                            Vector3(0.0, 0.0, -200.0),
                            vertical_launch_quat(), Vector3::Zero());
    sim_no_wind.run(nullptr);

    auto sim_with_wind = build_default_sim_with_wind(cfg);
    sim_with_wind.initialize(Vector3::Zero(),
                              Vector3(0.0, 0.0, -200.0),
                              vertical_launch_quat(), Vector3::Zero());
    sim_with_wind.run(nullptr);

    const Vector3 pos_no = sim_no_wind.snapshot().pos_ned;
    const Vector3 pos_yes = sim_with_wind.snapshot().pos_ned;
    const Scalar dx = std::abs(pos_yes(0) - pos_no(0));
    EXPECT_GT(dx, 1e-3)
        << "wind profile must bend NED-N trajectory by > 1 mm: "
        << "Δx = " << dx << " m";
}

TEST(SimulatorGLoad, EnvelopeDisabledKeepsLegacyBitExact) {
    // ``g_load_max == 0`` must produce the same trajectory as a
    // simulator with no envelope check at all (full duration).
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.0;
    cfg.g_load_max = 0.0;  // disabled
    cfg.stop_on_ground_impact = false;

    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_FALSE(sim.g_load_envelope_violated());
    EXPECT_NEAR(sim.time(), 2.0, cfg.dt + 1e-9);
}

TEST(SimulatorGLoad, EnvelopeStrictlyGreaterThanRequired) {
    // A peak g-load of ~50 g (during max-q on this test rocket) must
    // NOT violate a 1000 g envelope. Run to completion.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.0;
    cfg.g_load_max = 1000.0;  // unreachable on this 80 kg rocket
    cfg.stop_on_ground_impact = false;

    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_FALSE(sim.g_load_envelope_violated())
        << "1000 g envelope should not be violated by an 80 kg rocket";
    EXPECT_NEAR(sim.time(), 2.0, cfg.dt + 1e-9);
    EXPECT_GT(sim.peak_g_load(), 0.0)
        << "peak g-load tracker should still record something";
}

TEST(SimulatorGLoad, EnvelopeViolationDoesNotStopRun) {
    // A 0.1 g envelope is unreachable for any rocket under thrust;
    // the violation must be recorded without stopping the run.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.g_load_max = 0.1;  // ~98 cm/s² — guaranteed-to-trip
    cfg.stop_on_ground_impact = false;

    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.g_load_envelope_violated())
        << "0.1 g envelope must record a violation";
    EXPECT_NEAR(sim.time(), 5.0, cfg.dt + 1e-9)
        << "an in-flight envelope violation must not stop the run";
    EXPECT_GT(sim.peak_g_load(), 0.1)
        << "violation triggers iff peak strictly > envelope";
}

TEST(SimulatorGLoad, AccumulatorsResetOnReinitialize) {
    // Calling ``initialize()`` after a prior run that violated g-load
    // must wipe the accumulators so the second run starts clean.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.0;
    cfg.g_load_max = 0.1;  // trip
    cfg.stop_on_ground_impact = false;

    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.g_load_envelope_violated());
    EXPECT_GT(sim.peak_g_load(), 0.1);

    // Re-init clears the run-level state.
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    EXPECT_FALSE(sim.g_load_envelope_violated());
    EXPECT_DOUBLE_EQ(sim.peak_g_load(), 0.0);
    EXPECT_DOUBLE_EQ(sim.peak_g_load_time(), 0.0);
}

// ===========================================================================
// R7.PAGE28-ENVELOPE — structural-envelope (max-Q) + geofence evaluation.
//
// Mirror of the g-load envelope tests above for the Stage 2.8 geofence +
// structural envelope. Each limit records a violation without commanding a
// flight phase or stopping the run; ``envelope_violation_reason()`` names it
// (1 max_q, 2 geofence_range, 3 geofence_altitude, 4 geofence_lateral).
// @req SR-CONS-ENVELOPE-001
// ===========================================================================
TEST(SimulatorEnvelope, AllLimitsDisabledKeepsLegacyBitExact) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.0;
    cfg.stop_on_ground_impact = false;  // all envelope fields default 0
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_FALSE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 0);
    EXPECT_NEAR(sim.time(), 2.0, cfg.dt + 1e-9);
}

TEST(SimulatorEnvelope, MaxQViolationDoesNotStopRun) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.max_q_pa = 10.0;  // ~unreachably low for a rocket under thrust
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3(150.0, 0.0, 0.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 1);
    EXPECT_GT(sim.peak_q_pa(), 10.0);
    EXPECT_NEAR(sim.time(), 5.0, cfg.dt + 1e-9);
}

TEST(SimulatorEnvelope, GeofenceAltitudeViolationDoesNotStopRun) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.geofence_max_altitude_m = 50.0;  // breached quickly by a climbing rocket
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -120.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 3);
    EXPECT_GT(sim.peak_geofence_altitude_m(), 50.0);
    EXPECT_NEAR(sim.time(), 5.0, cfg.dt + 1e-9);
}

TEST(SimulatorEnvelope, GeofenceRangeViolationDoesNotStopRun) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.geofence_max_range_m = 100.0;  // radial — initial North velocity trips it
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3(200.0, 0.0, 0.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 2);
    EXPECT_GT(sim.peak_geofence_range_m(), 100.0);
    EXPECT_NEAR(sim.time(), 5.0, cfg.dt + 1e-9);
}

TEST(SimulatorEnvelope, GeofenceLateralViolationDoesNotStopRun) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.geofence_lateral_bound_m = 10.0;
    cfg.geofence_reference_heading_rad = 0.0;  // North ⇒ cross-track is East axis
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    // Pure East initial velocity ⇒ cross-track (East) grows past the corridor.
    sim.initialize(Vector3::Zero(), Vector3(0.0, 200.0, 0.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 4);
    EXPECT_GT(sim.peak_geofence_lateral_m(), 10.0);
    EXPECT_NEAR(sim.time(), 5.0, cfg.dt + 1e-9);
}

TEST(SimulatorEnvelope, AccumulatorsResetOnReinitialize) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.geofence_max_altitude_m = 50.0;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -120.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_TRUE(sim.envelope_violated());

    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                    vertical_launch_quat(), Vector3::Zero());
    EXPECT_FALSE(sim.envelope_violated());
    EXPECT_EQ(sim.envelope_violation_reason(), 0);
    EXPECT_DOUBLE_EQ(sim.peak_q_pa(), 0.0);
    EXPECT_DOUBLE_EQ(sim.peak_geofence_range_m(), 0.0);
    EXPECT_DOUBLE_EQ(sim.peak_geofence_altitude_m(), 0.0);
    EXPECT_DOUBLE_EQ(sim.peak_geofence_lateral_m(), 0.0);
}

// ===========================================================================
// J-SIM-INTEGRATOR-FIXED-EULER (2026-06-03) — Forward Euler integrator
// ===========================================================================

// --- System default must equal explicit RK4 bit-exactly.
TEST(SimulatorIntegrator, DefaultRk4IsBitExactExplicitRk4) {
    SimConfig cfg_a;
    SimConfig cfg_b;
    cfg_b.integrator_kind = IntegratorKind::Rk4;
    cfg_a.dt = cfg_b.dt = 0.01;
    cfg_a.duration = cfg_b.duration = 2.0;
    cfg_a.stop_on_ground_impact = cfg_b.stop_on_ground_impact = false;
    auto sim_a = build_default_sim(cfg_a);
    auto sim_b = build_default_sim(cfg_b);
    sim_a.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                      vertical_launch_quat(), Vector3::Zero());
    sim_b.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                      vertical_launch_quat(), Vector3::Zero());
    sim_a.run(nullptr);
    sim_b.run(nullptr);
    EXPECT_DOUBLE_EQ(sim_a.time(), sim_b.time())
        << "default RK4 must equal explicit RK4 bit-exact (Rule #20)";
    EXPECT_TRUE(sim_a.state().isApprox(sim_b.state(), 0.0))
        << "default RK4 state must equal explicit RK4 bit-exact";
}

TEST(SimulatorIntegrator, Rk4ContinuousSubstepsAreBoundedAndRk4Only) {
    SimConfig zero;
    zero.rk4_continuous_substeps = 0U;
    EXPECT_THROW(build_default_sim(zero), std::invalid_argument);

    SimConfig excessive;
    excessive.rk4_continuous_substeps = 65U;
    EXPECT_THROW(build_default_sim(excessive), std::invalid_argument);

    SimConfig wrong_integrator;
    wrong_integrator.integrator_kind = IntegratorKind::FixedEuler;
    wrong_integrator.rk4_continuous_substeps = 2U;
    EXPECT_THROW(build_default_sim(wrong_integrator), std::invalid_argument);
}

TEST(SimulatorIntegrator,
     Rk4ContinuousSubstepsPreserveOuterClockAndDiscreteHistory) {
    struct Result {
        Scalar time;
        StateVector state;
        std::vector<SimSnapshot> history;
    };
    auto run = [](std::uint32_t substeps) {
        SimConfig cfg;
        cfg.dt = 0.01;
        cfg.duration = 2.0;
        cfg.history_min_dt = 0.01;
        cfg.stop_on_ground_impact = false;
        cfg.integrator_kind = IntegratorKind::Rk4;
        cfg.rk4_continuous_substeps = substeps;
        auto sim = build_default_sim(cfg);
        sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                       vertical_launch_quat(), Vector3::Zero());
        sim.run(nullptr);
        return Result{sim.time(), sim.state(), sim.history()};
    };

    const auto coarse = run(1U);
    const auto refined = run(4U);
    EXPECT_DOUBLE_EQ(coarse.time, refined.time);
    ASSERT_EQ(coarse.history.size(), refined.history.size());
    for (std::size_t index = 0; index < coarse.history.size(); ++index) {
        EXPECT_DOUBLE_EQ(
            coarse.history[index].t,
            refined.history[index].t);
        EXPECT_EQ(
            coarse.history[index].flight_phase,
            refined.history[index].flight_phase);
        EXPECT_EQ(
            coarse.history[index].current_stage,
            refined.history[index].current_stage);
    }
    EXPECT_FALSE(coarse.state.isApprox(refined.state, 0.0))
        << "the internal RK4 refinement seam must reach the continuous plant";
}

// --- FixedEuler runs to completion + produces FINITE state
TEST(SimulatorIntegrator, FixedEulerRunsToCompletion) {
    SimConfig cfg;
    cfg.dt = 0.005;  // smaller dt — Euler less accurate so needs finer step
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    cfg.integrator_kind = IntegratorKind::FixedEuler;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                    vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);
    EXPECT_NEAR(sim.time(), 1.0, cfg.dt + 1e-9);
    // State must be finite (Rule #12 — Forward Euler is unstable on stiff
    // aero but the rocket is climbing steadily so a small dt converges).
    const auto state = sim.state();
    for (int i = 0; i < state.size(); ++i) {
        EXPECT_TRUE(std::isfinite(state(i)))
            << "FixedEuler produced non-finite state(" << i << ")";
    }
}

// --- Euler and Rk4 disagree (proves the dispatch branch actually fires)
TEST(SimulatorIntegrator, FixedEulerDiffersFromRk4OnSameInputs) {
    // A 1-second free climb under gravity is a stiff-enough problem that
    // first-order Euler accumulates a measurable difference vs Rk4. Two
    // Simulators with IDENTICAL config except for integrator_kind run the
    // same trajectory; the position vectors at the end must differ by a
    // small but non-zero amount.
    auto run = [](IntegratorKind kind) {
        SimConfig cfg;
        cfg.dt = 0.01;
        cfg.duration = 1.0;
        cfg.stop_on_ground_impact = false;
        cfg.integrator_kind = kind;
        auto sim = build_default_sim(cfg);
        sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -100.0),
                        vertical_launch_quat(), Vector3::Zero());
        sim.run(nullptr);
        return sim.state();
    };
    const auto s_rk4_baseline = run(IntegratorKind::Rk4);
    const auto s_euler = run(IntegratorKind::FixedEuler);
    const auto s_rk4_reset = run(IntegratorKind::Rk4);

    EXPECT_TRUE(s_rk4_reset.isApprox(s_rk4_baseline, 0.0))
        << "RK4 reset must reproduce the RK4 baseline bit-exactly";
    EXPECT_FALSE(s_rk4_baseline.isApprox(s_euler, 0.0))
        << "changing only integrator_kind must change the simulated state";

    // At least one position component must differ at non-trivial level
    // (1 mm) — proves the two branches actually compute differently.
    // Vertical position is the NED down-axis state, measured in metres.
    constexpr int kNedDownPositionStateIndex = 2;
    const double vertical_position_difference_m = std::abs(
        s_rk4_baseline(kNedDownPositionStateIndex) -
        s_euler(kNedDownPositionStateIndex));
    EXPECT_GT(vertical_position_difference_m, 1e-3)
        << "Rk4 and FixedEuler produced bit-identical state — "
           "dispatch branch did not fire";

    // Sanity bound — they should not be wildly different either (small
    // dt + 1-second climb → Euler error on the order of cm-to-meter).
    EXPECT_LT(vertical_position_difference_m, 50.0);
}

// --- to_string round-trip + sanity
TEST(SimulatorIntegrator, ToStringNamesAreStable) {
    EXPECT_STREQ(to_string(IntegratorKind::Rk4),        "rk4");
    EXPECT_STREQ(to_string(IntegratorKind::FixedEuler), "fixed-euler");
    EXPECT_STREQ(to_string(IntegratorKind::Rk45),       "rk45");
}

TEST(SimulatorLauncherImu,
     ConstraintInclusiveSpecificForceExcludesUnexecutedMotorAcceleration) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.attach_launcher_model(
        std::make_unique<OneTickLauncher>());
    const Vector3 initial_velocity_ned_m_s(250.0, 0.0, 0.0);
    sim.initialize(Vector3::Zero(), initial_velocity_ned_m_s,
                   vertical_launch_quat(), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot snap = sim.snapshot();

    ASSERT_TRUE(snap.has_executed_specific_force_body);
    const Matrix3 body_to_ned =
        math::quaternion_to_rotation_matrix(snap.quat);
    const Vector3 measured_specific_force_ned_m_s2 =
        body_to_ned * snap.executed_specific_force_body_m_s2;
    EXPECT_NEAR(measured_specific_force_ned_m_s2.x(), 0.0, 1e-12);
    EXPECT_NEAR(measured_specific_force_ned_m_s2.y(), 0.0, 1e-12);
    EXPECT_NEAR(measured_specific_force_ned_m_s2.z(), -9.80665, 1e-6);
    EXPECT_GT(snap.forces_body.norm() / snap.mass, 1.0)
        << "fixture must contain a free-body load that the launcher did not "
           "execute; otherwise this regression cannot detect the old bug";
}

TEST(SimulatorLauncherImu,
     ExplicitFreeBodyPolicyPreservesCanonicalForceOverMassSample) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    auto sim = build_default_sim(cfg);
    sim.attach_launcher_model(std::make_unique<OneTickLauncher>(true));
    sim.initialize(Vector3::Zero(), Vector3(250.0, 0.0, 0.0),
                   vertical_launch_quat(), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot snap = sim.snapshot();

    ASSERT_TRUE(snap.has_executed_specific_force_body);
    ASSERT_GT(snap.mass, 0.0);
    const Vector3 expected_free_body_specific_force =
        snap.forces_body / snap.mass;
    EXPECT_TRUE(snap.executed_specific_force_body_m_s2.isApprox(
        expected_free_body_specific_force, 1e-15));
    EXPECT_GT(snap.executed_specific_force_body_m_s2.norm(), 1.0)
        << "non-default launcher policy must influence the runtime sample";
}

TEST(SimulatorLauncherAeroWire,
     EvaluatesOptionalSupportCaaBeforeLauncherBoundary) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;

    auto atmosphere = make_atmosphere();
    auto propulsion = make_propulsion();
    auto mass_properties = make_mass_properties();
    auto dynamics = make_dynamics(mass_properties.get());
    auto aerodynamics = make_aero(true);
    auto actuator = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim(
        cfg,
        dynamics,
        atmosphere,
        propulsion,
        aerodynamics,
        actuator,
        phase,
        mass_properties);

    auto launcher = std::make_unique<OneTickLauncher>();
    OneTickLauncher* capture = launcher.get();
    sim.attach_launcher_model(std::move(launcher));
    sim.initialize(
        Vector3::Zero(),
        Vector3(250.0, 0.0, 0.0),
        vertical_launch_quat(),
        Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const auto& boundary = capture->last_state();
    EXPECT_TRUE(boundary.has_support_axial_coefficient);
    EXPECT_DOUBLE_EQ(
        boundary.support_axial_coefficient,
        static_cast<double>(0.42F));
    EXPECT_GT(boundary.support_dynamic_pressure_pa, 0.0);
    EXPECT_GT(boundary.support_reynolds, 0.0);
    EXPECT_GT(boundary.support_aero_reference_area_m2, 0.0);
}

TEST(SimulatorLauncherAeroWire,
     ReferenceSupportArmOffsetRequiresInternalAuthorization) {
    auto capture_offset = [](bool reference_authorized) {
        SimConfig cfg;
        cfg.dt = 0.01;
        cfg.duration = 0.02;
        cfg.stop_on_ground_impact = false;
        cfg.reference_compatibility_authorized = reference_authorized;

        auto mass_properties = make_mass_properties();
        Simulator sim(
            cfg,
            make_dynamics(mass_properties.get()),
            make_atmosphere(),
            make_propulsion(),
            make_aero(false, Scalar{0.125}),
            make_actuator(),
            make_phase_mgr(),
            mass_properties);
        auto launcher = std::make_unique<OneTickLauncher>();
        OneTickLauncher* capture = launcher.get();
        sim.attach_launcher_model(std::move(launcher));
        sim.initialize(
            Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
            Vector3::Zero());

        EXPECT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
        return capture->last_state().recovered_support_arm_offset_m;
    };

    EXPECT_DOUBLE_EQ(capture_offset(false), 0.0)
        << "public CP scatter must remain aerodynamic-only";
    EXPECT_DOUBLE_EQ(capture_offset(true), 0.125)
        << "sealed reference authoring must recover the legacy xbc arm";
}

TEST(SimulatorLauncherAeroWire,
     InternalReferenceForwardsMissionFiringPlaneToLauncher) {
    constexpr Scalar kDegToRad =
        Scalar{3.14159265358979323846} / Scalar{180};
    constexpr Scalar kFiringAzimuthRad = Scalar{67.29016577} * kDegToRad;
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    cfg.reference_compatibility_authorized = true;
    auto sim = build_ecef_sim(
        cfg,
        Vector3(Scalar{15.333333} * kDegToRad,
                Scalar{44.183333} * kDegToRad, Scalar{2200}),
        GravityModel::FiringFrameJ2);
    sim.set_recovered_firing_frame_atmosphere_heading(
        kFiringAzimuthRad);
    auto launcher = std::make_unique<OneTickLauncher>();
    OneTickLauncher* capture = launcher.get();
    sim.attach_launcher_model(std::move(launcher));
    sim.initialize(
        Vector3::Zero(), Vector3::Zero(), vertical_launch_quat(),
        Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const auto& boundary = capture->last_state();
    ASSERT_TRUE(boundary.has_recovered_support_plane_normal);
    const Vector3 expected(
        std::sin(kFiringAzimuthRad), -std::cos(kFiringAzimuthRad),
        Scalar{0});
    EXPECT_TRUE(boundary.recovered_support_plane_normal_ned.isApprox(
        expected, Scalar{1e-15}));
}

TEST(SimulatorLauncherRelease,
     LegacyGillContinuationPreservesBothMemoryVectorsAcrossFreeFlight) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.04;
    cfg.stop_on_ground_impact = false;
    cfg.integrator_kind = IntegratorKind::Rk4;
    cfg.rk4_continuous_substeps = 1U;

    launchers::ReleaseIntegratorContinuation continuation;
    continuation.mode =
        launchers::ReleaseIntegratorContinuationMode::
            LegacyGillOutputPhase;
    continuation.memory.old_derivative_valid = true;
    continuation.memory.old_derivative[11] = -6.0;
    continuation.memory.auxiliary[11] = 0.25;

    auto sim = build_default_sim(cfg);
    sim.attach_launcher_model(
        std::make_unique<OneTickLauncher>(continuation));
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_TRUE(sim.launcher_released());
    EXPECT_NEAR(sim.state().segment<3>(10).norm(), 0.0, 1e-15)
        << "release tick is launcher-owned; the derivative tail becomes "
           "visible only on the next outer step";

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const Scalar omega_after_first_free_step = sim.state()(11);
    EXPECT_GT(std::abs(omega_after_first_free_step), 1e-4)
        << "the complete auxiliary/derivative state must affect the first "
           "free-flight Gill recurrence";

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_GT(
        std::abs(sim.state()(11) - omega_after_first_free_step), 1e-6)
        << "Gill continuation is persistent after release; it must not be "
           "consumed as a one-shot correction";
}

TEST(SimulatorLauncherRelease,
     LegacyGillContinuationRejectsNonEquivalentIntegrator) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.03;
    cfg.stop_on_ground_impact = false;
    cfg.integrator_kind = IntegratorKind::FixedEuler;

    launchers::ReleaseIntegratorContinuation continuation;
    continuation.mode =
        launchers::ReleaseIntegratorContinuationMode::
            LegacyGillOutputPhase;
    continuation.memory.old_derivative_valid = true;
    continuation.memory.old_derivative[11] = -1.0;

    auto sim = build_default_sim(cfg);
    sim.attach_launcher_model(
        std::make_unique<OneTickLauncher>(continuation));
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_THROW(sim.step({0.0, 0.0, 0.0, 0.0}), std::logic_error);
}

// ===========================================================================
// J-PROP.B — Live-engine propulsion ABI (turbofan via IPropulsionSource)
// ===========================================================================
TEST(Simulator, DefaultCurveSourceIsNotAirBreathing) {
    auto sim = build_default_sim();
    EXPECT_FALSE(sim.propulsion_is_air_breathing());  // static curve
    EXPECT_DOUBLE_EQ(sim.throttle(), 1.0);            // default full
}

TEST(Simulator, SetPropulsionSourceRejectsNull) {
    auto sim = build_default_sim();
    EXPECT_THROW(sim.set_propulsion_source(nullptr), std::invalid_argument);
}

TEST(Simulator, SetThrottleFiltersNaN) {
    auto sim = build_default_sim();
    sim.set_throttle(0.6);
    sim.set_throttle(std::numeric_limits<double>::quiet_NaN());
    EXPECT_DOUBLE_EQ(sim.throttle(), 0.6);  // held, not poisoned (Rule #12)
}

TEST(Simulator, LiveTurbofanThrustRespondsToThrottle) {
    auto sim = build_default_sim();
    auto fan = std::make_shared<AirBreathingDeckEngine>(
        turbofan_deck_spec(/*max_thrust_n=*/3000.0, /*fuel_mass_kg=*/200.0));
    sim.set_propulsion_source(fan);
    EXPECT_TRUE(sim.propulsion_is_air_breathing());

    // Level flight at 1 km with forward airspeed ⇒ dense air for the deck.
    sim.initialize(Vector3(0, 0, -1000.0), Vector3(250.0, 0, 0),
                   Vector4(1, 0, 0, 0), Vector3::Zero());

    sim.set_throttle(1.0);
    sim.step({0, 0, 0, 0});
    const Scalar thrust_full = sim.snapshot().thrust;

    sim.set_throttle(0.5);
    sim.step({0, 0, 0, 0});
    const Scalar thrust_half = sim.snapshot().thrust;

    EXPECT_GT(thrust_full, 0.0);
    EXPECT_TRUE(sim.snapshot().motor_on);
    // Half throttle ≈ half thrust (same altitude band within one step).
    EXPECT_NEAR(thrust_half, 0.5 * thrust_full, 0.05 * thrust_full);
}

TEST(Simulator, LiveTurbofanBurnsFuelEachTick) {
    auto sim = build_default_sim();
    auto fan = std::make_shared<AirBreathingDeckEngine>(
        turbofan_deck_spec(3000.0, /*fuel_mass_kg=*/5.0));
    sim.set_propulsion_source(fan);
    sim.initialize(Vector3(0, 0, -1000.0), Vector3(250.0, 0, 0),
                   Vector4(1, 0, 0, 0), Vector3::Zero());
    sim.set_throttle(1.0);
    const Scalar fuel0 = fan->fuel_remaining_kg();
    for (int i = 0; i < 50; ++i) sim.step({0, 0, 0, 0});
    EXPECT_LT(fan->fuel_remaining_kg(), fuel0);  // advance() ran once per tick
    EXPECT_GE(fan->fuel_remaining_kg(), 0.0);    // floored, never negative
}

// ===========================================================================
// J-SIM-IMPACT-INTERP (2026-07-02) — Post-impact drift regression test
//
// Bug: the integrator advances a full dt past ground on the impact tick,
//      so without back-projection the last recorded history sample is
//      below ground (a few metres of altitude < 0). The frontend animates
//      that sample and the operator sees the rocket mesh sink / drift
//      past the impact point for one frame.
//
// Fix: linearly back-project pos_ned + t to the ground-crossing instant
//      using the post-step velocity. The final history sample is exactly
//      on the deck (altitude == ground_altitude_m).
//
// This test drops an empty rocket from a low altitude with a strong
// downward velocity so the run terminates on ground impact quickly. The
// assertions verify (a) the loop stopped, (b) the last history sample is
// exactly at ground, (c) the public clock names that same terminal instant,
// and (d) the rocket's horizontal position did not advance past impact.
// ===========================================================================
TEST(SimulatorImpact, FinalHistorySampleIsExactlyOnGround) {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_m = 0.0;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;  // log every tick → impact tick always recorded
    auto sim = build_default_sim(cfg);

    // Drop from 50 m with a 100 m/s downward velocity (NED z-down ⇒ vel_z = +100).
    // Horizontal velocity 30 m/s north so the post-impact horizontal drift
    // would be observable if the bug were present.
    sim.initialize(Vector3(0.0, 0.0, -50.0),
                   Vector3(30.0, 0.0, 100.0),
                   vertical_launch_quat(), Vector3::Zero());
    sim.run(nullptr);

    const auto& hist = sim.history();
    ASSERT_FALSE(hist.empty());
    const auto& last = hist.back();
    // (a) The loop terminated on impact (otherwise duration would have
    //     driven the altitude far below 0 by the time run() returned).
    EXPECT_LT(sim.time(), cfg.duration);

    // (b) The final sample is EXACTLY on the ground plane.
    EXPECT_NEAR(last.altitude, cfg.ground_altitude_m, 1e-9)
        << "final history sample drifted below ground — post-impact "
           "drift regression";
    EXPECT_NEAR(last.pos_ned(2), -cfg.ground_altitude_m, 1e-9);

    // (c) The public clock and the terminal sample must identify one instant.
    // The flat impact path already rewinds t_ to the interpolated crossing;
    // this expectation locks that existing contract rather than comparing to
    // an internal full-step time that is intentionally no longer observable.
    EXPECT_NEAR(last.t, sim.time(), 1e-12);
    EXPECT_NEAR((sim.state().segment<3>(0) - last.pos_ned).norm(),
                0.0, 1e-9);

    // (d) The terminal sample carries explicit sub-step provenance; its state
    //     is the Hermite crossing, not a post-impact endpoint relabelled with an
    //     earlier time.
    EXPECT_TRUE(last.terminal_interpolated);
    EXPECT_GT(last.terminal_interpolation_fraction, 0.0);
    EXPECT_LT(last.terminal_interpolation_fraction, 1.0);
}

// ===========================================================================
// Round-Earth impact regression. At ~286 km range the launch tangent plane and
// a constant-HAE WGS-84 surface differ by kilometres. ECEF mode must therefore
// terminate on geodetic ground clearance, not when pad-relative `altitude`
// happens to return to zero.
// ===========================================================================
TEST(SimulatorEcefTerminalShell, RajV4StopsOnFirstFullTickBelowTargetShell) {
    constexpr Scalar kDegToRad =
        static_cast<Scalar>(0.017453292519943295);
    constexpr Scalar kLaunchHaeM = 2290.0;
    constexpr Scalar kTargetShellHaeM = kLaunchHaeM + 50.0;
    const Vector3 launch_lla(15.3694 * kDegToRad,
                             44.1910 * kDegToRad,
                             kLaunchHaeM);

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 2.0;
    cfg.stop_on_ground_impact = false;
    cfg.stop_on_descending_altitude_shell = true;
    cfg.descending_altitude_shell_hae_m = kTargetShellHaeM;
    cfg.descending_altitude_shell_min_time_s = 0.0;
    cfg.log_history = true;
    cfg.history_min_dt = 0.08;
    auto sim = build_ecef_sim(cfg, launch_lla);

    sim.initialize(Vector3(0.0, 0.0, -100.0),
                   Vector3(0.0, 0.0, 100.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    ASSERT_GT(sim.snapshot().geodetic_altitude_m, kTargetShellHaeM);
    sim.run(nullptr);

    ASSERT_FALSE(sim.history().empty());
    const SimSnapshot& terminal = sim.history().back();
    EXPECT_LT(sim.time(), cfg.duration);
    EXPECT_LT(terminal.geodetic_altitude_m, kTargetShellHaeM);
    EXPECT_FALSE(terminal.terminal_interpolated);
    EXPECT_NEAR(terminal.terminal_interpolation_fraction, 1.0, 1e-12);
    EXPECT_NEAR(terminal.t, sim.time(), 1e-12);
}

TEST(SimulatorEcefTerminalShell,
     FiringFrameProfileUsesRecoveredAltitudeForFullTickEvent) {
    constexpr Scalar kDegToRad =
        static_cast<Scalar>(0.017453292519943295);
    constexpr Scalar kFiringAzimuthRad =
        67.29016577 * kDegToRad;
    const Vector3 launch_lla(
        15.333333 * kDegToRad,
        44.183333 * kDegToRad,
        2200.0);

    // Recovered legacy full-tick endpoint in [downrange, up, right].
    constexpr Scalar kDownrangeM = 564261.203026915;
    constexpr Scalar kUpM = -27184.017870562;
    constexpr Scalar kRightM = -0.451525032;
    const Scalar c = std::cos(kFiringAzimuthRad);
    const Scalar s = std::sin(kFiringAzimuthRad);
    const Vector3 terminal_ned(
        c * kDownrangeM - s * kRightM,
        s * kDownrangeM + c * kRightM,
        -kUpM);

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.1;
    cfg.launch_altitude_m = 2200.0;
    cfg.stop_on_ground_impact = false;
    cfg.stop_on_descending_altitude_shell = true;
    cfg.descending_altitude_shell_hae_m = 40.0;
    cfg.descending_altitude_shell_min_time_s = 0.0;
    cfg.log_history = true;
    cfg.history_min_dt = 0.08;
    auto sim = build_ecef_sim(
        cfg, launch_lla, GravityModel::FiringFrameJ2);
    sim.set_recovered_firing_frame_atmosphere_heading(
        kFiringAzimuthRad);
    sim.initialize(
        terminal_ned, Vector3::Zero(),
        Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    // Canonical WGS-84 HAE is still above 40 m here.  The recovered
    // NED_function observable is below it, exactly as in SUBSYS.CPP.
    ASSERT_GT(sim.snapshot().geodetic_altitude_m, 40.4);

    sim.run(nullptr);

    ASSERT_FALSE(sim.history().empty());
    const SimSnapshot& terminal = sim.history().back();
    EXPECT_NEAR(sim.time(), 0.01, 1e-12);
    EXPECT_NEAR(terminal.t, sim.time(), 1e-12);
    EXPECT_GT(terminal.geodetic_altitude_m, 40.4);
    EXPECT_FALSE(terminal.terminal_interpolated);
}

TEST(SimulatorEcefGround, LongRangeImpactUsesHaeNotLaunchTangentPlane) {
    constexpr Scalar kDegToRad =
        static_cast<Scalar>(0.017453292519943295);
    const Vector3 launch_lla(15.3694 * kDegToRad,
                             44.1910 * kDegToRad,
                             2290.0);  // HAE (ellipsoidal)
    constexpr Scalar kTargetLatRad =
        16.824166418974475 * kDegToRad;
    constexpr Scalar kTargetLonRad =
        41.97831717640871 * kDegToRad;
    constexpr Scalar kTargetGroundHaeM = -259.0;
    constexpr Scalar kInitialClearanceM = 100.0;

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 5.0;
    // Atmosphere consumes MSL while EarthModel consumes HAE. The intentional
    // 40 m geoid separation proves Simulator does not conflate the datums.
    cfg.launch_altitude_m = 2250.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_m = 0.0;  // flat legacy plane: must be ignored in ECEF
    cfg.ground_altitude_hae_m = kTargetGroundHaeM;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    auto sim = build_ecef_sim(cfg, launch_lla);

    const Vector3 launch_ecef = math::lla_to_ecef(
        launch_lla(0), launch_lla(1), launch_lla(2));
    const Matrix3 launch_ecef_to_ned =
        math::rot_ecef_to_ned(launch_lla(0), launch_lla(1));
    const Vector3 start_ecef = math::lla_to_ecef(
        kTargetLatRad, kTargetLonRad,
        kTargetGroundHaeM + kInitialClearanceM);
    const Vector3 start_launch_ned =
        launch_ecef_to_ned * (start_ecef - launch_ecef);

    // Descend along the target site's own local Down axis, expressed in the
    // launch-fixed NED basis integrated by Simulator.
    const Matrix3 target_ecef_to_ned =
        math::rot_ecef_to_ned(kTargetLatRad, kTargetLonRad);
    const Vector3 descent_ecef_m_s =
        target_ecef_to_ned.transpose() * Vector3(0.0, 0.0, 500.0);
    const Vector3 descent_launch_ned_m_s =
        launch_ecef_to_ned * descent_ecef_m_s;
    sim.initialize(start_launch_ned, descent_launch_ned_m_s,
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    ASSERT_TRUE(sim.snapshot().has_geodetic_altitude);
    ASSERT_TRUE(sim.snapshot().has_altitude_msl);
    EXPECT_NEAR(sim.snapshot().ground_clearance_m,
                kInitialClearanceM, 1e-5);
    EXPECT_NEAR(sim.snapshot().altitude_msl_m,
                kTargetGroundHaeM + kInitialClearanceM - 40.0, 1e-5);

    sim.run(nullptr);

    ASSERT_FALSE(sim.history().empty());
    const SimSnapshot& terminal = sim.history().back();
    EXPECT_LT(sim.time(), cfg.duration);
    ASSERT_TRUE(terminal.has_geodetic_altitude);
    EXPECT_NEAR(terminal.geodetic_altitude_m,
                kTargetGroundHaeM, 1e-5);
    ASSERT_TRUE(terminal.has_altitude_msl);
    EXPECT_NEAR(terminal.altitude_msl_m,
                kTargetGroundHaeM - 40.0, 1e-5);
    EXPECT_NEAR(terminal.ground_clearance_m, 0.0, 1e-5);

    // The decisive regression assertion: at this range the target's WGS-84
    // surface is kilometres below the launch tangent plane. Honest impact
    // therefore leaves the legacy pad-relative scalar far from zero.
    EXPECT_GT(std::abs(terminal.altitude), 1000.0);
    EXPECT_GT(std::abs(terminal.altitude - cfg.ground_altitude_m), 1000.0);

    // Terminal interpolation must leave all public state views coherent.
    EXPECT_NEAR(terminal.t, sim.time(), 1e-12);
    EXPECT_NEAR((sim.state().segment<3>(0) - terminal.pos_ned).norm(),
                0.0, 1e-9);
    const auto terminal_lla = math::ecef_to_lla(terminal.pos_ecef);
    EXPECT_NEAR(terminal_lla.alt_m, kTargetGroundHaeM, 1e-5);
}

TEST(SimulatorEcefGround,
     FlightPhaseImpactUsesLocalSurfaceNotHighLaunchTangentPlane) {
    constexpr Scalar kLaunchHaeM = 1900.0;
    const Vector3 launch_lla(0.31, 0.72, kLaunchHaeM);

    FlightPhaseConfig phase_cfg;
    phase_cfg.start_in_free_flight = true;
    phase_cfg.terminal_altitude_m = 5000.0;
    phase_cfg.impact_prep_altitude_m = 100.0;
    auto phase = std::make_shared<FlightPhaseManager>(phase_cfg);
    ASSERT_EQ(phase->phase(), FlightPhase::CoastAscent);
    Vector6 terminal_entry_state = Vector6::Zero();
    terminal_entry_state(2) = -4000.0;
    terminal_entry_state(5) = 10.0;
    EXPECT_EQ(
        phase->update(0.0, terminal_entry_state, 0.0,
                      Vector3::Zero(), 0.7, 4000.0,
                      /*vertical_velocity=*/10.0),
        FlightPhase::Terminal);

    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.02;
    cfg.stop_on_ground_impact = false;
    cfg.ground_altitude_hae_m = 0.0;
    auto sim = build_ecef_sim(cfg, launch_lla, GravityModel::J2, phase);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, 1.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    ASSERT_NEAR(sim.snapshot().altitude, 0.0, 1e-12);
    ASSERT_NEAR(sim.snapshot().ground_clearance_m, kLaunchHaeM, 1e-5);

    EXPECT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_EQ(phase->phase(), FlightPhase::Terminal);
    EXPECT_EQ(sim.snapshot().flight_phase,
              static_cast<int>(FlightPhase::Terminal));
    EXPECT_GT(sim.snapshot().ground_clearance_m, 1000.0);
}

TEST(SimulatorEcefGround, FiveMillimetresAboveSurfaceArmsImpact) {
    constexpr Scalar kLatRad = 0.31;
    constexpr Scalar kLonRad = 0.72;
    constexpr Scalar kInitialClearanceM = 0.005;
    const Vector3 origin_lla(kLatRad, kLonRad, 0.0);
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_hae_m = 0.0;
    auto sim = build_ecef_sim(cfg, origin_lla);

    const Vector3 origin_ecef = math::lla_to_ecef(kLatRad, kLonRad, 0.0);
    const Matrix3 ecef_to_ned = math::rot_ecef_to_ned(kLatRad, kLonRad);
    const Vector3 start_ecef =
        math::lla_to_ecef(kLatRad, kLonRad, kInitialClearanceM);
    const Vector3 start_ned = ecef_to_ned * (start_ecef - origin_ecef);
    sim.initialize(start_ned, Vector3(0.0, 0.0, 1.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    ASSERT_NEAR(sim.snapshot().ground_clearance_m,
                kInitialClearanceM, 1e-6);

    EXPECT_FALSE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_LT(sim.time(), cfg.dt);
    EXPECT_NEAR(sim.snapshot().ground_clearance_m, 0.0, 1e-6);
    EXPECT_TRUE(sim.snapshot().terminal_interpolated);
}

TEST(SimulatorEcefGround, ExactSurfaceLaunchMustDepartBeforeImpact) {
    const Vector3 origin_lla(0.31, 0.72, 0.0);
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_hae_m = 0.0;
    auto sim = build_ecef_sim(cfg, origin_lla);
    sim.initialize(Vector3::Zero(), Vector3(0.0, 0.0, -10.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    EXPECT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_GT(sim.snapshot().ground_clearance_m, 0.01);
    EXPECT_FALSE(sim.terminal_finalized());
}

TEST(SimulatorEcefGround, BuriedLaunchBelowTerrainFailsLoudAtInit) {
    // RC1b — a geodetic ground-stop run initialized below its own surface must
    // fail loud (Rule #13), not silently climb out of the terrain. Founding
    // regression for the "rocket launches 5 m underground, silently" bug.
    constexpr Scalar kLatRad = 0.31;
    constexpr Scalar kLonRad = 0.72;
    constexpr Scalar kBuriedDepthM = 5.0;
    const Vector3 origin_lla(kLatRad, kLonRad, 0.0);
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_hae_m = 0.0;  // constant-shell surface at HAE 0
    auto sim = build_ecef_sim(cfg, origin_lla);

    const Vector3 origin_ecef = math::lla_to_ecef(kLatRad, kLonRad, 0.0);
    const Matrix3 ecef_to_ned = math::rot_ecef_to_ned(kLatRad, kLonRad);
    const Vector3 start_ecef =
        math::lla_to_ecef(kLatRad, kLonRad, -kBuriedDepthM);
    const Vector3 start_ned = ecef_to_ned * (start_ecef - origin_ecef);

    EXPECT_THROW(
        sim.initialize(start_ned, Vector3(0.0, 0.0, 1.0),
                       Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero()),
        std::invalid_argument);
}

TEST(SimulatorEcefGround, SubMetreBelowSurfaceToleratedAtInit) {
    // 0.5 m below surface is within kLaunchBelowGroundToleranceM (pad slop +
    // WGS-84 inverse-transform residual): initialization must NOT throw.
    constexpr Scalar kLatRad = 0.31;
    constexpr Scalar kLonRad = 0.72;
    constexpr Scalar kSlopDepthM = 0.5;
    const Vector3 origin_lla(kLatRad, kLonRad, 0.0);
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    cfg.ground_altitude_hae_m = 0.0;
    auto sim = build_ecef_sim(cfg, origin_lla);

    const Vector3 origin_ecef = math::lla_to_ecef(kLatRad, kLonRad, 0.0);
    const Matrix3 ecef_to_ned = math::rot_ecef_to_ned(kLatRad, kLonRad);
    const Vector3 start_ecef =
        math::lla_to_ecef(kLatRad, kLonRad, -kSlopDepthM);
    const Vector3 start_ned = ecef_to_ned * (start_ecef - origin_ecef);

    EXPECT_NO_THROW(
        sim.initialize(start_ned, Vector3(0.0, 0.0, 1.0),
                       Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero()));
}

TEST(SimulatorEcefGround,
     RouteAwareProviderControlsSlopedTerrainTerminalCrossing) {
    constexpr Scalar kLatitudeRad = 0.31;
    constexpr Scalar kLongitudeRad = 0.72;
    constexpr Scalar kRadiansToDegrees =
        Scalar{57.295779513082320876798154814105};
    constexpr Scalar kInitialHaeM = 8.0;
    constexpr Scalar kTerrainSlopeMPerDegree = 5000.0;
    const Scalar origin_longitude_deg =
        kLongitudeRad * kRadiansToDegrees;

    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = true;
    // If the provider were silently ignored, this shell would remain more
    // than 100 m below the one-step trajectory and step() would return true.
    cfg.ground_altitude_hae_m = -100.0;
    cfg.ground_altitude_hae_provider =
        [origin_longitude_deg](Scalar latitude_deg,
                               Scalar longitude_deg) {
            if (!std::isfinite(latitude_deg) ||
                !std::isfinite(longitude_deg)) {
                return std::numeric_limits<Scalar>::quiet_NaN();
            }
            return (longitude_deg - origin_longitude_deg) *
                   kTerrainSlopeMPerDegree;
        };
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;

    const Vector3 origin_lla(kLatitudeRad, kLongitudeRad, 0.0);
    auto sim = build_ecef_sim(cfg, origin_lla);
    const Vector3 origin_ecef =
        math::lla_to_ecef(kLatitudeRad, kLongitudeRad, 0.0);
    const Matrix3 ecef_to_ned =
        math::rot_ecef_to_ned(kLatitudeRad, kLongitudeRad);
    const Vector3 start_ecef =
        math::lla_to_ecef(kLatitudeRad, kLongitudeRad, kInitialHaeM);
    const Vector3 start_ned =
        ecef_to_ned * (start_ecef - origin_ecef);

    // Eastward travel climbs the synthetic terrain while local-Down velocity
    // descends the vehicle, forcing the terminal root solver to query terrain
    // at each Hermite point rather than reuse an endpoint HAE.
    sim.initialize(start_ned, Vector3(0.0, 300.0, 100.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    ASSERT_NEAR(sim.snapshot().ground_clearance_m, kInitialHaeM, 1e-5);

    EXPECT_FALSE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot& terminal = sim.snapshot();
    ASSERT_TRUE(terminal.terminal_interpolated);
    EXPECT_GT(terminal.terminal_interpolation_fraction, 0.0);
    EXPECT_LT(terminal.terminal_interpolation_fraction, 1.0);

    const auto terminal_lla = math::ecef_to_lla(terminal.pos_ecef);
    const Scalar expected_terrain_hae_m =
        (terminal_lla.lon_rad * kRadiansToDegrees -
         origin_longitude_deg) *
        kTerrainSlopeMPerDegree;
    EXPECT_GT(expected_terrain_hae_m, 0.25)
        << "test trajectory did not sample a meaningfully different terrain "
           "height";
    EXPECT_NEAR(terminal.geodetic_altitude_m,
                expected_terrain_hae_m, 1e-5);
    EXPECT_NEAR(terminal.ground_clearance_m, 0.0, 1e-5);
    EXPECT_GT(std::abs(terminal.geodetic_altitude_m -
                       cfg.ground_altitude_hae_m), 50.0);
}

TEST(SimulatorEcefGround, TerrainProviderRejectsNonFiniteHae) {
    const Vector3 origin_lla(0.31, 0.72, 0.0);
    SimConfig cfg;
    cfg.ground_altitude_hae_provider = [](Scalar, Scalar) {
        return std::numeric_limits<Scalar>::quiet_NaN();
    };
    auto sim = build_ecef_sim(cfg, origin_lla);
    EXPECT_THROW(
        sim.initialize(Vector3::Zero(), Vector3::Zero(),
                       Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero()),
        std::runtime_error);
}

TEST(SimulatorEcefGround, TerrainProviderRejectsOutOfEnvelopeHae) {
    const Vector3 origin_lla(0.31, 0.72, 0.0);
    SimConfig cfg;
    cfg.ground_altitude_hae_provider = [](Scalar, Scalar) {
        return Scalar{11000.001};
    };
    auto sim = build_ecef_sim(cfg, origin_lla);
    EXPECT_THROW(
        sim.initialize(Vector3::Zero(), Vector3::Zero(),
                       Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero()),
        std::runtime_error);
}

TEST(SimulatorEcefAtmosphere, LongRangeDensityUsesHaeMinusOriginGeoidOffset) {
    constexpr Scalar kDegToRad =
        static_cast<Scalar>(0.017453292519943295);
    const Vector3 launch_lla(15.3694 * kDegToRad,
                             44.1910 * kDegToRad,
                             2290.0);  // HAE
    constexpr Scalar kRemoteLatRad =
        16.824166418974475 * kDegToRad;
    constexpr Scalar kRemoteLonRad =
        41.97831717640871 * kDegToRad;
    constexpr Scalar kRemoteHaeM = 5000.0;
    constexpr Scalar kLaunchMslM = 2250.0;
    constexpr Scalar kOriginGeoidOffsetM = 40.0;

    SimConfig cfg;
    cfg.launch_altitude_m = kLaunchMslM;
    cfg.stop_on_ground_impact = false;
    auto sim = build_ecef_sim(cfg, launch_lla);
    EXPECT_NEAR(sim.origin_geoid_offset_m(), kOriginGeoidOffsetM, 1e-12);

    const Vector3 launch_ecef = math::lla_to_ecef(
        launch_lla(0), launch_lla(1), launch_lla(2));
    const Matrix3 launch_ecef_to_ned =
        math::rot_ecef_to_ned(launch_lla(0), launch_lla(1));
    const Vector3 remote_ecef =
        math::lla_to_ecef(kRemoteLatRad, kRemoteLonRad, kRemoteHaeM);
    const Vector3 remote_ned =
        launch_ecef_to_ned * (remote_ecef - launch_ecef);
    sim.initialize(remote_ned, Vector3::Zero(),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    const Scalar remote_msl_m = kRemoteHaeM - kOriginGeoidOffsetM;
    const auto expected = make_atmosphere()->get_properties(remote_msl_m);
    ASSERT_TRUE(sim.snapshot().has_altitude_msl);
    EXPECT_NEAR(sim.snapshot().altitude_msl_m, remote_msl_m, 1e-6);
    EXPECT_NEAR(sim.snapshot().density, expected.density, 1e-12);
    EXPECT_NEAR(sim.snapshot().temperature, expected.temperature, 1e-9);
    const Scalar legacy_tangent_msl_m =
        sim.snapshot().altitude + kLaunchMslM;
    EXPECT_GT(std::abs(legacy_tangent_msl_m - remote_msl_m), 5000.0);
    EXPECT_GT(math::geodesic_distance(
                  launch_lla(0), launch_lla(1),
                  kRemoteLatRad, kRemoteLonRad),
              280000.0);
}

TEST(SimulatorEcefAtmosphere,
     FiringFrameRecoveredAltitudeIsConvertedFromHaeToMsl) {
    constexpr Scalar kDegToRad =
        static_cast<Scalar>(0.017453292519943295);
    constexpr Scalar kLaunchAltitudeMslM = 2200.0;
    constexpr Scalar kLaunchAltitudeHaeM = 2240.0;
    constexpr Scalar kOriginGeoidOffsetM =
        kLaunchAltitudeHaeM - kLaunchAltitudeMslM;
    const Vector3 source_deck_origin(
        15.333333 * kDegToRad, 44.183333 * kDegToRad, kLaunchAltitudeHaeM);

    SimConfig cfg;
    cfg.launch_altitude_m = kLaunchAltitudeMslM;
    cfg.stop_on_ground_impact = false;

    auto firing = build_ecef_sim(
        cfg, source_deck_origin, GravityModel::FiringFrameJ2);
    EXPECT_NEAR(
        firing.origin_geoid_offset_m(), kOriginGeoidOffsetM, 1e-12);
    firing.initialize(Vector3::Zero(), Vector3::Zero(),
                      Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    // The recovered firing-frame height is ellipsoidal (HAE).  The
    // atmosphere contract is orthometric (MSL), so the launch-origin geoid
    // offset must be removed before querying the atmosphere.
    constexpr Scalar kRecoveredAltitudeM = 2199.998882613145;
    const auto firing_air = firing.air_data_flight_estimate();
    ASSERT_TRUE(firing_air.valid);
    EXPECT_NEAR(firing_air.altitude_msl_m, kRecoveredAltitudeM, 2e-9);

    auto wgs84 =
        build_ecef_sim(cfg, source_deck_origin, GravityModel::J2);
    wgs84.initialize(Vector3::Zero(), Vector3::Zero(),
                     Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    const auto wgs84_air = wgs84.air_data_flight_estimate();
    ASSERT_TRUE(wgs84_air.valid);
    EXPECT_NEAR(
        wgs84_air.altitude_msl_m, kLaunchAltitudeMslM, 2e-6);
    EXPECT_GT(
        std::abs(
            wgs84_air.altitude_msl_m - firing_air.altitude_msl_m),
        1e-4);
}

TEST(SimulatorTerminal, InterpolatesTelemetryAndLatchesState) {
    SimConfig cfg;
    cfg.dt = 0.1;
    cfg.duration = 1.0;
    cfg.stop_on_ground_impact = false;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    auto sim = build_default_sim(cfg);
    sim.initialize(Vector3(0.0, 0.0, -5000.0),
                   Vector3(800.0, 0.0, 0.0),
                   Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    const SimSnapshot start = sim.snapshot();
    ASSERT_TRUE(sim.step({0.0, 0.0, 0.0, 0.0}));
    const SimSnapshot end = sim.snapshot();
    constexpr Scalar kFraction = 0.25;
    const RelativeKinematicSample expected_kinematics =
        cubic_hermite_relative_state(
            start.pos_ned, start.vel_ned, end.pos_ned, end.vel_ned,
            end.t - start.t, kFraction);
    ASSERT_TRUE(expected_kinematics.valid);

    sim.finalize_last_step_at_fraction(kFraction);
    const SimSnapshot terminal = sim.snapshot();
    EXPECT_TRUE(terminal.terminal_interpolated);
    EXPECT_DOUBLE_EQ(terminal.terminal_interpolation_fraction, kFraction);
    EXPECT_NEAR((terminal.pos_ned - expected_kinematics.position).norm(),
                0.0, 1e-9);
    EXPECT_NEAR((terminal.vel_ned - expected_kinematics.velocity).norm(),
                0.0, 1e-9);
    EXPECT_NEAR(terminal.mach,
                start.mach + kFraction * (end.mach - start.mach), 1e-12);
    EXPECT_NEAR(terminal.dynamic_pressure,
                start.dynamic_pressure +
                    kFraction *
                        (end.dynamic_pressure - start.dynamic_pressure),
                1e-9);
    EXPECT_NEAR(terminal.thrust,
                start.thrust + kFraction * (end.thrust - start.thrust),
                1e-12);
    EXPECT_NEAR((terminal.forces_body -
                 (start.forces_body +
                  kFraction * (end.forces_body - start.forces_body)))
                    .norm(),
                0.0, 1e-9);
    EXPECT_EQ(terminal.flight_phase, start.flight_phase);  // discrete ZOH
    EXPECT_TRUE(sim.terminal_finalized());

    const Scalar terminal_time_s = sim.time();
    const Vector3 terminal_pos_m = terminal.pos_ned;
    EXPECT_FALSE(sim.step({0.0, 0.0, 0.0, 0.0}));
    EXPECT_DOUBLE_EQ(sim.time(), terminal_time_s);
    EXPECT_EQ(sim.snapshot().pos_ned, terminal_pos_m);
}

// ===========================================================================
// J-MC.15.THRUST-MOMENT-ARM — Thrust misalignment moment arm tests
// ===========================================================================

TEST(SimulatorThrustMisalignment, NozzleStationSetterClampsAndRejectsNaN) {
    auto sim = build_default_sim();

    // NaN → 0
    sim.set_nozzle_station_m(std::numeric_limits<double>::quiet_NaN());
    EXPECT_DOUBLE_EQ(sim.nozzle_station_m(), 0.0);

    // Negative → 0
    sim.set_nozzle_station_m(-5.0);
    EXPECT_DOUBLE_EQ(sim.nozzle_station_m(), 0.0);

    // Normal value
    sim.set_nozzle_station_m(1.5);
    EXPECT_DOUBLE_EQ(sim.nozzle_station_m(), 1.5);

    // Above envelope → clamped to 50
    sim.set_nozzle_station_m(100.0);
    EXPECT_DOUBLE_EQ(sim.nozzle_station_m(), 50.0);

    // Inf → 0
    sim.set_nozzle_station_m(std::numeric_limits<double>::infinity());
    EXPECT_DOUBLE_EQ(sim.nozzle_station_m(), 0.0);
}

TEST(SimulatorThrustMisalignment, ZeroStationProducesNoMoment) {
    // With nozzle_station = 0, misalignment produces lateral force but no moment.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.05;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    auto sim = build_default_sim(cfg);

    sim.set_thrust_misalignment(0.0175, 0.0);  // ~1° pitch
    sim.set_nozzle_station_m(0.0);             // no moment arm
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    // Take one step — examine the snapshot
    std::array<Scalar, 4> fin_cmd{0.0, 0.0, 0.0, 0.0};
    sim.step(fin_cmd);
    const auto& snap = sim.snapshot();

    // The moments_body should be zero (only aero contributes, which at v=0 is zero)
    EXPECT_NEAR(snap.moments_body(1), 0.0, 1e-9)
        << "nozzle_station=0 should produce no thrust-misalignment moment";
}

TEST(SimulatorThrustMisalignment, MomentArmProducesPitchMoment) {
    // With nozzle_station > CG and pitch misalignment, M_y should be nonzero.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();  // xcg_full = 1.5, burn_time = 6s
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp);

    const Scalar misalign_rad = 0.0175;  // ~1°
    sim.set_thrust_misalignment(misalign_rad, 0.0);
    sim.set_nozzle_station_m(2.0);  // nozzle at 2.0m from nose, CG at 1.5m → arm = 0.5m

    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    // Step past t=0.1 where thrust ramps to 1500 N (curve starts at 0 N @ t=0).
    std::array<Scalar, 4> fin_cmd{0.0, 0.0, 0.0, 0.0};
    for (int i = 0; i < 12; ++i) sim.step(fin_cmd);
    const auto& snap = sim.snapshot();

    ASSERT_GT(snap.thrust, 100.0) << "precondition: motor must be lit";

    // Expected: M_y = arm × T × sin(p) × cos(y)
    // arm ≈ 2.0 - 1.5 = 0.5 m (CG migrates slightly during burn)
    const Scalar arm = 2.0 - 1.5;  // approximate
    const Scalar expected_my = arm * snap.thrust * std::sin(misalign_rad);
    EXPECT_NEAR(snap.moments_body(1), expected_my, 2.0)
        << "pitch misalignment with nozzle arm should produce M_y moment";
    EXPECT_GT(std::abs(snap.moments_body(1)), 5.0)
        << "moment should be physically significant";

    // M_z should be ~0 (no yaw misalignment)
    EXPECT_NEAR(snap.moments_body(2), 0.0, 0.5);
}

TEST(SimulatorThrustMisalignment, MomentArmProducesYawMoment) {
    // Yaw misalignment with nozzle arm → M_z nonzero.
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 0.5;
    cfg.log_history = true;
    cfg.history_min_dt = 0.0;
    auto atm = make_atmosphere();
    auto prop = make_propulsion();
    auto mp = make_mass_properties();
    auto dyn = make_dynamics(mp.get());
    auto aero = make_aero();
    auto act = make_actuator();
    auto phase = make_phase_mgr();
    Simulator sim(cfg, dyn, atm, prop, aero, act, phase, mp);

    const Scalar misalign_rad = 0.0175;  // ~1° yaw
    sim.set_thrust_misalignment(0.0, misalign_rad);
    sim.set_nozzle_station_m(2.0);

    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   vertical_launch_quat(), Vector3::Zero());

    // Step past t=0.1 where thrust ramps to 1500 N.
    std::array<Scalar, 4> fin_cmd{0.0, 0.0, 0.0, 0.0};
    for (int i = 0; i < 12; ++i) sim.step(fin_cmd);
    const auto& snap = sim.snapshot();

    ASSERT_GT(snap.thrust, 100.0) << "precondition: motor must be lit";

    // Expected: M_z = arm × T × sin(y)
    const Scalar arm = 2.0 - 1.5;
    const Scalar expected_mz = arm * snap.thrust * std::sin(misalign_rad);
    EXPECT_NEAR(snap.moments_body(2), expected_mz, 2.0)
        << "yaw misalignment with nozzle arm should produce M_z moment";
    EXPECT_GT(std::abs(snap.moments_body(2)), 5.0);

    // M_y should be ~0 (no pitch misalignment)
    EXPECT_NEAR(snap.moments_body(1), 0.0, 0.5);
}
TEST(Simulator, ReinitializeClearsDesignIdealGuidanceTrackingOracle) {
    SimConfig cfg;
    auto bundle = build_default_simulator(cfg);
    auto& sim = *bundle.simulator;
    const Vector3 pos = Vector3::Zero();
    const Vector3 vel(0.0, 0.0, -10.0);
    const Vector4 quat(1.0, 0.0, 0.0, 0.0);
    sim.initialize(pos, vel, quat, Vector3::Zero());
    sim.set_design_ideal_guidance_tracking(
        quat, Vector3(1.0, 0.0, 0.0), true);
    ASSERT_TRUE(sim.design_ideal_guidance_tracking_active());

    sim.initialize(pos, vel, quat, Vector3::Zero());
    EXPECT_FALSE(sim.design_ideal_guidance_tracking_active())
        << "a design oracle must never leak into a reused ordinary simulation";
}
