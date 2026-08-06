/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/gnc/first_order_iir.hpp — Zarchan Ch.1 first-order IIR / fading-memory
// filter (J-R7.36.x — Zarchan Ch.1 audit Gap #4 closure: F12/orphan PN LOS-rate
// smoothing).
//
//
// @req SR-GUI-LOS-FILTER-001 first-order IIR shall implement the Zarchan
//                            canonical form  y_{n+1} = y_n + G*(x_{n+1} - y_n)
// @req SR-GUI-LOS-FILTER-002 step response shall match closed-form
//                            y_n = 1 - (1-G)^n within 1e-12 (Listing 1.2)
// @req SR-GUI-LOS-FILTER-003 NaN/Inf measurement shall be rejected without
//                            corrupting filter state (Rule #12)
// @req SR-GUI-LOS-FILTER-004 same inputs (incl. seed-free) shall produce
//                            bit-identical outputs across runs (Rule #20)
//
// IEEE 754 audit (Rule #12):
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - All divisions check denominator (or use floor / safe_divide).
//   - All sigma inputs floored to max(σ², 1e-12).  N/A — no σ here.
//   - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// References:
//   Zarchan, P. (2012). Tactical and Strategic Missile Guidance, 6th ed.
//     §1 (Numerical Techniques) — fading-memory filter, Listing 1.2,
//        closed-form  y_n = 1 - (1-G)^n.
//     §8 (Noise and Filtering) — application of fading memory to LOS rate.
//     §16 (Tactical Seeker Loops) — higher-order α-β-γ tracking; this shared
//        FirstOrderIir remains the bounded flight-path smoothing primitive.
//
// Two parameterisation modes:
//   1. Constant gain G ∈ (0, 1]  (Zarchan canonical, sample-rate dependent).
//   2. Cutoff frequency f_c [Hz] (Ts-aware: G = 1 - exp(-2π f_c · dt)).
//
// Mode 2 yields a bandwidth-invariant response when dt varies (e.g. between
// builds with different tick rates), which mode 1 does not. Both modes are
// canonical and used in JIHAD: PID rate LPF (`control.cpp:112`) uses mode 1
// with constant `omega_lpf_alpha = 0.7`; INDI/L1/actuator (`indi_autopilot.cpp:64`,
// `actuator.cpp:135`) use mode 2 with explicit τ or f_c.
//
// Rule #20 determinism: caller-owned state, no RNG, no wall clock; the only
// source of nondeterminism (dt drift) is provided by the caller.
// Rule #21 portability: Eigen + std::isfinite only; header-only, no platform
// extensions. Wire-format clean (no `static_assert(sizeof+alignof)` because
// state is internal-only — never serialised).
// Rule #22/25 maintainability: single template, < 80 lines body, every
// constant named, every parameter unit-suffixed.
// Rule #23 reusability: templated on T (Scalar, Vector3, Vector4); same
// header serves PN LOS rate (Vector3), future scalar smoothers (e.g. range
// rate), and unit tests.
// Rule #26 real-time bounded: no heap, no recursion, no exceptions, single
// pass per update, O(1) memory.
// Rule #27 defensive branching: every if/else chain terminates explicitly;
// no fall-through; no FP equality on user inputs.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <cmath>
#include <type_traits>

