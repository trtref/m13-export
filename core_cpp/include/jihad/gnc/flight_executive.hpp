/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-RT-FLIGHT-TASKS-001 SR-TIM-003 SR-PER-005
// CATEGORY: flight_essential

// jihad/gnc/flight_executive.hpp
//
// Shared scheduler-independent transaction for the estimated-navigation to
// actuator-command boundary. Schedulers decide which stages are due and HAL
// adapters provide/consume frames; this executive owns validation, temporal
// authority, phase identity, stage order, zero-order-hold and fail-closed
// output semantics for both simulation and firmware.

#pragma once

#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/gnc/flight_pipeline.hpp"

#include <cstdint>
#include <optional>

namespace jihad::gnc {

enum class FlightExecutiveStatus : std::uint8_t {
  Ok = 0,
  InvalidConfiguration = 1,
  InvalidCycleContext = 2,
  InvalidInputFrame = 3,
  PhaseMismatch = 4,
  MissingGuidance = 5,
  StaleNavigation = 6,
  StaleGuidance = 7,
  NavigationGenerationMismatch = 8,
  GuidancePhaseMismatch = 9,
  BootEpochMismatch = 10,
  PipelineRejected = 11,
};

const char *flight_executive_status_name(FlightExecutiveStatus status) noexcept;

// A sampled phase identity. It is deliberately carried beside NavState rather
// than inferred later: the manager is sampled once at the navigation boundary,
// and all stages consuming that sample see the same phase/epoch/reason.
struct FlightPhaseFrame {
  dynamics::FlightPhase phase = dynamics::FlightPhase::SafeOnPad;
  Scalar phase_start_time_s = Scalar{0};
  std::uint32_t phase_epoch = 0u;
  dynamics::FlightPhaseTransitionReason transition_reason =
      dynamics::FlightPhaseTransitionReason::Initialization;
  dynamics::BurnoutEvidence burnout_evidence = dynamics::BurnoutEvidence::None;
  Scalar burnout_accel_body_x_m_s2 = Scalar{0};
  Scalar burnout_threshold_m_s2 = Scalar{0};
  bool valid = false;
};

FlightPhaseFrame
make_flight_phase_frame(const dynamics::FlightPhaseStatus &status) noexcept;

// Flight input accepts an estimated NavState only. There is intentionally no
// SimSnapshot/plant-truth channel in this flight-essential type (Rule #112).
// Pointers are borrowed for this synchronous call and are never retained.
struct FlightInputFrame {
  const NavState *navigation = nullptr;
  const std::optional<TargetState> *target = nullptr;
  FlightPhaseFrame phase{};
  Scalar navigation_sample_time_s = Scalar{0};
  std::uint32_t navigation_generation = 0u;
  bool navigation_generation_valid = false;
  bool valid = false;
};

// Scheduler output at one deterministic boundary. The scheduler remains an
// adapter; the meaning/order of its decisions is common here.
struct FlightCycleContext {
  Scalar monotonic_time_s = Scalar{0};
  std::uint64_t cycle_index = 0u;
  std::uint32_t boot_epoch = 0u;
  bool boot_epoch_valid = false;
  bool guidance_due = false;
  bool control_due = false;
  bool allocation_due = false;
  bool external_control_enable = true;
  bool deadline_missed = false;
};

// Common effective configuration/readback for both adapters. Periods describe
// the authored scheduler contract; the executive uses the age budgets and
// authority policy while the platform scheduler uses the same rate source.
struct FlightExecutiveConfig {
  Scalar navigation_period_s = Scalar{0};
  Scalar guidance_period_s = Scalar{0};
  Scalar control_period_s = Scalar{0};
  Scalar allocation_period_s = Scalar{0};
  Scalar max_navigation_age_s = Scalar{0};
  Scalar max_guidance_age_s = Scalar{0};
  Scalar control_not_before_s = Scalar{0};
  dynamics::FlightPhase minimum_control_phase = dynamics::FlightPhase::Launch;
  bool enforce_minimum_control_phase = false;
  bool gate_guidance_until_control_authorized = false;
  bool require_guidance_phase_epoch_match = false;
  bool neutralize_on_deadline_miss = true;
};

// Returns an invalid (all-zero period) config when a rate is non-finite or not
// positive. Callers then fail at their normal construction/registration gate.
FlightExecutiveConfig make_flight_executive_config_from_rates(
    Scalar navigation_rate_hz, Scalar guidance_rate_hz, Scalar control_rate_hz,
    Scalar allocation_rate_hz) noexcept;

bool flight_executive_config_is_valid(
    const FlightExecutiveConfig &config) noexcept;

struct FlightGuidanceIdentity {
  Scalar command_time_s = Scalar{0};
  Scalar navigation_sample_time_s = Scalar{0};
  std::uint32_t navigation_generation = 0u;
  std::uint32_t phase_epoch = 0u;
  std::uint32_t boot_epoch = 0u;
  bool navigation_generation_valid = false;
  bool boot_epoch_valid = false;
  bool valid = false;
};

// Terminal command plus the identity needed by a simulator actuator model or
// a physical actuator sink to diagnose age, reset and phase provenance.
struct FlightActuatorFrame {
  ActuatorCmd command{};
  Scalar command_time_s = Scalar{0};
  Scalar navigation_sample_time_s = Scalar{0};
  std::uint64_t cycle_index = 0u;
  std::uint32_t boot_epoch = 0u;
  std::uint32_t phase_epoch = 0u;
  dynamics::FlightPhase phase = dynamics::FlightPhase::SafeOnPad;
  bool boot_epoch_valid = false;
  bool valid = false;
  bool neutralized = true;
};

// Caller-owned held state. A skipped stage retains its field exactly (ZOH),
// while an explicit rejection/deadline/authority gate emits a stamped neutral
// actuator frame instead of silently holding a potentially unsafe command.
struct FlightOutputFrame {
  FlightGuidanceFrame guidance{};
  FlightGuidanceIdentity guidance_identity{};
  ControlCmd control{};
  FlightActuatorFrame actuator{};
};

struct FlightExecutiveExecution {
  FlightExecutiveStatus status = FlightExecutiveStatus::Ok;
  FlightPipelineExecution pipeline{};
  bool guidance_executed = false;
  bool control_authorized = false;
  bool guidance_inhibited = false;
  bool neutralized = false;
  bool deadline_missed = false;

  [[nodiscard]] bool ok() const noexcept {
    return status == FlightExecutiveStatus::Ok;
  }
};

class FlightExecutive {
public:
  FlightExecutive(GuidanceLaw &guidance, AutopilotBackend &autopilot,
                  ActuatorAllocator &allocator,
                  FlightExecutiveConfig config) noexcept
      : pipeline_(guidance, autopilot, allocator), config_(config) {}

  const FlightExecutiveConfig &config() const noexcept { return config_; }

  FlightExecutiveExecution
  execute(const FlightInputFrame &input, const FlightCycleContext &cycle,
          FlightOutputFrame &output,
          const FlightControlAugmentation &augmentation = {});

private:
  FlightPipeline pipeline_;
  FlightExecutiveConfig config_;
};

} // namespace jihad::gnc
