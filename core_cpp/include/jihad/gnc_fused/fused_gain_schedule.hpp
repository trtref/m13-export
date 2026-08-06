/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_gain_schedule.hpp — FRG per-phase gain schedule.
//
// THE SCHEDULING CONCEPT (PLANS/FUSED_RESERVE_GNC §"scheduling"):
// gains are stored Q-INVARIANT (k* = K · q_design) and the runtime divides by
// the live dynamic pressure q̄ to recover the physical gain:
//
//     K = k* / max(q̄, q_floor)
//
// because aerodynamic control effectiveness ∝ q̄, so K ∝ 1/q̄ keeps the loop
// gain constant across the envelope. This is v4's `K = base/q` (PILOT.CPP:658)
// systematised — identical in spirit to the primary system's
// `QNormalisedThreeLoopScheduler`, but INDEPENDENT (own clone, gnc_fused/) and
// indexed by an outer PHASE axis: a 6-page "notebook", one page per SixPhase.
//
// Each page declares its FORM:
//   * None        → no control (neutral fins) — the ballistic phase.
//   * QNormScalar → one base gain set ÷ q̄            (v4's active mechanism).
//   * QNorm2D     → a (Mach × altitude) anchor grid ÷ q̄; the 2D REFINEMENT of
//                   the base (v4's mostly-commented `look2_binlxpw` tables).
//
// ALL VALUES ARE EMPTY (zero base, no anchors, form None) in this commit — the
// STRUCTURE ships now, the numbers are ported from PILOT.CPP later. An empty
// page ⇒ resolve() returns zeros ⇒ neutral fins ⇒ the primary path stays
// bit-identical (Rule #20). An empty 2D anchor set falls back to the scalar
// base (graceful degradation).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc_fused/fused_phase_map.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace jihad::gnc_fused {

inline constexpr std::size_t kFrgGainChannelCount = 11;

enum class FrgGainChannel : std::uint8_t {
    Att = 0,
    Rate = 1,
    Integral = 2,
    RollRate = 3,
    AttYaw = 4,
    RateYaw = 5,
    IntegralYaw = 6,
    InnerPitch = 7,
    InnerYaw = 8,
    RollAtt = 9,
    RollIntegral = 10,
};

// ---------------------------------------------------------------------------
// FrgThreeLoopGains — one three-loop gain set. Dual-role (documented at each
// boundary, Rule #25):
//   * inside a schedule PAGE  → the values are Q-INVARIANT (k = K · q_design);
//   * returned by resolve()   → the values are the PHYSICAL gains K (= k ÷ q̄).
// Units: physical gain (·Pa in the q-invariant form). All zero = an empty set.
// ---------------------------------------------------------------------------
struct FrgThreeLoopGains {
    jihad::Scalar k_att = 0;   // outer attitude/accel P
    jihad::Scalar k_rate = 0;  // inner body-rate feedback
    jihad::Scalar k_int = 0;   // integral term
    jihad::Scalar k_roll = 0;  // roll channel
    // Optional axis-specific extensions used by a causal control profile.
    // `split_axes=false` preserves the original four-gain law exactly.
    jihad::Scalar k_att_yaw = 0;
    jihad::Scalar k_rate_yaw = 0;
    jihad::Scalar k_int_yaw = 0;
    // v4 out_integ_wz/out_integ_wy rate-integrator gains. Zero keeps the
    // historical FRG direct rate-damping law unchanged.
    jihad::Scalar k_inner_pitch = 0;
    jihad::Scalar k_inner_yaw = 0;
    // Optional pressure-scheduled roll-angle PI gains. When the flag is set,
    // these resolved gains replace the phase-level q-normalised P/I pair.
    jihad::Scalar k_roll_att = 0;
    jihad::Scalar k_roll_int = 0;
    bool split_axes = false;
    bool scheduled_roll_loop = false;

    jihad::Scalar yaw_att() const noexcept {
        return split_axes ? k_att_yaw : k_att;
    }
    jihad::Scalar yaw_rate() const noexcept {
        return split_axes ? k_rate_yaw : k_rate;
    }
    jihad::Scalar yaw_int() const noexcept {
        return split_axes ? k_int_yaw : k_int;
    }

    // Recover the physical gains by dividing every (q-invariant) factor by q̄
    // (clamped to q_floor). The v4 `K = base/q` step (PILOT.CPP:658).
    FrgThreeLoopGains over_qbar(jihad::Scalar q_dynamic_pa,
                                jihad::Scalar q_floor_pa) const noexcept;
};

enum class FrgGainForm : std::uint8_t {
    None = 0,         // no control — neutral fins (ballistic phase)
    QNormScalar = 1,  // one base set ÷ q̄        (v4 active mechanism)
    QNorm2D = 2,      // Mach × altitude grid ÷ q̄ (2D refinement, optional)
    QRational = 3,    // per-gain rational num(q̄)/den(q̄) (v4 EXACT form)
};

