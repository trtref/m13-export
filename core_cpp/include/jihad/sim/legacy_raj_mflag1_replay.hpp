// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// Exact, design-time replay of the legacy Raj m_flag=1 boost controller.
//
// The declared parity domain is deliberately narrow: the old stage-1 pitch
// schedule, q_v4 gain scheduler, three body-rate filters, stage-1 PID states,
// body/execution-frame rotation, and m_flag=1 fin mixing.  The legacy lateral
// guidance law is outside this component; its already-computed `du_yaw_g`
// signal is an explicit input.  Post-burn stages are intentionally neutral.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/guidance.hpp"

#include <array>
#include <vector>

namespace jihad::sim {

struct LegacyRajPitchKnot {
  Scalar time_s = 0.0;
  Scalar offset_deg = 0.0;
};

struct LegacyRajMFlag1Config {
  Scalar launch_pitch_deg = 0.0;
  std::vector<LegacyRajPitchKnot> pitch_schedule;
  Scalar control_period_s = 0.01;
  Scalar control_enable_time_s = 0.5;
  Scalar burnout_event_time_s = 23.6;
};

struct LegacyRajMFlag1Input {
  Scalar time_s = 0.0;
  Scalar firing_downrange_m = 0.0;
  Scalar altitude_m = 0.0;
  Scalar speed_m_s = 0.0;
  Scalar pitch_rad = 0.0;
  Scalar roll_rad = 0.0;
  // Old Wb ordering: x=roll, y=yaw-axis, z=pitch-axis.
  std::array<Scalar, 3> body_rates_rad_s{};
  // Exact input to the old yaw autopilot after legacy lateral guidance:
  // du_yaw = -ayc + Azb_filter (dimensionless acceleration in g).
  Scalar du_yaw_g = 0.0;
};

struct LegacyRajMFlag1Output {
  Scalar pitch_command_rad = 0.0;
  Scalar pitch_error_rad = 0.0;
  Scalar q_v4 = 0.0;
  Scalar elevator_command_rad = 0.0;
  std::array<Scalar, 4> fin_command_rad{};
  bool launch_reset_active = false;
  bool stage1_active = false;
  bool peak_q_latched = false;
};

class LegacyRajMFlag1Replay {
public:
  explicit LegacyRajMFlag1Replay(LegacyRajMFlag1Config config);

  LegacyRajMFlag1Output step(const LegacyRajMFlag1Input &input);
  void reset() noexcept;

  Scalar q_v4() const noexcept { return q_; }
  bool peak_q_latched() const noexcept { return peak_q_latched_; }
  const std::array<Scalar, 3> &filtered_body_rates_rad_s() const noexcept {
    return filtered_body_rates_rad_s_;
  }

private:
  struct Gains {
    Scalar k_w_roll = 0.0;
    Scalar k_p_roll = 0.0;
    Scalar k_i_roll = 0.0;
    Scalar k_w_yaw = 0.0;
    Scalar k_p_yaw = 0.0;
    Scalar k_i_yaw = 0.0;
    Scalar k_w_pitch = 0.0;
    Scalar k_p_pitch = 0.0;
    Scalar k_i_pitch = 0.0;
  };

  static Scalar clamp(Scalar value, Scalar lower, Scalar upper) noexcept;
  static Scalar positive_ramp(Scalar start_s, Scalar end_s,
                              Scalar time_s) noexcept;
  Scalar scheduled_pitch_command_rad(Scalar time_s) const noexcept;
  void update_dynamic_pressure(const LegacyRajMFlag1Input &input) noexcept;
  void update_stage1_gains(Scalar time_s) noexcept;
  void reset_autopilot_state() noexcept;

  LegacyRajMFlag1Config config_;
  Scalar last_time_s_ = 0.0;
  bool have_last_time_ = false;

  Scalar q_ = 0.0;
  Scalar q_old_raw_ = 0.0;
  int decreasing_q_ticks_ = 0;
  bool peak_q_latched_ = false;

  Gains gains_{};
  Gains gains_at_low_q_{};
  Gains gains_before_peak_q_{};
  Scalar time_before_peak_q_s_ = 0.0;

  std::array<Scalar, 3> filtered_body_rates_rad_s_{};
  Scalar roll_integrator_ = 0.0;
  Scalar yaw_integrator_ = 0.0;
  Scalar yaw_rate_integrator_ = 0.0;
  Scalar pitch_integrator_ = 0.0;
  Scalar pitch_rate_integrator_ = 0.0;
};

struct LegacyRajMFlag1GuidanceConfig {
  LegacyRajMFlag1Config replay;
  Scalar firing_azimuth_rad = 0.0;
};

// GuidanceLaw adapter for the exact replay kernel. The firing azimuth defines
// the old firing-plane downrange axis in launch-relative NED. Atmosphere
// altitude comes exclusively from NavState::air_data; missing or diagnostic
// truth-reference air data is rejected instead of silently substituting
// NavState::alt or -pos_ned.z().
class LegacyRajMFlag1Guidance : public gnc::GuidanceLaw {
public:
  explicit LegacyRajMFlag1Guidance(LegacyRajMFlag1GuidanceConfig config);

  gnc::GuidanceCmd compute(const gnc::NavState &nav,
                           const std::optional<gnc::TargetState> &target,
                           int flight_phase) override;
  void reset() override;
  const char *name() const noexcept override {
    return "legacy_raj_mflag1_replay";
  }
  gnc::GuidanceExecutionContract execution_contract() const noexcept override;

  const LegacyRajMFlag1Output &last_replay_output() const noexcept {
    return last_output_;
  }
  Scalar firing_azimuth_rad() const noexcept {
    return config_.firing_azimuth_rad;
  }

private:
  LegacyRajMFlag1GuidanceConfig config_;
  LegacyRajMFlag1Replay replay_;
  Scalar azb_filter_g_ = 0.0;
  LegacyRajMFlag1Output last_output_{};
};

} // namespace jihad::sim
