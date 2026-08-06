// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

#include "jihad/sim/legacy_raj_mflag1_replay.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <cmath>
#include <iterator>
#include <stdexcept>
#include <utility>

namespace jihad::sim {
namespace {

constexpr Scalar kDegToRad = 0.017453292519943295;
constexpr Scalar kPiOverTwo = 1.57079632679489661923;
constexpr Scalar kTwoPi = 6.28318530717958647692;
constexpr Scalar kStandardGravityMps2 = 9.81;

bool finite_input(const LegacyRajMFlag1Input &input) noexcept {
  if (!std::isfinite(input.time_s) ||
      !std::isfinite(input.firing_downrange_m) ||
      !std::isfinite(input.altitude_m) || !std::isfinite(input.speed_m_s) ||
      !std::isfinite(input.pitch_rad) || !std::isfinite(input.roll_rad) ||
      !std::isfinite(input.du_yaw_g)) {
    return false;
  }
  for (const Scalar rate : input.body_rates_rad_s) {
    if (!std::isfinite(rate))
      return false;
  }
  return true;
}

bool finite_nav_kinematics(const gnc::NavState &nav) noexcept {
  return std::isfinite(nav.t) && nav.pos_ned.allFinite() &&
         nav.vel_ned.allFinite() && nav.quat.allFinite() &&
         nav.omega_body.allFinite() &&
         (!nav.has_accel_body || nav.accel_body.allFinite());
}

} // namespace

LegacyRajMFlag1Replay::LegacyRajMFlag1Replay(LegacyRajMFlag1Config config)
    : config_(std::move(config)) {
  if (!std::isfinite(config_.launch_pitch_deg) ||
      !std::isfinite(config_.control_period_s) ||
      config_.control_period_s <= 0.0 ||
      !std::isfinite(config_.control_enable_time_s) ||
      config_.control_enable_time_s < 0.0 ||
      !std::isfinite(config_.burnout_event_time_s) ||
      config_.burnout_event_time_s <= config_.control_enable_time_s) {
    JIHAD_THROW_OR_TRAP(
        std::invalid_argument("LegacyRajMFlag1Replay: invalid finite timing or "
                              "launch-pitch configuration."));
  }
  if (config_.pitch_schedule.size() < 2U) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "LegacyRajMFlag1Replay: pitch_schedule requires at least two knots."));
  }
  Scalar previous_time = -1.0;
  for (const auto &knot : config_.pitch_schedule) {
    if (!std::isfinite(knot.time_s) || !std::isfinite(knot.offset_deg) ||
        knot.time_s <= previous_time) {
      JIHAD_THROW_OR_TRAP(
          std::invalid_argument("LegacyRajMFlag1Replay: pitch_schedule times "
                                "must be finite and strictly increasing."));
    }
    previous_time = knot.time_s;
  }
  if (config_.pitch_schedule.back().time_s < 45.0) {
    JIHAD_THROW_OR_TRAP(
        std::invalid_argument("LegacyRajMFlag1Replay: pitch_schedule must "
                              "cover the legacy t<45 s interpolation domain."));
  }
}

Scalar LegacyRajMFlag1Replay::clamp(Scalar value, Scalar lower,
                                    Scalar upper) noexcept {
  return std::max(lower, std::min(value, upper));
}

Scalar LegacyRajMFlag1Replay::positive_ramp(Scalar start_s, Scalar end_s,
                                            Scalar time_s) noexcept {
  return clamp((time_s - start_s) / (end_s - start_s), 0.0, 1.0);
}

void LegacyRajMFlag1Replay::reset() noexcept {
  last_time_s_ = 0.0;
  have_last_time_ = false;
  q_ = 0.0;
  q_old_raw_ = 0.0;
  decreasing_q_ticks_ = 0;
  peak_q_latched_ = false;
  gains_ = {};
  gains_at_low_q_ = {};
  gains_before_peak_q_ = {};
  time_before_peak_q_s_ = 0.0;
  reset_autopilot_state();
}

void LegacyRajMFlag1Replay::reset_autopilot_state() noexcept {
  filtered_body_rates_rad_s_ = {};
  roll_integrator_ = 0.0;
  yaw_integrator_ = 0.0;
  yaw_rate_integrator_ = 0.0;
  pitch_integrator_ = 0.0;
  pitch_rate_integrator_ = 0.0;
  q_old_raw_ = 0.0;
  decreasing_q_ticks_ = 0;
  peak_q_latched_ = false;
}

