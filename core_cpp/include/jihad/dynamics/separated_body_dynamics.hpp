// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-RECONTACT-001
// CATEGORY: flight_essential
//
// jihad/dynamics/separated_body_dynamics.hpp — Permanent physics for
// post-separation lower-stage tracking + CPA (Closest Point of
// Approach) analysis against the upper (still-flying) stage.
//
// J-FAULT.4.1 (Phase 4 sub-session D.1, 2026-06-07) — SIBLING of
// J-FAULT.2.3 FinLossModel + J-FAULT.3.4 PogoModel in pattern: a
// standalone permanent physics class owned directly by the
// `Simulator` (NOT routed through an injector manager). The
// Simulator constructs it lazily on `set_recontact_tracking_event`
// + calls `update(t, dt, upper_pos, upper_vel, density)` per tick
// AFTER the propulsion + aero advance so the upper-stage state
// fed in is the current canonical world position + velocity of
// the still-flying stage. The model integrates the separated
// (lower) body's ballistic trajectory + tracks the running-minimum
// distance between the two bodies — the CPA. When CPA falls below
// the operator-authored `recontact_threshold_m`, `recontact_warning()`
// flips true (catastrophic in real flight — the lower stage has
// drifted close enough to the upper to risk re-impact).
//
// CATEGORY: flight_essential (NOT design_only)
// Rationale: post-separation recontact is a flight-critical event
// the FCS / FDIR must be aware of for two reasons:
//   (a) the FDIR can detect impending recontact from telemetry +
//       the running CPA estimate and warn ground (Falcon 9
//       "grasshopper" recontact mitigation pattern);
//   (b) the autopilot may need to command an attitude offset or
//       evasive Δv on the upper stage if a CPA threshold is
//       crossed (Atlas-V SRB-jettison sequence).
//
// Mechanism: the model owns 4 pieces of state:
//   1. `scheduled_` (optional RecontactTrackingEvent) — operator-
//                                                       authored event
//   2. `separated_pos_m_` + `separated_vel_m_s_`   — ballistic
//                                                    integration state
//                                                    of the lower
//                                                    stage in world (NED)
//   3. `cpa_min_m_` + `cpa_time_s_`                — running-minimum
//                                                    distance + the t at
//                                                    which it occurred
//   4. `initialized_`                              — true once the
//                                                    schedule has fired
//                                                    + we hold a valid
//                                                    separated-body state
//
// Simulator queries `is_active()` per tick + calls
// `update(t, dt, upper_pos, upper_vel, density)` to advance the
// ballistic integration + refresh the CPA running minimum. The
// model is `flight_essential` (CATEGORY: flight_essential — see
// below). Unlike `EngineFaultManager` (design_only, bridge between
// flight_essential thrust path + design_only injectors), the
// SeparatedBodyDynamics model is permanent physics that the
// flight FCS / FDIR must be aware of (the autopilot may need to
// command an evasive Δv on the upper stage if recontact is
// imminent), so it lives directly next to the other dynamics
// models in the simulator.
//
// Approximation contract (Rule #34): see `APPROXIMATION_REGISTRY.yaml::
// recontact_tracking_ballistic_propagation`. The explicit-Euler
// drag-coupled ballistic propagation (constant CD × A) is a
// first-order model valid for sub-orbital trajectories in
// atmosphere. The 20 % error budget captures:
//   * Constant-CD assumption (real CD varies with Mach + α + body
//     attitude — full physics needs tumble-aware drag via D.3)
//   * Zero-wind assumption (truth ambient only — full physics
//     needs wind profile + uncertainty, deferred to Phase 18)
//   * No plume impingement coupling (D.2 lives separately — when
//     wired, the upper stage's plume can perturb the separated
//     body's drag + heating, deferred to J-FAULT.4.1.WIDER-SWEEP)
// `decision_class: advisory_only` until parity test against a
// 6-DOF separated-stage propagation (Falcon 9 grasshopper or
// Atlas-V SRB analysis lands).
//
// Rule cross-refs:
//   * Rule #6  — CATEGORY: flight_essential (lives next to flight code
//                because the FCS / FDIR must read the recontact state)
//   * Rule #12 — `update()` filters NaN/Inf in `t_now_s` / `dt_s` /
//                inputs via the isfinite guard (defensive against
//                adversarial integrator state); `cpa_distance_m()`
//                also rejects NaN/Inf by returning +∞ so the
//                downstream gate is robust. Inline assertion density
//                ≥ 1 per function (Holzmann Rule 5).
//   * Rule #13 — invalid `mass_kg` (≤0) / `recontact_threshold_m`
//                (≤0) / `max_track_duration_s` (≤0) rejected at the
//                Pydantic boundary (`_FaultRecontactTracking._post_init`);
//                the C++ class also rejects defensively in
//                `schedule()` for safety, but the loud refusal lives
//                at the Python wire.
//   * Rule #20 — `reset()` clears the scheduled event + separated body
//                state + cpa_min_m_ so Monte Carlo trials start byte-
//                identical (the no-event path produces zero state
//                change = bit-exact pre-J-FAULT.4.1 baseline because
//                the Simulator never instantiates the model when no
//                event is scheduled).
//   * Rule #23 — sibling of `FinLossModel` + `PogoModel`. The three
//                share the "permanent dynamics physics" pattern (model
//                owned by Simulator, queried per tick, lazy-construct
//                on first attach) but consume completely different
//                inputs + produce completely different outputs. No
//                shared base class because the contracts diverge.
//   * Rule #25 — every scalar carries a unit suffix
//                (`_s`, `_m`, `_kg`, `_m_s`, `_m2`).
//   * Rule #34 — explicit Euler with constant CD is a closed-form
//                approximation; the registry entry names the truth
//                source (planned 6-DOF separated-stage propagation) +
//                the declared 20 % error budget.
//   * Rule #41 — quantity handoff: separation event (mass_model_->
//                execute_separation) → SeparatedBodyDynamics initial
//                state. The continuity is enforced by the Simulator
//                calling `set_recontact_tracking_event` with the
//                upper stage's current pos+vel captured at the
//                schedule time (or at the first update() tick after
//                t_separation_s when the operator pre-arms).

