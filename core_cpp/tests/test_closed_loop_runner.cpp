// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_runner.cpp — Track B unit tests for ClosedLoopRunner.
//
// Covers:
//   * Constructor null-pointer rejection (4 tests)
//   * step() / run() lifecycle (3 tests)
//   * Determinism (1 test)
//   * Tick budget (1 test)
//   * Buffer reuse / no per-tick allocation (1 test)
//   * Diagnostics (counters + reset) (2 tests)
//
// @req SR-CTL-TB-001 (deterministic)
// @req SR-CTL-TB-003 (≤ 1 ms tick budget)
// @req SR-CTL-TB-004 (allocation-free path)

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <optional>
#include <stdexcept>
#include <vector>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

struct RunnerFixture {
    DefaultSimBundle bundle;
    std::shared_ptr<gnc::TruthNavigation> nav;
    std::shared_ptr<gnc::PassthroughGuidance> guidance;
    std::shared_ptr<gnc::PassthroughAutopilot> autopilot;
    std::shared_ptr<gnc::BallisticPassthroughAllocator> allocator;

    explicit RunnerFixture(SimConfig cfg = {}) : bundle(build_default_simulator(cfg)) {
        nav = std::make_shared<gnc::TruthNavigation>();
        guidance = std::make_shared<gnc::PassthroughGuidance>();
        autopilot = std::make_shared<gnc::PassthroughAutopilot>();
        allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
            Vector4::Zero());

        // Initial conditions: vertical lift-off, 50 m/s up.
        bundle.simulator->initialize(
            Vector3::Zero(),
            Vector3(0.0, 0.0, -50.0),
            Vector4(1.0, 0.0, 0.0, 0.0),
            Vector3::Zero());
    }

    ClosedLoopRunner make_runner() {
        return ClosedLoopRunner(*bundle.simulator, nav, guidance, autopilot,
                                allocator);
    }
};

class InspectingNavigation : public gnc::NavigationBackend {
public:
    gnc::NavState update(Scalar t, const gnc::SimSnapshot& s) override {
        ++updates;
        last_t = t;
        if (imu_) {
            last_sample = imu_->read();
            saw_imu = true;
        }

        gnc::NavState ns;
        ns.t = t;
        ns.pos_ned = s.position;
        ns.vel_ned = s.velocity;
        ns.quat = s.quaternion;
        ns.omega_body = s.angular_velocity;
        ns.mass = s.mass;
        ns.thrust = s.thrust;
        ns.alt = -ns.pos_ned(2);
        return ns;
    }

    int updates = 0;
    Scalar last_t = 0.0;
    bool saw_imu = false;
    hal::ImuSample last_sample{};
};

class CountingImu : public hal::IIMU {
public:
    hal::HalStatus init() override { return hal::HalStatus::OK; }
    hal::ImuSample read() override {
        ++reads;
        hal::ImuSample s;
        s.status = hal::HalStatus::OK;
        s.gyro_rad_s = {0.01, -0.02, 0.03};
        s.accel_m_s2 = {0.5, -0.25, -9.0};
        s.timestamp_us = static_cast<hal::Timestamp>(reads);
        s.sample_count = static_cast<uint32_t>(reads);
        return s;
    }
    double nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return "counting-imu"; }

    int reads = 0;
};

// J-GNC-CTRL-START-DELAY — guidance that (a) counts compute() calls and
// (b) always emits a nonzero DIRECT fin command. Lets a test observe whether
// the runner fired the control chain and drove the fins, on the direct-fin
// output path (the one Qabthah1 uses, which bypasses the autopilot/allocator).
class CountingDirectFinGuidance : public gnc::GuidanceLaw {
   public:
    explicit CountingDirectFinGuidance(
        gnc::MissionMode mode = gnc::MissionMode::Standby)
        : mode_(mode) {}

    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        ++computes;
        gnc::GuidanceCmd c;
        c.mode = mode_;
        c.has_fin_cmd_direct = true;
        c.fin_cmd_direct = gnc::StoredVec4(0.1, 0.1, 0.1, 0.1);
        return c;
    }
    gnc::GuidanceExecutionContract execution_contract() const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::DirectFin,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::DirectFin};
    }
    const char* name() const noexcept override { return "counting-direct-fin"; }

    int computes = 0;

   private:
    gnc::MissionMode mode_;
};

// Deliberately emits the raw realizations offered by BoostAltHoldGuidance while
// declaring DirectFin as the configured single authority domain.  The runner
// must canonicalize this before execution AND before recording telemetry.
class DirectFinWithRawTwinsGuidance : public gnc::GuidanceLaw {
   public:
    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        gnc::GuidanceCmd command;
        command.mode = gnc::MissionMode::Boost;
        command.fin_cmd_direct = gnc::StoredVec4(0.1, -0.1, 0.1, -0.1);
        command.has_fin_cmd_direct = true;
        command.accel_cmd_ned = gnc::StoredVec3(1.0, 2.0, 3.0);
        command.has_accel_cmd = true;
        command.quat_cmd = gnc::StoredVec4(0.0, 1.0, 0.0, 0.0);
        command.has_quat_cmd = true;
        command.alt_setpoint_m = 500.0;
        command.has_alt_setpoint = true;
        command.alt_datum_m = 100.0;
        command.air_alt_msl_offset_m = 200.0;
        return command;
    }
    gnc::GuidanceExecutionContract execution_contract() const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::DirectFin,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::DirectFin};
    }
    const char* name() const noexcept override { return "direct-fin-with-twins"; }
};

class ConstantNormalAccelGuidance : public gnc::GuidanceLaw {
   public:
    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        ++computes;
        gnc::GuidanceCmd c;
        c.mode = gnc::MissionMode::Midcourse;
        c.accel_cmd_ned = gnc::StoredVec3(5.0, 0.0, 0.0);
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
    const char* name() const noexcept override { return "constant-normal-accel"; }

    int computes = 0;
};

class ConstantAttitudeGuidance : public gnc::GuidanceLaw {
   public:
    explicit ConstantAttitudeGuidance(const Vector4& quat_cmd)
        : quat_cmd_(quat_cmd) {}

    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        gnc::GuidanceCmd command;
        command.mode = gnc::MissionMode::Midcourse;
        command.quat_cmd = quat_cmd_;
        command.has_quat_cmd = true;
        return command;
    }
    gnc::GuidanceExecutionContract execution_contract() const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::AttitudeQuaternion,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::AttitudeQuaternion};
    }
    const char* name() const noexcept override { return "constant-attitude"; }

   private:
    gnc::StoredVec4 quat_cmd_;
};