namespace jihad::gnc {

// Physical envelope for the cutoff-Hz parameterisation. Documented in
// docs/system/PHYSICAL_ENVELOPE.yaml::los-rate-filter-cutoff-hz.
//
// Lower bound 0.0 is a sentinel meaning "filter disabled" (caller passes
// the raw measurement through). The cutoff envelope used when the filter
// is *enabled* is [kFirstOrderIirCutoffMinHz, kFirstOrderIirCutoffMaxHz].
//
// Upper bound 500 Hz: at the canonical 1 kHz autopilot tick (`dt = 1 ms`,
// `rate_scheduler.hpp:9`) this corresponds to G = 1 - exp(-π) ≈ 0.957 —
// nearly a passthrough, which is the reasonable upper edge before the
// filter loses meaningful smoothing power. Above 500 Hz the filter stops
// being useful at typical JIHAD tick rates.
inline constexpr Scalar kFirstOrderIirCutoffMinHz = 0.1;
inline constexpr Scalar kFirstOrderIirCutoffMaxHz = 500.0;
inline constexpr Scalar kFirstOrderIirGainMin = 0.0;  // exclusive (validated below)
inline constexpr Scalar kFirstOrderIirGainMax = 1.0;
inline constexpr Scalar kFirstOrderIirTwoPi = 2.0 * 3.14159265358979323846;

// Holzmann Rule 2 + Rule #26: filter has zero loops; this constant exists
// only so adversarial fuzz tests have a documented upper bound on dt the
// filter will accept (matches `physical_envelope::kSimIntegrationDtMaxS`).
inline constexpr Scalar kFirstOrderIirDtMaxS = 0.1;
inline constexpr Scalar kFirstOrderIirDtMinS = 1e-6;

// ---------------------------------------------------------------------------
// FirstOrderIir<T> — single-state fading-memory filter.
//
// Template parameter T: must be either a floating-point Scalar OR an Eigen
// fixed-size vector (Vector3, Vector4). The Eigen path uses `.allFinite()`
// for NaN rejection; the scalar path uses `std::isfinite`.
//
// Construction (factory style — Rule #24 explicit construction modes):
//   auto f = FirstOrderIir<Vector3>::from_constant_gain(0.5);
//   auto f = FirstOrderIir<Vector3>::from_cutoff_hz(10.0);
//   auto f = FirstOrderIir<Vector3>::disabled();   // sentinel passthrough
//
// Lifecycle:
//   - First update() seeds state with the first finite measurement
//     (no warm-up bias).
//   - Subsequent updates apply  state += G * (measurement - state).
//   - reset() clears state; next update() seeds again.
//   - update() returns the post-update state.
//   - NaN/Inf measurement leaves the state untouched and returns the
//     previous state (or the measurement itself unchanged if the filter
//     has no state yet — caller decides via has_state()).
// ---------------------------------------------------------------------------
template <typename T>
class FirstOrderIir {
   public:
    // CLOSED-ENUM (Rule #24): adding Mode requires:
    //   - first_order_iir.hpp factory methods + update() switch branch
    //   - every consumer that reads `mode()` (sensor models, autopilots,
    //     anti-windup, telemetry)
    //   - DAL B reviewer pass (filter mode affects steady-state dynamics)
    // Rationale: 3 modes cover the canonical first-order IIR design
    // surface — disabled passthrough (no-op default), constant gain
    // (Zarchan Ch.1 form), Ts-aware cutoff (frequency-design form).
    // A new mode = new filter mathematics, not an enum extension.
    enum class Mode { kDisabled, kConstantGain, kCutoffHz };

    // Static factory: filter that always returns its input unchanged.
    // Used as a no-op default so callers can hold a FirstOrderIir<T> by
    // value without conditional branching at every update site.
    static FirstOrderIir<T> disabled() noexcept {
        return FirstOrderIir<T>(Mode::kDisabled, /*param=*/0.0);
    }

    // Static factory: Zarchan canonical form, constant gain G ∈ (0, 1].
    //
    // G must be strictly positive (G = 0 freezes the filter at its initial
    // value, which is misleading — use disabled() instead) and ≤ 1 (G > 1
    // amplifies the residual, which makes the filter unstable).
    static FirstOrderIir<T> from_constant_gain(Scalar gain_dimensionless) {
        JIHAD_ASSERT(std::isfinite(gain_dimensionless));
        JIHAD_ASSERT(gain_dimensionless > kFirstOrderIirGainMin &&
                     gain_dimensionless <= kFirstOrderIirGainMax);
        return FirstOrderIir<T>(Mode::kConstantGain, gain_dimensionless);
    }

    // Static factory: Ts-aware cutoff form. The effective per-tick gain is
    // recomputed each update() as  G = 1 - exp(-2π · f_cutoff_hz · dt).
    // This yields a discrete first-order IIR whose -3 dB point matches
    // the requested cutoff regardless of the simulation tick rate, which
    // mode kConstantGain does not.
    static FirstOrderIir<T> from_cutoff_hz(Scalar cutoff_hz) {
        JIHAD_ASSERT(std::isfinite(cutoff_hz));
        JIHAD_ASSERT(cutoff_hz >= kFirstOrderIirCutoffMinHz &&
                     cutoff_hz <= kFirstOrderIirCutoffMaxHz);
        return FirstOrderIir<T>(Mode::kCutoffHz, cutoff_hz);
    }

