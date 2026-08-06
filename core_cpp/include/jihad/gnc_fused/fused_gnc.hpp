/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_gnc.hpp — Fused Reserve GNC (FRG).
//
// See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md.
//
// An INDEPENDENT, OPT-IN, merged guidance+control core that clones the legacy
// v4 (sim/simulator_rajeh_v4) Guidance()+PILOT idea. It plugs into the existing
// ClosedLoopRunner as a single GuidanceLaw that emits DIRECT fin deflections
// (GuidanceCmd::fin_cmd_direct): the runner then bypasses the separated
// autopilot + allocator (the J-M130-DIRECT-FIN path, closed_loop_runner.cpp).
// From the runner's view the law is MERGED (one unit → fins); internally it is
// modular (guidance stage → control stage) for verifiability — the difference
// from v4, which coupled the two through shared globals.
//
// The primary separated GNC path is UNTOUCHED. This core is selected only when
// the operator sets RunRequest.gnc_mode = "fused_reserve" (default
// "separated"), so `has_fin_cmd_direct=false` on every legacy run ⇒ the runner
// keeps the moment→allocator path bit-identical (Rule #20).
//
// SHARES with the primary system (reads only): FlightPhase (phase machine),
// guidance_tables (tetac/psic/zm boost reference), the plant/NavState.
// CLONES from v4: the 6-phase map, the guidance laws, the PILOT three-loop
// control + per-phase gain schedule, the fin mixing. Duplication is a
// DELIBERATE dissimilar-redundancy choice (MOCK_DEBT::
// frg-deliberate-dissimilar-redundancy, Rule #23 override).
//
// Phase A (this commit): skeleton + GuidanceLaw contract + NEUTRAL (zero) fin
// output, so the runner selection + flag plumbing can be proven bit-identical
// when off. Phases B/C fill in the boost table-tracking + terminal biased-PN;
// see the plan §11.

#pragma once

#include "jihad/gnc/allocation.hpp" // VirtualFins / inverse_mix
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_control.hpp"
#include "jihad/gnc_fused/fused_control_profile.hpp"
#include "jihad/gnc_fused/fused_gain_schedule.hpp"
#include "jihad/gnc_fused/fused_guidance.hpp"
#include "jihad/gnc_fused/fused_phase_map.hpp"

#include <cstdint>
#include <optional>
#include <vector>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FusedReserveConfig — construction inputs for the fused core.
//
// Carries the per-phase gain schedule (populated by the factory from the rocket
// catalog's `frg_gain_schedule`, or empty ⇒ neutral fins). Phase C adds the
// guidance-tables handle + biased-PN config.
// ---------------------------------------------------------------------------
struct FusedReserveConfig {
  // The six-page per-phase three-loop gain schedule. EMPTY by default ⇒
  // resolve() returns zeros ⇒ neutral fins (Rule #20 bit-identical when off).
  FrgGainSchedule schedule;

  // Optional generic causal profile: launch arming, q-history regimes,
  // phase-scheduled filters/frames/roll loops and regime gain pages. It is
  // disabled by default, preserving the original FRG path exactly.
  FrgCausalControlProfile control_profile;

  // Mission-owned launch latitude used only when a phase selects the typed
  // BodyRelativeInertial rate contract.  It is separate from vehicle tuning:
  // the same rocket launched from another site must reconstruct a different
  // Earth-rate vector.  Unset preserves direct-call compatibility and lets
  // FrgThreeLoop fall back to an explicitly populated NavState latitude.
  std::optional<jihad::Scalar> launch_frame_latitude_rad;
  void set_launch_frame_latitude(jihad::Scalar latitude_rad);

  // The GENERATED boost reference (tetac/psic tables) the boost phases track,
  // exactly as v4 reads tetac.dat/psic.dat. It belongs to the active mission
  // solution and is installed only from its adopted generated package; the
  // rocket catalog is never a table source. EMPTY ⇒ boost emits a zero
  // command (neutral).
  FrgBoostReference boost_ref;

  // Convenience used by the factory to install the generated boost reference
  // (pitch_cmd / bearing_cmd on the mission clock, degrees).
  void set_boost_reference(std::vector<jihad::Scalar> time_s,
                           std::vector<jihad::Scalar> pitch_cmd_deg,
                           std::vector<jihad::Scalar> bearing_cmd_deg) noexcept;
  void set_boost_pre_table_hold(jihad::Scalar pitch_deg,
                                jihad::Scalar bearing_deg) noexcept;

  // The v4 velocity-loss trim (theta_p/psi_p) ADDED to the boost pitch/bearing
  // command during the sustain phase. Populated by the factory from the
  // catalog's frg_guidance.boost velocity-trim block (and the mission launch
  // angle). Neutral by default (burnout_speed_mps = 0) ⇒ pure table tracking
  // (Rule #20 bit-identical).
  FrgBoostVelocityTrim boost_trim;

  // Convenience used by the factory to install the boost velocity trim.
  void set_boost_velocity_trim(jihad::Scalar burnout_speed_mps,
                               jihad::Scalar kv,
                               jihad::Scalar lateral_ref_speed_mps,
                               jihad::Scalar k_lateral,
                               jihad::Scalar reference_pitch_deg,
                               jihad::Scalar pitch_ramp_s,
                               bool guided_mode,
                               bool trajectory_raise_enabled) noexcept;

