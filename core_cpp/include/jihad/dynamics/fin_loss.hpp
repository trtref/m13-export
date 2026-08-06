// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-FIN-LOSS-001
// CATEGORY: flight_essential
//
// jihad/dynamics/fin_loss.hpp — Permanent physics for in-flight fin loss.
//
// J-FAULT.2.3 (Phase 2 sub-session B.5, 2026-06-06) — fundamentally
// different from the B.1-B.4 actuator FAULT injectors (servo_stuck,
// servo_runaway, servo_rate_limited, tvc_stuck) which are TRANSIENT
// triggers wired through `ActuatorFaultManager` + `IActuatorFaultInjector`.
// Fin loss is a PERMANENT structural event: at `t_loss_s` a fin
// physically detaches from the airframe and the resulting aero +
// mass + inertia perturbations persist for the rest of the run.
//
// CATEGORY: flight_essential (NOT design_only)
// Rationale: the flight FCS / FDIR must be aware of fin loss for two
// reasons:
//   (a) the FDIR can detect the event from accel asymmetry + measured
//       roll rate (the fin-arm cross product produces a side-moment
//       that the navigator sees as a body-frame bias),
//   (b) the autopilot must re-tune (or refuse to compensate) for the
//       lost authority — the gain margin in the `RemainingFins`
//       allocator subspace is fundamentally lower than the nominal.
//
// Mechanism: the model owns 4 pieces of physics:
//   1. `lost_mask_` (bitset)            — which fins are gone now
//   2. `cn_alpha_multiplier()`          — reduces lift slope (Rule #34
//                                          approximation, see below)
//   3. `cm_q_multiplier() / cn_r_multiplier()` — reduces aero damping
//   4. `cg_offset_m()`                  — asymmetric CG shift (body Y/Z)
//
// AerodynamicsModel queries `is_fin_lost(i)` per tick + applies the
// 3 multipliers. MassPropertiesModel queries `cg_offset_m()` per tick
// + adds to baseline CG. Simulator owns the model + drives
// `update(t_now_s)` BEFORE the per-tick aero/mass compute.
//
// Approximation contract (Rule #34): see `APPROXIMATION_REGISTRY.yaml::
// fin_loss_aero_simple_multiplier`. The linear scaling of CN_α with
// `(num_active_fins / 4)` is a first-order approximation valid for
// adjacent + opposite-fin loss in the subsonic/low-supersonic regime.
// True asymmetric loss has nonlinear roll-yaw coupling that needs CFD
// or wind-tunnel data — `decision_class: advisory_only` until that
// lands (J-FAULT.2.3.WIDER-SWEEP).
//
// Rule cross-refs:
//   * Rule #6  — CATEGORY: flight_essential (lives next to flight code
//                because the FCS / FDIR must read the fin loss state)
//   * Rule #12 — `update()` filters NaN/Inf in `t_now_s` via
//                JIHAD_ASSERT + isfinite guard (defensive against
//                adversarial integrator state)
//   * Rule #13 — invalid `fin_idx` rejected at the Pydantic boundary
//                (`_FaultFinLoss.fin_idx ∈ [0, 3]`); the C++ class
//                clamps defensively for safety but the loud refusal
//                lives at the Python wire
//   * Rule #20 — `reset()` clears every bit + the scheduled event so
//                Monte Carlo trials start byte-identical (the
//                no-event path produces zero physical perturbation)
//   * Rule #23 — heuristic per-fin geometry config is a struct
//                (`FinLossGeometryConfig`) passed at construction;
//                the caller provides per-rocket data when available,
//                defaults are sensible fallbacks documented in the
//                Rule #34 registry entry
//   * Rule #34 — `cn_alpha_multiplier` + heuristic CG offset are
//                approximations; the registry entry names the truth
//                source (planned CFD) + the declared error budget
//   * Rule #25 — every scalar carries a unit suffix
//                (`_s`, `_kg`, `_m`, `_rad`)

#pragma once

#include "jihad/common/types.hpp"

#include <bitset>
#include <cstddef>
#include <optional>