    // Apply one filter step. dt_s is required only when mode_ == kCutoffHz;
    // it is ignored in the other two modes (kDisabled / kConstantGain) so
    // the caller does not need conditional dispatch at the call site.
    //
    // Returns the post-update filter state. If the measurement is non-finite
    // the state is left untouched and the *previous* state is returned (or
    // the input passed through unchanged if mode_ == kDisabled).
    //
    // NOT noexcept: in kCutoffHz mode the dt_s envelope is validated by
    // JIHAD_ASSERT (Rule #12 + Rule #32), which throws on host builds and
    // traps on ARM. The throw is intended — it surfaces logic bugs (e.g.
    // a caller sending dt = 0 after a sim restart) at the gate before
    // they corrupt filter state.
    T update(const T& measurement_in, Scalar dt_s) {
        // Rule #12 + Rule #13: reject non-finite measurements at the gate.
        // We do NOT propagate NaN into state_ — once corrupted, recovery
        // would require external intervention.
        if (!is_all_finite_(measurement_in)) {
            ++rejected_count_;
            // Caller can detect this via rejected_count() and downgrade
            // gracefully (e.g. degrade to ballistic, raise FDIR flag).
            return has_state_ ? state_ : measurement_in;
        }

        if (mode_ == Mode::kDisabled) {
            // Passthrough mode: behaves like an identity filter so callers
            // can hold one by value without branching. has_state_ stays
            // false so the caller can introspect the filter's role.
            return measurement_in;
        }

        if (!has_state_) {
            // First-sample seed: avoids the warm-up artefact where state
            // would drift from zero towards the measurement over many ticks.
            // This is the canonical Zarchan/Brookner choice for fading
            // memory filters when no prior estimate exists.
            state_ = measurement_in;
            has_state_ = true;
            return state_;
        }

        const Scalar gain = effective_gain_(dt_s);
        // Zarchan canonical update:  state += G * (measurement - state)
        //              ≡             state = (1-G)*state + G*measurement
        // Both forms produce identical results; the residual form below is
        // the one Zarchan prints in Listing 1.2 + the form used by
        // PID/INDI/L1 elsewhere in JIHAD — keeps the pattern uniform.
        state_ += gain * (measurement_in - state_);
        return state_;
    }

    void reset() noexcept {
        state_ = T{};
        has_state_ = false;
        // rejected_count_ persists across reset on purpose: it is a
        // diagnostic / audit counter, not a per-engagement state.
    }

    bool has_state() const noexcept { return has_state_; }
    Mode mode() const noexcept { return mode_; }
    Scalar param() const noexcept { return param_; }
    T state() const noexcept { return state_; }

    // Number of measurements rejected for non-finite input since
    // construction (Rule #12 diagnostic — surfaces NaN-poisoning attempts
    // to FDIR / structured logger).
    std::uint64_t rejected_count() const noexcept { return rejected_count_; }

   private:
    FirstOrderIir(Mode mode, Scalar param) noexcept
        : mode_(mode), param_(param), state_(T{}) {}

    // Per-update gain. For kConstantGain it is just the static G; for
    // kCutoffHz it is the Ts-aware mapping from cutoff-Hz + dt to G.
    Scalar effective_gain_(Scalar dt_s) const {
        if (mode_ == Mode::kConstantGain) {
            return param_;
        }
        // kCutoffHz: validate dt is in the documented physical envelope
        // before plugging into the exponential. Out-of-envelope dt would
        // produce a meaningless G (negative for dt < 0, > 1 for dt > many
        // time constants).
        JIHAD_ASSERT(std::isfinite(dt_s));
        JIHAD_ASSERT(dt_s >= kFirstOrderIirDtMinS &&
                     dt_s <= kFirstOrderIirDtMaxS);
        const Scalar exponent = -kFirstOrderIirTwoPi * param_ * dt_s;
        const Scalar gain = 1.0 - std::exp(exponent);
        JIHAD_ASSERT(std::isfinite(gain));
        JIHAD_ASSERT(gain > 0.0 && gain <= 1.0);
        return gain;
    }

    // Type-dispatched finite check: Eigen vectors expose .allFinite();
    // floating-point scalars use std::isfinite. Resolved at compile time.
    static bool is_all_finite_(const T& v) noexcept {
        if constexpr (std::is_floating_point_v<T>) {
            return std::isfinite(v);
        } else {
            return v.allFinite();
        }
    }

    Mode mode_;
    Scalar param_;             // gain G (Mode::kConstantGain) or f_c [Hz] (kCutoffHz)
    T state_;
    bool has_state_ = false;
    std::uint64_t rejected_count_ = 0;
};

}  // namespace jihad::gnc
