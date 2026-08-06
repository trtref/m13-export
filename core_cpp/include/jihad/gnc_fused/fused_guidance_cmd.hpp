/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_cmd.hpp — the shared FRG guidance command.
//
// The single output type every FRG guidance law produces: the pitch/yaw/roll
// command ERRORS the three-loop tracks (v4: du_pitch / du_yaw fed to PILOT).
// Lives in its own header so each independent law file (boost / pn-biased /
// gravity-turn) depends only on this, not on the dispatcher (no include cycle).

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::gnc_fused {

// Zero = no command (skeleton / ballistic). For boost the channels are ANGLE
// errors (tetac − tetam); for the terminal law they are the ACCELERATION
// command (ac_pitch) — the per-phase three-loop gains interpret each correctly,
// exactly as v4's PILOT does across its s_s stages.
struct FrgGuidanceCmd {
    jihad::Scalar du_pitch = 0;  // pitch command error / accel command
    jihad::Scalar du_yaw = 0;    // yaw command error / accel command
    jihad::Scalar du_roll = 0;   // roll command (usually 0 for tactical bodies)
};

// Exact values consumed by the fused guidance law on the latest tick.  This is
// runtime evidence, not a reconstruction from the authored tables: the
// interpolation bracket, interpolated command, trims, measurements, errors,
// and cross-track acceleration all come from the same calls that produced the
// command above.
struct FrgReferenceTrackingDiagnostics {
    bool has_attitude_reference = false;
    int attitude_lower_index = -1;
    int attitude_upper_index = -1;
    jihad::Scalar attitude_alpha = 0;
    jihad::Scalar pitch_table_rad = 0;
    jihad::Scalar bearing_table_rad = 0;
    jihad::Scalar pitch_trim_rad = 0;
    jihad::Scalar bearing_trim_rad = 0;
    jihad::Scalar pitch_effective_cmd_rad = 0;
    jihad::Scalar bearing_effective_cmd_rad = 0;
    jihad::Scalar pitch_measured_rad = 0;
    jihad::Scalar bearing_measured_rad = 0;
    jihad::Scalar pitch_error_raw_rad = 0;
    jihad::Scalar pitch_error_applied_rad = 0;
    jihad::Scalar bearing_error_rad = 0;

    bool has_lateral_reference = false;
    int lateral_lower_index = -1;
    int lateral_upper_index = -1;
    jihad::Scalar lateral_alpha = 0;
    jihad::Scalar lateral_pos_cmd_m = 0;
    jihad::Scalar lateral_vel_cmd_mps = 0;
    jihad::Scalar lateral_pos_measured_m = 0;
    jihad::Scalar lateral_vel_measured_mps = 0;
    jihad::Scalar lateral_pos_error_m = 0;
    jihad::Scalar lateral_vel_error_mps = 0;
    jihad::Scalar lateral_vel_error_weighted_m = 0;
    jihad::Scalar lateral_gain = 0;
    jihad::Scalar lateral_limit_g = 0;
    jihad::Scalar lateral_accel_cmd_g = 0;
    jihad::Scalar accel_feedback_pitch_g = 0;
    jihad::Scalar accel_feedback_yaw_g = 0;
    int terminal_yaw_law = 0;
    jihad::Scalar terminal_bias_limit_g = 0;
    jihad::Scalar terminal_pitch_limit_g = 0;
    jihad::Scalar terminal_yaw_limit_g = 0;
    bool terminal_pitch_gate_blocked = false;
    bool terminal_yaw_gate_blocked = false;
    jihad::Scalar terminal_signed_downrange_m = 0;
    jihad::Scalar terminal_forward_velocity_mps = 0;
};

}  // namespace jihad::gnc_fused