class CompoundAccelAngularGuidance : public gnc::GuidanceLaw {
   public:
    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        gnc::GuidanceCmd command;
        command.mode = gnc::MissionMode::Midcourse;
        command.accel_cmd_ned = gnc::StoredVec3(0.0, 1.0, 0.0);
        command.has_accel_cmd = true;
        command.angular_accel_cmd_body = gnc::StoredVec3(0.0, 1.0, 0.0);
        command.has_angular_accel_cmd = true;
        return command;
    }
    gnc::GuidanceExecutionContract execution_contract() const noexcept override {
        const gnc::GuidanceOutputDomain domains =
            gnc::GuidanceOutputDomain::AccelerationNed |
            gnc::GuidanceOutputDomain::AngularAccelerationBody;
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                domains,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Compound,
                domains};
    }
    const char* name() const noexcept override { return "compound-test"; }
};

class CountingAutopilot : public gnc::AutopilotBackend {
   public:
    gnc::ControlCmd compute(const gnc::NavState&, const gnc::GuidanceCmd&,
                            int) override {
        ++computes;
        gnc::ControlCmd c;
        c.moment_body = gnc::StoredVec3(999.0, 999.0, 999.0);
        return c;
    }
    const char* name() const noexcept override { return "counting-autopilot"; }

    int computes = 0;
};

class SaturatingVerdictAllocator : public gnc::ActuatorAllocator {
   public:
    gnc::ActuatorCmd allocate(const gnc::ControlCmd&,
                              const gnc::NavState&) override {
        gnc::ActuatorCmd command;
        command.meta["saturated"] = 1.0;
        return command;
    }
    const char* name() const noexcept override {
        return "saturating-verdict-test";
    }
};

class FailingNavigation : public gnc::NavigationBackend {
public:
    gnc::NavState update(Scalar, const gnc::SimSnapshot&) override {
        mark_navigation_failed(
            gnc::NavigationFailureReason::NonFiniteStateOrCovariance);
        return {};
    }
};

}  // namespace

// =====================================================================
// Constructor invariants — null pointers rejected (SR-CTL-TB-001 doctype)
// =====================================================================

TEST(ClosedLoopRunner, ConstructorThrowsOnNullNav) {
    RunnerFixture fix;
    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, nullptr, fix.guidance,
                         fix.autopilot, fix.allocator),
        std::invalid_argument);
}

TEST(ClosedLoopRunner, ConstructorThrowsOnNullGuidance) {
    RunnerFixture fix;
    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, nullptr,
                         fix.autopilot, fix.allocator),
        std::invalid_argument);
}

TEST(ClosedLoopRunner, ConstructorThrowsOnNullAutopilot) {
    RunnerFixture fix;
    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance, nullptr,
                         fix.allocator),
        std::invalid_argument);
}

TEST(ClosedLoopRunner, ConstructorThrowsOnNullAllocator) {
    RunnerFixture fix;
    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance,
                         fix.autopilot, nullptr),
        std::invalid_argument);
}

// =====================================================================
// step() / run() lifecycle
// =====================================================================

TEST(ClosedLoopRunner, StepReturnsTrueWhileSimulating) {
    RunnerFixture fix;
    auto runner = fix.make_runner();

    // First few ticks of a fresh sim should keep running.
    for (int i = 0; i < 10; ++i) {
        EXPECT_TRUE(runner.step()) << "step #" << i << " unexpectedly stopped";
    }
    EXPECT_EQ(runner.tick_count(), 10);
}

TEST(ClosedLoopRunner, RunCallsStepUntilTerminate) {
    SimConfig cfg;
    cfg.duration = 1.0;     // 100 ticks at dt=0.01
    cfg.history_min_dt = 0.01;
    RunnerFixture fix(cfg);
    auto runner = fix.make_runner();

    runner.run();

    // Either duration reached (≥ 100 ticks, allowing for ground-impact early
    // termination on a passthrough chain) or ground impact.
    EXPECT_GT(runner.tick_count(), 0);
    EXPECT_LE(runner.tick_count(), 200);
    EXPECT_GE(fix.bundle.simulator->time(), 0.0);
}

TEST(ClosedLoopRunner, InterruptibleRunHonorsPreCancelledToken) {
    SimConfig cfg;
    cfg.duration = 1.0;
    RunnerFixture fix(cfg);
    auto runner = fix.make_runner();
    RunCancellationToken cancellation;
    cancellation.request_cancel();

    EXPECT_FALSE(runner.run_interruptible(cancellation));
    EXPECT_EQ(runner.tick_count(), 0);
    EXPECT_DOUBLE_EQ(fix.bundle.simulator->time(), 0.0);
}

TEST(ClosedLoopRunner, DisablingTraceDoesNotChangePhysicalTrajectory) {
    SimConfig cfg;
    cfg.duration = 0.2;
    cfg.history_min_dt = 0.02;

    auto run_once = [&](bool trace_enabled) {
        RunnerFixture fix(cfg);
        auto runner = fix.make_runner();
        runner.set_trace_enabled(trace_enabled);
        runner.run();
        return std::make_pair(fix.bundle.simulator->history(), runner.trace());
    };

    const auto [history_with_trace, trace] = run_once(true);
    const auto [history_without_trace, no_trace] = run_once(false);

    ASSERT_FALSE(trace.empty());
    EXPECT_TRUE(no_trace.empty());
    ASSERT_EQ(history_with_trace.size(), history_without_trace.size());
    for (std::size_t i = 0; i < history_with_trace.size(); ++i) {
        EXPECT_EQ(history_with_trace[i].t, history_without_trace[i].t);
        EXPECT_EQ(history_with_trace[i].pos_ned,
                  history_without_trace[i].pos_ned);
        EXPECT_EQ(history_with_trace[i].vel_ned,
                  history_without_trace[i].vel_ned);
        EXPECT_EQ(history_with_trace[i].quat,
                  history_without_trace[i].quat);
        EXPECT_EQ(history_with_trace[i].omega_body,
                  history_without_trace[i].omega_body);
        EXPECT_EQ(history_with_trace[i].mass,
                  history_without_trace[i].mass);
    }
}

TEST(ClosedLoopRunner, InertChainMatchesNativeOpenLoopTrajectory) {
    SimConfig cfg;
    cfg.duration = 0.5;
    cfg.history_min_dt = 0.01;

    RunnerFixture open_loop(cfg);
    open_loop.bundle.simulator->run(nullptr);

    RunnerFixture inert_chain(cfg);
    auto runner = inert_chain.make_runner();
    runner.set_trace_enabled(false);
    runner.run();

    const auto& expected = open_loop.bundle.simulator->history();
    const auto& actual = inert_chain.bundle.simulator->history();
    ASSERT_EQ(expected.size(), actual.size());
    for (std::size_t i = 0; i < expected.size(); ++i) {
        EXPECT_EQ(expected[i].t, actual[i].t);
        EXPECT_EQ(expected[i].pos_ned, actual[i].pos_ned);
        EXPECT_EQ(expected[i].vel_ned, actual[i].vel_ned);
        EXPECT_EQ(expected[i].quat, actual[i].quat);
        EXPECT_EQ(expected[i].omega_body, actual[i].omega_body);
        EXPECT_EQ(expected[i].mass, actual[i].mass);
    }
}

