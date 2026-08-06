// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-PLUME-001
// CATEGORY: flight_essential
//
// jihad/dynamics/plume_impingement_model.hpp — Permanent physics for
// upper-stage exhaust plume impingement on a separated lower stage
// during multi-stage separation events.
//
// J-FAULT.4.2 (Phase 4 sub-session D.2, 2026-06-07) — STRUCTURALLY
// IDENTICAL pattern to J-FAULT.2.3 fin_loss + J-FAULT.3.4 pogo
// (see fin_loss.hpp + pogo_oscillation.hpp): NOT a transient
// injector dispatched through `ActuatorFaultManager` /
// `EngineFaultManager`, but a permanent physics state owned directly
// by the `Simulator` + queried per-tick by the per-tick step path.
// Mirrors the FinLossModel + PogoModel architecture so all 3 physics
// surfaces look identical to the FCS / FDIR. The model is wired into
// the Simulator via `set_plume_impingement_event(PlumeImpingementEvent)`
// + `clear_plume_impingement_event()` + `clear_plume_impingement_state()`
// + the read-only accessors `has_plume_impingement_model()` +
// `plume_impingement_model()` (the sibling triad of fin_loss's +
// pogo's setters).
//
// CATEGORY: flight_essential (NOT design_only)
// Rationale: plume impingement onset is a flight-relevant event for
// the upper stage's FDIR + the separated body's eventual recovery
// telemetry:
//   (a) the FDIR may detect the plume's thrust kick from the upper
//       stage's accel asymmetry (the plume reaction force on the
//       upper stage's nozzle exit plane is non-trivial during high
//       expansion ratios),
//   (b) the operator-facing thermal limit breach is a structural
//       integrity signal that the post-flight reviewer + the
//       autopilot's separation-event-armed FDIR both consume to
//       decide whether the booster's heat load violates its TPS
//       envelope.
//
// Mechanism: the model owns 7 pieces of physics:
//   1. `scheduled_`         (optional PlumeImpingementEvent) — operator-authored event
//   2. `nozzle_pos_world_*` (Vector3) — frozen nozzle position at ignition
//   3. `current_flux_`      (Scalar)   — instantaneous thermal flux on body (W/m²)
//   4. `current_pressure_`  (Scalar)   — instantaneous dynamic pressure on body (Pa)
//   5. `cumulative_heat_`   (Scalar)   — integrated heat load (J/m²)
//   6. `t_last_update_s_`   (Scalar)   — last update time (for dt integration)
//   7. `in_plume_`          (bool)     — geometric predicate (separated body inside cone)
//
// The Simulator queries `update(t, separated_pos, upper_pos, upper_orient)`
// per tick BEFORE any structural-load or aero-coupling compute that depends
// on the impingement state.
//
// Approximation contract (Rule #34): see `APPROXIMATION_REGISTRY.yaml::
// plume_impingement_inverse_square_cone`. The inverse-square law
// `q(d) = q₀/d²` is the closed-form solution for an isotropic point
// source within the cone half-angle. Real plumes involve:
//   * Method-of-Characteristics expansion with shock/expansion fans
//   * Particle-laden flow (solid grain plumes carry alumina particles)
//   * Multi-nozzle clustered engine plume interference
//   * Underexpanded vs overexpanded plume transition with altitude
// Full physics requires Navier-Stokes CFD (J-FAULT.4.2.WIDER-SWEEP).
// `decision_class: advisory_only` until parity test against Saturn V
// S-IC retro-rocket CFD lands.
//
// Geometry convention: the plume axis is the upper stage's body -X
// direction (rearward — exhaust flows opposite to flight direction).
// The plume origin is offset behind the upper stage's CG by
// `plume_origin_offset_m` (nozzle exit plane position). The separated
// body is "inside the plume" iff:
//   (a) the displacement vector r = (separated_pos − origin) lies
//       within the half-angle cone around the axis, AND
//   (b) (r · axis) > 0 (the body is BEHIND the upper stage, not in
//       front — a body forward of the upper stage is by definition
//       outside the rear-facing plume).
//
// Rule cross-refs:
//   * Rule #6  — CATEGORY: flight_essential (the FDIR + the separated-
//                body telemetry both consume the impingement state).
//   * Rule #12 — `update()` filters NaN/Inf in `t_now_s`, separated_pos,
//                upper_pos, upper_orient via isfinite guards; the
//                accessors return defensive defaults (zero flux,
//                zero pressure, false predicates) on poisoned state
//                so the FDIR cannot read garbage from a transient
//                integrator anomaly. Inline assertion density ≥ 1
//                per function (Holzmann Rule 5).
//   * Rule #13 — invalid `plume_half_angle_deg` (≤0 or ≥90), invalid
//                `thermal_flux_at_1m_W_m2` (≤0), etc rejected at the
//                Pydantic boundary (`_FaultPlumeImpingement._validate_
//                envelope`); the C++ `schedule()` also rejects
//                defensively for safety but the loud refusal lives at
//                the Python wire.
//   * Rule #20 — `reset()` clears the scheduled event + every cached
//                scalar so Monte Carlo trials start byte-identical
//                (the no-event path produces zero flux + zero
//                pressure = bit-exact pre-J-FAULT.4.2 baseline).
//   * Rule #23 — sibling of `FinLossModel` + `PogoModel`. All 3
//                share the "permanent dynamics physics" pattern
//                (model owned by Simulator, queried per tick, lazy-
//                construct on first attach) but consume completely
//                different inputs + produce completely different
//                outputs. No shared base class because the contracts
//                diverge (fin_loss: bitset + aero multipliers;
//                pogo: scalar thrust multiplier; plume: flux +
//                pressure + cumulative heat + force vector).
//   * Rule #25 — every scalar carries a unit suffix
//                (`_s`, `_m`, `_W_m2`, `_Pa`, `_J_m2`, `_deg`,
//                `_m2`, dimensionless ratios named explicitly).
//   * Rule #34 — inverse-square + cone geometry are closed-form
//                approximations; the registry entry names the truth
//                source (planned Saturn V S-IC CFD parity) + the
//                declared 40% error budget.
//   * Rule #41 — quantity handoff: the upper stage's ignition
//                event (operator-authored `t_ignition_s`) is the
//                establisher; the model's per-tick flux + pressure
//                state are the commanded quantities consumed by
//                the separated-body's thermal accumulator.
//
// Integration with D.1 (recontact tracking): the plume model needs a
// separated-body position to evaluate the cone test. When D.1
// (separated body tracker) is wired (Agent 3's J-FAULT.4.1), the
// Simulator passes `recontact_tracker_->separated_body_position_m()`
// as the second argument to `update()`. When D.1 is NOT wired (the
// founding state today), the Simulator passes a sentinel non-finite
// vector (`Vector3::Constant(std::numeric_limits<Scalar>::quiet_NaN())`)
// which the model's `update()` short-circuits as "no separated body
// to impinge on" — Rule #12 NaN-safe, no flux accumulated, the model
// stays effectively inert. The operator's intent is captured + reset-
// safe; the physics only fires once D.1 lands.