  // Vehicle trim envelope. Every value is catalog-owned; omitting a limit
  // leaves it INACTIVE rather than substituting an engine default (Rule #24).
  void set_boost_trim_limits(bool has_theta_limit,
                             jihad::Scalar theta_trim_min_deg,
                             jihad::Scalar theta_trim_max_deg,
                             bool has_psi_limit,
                             jihad::Scalar psi_trim_limit_deg,
                             jihad::Scalar psi_ramp_s,
                             jihad::Scalar lateral_deadband,
                             jihad::Scalar command_fade_in_start_s,
                             jihad::Scalar command_fade_in_end_s) noexcept;

  // Append one `dv = Vm - VburnOut + bias` ladder rung (first match wins).
  void add_boost_speed_bias_rule(bool has_reference_pitch_min,
                                 jihad::Scalar reference_pitch_min_deg,
                                 bool has_reference_pitch_max,
                                 jihad::Scalar reference_pitch_max_deg,
                                 int require_guided,
                                 jihad::Scalar bias_mps);

  // The shaping coefficient(theta0) = scale * num(theta0) / den(theta0).
  void set_boost_trim_shape_coefficient(
      std::vector<jihad::Scalar> coefficient_num,
      std::vector<jihad::Scalar> coefficient_den,
      jihad::Scalar coefficient_scale);

  // Append a guarded rule. `stage_index` selects the shaping stage; the
  // dedicated index -1 appends to the post-ramp stage instead.
  void add_boost_trim_rule(int stage_index, bool has_value_min,
                           jihad::Scalar value_min_deg, bool has_value_max,
                           jihad::Scalar value_max_deg,
                           bool has_reference_pitch_min,
                           jihad::Scalar reference_pitch_min_deg,
                           bool has_reference_pitch_max,
                           jihad::Scalar reference_pitch_max_deg,
                           int require_guided, int require_trajectory_raise,
                           jihad::Scalar scale, bool use_coefficient,
                           bool assign);

  // The v4 M_stage() phase-machine thresholds. When active (both time bounds
  // authored), the reserve core computes its SixPhase from its OWN clone of
  // v4's M_stage() (mission time + plant q̄ + vertical velocity) INSTEAD of the
  // primary FlightPhase estimator — the dissimilar-redundancy contract, and
  // what makes the v4 s_s==2 sustain window (which gates θ_p/ψ_p + the Boost2
  // gains/saturation pages) reachable on any airframe (e.g. a single powered
  // stage + passive warhead that never trips the physical stage_index Boost2
  // mapping). INACTIVE by default ⇒ falls back to to_six_phase(flight_phase)
  // (bit-identical, Rule #20).
  FrgStageMachineConfig stage_machine;

  // Convenience used by the factory to install the v4 stage-machine thresholds.
  // t_boost1_end_s ≤ 0 OR t_sustain_end_s ≤ t_boost1_end_s ⇒ INACTIVE (the
  // reserve core keeps mapping the primary FlightPhase, Rule #20).
  void set_stage_machine(jihad::Scalar t_boost1_end_s,
                         jihad::Scalar t_sustain_end_s,
                         jihad::Scalar terminal_qbar_pa,
                         jihad::Scalar atmos_floor_qbar_pa,
                         jihad::Scalar guid_start_s) noexcept;
  void set_midcourse_entry_command_ramp(
      jihad::Scalar midcourse_entry_command_ramp_s) noexcept;
  void set_stage_machine_causal_ordering(
      int pressure_sample_boundary,
      int actuator_phase_boundary) noexcept;

  // Typed terminal vertical law. Raj uses biased PN (LOS_estimate2); M397 HGV
  // uses the distinct LOS-rate acceleration law (M_acc_pitch_command).
  FrgTerminalConfig terminal;

  // Convenience used by the factory to install the terminal biased-PN params.
  void set_terminal_config(jihad::Scalar N, jihad::Scalar impact_angle_deg,
                           jihad::Scalar tau_pn_s,
                           jihad::Scalar accel_limit_g) noexcept;
  void set_terminal_pitch_law(int pitch_law,
                              jihad::Scalar pitch_los_rate_scale,
                              jihad::Scalar pitch_los_rate_gain,
                              jihad::Scalar range_squared_floor_m2);

  // Set the terminal engagement ramp duration (v4 k_5, GUIDANCE.cpp:930).
  // 0 ⇒ no ramp (immediate full authority). Default from catalog.
  void set_terminal_engagement_ramp(jihad::Scalar engagement_ramp_s) noexcept;
  void set_terminal_yaw_law(int yaw_law, jihad::Scalar yaw_los_rate_gain,
                            jihad::Scalar yaw_command_sign,
                            jihad::Scalar yaw_accel_limit_g,
                            jihad::Scalar vertical_range_floor_m,
                            jihad::Scalar horizontal_range_floor_m);
  void set_terminal_geometry_policy(int pitch_axis, int pitch_gate,
                                    int yaw_gate, int gravity_compensation);
  void add_terminal_command_envelope_band(
      bool falling_q, jihad::Scalar q_min_pa, jihad::Scalar q_max_pa,
      std::vector<jihad::Scalar> bias_num, std::vector<jihad::Scalar> bias_den,
      std::vector<jihad::Scalar> pitch_num,
      std::vector<jihad::Scalar> pitch_den, std::vector<jihad::Scalar> yaw_num,
      std::vector<jihad::Scalar> yaw_den, jihad::Scalar q_floor_pa);
  void clear_terminal_command_envelope() noexcept;