TEST(ClosedLoopRunner, RunRecordsAuthoritativeGncTrace) {
    SimConfig cfg;
    cfg.duration = 0.2;
    cfg.history_min_dt = 0.02;
    RunnerFixture fix(cfg);
    auto runner = fix.make_runner();

    runner.run();

    const auto& trace = runner.trace();
    ASSERT_FALSE(trace.empty())
        << "closed-loop command trace must be recorded by the runner itself";
    EXPECT_LE(trace.size(), fix.bundle.simulator->history().size() + 1);

    const auto& first = trace.front();
    EXPECT_EQ(first.tick, 0);
    EXPECT_TRUE(first.nav_fired);
    EXPECT_TRUE(first.guidance_fired);
    EXPECT_TRUE(first.control_fired);
    EXPECT_TRUE(first.allocation_fired);
    EXPECT_FALSE(first.allocator_saturation_available)
        << "allocator paths without an owned verdict must stay unavailable";
    EXPECT_FALSE(first.allocator_saturated);
    EXPECT_TRUE(first.nav_has_actuator_positions);
    EXPECT_EQ(first.nav_actuator_positions.size(), 4);
    EXPECT_TRUE(std::isfinite(first.tick_us));
    EXPECT_GT(first.tick_us, 0.0);

    const auto& last = trace.back();
    for (int i = 0; i < 4; ++i) {
        EXPECT_DOUBLE_EQ(last.actuator_fin_cmd[i],
                         runner.last_actuator_cmd().fin_deflections[i]);
        EXPECT_TRUE(std::isfinite(last.actual_fin_deflections[i]));
    }
    for (int k = 0; k < 3; ++k) {
        EXPECT_TRUE(std::isfinite(last.nav_pos_ned[k]));
        EXPECT_TRUE(std::isfinite(last.control_moment_body[k]));
        EXPECT_TRUE(std::isfinite(last.forces_body[k]));
    }
}

TEST(ClosedLoopRunner, AllocatorSaturationVerdictDoesNotAliasController) {
    SimConfig cfg;
    cfg.duration = 0.05;
    cfg.history_min_dt = 0.0;
    RunnerFixture fix(cfg);
    auto autopilot = std::make_shared<CountingAutopilot>();
    auto allocator = std::make_shared<SaturatingVerdictAllocator>();
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            autopilot, allocator);

    ASSERT_TRUE(runner.step());
    ASSERT_FALSE(runner.trace().empty());
    const auto& sample = runner.trace().back();
    EXPECT_FALSE(sample.control_saturated);
    EXPECT_FALSE(sample.sat_flag);
    EXPECT_TRUE(sample.allocator_saturation_available);
    EXPECT_TRUE(sample.allocator_saturated);
}

TEST(ClosedLoopRunner, DirectFinTraceContainsOnlyConfiguredAuthorityDomain) {
    SimConfig cfg;
    cfg.duration = 0.1;
    cfg.history_min_dt = 0.01;
    RunnerFixture fix(cfg);
    auto guidance = std::make_shared<DirectFinWithRawTwinsGuidance>();
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, guidance,
                            fix.autopilot, fix.allocator);

    ASSERT_TRUE(runner.step());
    ASSERT_FALSE(runner.trace().empty());
    const auto& sample = runner.trace().back();
    EXPECT_TRUE(sample.guidance_has_fin_cmd_direct);
    EXPECT_EQ(sample.guidance_fin_cmd_direct,
              gnc::StoredVec4(0.1, -0.1, 0.1, -0.1));
    EXPECT_FALSE(sample.guidance_has_accel_cmd);
    EXPECT_FALSE(sample.guidance_has_quat_cmd);
    EXPECT_FALSE(sample.guidance_has_alt_setpoint);
    EXPECT_EQ(sample.guidance_accel_cmd_ned, gnc::StoredVec3::Zero());
    EXPECT_EQ(sample.guidance_quat_cmd,
              gnc::StoredVec4(1.0, 0.0, 0.0, 0.0));
    EXPECT_DOUBLE_EQ(sample.guidance_alt_setpoint_m, 0.0);
    EXPECT_DOUBLE_EQ(sample.guidance_alt_datum_m, 0.0);
    EXPECT_DOUBLE_EQ(sample.guidance_air_alt_msl_offset_m, 0.0);
    EXPECT_EQ(runner.last_actuator_cmd().fin_deflections,
              sample.guidance_fin_cmd_direct);
}

TEST(ClosedLoopRunner, DirectFinMissionModeOwnsActuatorTerminalBoundary) {
    RunnerFixture fix;
    auto guidance = std::make_shared<CountingDirectFinGuidance>(
        gnc::MissionMode::Terminal);
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, guidance,
                            fix.autopilot, fix.allocator);

    ASSERT_TRUE(runner.step());
    EXPECT_TRUE(fix.bundle.simulator->actuator_terminal_mode());
}

TEST(ClosedLoopRunner, SeparatedPathRestoresPlantPhaseActuatorBoundary) {
    RunnerFixture fix;
    fix.bundle.simulator->set_direct_fin_actuator_terminal_mode(true);
    auto runner = fix.make_runner();

    ASSERT_TRUE(runner.step());
    EXPECT_FALSE(fix.bundle.simulator->actuator_terminal_mode());
}

TEST(ClosedLoopRunner, IdealGuidanceReferenceBypassesControllerAndActuators) {
    SimConfig cfg;
    cfg.duration = 0.1;
    cfg.history_min_dt = 0.01;
    RunnerFixture fix(cfg);
    auto guidance = std::make_shared<ConstantNormalAccelGuidance>();
    auto autopilot = std::make_shared<CountingAutopilot>();

    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, autopilot, fix.allocator,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        true);

    ASSERT_TRUE(runner.step());
    EXPECT_EQ(guidance->computes, 1);
    EXPECT_EQ(autopilot->computes, 0)
        << "the controller under test must not shape its own reference";
    EXPECT_EQ(runner.control_fires(), 0);
    EXPECT_EQ(runner.allocation_fires(), 0);
    EXPECT_GT(fix.bundle.simulator->snapshot().vel_ned.x(), 0.0)
        << "the ideal plant must realize the guidance normal-acceleration command";

    ASSERT_FALSE(runner.trace().empty());
    EXPECT_TRUE(runner.trace().back().guidance_fired);
    EXPECT_FALSE(runner.trace().back().control_fired);
    EXPECT_FALSE(runner.trace().back().allocation_fired);
}