#pragma once

#include "jihad/common/types.hpp"

#include <optional>

namespace jihad::dynamics {

// ── PlumeImpingementEvent — operator-authored scheduled event ──────
//
// POD struct, no behaviour. Mirrors the wire shape exposed at the
// Pydantic boundary (`_FaultPlumeImpingement`). The Simulator drains
// the scheduled event into the model via `set_plume_impingement_event`;
// the model then waits for `t_now_s >= t_ignition_s` in `update()` and
// starts accumulating heat load.
//
// Field defaults pick a plausible "liquid-rocket-class" plume
// signature (15° half-angle, 100 kW/m² at 1m, 500 Pa at 1m, 0.1 m²
// exposed area, 500 kW/m² carbon-carbon limit) so a freshly-
// constructed PlumeImpingementEvent produces a meaningful first
// impingement without forcing the caller to supply every field.
// Production callers will override most defaults from the operator UI.
//
// @req SR-DYN-PLUME-001
struct PlumeImpingementEvent {
    // Activation time (seconds since sim start, >= 0) when the upper
    // stage engine ignites and the plume begins. The Pydantic boundary
    // rejects negative values; the C++ schedule() filters NaN/Inf
    // defensively (Rule #12).
    Scalar t_ignition_s = 0.0;

    // End time (seconds since sim start). 0 = persist until separated
    // body exits the plume cone naturally (the canonical case for a
    // staging event where the booster drifts away under its own
    // momentum + drag). Finite values let the operator simulate a
    // bounded ignition window (e.g. limited upper-stage burn).
    Scalar t_end_s = 0.0;

    // Plume cone half-angle (degrees). Typical liquid rocket plumes
    // at vacuum: 10-20°. Solid grain plumes can be wider (up to 30°)
    // due to particle dispersion. The Pydantic boundary rejects ≤0
    // (no plume) + ≥90 (no cone — the "plume" is a hemisphere). The
    // C++ schedule() rejects defensively.
    Scalar plume_half_angle_deg = 15.0;

    // Distance from upper-stage CG to the nozzle exit plane along the
    // body's -X axis (m, >= 0). The plume cone apex is placed at this
    // position. Tactical missiles have small offsets (~0.5 m); large
    // liquid rockets have larger offsets (~5-10 m for first-stage
    // engines).
    Scalar plume_origin_offset_m = 0.0;