// ---------------------------------------------------------------------------
// FrgQRational — ONE gain as a rational function of q̄:
//
//     K(q̄) = num(q̄) / den(q̄)
//           = (a₀ + a₁·q̄ + a₂·q̄² + …) / (b₀ + b₁·q̄ + b₂·q̄² + …)
//
// This SINGLE form subsumes every v4 gain expression (PILOT.CPP), because v4's
// gains are NOT all `k/q` — they include shifted `/(q+c)`, polynomial `/(q³…)`,
// and constant-asymptote numerators. The mapping (coeffs ASCENDING power):
//   * constant k        → num=[k],            den=[1]      (no q division)
//   * k/q               → num=[k],            den=[0,1]
//   * (a·q+b)/(q+c)      → num=[b,a],          den=[c,1]
//   * cubic/cubic        → num=[a0,a1,a2,a3],  den=[b0,b1,b2,b3]
//
// Evaluated by Horner (O(degree), bounded, deterministic — Rule #26). The
// input q̄ is clamped to q_floor first (v4 clamps q at low speed, PILOT.CPP:192)
// and the denominator is floored away from zero (Rule #12 NaN/Inf-safe). num/den
// are loaded at construction, read-only in the tick (no heap in the hot path).
// ---------------------------------------------------------------------------
struct FrgQRational {
    std::vector<jihad::Scalar> num;  // numerator coeffs, ASCENDING power
    std::vector<jihad::Scalar> den{jihad::Scalar{1}};  // default [1] ⇒ polynomial

    // Evaluate num(q̄)/den(q̄) at q̄ (clamped to q_floor). Empty num ⇒ 0.
    jihad::Scalar eval(jihad::Scalar q_dynamic_pa,
                       jihad::Scalar q_floor_pa) const noexcept;
};

// ---------------------------------------------------------------------------
// FrgRationalGains — the four three-loop channels, each an independent rational
// in q̄. This is what the operator authors per phase from the UI (a per-gain
// form/template picker chooses each channel's num/den — "÷ q", "÷ (q+c)",
// "constant", or raw polynomial). Empty channel ⇒ that gain is 0.
// ---------------------------------------------------------------------------
struct FrgRationalGains {
    FrgQRational k_att;
    FrgQRational k_rate;
    FrgQRational k_int;
    FrgQRational k_roll;
    FrgQRational k_att_yaw;
    FrgQRational k_rate_yaw;
    FrgQRational k_int_yaw;
    FrgQRational k_inner_pitch;
    FrgQRational k_inner_yaw;
    FrgQRational k_roll_att;
    FrgQRational k_roll_int;

    // Evaluate all four channels at q̄ → the PHYSICAL gains K.
    FrgThreeLoopGains eval(jihad::Scalar q_dynamic_pa,
                           jihad::Scalar q_floor_pa) const noexcept;
};

// Causal clock used by a destination-page gain transition. Most schedules
// define zero progress on the regime-entry sample. Recovered source laws may
// instead store the previous executed sample time and therefore enter the
// first destination sample with one dt of progress already accumulated.
enum class FrgTransitionTimeOrigin : std::uint8_t {
    RegimeEntry = 0,
    PreviousSampleBoundary = 1,
};

// ---------------------------------------------------------------------------
// FrgPhaseSchedule — one page of the notebook: the schedule for a single phase.
// ---------------------------------------------------------------------------
struct FrgPhaseSchedule {
    FrgGainForm form = FrgGainForm::None;
    FrgThreeLoopGains base;  // scalar base (EMPTY now)

    // Per-gain rational schedule (form == QRational) — the v4-EXACT form where
    // each of the four channels is an independent num(q̄)/den(q̄). EMPTY channels
    // ⇒ that gain is 0. Authored from the UI per phase × per gain.
    FrgRationalGains rational;

    // Optional 2D (Mach × altitude) refinement. EMPTY ⇒ resolve() falls back to
    // `base`. `anchors` is row-major over [altitude_axis_m][mach_axis]. Loaded
    // at construction (design-time), read-only in the tick (Rule #26).
    std::vector<jihad::Scalar> mach_axis;
    std::vector<jihad::Scalar> altitude_axis_m;
    std::vector<FrgThreeLoopGains> anchors;