  // The v4 midcourse trajectory-shaping correction (Gama_correction): an
  // LQR-style Δγ ADDED to the coast pitch command from the trajectory-tracking
  // error vs a nominal reference. Populated by the factory from the catalog's
  // frg_guidance.gama_correction. Neutral by default (L_gama = 0 or empty
  // reference) ⇒ Δγ = 0 (Rule #20 bit-identical). HONESTY: v4 defined but
  // NEVER called this — it is a NEW capability that must be measured, not a
  // restored v4 behaviour (Rule #36/#109).
  FrgGamaCorrectionConfig gama_correction;

  // Convenience used by the factory to install the gama-correction gains +
  // limits (the reference trajectory is installed separately via
  // set_gama_reference). L_gama ≤ 0 ⇒ inactive (neutral).
  void set_gama_correction(jihad::Scalar L_x, jihad::Scalar L_y,
                           jihad::Scalar L_v, jihad::Scalar L_gama,
                           jihad::Scalar clamp_rad,
                           jihad::Scalar ramp_s) noexcept;

  // Convenience used by the factory to install the gama-correction reference
  // trajectory (v4 t_pos/x_pos/y_pos/v_pos). Empty ⇒ inactive (neutral).
  void set_gama_reference(std::vector<jihad::Scalar> time_s,
                          std::vector<jihad::Scalar> downrange_m,
                          std::vector<jihad::Scalar> altitude_m,
                          std::vector<jihad::Scalar> speed_mps) noexcept;

  // The v4 Wx/Wy/Wz_filter body-rate EMA (CONTROL, not guidance): a first-
  // order low-pass on the measured body rates BEFORE the three-loop rate
  // feedback. Populated by the factory from the catalog's
  // frg_guidance.rate_filter. PASSTHROUGH by default (alpha = 1) ⇒ raw rate
  // feedback, bit-identical when off (Rule #20). HONESTY: v4 uses this every
  // tick (NOT dead code) but with PHASE-scheduled coefficients + a 2nd-order
  // terminal lead; this single per-axis EMA is a declared simplification
  // (Rule #34/#36) that must be measured.
  FrgRateFilterConfig rate_filter;

  // Convenience used by the factory to install the rate-filter EMA weights.
  // Each alpha in (0,1) smooths that axis; alpha ≥ 1 (default) ⇒ passthrough.
  void set_rate_filter(jihad::Scalar alpha_roll, jihad::Scalar alpha_pitch,
                       jihad::Scalar alpha_yaw) noexcept;

  // The v4 roll-ANGLE PI loop (CONTROL, PILOT.CPP:898-906): the wings-level
  // attitude regulator that drives the bank angle φ → 0, ADDED to FRG's
  // rate-only roll channel. Populated by the factory from the catalog's
  // frg_guidance.roll_loop. INACTIVE by default (both PI gains 0) ⇒ the roll
  // channel is rate-only, bit-identical when off (Rule #20). HONESTY: v4
  // q-schedules K_p/K_i by phase; this port uses a single q-normalised pair —
  // a declared simplification (Rule #34/#36) that must be measured. Corrects
  // the Roll_sat semantic: v4 clamps the ANGLE error, not the fin (Rule #15).
  FrgRollLoopConfig roll_loop;

  // Convenience used by the factory to install the roll-angle PI loop. Both
  // k_p_qinv AND k_i_qinv = 0 (default) ⇒ INACTIVE (rate-only roll, Rule #20).
  // The angle-error clamp + integrator anti-windup are the v4 Roll_sat + per-
  // phase anti-windup, authored against the plant's real q̄ (Rule #108).
  void set_roll_loop(jihad::Scalar k_p_qinv, jihad::Scalar k_i_qinv,
                     jihad::Scalar q_floor_pa, jihad::Scalar angle_sat_bias_rad,
                     jihad::Scalar angle_sat_slope_rad_per_pa,
                     jihad::Scalar angle_sat_knee_qbar_pa,
                     jihad::Scalar angle_sat_cap_rad,
                     jihad::Scalar integ_limit_rad,
                     jihad::Scalar integ_limit_lowq_rad,
                     jihad::Scalar integ_lowq_qbar_pa) noexcept;

  // The v4 Azb/Ayb_filter accelerometer feedback (CONTROL): the acceleration
  // (outer) loop of the three-loop autopilot, closed in the TERMINAL phase by
  // subtracting the measured filtered load factor from the PN accel command.
  // Populated by the factory from the catalog's frg_guidance.accel_feedback.
  // OPEN loop by default (gain = 0) ⇒ command passes through, bit-identical
  // when off (Rule #20). HONESTY: v4 uses this every terminal tick (NOT dead
  // code); this port declares roll-stabilised / terminal-only / yaw-sign
  // simplifications (Rule #34/#36/#108) that must be measured.
  FrgAccelFeedbackConfig accel_feedback;

