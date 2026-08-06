// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_guided_intercept.cpp — closed-loop steering proof for the
// corrected ThreeLoopAutopilot (Zarchan Ch.3 Fig 3.1; MAJOR-B J-R7.41 + axis fix
// J-R7.45). A constant NED acceleration command is driven through the REAL chain
// (ConstantAccelGuidance → ThreeLoopAutopilot → FinAllocator → fin-control aero
// → 6-DOF). ConstantAccelGuidance is always active, so it exercises the loop
// WITHOUT proportional navigation's flight-phase gate (see HONESTY NOTE):
//
//   1. LateralDivertProvesLoopCloses — a lateral accel command diverts the
//      steerable airframe by metres; the inert default factory (no fin-control
//      aero) does not (the MAJOR-B loop-closure fix, J-R7.41).
//   2. DivertScalesWithCommand — a larger command ⇒ proportionally larger
//      divert (a controllable response, not a fixed twitch / not noise).
//   3. AxisDecouplingClosedLoop — the J-R7.45 fix: a body-Z (vertical) command
//      makes the airframe CLIMB and a body-Y (lateral) command makes it go
//      sideways, EACH ON ITS OWN AXIS. Before the fix the autopilot drove pitch
//      from the body-Y error and yaw from the body-Z error (a full axis
//      transposition), so a vertical command produced horizontal motion and the
//      vertical channel was never controllable. This test asserts the command
//      direction now MATCHES the motion direction, decoupled.
//   4. Determinism (Rule #20).
//
// HONESTY NOTE (Zarchan Ch.3 re-audit, J-R7.45): an integrated PN-intercept
// convergence test (guided miss ≪ ballistic) is NOT writable through
// build_default_simulator. Its thrust-to-weight (~1.49) never exceeds the
// FlightPhaseManager's 2·G0 liftoff threshold, so the phase machine stays at
// Armed(2) and ProportionalNavigation (gated to flight_phase ≥ 5) NEVER
// commands — every "PN" run through this factory is silently ballistic. The
// prior "ClosedLoopReducesMissVsBallistic" test was therefore guarding
// autopilot-vs-passthrough numerical noise, not PN polarity, and was removed.
// The genuine homing-loop convergence demonstration (and the deferred
// "lag increases miss") needs a launch-capable / catalog-rocket scenario;
// tracked in MOCK_DEBT::homing-intercept-autopilot-gain-scheduling with the
// corrected root cause (axis transposition + gravity-comp sign now fixed; phase
// activation remaining).
//
// @req SR-CTL-TLP-001 Rule #20

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <optional>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"

using namespace jihad;
using namespace jihad::sim;
namespace gnc = jihad::gnc;

namespace {

constexpr Scalar kR2D = 57.29577951308232;

// Constant NED acceleration command — a clean step input (Zarchan Fig 3.1),
// always active (no flight-phase gate) so the loop is exercised from t=0.
class ConstantAccelGuidance : public gnc::GuidanceLaw {
   public:
    explicit ConstantAccelGuidance(Vector3 a) : a_(a) {}
    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        gnc::GuidanceCmd c;
        c.mode = gnc::MissionMode::Intercept;
        c.accel_cmd_ned = gnc::StoredVec3(a_);
        c.has_accel_cmd = true;
        return c;
    }
    gnc::GuidanceExecutionContract execution_contract() const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::AccelerationNed,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::AccelerationNed};
    }
    const char* name() const noexcept override { return "const-accel"; }

   private:
    Vector3 a_;
};

gnc::ThreeLoopAutopilotParams steer_autopilot() {
    gnc::ThreeLoopAutopilotParams p;
    p.K_a = 0.4;              // gentle outer accel loop (high-authority airframe)
    p.K_q = 6.0;              // rate gain
    p.K_d = 3.0;              // rate damping — keep the fast loop stable
    p.K_i_a = 0.3;            // small accel integrator — trim steady-state error
    p.accel_int_clamp = 80.0;
    p.K_roll = 2.0;           // roll hold — keep the lateral channels decoupled
    p.moment_max = Vector3(400.0, 4000.0, 4000.0);
    return p;
}

gnc::FinAllocatorParams steer_allocator() {
    gnc::FinAllocatorParams p;
    p.s_ref = 0.05;
    p.d_ref = 0.20;  // matches build_default_simulator aero_cfg
    // Match the synthetic aero fin slopes (per-radian = per-deg × 180/π) so the
    // inverse map has the correct sign — a positive-feedback sign error would
    // make the loop diverge instead of steer.
    p.cm_delta = kFinCmDeltaPerDeg * kR2D;  // negative
    p.cn_delta = kFinCnDeltaPerDeg * kR2D;  // positive
    p.cl_delta = 1.0;
    return p;
}

struct StepRun {
    Vector3 final_pos = Vector3::Zero();
    Scalar max_fin = 0.0;
    Scalar lateral_divert = 0.0;  // |Δ(Y,Z)| vs the un-commanded run, m
};

