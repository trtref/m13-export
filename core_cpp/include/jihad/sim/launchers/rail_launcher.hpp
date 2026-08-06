// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/rail_launcher.hpp — 1-DOF rail constraint launcher
// (R7.21.4, archetype #2 of 10).
//
//
// @req SR-LAUNCH-RAIL-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `RailLauncher` is the C++ port of the legacy `LaunchRailModel` from
// `6DOF_v4_pure/dynamics/launcher.py` (~450 LOC, Python). It enforces 1-DOF
// motion along the rail axis from t=0 until the CG exits the effective rail
// length, while:
//
//   * Computing thrust / gravity / friction balance along the rail.
//   * Applying Coulomb friction proportional to the perpendicular weight
//     component (tilted rails carry less normal force than horizontal ones).
//   * Honoring hold-down (T/W < 1) — the rocket sits motionless instead of
//     sliding backward when net force is rearward and velocity is non-positive.
//   * Locking attitude for the generic rail contract.  The recovered Gill
//     contract preserves the pad's inertial Earth-rate attitude motion while
//     constraining translation and adding only the distributed-support pitch
//     acceleration.
//   * Computing the tip-off pitch rate ω_y delivered at rail exit, using a
//     simple `ω = g_perp × τ` model (NAVAIR 01-AIM9 §3.4 anchor). The
//     coefficient `tip_off_time_constant_s` is launcher-specific and lives in
//     `PHYSICAL_ENVELOPE.yaml`.
//
// =============================================================================
// State machine subset (LAUNCHER_TAXONOMY.md §4.1, row #2)
// =============================================================================
//
//     Attached  ────►  Ignition  ────►  Releasing  ────►  Free
//        ^               ^                  ^                ^
//        first step()    same tick          same tick        when:
//                        (no Erecting/                       primary trigger
//                         Aligned needed                     fired OR fallback
//                         for a rail)                        timeout OR
//                                                            dist >= L_eff
//
// The 4-state path is monotonic (`is_valid_phase_transition` ✓).
//
// =============================================================================
// Default release trigger
// =============================================================================
//   `kind = ExitVelocity`, `threshold = 5.0 m/s`, `fallback_time_s = 1.0 s`.
//   Matches MIL-HDBK-1751 §4.5 default for tactical-class rail systems.
//   Alternative kinds supported: `Time`, `ThrustToWeight`. The other two
//   kinds (ChamberPressure, ExternalCommand) silently do nothing for Rail —
//   the Tower archetype owns ChamberPressure, the Silo owns ExternalCommand.
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   * Constructor validates: `rail_length_m ∈ [0.1, 50.0]` (PHYSICAL_ENVELOPE
//     `launcher-rail-length-m`), `rail_effective_length_m ∈ (0,
//     rail_length_m]`, `rail_friction_coefficient ∈ [0.0, 1.0]`,
//     `tip_off_time_constant_s ∈ [0.0, 1.0]`.
//   * `step()` rejects non-finite or non-positive `dt_s` and `mass_kg`. On
//     `mass_kg <= 0` or NaN, it freezes the rocket at its current rail
//     position (held-down failsafe) instead of dividing by zero.
//   * `thrust_N` is clamped to `max(0, thrust_N)` and NaN-checked — a
//     sensor glitch must not unleash uncontrolled motion.
//   * `compute_release_event()` returns a zero ReleaseEvent if `released_`
//     is false, so unreleased queries cannot leak stale tip-off data.
//
// =============================================================================
// Industry baseline anchor
// =============================================================================
// Anchored to NAVAIR 01-AIM9 §3.4 (AIM-9 from LAU-7 rail) + M270 MLRS
// published dispersion (Carlucci & Jacobson "Ballistics" §10.4). See
// `BASELINE_REGISTRY.yaml::launcher-rail-aim9` (J-R7.21.4 entry).

#pragma once

#include <cstdint>
#include <optional>

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/firing_inertial_translation.hpp"
#include "jihad/sim/runge_kutta_gill_4.hpp"

namespace jihad::sim::launchers {

// CLOSED-ENUM (Rule #24): the generic rail stays on semi-implicit Euler.
// LegacyGillOutputPhase is an explicitly authored design/reference
// compatibility contract for source decks whose output callback precedes the
// four Gill derivative stages. It is never inferred from vehicle identity.
enum class RailIntegrationMode : std::uint8_t {
  SemiImplicitEuler = 0,
  LegacyGillOutputPhase = 1,
};

// ---------------------------------------------------------------------------
// RailLauncher — 1-DOF rail constraint with friction + hold-down + tip-off
// ---------------------------------------------------------------------------

class RailLauncher final : public ILauncherModel {
public:
  enum class SupportGravityProjection {
    // Resolve the support load from the complete gravity vector. This is the
    // default physical model for launchers whose support reacts to the local
    // plumb direction, including horizontal harmonics.
    FullVector,
    // Resolve the support load from a local-vertical vector whose magnitude
    // equals the selected gravity model. This reproduces source decks that
    // retain J2 magnitude but formulate rail tip-off as |g|*cos(elevation).
    LocalVerticalMagnitude,
  };

  enum class SupportAxialAeroSemantics {
    // Preserve the signed body-X aerodynamic force produced by the active
    // plant. This is the general physical default.
    PhysicalForce,
    // Reproduce source decks that authored a separate launcher CAA(M,Re)
    // surface and summed +CAA*q*S into body-X while constrained. This mode is
    // compatibility-only because that positive sign is not physical drag.
    RecoveredPositiveCoefficientGrid,
  };

  enum class SupportPitchAttitudeSemantics {
    // Evaluate the support gravity arm from the current boundary attitude.
    // This is the general physical default.
    CurrentBoundary,
    // Reproduce source decks whose output ordering evaluated the support
    // moment before refreshing the boundary Euler attitude.
    RecoveredPreviousBoundary,
  };

  enum class SupportPitchReferenceFrame {
    // Interpret the support attitude in the launch-fixed rotating coordinate
    // frame. This is the general physical default: the launcher and vehicle
    // attitude share the same Earth-fixed basis.
    CoordinateRelative,
    // Interpret the authored local-vertical support angle in the inertial
    // basis that coincided with the launch frame at t=0. This reproduces
    // source decks whose Euler attitude remained inertial while their
    // translational state was projected into an Earth-fixed firing frame.
    LaunchInertial,
  };

  enum class SupportTranslationConstraint {
    // Preserve all three translational acceleration components during the
    // distributed-support handoff. This is the general physical default.
    ThreeDimensional,
    // Constrain the handoff to the longitudinal launch plane spanned by the
    // rail axis and local vertical. This represents a launcher whose lateral
    // guide still reacts the crossrange gravity component while pitch-plane
    // tip-off is free to develop.
    LongitudinalPlane,
  };

  enum class SupportAccelerometerSemantics {
    // Report the specific force realized by the constrained trajectory. This
    // includes the launcher reaction and remains the physical default for
    // every rail that does not author a compatibility policy.
    ExecutedConstraintSpecificForce,
    // Report the unconstrained plant non-gravity force divided by mass while
    // the launcher still owns the trajectory. This reproduces source decks
    // whose controller input was formed from fngb/mass before launcher
    // reactions were applied to translation.
    FreeBodyForceOverMass,
  };

  struct Config {
    Scalar rail_length_m = 9.5;              // physical rail length (m)
    Scalar rail_effective_length_m = 4.85;   // CG-to-tip clearance (m)
    Scalar rail_friction_coefficient = 0.10; // Coulomb μ, dimensionless
    Scalar tip_off_time_constant_s = 0.05;   // Carlucci §10 τ, seconds
    // Optional distributed rear-support handoff.  Zero keeps the
    // simplified impulse-at-release model above.  When non-zero, the
    // launcher integrates gravity tip-off across the final section of the
    // rail using the plant's live CG, Iyy and gravity hints.
    Scalar support_transition_length_m = 0.0;
    Scalar support_station_from_nose_m = 0.0;
    Scalar support_normal_force_bias = 0.0;
    Scalar support_friction_scale = 1.0;
    SupportGravityProjection support_gravity_projection =
        SupportGravityProjection::FullVector;
    SupportAxialAeroSemantics support_axial_aero_semantics =
        SupportAxialAeroSemantics::PhysicalForce;
    SupportPitchAttitudeSemantics support_pitch_attitude_semantics =
        SupportPitchAttitudeSemantics::CurrentBoundary;
    SupportPitchReferenceFrame support_pitch_reference_frame =
        SupportPitchReferenceFrame::CoordinateRelative;
    SupportTranslationConstraint support_translation_constraint =
        SupportTranslationConstraint::ThreeDimensional;
    SupportAccelerometerSemantics support_accelerometer_semantics =
        SupportAccelerometerSemantics::ExecutedConstraintSpecificForce;
    // The generic launcher keeps the established semi-implicit update.
    // The legacy mode advances only this launcher-owned compatibility profile
    // through the recovered four-stage recurrence; the system integrator and
    // every non-opted-in vehicle remain RK4/semi-implicit as authored.
    RailIntegrationMode integration_mode =
        RailIntegrationMode::SemiImplicitEuler;
    ReleaseTrigger trigger = {
        TriggerKind::ExitVelocity,
        5.0, // threshold m/s — MIL-HDBK-1751 §4.5 tactical default
        1.0, // fallback s — must release within 1 s regardless
    };
  };

  // Default-construct: uses Config{} (validated at runtime).
  RailLauncher();

  // Config-driven constructor (test entrypoint).
  explicit RailLauncher(const Config &cfg);

  // Factory-side constructor (matches `JIHAD_REGISTER_LAUNCHER` signature).
  // Parses keys from `cfg`; falls back to Config{} defaults for missing
  // ones. Unknown keys are ignored (forward-compat per Rule #24).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
  explicit RailLauncher(const nlohmann::json &cfg);
#endif

  ~RailLauncher() override = default;

  // JSON parser exposed for tests (and for the wizard's Page 2.3 preview).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
  static Config parse_config(const nlohmann::json &cfg);
#endif

  // ILauncherModel implementation -----------------------------------------

  const char *archetype_id() const noexcept override { return "rail"; }

  void initialize(const Vector3 &site_pos_ned,
                  const Vector4 &site_orient_quat) override;

  bool step(Scalar t_s, Scalar dt_s, ConstrainedState &state) override;

  [[nodiscard]] LauncherStatus status() const noexcept override {
    return status_;
  }

  const ReleaseTrigger &release_trigger() const noexcept override {
    return cfg_.trigger;
  }

  ReleaseEvent compute_release_event() const override;

  // J-R7.21.20 — CEP contribution from rail-tip alignment + bipod
  // tolerance. NAVAIR LAU-7 manual cites ~0.5 m at-rail-exit
  // dispersion for AIM-9-class systems. @req SR-LAUNCH-METRICS-001
  Scalar default_cep_m() const noexcept override { return 0.5; }

  // Diagnostics + test hooks (read-only, no virtual cost) -----------------

  Scalar rail_distance_m() const noexcept { return dist_along_; }
  Scalar velocity_along_rail_m_s() const noexcept { return v_along_; }
  Scalar support_pitch_delta_rad() const noexcept {
    return transition_pitch_rad_;
  }
  const Vector3 &rail_axis_ned() const noexcept { return rail_axis_ned_; }
  const Vector4 &site_orient_quat() const noexcept { return site_orient_quat_; }
  bool is_released() const noexcept { return released_; }
  const Config &config() const noexcept { return cfg_; }

private:
  // Standard gravity (CODATA + ICAO ISA SL). Same constant the legacy
  // Python `LaunchRailModel` used.
  static constexpr Scalar g0_ = 9.80665;

  Config cfg_{};
  LauncherStatus status_{};
  Vector3 site_pos_ned_ = Vector3::Zero();
  Vector3 rail_axis_ned_ = Vector3::Zero(); // unit, body-X in NED
  Vector4 site_orient_quat_ = IdentityQuat();
  Scalar v_along_ = 0.0;
  Scalar dist_along_ = 0.0;
  Scalar transition_pitch_rad_ = 0.0;
  Scalar lagged_support_pitch_rad_ = 0.0;
  Scalar transition_pitch_rate_rad_s_ = 0.0;
  Vector4 recovered_attitude_quat_ = IdentityQuat();
  Vector3 recovered_omega_body_rad_s_ = Vector3::Zero();
  std::optional<::jihad::sim::FiringInertialTranslationFrame>
      recovered_firing_inertial_frame_{};
  ::jihad::sim::FiringInertialTranslationState
      recovered_firing_inertial_translation_state_{};
  ::jihad::sim::FiringInertialAngularState
      recovered_firing_inertial_angular_state_{};
  // The constrained plant advances the same 15 coordinates as free flight.
  // Both persistent Gill vectors cross the release boundary atomically.
  ::jihad::sim::RungeKuttaGill4PlantMemory runge_kutta_gill_4_memory_{};
  bool released_ = false;
  Scalar release_time_s_ = 0.0;
};

} // namespace jihad::sim::launchers
