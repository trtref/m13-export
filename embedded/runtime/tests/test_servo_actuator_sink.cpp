// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-RT-FLIGHT-TASKS-001 SR-HAL-001

#include <gtest/gtest.h>

#include <type_traits>

#include "hal/i_servo.hpp"
#include "jihad/runtime/servo_actuator_sink.hpp"

namespace {

class ScriptedServo final : public jihad::hal::IServo {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::HalStatus
  write(const jihad::hal::ServoCommand &command) override {
    last_command = command;
    ++write_calls;
    return write_status;
  }
  jihad::hal::ServoFeedback read_feedback() override {
    ++feedback_reads;
    return feedback;
  }
  jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
    return kind;
  }
  double min_angle_rad() const override { return -0.5; }
  double max_angle_rad() const override { return 0.5; }
  unsigned num_channels() const override { return channels; }
  const char *name() const override { return "scripted-servo"; }

  jihad::hal::HalStatus write_status{jihad::hal::HalStatus::OK};
  jihad::hal::ServoFeedbackKind kind{jihad::hal::ServoFeedbackKind::Measured};
  jihad::hal::ServoFeedback feedback{};
  jihad::hal::ServoCommand last_command{};
  unsigned channels{4U};
  unsigned write_calls{0U};
  unsigned feedback_reads{0U};
};

static_assert(!std::is_constructible_v<jihad::runtime::ServoActuatorSink,
                                       jihad::hal::IServo *>,
              "ServoActuatorSink must not accept a nullable driver");

TEST(ServoActuatorSink, PropagatesHalFailureAndPreservesLastAcceptedCommand) {
  ScriptedServo servo;
  jihad::runtime::ServoActuatorSink sink(servo);
  jihad::gnc::ActuatorCmd first;
  first.fin_deflections = jihad::Vector4(0.1, 0.2, 0.3, 0.4);
  ASSERT_TRUE(sink.apply(first, 10'000U).accepted());

  servo.write_status = jihad::hal::HalStatus::BUS_ERROR;
  jihad::gnc::ActuatorCmd second;
  second.fin_deflections = jihad::Vector4(-0.1, -0.2, -0.3, -0.4);
  const auto failed = sink.apply(second, 20'000U);

  EXPECT_TRUE(failed.write_attempted);
  EXPECT_FALSE(failed.accepted());
  EXPECT_EQ(failed.status, jihad::hal::HalStatus::BUS_ERROR);
  EXPECT_EQ(sink.write_count(), 2U);
  EXPECT_EQ(sink.successful_write_count(), 1U);
  EXPECT_EQ(sink.failed_write_count(), 1U);
  EXPECT_DOUBLE_EQ(sink.last_angle_rad(0U), -0.1);
  EXPECT_DOUBLE_EQ(sink.last_accepted_angle_rad(0U), 0.1);
  EXPECT_EQ(servo.last_command.timestamp_us, 20'000U);
}

TEST(ServoActuatorSink, HealthPollReturnsMeasuredChannelEvidence) {
  ScriptedServo servo;
  servo.feedback.angle_rad = {0.01, 0.02, 0.03, 0.04};
  servo.feedback.reachable = {true, true, false, true};
  servo.feedback.timestamp_us = 77'000U;
  servo.feedback.status = jihad::hal::HalStatus::OK;
  jihad::runtime::ServoActuatorSink sink(servo);

  const auto health = sink.poll_health();

  EXPECT_TRUE(health.ready);
  EXPECT_EQ(health.feedback_kind, jihad::hal::ServoFeedbackKind::Measured);
  EXPECT_EQ(health.feedback.timestamp_us, 77'000U);
  EXPECT_FALSE(health.feedback.reachable[2]);
  EXPECT_EQ(servo.feedback_reads, 1U);
}

TEST(ServoActuatorSink, WrongChannelCountIsNotReady) {
  ScriptedServo servo;
  servo.channels = 3U;
  jihad::runtime::ServoActuatorSink sink(servo);
  EXPECT_FALSE(sink.ready());
}

TEST(ServoActuatorSink, AppliesSignedHardStopsBeforeHalWrite) {
  ScriptedServo servo;
  jihad::runtime::ServoActuatorLimits limits;
  limits.delta_min_rad = -0.20;
  limits.delta_max_rad = 0.25;
  jihad::runtime::ServoActuatorSink sink(servo, limits);

  jihad::gnc::ActuatorCmd cmd;
  cmd.fin_deflections = jihad::Vector4(-0.50, -0.10, 0.10, 0.50);
  ASSERT_TRUE(sink.apply(cmd, 10'000U).accepted());

  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[0], -0.20);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[1], -0.10);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[2], 0.10);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[3], 0.25);
}

TEST(ServoActuatorSink, AppliesSignedSlewRateBeforeHalWrite) {
  ScriptedServo servo;
  jihad::runtime::ServoActuatorLimits limits;
  limits.rate_max_rad_s = 1.0;
  jihad::runtime::ServoActuatorSink sink(servo, limits);

  jihad::gnc::ActuatorCmd first;
  first.fin_deflections = jihad::Vector4(0.0, 0.0, 0.0, 0.0);
  ASSERT_TRUE(sink.apply(first, 100'000U).accepted());

  jihad::gnc::ActuatorCmd second;
  second.fin_deflections = jihad::Vector4(1.0, -1.0, 0.05, -0.05);
  ASSERT_TRUE(sink.apply(second, 200'000U).accepted());

  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[0], 0.10);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[1], -0.10);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[2], 0.05);
  EXPECT_DOUBLE_EQ(servo.last_command.angle_rad[3], -0.05);
}

} // namespace
