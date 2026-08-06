/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_glide_cruise.hpp — FRG terminal glide-cruise.
//
// INDEPENDENT clone of v4 control_altitude (GUIDANCE.cpp:646) + its homing_phase
// hand-off (GUIDANCE.cpp:940-970). Makes the TERMINAL phase GLIDING: instead of
// diving straight into biased-PN, the vehicle first holds a commanded cruise
// altitude (altitude-hold guidance) until a range gate hands off to biased-PN
// (v4 homing_phase). This is GUIDANCE (produces an acceleration command in g,
// like PN) — it does NOT reuse the primary CruiseGuidance (deliberate dissimilar
// redundancy, plan §4).
//
// v4's control_altitude is a cascade-P altitude-hold:
//   eh   = gainalt·(hc − h)             (altitude error → desired climb rate)
//   ancomx = (gainaltrate·(eh − ḣ) + grav)/g   (rate error → load factor)
// This port uses the FRG-CONSISTENT gravity convention (Rule #108): the load
// factor carries a cos(γ) feed-forward (= +1 g at level, matching ac_pitch =
// (ay_com + g·cosγ)/g and the Azb/Ayb load factor n = −accel_body_z/g). v4's
// exact per-term /AGRAV normalisation + q-scheduled 1.126/1.180 scale + the
// polynomial homing_rng/homing_phase cond1/2/3 gate are NOT replicated — the
// range-only gate + cos(γ) feed-forward are DECLARED simplifications that must
// be MEASURED, not assumed equal to v4 (Rule #34/#36 ·
// MOCK_DEBT::frg-glide-cruise-simplified-vs-v4-control-altitude).
//
// INACTIVE by default (cruise_altitude_m ≤ 0 or homing_range_m ≤ 0) ⇒ the
// Terminal phase is biased-PN immediately, bit-identical to no glide (Rule #20).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_gain_schedule.hpp"
#include "jihad/gnc_fused/fused_guidance_cmd.hpp"

#include <cstdint>
#include <optional>
#include <vector>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FrgGlideGravityReference — which attitude the altitude-hold feed-forward
// projects gravity through. v4 control_altitude uses `grav = cos(tetam)`, the
// BODY pitch attitude (GUIDANCE.cpp:668); the generic default keeps the
// velocity-frame cos(gamma) behaviour. Mirrors the terminal law's existing
// FrgTerminalGravityCompensation selector (Rule #23).
// ---------------------------------------------------------------------------
enum class FrgGlideGravityReference : std::uint8_t {
    FlightPathCosine = 0,        // cos(gamma) — generic default
    BodyAttitudeProjection = 1,  // cos(theta_body) — v4 control_altitude
};

// ---------------------------------------------------------------------------
// FrgGlideCruiseLimitBand / ...Envelope — the q-scheduled INNER acceleration
// clamp v4 applies before its fixed cap (`acc_limit = 1.309*apc_limit`, then
// the rising-q multipliers, GUIDANCE.cpp:682-694). Same band shape as the
// terminal command envelope (Rule #23). Empty ⇒ no inner clamp (Rule #20).
// ---------------------------------------------------------------------------
struct FrgGlideCruiseLimitBand {
    jihad::Scalar q_min_pa = 0;
    jihad::Scalar q_max_pa = 0;  // <= 0 means unbounded
    FrgQRational limit_g;
    bool covers(jihad::Scalar qbar_pa) const noexcept {
        return qbar_pa >= q_min_pa &&
               (!(q_max_pa > jihad::Scalar{0}) || qbar_pa < q_max_pa);
    }
};

struct FrgGlideCruiseLimitEnvelope {
    jihad::Scalar q_floor_pa = 1.0;
    std::vector<FrgGlideCruiseLimitBand> rising_q;
    std::vector<FrgGlideCruiseLimitBand> falling_q;
    bool empty() const noexcept {
        return rising_q.empty() && falling_q.empty();
    }
};

// ---------------------------------------------------------------------------
// FrgGlideCruiseConfig — the v4 control_altitude + homing gate parameters.
//
//   cruise_altitude_m — hc: the altitude the glide holds (v4 altcom). ≤ 0 ⇒
//                       INACTIVE (no glide; Terminal = biased-PN immediately).
//   k_alt             — altitude-error → climb-rate gain (v4 gainalt = 0.05).
//   k_alt_rate        — climb-rate-error → load-factor gain (v4 gainaltrate =
//                       0.075).
//   accel_limit_g     — hard load-factor cap in g (v4 limit(±17.5)).
//   homing_range_m    — slant range to target at which the glide HANDS OFF to
//                       biased-PN (v4 homing_phase gate, simplified to range
//                       only). ≤ 0 ⇒ INACTIVE (a glide with no hand-off would
//                       never home, so active() requires it > 0).
//   blend_s           — cruise→PN command blend duration (v4 t_sm = 3 s).
//
// active() requires BOTH a cruise altitude AND a hand-off range so an
// incomplete config is treated as INACTIVE (safe: never glides past the target).
// ---------------------------------------------------------------------------
struct FrgGlideCruiseConfig {
    jihad::Scalar cruise_altitude_m = 0;  // hc; ≤ 0 ⇒ INACTIVE
    jihad::Scalar k_alt = 0.05;           // v4 gainalt
    jihad::Scalar k_alt_rate = 0.075;     // v4 gainaltrate
    jihad::Scalar accel_limit_g = 17.5;   // v4 limit(±17.5)
    jihad::Scalar homing_range_m = 0;     // hand off to PN below this; ≤ 0 ⇒ off
    jihad::Scalar blend_s = 3.0;          // v4 t_sm cruise→PN blend