  // Convenience used by the factory to install the accel-feedback params.
  // gain = 0 (default) ⇒ OPEN loop (off); gain > 0 closes the loop. alpha in
  // (0,1] is the EMA weight on the measured load factor (v4 = 0.25).
  void set_accel_feedback(jihad::Scalar alpha, jihad::Scalar gain) noexcept;

  // The v4 DEFAULT (psic_flg == 0) boost cross-track lateral law
  // (M_acc_yaw_command_0): the powered-flight yaw loop tracks a commanded
  // cross-track position/velocity profile (z_c/vz_c from v4 zm.dat) and closes
  // on the resulting acceleration command (du_yaw = −ayc + Azb_filter) INSTEAD
  // of the bearing-angle error (psic − psim, v4's non-default psic_flg == 1
  // path). Populated only from the active mission's adopted generated zm
  // package; the rocket catalog is never a lateral-table source. INACTIVE by
  // default (empty profile) ⇒ the boost law keeps its bearing-angle closure
  // (bit-identical, Rule #20).
  // This is what makes the reserve MATCH v4's actual powered-flight lateral
  // guidance rather than the coarser heading-hold it shipped with.
  FrgLateralDeviationConfig lateral_deviation;

  // Convenience used by the factory to install the boost cross-track profile +
  // v4 M_acc_yaw_command_0 parameters. EMPTY time_s ⇒ INACTIVE (bearing-angle
  // boost yaw preserved, Rule #20). `firing_azimuth_rad` orients the cross-
  // track projection; `cross_track_sign` (±1) aligns the NED-derived
  // measurement to the authored profile's sign (verify-by-run).
  void set_lateral_deviation(std::vector<jihad::Scalar> time_s,
                             std::vector<jihad::Scalar> pos_cmd_m,
                             std::vector<jihad::Scalar> vel_cmd_mps,
                             jihad::Scalar k_vz,
                             jihad::Scalar firing_azimuth_rad,
                             jihad::Scalar cross_track_sign) noexcept;

  // The v4 control_altitude + homing_phase terminal glide-cruise (GUIDANCE):
  // makes the Terminal phase GLIDING — hold a cruise altitude until the range
  // gate hands off to biased-PN. Populated by the factory from the catalog's
  // frg_guidance.glide_cruise. INACTIVE by default (cruise_altitude_m ≤ 0 or
  // homing_range_m ≤ 0) ⇒ Terminal is biased-PN immediately, bit-identical
  // when off (Rule #20). HONESTY: v4 uses this to glide HGV/glide vehicles
  // (currently unactivated); this port declares range-only-gate + cos(γ)
  // feed-forward simplifications (Rule #34/#36) that must be measured.
  FrgGlideCruiseConfig glide_cruise;

  // Convenience used by the factory to install the glide-cruise params.
  // cruise_altitude_m ≤ 0 OR homing_range_m ≤ 0 ⇒ INACTIVE (no glide).
  void set_glide_cruise(jihad::Scalar cruise_altitude_m,
                        jihad::Scalar homing_range_m, jihad::Scalar k_alt,
                        jihad::Scalar k_alt_rate, jihad::Scalar accel_limit_g,
                        jihad::Scalar blend_s) noexcept;
  void set_glide_homing_gates(jihad::Scalar homing_range_scale,
                              jihad::Scalar homing_range_max_tgo_s,
                              jihad::Scalar traveled_range_gate_m,
                              jihad::Scalar traveled_range_max_tgo_s,
                              jihad::Scalar speed_gate_mps) noexcept;

  // Recovered-source SHAPE of the altitude-hold law (v4 control_altitude,
  // GUIDANCE.cpp:663-700). Defaults reproduce the prior generic form exactly,
  // so a catalog that does not author it stays bit-identical (Rule #20).
  //   gravity_reference: 0 = cos(flight-path), 1 = cos(body pitch).
  void set_glide_cruise_shape(jihad::Scalar outer_scale,
                              jihad::Scalar low_q_outer_scale,
                              jihad::Scalar low_q_qbar_pa,
                              int gravity_reference,
                              bool gravity_normalized_by_g,
                              jihad::Scalar post_clamp_scale) noexcept;

  // v4's q-scheduled clamp applied BEFORE the fixed cap. Same band shape as
  // the terminal command envelope (Rule #23); no band ⇒ no inner clamp.
  void add_glide_cruise_inner_limit_band(bool falling_q, jihad::Scalar q_min_pa,
                                         jihad::Scalar q_max_pa,
                                         std::vector<jihad::Scalar> limit_num,
                                         std::vector<jihad::Scalar> limit_den,
                                         jihad::Scalar q_floor_pa);
  void clear_glide_cruise_inner_limit() noexcept;