#pragma once

#include "jihad/common/types.hpp"

#include <limits>
#include <optional>

namespace jihad::dynamics {

// ── RecontactTrackingEvent — operator-authored configuration ────────
//
// POD struct, no behaviour. Mirrors the wire shape exposed at the
// Pydantic boundary (`_FaultRecontactTracking`). The Simulator
// drains the scheduled event into the model via
// `set_recontact_tracking_event`; the model then waits for
// `t_now_s >= t_separation_s` in `update()` and initialises the
// separated body state.
//
// Field defaults pick a plausible "tactical-2-stage-class" recontact
// signature (0.5 s after launch, 1 m/s backward Δv on lower stage,
// 100 kg booster with 0.5 m² CD×A) so a freshly-constructed event
// produces a meaningful first CPA without forcing the caller to
// supply every field. Production callers will override most defaults
// from the operator UI.
//
// @req SR-DYN-RECONTACT-001
struct RecontactTrackingEvent {
    // Separation event time (seconds since sim start, >= 0). The
    // Pydantic boundary rejects negative values; the C++ schedule()
    // filters NaN/Inf defensively (Rule #12). Typically matches the
    // Simulator's separation event (mass_model_->execute_separation).
    Scalar t_separation_s = 0.0;
    // Initial separation Δv applied to the LOWER stage in the upper
    // stage's body frame at separation (typically negative on X axis
    // — booster pushed backward relative to upper stage). The world-
    // frame Δv = upper_stage_R_world × initial_delta_v_body. Magnitude
    // is the spring + pyro separation velocity (typical 0.5-2 m/s).
    Vector3 initial_delta_v_body_m_s = Vector3(-1.0, 0.0, 0.0);
    // Mass of the SEPARATED body (kg, > 0). Drives the ballistic
    // integration acceleration via Newton's 2nd law (a = F/m).
    // Typical booster mass: 50-500 kg for tactical classes.
    Scalar mass_kg = 100.0;
    // CD × reference area (m², > 0). Drives the aero drag force via
    // F_drag = 0.5 · ρ · v² · CD·A. Typical booster CD·A: 0.3-0.8 m².
    // Combined product because the separated body's reference area is
    // not always the body cross-section (tumbling boosters present
    // varying frontal area).
    Scalar cd_a_m2 = 0.5;
    // Safety threshold (m, > 0). When the running-minimum distance
    // between the separated body + upper stage falls below this,
    // recontact_warning() returns true. Typical: 5 m for tactical,
    // 50 m for space launchers (Falcon 9 grasshopper analysis used
    // 50 m as the engineering safety margin).
    Scalar recontact_threshold_m = 5.0;
    // Maximum time to track after t_separation_s (s, > 0). Beyond
    // this horizon the model stops integrating + reports the final
    // CPA. Typical: 30-60 s — longer than that and the separated
    // body has either re-impacted (caught by CPA threshold) or
    // dropped far enough behind that recontact is impossible.
    Scalar max_track_duration_s = 60.0;
};

// ── SeparatedBodyDynamics — permanent physics state ─────────────────
//
// Owns the scheduled event + separated body kinematic state + CPA
// running minimum. The model is stateful (advances `separated_pos_m_`
// + `separated_vel_m_s_` every tick after the schedule fires) but
// reset-able for Monte Carlo independence (Rule #20 — `reset()`
// clears every member so the no-event path stays byte-identical).
//
// Thread-safety: NOT thread-safe. The Simulator owns + mutates this
// model on its own tick thread; outside readers (telemetry, audit)
// must marshall through the Simulator (Rule #45 encapsulation).
class SeparatedBodyDynamics {
   public:
    /// Construct an inert model. Caller must schedule an event for
    /// the model to start tracking.
    SeparatedBodyDynamics() noexcept = default;