TEST(ClosedLoopRunner, IdealGuidanceReferencePreservesLaunchAttitudeBeforeRailDeparture) {
    SimConfig cfg;
    cfg.duration = 0.1;
    cfg.history_min_dt = 0.01;
    RunnerFixture fix(cfg);
    const Scalar launch_pitch_rad = Scalar{20.0} * std::acos(Scalar{-1}) /
                                    Scalar{180.0};
    const Vector4 launch_quat(std::cos(launch_pitch_rad / Scalar{2}), 0.0,
                              std::sin(launch_pitch_rad / Scalar{2}), 0.0);
    // Model the ignition-delay transient: gravity has produced a small down
    // velocity, but the vehicle is still constrained by its launch attitude.
    fix.bundle.simulator->initialize(
        Vector3::Zero(), Vector3(0.0, 0.0, 0.1), launch_quat,
        Vector3::Zero());
    auto guidance = std::make_shared<ConstantAttitudeGuidance>(launch_quat);

    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, fix.autopilot,
        fix.allocator, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, true);

    ASSERT_TRUE(runner.step());
    const Vector4 actual_quat = fix.bundle.simulator->snapshot().quat;
    EXPECT_NEAR(std::abs(actual_quat.dot(launch_quat)), 1.0, 1e-12)
        << "sub-rail gravity velocity must not flip the desired reference toward the ground";
}

TEST(ClosedLoopRunner, IdealGuidanceReferenceRejectsFeedbackShapingInputs) {
    RunnerFixture fix;
    EXPECT_THROW(
        ClosedLoopRunner(
            *fix.bundle.simulator, fix.nav, fix.guidance, fix.autopilot,
            fix.allocator, std::nullopt, std::nullopt, std::nullopt,
            std::nullopt, std::nullopt, std::nullopt,
            gnc::AutothrottleConfig{}, std::nullopt, std::nullopt,
            std::nullopt, true),
        std::invalid_argument)
        << "autothrottle would make the desired path depend on a feedback controller";
}

TEST(ClosedLoopRunner, IdealGuidanceReferenceRejectsEmptyDynamicContract) {
    RunnerFixture fix;
    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, fix.guidance, fix.autopilot,
        fix.allocator, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, true);
    EXPECT_THROW((void)runner.step(), std::invalid_argument)
        << "a no-command backend cannot claim an ideal feasibility rollout";
}

TEST(ClosedLoopRunner, IdealGuidanceReferenceUsesDeclaredAccelerationAlternativeForAltitudeSetpoint) {
    RunnerFixture fix;
    auto guidance = std::make_shared<gnc::BoostAltHoldGuidance>();
    auto autopilot = std::make_shared<gnc::PIDCascadeAutopilot>();
    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, autopilot, fix.allocator,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        true);
    EXPECT_NO_THROW((void)runner.step())
        << "the altitude objective has a law-owned acceleration realization";
    ASSERT_FALSE(runner.trace().empty());
    EXPECT_EQ(
        runner.trace().back().guidance_controller_selected_output_domain_mask,
        static_cast<std::uint16_t>(
            gnc::GuidanceOutputDomain::AttitudeQuaternion))
        << "the trace must expose the configured controller input, not the oracle plant channel";
    EXPECT_EQ(
        runner.trace().back().guidance_oracle_realization_output_domain_mask,
        static_cast<std::uint16_t>(gnc::GuidanceOutputDomain::AccelerationNed))
        << "the oracle realization must remain independently observable";
    EXPECT_FALSE(runner.trace().back().control_fired);
    EXPECT_FALSE(runner.trace().back().allocation_fired);
}

// @req SR-SIM-GUI-REF-ORACLE-001
TEST(ClosedLoopRunner, IdealGuidanceReferenceRejectsCompoundDomain) {
    RunnerFixture fix;
    auto guidance = std::make_shared<CompoundAccelAngularGuidance>();
    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, fix.autopilot, fix.allocator,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        true);
    EXPECT_THROW((void)runner.step(), std::invalid_argument)
        << "the ideal plant must not invent a realization for a compound command";
}

TEST(ClosedLoopRunner, NavigationFailureStopsBeforeGuidanceAndPhysics) {
    RunnerFixture fix;
    auto nav = std::make_shared<FailingNavigation>();
    auto guidance = std::make_shared<CountingDirectFinGuidance>();
    ClosedLoopRunner runner(*fix.bundle.simulator, nav, guidance,
                            fix.autopilot, fix.allocator);

    EXPECT_FALSE(runner.step());
    EXPECT_TRUE(runner.navigation_failed());
    EXPECT_EQ(runner.navigation_failure_reason(),
              gnc::NavigationFailureReason::NonFiniteStateOrCovariance);
    EXPECT_EQ(guidance->computes, 0);
    EXPECT_DOUBLE_EQ(fix.bundle.simulator->time(), 0.0);
    ASSERT_EQ(runner.trace().size(), 1u);
    EXPECT_FALSE(runner.trace().front().nav_state_valid);
    EXPECT_EQ(runner.trace().front().nav_health,
              static_cast<int>(gnc::NavigationHealth::Failed));
    EXPECT_FALSE(runner.trace().front().guidance_fired);
    EXPECT_FALSE(runner.trace().front().keep_running);
}

TEST(ClosedLoopRunner, TraceCarriesNavAndControllerDiagnostics) {
    SimConfig cfg;
    cfg.duration = 0.15;
    cfg.history_min_dt = 0.02;
    RunnerFixture fix(cfg);

    auto nav = std::make_shared<gnc::EKF15Navigation>();
    auto guidance = std::make_shared<gnc::BallisticGuidance>();
    auto autopilot = std::make_shared<gnc::PIDCascadeAutopilot>();

    ClosedLoopRunner runner(*fix.bundle.simulator, nav, guidance, autopilot,
                            fix.allocator);
    runner.run();

    const auto& trace = runner.trace();
    ASSERT_FALSE(trace.empty());

    const auto& first = trace.front();
    EXPECT_TRUE(first.nav_has_covariance);
    EXPECT_EQ(first.nav_covariance_rows, 15);
    EXPECT_EQ(first.nav_covariance_cols, 15);
    EXPECT_TRUE(std::isfinite(first.nav_covariance_trace));
    EXPECT_TRUE(first.nav_has_filter_diagnostics);
    EXPECT_TRUE(std::isfinite(first.nav_innovation_norm));
    EXPECT_TRUE(std::isfinite(first.nav_innovation_chi2));
    EXPECT_GE(first.nav_rejections_total, 0);

    EXPECT_EQ(first.control_diag_kind,
              static_cast<int>(gnc::AutopilotDiagnosticKind::PidCascade));
    EXPECT_TRUE(first.control_has_pid_integrators);
    for (int k = 0; k < 3; ++k) {
        EXPECT_TRUE(std::isfinite(first.control_omega_integrator[k]));
        EXPECT_TRUE(std::isfinite(first.control_attitude_integrator[k]));
    }
}