  // The v4 PILOT PER-PHASE command/roll saturation + integrator anti-windup +
  // integrator-reset mode (CONTROL-loop hygiene) — a six-page schedule, one
  // FrgSaturationConfig per SixPhase, cloning v4's per-s_s clamps
  // (PILOT.CPP:985-1010). Populated by the factory from the catalog's
  // frg_gain_schedule.saturation (per-phase). INACTIVE by default (all pages
  // empty) ⇒ the loop is un-clamped and integrators are never held/reset,
  // bit-identical when off (Rule #20). HONESTY: v4 uses this EVERY tick (NOT
  // dead code); the slope coefficients are authored against the plant's real
  // q̄ in Pa (Rule #108), so the clamp is NOT bit-exact v4 at altitude — a
  // measured, declared divergence (APPROXIMATION_REGISTRY::
  // frg-saturation-qbar-v4-vs-isa, Rule #109), NOT a hidden simplification.
  FrgSaturationSchedule saturation_schedule;

  // The v4 departure-protection guard (PILOT.CPP:1035): if the roll rate AND
  // roll fin command both exceed these trips, the loop zeros its integrators
  // and commands neutral fins. Either ≤ 0 ⇒ OFF (bit-identical, Rule #20).
  // v4: |Wx_filter| > 90°/s (1.5708 rad/s) && |delac| > 14° (0.2443 rad).
  jihad::Scalar departure_roll_rate_rad_s = 0;
  jihad::Scalar departure_roll_fin_rad = 0;

  // Convenience used by the factory to install ONE phase's saturation page
  // (1..6, SixPhase). Out-of-range `phase` is ignored (Rule #12). A limit ≤ 0
  // disables that clamp; integ_reset (0 = Free, 1 = HoldZero) selects the v4
  // coast integrator-hold behaviour.
  void set_phase_saturation(int phase,
                            const FrgSaturationConfig &page) noexcept;

  // Convenience used by the factory to install the v4 departure-protection
  // thresholds. Either ≤ 0 ⇒ the guard is OFF (bit-identical, Rule #20).
  void set_departure_protection(jihad::Scalar roll_rate_rad_s,
                                jihad::Scalar roll_fin_rad) noexcept;

  // J-FRG-TRANSVERSE-SIGN — signed physical pitch and yaw effectiveness per
  // stage. Source Cmd defines body-pitch effectiveness directly, while
  // canonical body-yaw effectiveness is -Cmd because body +Z=source -Y.
  // FusedGnc writes fins directly and bypasses the allocator, so it applies
  // these two distinct derivatives before geometric inverse mixing.
  // NO DEFAULT: missing/zero/non-finite/ambiguous authority fails before run.
  std::optional<jihad::Scalar> pitch_control_sign_boost;
  std::optional<jihad::Scalar> pitch_control_sign_post_sep;
  std::optional<jihad::Scalar> yaw_control_sign_boost;
  std::optional<jihad::Scalar> yaw_control_sign_post_sep;

  void set_transverse_control_signs(jihad::Scalar pitch_boost,
                                    jihad::Scalar pitch_post_sep,
                                    jihad::Scalar yaw_boost,
                                    jihad::Scalar yaw_post_sep);

  // J-FRG-ROLL-SIGN — the vehicle's roll-control effectiveness SIGN
  // (sign(Cll_δ)) per stage. v4's inverse_mix assumes +Cll_δ (a +roll fin
  // command yields a +roll moment), while the effective physical Cll_δ may
  // be positive or negative after applying the catalog-authored roll-table
  // semantics. Pitch/yaw location is already encoded by signed Cmd; roll
  // effectiveness is likewise derived from the same plant contract. The
  // SEPARATED path is sign-immune: the allocator DIVIDES the required moment
  // by Cll_δ (allocation.cpp moments_to_virtual_deflections). FusedGnc
  // BYPASSES the allocator and uses the fixed GEOMETRIC inverse_mix, so it
  // must apply the roll sign ITSELF — otherwise the roll loop is POSITIVE
  // feedback (roll departure). Per-stage because the booster and warhead can
  // carry different fin sets. NO DEFAULT — must be authored by the config
  // catalog (via set_roll_control_sign or set_v4_bit_identical_roll_sign).
  // Construction of `FusedGnc` throws `std::invalid_argument` if either is
  // unset or non-finite/zero at time of use — Rule #12 (adversarial) + Rule
  // #13 (fail-loud); the silent +1 fallback is banned per
  // J-FRG-PRE-P0A-FALLBACK-PURGE.
  std::optional<jihad::Scalar> roll_control_sign_boost;
  std::optional<jihad::Scalar> roll_control_sign_post_sep;

  // Convenience used by the factory to install the pre/post-separation roll
  // control signs from the catalog's per-stage roll aero (sign of Cll_δ).
  // Non-finite or zero ⇒ `std::invalid_argument` (Rule #12/#13). Rejects at
  // authoring, not at fin cmd.
  void set_roll_control_sign(jihad::Scalar boost, jihad::Scalar post_sep);

  // Legacy/test shortcut for callers that intentionally use +1 pitch/yaw
  // and +1 roll effectiveness on both stages. Catalog-backed production runs
  // overwrite every sign from their physical aero tables.
  void set_v4_bit_identical_control_signs();

  // Compatibility alias retained for existing callers. It now establishes
  // the complete legacy control-sign contract, not roll alone.
  void set_v4_bit_identical_roll_sign();

