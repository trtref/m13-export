// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_multirate.cpp — J-R7.36.7 (Zarchan Ch.1 Gap #5 closure)
//
// Validates the multi-rate scheduling wiring between RateScheduler and
// ClosedLoopRunner. Pairs with:
//   * test_rate_scheduler.cpp        — RateScheduler arithmetic
//   * test_closed_loop_runner.cpp    — single-rate (legacy) behaviour
//
// What this file proves:
//   1. Without a RateConfig, the runner behaves bit-exactly like the
//      pre-J-R7.36.7 code path (every GNC stage fires every tick) so the
//      ~25 existing closed-loop tests + MCAP replay fixtures keep their
//      bit-exact contracts.
//   2. With the canonical 100/200/1000/1000 Hz config @ dt=0.001, the
//      fire counters after N ticks match the integer strides exactly.
//   3. ZOH semantics: when guidance / autopilot skip a tick, the buffers
//      retain the previous tick's command — downstream stages always
//      consume a valid value.
//   4. Determinism (Rule #20): identical configs produce identical
//      tick-count + fire-count sequences across invocations.
//   5. Adversarial (Rule #12): an invalid RateConfig (non-integer-divisor
//      rate) propagates the RateScheduler ctor error to the runner ctor.
//   6. Tick 0 fires every stage regardless of stride (cold-start
//      invariant from RateScheduler).
//   7. Multi-rate over a single sim tick: when nav rate > sim tick rate
//      it is rejected (RateScheduler catches this), so the runner cannot
//      be configured beyond the simulator's resolution.

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <stdexcept>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/rate_scheduler.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

struct Fixture {
    DefaultSimBundle bundle;
    std::shared_ptr<gnc::TruthNavigation> nav;
    std::shared_ptr<gnc::PassthroughGuidance> guidance;
    std::shared_ptr<gnc::PassthroughAutopilot> autopilot;
    std::shared_ptr<gnc::BallisticPassthroughAllocator> allocator;

    explicit Fixture(SimConfig cfg = {}) : bundle(build_default_simulator(cfg)) {
        nav = std::make_shared<gnc::TruthNavigation>();
        guidance = std::make_shared<gnc::PassthroughGuidance>();
        autopilot = std::make_shared<gnc::PassthroughAutopilot>();
        allocator = std::make_shared<gnc::BallisticPassthroughAllocator>(
            Vector4::Zero());

        bundle.simulator->initialize(
            Vector3::Zero(),
            Vector3(0.0, 0.0, -50.0),
            Vector4(1.0, 0.0, 0.0, 0.0),
            Vector3::Zero());
    }
};

// Tracks how often each GNC stage callable was actually invoked.
class CountingNavigation : public gnc::NavigationBackend {
public:
    int calls = 0;
    gnc::NavState update(Scalar t, const gnc::SimSnapshot& s) override {
        ++calls;
        gnc::NavState ns;
        ns.t = t;
        ns.pos_ned = s.position;
        ns.vel_ned = s.velocity;
        ns.quat = s.quaternion;
        ns.omega_body = s.angular_velocity;
        ns.mass = s.mass;
        ns.thrust = s.thrust;
        return ns;
    }
};

class CountingGuidance : public gnc::GuidanceLaw {
public:
    int calls = 0;
    gnc::GuidanceCmd compute(const gnc::NavState& /*n*/,
                              const std::optional<gnc::TargetState>& /*t*/,
                              int /*phase*/) override {
        ++calls;
        gnc::GuidanceCmd c;
        // Stamp the call counter into accel_cmd_ned[0] so the autopilot +
        // allocator can witness which guidance command they are seeing.
        c.accel_cmd_ned = gnc::StoredVec3(static_cast<Scalar>(calls), 0.0, 0.0);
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
};

class CountingAutopilot : public gnc::AutopilotBackend {
public:
    int calls = 0;
    gnc::ControlCmd compute(const gnc::NavState& /*n*/,
                             const gnc::GuidanceCmd& g,
                             int /*phase*/) override {
        ++calls;
        gnc::ControlCmd c;
        // Forward the guidance accel into moment_body[0] so ZOH semantics
        // are observable: a skipped guidance tick must leave the autopilot
        // reading the previous accel_cmd_ned, not a stale zero.
        c.moment_body = gnc::StoredVec3(g.accel_cmd_ned[0], 0.0, 0.0);
        return c;
    }
    gnc::AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        gnc::AutopilotGuidanceInputContract contract;
        contract.accepted_domains =
            gnc::GuidanceOutputDomain::AccelerationNed;
        contract.alternative_priority[0] =
            gnc::GuidanceOutputDomain::AccelerationNed;
        contract.alternative_priority_count = 1u;
        return contract;
    }
};

