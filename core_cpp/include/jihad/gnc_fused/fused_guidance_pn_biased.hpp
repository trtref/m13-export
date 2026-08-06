/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_pn_biased.hpp — FRG terminal guidance law.
//
// Generic terminal biased-path guidance. The vertical channel carries the v4
// LOS_estimate2 impact-angle bias and gravity compensation; the horizontal
// channel is independently selectable because Raj uses
// M_acc_yaw_command2's signed LOS-rate law instead of the generic PN channel.
// It does not reuse the primary system's guidance types: deliberate dissimilar
// redundancy (plan §4).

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
// FrgTerminalConfig — the biased-PN parameters (catalog-authored,
// frg_guidance.terminal, so the operator sees + tunes them, Rule #113).
//
//   N               — proportional-navigation constant Npn (v4: 4.5).
//   impact_angle_deg — desired terminal flight-path angle (v4 impact_angle1,
//                     e.g. −70° for a top-down strike). Bias reference
//                     Bref = (1−N)·impact_angle − γ + N·λ (Zarchan biased PN).
//   tau_pn_s        — bias time constant (v4 tau_pn1, 10 s).
//   accel_limit_g   — hard pitch-command cap in g (v4 limit(±35)).
//
// EMPTY (N ≤ 0) ⇒ the law emits a zero command (no law authored).
// ---------------------------------------------------------------------------
enum class FrgTerminalYawLaw : std::uint8_t {
    ProportionalNavigation = 0,
    LosRate = 1,
};

// The archived family contains two distinct vertical terminal laws.  Keep the
// selection typed: M397's HGV lane calls M_acc_pitch_command, while Raj's
// ballistic lane calls LOS_estimate2 (biased PN).  Treating both as "PN" hid a
// material equation-level divergence behind similarly named catalog fields.
enum class FrgTerminalPitchLaw : std::uint8_t {
    BiasedProportionalNavigation = 0,
    LosRateAcceleration = 1,
};

// The generic modern law historically collapsed N/E into an unsigned
// horizontal magnitude.  Raj LOS_estimate2 instead uses the signed
// longitudinal coordinate and speed of the fixed firing frame
// (GUIDANCE.cpp:460-476).  Keep the choice typed so other rockets retain the
// generic geometry unless their catalog explicitly selects the firing frame.
enum class FrgTerminalPitchAxis : std::uint8_t {
    UnsignedHorizontalMagnitude = 0,
    LaunchToTargetAxis = 1,
};

enum class FrgTerminalPitchGate : std::uint8_t {
    None = 0,
    TargetAheadAndNotAbove = 1,
    PositiveTargetAxisVelocity = 2,
};

enum class FrgTerminalYawGate : std::uint8_t {
    None = 0,
    PositiveTargetAxisVelocity = 1,
};

// The generic law compensated gravity from the velocity flight-path angle.
// Raj LOS_estimate2 instead projects the gravity vector through body attitude
// (GUIDANCE.cpp:505-515).  They agree only at zero angle of attack/sideslip,
// so the source choice must remain explicit.
enum class FrgTerminalGravityCompensation : std::uint8_t {
    FlightPathCosine = 0,
    BodyAttitudeProjection = 1,
};

// One pressure band of the terminal command envelope. Each curve returns a
// positive limit in g as a function of the plant's real qbar in Pa. Empty
// envelopes preserve the historical fixed-cap law exactly.
struct FrgTerminalCommandEnvelopeBand {
    jihad::Scalar q_min_pa = 0;
    jihad::Scalar q_max_pa = 0;  // <= 0 means unbounded
    FrgQRational bias_limit_g;
    FrgQRational pitch_limit_g;
    FrgQRational yaw_limit_g;

    bool contains(jihad::Scalar qbar_pa) const noexcept {
        return qbar_pa >= q_min_pa &&
               (!(q_max_pa > jihad::Scalar{0}) || qbar_pa < q_max_pa);
    }
};

struct FrgTerminalCommandEnvelope {
    std::vector<FrgTerminalCommandEnvelopeBand> rising_q;
    std::vector<FrgTerminalCommandEnvelopeBand> falling_q;
    jihad::Scalar q_floor_pa = 1;

    const FrgTerminalCommandEnvelopeBand* select(
        jihad::Scalar qbar_pa, bool terminal_falling_q) const noexcept {
        const auto& bands = terminal_falling_q ? falling_q : rising_q;
        for (const auto& band : bands) {
            if (band.contains(qbar_pa)) return &band;
        }
        return nullptr;
    }
};