Scalar LegacyRajMFlag1Replay::scheduled_pitch_command_rad(
    Scalar time_s) const noexcept {
  if (time_s < config_.pitch_schedule.front().time_s) {
    return config_.launch_pitch_deg * kDegToRad;
  }
  if (time_s >= 45.0)
    return 0.0;

  const auto upper = std::upper_bound(
      config_.pitch_schedule.begin(), config_.pitch_schedule.end(), time_s,
      [](Scalar time, const LegacyRajPitchKnot &knot) {
        return time < knot.time_s;
      });
  const auto right = (upper == config_.pitch_schedule.end())
                         ? std::prev(config_.pitch_schedule.end())
                         : upper;
  const auto left = std::prev(right);
  const Scalar fraction =
      (time_s - left->time_s) / (right->time_s - left->time_s);
  const Scalar offset_deg =
      left->offset_deg + fraction * (right->offset_deg - left->offset_deg);
  return (config_.launch_pitch_deg + offset_deg) * kDegToRad;
}

void LegacyRajMFlag1Replay::update_dynamic_pressure(
    const LegacyRajMFlag1Input &input) noexcept {
  const Scalar altitude = input.altitude_m;
  Scalar rho_exponent = 0.0;
  if (altitude < 4000.0) {
    rho_exponent = 13.99548426 + altitude * 1.450427886e-4;
  } else if (altitude < 11000.0) {
    rho_exponent = 13.90685586 + altitude * 1.672038698e-4;
  } else {
    rho_exponent = (13.238985471 + 0.003) + altitude * 2.2792106e-4;
  }
  const Scalar integer_part = std::floor(rho_exponent);
  const Scalar fractional_part = rho_exponent - integer_part;
  const Scalar rho_divisor =
      std::pow(2.0, fractional_part) * std::pow(2.0, integer_part);
  const Scalar q_new = (input.speed_m_s * input.speed_m_s) / rho_divisor;

  if (q_new < q_old_raw_) {
    ++decreasing_q_ticks_;
  } else {
    decreasing_q_ticks_ = 0;
  }
  decreasing_q_ticks_ = std::min(decreasing_q_ticks_, 100);
  if (decreasing_q_ticks_ > 5 && !peak_q_latched_) {
    peak_q_latched_ = true;
  }
  q_old_raw_ = q_new;
  q_ = std::max(q_new, 0.03);
}