class CountingAllocator : public gnc::ActuatorAllocator {
public:
    int calls = 0;
    gnc::ActuatorCmd allocate(const gnc::ControlCmd& c,
                               const gnc::NavState& /*n*/) override {
        ++calls;
        gnc::ActuatorCmd a;
        a.fin_deflections = gnc::StoredVec4(c.moment_body[0], 0, 0, 0);
        return a;
    }
};

// A deterministic two-domain program surrogate used to prove the telemetry
// epoch contract: guidance transfers from acceleration to attitude on tick 1,
// while a slower controller still holds the acceleration command consumed on
// tick 0 until its next firing.  The diagnostics mirror the active program
// contract so the trace contains both epochs explicitly.
class SwitchingDomainGuidance : public gnc::GuidanceLaw {
public:
    int calls = 0;

    gnc::GuidanceCmd compute(const gnc::NavState&,
                             const std::optional<gnc::TargetState>&,
                             int) override {
        ++calls;
        gnc::GuidanceCmd command;
        if (calls == 1) {
            command.accel_cmd_ned = gnc::StoredVec3(1.0, 0.0, 0.0);
            command.has_accel_cmd = true;
        } else {
            command.quat_cmd = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
            command.has_quat_cmd = true;
        }
        return command;
    }

    gnc::GuidanceOutputDomain active_output_domain() const noexcept override {
        return calls <= 1 ? gnc::GuidanceOutputDomain::AccelerationNed
                          : gnc::GuidanceOutputDomain::AttitudeQuaternion;
    }

    gnc::GuidanceOutputComposition active_output_composition()
        const noexcept override {
        return gnc::GuidanceOutputComposition::Single;
    }

    gnc::GuidanceOutputDomain active_preferred_output_domain()
        const noexcept override {
        return active_output_domain();
    }

    gnc::GuidanceDiagnostics diagnostics_snapshot() const noexcept override {
        gnc::GuidanceDiagnostics diagnostics;
        diagnostics.has_program = true;
        diagnostics.program_active_index = calls <= 1 ? 0 : 1;
        diagnostics.program_segment_count = 2;
        diagnostics.program_output_domains_mask =
            static_cast<std::uint16_t>(active_output_domain());
        diagnostics.program_output_composition =
            static_cast<int>(gnc::GuidanceOutputComposition::Single);
        diagnostics.program_reference_output_domain_mask =
            static_cast<std::uint16_t>(active_output_domain());
        return diagnostics;
    }
};

class DualDomainCountingAutopilot : public gnc::AutopilotBackend {
public:
    int calls = 0;

    gnc::ControlCmd compute(const gnc::NavState&,
                            const gnc::GuidanceCmd& command,
                            int) override {
        ++calls;
        gnc::ControlCmd control;
        control.moment_body[0] = command.has_accel_cmd ? 1.0 : 2.0;
        return control;
    }

    gnc::AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        gnc::AutopilotGuidanceInputContract contract;
        contract.accepted_domains =
            gnc::GuidanceOutputDomain::AccelerationNed |
            gnc::GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            gnc::GuidanceOutputDomain::AccelerationNed;
        contract.alternative_priority[1] =
            gnc::GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 2u;
        return contract;
    }
};

}  // namespace

// =====================================================================
// 1. Backward compatibility — no RateConfig → every stage fires every tick.
// =====================================================================
TEST(ClosedLoopMultiRate, LegacyMode_AllStagesFireEveryTick) {
    Fixture fix;
    auto cnav  = std::make_shared<CountingNavigation>();
    auto cgui  = std::make_shared<CountingGuidance>();
    auto caut  = std::make_shared<CountingAutopilot>();
    auto calc  = std::make_shared<CountingAllocator>();

    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc);

    EXPECT_FALSE(runner.multi_rate_enabled());

    for (int i = 0; i < 20; ++i) {
        EXPECT_TRUE(runner.step());
    }

    EXPECT_EQ(cnav->calls, 20);
    EXPECT_EQ(cgui->calls, 20);
    EXPECT_EQ(caut->calls, 20);
    EXPECT_EQ(calc->calls, 20);
    EXPECT_EQ(runner.tick_count(), 20);
    EXPECT_EQ(runner.nav_fires(), 20);
    EXPECT_EQ(runner.guidance_fires(), 20);
    EXPECT_EQ(runner.control_fires(), 20);
    EXPECT_EQ(runner.allocation_fires(), 20);
}

