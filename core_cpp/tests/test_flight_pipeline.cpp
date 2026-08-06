// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-RT-FLIGHT-TASKS-001 SR-PER-005 SR-GUI-REF-CONTRACT-001

#include <gtest/gtest.h>

#include "jihad/gnc/flight_pipeline.hpp"

#include <optional>
#include <vector>

namespace {

namespace gnc = jihad::gnc;
using jihad::Scalar;

class RecordingGuidance final : public gnc::GuidanceLaw {
   public:
    explicit RecordingGuidance(std::vector<int>& order) : order_(order) {}

    gnc::GuidanceCmd compute(
        const gnc::NavState&,
        const std::optional<gnc::TargetState>&,
        int) override {
        order_.push_back(1);
        gnc::GuidanceCmd command;
        command.quat_cmd = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        command.has_quat_cmd = true;
        // A diagnostic/raw twin outside the declared authority is removed by
        // the shared canonicalization stage before either consumer sees it.
        command.accel_cmd_ned = gnc::StoredVec3(1.0, 2.0, 3.0);
        command.has_accel_cmd = true;
        return command;
    }

    gnc::GuidanceExecutionContract execution_contract()
        const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::AttitudeQuaternion,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::AttitudeQuaternion};
    }

   private:
    std::vector<int>& order_;
};

class RecordingAutopilot final : public gnc::AutopilotBackend {
   public:
    explicit RecordingAutopilot(std::vector<int>& order) : order_(order) {}

    gnc::ControlCmd compute(
        const gnc::NavState&, const gnc::GuidanceCmd& command,
        int) override {
        order_.push_back(2);
        last_command = command;
        ++calls;
        gnc::ControlCmd output;
        output.moment_body = gnc::StoredVec3(4.0, 5.0, 6.0);
        if (emit_direct_fin) {
            output.fin_cmd_direct =
                gnc::StoredVec4(0.11, -0.12, 0.13, -0.14);
            output.has_fin_cmd_direct = true;
        }
        return output;
    }

    gnc::AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        gnc::AutopilotGuidanceInputContract contract;
        contract.accepted_domains =
            gnc::GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            gnc::GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    std::vector<int>& order_;
    gnc::GuidanceCmd last_command{};
    int calls = 0;
    bool emit_direct_fin = false;
};

class RecordingAllocator final : public gnc::ActuatorAllocator {
   public:
    explicit RecordingAllocator(std::vector<int>& order) : order_(order) {}

    gnc::ActuatorCmd allocate(
        const gnc::ControlCmd& control,
        const gnc::NavState&) override {
        order_.push_back(3);
        last_control = control;
        ++calls;
        gnc::ActuatorCmd output;
        output.fin_deflections = gnc::StoredVec4(0.01, 0.02, 0.03, 0.04);
        return output;
    }

    std::vector<int>& order_;
    gnc::ControlCmd last_control{};
    int calls = 0;
};

class DirectFinGuidance final : public gnc::GuidanceLaw {
   public:
    gnc::GuidanceCmd compute(
        const gnc::NavState&,
        const std::optional<gnc::TargetState>&,
        int) override {
        ++calls;
        gnc::GuidanceCmd command;
        command.mode = gnc::MissionMode::Terminal;
        command.fin_cmd_direct =
            gnc::StoredVec4(0.21, -0.22, 0.23, -0.24);
        command.has_fin_cmd_direct = true;
        return command;
    }

    gnc::GuidanceExecutionContract execution_contract()
        const noexcept override {
        return {gnc::GuidanceReferenceEpoch::SegmentEntry,
                gnc::GuidancePreactivationPolicy::None,
                gnc::GuidanceResetPolicy::MissionStart,
                gnc::GuidanceOutputDomain::DirectFin,
                gnc::GuidanceInputNavigation,
                gnc::GuidanceOutputComposition::Single,
                gnc::GuidanceOutputDomain::DirectFin};
    }

    int calls = 0;
};

class InvalidContractGuidance final : public gnc::GuidanceLaw {
   public:
    gnc::GuidanceCmd compute(
        const gnc::NavState&,
        const std::optional<gnc::TargetState>&,
        int) override {
        return {};
    }

    gnc::GuidanceOutputDomain active_output_domain()
        const noexcept override {
        return gnc::GuidanceOutputDomain::AccelerationNed |
               gnc::GuidanceOutputDomain::AttitudeQuaternion;
    }
    gnc::GuidanceOutputComposition active_output_composition()
        const noexcept override {
        return gnc::GuidanceOutputComposition::Single;
    }
    gnc::GuidanceOutputDomain active_preferred_output_domain()
        const noexcept override {
        return gnc::GuidanceOutputDomain::AccelerationNed;
    }
};

gnc::NavState nav_state() {
    gnc::NavState nav;
    nav.flight_phase = 5;
    nav.quat = gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    return nav;
}

