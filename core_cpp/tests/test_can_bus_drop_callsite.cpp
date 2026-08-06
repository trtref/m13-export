// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// test_can_bus_drop_callsite.cpp — J-FAULT.7.1-WIRE
//
// Verifies the callsite wiring of F.1 can_bus_drop:
//   * fault_can_bus_down flag appears in SimSnapshot during the window
//   * flag is false outside the window / when no fault armed
//   * fin deflections in snapshot are zero when CAN bus is down
//
// @req SR-FAULT-INJECTOR-COMMS-CAN-001

#include <gtest/gtest.h>

#include "jihad/sim/simulator.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp"

#include <array>

namespace cf = jihad::sim::fault_injection::comms_faults;
using jihad::Scalar;
using jihad::sim::Simulator;
using jihad::sim::SimConfig;
using jihad::sim::ControlMode;
using jihad::Vector3;
using jihad::Vector4;
using jihad::sim::build_default_simulator;

namespace {

SimConfig make_minimal_config() {
    SimConfig cfg;
    cfg.dt = 0.01;
    cfg.duration = 1.0;
    return cfg;
}

void init_sim(Simulator& sim) {
    sim.initialize(Vector3::Zero(), Vector3::Zero(),
                   Vector4(1, 0, 0, 0), Vector3::Zero());
}

}  // namespace

// fault_can_bus_down flag is set in snapshot during the window.
TEST(CanBusDropCallsite, SnapshotFlagSetDuringWindow) {
    SimConfig cfg = make_minimal_config();
    auto bundle = build_default_simulator(cfg);
    auto& sim = *bundle.simulator;

    cf::CommsFaultConfig fcfg;
    cf::CanBusDropFault drop;
    drop.t_start_s = 0.0;
    drop.t_end_s = 0.5;
    drop.bus_id = 0;
    fcfg.can_bus_drop = drop;
    sim.set_comms_fault_config(fcfg);
    init_sim(sim);

    // Step at t=0 (inside window) with a non-zero command.
    std::array<Scalar, 4> cmd = {0.1, -0.2, 0.05, 0.3};
    sim.step(cmd);

    auto snap = sim.snapshot();
    EXPECT_TRUE(snap.fault_can_bus_down)
        << "fault_can_bus_down should be true during CAN bus drop window";
}

// fault_can_bus_down flag is false when no fault is armed.
TEST(CanBusDropCallsite, SnapshotFlagFalseWhenNoFault) {
    SimConfig cfg = make_minimal_config();
    auto bundle = build_default_simulator(cfg);
    auto& sim = *bundle.simulator;

    init_sim(sim);
    std::array<Scalar, 4> cmd = {0.1, -0.2, 0.05, 0.3};
    sim.step(cmd);

    auto snap = sim.snapshot();
    EXPECT_FALSE(snap.fault_can_bus_down)
        << "fault_can_bus_down should be false when no comms fault armed";
}

// fault_can_bus_down flag clears after the window ends.
TEST(CanBusDropCallsite, SnapshotFlagClearsAfterWindow) {
    SimConfig cfg = make_minimal_config();
    auto bundle = build_default_simulator(cfg);
    auto& sim = *bundle.simulator;

    cf::CommsFaultConfig fcfg;
    cf::CanBusDropFault drop;
    drop.t_start_s = 0.0;
    drop.t_end_s = 0.02;  // very short window
    drop.bus_id = 0;
    fcfg.can_bus_drop = drop;
    sim.set_comms_fault_config(fcfg);
    init_sim(sim);

    std::array<Scalar, 4> cmd = {0.1, 0.1, 0.1, 0.1};

    // Step through the window.
    sim.step(cmd);
    EXPECT_TRUE(sim.snapshot().fault_can_bus_down);

    // Step past the window (t > 0.02).
    sim.step(cmd);
    sim.step(cmd);
    sim.step(cmd);
    EXPECT_FALSE(sim.snapshot().fault_can_bus_down)
        << "fault_can_bus_down should be false after window ends";
}

// fin deflections are zero when CAN bus is down (actuator commands
// can't reach the fins). The snapshot's fin_deflections field reflects
// what the actuator model actually applied.
TEST(CanBusDropCallsite, FinDeflectionsZeroDuringBusDown) {
    SimConfig cfg = make_minimal_config();
    auto bundle = build_default_simulator(cfg);
    auto& sim = *bundle.simulator;

    cf::CommsFaultConfig fcfg;
    cf::CanBusDropFault drop;
    drop.t_start_s = 0.0;
    drop.t_end_s = 0.0;  // persistent
    drop.bus_id = 0;
    fcfg.can_bus_drop = drop;
    sim.set_comms_fault_config(fcfg);
    init_sim(sim);

    std::array<Scalar, 4> cmd = {0.1, -0.2, 0.05, 0.3};
    sim.step(cmd);

    auto snap = sim.snapshot();
    // When CAN bus is down, resolve_fin_command returns zeros, so the
    // actuator model receives zero command → fin deflections should be
    // near-zero (actuator dynamics may have a tiny residual from t=0
    // initial state, but the COMMAND is zeroed).
    EXPECT_TRUE(snap.fault_can_bus_down);
    for (int i = 0; i < 4; ++i) {
        EXPECT_NEAR(std::abs(snap.fin_deflections(i)), 0.0, 1e-6)
            << "fin_deflections[" << i << "] not near-zero during CAN bus down";
    }
}