// =====================================================================
// 2. Canonical multi-rate config: 100/200/1000/1000 Hz @ dt=0.001.
//    After 20 ticks: nav fires at strides of 10, guidance at 5,
//    control + allocation every tick. Including tick 0 (cold-start)
//    the counts are: nav 2, guidance 4, control 20, allocation 20.
// =====================================================================
TEST(ClosedLoopMultiRate, CanonicalConfig_Cadences_Match_Strides) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    sim_cfg.duration = 1.0;
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<CountingGuidance>();
    auto caut = std::make_shared<CountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();

    RateConfig rates;  // defaults: nav 100, guidance 200, ctrl 1000, alloc 1000
    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, rates);
    EXPECT_TRUE(runner.multi_rate_enabled());
    ASSERT_NE(runner.rate_scheduler(), nullptr);
    EXPECT_EQ(runner.rate_scheduler()->nav_stride(), 10);
    EXPECT_EQ(runner.rate_scheduler()->guidance_stride(), 5);
    EXPECT_EQ(runner.rate_scheduler()->control_stride(), 1);
    const auto& executive_config = runner.flight_executive_config();
    EXPECT_DOUBLE_EQ(executive_config.navigation_period_s, 0.01);
    EXPECT_DOUBLE_EQ(executive_config.guidance_period_s, 0.005);
    EXPECT_DOUBLE_EQ(executive_config.control_period_s, 0.001);
    EXPECT_DOUBLE_EQ(executive_config.allocation_period_s, 0.001);

    for (int i = 0; i < 20; ++i) {
        EXPECT_TRUE(runner.step());
    }

    // Ticks 0, 10 → nav fires (2 invocations).
    EXPECT_EQ(cnav->calls, 2);
    EXPECT_EQ(runner.nav_fires(), 2);

    // Ticks 0, 5, 10, 15 → guidance fires (4 invocations).
    EXPECT_EQ(cgui->calls, 4);
    EXPECT_EQ(runner.guidance_fires(), 4);

    // Control + allocation: every tick (20 invocations).
    EXPECT_EQ(caut->calls, 20);
    EXPECT_EQ(calc->calls, 20);
    EXPECT_EQ(runner.control_fires(), 20);
    EXPECT_EQ(runner.allocation_fires(), 20);
}

// =====================================================================
// 3. ZOH semantics: when guidance skips a tick, the autopilot must
//    observe the previous guidance command — not a stale zero, not a
//    fresh recompute.
// =====================================================================
TEST(ClosedLoopMultiRate, ZeroOrderHold_AutopilotSeesPreviousGuidanceCmd) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<CountingGuidance>();
    auto caut = std::make_shared<CountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();

    RateConfig rates;
    rates.nav_rate_hz = 1000.0;        // every tick (stride 1)
    rates.guidance_rate_hz = 200.0;    // every 5 ticks (stride 5)
    rates.control_rate_hz = 1000.0;    // every tick
    rates.allocation_rate_hz = 1000.0;
    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, rates);

    // CountingGuidance::compute writes accel = calls (an increasing counter).
    // Autopilot forwards `accel_cmd_body[0]` into `moments_body[0]`.
    // CountingAllocator forwards `moments_body[0]` into `fin_deflections[0]`.
    //
    // After 5 ticks (0..4):
    //   tick 0: guidance fires (1st call → accel=1). All downstream stages
    //           see accel=1 → fin_def=1.
    //   ticks 1..4: guidance skipped → autopilot still reads accel=1.
    //   So fin_def at ticks 0..4 = 1, 1, 1, 1, 1.
    runner.step();  // tick 0
    EXPECT_EQ(cgui->calls, 1);
    Scalar fin_at_0 = runner.last_actuator_cmd().fin_deflections[0];
    EXPECT_NEAR(fin_at_0, 1.0, 1e-12);

    runner.step();  // tick 1 — guidance skipped
    EXPECT_EQ(cgui->calls, 1) << "guidance must NOT have fired on tick 1";
    Scalar fin_at_1 = runner.last_actuator_cmd().fin_deflections[0];
    EXPECT_NEAR(fin_at_1, 1.0, 1e-12)
        << "autopilot did not ZOH the previous guidance command";

    runner.step();  // tick 2 — guidance skipped
    runner.step();  // tick 3 — guidance skipped
    runner.step();  // tick 4 — guidance skipped
    EXPECT_EQ(cgui->calls, 1) << "ticks 1..4: guidance must remain held";

    runner.step();  // tick 5 — guidance fires again
    EXPECT_EQ(cgui->calls, 2);
    Scalar fin_at_5 = runner.last_actuator_cmd().fin_deflections[0];
    EXPECT_NEAR(fin_at_5, 2.0, 1e-12)
        << "guidance refresh on tick 5 should update fin command";
}

