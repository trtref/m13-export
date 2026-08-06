// SPDX-License-Identifier: Apache-2.0

#include <gtest/gtest.h>

#include "jihad/math/quaternion.hpp"
#include "jihad/sim/legacy_raj_mflag1_replay.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>

namespace {

constexpr jihad::Scalar kDegToRad = 0.017453292519943295;

jihad::sim::LegacyRajMFlag1Config make_config() {
  jihad::sim::LegacyRajMFlag1Config config;
  config.launch_pitch_deg = 60.0;
  config.pitch_schedule = {
      {1.0, 0.0},
      {10.0, -9.0},
      {45.0, -20.0},
  };
  config.control_period_s = 0.01;
  config.control_enable_time_s = 0.5;
  config.burnout_event_time_s = 23.6;
  return config;
}

jihad::sim::LegacyRajMFlag1Input make_input(jihad::Scalar time_s) {
  jihad::sim::LegacyRajMFlag1Input input;
  input.time_s = time_s;
  input.firing_downrange_m = 100.0;
  input.altitude_m = 2275.0;
  input.speed_m_s = 250.0;
  input.pitch_rad = 50.0 * kDegToRad;
  return input;
}

jihad::sim::LegacyRajMFlag1GuidanceConfig make_guidance_config() {
  jihad::sim::LegacyRajMFlag1GuidanceConfig config;
  config.replay = make_config();
  config.firing_azimuth_rad = 0.0;
  return config;
}

jihad::gnc::NavState make_nav(jihad::Scalar time_s) {
  jihad::gnc::NavState nav;
  nav.t = time_s;
  nav.pos_ned = jihad::gnc::StoredVec3(100.0, 0.0, -100.0);
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 0.0);
  nav.quat = jihad::math::euler_to_quaternion(0.0, 50.0 * kDegToRad, 0.0);
  nav.omega_body = jihad::gnc::StoredVec3::Zero();
  nav.accel_body = jihad::gnc::StoredVec3::Zero();
  nav.has_accel_body = true;
  nav.air_data.altitude_msl_m = 2275.0;
  nav.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.valid = true;
  return nav;
}

TEST(LegacyRajMFlag1Replay, RejectsMalformedScheduleAndNonFiniteInput) {
  auto config = make_config();
  config.pitch_schedule[1].time_s = config.pitch_schedule[0].time_s;
  EXPECT_THROW(jihad::sim::LegacyRajMFlag1Replay{config},
               std::invalid_argument);

  jihad::sim::LegacyRajMFlag1Replay replay{make_config()};
  auto input = make_input(1.0);
  input.speed_m_s = std::numeric_limits<jihad::Scalar>::quiet_NaN();
  EXPECT_THROW(replay.step(input), std::invalid_argument);
}

TEST(LegacyRajMFlag1Replay, PreservesLegacyPitchScheduleAndOneToTenSecondRamp) {
  jihad::sim::LegacyRajMFlag1Replay replay{make_config()};

  auto before_first_knot = make_input(0.75);
  const auto before = replay.step(before_first_knot);
  EXPECT_DOUBLE_EQ(before.pitch_command_rad, 60.0 * kDegToRad);
  EXPECT_DOUBLE_EQ(before.pitch_error_rad, 0.0);

  auto mid = make_input(5.5);
  const auto output = replay.step(mid);
  EXPECT_NEAR(output.pitch_command_rad, 55.5 * kDegToRad, 1e-15);
  EXPECT_NEAR(output.pitch_error_rad, (55.5 - 50.0) * kDegToRad * 4.5 / 9.0,
              1e-15);
  EXPECT_NEAR(output.fin_command_rad[0], -output.fin_command_rad[2], 1e-15);
  EXPECT_NEAR(output.fin_command_rad[1], -output.fin_command_rad[3], 1e-15);
}

TEST(LegacyRajMFlag1Replay, ResetBoundaryIsInclusiveAndFilterStartsFromZero) {
  jihad::sim::LegacyRajMFlag1Replay replay{make_config()};
  auto below_reset_edge = make_input(0.49);
  below_reset_edge.firing_downrange_m = 19.9;
  EXPECT_TRUE(replay.step(below_reset_edge).launch_reset_active);

  auto at_reset_edge = make_input(0.5);
  at_reset_edge.firing_downrange_m = 20.0;
  at_reset_edge.body_rates_rad_s = {0.4, 0.8, 1.2};
  const auto reset_output = replay.step(at_reset_edge);
  EXPECT_TRUE(reset_output.launch_reset_active);
  EXPECT_EQ(reset_output.fin_command_rad, (std::array<jihad::Scalar, 4>{}));

  auto next_tick = make_input(0.51);
  next_tick.firing_downrange_m = 20.1;
  next_tick.body_rates_rad_s = {0.4, 0.8, 1.2};
  const auto active_output = replay.step(next_tick);
  EXPECT_FALSE(active_output.launch_reset_active);
  const auto filtered = replay.filtered_body_rates_rad_s();
  EXPECT_DOUBLE_EQ(filtered[0], 0.1);
  EXPECT_DOUBLE_EQ(filtered[1], 0.2);
  EXPECT_DOUBLE_EQ(filtered[2], 0.3);
}

