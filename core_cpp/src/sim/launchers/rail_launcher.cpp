// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/rail_launcher.cpp — 1-DOF rail constraint launcher
// implementation (R7.21.4, archetype #2 of 10).
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-RAIL-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/rail_launcher.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

// Validate a Config block against PHYSICAL_ENVELOPE bounds (Rule #32).
// All four checks are JIHAD_ASSERT (fail-loud) — invalid bounds are a
// programmer error, not a runtime fault.
void validate_config(const RailLauncher::Config &cfg) {
  JIHAD_ASSERT(std::isfinite(cfg.rail_length_m));
  JIHAD_ASSERT(cfg.rail_length_m >= 0.1);
  JIHAD_ASSERT(cfg.rail_length_m <= 50.0);
  JIHAD_ASSERT(std::isfinite(cfg.rail_effective_length_m));
  JIHAD_ASSERT(cfg.rail_effective_length_m > 0.0);
  JIHAD_ASSERT(cfg.rail_effective_length_m <= cfg.rail_length_m);
  JIHAD_ASSERT(std::isfinite(cfg.rail_friction_coefficient));
  JIHAD_ASSERT(cfg.rail_friction_coefficient >= 0.0);
  JIHAD_ASSERT(cfg.rail_friction_coefficient <= 1.0);
  JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
  JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
  JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);
  JIHAD_ASSERT(std::isfinite(cfg.support_transition_length_m));
  JIHAD_ASSERT(cfg.support_transition_length_m >= 0.0);
  JIHAD_ASSERT(cfg.support_transition_length_m <= cfg.rail_effective_length_m);
  JIHAD_ASSERT(std::isfinite(cfg.support_station_from_nose_m));
  JIHAD_ASSERT(cfg.support_station_from_nose_m >= 0.0);
  JIHAD_ASSERT(cfg.support_station_from_nose_m <= 50.0);
  JIHAD_ASSERT(std::isfinite(cfg.support_normal_force_bias));
  JIHAD_ASSERT(cfg.support_normal_force_bias >= 0.0);
  JIHAD_ASSERT(cfg.support_normal_force_bias <= 1.0);
  JIHAD_ASSERT(std::isfinite(cfg.support_friction_scale));
  JIHAD_ASSERT(cfg.support_friction_scale >= 0.0);
  JIHAD_ASSERT(cfg.support_friction_scale <= 1.0);
  if (cfg.support_transition_length_m > 0.0) {
    JIHAD_ASSERT(cfg.support_station_from_nose_m > 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s == 0.0);
  }
  switch (cfg.integration_mode) {
  case RailIntegrationMode::SemiImplicitEuler:
  case RailIntegrationMode::LegacyGillOutputPhase:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_gravity_projection) {
  case RailLauncher::SupportGravityProjection::FullVector:
  case RailLauncher::SupportGravityProjection::LocalVerticalMagnitude:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_axial_aero_semantics) {
  case RailLauncher::SupportAxialAeroSemantics::PhysicalForce:
  case RailLauncher::SupportAxialAeroSemantics::
      RecoveredPositiveCoefficientGrid:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_pitch_attitude_semantics) {
  case RailLauncher::SupportPitchAttitudeSemantics::CurrentBoundary:
  case RailLauncher::SupportPitchAttitudeSemantics::
      RecoveredPreviousBoundary:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_pitch_reference_frame) {
  case RailLauncher::SupportPitchReferenceFrame::CoordinateRelative:
  case RailLauncher::SupportPitchReferenceFrame::LaunchInertial:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_translation_constraint) {
  case RailLauncher::SupportTranslationConstraint::ThreeDimensional:
  case RailLauncher::SupportTranslationConstraint::LongitudinalPlane:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  switch (cfg.support_accelerometer_semantics) {
  case RailLauncher::SupportAccelerometerSemantics::
      ExecutedConstraintSpecificForce:
  case RailLauncher::SupportAccelerometerSemantics::FreeBodyForceOverMass:
    break;
  default:
    JIHAD_ASSERT(false);
    break;
  }
  const bool recovered_contract_selected =
      cfg.support_gravity_projection ==
          RailLauncher::SupportGravityProjection::LocalVerticalMagnitude ||
      cfg.support_axial_aero_semantics ==
          RailLauncher::SupportAxialAeroSemantics::
              RecoveredPositiveCoefficientGrid ||
      cfg.support_pitch_attitude_semantics ==
          RailLauncher::SupportPitchAttitudeSemantics::
              RecoveredPreviousBoundary ||
      cfg.support_pitch_reference_frame ==
          RailLauncher::SupportPitchReferenceFrame::LaunchInertial ||
      cfg.support_accelerometer_semantics ==
          RailLauncher::SupportAccelerometerSemantics::FreeBodyForceOverMass;
  if (recovered_contract_selected) {
    // Recovered source-deck support semantics are a single explicit launcher
    // profile. They must not leak into the generic rail through independent
    // field combinations or vehicle-name inference.
    JIHAD_ASSERT(
        cfg.integration_mode ==
        RailIntegrationMode::LegacyGillOutputPhase);
  }
  JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
  JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
  JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
  JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0); // PHYSICAL_ENVELOPE
}

} // namespace

RailLauncher::RailLauncher() : RailLauncher(Config{}) {}

