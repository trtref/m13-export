// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/flight_phase.hpp — 16-phase flight state machine.
// @req SR-FPH-PHASE-STATE-001
//
// Parity with 6DOF_v4_pure/dynamics/flight_phase.py.  Drives high-level
// guidance / staging logic by classifying the current flight regime into one
// of 16 PX4-compatible phases.
//
// Natural phases (0-14):  SAFE_ON_PAD → PREFLIGHT → ARMED → LAUNCH →
//                         POWERED_ASCENT → BURNOUT → COAST_ASCENT or
//                         NEAR_SPACE_ASCENT → EXOATM_COAST → APOGEE →
//                         MIDCOURSE → TERMINAL → IMPACT_PREP → IMPACT →
//                         MISSION_COMPLETE.
// Degraded phase:          SAFE_MODE (255).
//
// Stage separation is intentionally not owned here.  The signed GNC policy is
// evaluated by MassPropertiesModel and Simulator; this class only classifies
// the resulting flight regime.

#pragma once

#include "jihad/common/types.hpp"
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>

namespace jihad::dynamics {

// CLOSED-ENUM (Rule #24): adding FlightPhase requires:
//   - ~35 switch/case sites (grep "case FlightPhase" — 47 files reference it)
//   - flight_phase.cpp, guidance/*.cpp, closed_loop_runner.cpp
//   - DAL B reviewer pass (drives guidance/staging state machine)
// Rationale: 15 natural phases cover the lifecycle; SafeMode represents a
// latched degraded runtime state entered only by an explicit safety owner.
// There is deliberately no operator-commanded in-flight abort phase.
enum class FlightPhase : int {
    SafeOnPad = 0,
    Preflight = 1,
    Armed = 2,
    Launch = 3,
    PoweredAscent = 4,
    Burnout = 5,
    CoastAscent = 6,
    NearSpaceAscent = 7,
    ExoatmCoast = 8,
    Apogee = 9,
    Midcourse = 10,
    Terminal = 11,
    ImpactPrep = 12,
    Impact = 13,
    MissionComplete = 14,
    SafeMode = 255,
};

enum class BurnoutEvidenceMode : std::uint8_t {
    ThrustAndAcceleration = 0,
    ScheduledTimeAndAcceleration = 1,
};

// Stable, closed transition taxonomy carried all the way to the operator.
// The numeric values are part of NavState v3; append only and update the
// C++/Python/TypeScript wire mirrors when extending it.
enum class FlightPhaseTransitionReason : std::uint8_t {
    Initialization = 0,
    AutoArmInitialization = 1,
    FreeFlightInitialization = 2,
    PreflightComplete = 3,
    ArmedCommanded = 4,
    LaunchAccelerationConfirmed = 5,
    LaunchHoldElapsed = 6,
    BurnoutConfirmed = 7,
    BurnoutHoldNearSpace = 8,
    BurnoutHoldCoast = 9,
    TerminalRangeReached = 10,
    TerminalAltitudeReached = 11,
    NearSpaceBoundaryReached = 12,
    ExoatmosphereBoundaryReached = 13,
    ApogeeConfirmed = 14,
    ApogeeHoldElapsed = 15,
    DescentTerminalAltitude = 16,
    ImpactPrepAltitude = 17,
    ImpactAltitude = 18,
    ImpactHoldElapsed = 19,
    StageSeparationComplete = 20,
    NavigationFailure = 21,
    ExternalSafetyRequest = 22,
};

enum class BurnoutEvidence : std::uint8_t {
    None = 0,
    ThrustAndAcceleration = 1,
    ScheduledTimeAndAcceleration = 2,
};

struct FlightPhaseStatus {
    FlightPhase phase = FlightPhase::SafeOnPad;
    Scalar phase_start_time_s = 0.0;
    std::uint32_t phase_epoch = 0;
    FlightPhaseTransitionReason transition_reason =
        FlightPhaseTransitionReason::Initialization;
    BurnoutEvidence burnout_evidence = BurnoutEvidence::None;
    Scalar burnout_accel_body_x_m_s2 = 0.0;
    Scalar burnout_threshold_m_s2 = 0.0;
};

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
struct FlightPhaseConfig {
    // Burnout detection
    Scalar burnout_time = 5.0;                       // s
    Scalar burnout_accel_g = 1.0;                    // multiplied by g₀
    Scalar burnout_hold_s = 0.2;                     // s
    Scalar burnout_detection_ratio = 0.8;            // start watching after 80%
    Scalar burnout_thrust_threshold_n = 100.0;       // N
    BurnoutEvidenceMode burnout_evidence_mode =
        BurnoutEvidenceMode::ThrustAndAcceleration;

    // Apogee detection
    Scalar apogee_vz_threshold = 5.0;                // m/s upward (NED: −5)
    Scalar apogee_zero_threshold = 0.5;              // m/s near zero
    Scalar apogee_hold_s = 0.5;                      // s

    // Altitude / density gates
    Scalar near_space_altitude_m = 40000.0;
    Scalar exoatm_altitude_m = 100000.0;
    Scalar near_space_density_kg_m3 = 0.01;
    Scalar exoatm_density_kg_m3 = 1e-5;

