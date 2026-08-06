// SPDX-License-Identifier: Apache-2.0
// @req SR-CTL-TB-001, SR-CTL-TB-003, SR-CTL-TB-004
// test_closed_loop_integration_sweep.cpp
//
// J-R7.18.7 — Rule #30 + #16 wire-level integration sweep.
//
// The Phase 1 TYPED_TEST suites verify each derived class in isolation
// (Liskov contract). This file verifies each derived class drives a real
// `ClosedLoopRunner` end-to-end: 50 ticks, all 4 GNC stages run, NavState
// stays finite, the simulator does not explode, no exceptions.
//
// Coverage:
//   * 6 NavigationBackend impls (other backends pinned to passthrough)
//   * 10 AutopilotBackend impls (other backends pinned to truth/passthrough/ballistic)
//   * 13 GuidanceLaw impls
//   * 6 ActuatorAllocator impls
//
// Total = 35 parameterized integration runs. Each run takes <100 ms.
//
// The sweep complements Rule #16 (Runtime Reachability): it exercises the
// virtual dispatch at the actual ClosedLoopRunner call site, not just the
// unit-isolated contract entry point. Catches: bad ABI, mis-aligned
// vtables, member-init bugs that only surface when the backend is owned
// by `shared_ptr<Base>` instead of `unique_ptr<Concrete>`.

#include <gtest/gtest.h>

#include <cmath>
#include <functional>
#include <memory>
#include <string>
#include <vector>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

