/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_phase_map.hpp — Fused Reserve GNC (FRG) 6-phase map.
//
// The six logical flight phases cloned from v4 M_stage()
// (sim/simulator_rajeh_v4/GUIDANCE.cpp:97). The BOUNDARIES are detected by the
// primary FlightPhaseManager (flexible 16-state machine), NOT by v4's hardcoded
// t<45 / q>1 thresholds — `to_six_phase()` maps the 16-state FlightPhase enum
// int down to these six buckets. Extracted into its own header so the gain
// schedule + guidance + control units can key off SixPhase without a circular
// include through fused_gnc.hpp.
//
// See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §2.

#pragma once

#include "jihad/gnc/types.hpp"

#include <cstdint>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// SixPhase — v4 M_stage() buckets (values match v4 s_s so the schedule pages
// and the ported per-phase gains line up 1:1 with PILOT.CPP blocks).
// ---------------------------------------------------------------------------
enum class SixPhase : std::uint8_t {
    Boost1 = 1,       // powered ascent, stage 1   (v4 s_s = 1)
    Boost2 = 2,       // powered ascent, stage 2   (v4 s_s = 2)
    MidcourseAsc = 3, // ascending coast           (v4 s_s = 3)
    Ballistic = 4,    // exo / apogee / ballistic  (v4 s_s = 4)
    DescentLowQ = 5,  // descending, low q         (v4 s_s = 5)
    Terminal = 6,     // terminal dive / homing    (v4 s_s = 6)
};

// Map the primary 16-state FlightPhase enum int → the six v4 buckets. Pure
// logic. The ascending/descending split (Ballistic vs DescentLowQ) keys off
// the NED vertical velocity (vel_ned(2) > 0 ⇒ down ⇒ descending), mirroring
// v4's `Vym < 0` test.
SixPhase to_six_phase(int flight_phase,
                      const jihad::gnc::NavState& nav) noexcept;

// ---------------------------------------------------------------------------
// FrgStageMachineConfig — v4 M_stage() thresholds, catalog-authored per vehicle.
//
// When active(), the reserve core computes SixPhase from (mission time, plant
// q̄, vertical velocity) using these thresholds — a FAITHFUL clone of v4's
// M_stage() (GUIDANCE.cpp:97) — INSTEAD of mapping the primary FlightPhase
// estimator. This makes the reserve core's phase partition bit-match v4,
// independent of the primary system's 16-state estimator (dissimilar
// redundancy). It is what lets the v4 sustain window `s_s==2` (which gates the
// velocity-loss trim θ_p/ψ_p and its per-phase gains/saturation) be reached on
// ANY airframe — including a single powered stage + passive warhead like raj,
// which never trips the physical stage_index-based Boost2 mapping.
//
// v4 M_stage() (GUIDANCE.cpp:97):
//   s_s==1  while  t < t_burn1                         (primary boost)
//   s_s==2  while  t < 45                              (sustain / energy mgmt)
//   s_s==3  if     q>0.001 && Vym>0                    (ascending coast)
//   s_s==6  if     Vym<0 && q>1                        (descending re-entry, LATCHED)
//   s_s==5  if     Vym<0 && q>0.001                    (descending, low q)
//   s_s==4  else                                       (ballistic, near apogee)
//
// q̄ THRESHOLDS (Rule #108/#109): v4's `q` is a NON-ISA scaled pressure
// (q_v4 ≈ q̄_Pa·1e-4, PILOT.CPP:159). The reserve core reads the plant's REAL
// q̄, so v4's `q>1` converts to 1e4 Pa and `q>0.001` to 10 Pa — a DECLARED
// conversion (the same ×1e4 the saturation slopes use), not v4's non-ISA q.
//
// INACTIVE by default (t_boost1_end_s ≤ 0 OR t_sustain_end_s ≤ t_boost1_end_s)
// ⇒ the reserve core falls back to to_six_phase(flight_phase) exactly as before
// (bit-identical, Rule #20).
// ---------------------------------------------------------------------------
struct FrgStageMachineConfig {
    jihad::Scalar t_boost1_end_s = 0;          // v4 t_burn1 (primary boost end)
    jihad::Scalar t_sustain_end_s = 0;         // v4 45 (Boost2 / s_s==2 window end)
    jihad::Scalar terminal_qbar_pa = 1.0e4;    // v4 q>1  (descending ⇒ Terminal)
    jihad::Scalar atmos_floor_qbar_pa = 10.0;  // v4 q>0.001 ("in atmosphere")
    jihad::Scalar guid_start_s = 0;            // v4 guid_flg gate; before ⇒ Boost1
    // v4 GUIDANCE.cpp:899-911 ramps the s_s==3 gravity-turn command from zero
    // to full authority over two seconds after leaving Boost2.  Default 0 keeps
    // non-source-compatible vehicles unchanged.
    jihad::Scalar midcourse_entry_command_ramp_s = 0;
    // Old Raj evaluates M_stage from q[n-1] and switches the actuator FIFO
    // phase one controller tick after M_stage. Modern/default profiles remain
    // current-tick on both boundaries.
    jihad::gnc::DynamicPressureSampleBoundary pressure_sample_boundary =
        jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick;
    bool actuator_phase_uses_previous_tick = false;

    // Active iff the two time boundaries are authored and ordered (the sustain
    // window must open AFTER the primary boost ends).
    bool active() const noexcept {
        return t_boost1_end_s > jihad::Scalar{0} &&
               t_sustain_end_s > t_boost1_end_s;
    }
};

// ---------------------------------------------------------------------------
// FrgStageMachineState — caller-owned latch for the M_stage clone (v4 flg_stage:
// once Terminal is entered on a descending re-entry it STAYS Terminal so the
// phase never bounces back to a coast bucket). Rule #20: FusedGnc owns it and
// reset()s it on mission start.
// ---------------------------------------------------------------------------
struct FrgStageMachineState {
    bool terminal_latched = false;  // v4 flg_stage (sticky terminal)
    void reset() noexcept { terminal_latched = false; }
};

// v4 M_stage() clone: compute the SixPhase from mission time (nav.t) + the
// plant's real q̄ + vertical velocity, using the authored thresholds. MUTATES
// `state` (the sticky terminal latch). The ascending/descending split uses
// vert_up = −vel_ned(2) (NED down-positive), mirroring v4's `Vym` sign.
SixPhase frg_m_stage(const jihad::gnc::NavState& nav,
                     jihad::Scalar q_dynamic_pa,
                     const FrgStageMachineConfig& cfg,
                     FrgStageMachineState& state) noexcept;

}  // namespace jihad::gnc_fused
