// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/fading_memory_filter.hpp — two-state (α-β, position+rate) and
// three-state (α-β-γ, position+rate+accel) digital fading-memory filters,
// parameterised by the single memory factor β (Zarchan Ch.7 Table 7.1,
// second- and third-order rows).
//
//
// WHY THIS EXISTS (the structural fix it implements):
//   Estimating a RATE from a noisy SAMPLED quantity has two textbook routes:
//     (A) finite-difference the samples then low-pass the result, or
//     (B) a two-state recursive filter that carries (value, rate) and corrects
//         BOTH from the measurement residual via constant gains.
//   Route (A) differentiates noise — Var grows ∝ 1/dt² — then fights it back
//   with a separate smoother. Route (B) NEVER differentiates the measurement:
//   the rate is built recursively from the residual, so its noise is bounded by
//   β alone. The reference homing loop (Zarchan Ch.7) uses route (B). This
//   template is route (B); it REPLACES the (finite-diff + FirstOrderIir) pair in
//   the seeker LOS-rate chain.
//
// MODEL (Zarchan Ch.7 Table 7.1, second-order / two-state row):
//   prediction:  x̂⁻ₙ  = x̂ₙ₋₁ + dt·ẋ̂ₙ₋₁
//                ẋ̂⁻ₙ  = ẋ̂ₙ₋₁
//   residual:    rₙ    = zₙ − x̂⁻ₙ                       (zₙ = measurement)
//   correction:  x̂ₙ   = x̂⁻ₙ + G·rₙ                     (G = 1 − β²)
//                ẋ̂ₙ   = ẋ̂⁻ₙ + (H/dt)·rₙ                (H = (1 − β)²)
//
//   β ∈ [0, 1) is the fading-memory factor (memory length / bandwidth knob):
//     β → 0   ⇒ G=1, H=1 ⇒ the filter DEGENERATES EXACTLY to a finite
//               difference  ẋ̂ₙ = (zₙ − zₙ₋₁)/dt  (no smoothing — noisiest).
//     β → 1   ⇒ G,H → 0  ⇒ frozen / maximal memory (sluggish, smoothest).
//   Higher β ⇒ lower noise transmission + more lag (Zarchan Figs 7.2–7.3).
//
//   The α-β literature names the gains α = G (position) and β_gain = H
//   (velocity); JIHAD parameterises by Zarchan's MEMORY factor β instead, to
//   match the reference and avoid hand-tuning two coupled gains. The names do
//   NOT collide in code: the public knob is `beta` (memory), the derived gains
//   are `g_`/`h_` (private).
//
// STEADY-STATE PROPERTY (the reason a two-state filter beats finite-diff+LPF):
//   For a constant-rate (ramp) process the two-state filter has ZERO
//   steady-state lag in BOTH value and rate — it tracks the ramp exactly while
//   still rejecting noise. A first-order IIR on a differentiated signal cannot:
//   it always lags. (Locked by FadingMemoryFilter2.ZeroLagOnConstantRateRamp.)
//
// @req SR-GUI-LOS-FILTER-005 two-state fading-memory filter shall implement the
//                            Zarchan Ch.7 Table 7.1 recursion with G=1−β²,
//                            H=(1−β)² and reduce to finite difference at β=0.
// @req SR-GUI-LOS-FILTER-006 a constant-rate (ramp) input shall be tracked with
//                            zero steady-state rate error for any β ∈ [0,1).
// @req SR-GUI-LOS-FILTER-007 NaN/Inf measurement shall be rejected without
//                            corrupting filter state (Rule #12).
// @req SR-GUI-LOS-FILTER-008 same inputs shall produce bit-identical outputs
//                            across runs (Rule #20 — no RNG, no wall clock).
//
// IEEE 754 audit (Rule #12):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - The only division is by dt, which is asserted inside the [min,max]
//     envelope before use (no div-by-zero, no Inf from a tiny dt).
//   - No σ inputs here (deterministic filter — no noise draw).
//   - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #20 determinism: caller-owned state, no RNG, no wall clock; β + the
//   gains are fixed at construction (dt-agnostic, exactly as Zarchan prints).
// Rule #21 portability: Eigen + std::isfinite only; header-only; no extensions.
//   State is internal-only (never serialised) ⇒ no wire static_assert needed.
// Rule #22/#25 maintainability: single template, every constant named + unit-
//   suffixed; gains derived once; β documented against the reference.
// Rule #23 reusability: templated on T (Scalar, Vector3) — serves the seeker
//   LOS unit-vector (Vector3) and any scalar two-state smoother (range rate).
// Rule #26 real-time bounded: no heap, no recursion, no exceptions in the
//   steady-state path, single pass per update, O(1) memory.
// Rule #27 defensive branching: every if/else terminates explicitly; no
//   fall-through; no FP equality on user inputs.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <cmath>
#include <cstdint>
#include <type_traits>

