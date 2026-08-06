// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-POGO-001
// CATEGORY: flight_essential
//
// jihad/dynamics/pogo_oscillation.hpp — Permanent physics for Pogo
// longitudinal oscillation (structural-propulsion feedback in liquid
// rockets).
//
// J-FAULT.3.4 (Phase 3 sub-session C.6, 2026-06-06) — STRUCTURALLY
// IDENTICAL pattern to J-FAULT.2.3 fin_loss (see
// `core_cpp/include/jihad/dynamics/fin_loss.hpp`): NOT a transient
// injector dispatched through `ActuatorFaultManager` /
// `EngineFaultManager`, but a permanent physics state owned directly
// by the `Simulator` + queried per-tick by the thrust integration
// path. Mirrors the FinLossModel architecture so both `fin_loss` and
// `pogo` look identical to the FCS / FDIR. The model is wired into
// the Simulator via `set_pogo_event(PogoFault)` + `clear_pogo_event()`
// + `clear_pogo_state()` (the sibling triad of fin_loss's
// `set_fin_loss_event` / `clear_fin_loss_event` /
// `clear_fin_loss_state`).
//
// CATEGORY: flight_essential (NOT design_only)
// Rationale: Pogo onset is a flight-critical event that the
// autopilot must be aware of for two reasons:
//   (a) the FDIR detects the oscillation from accel + thrust
//       cross-correlation (the body-frame Z accel develops a
//       coherent sinusoid at the Pogo frequency that the
//       navigator sees as a sensor bias),
//   (b) the autopilot may modulate the throttle (Saturn V's "POGO
//       SUPPRESS" sequence, Falcon 9 early flight throttle
//       envelope) to detune the propellant supply line dynamics
//       away from the structural mode.
//
// Mechanism: the model owns 4 pieces of physics:
//   1. `scheduled_` (optional PogoFault) — operator-authored event
//   2. `t_active_s_`                     — time since onset (s)
//   3. `thrust_multiplier()`             — returns `1 + amp · sin(2π·f·t')
//                                          · exp(-ζ·ω·t')`
//   4. `is_active()`                     — predicate for the thrust path
//
// Simulator queries `is_active()` per tick + applies the
// `thrust_multiplier()` to the live propulsion thrust. The
// Simulator's `step()` calls `pogo_->update(t_)` BEFORE the per-tick
// propulsion evaluate so the multiplier is current when the thrust
// is integrated.
//
// Approximation contract (Rule #34): see `APPROXIMATION_REGISTRY.yaml::
// pogo_linear_oscillator`. The first-order linear damped sine
// `T(t) = T_nominal · (1 + A · sin(2π·f·t') · e^(-ζω·t'))` is a
// closed-form approximation of the true nonlinear self-excited
// oscillator. Real Pogo involves nonlinear propellant supply
// dynamics + structural mode coupling + accumulator engagement
// timing — full physics requires multi-body dynamics + acoustic tank
// model (J-FAULT.3.4.WIDER-SWEEP). `decision_class: advisory_only`
// until parity test against Apollo telemetry (NASA TM-X-1419, 1968)
// lands.
//
// Rule cross-refs:
//   * Rule #6  — CATEGORY: flight_essential (lives next to flight code
//                because the FCS / FDIR must read the Pogo state)
//   * Rule #12 — `update()` filters NaN/Inf in `t_now_s` via the
//                isfinite guard (defensive against adversarial
//                integrator state); `thrust_multiplier()` also
//                rejects NaN/Inf by returning 1.0 (no perturbation)
//                so a poisoned tick cannot inject garbage into the
//                thrust path. Inline assertion density ≥ 1 per
//                function (Holzmann Rule 5).
//   * Rule #13 — invalid `frequency_hz` (≤0) rejected at the Pydantic
//                boundary (`_FaultPogo.frequency_hz gt=0/le=100`);
//                the C++ class also rejects defensively in
//                `schedule()` for safety, but the loud refusal lives
//                at the Python wire.
//   * Rule #20 — `reset()` clears the scheduled event + `t_active_s_`
//                so Monte Carlo trials start byte-identical (the
//                no-event path produces zero thrust perturbation =
//                multiplier 1.0 = bit-exact pre-J-FAULT.3.4 baseline)
//   * Rule #23 — sibling of `FinLossModel`. The two share the
//                "permanent dynamics physics" pattern (model owned
//                by Simulator, queried per tick, lazy-construct on
//                first attach) but consume completely different
//                inputs + produce completely different outputs.
//                No shared base class because the contracts diverge
//                (fin_loss: bitset of lost fins + aero multipliers;
//                pogo: scalar thrust multiplier).
//   * Rule #25 — every scalar carries a unit suffix
//                (`_s`, `_hz`, `_rad`, dimensionless ratios named
//                explicitly e.g. `amplitude_fraction`,
//                `damping_ratio`).
//   * Rule #34 — `thrust_multiplier` is a closed-form approximation;
//                the registry entry names the truth source (planned
//                Apollo TM-X-1419 parity) + the declared 40% error
//                budget.

#pragma once

#include "jihad/common/types.hpp"

#include <optional>