namespace jihad::dynamics {

// Maximum number of fins the model can track. Tactical missiles use
// either 4 (X / Plus) or 3 (Y-tail) — 4 covers every fleet rocket today.
constexpr std::size_t kFinLossMaxFins = 4;

// ── FinLossEvent — operator-authored scheduled event ────────────────
//
// POD struct, no behaviour. Mirrors the wire shape exposed at the
// Pydantic boundary (`_FaultFinLoss`). The Simulator drains the
// scheduled event into the model via `set_fin_loss_event`; the model
// then waits for `t_now_s >= t_loss_s` in `update()` and flips the
// matching bit in `lost_mask_`.
struct FinLossEvent {
    // Activation time, seconds since sim start (>= 0).
    Scalar t_loss_s = 0.0;
    // 0-based fin index in [0, kFinLossMaxFins).
    int fin_idx = 0;
};

// ── FinLossGeometryConfig — per-fin heuristic geometry ─────────────
//
// Rule #34 approximation: per-rocket fin geometry (mass + radial
// offset from the body axis + axial position from nose) is NOT yet
// in the canonical catalog schema (`rocket_properties.yaml::fin_set`
// has the planform but no mass). Until J-FAULT.2.3.WIDER-SWEEP wires
// real per-rocket data, the model uses these defaults — physically
// reasonable for tactical missiles but explicitly approximate.
//
// Default rationale (4-fin tactical missile):
//   * per_fin_mass_kg = 0.05       — ~1 % of a 5 kg tactical missile
//   * per_fin_radial_offset_m = 0.3 — ~half a typical 0.6 m body span
//                                      (root-chord-to-tip lever arm)
//   * per_fin_axial_position_m = -1.0 — tail-mounted, negative because
//                                       the convention is +X aft of CG,
//                                       so for axial position measured
//                                       from the body-frame CG the tail
//                                       sits aft (negative) when CG is
//                                       in the front half (typical for
//                                       full-tank static stability)
//                                       NOTE: this default is used only
//                                       when callers don't override —
//                                       in practice the Simulator wires
//                                       the live CG distance via a setter
//                                       in J-FAULT.2.3.WIDER-SWEEP
//
// Fin geometric layout (body frame, +X nose, +Y right, +Z down):
//   fin 0 → +Y axis   (mass at body-frame coord (axial, +offset, 0))
//   fin 1 → +Z axis                              (axial, 0, +offset)
//   fin 2 → -Y axis                              (axial, -offset, 0)
//   fin 3 → -Z axis                              (axial, 0, -offset)
//
// Losing fin 0 shifts the CG towards -Y (the remaining fin masses
// dominate that side). The CG offset is computed as:
//
//     delta_cg = -sum_lost(fin_pos_body) * (per_fin_mass / total_mass)
//
// where `total_mass` is the vehicle's current mass (read by the
// caller and passed into `cg_offset_m`).
//
// @req SR-DYN-FIN-LOSS-001
struct FinLossGeometryConfig {
    Scalar per_fin_mass_kg = 0.05;          // kg, single fin
    Scalar per_fin_radial_offset_m = 0.3;   // m, lateral lever arm from body axis
    Scalar per_fin_axial_position_m = -1.0; // m, body-X from vehicle CG; negative = aft
};

// ── FinLossModel — permanent physics state ──────────────────────────
//
// Owns the scheduled event + `lost_mask_` + heuristic geometry. The
// model is stateful but reset-able for Monte Carlo independence
// (Rule #20 — `reset()` clears every bit + the schedule so the
// no-event path stays byte-identical).
//
// Thread-safety: NOT thread-safe. The Simulator owns + mutates this
// model on its own tick thread; outside readers (telemetry, audit)
// must marshall through the Simulator (Rule #45 encapsulation).
class FinLossModel {
   public:
    /// Construct with heuristic geometry. Callers can override the
    /// defaults when per-rocket geometry is known (planned for
    /// J-FAULT.2.3.WIDER-SWEEP).
    explicit FinLossModel(
        FinLossGeometryConfig geometry = FinLossGeometryConfig{}) noexcept;

    /// Schedule a single fin-loss event. Replaces any prior scheduled
    /// event (only one event per run today). Out-of-range `fin_idx`
    /// is clamped to [0, kFinLossMaxFins) — the Pydantic boundary
    /// (`_FaultFinLoss.fin_idx`) is the loud refusal path (Rule #13).
    /// NaN / Inf `t_loss_s` is rejected silently (the model stays in
    /// the "no event scheduled" state) — adversarial inputs cannot
    /// poison the deterministic baseline (Rule #12).
    void schedule(FinLossEvent event) noexcept;