// =====================================================================
// 3b. Telemetry ZOH epoch: guidance may transfer authority between two
//     slower control ticks. The selected controller-input domain belongs to
//     the latest control firing, not to every intervening guidance sample.
//     Consumers validate selected-vs-active compatibility only on rows where
//     control_fired is true.
// =====================================================================
TEST(ClosedLoopMultiRate,
     SelectedControllerDomainIsHeldUntilNextControlFire) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    sim_cfg.log_history = true;
    sim_cfg.history_min_dt = 0.0;
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<SwitchingDomainGuidance>();
    auto caut = std::make_shared<DualDomainCountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();

    RateConfig rates;
    rates.nav_rate_hz = 1000.0;
    rates.guidance_rate_hz = 1000.0;
    rates.control_rate_hz = 200.0;      // ticks 0, 5, ...
    rates.allocation_rate_hz = 200.0;
    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, rates);

    ASSERT_TRUE(runner.step());  // tick 0: acceleration + control fire
    ASSERT_FALSE(runner.trace().empty());
    const GncTraceSample first = runner.trace().back();
    EXPECT_DOUBLE_EQ(first.gnc_input_time_s, 0.0);
    EXPECT_DOUBLE_EQ(first.t, sim_cfg.dt);
    EXPECT_TRUE(first.control_fired);
    EXPECT_EQ(first.guidance_program_output_domains_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AccelerationNed));
    EXPECT_EQ(first.guidance_controller_selected_output_domain_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AccelerationNed));

    ASSERT_TRUE(runner.step());  // tick 1: attitude transfer, no control fire
    const GncTraceSample held = runner.trace().back();
    EXPECT_DOUBLE_EQ(held.gnc_input_time_s, sim_cfg.dt);
    EXPECT_DOUBLE_EQ(held.t, Scalar{2} * sim_cfg.dt);
    EXPECT_TRUE(held.guidance_fired);
    EXPECT_FALSE(held.control_fired);
    EXPECT_EQ(held.guidance_program_output_domains_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AttitudeQuaternion));
    // Deliberately outside the new guidance epoch: this records the command
    // the controller is still holding, not a selection it did not execute.
    EXPECT_EQ(held.guidance_controller_selected_output_domain_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AccelerationNed));

    ASSERT_TRUE(runner.step());  // tick 2
    ASSERT_TRUE(runner.step());  // tick 3
    ASSERT_TRUE(runner.step());  // tick 4
    ASSERT_TRUE(runner.step());  // tick 5: next control fire
    const GncTraceSample refreshed = runner.trace().back();
    EXPECT_TRUE(refreshed.control_fired);
    EXPECT_EQ(refreshed.guidance_program_output_domains_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AttitudeQuaternion));
    EXPECT_EQ(refreshed.guidance_controller_selected_output_domain_mask,
              static_cast<std::uint16_t>(
                  gnc::GuidanceOutputDomain::AttitudeQuaternion));
}

// =====================================================================
// 4. Determinism (Rule #20): same config → identical fire counts.
// =====================================================================
TEST(ClosedLoopMultiRate, DeterministicAcrossInvocations) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;

    auto run_once = [&]() {
        Fixture fix(sim_cfg);
        auto cnav = std::make_shared<CountingNavigation>();
        auto cgui = std::make_shared<CountingGuidance>();
        auto caut = std::make_shared<CountingAutopilot>();
        auto calc = std::make_shared<CountingAllocator>();
        RateConfig rates;
        ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                                std::nullopt, std::nullopt, rates);
        for (int i = 0; i < 50; ++i) runner.step();
        return std::array<int, 4>{
            runner.nav_fires(), runner.guidance_fires(),
            runner.control_fires(), runner.allocation_fires()};
    };

    const auto a = run_once();
    const auto b = run_once();
    EXPECT_EQ(a, b)
        << "fire counts diverged across identical runs (Rule #20 violation)";
}

