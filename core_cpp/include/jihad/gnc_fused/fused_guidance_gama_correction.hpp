/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_gama_correction.hpp — FRG midcourse
// trajectory-shaping correction (v4 Gama_correction clone, GUIDANCE.cpp:265).
//
// INDEPENDENT, OPT-IN clone of v4 `Gama_correction()`. An LQR-style feedback on
// the trajectory-tracking error (downrange / altitude / speed vs a nominal
// reference) that produces a flight-path-angle correction Δγ ADDED to the
// midcourse pitch command. It is GUIDANCE (an outer-loop command trim upstream
// of the three-loop), NOT control — the same tier as the boost velocity trim
// (fused_guidance_boost). Active only in the coast phases (MidcourseAsc /
// Ballistic / DescentLowQ) and only while decelerating — v4's `s_s>1 &&
// vm_dot<0` gate.
//
// HONESTY (Rule #36/#38/#109): v4 DEFINED this function but NEVER CALLED it —
// `Gama_corec` stayed 0 for the entire flight (logged to telemetry only). So
// this is a NEW capability, not a restored v4 behaviour, and its L-gains are
// NOT the v4 numbers (v4's guidance.dat is not in the repo). It MUST be
// measured before being trusted; it ships NEUTRAL by default (L_gama ≤ 0 or an
// empty reference ⇒ Δγ = 0 ⇒ bit-identical, Rule #20).
//
// Does NOT reuse the primary system's guidance — deliberate dissimilar
// redundancy (MOCK_DEBT::frg-deliberate-dissimilar-redundancy, Rule #23
// override). See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §4.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <optional>
#include <vector>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FrgGamaReference — the nominal trajectory the correction tracks (v4
// t_pos/x_pos/y_pos/v_pos). Parallel ascending-time arrays, sourced from the
// vehicle's dispersion-free reference run (e.g. raj's legacy_reference
// position_samples: time_s / legacy_x_m / legacy_y_m / speed_m_s).
//
//   time_s[i]      — schedule breakpoint (mission clock, s)
//   downrange_m[i] — x_pos: reference horizontal range from launch (m)
//   altitude_m[i]  — y_pos: reference altitude, up positive (m)
//   speed_mps[i]   — v_pos: reference horizontal speed (m/s)
//
// EMPTY ⇒ the correction is inactive (Δγ = 0).
// ---------------------------------------------------------------------------
struct FrgGamaReference {
    std::vector<jihad::Scalar> time_s;
    std::vector<jihad::Scalar> downrange_m;
    std::vector<jihad::Scalar> altitude_m;
    std::vector<jihad::Scalar> speed_mps;
    bool empty() const noexcept { return time_s.empty(); }
};

// ---------------------------------------------------------------------------
// FrgGamaCorrectionConfig — the v4 Gama_correction gains + limits.
//
//   L_x     — downrange-error gain (v4 L_x = Lx_gui[0])
//   L_y     — altitude-error gain  (v4 L_y = Ly_gui[0])
//   L_v     — speed-error gain     (v4 L_v = Lv_gui[0])
//   L_gama  — normaliser           (v4 L_gama = Lgama_gui[0]); ≤ 0 ⇒ INACTIVE
//   clamp_rad — command clamp (v4 fixed ±0.07 rad ≈ ±4°)
//   ramp_s    — entry ramp (v4 fixed 3 s)
//   reference — the nominal trajectory to track
//
// v4 law: Gama_corec = -(L_v·δv + L_x·δx + L_y·δy) / L_gama, clamped to
// ±clamp_rad, ramped in over ramp_s. Neutral by default (L_gama = 0 or empty
// reference) ⇒ Δγ = 0 ⇒ bit-identical (Rule #20).
// ---------------------------------------------------------------------------
struct FrgGamaCorrectionConfig {
    jihad::Scalar L_x = 0;
    jihad::Scalar L_y = 0;
    jihad::Scalar L_v = 0;
    jihad::Scalar L_gama = 0;  // ≤ 0 ⇒ inactive
    jihad::Scalar clamp_rad = 0.07;
    jihad::Scalar ramp_s = 3.0;
    FrgGamaReference reference;
    // Active only when a normaliser AND a reference are authored (else Δγ = 0).
    bool active() const noexcept {
        return L_gama > jihad::Scalar{0} && !reference.empty();
    }
};

// ---------------------------------------------------------------------------
// FrgGamaState — caller-owned latch/ramp state (v4 static vm_t + t_ramp_gama).
// Rule #20: FusedGnc owns it; reset() on mission start. Default ⇒ ramp not yet
// started, no previous speed sample.
// ---------------------------------------------------------------------------
struct FrgGamaState {
    bool ramp_started = false;              // gate: is the entry ramp running
    jihad::Scalar ramp_t_s = 0;             // v4 t_ramp_gama (ramp start time)
    std::optional<jihad::Scalar> vm_prev;   // v4 static vm_t (for vm_dot sign)
    void reset() noexcept { *this = FrgGamaState{}; }
};

// Compute the flight-path-angle correction Δγ (rad) to ADD to the midcourse
// pitch command. Returns 0 when inactive (Rule #20 neutral) or while NOT
// decelerating (v4 `vm_dot ≥ 0` branch: reset the ramp, emit 0). MUTATES
// `state` (the vm_dot sample + the ramp latch).
jihad::Scalar frg_gama_correction_stage(
    const FrgGamaCorrectionConfig& cfg, FrgGamaState& state,
    const jihad::gnc::NavState& nav) noexcept;

}  // namespace jihad::gnc_fused