TEST(FlightPipeline, ExecutesCanonicalStageOrder) {
    std::vector<int> order;
    RecordingGuidance guidance(order);
    RecordingAutopilot autopilot(order);
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;

    EXPECT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::Ok);
    ASSERT_TRUE(frame.valid);
    EXPECT_TRUE(frame.command.has_quat_cmd);
    EXPECT_FALSE(frame.command.has_accel_cmd);

    gnc::ControlCmd control;
    gnc::ActuatorCmd actuator;
    const gnc::FlightPipelineExecution execution = pipeline.run_control(
        nav_state(), frame, true, true, control, actuator);

    EXPECT_TRUE(execution.ok());
    EXPECT_TRUE(execution.controller_executed);
    EXPECT_TRUE(execution.allocator_executed);
    EXPECT_EQ(execution.selected_control_domain,
              gnc::GuidanceOutputDomain::AttitudeQuaternion);
    EXPECT_EQ(order, (std::vector<int>{1, 2, 3}));
    EXPECT_EQ(actuator.fin_deflections,
              gnc::StoredVec4(0.01, 0.02, 0.03, 0.04));
}

TEST(FlightPipeline, GuidanceDirectFinBypassesControllerAndAllocator) {
    std::vector<int> order;
    DirectFinGuidance guidance;
    RecordingAutopilot autopilot(order);
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;
    ASSERT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::Ok);

    gnc::ControlCmd control;
    control.moment_body = gnc::StoredVec3(9.0, 9.0, 9.0);
    control.saturated = true;
    gnc::ActuatorCmd actuator;
    const auto execution = pipeline.run_control(
        nav_state(), frame, true, true, control, actuator);

    EXPECT_TRUE(execution.ok());
    EXPECT_TRUE(execution.guidance_direct_fin);
    EXPECT_FALSE(execution.controller_executed);
    EXPECT_FALSE(execution.allocator_executed);
    EXPECT_EQ(autopilot.calls, 0);
    EXPECT_EQ(allocator.calls, 0);
    EXPECT_EQ(control.moment_body, gnc::StoredVec3::Zero());
    EXPECT_FALSE(control.saturated);
    EXPECT_EQ(actuator.fin_deflections,
              gnc::StoredVec4(0.21, -0.22, 0.23, -0.24));
}

TEST(FlightPipeline, ControllerDirectFinBypassesAllocator) {
    std::vector<int> order;
    RecordingGuidance guidance(order);
    RecordingAutopilot autopilot(order);
    autopilot.emit_direct_fin = true;
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;
    ASSERT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::Ok);

    gnc::ControlCmd control;
    gnc::ActuatorCmd actuator;
    const auto execution = pipeline.run_control(
        nav_state(), frame, true, true, control, actuator);

    EXPECT_TRUE(execution.ok());
    EXPECT_TRUE(execution.controller_executed);
    EXPECT_TRUE(execution.controller_direct_fin);
    EXPECT_FALSE(execution.allocator_executed);
    EXPECT_EQ(allocator.calls, 0);
    EXPECT_EQ(actuator.fin_deflections,
              gnc::StoredVec4(0.11, -0.12, 0.13, -0.14));
}

TEST(FlightPipeline, RetainsCallerOwnedBuffersWhenStagesDoNotFire) {
    std::vector<int> order;
    RecordingGuidance guidance(order);
    RecordingAutopilot autopilot(order);
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;
    ASSERT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::Ok);

    gnc::ControlCmd control;
    control.moment_body = gnc::StoredVec3(7.0, 8.0, 9.0);
    gnc::ActuatorCmd actuator;
    actuator.fin_deflections = gnc::StoredVec4(0.4, 0.3, 0.2, 0.1);
    const auto execution = pipeline.run_control(
        nav_state(), frame, false, false, control, actuator);

    EXPECT_TRUE(execution.ok());
    EXPECT_FALSE(execution.controller_executed);
    EXPECT_FALSE(execution.allocator_executed);
    EXPECT_EQ(control.moment_body, gnc::StoredVec3(7.0, 8.0, 9.0));
    EXPECT_EQ(actuator.fin_deflections,
              gnc::StoredVec4(0.4, 0.3, 0.2, 0.1));
}

TEST(FlightPipeline, CarriesControlAugmentationOutsideGuidanceAuthority) {
    std::vector<int> order;
    RecordingGuidance guidance(order);
    RecordingAutopilot autopilot(order);
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;
    ASSERT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::Ok);

    gnc::ControlCmd control;
    gnc::ActuatorCmd actuator;
    gnc::FlightControlAugmentation augmentation;
    augmentation.thrust_cmd = Scalar{0.75};
    augmentation.has_thrust_cmd = true;
    const auto execution = pipeline.run_control(
        nav_state(), frame, true, true, control, actuator, augmentation);

    EXPECT_TRUE(execution.ok());
    EXPECT_TRUE(autopilot.last_command.has_thrust_cmd);
    EXPECT_DOUBLE_EQ(autopilot.last_command.thrust_cmd, 0.75);
    EXPECT_FALSE(frame.command.has_thrust_cmd);
}

TEST(FlightPipeline, InvalidGuidanceContractFailsClosed) {
    std::vector<int> order;
    InvalidContractGuidance guidance;
    RecordingAutopilot autopilot(order);
    RecordingAllocator allocator(order);
    gnc::FlightPipeline pipeline(guidance, autopilot, allocator);
    gnc::FlightGuidanceFrame frame;
    frame.valid = true;

    EXPECT_EQ(pipeline.run_guidance(nav_state(), std::nullopt, frame),
              gnc::FlightPipelineStatus::InvalidGuidanceContract);
    EXPECT_FALSE(frame.valid);
    EXPECT_STREQ(gnc::flight_pipeline_status_name(
                     gnc::FlightPipelineStatus::InvalidGuidanceContract),
                 "invalid_guidance_contract");
}

}  // namespace