struct FrgTerminalConfig {
    FrgTerminalPitchLaw pitch_law =
        FrgTerminalPitchLaw::BiasedProportionalNavigation;
    jihad::Scalar N = 0;                 // Npn; ≤ 0 ⇒ terminal disabled
    jihad::Scalar impact_angle_deg = 0;  // desired terminal FPA (deg)
    jihad::Scalar tau_pn_s = 10;         // bias time constant (s)
    jihad::Scalar accel_limit_g = 35;    // hard pitch command cap (g)
    jihad::Scalar yaw_accel_limit_g = 35;  // hard yaw command cap (g)
    FrgTerminalYawLaw yaw_law =
        FrgTerminalYawLaw::ProportionalNavigation;
    // LosRate: du_yaw = yaw_command_sign * gain * lambda_dot * V.
    // ProportionalNavigation ignores yaw_los_rate_gain and uses N/g.
    jihad::Scalar yaw_los_rate_gain = 0;
    jihad::Scalar yaw_command_sign = 1;
    jihad::Scalar vertical_range_floor_m = 1;
    jihad::Scalar horizontal_range_floor_m = 1;
    // M_acc_pitch_command: scale*(los_rate_gain*LOSdot*V + cos(theta)).
    // These fields are inert for BiasedProportionalNavigation.
    jihad::Scalar pitch_los_rate_scale = 0;
    jihad::Scalar pitch_los_rate_gain = 0;
    jihad::Scalar pitch_range_squared_floor_m2 = 1;
    FrgTerminalPitchAxis pitch_axis =
        FrgTerminalPitchAxis::UnsignedHorizontalMagnitude;
    FrgTerminalPitchGate pitch_gate = FrgTerminalPitchGate::None;
    FrgTerminalYawGate yaw_gate = FrgTerminalYawGate::None;
    FrgTerminalGravityCompensation gravity_compensation =
        FrgTerminalGravityCompensation::FlightPathCosine;
    FrgTerminalCommandEnvelope command_envelope;
    // v4 k_5 ramp: when entering the terminal phase, the guidance command
    // ramps from 0 to 1 over this duration (seconds) to prevent departure.
    // v4 GUIDANCE.cpp:930: if (t < t_dive + 3.) k_5 = (t - t_dive) / 3.
    // 0 ⇒ no ramp (immediate full authority). Default 3.0 s matches v4.
    jihad::Scalar engagement_ramp_s = 0;
    bool empty() const noexcept {
        if (pitch_law == FrgTerminalPitchLaw::LosRateAcceleration) {
            return !(pitch_los_rate_scale > jihad::Scalar{0}) ||
                   !(pitch_los_rate_gain > jihad::Scalar{0});
        }
        return !(N > jihad::Scalar{0});
    }
};

// ---------------------------------------------------------------------------
// FrgPnBiasedState — the caller-owned bias integrator (v4 kkk1 / Bref1 / b_int1
// / t_old1 / b1). Deterministic (Rule #20): the FusedGnc owns it and resets it
// on reset(), never a hidden static like v4's file-scope globals.
// ---------------------------------------------------------------------------
struct FrgPnBiasedState {
    bool initialized = false;
    jihad::Scalar bref = 0;   // Bref1: captured bias reference
    jihad::Scalar b_int = 0;  // b_int1: running bias integral
    jihad::Scalar b1 = 0;     // current per-tick bias term
    std::optional<jihad::Scalar> last_t;  // t_old1
    // Fixed firing-frame horizontal axis.  The target position is expressed in
    // launch NED, so capturing its launch-referenced bearing once reproduces
    // the old rmf X axis without coupling guidance to simulator truth.
    bool launch_target_axis_initialized = false;
    jihad::Scalar launch_target_axis_north = 1;
    jihad::Scalar launch_target_axis_east = 0;
    // k_5 engagement ramp: the time at which the terminal phase was entered.
    // Used to apply the linear 0→1 ramp over engagement_ramp_s seconds.
    std::optional<jihad::Scalar> entry_t;  // t_dive (v4)
    void reset() noexcept {
        initialized = false;
        bref = 0;
        b_int = 0;
        b1 = 0;
        last_t.reset();
        launch_target_axis_initialized = false;
        launch_target_axis_north = 1;
        launch_target_axis_east = 0;
        entry_t.reset();
    }
};

// Biased-PN pitch command toward the target with an impact-angle constraint.
// MUTATES `st` (the bias integrator). EMPTY config or no target ⇒ zero command.
FrgGuidanceCmd frg_pn_biased_stage(
    const FrgTerminalConfig& cfg, FrgPnBiasedState& st,
    const jihad::gnc::NavState& nav,
    const std::optional<jihad::gnc::TargetState>& target,
    jihad::Scalar qbar_pa = jihad::Scalar{0},
    bool terminal_falling_q = false,
    FrgReferenceTrackingDiagnostics* diagnostics = nullptr) noexcept;

}  // namespace jihad::gnc_fused
