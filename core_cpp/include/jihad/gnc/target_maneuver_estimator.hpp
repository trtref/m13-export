// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/target_maneuver_estimator.hpp — Zarchan Ch.7 "Estimating Target
// Maneuver" (Listing 7.4 + Fig 7.23-7.25): a three-state fading-memory filter
// on the RELATIVE-POSITION pseudo-measurement that estimates the TARGET
// acceleration (the quantity Augmented Proportional Navigation needs).
//
//
// WHY THIS EXISTS (the structural gap it closes):
//   Augmented PN (APN) augments the PN command with a target-maneuver term
//   (½·N·a_T). The closed-loop simulator fed APN the TRUTH target acceleration
//   (TargetState::accel_ned) — optimistic, and impossible on a real missile.
//   Zarchan Ch.7 states the resolution: with angle-only sensing you cannot
//   estimate the maneuver, but a radar seeker that also measures RANGE forms a
//   pseudo-measurement of relative POSITION,  y* = range × LOS, and a
//   three-state fading-memory filter on y* estimates the relative
//   acceleration; subtracting the KNOWN missile acceleration isolates the
//   target maneuver. This class is that estimator.
//
// MODEL (Zarchan Ch.7 Listing 7.4, generalised from the planar scalar to T):
//   states:  ŷ (rel. position), ŷ̇ (rel. velocity), n̂_T (TARGET acceleration)
//   known input:  a_M (missile acceleration — commanded/achieved, NOT noisy)
//   The relative acceleration is (n̂_T − a_M); feeding the known a_M into the
//   prediction lets the third state track the TARGET accel directly:
//
//     predict:   ŷ⁻ = ŷ + dt·ŷ̇ + ½·dt²·(n̂_T − a_M)
//     residual:  r  = y* − ŷ⁻                       (y* = range × LOS_measured)
//     correct:   ŷ   = ŷ⁻ + G·r                      (G = 1 − β³)
//                ŷ̇   = ŷ̇ + dt·(n̂_T − a_M) + (H/dt)·r (H = 1.5(1−β)²(1+β))
//                n̂_T = n̂_T + (2K/dt²)·r              (K = 0.5(1−β)³)
//
//   With a_M = 0 the recursion reduces to the generic three-state filter
//   (FadingMemoryFilter3) and n̂_T tracks the relative acceleration; with a_M
//   ≠ 0 (the missile maneuvering) the (n̂_T − a_M) coupling isolates the TARGET
//   maneuver — the value Zarchan's Listing 7.4 adds over a bare 3-state filter.
//
//   The gains are the SAME three-state gains as FadingMemoryFilter3
//   (fading_memory_gains_3state — Rule #23, one source for the β formulas).
//
// @req SR-GUI-TGT-MANEUVER-001 the estimator shall implement the Zarchan Ch.7
//                              Listing 7.4 three-state recursion on the
//                              relative-position pseudo-measurement with the
//                              known missile acceleration coupled into the
//                              prediction, and expose the estimated target
//                              acceleration.
// @req SR-GUI-TGT-MANEUVER-002 a constant target maneuver shall be estimated
//                              with zero steady-state error EVEN WHEN the
//                              missile is maneuvering (the known-input coupling
//                              isolates the target accel).
// @req SR-GUI-TGT-MANEUVER-003 NaN/Inf measurement or missile-accel input shall
//                              be rejected without corrupting state (Rule #12).
// @req SR-GUI-TGT-MANEUVER-004 same inputs shall produce bit-identical outputs
//                              across runs (Rule #20 — no RNG, no wall clock).
//
// IEEE 754 audit (Rule #12):
//   - All scalar/vector finiteness checks reject on NaN, never accept.
//   - The only divisions are by dt and dt², both gated by the [min,max] dt
//     envelope before use (no div-by-zero, no Inf from a tiny dt).
//   - No σ inputs here (deterministic estimator — the noise lives in y*).
//   - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #20 determinism: caller-owned state, no RNG, no wall clock; gains fixed
//   at construction. Rule #21/#22/#23/#25/#26/#27: header-only, Eigen +
//   std::isfinite only, every constant named, no heap/recursion/exceptions in
//   the steady-state path, defensive branching.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/gnc/fading_memory_filter.hpp"

#include <cmath>
#include <cstdint>
#include <type_traits>