namespace jihad::gnc {

// Physical envelope for the memory factor (Rule #32). Documented in
// docs/system/PHYSICAL_ENVELOPE.yaml::los-rate-filter-beta.
//   β = 0 is the LOWER edge: a legal value meaning "no smoothing"
//       (finite-difference corner). It is NOT a "disabled" sentinel — the
//       filter still estimates the rate, just with maximum noise transmission.
//   β must be STRICTLY < 1: at β = 1 both gains vanish and the rate freezes at
//       its seed forever (the estimate never tracks the signal).
inline constexpr Scalar kFadingMemoryBetaMin = 0.0;   // inclusive
inline constexpr Scalar kFadingMemoryBetaMax = 1.0;   // exclusive

// dt envelope (mirrors physical_envelope::kSimIntegrationDtMaxS + the seeker /
// IIR bounds). The rate channel divides by dt, so dt is gated before use.
inline constexpr Scalar kFadingMemoryDtMinS = static_cast<Scalar>(1e-6);
inline constexpr Scalar kFadingMemoryDtMaxS = static_cast<Scalar>(0.1);

// ---------------------------------------------------------------------------
// FadingMemoryFilter2<T> — two-state (value, rate) fading-memory filter.
//
// Template parameter T: a floating-point Scalar OR an Eigen fixed-size vector
// (Vector3, Vector4). The Eigen path uses `.allFinite()` for NaN rejection +
// `T::Zero()` for the zero rate; the scalar path uses `std::isfinite` + 0.
//
// Construction (factory style — Rule #24 explicit construction):
//   auto f = FadingMemoryFilter2<Vector3>::from_beta(0.8);   // Zarchan nominal
//   auto f = FadingMemoryFilter2<Scalar>::from_beta(0.0);    // = finite diff
//
// Lifecycle:
//   - First update() seeds value_ = first finite measurement, rate_ = 0 and
//     returns rate_ = 0 (no warm-up spike; the caller may seed_rate() if it
//     has an a-priori rate, e.g. the seeker's analytic LOS rate).
//   - Subsequent updates apply the Table 7.1 recursion and return the rate.
//   - reset() clears state; next update() re-seeds.
//   - A non-finite measurement leaves the state untouched and returns the
//     previous rate (or zero before warm-up) — never propagates NaN (Rule #12).
// ---------------------------------------------------------------------------
template <typename T>
class FadingMemoryFilter2 {
   public:
    // Static factory: Zarchan Ch.7 two-state filter with memory factor β.
    // β ∈ [0, 1): β=0 ⇒ finite-difference corner, β→1 ⇒ frozen. Out-of-range
    // is a config error (Rule #13 — fail loud at the gate, not a silent clamp).
    static FadingMemoryFilter2<T> from_beta(Scalar beta) {
        JIHAD_ASSERT(std::isfinite(beta));
        JIHAD_ASSERT(beta >= kFadingMemoryBetaMin && beta < kFadingMemoryBetaMax);
        return FadingMemoryFilter2<T>(beta);
    }

