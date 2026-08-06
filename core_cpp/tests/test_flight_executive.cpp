// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-RT-FLIGHT-TASKS-001 SR-TIM-003 SR-PER-005

#include <gtest/gtest.h>

#include "jihad/gnc/flight_executive.hpp"

#include <optional>
#include <vector>

namespace {

namespace dynamics = jihad::dynamics;
namespace gnc = jihad::gnc;
using jihad::Scalar;

class ExecutiveGuidance final : public gnc::GuidanceLaw {
public:
  explicit ExecutiveGuidance(std::vector<int> &order) : order_(order) {}

  gnc::GuidanceCmd compute(const gnc::NavState &,
                           const std::optional<gnc::TargetState> &,
                           int) override {
    order_.push_back(1);
    ++calls;
    gnc::GuidanceCmd command;
    command.quat_cmd = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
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

  std::vector<int> &order_;
  int calls = 0;
};

class ExecutiveAutopilot final : public gnc::AutopilotBackend {
public:
  explicit ExecutiveAutopilot(std::vector<int> &order) : order_(order) {}

  gnc::ControlCmd compute(const gnc::NavState &, const gnc::GuidanceCmd &,
                          int) override {
    order_.push_back(2);
    ++calls;
    gnc::ControlCmd command;
    command.moment_body = gnc::StoredVec3(1.0, 2.0, 3.0);
    return command;
  }

  gnc::AutopilotGuidanceInputContract
  guidance_input_contract(int) const noexcept override {
    gnc::AutopilotGuidanceInputContract contract;
    contract.accepted_domains = gnc::GuidanceOutputDomain::AttitudeQuaternion;
    contract.alternative_priority[0] =
        gnc::GuidanceOutputDomain::AttitudeQuaternion;
    contract.alternative_priority_count = 1u;
    return contract;
  }

  std::vector<int> &order_;
  int calls = 0;
};

class ExecutiveAllocator final : public gnc::ActuatorAllocator {
public:
  explicit ExecutiveAllocator(std::vector<int> &order) : order_(order) {}

  gnc::ActuatorCmd allocate(const gnc::ControlCmd &,
                            const gnc::NavState &) override {
    order_.push_back(3);
    ++calls;
    gnc::ActuatorCmd command;
    command.fin_deflections = gnc::StoredVec4(0.1, -0.2, 0.3, -0.4);
    return command;
  }

  std::vector<int> &order_;
  int calls = 0;
};

gnc::FlightExecutiveConfig config() {
  return gnc::make_flight_executive_config_from_rates(1000.0, 100.0, 250.0,
                                                      250.0);
}

gnc::NavState
nav(Scalar time_s = 1.0,
    dynamics::FlightPhase phase = dynamics::FlightPhase::PoweredAscent) {
  gnc::NavState state;
  state.t = time_s;
  state.flight_phase = static_cast<int>(phase);
  state.quat = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
  return state;
}

gnc::FlightInputFrame input_for(const gnc::NavState &state,
                                std::uint32_t generation = 7u,
                                std::uint32_t phase_epoch = 3u) {
  gnc::FlightInputFrame input;
  input.navigation = &state;
  input.navigation_sample_time_s = state.t;
  input.navigation_generation = generation;
  input.navigation_generation_valid = true;
  input.phase.phase = static_cast<dynamics::FlightPhase>(state.flight_phase);
  input.phase.phase_start_time_s = 0.5;
  input.phase.phase_epoch = phase_epoch;
  input.phase.valid = true;
  input.valid = true;
  return input;
}

gnc::FlightCycleContext all_due(Scalar time_s = 1.0) {
  gnc::FlightCycleContext cycle;
  cycle.monotonic_time_s = time_s;
  cycle.cycle_index = 42u;
  cycle.boot_epoch = 9u;
  cycle.boot_epoch_valid = true;
  cycle.guidance_due = true;
  cycle.control_due = true;
  cycle.allocation_due = true;
  return cycle;
}

TEST(FlightExecutive, ExecutesOneCanonicalTransactionAndStampsOutput) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();

  const auto result = executive.execute(input_for(state), all_due(), output);