namespace {

using namespace jihad;
using namespace jihad::sim;
namespace gnc = jihad::gnc;

constexpr int kTicksPerSweep = 50;          // ≈ 0.5 s sim time
constexpr Scalar kPosBoundMeters = 1.0e7;   // Earth-scale sanity
constexpr Scalar kVelBoundMps    = 30000.0; // Orbital-scale sanity

// Helper factories for backends that need params at construction.
inline std::shared_ptr<gnc::AutopilotBackend> make_lqr() {
    return std::make_shared<gnc::LqrController>(
        gnc::LqrControllerParams::make_default(/*dt=*/0.01));
}
inline std::shared_ptr<gnc::AutopilotBackend> make_hinf() {
    return std::make_shared<gnc::HInfController>(
        gnc::HInfControllerParams::make_lqg_default(/*dt=*/0.01));
}
inline std::shared_ptr<gnc::AutopilotBackend> make_lmpc() {
    return std::make_shared<gnc::LinearMpcController>(
        gnc::LinearMpcParams::make_default(/*dt=*/0.01));
}
inline std::shared_ptr<gnc::AutopilotBackend> make_smc() {
    return std::make_shared<gnc::SlidingModeController>(
        gnc::SlidingModeControllerParams::make_default(/*dt=*/0.01));
}
inline std::shared_ptr<gnc::AutopilotBackend> make_nmpc() {
    gnc::NonlinearMpcParams p;
    p.horizon = 5;
    p.dt = 0.01;
    p.nx = 6;
    p.nu = 3;
    p.Q  = Eigen::MatrixXd::Identity(6, 6);
    p.R  = Eigen::MatrixXd::Identity(3, 3);
    p.Qf = Eigen::MatrixXd::Identity(6, 6);
    auto ctrl = std::make_shared<gnc::NonlinearMpcController>(p);
    ctrl->set_dynamics_linearizer(
        [](const Eigen::VectorXd&, const Eigen::VectorXd&, Scalar dt) {
            gnc::LinearizedDynamics L;
            L.A = Eigen::MatrixXd::Identity(6, 6);
            L.A.block<3, 3>(0, 3) = Eigen::Matrix3d::Identity() * dt;
            L.B = Eigen::MatrixXd::Zero(6, 3);
            L.B.block<3, 3>(3, 0) = Eigen::Matrix3d::Identity() * dt;
            L.c = Eigen::VectorXd::Zero(6);
            return L;
        });
    return ctrl;
}
inline std::shared_ptr<gnc::AutopilotBackend> make_phase_driven_autopilot() {
    auto pid = std::make_shared<gnc::PIDCascadeAutopilot>(gnc::PIDCascadeParams{});
    auto pass = std::make_shared<gnc::PassthroughAutopilot>();
    std::vector<gnc::AutopilotPhaseRange> sched;
    sched.push_back({/*low=*/1, /*high=*/10, pid});
    return std::make_shared<gnc::PhaseDrivenAutopilot>(sched, pass);
}

inline std::shared_ptr<gnc::GuidanceLaw> make_phase_driven_guidance() {
    auto ballistic = std::make_shared<gnc::BallisticGuidance>();
    auto pn = std::make_shared<gnc::ProportionalNavigationGuidance>();
    auto pass = std::make_shared<gnc::PassthroughGuidance>();
    std::vector<gnc::PhaseRange> sched;
    sched.push_back({/*low=*/1, /*high=*/3, ballistic});
    sched.push_back({/*low=*/4, /*high=*/11, pn});
    return std::make_shared<gnc::PhaseDrivenGuidance>(sched, pass);
}

inline std::shared_ptr<gnc::ActuatorAllocator> make_blended_allocator() {
    auto fin = std::make_shared<gnc::FinAllocator>(gnc::FinAllocatorParams{});
    auto tvc = std::make_shared<gnc::TVCAllocator>(gnc::TVCAllocatorParams{});
    auto rcs = std::make_shared<gnc::RCSAllocator>(gnc::RCSAllocatorParams{});
    return std::make_shared<gnc::BlendedAllocator>(fin, tvc, rcs, gnc::BlenderParams{});
}
inline std::shared_ptr<gnc::ActuatorAllocator> make_phase_driven_allocator() {
    auto fin = std::make_shared<gnc::FinAllocator>(gnc::FinAllocatorParams{});
    std::vector<gnc::AllocatorPhaseRange> sched;
    sched.push_back({/*low=*/0, /*high=*/15, fin});
    return std::make_shared<gnc::PhaseDrivenAllocator>(sched, fin);
}

// ---------------------------------------------------------------------------
// Helper: run a closed loop with the given 4 backends for N ticks, return
// true if every tick completed and state stayed finite + bounded.
// ---------------------------------------------------------------------------
struct SweepOutcome {
    bool ok = false;
    int ticks_run = 0;
    std::string failure;
};

SweepOutcome run_sweep(
    std::shared_ptr<gnc::NavigationBackend> nav,
    std::shared_ptr<gnc::GuidanceLaw> guidance,
    std::shared_ptr<gnc::AutopilotBackend> autopilot,
    std::shared_ptr<gnc::ActuatorAllocator> allocator)
{
    SweepOutcome out;
    SimConfig cfg;
    auto bundle = build_default_simulator(cfg);
    bundle.simulator->initialize(
        Vector3::Zero(),
        Vector3(0.0, 0.0, -50.0),  // 50 m/s climb
        Vector4(1.0, 0.0, 0.0, 0.0),
        Vector3::Zero());

    ClosedLoopRunner runner(*bundle.simulator, nav, guidance, autopilot, allocator);

    for (int i = 0; i < kTicksPerSweep; ++i) {
        try {
            (void)runner.step();
        } catch (const std::exception& ex) {
            out.failure = std::string("tick ") + std::to_string(i) +
                          " threw: " + ex.what();
            return out;
        }
        const auto& nv = runner.last_nav();
        for (int k = 0; k < 3; ++k) {
            if (!std::isfinite(nv.pos_ned(k))) {
                out.failure = "tick " + std::to_string(i) +
                              ": pos_ned not finite";
                return out;
            }
            if (!std::isfinite(nv.vel_ned(k))) {
                out.failure = "tick " + std::to_string(i) +
                              ": vel_ned not finite";
                return out;
            }
        }
        if (nv.pos_ned.norm() > kPosBoundMeters) {
            out.failure = "tick " + std::to_string(i) +
                          ": position exploded";
            return out;
        }
        if (nv.vel_ned.norm() > kVelBoundMps) {
            out.failure = "tick " + std::to_string(i) +
                          ": velocity exploded";
            return out;
        }
        ++out.ticks_run;
    }
    out.ok = true;
    return out;
}

// =========================================================================
// Sweep 1 — Navigation backends (other stages pinned to passthrough chain)
// =========================================================================

struct NavParam {
    const char* name;
    std::function<std::shared_ptr<gnc::NavigationBackend>()> factory;
};

class NavSweep : public ::testing::TestWithParam<NavParam> {};

TEST_P(NavSweep, RunsCleanFor50Ticks) {
    auto nav = GetParam().factory();
    auto guidance  = std::make_shared<gnc::PassthroughGuidance>();
    auto autopilot = std::make_shared<gnc::PassthroughAutopilot>();
    auto allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
        Vector4::Zero());
    auto outcome = run_sweep(nav, guidance, autopilot, allocator);
    EXPECT_TRUE(outcome.ok) << "[" << GetParam().name << "] " << outcome.failure;
    EXPECT_EQ(outcome.ticks_run, kTicksPerSweep);
}

