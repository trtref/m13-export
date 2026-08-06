/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_lateral_deviation.hpp — FRG boost-phase
// cross-track lateral guidance law (v4 M_acc_yaw_command_0 clone,
// GUIDANCE.cpp:592 + the default-path closure GUIDANCE.cpp:886-889).
//
// INDEPENDENT clone of v4's DEFAULT (psic_flg == 0) boost-yaw law. v4 does NOT
// close the powered-flight yaw loop on the bearing ANGLE error (psic − psim,
// which is only the psic_flg == 1 branch); the DEFAULT tracks a commanded
// CROSS-TRACK position/velocity profile (z_c/vz_c, loaded from zm.dat) and
// closes on the resulting acceleration command:
//
//   q_v4       = q̄_Pa · q_scale                        (v4 q = q̄·1e-4)
//   k_guid_yaw = q_v4 < q_break_lo ? gain_lo
//              : q_v4 < q_break_hi ? gain_lo + gain_slope·(q_v4 − q_break_lo)
//              :                     gain_hi           (GUIDANCE.cpp:596-598)
//   zm_c,vzm_c = interp(t_z, z_c/vz_c, t)              (0 below the first knot)
//   z_err      = zm_c − Zm                             (cross-track pos error)
//   vz_err     = k_vz · (vzm_c − Vzm)                  (cross-track vel error)
//   ayc        = k_guid_yaw · (z_err + vz_err)         (GUIDANCE.cpp:632)
//   ac_limit   = min(q_v4 / limit_div, limit_cap)      (GUIDANCE.cpp:636-639)
//   ayc        = clamp(ayc, ±ac_limit)
//
// The caller CLOSES the loop exactly as v4 does (default path):
//   du_yaw = −ayc + Azb_filter                         (GUIDANCE.cpp:889)
// where Azb_filter is the measured filtered lateral load factor — reused from
// the shared frg_accel_feedback_stage (Rule #23), the SAME inner accel loop the
// terminal phase closes. This law REPLACES the boost bearing-angle yaw command
// when a cross-track profile is authored; when no profile is authored it is
// INACTIVE and the boost law keeps its bearing-angle closure (bit-identical,
// Rule #20 — new capability, neutral by default, activated only by the
// mission-adopted reference package).
//
// Zm/Vzm (v4 rmf[2]/vmf[2], SUBSYS.CPP:546/549) are the CROSS-TRACK components
// of the NED position/velocity — the signed projection onto the axis
// perpendicular to the firing azimuth ψ0 (right-perpendicular convention,
// mirroring the boost module's vlat = ve·cos ψ − vn·sin ψ). `cross_track_sign`
// aligns that NED-derived measurement to the sign convention of the authored
// z_c/vz_c profile (v4's fixed-frame z-axis); it is the ONE calibration knob
// (±1, verify-by-run — a wrong sign is positive feedback ⇒ lateral departure).
//
// Does NOT reuse the primary system's guidance — deliberate dissimilar
// redundancy (MOCK_DEBT::frg-deliberate-dissimilar-redundancy, Rule #23
// override). See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §5.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_guidance_cmd.hpp"

#include <vector>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FrgLateralDeviationConfig — the v4 M_acc_yaw_command_0 parameters + the
// commanded cross-track profile (v4 zm.dat → t_z / z_c / vz_c).
//
// EMPTY profile (time_s empty) ⇒ INACTIVE ⇒ the boost law keeps its bearing-
// angle yaw closure (bit-identical, Rule #20). The q-schedule + limit defaults
// are the EXACT v4 constants (GUIDANCE.cpp); control policy may override each so
// the operator sees + tunes them (Rule #113).
// ---------------------------------------------------------------------------
struct FrgLateralDeviationConfig {
    // Commanded cross-track profile on the mission clock (v4 zm.dat columns).
    std::vector<jihad::Scalar> time_s;       // t_z  (s)
    std::vector<jihad::Scalar> pos_cmd_m;    // z_c  (commanded cross-track pos, m)
    std::vector<jihad::Scalar> vel_cmd_mps;  // vz_c (commanded cross-track vel, m/s)

    // Cross-track VELOCITY-error weight (v4 k_vz = 20; hgv ⇒ 10.55).
    jihad::Scalar k_vz = 20.0;

    // q-scheduled position/velocity gain k_guidance_yaw (v4 GUIDANCE.cpp:596).
    // q_v4 = q̄_Pa · q_scale (v4 q ≈ q̄·1e-4). Piecewise-linear in q_v4:
    //   q_v4 < q_break_lo             ⇒ gain_lo
    //   q_break_lo ≤ q_v4 < q_break_hi ⇒ gain_lo + gain_slope·(q_v4 − q_break_lo)
    //   q_v4 ≥ q_break_hi             ⇒ gain_hi
    jihad::Scalar q_scale = 1.0e-4;
    jihad::Scalar gain_lo = 0.0008;
    jihad::Scalar gain_slope = 1.9208e-5;
    jihad::Scalar gain_hi = 0.0017604;
    jihad::Scalar q_break_lo = 5.0;
    jihad::Scalar q_break_hi = 55.0;

    // Acceleration-command limit (v4 ac_yaw_limit = q_v4/0.68, capped 2.3, g).
    jihad::Scalar limit_div = 0.68;
    jihad::Scalar limit_cap = 2.3;

    // Cross-track frame + sign calibration.
    jihad::Scalar firing_azimuth_rad = 0.0;  // ψ0 (compass, CW from north)
    jihad::Scalar cross_track_sign = 1.0;    // ±1: align NED cross-track to z_c/vz_c

    bool active() const noexcept { return !time_s.empty(); }
};

// Compute the v4 M_acc_yaw_command_0 acceleration command `ayc` (g). The caller
// closes the boost yaw loop as v4 does: du_yaw = −ayc + Azb_filter (the
// Azb_filter term comes from the shared frg_accel_feedback_stage). Memoryless
// (the only state — the load-factor filter — lives in the accel-feedback
// stage). INACTIVE config (empty profile) ⇒ 0. Non-finite q̄ ⇒ q_v4 = 0 (thin
// air, minimal command, Rule #12). Non-finite result ⇒ 0 (Rule #12).
jihad::Scalar frg_lateral_deviation_accel_cmd(
    const FrgLateralDeviationConfig& cfg, const jihad::gnc::NavState& nav,
    jihad::Scalar qbar_pa,
    FrgReferenceTrackingDiagnostics* diagnostics = nullptr) noexcept;

}  // namespace jihad::gnc_fused