  // Convenience used by the factory to fill one phase page from the catalog:
  // sets phase `p` (1..6, SixPhase) to a QNormScalar page with the given
  // Q-INVARIANT base gains (k = K · q_design) and q floor. Out-of-range `p`
  // is ignored (Rule #12).
  void set_phase_gains(int phase, jihad::Scalar k_att, jihad::Scalar k_rate,
                       jihad::Scalar k_int, jihad::Scalar k_roll,
                       jihad::Scalar q_floor_pa) noexcept;

  // Fill one phase page with the v4-EXACT QRational form: each of the four
  // channels is a rational num(q̄)/den(q̄) (coeffs ASCENDING power). This is
  // what the operator authors per gain from the UI ("÷ q", "÷ (q+c)",
  // "constant", or raw polynomial). Out-of-range `p` is ignored (Rule #12).
  void set_phase_rational_gains(int phase, std::vector<jihad::Scalar> k_att_num,
                                std::vector<jihad::Scalar> k_att_den,
                                std::vector<jihad::Scalar> k_rate_num,
                                std::vector<jihad::Scalar> k_rate_den,
                                std::vector<jihad::Scalar> k_int_num,
                                std::vector<jihad::Scalar> k_int_den,
                                std::vector<jihad::Scalar> k_roll_num,
                                std::vector<jihad::Scalar> k_roll_den,
                                jihad::Scalar q_floor_pa) noexcept;

  // Set the phase-transition blend duration for a phase (v4 k_ramp). When
  // transitioning INTO this phase, gains blend from prev→new over this many
  // seconds. 0 ⇒ immediate (no blend). Out-of-range phase is ignored.
  void set_phase_transition_blend(int phase, jihad::Scalar blend_s) noexcept;
  // Bound one resolved gain channel by magnitude after schedule evaluation.
  // channel is FrgGainChannel (0..10); max_abs must be finite and > 0.
  void set_phase_gain_limit(int phase, int channel, jihad::Scalar max_abs);

  // Activate the generic causal profile. All values are physical SI units;
  // no vehicle identity is accepted at this boundary.
  void configure_causal_profile(
      jihad::Scalar launch_hold_time_s, jihad::Scalar launch_hold_downrange_m,
      int launch_distance_metric, bool blend_gains_from_neutral_on_release,
      jihad::Scalar q_floor_pa, jihad::Scalar boost1_q_floor_pa,
      jihad::Scalar boost_low_q_threshold_pa, int boost_falling_confirm_samples,
      int terminal_falling_confirm_samples);

  // Select the pressure coordinate consumed only by this reserve profile.
  // 0=authoritative physical qbar (default), 1=recovered Raj v4 controller
  // coordinate in Pa-equivalent scale. Invalid ordinals fail loudly.
  void set_control_pressure_coordinate(int semantics);

  // Which coordinate the authored `gain_surfaces` Mach axes are calibrated in.
  // 0=physical Mach (default), 1=recovered v4 fixed-reference-speed coordinate
  // (Vm / reference_speed_mps; Raj PILOT.CPP:194 uses 330 m/s and does not
  // model Mach at all). Invalid ordinals and a non-positive reference speed
  // fail loudly, because either would read a silently wrong table cell.
  void set_surface_mach_coordinate(int semantics,
                                   jihad::Scalar reference_speed_mps);

  // Install the FRG-only virtual-channel priority allocator + physical-fin
  // command limits cloned from Raj PILOT.CPP::Outputs(). All angles are
  // radians and q-bar is Pa.
  void configure_output_allocation(
      jihad::Scalar channel_budget_rad, jihad::Scalar minimum_yaw_rad,
      jihad::Scalar minimum_pitch_rad, jihad::Scalar minimum_roll_rad,
      jihad::Scalar fin_limit_rad, jihad::Scalar terminal_fin_limit_rad,
      jihad::Scalar terminal_fin_limit_qbar_pa,
      bool zero_pitch_yaw_in_ballistic, bool boost_alpha_roll_guard_enabled,
      jihad::Scalar boost_alpha_guard_start_s,
      jihad::Scalar boost_alpha_guard_qbar_pa,
      jihad::Scalar boost_alpha_trip_rad,
      jihad::Scalar boost_alpha_roll_limit_rad);