TEST(ClosedLoopRunner, TargetlessConstructorAccepted) {
    RunnerFixture fix;
    // Construct without a target — passthrough guidance ignores it anyway.
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            std::nullopt);
    EXPECT_TRUE(runner.step());
}

TEST(ClosedLoopRunner, WiresSimulatedImuIntoNavigationWhenConfigProvided) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.01;
    RunnerFixture fix(sim_cfg);
    fix.bundle.simulator->initialize(
        Vector3::Zero(),
        Vector3(0.0, 0.0, -50.0),
        Vector4(1.0, 0.0, 0.0, 0.0),
        Vector3(0.11, -0.22, 0.33));

    auto nav = std::make_shared<InspectingNavigation>();
    gnc::NoisyTruthConfig imu_cfg;
    imu_cfg.sig_accel_bias_x = 0.0;
    imu_cfg.sig_accel_bias_y = 0.0;
    imu_cfg.sig_accel_bias_z = 0.0;
    imu_cfg.sig_gyro_bias_x = 0.0;
    imu_cfg.sig_gyro_bias_y = 0.0;
    imu_cfg.sig_gyro_bias_z = 0.0;
    imu_cfg.sig_accel_noise = 0.0;
    imu_cfg.sig_gyro_noise = 0.0;
    imu_cfg.seed = 1234;

    ClosedLoopRunner runner(*fix.bundle.simulator, nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            std::nullopt, imu_cfg);

    ASSERT_TRUE(runner.uses_simulated_imu());
    ASSERT_TRUE(runner.step());
    ASSERT_TRUE(nav->saw_imu);
    EXPECT_EQ(nav->last_sample.status, hal::HalStatus::OK);
    EXPECT_EQ(nav->last_sample.sample_count, 1u);
    EXPECT_EQ(nav->last_sample.timestamp_us, 0u);
    EXPECT_DOUBLE_EQ(nav->last_sample.gyro_rad_s[0], 0.11);
    EXPECT_DOUBLE_EQ(nav->last_sample.gyro_rad_s[1], -0.22);
    EXPECT_DOUBLE_EQ(nav->last_sample.gyro_rad_s[2], 0.33);
    EXPECT_NEAR(nav->last_sample.temperature_c, 15.0, 1e-9);
}

TEST(ClosedLoopRunner, KalmanNavigationReadsWiredImuOncePerPredict) {
    gnc::EKF15Navigation nav;
    CountingImu imu;
    nav.set_imu(&imu);

    gnc::SimSnapshot s;
    s.position = gnc::StoredVec3::Zero();
    s.velocity = gnc::StoredVec3::Zero();
    s.quaternion = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    s.mass = 100.0;
    s.has_accel_body = true;
    s.accel_body = gnc::StoredVec3(0.0, 0.0, -9.80665);

    nav.update(0.0, s);   // bootstrap: no predict, no IMU read
    EXPECT_EQ(imu.reads, 0);
    nav.update(0.01, s);  // first predict: exactly one read
    EXPECT_EQ(imu.reads, 1);
}

// =====================================================================
// Determinism (SR-CTL-TB-001)
// =====================================================================

TEST(ClosedLoopRunner, RepeatedRunWithSameInputsYieldsSameTrajectory) {
    SimConfig cfg;
    cfg.duration = 0.5;
    cfg.history_min_dt = 0.01;

    auto run_once = [&]() {
        RunnerFixture fix(cfg);
        auto runner = fix.make_runner();
        runner.run();
        return fix.bundle.simulator->history();
    };

    const auto h1 = run_once();
    const auto h2 = run_once();

    ASSERT_EQ(h1.size(), h2.size())
        << "history length differs across runs (non-deterministic)";

    for (std::size_t i = 0; i < h1.size(); ++i) {
        // Bit-exact equality check via memcmp-style field-by-field.
        EXPECT_EQ(h1[i].t, h2[i].t) << "t differs at idx " << i;
        for (int k = 0; k < 3; ++k) {
            EXPECT_EQ(h1[i].pos_ned[k], h2[i].pos_ned[k])
                << "pos_ned[" << k << "] differs at idx " << i;
            EXPECT_EQ(h1[i].vel_ned[k], h2[i].vel_ned[k])
                << "vel_ned[" << k << "] differs at idx " << i;
        }
        for (int k = 0; k < 4; ++k) {
            EXPECT_EQ(h1[i].quat[k], h2[i].quat[k])
                << "quat[" << k << "] differs at idx " << i;
            EXPECT_EQ(h1[i].fin_deflections[k], h2[i].fin_deflections[k])
                << "fin_deflections[" << k << "] differs at idx " << i;
        }
        EXPECT_EQ(h1[i].mass, h2[i].mass) << "mass differs at idx " << i;
    }
}

// =====================================================================
// Tick budget (SR-CTL-TB-003)
// =====================================================================

TEST(ClosedLoopRunner, TickBudgetUnder1msAveragedOver200Ticks) {
    SimConfig cfg;
    cfg.dt = 0.001;        // 1 ms — same as flight target
    cfg.duration = 1.0;
    RunnerFixture fix(cfg);
    auto runner = fix.make_runner();

    double sum_us = 0.0;
    int n = 0;
    while (n < 200 && runner.step()) {
        sum_us += runner.last_tick_us();
        ++n;
    }
    ASSERT_GT(n, 0);
    const double avg_us = sum_us / static_cast<double>(n);

    // Loose budget: x86_64 host — passthrough chain should be ≪ 1 ms.
    EXPECT_LT(avg_us, 1000.0)
        << "avg tick took " << avg_us << " µs (budget: 1000 µs)";
}

// =====================================================================
// Diagnostics
// =====================================================================

TEST(ClosedLoopRunner, TickCountIncrementsExactly) {
    RunnerFixture fix;
    auto runner = fix.make_runner();

    EXPECT_EQ(runner.tick_count(), 0);
    runner.step();
    EXPECT_EQ(runner.tick_count(), 1);
    runner.step();
    runner.step();
    EXPECT_EQ(runner.tick_count(), 3);
}

TEST(ClosedLoopRunner, ResetCountersClearsTickAndSatFlag) {
    RunnerFixture fix;
    auto runner = fix.make_runner();

    runner.step();
    runner.step();
    runner.step();
    EXPECT_GE(runner.tick_count(), 3);

    runner.reset_counters();
    EXPECT_EQ(runner.tick_count(), 0);
    EXPECT_EQ(runner.last_tick_us(), 0.0);
    EXPECT_FALSE(runner.sat_flag());
}

// =====================================================================
// Buffer reuse — last_*() accessors expose member buffers
// =====================================================================