  ASSERT_TRUE(result.ok());
  EXPECT_TRUE(result.guidance_executed);
  EXPECT_TRUE(result.pipeline.controller_executed);
  EXPECT_TRUE(result.pipeline.allocator_executed);
  EXPECT_EQ(order, (std::vector<int>{1, 2, 3}));
  EXPECT_TRUE(output.guidance.valid);
  EXPECT_TRUE(output.guidance_identity.valid);
  EXPECT_TRUE(output.actuator.valid);
  EXPECT_FALSE(output.actuator.neutralized);
  EXPECT_EQ(output.actuator.cycle_index, 42u);
  EXPECT_EQ(output.actuator.boot_epoch, 9u);
  EXPECT_EQ(output.actuator.phase_epoch, 3u);
  EXPECT_EQ(output.actuator.command.fin_deflections,
            gnc::StoredVec4(0.1, -0.2, 0.3, -0.4));
}

TEST(FlightExecutive, AuthorityPolicyGatesGuidanceAndNeutralizesControl) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  auto cfg = config();
  cfg.control_not_before_s = 2.0;
  cfg.gate_guidance_until_control_authorized = true;
  gnc::FlightExecutive executive(guidance, autopilot, allocator, cfg);
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();

  const auto result = executive.execute(input_for(state), all_due(), output);

  EXPECT_TRUE(result.ok());
  EXPECT_FALSE(result.control_authorized);
  EXPECT_TRUE(result.guidance_inhibited);
  EXPECT_TRUE(result.neutralized);
  EXPECT_EQ(guidance.calls, 0);
  EXPECT_EQ(autopilot.calls, 0);
  EXPECT_EQ(allocator.calls, 0);
  EXPECT_TRUE(output.actuator.valid);
  EXPECT_TRUE(output.actuator.neutralized);
  EXPECT_EQ(output.actuator.command.fin_deflections, gnc::StoredVec4::Zero());
}

TEST(FlightExecutive, InvalidOrStaleNavigationFailsClosedBeforeGuidance) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav(1.0);
  gnc::FlightCycleContext cycle = all_due(1.1);

  const auto result = executive.execute(input_for(state), cycle, output);

  EXPECT_EQ(result.status, gnc::FlightExecutiveStatus::StaleNavigation);
  EXPECT_TRUE(result.neutralized);
  EXPECT_EQ(guidance.calls, 0);
  EXPECT_TRUE(output.actuator.neutralized);
}

TEST(FlightExecutive, PhaseIdentityMismatchFailsBeforeAnyFlightStage) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();
  gnc::FlightInputFrame input = input_for(state);
  input.phase.phase = dynamics::FlightPhase::Terminal;

  const auto result = executive.execute(input, all_due(), output);

  EXPECT_EQ(result.status, gnc::FlightExecutiveStatus::PhaseMismatch);
  EXPECT_TRUE(result.neutralized);
  EXPECT_TRUE(order.empty());
}

TEST(FlightExecutive, HeldGuidanceCannotCrossNavigationResetGeneration) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();
  gnc::FlightCycleContext guidance_cycle = all_due();
  guidance_cycle.control_due = false;
  guidance_cycle.allocation_due = false;
  ASSERT_TRUE(
      executive.execute(input_for(state, 1u), guidance_cycle, output).ok());

  gnc::FlightCycleContext control_cycle = all_due(1.001);
  control_cycle.guidance_due = false;
  const auto result =
      executive.execute(input_for(state, 2u), control_cycle, output);

  EXPECT_EQ(result.status,
            gnc::FlightExecutiveStatus::NavigationGenerationMismatch);
  EXPECT_TRUE(result.neutralized);
  EXPECT_EQ(autopilot.calls, 0);
  EXPECT_EQ(allocator.calls, 0);
}

TEST(FlightExecutive, FutureDatedHeldGuidanceFailsClosed) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();
  output.guidance.valid = true;
  output.guidance_identity.valid = true;
  output.guidance_identity.command_time_s = 2.0;
  output.guidance_identity.navigation_generation = 7u;
  output.guidance_identity.navigation_generation_valid = true;
  gnc::FlightCycleContext cycle = all_due();
  cycle.guidance_due = false;

  const auto result = executive.execute(input_for(state), cycle, output);

  EXPECT_EQ(result.status, gnc::FlightExecutiveStatus::StaleGuidance);
  EXPECT_TRUE(result.neutralized);
  EXPECT_EQ(autopilot.calls, 0);
  EXPECT_EQ(allocator.calls, 0);
}

TEST(FlightExecutive, HeldGuidanceCannotCrossBootEpoch) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  const gnc::NavState state = nav();
  gnc::FlightCycleContext guidance_cycle = all_due();
  guidance_cycle.control_due = false;
  guidance_cycle.allocation_due = false;
  ASSERT_TRUE(executive.execute(input_for(state), guidance_cycle, output).ok());

  gnc::FlightCycleContext control_cycle = all_due(1.001);
  control_cycle.guidance_due = false;
  control_cycle.boot_epoch = 10u;
  const auto result =
      executive.execute(input_for(state), control_cycle, output);

  EXPECT_EQ(result.status, gnc::FlightExecutiveStatus::BootEpochMismatch);
  EXPECT_TRUE(result.neutralized);
  EXPECT_EQ(autopilot.calls, 0);
  EXPECT_EQ(allocator.calls, 0);
}