    /// Drop the scheduled event WITHOUT clearing the `lost_mask_`.
    /// Use `reset()` to clear both (Monte Carlo trial boundary).
    void clear_schedule() noexcept;

    /// Tick body — promote the scheduled event to `lost_mask_` when
    /// `t_now_s >= scheduled_.t_loss_s`. Idempotent — re-firing on
    /// the same bit is a no-op (the bit was already set on the first
    /// crossing tick). Adversarial `t_now_s` (NaN/Inf) is treated as
    /// "no event yet" so the model never silently flips a bit on a
    /// poisoned integrator state (Rule #12).
    void update(Scalar t_now_s) noexcept;

    /// True iff fin `idx` is currently lost. Out-of-range index
    /// returns false defensively (the model state ignores it).
    [[nodiscard]] bool is_fin_lost(int idx) const noexcept;

    /// Count of fins still attached (initially kFinLossMaxFins).
    [[nodiscard]] int num_active_fins() const noexcept;

    /// True iff any fin has been lost (cheap O(1) check).
    [[nodiscard]] bool any_fin_lost() const noexcept;

    /// Body-frame CG offset (m) from baseline. Zero when no fins are
    /// lost. The caller supplies the current vehicle mass so the
    /// offset scales correctly: delta_cg = -sum(lost_fin_body_pos)
    /// * (per_fin_mass / total_mass). When `total_mass_kg <= 0` the
    /// model returns zero (defensive — no physical meaning to
    /// dividing by zero or negative mass).
    [[nodiscard]] Vector3 cg_offset_m(Scalar total_mass_kg) const noexcept;

    /// Multiplier on the normal-force coefficient slope (CN_α).
    /// Linear approximation: `num_active_fins / kFinLossMaxFins`.
    /// Returns 1.0 when no fins are lost (bit-exact baseline).
    /// Range: [0, 1].
    [[nodiscard]] Scalar cn_alpha_multiplier() const noexcept;

    /// Multiplier on the pitch-rate damping derivative (CMq).
    /// Same linear approximation as `cn_alpha_multiplier` because the
    /// pitch damping is dominated by fin contributions at the
    /// tail-arm lever (Barrowman).
    [[nodiscard]] Scalar cm_q_multiplier() const noexcept;

    /// Multiplier on the yaw-rate damping derivative (Cnr).
    /// Same linear approximation as `cm_q_multiplier`.
    [[nodiscard]] Scalar cn_r_multiplier() const noexcept;

    /// Effective fin-cant residual roll (rad). Default 0.0 — when a
    /// single fin is lost the remaining 3 produce an unbalanced
    /// roll moment that should be modelled, but the closed-form
    /// estimate requires per-fin cant data that today's catalog
    /// doesn't carry. Reserved for J-FAULT.2.3.WIDER-SWEEP.
    [[nodiscard]] Scalar effective_fin_cant_rad() const noexcept;

    /// Reset to clean state for the next Monte Carlo trial:
    /// every bit clear + scheduled event dropped + heuristic
    /// geometry preserved. Byte-identical to a freshly-constructed
    /// model with the same geometry.
    void reset() noexcept;

    /// Read-only access to the scheduled event (or nullopt when
    /// none). Used by tests + telemetry.
    [[nodiscard]] const std::optional<FinLossEvent>& scheduled() const noexcept {
        return scheduled_;
    }

    /// Read-only access to the heuristic geometry. Used by tests.
    [[nodiscard]] const FinLossGeometryConfig& geometry() const noexcept {
        return geometry_;
    }

   private:
    /// Body-frame position of fin `idx` relative to the vehicle CG.
    /// Layout: fin 0 → +Y, fin 1 → +Z, fin 2 → -Y, fin 3 → -Z. The
    /// axial position uses `geometry_.per_fin_axial_position_m`.
    [[nodiscard]] Vector3 fin_position_body(int idx) const noexcept;

    FinLossGeometryConfig geometry_;
    std::optional<FinLossEvent> scheduled_;
    std::bitset<kFinLossMaxFins> lost_mask_;
};

}  // namespace jihad::dynamics