TEST(ClosedLoopRunner, LastNavReflectsLatestTick) {
    RunnerFixture fix;
    auto runner = fix.make_runner();
    const double dt = fix.bundle.simulator->config().dt;

    // Before any step, last_nav() is default-constructed (t=0).
    EXPECT_DOUBLE_EQ(runner.last_nav().t, 0.0);

    // Step a few times — at least one tick should have run.
    runner.step();
    runner.step();
    runner.step();

    // step() ordering: reads sim time, calls nav.update(sim.time()),
    // THEN sim.step() advances the clock. So after N steps, nav records
    // the time at which the LAST nav update fired, which is sim.time() − dt.
    EXPECT_GT(runner.last_nav().t, 0.0);
    EXPECT_NEAR(runner.last_nav().t,
                fix.bundle.simulator->time() - dt, 1e-9);
}

TEST(ClosedLoopRunner, LastActuatorCmdMatchesPassthroughZeros) {
    RunnerFixture fix;
    auto runner = fix.make_runner();

    runner.step();

    // Passthrough autopilot → zero moment → ballistic allocator → zero fins.
    const auto& act = runner.last_actuator_cmd();
    for (int i = 0; i < 4; ++i) {
        EXPECT_EQ(act.fin_deflections[i], 0.0);
    }
}

// =====================================================================
// J-GNC-CTRL-START-DELAY (Rule #105) — control-start delay t_ctrl gate
// =====================================================================

// While sim time < t_ctrl the runner must hold guidance/control/allocation
// UN-fired and force the fins neutral; once armed the chain fires and the
// direct-fin command reaches the actuators. Covers the direct-fin path.
TEST(ClosedLoopRunner, ControlStartDelayHoldsChainUnfiredThenArms) {
    RunnerFixture fix;
    auto guidance = std::make_shared<CountingDirectFinGuidance>();
    constexpr Scalar kDelay = 0.3;
    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, fix.autopilot, fix.allocator,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, kDelay);

    bool saw_before = false;
    bool saw_after = false;
    for (int i = 0; i < 200; ++i) {
        const Scalar t_before = fix.bundle.simulator->time();
        const bool armed = t_before >= kDelay;
        if (!runner.step()) break;

        const auto& act = runner.last_actuator_cmd();
        if (!armed) {
            // Chain un-fired: guidance never called, fins stay neutral.
            EXPECT_EQ(guidance->computes, 0);
            for (int k = 0; k < 4; ++k) {
                EXPECT_EQ(act.fin_deflections[k], 0.0);
            }
            saw_before = true;
        } else {
            saw_after = true;
        }
        if (t_before > 0.5) break;
    }

    EXPECT_TRUE(saw_before);            // observed ticks inside the delay window
    EXPECT_TRUE(saw_after);             // observed ticks after arming
    EXPECT_GT(guidance->computes, 0);   // guidance fired only after t_ctrl
    // After arming, the direct-fin command drives the fins.
    EXPECT_DOUBLE_EQ(runner.last_actuator_cmd().fin_deflections[0], 0.1);
}

// A zero (default) delay must arm control from t=0 — guidance fires on the
// very first tick (bit-exact legacy, Rule #20).
TEST(ClosedLoopRunner, ControlStartDelayZeroArmsImmediately) {
    RunnerFixture fix;
    auto guidance = std::make_shared<CountingDirectFinGuidance>();
    ClosedLoopRunner runner(
        *fix.bundle.simulator, fix.nav, guidance, fix.autopilot, fix.allocator,
        std::nullopt, std::nullopt, std::nullopt, std::nullopt, std::nullopt,
        std::nullopt, std::nullopt, std::nullopt, /*control_start_delay_s=*/0.0);

    runner.step();
    EXPECT_GT(guidance->computes, 0);
    EXPECT_DOUBLE_EQ(runner.last_actuator_cmd().fin_deflections[0], 0.1);
}


// =====================================================================
// Snapshot conversion — gnc::SimSnapshot mirrors sim::SimSnapshot fields
// =====================================================================

TEST(ClosedLoopRunner, ToGncSnapshotPreservesPositionVelocityQuat) {
    SimSnapshot s;
    s.pos_ned = Vector3(1.0, 2.0, -3.0);
    s.vel_ned = Vector3(0.5, -0.25, -10.0);
    s.quat = Vector4(0.7071, 0.0, 0.7071, 0.0);
    s.omega_body = Vector3(0.1, -0.2, 0.05);
    s.mass = 130.0;
    s.thrust = 1500.0;
    s.fin_deflections = Vector4(0.01, -0.01, 0.02, -0.02);
    s.altitude = 250.0;

    const auto g = to_gnc_snapshot(s);

    EXPECT_DOUBLE_EQ(g.position[0], 1.0);
    EXPECT_DOUBLE_EQ(g.position[1], 2.0);
    EXPECT_DOUBLE_EQ(g.position[2], -3.0);
    EXPECT_DOUBLE_EQ(g.velocity[2], -10.0);
    EXPECT_NEAR(g.quaternion[0], 0.7071, 1e-9);
    EXPECT_NEAR(g.quaternion[2], 0.7071, 1e-9);
    EXPECT_DOUBLE_EQ(g.angular_velocity[0], 0.1);
    EXPECT_DOUBLE_EQ(g.mass, 130.0);
    EXPECT_DOUBLE_EQ(g.thrust, 1500.0);
    EXPECT_TRUE(g.has_actuator_positions);
    EXPECT_DOUBLE_EQ(g.actuator_positions[2], 0.02);
    EXPECT_TRUE(g.has_altitude_km);
    EXPECT_NEAR(g.altitude_km, 0.25, 1e-12);
}

TEST(ClosedLoopRunner, ToGncSnapshotUsesMslAltitudeInEcefMode) {
    SimSnapshot s;
    s.altitude = 250.0;
    s.geodetic_altitude_m = 2290.0;
    s.altitude_msl_m = 2250.0;
    s.ground_clearance_m = 2509.0;
    s.has_geodetic_altitude = true;
    s.has_altitude_msl = true;

    const auto g = to_gnc_snapshot(s);

    EXPECT_TRUE(g.has_altitude_km);
    EXPECT_NEAR(g.altitude_km, 2.25, 1e-12);
    EXPECT_NEAR(g.baro_altitude_offset_m, -2000.0, 1e-12);
    EXPECT_NEAR(
        g.altitude_km * 1000.0 + g.baro_altitude_offset_m,
        s.altitude,
        1e-12);
}

TEST(ClosedLoopRunner, ToGncSnapshotKeepsZeroBarometerOffsetInFlatNed) {
    SimSnapshot s;
    s.altitude = 250.0;
    s.altitude_msl_m = 2250.0;
    s.has_altitude_msl = false;

    const auto g = to_gnc_snapshot(s);

    EXPECT_TRUE(g.has_altitude_km);
    EXPECT_NEAR(g.altitude_km, 0.25, 1e-12);
    EXPECT_DOUBLE_EQ(g.baro_altitude_offset_m, 0.0);
}