  void set_regime_rational_gains(int phase, int regime, int band,
                                 std::vector<jihad::Scalar> k_att_num,
                                 std::vector<jihad::Scalar> k_att_den,
                                 std::vector<jihad::Scalar> k_rate_num,
                                 std::vector<jihad::Scalar> k_rate_den,
                                 std::vector<jihad::Scalar> k_int_num,
                                 std::vector<jihad::Scalar> k_int_den,
                                 std::vector<jihad::Scalar> k_roll_num,
                                 std::vector<jihad::Scalar> k_roll_den,
                                 std::vector<jihad::Scalar> k_att_yaw_num,
                                 std::vector<jihad::Scalar> k_att_yaw_den,
                                 std::vector<jihad::Scalar> k_rate_yaw_num,
                                 std::vector<jihad::Scalar> k_rate_yaw_den,
                                 std::vector<jihad::Scalar> k_int_yaw_num,
                                 std::vector<jihad::Scalar> k_int_yaw_den,
                                 std::vector<jihad::Scalar> k_inner_pitch_num,
                                 std::vector<jihad::Scalar> k_inner_pitch_den,
                                 std::vector<jihad::Scalar> k_inner_yaw_num,
                                 std::vector<jihad::Scalar> k_inner_yaw_den,
                                 std::vector<jihad::Scalar> k_roll_att_num,
                                 std::vector<jihad::Scalar> k_roll_att_den,
                                 std::vector<jihad::Scalar> k_roll_int_num,
                                 std::vector<jihad::Scalar> k_roll_int_den,
                                 jihad::Scalar q_floor_pa,
                                 jihad::Scalar q_min_pa, jihad::Scalar q_max_pa,
                                 jihad::Scalar transition_blend_s);
  void set_regime_gain_surface(int phase, int regime, int band, int channel,
                               std::vector<jihad::Scalar> mach_axis,
                               std::vector<jihad::Scalar> altitude_axis_m,
                               std::vector<jihad::Scalar> values,
                               jihad::Scalar output_scale = jihad::Scalar{1});
  void set_regime_gain_limit(int phase, int regime, int band, int channel,
                             jihad::Scalar max_abs);
  void set_regime_transition_from_gain(int phase, int regime, int band,
                                       int channel, jihad::Scalar value);
  void set_regime_transition_blend_max_fraction(
      int phase, int regime, int band, int channel,
      jihad::Scalar max_fraction);
  void set_regime_transition_from_previous_edge_source(
      int phase, int regime, int band, int destination_channel,
      int source_channel, jihad::Scalar scale);
  void set_regime_transition_time_origin(int phase, int regime, int band,
                                         int origin);
  void set_regime_entry_latched_gain_scale(int phase, int regime, int band,
                                           int channel,
                                           jihad::Scalar scale);
  // `retain_previous_snapshot` keeps a snapshot captured at an EARLIER causal
  // edge instead of re-capturing at this one. Raj freezes K_p_integ_acc11 in
  // Boost-1 pre-peak (PILOT.CPP:317) and then re-scales that same value in
  // Boost-1 post-peak (*0.5) and across Boost-2 (*1.205 / *2.905); re-capturing
  // would square the earlier scale.
  void set_regime_entry_latched_gain_source(
      int phase, int regime, int band, int destination_channel,
      int source_channel, jihad::Scalar scale,
      bool retain_previous_snapshot = false);

  void set_profile_phase_rate_filter(
      int phase, int kind, jihad::Scalar alpha_roll, jihad::Scalar alpha_pitch,
      jihad::Scalar alpha_yaw, jihad::Scalar lead_state_feedback,
      jihad::Scalar lead_output_prev, jihad::Scalar lead_output_raw,
      int initial_state);
  void set_profile_phase_frame(int phase, int rate_axis_convention,
                               bool rotate_rates_by_bank,
                               bool rotate_output_by_bank);
  void set_profile_phase_yaw_command_axis_convention(
      int phase, int yaw_command_axis_convention);
  void set_profile_phase_angular_rate_reference(int phase, int reference);
  void set_profile_phase_roll_attitude_reference(int phase, int reference);
  void set_profile_phase_pitch_rate_feedback(int phase, int mode);
  // `pitch_enabled` / `yaw_enabled` gate the two axes independently. In the
  // causal profile, Boost-1 pitch is additionally gated by the recovered
  // pressure-peak latch (PILOT.CPP:965-973); Boost-2 pitch is unconditional.
  // Both default true, so an existing single-flag configuration keeps its
  // behaviour outside that source-executed Boost-1 branch.
  void set_profile_phase_inner_rate_integrator(
      int phase, bool enabled, jihad::Scalar pitch_limit_bias_rad,
      jihad::Scalar pitch_limit_slope_rad_per_pa,
      jihad::Scalar yaw_limit_bias_rad,
      jihad::Scalar yaw_limit_slope_rad_per_pa, bool pitch_enabled = true,
      bool yaw_enabled = true);
  void set_profile_phase_roll_loop(
      int phase, jihad::Scalar k_p_qinv, jihad::Scalar k_i_qinv,
      jihad::Scalar q_floor_pa, jihad::Scalar angle_sat_bias_rad,
      jihad::Scalar angle_sat_slope_rad_per_pa,
      jihad::Scalar angle_sat_knee_qbar_pa, jihad::Scalar angle_sat_cap_rad,
      jihad::Scalar integ_limit_rad, jihad::Scalar integ_limit_lowq_rad,
      jihad::Scalar integ_lowq_qbar_pa);
  void set_profile_phase_accel_feedback(int phase, jihad::Scalar alpha,
                                        jihad::Scalar gain, bool rotate_by_bank,
                                        jihad::Scalar pitch_command_sign,
                                        jihad::Scalar yaw_command_sign,
                                        int output_semantics = 0,
                                        jihad::Scalar normalization_gravity_mps2 =
                                            9.80665);
};

// ---------------------------------------------------------------------------
// FusedGnc — the merged guidance+control law. Emits DIRECT fin deflections
// (GuidanceCmd::fin_cmd_direct); the runner bypasses the separated autopilot +
// allocator. Implements the standard GuidanceLaw contract so it drops into the
// existing ClosedLoopRunner with zero runner changes.
// ---------------------------------------------------------------------------
class FusedGnc : public jihad::gnc::GuidanceLaw {
public:
  explicit FusedGnc(FusedReserveConfig cfg = {});