    // Reference thermal flux on the plume axis at 1 meter distance
    // (W/m²). The inverse-square law gives `q(d) = q₀/d²` for any
    // distance d > 0 along the axis. Typical liquid rocket plumes
    // at the nozzle exit plane: 100 kW/m² (Saturn V S-II) to 1 MW/m²
    // (Saturn V F-1 first stage). The Pydantic boundary clamps to
    // (0, 1e7] W/m² (10 MW/m² is well beyond any physically realisable
    // sustained engine).
    Scalar thermal_flux_at_1m_W_m2 = 100000.0;

    // Reference dynamic pressure on the plume axis at 1 meter (Pa).
    // The inverse-square law also approximates pressure decay (the
    // momentum flux falls as d⁻²). Typical: 100 Pa (small tactical)
    // to 10 kPa (large liquid). Pydantic clamps to (0, 1e6] Pa.
    Scalar dynamic_pressure_at_1m_Pa = 500.0;

    // Exposed area of the separated body's face that intercepts the
    // plume (m²). Used to compute the integrated heat power and the
    // pressure force vector. Tactical booster forebody: ~0.1 m².
    // Pydantic clamps to (0, 100] m².
    Scalar booster_exposed_area_m2 = 0.1;

    // Thermal limit (W/m²) of the separated booster's exposed surface.
    // When the current flux exceeds this, `thermal_limit_exceeded()`
    // returns true (a flight-essential signal the FDIR + operator
    // telemetry both consume). Typical: 200 kW/m² (steel) to 5 MW/m²
    // (carbon-carbon). Pydantic clamps to (0, 1e8] W/m².
    Scalar booster_thermal_limit_W_m2 = 500000.0;
};

// ── PlumeImpingementModel — permanent physics state ──────────────────
//
// Owns the scheduled event + per-tick flux/pressure/heat compute. The
// model is stateful (tracks `cumulative_heat_` per integration) but
// reset-able for Monte Carlo independence (Rule #20 — `reset()` clears
// every member so the no-event path stays byte-identical).
//
// Thread-safety: NOT thread-safe. The Simulator owns + mutates this
// model on its own tick thread; outside readers (telemetry, audit)
// must marshall through the Simulator (Rule #45 encapsulation).
class PlumeImpingementModel {
   public:
    /// Construct an inert model. Caller must schedule an event for
    /// the model to compute a non-zero flux + pressure.
    PlumeImpingementModel() noexcept = default;

    /// Schedule a single plume impingement event. Replaces any prior
    /// scheduled event. Captures the upper-stage nozzle position in
    /// world coordinates at scheduling time so the cone apex is
    /// stable across the run (the upper stage may move; the plume
    /// always emanates from the live nozzle exit, which is tracked
    /// via per-tick `update()` reads of the live `upper_pos` +
    /// `upper_orient`). The "at_ignition" position parameter is a
    /// design-time convenience for callers that pre-compute the
    /// nozzle position; it is overridden every tick by the live
    /// upper-stage state in `update()`.
    ///
    /// Invalid inputs (NaN/Inf t_ignition_s, half_angle ≤0 or ≥90,
    /// non-finite flux/pressure/area/limit, negative offset) are
    /// rejected silently — the model stays in the "no event scheduled"
    /// state. The Pydantic boundary (`_FaultPlumeImpingement`) is the
    /// loud refusal path (Rule #13).
    void schedule(PlumeImpingementEvent event,
                  const Vector3& upper_stage_nozzle_position_world_m) noexcept;

    /// Drop the scheduled event AND reset every cached scalar to
    /// inert. This is a scenario-authoring/reset operation; it is not a
    /// post-launch vehicle command or flight-stop authority.
    void clear() noexcept;

    /// Tick body — evaluate the cone geometry + inverse-square flux +
    /// inverse-square pressure + cumulative heat accumulation when
    /// `t_now_s >= scheduled_.t_ignition_s` AND (t_end_s == 0 OR
    /// t_now_s <= t_end_s). Idempotent — the model can be called
    /// every tick safely. Adversarial `t_now_s` / position / orientation
    /// inputs (NaN/Inf in any scalar) cause the tick to be a no-op
    /// (Rule #12) so the model never silently accumulates garbage
    /// heat from a poisoned integrator state.
    ///
    /// The separated body position is supplied by the Simulator —
    /// when D.1 recontact tracking is wired (J-FAULT.4.1) the
    /// Simulator passes the tracker's `separated_body_position_m()`;
    /// when D.1 is NOT wired the Simulator passes a sentinel non-
    /// finite vector which short-circuits this method (mirror of how
    /// `pogo_->update(t_)` is conditional on `pogo_` being non-null).
    void update(Scalar t_now_s,
                const Vector3& separated_body_pos_world_m,
                const Vector3& upper_stage_pos_world_m,
                const Vector4& upper_stage_orientation_world) noexcept;