TEST(FlightExecutive, DeadlineMissEmitsStampedNeutralWithoutStageExecution) {
  std::vector<int> order;
  ExecutiveGuidance guidance(order);
  ExecutiveAutopilot autopilot(order);
  ExecutiveAllocator allocator(order);
  gnc::FlightExecutive executive(guidance, autopilot, allocator, config());
  gnc::FlightOutputFrame output;
  output.actuator.command.fin_deflections = gnc::StoredVec4(0.4, 0.4, 0.4, 0.4);
  const gnc::NavState state = nav();
  gnc::FlightCycleContext cycle = all_due();
  cycle.deadline_missed = true;

  const auto result = executive.execute(input_for(state), cycle, output);

  EXPECT_TRUE(result.ok());
  EXPECT_TRUE(result.deadline_missed);
  EXPECT_TRUE(result.neutralized);
  EXPECT_TRUE(order.empty());
  EXPECT_EQ(output.actuator.command.fin_deflections, gnc::StoredVec4::Zero());
}

TEST(FlightExecutive, ConfigurationAndPhaseStatusHaveCommonReadback) {
  const auto cfg = config();
  EXPECT_TRUE(gnc::flight_executive_config_is_valid(cfg));
  EXPECT_DOUBLE_EQ(cfg.navigation_period_s, 0.001);
  EXPECT_DOUBLE_EQ(cfg.guidance_period_s, 0.01);
  EXPECT_FALSE(gnc::flight_executive_config_is_valid(
      gnc::make_flight_executive_config_from_rates(0.0, 100.0, 250.0, 250.0)));

  dynamics::FlightPhaseStatus status;
  status.phase = dynamics::FlightPhase::Burnout;
  status.phase_start_time_s = 4.25;
  status.phase_epoch = 6u;
  status.transition_reason =
      dynamics::FlightPhaseTransitionReason::BurnoutConfirmed;
  const auto frame = gnc::make_flight_phase_frame(status);
  EXPECT_TRUE(frame.valid);
  EXPECT_EQ(frame.phase, dynamics::FlightPhase::Burnout);
  EXPECT_DOUBLE_EQ(frame.phase_start_time_s, 4.25);
  EXPECT_EQ(frame.phase_epoch, 6u);
  EXPECT_EQ(frame.transition_reason,
            dynamics::FlightPhaseTransitionReason::BurnoutConfirmed);
}

TEST(FlightExecutive, IndependentAdaptersProduceIdenticalTransaction) {
  std::vector<int> simulation_order;
  std::vector<int> firmware_order;
  ExecutiveGuidance simulation_guidance(simulation_order);
  ExecutiveAutopilot simulation_autopilot(simulation_order);
  ExecutiveAllocator simulation_allocator(simulation_order);
  ExecutiveGuidance firmware_guidance(firmware_order);
  ExecutiveAutopilot firmware_autopilot(firmware_order);
  ExecutiveAllocator firmware_allocator(firmware_order);
  gnc::FlightExecutive simulation_executive(simulation_guidance,
                                            simulation_autopilot,
                                            simulation_allocator, config());
  gnc::FlightExecutive firmware_executive(firmware_guidance, firmware_autopilot,
                                          firmware_allocator, config());
  gnc::FlightOutputFrame simulation_output;
  gnc::FlightOutputFrame firmware_output;
  const gnc::NavState state = nav();
  const gnc::FlightInputFrame input = input_for(state);
  const gnc::FlightCycleContext cycle = all_due();

  const auto simulation_result =
      simulation_executive.execute(input, cycle, simulation_output);
  const auto firmware_result =
      firmware_executive.execute(input, cycle, firmware_output);

  ASSERT_TRUE(simulation_result.ok());
  ASSERT_TRUE(firmware_result.ok());
  EXPECT_EQ(simulation_order, firmware_order);
  EXPECT_EQ(simulation_output.guidance.command.quat_cmd,
            firmware_output.guidance.command.quat_cmd);
  EXPECT_EQ(simulation_output.control.moment_body,
            firmware_output.control.moment_body);
  EXPECT_EQ(simulation_output.actuator.command.fin_deflections,
            firmware_output.actuator.command.fin_deflections);
  EXPECT_EQ(simulation_output.guidance_identity.command_time_s,
            firmware_output.guidance_identity.command_time_s);
  EXPECT_EQ(simulation_output.actuator.cycle_index,
            firmware_output.actuator.cycle_index);
  EXPECT_EQ(simulation_output.actuator.phase_epoch,
            firmware_output.actuator.phase_epoch);
  EXPECT_EQ(simulation_output.actuator.boot_epoch,
            firmware_output.actuator.boot_epoch);
}

} // namespace