// =====================================================================
// 5. Adversarial (Rule #12): non-integer-divisor rate is rejected at
//    construction time — the runner cannot reach an invalid steady state.
// =====================================================================
TEST(ClosedLoopMultiRate, RejectsNonIntegerDivisorRate) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    Fixture fix(sim_cfg);

    RateConfig bad_rates;
    bad_rates.guidance_rate_hz = 333.0;  // 1000/333 ≈ 3.003 — not integer

    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance,
                         fix.autopilot, fix.allocator,
                         std::nullopt, std::nullopt, bad_rates),
        std::invalid_argument);
}

TEST(ClosedLoopMultiRate, RejectsRateAboveSimulatorTickRate) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;   // 1 kHz simulator tick
    Fixture fix(sim_cfg);

    RateConfig too_fast;
    too_fast.control_rate_hz = 2000.0;   // exceeds sim tick rate

    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance,
                         fix.autopilot, fix.allocator,
                         std::nullopt, std::nullopt, too_fast),
        std::invalid_argument);
}

// =====================================================================
// 6. Cold-start invariant: tick 0 fires every stage regardless of stride.
// =====================================================================
TEST(ClosedLoopMultiRate, ColdStart_AllStagesFireOnTick0) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<CountingGuidance>();
    auto caut = std::make_shared<CountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();

    RateConfig slow_nav;
    slow_nav.nav_rate_hz = 50.0;          // stride 20
    slow_nav.guidance_rate_hz = 50.0;     // stride 20
    slow_nav.control_rate_hz = 100.0;     // stride 10
    slow_nav.allocation_rate_hz = 100.0;  // stride 10
    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, slow_nav);

    runner.step();  // tick 0 — all stages must fire (cold start)
    EXPECT_EQ(cnav->calls, 1) << "nav must fire on tick 0";
    EXPECT_EQ(cgui->calls, 1) << "guidance must fire on tick 0";
    EXPECT_EQ(caut->calls, 1) << "autopilot must fire on tick 0";
    EXPECT_EQ(calc->calls, 1) << "allocator must fire on tick 0";
}

// =====================================================================
// 7. Reset counters: multi-rate fire counters reset alongside tick_.
// =====================================================================
TEST(ClosedLoopMultiRate, ResetCountersZeroesAllFires) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.001;
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<CountingGuidance>();
    auto caut = std::make_shared<CountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();
    RateConfig rates;
    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, rates);
    for (int i = 0; i < 30; ++i) runner.step();

    EXPECT_GT(runner.tick_count(), 0);
    EXPECT_GT(runner.nav_fires(), 0);
    EXPECT_GT(runner.guidance_fires(), 0);

    runner.reset_counters();

    EXPECT_EQ(runner.tick_count(), 0);
    EXPECT_EQ(runner.nav_fires(), 0);
    EXPECT_EQ(runner.guidance_fires(), 0);
    EXPECT_EQ(runner.control_fires(), 0);
    EXPECT_EQ(runner.allocation_fires(), 0);
}

// =====================================================================
// 8. Alternate dt scheduling: at dt=0.005 (200 Hz sim tick), the
//    scheduler must enforce integer-divisor consistency.
//    nav 100 → stride 2, control 200 → stride 1.
// =====================================================================
TEST(ClosedLoopMultiRate, AlternateDt_StridesMatchTickRate) {
    SimConfig sim_cfg;
    sim_cfg.dt = 0.005;  // 200 Hz simulator
    Fixture fix(sim_cfg);

    auto cnav = std::make_shared<CountingNavigation>();
    auto cgui = std::make_shared<CountingGuidance>();
    auto caut = std::make_shared<CountingAutopilot>();
    auto calc = std::make_shared<CountingAllocator>();

    RateConfig rates;
    rates.nav_rate_hz = 100.0;          // stride 2
    rates.guidance_rate_hz = 200.0;     // stride 1
    rates.control_rate_hz = 200.0;
    rates.allocation_rate_hz = 200.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, cnav, cgui, caut, calc,
                            std::nullopt, std::nullopt, rates);
    EXPECT_EQ(runner.rate_scheduler()->nav_stride(), 2);
    EXPECT_EQ(runner.rate_scheduler()->guidance_stride(), 1);

    for (int i = 0; i < 10; ++i) runner.step();

    // Ticks 0, 2, 4, 6, 8 → nav fires (5 invocations).
    EXPECT_EQ(cnav->calls, 5);
    EXPECT_EQ(runner.nav_fires(), 5);
    EXPECT_EQ(cgui->calls, 10);
    EXPECT_EQ(caut->calls, 10);
    EXPECT_EQ(calc->calls, 10);
}