namespace jihad::gnc {

// dt envelope (mirrors the fading-memory filter bounds). The estimator divides
// by dt and dt², so dt is gated before use.
inline constexpr Scalar kTargetManeuverDtMinS = kFadingMemoryDtMinS;
inline constexpr Scalar kTargetManeuverDtMaxS = kFadingMemoryDtMaxS;

// ---------------------------------------------------------------------------
// TargetManeuverEstimator<T> — Zarchan Ch.7 Listing 7.4 three-state target-
// maneuver estimator. T is a Scalar (planar) or an Eigen vector (Vector3 — the
// NED relative-position pseudo-measurement and the NED missile acceleration).
//
// Construction (factory style, Rule #24):
//   auto e = TargetManeuverEstimator<Vector3>::from_beta(0.8);  // Zarchan nominal
//
// Lifecycle:
//   - First update() seeds ŷ = first finite pseudo-measurement, ŷ̇ = n̂_T = 0
//     and returns n̂_T = 0 (no warm-up spike).
//   - Subsequent updates apply the Listing 7.4 recursion and return n̂_T.
//   - reset() clears state; next update() re-seeds.
//   - A non-finite pseudo-measurement OR missile-accel leaves the state
//     untouched and returns the previous n̂_T — never propagates NaN (Rule #12).
// ---------------------------------------------------------------------------
template <typename T>
class TargetManeuverEstimator {
   public:
    static TargetManeuverEstimator<T> from_beta(Scalar beta) {
        JIHAD_ASSERT(std::isfinite(beta));
        JIHAD_ASSERT(beta >= kFadingMemoryBetaMin && beta < kFadingMemoryBetaMax);
        return TargetManeuverEstimator<T>(beta);
    }

    // One estimator step. ``rel_pos_meas`` is the relative-position pseudo-
    // measurement (range × measured LOS unit ≈ target_pos − missile_pos);
    // ``missile_accel`` is the KNOWN missile acceleration (commanded/achieved,
    // NED). Returns the estimated TARGET acceleration n̂_T.
    T update(const T& rel_pos_meas, const T& missile_accel, Scalar dt_s) {
        // Rule #12 + Rule #13: reject non-finite inputs at the gate; do NOT let
        // NaN/Inf into the recursive state (it would be unrecoverable).
        if (!is_all_finite_(rel_pos_meas) || !is_all_finite_(missile_accel)) {
            ++rejected_count_;
            return has_state_ ? target_accel_ : zero_();
        }

        if (!has_state_) {
            // First-sample seed: ŷ = measurement, ŷ̇ = n̂_T = 0. dt unused here.
            rel_pos_ = rel_pos_meas;
            has_state_ = true;
            return target_accel_;
        }

        // dt envelope precondition (the corrections below divide by dt / dt²).
        JIHAD_ASSERT(std::isfinite(dt_s) && dt_s >= kTargetManeuverDtMinS &&
                     dt_s <= kTargetManeuverDtMaxS);

        // Zarchan Ch.7 Listing 7.4 recursion. The relative acceleration used in
        // the prediction is (n̂_T − a_M): feeding the KNOWN missile accel lets
        // the third state track the TARGET accel directly.
        const T rel_accel_pred = target_accel_ - missile_accel;  // n̂_T − a_M
        const T predicted = rel_pos_ + rel_vel_ * dt_s +
                            rel_accel_pred * (Scalar{0.5} * dt_s * dt_s);
        const T residual = rel_pos_meas - predicted;
        const T rel_vel_old = rel_vel_;
        rel_pos_ = predicted + g_ * residual;                      // G
        rel_vel_ = rel_vel_old + rel_accel_pred * dt_s + (h_ / dt_s) * residual;  // H/dt
        target_accel_ =
            target_accel_ + (Scalar{2} * k_ / (dt_s * dt_s)) * residual;  // 2K/dt²
        return target_accel_;
    }

    void reset() noexcept {
        rel_pos_ = zero_();
        rel_vel_ = zero_();
        target_accel_ = zero_();
        has_state_ = false;
    }

    bool has_state() const noexcept { return has_state_; }
    Scalar beta() const noexcept { return beta_; }
    T rel_position() const noexcept { return rel_pos_; }       // ŷ
    T rel_velocity() const noexcept { return rel_vel_; }       // ŷ̇
    T target_accel() const noexcept { return target_accel_; }  // n̂_T
    std::uint64_t rejected_count() const noexcept { return rejected_count_; }

   private:
    explicit TargetManeuverEstimator(Scalar beta) noexcept
        : beta_(beta),
          g_(fading_memory_gains_3state(beta).g),
          h_(fading_memory_gains_3state(beta).h),
          k_(fading_memory_gains_3state(beta).k),
          rel_pos_(zero_()),
          rel_vel_(zero_()),
          target_accel_(zero_()) {}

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
    T rel_pos_;       // ŷ
    T rel_vel_;       // ŷ̇
    T target_accel_;  // n̂_T (the estimated maneuver)
    bool has_state_ = false;
    std::uint64_t rejected_count_ = 0;
};

}  // namespace jihad::gnc
