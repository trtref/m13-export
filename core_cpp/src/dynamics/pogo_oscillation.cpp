// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-POGO-001
// CATEGORY: flight_essential
//
// jihad/src/dynamics/pogo_oscillation.cpp — implementation.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not
//     acceptance. `update()` filters non-finite `t_now_s` so the
//     model never advances `t_active_s_` from a poisoned integrator
//     state.
//   * No matrix solves; the only division is implicit in the sin/exp
//     compute (no unbounded scalar divides).
//   * `thrust_multiplier()` rejects non-finite `t_active_s_` AND
//     non-finite computed result by returning 1.0 (no perturbation).
//     The Simulator's thrust path can therefore multiply
//     unconditionally without an extra isfinite gate on its side.
//   * Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//     `schedule()` asserts on the post-validated values + `update()`
//     asserts on the post-condition that `t_active_s_` is finite.
//
// Approximation (Rule #34):
//   * Closed-form damped sine `1 + A · sin(2π·f·t') · e^(-ζω·t')`.
//     The 40 % error budget declared in
//     `APPROXIMATION_REGISTRY.yaml::pogo_linear_oscillator` captures
//     the nonlinear feedback that the full Apollo TM-X-1419
//     reference would resolve.
//   * Damping ratio + frequency are per-rocket today; until per-
//     rocket data lands the operator-authored values from the UI
//     are the source of truth.

#include "jihad/dynamics/pogo_oscillation.hpp"

#include "jihad/common/assert.hpp"

#include <cmath>

namespace jihad::dynamics {

namespace {
// 2π for the sin(2π·f·t) arg — declared as a `constexpr` so the
// compiler folds the multiply with no FP impact and so a future
// portability sweep can swap the literal (per Rule #25 — magic
// numbers get a name).
constexpr Scalar k2Pi = static_cast<Scalar>(6.283185307179586);
}  // namespace

void PogoModel::schedule(PogoFault event) noexcept {
    // Rule #12 / Rule #13 — refuse non-finite or physically
    // meaningless inputs. The Pydantic boundary (`_FaultPogo`)
    // is the loud refusal; here we silently clear the schedule
    // so the model stays inert (mirror of FinLossModel::schedule
    // pattern). NaN comparisons evaluate false everywhere, so we
    // need explicit `isfinite` guards before any `<`/`>` test.
    if (!std::isfinite(event.t_onset_s) || event.t_onset_s < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.frequency_hz) || event.frequency_hz <= 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.amplitude_fraction) ||
        event.amplitude_fraction < 0.0) {
        scheduled_.reset();
        return;
    }
    if (!std::isfinite(event.damping_ratio) || event.damping_ratio < 0.0) {
        scheduled_.reset();
        return;
    }
    // Holzmann Rule 5 — pre-condition assertion (post-validation).
    // Every accepted event has a positive frequency + non-negative
    // amplitude + non-negative damping. The asserts catch a future
    // refactor that bypasses the validation pyramid.
    JIHAD_ASSERT(event.frequency_hz > 0.0);
    JIHAD_ASSERT(event.amplitude_fraction >= 0.0);
    JIHAD_ASSERT(event.damping_ratio >= 0.0);
    scheduled_ = event;
}

void PogoModel::clear_schedule() noexcept {
    scheduled_.reset();
    t_active_s_.reset();
}