// =====================================================================
// J-R7.6.6 regression — accel_body derived from forces_body / mass
// =====================================================================
//
// Before the fix (closed_loop_runner.hpp:61 hard-coded false), the
// three-loop autopilot's inner acceleration loop ran open-loop because
// nav.has_accel_body was always false. These tests pin the fix:
//
//   1. Happy path           — accel_body = forces_body / mass.
//   2. Mass-collapse        — mass ≤ 1e-9 → has_accel_body=false + zero
//                             vector (NOT NaN — Rule #12 isfinite guard).
//   3. Sign / magnitude     — non-trivial 3-vector survives the conversion.
//   4. Idempotence          — repeated calls produce identical output.
//
// @req SR-CTL-TB-001 SR-CTL-TB-004

TEST(ClosedLoopRunner, AccelBodyDerivedFromForcesAndMassHappyPath) {
    SimSnapshot s;
    s.mass = 100.0;
    s.forces_body = Vector3(0.0, 0.0, -981.0);  // 1 g downward in body z

    const auto g = to_gnc_snapshot(s);

    ASSERT_TRUE(g.has_accel_body)
        << "J-R7.6.6 regression: has_accel_body must be true when mass > 0";
    EXPECT_DOUBLE_EQ(g.accel_body[0], 0.0);
    EXPECT_DOUBLE_EQ(g.accel_body[1], 0.0);
    EXPECT_DOUBLE_EQ(g.accel_body[2], -9.81);
}

TEST(ClosedLoopRunner, ExplicitExecutedSpecificForceOverridesFreeBodyLoads) {
    SimSnapshot s;
    s.mass = 100.0;
    s.forces_body = Vector3(50000.0, 0.0, 0.0);
    s.executed_specific_force_body_m_s2 = Vector3(-1.0, 2.0, -9.5);
    s.has_executed_specific_force_body = true;

    const auto g = to_gnc_snapshot(s);

    ASSERT_TRUE(g.has_accel_body);
    EXPECT_DOUBLE_EQ(g.accel_body[0], -1.0);
    EXPECT_DOUBLE_EQ(g.accel_body[1], 2.0);
    EXPECT_DOUBLE_EQ(g.accel_body[2], -9.5);
}

TEST(ClosedLoopRunner, NonFiniteExecutedSpecificForceFallsBackSafely) {
    SimSnapshot s;
    s.mass = 50.0;
    s.forces_body = Vector3(100.0, -50.0, 25.0);
    s.executed_specific_force_body_m_s2 =
        Vector3(std::numeric_limits<double>::quiet_NaN(), 0.0, 0.0);
    s.has_executed_specific_force_body = true;

    const auto g = to_gnc_snapshot(s);

    ASSERT_TRUE(g.has_accel_body);
    EXPECT_DOUBLE_EQ(g.accel_body[0], 2.0);
    EXPECT_DOUBLE_EQ(g.accel_body[1], -1.0);
    EXPECT_DOUBLE_EQ(g.accel_body[2], 0.5);
}

TEST(ClosedLoopRunner, AccelBodyAdversarialZeroMassDoesNotProduceNaN) {
    SimSnapshot s;
    s.mass = 0.0;  // Unphysical — mass-flow bug or uninitialised snap
    s.forces_body = Vector3(100.0, -50.0, 200.0);

    const auto g = to_gnc_snapshot(s);

    EXPECT_FALSE(g.has_accel_body)
        << "Rule #12: zero mass must NOT produce a 'valid' accel sample";
    for (int k = 0; k < 3; ++k) {
        EXPECT_TRUE(std::isfinite(g.accel_body[k]))
            << "accel_body[" << k << "] became " << g.accel_body[k]
            << " — Rule #12 isfinite invariant violated";
        EXPECT_EQ(g.accel_body[k], 0.0)
            << "fallback path must zero the vector, not leak garbage";
    }
}

TEST(ClosedLoopRunner, AccelBodyAdversarialSubMassFloorTreatedAsZero) {
    SimSnapshot s;
    s.mass = 1e-12;  // Below floor 1e-9
    s.forces_body = Vector3(1.0, 1.0, 1.0);

    const auto g = to_gnc_snapshot(s);

    EXPECT_FALSE(g.has_accel_body)
        << "mass below floor must trip the fallback path";
}

TEST(ClosedLoopRunner, AccelBodyNonTrivialVectorRoundTrips) {
    SimSnapshot s;
    s.mass = 50.0;
    s.forces_body = Vector3(123.5, -456.25, 789.0625);

    const auto g = to_gnc_snapshot(s);

    ASSERT_TRUE(g.has_accel_body);
    EXPECT_NEAR(g.accel_body[0],  123.5    / 50.0, 1e-12);
    EXPECT_NEAR(g.accel_body[1], -456.25   / 50.0, 1e-12);
    EXPECT_NEAR(g.accel_body[2],  789.0625 / 50.0, 1e-12);
}

TEST(ClosedLoopRunner, AccelBodyIdempotentAcrossRepeatedCalls) {
    SimSnapshot s;
    s.mass = 130.0;
    s.forces_body = Vector3(10.0, 20.0, -300.0);

    const auto g1 = to_gnc_snapshot(s);
    const auto g2 = to_gnc_snapshot(s);

    EXPECT_EQ(g1.has_accel_body, g2.has_accel_body);
    for (int k = 0; k < 3; ++k) {
        EXPECT_EQ(g1.accel_body[k], g2.accel_body[k]);
    }
}

// =====================================================================
// J-R7.6.6 integration — TruthNavigation propagates accel_body to NavState
// =====================================================================
//
// End-to-end proof that the fix flows through the chain that downstream
// autopilots (three-loop, LQR, NMPC, INDI) consume. Before the fix,
// nav.has_accel_body was always false on the ClosedLoopRunner path; the
// three-loop's `if (nav.has_accel_body)` guard at three_loop_autopilot.cpp
// :72 always fell through to zero, silently producing open-loop control.

TEST(ClosedLoopRunner, NavStatePropagatesAccelBodyAfterStep) {
    RunnerFixture fix;
    auto runner = fix.make_runner();

    // Pre-fix expectation was: runner.last_nav().has_accel_body == false.
    // Post-fix expectation: as soon as the simulator has computed any
    // forces (post first integration step), accel_body is finite + the
    // flag is true.
    runner.step();  // one full nav → guidance → autopilot → alloc → sim
    runner.step();  // second step ensures forces_body is non-default

    const auto& ns = runner.last_nav();
    EXPECT_TRUE(ns.has_accel_body)
        << "J-R7.6.6 regression: NavState must carry accel_body after the "
        << "snapshot conversion fix — otherwise three-loop autopilot loses "
        << "its inner-loop feedback.";

    for (int k = 0; k < 3; ++k) {
        EXPECT_TRUE(std::isfinite(ns.accel_body[k]))
            << "accel_body[" << k << "] = " << ns.accel_body[k]
            << " — Rule #12 violation";
    }
}