    /// Schedule a tracking event AND seed the separated body state
    /// from the upper stage's current position + velocity at
    /// separation. The Δv from `event.initial_delta_v_body_m_s` is
    /// added to the world-frame velocity (the caller passes the
    /// already-rotated Δv if a body-frame transform is needed; today
    /// we treat it as a small NED Δv since the upper stage attitude
    /// is typically near-vertical at staging — when the wider sweep
    /// lands a full body-frame transform, the caller-side responsibility
    /// will be documented). Replaces any prior scheduled event.
    /// Invalid inputs (NaN/Inf t_separation_s, mass_kg ≤ 0, cd_a_m2
    /// < 0, recontact_threshold_m ≤ 0, max_track_duration_s ≤ 0)
    /// are rejected silently — the model stays in the "no event
    /// scheduled" state. The Pydantic boundary
    /// (`_FaultRecontactTracking`) is the loud refusal path (Rule #13).
    void schedule(RecontactTrackingEvent event,
                  const Vector3& upper_stage_position_at_separation_m,
                  const Vector3& upper_stage_velocity_at_separation_m_s) noexcept;

    /// Drop the scheduled event AND zero the tracking state. Use
    /// `reset()` for the Monte Carlo trial boundary (equivalent
    /// behaviour — both clear everything).
    void clear_schedule() noexcept;

    /// Tick body — advance the separated body's ballistic integration
    /// + refresh the CPA running minimum. The caller passes the
    /// CURRENT upper stage position + velocity (typically the
    /// Simulator's world position + velocity post-propulsion+aero
    /// advance) + the current ambient density.
    ///
    /// Integration: explicit Euler with constant CD·A. The drag
    /// force is computed against the relative-air velocity (zero
    /// wind assumed today — the wider sweep adds a wind profile).
    /// Gravity is world-frame +Z (NED convention).
    ///
    /// Adversarial `t_now_s` / `dt_s` / inputs (NaN/Inf) are treated
    /// as a no-op so the model never silently advances state from
    /// a poisoned integrator (Rule #12 — mirror of FinLossModel /
    /// PogoModel `update()` patterns + the EKF `!isfinite(x) →
    /// reject` pattern in `core_cpp/src/nav/imm.cpp`).
    ///
    /// After `max_track_duration_s` since separation, the model
    /// becomes inactive (`is_active() == false`) + stops updating
    /// the CPA — the final value is preserved for telemetry.
    void update(Scalar t_now_s,
                Scalar dt_s,
                const Vector3& upper_stage_pos_m,
                const Vector3& upper_stage_vel_m_s,
                Scalar ambient_density_kg_m3) noexcept;