    // Apply one filter step at sample interval dt_s and return the rate
    // estimate ẋ̂ₙ. dt_s is required (the rate correction divides by it) and is
    // validated against the physical envelope (Rule #12 + Rule #32).
    //
    // NOT noexcept: the dt_s envelope is enforced by JIHAD_ASSERT (throws on
    // host, traps on ARM) — it surfaces a logic bug (dt=0 after a restart)
    // before it corrupts state, rather than silently producing Inf.
    T update(const T& measurement_in, Scalar dt_s) {
        // Rule #12 + Rule #13: reject non-finite measurements at the gate; do
        // NOT let NaN/Inf into the recursive state (it would be unrecoverable).
        if (!is_all_finite_(measurement_in)) {
            ++rejected_count_;
            return has_state_ ? rate_ : zero_();
        }

        if (!has_state_) {
            // First-sample seed: value = measurement, rate = 0 (or a prior rate
            // set via seed_rate()). Returns the rate so the caller sees no
            // warm-up spike. dt is not used here (no division), so it is not
            // gated on the seed path.
            value_ = measurement_in;
            has_state_ = true;
            return rate_;
        }

        // dt envelope precondition (the rate correction below divides by dt_s).
        JIHAD_ASSERT(std::isfinite(dt_s) && dt_s >= kFadingMemoryDtMinS &&
                     dt_s <= kFadingMemoryDtMaxS);

        // Zarchan Ch.7 Table 7.1 two-state recursion:
        //   predict → residual → correct value (G) + rate (H/dt).
        const T value_pred = value_ + rate_ * dt_s;     // x̂⁻ₙ
        const T residual = measurement_in - value_pred;  // rₙ
        value_ = value_pred + g_ * residual;            // x̂ₙ  (G = 1−β²)
        rate_ = rate_ + (h_ / dt_s) * residual;         // ẋ̂ₙ  (H = (1−β)²)
        return rate_;
    }

    // Optional a-priori rate seed (e.g. the seeker's analytic LOS rate), used
    // only before the first measurement so the warm-up starts from a sane rate
    // instead of zero. After warm-up the recursion owns the rate. No-op once
    // the filter has state (Rule #13: explicit, not a silent override).
    void seed_rate(const T& rate0) {
        if (!has_state_) rate_ = rate0;
    }

    void reset() noexcept {
        value_ = zero_();
        rate_ = zero_();
        has_state_ = false;
        // rejected_count_ persists across reset on purpose: it is a diagnostic
        // counter, not per-engagement state.
    }

    bool has_state() const noexcept { return has_state_; }
    Scalar beta() const noexcept { return beta_; }
    Scalar gain_position() const noexcept { return g_; }  // G = 1 − β²
    Scalar gain_velocity() const noexcept { return h_; }  // H = (1 − β)²
    T value() const noexcept { return value_; }           // x̂ₙ (LOS unit est.)
    T rate() const noexcept { return rate_; }             // ẋ̂ₙ (LOS dir. rate)

    // Non-finite measurements rejected since construction (Rule #12 diagnostic
    // — surfaces NaN-poisoning attempts to FDIR / the structured logger).
    std::uint64_t rejected_count() const noexcept { return rejected_count_; }

   private:
    explicit FadingMemoryFilter2(Scalar beta) noexcept
        : beta_(beta),
          g_(1.0 - beta * beta),          // G = 1 − β²   (position gain)
          h_((1.0 - beta) * (1.0 - beta)),  // H = (1 − β)² (velocity gain)
          value_(zero_()),
          rate_(zero_()) {}

    // Zero of T: 0 for scalars, Vector::Zero() for Eigen (whose default ctor
    // leaves fixed-size vectors uninitialised — Rule #12 would otherwise read
    // garbage before warm-up).
    static T zero_() {
        if constexpr (std::is_floating_point_v<T>) {
            return T(0);
        } else {
            return T::Zero();
        }
    }

    // Type-dispatched finite check (resolved at compile time).
    static bool is_all_finite_(const T& v) noexcept {
        if constexpr (std::is_floating_point_v<T>) {
            return std::isfinite(v);
        } else {
            return v.allFinite();
        }
    }