// =====================================================================
// J-R7.9.4 — sensor fault injection (Rule #12 adversarial / Rule #16 reach)
// =====================================================================

namespace {
// Records the per-tick aiding flags + quaternion the nav backend sees, so a
// test can assert the runner's fault injection actually altered what the
// estimator fuses (Rule #16 runtime-reach evidence — not a mock).
class RecordingNavigation : public gnc::NavigationBackend {
public:
    bool consumes_gps_aiding() const noexcept override { return true; }

    gnc::NavState update(Scalar t, const gnc::SimSnapshot& s) override {
        times.push_back(t);
        gps_available.push_back(s.gps_available);
        mag_available.push_back(s.mag_available);
        quat_z.push_back(s.quaternion[3]);
        gnc::NavState ns;
        ns.t = t;
        ns.pos_ned = s.position;
        ns.vel_ned = s.velocity;
        ns.quat = s.quaternion;
        ns.omega_body = s.angular_velocity;
        ns.mass = s.mass;
        ns.thrust = s.thrust;
        ns.alt = -ns.pos_ned(2);
        return ns;
    }
    std::vector<Scalar> times;
    std::vector<bool> gps_available;
    std::vector<bool> mag_available;
    std::vector<Scalar> quat_z;
};

ClosedLoopRunner make_runner_with_faults(
    RunnerFixture& fix,
    std::shared_ptr<gnc::NavigationBackend> nav,
    std::optional<SensorFaultInjection> faults) {
    return ClosedLoopRunner(*fix.bundle.simulator, std::move(nav), fix.guidance,
                            fix.autopilot, fix.allocator, std::nullopt,
                            std::nullopt, std::nullopt, std::nullopt,
                            std::nullopt, std::move(faults));
}
}  // namespace

TEST(ClosedLoopRunnerFault, GpsDropoutSuppressesAidingInWindow) {
    SimConfig cfg;
    cfg.dt = 0.01;
    RunnerFixture fix(cfg);
    auto nav = std::make_shared<RecordingNavigation>();
    SensorFaultInjection f;
    f.gps_dropout.enabled = true;
    f.gps_dropout.t_start_s = 0.05;
    f.gps_dropout.t_end_s = 0.10;
    auto runner = make_runner_with_faults(fix, nav, f);

    for (int i = 0; i < 20; ++i) runner.step();

    EXPECT_TRUE(runner.uses_sensor_faults());
    ASSERT_FALSE(nav->times.empty());
    bool saw_drop = false, saw_on = false;
    for (size_t k = 0; k < nav->times.size(); ++k) {
        const Scalar t = nav->times[k];
        const bool in_window = (t >= 0.05 && t <= 0.10);
        EXPECT_EQ(nav->gps_available[k], !in_window) << "tick t=" << t;
        if (in_window) saw_drop = true;
        else saw_on = true;
    }
    EXPECT_TRUE(saw_drop);  // the dropout window was actually exercised
    EXPECT_TRUE(saw_on);    // GPS restored outside the window
    EXPECT_GT(runner.gps_dropout_window_ticks(), 0u);
    EXPECT_EQ(runner.gps_dropout_changed_ticks(),
              runner.gps_dropout_window_ticks());
    EXPECT_EQ(runner.gps_dropout_consumed_nav_updates(),
              runner.gps_dropout_changed_ticks());
}

TEST(ClosedLoopRunnerSensorPhaseMask, BoostGpsOffSuppressesAiding) {
    SimConfig cfg;
    cfg.dt = 0.01;
    RunnerFixture fix(cfg);
    auto nav = std::make_shared<RecordingNavigation>();
    SensorPhaseMask mask;
    mask.boost.gps = false;
    mask.boost.baro = true;
    mask.boost.mag = true;
    auto runner = ClosedLoopRunner(*fix.bundle.simulator, nav, fix.guidance,
                                   fix.autopilot, fix.allocator, std::nullopt,
                                   std::nullopt, std::nullopt, std::nullopt,
                                   mask);

    for (int i = 0; i < 20; ++i) runner.step();

    ASSERT_FALSE(nav->times.empty());
    for (size_t k = 0; k < nav->times.size(); ++k) {
        EXPECT_FALSE(nav->gps_available[k])
            << "boost tick t=" << nav->times[k]
            << " should apply the per-phase GPS-off mask";
    }
}

TEST(ClosedLoopRunnerFault, MagAnomalyRotatesQuaternionHeadingAfterStart) {
    SimConfig cfg;
    cfg.dt = 0.01;
    RunnerFixture fix(cfg);
    auto nav = std::make_shared<RecordingNavigation>();
    SensorFaultInjection f;
    f.mag_anomaly.enabled = true;
    f.mag_anomaly.t_start_s = 0.05;
    f.mag_anomaly.magnitude_deg = 30.0;
    auto runner = make_runner_with_faults(fix, nav, f);

    for (int i = 0; i < 12; ++i) runner.step();

    // Lift-off attitude is identity (quat z ≈ 0) before the anomaly. After t0
    // the quaternion the mag synthesis reads carries the +15° half-angle z-term
    // (sin(15°) ≈ 0.2588) of the yaw bias about NED-Down.
    const Scalar expected_z = std::sin(15.0 * 0.017453292519943295);
    ASSERT_FALSE(nav->times.empty());
    for (size_t k = 0; k < nav->times.size(); ++k) {
        if (nav->times[k] < 0.05) {
            EXPECT_NEAR(nav->quat_z[k], 0.0, 1e-9) << "pre-anomaly tick";
        } else {
            EXPECT_NEAR(nav->quat_z[k], expected_z, 1e-6) << "post-anomaly tick";
        }
    }
}

TEST(ClosedLoopRunnerFault, DisabledFaultsAreBitExactWithNoFaultPath) {
    SimConfig cfg;
    cfg.dt = 0.01;
    // Path A: nullopt faults (legacy path).
    RunnerFixture fa(cfg);
    auto nav_a = std::make_shared<RecordingNavigation>();
    auto runner_a = make_runner_with_faults(fa, nav_a, std::nullopt);
    for (int i = 0; i < 30; ++i) runner_a.step();
    // Path B: present-but-all-disabled faults.
    RunnerFixture fb(cfg);
    auto nav_b = std::make_shared<RecordingNavigation>();
    auto runner_b = make_runner_with_faults(fb, nav_b, SensorFaultInjection{});
    for (int i = 0; i < 30; ++i) runner_b.step();

    ASSERT_EQ(nav_a->times.size(), nav_b->times.size());
    for (size_t k = 0; k < nav_a->times.size(); ++k) {
        EXPECT_EQ(nav_a->gps_available[k], nav_b->gps_available[k]);
        EXPECT_DOUBLE_EQ(nav_a->quat_z[k], nav_b->quat_z[k]);
    }
    EXPECT_FALSE(runner_b.uses_sensor_faults());  // none enabled
}