    /// True iff a recontact tracking event has been scheduled AND
    /// the current time has crossed t_separation_s AND we are still
    /// within the max_track_duration_s horizon. Returns false when
    /// no event is scheduled, when pre-onset, OR when the tracking
    /// horizon has expired.
    [[nodiscard]] bool is_active() const noexcept;

    /// Current world-frame position of the separated body (m, NED).
    /// Returns Zero when the model is inert.
    [[nodiscard]] Vector3 separated_body_position_m() const noexcept {
        return separated_pos_m_;
    }

    /// Current world-frame velocity of the separated body (m/s, NED).
    /// Returns Zero when the model is inert.
    [[nodiscard]] Vector3 separated_body_velocity_m_s() const noexcept {
        return separated_vel_m_s_;
    }

    /// Closest Point of Approach distance (m) — the running minimum
    /// of `||separated_pos - upper_pos||` since separation. Returns
    /// +∞ when no schedule has fired yet (pre-onset OR inert) so
    /// any downstream `< threshold` test is robust.
    [[nodiscard]] Scalar cpa_distance_m() const noexcept {
        return cpa_min_m_;
    }

    /// Sim time at which the CPA running minimum occurred (s).
    /// Returns 0.0 when no CPA has been recorded (inert OR pre-onset).
    [[nodiscard]] Scalar cpa_time_s() const noexcept { return cpa_time_s_; }

    /// True iff the CPA running minimum has fallen below the
    /// operator-authored `recontact_threshold_m`. The threshold
    /// must have been set via schedule() — pre-schedule returns
    /// false (+∞ is not less than anything finite).
    [[nodiscard]] bool recontact_warning() const noexcept;

    /// Reset to clean state for the next Monte Carlo trial:
    /// scheduled event dropped + separated body state zeroed +
    /// cpa_min_m_ restored to +∞. Byte-identical to a freshly-
    /// constructed model.
    void reset() noexcept;

    /// Read-only access to the scheduled event (or nullopt when
    /// none). Used by tests + telemetry.
    [[nodiscard]] const std::optional<RecontactTrackingEvent>& scheduled()
        const noexcept {
        return scheduled_;
    }

    /// True iff the model has fired at least one schedule + holds
    /// a valid separated-body state. Used by tests to distinguish
    /// "scheduled but pre-onset" from "scheduled + integrating".
    [[nodiscard]] bool initialized() const noexcept { return initialized_; }

   private:
    std::optional<RecontactTrackingEvent> scheduled_;
    /// World-frame (NED) position of the separated body (m). Zero
    /// until schedule() fires the integration seed.
    Vector3 separated_pos_m_ = Vector3::Zero();
    /// World-frame (NED) velocity of the separated body (m/s). Zero
    /// until schedule() fires the integration seed.
    Vector3 separated_vel_m_s_ = Vector3::Zero();
    /// Running-minimum distance between the separated body + upper
    /// stage. Initialised to +∞ so the first update() comparison
    /// always sets a finite value.
    Scalar cpa_min_m_ = std::numeric_limits<Scalar>::infinity();
    /// Sim time at which `cpa_min_m_` was last updated. 0.0 until
    /// the first update() crossing t_separation_s.
    Scalar cpa_time_s_ = 0.0;
    /// Sim time at the most recent successful update() call. Used
    /// to detect the t_separation_s crossing on the FIRST update
    /// even when the operator pre-arms before t=0.
    Scalar t_last_update_s_ = 0.0;
    /// True once schedule() has fired AND update() has crossed
    /// t_separation_s. Distinguishes pre-onset from active integration.
    bool initialized_ = false;
};

}  // namespace jihad::dynamics
