/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_boost.hpp — FRG boost guidance law.
//
// INDEPENDENT clone of v4 M_teta_command / M_psi_command (GUIDANCE.cpp:219/399):
// the boost phases TRACK the GENERATED reference tables (tetac/psic), exactly as
// v4 reads tetac.dat / psic.dat. The command error du_pitch = tetac(t) − tetam
// ramps in over t∈[1,10]s (GUIDANCE.cpp:882). Does NOT reuse the primary
// system's PitchProgramGuidance — deliberate dissimilar redundancy (plan §4).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_guidance_cmd.hpp"

#include <cstdint>
#include <vector>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FrgBoostReference — the GENERATED reference the boost phases track. Sourced
// from the reference-trajectory generator and adopted atomically by the
// mission run.  It is deliberately NOT a rocket-catalog property.
//
//   time_s[i]       — schedule breakpoint (mission clock, s)
//   pitch_cmd_deg   — tetac(t): COMMANDED pitch = Teta0 + teta_c[i] (deg, from
//                     horizontal — same convention as launch elevation and the
//                     Euler pitch extracted from nav.quat)
//   bearing_cmd_deg — psic(t): commanded bearing (deg)
//
// EMPTY ⇒ the law emits a zero command (no reference authored).
// ---------------------------------------------------------------------------
struct FrgBoostReference {
    std::vector<jihad::Scalar> time_s;
    std::vector<jihad::Scalar> pitch_cmd_deg;
    std::vector<jihad::Scalar> bearing_cmd_deg;
    // A recovered program may hold mission datums until the first table
    // epoch, then step to its first serialized row. Endpoint clamping is not
    // equivalent because it applies that row before its authored time.
    bool has_pre_table_hold = false;
    jihad::Scalar pre_table_pitch_deg = 0;
    jihad::Scalar pre_table_bearing_deg = 0;
    bool empty() const noexcept { return time_s.empty(); }
};

// ---------------------------------------------------------------------------
// FrgBoostVelocityTrim — v4 velocity-loss energy management (theta_p / psi_p,
// GUIDANCE.cpp:139-215 / 340-395). A GUIDANCE-level trim ADDED to the boost
// pitch/bearing COMMAND (NOT a control-loop term), latched at Boost2 entry
// (v4 s_s==2 = post-first-stage / sustain). It compares the achieved speed to a
// burnout-speed reference and trims the loft so the target range is still met
// despite motor/mass dispersions — the closed-loop energy management an
// open-loop pitch table CANNOT provide. v4 makes this MANDATORY in flight
// (only the m_flag<2 table-authoring pass zeroes it, which is not a flight
// mode); here it activates whenever a reference is authored.
//
//   burnout_speed_mps     — VburnOut reference (m/s). ≤ 0 ⇒ pitch trim OFF.
//   kv                    — v4 pitch velocity gain (0.7).
//   lateral_ref_speed_mps — vzm_c cross-track velocity reference (m/s).
//                           0 ⇒ yaw/bearing trim OFF.
//   k_lateral             — v4 psi_p gain (10.0 = 0.1·100).
//   reference_pitch_deg   — guidance datum Teta0 (not physical launcher
//                           attitude), selects the v4 speed bias.
//
// Neutral by default (burnout_speed_mps = 0, lateral_ref = 0) ⇒ the boost law
// is byte-identical to pure table tracking (Rule #20).
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Tri-state guard: a rule may require a flag to be set, clear, or ignore it.
// ---------------------------------------------------------------------------
enum class FrgTriState : std::uint8_t {
    Any = 0,
    RequireFalse = 1,
    RequireTrue = 2,
};

// ---------------------------------------------------------------------------
// FrgBoostTrimRule — ONE guarded step of a shaping stage.
//
// Recovered boost trims are written as chains of `if (guards) value *= k;`.
// Encoding them as DATA keeps the core generic: the guards and the literal
// multipliers belong to the vehicle catalog, never to this engine (Rule #24).
//
// Guards are STRICT and independent, mirroring the `<` / `>` comparisons of
// the source laws: `value_min` requires `value > value_min`, `value_max`
// requires `value < value_max`, and likewise for the reference-pitch bounds.
// An unset guard imposes no constraint. Within a stage the FIRST matching rule
// wins, mirroring the `else if` chains; a stage with no match leaves the value
// unchanged.
// ---------------------------------------------------------------------------
struct FrgBoostTrimRule {
    bool has_value_min = false;
    jihad::Scalar value_min_deg = 0;
    bool has_value_max = false;
    jihad::Scalar value_max_deg = 0;
    bool has_reference_pitch_min = false;
    jihad::Scalar reference_pitch_min_deg = 0;
    bool has_reference_pitch_max = false;
    jihad::Scalar reference_pitch_max_deg = 0;
    FrgTriState require_guided = FrgTriState::Any;
    FrgTriState require_trajectory_raise = FrgTriState::Any;

    // Action. `assign` replaces the value with `scale`; otherwise the value is
    // multiplied by `scale`, optionally times the stage coefficient.
    jihad::Scalar scale = 1;
    bool use_coefficient = false;
    bool assign = false;

    bool matches(jihad::Scalar value_deg, jihad::Scalar reference_pitch_deg,
                 bool guided, bool trajectory_raise) const noexcept;
};