RailLauncher::RailLauncher(const Config &cfg) : cfg_(cfg) {
  validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
RailLauncher::RailLauncher(const nlohmann::json &cfg)
    : RailLauncher(parse_config(cfg)) {}

RailLauncher::Config RailLauncher::parse_config(const nlohmann::json &cfg) {
  Config c;
  if (!cfg.is_object()) {
    return c; // empty → all defaults (registry uses this for previews).
  }

  auto get_or = [&cfg](const char *key, Scalar fallback) -> Scalar {
    auto it = cfg.find(key);
    if (it == cfg.end() || it->is_null())
      return fallback;
    if (it->is_number())
      return it->get<Scalar>();
    // Unknown type — let validate_config catch it as non-finite.
    return std::numeric_limits<Scalar>::quiet_NaN();
  };

  c.rail_length_m = get_or("rail_length_m", c.rail_length_m);
  c.rail_effective_length_m =
      get_or("rail_effective_length_m", c.rail_effective_length_m);
  c.rail_friction_coefficient =
      get_or("rail_friction_coefficient", c.rail_friction_coefficient);
  c.tip_off_time_constant_s =
      get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);
  c.support_transition_length_m =
      get_or("support_transition_length_m", c.support_transition_length_m);
  c.support_station_from_nose_m =
      get_or("support_station_from_nose_m", c.support_station_from_nose_m);
  c.support_normal_force_bias =
      get_or("support_normal_force_bias", c.support_normal_force_bias);
  c.support_friction_scale =
      get_or("support_friction_scale", c.support_friction_scale);
  // These keys were briefly accepted while the recovered CAA source table
  // was embedded in launcher configuration.  The table is now owned by the
  // aerodynamic catalog and evaluated by AerodynamicsModel.  Reject the old
  // shape explicitly so it cannot create a second, conflicting source.
  JIHAD_ASSERT(!cfg.contains("support_axial_mach_grid"));
  JIHAD_ASSERT(!cfg.contains("support_axial_reynolds_grid"));
  JIHAD_ASSERT(!cfg.contains("support_axial_coefficient_grid"));
  auto integration_it = cfg.find("integration_mode");
  if (integration_it != cfg.end() && !integration_it->is_null()) {
    JIHAD_ASSERT(integration_it->is_string());
    const std::string mode = integration_it->get<std::string>();
    if (mode == "semi_implicit_euler") {
      c.integration_mode = RailIntegrationMode::SemiImplicitEuler;
    } else if (mode == "legacy_gill_output_phase") {
      c.integration_mode = RailIntegrationMode::LegacyGillOutputPhase;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto gravity_projection_it = cfg.find("support_gravity_projection");
  if (gravity_projection_it != cfg.end() &&
      !gravity_projection_it->is_null()) {
    JIHAD_ASSERT(gravity_projection_it->is_string());
    const std::string mode = gravity_projection_it->get<std::string>();
    if (mode == "full_vector") {
      c.support_gravity_projection = SupportGravityProjection::FullVector;
    } else if (mode == "local_vertical_magnitude") {
      c.support_gravity_projection =
          SupportGravityProjection::LocalVerticalMagnitude;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto axial_semantics_it = cfg.find("support_axial_aero_semantics");
  if (axial_semantics_it != cfg.end() &&
      !axial_semantics_it->is_null()) {
    JIHAD_ASSERT(axial_semantics_it->is_string());
    const std::string mode = axial_semantics_it->get<std::string>();
    if (mode == "physical_force") {
      c.support_axial_aero_semantics =
          SupportAxialAeroSemantics::PhysicalForce;
    } else if (mode == "recovered_positive_coefficient_grid") {
      c.support_axial_aero_semantics =
          SupportAxialAeroSemantics::RecoveredPositiveCoefficientGrid;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto pitch_attitude_it = cfg.find("support_pitch_attitude_semantics");
  if (pitch_attitude_it != cfg.end() && !pitch_attitude_it->is_null()) {
    JIHAD_ASSERT(pitch_attitude_it->is_string());
    const std::string mode = pitch_attitude_it->get<std::string>();
    if (mode == "current_boundary") {
      c.support_pitch_attitude_semantics =
          SupportPitchAttitudeSemantics::CurrentBoundary;
    } else if (mode == "recovered_previous_boundary") {
      c.support_pitch_attitude_semantics =
          SupportPitchAttitudeSemantics::RecoveredPreviousBoundary;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto pitch_reference_frame_it =
      cfg.find("support_pitch_reference_frame");
  if (pitch_reference_frame_it != cfg.end() &&
      !pitch_reference_frame_it->is_null()) {
    JIHAD_ASSERT(pitch_reference_frame_it->is_string());
    const std::string mode =
        pitch_reference_frame_it->get<std::string>();
    if (mode == "coordinate_relative") {
      c.support_pitch_reference_frame =
          SupportPitchReferenceFrame::CoordinateRelative;
    } else if (mode == "launch_inertial") {
      c.support_pitch_reference_frame =
          SupportPitchReferenceFrame::LaunchInertial;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto translation_constraint_it =
      cfg.find("support_translation_constraint");
  if (translation_constraint_it != cfg.end() &&
      !translation_constraint_it->is_null()) {
    JIHAD_ASSERT(translation_constraint_it->is_string());
    const std::string mode =
        translation_constraint_it->get<std::string>();
    if (mode == "three_dimensional") {
      c.support_translation_constraint =
          SupportTranslationConstraint::ThreeDimensional;
    } else if (mode == "longitudinal_plane") {
      c.support_translation_constraint =
          SupportTranslationConstraint::LongitudinalPlane;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  auto accelerometer_semantics_it =
      cfg.find("support_accelerometer_semantics");
  if (accelerometer_semantics_it != cfg.end() &&
      !accelerometer_semantics_it->is_null()) {
    JIHAD_ASSERT(accelerometer_semantics_it->is_string());
    const std::string mode =
        accelerometer_semantics_it->get<std::string>();
    if (mode == "executed_constraint_specific_force") {
      c.support_accelerometer_semantics =
          SupportAccelerometerSemantics::ExecutedConstraintSpecificForce;
    } else if (mode == "free_body_force_over_mass") {
      c.support_accelerometer_semantics =
          SupportAccelerometerSemantics::FreeBodyForceOverMass;
    } else {
      JIHAD_ASSERT(false);
    }
  }
  // Optional release trigger override — keep it backwards-compatible: a
  // missing `trigger` block uses the default {ExitVelocity, 5.0, 1.0}.
  auto trig_it = cfg.find("trigger");
  if (trig_it != cfg.end() && trig_it->is_object()) {
    auto kind_it = trig_it->find("kind");
    if (kind_it != trig_it->end() && kind_it->is_string()) {
      const std::string kind = kind_it->get<std::string>();
      if (kind == "exit_velocity")
        c.trigger.kind = TriggerKind::ExitVelocity;
      else if (kind == "time")
        c.trigger.kind = TriggerKind::Time;
      else if (kind == "thrust_to_weight")
        c.trigger.kind = TriggerKind::ThrustToWeight;
      // Other kinds silently ignored — Rail does not own them.
    }
    auto thr_it = trig_it->find("threshold");
    if (thr_it != trig_it->end() && thr_it->is_number()) {
      c.trigger.threshold = thr_it->get<Scalar>();
    }
    auto fb_it = trig_it->find("fallback_time_s");
    if (fb_it != trig_it->end() && fb_it->is_number()) {
      c.trigger.fallback_time_s = fb_it->get<Scalar>();
    }
  }
  return c;
}
#endif

void RailLauncher::initialize(const Vector3 &site_pos_ned,
                              const Vector4 &site_orient_quat) {
  JIHAD_ASSERT(site_pos_ned.allFinite());
  JIHAD_ASSERT(site_orient_quat.allFinite());

  site_pos_ned_ = site_pos_ned;
  site_orient_quat_ = site_orient_quat;

  // Rail axis = body X-axis expressed in NED. The rotation matrix R from
  // `quaternion_to_rotation_matrix` is body-to-NED, so its first column is
  // exactly the body X-axis in NED — same convention as the legacy
  // `LaunchRailModel.initialize_rail_axis()` Python implementation.
  const Matrix3 R =
      ::jihad::math::quaternion_to_rotation_matrix(site_orient_quat);
  rail_axis_ned_ = R.col(0);

  // Defensive normalization — quaternion_to_rotation_matrix already throws
  // on degenerate quats, but a near-unit quat can leave column norm slightly
  // off. Renormalize so subsequent dot products + projections are unit-clean.
  const Scalar norm = rail_axis_ned_.norm();
  JIHAD_ASSERT(norm > 1e-10);
  rail_axis_ned_ /= norm;

  // Reset state — re-using the same RailLauncher across runs must not leak.
  status_ = LauncherStatus{};
  status_.phase = LifecyclePhase::Attached;
  status_.t_phase_start_s = 0.0;
  status_.t_in_phase_s = 0.0;
  status_.is_attached = true;
  status_.is_releasing = false;

  v_along_ = 0.0;
  dist_along_ = 0.0;
  transition_pitch_rad_ = 0.0;
  lagged_support_pitch_rad_ = 0.0;
  transition_pitch_rate_rad_s_ = 0.0;
  recovered_attitude_quat_ = site_orient_quat_;
  recovered_omega_body_rad_s_ = Vector3::Zero();
  recovered_firing_inertial_frame_.reset();
  recovered_firing_inertial_translation_state_ =
      FiringInertialTranslationState{};
  recovered_firing_inertial_angular_state_ =
      FiringInertialAngularState{};
  runge_kutta_gill_4_memory_.reset();
  released_ = false;
  release_time_s_ = 0.0;
}

bool RailLauncher::step(Scalar t_s, Scalar dt_s, ConstrainedState &state) {
  if (released_) {
    // Once we returned false, the Simulator must not call step() again.
    // Treat any extra call as a benign no-op (defensive vs. caller bug).
    return false;
  }

  // -------------------------------------------------------------------
  // Adversarial input hardening (Rule #12).
  //
  //   * Non-finite t_s/dt_s/state.* would silently corrupt the integration
  //     state. We assert (DAL B fail-loud) on the simulator-controlled
  //     inputs and clamp on the dynamics-layer hints.
  //   * Zero or negative dt_s is a programmer error — must abort.
  // -------------------------------------------------------------------
  JIHAD_ASSERT(std::isfinite(t_s));
  JIHAD_ASSERT(std::isfinite(dt_s));
  JIHAD_ASSERT(dt_s > 0.0);

  state.use_free_body_specific_force_for_accelerometer =
      cfg_.support_accelerometer_semantics ==
      SupportAccelerometerSemantics::FreeBodyForceOverMass;

  const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
  if (!mass_ok) {
    // Mass NaN / zero / negative — held-down failsafe: freeze rocket at
    // the current rail position. Better than `accel = NaN` which would
    // poison the entire 6-DOF integration.
    state.pos_ned = site_pos_ned_ + dist_along_ * rail_axis_ned_;
    state.vel_ned = Vector3::Zero();
    state.omega_body = Vector3::Zero();
    state.quat = site_orient_quat_;
    runge_kutta_gill_4_memory_.reset();
    return true;
  }

  const Scalar thrust_N =
      (std::isfinite(state.thrust_N) && state.thrust_N > 0.0) ? state.thrust_N
                                                              : 0.0;
  JIHAD_ASSERT(state.non_thrust_force_body_N.allFinite());
  JIHAD_ASSERT(std::isfinite(state.recovered_support_arm_offset_m));
  Scalar external_axial_force_N = state.non_thrust_force_body_N.x();
  if (cfg_.support_axial_aero_semantics ==
      SupportAxialAeroSemantics::RecoveredPositiveCoefficientGrid) {
    JIHAD_ASSERT(std::isfinite(state.support_dynamic_pressure_pa));
    JIHAD_ASSERT(state.support_dynamic_pressure_pa >= 0.0);
    JIHAD_ASSERT(std::isfinite(state.support_aero_reference_area_m2));
    JIHAD_ASSERT(state.support_aero_reference_area_m2 > 0.0);
    // The aerodynamic subsystem is the sole owner of the optional CAA table.
    // Selecting this launcher policy without that table is a configuration
    // error; other rockets that do not select it remain unaffected.
    JIHAD_ASSERT(state.has_support_axial_coefficient);
    JIHAD_ASSERT(std::isfinite(state.support_axial_coefficient));
    JIHAD_ASSERT(state.support_axial_coefficient >= 0.0);
    external_axial_force_N =
        state.support_axial_coefficient *
        state.support_dynamic_pressure_pa *
        state.support_aero_reference_area_m2;
  }
  const bool first_attachment_step =
      status_.phase == LifecyclePhase::Attached;
  const bool use_runge_kutta_gill_4 =
      cfg_.integration_mode ==
      RailIntegrationMode::LegacyGillOutputPhase;
  if (first_attachment_step && use_runge_kutta_gill_4) {
    JIHAD_ASSERT(state.quat.allFinite());
    JIHAD_ASSERT(state.omega_body.allFinite());
    recovered_attitude_quat_ =
        ::jihad::math::normalize_quaternion(state.quat);
    recovered_omega_body_rad_s_ = state.omega_body;
    transition_pitch_rate_rad_s_ = recovered_omega_body_rad_s_.y();
    if (state.recovered_firing_inertial_translation_enabled) {
      JIHAD_ASSERT(std::isfinite(state.recovered_launch_latitude_rad));
      JIHAD_ASSERT(std::isfinite(state.recovered_launch_altitude_m));
      JIHAD_ASSERT(std::isfinite(state.recovered_firing_azimuth_rad));
      recovered_firing_inertial_frame_.emplace(
          state.recovered_launch_latitude_rad,
          state.recovered_launch_altitude_m,
          state.recovered_firing_azimuth_rad);
      recovered_firing_inertial_translation_state_ =
          recovered_firing_inertial_frame_->from_ned(
              state.pos_ned, state.vel_ned, t_s);
      recovered_firing_inertial_angular_state_ =
          recovered_firing_inertial_frame_->angular_from_ned(
              recovered_attitude_quat_, recovered_omega_body_rad_s_, t_s);
    }
  }

  // -------------------------------------------------------------------
  // First entry to step(): Attached → Ignition (skip Erecting/Aligned).
  // The taxonomy locks the Rail subset to {Attached, Ignition, Releasing,
  // Free}, so this transition is monotonic and matches the diagram in
  // i_launcher_model.hpp.
  // -------------------------------------------------------------------
  if (status_.phase == LifecyclePhase::Attached) {
    status_.phase = LifecyclePhase::Ignition;
    status_.t_phase_start_s = t_s;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;
  } else {
    status_.t_in_phase_s = t_s - status_.t_phase_start_s;
  }

  // -------------------------------------------------------------------
  // 1-DOF rail dynamics — direct port of legacy `compute_constrained_dynamics`.
  //
  // Forces along the rail (positive = rail-tip direction):
  //   F_thrust    = thrust_N             (assume motor aligned with body-X
  //                                        which equals rail axis — this is
  //                                        the locked-attitude invariant)
  //   F_gravity   = mass*g0*(down·n̂)    (sign: negative when rail points up)
  //   F_friction  = -μ*N*sign(v)         (Coulomb, opposes motion)
  //   N           = mass*g0*sin(θ)       (perpendicular weight component;
  //                                        θ = angle between rail & vertical)
  //
  // Hold-down: when v_along ≤ 0 and net F < 0 (T/W < 1), the rocket sits
  // motionless. The legacy model used the same clamp.
  // -------------------------------------------------------------------
  const Vector3 down_ned(0.0, 0.0, 1.0);
  const Scalar cos_angle = down_ned.dot(rail_axis_ned_);
  const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
  const Scalar sin_angle = std::sqrt(sin_angle_sq);
  const bool distributed_tip_off = cfg_.support_transition_length_m > 0.0;
  const Scalar transition_start_m =
      cfg_.rail_effective_length_m - cfg_.support_transition_length_m;
  // AERO.CPP uses 9.81 explicitly for rail gravity/friction, while the
  // generic launcher was historically anchored to ICAO g0=9.80665.
  constexpr Scalar kRecoveredRailGravityMps2 = 9.81;
  const Scalar rail_gravity_m_s2 =
      use_runge_kutta_gill_4 ? kRecoveredRailGravityMps2 : g0_;
  const Scalar normal_force = state.mass_kg * rail_gravity_m_s2 * sin_angle;

  const auto transition_active_at = [&](Scalar distance_m) {
    return distributed_tip_off && distance_m >= transition_start_m &&
           distance_m < cfg_.rail_effective_length_m;
  };
  const auto longitudinal_crossrange_axis_ned = [&]() -> Vector3 {
    if (use_runge_kutta_gill_4 &&
        state.has_recovered_support_plane_normal) {
      JIHAD_ASSERT(
          state.recovered_support_plane_normal_ned.allFinite());
      const Scalar authored_normal_norm =
          state.recovered_support_plane_normal_ned.norm();
      JIHAD_ASSERT(authored_normal_norm > Scalar{1e-10});
      return state.recovered_support_plane_normal_ned /
             authored_normal_norm;
    }
    // The longitudinal plane is spanned by the rail axis and local vertical.
    // Its normal is therefore rail × down.  A vertical rail makes those
    // vectors parallel, so the plane needs the launcher's authored lateral
    // orientation to remove the otherwise-underdetermined crossrange DOF.
    Vector3 crossrange_axis_ned = rail_axis_ned_.cross(down_ned);
    Scalar crossrange_axis_norm = crossrange_axis_ned.norm();
    if (crossrange_axis_norm <= Scalar{1e-10}) {
      const Matrix3 site_to_ned =
          ::jihad::math::quaternion_to_rotation_matrix(site_orient_quat_);
      crossrange_axis_ned =
          site_to_ned.col(1) -
          rail_axis_ned_ * site_to_ned.col(1).dot(rail_axis_ned_);
      crossrange_axis_norm = crossrange_axis_ned.norm();
    }
    JIHAD_ASSERT(crossrange_axis_norm > Scalar{1e-10});
    crossrange_axis_ned /= crossrange_axis_norm;
    return crossrange_axis_ned;
  };
  const auto apply_translation_constraint =
      [&](const Vector3 &vector_ned) -> Vector3 {
    if (cfg_.support_translation_constraint !=
        SupportTranslationConstraint::LongitudinalPlane) {
      return vector_ned;
    }

    const Vector3 crossrange_axis_ned =
        longitudinal_crossrange_axis_ned();
    return (vector_ned -
            crossrange_axis_ned *
                vector_ned.dot(crossrange_axis_ned))
        .eval();
  };
  const auto axial_non_gravity_accel_at =
      [&](Scalar distance_m, Scalar velocity_m_s) {
    Scalar friction_N = 0.0;
    const bool on_rail = distance_m < cfg_.rail_effective_length_m;
    if (on_rail && std::abs(velocity_m_s) > 1e-6) {
      const Scalar friction_scale =
          transition_active_at(distance_m) ? cfg_.support_friction_scale : 1.0;
      friction_N = -cfg_.rail_friction_coefficient * friction_scale *
                   normal_force * std::copysign(1.0, velocity_m_s);
    }
    const Scalar gravity_along_N =
        state.mass_kg * rail_gravity_m_s2 * cos_angle;
    // Recovered AERO.CPP support handoff semantics:
    //
    // * before the final support section, M_aero zeroes Gi and places the
    //   rail-axis gravity term in fab[0];
    // * inside the final 0.8 m, Gi becomes active again while fab[0] retains
    //   that same axial support term.
    //
    // The second term is therefore the launcher's axial reaction during the
    // distributed-support handoff, not a second gravity model.  Omitting it
    // made the modern no-control plant gain speed at the first transition
    // step even though thrust and transition time matched the recovered run.
    const Scalar support_axial_reaction_N =
        (use_runge_kutta_gill_4 && transition_active_at(distance_m))
            ? gravity_along_N
            : 0.0;
    return (thrust_N + external_axial_force_N +
            support_axial_reaction_N + friction_N) /
           state.mass_kg;
  };
  const auto recovered_supported_axial_accel_at =
      [&](Scalar distance_m, Scalar velocity_m_s) {
    Scalar supported_axial_accel_m_s2 =
        axial_non_gravity_accel_at(distance_m, velocity_m_s);
    if (!transition_active_at(distance_m)) {
      // Before the distributed handoff the recovered plant suppresses the
      // inertial gravity vector and places its rail-axis component inside the
      // support force instead.
      supported_axial_accel_m_s2 += rail_gravity_m_s2 * cos_angle;
    }
    // AERO.CPP cancels a rearward launcher load with an equal thrust reaction
    // whenever |fab[0]| >= |ftb[0]|.  The condition is force-based, not
    // velocity-based: rotating-frame motion can make v_along positive while
    // the rocket is still held.  Preserve that general unilateral-contact
    // condition here.
    return std::max(Scalar{0}, supported_axial_accel_m_s2);
  };
  const auto along_accel_at = [&](Scalar distance_m, Scalar velocity_m_s) {
    const Scalar gravity_along_m_s2 =
        rail_gravity_m_s2 * cos_angle;
    if (use_runge_kutta_gill_4) {
      const Scalar gravity_projection_m_s2 =
          transition_active_at(distance_m) ? gravity_along_m_s2 : Scalar{0};
      return recovered_supported_axial_accel_at(distance_m, velocity_m_s) +
             gravity_projection_m_s2;
    }
    Scalar accel_m_s2 =
        axial_non_gravity_accel_at(distance_m, velocity_m_s) +
        gravity_along_m_s2;
    if (velocity_m_s <= 0.0 && accel_m_s2 < 0.0) {
      accel_m_s2 = 0.0;
    }
    return accel_m_s2;
  };
  const auto pitch_accel_at = [&](Scalar pitch_delta_rad) {
    JIHAD_ASSERT(std::isfinite(state.pitch_inertia_kg_m2));
    JIHAD_ASSERT(state.pitch_inertia_kg_m2 > 0.0);
    JIHAD_ASSERT(std::isfinite(state.cg_x_body_m));
    JIHAD_ASSERT(state.gravity_ned_m_s2.allFinite());

    // The general rail uses the physical station-minus-live-CG arm. Recovered
    // Gill source decks may additionally reuse their per-run aerodynamic
    // reference displacement in the launcher arm (Raj AERO.CPP::x_laun =
    // xbc + L_body - xcg2 - 0.8). This is execution state, not catalog
    // geometry, and remains exactly zero for ordinary runs.
    const Scalar recovered_support_arm_offset_m =
        use_runge_kutta_gill_4
            ? state.recovered_support_arm_offset_m
            : Scalar{0};
    const Scalar support_arm_m =
        cfg_.support_station_from_nose_m - state.cg_x_body_m +
        recovered_support_arm_offset_m;
    JIHAD_ASSERT(support_arm_m > 0.0);
    const Scalar projection_pitch_rad =
        cfg_.support_pitch_attitude_semantics ==
                SupportPitchAttitudeSemantics::RecoveredPreviousBoundary
            ? lagged_support_pitch_rad_
            : pitch_delta_rad;
    const Vector4 pitch_delta = ::jihad::math::euler_to_quaternion(
        0.0, projection_pitch_rad, 0.0);
    const Vector4 attitude = ::jihad::math::normalize_quaternion(
        ::jihad::math::quaternion_multiply(site_orient_quat_, pitch_delta));
    const Matrix3 body_to_ned =
        ::jihad::math::quaternion_to_rotation_matrix(attitude);
    Vector3 body_axis_ned = body_to_ned.col(0);
    if (cfg_.support_pitch_reference_frame ==
        SupportPitchReferenceFrame::LaunchInertial) {
      JIHAD_ASSERT(state.frame_angular_velocity_ned_rad_s.allFinite());
      const Vector3 frame_omega_ned_rad_s =
          state.frame_angular_velocity_ned_rad_s;
      const Scalar frame_omega_rad_s =
          frame_omega_ned_rad_s.norm();
      if (frame_omega_rad_s > Scalar{0}) {
        // RecoveredPreviousBoundary intentionally samples the attitude one
        // outer step behind. Its inertial basis time must be delayed by that
        // same step; rotating a stale attitude with the current time would
        // silently reintroduce one tick of frame drift.
        const Scalar reference_time_s =
            cfg_.support_pitch_attitude_semantics ==
                    SupportPitchAttitudeSemantics::
                        RecoveredPreviousBoundary
                ? std::max(Scalar{0}, t_s - dt_s)
                : t_s;
        const Vector3 rotation_axis =
            frame_omega_ned_rad_s / frame_omega_rad_s;
        const Scalar rotation_angle_rad =
            frame_omega_rad_s * reference_time_s;
        const Scalar cosine = std::cos(rotation_angle_rad);
        const Scalar sine = std::sin(rotation_angle_rad);
        body_axis_ned =
            (cosine * body_axis_ned +
             sine * rotation_axis.cross(body_axis_ned) +
             (Scalar{1} - cosine) *
                 rotation_axis.dot(body_axis_ned) * rotation_axis)
                .eval();
      }
    }
    const Vector3 gravity_perp_body =
        state.gravity_ned_m_s2 -
        body_axis_ned * state.gravity_ned_m_s2.dot(body_axis_ned);
    const Vector3 gravity_perp_rail =
        state.gravity_ned_m_s2 -
        rail_axis_ned_ * state.gravity_ned_m_s2.dot(rail_axis_ned_);
    const Scalar bias_gravity_m_s2 = use_runge_kutta_gill_4
                                         ? kRecoveredRailGravityMps2 * sin_angle
                                         : gravity_perp_rail.norm();
    Scalar support_gravity_perp_m_s2 = gravity_perp_body.norm();
    if (cfg_.support_gravity_projection ==
        SupportGravityProjection::LocalVerticalMagnitude) {
      const Scalar body_down_component = down_ned.dot(body_axis_ned);
      const Scalar local_vertical_perp_scale = std::sqrt(
          std::max(Scalar{0},
                   Scalar{1} - body_down_component * body_down_component));
      support_gravity_perp_m_s2 =
          state.gravity_ned_m_s2.norm() * local_vertical_perp_scale;
    }
    const Scalar pitch_moment_Nm =
        -state.mass_kg * support_arm_m *
        (support_gravity_perp_m_s2 +
         cfg_.support_normal_force_bias * bias_gravity_m_s2);
    const Scalar supported_inertia_kg_m2 =
        state.pitch_inertia_kg_m2 +
        state.mass_kg * support_arm_m * support_arm_m;
    JIHAD_ASSERT(std::isfinite(supported_inertia_kg_m2));
    JIHAD_ASSERT(supported_inertia_kg_m2 > 0.0);
    return pitch_moment_Nm / supported_inertia_kg_m2;
  };

  const Scalar boundary_support_pitch_rad = transition_pitch_rad_;
  const bool transition_active_at_start = transition_active_at(dist_along_);
  if (use_runge_kutta_gill_4) {
    JIHAD_ASSERT(state.apparent_acceleration_ned_m_s2.allFinite());
    JIHAD_ASSERT(state.frame_angular_velocity_ned_rad_s.allFinite());
    const Vector3 boundary_position_ned = state.pos_ned;
    const Vector3 boundary_velocity_ned = state.vel_ned;
    const Vector3 frame_omega_ned_rad_s =
        state.frame_angular_velocity_ned_rad_s;
    const Scalar frame_omega_rad_s = frame_omega_ned_rad_s.norm();
    const auto rotate_inertial_vector_into_frame =
        [&](const Vector3& boundary_frame_vector,
            Scalar elapsed_s) -> Vector3 {
          if (frame_omega_rad_s <= Scalar{0} || elapsed_s <= Scalar{0}) {
            return boundary_frame_vector;
          }
          const Vector3 rotation_axis =
              frame_omega_ned_rad_s / frame_omega_rad_s;
          const Scalar rotation_angle_rad = frame_omega_rad_s * elapsed_s;
          const Scalar cosine = std::cos(rotation_angle_rad);
          const Scalar sine = std::sin(rotation_angle_rad);
          // Components of an inertially held vector rotate by -omega*t when
          // observed in the Earth-fixed launch frame.
          return (cosine * boundary_frame_vector -
                  sine * rotation_axis.cross(boundary_frame_vector) +
                  (Scalar{1} - cosine) *
                      rotation_axis.dot(boundary_frame_vector) * rotation_axis)
              .eval();
        };
    const auto apparent_acceleration_at =
        [&](const Vector3& position_ned, const Vector3& velocity_ned) {
          Vector3 apparent = state.apparent_acceleration_ned_m_s2;
          if (state.coriolis_acceleration_enabled) {
            apparent -= Scalar{2} * frame_omega_ned_rad_s.cross(
                                         velocity_ned -
                                         boundary_velocity_ned);
          }
          if (state.centrifugal_acceleration_enabled) {
            apparent -= frame_omega_ned_rad_s.cross(
                frame_omega_ned_rad_s.cross(
                    position_ned - boundary_position_ned));
          }
          return apparent;
        };
    const auto apply_recovered_translation_constraint =
        [&](const Vector3& vector_ned) -> Vector3 {
      if (cfg_.support_translation_constraint !=
          SupportTranslationConstraint::LongitudinalPlane) {
        return vector_ned;
      }
      // The recovered equations integrate translation in the launch-epoch
      // inertial chart and suppress its third coordinate during rear-support
      // handoff (AERO.CPP::Gi[2] = 0).  The equivalent plane normal therefore
      // rotates through the Earth-fixed launch frame; projecting against the
      // fixed local rail×down normal silently adds a transverse acceleration
      // as Earth turns.  Freeze the launch-epoch plane at this outer boundary,
      // exactly as the source freezes Gi before the four Gill substages.
      const Vector3 inertial_crossrange_axis_ned =
          rotate_inertial_vector_into_frame(
              longitudinal_crossrange_axis_ned(), t_s);
      return (vector_ned -
              inertial_crossrange_axis_ned *
                  vector_ned.dot(inertial_crossrange_axis_ned))
          .eval();
    };
    // The historical driver uses one 15-coordinate Gill recurrence across
    // the launcher/free-flight boundary. Forces and moments are selected once
    // at the outer boundary, while the pure state RHS is called after every
    // substage (including the duplicate half/end timestamps).
    std::array<Scalar, kRungeKuttaGill4PlantStateSize> local_state{};
    const bool use_firing_inertial_translation =
        recovered_firing_inertial_frame_.has_value();
    const Vector3 position_coordinates =
        use_firing_inertial_translation
            ? recovered_firing_inertial_translation_state_
                  .position_relative_inertial_m
            : state.pos_ned;
    const Vector3 velocity_coordinates =
        use_firing_inertial_translation
            ? recovered_firing_inertial_translation_state_
                  .velocity_inertial_m_s
            : state.vel_ned;
    const bool use_firing_inertial_attitude =
        recovered_firing_inertial_frame_.has_value();
    const Vector4 attitude =
        use_firing_inertial_attitude
            ? recovered_firing_inertial_angular_state_
                  .attitude_body_old_to_inertial_quat
            : recovered_attitude_quat_;
    const Vector3 angular_rate_body =
        use_firing_inertial_attitude
            ? recovered_firing_inertial_angular_state_
                  .angular_velocity_inertial_old_body_rad_s
            : recovered_omega_body_rad_s_;
    for (Eigen::Index index = 0; index < 3; ++index) {
      local_state[static_cast<std::size_t>(index)] =
          position_coordinates(index);
      local_state[static_cast<std::size_t>(index + 3)] =
          velocity_coordinates(index);
      local_state[static_cast<std::size_t>(index + 10)] =
          angular_rate_body(index);
    }
    for (Eigen::Index index = 0; index < 4; ++index) {
      local_state[static_cast<std::size_t>(index + 6)] = attitude(index);
    }
    local_state[13] = state.mass_kg;
    local_state[14] = state.propellant_consumed_kg;

    const Scalar frozen_along_accel_m_s2 =
        along_accel_at(dist_along_, v_along_);
    const Matrix3 boundary_body_to_ned =
        ::jihad::math::quaternion_to_rotation_matrix(
            recovered_attitude_quat_);
    const Vector3 boundary_body_axis_ned = boundary_body_to_ned.col(0);
    Vector3 frozen_physical_accel_ned =
        frozen_along_accel_m_s2 * boundary_body_axis_ned;
    if (transition_active_at_start) {
      // During the distributed-support handoff the recovered plant no longer
      // constrains translation to one rail coordinate.  Gravity is restored
      // as a full inertial vector, while thrust + the authored axial support
      // reaction remain aligned with the boundary body X axis.  Freezing this
      // vector at the outer boundary matches om273na(): the output callback
      // selects and transforms loads once, then f6dm273na reuses fngi across
      // all four Gill substages.
      const Scalar frozen_axial_non_gravity_accel_m_s2 =
          recovered_supported_axial_accel_at(dist_along_, v_along_);
      const Vector3 transition_gravity_ned_m_s2 =
          apply_recovered_translation_constraint(state.gravity_ned_m_s2);
      frozen_physical_accel_ned =
          transition_gravity_ned_m_s2 +
          frozen_axial_non_gravity_accel_m_s2 * boundary_body_axis_ned;
    }
    const Vector3 frozen_physical_accel_inertial =
        use_firing_inertial_translation
            ? recovered_firing_inertial_frame_
                  ->physical_acceleration_ned_to_inertial(
                      frozen_physical_accel_ned, t_s)
            : Vector3::Zero();
    const Scalar frozen_pitch_accel_rad_s2 =
        transition_active_at_start ? pitch_accel_at(transition_pitch_rad_)
                                   : 0.0;
    Scalar frozen_support_moment_Nm = Scalar{0};
    Scalar support_added_pitch_inertia_kg_m2 = Scalar{0};
    if (state.has_full_angular_rhs_hint) {
      JIHAD_ASSERT(state.inertia_body_kg_m2.allFinite());
      JIHAD_ASSERT(
          (state.inertia_body_kg_m2 -
           state.inertia_body_kg_m2.transpose()).norm() <= Scalar{1e-10});
      JIHAD_ASSERT(state.inertia_body_kg_m2.diagonal().minCoeff() > Scalar{0});
      if (transition_active_at_start) {
        const Scalar support_arm_m =
            cfg_.support_station_from_nose_m - state.cg_x_body_m +
            state.recovered_support_arm_offset_m;
        JIHAD_ASSERT(support_arm_m > Scalar{0});
        support_added_pitch_inertia_kg_m2 =
            state.mass_kg * support_arm_m * support_arm_m;
        const Scalar supported_pitch_inertia_kg_m2 =
            state.inertia_body_kg_m2(1, 1) +
            support_added_pitch_inertia_kg_m2;
        JIHAD_ASSERT(supported_pitch_inertia_kg_m2 > Scalar{0});
        frozen_support_moment_Nm =
            frozen_pitch_accel_rad_s2 * supported_pitch_inertia_kg_m2;
      }
    }
    const auto derivative =
        [&](const std::array<Scalar, kRungeKuttaGill4PlantStateSize> &values,
            Scalar elapsed_s) {
      std::array<Scalar, kRungeKuttaGill4PlantStateSize> result{};
      const Vector3 position(values[0], values[1], values[2]);
      const Vector3 velocity(values[3], values[4], values[5]);
      const Vector4 quaternion(
          values[6], values[7], values[8], values[9]);
      const Vector3 omega(values[10], values[11], values[12]);
      const Vector4 quaternion_rate =
          dynamics::RocketDynamics::quaternion_derivative(
              quaternion, omega);
      Vector3 angular_accel_coordinates_rad_s2 =
          use_firing_inertial_attitude
              ? Vector3(Scalar{0}, Scalar{0}, frozen_pitch_accel_rad_s2)
              : Vector3(Scalar{0}, frozen_pitch_accel_rad_s2, Scalar{0});
      if (state.has_full_angular_rhs_hint) {
        if (use_firing_inertial_attitude) {
          const Matrix3 old_to_modern =
              FiringInertialTranslationFrame::
                  recovered_to_modern_axis_mapping();
          const Matrix3 inertia_old_body_kg_m2 =
              old_to_modern.transpose() * state.inertia_body_kg_m2 *
              old_to_modern;
          angular_accel_coordinates_rad_s2 =
              dynamics::RocketDynamics::
                  relative_angular_acceleration_body(
                      inertia_old_body_kg_m2, Matrix3::Zero(), omega,
                      Vector3::Zero(), Vector3::Zero(),
                      /*use_inertia_derivative=*/false);
          if (transition_active_at_start) {
            const Scalar pitch_inertia_kg_m2 =
                inertia_old_body_kg_m2(2, 2);
            const Scalar supported_pitch_inertia_kg_m2 =
                pitch_inertia_kg_m2 + support_added_pitch_inertia_kg_m2;
            angular_accel_coordinates_rad_s2(2) =
                (pitch_inertia_kg_m2 *
                     angular_accel_coordinates_rad_s2(2) +
                 frozen_support_moment_Nm +
                 support_added_pitch_inertia_kg_m2 * omega(0) * omega(1)) /
                supported_pitch_inertia_kg_m2;
          }
        } else {
          const Matrix3 substage_body_to_ned =
              ::jihad::math::quaternion_to_rotation_matrix(quaternion);
          const Vector3 frame_omega_body_rad_s =
              substage_body_to_ned.transpose() * frame_omega_ned_rad_s;
          angular_accel_coordinates_rad_s2 =
              dynamics::RocketDynamics::
                  relative_angular_acceleration_body(
                      state.inertia_body_kg_m2, Matrix3::Zero(), omega,
                      frame_omega_body_rad_s, Vector3::Zero(),
                      /*use_inertia_derivative=*/false);
          if (transition_active_at_start) {
          // The recovered source augments only pitch inertia while the rear
          // support remains engaged:
          //
          // (Iyy + m*l²) q_dot =
          //     Iyy*q_dot_free + M_support - m*l²*p*r
          //
          // where p/q/r are inertial body-rate components. Convert the
          // central relative-rate RHS to inertial form, apply that physical
          // constraint, then convert back to the stored launch-frame rate.
          const Vector3 omega_inertial_body_rad_s =
              omega + frame_omega_body_rad_s;
          Vector3 inertial_angular_accel_rad_s2 =
              angular_accel_coordinates_rad_s2 -
              omega.cross(frame_omega_body_rad_s);
          const Scalar pitch_inertia_kg_m2 =
              state.inertia_body_kg_m2(1, 1);
          const Scalar supported_pitch_inertia_kg_m2 =
              pitch_inertia_kg_m2 +
              support_added_pitch_inertia_kg_m2;
          inertial_angular_accel_rad_s2(1) =
              (pitch_inertia_kg_m2 *
                   inertial_angular_accel_rad_s2(1) +
               frozen_support_moment_Nm -
               support_added_pitch_inertia_kg_m2 *
                   omega_inertial_body_rad_s(0) *
                   omega_inertial_body_rad_s(2)) /
              supported_pitch_inertia_kg_m2;
          angular_accel_coordinates_rad_s2 =
              inertial_angular_accel_rad_s2 +
              omega.cross(frame_omega_body_rad_s);
          }
        }
      }
      const Vector3 translation_accel_coordinates =
          use_firing_inertial_translation
              ? frozen_physical_accel_inertial
              : apparent_acceleration_at(position, velocity) +
                    rotate_inertial_vector_into_frame(
                        frozen_physical_accel_ned, elapsed_s);
      for (Eigen::Index index = 0; index < 3; ++index) {
        result[static_cast<std::size_t>(index)] = velocity(index);
        result[static_cast<std::size_t>(index + 3)] =
            translation_accel_coordinates(index);
        result[static_cast<std::size_t>(index + 10)] =
            angular_accel_coordinates_rad_s2(index);
      }
      for (Eigen::Index index = 0; index < 4; ++index) {
        result[static_cast<std::size_t>(index + 6)] =
            quaternion_rate(index);
      }
      result[13] = state.mass_rate_kg_s;
      result[14] = state.propellant_rate_kg_s;
      return result;
    };
    const auto boundary_derivative = derivative(local_state, Scalar{0});
    // m273na_thrust runs in the outer output callback and refreshes dy[34]
    // before Gill stage zero.  Mass/propellant derivatives therefore consume
    // the current boundary rate; kinematic derivatives retain the final RHS
    // from the preceding step.
    refresh_runge_kutta_gill_4_boundary_derivative(
        runge_kutta_gill_4_memory_, boundary_derivative,
        kRungeKuttaGill4MassStateIndex);
    refresh_runge_kutta_gill_4_boundary_derivative(
        runge_kutta_gill_4_memory_, boundary_derivative,
        kRungeKuttaGill4PropellantConsumedStateIndex);
    advance_runge_kutta_gill_4(
        local_state, boundary_derivative, dt_s, runge_kutta_gill_4_memory_,
        [&](std::size_t stage,
            const std::array<Scalar, kRungeKuttaGill4PlantStateSize> &values) {
          return derivative(
              values, kRungeKuttaGill4RhsTimeFraction[stage] * dt_s);
        });

    const Vector3 integrated_position_coordinates(
        local_state[0], local_state[1], local_state[2]);
    const Vector3 integrated_velocity_coordinates(
        local_state[3], local_state[4], local_state[5]);
    Vector3 integrated_position_ned = integrated_position_coordinates;
    Vector3 integrated_velocity_ned = integrated_velocity_coordinates;
    if (use_firing_inertial_translation) {
      recovered_firing_inertial_translation_state_
          .position_relative_inertial_m = integrated_position_coordinates;
      recovered_firing_inertial_translation_state_.velocity_inertial_m_s =
          integrated_velocity_coordinates;
      recovered_firing_inertial_frame_->to_ned(
          recovered_firing_inertial_translation_state_, t_s + dt_s,
          integrated_position_ned, integrated_velocity_ned);
    }
    const Vector3 displacement_ned =
        integrated_position_ned - site_pos_ned_;
    dist_along_ = displacement_ned.norm();
    v_along_ = integrated_velocity_ned.dot(rail_axis_ned_);
    state.pos_ned = integrated_position_ned;
    state.vel_ned = integrated_velocity_ned;
    if (use_firing_inertial_attitude) {
      recovered_firing_inertial_angular_state_
          .attitude_body_old_to_inertial_quat = Vector4(
              local_state[6], local_state[7], local_state[8], local_state[9]);
      recovered_firing_inertial_angular_state_
          .angular_velocity_inertial_old_body_rad_s = Vector3(
              local_state[10], local_state[11], local_state[12]);
      const Vector4 previous_attitude = recovered_attitude_quat_;
      recovered_firing_inertial_frame_->angular_to_ned(
          recovered_firing_inertial_angular_state_, t_s + dt_s,
          recovered_attitude_quat_, recovered_omega_body_rad_s_,
          &previous_attitude);
    } else {
      recovered_attitude_quat_ =
          ::jihad::math::normalize_quaternion(Vector4(
              local_state[6], local_state[7], local_state[8],
              local_state[9]));
      recovered_omega_body_rad_s_ =
          Vector3(local_state[10], local_state[11], local_state[12]);
    }
    transition_pitch_rate_rad_s_ = recovered_omega_body_rad_s_.y();
    const Matrix3 site_to_ned =
        ::jihad::math::quaternion_to_rotation_matrix(site_orient_quat_);
    const Matrix3 body_to_ned =
        ::jihad::math::quaternion_to_rotation_matrix(
            recovered_attitude_quat_);
    const Matrix3 site_to_body = site_to_ned.transpose() * body_to_ned;
    transition_pitch_rad_ =
        std::atan2(-site_to_body(2, 0), site_to_body(0, 0));
    state.mass_kg = local_state[13];
    state.propellant_consumed_kg = local_state[14];
  } else {
    // Semi-implicit Euler is the established generic-rail contract. Before
    // the distributed-support handoff it remains the historical strict 1-DOF
    // rail constraint. During handoff, translation follows the actual vector
    // plant load; the platform's declared lateral guide either preserves all
    // three dimensions or reacts the crossrange component.
    if (transition_active_at_start) {
      JIHAD_ASSERT(state.quat.allFinite());
      const Matrix3 body_to_ned =
          ::jihad::math::quaternion_to_rotation_matrix(
              ::jihad::math::normalize_quaternion(state.quat));
      const Vector3 body_axis_ned = body_to_ned.col(0);
      const Vector3 transverse_non_thrust_force_body_N(
          Scalar{0}, state.non_thrust_force_body_N.y(),
          state.non_thrust_force_body_N.z());
      Vector3 translation_accel_ned_m_s2 =
          state.gravity_ned_m_s2 +
          axial_non_gravity_accel_at(dist_along_, v_along_) *
              body_axis_ned +
          body_to_ned * transverse_non_thrust_force_body_N /
              state.mass_kg;
      translation_accel_ned_m_s2 =
          apply_translation_constraint(translation_accel_ned_m_s2);

      state.vel_ned += translation_accel_ned_m_s2 * dt_s;
      state.vel_ned = apply_translation_constraint(state.vel_ned);
      state.pos_ned += state.vel_ned * dt_s;
      const Vector3 constrained_relative_position_ned =
          apply_translation_constraint(state.pos_ned - site_pos_ned_);
      state.pos_ned =
          site_pos_ned_ + constrained_relative_position_ned;
      v_along_ = state.vel_ned.dot(rail_axis_ned_);
      dist_along_ =
          constrained_relative_position_ned.dot(rail_axis_ned_);
      if (v_along_ < Scalar{0}) {
        state.vel_ned -= v_along_ * rail_axis_ned_;
        v_along_ = Scalar{0};
      }

      const Scalar pitch_accel_rad_s2 = pitch_accel_at(transition_pitch_rad_);
      transition_pitch_rate_rad_s_ += pitch_accel_rad_s2 * dt_s;
      transition_pitch_rad_ += transition_pitch_rate_rad_s_ * dt_s;
    } else {
      Scalar accel_along = along_accel_at(dist_along_, v_along_);
      v_along_ += accel_along * dt_s;
      if (v_along_ < 0.0) {
        v_along_ = 0.0;
      }
      dist_along_ += v_along_ * dt_s;
    }
  }
  if (v_along_ < 0.0) {
    v_along_ = 0.0;
  }
  lagged_support_pitch_rad_ = boundary_support_pitch_rad;

  // -------------------------------------------------------------------
  // Apply constraint to ConstrainedState.
  //
  //   pos_ned = origin + dist * rail_axis
  //   vel_ned = v_along * rail_axis        (1-DOF — no lateral motion)
  //   quat    = locked at site orientation (no body rotation on rail)
  //   omega   = 0                          (Sutton §10.6)
  // -------------------------------------------------------------------
  if (!use_runge_kutta_gill_4 && !transition_active_at_start) {
    state.pos_ned = site_pos_ned_ + dist_along_ * rail_axis_ned_;
    state.vel_ned = v_along_ * rail_axis_ned_;
  }

  constexpr Scalar kTransitionStateEpsilon = 1e-15;
  const bool has_transition_state =
      transition_active_at_start ||
      std::abs(transition_pitch_rad_) > kTransitionStateEpsilon ||
      std::abs(transition_pitch_rate_rad_s_) > kTransitionStateEpsilon ||
      (use_runge_kutta_gill_4 &&
       recovered_omega_body_rad_s_.norm() > kTransitionStateEpsilon);
  if (has_transition_state) {
    if (use_runge_kutta_gill_4) {
      state.quat = recovered_attitude_quat_;
      state.omega_body = recovered_omega_body_rad_s_;
    } else {
      const Vector4 pitch_delta =
          ::jihad::math::euler_to_quaternion(0.0, transition_pitch_rad_, 0.0);
      state.quat = ::jihad::math::normalize_quaternion(
          ::jihad::math::quaternion_multiply(site_orient_quat_, pitch_delta));
      state.omega_body = Vector3(0.0, transition_pitch_rate_rad_s_, 0.0);
    }
  } else {
    state.quat = site_orient_quat_;
    state.omega_body = Vector3::Zero();
  }

  // -------------------------------------------------------------------
  // Release trigger evaluation.
  //
  //   1. Primary: matches the configured TriggerKind for Rail
  //      (ExitVelocity, Time, or ThrustToWeight).
  //   2. Fallback: always honoured if `fallback_time_s > 0`.
  //   3. Geometric: dist >= L_eff always releases (rocket physically left
  //      the rail tip). This is the legacy-model invariant.
  // -------------------------------------------------------------------
  bool primary_fired = false;
  switch (cfg_.trigger.kind) {
  case TriggerKind::ExitVelocity:
    primary_fired = (v_along_ >= cfg_.trigger.threshold);
    break;
  case TriggerKind::Time:
    primary_fired = (status_.t_in_phase_s >= cfg_.trigger.threshold);
    break;
  case TriggerKind::ThrustToWeight: {
    const Scalar tw =
        (state.mass_kg > 0.0) ? thrust_N / (state.mass_kg * g0_) : 0.0;
    primary_fired = (tw >= cfg_.trigger.threshold);
    break;
  }
  case TriggerKind::ChamberPressure:
  case TriggerKind::ExternalCommand:
    // Not Rail kinds. Fallback timeout still applies.
    break;
  }

  const bool fallback_fired =
      (cfg_.trigger.fallback_time_s > 0.0) &&
      (status_.t_in_phase_s >= cfg_.trigger.fallback_time_s);
  const bool exit_dist_reached = (dist_along_ >= cfg_.rail_effective_length_m);

  if (primary_fired || fallback_fired || exit_dist_reached) {
    // Transition Ignition → Releasing → Free in the same tick. The Rail
    // archetype has no held-down phase or umbilical retraction (those
    // belong to Tower/Silo), so Releasing is also zero-duration.
    status_.phase = LifecyclePhase::Free;
    status_.t_phase_start_s = t_s;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = false;
    status_.is_releasing = false;
    released_ = true;
    release_time_s_ = t_s;
    return false;
  }

  return true;
}

ReleaseEvent RailLauncher::compute_release_event() const {
  ReleaseEvent evt{};
  evt.release_time_s = release_time_s_;

  if (!released_) {
    return evt; // nothing to deliver — Simulator should not be calling.
  }
  if (v_along_ < 1e-6) {
    // Released without ever moving (T/W < 1 + fallback fired) — no
    // tip-off omega is physically meaningful. Return a zero event.
    return evt;
  }

  // -------------------------------------------------------------------
  // Tip-off pitch rate.
  //
  // Approximation (Carlucci & Jacobson §10.4 simplified form):
  //
  //     ω_pitch_body ≈ g_perp × τ
  //
  // where:
  //   g_perp = g0 * sin(angle between rail axis and vertical)
  //   τ      = `tip_off_time_constant_s` (launcher-specific empirical
  //            time the rocket spends supported only by the front lug
  //            during rail exit; default 50 ms matches AIM-9 LAU-7).
  //
  // The body Y axis is the pitch axis (right-hand starboard); positive
  // ω_y = nose-down rotation, which is the physical sign of tip-off
  // under gravity. NAVAIR 01-AIM9 §3.4 reports nose-down tip-off for
  // upward-pointing rails.
  // -------------------------------------------------------------------
  const Vector3 down_ned(0.0, 0.0, 1.0);
  const Scalar cos_angle = down_ned.dot(rail_axis_ned_);
  const Scalar sin_angle =
      std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
  const Scalar g_perp = g0_ * sin_angle;
  // Positive body-Y increases pitch in this simulator convention. Gravity
  // tip-off is nose-down, therefore the release correction is negative.
  // Distributed-support mode already integrated the rate into state and
  // must not add a second impulse here.
  const Scalar omega_pitch = (cfg_.support_transition_length_m > 0.0)
                                 ? 0.0
                                 : -g_perp * cfg_.tip_off_time_constant_s;

  evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
  evt.exit_velocity_error = Vector3::Zero(); // not modeled at this tier
  if (cfg_.integration_mode == RailIntegrationMode::LegacyGillOutputPhase &&
      runge_kutta_gill_4_memory_.old_derivative_valid) {
    // SUBMATH.CPP::drkg4 carries both `aux[]` and the final `dy[]` across the
    // launcher/free-flight boundary and throughout the rest of the run.
    // Transfer the complete recurrence state atomically; retaining only the
    // acceleration entries cannot reproduce later Gill substages.
    evt.integrator_continuation.mode =
        ReleaseIntegratorContinuationMode::LegacyGillOutputPhase;
    evt.integrator_continuation.memory = runge_kutta_gill_4_memory_;
    if (recovered_firing_inertial_frame_.has_value()) {
      evt.integrator_continuation.firing_inertial_translation = true;
      evt.integrator_continuation.launch_latitude_rad =
          recovered_firing_inertial_frame_->launch_latitude_rad();
      evt.integrator_continuation.launch_altitude_m =
          recovered_firing_inertial_frame_->launch_altitude_m();
      evt.integrator_continuation.firing_azimuth_rad =
          recovered_firing_inertial_frame_->firing_azimuth_rad();
      evt.integrator_continuation.position_relative_inertial_m =
          recovered_firing_inertial_translation_state_
              .position_relative_inertial_m;
      evt.integrator_continuation.velocity_inertial_m_s =
          recovered_firing_inertial_translation_state_
              .velocity_inertial_m_s;
      evt.integrator_continuation.firing_inertial_attitude = true;
      evt.integrator_continuation.attitude_body_old_to_inertial_quat =
          recovered_firing_inertial_angular_state_
              .attitude_body_old_to_inertial_quat;
      evt.integrator_continuation
          .angular_velocity_inertial_old_body_rad_s =
          recovered_firing_inertial_angular_state_
              .angular_velocity_inertial_old_body_rad_s;
    }
  }
  return evt;
}

} // namespace jihad::sim::launchers
