/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-FLIGHT-TASKS-001 SR-TIM-003 SR-PER-005
// CATEGORY: flight_essential

#include "jihad/gnc/flight_executive.hpp"

#include <cmath>

namespace jihad::gnc {

namespace {

bool finite_nonnegative(Scalar value) noexcept {
  return std::isfinite(value) && value >= Scalar{0};
}

bool phase_is_valid(dynamics::FlightPhase phase) noexcept {
  switch (phase) {
  case dynamics::FlightPhase::SafeOnPad:
  case dynamics::FlightPhase::Preflight:
  case dynamics::FlightPhase::Armed:
  case dynamics::FlightPhase::Launch:
  case dynamics::FlightPhase::PoweredAscent:
  case dynamics::FlightPhase::Burnout:
  case dynamics::FlightPhase::CoastAscent:
  case dynamics::FlightPhase::NearSpaceAscent:
  case dynamics::FlightPhase::ExoatmCoast:
  case dynamics::FlightPhase::Apogee:
  case dynamics::FlightPhase::Midcourse:
  case dynamics::FlightPhase::Terminal:
  case dynamics::FlightPhase::ImpactPrep:
  case dynamics::FlightPhase::Impact:
  case dynamics::FlightPhase::MissionComplete:
  case dynamics::FlightPhase::SafeMode:
    return true;
  }
  return false;
}

bool phase_reaches(dynamics::FlightPhase actual,
                   dynamics::FlightPhase minimum) noexcept {
  if (actual == dynamics::FlightPhase::SafeMode ||
      minimum == dynamics::FlightPhase::SafeMode) {
    return actual == minimum;
  }
  return static_cast<int>(actual) >= static_cast<int>(minimum);
}

bool phase_frame_is_valid(const FlightPhaseFrame &phase,
                          Scalar cycle_time_s) noexcept {
  return phase.valid && phase_is_valid(phase.phase) &&
         finite_nonnegative(phase.phase_start_time_s) &&
         phase.phase_start_time_s <= cycle_time_s &&
         std::isfinite(phase.burnout_accel_body_x_m_s2) &&
         finite_nonnegative(phase.burnout_threshold_m_s2);
}

void neutralize_output(const FlightInputFrame &input,
                       const FlightCycleContext &cycle,
                       FlightOutputFrame &output) {
  output.control = ControlCmd{};
  output.actuator.command = ActuatorCmd{};
  output.actuator.command_time_s = cycle.monotonic_time_s;
  output.actuator.navigation_sample_time_s = input.navigation_sample_time_s;
  output.actuator.cycle_index = cycle.cycle_index;
  output.actuator.boot_epoch = cycle.boot_epoch;
  output.actuator.phase_epoch = input.phase.phase_epoch;
  output.actuator.phase = input.phase.phase;
  output.actuator.boot_epoch_valid = cycle.boot_epoch_valid;
  output.actuator.valid = true;
  output.actuator.neutralized = true;
}

FlightExecutiveExecution reject(FlightExecutiveStatus status,
                                const FlightInputFrame &input,
                                const FlightCycleContext &cycle,
                                FlightOutputFrame &output,
                                bool clear_guidance) {
  if (clear_guidance) {
    output.guidance = FlightGuidanceFrame{};
    output.guidance_identity = FlightGuidanceIdentity{};
  }
  neutralize_output(input, cycle, output);
  FlightExecutiveExecution result;
  result.status = status;
  result.neutralized = true;
  result.deadline_missed = cycle.deadline_missed;
  return result;
}

} // namespace

const char *
flight_executive_status_name(FlightExecutiveStatus status) noexcept {
  switch (status) {
  case FlightExecutiveStatus::Ok:
    return "ok";
  case FlightExecutiveStatus::InvalidConfiguration:
    return "invalid_configuration";
  case FlightExecutiveStatus::InvalidCycleContext:
    return "invalid_cycle_context";
  case FlightExecutiveStatus::InvalidInputFrame:
    return "invalid_input_frame";
  case FlightExecutiveStatus::PhaseMismatch:
    return "phase_mismatch";
  case FlightExecutiveStatus::MissingGuidance:
    return "missing_guidance";
  case FlightExecutiveStatus::StaleNavigation:
    return "stale_navigation";
  case FlightExecutiveStatus::StaleGuidance:
    return "stale_guidance";
  case FlightExecutiveStatus::NavigationGenerationMismatch:
    return "navigation_generation_mismatch";
  case FlightExecutiveStatus::GuidancePhaseMismatch:
    return "guidance_phase_mismatch";
  case FlightExecutiveStatus::BootEpochMismatch:
    return "boot_epoch_mismatch";
  case FlightExecutiveStatus::PipelineRejected:
    return "pipeline_rejected";
  }
  return "invalid_status";
}

FlightPhaseFrame
make_flight_phase_frame(const dynamics::FlightPhaseStatus &status) noexcept {
  FlightPhaseFrame frame;
  frame.phase = status.phase;
  frame.phase_start_time_s = status.phase_start_time_s;
  frame.phase_epoch = status.phase_epoch;
  frame.transition_reason = status.transition_reason;
  frame.burnout_evidence = status.burnout_evidence;
  frame.burnout_accel_body_x_m_s2 = status.burnout_accel_body_x_m_s2;
  frame.burnout_threshold_m_s2 = status.burnout_threshold_m_s2;
  frame.valid = true;
  return frame;
}

FlightExecutiveConfig make_flight_executive_config_from_rates(
    Scalar navigation_rate_hz, Scalar guidance_rate_hz, Scalar control_rate_hz,
    Scalar allocation_rate_hz) noexcept {
  FlightExecutiveConfig config;
  if (!std::isfinite(navigation_rate_hz) || navigation_rate_hz <= Scalar{0} ||
      !std::isfinite(guidance_rate_hz) || guidance_rate_hz <= Scalar{0} ||
      !std::isfinite(control_rate_hz) || control_rate_hz <= Scalar{0} ||
      !std::isfinite(allocation_rate_hz) || allocation_rate_hz <= Scalar{0}) {
    return config;
  }
  config.navigation_period_s = Scalar{1} / navigation_rate_hz;
  config.guidance_period_s = Scalar{1} / guidance_rate_hz;
  config.control_period_s = Scalar{1} / control_rate_hz;
  config.allocation_period_s = Scalar{1} / allocation_rate_hz;
  // Three producer periods permit ordinary scheduler phasing while bounding
  // an indefinitely held sample/command after producer starvation.
  config.max_navigation_age_s = Scalar{3} * config.navigation_period_s;
  config.max_guidance_age_s = Scalar{3} * config.guidance_period_s;
  return config;
}

bool flight_executive_config_is_valid(
    const FlightExecutiveConfig &config) noexcept {
  const bool periods_valid = std::isfinite(config.navigation_period_s) &&
                             config.navigation_period_s > Scalar{0} &&
                             std::isfinite(config.guidance_period_s) &&
                             config.guidance_period_s > Scalar{0} &&
                             std::isfinite(config.control_period_s) &&
                             config.control_period_s > Scalar{0} &&
                             std::isfinite(config.allocation_period_s) &&
                             config.allocation_period_s > Scalar{0};
  const bool ages_valid =
      std::isfinite(config.max_navigation_age_s) &&
      config.max_navigation_age_s >= config.navigation_period_s &&
      std::isfinite(config.max_guidance_age_s) &&
      config.max_guidance_age_s >= config.guidance_period_s;
  return periods_valid && ages_valid &&
         finite_nonnegative(config.control_not_before_s) &&
         phase_is_valid(config.minimum_control_phase);
}

FlightExecutiveExecution FlightExecutive::execute(
    const FlightInputFrame &input, const FlightCycleContext &cycle,
    FlightOutputFrame &output, const FlightControlAugmentation &augmentation) {
  if (!flight_executive_config_is_valid(config_)) {
    return reject(FlightExecutiveStatus::InvalidConfiguration, input, cycle,
                  output, true);
  }
  if (!finite_nonnegative(cycle.monotonic_time_s) ||
      !finite_nonnegative(input.navigation_sample_time_s) ||
      cycle.monotonic_time_s < input.navigation_sample_time_s) {
    return reject(FlightExecutiveStatus::InvalidCycleContext, input, cycle,
                  output, true);
  }
  if (!input.valid || input.navigation == nullptr ||
      !phase_frame_is_valid(input.phase, cycle.monotonic_time_s)) {
    return reject(FlightExecutiveStatus::InvalidInputFrame, input, cycle,
                  output, true);
  }
  if (input.navigation->flight_phase != static_cast<int>(input.phase.phase)) {
    return reject(FlightExecutiveStatus::PhaseMismatch, input, cycle, output,
                  true);
  }
  if (cycle.monotonic_time_s - input.navigation_sample_time_s >
      config_.max_navigation_age_s) {
    return reject(FlightExecutiveStatus::StaleNavigation, input, cycle, output,
                  true);
  }

  const bool phase_authorized =
      !config_.enforce_minimum_control_phase ||
      phase_reaches(input.phase.phase, config_.minimum_control_phase);
  const bool time_authorized =
      cycle.monotonic_time_s >= config_.control_not_before_s;
  const bool safe_phase =
      input.phase.phase != dynamics::FlightPhase::SafeMode &&
      input.phase.phase != dynamics::FlightPhase::MissionComplete;
  const bool control_authorized = cycle.external_control_enable &&
                                  phase_authorized && time_authorized &&
                                  safe_phase;

  FlightExecutiveExecution result;
  result.control_authorized = control_authorized;
  result.deadline_missed = cycle.deadline_missed;

  if (cycle.deadline_missed && config_.neutralize_on_deadline_miss) {
    neutralize_output(input, cycle, output);
    result.neutralized = true;
    return result;
  }

  const bool guidance_authorized =
      safe_phase &&
      (!config_.gate_guidance_until_control_authorized || control_authorized);
  if (cycle.guidance_due && guidance_authorized) {
    const std::optional<TargetState> no_target;
    const std::optional<TargetState> &target =
        input.target == nullptr ? no_target : *input.target;
    const FlightPipelineStatus guidance_status =
        pipeline_.run_guidance(*input.navigation, target, output.guidance);
    if (guidance_status != FlightPipelineStatus::Ok) {
      FlightExecutiveExecution rejected = reject(
          FlightExecutiveStatus::PipelineRejected, input, cycle, output, true);
      rejected.pipeline.status = guidance_status;
      return rejected;
    }
    output.guidance_identity.command_time_s = cycle.monotonic_time_s;
    output.guidance_identity.navigation_sample_time_s =
        input.navigation_sample_time_s;
    output.guidance_identity.navigation_generation =
        input.navigation_generation;
    output.guidance_identity.phase_epoch = input.phase.phase_epoch;
    output.guidance_identity.boot_epoch = cycle.boot_epoch;
    output.guidance_identity.navigation_generation_valid =
        input.navigation_generation_valid;
    output.guidance_identity.boot_epoch_valid = cycle.boot_epoch_valid;
    output.guidance_identity.valid = true;
    result.guidance_executed = true;
  } else if (cycle.guidance_due) {
    output.guidance = FlightGuidanceFrame{};
    output.guidance_identity = FlightGuidanceIdentity{};
    result.guidance_inhibited = true;
  }

  const bool downstream_due = cycle.control_due || cycle.allocation_due;
  if (!downstream_due) {
    return result;
  }
  if (!control_authorized) {
    neutralize_output(input, cycle, output);
    result.neutralized = true;
    return result;
  }
  if (!output.guidance.valid || !output.guidance_identity.valid) {
    return reject(FlightExecutiveStatus::MissingGuidance, input, cycle, output,
                  false);
  }
  if (!finite_nonnegative(output.guidance_identity.command_time_s) ||
      output.guidance_identity.command_time_s > cycle.monotonic_time_s ||
      cycle.monotonic_time_s - output.guidance_identity.command_time_s >
          config_.max_guidance_age_s) {
    return reject(FlightExecutiveStatus::StaleGuidance, input, cycle, output,
                  false);
  }
  if (input.navigation_generation_valid &&
      output.guidance_identity.navigation_generation_valid &&
      input.navigation_generation !=
          output.guidance_identity.navigation_generation) {
    return reject(FlightExecutiveStatus::NavigationGenerationMismatch, input,
                  cycle, output, false);
  }
  if (config_.require_guidance_phase_epoch_match &&
      input.phase.phase_epoch != output.guidance_identity.phase_epoch) {
    return reject(FlightExecutiveStatus::GuidancePhaseMismatch, input, cycle,
                  output, false);
  }
  if (cycle.boot_epoch_valid && output.guidance_identity.boot_epoch_valid &&
      cycle.boot_epoch != output.guidance_identity.boot_epoch) {
    return reject(FlightExecutiveStatus::BootEpochMismatch, input, cycle,
                  output, false);
  }

  result.pipeline = pipeline_.run_control(
      *input.navigation, output.guidance, cycle.control_due,
      cycle.allocation_due, output.control, output.actuator.command,
      augmentation);
  if (!result.pipeline.ok()) {
    FlightExecutiveExecution rejected = reject(
        FlightExecutiveStatus::PipelineRejected, input, cycle, output, false);
    rejected.pipeline = result.pipeline;
    return rejected;
  }

  const bool actuator_updated = result.pipeline.allocator_executed ||
                                result.pipeline.guidance_direct_fin ||
                                result.pipeline.controller_direct_fin;
  if (actuator_updated) {
    output.actuator.command_time_s = cycle.monotonic_time_s;
    output.actuator.navigation_sample_time_s = input.navigation_sample_time_s;
    output.actuator.cycle_index = cycle.cycle_index;
    output.actuator.boot_epoch = cycle.boot_epoch;
    output.actuator.phase_epoch = input.phase.phase_epoch;
    output.actuator.phase = input.phase.phase;
    output.actuator.boot_epoch_valid = cycle.boot_epoch_valid;
    output.actuator.valid = true;
    output.actuator.neutralized = false;
  }
  return result;
}

} // namespace jihad::gnc
