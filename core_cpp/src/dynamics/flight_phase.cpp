// SPDX-License-Identifier: Apache-2.0
// jihad/dynamics/flight_phase.cpp — Implementation of the 16-phase FSM.
// @req SR-FPH-SEP-001 SR-FPH-PHASE-STATE-001
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/flight_phase.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::dynamics {

namespace {
constexpr Scalar G0 = 9.80665;
}  // namespace

// ===========================================================================
// Construction
// ===========================================================================
FlightPhaseManager::FlightPhaseManager(FlightPhaseConfig config)
    : cfg_(std::move(config)) {
    if (cfg_.auto_arm) {
        preflight_checks_complete_ = true;
        armed_ = true;
        phase_ = FlightPhase::Armed;
        transition_reason_ =
            FlightPhaseTransitionReason::AutoArmInitialization;
    }

    // J-AIR.2.1 (G3) — an air-dropped UNPOWERED glider enters already in free
    // flight (post-boost): there is no thrust spike to trigger Armed→Launch, so
    // begin at CoastAscent, pre-armed + burnout-detected. The post-boost
    // guidance (glide / cruise, gated at FlightPhase ≥ CoastAscent) then engages
    // from t = 0 instead of the machine stalling at Armed forever.
    if (cfg_.start_in_free_flight) {
        preflight_checks_complete_ = true;
        armed_ = true;
        burnout_detected_ = true;
        phase_ = FlightPhase::CoastAscent;
        transition_reason_ =
            FlightPhaseTransitionReason::FreeFlightInitialization;
    }
}

bool FlightPhaseManager::check_apogee_condition(Scalar vz, Scalar t) {
    if (previous_vz_.has_value()) {
        const bool was_ascending = *previous_vz_ < -cfg_.apogee_vz_threshold;
        const bool is_near_zero_or_descending = vz > -cfg_.apogee_zero_threshold;

        if (was_ascending) {
            was_ascending_ = true;
        }

        if (was_ascending_ && is_near_zero_or_descending) {
            if (!apogee_detection_start_.has_value()) {
                apogee_detection_start_ = t;
            } else if (t - *apogee_detection_start_ > cfg_.apogee_hold_s) {
                previous_vz_ = vz;
                return true;
            }
        } else {
            apogee_detection_start_.reset();
        }
    }
    previous_vz_ = vz;
    return false;
}

void FlightPhaseManager::reset_apogee_detection() {
    was_ascending_ = false;
    previous_vz_.reset();
    apogee_detection_start_.reset();
}

bool FlightPhaseManager::transition_to(
    FlightPhase next, Scalar t,
    FlightPhaseTransitionReason reason) noexcept {
    if (next == phase_ || !std::isfinite(t) || t < phase_start_time_) {
        return false;
    }
    phase_ = next;
    phase_start_time_ = t;
    ++phase_epoch_;
    transition_reason_ = reason;
    return true;
}

FlightPhaseStatus FlightPhaseManager::status() const noexcept {
    FlightPhaseStatus out;
    out.phase = phase_;
    out.phase_start_time_s = phase_start_time_;
    out.phase_epoch = phase_epoch_;
    out.transition_reason = transition_reason_;
    out.burnout_evidence = burnout_evidence_;
    out.burnout_accel_body_x_m_s2 = burnout_accel_body_x_m_s2_;
    out.burnout_threshold_m_s2 = cfg_.burnout_accel_g * G0;
    return out;
}

bool FlightPhaseManager::enter_safe_mode(
    Scalar t, FlightPhaseTransitionReason reason) noexcept {
    if (phase_ == FlightPhase::SafeMode) {
        return false;
    }
    if (reason != FlightPhaseTransitionReason::NavigationFailure &&
        reason != FlightPhaseTransitionReason::ExternalSafetyRequest) {
        return false;
    }
    return transition_to(FlightPhase::SafeMode, t, reason);
}

bool FlightPhaseManager::notify_stage_separation(
    Scalar t, Scalar next_stage_burnout_s) {
    if (!std::isfinite(t) || !std::isfinite(next_stage_burnout_s) ||
        next_stage_burnout_s <= 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "FlightPhaseManager::notify_stage_separation requires finite "
            "time and positive next-stage burnout time."));
    }
    cfg_.burnout_time = next_stage_burnout_s;
    burnout_detected_ = false;
    burnout_detection_start_.reset();
    burnout_evidence_ = BurnoutEvidence::None;
    burnout_accel_body_x_m_s2_ = 0.0;
    reset_apogee_detection();
    return transition_to(
        FlightPhase::PoweredAscent, t,
        FlightPhaseTransitionReason::StageSeparationComplete);
}