void LegacyRajMFlag1Replay::update_stage1_gains(Scalar time_s) noexcept {
  const Scalar q = q_;
  if (!peak_q_latched_) {
    if (q < 16.0) {
      gains_.k_w_roll = 0.576 * (0.015 * q + 1.024) / q;
      gains_.k_p_roll = 0.5 * 0.9 * (0.0687 * q + 3.0) / q;
      gains_.k_i_roll = 0.8 * (0.094 * q + 0.58) / q;

      const Scalar first_pitch_rate_gain =
          0.070 * 1.18382 * 1.10638 * (1.5 / q + 0.125) * 0.84;
      gains_.k_w_yaw = 0.482 * first_pitch_rate_gain;
      gains_.k_p_yaw = 0.07995 * (0.5 / q);
      gains_.k_i_yaw = 0.0210889 * (1.0 / q) * 0.23;

      gains_.k_w_pitch = 1.08382 * 0.1 * 1.55 * (1.5 / q + 0.125) * 0.4;
      gains_.k_p_pitch = 0.555408 * (4.5 / q + 0.35);
      gains_.k_i_pitch =
          0.0002 * 2.9 *
          (0.00164 * q * q * q - 0.1727 * q * q + 7.351 * q + 7.19) /
          (q + 52.74);
      gains_at_low_q_ = gains_;
    } else {
      gains_.k_p_pitch = 0.43093452 * gains_at_low_q_.k_p_pitch * 0.75;
      gains_.k_w_pitch = 0.4142236 * (1.5 / q + 0.125) * 1.2;
      gains_.k_i_pitch =
          1.55 * (0.00164 * q * q * q - 0.1727 * q * q + 7.351 * q + 7.19) /
          (q + 52.74);

      gains_.k_w_roll = 0.1 * 1.96301 * 1.05983 * (0.5 / q);
      gains_.k_p_roll = 0.019 * (1.62 / q);
      gains_.k_i_roll = 0.130 * (0.15 / q);

      if (q > 50.0) {
        gains_.k_p_yaw = 1.10027 * (0.5 / q) * 0.21;
        gains_.k_i_yaw = 0.60069 * (1.0 / q) * 0.123;
      } else if (q > 40.0 && q < 48.8) {
        gains_.k_p_yaw = 2.0 * (0.5 / q) * 0.21;
        gains_.k_i_yaw = 0.0001189 * (1.0 / q) * 0.123;
      } else {
        gains_.k_p_yaw = 1.5 * (0.5 / q) * 0.21;
        gains_.k_i_yaw = 0.6889 * (1.0 / q) * 0.123;
      }
      gains_.k_w_yaw = 1.4 * gains_.k_w_pitch;
      if (q > 16.0 && q < 55.0) {
        gains_.k_w_yaw = 0.800 * gains_.k_w_pitch;
      }
      gains_before_peak_q_ = gains_;
      time_before_peak_q_s_ = time_s;
    }
    return;
  }

  const Scalar k_ramp = positive_ramp(time_before_peak_q_s_,
                                      time_before_peak_q_s_ + 3.0, time_s) *
                        0.08;
  gains_.k_w_pitch = gains_before_peak_q_.k_w_pitch * 2.999945685;
  gains_.k_i_pitch = gains_before_peak_q_.k_i_pitch * 1.17;
  gains_.k_p_pitch = gains_before_peak_q_.k_p_pitch * 0.0387;

  gains_.k_i_yaw =
      gains_before_peak_q_.k_i_yaw * (1.0 - k_ramp) + k_ramp * 4.1 / q;
  gains_.k_p_yaw = gains_before_peak_q_.k_p_yaw * ((q > 70.0) ? 0.4 : 0.5);
  gains_.k_w_yaw =
      gains_before_peak_q_.k_w_yaw * (1.0 - k_ramp) + k_ramp * 1.5 * 10.0 / q;
  gains_.k_w_roll = 0.1 * 1.96301 * 1.05983 * (0.5 / q);
  gains_.k_p_roll = 0.019 * (1.62 / q);
  gains_.k_i_roll = 0.130 * (0.15 / q);
  if (q > 50.0 && q < 57.0) {
    gains_.k_i_yaw = gains_before_peak_q_.k_i_yaw * 0.4;
  }
  if (q > 50.0) {
    gains_.k_w_yaw =
        gains_before_peak_q_.k_w_yaw * (1.0 - k_ramp) + k_ramp * 15.0 / q;
  }
}