    jihad::Scalar q_floor_pa = jihad::Scalar{1};  // clamp for q≈0 (launch pad)
    jihad::Scalar transition_blend_s = 0;         // k_5 ramp INTO this phase
    FrgTransitionTimeOrigin transition_time_origin =
        FrgTransitionTimeOrigin::RegimeEntry;
    // Optional per-channel entry values for a transition. If any channel is
    // enabled, only those channels ramp from the explicit value; all omitted
    // channels take the destination page immediately. With no explicit entry
    // values, the historical generic behavior blends every channel from the
    // previously resolved page.
    FrgThreeLoopGains transition_from_explicit;
    std::array<bool, kFrgGainChannelCount>
        transition_from_explicit_enabled{};
    // Optional per-channel cap on the normalized transition progress.  An
    // enabled channel uses:
    //
    //   alpha = clamp(elapsed / transition_blend_s, 0, 1)
    //           * transition_blend_max_fraction
    //
    // and remains at that partial blend after the duration expires.  If any
    // channel is enabled, only explicitly selected channels transition;
    // omitted channels enter immediately.  With no authored fractions the
    // historical full-page/full-progress behavior is preserved.
    std::array<jihad::Scalar, kFrgGainChannelCount>
        transition_blend_max_fraction{};
    std::array<bool, kFrgGainChannelCount>
        transition_blend_max_fraction_enabled{};
    // Optional per-channel transition source captured one causal edge before
    // the destination edge. Unlike `regime_entry_latched_*`, this value is
    // not held as the destination gain. It seeds the current transition:
    //
    //   from = previous_edge_source[source_channel] * source_scale
    //   K = from + alpha * (K_destination(q) - from)
    //
    // The raw previous-edge snapshot is retained so a destination q-band may
    // select a different source scale without inventing another phase edge.
    // This represents source laws whose K_*11 variables are latched at one
    // edge and consumed by the following phase transition.
    std::array<jihad::Scalar, kFrgGainChannelCount>
        transition_previous_edge_source_scale{};
    std::array<FrgGainChannel, kFrgGainChannelCount>
        transition_previous_edge_source_channel{};
    std::array<bool, kFrgGainChannelCount>
        transition_previous_edge_source_enabled{};
    // Optional per-channel page values captured exactly when the pressure
    // regime/phase changes.  For each enabled channel the destination gain is
    // held at:
    //
    //     K_destination = K_previous_resolved * entry_latched_scale
    //
    // for the entire destination regime.  This is distinct from a transition
    // ramp: the captured value applies immediately and remains constant even
    // when q changes.  The generic contract represents source laws that latch
    // a gain at a causal boundary (Raj PILOT.CPP K_*00/K_*11); vehicle-specific
    // scale values live only in the catalog.
    std::array<jihad::Scalar, kFrgGainChannelCount>
        regime_entry_latched_scale{};
    // Source channel captured for each destination latch. The simple
    // `regime_entry_latched_scale` authoring path stores destination==source;
    // typed cross-channel authoring can reproduce laws whose inner-loop gain
    // is derived from a previously resolved outer-loop channel.
    std::array<FrgGainChannel, kFrgGainChannelCount>
        regime_entry_latched_source_channel{};
    std::array<bool, kFrgGainChannelCount>
        regime_entry_latched_scale_enabled{};
    // Keep the snapshot taken at an EARLIER causal edge instead of re-capturing
    // at this one. Some source laws freeze a value once and then re-scale that
    // same value across several later pages: Raj captures
    // `K_p_integ_acc11 = K_p_integ_acc` while still in Boost-1 pre-peak
    // (PILOT.CPP:317), then consumes it in Boost-1 post-peak (*0.5,
    // PILOT.CPP:345) AND throughout Boost-2 (*1.205 / *2.905 by q_v4 25,
    // PILOT.CPP:470-472). Re-capturing at the Boost-2 edge would square the
    // Boost-1 scale; without this flag the law simply cannot be expressed, and
    // the only alternative is freezing a trajectory-specific literal into the
    // catalog (Rule #37).
    std::array<bool, kFrgGainChannelCount>
        regime_entry_latched_retain{};
    // Optional resolved-gain magnitude limits, indexed by FrgGainChannel.
    // A value <= 0 disables that channel's clamp. Limits are applied after
    // rational/grid evaluation so every authored schedule form and overlay
    // observes the same safety contract. This captures legacy laws such as
    // Raj s_s==5 `K_w_pitch = min(0.4/q, 20)` without hard-coding a vehicle.
    std::array<jihad::Scalar, kFrgGainChannelCount> gain_max_abs{};

    void apply_gain_limits(FrgThreeLoopGains& gains) const noexcept;

    // Resolve the physical gains at the current flight condition:
    //   form None       ⇒ all-zero (neutral).
    //   form QRational  ⇒ rational.eval(q̄) — the v4-exact num/den per channel.
    //   form QNorm2D    ⇒ (anchors non-empty) bilinear(mach, alt) ÷ q̄, else base÷q̄.
    //   form QNormScalar⇒ base ÷ q̄.
    FrgThreeLoopGains resolve(jihad::Scalar mach, jihad::Scalar altitude_m,
                              jihad::Scalar q_dynamic_pa) const noexcept;
};

// ---------------------------------------------------------------------------
// FrgGainSchedule — the six-page notebook. Index by SixPhase (1..6); index 0
// is unused padding so `pages_[static_cast<int>(SixPhase::Boost1)]` is direct.
// ---------------------------------------------------------------------------
class FrgGainSchedule {
   public:
    FrgPhaseSchedule& page(SixPhase p) noexcept;
    const FrgPhaseSchedule& page(SixPhase p) const noexcept;

    // Select the phase page, then resolve at the flight condition.
    FrgThreeLoopGains at(SixPhase p, jihad::Scalar mach,
                         jihad::Scalar altitude_m,
                         jihad::Scalar q_dynamic_pa) const noexcept;

   private:
    std::array<FrgPhaseSchedule, 7> pages_{};  // [1..6] used, [0] unused
};

}  // namespace jihad::gnc_fused
