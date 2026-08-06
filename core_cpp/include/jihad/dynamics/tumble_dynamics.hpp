// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-TUMBLE-001
// CATEGORY: flight_essential
//
// jihad/dynamics/tumble_dynamics.hpp — Permanent physics for post-
// separation tumble of an uncontrolled body (typically the separated
// lower stage after staging, but the model is generic — any rigid
// body with diagonal inertia + linear aerodynamic damping fits).
//
// J-FAULT.4.3 (Phase 4 sub-session D.3, 2026-06-07) — SIBLING of
// J-FAULT.2.3 FinLossModel + J-FAULT.3.4 PogoModel +
// J-FAULT.4.1 SeparatedBodyDynamics in pattern: a standalone
// permanent physics class owned directly by the `Simulator` (NOT
// routed through an injector manager). The Simulator constructs it
// lazily on `set_tumble_event` + calls `update(t, dt)` per tick.
//
// CATEGORY: flight_essential (NOT design_only)
// Rationale: post-separation tumble dynamics are flight-critical for
// two reasons:
//   (a) the FDIR can detect tumble onset from gyro saturation +
//       quaternion divergence (the separated body's gyros, if still
//       reporting before power-cut, show rapid rate growth);
//   (b) the FCS on a multi-stage vehicle may need to compute the
//       lower stage's orientation to predict plume impingement
//       direction (D.2 plume model can consume the tumble model's
//       orientation when wired in a wider sweep).
//
// Mechanism: the model owns 4 pieces of state:
//   1. `scheduled_` (optional TumbleEvent) — operator-authored event
//   2. `omega_body_` — body-frame angular rate (rad/s)
//   3. `q_body_to_world_` — body-to-world quaternion (Hamilton conv.)
//   4. `started_` — true once update() crossed t_start_s
//
// The dynamics are SIMPLIFIED: linear damping on each body-axis
// angular rate (`omega_dot = -damping * omega`) + quaternion
// kinematics integration (`q_dot = 0.5 * q * (0, omega)`). The
// Pattern Reference (Wiesel Ch.6 + Tewari §7.3) describes the
// full Euler's equations with cross-product inertia coupling —
// the simple linear damping model captures the DECAY ENVELOPE but
// not the chaotic tumble (which needs cross-products for the
// realistic precession + nutation modes).
//
// Approximation contract (Rule #34): see `APPROXIMATION_REGISTRY.yaml::
// tumble_dynamics_rigid_body_decay`. The linear damping + diagonal
// inertia assumption is a first-order model valid for ω < 50 rad/s
// in atmosphere. Aero damping coefficient is operator-authored;
// real damping varies with Mach + altitude + body geometry —
// `decision_class: advisory_only` until parity test against full
// 6-DOF tumble propagation lands (J-FAULT.4.3.WIDER-SWEEP).
//
// Rule cross-refs:
//   * Rule #6  — CATEGORY: flight_essential (lives next to flight
//                code so the FDIR + FCS can read the tumble state)
//   * Rule #12 — `update()` filters NaN/Inf in `t_now_s` / `dt_s`
//                via the isfinite guard (defensive against
//                adversarial integrator state); Holzmann Rule 5
//                assertions on post-condition (omega + quaternion
//                stay finite after the integration step).
//   * Rule #13 — invalid event params rejected at the Pydantic
//                boundary (`_FaultTumble._validate_envelope`); the
//                C++ schedule() also rejects defensively for safety.
//   * Rule #20 — `reset()` clears every member so Monte Carlo trials
//                start byte-identical (the no-event path produces
//                zero state change = bit-exact pre-J-FAULT.4.3
//                baseline because the Simulator never instantiates
//                the model when no event is scheduled).
//   * Rule #23 — sibling of `FinLossModel` + `PogoModel` +
//                `SeparatedBodyDynamics`. The four share the
//                "permanent dynamics physics" pattern (model owned
//                by Simulator, queried per tick, lazy-construct on
//                first attach) but consume completely different
//                inputs + produce completely different outputs.
//   * Rule #25 — every scalar carries a unit suffix
//                (`_s`, `_rad_s`, `_kgm2`, `_kg`).
//   * Rule #34 — explicit Euler quaternion + linear damping is a
//                closed-form approximation; the registry entry
//                names the truth source (Wiesel Ch.6 + Tewari §7.3
//                + full 6-DOF separated-stage propagation) + the
//                declared 25 % error budget.
//   * Rule #41 — quantity handoff: separation event (mass_model_->
//                execute_separation) → TumbleEvent initial angular
//                rate. The continuity is enforced by the operator
//                authoring the `initial_angular_rate_rad_s` based
//                on the last gimbal/RCS torque before cutoff
//                (typical: residual ω from gimbal lock at burnout).