    // Optional recovered HGV homing gates. Defaults retain the historical
    // range-only behaviour. M397 authors all three one-way OR conditions from
    // GUIDANCE.cpp:974-978.
    jihad::Scalar homing_range_scale = 1.0;
    jihad::Scalar homing_range_max_tgo_s = 0;
    jihad::Scalar traveled_range_gate_m = 0;
    jihad::Scalar traveled_range_max_tgo_s = 0;
    jihad::Scalar speed_gate_mps = 0;

    // ── Recovered-source SHAPE (all default to the prior generic behaviour) ──
    // v4 scales the WHOLE bracket: ancomx = S*(k_ar*(eh-h_dot) + grav)/g.
    // outer_scale = 1 reproduces the previous `cos(gamma) + k_ar*(...)/g`.
    jihad::Scalar outer_scale = 1.0;
    // v4 swaps S when (q < 10 && flg_q) (GUIDANCE.cpp:679-680). Either bound
    // ≤ 0 ⇒ no low-q band (Rule #20).
    jihad::Scalar low_q_outer_scale = 0;
    jihad::Scalar low_q_qbar_pa = 0;
    FrgGlideGravityReference gravity_reference =
        FrgGlideGravityReference::FlightPathCosine;
    // v4 divides the gravity feed-forward by AGRAV along with the rate term.
    bool gravity_normalized_by_g = false;
    // v4 multiplies AFTER the fixed cap: limit(ancomx, 17.5)*1.51.
    jihad::Scalar post_clamp_scale = 1.0;
    // v4's q-scheduled clamp applied BEFORE the fixed cap.
    FrgGlideCruiseLimitEnvelope inner_limit;

    bool active() const noexcept {
        return cruise_altitude_m > jihad::Scalar{0} &&
               homing_range_m > jihad::Scalar{0};
    }
};

// ---------------------------------------------------------------------------
// FrgGlideCruiseState — the caller-owned homing latch (v4 homing_phase / tt /
// apc1). Deterministic (Rule #20): the FusedGnc owns it and clears it on
// reset(), never a hidden static like v4's file-scope globals.
// ---------------------------------------------------------------------------
struct FrgGlideCruiseState {
    bool homing = false;                          // v4 homing_phase
    std::optional<jihad::Scalar> homing_entry_t;  // v4 tt (blend start)
    jihad::Scalar last_cruise_pitch = 0;          // v4 apc1 (blend source)
    bool entry_position_initialized = false;
    jihad::Scalar entry_north_m = 0;
    jihad::Scalar entry_east_m = 0;
    void reset() noexcept {
        homing = false;
        homing_entry_t.reset();
        last_cruise_pitch = 0;
        entry_position_initialized = false;
        entry_north_m = 0;
        entry_east_m = 0;
    }
};

// Altitude-hold load-factor command (du_pitch in g; du_yaw = 0 — the glide holds
// the vertical plane, the horizontal plane stays with PN's heading logic once
// homing). INACTIVE config ⇒ {0, 0}.
// `qbar_pa` + `falling_q` drive the optional low-q outer-scale band and the
// q-scheduled inner clamp; the defaults leave both inactive so existing callers
// keep the previous command bit-for-bit (Rule #20).
FrgGuidanceCmd frg_glide_cruise_stage(
    const FrgGlideCruiseConfig& cfg, const jihad::gnc::NavState& nav,
    jihad::Scalar qbar_pa = 0, bool falling_q = false) noexcept;

// Homing gate (v4 homing_phase trigger, range-simplified): true once the slant
// range to the target has fallen below homing_range_m. Once true it LATCHES
// (v4 homing_phase is one-way). INACTIVE config or no target ⇒ true (hand off to
// PN immediately — never glide without a valid engagement). Sets st.homing +
// st.homing_entry_t on the transition.
bool frg_glide_should_home(
    const FrgGlideCruiseConfig& cfg, FrgGlideCruiseState& st,
    const jihad::gnc::NavState& nav,
    const std::optional<jihad::gnc::TargetState>& target) noexcept;

}  // namespace jihad::gnc_fused