  jihad::gnc::GuidanceCmd
  compute(const jihad::gnc::NavState &nav,
          const std::optional<jihad::gnc::TargetState> &target,
          int flight_phase) override;
  void reset() override;
  const char *name() const noexcept override { return "fused-reserve"; }
  jihad::gnc::GuidanceDiagnostics
  diagnostics_snapshot() const noexcept override;
  jihad::gnc::GuidanceExecutionContract
  execution_contract() const noexcept override;

private:
  FusedReserveConfig cfg_;
  // The three internal stages of the merged core. The gain schedule lives in
  // cfg_.schedule (populated by the factory from the catalog, or EMPTY ⇒
  // zeros). Guidance produces command errors → three-loop (per-phase
  // q-normalised gains) → virtual fins → inverse_mix → direct fins.
  FrgGuidance guidance_;
  FrgThreeLoop control_;
  // Previous nav time, for the three-loop integral dt (Rule #20 caller-owned
  // deterministic state). Reset on reset()/first tick.
  std::optional<jihad::Scalar> last_t_s_;
  // Physical stage identity, mirrored into NavState by ClosedLoopRunner.
  // Separation-dependent resets and canard/tail selection key off this
  // event, not a control-phase label (v4 sepflg semantics).
  std::optional<int> last_stage_index_;
  // v4 M_stage() sticky-terminal latch (flg_stage). Caller-owned so the phase
  // machine is deterministic across ticks (Rule #20); reset() clears it.
  FrgStageMachineState stage_state_;
  FrgPressureTrackingState pressure_state_;
  // Phase-transition blending state (v4 k_ramp, PILOT.CPP:420/580/645/700).
  // When the phase changes, the gains blend from prev→current over the
  // destination page's transition_blend_s. Prevents gain discontinuity
  // which causes transient departure.
  SixPhase prev_phase_ = SixPhase::Boost1;
  std::optional<jihad::Scalar> phase_entry_t_;
  FrgThreeLoopGains prev_gains_{};
  FrgThreeLoopGains last_resolved_gains_{};
  // Raw gains that seeded the immediately preceding phase/regime transition.
  // A destination page may use one channel from this snapshot as the `from`
  // endpoint of its own transition (source K_*11 semantics).
  FrgThreeLoopGains previous_edge_source_gains_{};
  bool previous_edge_source_gains_valid_ = false;
  // Values captured from the previously resolved gain page at a causal
  // pressure-regime/phase boundary.  The enabled mask is copied from the
  // destination catalog page and cleared on every subsequent boundary.
  FrgThreeLoopGains regime_entry_latched_gains_{};
  std::array<bool, kFrgGainChannelCount>
      regime_entry_latched_gains_enabled_{};
  SixPhase last_phase_ = SixPhase::Boost1;
  FrgGuidanceCmd last_guidance_cmd_{};
  FrgFinDeflections last_virtual_fins_{};
  FrgPressureRegime last_pressure_regime_ = FrgPressureRegime::Nominal;
  jihad::gnc::TransverseRateAxisConvention last_rate_axis_convention_ =
      jihad::gnc::TransverseRateAxisConvention::CanonicalBodyYPitchBodyZYaw;
  jihad::gnc::YawCommandAxisConvention last_yaw_command_axis_convention_ =
      jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight;
  FrgControlFrameConfig::AngularRateReference last_angular_rate_reference_ =
      FrgControlFrameConfig::AngularRateReference::LaunchFixedLocal;
  FrgControlFrameConfig::RollAttitudeReference
      last_roll_attitude_reference_ =
          FrgControlFrameConfig::RollAttitudeReference::LaunchFixedLocal;
  FrgControlFrameConfig::PitchRateFeedbackMode last_pitch_rate_feedback_mode_ =
      FrgControlFrameConfig::PitchRateFeedbackMode::BodyRate;
  jihad::Scalar last_pitch_control_sign_ = 0;
  // What the ACTIVE phase page gated this tick, for result-side disclosure.
  // The two inner-rate axes are per-phase and independent (v4 runs yaw in
  // boost but pitch only in terminal), so a single catalog-level readback
  // would misreport the executed law.
  bool last_inner_rate_pitch_enabled_ = false;
  bool last_inner_rate_yaw_enabled_ = false;
  jihad::Scalar last_yaw_control_sign_ = 0;
  bool last_launch_gate_held_ = false;
  jihad::Scalar last_effective_qbar_pa_ = 0;
  jihad::Scalar previous_effective_qbar_pa_ = 0;
  bool has_previous_effective_qbar_pa_ = false;
  jihad::Scalar previous_control_pressure_pa_ = 0;
  bool has_previous_control_pressure_pa_ = false;
  jihad::Scalar last_guidance_qbar_pa_ = 0;
  bool last_guidance_qbar_available_ = false;
  jihad::gnc::DynamicPressureSampleBoundary last_guidance_qbar_boundary_ =
      jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick;
  SixPhase last_actuator_phase_ = SixPhase::Boost1;
  bool has_last_actuator_phase_ = false;
  bool boost_alpha_guard_latched_ = false;
};

} // namespace jihad::gnc_fused