#pragma once

#include "jihad/common/types.hpp"

#include <optional>

namespace jihad::dynamics {

// ── TumbleEvent — operator-authored configuration ───────────────────
//
// POD struct, no behaviour. Mirrors the wire shape exposed at the
// Pydantic boundary (`_FaultTumble`). The Simulator drains the
// scheduled event into the model via `set_tumble_event`; the model
// then waits for `t_now_s >= t_start_s` in `update()` and
// initialises the body angular state.
//
// Field defaults pick a plausible "tactical-class" residual tumble
// signature (1 s after launch, ~1 rad/s initial rate, 0.5/s damping,
// 100 kg booster with 10 kgm² diagonal inertia) so a freshly-
// constructed event produces meaningful tumble decay without forcing
// the caller to supply every field.
//
// @req SR-DYN-TUMBLE-001
struct TumbleEvent {
    /// Tumble start time (seconds since sim start, >= 0). Typically
    /// matches the Simulator's separation event (mass_model_->
    /// execute_separation) — the lower stage starts tumbling
    /// immediately after the spring + pyro release. The Pydantic
    /// boundary rejects negative values; the C++ schedule() filters
    /// NaN/Inf defensively (Rule #12).
    Scalar t_start_s = 1.0;
    /// Initial body-frame angular rate at t_start_s (rad/s). Typical
    /// residual rates after gimbal cutoff: 0.1-10 rad/s. The vector
    /// is in the SEPARATED BODY's body frame (NOT the upper stage's).
    Vector3 initial_angular_rate_rad_s = Vector3(0.5, 0.5, 0.0);
    /// Linear aerodynamic damping coefficient (1/s, > 0). Drives
    /// the exponential decay: omega(t) = omega_0 * exp(-damping*t).
    /// Typical values:
    ///   * 0.1/s (high altitude, low density)
    ///   * 0.5/s (sea level, typical fin-stabilised booster)
    ///   * 1.0/s (low altitude, large drag surface)
    /// Real damping varies with Mach + altitude + body geometry +
    /// orientation — the linear model captures the envelope.
    Scalar aero_damping_coeff_per_s = 0.5;
    /// Body mass (kg, > 0). Kept for consistency with the other
    /// physics models + potential future coupling with drag forces.
    /// Not currently used by the tumble integration (the diagonal
    /// inertia drives the angular dynamics directly), but exposed
    /// so the wire shape matches the Pydantic POD.
    Scalar mass_kg = 100.0;
    /// Diagonal inertia tensor (kgm²). Each component > 0. The
    /// tumble integration uses linear damping on each body axis
    /// independently — the cross-product coupling (Ixy, Ixz, Iyz)
    /// is OUT OF SCOPE per the Rule #34 contract; full 6-DOF with
    /// cross-products is deferred to J-FAULT.4.3.WIDER-SWEEP.
    Vector3 inertia_diag_kgm2 = Vector3(10.0, 10.0, 10.0);
};

// ── TumbleModel — permanent physics state ───────────────────────────
//
// Owns the scheduled event + body angular state. The model is
// stateful (advances `omega_body_` + `q_body_to_world_` every tick
// after the schedule fires) but reset-able for Monte Carlo
// independence (Rule #20 — `reset()` clears every member so the
// no-event path stays byte-identical).
//
// Thread-safety: NOT thread-safe. The Simulator owns + mutates this
// model on its own tick thread; outside readers (telemetry, audit)
// must marshall through the Simulator (Rule #45 encapsulation).
class TumbleModel {
   public:
    /// Construct an inert model. Caller must schedule an event for
    /// the model to start tracking.
    TumbleModel() noexcept = default;