LegacyRajMFlag1Output
LegacyRajMFlag1Replay::step(const LegacyRajMFlag1Input &input) {
  if (!finite_input(input) || input.time_s < 0.0 || input.speed_m_s < 0.0) {
    JIHAD_THROW_OR_TRAP(
        std::invalid_argument("LegacyRajMFlag1Replay: input must be finite "
                              "with non-negative time and speed."));
  }
  if (have_last_time_ && input.time_s + 1e-12 < last_time_s_) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "LegacyRajMFlag1Replay: input time must be monotonic."));
  }
  last_time_s_ = input.time_s;
  have_last_time_ = true;

  LegacyRajMFlag1Output output;
  output.pitch_command_rad = scheduled_pitch_command_rad(input.time_s);
  output.stage1_active = input.time_s <= config_.burnout_event_time_s;
  output.launch_reset_active = std::fabs(input.firing_downrange_m) <= 20.0 &&
                               input.time_s <= config_.control_enable_time_s;

  if (!output.stage1_active) {
    return output;
  }

  if (input.time_s < 1.0) {
    output.pitch_error_rad = 0.0;
  } else if (input.time_s < 10.0) {
    output.pitch_error_rad = (output.pitch_command_rad - input.pitch_rad) *
                             (input.time_s - 1.0) / 9.0;
  } else {
    output.pitch_error_rad = output.pitch_command_rad - input.pitch_rad;
  }

  // Exact legacy call order: PilotGain/DynPress runs before AutoPilot's
  // launch-reset branch.
  update_dynamic_pressure(input);
  update_stage1_gains(input.time_s);
  output.q_v4 = q_;

  if (output.launch_reset_active) {
    reset_autopilot_state();
    output.peak_q_latched = false;
    return output;
  }

  const Scalar ts = config_.control_period_s;
  for (std::size_t axis = 0; axis < 3U; ++axis) {
    filtered_body_rates_rad_s_[axis] =
        (input.body_rates_rad_s[axis] +
         3.0 * filtered_body_rates_rad_s_[axis]) /
        4.0;
  }

  const Scalar sin_roll = std::sin(input.roll_rad);
  const Scalar cos_roll = std::cos(input.roll_rad);
  const Scalar yaw_rate_rotated = -sin_roll * filtered_body_rates_rad_s_[2] +
                                  cos_roll * filtered_body_rates_rad_s_[1];
  const Scalar pitch_rate_rotated = cos_roll * filtered_body_rates_rad_s_[2] +
                                    sin_roll * filtered_body_rates_rad_s_[1];

  const Scalar pitch_saturation = 4.0 * (0.03 + 0.008 * q_);
  const Scalar roll_saturation =
      (q_ < 15.0) ? 3.0 * (0.1396 + 0.03499 * q_) : 3.0 * 0.6632;

  roll_integrator_ += gains_.k_i_roll * input.roll_rad * ts;
  roll_integrator_ =
      clamp(roll_integrator_, (q_ < 10.0 && !peak_q_latched_) ? -0.01 : -0.02,
            (q_ < 10.0 && !peak_q_latched_) ? 0.01 : 0.02);
  const Scalar roll_error =
      clamp(input.roll_rad, -roll_saturation, roll_saturation);
  const Scalar aileron_virtual =
      -(roll_integrator_ + gains_.k_p_roll * roll_error) -
      gains_.k_w_roll * filtered_body_rates_rad_s_[0];

  yaw_integrator_ += gains_.k_i_yaw * input.du_yaw_g * ts;
  yaw_integrator_ = clamp(yaw_integrator_, -0.0835, 0.0835);
  if (peak_q_latched_) {
    yaw_rate_integrator_ += yaw_rate_rotated * ts * gains_.k_p_pitch * 1.2;
  } else {
    yaw_rate_integrator_ = 0.0;
  }
  yaw_rate_integrator_ = clamp(yaw_rate_integrator_, -q_ / 80.0, q_ / 80.0);
  const Scalar rudder_virtual =
      yaw_integrator_ + gains_.k_p_yaw * input.du_yaw_g -
      gains_.k_w_yaw * yaw_rate_rotated - yaw_rate_integrator_;

  Scalar pitch_error = output.pitch_error_rad;
  if (q_ < 10.0 && !peak_q_latched_) {
    pitch_error =
        clamp(pitch_error, -pitch_saturation * 0.1, pitch_saturation * 0.1);
  }
  if (peak_q_latched_) {
    pitch_rate_integrator_ += pitch_rate_rotated * ts * gains_.k_p_pitch * 2.0;
  }
  pitch_error = clamp(pitch_error, -pitch_saturation, pitch_saturation);
  const Scalar pitch_integrator_input =
      clamp(pitch_error, -5.0 * kDegToRad, 5.0 * kDegToRad);
  pitch_integrator_ += gains_.k_i_pitch * pitch_integrator_input * ts;
  pitch_integrator_ =
      clamp(pitch_integrator_, (q_ < 10.0 && !peak_q_latched_) ? -0.05 : -0.15,
            (q_ < 10.0 && !peak_q_latched_) ? 0.05 : 0.15);
  const Scalar elevator_virtual =
      pitch_integrator_ + gains_.k_p_pitch * pitch_error -
      gains_.k_w_pitch * pitch_rate_rotated - pitch_rate_integrator_;

  Scalar elevator = elevator_virtual * cos_roll - rudder_virtual * sin_roll;
  if (std::fabs(filtered_body_rates_rad_s_[0]) > kPiOverTwo &&
      std::fabs(aileron_virtual) > 14.0 * kDegToRad) {
    elevator = 0.0;
    pitch_integrator_ = 0.0;
    yaw_integrator_ = 0.0;
  }

  // Outputs(): m_flag==1 forces rudder and aileron to zero, then applies
  // the combined-surface and individual-fin limits.
  elevator = clamp(elevator, -24.0 * kDegToRad, 24.0 * kDegToRad);
  output.elevator_command_rad = elevator;
  output.fin_command_rad = {
      clamp(-elevator, -25.0 * kDegToRad, 25.0 * kDegToRad),
      clamp(-elevator, -25.0 * kDegToRad, 25.0 * kDegToRad),
      clamp(elevator, -25.0 * kDegToRad, 25.0 * kDegToRad),
      clamp(elevator, -25.0 * kDegToRad, 25.0 * kDegToRad),
  };
  output.peak_q_latched = peak_q_latched_;
  return output;
}