// ---------------------------------------------------------------------------
// FrgBoostTrimShape — the vehicle's trim shaping law, entirely from catalog.
//
//   coefficient(theta0) = coefficient_scale * num(theta0) / den(theta0)
//
// with both polynomials in ASCENDING powers of the guidance pitch datum. An
// empty denominator (or a zero evaluation) disables the coefficient, which
// then reads as 1 so rules that do not use it are unaffected.
//
// EMPTY `stages` ⇒ no shaping at all (pure linear trim). That is the neutral
// default, so a vehicle that authors nothing gets no hidden behaviour.
// ---------------------------------------------------------------------------
struct FrgBoostTrimShape {
    std::vector<jihad::Scalar> coefficient_num;
    std::vector<jihad::Scalar> coefficient_den;
    jihad::Scalar coefficient_scale = 1;
    std::vector<std::vector<FrgBoostTrimRule>> stages;

    bool empty() const noexcept { return stages.empty(); }
    // Evaluate coefficient(theta0); returns 1 when no coefficient is authored.
    jihad::Scalar coefficient(jihad::Scalar reference_pitch_deg) const noexcept;
    // Apply every stage in order to `value_deg`.
    jihad::Scalar apply(jihad::Scalar value_deg,
                        jihad::Scalar reference_pitch_deg, bool guided,
                        bool trajectory_raise) const noexcept;
};

// ---------------------------------------------------------------------------
// FrgBoostSpeedBiasRule — the recovered `dv_r = Vm - VburnOut + bias` ladder.
// First match wins; no match ⇒ zero bias.
// ---------------------------------------------------------------------------
struct FrgBoostSpeedBiasRule {
    bool has_reference_pitch_min = false;
    jihad::Scalar reference_pitch_min_deg = 0;
    bool has_reference_pitch_max = false;
    jihad::Scalar reference_pitch_max_deg = 0;
    FrgTriState require_guided = FrgTriState::Any;
    jihad::Scalar bias_mps = 0;
};

struct FrgBoostVelocityTrim {
    jihad::Scalar burnout_speed_mps = 0;
    jihad::Scalar kv = 0.7;
    jihad::Scalar lateral_ref_speed_mps = 0;
    jihad::Scalar k_lateral = 10.0;
    jihad::Scalar reference_pitch_deg = 0;
    jihad::Scalar pitch_ramp_s = 0;
    bool guided_mode = false;
    bool trajectory_raise_enabled = false;

    // --- catalog-owned vehicle numbers (Rule #24: none of these are literals
    // --- in this engine).  A zero/empty value means "not authored" and the
    // --- corresponding behaviour is simply inactive, never a hidden default.
    std::vector<FrgBoostSpeedBiasRule> speed_bias;
    FrgBoostTrimShape shape;
    // Applied AFTER the ramp, mirroring source laws that re-scale the ramped
    // trim (one first-match-wins stage).
    std::vector<FrgBoostTrimRule> post_ramp_rules;
    bool has_theta_limit = false;
    jihad::Scalar theta_trim_max_deg = 0;
    jihad::Scalar theta_trim_min_deg = 0;
    bool has_psi_limit = false;
    jihad::Scalar psi_trim_limit_deg = 0;
    jihad::Scalar psi_ramp_s = 0;
    jihad::Scalar lateral_deadband = 0;
    // Command fade-in window for the pitch error (source `du_pitch` ramp).
    // fade_in_end <= fade_in_start ⇒ no fade-in.
    jihad::Scalar command_fade_in_start_s = 0;
    jihad::Scalar command_fade_in_end_s = 0;

    bool pitch_active() const noexcept {
        return burnout_speed_mps > jihad::Scalar{0};
    }
    bool yaw_active() const noexcept {
        return lateral_ref_speed_mps != jihad::Scalar{0};
    }
};

// ---------------------------------------------------------------------------
// FrgBoostState — caller-owned latch/ramp state for the velocity trim (v4
// flg_vc / t_vc / psip_flg / t_psi0). Rule #20: FusedGnc owns it; reset() on
// mission start. Default state ⇒ trim not yet latched.
// ---------------------------------------------------------------------------
struct FrgBoostState {
    bool pitch_latched = false;         // v4 flg_vc
    jihad::Scalar theta_trim_deg = 0;   // latched pitch trim (v4 theta_p)
    jihad::Scalar pitch_latch_t_s = 0;  // v4 t_vc (ramp start)
    bool yaw_ramp_started = false;       // v4 psip_flg
    jihad::Scalar yaw_ramp_t_s = 0;      // v4 t_psi0 (ramp start)
    void reset() noexcept { *this = FrgBoostState{}; }
};

// Track the generated pitch/bearing tables → command errors, plus the v4
// velocity-loss trim (theta_p/psi_p) when `trim` is active. `in_boost2` gates
// the latch to the sustain phase (v4 s_s==2). MUTATES `state` (the latch).
// EMPTY reference ⇒ zero command; inactive trim ⇒ pure table tracking.
FrgGuidanceCmd frg_boost_stage(const FrgBoostReference& ref,
                               const FrgBoostVelocityTrim& trim,
                               bool in_boost2, FrgBoostState& state,
                               const jihad::gnc::NavState& nav,
                               FrgReferenceTrackingDiagnostics* diagnostics =
                                   nullptr) noexcept;

}  // namespace jihad::gnc_fused