void PogoModel::update(Scalar t_now_s) noexcept {
    // Rule #12 — adversarial integrator state. NaN / Inf t_now_s
    // means the model treats the tick as a no-op (we do NOT
    // assert-throw because the production hot-path must NOT crash
    // the flight binary on a transient sensor anomaly; reject-and-
    // return is the canonical Rule #12 pattern — mirror of
    // `FinLossModel::update` + the EKF `!isfinite(x) → reject`
    // pattern in `core_cpp/src/nav/imm.cpp`). The internal
    // post-condition assertion verifies the model's own state is
    // well-formed AFTER the early-return guards.
    if (!scheduled_.has_value()) return;
    if (!std::isfinite(t_now_s)) return;
    if (t_now_s < scheduled_->t_onset_s) return;
    // Advance the active time. We re-compute every tick rather
    // than integrating an increment because the caller-supplied
    // `t_now_s` is the canonical sim time (Rule #20 deterministic)
    // — using the absolute time minus the onset is byte-identical
    // across tick rates + Monte Carlo seeds.
    const Scalar new_active = t_now_s - scheduled_->t_onset_s;
    t_active_s_ = new_active;
    // Holzmann Rule 5 — post-condition assertion. By construction
    // t_active_s_ is finite and non-negative after this update.
    JIHAD_ASSERT(std::isfinite(new_active));
    JIHAD_ASSERT(new_active >= 0.0);
}

bool PogoModel::is_active() const noexcept {
    if (!scheduled_.has_value()) return false;
    // The model is considered active iff `update()` has fired at
    // least once with `t_now_s >= t_onset_s` (so `t_active_s_` has
    // a value). The optional sentinel distinguishes "scheduled but
    // pre-onset" (t_active_s_ == nullopt) from "scheduled and
    // crossed onset at least once" (t_active_s_ has a value). The
    // sticky state is intentional: once active, the model stays
    // active until `clear_schedule()` or `reset()` even if a
    // subsequent NaN-injecting `update()` is a no-op (mirror of
    // FinLossModel — Pogo is permanent structural feedback, not a
    // transient pulse).
    if (!t_active_s_.has_value()) return false;
    return std::isfinite(*t_active_s_);
}

Scalar PogoModel::thrust_multiplier() const noexcept {
    // Rule #12 — defensive defaults. Three layers of NaN safety:
    //   (1) no event scheduled        → return 1.0 (no perturbation)
    //   (2) pre-onset (no t_active)   → return 1.0
    //   (3) t_active_s_ not finite    → return 1.0
    //   (4) computed result not finite → return 1.0
    // Layer (1) is the common case (no operator-armed Pogo);
    // layers (2)-(4) protect against pre-onset + integrator anomalies.
    if (!scheduled_.has_value()) return 1.0;
    if (!t_active_s_.has_value()) return 1.0;
    if (!std::isfinite(*t_active_s_)) return 1.0;
    // Holzmann Rule 5 — pre-condition assertion. By the time we
    // reach the compute, the event MUST have positive frequency
    // (schedule rejects ≤0) + non-negative amplitude + non-
    // negative damping. The asserts catch a future refactor that
    // mutates `scheduled_` after schedule().
    const PogoFault& evt = *scheduled_;
    JIHAD_ASSERT(evt.frequency_hz > 0.0);
    JIHAD_ASSERT(evt.amplitude_fraction >= 0.0);
    JIHAD_ASSERT(evt.damping_ratio >= 0.0);
    // Closed-form damped sine: 1 + A · sin(2π·f·t') · e^(-ζω·t')
    // where ω = 2π·f, t' = t_active_s_. The exp decay envelope
    // captures the accumulator-engagement detuning that real
    // Pogo experiences after a few cycles (Apollo TM-X-1419 §IV
    // "Suppression mechanisms"). When damping_ratio is exactly
    // 0 the exp term collapses to 1.0 and the oscillation never
    // decays — the operator's "what-if" knob for the worst-case
    // sustained-resonance scenario.
    const Scalar t_active = *t_active_s_;
    const Scalar omega = k2Pi * evt.frequency_hz;
    const Scalar sin_arg = omega * t_active;
    const Scalar envelope = std::exp(-evt.damping_ratio * omega * t_active);
    const Scalar multiplier = 1.0 + evt.amplitude_fraction *
                                            std::sin(sin_arg) * envelope;
    if (!std::isfinite(multiplier)) return 1.0;
    return multiplier;
}

void PogoModel::reset() noexcept {
    scheduled_.reset();
    t_active_s_.reset();
}

}  // namespace jihad::dynamics