    /// True iff a plume event has been scheduled AND the current
    /// time has crossed `t_ignition_s` AND has NOT exceeded `t_end_s`
    /// (when `t_end_s > 0`).
    [[nodiscard]] bool is_active() const noexcept;

    /// True iff the separated body is currently inside the plume cone
    /// AND behind the upper stage (geometric predicate). Returns false
    /// when the model is inert, when the separated body position is
    /// non-finite, or when the body is forward of the upper stage.
    [[nodiscard]] bool separated_body_in_plume() const noexcept;

    /// Instantaneous thermal flux on the separated body's exposed
    /// face (W/m²). Returns 0.0 when the model is inert OR when the
    /// separated body is outside the plume cone OR when any input
    /// was non-finite on the last update. The flux compute uses the
    /// inverse-square law `q(d) = q₀/d²` where d is the distance
    /// from the plume cone apex along the axis.
    [[nodiscard]] Scalar current_thermal_flux_W_m2() const noexcept;

    /// Instantaneous dynamic pressure on the separated body's
    /// exposed face (Pa). Same compute pattern as the flux. Used by
    /// the integrated force vector accessor + the structural-load
    /// FDIR.
    [[nodiscard]] Scalar current_dynamic_pressure_Pa() const noexcept;

    /// Cumulative heat load delivered to the separated body's
    /// exposed face since the model became active (J/m²). Integrated
    /// via `cumulative_heat_ += current_flux * dt` on every update
    /// tick. Returns 0.0 when the model is inert. Used by the post-
    /// flight thermal soak analysis + the FDIR's accumulated-damage
    /// threshold check.
    [[nodiscard]] Scalar cumulative_heat_load_J_m2() const noexcept;

    /// True iff the current thermal flux exceeds the booster's
    /// declared thermal limit. Returns false when the model is inert.
    /// The flight-relevant alarm signal that the FDIR + operator-
    /// facing telemetry both consume to flag a structural integrity
    /// breach.
    [[nodiscard]] bool thermal_limit_exceeded() const noexcept;

    /// Plume reaction force on the separated body in world frame (N).
    /// Magnitude = `current_dynamic_pressure * exposed_area`;
    /// direction = the plume axis (the body is pushed further
    /// rearward along the axis, reducing recontact risk). Returns
    /// Vector3::Zero() when the model is inert OR when the body is
    /// outside the cone OR when the captured plume axis was non-
    /// finite at the most recent update.
    [[nodiscard]] Vector3 plume_force_on_body_N() const noexcept;

    /// Reset to clean state for the next Monte Carlo trial:
    /// scheduled event dropped + every cached scalar + position
    /// zeroed. Byte-identical to a freshly-constructed model.
    void reset() noexcept;

    /// Read-only access to the scheduled event (or nullopt when
    /// none). Used by tests + telemetry.
    [[nodiscard]] const std::optional<PlumeImpingementEvent>& scheduled() const noexcept {
        return scheduled_;
    }

   private:
    std::optional<PlumeImpingementEvent> scheduled_;
    /// Nozzle position captured at scheduling time (world coordinates,
    /// meters). The Simulator may also pass live `upper_pos` to
    /// `update()` which overrides this on every tick. Stored to
    /// preserve the design-time intent for telemetry and to provide
    /// a fallback if the live read is non-finite.
    Vector3 nozzle_pos_world_at_ignition_m_ = Vector3::Zero();
    /// Most recently computed plume axis in world coordinates (unit
    /// vector along the upper stage's body -X). Cached so
    /// `plume_force_on_body_N()` can deliver the force vector
    /// without re-reading the orientation (which the model doesn't
    /// own).
    Vector3 axis_world_ = Vector3::Zero();
    Scalar current_flux_ = 0.0;
    Scalar current_pressure_ = 0.0;
    Scalar cumulative_heat_ = 0.0;
    /// Last update's sim time. Used to compute the dt for the
    /// cumulative heat integration. std::nullopt before the first
    /// update so the first tick doesn't accumulate a spurious dt
    /// (the model is "first sample" — heat starts integrating from
    /// the second tick onwards, mirror of the pogo "t_active_s_"
    /// optional-sentinel pattern).
    std::optional<Scalar> t_last_update_s_;
    bool in_plume_ = false;
};

}  // namespace jihad::dynamics