namespace jihad::dynamics {

// ── PogoFault — operator-authored scheduled event ──────────────────
//
// POD struct, no behaviour. Mirrors the wire shape exposed at the
// Pydantic boundary (`_FaultPogo`). The Simulator drains the
// scheduled event into the model via `set_pogo_event`; the model
// then waits for `t_now_s >= t_onset_s` in `update()` and starts
// accumulating `t_active_s_`.
//
// Field defaults pick a plausible "tactical-missile-class" Pogo
// signature (10 Hz, ±5 % amplitude, lightly damped) so a freshly-
// constructed PogoFault produces a meaningful first oscillation
// without forcing the caller to supply every field. Production
// callers will override most defaults from the operator UI.
//
// @req SR-DYN-POGO-001
struct PogoFault {
    // Activation time (seconds since sim start, >= 0). The Pydantic
    // boundary rejects negative values; the C++ schedule() filters
    // NaN/Inf defensively (Rule #12).
    Scalar t_onset_s = 0.0;
    // Oscillation frequency (Hz). Typical band: 5-50 Hz for liquid
    // rockets. The Pydantic boundary rejects ≤0 + non-finite + values
    // above 100 Hz (well past any physically meaningful Pogo
    // frequency). The C++ schedule() rejects ≤0 defensively.
    Scalar frequency_hz = 10.0;
    // Peak amplitude as a fraction of nominal thrust. 0.05 = ±5 %
    // modulation (typical Saturn V V-501 onset signature). The
    // Pydantic boundary rejects values < 0 or > 0.5 (50 %
    // modulation is already catastrophic for any liquid rocket).
    Scalar amplitude_fraction = 0.05;
    // Damping ratio (dimensionless, [0, 1]). 0 = undamped, 1 =
    // critically damped. Lightly-damped Pogo (ζ ≈ 0.05) is the
    // dangerous case because the oscillation persists for many
    // cycles before the accumulator engagement detunes the supply
    // line. The damping decay envelope is `e^(-ζ·ω·t)`.
    Scalar damping_ratio = 0.05;
};

// ── PogoModel — permanent physics state ─────────────────────────────
//
// Owns the scheduled event + active time + multiplier compute. The
// model is stateful (tracks `t_active_s_` per tick) but reset-able
// for Monte Carlo independence (Rule #20 — `reset()` clears every
// member so the no-event path stays byte-identical).
//
// Thread-safety: NOT thread-safe. The Simulator owns + mutates this
// model on its own tick thread; outside readers (telemetry, audit)
// must marshall through the Simulator (Rule #45 encapsulation).
class PogoModel {
   public:
    /// Construct an inert model. Caller must schedule an event for
    /// the model to produce a non-unity multiplier.
    PogoModel() noexcept = default;

    /// Schedule a single Pogo event. Replaces any prior scheduled
    /// event. Invalid inputs (NaN/Inf t_onset_s, frequency_hz ≤ 0,
    /// non-finite frequency/amplitude/damping) are rejected silently
    /// — the model stays in the "no event scheduled" state. The
    /// Pydantic boundary (`_FaultPogo`) is the loud refusal path
    /// (Rule #13).
    void schedule(PogoFault event) noexcept;

    /// Drop the scheduled event AND reset the active timer to zero.
    /// This is a scenario-authoring/reset operation, not a post-launch
    /// vehicle command. Clearing the event models a new scenario state.
    void clear_schedule() noexcept;

    /// Tick body — advance `t_active_s_` when `t_now_s >=
    /// scheduled_.t_onset_s`. Idempotent — the model can be called
    /// every tick safely. Adversarial `t_now_s` (NaN/Inf) is
    /// treated as "no tick advance" so the model never silently
    /// computes a multiplier from a poisoned integrator state
    /// (Rule #12).
    void update(Scalar t_now_s) noexcept;

    /// True iff a Pogo event has been scheduled AND the current
    /// time has crossed `t_onset_s`. Returns false when no event
    /// is scheduled, or when the most recent `update()` saw a NaN
    /// `t_now_s` and short-circuited (the model's internal state
    /// is sticky — if the tick before saw `t_active_s_ > 0`, the
    /// model considers itself active even if the current update
    /// is a no-op).
    [[nodiscard]] bool is_active() const noexcept;

    /// Thrust multiplier to apply to the nominal thrust this tick.
    /// Formula: `1 + A · sin(2π·f·t') · e^(-ζω·t')` where t' is
    /// the time since onset. Returns 1.0 (no perturbation) when
    /// the model is inert, when `t_active_s_` is non-finite, or
    /// when the computed multiplier itself would be non-finite
    /// (Rule #12 NaN-safe — the thrust path never sees garbage).
    [[nodiscard]] Scalar thrust_multiplier() const noexcept;

    /// Reset to clean state for the next Monte Carlo trial:
    /// scheduled event dropped + `t_active_s_` zeroed. Byte-
    /// identical to a freshly-constructed model with the same
    /// configuration (i.e. nothing — the ctor takes no args).
    void reset() noexcept;

    /// Read-only access to the scheduled event (or nullopt when
    /// none). Used by tests + telemetry.
    [[nodiscard]] const std::optional<PogoFault>& scheduled() const noexcept {
        return scheduled_;
    }

    /// Read-only access to the active time (seconds since onset).
    /// Zero when the model is inert OR when the active timer was
    /// most recently set to 0 (the moment-of-onset tick). Used by
    /// tests — production code should query `is_active()` first
    /// because zero alone is ambiguous (inert vs at-onset).
    [[nodiscard]] Scalar t_active_s() const noexcept {
        return t_active_s_.value_or(static_cast<Scalar>(0.0));
    }

   private:
    std::optional<PogoFault> scheduled_;
    /// Seconds since the most recent crossing of `t_onset_s`.
    /// `std::nullopt` when the model is inert (either no schedule
    /// or schedule armed but `update()` has not yet seen `t_now_s
    /// >= t_onset_s`). Used as the source of truth for `is_active()`
    /// — the model is active iff this carries a finite non-negative
    /// value. The optional sentinel avoids the bug where a default-
    /// init `0.0` would falsely look "active at onset" before any
    /// `update()` tick has fired.
    std::optional<Scalar> t_active_s_;
};

}  // namespace jihad::dynamics