    Scalar beta_;
    Scalar g_;  // position gain  G = 1 − β²
    Scalar h_;  // velocity gain  H = (1 − β)²
    T value_;
    T rate_;
    bool has_state_ = false;
    std::uint64_t rejected_count_ = 0;
};

// ---------------------------------------------------------------------------
// Three-state fading-memory gains (Zarchan Ch.7 Table 7.1, third-order row).
// Factored out so BOTH FadingMemoryFilter3 (generic Table 7.1 tracker) and the
// TargetManeuverEstimator (Zarchan Ch.7 Listing 7.4 homing-loop application,
// which runs a DIFFERENT, known-input-coupled recursion) derive the gains from
// the single memory factor β identically (Rule #23 — one source for the gain
// formulas, no copy-paste of 1−β³ / 1.5(1−β)²(1+β) / 0.5(1−β)³).
//   G (position) = 1 − β³
//   H (velocity) = 1.5·(1 − β)²·(1 + β)
//   K (accel)    = 0.5·(1 − β)³
// ---------------------------------------------------------------------------
struct FadingMemoryGains3 {
    Scalar g;  // position gain  G = 1 − β³
    Scalar h;  // velocity gain  H = 1.5(1−β)²(1+β)
    Scalar k;  // accel gain     K = 0.5(1−β)³
};

inline FadingMemoryGains3 fading_memory_gains_3state(Scalar beta) noexcept {
    const Scalar one_minus = Scalar{1} - beta;
    return FadingMemoryGains3{
        Scalar{1} - beta * beta * beta,
        Scalar{1.5} * one_minus * one_minus * (Scalar{1} + beta),
        Scalar{0.5} * one_minus * one_minus * one_minus,
    };
}

// ---------------------------------------------------------------------------
// FadingMemoryFilter3<T> — three-state (value, rate, accel) fading-memory
// filter (the α-β-γ tracker), Zarchan Ch.7 Table 7.1 third-order row.
//
// WHY (over the two-state): a two-state filter tracks a constant-RATE ramp with
// zero lag but LAGS a constant-ACCELERATION parabola by a fixed offset. The
// three-state carries the acceleration as a state, so it tracks a parabola with
// ZERO steady-state lag — the property a maneuvering-target estimator needs
// (the target's acceleration is exactly the quantity Augmented PN wants).
//
// MODEL (Zarchan Ch.7 Table 7.1, third-order / three-state row):
//   prediction:  x̂⁻ₙ = x̂ₙ₋₁ + dt·ẋ̂ₙ₋₁ + ½·dt²·ẍ̂ₙ₋₁
//                ẋ̂⁻ₙ = ẋ̂ₙ₋₁ + dt·ẍ̂ₙ₋₁
//                ẍ̂⁻ₙ = ẍ̂ₙ₋₁
//   residual:    rₙ   = zₙ − x̂⁻ₙ
//   correction:  x̂ₙ  = x̂⁻ₙ + G·rₙ            (G = 1 − β³)
//                ẋ̂ₙ  = ẋ̂⁻ₙ + (H/dt)·rₙ        (H = 1.5(1−β)²(1+β))
//                ẍ̂ₙ  = ẍ̂⁻ₙ + (2K/dt²)·rₙ      (K = 0.5(1−β)³)
//
//   β ∈ [0, 1) is the same memory/bandwidth knob as the two-state. Note: unlike
//   the two-state, β = 0 does NOT reduce to a finite difference — it is the
//   widest-bandwidth (deadbeat-like) corner (G=1, H=1.5, K=0.5). Higher β ⇒
//   smoother, more lag.
//
// @req SR-GUI-LOS-FILTER-009 three-state fading-memory filter shall implement
//                            the Zarchan Ch.7 Table 7.1 third-order recursion
//                            (G=1−β³, H=1.5(1−β)²(1+β), K=0.5(1−β)³).
// @req SR-GUI-LOS-FILTER-010 a constant-acceleration (parabola) input shall be
//                            tracked with zero steady-state error in all three
//                            states for any β ∈ [0,1).
// @req SR-GUI-LOS-FILTER-011 NaN/Inf measurement shall be rejected without
//                            corrupting filter state (Rule #12).
//
// IEEE 754 audit (Rule #12):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - The only divisions are by dt and dt², both gated by the [min,max] dt
//     envelope before use (no div-by-zero, no Inf from a tiny dt).
//   - No σ inputs here (deterministic filter — no noise draw).
//   - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #20 determinism: caller-owned state, no RNG, no wall clock; β + gains
//   fixed at construction (dt-agnostic, exactly as Zarchan prints).
// Rule #21/#22/#23/#25/#26/#27: same compliance as FadingMemoryFilter2 above.
// ---------------------------------------------------------------------------
template <typename T>
class FadingMemoryFilter3 {
   public:
    static FadingMemoryFilter3<T> from_beta(Scalar beta) {
        JIHAD_ASSERT(std::isfinite(beta));
        JIHAD_ASSERT(beta >= kFadingMemoryBetaMin && beta < kFadingMemoryBetaMax);
        return FadingMemoryFilter3<T>(beta);
    }