// Drive a constant NED acceleration command through the full GNC chain
// (guidance → ThreeLoopAutopilot → FinAllocator → 6-DOF) on the steerable (or
// inert) airframe and report the trajectory. The command path IS a GuidanceLaw,
// so this exercises the same closed loop the production runner drives.
StepRun run_step(Vector3 accel_cmd_ned, bool fin_control, int ticks) {
    SimConfig cfg;
    auto bundle = build_default_simulator(cfg, fin_control);
    bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                 Vector3(400.0, 0.0, 0.0),
                                 Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());

    auto nav = std::make_shared<gnc::TruthNavigation>();
    auto guidance = std::make_shared<ConstantAccelGuidance>(accel_cmd_ned);
    auto autopilot = std::make_shared<gnc::ThreeLoopAutopilot>(steer_autopilot());
    auto allocator = std::make_shared<gnc::FinAllocator>(steer_allocator());

    ClosedLoopRunner runner(*bundle.simulator, nav, guidance, autopilot,
                            allocator);
    StepRun out;
    for (int i = 0; i < ticks; ++i) {
        if (!runner.step()) break;
        out.final_pos = runner.last_nav().pos_ned;
        const auto& fins = runner.last_actuator_cmd().fin_deflections;
        for (int k = 0; k < 4; ++k)
            if (std::abs(fins[k]) > out.max_fin) out.max_fin = std::abs(fins[k]);
    }
    return out;
}

}  // namespace

// =====================================================================
// 1. The loop CLOSES — fins steer the steerable airframe; the inert default
//    factory (no fin-control aero) does not. This is the literal MAJOR-B fix:
//    a deflected fin now produces a real control moment ⇒ trajectory divert.
// =====================================================================
TEST(GuidedIntercept, LateralDivertProvesLoopCloses) {
    const Vector3 cmd(0.0, 30.0, 0.0);

    const StepRun steer = run_step(cmd, /*fin_control=*/true, 300);
    const StepRun steer0 = run_step(Vector3::Zero(), /*fin_control=*/true, 300);
    const StepRun inert = run_step(cmd, /*fin_control=*/false, 300);
    const StepRun inert0 = run_step(Vector3::Zero(), /*fin_control=*/false, 300);

    const Scalar steer_divert = (steer.final_pos - steer0.final_pos).norm();
    const Scalar inert_divert = (inert.final_pos - inert0.final_pos).norm();

    EXPECT_GT(steer.max_fin, 0.02);   // fins actually deflect
    EXPECT_GT(steer_divert, 5.0);     // steerable airframe diverts metres
    EXPECT_LT(inert_divert, 0.05);    // inert default factory does NOT steer
}

// =====================================================================
// 2. The steering is a real CONTROLLABLE response: a larger acceleration
//    command produces a proportionally larger divert (not noise / not a
//    fixed twitch). Measured over the first-response window.
// =====================================================================
TEST(GuidedIntercept, DivertScalesWithCommand) {
    const StepRun small = run_step(Vector3(0.0, 10.0, 0.0), true, 200);
    const StepRun large = run_step(Vector3(0.0, 30.0, 0.0), true, 200);
    const StepRun zero = run_step(Vector3::Zero(), true, 200);

    const Scalar d_small = (small.final_pos - zero.final_pos).norm();
    const Scalar d_large = (large.final_pos - zero.final_pos).norm();

    EXPECT_GT(d_small, 1.0);
    EXPECT_GT(d_large, 1.5 * d_small);  // 3× command ⇒ clearly larger divert
}

// =====================================================================
// 3. AxisDecouplingClosedLoop (J-R7.45 axis-transposition fix) — the command
//    direction now MATCHES the motion direction, decoupled. A body-Z command
//    (NED up = −Down) makes the airframe CLIMB; a body-Y command (NED east)
//    makes it go East; each leaves the OTHER lateral axis ~unchanged. Before
//    the fix the autopilot drove pitch from the body-Y error and yaw from the
//    body-Z error (a full axis transposition), so a vertical command produced
//    horizontal motion and the vertical channel was uncontrollable.
// =====================================================================
TEST(GuidedIntercept, AxisDecouplingClosedLoop) {
    const StepRun zero = run_step(Vector3::Zero(), /*fin_control=*/true, 300);
    const StepRun up = run_step(Vector3(0.0, 0.0, -30.0), true, 300);   // NED up
    const StepRun east = run_step(Vector3(0.0, 30.0, 0.0), true, 300);  // NED east

    const Scalar up_dEast = up.final_pos(1) - zero.final_pos(1);
    const Scalar up_dDown = up.final_pos(2) - zero.final_pos(2);
    const Scalar east_dEast = east.final_pos(1) - zero.final_pos(1);
    const Scalar east_dDown = east.final_pos(2) - zero.final_pos(2);

    // Up command CLIMBS (Down decreases) and barely moves East (decoupled).
    EXPECT_LT(up_dDown, -5.0);
    EXPECT_LT(std::abs(up_dEast), 1.0);
    // East command goes EAST and barely changes altitude (decoupled).
    EXPECT_GT(east_dEast, 5.0);
    EXPECT_LT(std::abs(east_dDown), 1.0);
}

// =====================================================================
// 4. Determinism (Rule #20) — the steerable closed loop is bit-reproducible.
// =====================================================================
TEST(GuidedIntercept, Deterministic) {
    const StepRun a = run_step(Vector3(0.0, 30.0, 0.0), true, 400);
    const StepRun b = run_step(Vector3(0.0, 30.0, 0.0), true, 400);
    EXPECT_EQ(a.final_pos(0), b.final_pos(0));
    EXPECT_EQ(a.final_pos(1), b.final_pos(1));
    EXPECT_EQ(a.final_pos(2), b.final_pos(2));
    EXPECT_EQ(a.max_fin, b.max_fin);
}