// ===========================================================================
// Update — main state machine
// ===========================================================================
FlightPhase FlightPhaseManager::update(Scalar t, const Vector6& state6,
                                        Scalar thrust, const Vector3& accel_body,
                                        Scalar density, Scalar altitude,
                                        std::optional<Scalar> vertical_velocity,
                                        Scalar range_to_target_m) {
    // Derive vz if not provided.
    Scalar vz{};
    if (vertical_velocity.has_value()) {
        vz = *vertical_velocity;
    } else if (cfg_.long_range_mode) {
        const Vector3 pos(state6(0), state6(1), state6(2));
        const Vector3 vel(state6(3), state6(4), state6(5));
        const Scalar radius = pos.norm();
        if (radius > 0.0) {
            const Vector3 radial_hat = pos / radius;
            vz = -vel.dot(radial_hat);
        } else {
            vz = state6(5);
        }
    } else {
        vz = state6(5);
    }

    // ----- Phase transitions -------------------------------------------
    switch (phase_) {
        case FlightPhase::SafeOnPad:
            if (preflight_checks_complete_) {
                (void)transition_to(
                    FlightPhase::Preflight, t,
                    FlightPhaseTransitionReason::PreflightComplete);
            }
            break;
        case FlightPhase::Preflight:
            if (armed_) {
                (void)transition_to(
                    FlightPhase::Armed, t,
                    FlightPhaseTransitionReason::ArmedCommanded);
            }
            break;
        case FlightPhase::Armed:
            if (accel_body(0) > 2.0 * G0) {
                (void)transition_to(
                    FlightPhase::Launch, t,
                    FlightPhaseTransitionReason::
                        LaunchAccelerationConfirmed);
            }
            break;
        case FlightPhase::Launch:
            if (t - phase_start_time_ > cfg_.launch_hold_s) {
                (void)transition_to(
                    FlightPhase::PoweredAscent, t,
                    FlightPhaseTransitionReason::LaunchHoldElapsed);
            }
            break;
        case FlightPhase::PoweredAscent: {
            const Scalar elapsed = t - phase_start_time_;
            const Scalar threshold_acc = cfg_.burnout_accel_g * G0;
            if (elapsed > cfg_.burnout_time * cfg_.burnout_detection_ratio) {
                const bool thrust_confirms_burnout =
                    cfg_.burnout_evidence_mode ==
                        BurnoutEvidenceMode::ScheduledTimeAndAcceleration ||
                    thrust < cfg_.burnout_thrust_threshold_n;
                if (accel_body(0) < threshold_acc && thrust_confirms_burnout) {
                    if (!burnout_detection_start_.has_value()) {
                        burnout_detection_start_ = t;
                    } else if (t - *burnout_detection_start_ >
                               cfg_.burnout_hold_s) {
                        burnout_evidence_ =
                            cfg_.burnout_evidence_mode ==
                                    BurnoutEvidenceMode::
                                        ScheduledTimeAndAcceleration
                                ? BurnoutEvidence::
                                      ScheduledTimeAndAcceleration
                                : BurnoutEvidence::ThrustAndAcceleration;
                        burnout_accel_body_x_m_s2_ = accel_body(0);
                        (void)transition_to(
                            FlightPhase::Burnout, t,
                            FlightPhaseTransitionReason::BurnoutConfirmed);
                        burnout_detected_ = true;
                    }
                } else {
                    burnout_detection_start_.reset();
                }
            }
            break;
        }
        case FlightPhase::Burnout:
            if (t - phase_start_time_ > cfg_.burnout_phase_hold_s) {
                if (altitude > cfg_.near_space_altitude_m ||
                    density < cfg_.near_space_density_kg_m3) {
                    (void)transition_to(
                        FlightPhase::NearSpaceAscent, t,
                        FlightPhaseTransitionReason::BurnoutHoldNearSpace);
                } else {
                    (void)transition_to(
                        FlightPhase::CoastAscent, t,
                        FlightPhaseTransitionReason::BurnoutHoldCoast);
                }
            }
            break;
        case FlightPhase::CoastAscent:
            // J-AIR.2/3 + J-AIR.GNC.REALIZE.2 terminal handoff — an air-dropped
            // glider/cruiser hands off CoastAscent→Terminal so the terminal
            // homing law (PN) runs the precise endgame. Without this the FSM
            // stays in CoastAscent forever: a glide never ascends, so the apogee
            // path below never fires (it needs ascending-then-descending vz).
            //
            // The handoff is RANGE-PRIMARY when the target range is known (the
            // simulator passes it + terminal_range_m > 0): hand off once within
            // terminal_range_m of the target, so PN engages NEAR the target with
            // a good geometry. This fixes the altitude-only handoff that fired
            // far from a shallow-descending cruise (lrasm reached the target's
            // down-range still high) and never near a glide that overflew
            // (x43). When the range is unknown (no target / legacy caller) it
            // falls back to the altitude+descent trigger (the glider behaviour
            // that already hits). Scoped to air-launch (start_in_free_flight) ⇒
            // zero effect on the normal boost→apogee ballistic path.
            {
                const bool range_known = std::isfinite(range_to_target_m);
                const bool by_range =
                    range_known && cfg_.terminal_range_m > Scalar{0} &&
                    range_to_target_m < cfg_.terminal_range_m;
                // Altitude fallback only when the range is NOT the active trigger
                // (no target range, or range handoff disabled) — a descending
                // free-flight body below the terminal altitude.
                const bool by_altitude =
                    !(range_known && cfg_.terminal_range_m > Scalar{0}) &&
                    vz > Scalar{1.0} && altitude < cfg_.terminal_altitude_m;
                if (cfg_.start_in_free_flight && (by_range || by_altitude)) {
                    (void)transition_to(
                        FlightPhase::Terminal, t,
                        by_range
                            ? FlightPhaseTransitionReason::TerminalRangeReached
                            : FlightPhaseTransitionReason::
                                  TerminalAltitudeReached);
                    break;
                }
            }
            if (altitude > cfg_.near_space_altitude_m ||
                density < cfg_.near_space_density_kg_m3) {
                (void)transition_to(
                    FlightPhase::NearSpaceAscent, t,
                    FlightPhaseTransitionReason::NearSpaceBoundaryReached);
            } else if (check_apogee_condition(vz, t)) {
                (void)transition_to(
                    FlightPhase::Apogee, t,
                    FlightPhaseTransitionReason::ApogeeConfirmed);
                reset_apogee_detection();
            }
            break;
        case FlightPhase::NearSpaceAscent:
            if (altitude > cfg_.exoatm_altitude_m ||
                density < cfg_.exoatm_density_kg_m3) {
                (void)transition_to(
                    FlightPhase::ExoatmCoast, t,
                    FlightPhaseTransitionReason::
                        ExoatmosphereBoundaryReached);
            } else if (check_apogee_condition(vz, t)) {
                (void)transition_to(
                    FlightPhase::Apogee, t,
                    FlightPhaseTransitionReason::ApogeeConfirmed);
                reset_apogee_detection();
            }
            break;
        case FlightPhase::ExoatmCoast:
            if (check_apogee_condition(vz, t)) {
                (void)transition_to(
                    FlightPhase::Apogee, t,
                    FlightPhaseTransitionReason::ApogeeConfirmed);
                reset_apogee_detection();
            }
            break;
        case FlightPhase::Apogee:
            if (t - phase_start_time_ > cfg_.apogee_phase_hold_s) {
                (void)transition_to(
                    FlightPhase::Midcourse, t,
                    FlightPhaseTransitionReason::ApogeeHoldElapsed);
            }
            break;
        case FlightPhase::Midcourse:
            if (altitude < cfg_.terminal_altitude_m && vz > 0.0) {
                (void)transition_to(
                    FlightPhase::Terminal, t,
                    FlightPhaseTransitionReason::DescentTerminalAltitude);
            }
            break;
        case FlightPhase::Terminal:
            if (altitude < cfg_.impact_prep_altitude_m) {
                (void)transition_to(
                    FlightPhase::ImpactPrep, t,
                    FlightPhaseTransitionReason::ImpactPrepAltitude);
            }
            break;
        case FlightPhase::ImpactPrep:
            if (altitude < cfg_.impact_altitude_m) {
                (void)transition_to(
                    FlightPhase::Impact, t,
                    FlightPhaseTransitionReason::ImpactAltitude);
            }
            break;
        case FlightPhase::Impact:
            if (t - phase_start_time_ > cfg_.impact_hold_s) {
                (void)transition_to(
                    FlightPhase::MissionComplete, t,
                    FlightPhaseTransitionReason::ImpactHoldElapsed);
            }
            break;
        case FlightPhase::MissionComplete:
        case FlightPhase::SafeMode:
            break;
    }

    return phase_;
}

const char* FlightPhaseManager::phase_name(FlightPhase p) noexcept {
    switch (p) {
        case FlightPhase::SafeOnPad: return "SafeOnPad";
        case FlightPhase::Preflight: return "Preflight";
        case FlightPhase::Armed: return "Armed";
        case FlightPhase::Launch: return "Launch";
        case FlightPhase::PoweredAscent: return "PoweredAscent";
        case FlightPhase::Burnout: return "Burnout";
        case FlightPhase::CoastAscent: return "CoastAscent";
        case FlightPhase::NearSpaceAscent: return "NearSpaceAscent";
        case FlightPhase::ExoatmCoast: return "ExoatmCoast";
        case FlightPhase::Apogee: return "Apogee";
        case FlightPhase::Midcourse: return "Midcourse";
        case FlightPhase::Terminal: return "Terminal";
        case FlightPhase::ImpactPrep: return "ImpactPrep";
        case FlightPhase::Impact: return "Impact";
        case FlightPhase::MissionComplete: return "MissionComplete";
        case FlightPhase::SafeMode: return "SafeMode";
    }
    return "Unknown";
}

}  // namespace jihad::dynamics