    // Apply one filter step at sample interval dt_s and return the acceleration
    // estimate ẍ̂ₙ (the maneuvering-target quantity). dt_s is validated against
    // the physical envelope (Rule #12 + Rule #32).
    T update(const T& measurement_in, Scalar dt_s) {
        // Rule #12 + Rule #13: reject non-finite measurements at the gate.
        if (!is_all_finite_(measurement_in)) {
            ++rejected_count_;
            return has_state_ ? accel_ : zero_();
        }

        if (!has_state_) {
            // First-sample seed: value = measurement, rate/accel = 0 (or priors
            // set via seed_rate()/seed_accel()). dt is not used here.
            value_ = measurement_in;
            has_state_ = true;
            return accel_;
        }

        JIHAD_ASSERT(std::isfinite(dt_s) && dt_s >= kFadingMemoryDtMinS &&
                     dt_s <= kFadingMemoryDtMaxS);

        // Zarchan Ch.7 Table 7.1 three-state recursion.
        const Scalar half_dt2 = Scalar{0.5} * dt_s * dt_s;
        const T value_pred = value_ + rate_ * dt_s + accel_ * half_dt2;  // x̂⁻ₙ
        const T rate_pred = rate_ + accel_ * dt_s;                       // ẋ̂⁻ₙ
        const T residual = measurement_in - value_pred;                  // rₙ
        value_ = value_pred + g_ * residual;                            // G
        rate_ = rate_pred + (h_ / dt_s) * residual;                     // H/dt
        accel_ = accel_ + (Scalar{2} * k_ / (dt_s * dt_s)) * residual;  // 2K/dt²
        return accel_;
    }

    // Optional a-priori seeds, used only before the first measurement so the
    // warm-up starts from sane states instead of zero. No-op once state exists.
    void seed_rate(const T& rate0) {
        if (!has_state_) rate_ = rate0;
    }
    void seed_accel(const T& accel0) {
        if (!has_state_) accel_ = accel0;
    }

    void reset() noexcept {
        value_ = zero_();
        rate_ = zero_();
        accel_ = zero_();
        has_state_ = false;
    }

    bool has_state() const noexcept { return has_state_; }
    Scalar beta() const noexcept { return beta_; }
    Scalar gain_position() const noexcept { return g_; }  // G = 1 − β³
    Scalar gain_velocity() const noexcept { return h_; }  // H = 1.5(1−β)²(1+β)
    Scalar gain_accel() const noexcept { return k_; }     // K = 0.5(1−β)³
    T value() const noexcept { return value_; }
    T rate() const noexcept { return rate_; }
    T accel() const noexcept { return accel_; }
    std::uint64_t rejected_count() const noexcept { return rejected_count_; }

   private:
    explicit FadingMemoryFilter3(Scalar beta) noexcept
        : beta_(beta),
          g_(fading_memory_gains_3state(beta).g),
          h_(fading_memory_gains_3state(beta).h),
          k_(fading_memory_gains_3state(beta).k),
          value_(zero_()),
          rate_(zero_()),
          accel_(zero_()) {}

    static T zero_() {
        if constexpr (std::is_floating_point_v<T>) {
            return T(0);
        } else {
            return T::Zero();
        }
    }

    static bool is_all_finite_(const T& v) noexcept {
        if constexpr (std::is_floating_point_v<T>) {
            return std::isfinite(v);
        } else {
            return v.allFinite();
        }
    }

    Scalar beta_;
    Scalar g_;  // G = 1 − β³
    Scalar h_;  // H = 1.5(1−β)²(1+β)
    Scalar k_;  // K = 0.5(1−β)³
    T value_;
    T rate_;
    T accel_;
    bool has_state_ = false;
    std::uint64_t rejected_count_ = 0;
};

}  // namespace jihad::gnc