    // Terminal-phase gates
    Scalar terminal_altitude_m = 5000.0;
    Scalar impact_prep_altitude_m = 100.0;
    Scalar impact_altitude_m = 10.0;
    // J-AIR.GNC.REALIZE.2 — terminal homing handoff RANGE (m). When a target
    // range is known (the simulator passes it into update()), the free-flight
    // glide/cruise hands off CoastAscent→Terminal once within this slant range of
    // the target — so the terminal homing law (PN) engages near the target with a
    // good geometry, instead of the altitude-only handoff that fired far from a
    // shallow-descending cruise (lrasm) or never for a glide that overflew (x43).
    // 0 ⇒ disabled (range handoff off; altitude handoff still applies as before).
    Scalar terminal_range_m = 0.0;

    // Hold times for transient phases
    Scalar launch_hold_s = 0.5;
    Scalar burnout_phase_hold_s = 0.5;
    Scalar apogee_phase_hold_s = 1.0;
    Scalar impact_hold_s = 0.5;

    // Long-range mode (ECEF position) — affects how vertical velocity is derived.
    bool long_range_mode = false;

    // Auto-arm for simulation (skip preflight checks).
    bool auto_arm = false;

    // J-AIR.2.1 (G3) — start the state machine already in free flight
    // (CoastAscent), pre-armed + burnout-detected. An air-dropped UNPOWERED
    // glider never produces the thrust spike the Armed→Launch transition keys
    // on (accel_body.x > 2 g), so without this it stays stuck at Armed and the
    // glide / cruise laws (gated at FlightPhase ≥ 5) never engage. When true the
    // vehicle enters at CoastAscent so the post-boost guidance runs from t = 0.
    // Derived from the preset's intrinsic unpowered flag (Rule #37), never the
    // default for a ground/boosted launch.
    bool start_in_free_flight = false;
};

// ---------------------------------------------------------------------------
// FlightPhaseManager
// ---------------------------------------------------------------------------
class FlightPhaseManager {
   public:
    explicit FlightPhaseManager(FlightPhaseConfig config);

    // Update the state machine.  state6 = [pos_x, pos_y, pos_z, vx, vy, vz].
    // vertical_velocity overrides the derived vz if provided; otherwise:
    //   long-range mode: vz = -dot(velocity, pos_unit)  (radial-up positive)
    //   normal mode    : vz = state6[5]                 (NED frame)
    // ``range_to_target_m`` (J-AIR.GNC.REALIZE.2): slant range to the engagement
    // target (m). Defaults to +∞ ⇒ "unknown" (legacy callers / tests keep the
    // altitude-only handoff). When finite AND ``terminal_range_m > 0`` it drives
    // the free-flight terminal homing handoff (range-primary, see update()).
    FlightPhase update(Scalar t,
                       const Vector6& state6,
                       Scalar thrust,
                       const Vector3& accel_body,
                       Scalar density,
                       Scalar altitude,
                       std::optional<Scalar> vertical_velocity = std::nullopt,
                       Scalar range_to_target_m =
                           std::numeric_limits<Scalar>::infinity());

    // ----- State accessors --------------------------------------------------
    FlightPhase phase() const noexcept { return phase_; }
    Scalar phase_start_time() const noexcept { return phase_start_time_; }
    FlightPhaseStatus status() const noexcept;
    std::uint32_t phase_epoch() const noexcept { return phase_epoch_; }
    FlightPhaseTransitionReason transition_reason() const noexcept {
        return transition_reason_;
    }
    bool burnout_detected() const noexcept { return burnout_detected_; }
    bool armed() const noexcept { return armed_; }
    bool preflight_checks_complete() const noexcept {
        return preflight_checks_complete_;
    }
    const FlightPhaseConfig& config() const noexcept { return cfg_; }

    // ----- Pre-launch state mutators ---------------------------------------
    void set_preflight_complete(bool v) noexcept { preflight_checks_complete_ = v; }
    void set_armed(bool v) noexcept { armed_ = v; }

    // Explicit terminal safety transition. SafeMode was historically present
    // in the enum but unreachable; safety owners now enter it deliberately and
    // the transition is latched/idempotent. A non-finite or time-regressing
    // request is rejected without mutating the current phase identity.
    bool enter_safe_mode(
        Scalar t,
        FlightPhaseTransitionReason reason =
            FlightPhaseTransitionReason::ExternalSafetyRequest) noexcept;

    // Consume a separation event already authorized and executed by the
    // signed GNC/MassProperties path.  This does not evaluate conditions or
    // command hardware; it only resets phase-classification state for the
    // newly active powered stage.
    bool notify_stage_separation(Scalar t, Scalar next_stage_burnout_s);

    // ----- Free helpers exposed for testing --------------------------------
    static const char* phase_name(FlightPhase p) noexcept;

   private:
    FlightPhaseConfig cfg_;

    // State
    FlightPhase phase_ = FlightPhase::SafeOnPad;
    Scalar phase_start_time_ = 0.0;
    std::uint32_t phase_epoch_ = 0;
    FlightPhaseTransitionReason transition_reason_ =
        FlightPhaseTransitionReason::Initialization;
    bool preflight_checks_complete_ = false;
    bool armed_ = false;
    bool burnout_detected_ = false;
    std::optional<Scalar> burnout_detection_start_;
    BurnoutEvidence burnout_evidence_ = BurnoutEvidence::None;
    Scalar burnout_accel_body_x_m_s2_ = 0.0;

    // Apogee detection
    std::optional<Scalar> previous_vz_;
    bool was_ascending_ = false;
    std::optional<Scalar> apogee_detection_start_;

    // Helpers
    bool check_apogee_condition(Scalar vz, Scalar t);
    void reset_apogee_detection();
    bool transition_to(FlightPhase next, Scalar t,
                       FlightPhaseTransitionReason reason) noexcept;
};

}  // namespace jihad::dynamics