LegacyRajMFlag1Guidance::LegacyRajMFlag1Guidance(
    LegacyRajMFlag1GuidanceConfig config)
    : config_(std::move(config)), replay_(config_.replay) {
  if (!std::isfinite(config_.firing_azimuth_rad) ||
      std::fabs(config_.firing_azimuth_rad) > kTwoPi) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "LegacyRajMFlag1Guidance: firing_azimuth_rad must be finite "
        "and within +/-2*pi."));
  }
}

gnc::GuidanceCmd LegacyRajMFlag1Guidance::compute(
    const gnc::NavState &nav,
    const std::optional<gnc::TargetState> & /*target*/, int /*flight_phase*/) {
  // Preserve GuidanceLaw's adversarial contract: corrupt numeric navigation
  // state yields an explicit neutral Standby command, never NaN fin output.
  if (!finite_nav_kinematics(nav)) {
    gnc::GuidanceCmd neutral;
    neutral.mode = gnc::MissionMode::Standby;
    return neutral;
  }
  if (!nav.air_data.valid || nav.air_data.source == gnc::AirDataSource::Unset ||
      nav.air_data.source == gnc::AirDataSource::TruthReferenceVRel ||
      !std::isfinite(nav.air_data.altitude_msl_m)) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "LegacyRajMFlag1Guidance: valid flight/sensed air_data altitude "
        "is required; truth-reference and unset sources are forbidden."));
  }
  if (!nav.has_accel_body || !nav.accel_body.allFinite()) {
    JIHAD_THROW_OR_TRAP(std::invalid_argument(
        "LegacyRajMFlag1Guidance: finite sensed accel_body is required."));
  }

  const Vector4 normalized_quat = Vector4(nav.quat) / Vector4(nav.quat).norm();
  if (!normalized_quat.allFinite()) {
    gnc::GuidanceCmd neutral;
    neutral.mode = gnc::MissionMode::Standby;
    return neutral;
  }
  const math::EulerRPY euler = math::quaternion_to_euler(normalized_quat);
  const Scalar sin_roll = std::sin(euler.roll);
  const Scalar cos_roll = std::cos(euler.roll);
  const Scalar az_body_g =
      (sin_roll * nav.accel_body(1) + cos_roll * nav.accel_body(2)) /
      kStandardGravityMps2;
  azb_filter_g_ = (az_body_g + 3.0 * azb_filter_g_) / 4.0;

  LegacyRajMFlag1Input input;
  input.time_s = nav.t;
  input.firing_downrange_m =
      nav.pos_ned(0) * std::cos(config_.firing_azimuth_rad) +
      nav.pos_ned(1) * std::sin(config_.firing_azimuth_rad);
  input.altitude_m = nav.air_data.altitude_msl_m;
  input.speed_m_s = nav.vel_ned.norm();
  input.pitch_rad = euler.pitch;
  input.roll_rad = euler.roll;
  input.body_rates_rad_s = {
      nav.omega_body(0),
      nav.omega_body(1),
      nav.omega_body(2),
  };
  // Nominal Raj m_flag=1 reference generation is firing-plane symmetric:
  // legacy ayc is zero, leaving its filtered measured Azb term.
  input.du_yaw_g = azb_filter_g_;
  last_output_ = replay_.step(input);
  if (last_output_.launch_reset_active) {
    azb_filter_g_ = 0.0;
  }

  gnc::GuidanceCmd command;
  command.mode = last_output_.stage1_active ? gnc::MissionMode::Boost
                                            : gnc::MissionMode::Coast;
  command.has_fin_cmd_direct = true;
  for (Eigen::Index fin = 0; fin < 4; ++fin) {
    command.fin_cmd_direct(fin) =
        last_output_.fin_command_rad[static_cast<std::size_t>(fin)];
  }
  return command;
}

void LegacyRajMFlag1Guidance::reset() {
  replay_.reset();
  azb_filter_g_ = 0.0;
  last_output_ = {};
}

gnc::GuidanceExecutionContract
LegacyRajMFlag1Guidance::execution_contract() const noexcept {
  return {
      gnc::GuidanceReferenceEpoch::Launch,
      gnc::GuidancePreactivationPolicy::FullStateEvolution,
      gnc::GuidanceResetPolicy::MissionStart,
      gnc::GuidanceOutputDomain::DirectFin,
      gnc::GuidanceInputNavigation,
      gnc::GuidanceOutputComposition::Single,
      gnc::GuidanceOutputDomain::DirectFin,
  };
}

} // namespace jihad::sim