    /// Schedule a tumble event. Replaces any prior scheduled event.
    /// Invalid inputs (NaN/Inf t_start_s, non-finite or non-positive
    /// damping, mass <= 0, inertia component <= 0) are rejected
    /// silently — the model stays in the "no event scheduled"
    /// state. The Pydantic boundary (`_FaultTumble`) is the loud
    /// refusal path (Rule #13).
    void schedule(TumbleEvent event) noexcept;

    /// Drop the scheduled event AND zero the angular state. Use
    /// `reset()` for the Monte Carlo trial boundary (equivalent
    /// behaviour — both clear everything).
    void clear_schedule() noexcept;

    /// Tick body — advance the body angular state via explicit
    /// Euler with linear damping.
    ///
    /// Integration:
    ///   - omega_dot = -damping * omega       (linear damping)
    ///   - omega    += omega_dot * dt         (Euler step)
    ///   - q_dot     = 0.5 * q * (0, omega)   (quaternion kinematics)
    ///   - q        += q_dot * dt; q.normalise()
    ///
    /// Adversarial `t_now_s` / `dt_s` (NaN/Inf) are treated as a
    /// no-op so the model never silently advances state from a
    /// poisoned integrator (Rule #12 — mirror of FinLossModel /
    /// PogoModel / SeparatedBodyDynamics `update()` patterns +
    /// the EKF `!isfinite(x) → reject` pattern in
    /// `core_cpp/src/nav/imm.cpp`).
    void update(Scalar t_now_s, Scalar dt_s) noexcept;

    /// True iff a tumble event has been scheduled AND the current
    /// time has crossed t_start_s (i.e. the body is tumbling now).
    /// Returns false when no event is scheduled OR when pre-onset.
    [[nodiscard]] bool is_active() const noexcept;

    /// Current body-frame angular rate (rad/s). Returns Zero when
    /// the model is inert OR pre-onset.
    [[nodiscard]] Vector3 angular_rate_rad_s() const noexcept {
        return omega_body_;
    }

    /// Current body-to-world orientation (Hamilton quaternion as
    /// scalar-first Vector4 [w, x, y, z] — matches JIHAD convention).
    /// Returns IdentityQuat() when the model is inert OR pre-onset.
    [[nodiscard]] Vector4 orientation() const noexcept {
        return q_body_to_world_;
    }

    /// Reset to clean state for the next Monte Carlo trial:
    /// scheduled event dropped + omega zeroed + quaternion to
    /// identity + started flag cleared. Byte-identical to a
    /// freshly-constructed model.
    void reset() noexcept;

    /// Read-only access to the scheduled event (or nullopt when
    /// none). Used by tests + telemetry.
    [[nodiscard]] const std::optional<TumbleEvent>& scheduled()
        const noexcept {
        return scheduled_;
    }

    /// True iff the model has fired at least one update past
    /// t_start_s + holds a valid integrated state. Used by tests
    /// to distinguish "scheduled but pre-onset" from "scheduled +
    /// integrating".
    [[nodiscard]] bool started() const noexcept { return started_; }

   private:
    std::optional<TumbleEvent> scheduled_;
    /// Body-frame angular rate (rad/s). Zero until update() crosses
    /// t_start_s + seeds from event.initial_angular_rate_rad_s.
    Vector3 omega_body_ = Vector3::Zero();
    /// Body-to-world quaternion (Hamilton, [w, x, y, z] = Vector4).
    /// Identity until update() crosses t_start_s — then accumulates
    /// via the kinematics integration.
    Vector4 q_body_to_world_ = IdentityQuat();
    /// Sim time at the most recent successful update() call. Used
    /// to detect the t_start_s crossing on the FIRST update.
    Scalar t_last_update_s_ = 0.0;
    /// True once update() has crossed t_start_s + seeded the
    /// integration. Distinguishes pre-onset from active tumble.
    bool started_ = false;
};

}  // namespace jihad::dynamics