INSTANTIATE_TEST_SUITE_P(
    AllNavBackends, NavSweep,
    ::testing::Values(
        NavParam{"truth",
            [] { return std::make_shared<gnc::TruthNavigation>(); }},
        NavParam{"noisy_truth",
            [] {
                gnc::NoisyTruthConfig c; c.seed = uint64_t{42};
                return std::make_shared<gnc::NoisyTruthNavigation>(false, c);
            }},
        NavParam{"ekf15",
            [] {
                gnc::EKF15NavConfig c; c.seed = uint64_t{42};
                return std::make_shared<gnc::EKF15Navigation>(false, c);
            }},
        NavParam{"ukf15",
            [] {
                gnc::UKF15NavConfig c; c.seed = uint64_t{42};
                return std::make_shared<gnc::UKF15Navigation>(false, c);
            }},
        NavParam{"ckf15",
            [] {
                gnc::CKF15NavConfig c; c.seed = uint64_t{42};
                return std::make_shared<gnc::CKF15Navigation>(false, c);
            }},
        NavParam{"ekf22",
            [] {
                gnc::EKF22NavConfig c; c.seed = uint64_t{42};
                return std::make_shared<gnc::EKF22Navigation>(false, c);
            }}
    ),
    [](const ::testing::TestParamInfo<NavParam>& info) {
        return std::string(info.param.name);
    });

// =========================================================================
// Sweep 2 — Autopilot backends
// =========================================================================

struct AutopilotParam {
    const char* name;
    std::function<std::shared_ptr<gnc::AutopilotBackend>()> factory;
};

class AutopilotSweep : public ::testing::TestWithParam<AutopilotParam> {};

TEST_P(AutopilotSweep, RunsCleanFor50Ticks) {
    auto nav = std::make_shared<gnc::TruthNavigation>();
    auto guidance = std::make_shared<gnc::BallisticGuidance>();
    auto autopilot = GetParam().factory();
    auto allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
        Vector4::Zero());
    auto outcome = run_sweep(nav, guidance, autopilot, allocator);
    EXPECT_TRUE(outcome.ok) << "[" << GetParam().name << "] " << outcome.failure;
    EXPECT_EQ(outcome.ticks_run, kTicksPerSweep);
}

INSTANTIATE_TEST_SUITE_P(
    AllAutopilotBackends, AutopilotSweep,
    ::testing::Values(
        AutopilotParam{"passthrough",
            [] { return std::make_shared<gnc::PassthroughAutopilot>(); }},
        AutopilotParam{"pid_cascade",
            [] { return std::make_shared<gnc::PIDCascadeAutopilot>(); }},
        AutopilotParam{"phase_driven", make_phase_driven_autopilot},
        AutopilotParam{"lqr", make_lqr},
        AutopilotParam{"hinf", make_hinf},
        AutopilotParam{"linear_mpc", make_lmpc},
        AutopilotParam{"sliding_mode", make_smc},
        AutopilotParam{"indi",
            [] { return std::make_shared<gnc::IndiAutopilot>(); }},
        AutopilotParam{"three_loop",
            [] { return std::make_shared<gnc::ThreeLoopAutopilot>(); }},
        AutopilotParam{"nonlinear_mpc", make_nmpc}
    ),
    [](const ::testing::TestParamInfo<AutopilotParam>& info) {
        return std::string(info.param.name);
    });

// =========================================================================
// Sweep 3 — Guidance laws
// =========================================================================

struct GuidanceParam {
    const char* name;
    std::function<std::shared_ptr<gnc::GuidanceLaw>()> factory;
};

class GuidanceSweep : public ::testing::TestWithParam<GuidanceParam> {};