TEST(LegacyRajMFlag1Replay, BurnoutEventIsVisibleOnFollowingControlTick) {
  jihad::sim::LegacyRajMFlag1Replay replay{make_config()};

  const auto two_ticks_before = replay.step(make_input(23.58));
  EXPECT_TRUE(two_ticks_before.stage1_active);
  const auto one_tick_before = replay.step(make_input(23.59));
  EXPECT_TRUE(one_tick_before.stage1_active);
  const auto at_event = replay.step(make_input(23.6));
  EXPECT_TRUE(at_event.stage1_active);

  const auto following_tick = replay.step(make_input(23.61));
  EXPECT_FALSE(following_tick.stage1_active);
  EXPECT_DOUBLE_EQ(following_tick.elevator_command_rad, 0.0);
  EXPECT_EQ(following_tick.fin_command_rad, (std::array<jihad::Scalar, 4>{}));
  const auto two_ticks_after = replay.step(make_input(23.62));
  EXPECT_FALSE(two_ticks_after.stage1_active);
}

TEST(LegacyRajMFlag1Replay, RejectsTimeGoingBackwards) {
  jihad::sim::LegacyRajMFlag1Replay replay{make_config()};
  (void)replay.step(make_input(2.0));
  EXPECT_THROW(replay.step(make_input(1.99)), std::invalid_argument);
}

TEST(LegacyRajMFlag1Guidance, EmitsDirectFinWithDeclaredContract) {
  jihad::sim::LegacyRajMFlag1Guidance guidance{make_guidance_config()};
  const auto command = guidance.compute(make_nav(5.0), std::nullopt, 1);
  EXPECT_TRUE(command.has_fin_cmd_direct);
  EXPECT_EQ(command.mode, jihad::gnc::MissionMode::Boost);
  EXPECT_EQ(guidance.execution_contract().output_domain,
            jihad::gnc::GuidanceOutputDomain::DirectFin);
  EXPECT_NEAR(command.fin_cmd_direct(0), -command.fin_cmd_direct(2), 1e-15);
}

TEST(LegacyRajMFlag1Guidance, ProjectsDownrangeAlongFiringAzimuth) {
  auto config = make_guidance_config();
  config.firing_azimuth_rad = 0.5 * jihad::gnc::kPi;
  jihad::sim::LegacyRajMFlag1Guidance guidance{config};
  auto nav = make_nav(0.5);
  nav.pos_ned = jihad::gnc::StoredVec3(100.0, 19.0, 0.0);

  (void)guidance.compute(nav, std::nullopt, 1);
  EXPECT_TRUE(guidance.last_replay_output().launch_reset_active);
}

TEST(LegacyRajMFlag1Guidance, AirDataAltitudeInfluencesLegacyQ) {
  jihad::sim::LegacyRajMFlag1Guidance low{make_guidance_config()};
  jihad::sim::LegacyRajMFlag1Guidance high{make_guidance_config()};
  auto low_nav = make_nav(5.0);
  auto high_nav = low_nav;
  low_nav.air_data.altitude_msl_m = 0.0;
  high_nav.air_data.altitude_msl_m = 10000.0;

  (void)low.compute(low_nav, std::nullopt, 1);
  (void)high.compute(high_nav, std::nullopt, 1);
  EXPECT_NE(low.last_replay_output().q_v4, high.last_replay_output().q_v4);
}

TEST(LegacyRajMFlag1Guidance, MissingOrTruthAirDataFailsLoud) {
  jihad::sim::LegacyRajMFlag1Guidance guidance{make_guidance_config()};
  auto missing = make_nav(5.0);
  missing.air_data.valid = false;
  EXPECT_THROW(guidance.compute(missing, std::nullopt, 1),
               std::invalid_argument);

  guidance.reset();
  auto truth = make_nav(5.0);
  truth.air_data.source = jihad::gnc::AirDataSource::TruthReferenceVRel;
  EXPECT_THROW(guidance.compute(truth, std::nullopt, 1), std::invalid_argument);

  guidance.reset();
  auto no_accel = make_nav(5.0);
  no_accel.has_accel_body = false;
  EXPECT_THROW(guidance.compute(no_accel, std::nullopt, 1),
               std::invalid_argument);
}

TEST(LegacyRajMFlag1Guidance, NonFiniteNavigationFailsSafeWithoutNaN) {
  jihad::sim::LegacyRajMFlag1Guidance guidance{make_guidance_config()};
  auto nav = make_nav(5.0);
  nav.pos_ned(0) = std::numeric_limits<jihad::Scalar>::quiet_NaN();
  const auto command = guidance.compute(nav, std::nullopt, 1);
  EXPECT_EQ(command.mode, jihad::gnc::MissionMode::Standby);
  EXPECT_FALSE(command.has_fin_cmd_direct);
}

} // namespace