TEST_P(GuidanceSweep, RunsCleanFor50Ticks) {
    auto nav = std::make_shared<gnc::TruthNavigation>();
    auto guidance = GetParam().factory();
    auto autopilot = std::make_shared<gnc::PassthroughAutopilot>();
    auto allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
        Vector4::Zero());
    auto outcome = run_sweep(nav, guidance, autopilot, allocator);
    EXPECT_TRUE(outcome.ok) << "[" << GetParam().name << "] " << outcome.failure;
    EXPECT_EQ(outcome.ticks_run, kTicksPerSweep);
}

INSTANTIATE_TEST_SUITE_P(
    AllGuidanceLaws, GuidanceSweep,
    ::testing::Values(
        GuidanceParam{"passthrough",
            [] { return std::make_shared<gnc::PassthroughGuidance>(); }},
        GuidanceParam{"ballistic",
            [] { return std::make_shared<gnc::BallisticGuidance>(); }},
        GuidanceParam{"pitch_program",
            [] {
                gnc::PitchProgramConfig cfg;
                cfg.launch_flight_path_angle_deg = 80.0;  // gravity-turn seed
                return std::make_shared<gnc::PitchProgramGuidance>(cfg);
            }},
        GuidanceParam{"waypoint3d",
            [] { return std::make_shared<gnc::Waypoint3DGuidance>(); }},
        GuidanceParam{"pn",
            [] { return std::make_shared<gnc::ProportionalNavigationGuidance>(); }},
        GuidanceParam{"apn",
            [] { return std::make_shared<gnc::AugmentedPnGuidance>(); }},
        GuidanceParam{"phase_driven", make_phase_driven_guidance},
        GuidanceParam{"igc",
            [] { return std::make_shared<gnc::IgcGuidance>(); }},
        GuidanceParam{"clos",
            [] { return std::make_shared<gnc::ClosGuidance>(); }},
        GuidanceParam{"impact_angle",
            [] { return std::make_shared<gnc::ImpactAngleGuidance>(); }},
        GuidanceParam{"sliding_mode_guidance",
            [] { return std::make_shared<gnc::SlidingModeGuidance>(); }},
        GuidanceParam{"bang_bang",
            [] { return std::make_shared<gnc::BangBangGuidance>(); }},
        GuidanceParam{"pure_pursuit",
            [] { return std::make_shared<gnc::PurePursuitGuidance>(); }},
        GuidanceParam{"optimal_pn",
            [] { return std::make_shared<gnc::OptimalPnGuidance>(); }}
    ),
    [](const ::testing::TestParamInfo<GuidanceParam>& info) {
        return std::string(info.param.name);
    });

// =========================================================================
// Sweep 4 — Actuator allocators
// =========================================================================

struct AllocatorParam {
    const char* name;
    std::function<std::shared_ptr<gnc::ActuatorAllocator>()> factory;
};

class AllocatorSweep : public ::testing::TestWithParam<AllocatorParam> {};

TEST_P(AllocatorSweep, RunsCleanFor50Ticks) {
    auto nav = std::make_shared<gnc::TruthNavigation>();
    auto guidance = std::make_shared<gnc::PassthroughGuidance>();
    auto autopilot = std::make_shared<gnc::PassthroughAutopilot>();
    auto allocator = GetParam().factory();
    auto outcome = run_sweep(nav, guidance, autopilot, allocator);
    EXPECT_TRUE(outcome.ok) << "[" << GetParam().name << "] " << outcome.failure;
    EXPECT_EQ(outcome.ticks_run, kTicksPerSweep);
}

INSTANTIATE_TEST_SUITE_P(
    AllAllocators, AllocatorSweep,
    ::testing::Values(
        AllocatorParam{"ballistic_passthrough",
            [] {
                return std::make_shared<gnc::BallisticPassthroughAllocator>(
                    Vector4::Zero());
            }},
        AllocatorParam{"fins",
            [] {
                return std::make_shared<gnc::FinAllocator>(gnc::FinAllocatorParams{});
            }},
        AllocatorParam{"tvc",
            [] {
                return std::make_shared<gnc::TVCAllocator>(gnc::TVCAllocatorParams{});
            }},
        AllocatorParam{"rcs",
            [] {
                return std::make_shared<gnc::RCSAllocator>(gnc::RCSAllocatorParams{});
            }},
        AllocatorParam{"blended", make_blended_allocator},
        AllocatorParam{"phase_driven", make_phase_driven_allocator}
    ),
    [](const ::testing::TestParamInfo<AllocatorParam>& info) {
        return std::string(info.param.name);
    });

}  // namespace
