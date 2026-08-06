/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0

// test_fused_gnc.cpp — Fused Reserve GNC (FRG) Phase A skeleton tests.
//
// Proves: (1) the 6-phase map clones v4 M_stage() bucketing off the primary
// FlightPhase enum, (2) FusedGnc satisfies the GuidanceLaw contract and
// declares a single DirectFin authority, (3) the Phase-A neutral output
// exercises the direct-fin merge path with zero deflections.
// See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md.

#include "jihad/gnc_fused/fused_gnc.hpp"

#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_control.hpp"
#include "jihad/gnc_fused/fused_gain_schedule.hpp"
#include "jihad/gnc_fused/fused_guidance.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>

namespace {

using jihad::gnc::NavState;
using jihad::gnc_fused::FusedGnc;
using jihad::gnc_fused::SixPhase;
using jihad::gnc_fused::to_six_phase;
using FP = jihad::dynamics::FlightPhase;

NavState make_nav(FP phase, jihad::Scalar vel_down = 0.0) {
  NavState nav;
  nav.flight_phase = static_cast<int>(phase);
  nav.vel_ned = jihad::gnc::StoredVec3(0.0, 0.0, vel_down);
  return nav;
}

// ── 6-phase map (clones v4 M_stage bucketing) ──────────────────────────────

TEST(FusedGncPhaseMap, PoweredAscentIsBoost) {
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Launch), make_nav(FP::Launch)),
            SixPhase::Boost1);
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::PoweredAscent),
                         make_nav(FP::PoweredAscent)),
            SixPhase::Boost1);
}

TEST(FusedGncPhaseMap, PoweredAscentSecondStageIsBoost2) {
  // stage_index >= 1 during a powered/launch phase selects the Boost2 page
  // (multi-stage split). Single-stage vehicles keep stage_index == 0 and so
  // stay on Boost1 — the bit-exact legacy behaviour (Rule #20).
  NavState nav = make_nav(FP::PoweredAscent);
  nav.stage_index = 1;
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::PoweredAscent), nav),
            SixPhase::Boost2);

  NavState launch2 = make_nav(FP::Launch);
  launch2.stage_index = 1;
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Launch), launch2),
            SixPhase::Boost2);
}

TEST(FusedGncPhaseMap, BurnoutAndCoastAreMidcourseAscending) {
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Burnout), make_nav(FP::Burnout)),
            SixPhase::MidcourseAsc);
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::CoastAscent),
                         make_nav(FP::CoastAscent)),
            SixPhase::MidcourseAsc);
}

TEST(FusedGncPhaseMap, MidcourseEntryCommandRampScalesGravityTurnOnly) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.set_stage_machine(23.6, 45.0, 10000.0, 10.0, 0.0);
  cfg.set_midcourse_entry_command_ramp(2.0);

  FusedGnc law(cfg);
  NavState nav = make_nav(FP::CoastAscent);
  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, -100.0);
  nav.air_data.valid = true;
  nav.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.mach = 1.0;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.q_dynamic_pa = 100.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;

  nav.t = 44.9;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(law.diagnostics_snapshot().frg_phase,
            static_cast<int>(SixPhase::Boost2));

  nav.t = 45.0;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  auto diag = law.diagnostics_snapshot();
  EXPECT_EQ(diag.frg_phase, static_cast<int>(SixPhase::MidcourseAsc));
  EXPECT_NEAR(diag.frg_control_input_cmd(0), 0.0, 1e-12);

  nav.t = 46.0;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  diag = law.diagnostics_snapshot();
  const double full_gravity_turn_pitch = M_PI / 4.0;
  EXPECT_NEAR(diag.frg_control_input_cmd(0), 0.5 * full_gravity_turn_pitch,
              1e-12);

  nav.t = 47.0;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  diag = law.diagnostics_snapshot();
  EXPECT_NEAR(diag.frg_control_input_cmd(0), full_gravity_turn_pitch, 1e-12);
}

TEST(FusedGncPhaseMap, ApogeeSplitsOnVerticalVelocity) {
  // Ascending (vel_down < 0) ⇒ Ballistic; descending (vel_down > 0) ⇒ low-q.
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Apogee),
                         make_nav(FP::Apogee, /*vel_down=*/-10.0)),
            SixPhase::Ballistic);
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Midcourse),
                         make_nav(FP::Midcourse, /*vel_down=*/+10.0)),
            SixPhase::DescentLowQ);
}

TEST(FusedGncPhaseMap, TerminalBucket) {
  EXPECT_EQ(
      to_six_phase(static_cast<int>(FP::Terminal), make_nav(FP::Terminal)),
      SixPhase::Terminal);
  EXPECT_EQ(to_six_phase(static_cast<int>(FP::Impact), make_nav(FP::Impact)),
            SixPhase::Terminal);
}

// ── v4 M_stage() clone — configurable FRG phase machine ────────────────────
// When the catalog authors the thresholds, the reserve core computes SixPhase
// from (t, q̄, vertical velocity) matching v4 M_stage() (GUIDANCE.cpp:97),
// INDEPENDENT of the primary FlightPhase estimator. This is what makes the v4
// s_s==2 sustain window (which gates θ_p/ψ_p + the Boost2 gain/saturation
// pages) reachable on a single-powered-stage airframe — one that never trips
// the physical stage_index-based Boost2 mapping.

namespace {
using jihad::gnc_fused::frg_m_stage;
using jihad::gnc_fused::FrgStageMachineConfig;
using jihad::gnc_fused::FrgStageMachineState;

// raj-like thresholds: booster burns to 23.6 s, sustain window closes at 45 s.
FrgStageMachineConfig raj_stage_cfg() {
  FrgStageMachineConfig c;
  c.t_boost1_end_s = 23.6;      // v4 t_burn1
  c.t_sustain_end_s = 45.0;     // v4 45
  c.terminal_qbar_pa = 1.0e4;   // v4 q>1  → q̄>1e4 Pa
  c.atmos_floor_qbar_pa = 10.0; // v4 q>0.001 → q̄>10 Pa
  return c;
}

// nav at time t with vertical velocity vert_up (m/s, up-positive); NED down+.
NavState nav_tv(jihad::Scalar t, jihad::Scalar vert_up) {
  NavState nav;
  nav.t = t;
  nav.vel_ned = jihad::gnc::StoredVec3(0.0, 0.0, -vert_up);
  return nav;
}
} // namespace

TEST(FrgStageMachine, InactiveByDefaultAndWhenIllOrdered) {
  // Default (both time bounds 0) ⇒ inactive ⇒ compute() falls back to the
  // primary FlightPhase mapping (bit-identical, Rule #20).
  FrgStageMachineConfig c;
  EXPECT_FALSE(c.active());
  // Sustain window must open AFTER the primary boost ends.
  c.t_boost1_end_s = 45.0;
  c.t_sustain_end_s = 23.6;
  EXPECT_FALSE(c.active());
}

TEST(FrgStageMachine, Boost1BeforeBurn1End) {
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  EXPECT_TRUE(c.active());
  EXPECT_EQ(frg_m_stage(nav_tv(5.0, 300.0), 5.0e4, c, st), SixPhase::Boost1);
  EXPECT_EQ(frg_m_stage(nav_tv(23.5, 300.0), 5.0e4, c, st), SixPhase::Boost1);
}

TEST(FrgStageMachine, Boost2IsTheTimeSustainWindow) {
  // THE FIX: [t_burn1, sustain_end) = Boost2 (v4 s_s==2) is a TIME window, NOT
  // a physical stage separation. This is where θ_p/ψ_p latch, and a single-
  // powered-stage airframe reaches it here (the stage_index mapping never did).
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  EXPECT_EQ(frg_m_stage(nav_tv(23.6, 200.0), 3.0e4, c, st), SixPhase::Boost2);
  EXPECT_EQ(frg_m_stage(nav_tv(40.0, 100.0), 2.0e4, c, st), SixPhase::Boost2);
  EXPECT_EQ(frg_m_stage(nav_tv(44.9, 50.0), 1.5e4, c, st), SixPhase::Boost2);
}

TEST(FrgStageMachine, BurnBoundaryDenseTraceEntersOnExactCausalTick) {
  // Rule #116 dense window at dt=0.01: the legacy M_stage predicate is
  // `t < t_burn1`, therefore equality belongs to Boost2.  This test binds
  // the decision to the GNC input clock; plant endpoint telemetry has a
  // separate timestamp in GncTraceSample.
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  const std::array<jihad::Scalar, 5> times{23.58, 23.59, 23.60, 23.61, 23.62};
  const std::array<SixPhase, 5> expected{SixPhase::Boost1, SixPhase::Boost1,
                                         SixPhase::Boost2, SixPhase::Boost2,
                                         SixPhase::Boost2};
  for (std::size_t i = 0; i < times.size(); ++i) {
    EXPECT_EQ(frg_m_stage(nav_tv(times[i], 200.0), 3.0e4, c, st), expected[i])
        << "causal GNC time=" << times[i];
  }
}

TEST(FrgStageMachine, MidcourseAscAfterSustainWhileAscending) {
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  // t ≥ 45, ascending (vert_up>0), in air (q̄>atmos_floor) ⇒ MidcourseAsc.
  EXPECT_EQ(frg_m_stage(nav_tv(50.0, 30.0), 5.0e3, c, st),
            SixPhase::MidcourseAsc);
}

TEST(FrgStageMachine, BallisticNearApogeeThinAir) {
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  // Thin air (q̄ < atmos_floor) ⇒ Ballistic (v4 s_s==4), either vertical sign.
  EXPECT_EQ(frg_m_stage(nav_tv(60.0, 5.0), 1.0, c, st), SixPhase::Ballistic);
  EXPECT_EQ(frg_m_stage(nav_tv(60.0, -5.0), 1.0, c, st), SixPhase::Ballistic);
}

TEST(FrgStageMachine, DescentLowQBetweenFloorAndTerminal) {
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  // Descending, atmos_floor < q̄ < terminal_qbar ⇒ DescentLowQ (v4 s_s==5).
  EXPECT_EQ(frg_m_stage(nav_tv(80.0, -100.0), 5.0e3, c, st),
            SixPhase::DescentLowQ);
}

TEST(FrgStageMachine, TerminalOnDenseDescentAndLatchesSticky) {
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  // Descending into dense air (q̄ > terminal_qbar) ⇒ Terminal (v4 s_s==6).
  EXPECT_EQ(frg_m_stage(nav_tv(90.0, -200.0), 2.0e4, c, st),
            SixPhase::Terminal);
  EXPECT_TRUE(st.terminal_latched);
  // Sticky (v4 `if (flg_stage) return 6`): stays Terminal even if the
  // condition no longer holds (e.g. a spurious upward velocity sample).
  EXPECT_EQ(frg_m_stage(nav_tv(95.0, 50.0), 1.0, c, st), SixPhase::Terminal);
  st.reset();
  EXPECT_FALSE(st.terminal_latched);
}

TEST(FrgStageMachine, NonFiniteQbarDegradesToBallisticNotNaN) {
  // Rule #12: a NaN/negative q̄ reads as 0 (thin air) ⇒ Ballistic, never NaN
  // into the phase decision.
  const auto c = raj_stage_cfg();
  FrgStageMachineState st;
  const jihad::Scalar nan = std::numeric_limits<jihad::Scalar>::quiet_NaN();
  EXPECT_EQ(frg_m_stage(nav_tv(60.0, 10.0), nan, c, st), SixPhase::Ballistic);
}

// ── GuidanceLaw contract + Phase-A neutral output ──────────────────────────

TEST(FusedGncContract, NameAndDirectFinAuthority) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_roll_sign(); // J-FRG-PRE-P0A-FALLBACK-PURGE
  FusedGnc law(cfg);
  EXPECT_STREQ(law.name(), "fused-reserve");
  const auto contract = law.execution_contract();
  EXPECT_EQ(contract.output_domain,
            jihad::gnc::GuidanceOutputDomain::DirectFin);
  EXPECT_EQ(contract.output_composition,
            jihad::gnc::GuidanceOutputComposition::Single);
}

TEST(FusedGncCompute, PhaseANeutralDirectFin) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_roll_sign(); // J-FRG-PRE-P0A-FALLBACK-PURGE
  FusedGnc law(cfg);
  const NavState nav = make_nav(FP::PoweredAscent);
  const auto cmd =
      law.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  // Phase A: the direct-fin merge path is exercised (has_fin_cmd_direct) with
  // neutral zero deflections — proves the runner bypass without commanding
  // any surface until the real guidance/control land in Phases B/C.
  EXPECT_TRUE(cmd.has_fin_cmd_direct);
  EXPECT_EQ(cmd.mode, jihad::gnc::MissionMode::Boost);
  EXPECT_DOUBLE_EQ(cmd.fin_cmd_direct(0), 0.0);
  EXPECT_DOUBLE_EQ(cmd.fin_cmd_direct(1), 0.0);
  EXPECT_DOUBLE_EQ(cmd.fin_cmd_direct(2), 0.0);
  EXPECT_DOUBLE_EQ(cmd.fin_cmd_direct(3), 0.0);
}

// ── Scheduling concept (q-normalisation + per-phase + bilinear) ────────────
// The SHIPPED schedule is EMPTY (all pages None → zeros, covered above). These
// exercise the STRUCTURE with NON-default values to prove the concept works.

using jihad::gnc_fused::FrgGainForm;
using jihad::gnc_fused::FrgGainSchedule;
using jihad::gnc_fused::FrgGuidanceCmd;
using jihad::gnc_fused::FrgRateFilterConfig;
using jihad::gnc_fused::FrgRateFilterInitialState;
using jihad::gnc_fused::FrgThreeLoop;
using jihad::gnc_fused::FrgThreeLoopGains;

TEST(FrgGainSchedule, EmptyPageReturnsZero) {
  FrgGainSchedule sched; // every page defaults to form None
  const auto g = sched.at(SixPhase::Boost1, 2.0, 5000.0, 50000.0);
  EXPECT_DOUBLE_EQ(g.k_att, 0.0);
  EXPECT_DOUBLE_EQ(g.k_rate, 0.0);
  EXPECT_DOUBLE_EQ(g.k_int, 0.0);
  EXPECT_DOUBLE_EQ(g.k_roll, 0.0);
}

TEST(FrgGainSchedule, QNormScalarDividesByQbar) {
  // The concept: stored k = K·q_design; runtime K = k / q̄.
  FrgGainSchedule sched;
  auto &page = sched.page(SixPhase::Boost1);
  page.form = FrgGainForm::QNormScalar;
  page.base = {100.0, 40.0, 20.0, 8.0};
  page.q_floor_pa = 1.0;
  const double q = 50.0;
  const auto g = sched.at(SixPhase::Boost1, 2.0, 5000.0, q);
  EXPECT_DOUBLE_EQ(g.k_att, 100.0 / q);
  EXPECT_DOUBLE_EQ(g.k_rate, 40.0 / q);
  EXPECT_DOUBLE_EQ(g.k_int, 20.0 / q);
  EXPECT_DOUBLE_EQ(g.k_roll, 8.0 / q);
}

TEST(FrgGainSchedule, QFloorClampsNearZeroQ) {
  FrgGainSchedule sched;
  auto &page = sched.page(SixPhase::Boost1);
  page.form = FrgGainForm::QNormScalar;
  page.base = {100.0, 0.0, 0.0, 0.0};
  page.q_floor_pa = 10.0;
  // q̄ = 0 (launch pad) ⇒ clamp to q_floor ⇒ K = 100 / 10.
  const auto g = sched.at(SixPhase::Boost1, 0.0, 0.0, 0.0);
  EXPECT_DOUBLE_EQ(g.k_att, 10.0);
}

TEST(FrgGainSchedule, QNorm2DBilinearThenDivide) {
  // 2×2 grid: mach {1,3}, alt {0,10000}; k_att corners 10/30/50/70.
  FrgGainSchedule sched;
  auto &page = sched.page(SixPhase::Terminal);
  page.form = FrgGainForm::QNorm2D;
  page.mach_axis = {1.0, 3.0};
  page.altitude_axis_m = {0.0, 10000.0};
  page.anchors = {
      {10.0, 0, 0, 0}, {30.0, 0, 0, 0}, {50.0, 0, 0, 0}, {70.0, 0, 0, 0}};
  page.q_floor_pa = 1.0;
  // mid mach (2) + mid alt (5000): bilinear → 40; ÷ q̄=1 → 40.
  const auto g = sched.at(SixPhase::Terminal, 2.0, 5000.0, 1.0);
  EXPECT_DOUBLE_EQ(g.k_att, 40.0);
}

TEST(FrgGainSchedule, QNorm2DEmptyAnchorsFallsBackToBase) {
  FrgGainSchedule sched;
  auto &page = sched.page(SixPhase::Terminal);
  page.form = FrgGainForm::QNorm2D; // 2D form but NO anchors
  page.base = {60.0, 0.0, 0.0, 0.0};
  page.q_floor_pa = 1.0;
  const auto g = sched.at(SixPhase::Terminal, 2.0, 5000.0, 2.0);
  EXPECT_DOUBLE_EQ(g.k_att, 30.0); // base 60 ÷ q̄ 2, NOT the (absent) grid
}

TEST(FrgGainSchedule, PostEvaluationLimitsBoundRationalChannelsSymmetrically) {
  using namespace jihad::gnc_fused;
  FrgPhaseSchedule page;
  page.form = FrgGainForm::QRational;
  // Raj descent law: 0.4 / (0.0001 q) = 400 at q=10 Pa.
  page.rational.k_rate = {{0.4}, {0.0, 0.0001}};
  page.rational.k_rate_yaw = {{0.4}, {0.0, 0.0001}};
  page.rational.k_att = {{-30.0}, {1.0}};
  page.q_floor_pa = 10.0;
  page.gain_max_abs[static_cast<std::size_t>(FrgGainChannel::Rate)] = 20.0;
  page.gain_max_abs[static_cast<std::size_t>(FrgGainChannel::RateYaw)] = 20.0;
  page.gain_max_abs[static_cast<std::size_t>(FrgGainChannel::Att)] = 25.0;

  const auto gains = page.resolve(0.0, 0.0, 10.0);
  EXPECT_DOUBLE_EQ(gains.k_rate, 20.0);
  EXPECT_DOUBLE_EQ(gains.k_rate_yaw, 20.0);
  EXPECT_DOUBLE_EQ(gains.k_att, -25.0);
}

TEST(FrgGainSchedule, OmittedGainLimitLeavesChannelUnbounded) {
  using namespace jihad::gnc_fused;
  FrgPhaseSchedule page;
  page.form = FrgGainForm::QRational;
  page.rational.k_rate = {{0.4}, {0.0, 0.0001}};
  page.q_floor_pa = 10.0;
  EXPECT_DOUBLE_EQ(page.resolve(0.0, 0.0, 10.0).k_rate, 400.0);
}

TEST(FrgThreeLoop, PiMinusRateStructure) {
  // delec0 = out_integ + k_att·du − k_rate·ω. First tick dt=0 ⇒ no integral.
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 0.5;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.1, 0.0); // pitch rate 0.1
  const FrgThreeLoopGains g{2.0, 3.0, 10.0, 0.0};
  const auto f = loop.compute(cmd, nav, g, 0.0);
  // 2·0.5 − 3·0.1 = 1.0 − 0.3 = 0.7
  EXPECT_DOUBLE_EQ(f.delta_pitch, 0.7);
  const auto &d = loop.pitch_diagnostics();
  EXPECT_DOUBLE_EQ(d.guidance_raw_rad, 0.5);
  EXPECT_DOUBLE_EQ(d.command_applied_rad, 0.5);
  EXPECT_DOUBLE_EQ(d.rate_feedback_rad_s, 0.1);
  EXPECT_DOUBLE_EQ(d.gain_att, 2.0);
  EXPECT_DOUBLE_EQ(d.gain_rate, 3.0);
  EXPECT_DOUBLE_EQ(d.gain_int, 10.0);
  EXPECT_DOUBLE_EQ(d.outer_integrator_rad, 0.0);
  EXPECT_DOUBLE_EQ(d.attitude_term_rad, 1.0);
  EXPECT_DOUBLE_EQ(d.rate_term_rad, 0.3);
  EXPECT_DOUBLE_EQ(d.inner_integrator_term_rad, 0.0);
  EXPECT_DOUBLE_EQ(d.output_pre_rotation_rad, 0.7);
  EXPECT_DOUBLE_EQ(d.equation_sum_rad, 0.7);
  EXPECT_DOUBLE_EQ(d.equation_residual_rad, 0.0);
}

TEST(FrgThreeLoop, YawEquationDiagnosticsExposeExecutedSplitAxisTerms) {
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  cmd.du_yaw = -0.25;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.0, -0.2);
  FrgThreeLoopGains gains;
  gains.split_axes = true;
  gains.k_att_yaw = 4.0;
  gains.k_rate_yaw = 3.0;
  gains.k_int_yaw = 2.0;

  const auto fins = loop.compute(cmd, nav, gains, 0.1);
  // outer=-0.05, attitude=-1.0, rate=-0.6; subtracting the rate term adds
  // +0.6, so the executed source equation yields -0.45 rad.
  EXPECT_DOUBLE_EQ(fins.delta_yaw, -0.45);
  const auto &diag = loop.yaw_diagnostics();
  EXPECT_DOUBLE_EQ(diag.guidance_raw_rad, -0.25);
  EXPECT_DOUBLE_EQ(diag.command_applied_rad, -0.25);
  EXPECT_DOUBLE_EQ(diag.integrand_applied_rad, -0.25);
  EXPECT_DOUBLE_EQ(diag.rate_filter_body_y_rad_s, 0.0);
  EXPECT_DOUBLE_EQ(diag.rate_feedback_rad_s, -0.2);
  EXPECT_DOUBLE_EQ(diag.gain_att, 4.0);
  EXPECT_DOUBLE_EQ(diag.gain_rate, 3.0);
  EXPECT_DOUBLE_EQ(diag.gain_int, 2.0);
  EXPECT_DOUBLE_EQ(diag.outer_integrator_rad, -0.05);
  EXPECT_DOUBLE_EQ(diag.attitude_term_rad, -1.0);
  EXPECT_DOUBLE_EQ(diag.rate_term_rad, -0.6);
  EXPECT_DOUBLE_EQ(diag.inner_integrator_term_rad, 0.0);
  EXPECT_DOUBLE_EQ(diag.output_pre_rotation_rad, -0.45);
  EXPECT_DOUBLE_EQ(diag.equation_sum_rad, -0.45);
  EXPECT_DOUBLE_EQ(diag.equation_residual_rad, 0.0);
  EXPECT_DOUBLE_EQ(diag.command_limit_rad, 0.0);
}

TEST(FrgThreeLoop, IntegralAccumulatesOverTime) {
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;                                  // zero rates
  const FrgThreeLoopGains g{0.0, 0.0, 5.0, 0.0}; // integral channel only
  loop.compute(cmd, nav, g, 0.0);                // first tick dt=0 → integ 0
  const auto f = loop.compute(cmd, nav, g, 0.1); // += 5·1·0.1 = 0.5
  EXPECT_DOUBLE_EQ(f.delta_pitch, 0.5);
}

TEST(FrgThreeLoop, EmptyGainsZeroOutput) {
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  cmd.du_yaw = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.5, 0.5);
  const FrgThreeLoopGains g; // all zero
  const auto f = loop.compute(cmd, nav, g, 0.1);
  EXPECT_DOUBLE_EQ(f.delta_pitch, 0.0);
  EXPECT_DOUBLE_EQ(f.delta_yaw, 0.0);
}

// ── Roll channel — v4 K_w_roll rate damping (Rule #99/#111 influence) ───────
// k_roll is authored end-to-end (UI FrgGainScheduleCard → frg_params → loader
// → schedule) but was DROPPED by the control law (delta_roll ≡ 0), a live F111
// accepted-dead-data leak. These lock the fix: k_roll now reaches the fin.

TEST(FrgThreeLoop, RollRateDampingConsumesKRoll) {
  // must_change: a non-zero k_roll with a non-zero body roll rate MUST drive
  // a non-zero roll fin. delta_roll = −k_roll·ω_roll = −(4.0)(0.2) = −0.8.
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd; // no cmd for damping
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.2, 0.0, 0.0); // roll rate 0.2
  const FrgThreeLoopGains g{0.0, 0.0, 0.0, 4.0};          // k_roll only
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(f.delta_roll, -0.8);
  EXPECT_NE(f.delta_roll, 0.0); // Rule #99: the authored gain influences
}

TEST(FrgThreeLoop, RollDampingOpposesRate) {
  // Physics: negative rate feedback ⇒ the fin sign OPPOSES the roll rate
  // (stabilising). +roll rate ⇒ negative delta_roll; −roll rate ⇒ positive.
  FrgThreeLoopGains g{0.0, 0.0, 0.0, 2.0};
  FrgGuidanceCmd cmd;
  NavState nav;
  FrgThreeLoop loop_pos;
  nav.omega_body = jihad::gnc::StoredVec3(0.3, 0.0, 0.0);
  EXPECT_LT(loop_pos.compute(cmd, nav, g, 0.01).delta_roll, 0.0);
  FrgThreeLoop loop_neg;
  nav.omega_body = jihad::gnc::StoredVec3(-0.3, 0.0, 0.0);
  EXPECT_GT(loop_neg.compute(cmd, nav, g, 0.01).delta_roll, 0.0);
}

TEST(FrgThreeLoop, RollGainIsolatedFromPitchYaw) {
  // must_not_change: k_roll drives ONLY the roll channel. A roll rate with a
  // roll gain leaves delta_pitch/delta_yaw untouched (no cross-channel leak).
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.5, 0.0, 0.0); // roll only
  const FrgThreeLoopGains g{0.0, 0.0, 0.0, 3.0};          // k_roll only
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(f.delta_pitch, 0.0);
  EXPECT_DOUBLE_EQ(f.delta_yaw, 0.0);
  EXPECT_DOUBLE_EQ(f.delta_roll, -1.5);
}

TEST(FrgThreeLoop, ZeroKRollLeavesRollFinNeutral) {
  // bit-identical-when-off: k_roll = 0 ⇒ delta_roll = 0 EVEN with a roll rate
  // (Rule #20 — the reserve core stays inert until gains are authored).
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(1.0, 0.0, 0.0); // large roll rate
  const FrgThreeLoopGains g{5.0, 5.0, 5.0, 0.0};          // k_roll = 0
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(f.delta_roll, 0.0);
}

// ── Roll-ANGLE PI loop — v4 wings-level regulator (PILOT.CPP:898-906) ────────
// v4's roll channel is PI-on-ANGLE + rate, NOT rate-only: a banked airframe is
// driven back to φ = 0 (du_compensate1 = out_integ_roll + K_p·du_roll,
// subtracted from the fin at l.906). FRG carried only the rate term; the
// FrgRollLoopConfig adds the PI. INACTIVE by default (both PI gains 0) ⇒ rate-
// only, bit-identical (Rule #20). SEMANTIC CORRECTION (Rule #15): v4's Roll_sat
// clamps the ANGLE error (l.901), NOT the fin.

using jihad::gnc_fused::FrgRollLoopConfig;

// Body→NED scalar-first quaternion for a pure bank angle φ (roll about body-x):
// q = (cos(φ/2), sin(φ/2), 0, 0) ⇒ quaternion_to_euler(q).roll == φ.
jihad::gnc::StoredVec4 roll_quat(jihad::Scalar phi_rad) {
  return jihad::gnc::StoredVec4(std::cos(phi_rad / 2.0),
                                std::sin(phi_rad / 2.0), 0.0, 0.0);
}

// A representative active roll loop: q-invariant P gain, floor 1 Pa (so at
// q̄ = 1 the physical k_p equals k_p_qinv exactly), no integral, no clamps.
FrgRollLoopConfig p_only_loop(jihad::Scalar k_p_qinv) {
  FrgRollLoopConfig r;
  r.k_p_qinv = k_p_qinv;
  r.q_floor_pa = 1.0;
  return r;
}

TEST(FrgRollLoop, InactiveIsBitIdenticalRateOnly) {
  // Rule #20: both PI gains 0 ⇒ the roll channel is rate-only, delta_roll =
  // −k_roll·ω_roll EXACTLY, EVEN with a large bank angle (the PI is off).
  FrgThreeLoop loop;
  loop.set_roll_loop(FrgRollLoopConfig{}); // default: inactive
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.5); // 0.5 rad bank — MUST be ignored when off
  nav.omega_body = jihad::gnc::StoredVec3(0.2, 0.0, 0.0);
  const FrgThreeLoopGains g{0.0, 0.0, 0.0, 4.0}; // k_roll only
  const auto f = loop.compute(cmd, nav, g, 0.01, 1.0);
  EXPECT_DOUBLE_EQ(f.delta_roll, -0.8); // −4·0.2; the bank angle had NO effect
}

TEST(FrgRollLoop, ProportionalRestoresWingsLevel) {
  // Physics: a POSITIVE bank φ>0 with the PI loop active ⇒ the roll fin gains
  // a NEGATIVE restoring contribution (−Kp·φ) that opposes the bank (φ→0).
  FrgThreeLoop loop;
  loop.set_roll_loop(p_only_loop(2.0)); // k_p = 2.0 / max(q̄,1)
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.3); // +0.3 rad bank, no rate
  const FrgThreeLoopGains g; // no rate gain — isolate the P term
  const auto f = loop.compute(cmd, nav, g, 0.01, 1.0); // q̄=1 ⇒ k_p=2.0
  EXPECT_NEAR(f.delta_roll, -0.6, 1e-9); // −(2.0·0.3) restoring
  EXPECT_LT(f.delta_roll, 0.0); // opposes the +bank (wings-level restoring)
}

TEST(FrgRollLoop, ProportionalSignOpposesBank) {
  // Negative feedback both ways: −bank ⇒ +fin; +bank ⇒ −fin.
  FrgGuidanceCmd cmd;
  const FrgThreeLoopGains g;
  FrgThreeLoop loop_pos;
  loop_pos.set_roll_loop(p_only_loop(2.0));
  NavState nav_pos;
  nav_pos.quat = roll_quat(0.3);
  EXPECT_LT(loop_pos.compute(cmd, nav_pos, g, 0.01, 1.0).delta_roll, 0.0);
  FrgThreeLoop loop_neg;
  loop_neg.set_roll_loop(p_only_loop(2.0));
  NavState nav_neg;
  nav_neg.quat = roll_quat(-0.3);
  EXPECT_GT(loop_neg.compute(cmd, nav_neg, g, 0.01, 1.0).delta_roll, 0.0);
}

TEST(FrgRollLoop, ProportionalScalesWithBankAngle) {
  // Rule #99: a bigger bank ⇒ a bigger restoring fin (must_change, linear P).
  FrgGuidanceCmd cmd;
  const FrgThreeLoopGains g;
  FrgThreeLoop small;
  small.set_roll_loop(p_only_loop(2.0));
  NavState nav_s;
  nav_s.quat = roll_quat(0.1);
  const double f_small =
      std::fabs(small.compute(cmd, nav_s, g, 0.01, 1.0).delta_roll);
  FrgThreeLoop big;
  big.set_roll_loop(p_only_loop(2.0));
  NavState nav_b;
  nav_b.quat = roll_quat(0.3);
  const double f_big =
      std::fabs(big.compute(cmd, nav_b, g, 0.01, 1.0).delta_roll);
  EXPECT_GT(f_big, f_small);
  EXPECT_NEAR(f_big / f_small, 3.0, 1e-6); // 3× angle ⇒ 3× fin (linear)
}

TEST(FrgRollLoop, IntegralAccumulatesOverTime) {
  // v4 l.900: the integral accumulates the roll ANGLE error over time. A
  // sustained bank drives a growing restoring contribution.
  FrgThreeLoop loop;
  FrgRollLoopConfig r;
  r.k_i_qinv = 5.0; // integral only
  r.q_floor_pa = 1.0;
  loop.set_roll_loop(r);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.2); // sustained +0.2 rad bank
  const FrgThreeLoopGains g;
  loop.compute(cmd, nav, g, 0.0, 1.0); // first tick dt=0 ⇒ integ 0
  const double f1 = loop.compute(cmd, nav, g, 0.1, 1.0).delta_roll;
  EXPECT_NEAR(f1, -0.1, 1e-9); // integ += 5·0.2·0.1 = 0.1 ⇒ −0.1
  const double f2 = loop.compute(cmd, nav, g, 0.1, 1.0).delta_roll;
  EXPECT_NEAR(f2, -0.2, 1e-9); // += another 0.1 ⇒ −0.2 (growing)
  EXPECT_LT(f2, f1);
}

TEST(FrgRollLoop, AngleSatClampsErrorNotFin) {
  // SEMANTIC CORRECTION (Rule #15): v4 Roll_sat clamps the ANGLE error feeding
  // the P term (l.901), NOT the fin. With a small angle_sat, a LARGE bank
  // saturates the P term at Kp·angle_sat (not Kp·φ) — the v4 behaviour FRG
  // lacked when it mis-applied roll_sat to the fin.
  FrgThreeLoop loop;
  FrgRollLoopConfig r;
  r.k_p_qinv = 2.0;
  r.q_floor_pa = 1.0;
  r.angle_sat_bias_rad = 0.1; // clamp the angle error to ±0.1 rad
  loop.set_roll_loop(r);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.5); // 0.5 rad bank, clamped to 0.1 for the P term
  const FrgThreeLoopGains g;
  const auto f = loop.compute(cmd, nav, g, 0.01, 1.0);
  EXPECT_NEAR(f.delta_roll, -0.2, 1e-9); // −2·0.1, NOT −2·0.5 = −1.0
}

TEST(FrgRollLoop, AntiWindupClampsIntegrator) {
  // v4 l.902-903: the roll integrator is anti-windup clamped. A sustained bank
  // cannot wind the integral past integ_limit_rad.
  FrgThreeLoop loop;
  FrgRollLoopConfig r;
  r.k_i_qinv = 50.0; // aggressive integral
  r.q_floor_pa = 1.0;
  r.integ_limit_rad = 0.05; // anti-windup at ±0.05
  loop.set_roll_loop(r);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.3);
  const FrgThreeLoopGains g; // no Kp ⇒ output is the integral term only
  loop.compute(cmd, nav, g, 0.0, 1.0);
  double last = 0.0;
  for (int i = 0; i < 20; ++i) {
    last = loop.compute(cmd, nav, g, 0.1, 1.0).delta_roll;
  }
  EXPECT_NEAR(last, -0.05, 1e-9); // integ clamped to 0.05 ⇒ −0.05
}

TEST(FrgRollLoop, ActiveBypassesLegacyFinClamp) {
  // When the roll loop is ACTIVE, the legacy per-phase fin Roll_sat clamp is
  // bypassed (no double-clamp) — the v4-faithful angle clamp governs instead.
  FrgThreeLoop loop;
  loop.set_roll_loop(p_only_loop(2.0));
  jihad::gnc_fused::FrgSaturationConfig sat;
  sat.roll_sat_bias_rad = 0.05; // a TIGHT fin clamp that WOULD bind if applied
  loop.set_saturation(sat);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.3);
  const FrgThreeLoopGains g;
  const auto f = loop.compute(cmd, nav, g, 0.01, 1.0);
  EXPECT_NEAR(f.delta_roll, -0.6, 1e-9); // −2·0.3, NOT clamped to −0.05
}

TEST(FrgRollLoop, IntegratorResetClearsWindup) {
  // reset_integrators() zeros out_integ_roll (v4 sepflg reset, PILOT.CPP:895).
  FrgThreeLoop loop;
  FrgRollLoopConfig r;
  r.k_i_qinv = 5.0;
  r.q_floor_pa = 1.0;
  loop.set_roll_loop(r);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.quat = roll_quat(0.2);
  const FrgThreeLoopGains g;
  loop.compute(cmd, nav, g, 0.0, 1.0);
  loop.compute(cmd, nav, g, 0.5, 1.0);                // wind up the integrator
  loop.reset_integrators();                           // clear it
  const auto f = loop.compute(cmd, nav, g, 0.0, 1.0); // dt=0 ⇒ no new integ
  EXPECT_DOUBLE_EQ(f.delta_roll, 0.0);                // integrator back to 0
}

TEST(FrgRollLoop, QNormalisedGainDividesByQbar) {
  // v4 K=base/q: the P gain is q-normalised. The SAME bank at higher q̄ ⇒
  // SMALLER physical gain ⇒ smaller fin (loop authority tracks ∝ q̄).
  FrgGuidanceCmd cmd;
  const FrgThreeLoopGains g;
  FrgThreeLoop lo;
  lo.set_roll_loop(p_only_loop(2.0)); // k_p_qinv = 2.0
  NavState nav;
  nav.quat = roll_quat(0.3);
  const double f_lowq = lo.compute(cmd, nav, g, 0.01, 1.0).delta_roll; // q̄=1
  FrgThreeLoop hi;
  hi.set_roll_loop(p_only_loop(2.0));
  const double f_hiq = hi.compute(cmd, nav, g, 0.01, 100.0).delta_roll; // q̄=100
  EXPECT_NEAR(std::fabs(f_hiq), std::fabs(f_lowq) / 100.0, 1e-9);
}

TEST(FrgRollLoop, DeterministicAcrossInstances) {
  // Rule #20: the same input sequence ⇒ the same output on independent
  // instances; interleaving another instance does not leak state.
  FrgGuidanceCmd cmd;
  const FrgThreeLoopGains g{0.0, 0.0, 0.0, 1.0};
  NavState nav;
  nav.quat = roll_quat(0.2);
  nav.omega_body = jihad::gnc::StoredVec3(0.1, 0.0, 0.0);
  NavState other;
  other.quat = roll_quat(-0.5);
  FrgRollLoopConfig r;
  r.k_p_qinv = 2.0;
  r.k_i_qinv = 3.0;
  r.q_floor_pa = 1.0;
  FrgThreeLoop a;
  a.set_roll_loop(r);
  FrgThreeLoop b;
  b.set_roll_loop(r);
  FrgThreeLoop noise;
  noise.set_roll_loop(r);
  a.compute(cmd, nav, g, 0.0, 5.0);
  a.compute(cmd, nav, g, 0.1, 5.0);
  const double a2 = a.compute(cmd, nav, g, 0.1, 5.0).delta_roll;
  b.compute(cmd, nav, g, 0.0, 5.0);
  noise.compute(cmd, other, g, 0.1, 5.0); // interleave — must not perturb b
  b.compute(cmd, nav, g, 0.1, 5.0);
  noise.compute(cmd, other, g, 0.1, 5.0);
  const double b2 = b.compute(cmd, nav, g, 0.1, 5.0).delta_roll;
  EXPECT_DOUBLE_EQ(a2, b2); // interleaving did not perturb b (no state leak)
}

// ── PER-PHASE saturation + anti-windup + coast hold + departure — v4 PILOT
// ──── v4's PER-s_s Teta_sat/Psi_sat/Roll_sat command clamps + out_integ
// anti-windup
// + coast integrator hold + separation reset + departure guard (PILOT.CPP:985-
// 1035). CONTROL-loop hygiene, used EVERY tick in v4. INACTIVE by default
// (empty page ⇒ all limits ≤ 0, Free reset) ⇒ un-clamped loop, bit-identical
// (Rule #20). HONESTY (Rule #108/#109): q̄-slope is authored in Pa (real plant
// q̄, NOT v4's non-ISA q); the residual altitude divergence is a measured,
// declared difference (APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa).

using jihad::gnc_fused::FrgIntegratorReset;
using jihad::gnc_fused::FrgSaturationConfig;
using jihad::gnc_fused::FrgSaturationSchedule;
using jihad::gnc_fused::SixPhase;

TEST(FrgSaturation, InactiveByDefaultBitIdentical) {
  // A default (all-zero, Free) saturation page leaves compute() bit-identical
  // to the never-configured loop — even with a huge command + q̄ (Rule #20).
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 10.0;
  cmd.du_yaw = 10.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(2.0, 0.0, 0.0);
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 3.0};

  FrgThreeLoop off;
  FrgThreeLoop zero;
  zero.set_saturation(FrgSaturationConfig{}); // empty page ⇒ un-clamped
  const auto a = off.compute(cmd, nav, g, 0.1, 50000.0);
  const auto b = zero.compute(cmd, nav, g, 0.1, 50000.0);
  EXPECT_DOUBLE_EQ(a.delta_pitch, b.delta_pitch);
  EXPECT_DOUBLE_EQ(a.delta_yaw, b.delta_yaw);
  EXPECT_DOUBLE_EQ(a.delta_roll, b.delta_roll);
  EXPECT_FALSE(FrgSaturationConfig{}.active());
}

TEST(FrgSaturation, PitchCommandClampScheduledByQbar) {
  // pitch_limit(q̄) = bias + slope·q̄ = 0.1 + 1e-6·50000 = 0.15. A huge du_pitch
  // clamps to 0.15 ⇒ delta_pitch = k_att·0.15 (first tick, no integral/rate).
  FrgSaturationConfig s;
  s.cmd_pitch_bias_rad = 0.1;
  s.cmd_pitch_slope_rad_per_pa = 1e-6;
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 10.0; // ≫ limit
  NavState nav;
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 0.0}; // k_att only
  const auto f = loop.compute(cmd, nav, g, 0.0, 50000.0);
  EXPECT_NEAR(f.delta_pitch, 0.15, 1e-12);
}

TEST(FrgSaturation, YawCommandClampIndependentOfPitch) {
  // Pitch and yaw carry SEPARATE per-phase limits (v4 Teta_sat vs Psi_sat).
  // Only yaw is clamped here (0.08); pitch has no limit ⇒ passes through.
  FrgSaturationConfig s;
  s.cmd_yaw_bias_rad = 0.08;
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 10.0; // no pitch clamp ⇒ full command
  cmd.du_yaw = 10.0;   // clamps to 0.08
  NavState nav;
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 0.0}; // k_att only
  const auto f = loop.compute(cmd, nav, g, 0.0, 50000.0);
  EXPECT_NEAR(f.delta_yaw, 0.08, 1e-12);
  EXPECT_NEAR(f.delta_pitch, 10.0, 1e-12); // un-clamped
}

TEST(FrgSaturation, CommandWithinLimitUnchanged) {
  // A command below the clamp passes through untouched.
  FrgSaturationConfig s;
  s.cmd_pitch_bias_rad = 1.0; // generous limit
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 0.3;
  NavState nav;
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 0.0};
  EXPECT_NEAR(loop.compute(cmd, nav, g, 0.0, 50000.0).delta_pitch, 0.3, 1e-12);
}

TEST(FrgSaturation, LowQBoostShrinksPitchClamp) {
  // v4 low-q̄ boost (q<10 && !pik_q ⇒ 0.1·Teta_sat): below cmd_lowq_qbar_pa the
  // pitch clamp is multiplied by cmd_lowq_pitch_mult. Above it, full clamp.
  FrgSaturationConfig s;
  s.cmd_pitch_bias_rad = 0.12;
  s.cmd_pitch_slope_rad_per_pa = 3.2e-6;
  s.cmd_lowq_qbar_pa = 100000.0;
  s.cmd_lowq_pitch_mult = 0.1;
  // q̄ = 50 kPa (< threshold): (0.12 + 3.2e-6·50000)·0.1 = 0.28·0.1 = 0.028.
  EXPECT_NEAR(s.pitch_limit(50000.0), 0.028, 1e-12);
  // q̄ = 200 kPa (> threshold): 0.12 + 3.2e-6·200000 = 0.76 (no shrink).
  EXPECT_NEAR(s.pitch_limit(200000.0), 0.76, 1e-12);
  // Yaw is NOT shrunk by the low-q̄ regime (v4 Psi_sat has no low-q̄ branch).
  s.cmd_yaw_bias_rad = 0.12;
  s.cmd_yaw_slope_rad_per_pa = 3.2e-6;
  EXPECT_NEAR(s.yaw_limit(50000.0), 0.28, 1e-12); // full, not shrunk
}

TEST(FrgSaturation, IntegratorAntiWindupClamps) {
  // integ_pitch_limit = 0.2: k_int·du·dt = 5·1·0.1 = 0.5 accumulates but the
  // anti-windup clamps out_integ to 0.2 ⇒ delta_pitch = 0.2 (k_att/k_rate 0).
  FrgSaturationConfig s;
  s.integ_pitch_limit = 0.2;
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 0.0, 5.0, 0.0}; // integral only
  loop.compute(cmd, nav, g, 0.0, 50000.0);       // first tick dt=0
  const auto f = loop.compute(cmd, nav, g, 0.1, 50000.0);
  EXPECT_NEAR(f.delta_pitch, 0.2, 1e-12); // clamped, not 0.5
}

TEST(FrgSaturation, LowQBoostTightensPitchAntiWindup) {
  // Inside the low-q̄ regime the pitch anti-windup uses integ_pitch_lowq_limit
  // (v4 0.05); outside it uses integ_pitch_limit (v4 0.15). Yaw is unaffected.
  FrgSaturationConfig s;
  s.integ_pitch_limit = 0.15;
  s.integ_pitch_lowq_limit = 0.05;
  s.cmd_lowq_qbar_pa = 100000.0;
  EXPECT_NEAR(s.pitch_integ_limit(50000.0), 0.05, 1e-12);  // low-q̄
  EXPECT_NEAR(s.pitch_integ_limit(200000.0), 0.15, 1e-12); // high-q̄
}

TEST(FrgSaturation, YawAntiWindupClamps) {
  // integ_yaw_limit clamps the yaw accumulator independently of pitch.
  FrgSaturationConfig s;
  s.integ_yaw_limit = 0.0835;
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_yaw = 1.0;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 0.0, 5.0, 0.0}; // integral only
  loop.compute(cmd, nav, g, 0.0, 50000.0);       // seed dt=0
  const auto f = loop.compute(cmd, nav, g, 0.1, 50000.0);
  EXPECT_NEAR(f.delta_yaw, 0.0835, 1e-12); // clamped, not 0.5
}

TEST(FrgSaturation, M397YawAntiWindupTracksScheduledIntegralGain) {
  // M397 PILOT.CPP:923 applies 0.3/(K_i_integ_acc+0.0001), so changing the
  // active yaw integral gain must also change the accumulator authority.
  FrgSaturationConfig s;
  s.integ_yaw_gain_reciprocal_numerator = 0.3;
  s.integ_yaw_gain_reciprocal_bias = 0.0001;
  EXPECT_NEAR(s.yaw_integ_limit(2.9999), 0.1, 1e-12);
  EXPECT_NEAR(s.yaw_integ_limit(0.9999), 0.3, 1e-12);

  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  cmd.du_yaw = 10.0;
  NavState nav;
  FrgThreeLoopGains g{0.0, 0.0, 0.0, 0.0};
  g.split_axes = true;
  g.k_int_yaw = 2.9999;
  loop.compute(cmd, nav, g, 0.0, 50000.0);
  const auto f = loop.compute(cmd, nav, g, 0.1, 50000.0);
  EXPECT_NEAR(f.delta_yaw, 0.1, 1e-12);
}

TEST(FrgSaturation, RollClampScheduledByQbar) {
  // roll_limit(q̄) = 0.05 + 1e-6·50000 = 0.1 (< cap 0.3). A huge roll rate ⇒
  // delta_roll = −k_roll·ω clamps to −0.1.
  FrgSaturationConfig s;
  s.roll_sat_bias_rad = 0.05;
  s.roll_sat_slope_rad_per_pa = 1e-6;
  s.roll_sat_cap_rad = 0.3;
  FrgThreeLoop loop;
  loop.set_saturation(s);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.5, 0.0, 0.0); // big roll rate
  const FrgThreeLoopGains g{0.0, 0.0, 0.0, 10.0};         // −10·0.5 = −5
  EXPECT_NEAR(loop.compute(cmd, nav, g, 0.01, 50000.0).delta_roll, -0.1, 1e-12);
}

TEST(FrgSaturation, RollCapCapsHighQbar) {
  // At very high q̄ the linear schedule (0.05 + 1e-6·q̄) exceeds the cap 0.3,
  // so the clamp saturates at the cap.
  FrgSaturationConfig s;
  s.roll_sat_bias_rad = 0.05;
  s.roll_sat_slope_rad_per_pa = 1e-6;
  s.roll_sat_cap_rad = 0.3;
  EXPECT_NEAR(s.roll_limit(1.0e6), 0.3, 1e-12);   // 1.05 → capped 0.3
  EXPECT_NEAR(s.roll_limit(50000.0), 0.1, 1e-12); // below cap ⇒ linear
}

TEST(FrgSaturation, HoldZeroDisablesIntegralWhileCoasting) {
  // v4 coast (s_s 3/5) zeros out_integ every tick ⇒ the integral never
  // accumulates past a single step. Free integrates normally. Same input,
  // two ticks: Free doubles (0.5→1.0), HoldZero stays at 0.5.
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 0.0, 5.0, 0.0}; // integral only

  FrgSaturationConfig free_page; // Free (default)
  FrgThreeLoop freeloop;
  freeloop.set_saturation(free_page);
  freeloop.compute(cmd, nav, g, 0.1, 0.0);                     // integ 0.5
  const auto free_2 = freeloop.compute(cmd, nav, g, 0.1, 0.0); // 1.0
  EXPECT_NEAR(free_2.delta_pitch, 1.0, 1e-12);

  FrgSaturationConfig hold_page;
  hold_page.integ_reset = FrgIntegratorReset::HoldZero;
  FrgThreeLoop holdloop;
  holdloop.set_saturation(hold_page);
  holdloop.compute(cmd, nav, g, 0.1, 0.0);                     // zero → 0.5
  const auto hold_2 = holdloop.compute(cmd, nav, g, 0.1, 0.0); // zero → 0.5
  EXPECT_NEAR(hold_2.delta_pitch, 0.5, 1e-12);
  EXPECT_TRUE(hold_page.active()); // HoldZero alone makes the page active
}

TEST(FrgSaturation, ResetIntegratorsReSeeds) {
  // reset_integrators() zeros the accumulator ⇒ the next tick re-seeds from 0
  // (v4 launch/separation resets). The rate-filter memory is untouched.
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 0.0, 5.0, 0.0};
  loop.compute(cmd, nav, g, 0.0, 0.0);                    // seed dt=0
  const auto first = loop.compute(cmd, nav, g, 0.1, 0.0); // integ 0.5
  loop.reset_integrators();
  const auto after = loop.compute(cmd, nav, g, 0.1, 0.0); // re-seed → 0.5
  EXPECT_DOUBLE_EQ(after.delta_pitch, first.delta_pitch);
}

TEST(FrgSaturation, DepartureProtectionZerosOutputs) {
  // v4 departure guard (|Wx_filter|>90°/s && |delac|>14° ⇒ zero all fins).
  // roll rate 2 rad/s > 1.5708; delta_roll = −k_roll·2 = −2 rad, |−2|>0.2443
  // ⇒ trip ⇒ pitch/yaw/roll all zeroed.
  FrgThreeLoop loop;
  loop.set_departure_protection(1.5708, 0.2443);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(2.0, 0.0, 0.0); // departed roll
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 1.0};          // k_att + k_roll
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(f.delta_pitch, 0.0);
  EXPECT_DOUBLE_EQ(f.delta_yaw, 0.0);
  EXPECT_DOUBLE_EQ(f.delta_roll, 0.0);
}

TEST(FrgSaturation, DepartureProtectionExcludesBallisticNoRollFin) {
  // Ballistic commands no roll fin (k_roll = 0 ⇒ δ_roll = 0), so even a huge
  // roll rate never trips the guard (|δ_roll| = 0 < 0.2443) — matching v4's
  // explicit s_s != 4 exclusion. Outputs are preserved.
  FrgThreeLoop loop;
  loop.set_departure_protection(1.5708, 0.2443);
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(5.0, 0.0, 0.0); // huge roll rate
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 0.0}; // k_roll = 0 (ballistic)
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_NEAR(f.delta_pitch, 1.0, 1e-12); // k_att·1, not zeroed
  EXPECT_DOUBLE_EQ(f.delta_roll, 0.0);
}

TEST(FrgSaturation, DepartureProtectionOffByDefaultBitIdentical) {
  // With no departure thresholds set (both ≤ 0), a huge roll rate leaves the
  // outputs un-touched (bit-identical, Rule #20).
  FrgThreeLoop off;
  FrgThreeLoop guard; // never armed
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(3.0, 0.0, 0.0);
  const FrgThreeLoopGains g{1.0, 0.0, 0.0, 1.0};
  const auto a = off.compute(cmd, nav, g, 0.01);
  const auto b = guard.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(a.delta_pitch, b.delta_pitch);
  EXPECT_DOUBLE_EQ(a.delta_roll, b.delta_roll);
}

TEST(FrgSaturationSchedule, ResolvesPerPhasePageAndActivity) {
  // The six-page schedule indexes by SixPhase; an all-default schedule is
  // INACTIVE, and setting any page's clamp makes it active.
  FrgSaturationSchedule sched;
  EXPECT_FALSE(sched.active());
  sched.page(SixPhase::Boost1).cmd_pitch_bias_rad = 0.12;
  EXPECT_TRUE(sched.active());
  EXPECT_NEAR(sched.page(SixPhase::Boost1).cmd_pitch_bias_rad, 0.12, 1e-12);
  EXPECT_FALSE(sched.page(SixPhase::Terminal).active()); // untouched page
}

TEST(FrgSaturation, QbarDivergenceMeasured) {
  // Rule #109 (Approximation-Budget Validation) for APPROXIMATION_REGISTRY::
  // frg-saturation-qbar-v4-vs-isa. v4 PILOT.CPP:159 DynPress uses a NON-ISA
  // density law:
  //   q_v4 = V² / 2^(13.995 + h·1.45e-4)      [v4 internal units]
  // The raj per-phase clamp slopes were converted to the plant's REAL q̄ (Pa)
  // via a sea-level-calibrated ×1e-4 factor, so q_v4·1e4 == q̄_ISA EXACTLY at
  // h=0 — the implied v4 density there is ρ_v4(0) = 2e4/2^13.995 = 1.2249 ≈
  // 1.225 kg/m³. Because v4's law is not ISA, that implied ρ diverges from the
  // plant's real us_std_1976 density with altitude. Rule #108 MANDATES
  // scheduling against the plant's true q̄, so this divergence is INTENTIONAL
  // and correct: bit-exact-v4-AT-ALTITUDE is explicitly NOT a goal. This test
  // MEASURES the divergence (not claims it) so any deviation from a v4 golden
  // at altitude is a declared, quantified fact — not a hidden bug (Rule #38).
  const auto rho_v4 = [](double h) {
    return (2.0e4 / std::pow(2.0, 13.995)) * std::pow(2.0, -1.45e-4 * h);
  };
  const auto divergence_pct = [&](double h) {
    const double truth = jihad::dynamics::us_std_1976_density_kg_m3(h);
    return 100.0 * std::abs(rho_v4(h) - truth) / truth;
  };

  // (1) Sea-level calibration anchor — the ×1e-4 conversion is exact at h=0.
  EXPECT_LT(divergence_pct(0.0), 0.1);

  // (2) Operational band [0, 10 km] — where EVERY q̄-scheduled clamp actually
  //     bites: boost burns 0–~10 km; terminal descends into thick air; the
  //     coast clamps (midcourse-asc / descent-low-q) are FIXED ±5° with NO q̄
  //     term (zero divergence by construction); the ballistic page is omitted.
  //     Across this band the ISA-vs-v4 density gap stays within the declared
  //     10 % budget (measured max ≈ 8.4 % at 10 km).
  for (double h = 0.0; h <= 10000.0; h += 500.0) {
    EXPECT_LT(divergence_pct(h), 10.0) << "boost-band h=" << h << " m";
  }

  // (3) Above the operational band the divergence is LARGE (v4's non-ISA law
  //     decays far slower than the ISA table). Asserted so the test would CATCH
  //     any future claim of bit-exact-v4 at altitude (Rule #38 — the divergence
  //     is proven real and quantified, never silently absorbed).
  EXPECT_GT(divergence_pct(20000.0), 50.0);
}

// ── Body-rate EMA filter — v4 Wx/Wy/Wz_filter (PILOT.CPP:805-807)
// ───────────── A first-order low-pass on the measured body rates BEFORE the
// rate-feedback term. PASSTHROUGH by default (alpha = 1) ⇒ bit-identical raw
// feedback (Rule #20). alpha ∈ (0,1) smooths (EMA); invalid ⇒ passthrough (Rule
// #12). HONESTY: v4 phase-schedules these coefficients + uses a 2nd-order
// terminal lead — this single per-axis EMA is a declared simplification (Rule
// #34/#36).

TEST(FrgRateFilter, InactiveByDefaultIsRawPassthrough) {
  // No set_rate_filter ever called ⇒ the raw rate feeds back exactly
  // (delta_pitch = −k_rate·ω_raw), the filter block skipped entirely.
  FrgThreeLoop loop;
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.4, 0.0);
  const FrgThreeLoopGains g{0.0, 3.0, 0.0, 0.0}; // k_rate only
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -3.0 * 0.4);
}

TEST(FrgRateFilter, AlphaOneIsPassthrough) {
  // Explicit alpha = 1 on every axis ⇒ no smoothing (bit-identical to raw).
  FrgThreeLoop loop;
  loop.set_rate_filter(FrgRateFilterConfig{1.0, 1.0, 1.0});
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.4, 0.0);
  const FrgThreeLoopGains g{0.0, 3.0, 0.0, 0.0};
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -3.0 * 0.4);
}

TEST(FrgRateFilter, FirstTickSeedsToRawNoLagTransient) {
  // Even with heavy smoothing (alpha = 0.1), the FIRST filtered sample equals
  // raw (seeded) ⇒ no start-up transient from a zero initial state.
  FrgThreeLoop loop;
  loop.set_rate_filter(FrgRateFilterConfig{1.0, 0.1, 1.0});
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.4, 0.0);
  const FrgThreeLoopGains g{0.0, 3.0, 0.0, 0.0};
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -3.0 * 0.4);
}

TEST(FrgRateFilter, ZeroStateFirstTickMatchesRajLaunchGateMemory) {
  // Active Raj code returns before PILOT.CPP:813-815 while held, so the
  // zero-valued Wz_filter global reaches the first released EMA update:
  // Wz_filter = (raw + 3*0)/4.
  FrgThreeLoop loop;
  FrgRateFilterConfig filter;
  filter.alpha_pitch = 0.25;
  filter.initial_state = FrgRateFilterInitialState::ZeroState;
  loop.set_rate_filter(filter);
  FrgGuidanceCmd cmd;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.4, 0.0);
  const FrgThreeLoopGains g{0.0, 3.0, 0.0, 0.0};
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch,
                   -3.0 * (0.25 * 0.4));
}

TEST(FrgRateFilter, SmoothsChangingRateWithLag) {
  // k_rate = 1 ⇒ delta_pitch = −filtered. EMA a = 0.5:
  //   tick1 raw 0.0 → filt 0.0; tick2 raw 0.2 → 0.5·0.2+0.5·0.0 = 0.10 (LAG,
  //   not 0.2); tick3 raw 0.2 → 0.5·0.2+0.5·0.10 = 0.15.
  FrgThreeLoop loop;
  loop.set_rate_filter(FrgRateFilterConfig{1.0, 0.5, 1.0});
  FrgGuidanceCmd cmd;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 1.0, 0.0, 0.0};
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.0, 0.0);
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, 0.0);
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.2, 0.0);
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -0.10);
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -0.15);
}

TEST(FrgRateFilter, PerAxisIndependentPitchFilteredYawRaw) {
  // alpha_pitch = 0.5 (smooth), alpha_yaw = 1 (passthrough): after a common
  // step, pitch lags (0.10) while yaw tracks raw (0.20) on the same tick.
  FrgThreeLoop loop;
  loop.set_rate_filter(FrgRateFilterConfig{1.0, 0.5, 1.0});
  FrgGuidanceCmd cmd;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 1.0, 0.0, 0.0};
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.0, 0.0);
  loop.compute(cmd, nav, g, 0.01); // seed both to 0
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.2, 0.2);
  const auto f = loop.compute(cmd, nav, g, 0.01);
  EXPECT_DOUBLE_EQ(f.delta_pitch, -0.10); // filtered (lag)
  EXPECT_DOUBLE_EQ(f.delta_yaw, -0.20);   // raw (passthrough)
}

TEST(FrgRateFilter, InvalidAlphaIsPassthrough) {
  // alpha ≤ 0, ≥ 1, or NaN ⇒ passthrough (fail-safe, Rule #12) — a mis-authored
  // value never freezes (a=0) or amplifies the loop.
  const double bad[] = {0.0, -0.5, 1.0, 2.0,
                        std::numeric_limits<double>::quiet_NaN()};
  for (double a : bad) {
    FrgThreeLoop loop;
    loop.set_rate_filter(FrgRateFilterConfig{1.0, a, 1.0});
    FrgGuidanceCmd cmd;
    NavState nav;
    nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.3, 0.0);
    const FrgThreeLoopGains g{0.0, 2.0, 0.0, 0.0};
    EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch, -2.0 * 0.3);
  }
}

TEST(FrgRateFilter, ResetReseedsFilter) {
  // reset() clears the filter memory ⇒ the next tick RE-SEEDS to raw (no lag
  // from stale pre-reset state).
  FrgThreeLoop loop;
  loop.set_rate_filter(FrgRateFilterConfig{1.0, 0.5, 1.0});
  FrgGuidanceCmd cmd;
  NavState nav;
  const FrgThreeLoopGains g{0.0, 1.0, 0.0, 0.0};
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.0, 0.0);
  loop.compute(cmd, nav, g, 0.01); // seed 0
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 0.2, 0.0);
  loop.compute(cmd, nav, g, 0.01); // filtered 0.10
  loop.reset();
  EXPECT_DOUBLE_EQ(loop.compute(cmd, nav, g, 0.01).delta_pitch,
                   -0.2); // re-seeded
}

TEST(FrgRateFilter, PassthroughBitIdenticalToNoFilterOverSequence) {
  // A passthrough (alpha = 1) loop and a never-configured loop produce
  // bit-identical output across a full multi-channel rate sequence with all
  // gains active (Rule #20 — the opt-in filter is truly inert when off).
  FrgThreeLoop off; // default, no filter
  FrgThreeLoop pass;
  pass.set_rate_filter(FrgRateFilterConfig{1.0, 1.0, 1.0});
  FrgGuidanceCmd cmd;
  cmd.du_pitch = 0.3;
  cmd.du_yaw = -0.2;
  const FrgThreeLoopGains g{2.0, 3.0, 1.0, 1.5};
  NavState nav;
  const double seq[] = {0.05, -0.1, 0.2, 0.0, 0.15};
  for (double w : seq) {
    nav.omega_body = jihad::gnc::StoredVec3(w, w * 0.5, -w);
    const auto a = off.compute(cmd, nav, g, 0.01);
    const auto b = pass.compute(cmd, nav, g, 0.01);
    EXPECT_DOUBLE_EQ(a.delta_pitch, b.delta_pitch);
    EXPECT_DOUBLE_EQ(a.delta_yaw, b.delta_yaw);
    EXPECT_DOUBLE_EQ(a.delta_roll, b.delta_roll);
  }
}

// ── Acceleration (outer) loop — v4 Azb/Ayb_filter (PILOT.CPP:851-853 filter +
// GUIDANCE.cpp:971-972 closure) ──────────────────────────────────────────────
// The accelerometer feedback of the three-loop autopilot: low-pass the measured
// body load factor and SUBTRACT it from the terminal PN accel command. OPEN
// loop by default (gain = 0) ⇒ command passes through (bit-identical, Rule
// #20). Pitch load factor = −accel_body(2)/g (= +1 g at level, matching
// ac_pitch); yaw = accel_body(1)/g. Bank rotation operates on these semantic
// modern channels, not on v4's differently ordered raw array indices.

using jihad::gnc_fused::frg_accel_feedback_stage;
using jihad::gnc_fused::FrgAccelFeedback;
using jihad::gnc_fused::FrgAccelFeedbackConfig;
using jihad::gnc_fused::FrgAccelFeedbackOutputSemantics;
using jihad::gnc_fused::FrgAccelFeedbackState;
using jihad::gnc_fused::FrgGuidance; // (also re-declared in the PN section)

namespace {
constexpr double kAccelG = 9.80665;
// A nav carrying a sensed specific force (body z-down). ax fwd, ay right, az
// down; at rest level az = −g ⇒ +1 g pitch load factor.
NavState accel_nav(double ay, double az, bool has = true) {
  NavState nav;
  nav.accel_body = jihad::gnc::StoredVec3(0.0, ay, az);
  nav.has_accel_body = has;
  return nav;
}
// Local target helper (make_target is defined later in the terminal PN
// section).
jihad::gnc::TargetState accel_target(double n, double e, double d) {
  jihad::gnc::TargetState t;
  t.pos_ned_launch = jihad::gnc::StoredVec3(n, e, d);
  t.has_pos_ned_launch = true;
  return t;
}
} // namespace

TEST(FrgAccelFeedback, InactiveByDefaultIsZeroStateUntouched) {
  FrgAccelFeedbackConfig cfg; // gain = 0 ⇒ OPEN loop
  FrgAccelFeedbackState st;
  const auto fb = frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG));
  EXPECT_DOUBLE_EQ(fb.pitch, 0.0);
  EXPECT_DOUBLE_EQ(fb.yaw, 0.0);
  // Inactive path must not touch the caller-owned filter (Rule #20).
  EXPECT_DOUBLE_EQ(st.n_pitch_filter, 0.0);
  EXPECT_DOUBLE_EQ(st.n_yaw_filter, 0.0);
}

TEST(FrgAccelFeedback, NoAccelBodyIsZero) {
  FrgAccelFeedbackConfig cfg{1.0, 1.0}; // active, but no sensor
  FrgAccelFeedbackState st;
  const auto fb = frg_accel_feedback_stage(
      cfg, st, accel_nav(0.0, -kAccelG, /*has=*/false));
  EXPECT_DOUBLE_EQ(fb.pitch, 0.0);
  EXPECT_DOUBLE_EQ(fb.yaw, 0.0);
}

TEST(FrgAccelFeedback, LevelFlightUnityPitchLoadFactor) {
  // accel_body = (0,0,−g) ⇒ n_pitch = +1 g, n_yaw = 0. alpha = 1 ⇒ no lag.
  FrgAccelFeedbackConfig cfg{1.0, 1.0};
  FrgAccelFeedbackState st;
  const auto fb = frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG));
  EXPECT_NEAR(fb.pitch, 1.0, 1e-12);
  EXPECT_NEAR(fb.yaw, 0.0, 1e-12);
}

TEST(FrgAccelFeedback, PullUpIncreasesPitchLoadFactor) {
  // A 2 g pull-up (more upward accel ⇒ more negative specific-force z) ⇒
  // n_pitch = +2 g.
  FrgAccelFeedbackConfig cfg{1.0, 1.0};
  FrgAccelFeedbackState st;
  const auto fb =
      frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -2.0 * kAccelG));
  EXPECT_NEAR(fb.pitch, 2.0, 1e-12);
}

TEST(FrgAccelFeedback, YawLoadFactorFromBodyY) {
  // Lateral specific force +g on body-Y ⇒ n_yaw = +1 g.
  FrgAccelFeedbackConfig cfg{1.0, 1.0};
  FrgAccelFeedbackState st;
  const auto fb =
      frg_accel_feedback_stage(cfg, st, accel_nav(kAccelG, -kAccelG));
  EXPECT_NEAR(fb.yaw, 1.0, 1e-12);
  EXPECT_NEAR(fb.pitch, 1.0, 1e-12);
}

TEST(FrgAccelFeedback, BankRotationPreservesModernPitchYawSemantics) {
  FrgAccelFeedbackConfig cfg{1.0, 1.0};
  cfg.rotate_by_bank = true;

  // A pure +pitch-plane load is body -Z in the modern x-forward/y-right/
  // z-down convention. At zero bank it must remain pitch, never yaw.
  NavState level = accel_nav(0.0, -kAccelG);
  level.quat = roll_quat(0.0);
  FrgAccelFeedbackState level_state;
  const auto at_zero = frg_accel_feedback_stage(cfg, level_state, level);
  EXPECT_NEAR(at_zero.pitch, 1.0, 1e-12);
  EXPECT_NEAR(at_zero.yaw, 0.0, 1e-12);

  NavState positive = accel_nav(0.0, -kAccelG);
  positive.quat = roll_quat(1.5707963267948966);
  FrgAccelFeedbackState positive_state;
  const auto at_positive =
      frg_accel_feedback_stage(cfg, positive_state, positive);
  EXPECT_NEAR(at_positive.pitch, 0.0, 1e-12);
  EXPECT_NEAR(at_positive.yaw, 1.0, 1e-12);

  NavState negative = accel_nav(0.0, -kAccelG);
  negative.quat = roll_quat(-1.5707963267948966);
  FrgAccelFeedbackState negative_state;
  const auto at_negative =
      frg_accel_feedback_stage(cfg, negative_state, negative);
  EXPECT_NEAR(at_negative.pitch, 0.0, 1e-12);
  EXPECT_NEAR(at_negative.yaw, -1.0, 1e-12);
}

TEST(FrgAccelFeedback, EmaConvergesFromZero) {
  // alpha = 0.25, level (n_pitch = 1): starts at 0 and converges (v4 starts
  // Azb_filter at 0 and ramps). tick1 = 0.25; tick2 = 0.25+0.75·0.25 = 0.4375.
  FrgAccelFeedbackConfig cfg{0.25, 1.0};
  FrgAccelFeedbackState st;
  EXPECT_NEAR(frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG)).pitch,
              0.25, 1e-12);
  EXPECT_NEAR(frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG)).pitch,
              0.4375, 1e-12);
}

TEST(FrgAccelFeedback, PreviousBoundaryMatchesRajGuidanceThenPilotOrder) {
  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 0.25;
  cfg.gain = 1.0;
  cfg.output_semantics =
      FrgAccelFeedbackOutputSemantics::RecoveredPreviousBoundary;
  FrgAccelFeedbackState state;
  NavState nav;
  nav.has_accel_body = true;
  nav.accel_body = jihad::gnc::StoredVec3(0.0, kAccelG, -kAccelG);

  const auto first = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(first.pitch, 0.0);
  EXPECT_DOUBLE_EQ(first.yaw, 0.0);
  EXPECT_DOUBLE_EQ(state.n_pitch_filter, 0.25);
  EXPECT_DOUBLE_EQ(state.n_yaw_filter, 0.25);

  const auto second = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(second.pitch, 0.25);
  EXPECT_DOUBLE_EQ(second.yaw, 0.25);
  EXPECT_DOUBLE_EQ(state.n_pitch_filter, 0.4375);
  EXPECT_DOUBLE_EQ(state.n_yaw_filter, 0.4375);
}

TEST(FrgAccelFeedback, RecoveredFilterTracksWhilePhaseAuthorityIsOpen) {
  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 0.25;
  cfg.gain = 0.0;
  cfg.output_semantics =
      FrgAccelFeedbackOutputSemantics::RecoveredPreviousBoundary;
  FrgAccelFeedbackState state;
  const NavState nav = accel_nav(kAccelG, -kAccelG);

  const auto open = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(open.pitch, 0.0);
  EXPECT_DOUBLE_EQ(open.yaw, 0.0);
  EXPECT_DOUBLE_EQ(state.n_pitch_filter, 0.25);
  EXPECT_DOUBLE_EQ(state.n_yaw_filter, 0.25);

  cfg.gain = 1.0;
  const auto active = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(active.pitch, 0.25);
  EXPECT_DOUBLE_EQ(active.yaw, 0.25);
}

TEST(FrgAccelFeedback, LatchedPlantSampleUpdatesAndReturnsCurrentMemory) {
  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 0.25;
  cfg.gain = 1.0;
  cfg.output_semantics =
      FrgAccelFeedbackOutputSemantics::LatchedPreviousPlantBoundary;
  FrgAccelFeedbackState state;
  const NavState nav = accel_nav(kAccelG, -kAccelG);

  const auto first = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(first.pitch, 0.25);
  EXPECT_DOUBLE_EQ(first.yaw, 0.25);
  const auto second = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(second.pitch, 0.4375);
  EXPECT_DOUBLE_EQ(second.yaw, 0.4375);
}

TEST(FrgAccelFeedback, UsesAuthoredSpecificForceNormalization) {
  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 1.0;
  cfg.gain = 1.0;
  cfg.normalization_gravity_mps2 = 9.81;
  FrgAccelFeedbackState state;

  const auto feedback =
      frg_accel_feedback_stage(cfg, state, accel_nav(9.81, -9.81));
  EXPECT_DOUBLE_EQ(feedback.pitch, 1.0);
  EXPECT_DOUBLE_EQ(feedback.yaw, 1.0);
}

TEST(FrgAccelFeedback, LatchedPlantFilterTracksWhilePhaseAuthorityIsOpen) {
  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 0.25;
  cfg.gain = 0.0;
  cfg.output_semantics =
      FrgAccelFeedbackOutputSemantics::LatchedPreviousPlantBoundary;
  FrgAccelFeedbackState state;
  const NavState nav = accel_nav(kAccelG, -kAccelG);

  const auto open = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(open.pitch, 0.0);
  EXPECT_DOUBLE_EQ(open.yaw, 0.0);
  EXPECT_DOUBLE_EQ(state.n_pitch_filter, 0.25);
  EXPECT_DOUBLE_EQ(state.n_yaw_filter, 0.25);

  cfg.gain = 1.0;
  const auto active = frg_accel_feedback_stage(cfg, state, nav);
  EXPECT_DOUBLE_EQ(active.pitch, 0.4375);
  EXPECT_DOUBLE_EQ(active.yaw, 0.4375);
}

TEST(FrgAccelFeedback, DispatcherSuppressesPreReleaseLatchedSampleOnce) {
  jihad::gnc_fused::FrgTerminalConfig terminal;
  terminal.N = 4.0;
  terminal.tau_pn_s = 10.0;
  terminal.accel_limit_g = 35.0;
  const auto target = accel_target(3000.0, 0.0, 800.0);
  NavState nav = accel_nav(0.0, -kAccelG);
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0);

  FrgAccelFeedbackConfig cfg;
  cfg.alpha = 0.25;
  cfg.gain = 1.0;
  cfg.output_semantics =
      FrgAccelFeedbackOutputSemantics::LatchedPreviousPlantBoundary;
  FrgGuidance guidance;
  guidance.set_terminal_config(terminal);
  guidance.set_accel_feedback(cfg);

  guidance.stage(
      SixPhase::Terminal, nav, target, 0.0, false,
      jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight, true);
  const auto release_feedback = guidance.diagnostics().accel_feedback_pitch_g;
  guidance.stage(SixPhase::Terminal, nav, target);
  const auto after_release_feedback =
      guidance.diagnostics().accel_feedback_pitch_g;

  EXPECT_DOUBLE_EQ(release_feedback, 0.0);
  EXPECT_DOUBLE_EQ(after_release_feedback, 0.25);
}

TEST(FrgAccelFeedback, DispatcherCarriesRecoveredFilterAcrossOpenCoast) {
  jihad::gnc_fused::FrgTerminalConfig terminal;
  terminal.N = 4.0;
  terminal.tau_pn_s = 10.0;
  terminal.accel_limit_g = 35.0;
  const auto target = accel_target(3000.0, 0.0, 800.0);
  NavState nav = accel_nav(0.0, -kAccelG);
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0);

  FrgAccelFeedbackConfig open;
  open.alpha = 0.25;
  open.gain = 0.0;
  open.output_semantics =
      FrgAccelFeedbackOutputSemantics::RecoveredPreviousBoundary;
  FrgGuidance tracked;
  tracked.set_terminal_config(terminal);
  tracked.set_accel_feedback(open);
  tracked.stage(SixPhase::MidcourseAsc, nav, std::nullopt);

  FrgAccelFeedbackConfig active = open;
  active.gain = 1.0;
  tracked.set_accel_feedback(active);
  const auto tracked_terminal = tracked.stage(SixPhase::Terminal, nav, target);

  FrgGuidance fresh;
  fresh.set_terminal_config(terminal);
  fresh.set_accel_feedback(active);
  const auto fresh_terminal = fresh.stage(SixPhase::Terminal, nav, target);

  EXPECT_NEAR(tracked_terminal.du_pitch, fresh_terminal.du_pitch - 0.25, 1e-12);
}

TEST(FrgAccelFeedback, GainScalesOutput) {
  // gain = 0.5, level ⇒ feedback = 0.5·1 = 0.5 (loop authority scaled).
  FrgAccelFeedbackConfig cfg{1.0, 0.5};
  FrgAccelFeedbackState st;
  EXPECT_NEAR(frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG)).pitch,
              0.5, 1e-12);
}

TEST(FrgAccelFeedback, InvalidAlphaIsRaw) {
  // alpha ≤ 0, > 1, or NaN ⇒ raw (a = 1, Rule #12) — never freezes/amplifies.
  const double bad[] = {0.0, -0.5, 2.0,
                        std::numeric_limits<double>::quiet_NaN()};
  for (double a : bad) {
    FrgAccelFeedbackConfig cfg{a, 1.0};
    FrgAccelFeedbackState st;
    EXPECT_NEAR(
        frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG)).pitch, 1.0,
        1e-12);
  }
}

TEST(FrgAccelFeedback, NaNSampleHoldsFilter) {
  // A finite sample seeds the filter; a following NaN specific force HOLDS it
  // (never poisons the memory, Rule #12).
  FrgAccelFeedbackConfig cfg{0.5, 1.0};
  FrgAccelFeedbackState st;
  frg_accel_feedback_stage(cfg, st, accel_nav(0.0, -kAccelG)); // pitch filt 0.5
  const double nan = std::numeric_limits<double>::quiet_NaN();
  const auto fb = frg_accel_feedback_stage(cfg, st, accel_nav(0.0, nan));
  EXPECT_NEAR(fb.pitch, 0.5, 1e-12); // held, not NaN
  EXPECT_FALSE(std::isnan(fb.pitch));
}

TEST(FrgAccelFeedback, DispatcherTerminalSubtractsFeedback) {
  // Two identical terminal configs; one closes the accel loop. The closed-loop
  // du_pitch = open-loop du_pitch − feedback (level ⇒ 1 g feedback).
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  const auto tgt = accel_target(3000.0, 0.0, 800.0);

  NavState nav;
  nav.t = 0.0;
  nav.pos_ned = jihad::gnc::StoredVec3(0.0, 0.0, 0.0);
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0);
  nav.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -kAccelG); // level, +1 g
  nav.has_accel_body = true;

  FrgGuidance off;
  off.set_terminal_config(tcfg);
  const auto cmd_off = off.stage(SixPhase::Terminal, nav, tgt);

  FrgGuidance on;
  on.set_terminal_config(tcfg);
  on.set_accel_feedback(FrgAccelFeedbackConfig{1.0, 1.0}); // close loop
  const auto cmd_on = on.stage(SixPhase::Terminal, nav, tgt);

  EXPECT_NEAR(cmd_on.du_pitch, cmd_off.du_pitch - 1.0, 1e-9);
}

TEST(FrgAccelFeedback, DispatcherTerminalBitIdenticalWhenInactive) {
  // gain = 0 (default) ⇒ the terminal command is bit-identical to a
  // never-configured feedback (Rule #20 — truly inert when off).
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  const auto tgt = accel_target(3000.0, 0.0, 800.0);
  NavState nav;
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0);
  nav.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -kAccelG);
  nav.has_accel_body = true;

  FrgGuidance off;
  off.set_terminal_config(tcfg);
  FrgGuidance zero;
  zero.set_terminal_config(tcfg);
  zero.set_accel_feedback(FrgAccelFeedbackConfig{0.25, 0.0}); // gain 0 ⇒ off
  const auto a = off.stage(SixPhase::Terminal, nav, tgt);
  const auto b = zero.stage(SixPhase::Terminal, nav, tgt);
  EXPECT_DOUBLE_EQ(a.du_pitch, b.du_pitch);
  EXPECT_DOUBLE_EQ(a.du_yaw, b.du_yaw);
}

TEST(FrgAccelFeedback, ResetClearsAccelState) {
  // reset() clears the filter ⇒ the next tick RE-SEEDS from zero (no stale
  // pre-reset accumulation).
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  const auto tgt = accel_target(3000.0, 0.0, 800.0);
  NavState nav;
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0);
  nav.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -kAccelG);
  nav.has_accel_body = true;

  FrgGuidance g;
  g.set_terminal_config(tcfg);
  g.set_accel_feedback(FrgAccelFeedbackConfig{0.25, 1.0});
  const auto first = g.stage(SixPhase::Terminal, nav, tgt); // filt 0.25
  g.stage(SixPhase::Terminal, nav, tgt);                    // filt 0.4375
  g.reset();
  const auto after = g.stage(SixPhase::Terminal, nav, tgt); // re-seed 0.25
  EXPECT_NEAR(after.du_pitch, first.du_pitch, 1e-9);
}

// ── Terminal glide-cruise — v4 control_altitude + homing_phase (Rule #99) ────
// Makes the Terminal phase GLIDING: hold a cruise altitude (altitude-hold)
// until the slant-range gate hands off to biased-PN, then blend. INACTIVE by
// default (cruise_altitude_m ≤ 0 or homing_range_m ≤ 0) ⇒ Terminal = biased-PN
// immediately, bit-identical (Rule #20). HONESTY: v4 glides HGV/glide vehicles
// (currently unactivated); this port declares range-only-gate + cos(γ) feed-
// forward simplifications that must be measured.

using jihad::gnc_fused::frg_glide_cruise_stage;
using jihad::gnc_fused::frg_glide_should_home;
using jihad::gnc_fused::FrgGlideCruiseConfig;
using jihad::gnc_fused::FrgGlideCruiseState;

namespace {
constexpr double kGlideG = 9.80665;
// A nav at altitude `alt_m`, climb rate `climb_mps` (up +), horizontal speed
// `vxy_mps`. NED down positive ⇒ pos_ned(2) = −alt, vel_ned(2) = −climb.
NavState glide_nav(double alt_m, double climb_mps, double vxy_mps,
                   double t = 0.0) {
  NavState nav;
  nav.t = t;
  nav.pos_ned = jihad::gnc::StoredVec3(0.0, 0.0, -alt_m);
  nav.vel_ned = jihad::gnc::StoredVec3(vxy_mps, 0.0, -climb_mps);
  return nav;
}
} // namespace

TEST(FrgGlideCruise, InactiveByDefaultIsZero) {
  FrgGlideCruiseConfig cfg; // cruise_altitude_m = 0 ⇒ INACTIVE
  EXPECT_FALSE(cfg.active());
  const auto cmd = frg_glide_cruise_stage(cfg, glide_nav(10000.0, 0.0, 250.0));
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgGlideCruise, ActiveRequiresBothAltitudeAndRange) {
  FrgGlideCruiseConfig only_alt;
  only_alt.cruise_altitude_m = 10000.0; // but homing_range_m = 0
  EXPECT_FALSE(only_alt.active());
  FrgGlideCruiseConfig only_range;
  only_range.homing_range_m = 2000.0; // but cruise_altitude_m = 0
  EXPECT_FALSE(only_range.active());
  FrgGlideCruiseConfig both;
  both.cruise_altitude_m = 10000.0;
  both.homing_range_m = 2000.0;
  EXPECT_TRUE(both.active());
}

TEST(FrgGlideCruise, LevelOnAltitudeUnityLoadFactor) {
  // At cruise altitude, level, moving horizontally ⇒ n_cmd = cos(0) + 0 = 1 g.
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  const auto cmd = frg_glide_cruise_stage(cfg, glide_nav(10000.0, 0.0, 250.0));
  EXPECT_NEAR(cmd.du_pitch, 1.0, 1e-9);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgGlideCruise, BelowAltitudeCommandsClimb) {
  // h < hc ⇒ eh = k_alt·(hc−h) > 0 ⇒ n_cmd = 1 + k_alt_rate·eh/g > 1 (pull up).
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  const auto cmd = frg_glide_cruise_stage(cfg, glide_nav(9000.0, 0.0, 250.0));
  // eh = 0.05·1000 = 50; n = 1 + 0.075·50/g.
  const double expected = 1.0 + 0.075 * (0.05 * 1000.0) / kGlideG;
  EXPECT_NEAR(cmd.du_pitch, expected, 1e-9);
  EXPECT_GT(cmd.du_pitch, 1.0);
}

TEST(FrgGlideCruise, AboveAltitudeCommandsDescend) {
  // h > hc ⇒ eh < 0 ⇒ n_cmd < 1 (push over).
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  const auto cmd = frg_glide_cruise_stage(cfg, glide_nav(11000.0, 0.0, 250.0));
  EXPECT_LT(cmd.du_pitch, 1.0);
}

TEST(FrgGlideCruise, ClampedToLimit) {
  // A huge altitude error saturates the load-factor command at accel_limit_g.
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 100000.0; // far above ⇒ enormous climb demand
  cfg.homing_range_m = 2000.0;
  const auto cmd = frg_glide_cruise_stage(cfg, glide_nav(0.0, 0.0, 250.0));
  EXPECT_NEAR(cmd.du_pitch, cfg.accel_limit_g, 1e-9); // 17.5 g default
}

TEST(FrgGlideCruise, HomingGateKeepsGlidingWhenFar) {
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  FrgGlideCruiseState st;
  const auto tgt = accel_target(30000.0, 0.0, -10000.0); // slant 30 km ≫ 2 km
  EXPECT_FALSE(
      frg_glide_should_home(cfg, st, glide_nav(10000.0, 0.0, 250.0), tgt));
  EXPECT_FALSE(st.homing);
}

TEST(FrgGlideCruise, HomingGateLatchesWhenClose) {
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  FrgGlideCruiseState st;
  const auto tgt = accel_target(1000.0, 0.0, -10000.0); // slant 1 km < 2 km
  NavState nav = glide_nav(10000.0, 0.0, 250.0, /*t=*/12.0);
  EXPECT_TRUE(frg_glide_should_home(cfg, st, nav, tgt));
  EXPECT_TRUE(st.homing);
  ASSERT_TRUE(st.homing_entry_t.has_value());
  EXPECT_DOUBLE_EQ(*st.homing_entry_t, 12.0);
}

TEST(FrgGlideCruise, M397RecoveredHomingGatesMatchOrPolicy) {
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 20500.0;
  cfg.homing_range_m = 21000.0;
  cfg.homing_range_scale = 1.2;
  cfg.homing_range_max_tgo_s = 40.25;
  cfg.traveled_range_gate_m = 20000.0;
  cfg.traveled_range_max_tgo_s = 30.0;
  cfg.speed_gate_mps = 680.0;

  FrgGlideCruiseState range_state;
  auto fast = glide_nav(20500.0, 0.0, 1000.0);
  EXPECT_TRUE(frg_glide_should_home(
      cfg, range_state, fast, accel_target(25000.0, 0.0, -20500.0)));

  FrgGlideCruiseState speed_state;
  auto slow = glide_nav(20500.0, 0.0, 679.0);
  EXPECT_TRUE(frg_glide_should_home(
      cfg, speed_state, slow, accel_target(100000.0, 0.0, -20500.0)));

  FrgGlideCruiseState traveled_state;
  auto entry = glide_nav(20500.0, 0.0, 1000.0);
  const auto target = accel_target(45000.0, 0.0, -20500.0);
  EXPECT_FALSE(frg_glide_should_home(cfg, traveled_state, entry, target));
  auto advanced = entry;
  advanced.t = 21.0;
  advanced.pos_ned(0) = 21001.0;
  EXPECT_TRUE(frg_glide_should_home(cfg, traveled_state, advanced, target));
}

TEST(FrgGlideCruise, HomingGateIsOneWayLatch) {
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  FrgGlideCruiseState st;
  // Trip it once (close), then move the target far — it stays latched.
  frg_glide_should_home(cfg, st, glide_nav(10000.0, 0.0, 250.0),
                        accel_target(1000.0, 0.0, -10000.0));
  EXPECT_TRUE(frg_glide_should_home(cfg, st, glide_nav(10000.0, 0.0, 250.0),
                                    accel_target(30000.0, 0.0, -10000.0)));
  EXPECT_TRUE(st.homing);
}

TEST(FrgGlideCruise, HomingGateNoTargetHomesImmediately) {
  FrgGlideCruiseConfig cfg;
  cfg.cruise_altitude_m = 10000.0;
  cfg.homing_range_m = 2000.0;
  FrgGlideCruiseState st;
  EXPECT_TRUE(frg_glide_should_home(cfg, st, glide_nav(10000.0, 0.0, 250.0),
                                    std::nullopt));
  EXPECT_TRUE(st.homing);
}

TEST(FrgGlideCruise, DispatcherGlidesFarThenHomesClose) {
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  FrgGlideCruiseConfig gcfg;
  gcfg.cruise_altitude_m = 10000.0;
  gcfg.homing_range_m = 2000.0;
  gcfg.blend_s = 0.0; // This test isolates hand-off; blend has separate tests.

  FrgGuidance g;
  g.set_terminal_config(tcfg);
  g.set_glide_cruise(gcfg);

  // Far target ⇒ GLIDE: level on-altitude ⇒ du_pitch = 1 g (altitude-hold).
  const auto far = g.stage(SixPhase::Terminal, glide_nav(10000.0, 0.0, 250.0),
                           accel_target(30000.0, 0.0, -10000.0));
  EXPECT_NEAR(far.du_pitch, 1.0, 1e-9);

  // Close target ⇒ HOMING: hands off to biased-PN (command ≠ the 1 g cruise).
  const auto close = g.stage(SixPhase::Terminal, glide_nav(10000.0, 0.0, 250.0),
                             accel_target(500.0, 0.0, -9000.0));
  EXPECT_NE(close.du_pitch, far.du_pitch);
}

TEST(FrgGlideCruise, DispatcherBitIdenticalWhenGlideInactive) {
  // Glide inactive (default) ⇒ Terminal = pure biased-PN, bit-identical to a
  // never-configured glide (Rule #20).
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  const auto tgt = accel_target(3000.0, 0.0, -800.0);
  NavState nav = glide_nav(1000.0, 20.0, 250.0);

  FrgGuidance off;
  off.set_terminal_config(tcfg);
  FrgGuidance inactive;
  inactive.set_terminal_config(tcfg);
  inactive.set_glide_cruise(FrgGlideCruiseConfig{}); // cruise_alt 0 ⇒ inactive
  const auto a = off.stage(SixPhase::Terminal, nav, tgt);
  const auto b = inactive.stage(SixPhase::Terminal, nav, tgt);
  EXPECT_DOUBLE_EQ(a.du_pitch, b.du_pitch);
  EXPECT_DOUBLE_EQ(a.du_yaw, b.du_yaw);
}

TEST(FrgGlideCruise, ResetClearsGlideState) {
  // Latch homing, then reset ⇒ the vehicle glides again (homing cleared).
  jihad::gnc_fused::FrgTerminalConfig tcfg;
  tcfg.N = 4.0;
  tcfg.tau_pn_s = 10.0;
  tcfg.accel_limit_g = 35.0;
  FrgGlideCruiseConfig gcfg;
  gcfg.cruise_altitude_m = 10000.0;
  gcfg.homing_range_m = 2000.0;

  FrgGuidance g;
  g.set_terminal_config(tcfg);
  g.set_glide_cruise(gcfg);
  // Close ⇒ homing latches, PN command.
  g.stage(SixPhase::Terminal, glide_nav(10000.0, 0.0, 250.0),
          accel_target(500.0, 0.0, -10000.0));
  g.reset();
  // After reset, far target ⇒ glides again (du_pitch = 1 g cruise).
  const auto after = g.stage(SixPhase::Terminal, glide_nav(10000.0, 0.0, 250.0),
                             accel_target(30000.0, 0.0, -10000.0));
  EXPECT_NEAR(after.du_pitch, 1.0, 1e-9);
}

// ── Boost velocity-loss trim — v4 theta_p/psi_p (Rule #99 guidance influence)
// ─ A GUIDANCE-level loft/bearing trim ADDED to the boost command, latched at
// Boost2 entry from the speed deficit vs VburnOut (ported from v4
// M_teta_command/M_psi_command). Neutral when no reference (Rule #20).
namespace {
constexpr double kBoostTrimD2R = 0.017453292519943295;
jihad::gnc_fused::FrgBoostReference trim_boost_ref() {
  jihad::gnc_fused::FrgBoostReference r;
  r.time_s = {0.0, 100.0};
  r.pitch_cmd_deg = {45.0, 45.0}; // constant 45° pitch command
  r.bearing_cmd_deg = {0.0, 0.0};
  return r;
}
jihad::gnc::NavState trim_boost_nav(double t, double v_north) {
  jihad::gnc::NavState nav;
  nav.t = t;
  // identity quat (default) ⇒ tetam = 0 ⇒ du_pitch = commanded pitch.
  nav.vel_ned = jihad::gnc::StoredVec3(v_north, 0.0, 0.0);
  return nav;
}
void author_legacy_trim_limits(jihad::gnc_fused::FrgBoostVelocityTrim &trim) {
  trim.has_theta_limit = true;
  trim.theta_trim_min_deg = -15.0;
  trim.theta_trim_max_deg = 10.0;
  trim.has_psi_limit = true;
  trim.psi_trim_limit_deg = 15.0;
  trim.psi_ramp_s = 10.0;
}
jihad::gnc_fused::FrgBoostVelocityTrim boost_command_fade() {
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.command_fade_in_start_s = 1.0;
  trim.command_fade_in_end_s = 10.0;
  return trim;
}
} // namespace

TEST(FrgBoostVelocityTrim, NeutralWhenNoReferenceIsBitIdentical) {
  // burnout_speed_mps = 0 ⇒ trim inactive ⇒ pure table tracking (Rule #20).
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim; // all zero ⇒ inactive
  const auto cmd = jihad::gnc_fused::frg_boost_stage(
      trim_boost_ref(), trim, /*in_boost2=*/true, st,
      trim_boost_nav(40.0, 500.0));
  EXPECT_NEAR(cmd.du_pitch, 45.0 * kBoostTrimD2R, 1e-9);
  EXPECT_FALSE(st.pitch_latched);
}

TEST(FrgBoostVelocityTrim, SlowVehicleLoftsUp) {
  // Vm=500 < VburnOut=800 ⇒ speed deficit ⇒ theta_p > 0 ⇒ du_pitch > 45°.
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.burnout_speed_mps = 800.0;
  trim.kv = 0.7;
  trim.reference_pitch_deg = 45.0; // < 57 ⇒ no bias
  trim.pitch_ramp_s = 5.5;
  author_legacy_trim_limits(trim);
  const auto ref = trim_boost_ref();
  jihad::gnc_fused::frg_boost_stage(ref, trim, true, st,
                                    trim_boost_nav(40.0, 500.0));
  EXPECT_TRUE(st.pitch_latched);
  // latched theta_p = clamp(−(500−800)/500·0.7·57.2958, −15, +10) = +10°
  // (clamp).
  EXPECT_NEAR(st.theta_trim_deg, 10.0, 1e-9);
  const auto cmd = jihad::gnc_fused::frg_boost_stage(
      ref, trim, true, st, trim_boost_nav(43.0, 500.0));
  EXPECT_GT(cmd.du_pitch,
            45.0 * kBoostTrimD2R); // Rule #99: the trim lofts the command
  EXPECT_NEAR(cmd.du_pitch, (45.0 + 10.0 * 3.0 / 5.5) * kBoostTrimD2R,
              1e-6); // ramp 3/5.5s
}

TEST(FrgBoostVelocityTrim, FastVehicleFlattens) {
  // Vm=1000 > VburnOut=800 ⇒ surplus ⇒ theta_p < 0 ⇒ du_pitch < 45°.
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.burnout_speed_mps = 800.0;
  trim.kv = 0.7;
  trim.reference_pitch_deg = 45.0;
  const auto ref = trim_boost_ref();
  jihad::gnc_fused::frg_boost_stage(ref, trim, true, st,
                                    trim_boost_nav(40.0, 1000.0));
  const auto cmd = jihad::gnc_fused::frg_boost_stage(
      ref, trim, true, st, trim_boost_nav(43.0, 1000.0));
  EXPECT_LT(cmd.du_pitch, 45.0 * kBoostTrimD2R); // flattens the loft
}

TEST(FrgBoostVelocityTrim, LatchGatedToBoost2) {
  // in_boost2 = false (Boost1) ⇒ never latches ⇒ pure table tracking.
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.burnout_speed_mps = 800.0;
  trim.kv = 0.7;
  const auto ref = trim_boost_ref();
  jihad::gnc_fused::frg_boost_stage(ref, trim, false, st,
                                    trim_boost_nav(40.0, 500.0));
  const auto cmd = jihad::gnc_fused::frg_boost_stage(
      ref, trim, false, st, trim_boost_nav(43.0, 500.0));
  EXPECT_FALSE(st.pitch_latched);
  EXPECT_NEAR(cmd.du_pitch, 45.0 * kBoostTrimD2R, 1e-9);
}

TEST(FrgBoostVelocityTrim,
     RajPhase5UsesGuidanceDatumNonlinearShapeAndHalfSecondRamp) {
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.burnout_speed_mps = 2316.022879;
  trim.kv = 0.7;
  trim.reference_pitch_deg = 65.2252625;
  trim.pitch_ramp_s = 0.5;
  trim.guided_mode = true;
  trim.trajectory_raise_enabled = false;
  // The Raj v4 trim law expressed as DATA (Rule #24): the engine holds no
  // vehicle literals, so the same numbers that used to be compiled in are now
  // authored here exactly as the raj catalog authors them. The expectations
  // below are unchanged, which is what proves the refactor is behaviour-
  // preserving.
  using Rule = jihad::gnc_fused::FrgBoostTrimRule;
  using Bias = jihad::gnc_fused::FrgBoostSpeedBiasRule;
  using Tri = jihad::gnc_fused::FrgTriState;
  const auto bias_above = [](double pitch_deg, double bias_mps) {
    Bias b;
    b.has_reference_pitch_min = true;
    b.reference_pitch_min_deg = pitch_deg;
    b.bias_mps = bias_mps;
    return b;
  };
  // v4: Teta0 > 60 -> +35 m/s, else Teta0 > 57 -> +10 m/s, else 0.
  trim.speed_bias = {bias_above(60.0, 35.0), bias_above(57.0, 10.0)};
  trim.has_theta_limit = true;
  trim.theta_trim_min_deg = -15.0;  // v4 limit(-15)
  trim.theta_trim_max_deg = 10.0;   // v4 limit(+10)
  // coefficient = 2.15*(34.873*t0^2 - 1403.8*t0 - 41.433)
  //              / (t0^3 - 133.96*t0^2 + 4549.1*t0 + 277.88)
  trim.shape.coefficient_num = {-41.433, -1403.8, 34.873};
  trim.shape.coefficient_den = {277.88, 4549.1, -133.96, 1.0};
  trim.shape.coefficient_scale = 2.15;

  Rule below_zero_guided_raise;  // theta<0 && raise && guided && t0<58
  below_zero_guided_raise.has_value_max = true;
  below_zero_guided_raise.value_max_deg = 0.0;
  below_zero_guided_raise.require_trajectory_raise = Tri::RequireTrue;
  below_zero_guided_raise.require_guided = Tri::RequireTrue;
  below_zero_guided_raise.has_reference_pitch_max = true;
  below_zero_guided_raise.reference_pitch_max_deg = 58.0;
  below_zero_guided_raise.scale = 0.02;
  below_zero_guided_raise.use_coefficient = true;

  Rule below_zero_raise;  // theta<0 && raise
  below_zero_raise.has_value_max = true;
  below_zero_raise.value_max_deg = 0.0;
  below_zero_raise.require_trajectory_raise = Tri::RequireTrue;
  below_zero_raise.scale = 0.2;
  below_zero_raise.use_coefficient = true;

  Rule below_zero_hold;  // theta<0 && !raise -> v4 leaves theta untouched
  below_zero_hold.has_value_max = true;
  below_zero_hold.value_max_deg = 0.0;
  below_zero_hold.scale = 1.0;

  Rule above_one_five;  // theta>1.5
  above_one_five.has_value_min = true;
  above_one_five.value_min_deg = 1.5;
  above_one_five.scale = 0.005;
  above_one_five.use_coefficient = true;

  Rule mid_guided;  // else, guided && t0<58
  mid_guided.require_guided = Tri::RequireTrue;
  mid_guided.has_reference_pitch_max = true;
  mid_guided.reference_pitch_max_deg = 58.0;
  mid_guided.scale = 0.172;
  mid_guided.use_coefficient = true;

  Rule mid_default;  // else
  mid_default.scale = 0.0000372;
  mid_default.use_coefficient = true;

  Rule deep_negative;  // second stage: theta < -0.5
  deep_negative.has_value_max = true;
  deep_negative.value_max_deg = -0.5;
  deep_negative.scale = 0.5;
  deep_negative.use_coefficient = true;

  trim.shape.stages = {
      {below_zero_guided_raise, below_zero_raise, below_zero_hold,
       above_one_five, mid_guided, mid_default},
      {deep_negative},
  };

  Rule post_guided;  // post-ramp: guided && t0<58 -> 1.5
  post_guided.require_guided = Tri::RequireTrue;
  post_guided.has_reference_pitch_max = true;
  post_guided.reference_pitch_max_deg = 58.0;
  post_guided.scale = 1.5;

  Rule post_default;  // else 0.75
  post_default.scale = 0.75;

  trim.post_ramp_rules = {post_guided, post_default};
  const auto ref = trim_boost_ref();
  constexpr double speed_at_transition_mps = 2312.9627022070754;

  (void)jihad::gnc_fused::frg_boost_stage(
      ref, trim, true, st, trim_boost_nav(23.6, speed_at_transition_mps));
  EXPECT_NEAR(st.theta_trim_deg, -7.3885460867, 1e-9);

  const auto cmd = jihad::gnc_fused::frg_boost_stage(
      ref, trim, true, st, trim_boost_nav(24.0, speed_at_transition_mps));
  // 0.4/0.5 ramp × guided-Teta0>=58 post-scale 0.75.
  EXPECT_NEAR(cmd.du_pitch, (45.0 - 7.3885460867 * 0.8 * 0.75) * kBoostTrimD2R,
              1e-9);
}

TEST(FrgBoostVelocityTrim, LateralRefTrimsBearing) {
  // Cross-track (east) velocity 50 m/s vs lateral ref 20 ⇒ ψ_p corrects the
  // bearing toward the reference. bearing cmd = 0 ⇒ vlat = ve = 50.
  jihad::gnc_fused::FrgBoostState st;
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.lateral_ref_speed_mps = 20.0; // ⇒ yaw trim active (pitch stays off)
  trim.k_lateral = 10.0;
  author_legacy_trim_limits(trim);
  const auto ref = trim_boost_ref(); // bearing_cmd_deg = 0
  auto nav_at = [](double t) {
    jihad::gnc::NavState n;
    n.t = t;
    n.vel_ned = jihad::gnc::StoredVec3(300.0, 50.0, 0.0); // east drift 50
    return n;
  };
  jihad::gnc_fused::frg_boost_stage(ref, trim, true, st,
                                    nav_at(40.0)); // ramp start
  const auto cmd =
      jihad::gnc_fused::frg_boost_stage(ref, trim, true, st, nav_at(45.0));
  // err = (50−20)/20 = 1.5 ⇒ ψ_p = clamp(−10·1.5, ±15) = −15°; ramp 5/10 ⇒
  // −7.5°.
  EXPECT_LT(cmd.du_yaw, 0.0); // steers back against the east drift
  EXPECT_NEAR(cmd.du_yaw, -7.5 * kBoostTrimD2R, 1e-6);
}

TEST(FrgRuntimeDiagnostics, ReportsExactAttitudeTableReadAndAppliedError) {
  jihad::gnc_fused::FrgBoostReference ref;
  ref.time_s = {0.0, 10.0};
  ref.pitch_cmd_deg = {10.0, 30.0};
  ref.bearing_cmd_deg = {20.0, 40.0};
  jihad::gnc_fused::FrgBoostVelocityTrim trim;
  trim.command_fade_in_start_s = 1.0;
  trim.command_fade_in_end_s = 10.0;
  jihad::gnc_fused::FrgBoostState state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;
  jihad::gnc::NavState nav;
  nav.t = 5.0;
  const auto cmd =
      jihad::gnc_fused::frg_boost_stage(ref, trim, false, state, nav, &diag);

  ASSERT_TRUE(diag.has_attitude_reference);
  EXPECT_EQ(diag.attitude_lower_index, 0);
  EXPECT_EQ(diag.attitude_upper_index, 1);
  EXPECT_DOUBLE_EQ(diag.attitude_alpha, 0.5);
  EXPECT_NEAR(diag.pitch_table_rad, 20.0 * kBoostTrimD2R, 1e-12);
  EXPECT_NEAR(diag.bearing_table_rad, 30.0 * kBoostTrimD2R, 1e-12);
  EXPECT_DOUBLE_EQ(diag.pitch_trim_rad, 0.0);
  EXPECT_DOUBLE_EQ(diag.bearing_trim_rad, 0.0);
  EXPECT_NEAR(diag.pitch_error_raw_rad, 20.0 * kBoostTrimD2R, 1e-12);
  EXPECT_NEAR(diag.pitch_error_applied_rad, 20.0 * kBoostTrimD2R * 4.0 / 9.0,
              1e-12);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, diag.pitch_error_applied_rad);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, diag.bearing_error_rad);
}

TEST(FrgRuntimeDiagnostics, ReportsExactLateralTableReadMeasurementAndCommand) {
  jihad::gnc_fused::FrgLateralDeviationConfig cfg;
  cfg.time_s = {1.0, 3.0};
  cfg.pos_cmd_m = {4.0, 8.0};
  cfg.vel_cmd_mps = {2.0, 6.0};
  jihad::gnc::NavState nav;
  nav.t = 2.0;
  nav.pos_ned = jihad::gnc::StoredVec3(0.0, 2.0, 0.0);
  nav.vel_ned = jihad::gnc::StoredVec3(0.0, 1.0, 0.0);
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;
  const double ayc =
      jihad::gnc_fused::frg_lateral_deviation_accel_cmd(cfg, nav, 1.0e6, &diag);

  ASSERT_TRUE(diag.has_lateral_reference);
  EXPECT_EQ(diag.lateral_lower_index, 0);
  EXPECT_EQ(diag.lateral_upper_index, 1);
  EXPECT_DOUBLE_EQ(diag.lateral_alpha, 0.5);
  EXPECT_DOUBLE_EQ(diag.lateral_pos_cmd_m, 6.0);
  EXPECT_DOUBLE_EQ(diag.lateral_vel_cmd_mps, 4.0);
  EXPECT_DOUBLE_EQ(diag.lateral_pos_measured_m, 2.0);
  EXPECT_DOUBLE_EQ(diag.lateral_vel_measured_mps, 1.0);
  EXPECT_DOUBLE_EQ(diag.lateral_pos_error_m, 4.0);
  EXPECT_DOUBLE_EQ(diag.lateral_vel_error_mps, 3.0);
  EXPECT_DOUBLE_EQ(diag.lateral_vel_error_weighted_m, 60.0);
  EXPECT_DOUBLE_EQ(diag.lateral_gain, cfg.gain_hi);
  EXPECT_DOUBLE_EQ(diag.lateral_limit_g, cfg.limit_cap);
  EXPECT_DOUBLE_EQ(ayc, diag.lateral_accel_cmd_g);
  EXPECT_NEAR(ayc, cfg.gain_hi * 64.0, 1e-12);
}

TEST(FrgLateralYawCommandFrame,
     LegacyFurConvertsWholeCommandAndFeedbackToCanonicalFrd) {
  jihad::gnc_fused::FrgLateralDeviationConfig lateral;
  lateral.time_s = {1.0, 2.0};
  lateral.pos_cmd_m = {100.0, 100.0};
  lateral.vel_cmd_mps = {0.0, 0.0};

  NavState nav = accel_nav(0.01 * kAccelG, 0.0);
  nav.t = 1.5;
  nav.pos_ned = jihad::gnc::StoredVec3::Zero();
  nav.vel_ned = jihad::gnc::StoredVec3::Zero();
  nav.previous_q_dynamic_pa = 1.0e6;
  nav.has_previous_q_dynamic_pa = true;

  FrgAccelFeedbackConfig canonical_feedback{1.0, 1.0};
  canonical_feedback.yaw_command_sign = 1.0;
  FrgGuidance canonical;
  canonical.set_lateral_deviation(lateral);
  canonical.set_accel_feedback(canonical_feedback);
  const auto canonical_cmd =
      canonical.stage(SixPhase::Boost1, nav, std::nullopt, 1.0e6);

  FrgGuidance legacy;
  legacy.set_lateral_deviation(lateral);
  legacy.set_accel_feedback(canonical_feedback);
  const auto legacy_cmd = legacy.stage(
      SixPhase::Boost1, nav, std::nullopt, 1.0e6, false,
      jihad::gnc::YawCommandAxisConvention::LegacyFurPositiveYawLeft);

  // Source law: -ayc + Azb. FUR→FRD conversion negates the combined value,
  // producing +ayc - Azb rather than changing only one term.
  EXPECT_LT(canonical_cmd.du_yaw, 0.0);
  EXPECT_GT(legacy_cmd.du_yaw, 0.0);
  EXPECT_DOUBLE_EQ(legacy_cmd.du_yaw, -canonical_cmd.du_yaw);
}

TEST(FrgLateralDynamicPressureBoundary,
     UsesCurrentTypedControlPressureCoordinate) {
  jihad::gnc_fused::FrgLateralDeviationConfig lateral;
  lateral.time_s = {1.0, 2.0};
  lateral.pos_cmd_m = {100.0, 100.0};
  lateral.vel_cmd_mps = {0.0, 0.0};

  NavState nav;
  nav.t = 1.5;
  nav.pos_ned = jihad::gnc::StoredVec3::Zero();
  nav.vel_ned = jihad::gnc::StoredVec3::Zero();
  nav.previous_q_dynamic_pa = 60000.0;
  nav.has_previous_q_dynamic_pa = true;

  FrgGuidance first;
  first.set_lateral_deviation(lateral);
  const auto first_cmd =
      first.stage(SixPhase::Boost1, nav, std::nullopt, 60000.0);
  const auto first_diag = first.diagnostics();

  // Raj's boost lateral law consumes the typed controller pressure coordinate
  // handed to Guidance at this boundary. A stale previous-q diagnostic must
  // not override that coordinate.
  FrgGuidance changed_current;
  changed_current.set_lateral_deviation(lateral);
  const auto changed_current_cmd =
      changed_current.stage(SixPhase::Boost1, nav, std::nullopt, 1.0e6);
  EXPECT_NE(changed_current_cmd.du_yaw, first_cmd.du_yaw);
  EXPECT_GT(changed_current.diagnostics().lateral_gain,
            first_diag.lateral_gain);

  // Changing q[n-1] alone cannot alter the law.
  nav.previous_q_dynamic_pa = 1.0e6;
  FrgGuidance changed_previous;
  changed_previous.set_lateral_deviation(lateral);
  const auto changed_previous_cmd =
      changed_previous.stage(SixPhase::Boost1, nav, std::nullopt, 60000.0);
  EXPECT_DOUBLE_EQ(changed_previous_cmd.du_yaw, first_cmd.du_yaw);
  EXPECT_DOUBLE_EQ(changed_previous.diagnostics().lateral_gain,
                   first_diag.lateral_gain);
}

TEST(FrgLateralDynamicPressureBoundary,
     CurrentZeroPressureUsesMissionStartZero) {
  jihad::gnc_fused::FrgLateralDeviationConfig lateral;
  lateral.time_s = {1.0, 2.0};
  lateral.pos_cmd_m = {100.0, 100.0};
  lateral.vel_cmd_mps = {0.0, 0.0};
  NavState nav;
  nav.t = 1.5;

  FrgGuidance guidance;
  guidance.set_lateral_deviation(lateral);
  const auto cmd =
      guidance.stage(SixPhase::Boost1, nav, std::nullopt, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
  EXPECT_DOUBLE_EQ(guidance.diagnostics().lateral_limit_g, 0.0);
}

TEST(FusedGncDynamicPressureBoundary,
     ReportsCurrentEffectiveGuidancePressureAndResetClearsTrace) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.set_lateral_deviation(
      {1.0, 2.0}, {100.0, 100.0}, {0.0, 0.0}, 20.0, 0.0, 1.0);
  FusedGnc law(cfg);

  NavState nav = make_nav(FP::PoweredAscent);
  nav.t = 1.5;
  nav.air_data.valid = true;
  nav.air_data.source =
      jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.mach = 1.0;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.q_dynamic_pa = 60000.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;

  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  auto diag = law.diagnostics_snapshot();
  EXPECT_TRUE(diag.frg_has_guidance_qbar_sample);
  EXPECT_DOUBLE_EQ(diag.frg_guidance_qbar_pa, 60000.0);

  nav.t = 1.51;
  nav.air_data.q_dynamic_pa = 1.0e6;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  diag = law.diagnostics_snapshot();
  EXPECT_TRUE(diag.frg_has_guidance_qbar_sample);
  EXPECT_DOUBLE_EQ(diag.frg_effective_qbar_pa, 1.0e6);
  EXPECT_DOUBLE_EQ(diag.frg_guidance_qbar_pa, 1.0e6);
  EXPECT_EQ(
      diag.frg_guidance_qbar_sample_boundary,
      static_cast<int>(
          jihad::gnc::DynamicPressureSampleBoundary::
              CurrentSchedulerTick));

  law.reset();
  nav.t = 1.52;
  nav.air_data.q_dynamic_pa = 2.0e6;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  diag = law.diagnostics_snapshot();
  EXPECT_TRUE(diag.frg_has_guidance_qbar_sample);
  EXPECT_DOUBLE_EQ(diag.frg_guidance_qbar_pa, 2.0e6);
}

TEST(FusedGncDynamicPressureBoundary,
     RajCausalOrderingDelaysStageAndActuatorByOneTickEach) {
  // Catalog fields under test: pressure_sample_boundary and
  // actuator_phase_boundary. Both are perturbed from current(0) to previous(1).
  jihad::gnc_fused::FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.set_stage_machine(1.0, 2.0, 10000.0, 10.0, 0.0);
  cfg.set_stage_machine_causal_ordering(1, 1);
  FusedGnc law(cfg);

  NavState nav = make_nav(FP::Terminal, 100.0);
  nav.t = 50.0;
  nav.air_data.valid = true;
  nav.air_data.source =
      jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;
  nav.air_data.q_dynamic_pa = 5000.0;

  const auto n0 = law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(n0.mode, jihad::gnc::MissionMode::Coast);
  nav.t += 0.01;
  nav.air_data.q_dynamic_pa = 15000.0;
  const auto n1 = law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(n1.mode, jihad::gnc::MissionMode::Coast);
  EXPECT_EQ(law.diagnostics_snapshot().frg_phase,
            static_cast<int>(SixPhase::DescentLowQ));

  nav.t += 0.01;
  const auto n2 = law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(law.diagnostics_snapshot().frg_phase,
            static_cast<int>(SixPhase::Terminal));
  EXPECT_EQ(n2.mode, jihad::gnc::MissionMode::Coast);
  EXPECT_DOUBLE_EQ(law.diagnostics_snapshot().frg_guidance_qbar_pa, 15000.0);
  EXPECT_EQ(
      law.diagnostics_snapshot().frg_guidance_qbar_sample_boundary,
      static_cast<int>(jihad::gnc::DynamicPressureSampleBoundary::
                           PreviousSchedulerTick));

  nav.t += 0.01;
  const auto n3 = law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(n3.mode, jihad::gnc::MissionMode::Terminal);
}

TEST(FusedGncDynamicPressureBoundary,
     DefaultOrderingKeepsCurrentTickTerminalTransition) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.set_stage_machine(1.0, 2.0, 10000.0, 10.0, 0.0);
  FusedGnc law(cfg);
  NavState nav = make_nav(FP::Terminal, 100.0);
  nav.t = 50.0;
  nav.air_data.valid = true;
  nav.air_data.source =
      jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;
  nav.air_data.q_dynamic_pa = 15000.0;
  const auto cmd = law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_EQ(cmd.mode, jihad::gnc::MissionMode::Terminal);
}

// ── QRational form (v4-EXACT: NOT all divided by q) ────────────────────────
// v4's gains are rational functions of q̄ — some /q, some /(q+c), some cubic,
// some with constant asymptotes. FrgQRational{num[], den[]} (ascending power)
// represents every one. These prove each v4 shape maps correctly.

using jihad::gnc_fused::FrgQRational;
using jihad::gnc_fused::FrgRationalGains;

TEST(FrgQRational, ConstantNoQDivision) {
  // num=[k], den=[1] ⇒ K = k, NOT divided by q (den default polynomial).
  FrgQRational r;
  r.num = {5.0};
  r.den = {1.0};
  EXPECT_DOUBLE_EQ(r.eval(50.0, 1.0), 5.0);  // q̄=50 ⇒ still 5.0
  EXPECT_DOUBLE_EQ(r.eval(500.0, 1.0), 5.0); // q̄=500 ⇒ still 5.0
}

TEST(FrgQRational, DividedByQ) {
  // num=[k], den=[0,1] ⇒ K = k/q̄ (v4 K_w_roll terminal = 0.064/q).
  FrgQRational r;
  r.num = {0.064};
  r.den = {0.0, 1.0};
  EXPECT_DOUBLE_EQ(r.eval(2.0, 1.0), 0.064 / 2.0);
  EXPECT_DOUBLE_EQ(r.eval(8.0, 1.0), 0.064 / 8.0);
}

TEST(FrgQRational, ShiftedDenominatorQPlusC) {
  // (a·q+b)/(q+c): v4 K_w_pitch terminal = (−0.02532q + 1.687918)/(q + 2.03).
  FrgQRational r;
  r.num = {1.687918, -0.02532}; // ascending: b + a·q
  r.den = {2.03, 1.0};          // c + q
  const double q = 5.0;
  const double expect = (1.687918 - 0.02532 * q) / (q + 2.03);
  EXPECT_NEAR(r.eval(q, 1.0), expect, 1e-12);
}

TEST(FrgQRational, CubicOverCubic) {
  // v4 K_p_integ_roll stage-1 (the hardest form).
  FrgQRational r;
  r.num = {13.58, -2.197, 0.5219, -0.0002884};
  r.den = {-14.34, 95.65, -12.75, 1.0};
  const double q = 20.0;
  const double n = 13.58 - 2.197 * q + 0.5219 * q * q - 0.0002884 * q * q * q;
  const double d = -14.34 + 95.65 * q - 12.75 * q * q + 1.0 * q * q * q;
  EXPECT_NEAR(r.eval(q, 1.0), n / d, 1e-9);
}

TEST(FrgQRational, ConstantAsymptoteFromNumeratorQTerm) {
  // (1.5/q + 0.125) = (0.125q + 1.5)/q — the 0.125 term does NOT vanish at
  // high q (v4 K_w_pitch1 stage-1 shape). Pure k/q would wrongly →0.
  FrgQRational r;
  r.num = {1.5, 0.125}; // 1.5 + 0.125·q
  r.den = {0.0, 1.0};   // /q
  // As q̄→∞, K → 0.125 (NOT zero). Use a large q̄ so the 1.5/q̄ residual
  // (1.5e-8 at q̄=1e8) is well inside tolerance.
  EXPECT_NEAR(r.eval(1e8, 1.0), 0.125, 1e-6);
  EXPECT_NEAR(r.eval(10.0, 1.0), 0.125 + 1.5 / 10.0, 1e-12);
}

TEST(FrgQRational, DenominatorZeroGuardNoNaN) {
  FrgQRational r;
  r.num = {1.0};
  r.den = {0.0}; // den ≡ 0 everywhere ⇒ guarded, finite result
  const double v = r.eval(10.0, 1.0);
  EXPECT_TRUE(std::isfinite(v));
}

TEST(FrgQRational, EmptyNumeratorIsZero) {
  FrgQRational r; // num empty
  EXPECT_DOUBLE_EQ(r.eval(50.0, 1.0), 0.0);
}

TEST(FrgGainScheduleRational, PerGainMixedQDivision) {
  // The whole point: within ONE phase, each channel decides its own q form.
  // k_roll /q (0.064/q), k_att constant (8, no q), k_rate /(q+2), k_int empty.
  FrgGainSchedule sched;
  auto &page = sched.page(SixPhase::Terminal);
  page.form = jihad::gnc_fused::FrgGainForm::QRational;
  page.rational.k_roll.num = {0.064};
  page.rational.k_roll.den = {0.0, 1.0}; // /q
  page.rational.k_att.num = {8.0};
  page.rational.k_att.den = {1.0}; // constant, no q
  page.rational.k_rate.num = {4.0};
  page.rational.k_rate.den = {2.0, 1.0}; // /(q+2)
  // k_int left empty ⇒ 0
  const double q = 6.0;
  const auto g = sched.at(SixPhase::Terminal, 2.0, 5000.0, q);
  EXPECT_DOUBLE_EQ(g.k_roll, 0.064 / q);       // divided by q
  EXPECT_DOUBLE_EQ(g.k_att, 8.0);              // NOT divided by q
  EXPECT_DOUBLE_EQ(g.k_rate, 4.0 / (q + 2.0)); // /(q+c)
  EXPECT_DOUBLE_EQ(g.k_int, 0.0);              // empty channel
}

TEST(FrgGainScheduleRational, ZeroRollPiCoefficientsDoNotActivateOverride) {
  // A typed zero page is still a zero page. It must not mark the roll-angle PI
  // as scheduled, because that would mask the phase-level roll_loop fallback
  // in FrgThreeLoop even though both scheduled PI gains are exactly zero.
  FrgRationalGains rational;
  rational.k_roll_att.num = {0.0};
  rational.k_roll_att.den = {1.0};
  rational.k_roll_int.num = {0.0};
  rational.k_roll_int.den = {1.0};

  const auto zero = rational.eval(10.0, 1.0);
  EXPECT_DOUBLE_EQ(zero.k_roll_att, 0.0);
  EXPECT_DOUBLE_EQ(zero.k_roll_int, 0.0);
  EXPECT_FALSE(zero.scheduled_roll_loop);

  rational.k_roll_att.num = {0.25};
  const auto active = rational.eval(10.0, 1.0);
  EXPECT_DOUBLE_EQ(active.k_roll_att, 0.25);
  EXPECT_TRUE(active.scheduled_roll_loop);
}

// ── Boost guidance tracks the GENERATED reference (v4 M_teta_command) ───────
// Boost 1/2 interpolate the generated tetac/psic tables and form the command
// error du_pitch = tetac(t) − tetam with the v4 ramp over t∈[1,10]s
// (GUIDANCE.cpp:882). NavState default quat is identity ⇒ tetam = psim = 0, so
// du_pitch = tetac, du_yaw = psic (past the ramp).

using jihad::gnc_fused::FrgBoostReference;
using jihad::gnc_fused::FrgGuidance;

namespace {
constexpr double kD2R = 0.017453292519943295;
FrgBoostReference make_boost_ref() {
  FrgBoostReference r;
  r.time_s = {1.0, 10.0, 20.0};
  r.pitch_cmd_deg = {60.0, 50.0, 40.0};
  r.bearing_cmd_deg = {67.0, 67.0, 67.0};
  return r;
}
} // namespace

TEST(FrgBoostGuidance, TracksTablePastRamp) {
  FrgGuidance g;
  g.set_boost_reference(make_boost_ref());
  g.set_boost_velocity_trim(boost_command_fade());
  NavState nav; // identity quat ⇒ tetam = psim = 0
  nav.t = 10.0; // ramp done (t ≥ 10) ⇒ full command
  const auto cmd = g.stage(SixPhase::Boost1, nav, std::nullopt);
  EXPECT_NEAR(cmd.du_pitch, 50.0 * kD2R, 1e-12); // tetac(10) = 50°
  EXPECT_NEAR(cmd.du_yaw, 67.0 * kD2R, 1e-12);   // psic = 67°
}

TEST(FrgBoostGuidance, RampScalesCommandInWindow) {
  FrgGuidance g;
  g.set_boost_reference(make_boost_ref());
  g.set_boost_velocity_trim(boost_command_fade());
  NavState nav;
  nav.t = 5.5; // mid-ramp ⇒ scale (5.5−1)/9 = 0.5
  const auto cmd = g.stage(SixPhase::Boost1, nav, std::nullopt);
  // tetac(5.5) = 60 + (50−60)·(5.5−1)/(10−1) = 55°; ×0.5 ramp.
  EXPECT_NEAR(cmd.du_pitch, 55.0 * kD2R * 0.5, 1e-12);
}

TEST(FrgBoostGuidance, ZeroBeforeRampStart) {
  FrgGuidance g;
  g.set_boost_reference(make_boost_ref());
  g.set_boost_velocity_trim(boost_command_fade());
  NavState nav;
  nav.t = 0.5; // t < 1 ⇒ du_pitch = 0
  const auto cmd = g.stage(SixPhase::Boost1, nav, std::nullopt);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
}

TEST(FrgBoostGuidance, HoldsMissionDatumsUntilFirstTableEpoch) {
  FrgBoostReference ref = make_boost_ref();
  ref.has_pre_table_hold = true;
  ref.pre_table_pitch_deg = 65.225262;
  ref.pre_table_bearing_deg = 67.29016577;
  FrgGuidance g;
  g.set_boost_reference(ref);
  g.set_boost_velocity_trim(boost_command_fade());
  NavState nav;
  nav.t = 0.5;
  const auto held = g.stage(SixPhase::Boost1, nav, std::nullopt);
  const auto held_diag = g.diagnostics();
  EXPECT_DOUBLE_EQ(held.du_pitch, 0.0); // independent t<1 control fade
  EXPECT_NEAR(held.du_yaw, 67.29016577 * kD2R, 1e-12);
  EXPECT_NEAR(held_diag.pitch_table_rad, 65.225262 * kD2R, 1e-12);
  EXPECT_EQ(held_diag.attitude_lower_index, -1);
  EXPECT_EQ(held_diag.attitude_upper_index, -1);

  nav.t = 1.0; // the first row owns its exact epoch
  (void)g.stage(SixPhase::Boost1, nav, std::nullopt);
  EXPECT_NEAR(g.diagnostics().pitch_table_rad, 60.0 * kD2R, 1e-12);
  EXPECT_EQ(g.diagnostics().attitude_lower_index, 0);
}

TEST(FrgBoostGuidance, EmptyReferenceIsZero) {
  FrgGuidance g; // no reference installed
  NavState nav;
  nav.t = 10.0;
  const auto cmd = g.stage(SixPhase::Boost1, nav, std::nullopt);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgBoostGuidance, NonBoostPhaseIgnoresReference) {
  FrgGuidance g;
  g.set_boost_reference(make_boost_ref());
  NavState nav;
  nav.t = 10.0;
  // Midcourse / terminal do NOT track the boost table (Phase C laws).
  const auto cmd = g.stage(SixPhase::MidcourseAsc, nav, std::nullopt);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

// ── Midcourse gravity-turn (v4 s_s 3/5: du_pitch = −α) ─────────────────────

using jihad::gnc_fused::frg_gravity_turn_stage;

TEST(FrgGravityTurn, DrivesAoaToZero) {
  NavState nav; // identity quat ⇒ body pitch θ = 0
  // Climbing at 45°: γ = atan2(100, 100) = 45°. α = θ − γ = −45°.
  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, -100.0);
  const auto cmd = frg_gravity_turn_stage(nav);
  // du_pitch = −α = +45° = 0.785398 rad (drive the nose down toward γ).
  EXPECT_NEAR(cmd.du_pitch, 0.7853981633974483, 1e-9);
  EXPECT_NEAR(cmd.du_yaw, 0.0, 1e-9);
}

TEST(FrgGravityTurn, ZeroBelowMinAirspeed) {
  NavState nav; // zero velocity ⇒ flow angles undefined ⇒ neutral
  const auto cmd = frg_gravity_turn_stage(nav);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgGravityTurn, RoutedByDispatcherForMidcourse) {
  FrgGuidance g;
  NavState nav;
  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, -100.0);
  const auto cmd = g.stage(SixPhase::DescentLowQ, nav, std::nullopt);
  EXPECT_NEAR(cmd.du_pitch, 0.7853981633974483, 1e-9);
}

// ── Midcourse trajectory-shaping Δγ (v4 Gama_correction, GUIDANCE.cpp:265) ──
// An LQR-style correction on the trajectory-tracking error, ADDED to the coast
// pitch command. Active only while DECELERATING (v4 vm_dot<0) and only when a
// normaliser (L_gama>0) + a reference are authored — else Δγ = 0 (bit-exact
// off, Rule #20). HONESTY: v4 defined but never called this; it is opt-in.

using jihad::gnc_fused::frg_gama_correction_stage;
using jihad::gnc_fused::FrgGamaCorrectionConfig;
using jihad::gnc_fused::FrgGamaState;

namespace {
// A flat reference: altitude = 1000 m, downrange 0→100 km, speed = 500 m/s.
FrgGamaCorrectionConfig make_gama_cfg(double L_y, double L_gama,
                                      double clamp_rad = 0.07,
                                      double ramp_s = 0.0) {
  FrgGamaCorrectionConfig c;
  c.L_x = 0.0;
  c.L_y = L_y;
  c.L_v = 0.0;
  c.L_gama = L_gama;
  c.clamp_rad = clamp_rad;
  c.ramp_s = ramp_s;
  c.reference.time_s = {0.0, 100.0};
  c.reference.downrange_m = {0.0, 100000.0};
  c.reference.altitude_m = {1000.0, 1000.0};
  c.reference.speed_mps = {500.0, 500.0};
  return c;
}
// A nav at time t, altitude alt_m (up +), climbing/level, with speed vm along
// N.
NavState gama_nav(double t_s, double alt_m, double speed_n) {
  NavState nav;
  nav.t = t_s;
  nav.pos_ned = jihad::gnc::StoredVec3(40000.0, 0.0, -alt_m);
  nav.vel_ned = jihad::gnc::StoredVec3(speed_n, 0.0, 0.0);
  return nav;
}
} // namespace

TEST(FrgGamaCorrection, InactiveByDefaultIsZero) {
  FrgGamaCorrectionConfig cfg; // L_gama = 0, empty reference ⇒ inactive
  FrgGamaState st;
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500)),
                   0.0);
  // Inactive path must not touch caller-owned state (Rule #20).
  EXPECT_FALSE(st.vm_prev.has_value());
}

TEST(FrgGamaCorrection, NeutralWithoutReference) {
  FrgGamaCorrectionConfig cfg;
  cfg.L_y = 1.0;
  cfg.L_gama = 10.0; // normaliser set, but reference EMPTY ⇒ inactive
  FrgGamaState st;
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500)),
                   0.0);
}

TEST(FrgGamaCorrection, NeutralWithoutNormaliser) {
  FrgGamaCorrectionConfig cfg = make_gama_cfg(/*L_y=*/1.0, /*L_gama=*/0.0);
  FrgGamaState st; // L_gama = 0 ⇒ inactive even with a reference
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500)),
                   0.0);
}

TEST(FrgGamaCorrection, ZeroOnFirstTickNoDeceleration) {
  FrgGamaCorrectionConfig cfg = make_gama_cfg(0.001, 10.0);
  FrgGamaState st;
  // First tick: no previous speed ⇒ vm_dot = 0 ⇒ not decelerating ⇒ 0.
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(1.0, 900, 600)),
                   0.0);
  EXPECT_TRUE(st.vm_prev.has_value()); // but the sample IS seeded
}

TEST(FrgGamaCorrection, ZeroWhileAccelerating) {
  FrgGamaCorrectionConfig cfg = make_gama_cfg(0.001, 10.0);
  FrgGamaState st;
  frg_gama_correction_stage(cfg, st, gama_nav(1.0, 900, 500)); // seed 500
  // Speed INCREASED (500→600) ⇒ vm_dot > 0 ⇒ correction stays off.
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 600)),
                   0.0);
}

TEST(FrgGamaCorrection, CorrectsUpWhenBelowReferenceAltitude) {
  // L_y=0.001, L_gama=10, no ramp. Below ref altitude (900 < 1000) ⇒ +Δγ.
  FrgGamaCorrectionConfig cfg = make_gama_cfg(0.001, 10.0);
  FrgGamaState st;
  frg_gama_correction_stage(cfg, st, gama_nav(1.0, 900, 600)); // seed 600
  // Decelerating (600→500), altitude 900, ref 1000 ⇒ dely = −100.
  // Δγ = −(L_y·dely)/L_gama = −(0.001·−100)/10 = +0.01 rad (pitch up).
  const double dg = frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500));
  EXPECT_NEAR(dg, 0.01, 1e-12);
  EXPECT_GT(dg, 0.0); // below reference ⇒ climb back
}

TEST(FrgGamaCorrection, ClampedToLimit) {
  // Huge L_y ⇒ raw command exceeds ±clamp_rad ⇒ clamped.
  FrgGamaCorrectionConfig cfg = make_gama_cfg(/*L_y=*/1.0, /*L_gama=*/10.0);
  FrgGamaState st;
  frg_gama_correction_stage(cfg, st, gama_nav(1.0, 900, 600)); // seed
  // dely=−100 ⇒ raw = −(1.0·−100)/10 = +10 rad ⇒ clamp to +0.07.
  const double dg = frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500));
  EXPECT_DOUBLE_EQ(dg, 0.07);
}

TEST(FrgGamaCorrection, RampScalesInWindow) {
  FrgGamaCorrectionConfig cfg =
      make_gama_cfg(0.001, 10.0, 0.07, /*ramp_s=*/2.0);
  FrgGamaState st;
  frg_gama_correction_stage(cfg, st, gama_nav(1.0, 900, 600)); // seed
  // First decelerating tick opens the gate: elapsed = 0 ⇒ scale 0.
  EXPECT_DOUBLE_EQ(frg_gama_correction_stage(cfg, st, gama_nav(2.0, 900, 500)),
                   0.0);
  // t=3: elapsed = 1 s of a 2 s ramp ⇒ scale 0.5 ⇒ 0.01·0.5 = 0.005.
  EXPECT_NEAR(frg_gama_correction_stage(cfg, st, gama_nav(3.0, 900, 450)),
              0.005, 1e-12);
}

TEST(FrgGamaCorrection, DispatcherAddsToMidcourseGravityTurn) {
  FrgGuidance g;
  g.set_gama_correction(make_gama_cfg(0.001, 10.0));
  // Climbing at 45° ⇒ gravity-turn du_pitch = +π/4. Seed the vm sample first.
  NavState n1;
  n1.t = 1.0;
  n1.pos_ned = jihad::gnc::StoredVec3(40000.0, 0.0, -900.0);
  n1.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, -100.0); // |v|≈141
  g.stage(SixPhase::MidcourseAsc, n1, std::nullopt);
  // Second tick: decelerating (slower) ⇒ gravity turn + Δγ.
  NavState n2 = n1;
  n2.t = 2.0;
  n2.vel_ned = jihad::gnc::StoredVec3(70.0, 0.0, -70.0); // |v|≈99 < 141
  const auto cmd = g.stage(SixPhase::MidcourseAsc, n2, std::nullopt);
  // gravity turn: γ = atan2(70,70)=45°, θ=0 ⇒ du_pitch base = +π/4.
  // Δγ: alt=900 < ref 1000 ⇒ dely=−100 ⇒ +0.01. Sum = π/4 + 0.01.
  EXPECT_NEAR(cmd.du_pitch, 0.7853981633974483 + 0.01, 1e-9);
}

TEST(FrgGamaCorrection, DispatcherBallisticEmitsGamaOnly) {
  FrgGuidance g;
  g.set_gama_correction(make_gama_cfg(0.001, 10.0));
  NavState n1 = gama_nav(1.0, 900, 600);
  g.stage(SixPhase::Ballistic, n1, std::nullopt); // seed
  const auto cmd =
      g.stage(SixPhase::Ballistic, gama_nav(2.0, 900, 500), std::nullopt);
  // Ballistic base is neutral; only Δγ appears (dely=−100 ⇒ +0.01).
  EXPECT_NEAR(cmd.du_pitch, 0.01, 1e-12);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgGamaCorrection, BallisticBitIdenticalWhenInactive) {
  FrgGuidance g; // no gama installed ⇒ Ballistic stays exactly neutral
  const auto cmd =
      g.stage(SixPhase::Ballistic, gama_nav(2.0, 900, 500), std::nullopt);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_roll, 0.0);
}

TEST(FrgGamaCorrection, ResetClearsState) {
  FrgGuidance g;
  g.set_gama_correction(make_gama_cfg(0.001, 10.0));
  g.stage(SixPhase::Ballistic, gama_nav(1.0, 900, 600), std::nullopt); // seed
  g.reset();
  // After reset the vm sample is cleared ⇒ the next tick is a "first tick"
  // again ⇒ 0 (no deceleration reference).
  EXPECT_DOUBLE_EQ(
      g.stage(SixPhase::Ballistic, gama_nav(2.0, 900, 500), std::nullopt)
          .du_pitch,
      0.0);
}

// ── Terminal biased PN (v4 M_acc_pitch_command) ────────────────────────────

using jihad::gnc::TargetState;
using jihad::gnc_fused::frg_pn_biased_stage;
using jihad::gnc_fused::FrgPnBiasedState;
using jihad::gnc_fused::FrgTerminalConfig;
using jihad::gnc_fused::FrgTerminalCommandEnvelopeBand;
using jihad::gnc_fused::FrgTerminalPitchLaw;
using jihad::gnc_fused::FrgTerminalPitchAxis;
using jihad::gnc_fused::FrgTerminalPitchGate;
using jihad::gnc_fused::FrgTerminalYawGate;

namespace {
TargetState make_target(double n, double e, double d) {
  TargetState t;
  t.pos_ned_launch = jihad::gnc::StoredVec3(n, e, d);
  t.has_pos_ned_launch = true;
  return t;
}
NavState terminal_nav(double t_s = 0.0) {
  NavState nav;
  nav.t = t_s;
  nav.pos_ned = jihad::gnc::StoredVec3(0.0, 0.0, 0.0);
  nav.vel_ned = jihad::gnc::StoredVec3(250.0, 0.0, 20.0); // fast, slight dive
  return nav;
}
} // namespace

TEST(FrgPnBiased, EmptyConfigIsZero) {
  FrgTerminalConfig cfg; // N = 0 ⇒ disabled
  FrgPnBiasedState st;
  const auto cmd = frg_pn_biased_stage(cfg, st, terminal_nav(),
                                       make_target(2000.0, 0.0, 500.0));
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgPnBiased, NoTargetIsZero) {
  FrgTerminalConfig cfg;
  cfg.N = 4.0;
  FrgPnBiasedState st;
  const auto cmd = frg_pn_biased_stage(cfg, st, terminal_nav(), std::nullopt);
  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
}

TEST(FrgPnBiased, CommandsTowardTarget) {
  FrgTerminalConfig cfg;
  cfg.N = 4.0;
  cfg.impact_angle_deg = -70.0;
  cfg.tau_pn_s = 10.0;
  cfg.accel_limit_g = 35.0;
  FrgPnBiasedState st;
  // Target 2000 m ahead, 500 m below ⇒ a real diving engagement geometry.
  const auto cmd = frg_pn_biased_stage(cfg, st, terminal_nav(),
                                       make_target(2000.0, 0.0, 500.0));
  // Rule #99: the terminal law issues a finite, non-zero pitch command.
  EXPECT_TRUE(std::isfinite(cmd.du_pitch));
  EXPECT_NE(cmd.du_pitch, 0.0);
  // Clamped to the accel cap.
  EXPECT_LE(std::abs(cmd.du_pitch), 35.0 + 1e-9);
}

TEST(FrgPnBiased, M397LosRateAccelerationMatchesArchivedEquation) {
  FrgTerminalConfig cfg;
  cfg.pitch_law = FrgTerminalPitchLaw::LosRateAcceleration;
  cfg.pitch_los_rate_scale = 1.84;
  cfg.pitch_los_rate_gain = 0.23;
  cfg.pitch_range_squared_floor_m2 = 500.0;
  cfg.pitch_axis = FrgTerminalPitchAxis::LaunchToTargetAxis;
  cfg.pitch_gate = FrgTerminalPitchGate::PositiveTargetAxisVelocity;
  cfg.accel_limit_g = 35.0;

  const NavState nav = terminal_nav();
  const auto target = make_target(2000.0, 0.0, 500.0);
  FrgPnBiasedState state;
  const auto cmd = frg_pn_biased_stage(cfg, state, nav, target);

  const double dxi = 2000.0;
  const double dyi = -500.0;
  const double vx = 250.0;
  const double vy = -20.0;
  const double los_rate =
      -(dyi * vx - dxi * vy) / (dxi * dxi + dyi * dyi);
  const double expected =
      1.84 * (los_rate * 0.23 * std::hypot(vx, vy) + 1.0);
  EXPECT_NEAR(cmd.du_pitch, expected, 1e-12);
  EXPECT_FALSE(state.initialized);  // M_acc has no biased-PN integrator.
}

TEST(FrgPnBiased, M397LosRateAccelerationUsesPressureEnvelope) {
  FrgTerminalConfig cfg;
  cfg.pitch_law = FrgTerminalPitchLaw::LosRateAcceleration;
  cfg.pitch_los_rate_scale = 1.84;
  cfg.pitch_los_rate_gain = 0.23;
  cfg.pitch_range_squared_floor_m2 = 500.0;
  cfg.pitch_axis = FrgTerminalPitchAxis::LaunchToTargetAxis;
  cfg.pitch_gate = FrgTerminalPitchGate::PositiveTargetAxisVelocity;
  cfg.accel_limit_g = 35.0;
  FrgTerminalCommandEnvelopeBand band;
  band.q_min_pa = 0.0;
  band.q_max_pa = 0.0;
  band.bias_limit_g = {{35.0}, {1.0}};
  // q_v4/0.15 with q_v4=qbar*1e-4 => qbar/1500.
  band.pitch_limit_g = {{0.0, 1.0 / 1500.0}, {1.0}};
  band.yaw_limit_g = {{15.0}, {1.0}};
  cfg.command_envelope.rising_q.push_back(band);

  FrgPnBiasedState state;
  const auto cmd = frg_pn_biased_stage(
      cfg, state, terminal_nav(), make_target(2000.0, 0.0, 500.0),
      3000.0, false);
  EXPECT_NEAR(cmd.du_pitch, 2.0, 1e-12);
}

TEST(FrgPnBiased, PressureEnvelopeLimitsRisingAndFallingAuthority) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  cfg.tau_pn_s = 10.0;
  cfg.accel_limit_g = 35.0;
  cfg.command_envelope.q_floor_pa = 10.0;
  jihad::gnc_fused::FrgTerminalCommandEnvelopeBand rising;
  rising.q_min_pa = 0.0;
  rising.q_max_pa = 0.0;
  rising.bias_limit_g = {{0.0, 9.326545e-5}, {1.0}};
  rising.pitch_limit_g = {{0.0, 1.165818125e-4}, {1.0}};
  rising.yaw_limit_g = {{0.0, 2.857142857142857e-5}, {1.0}};
  cfg.command_envelope.rising_q.push_back(rising);
  auto falling = rising;
  falling.pitch_limit_g = {{0.0, 9.326545e-5}, {1.0}};
  cfg.command_envelope.falling_q.push_back(falling);

  FrgPnBiasedState rising_state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics rising_diag;
  const auto target = make_target(10.0, 0.0, 500.0);
  const auto rising_cmd = frg_pn_biased_stage(
      cfg, rising_state, terminal_nav(), target, 10000.0, false, &rising_diag);
  EXPECT_NEAR(rising_diag.terminal_bias_limit_g, 0.9326545, 1e-9);
  EXPECT_NEAR(rising_diag.terminal_pitch_limit_g, 1.165818125, 1e-9);
  EXPECT_NEAR(rising_diag.terminal_yaw_limit_g, 0.285714285714, 1e-9);
  EXPECT_NEAR(std::abs(rising_cmd.du_pitch), rising_diag.terminal_pitch_limit_g,
              1e-9);

  FrgPnBiasedState falling_state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics falling_diag;
  const auto falling_cmd = frg_pn_biased_stage(
      cfg, falling_state, terminal_nav(), target, 10000.0, true, &falling_diag);
  EXPECT_NEAR(falling_diag.terminal_pitch_limit_g, 0.9326545, 1e-9);
  EXPECT_NEAR(std::abs(falling_cmd.du_pitch),
              falling_diag.terminal_pitch_limit_g, 1e-9);
  EXPECT_LT(std::abs(falling_cmd.du_pitch), std::abs(rising_cmd.du_pitch));
}

TEST(FrgPnBiased, LosRateYawLawMatchesIndependentSignedLegacyChannel) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  cfg.yaw_law = jihad::gnc_fused::FrgTerminalYawLaw::LosRate;
  cfg.yaw_los_rate_gain = 0.1091034;
  cfg.yaw_command_sign = -1.0;
  cfg.yaw_accel_limit_g = 15.0;
  cfg.horizontal_range_floor_m = 100.0;
  const NavState nav = terminal_nav();
  const auto target = make_target(2000.0, 1000.0, 500.0);
  FrgPnBiasedState state;
  const auto cmd = frg_pn_biased_stage(cfg, state, nav, target);

  const double horizontal_range = std::hypot(2000.0, 1000.0);
  const double lambda = std::atan2(1000.0, 2000.0);
  const double speed = 250.0;
  const double lambda_dot =
      (-speed * std::sin(0.0 - lambda)) / horizontal_range;
  const double expected = -0.1091034 * lambda_dot * speed;
  EXPECT_NEAR(cmd.du_yaw, expected, 1e-12);
  EXPECT_LT(cmd.du_yaw, 0.0);
}

TEST(FrgPnBiased, RajPitchGateRejectsTargetBehindWithoutWindingBias) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  cfg.pitch_axis = FrgTerminalPitchAxis::LaunchToTargetAxis;
  cfg.pitch_gate = FrgTerminalPitchGate::TargetAheadAndNotAbove;
  NavState nav = terminal_nav();
  nav.pos_ned = jihad::gnc::StoredVec3(1500.0, 0.0, 0.0);
  const auto target = make_target(1000.0, 0.0, 500.0);
  FrgPnBiasedState state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;

  const auto cmd =
      frg_pn_biased_stage(cfg, state, nav, target, 10000.0, false, &diag);

  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_TRUE(diag.terminal_pitch_gate_blocked);
  EXPECT_DOUBLE_EQ(diag.terminal_signed_downrange_m, -500.0);
  EXPECT_FALSE(state.initialized);
}

TEST(FrgPnBiased, RajPitchGateRejectsTargetAbove) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  cfg.pitch_axis = FrgTerminalPitchAxis::LaunchToTargetAxis;
  cfg.pitch_gate = FrgTerminalPitchGate::TargetAheadAndNotAbove;
  const auto target = make_target(1000.0, 0.0, -100.0);
  FrgPnBiasedState state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;

  const auto cmd = frg_pn_biased_stage(cfg, state, terminal_nav(), target,
                                       10000.0, false, &diag);

  EXPECT_DOUBLE_EQ(cmd.du_pitch, 0.0);
  EXPECT_TRUE(diag.terminal_pitch_gate_blocked);
  EXPECT_FALSE(state.initialized);
}

TEST(FrgPnBiased, RajYawGateRejectsNegativeTargetAxisVelocity) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  cfg.yaw_law = jihad::gnc_fused::FrgTerminalYawLaw::LosRate;
  cfg.yaw_los_rate_gain = 0.1091034;
  cfg.yaw_command_sign = -1.0;
  cfg.yaw_gate = FrgTerminalYawGate::PositiveTargetAxisVelocity;
  NavState nav = terminal_nav();
  nav.vel_ned = jihad::gnc::StoredVec3(-250.0, 0.0, 20.0);
  const auto target = make_target(2000.0, 1000.0, 500.0);
  FrgPnBiasedState state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;

  const auto cmd =
      frg_pn_biased_stage(cfg, state, nav, target, 10000.0, false, &diag);

  EXPECT_DOUBLE_EQ(cmd.du_yaw, 0.0);
  EXPECT_TRUE(diag.terminal_yaw_gate_blocked);
}

TEST(FrgPnBiased, GenericGeometryRetainsUnsignedNoGateBehaviour) {
  FrgTerminalConfig cfg;
  cfg.N = 4.5;
  cfg.impact_angle_deg = -65.0;
  NavState nav = terminal_nav();
  nav.pos_ned = jihad::gnc::StoredVec3(1500.0, 0.0, 0.0);
  const auto target = make_target(1000.0, 0.0, 500.0);
  FrgPnBiasedState state;
  jihad::gnc_fused::FrgReferenceTrackingDiagnostics diag;

  const auto cmd =
      frg_pn_biased_stage(cfg, state, nav, target, 10000.0, false, &diag);

  EXPECT_NE(cmd.du_pitch, 0.0);
  EXPECT_FALSE(diag.terminal_pitch_gate_blocked);
  EXPECT_TRUE(state.initialized);
}

TEST(FrgPnBiased, RajGravityUsesBodyAttitudeInsteadOfVelocityTangent) {
  FrgTerminalConfig generic;
  generic.N = 4.5;
  generic.impact_angle_deg = -65.0;
  FrgTerminalConfig raj = generic;
  raj.gravity_compensation =
      jihad::gnc_fused::FrgTerminalGravityCompensation::BodyAttitudeProjection;
  NavState nav = terminal_nav();
  constexpr double kPitchRad = 1.0471975511965976; // 60 degrees
  nav.quat = jihad::math::euler_to_quaternion(0.0, kPitchRad, 0.0);
  const auto target = make_target(2000.0, 0.0, 500.0);
  FrgPnBiasedState generic_state;
  FrgPnBiasedState raj_state;

  const auto generic_cmd =
      frg_pn_biased_stage(generic, generic_state, nav, target);
  const auto raj_cmd = frg_pn_biased_stage(raj, raj_state, nav, target);

  const double gamma = std::atan2(-20.0, 250.0);
  EXPECT_NEAR(generic_cmd.du_pitch - raj_cmd.du_pitch,
              std::cos(gamma) - std::cos(kPitchRad), 1e-12);
}

TEST(FrgPnBiased, BiasIntegratorAdvancesDeterministically) {
  FrgTerminalConfig cfg;
  cfg.N = 4.0;
  cfg.impact_angle_deg = -70.0;
  FrgPnBiasedState st;
  const auto tgt = make_target(2000.0, 0.0, 500.0);
  // First tick captures the bias reference (b1 = 0); later ticks integrate it.
  frg_pn_biased_stage(cfg, st, terminal_nav(0.0), tgt);
  EXPECT_TRUE(st.initialized);
  const double bref = st.bref;
  frg_pn_biased_stage(cfg, st, terminal_nav(0.02), tgt);
  // The bias integrator moved (b_int advanced) but bref is captured once.
  EXPECT_DOUBLE_EQ(st.bref, bref);
  // reset() clears the caller-owned state (Rule #20).
  FrgGuidance g;
  g.set_terminal_config(cfg);
  g.stage(SixPhase::Terminal, terminal_nav(0.0), tgt);
  g.reset();
}

TEST(FrgPnBiased, GenericAndFusedCaptureTheSameFullImpactAngleReference) {
  constexpr double kImpactDeg = -70.0;
  constexpr double kN = 4.0;
  const NavState nav = terminal_nav(0.0);
  const TargetState tgt = make_target(2000.0, 0.0, 500.0);

  jihad::gnc::PnBiasedConfig generic_cfg;
  generic_cfg.N = kN;
  generic_cfg.impact_angle_deg = kImpactDeg;
  jihad::gnc::PnBiasedGuidance generic(generic_cfg);
  (void)generic.compute(nav, tgt, /*flight_phase=*/11);

  FrgTerminalConfig fused_cfg;
  fused_cfg.N = kN;
  fused_cfg.impact_angle_deg = kImpactDeg;
  FrgPnBiasedState fused_state;
  (void)frg_pn_biased_stage(fused_cfg, fused_state, nav, tgt);

  ASSERT_TRUE(fused_state.initialized);
  EXPECT_NEAR(generic.bref(), fused_state.bref, 1e-12)
      << "primary and fused flight paths must apply the authored terminal "
         "angle with the same scale";
}

// ── Per-stage physical transverse effectiveness signs ───────────────────────
// FusedGnc emits direct fins and bypasses the allocator. Therefore the catalog
// loader supplies pitch sign(dCm/dδ) and canonical-yaw sign(-dCm/dδ) for
// each stage. They are independent because source +Y maps to canonical -Z.

using jihad::gnc_fused::FusedReserveConfig;

namespace {
// Boost1 page with a CONSTANT k_att (num=[2]/den=[1]) so the three-loop output
// is q̄-independent (clean sign check), plus the generated boost reference so
// du_pitch/du_yaw are non-zero at t≥10s. Other channels are zeroed.
FusedReserveConfig
make_boost_sign_config(jihad::Scalar boost_sign,
                       jihad::Scalar post_sep_sign = jihad::Scalar{1}) {
  FusedReserveConfig cfg;
  cfg.set_boost_reference({1.0, 10.0, 20.0}, {60.0, 50.0, 40.0},
                          {67.0, 67.0, 67.0});
  cfg.set_phase_rational_gains(/*phase=*/1, /*k_att=*/{2.0}, {1.0},
                               /*k_rate=*/{0.0}, {1.0}, /*k_int=*/{0.0}, {1.0},
                               /*k_roll=*/{0.0}, {1.0},
                               /*q_floor_pa=*/1.0);
  cfg.set_v4_bit_identical_roll_sign(); // J-FRG-PRE-P0A-FALLBACK-PURGE
  cfg.set_transverse_control_signs(boost_sign, post_sep_sign, boost_sign,
                                   post_sep_sign);
  return cfg;
}
NavState boost_flip_nav() {
  NavState nav; // identity quat ⇒ tetam = psim = 0; zero body rates
  nav.t = 10.0; // ramp done ⇒ full boost command
  nav.flight_phase = static_cast<int>(FP::PoweredAscent);
  return nav;
}
// Terminal page (phase 6): constant k_att so the biased-PN command reaches the
// fins, plus the terminal law params. Only post_sep_sign varies here.
FusedReserveConfig make_terminal_sign_config(jihad::Scalar post_sep_sign) {
  FusedReserveConfig cfg;
  cfg.set_terminal_config(4.0, -70.0, 10.0, 35.0);
  cfg.set_phase_rational_gains(/*phase=*/6, /*k_att=*/{0.5}, {1.0},
                               /*k_rate=*/{0.0}, {1.0}, /*k_int=*/{0.0}, {1.0},
                               /*k_roll=*/{0.0}, {1.0},
                               /*q_floor_pa=*/1.0);
  cfg.set_v4_bit_identical_roll_sign(); // J-FRG-PRE-P0A-FALLBACK-PURGE
  cfg.set_transverse_control_signs(jihad::Scalar{1}, post_sep_sign,
                                   jihad::Scalar{1}, post_sep_sign);
  return cfg;
}
} // namespace

TEST(FrgPitchYawControlSign, NegativeSignNegatesBoostFins) {
  const NavState nav = boost_flip_nav();
  FusedGnc positive(make_boost_sign_config(jihad::Scalar{1}));
  FusedGnc negative(make_boost_sign_config(jihad::Scalar{-1}));
  const auto fp =
      positive.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  const auto fn =
      negative.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  EXPECT_TRUE(fp.fin_cmd_direct(0) != 0.0 || fp.fin_cmd_direct(1) != 0.0 ||
              fp.fin_cmd_direct(2) != 0.0 || fp.fin_cmd_direct(3) != 0.0);
  for (int i = 0; i < 4; ++i) {
    EXPECT_NEAR(fn.fin_cmd_direct(i), -fp.fin_cmd_direct(i), 1e-12)
        << "fin " << i;
  }
}

TEST(FrgPitchYawControlSign, LegacyShortcutIsPositiveBitIdentical) {
  const NavState nav = boost_flip_nav();
  FusedReserveConfig explicit_positive =
      make_boost_sign_config(jihad::Scalar{1});
  FusedReserveConfig legacy = explicit_positive;
  legacy.set_v4_bit_identical_control_signs();
  FusedGnc a(explicit_positive);
  FusedGnc b(legacy);
  const auto fa =
      a.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  const auto fb =
      b.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  for (int i = 0; i < 4; ++i)
    EXPECT_DOUBLE_EQ(fa.fin_cmd_direct(i), fb.fin_cmd_direct(i));
}

TEST(FrgPitchYawControlSign, BoostUsesBoostSignNotPostSepSign) {
  const NavState nav = boost_flip_nav();
  FusedGnc a(make_boost_sign_config(jihad::Scalar{1}, jihad::Scalar{1}));
  FusedGnc b(make_boost_sign_config(jihad::Scalar{1}, jihad::Scalar{-1}));
  const auto fa =
      a.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  const auto fb =
      b.compute(nav, std::nullopt, static_cast<int>(FP::PoweredAscent));
  for (int i = 0; i < 4; ++i)
    EXPECT_DOUBLE_EQ(fa.fin_cmd_direct(i), fb.fin_cmd_direct(i));
}

TEST(FrgPitchYawControlSign, PostSepSignDrivesTerminalCommand) {
  NavState nav = terminal_nav(0.0);
  nav.flight_phase = static_cast<int>(FP::Impact);
  nav.stage_index = 1; // physical separation (v4 sepflg)
  FusedGnc positive(make_terminal_sign_config(jihad::Scalar{1}));
  FusedGnc negative(make_terminal_sign_config(jihad::Scalar{-1}));
  const auto tgt = make_target(2000.0, 0.0, 500.0);
  const auto fp = positive.compute(nav, tgt, static_cast<int>(FP::Impact));
  const auto fn = negative.compute(nav, tgt, static_cast<int>(FP::Impact));
  EXPECT_EQ(fp.mode, jihad::gnc::MissionMode::Terminal);
  EXPECT_EQ(fn.mode, jihad::gnc::MissionMode::Terminal);
  EXPECT_TRUE(fp.fin_cmd_direct(0) != 0.0 || fp.fin_cmd_direct(1) != 0.0 ||
              fp.fin_cmd_direct(2) != 0.0 || fp.fin_cmd_direct(3) != 0.0);
  for (int i = 0; i < 4; ++i) {
    EXPECT_NEAR(fn.fin_cmd_direct(i), -fp.fin_cmd_direct(i), 1e-12)
        << "fin " << i;
  }
}

// ── J-FRG-PRE-P0A-FALLBACK-PURGE — Rule #12/#13 adversarial matrix ──────────
//
// The roll-control sign fields on FusedReserveConfig used to default to +1,
// which silently swallowed missing catalog authoring. Per the pre-Phase-0A
// fallback purge they now have NO default and reject non-finite/zero at
// authoring; construction of FusedGnc rejects a config that never authored
// either sign.

TEST(FusedReserveConfigRollSign, RejectsNonFinite) {
  const auto nan = std::numeric_limits<jihad::Scalar>::quiet_NaN();
  const auto inf = std::numeric_limits<jihad::Scalar>::infinity();
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    EXPECT_THROW(cfg.set_roll_control_sign(nan, jihad::Scalar{1}),
                 std::invalid_argument);
  }
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    EXPECT_THROW(cfg.set_roll_control_sign(jihad::Scalar{1}, inf),
                 std::invalid_argument);
  }
}

TEST(FusedReserveConfigRollSign, RejectsZero) {
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    EXPECT_THROW(cfg.set_roll_control_sign(jihad::Scalar{0}, jihad::Scalar{1}),
                 std::invalid_argument);
  }
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    EXPECT_THROW(cfg.set_roll_control_sign(jihad::Scalar{1}, jihad::Scalar{0}),
                 std::invalid_argument);
  }
}

TEST(FusedReserveConfigRollSign, FusedGncCtorRejectsUnsetSign) {
  // Default-constructed config: neither roll sign set ⇒ ctor rejects
  // (no silent +1 fallback).
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(jihad::gnc_fused::FusedGnc{cfg}, std::invalid_argument);
  // Only one set ⇒ still rejected (post_sep still nullopt).
  jihad::gnc_fused::FusedReserveConfig cfg2;
  cfg2.roll_control_sign_boost = jihad::Scalar{1}; // direct-write, no setter
  EXPECT_THROW(jihad::gnc_fused::FusedGnc{cfg2}, std::invalid_argument);
  // Both set via the shortcut ⇒ construction succeeds.
  jihad::gnc_fused::FusedReserveConfig cfg3;
  cfg3.set_v4_bit_identical_roll_sign();
  EXPECT_NO_THROW(jihad::gnc_fused::FusedGnc{cfg3});
}

TEST(FusedReserveConfigRollSign, FusedGncCtorRejectsInvalidDirectWrite) {
  // Public aggregate fields cannot bypass the construction boundary.
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    cfg.set_transverse_control_signs(jihad::Scalar{1}, jihad::Scalar{1},
                                     jihad::Scalar{1}, jihad::Scalar{1});
    cfg.roll_control_sign_boost = jihad::Scalar{0};
    cfg.roll_control_sign_post_sep = jihad::Scalar{1};
    EXPECT_THROW(jihad::gnc_fused::FusedGnc{cfg}, std::invalid_argument);
  }
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    cfg.set_transverse_control_signs(jihad::Scalar{1}, jihad::Scalar{1},
                                     jihad::Scalar{1}, jihad::Scalar{1});
    cfg.roll_control_sign_boost = jihad::Scalar{1};
    cfg.roll_control_sign_post_sep =
        std::numeric_limits<jihad::Scalar>::quiet_NaN();
    EXPECT_THROW(jihad::gnc_fused::FusedGnc{cfg}, std::invalid_argument);
  }
  {
    jihad::gnc_fused::FusedReserveConfig cfg;
    cfg.set_transverse_control_signs(jihad::Scalar{1}, jihad::Scalar{1},
                                     jihad::Scalar{1}, jihad::Scalar{1});
    cfg.roll_control_sign_boost =
        -std::numeric_limits<jihad::Scalar>::infinity();
    cfg.roll_control_sign_post_sep = jihad::Scalar{-1};
    EXPECT_THROW(jihad::gnc_fused::FusedGnc{cfg}, std::invalid_argument);
  }
}

TEST(FusedReserveConfigRollSign, AcceptsBothSignedDirections) {
  jihad::gnc_fused::FusedReserveConfig cfg_pos_neg;
  cfg_pos_neg.set_transverse_control_signs(
      jihad::Scalar{1}, jihad::Scalar{1}, jihad::Scalar{1}, jihad::Scalar{1});
  EXPECT_NO_THROW(
      cfg_pos_neg.set_roll_control_sign(jihad::Scalar{1}, jihad::Scalar{-1}));
  EXPECT_NO_THROW(jihad::gnc_fused::FusedGnc{cfg_pos_neg});

  jihad::gnc_fused::FusedReserveConfig cfg_neg_pos;
  cfg_neg_pos.set_transverse_control_signs(
      jihad::Scalar{1}, jihad::Scalar{1}, jihad::Scalar{1}, jihad::Scalar{1});
  EXPECT_NO_THROW(
      cfg_neg_pos.set_roll_control_sign(jihad::Scalar{-1}, jihad::Scalar{1}));
  EXPECT_NO_THROW(jihad::gnc_fused::FusedGnc{cfg_neg_pos});
}

TEST(FusedReserveConfigTransverseSign, RejectsMissingZeroAndNonFinite) {
  const auto nan = std::numeric_limits<jihad::Scalar>::quiet_NaN();
  {
    FusedReserveConfig cfg;
    EXPECT_THROW(cfg.set_transverse_control_signs(
                     nan, jihad::Scalar{1}, jihad::Scalar{1},
                     jihad::Scalar{1}),
                 std::invalid_argument);
    EXPECT_THROW(cfg.set_transverse_control_signs(
                     jihad::Scalar{1}, jihad::Scalar{1}, jihad::Scalar{1},
                     jihad::Scalar{0}),
                 std::invalid_argument);
  }
  {
    FusedReserveConfig cfg;
    cfg.set_roll_control_sign(jihad::Scalar{1}, jihad::Scalar{1});
    EXPECT_THROW(FusedGnc{cfg}, std::invalid_argument);
  }
}

TEST(FusedReserveConfigTransverseSign, CanonicalisesAllSignedDirections) {
  FusedReserveConfig cfg;
  cfg.set_transverse_control_signs(jihad::Scalar{42}, jihad::Scalar{-0.25},
                                   jihad::Scalar{-7}, jihad::Scalar{0.5});
  cfg.set_roll_control_sign(jihad::Scalar{1}, jihad::Scalar{1});
  EXPECT_NO_THROW(FusedGnc{cfg});
}

// ── J-FRG causal profile: launch gate + q-history + legacy frame ──────────

TEST(FrgCausalProfile, LaunchGateUsesNavigationAndReleasesOneWay) {
  using namespace jihad::gnc_fused;
  FrgLaunchGateConfig gate;
  gate.enabled = true;
  gate.max_hold_time_s = 0.5;
  gate.max_hold_downrange_m = 20.0;
  FrgPressureTrackingConfig pressure;
  pressure.enabled = true;
  FrgPressureTrackingState state;
  NavState nav = make_nav(FP::Launch);
  nav.t = 0.25;
  nav.pos_ned = jihad::gnc::StoredVec3(5.0, 0.0, 0.0);
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::LaunchHold);
  EXPECT_FALSE(state.launch_released);

  nav.t = 0.6;
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::PrePeakLowQ);
  EXPECT_TRUE(state.launch_released);
  // Time moving backwards cannot re-arm after the one-way release latch.
  nav.t = 0.1;
  EXPECT_NE(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::LaunchHold);
}

TEST(FrgCausalProfile, RajLaunchGateUsesFixedFiringFrameLongitudinalDistance) {
  using namespace jihad::gnc_fused;
  FrgLaunchGateConfig gate;
  gate.enabled = true;
  gate.max_hold_time_s = 0.5;
  gate.max_hold_downrange_m = 20.0;
  gate.distance_metric = FrgLaunchDistanceMetric::FiringFrameLongitudinal;
  FrgPressureTrackingConfig pressure;
  pressure.enabled = true;
  FrgPressureTrackingState state;
  NavState nav = make_nav(FP::Launch);
  nav.t = 0.1;
  // Firing azimuth +90 degrees: legacy Xm is East.  The 100 m North
  // crossrange component must not release a |Xm| <= 20 m gate.
  nav.quat = jihad::gnc::StoredVec4(std::cos(M_PI / 4.0), 0.0, 0.0,
                                    std::sin(M_PI / 4.0));
  nav.pos_ned = jihad::gnc::StoredVec3(100.0, 5.0, 0.0);
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::LaunchHold);
  EXPECT_NEAR(state.launch_firing_azimuth_rad, M_PI / 2.0, 1e-12);

  // Tip-off/yaw after launch cannot rotate the fixed firing frame.
  nav.t = 0.2;
  nav.quat = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
  nav.pos_ned = jihad::gnc::StoredVec3(100.0, 10.0, 0.0);
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::LaunchHold);
}

TEST(FrgCausalProfile, PeakFlagsRequireConfiguredConsecutiveFalls) {
  using namespace jihad::gnc_fused;
  FrgLaunchGateConfig gate;
  FrgPressureTrackingConfig pressure;
  pressure.enabled = true;
  pressure.boost_low_q_threshold_pa = 50.0;
  pressure.boost_falling_confirm_samples = 3;
  FrgPressureTrackingState state;
  NavState nav = make_nav(FP::PoweredAscent);
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::PrePeakHighQ);
  EXPECT_NE(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 99.0),
            FrgPressureRegime::PostPeak);
  // A rise resets the counter.
  EXPECT_NE(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 101.0),
            FrgPressureRegime::PostPeak);
  EXPECT_NE(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 100.0),
            FrgPressureRegime::PostPeak);
  EXPECT_NE(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 99.0),
            FrgPressureRegime::PostPeak);
  EXPECT_EQ(frg_update_pressure_regime(gate, pressure, state, SixPhase::Boost1,
                                       nav, 98.0),
            FrgPressureRegime::PostPeak);
  EXPECT_TRUE(state.boost_peak_latched);
}

TEST(FrgCausalProfile, EffectiveQbarUsesBoostSpecificFloor) {
  using namespace jihad::gnc_fused;
  FrgPressureTrackingConfig cfg;
  cfg.q_floor_pa = 10.0;
  cfg.boost1_q_floor_pa = 300.0;
  EXPECT_DOUBLE_EQ(frg_effective_qbar(cfg, SixPhase::Boost1, 1.0), 300.0);
  EXPECT_DOUBLE_EQ(frg_effective_qbar(cfg, SixPhase::Boost2, 1.0), 10.0);
  EXPECT_DOUBLE_EQ(frg_effective_qbar(cfg, SixPhase::Terminal, 500.0), 500.0);
}

TEST(FrgCausalProfile, RegimeBandsSelectByPhysicalQbar) {
  using namespace jihad::gnc_fused;
  FrgRegimeGainSchedule schedule;
  auto &low =
      schedule.page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ, 0);
  low.enabled = true;
  low.q_max_pa = 200000.0;
  auto &high =
      schedule.page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ, 1);
  high.enabled = true;
  high.q_min_pa = 200000.0;
  EXPECT_EQ(schedule.select(SixPhase::Terminal,
                            FrgPressureRegime::TerminalFallingQ, 199999.0),
            &low);
  EXPECT_EQ(schedule.select(SixPhase::Terminal,
                            FrgPressureRegime::TerminalFallingQ, 200000.0),
            &high);

  // Raj's recovered boost-1 source owns five distinct q branches. The fifth
  // slot must remain reachable; a four-band container silently collapses the
  // q>=55 branch into the preceding 50<q<55 law.
  FrgRegimeGainSchedule five_band_schedule;
  for (std::size_t band = 0; band < 5; ++band) {
    auto &page = five_band_schedule.page(
        SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ, band);
    page.enabled = true;
    page.q_min_pa = static_cast<jihad::Scalar>(band) * 100000.0;
    page.q_max_pa =
        band == 4 ? 0.0 : static_cast<jihad::Scalar>(band + 1) * 100000.0;
  }
  const auto &fifth = five_band_schedule.page(
      SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ, 4);
  EXPECT_EQ(five_band_schedule.select(SixPhase::Boost1,
                                      FrgPressureRegime::PrePeakHighQ,
                                      550000.0),
            &fifth);
  EXPECT_TRUE(five_band_schedule.covers(
      SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ));
}

TEST(FrgCausalProfile, RegimeCoverageRequiresDenseZeroToInfinityBands) {
  using namespace jihad::gnc_fused;
  FrgRegimeGainSchedule schedule;
  auto &first =
      schedule.page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ, 0);
  first.enabled = true;
  first.q_min_pa = 0.0;
  first.q_max_pa = 200000.0;
  auto &second =
      schedule.page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ, 1);
  second.enabled = true;
  second.q_min_pa = 200000.0;
  second.q_max_pa = 0.0;
  EXPECT_TRUE(
      schedule.covers(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ));

  second.q_min_pa = 200001.0;
  EXPECT_FALSE(
      schedule.covers(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ));
  second.q_min_pa = 200000.0;
  second.q_max_pa = 300000.0;
  EXPECT_FALSE(
      schedule.covers(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ));
}

TEST(FrgCausalProfile, GainSurfaceUsesMachMajorBilinearInterpolation) {
  using namespace jihad::gnc_fused;
  FrgRegimeGainPage page;
  page.enabled = true;
  page.schedule.form = FrgGainForm::QRational;
  page.schedule.rational.k_inner_pitch = {{0.0}, {1.0}};
  auto &surface =
      page.gain_surfaces[static_cast<std::size_t>(FrgGainChannel::InnerPitch)];
  surface.enabled = true;
  surface.mach_axis = {1.0, 3.0};
  surface.altitude_axis_m = {0.0, 1000.0};
  // [Mach=1: 0,10], [Mach=3: 20,30].
  surface.values = {0.0, 10.0, 20.0, 30.0};
  surface.output_scale = 1.2;
  const auto baseline_gains = page.resolve(2.0, 500.0, 1000.0);
  EXPECT_DOUBLE_EQ(baseline_gains.k_inner_pitch, 18.0);
  // Rule #111 partition isolation: changing one InnerPitch surface cell
  // must influence that target channel while leaving the independent rate
  // channel untouched.
  surface.values[3] = 34.0;
  const auto perturbed_gains = page.resolve(2.0, 500.0, 1000.0);
  EXPECT_GT(perturbed_gains.k_inner_pitch, baseline_gains.k_inner_pitch);
  EXPECT_DOUBLE_EQ(perturbed_gains.k_rate, baseline_gains.k_rate);
}

TEST(FrgCausalProfile, GainSurfaceCannotBypassPostEvaluationLimit) {
  using namespace jihad::gnc_fused;
  FrgRegimeGainPage page;
  page.enabled = true;
  page.schedule.form = FrgGainForm::QRational;
  page.schedule.rational.k_inner_pitch = {{0.0}, {1.0}};
  page.schedule
      .gain_max_abs[static_cast<std::size_t>(FrgGainChannel::InnerPitch)] =
      12.0;
  auto &surface =
      page.gain_surfaces[static_cast<std::size_t>(FrgGainChannel::InnerPitch)];
  surface.enabled = true;
  surface.mach_axis = {1.0, 3.0};
  surface.altitude_axis_m = {0.0, 1000.0};
  surface.values = {30.0, 30.0, 30.0, 30.0};

  EXPECT_DOUBLE_EQ(page.resolve(2.0, 500.0, 1000.0).k_inner_pitch, 12.0);
}

TEST(FrgCausalProfile, GainSurfaceOutputScaleInfluencesOnlyTargetChannel) {
  using namespace jihad::gnc_fused;
  FrgRegimeGainPage page;
  page.enabled = true;
  page.schedule.form = FrgGainForm::QRational;
  page.schedule.rational.k_rate = {{7.0}, {1.0}};
  auto &surface =
      page.gain_surfaces[static_cast<std::size_t>(FrgGainChannel::InnerYaw)];
  surface.enabled = true;
  surface.mach_axis = {1.0, 3.0};
  surface.altitude_axis_m = {0.0, 1000.0};
  surface.values = {10.0, 10.0, 10.0, 10.0};
  surface.output_scale = 1.15;

  const auto low = page.resolve(2.0, 500.0, 1000.0);
  surface.output_scale = 1.20;
  const auto high = page.resolve(2.0, 500.0, 1000.0);
  EXPECT_NEAR(low.k_inner_yaw, 11.5, 1e-12);
  EXPECT_NEAR(high.k_inner_yaw, 12.0, 1e-12);
  EXPECT_DOUBLE_EQ(low.k_rate, high.k_rate);
}

TEST(FrgCausalProfile, InnerRateIntegratorLimitTracksPhysicalQbar) {
  using namespace jihad::gnc_fused;
  FrgThreeLoop loop;
  FrgInnerRateIntegratorConfig config;
  config.enabled = true;
  config.pitch_limit_slope_rad_per_pa = 0.001;
  loop.set_inner_rate_integrator(config);
  FrgThreeLoopGains gains;
  gains.k_inner_pitch = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 1.0, 0.0);
  const auto fins = loop.compute({}, nav, gains, 0.2, 100.0);
  EXPECT_NEAR(fins.delta_pitch, -0.1, 1e-12);
}

// Per-axis phase ownership remains independent after the causal profile has
// resolved any live source gate (such as Boost-1 pik_q).
TEST(FrgCausalProfile, InnerRatePitchAndYawAxesGateIndependently) {
  using namespace jihad::gnc_fused;
  FrgThreeLoopGains gains;
  gains.k_inner_pitch = 1.0;
  gains.k_inner_yaw = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 1.0, 1.0);

  // One resolved page: yaw axis on, pitch axis off.
  FrgThreeLoop boost;
  FrgInnerRateIntegratorConfig boost_cfg;
  boost_cfg.enabled = true;
  boost_cfg.pitch_enabled = false;
  boost_cfg.yaw_enabled = true;
  boost.set_inner_rate_integrator(boost_cfg);
  const auto boost_fins = boost.compute({}, nav, gains, 0.2, 100.0);

  // Same page with both axes on: the pitch fin MUST differ, otherwise the gate
  // is inert and the test proves nothing.
  FrgThreeLoop both;
  FrgInnerRateIntegratorConfig both_cfg = boost_cfg;
  both_cfg.pitch_enabled = true;
  both.set_inner_rate_integrator(both_cfg);
  const auto both_fins = both.compute({}, nav, gains, 0.2, 100.0);

  EXPECT_NE(boost_fins.delta_pitch, both_fins.delta_pitch);
  // Gating pitch off must NOT disturb yaw: that coupling is the defect.
  EXPECT_DOUBLE_EQ(boost_fins.delta_yaw, both_fins.delta_yaw);

  // A disabled axis HOLDS its accumulator at zero rather than merely skipping
  // the accumulation, mirroring v4's explicit `out_integ_wz = 0.`
  // (PILOT.CPP:1007). Repeated ticks must therefore not drift.
  const auto boost_fins_2 = boost.compute({}, nav, gains, 0.2, 100.0);
  EXPECT_DOUBLE_EQ(boost_fins.delta_pitch, boost_fins_2.delta_pitch);
}

TEST(FrgCausalProfile, Boost1PitchInnerRateStartsAtPressurePeakLatch) {
  using namespace jihad::gnc_fused;
  FrgInnerRateIntegratorConfig authored;
  authored.enabled = true;
  authored.pitch_enabled = true;
  authored.yaw_enabled = true;

  const auto pre_peak = frg_resolve_inner_rate_integrator(
      authored, SixPhase::Boost1, false);
  const auto post_peak = frg_resolve_inner_rate_integrator(
      authored, SixPhase::Boost1, true);
  const auto boost2 = frg_resolve_inner_rate_integrator(
      authored, SixPhase::Boost2, false);
  EXPECT_FALSE(pre_peak.pitch_enabled);
  EXPECT_TRUE(pre_peak.yaw_enabled);
  EXPECT_TRUE(post_peak.pitch_enabled);
  EXPECT_TRUE(boost2.pitch_enabled);

  FrgThreeLoop loop;
  FrgThreeLoopGains gains;
  gains.k_inner_pitch = 1.0;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 1.0, 0.0);
  loop.set_inner_rate_integrator(pre_peak);
  EXPECT_DOUBLE_EQ(loop.compute({}, nav, gains, 0.2, 100.0).delta_pitch, 0.0);
  loop.set_inner_rate_integrator(post_peak);
  EXPECT_NEAR(loop.compute({}, nav, gains, 0.2, 100.0).delta_pitch, -0.2,
              1e-12);
}

TEST(FrgCausalProfile, LegacyAxisMappingIsOptIn) {
  using namespace jihad::gnc_fused;
  NavState nav;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 2.0, 3.0);
  FrgThreeLoopGains gains;
  gains.k_rate = 1.0;
  FrgThreeLoop original;
  const auto original_fins = original.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_DOUBLE_EQ(original_fins.delta_pitch, -2.0);
  EXPECT_DOUBLE_EQ(original_fins.delta_yaw, -3.0);

  FrgThreeLoop legacy;
  FrgControlFrameConfig frame;
  frame.rate_axis_convention =
      jihad::gnc::TransverseRateAxisConvention::LegacyArrayZPitchArrayYYaw;
  legacy.set_frame(frame);
  const auto legacy_fins = legacy.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_DOUBLE_EQ(legacy_fins.delta_pitch, -3.0);
  EXPECT_DOUBLE_EQ(legacy_fins.delta_yaw, -2.0);
}

TEST(FrgCausalProfile, InertialRateReferenceAddsProjectedLaunchEarthRate) {
  using namespace jihad::gnc_fused;
  NavState nav;
  nav.lat = 0.0;
  // Body X points East and body Y points North-left. At the equator the Earth
  // rate is +North, so C_ned_to_body*omega_E = [0, -OMEGA_E, 0].
  constexpr jihad::Scalar half_sqrt_two = 0.7071067811865475244;
  nav.quat = jihad::gnc::StoredVec4(half_sqrt_two, 0.0, 0.0, half_sqrt_two);
  nav.omega_body.setZero();
  FrgThreeLoopGains gains;
  gains.k_rate = 1.0;

  FrgThreeLoop modern;
  EXPECT_DOUBLE_EQ(modern.compute({}, nav, gains, 0.0, 1000.0).delta_pitch,
                   0.0);

  FrgControlFrameConfig frame;
  frame.angular_rate_reference =
      FrgControlFrameConfig::AngularRateReference::BodyRelativeInertial;
  FrgThreeLoop inertial;
  inertial.set_frame(frame);
  const auto fins = inertial.compute({}, nav, gains, 0.0, 1000.0);
  const jihad::Scalar earth_rate =
      jihad::math::earth_rotation_rate_ned(0.0).x();
  EXPECT_NEAR(fins.delta_pitch, earth_rate, 1.0e-15);
  EXPECT_NEAR(inertial.pitch_diagnostics().rate_feedback_rad_s, -earth_rate,
              1.0e-15);
}

TEST(FrgCausalProfile,
     MissionLaunchLatitudeOverridesUnpopulatedNavigationLatitude) {
  using namespace jihad::gnc_fused;
  NavState nav;
  nav.lat = 0.0;  // default/unpopulated navigation latitude
  nav.quat = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
  nav.omega_body.setZero();
  FrgThreeLoopGains gains;
  gains.k_rate = 1.0;
  FrgControlFrameConfig frame;
  frame.angular_rate_reference =
      FrgControlFrameConfig::AngularRateReference::BodyRelativeInertial;

  FrgThreeLoop equatorial_fallback;
  equatorial_fallback.set_frame(frame);
  const auto fallback =
      equatorial_fallback.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_NEAR(fallback.delta_yaw, 0.0, 1.0e-15);

  constexpr jihad::Scalar latitude_rad =
      15.333333 * 3.14159265358979323846 / 180.0;
  FrgThreeLoop mission_bound;
  mission_bound.set_frame(frame);
  mission_bound.set_launch_frame_latitude(latitude_rad);
  const auto bound = mission_bound.compute({}, nav, gains, 0.0, 1000.0);
  const jihad::Scalar expected_yaw_rate =
      jihad::math::earth_rotation_rate_ned(latitude_rad).z();
  EXPECT_NEAR(
      mission_bound.yaw_diagnostics().rate_feedback_rad_s,
      expected_yaw_rate, 1.0e-15);
  EXPECT_NEAR(bound.delta_yaw, -expected_yaw_rate, 1.0e-15);

  // A mission reset clears filter/integrator memory, but the surveyed launch
  // site remains immutable for the run.
  mission_bound.reset();
  const auto rebound = mission_bound.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_NEAR(rebound.delta_yaw, -expected_yaw_rate, 1.0e-15);
}

TEST(FrgCausalProfile,
     LaunchInertialRollReferenceRecoversEarthRotatedSourceAttitude) {
  using namespace jihad::gnc_fused;
  constexpr jihad::Scalar kDegToRad =
      3.14159265358979323846 / 180.0;
  constexpr jihad::Scalar latitude_rad = 15.333333 * kDegToRad;
  NavState nav;
  nav.t = 0.5;
  nav.quat = jihad::gnc::StoredVec4(jihad::math::euler_to_quaternion(
      0.0, 70.0 * kDegToRad, 66.789558 * kDegToRad));

  FrgThreeLoop local;
  local.set_launch_frame_latitude(latitude_rad);
  EXPECT_NEAR(local.control_bank_angle_rad(nav), 0.0, 1.0e-15);

  FrgControlFrameConfig frame;
  frame.roll_attitude_reference =
      FrgControlFrameConfig::RollAttitudeReference::LaunchInertial;
  FrgThreeLoop inertial;
  inertial.set_frame(frame);
  inertial.set_launch_frame_latitude(latitude_rad);
  EXPECT_NEAR(inertial.control_bank_angle_rad(nav),
              4.0514818708803468e-05, 1.0e-14);
}

TEST(FrgCausalProfile, CanonicalRatesRotateBodyToRollStabilizedFrame) {
  using namespace jihad::gnc_fused;
  NavState nav;
  nav.quat = roll_quat(1.5707963267948966);
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 2.0, 3.0);
  FrgThreeLoopGains gains;
  gains.k_rate = 1.0;
  FrgControlFrameConfig frame;
  frame.rotate_rates_by_bank = true;
  FrgThreeLoop loop;
  loop.set_frame(frame);
  const auto fins = loop.compute({}, nav, gains, 0.0, 1000.0);
  // At +90° bank: [pitch_stab,yaw_stab]=[-yaw_body,+pitch_body].
  // The pure rate-damping output is the negative of those rates.
  EXPECT_NEAR(fins.delta_pitch, 3.0, 1e-12);
  EXPECT_NEAR(fins.delta_yaw, -2.0, 1e-12);
}

TEST(FrgCausalProfile, AlphaDotFeedbackAddsGravityPathTurnFromNavState) {
  using namespace jihad::gnc_fused;
  NavState nav;
  nav.lat = 0.0;
  nav.alt = 0.0;
  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, 0.0);
  nav.omega_body = jihad::gnc::StoredVec3::Zero();
  FrgThreeLoopGains gains;
  gains.k_rate = 1.0;

  FrgThreeLoop raw;
  const auto raw_fins = raw.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_DOUBLE_EQ(raw_fins.delta_pitch, 0.0);

  FrgControlFrameConfig frame;
  frame.pitch_rate_feedback =
      FrgControlFrameConfig::PitchRateFeedbackMode::AlphaDotGravityCompensated;
  FrgThreeLoop alpha_dot;
  alpha_dot.set_frame(frame);
  const auto compensated = alpha_dot.compute({}, nav, gains, 0.0, 1000.0);
  EXPECT_NEAR(compensated.delta_pitch, -0.0978, 5e-4);
  EXPECT_DOUBLE_EQ(compensated.delta_yaw, 0.0);
}

TEST(BodyAxisConvention, CanonicalPitchAndYawArePhysicalYAndZ) {
  const jihad::gnc::StoredVec3 omega(1.0, 2.0, 3.0);
  EXPECT_DOUBLE_EQ(jihad::gnc::body_roll_rate_rad_s(omega), 1.0);
  EXPECT_DOUBLE_EQ(jihad::gnc::body_pitch_rate_rad_s(omega), 2.0);
  EXPECT_DOUBLE_EQ(jihad::gnc::body_yaw_rate_rad_s(omega), 3.0);
  const auto transverse = jihad::gnc::transverse_body_rates_rad_s(omega);
  EXPECT_DOUBLE_EQ(transverse.pitch_rad_s, 2.0);
  EXPECT_DOUBLE_EQ(transverse.yaw_rad_s, 3.0);
}

TEST(BodyAxisConvention, LegacyFurYawCommandConvertsAtExplicitBoundary) {
  using jihad::gnc::YawCommandAxisConvention;
  EXPECT_DOUBLE_EQ(
      jihad::gnc::canonical_body_yaw_command(
          2.0, YawCommandAxisConvention::CanonicalFrdPositiveYawRight),
      2.0);
  EXPECT_DOUBLE_EQ(jihad::gnc::canonical_body_yaw_command(
                       2.0, YawCommandAxisConvention::LegacyFurPositiveYawLeft),
                   -2.0);
  EXPECT_DOUBLE_EQ(jihad::gnc::canonical_body_yaw_command(-3.0), -3.0);
}

TEST(BodyAxisConvention, BankTransformsAreExactInversePair) {
  constexpr std::array<double, 5> kBanks{0.0, 0.7, -0.7, 1.5707963267948966,
                                         -1.5707963267948966};
  for (const double bank : kBanks) {
    const auto stabilized =
        jihad::gnc::body_to_roll_stabilized_transverse(2.25, -3.5, bank);
    const auto body = jihad::gnc::roll_stabilized_to_body_transverse(
        stabilized.pitch_rad_s, stabilized.yaw_rad_s, bank);
    EXPECT_NEAR(body.pitch_rad_s, 2.25, 1e-12);
    EXPECT_NEAR(body.yaw_rad_s, -3.5, 1e-12);
    const double body_norm = 2.25 * 2.25 + 3.5 * 3.5;
    const double stabilized_norm =
        stabilized.pitch_rad_s * stabilized.pitch_rad_s +
        stabilized.yaw_rad_s * stabilized.yaw_rad_s;
    EXPECT_NEAR(stabilized_norm, body_norm, 1e-12);
  }
}

TEST(FrgCausalProfile, RejectsUnknownRateAxisConventionAtBoundary) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(cfg.set_profile_phase_frame(1, 2, false, false),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_frame(1, 0, false, false));
  EXPECT_NO_THROW(cfg.set_profile_phase_frame(1, 1, false, false));
}

TEST(FrgCausalProfile, RejectsUnknownYawCommandAxisConventionAtBoundary) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(cfg.set_profile_phase_yaw_command_axis_convention(1, 2),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_yaw_command_axis_convention(1, 0));
  EXPECT_NO_THROW(cfg.set_profile_phase_yaw_command_axis_convention(1, 1));
}

TEST(FrgCausalProfile, RejectsUnknownAngularRateReferenceAtBoundary) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(cfg.set_profile_phase_angular_rate_reference(1, 2),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_angular_rate_reference(1, 0));
  EXPECT_NO_THROW(cfg.set_profile_phase_angular_rate_reference(1, 1));
  EXPECT_THROW(cfg.set_profile_phase_roll_attitude_reference(1, 2),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_roll_attitude_reference(1, 0));
  EXPECT_NO_THROW(cfg.set_profile_phase_roll_attitude_reference(1, 1));
}

TEST(FrgCausalProfile, RejectsUnknownPitchRateFeedbackAtBoundary) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(cfg.set_profile_phase_pitch_rate_feedback(1, 2),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_pitch_rate_feedback(1, 0));
  EXPECT_NO_THROW(cfg.set_profile_phase_pitch_rate_feedback(1, 1));
}

TEST(FrgCausalProfile, RejectsUnknownRateFilterInitialStateAtBoundary) {
  jihad::gnc_fused::FusedReserveConfig cfg;
  EXPECT_THROW(cfg.set_profile_phase_rate_filter(1, 0, 0.25, 0.25, 0.25, 0.0,
                                                 0.0, 1.0, 2),
               std::invalid_argument);
  EXPECT_NO_THROW(cfg.set_profile_phase_rate_filter(1, 0, 0.25, 0.25, 0.25, 0.0,
                                                    0.0, 1.0, 0));
  EXPECT_NO_THROW(cfg.set_profile_phase_rate_filter(1, 0, 0.25, 0.25, 0.25, 0.0,
                                                    0.0, 1.0, 1));
}

TEST(FrgCausalProfile, TerminalLeadFilterCarriesExplicitState) {
  using namespace jihad::gnc_fused;
  constexpr const char *authored_field_token =
      "frg_control_profile.phases.*.rate_filter.lead_*";
  constexpr const char *observable_unit = "rad";
  constexpr const char *observable_frame = "virtual_fin_pitch_yaw";
  EXPECT_STREQ(authored_field_token,
               "frg_control_profile.phases.*.rate_filter.lead_*");
  EXPECT_STREQ(observable_unit, "rad");
  EXPECT_STREQ(observable_frame, "virtual_fin_pitch_yaw");

  const auto run_sequence = [](double lead_state_feedback,
                               double lead_output_prev,
                               double lead_output_raw) {
    FrgThreeLoop loop;
    FrgRateFilterConfig filter;
    filter.kind = FrgRateFilterKind::LeadSecondOrder;
    filter.lead_state_feedback = lead_state_feedback;
    filter.lead_output_prev = lead_output_prev;
    filter.lead_output_raw = lead_output_raw;
    loop.set_rate_filter(filter);

    FrgThreeLoopGains gains;
    gains.k_rate = 1.0;

    NavState first;
    first.omega_body = jihad::gnc::StoredVec3(0.0, 2.0, 3.0);
    const auto a = loop.compute({}, first, gains, 0.0, 1000.0);

    NavState second;
    second.omega_body = jihad::gnc::StoredVec3(0.0, 4.0, 5.0);
    const auto b = loop.compute({}, second, gains, 0.0, 1000.0);

    NavState third;
    third.omega_body = jihad::gnc::StoredVec3(0.0, 6.0, 7.0);
    const auto c = loop.compute({}, third, gains, 0.0, 1000.0);

    return std::array<double, 6>{a.delta_pitch, a.delta_yaw,
                                 b.delta_pitch, b.delta_yaw,
                                 c.delta_pitch, c.delta_yaw};
  };

  const auto baseline = run_sequence(0.0, 0.0, 1.0);
  const auto perturbed = run_sequence(0.5864, -0.17969, 1.22);
  const auto reset = run_sequence(0.0, 0.0, 1.0);

  EXPECT_DOUBLE_EQ(baseline[0], -2.0);
  EXPECT_DOUBLE_EQ(baseline[1], -3.0);
  EXPECT_NEAR(perturbed[0], -2.44, 1e-12);
  EXPECT_NEAR(perturbed[1], -3.66, 1e-12);
  EXPECT_NEAR(perturbed[2], -(-0.17969 * 2.0 + 1.22 * 4.0), 1e-12);
  EXPECT_NEAR(perturbed[3], -(-0.17969 * 3.0 + 1.22 * 5.0), 1e-12);
  EXPECT_NEAR(perturbed[4],
              -(-0.17969 * (0.5864 * 2.0 + 4.0) + 1.22 * 6.0),
              1e-12);
  EXPECT_NEAR(perturbed[5],
              -(-0.17969 * (0.5864 * 3.0 + 5.0) + 1.22 * 7.0),
              1e-12);

  double max_abs_delta = 0.0;
  for (std::size_t i = 0; i < baseline.size(); ++i) {
    EXPECT_DOUBLE_EQ(reset[i], baseline[i]);
    max_abs_delta = std::max(max_abs_delta, std::abs(perturbed[i] - baseline[i]));
  }
  EXPECT_GT(max_abs_delta, 0.5);
}

TEST(FrgCausalProfile, PressureCoordinateIsTypedAndSourceExact) {
  using namespace jihad::gnc_fused;
  FrgPressureTrackingConfig physical;
  NavState nav;
  nav.vel_ned = jihad::gnc::StoredVec3(30.0, 0.0, 0.0);
  EXPECT_DOUBLE_EQ(
      frg_control_pressure_coordinate_pa(physical, nav, 2200.0, 123.0), 123.0);

  FrgPressureTrackingConfig recovered;
  recovered.coordinate =
      FrgControlPressureCoordinate::RecoveredV4ControllerCoordinate;
  const double exponent = 13.99548426 + 2200.0 * 1.450427886e-4;
  const double integer_part = std::floor(exponent);
  const double expected = (900.0 / (std::pow(2.0, exponent - integer_part) *
                                    std::pow(2.0, integer_part))) *
                          10000.0;
  EXPECT_DOUBLE_EQ(
      frg_control_pressure_coordinate_pa(recovered, nav, 2200.0, 123.0),
      expected);
}

TEST(FrgCausalProfile, FullLawBlendsFromNeutralWhenLaunchGateReleases) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_roll_sign();
  cfg.configure_causal_profile(0.5, 20.0, 0, true, 10.0, 300.0, 160000.0, 6, 4);
  const auto add_page = [&cfg](SixPhase phase, FrgPressureRegime regime) {
    auto &page = cfg.control_profile.regime_gains.page(phase, regime);
    page.enabled = true;
    page.schedule.form = FrgGainForm::QRational;
    page.schedule.q_floor_pa = 10.0;
  };
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PostPeak);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PostPeak);
  add_page(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal);
  add_page(SixPhase::Ballistic, FrgPressureRegime::Nominal);
  add_page(SixPhase::DescentLowQ, FrgPressureRegime::Nominal);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);
  auto &launch_page = cfg.control_profile.regime_gains.page(
      SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  launch_page.schedule.rational.k_rate = {{1.0}, {1.0}};
  launch_page.schedule.transition_blend_s = 1.0;
  FusedGnc law(cfg);
  NavState nav = make_nav(FP::Launch);
  nav.t = 0.25;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 1.0, 1.0);
  const auto held =
      law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  EXPECT_TRUE(held.fin_cmd_direct.isZero(0.0));
  const auto held_diag = law.diagnostics_snapshot();
  EXPECT_TRUE(held_diag.frg_launch_gate_held);
  EXPECT_EQ(held_diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::LaunchHold));

  nav.t = 0.6;
  const auto released =
      law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  EXPECT_TRUE(released.fin_cmd_direct.isZero(0.0));
  EXPECT_FALSE(law.diagnostics_snapshot().frg_launch_gate_held);

  nav.t = 0.8;
  const auto blending =
      law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  EXPECT_FALSE(blending.fin_cmd_direct.isZero(0.0));
  EXPECT_LT(std::abs(law.diagnostics_snapshot().frg_active_gains[1]), 1.0);

  nav.t = 1.7;
  (void)law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  EXPECT_NEAR(law.diagnostics_snapshot().frg_active_gains[1], 1.0, 1e-12);
}

TEST(FrgCausalProfile,
     FullLawAppliesActivePageImmediatelyWhenReleaseBlendIsOff) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_roll_sign();
  cfg.configure_causal_profile(0.5, 20.0, 0, false, 10.0, 300.0, 160000.0, 6,
                               4);
  const auto add_page = [&cfg](SixPhase phase, FrgPressureRegime regime) {
    auto &page = cfg.control_profile.regime_gains.page(phase, regime);
    page.enabled = true;
    page.schedule.form = FrgGainForm::QRational;
    page.schedule.q_floor_pa = 10.0;
  };
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PostPeak);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PostPeak);
  add_page(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal);
  add_page(SixPhase::Ballistic, FrgPressureRegime::Nominal);
  add_page(SixPhase::DescentLowQ, FrgPressureRegime::Nominal);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);
  auto &launch_page = cfg.control_profile.regime_gains.page(
      SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  launch_page.schedule.rational.k_rate = {{1.0}, {1.0}};
  launch_page.schedule.transition_blend_s = 3.0;

  FusedGnc law(cfg);
  NavState nav = make_nav(FP::Launch);
  nav.t = 0.25;
  nav.omega_body = jihad::gnc::StoredVec3(0.0, 1.0, 1.0);
  (void)law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  EXPECT_TRUE(law.diagnostics_snapshot().frg_launch_gate_held);

  nav.t = 0.6;
  (void)law.compute(nav, std::nullopt, static_cast<int>(FP::Launch));
  const auto released = law.diagnostics_snapshot();
  EXPECT_FALSE(released.frg_launch_gate_held);
  EXPECT_NEAR(released.frg_active_gains[1], 1.0, 1e-12);
}

TEST(FrgCausalProfile, ExplicitTransitionBlendsOnlyAuthoredChannels) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.configure_causal_profile(0.0, 0.0, 0, false, 10.0, 10.0, 100.0, 2, 2);
  const auto add_page = [&cfg](SixPhase phase,
                               FrgPressureRegime regime) -> FrgPhaseSchedule & {
    auto &page = cfg.control_profile.regime_gains.page(phase, regime);
    page.enabled = true;
    page.schedule.form = FrgGainForm::QRational;
    page.schedule.q_floor_pa = 10.0;
    page.schedule.rational.k_att = {{10.0}, {1.0}};
    page.schedule.rational.k_rate = {{10.0}, {1.0}};
    page.schedule.rational.k_int = {{10.0}, {1.0}};
    return page.schedule;
  };
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PostPeak);
  auto &boost2_low = add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ);
  auto &boost2_high =
      add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ);
  auto &boost2_post = add_page(SixPhase::Boost2, FrgPressureRegime::PostPeak);
  add_page(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal);
  add_page(SixPhase::Ballistic, FrgPressureRegime::Nominal);
  add_page(SixPhase::DescentLowQ, FrgPressureRegime::Nominal);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);
  for (FrgPhaseSchedule *schedule : {&boost2_low, &boost2_high, &boost2_post}) {
    schedule->rational.k_att = {{2.0}, {1.0}};
    schedule->rational.k_rate = {{4.0}, {1.0}};
    schedule->rational.k_int = {{6.0}, {1.0}};
    schedule->transition_blend_s = 1.0;
    schedule->transition_from_explicit.k_rate = 1.0;
    schedule->transition_from_explicit_enabled[static_cast<std::size_t>(
        FrgGainChannel::Rate)] = true;
  }

  FusedGnc law(cfg);
  NavState nav = make_nav(FP::PoweredAscent);
  nav.air_data.valid = true;
  nav.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.mach = 1.0;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.q_dynamic_pa = 200.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;

  nav.t = 0.0;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  nav.t = 0.1;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  EXPECT_NEAR(law.diagnostics_snapshot().frg_active_gains[0], 10.0, 1e-12);

  nav.stage_index = 1;
  nav.t = 1.0;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  auto gains = law.diagnostics_snapshot().frg_active_gains;
  EXPECT_NEAR(gains[0], 2.0, 1e-12);
  EXPECT_NEAR(gains[1], 1.0, 1e-12);
  EXPECT_NEAR(gains[2], 6.0, 1e-12);

  nav.t = 1.5;
  (void)law.compute(nav, std::nullopt, nav.flight_phase);
  gains = law.diagnostics_snapshot().frg_active_gains;
  EXPECT_NEAR(gains[0], 2.0, 1e-12);
  EXPECT_NEAR(gains[1], 2.5, 1e-12);
  EXPECT_NEAR(gains[2], 6.0, 1e-12);
}

TEST(FrgCausalProfile,
     TransitionCanUseSourceThatFedImmediatelyPrecedingCausalEdge) {
  using namespace jihad::gnc_fused;
  // Rule #99 input influence: transition_from_previous_edge_source.
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.configure_causal_profile(0.0, 0.0, 0, false, 1.0, 1.0, 100.0, 2, 2);
  const auto add_page = [&cfg](SixPhase phase,
                               FrgPressureRegime regime) -> FrgPhaseSchedule & {
    auto &page = cfg.control_profile.regime_gains.page(phase, regime);
    page.enabled = true;
    page.schedule.form = FrgGainForm::QRational;
    page.schedule.q_floor_pa = 1.0;
    page.schedule.rational.k_rate = {{4.0}, {1.0}};
    return page.schedule;
  };
  auto &boost1_low =
      add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  auto &boost1_high =
      add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost1, FrgPressureRegime::PostPeak);
  auto &boost2_low =
      add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ);
  auto &boost2_high =
      add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ);
  auto &boost2_post =
      add_page(SixPhase::Boost2, FrgPressureRegime::PostPeak);
  add_page(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal);
  add_page(SixPhase::Ballistic, FrgPressureRegime::Nominal);
  add_page(SixPhase::DescentLowQ, FrgPressureRegime::Nominal);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);

  boost1_low.rational.k_rate = {{4.0}, {1.0}};
  boost1_high.rational.k_rate = {{100.0}, {1.0}};
  for (FrgPhaseSchedule *schedule :
       {&boost2_low, &boost2_high, &boost2_post}) {
    schedule->rational.k_rate = {{50.0}, {1.0}};
    schedule->transition_blend_s = 1.0;
    schedule->transition_time_origin =
        FrgTransitionTimeOrigin::PreviousSampleBoundary;
    const auto index = static_cast<std::size_t>(FrgGainChannel::Rate);
    schedule->transition_blend_max_fraction[index] = 0.2;
    schedule->transition_blend_max_fraction_enabled[index] = true;
    schedule->transition_previous_edge_source_channel[index] =
        FrgGainChannel::Rate;
    schedule->transition_previous_edge_source_scale[index] = 0.5;
    schedule->transition_previous_edge_source_enabled[index] = true;
  }

  FusedGnc law(cfg);
  NavState nav = make_nav(FP::PoweredAscent);
  nav.air_data.valid = true;
  nav.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.mach = 1.0;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;
  const auto step = [&law, &nav](double t, double q) {
    nav.t = t;
    nav.air_data.q_dynamic_pa = q;
    (void)law.compute(nav, std::nullopt, nav.flight_phase);
    return law.diagnostics_snapshot().frg_active_gains[1];
  };

  EXPECT_NEAR(step(0.0, 70.0), 0.0, 1e-12);  // deterministic launch hold
  EXPECT_NEAR(step(0.1, 70.0), 4.0, 1e-12);
  EXPECT_NEAR(step(0.2, 100.0), 100.0, 1e-12);

  // The Boost-2 transition starts from 0.5*4, because 4 was the value that
  // fed the preceding low→high edge. It must not start from the immediately
  // previous 100. Previous-sample timing gives alpha=0.1*0.2=0.02 here.
  nav.stage_index = 1;
  EXPECT_NEAR(step(0.3, 100.0), 2.0 + (50.0 - 2.0) * 0.02, 1e-12);
  EXPECT_NEAR(step(1.3, 100.0), 2.0 + (50.0 - 2.0) * 0.2, 1e-12);
}

TEST(FrgCausalProfile,
     RegimeEntryLatchCapturesPreviousResolvedGainAndHoldsIt) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_control_signs();
  cfg.configure_causal_profile(0.0, 0.0, 0, false, 1.0, 1.0, 100.0, 2, 2);
  const auto add_page = [&cfg](SixPhase phase,
                               FrgPressureRegime regime) -> FrgPhaseSchedule & {
    auto &page = cfg.control_profile.regime_gains.page(phase, regime);
    page.enabled = true;
    page.schedule.form = FrgGainForm::QRational;
    page.schedule.q_floor_pa = 1.0;
    return page.schedule;
  };
  auto &low = add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ);
  auto &high = add_page(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ);
  auto &post = add_page(SixPhase::Boost1, FrgPressureRegime::PostPeak);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ);
  add_page(SixPhase::Boost2, FrgPressureRegime::PostPeak);
  add_page(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal);
  add_page(SixPhase::Ballistic, FrgPressureRegime::Nominal);
  add_page(SixPhase::DescentLowQ, FrgPressureRegime::Nominal);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ);
  add_page(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);

  // K(q)=q makes continuous rescheduling unmistakable in the test.
  low.rational.k_att = {{0.0, 1.0}, {1.0}};
  high.rational.k_att = {{500.0}, {1.0}};
  high.rational.k_rate = {{0.0, 1.0}, {1.0}};
  high.rational.k_int_yaw = {{40.0}, {1.0}};
  high.regime_entry_latched_scale[static_cast<std::size_t>(
      FrgGainChannel::Att)] = 0.25;
  high.regime_entry_latched_source_channel[static_cast<std::size_t>(
      FrgGainChannel::Att)] = FrgGainChannel::Att;
  high.regime_entry_latched_scale_enabled[static_cast<std::size_t>(
      FrgGainChannel::Att)] = true;
  post.rational.k_att = {{900.0}, {1.0}};
  post.rational.k_rate = {{900.0}, {1.0}};
  post.rational.k_int_yaw = {{140.0}, {1.0}};
  post.rational.k_roll = {{7.0}, {1.0}};
  post.transition_blend_s = 1.0;
  post.transition_time_origin =
      FrgTransitionTimeOrigin::PreviousSampleBoundary;
  post.transition_blend_max_fraction[static_cast<std::size_t>(
      FrgGainChannel::IntegralYaw)] = 0.08;
  post.transition_blend_max_fraction_enabled[static_cast<std::size_t>(
      FrgGainChannel::IntegralYaw)] = true;
  post.regime_entry_latched_scale[static_cast<std::size_t>(
      FrgGainChannel::Att)] = 0.5;
  post.regime_entry_latched_source_channel[static_cast<std::size_t>(
      FrgGainChannel::Att)] = FrgGainChannel::Att;
  post.regime_entry_latched_scale_enabled[static_cast<std::size_t>(
      FrgGainChannel::Att)] = true;
  post.regime_entry_latched_scale[static_cast<std::size_t>(
      FrgGainChannel::Rate)] = 2.0;
  post.regime_entry_latched_source_channel[static_cast<std::size_t>(
      FrgGainChannel::Rate)] = FrgGainChannel::Rate;
  post.regime_entry_latched_scale_enabled[static_cast<std::size_t>(
      FrgGainChannel::Rate)] = true;

  FusedGnc law(cfg);
  NavState nav = make_nav(FP::PoweredAscent);
  nav.air_data.valid = true;
  nav.air_data.source = jihad::gnc::AirDataSource::ProfileDensityGroundSpeed;
  nav.air_data.mach = 1.0;
  nav.air_data.altitude_msl_m = 1000.0;
  nav.air_data.density_kg_m3 = 1.0;
  nav.air_data.speed_of_sound_mps = 300.0;
  const auto step = [&law, &nav](double t, double q) {
    nav.t = t;
    nav.air_data.q_dynamic_pa = q;
    (void)law.compute(nav, std::nullopt, nav.flight_phase);
    return law.diagnostics_snapshot();
  };

  auto diag = step(0.9, 70.0);
  ASSERT_EQ(diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::PrePeakLowQ));
  diag = step(1.0, 80.0);
  ASSERT_EQ(diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::PrePeakLowQ));
  EXPECT_NEAR(diag.frg_active_gains[0], 80.0, 1e-12);

  // Equality enters the high-q regime on this control tick.
  diag = step(1.1, 100.0);
  ASSERT_EQ(diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::PrePeakHighQ));
  EXPECT_NEAR(diag.frg_active_gains[0], 20.0, 1e-12);
  diag = step(1.2, 150.0);
  EXPECT_NEAR(diag.frg_active_gains[0], 20.0, 1e-12);
  diag = step(1.25, 200.0);
  EXPECT_NEAR(diag.frg_active_gains[0], 20.0, 1e-12);
  EXPECT_NEAR(diag.frg_active_gains[1], 200.0, 1e-12);

  diag = step(1.3, 190.0);
  ASSERT_EQ(diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::PrePeakHighQ));
  const double previous_att = diag.frg_active_gains[0];
  const double previous_rate = diag.frg_active_gains[1];
  diag = step(1.4, 180.0);
  ASSERT_EQ(diag.frg_pressure_regime,
            static_cast<int>(FrgPressureRegime::PostPeak));
  EXPECT_NEAR(diag.frg_active_gains[0], previous_att * 0.5, 1e-12);
  EXPECT_NEAR(diag.frg_active_gains[1], previous_rate * 2.0, 1e-12);
  // Previous-sample clock: entry at t=1.4 uses the preceding t=1.3 boundary,
  // hence one 0.1 s step of the 8%-capped transition is already active.
  EXPECT_NEAR(diag.frg_yaw_gain_int, 40.8, 1e-12);
  // An omitted channel enters immediately when a selective fraction map is
  // present; Raj's post-peak roll gains do not consume k_ramp.
  EXPECT_NEAR(diag.frg_active_gains[3], 7.0, 1e-12);

  const auto held = step(1.5, 120.0);
  EXPECT_NEAR(held.frg_active_gains[0], diag.frg_active_gains[0], 1e-12);
  EXPECT_NEAR(held.frg_active_gains[1], diag.frg_active_gains[1], 1e-12);
  EXPECT_NEAR(held.frg_yaw_gain_int, 41.6, 1e-12);
  const auto capped = step(2.5, 80.0);
  EXPECT_NEAR(capped.frg_yaw_gain_int, 48.0, 1e-12);
  const auto still_capped = step(3.5, 60.0);
  EXPECT_NEAR(still_capped.frg_yaw_gain_int, 48.0, 1e-12);
}

TEST(FrgCausalProfile, CrossChannelLatchStoresTypedSourceAndScale) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  auto &page = cfg.control_profile.regime_gains.page(
      SixPhase::Boost1, FrgPressureRegime::PostPeak, 0);
  page.enabled = true;
  cfg.set_regime_entry_latched_gain_source(
      static_cast<int>(SixPhase::Boost1),
      static_cast<int>(FrgPressureRegime::PostPeak), 0,
      static_cast<int>(FrgGainChannel::InnerPitch),
      static_cast<int>(FrgGainChannel::Att), 0.0774);
  const auto index = static_cast<std::size_t>(FrgGainChannel::InnerPitch);
  EXPECT_TRUE(page.schedule.regime_entry_latched_scale_enabled[index]);
  EXPECT_EQ(page.schedule.regime_entry_latched_source_channel[index],
            FrgGainChannel::Att);
  EXPECT_DOUBLE_EQ(page.schedule.regime_entry_latched_scale[index], 0.0774);
}

TEST(FrgCausalProfile,
     PreviousEdgeTransitionSourceStoresTypedSourceAndScale) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  auto &page = cfg.control_profile.regime_gains.page(
      SixPhase::Boost2, FrgPressureRegime::PostPeak, 0);
  page.enabled = true;
  page.schedule.transition_blend_s = 1.0;
  cfg.set_regime_transition_from_previous_edge_source(
      static_cast<int>(SixPhase::Boost2),
      static_cast<int>(FrgPressureRegime::PostPeak), 0,
      static_cast<int>(FrgGainChannel::RateYaw),
      static_cast<int>(FrgGainChannel::Rate), 1.2);
  const auto index = static_cast<std::size_t>(FrgGainChannel::RateYaw);
  EXPECT_TRUE(
      page.schedule.transition_previous_edge_source_enabled[index]);
  EXPECT_EQ(
      page.schedule.transition_previous_edge_source_channel[index],
      FrgGainChannel::Rate);
  EXPECT_DOUBLE_EQ(
      page.schedule.transition_previous_edge_source_scale[index], 1.2);
}

TEST(FrgCausalProfile, IncompleteProfileIsRejectedBeforeFirstCommand) {
  using namespace jihad::gnc_fused;
  FusedReserveConfig cfg;
  cfg.set_v4_bit_identical_roll_sign();
  cfg.configure_causal_profile(0.5, 20.0, 0, false, 10.0, 300.0, 160000.0, 6,
                               4);
  EXPECT_THROW(FusedGnc law(cfg), std::invalid_argument);
}

TEST(FrgOutputAllocation, AppliesRajChannelPriorityInExecutableOrder) {
  using namespace jihad::gnc_fused;
  // Rule #99 input influence: frg_control_profile.output_allocation.
  constexpr double d2r = 0.017453292519943295;
  FrgOutputAllocationConfig cfg;
  cfg.enabled = true;
  cfg.channel_budget_rad = 24.0 * d2r;
  cfg.minimum_yaw_rad = 6.0 * d2r;
  cfg.minimum_pitch_rad = 9.0 * d2r;
  cfg.minimum_roll_rad = 9.0 * d2r;
  bool alpha_latched = false;
  const FrgFinDeflections input{20.0 * d2r, 20.0 * d2r, 10.0 * d2r};
  const auto out = frg_shape_virtual_output(
      cfg, SixPhase::Boost2, false, NavState{}, 200000.0, alpha_latched, input);
  EXPECT_NEAR(out.delta_yaw, 6.0 * d2r, 1e-14);
  EXPECT_NEAR(out.delta_pitch, 9.0 * d2r, 1e-14);
  EXPECT_NEAR(out.delta_roll, 9.0 * d2r, 1e-14);
  EXPECT_FALSE(alpha_latched);
}

TEST(FrgOutputAllocation, AppliesTerminalPhysicalFinCapAfterMixing) {
  using namespace jihad::gnc_fused;
  constexpr double d2r = 0.017453292519943295;
  FrgOutputAllocationConfig cfg;
  cfg.enabled = true;
  cfg.fin_limit_rad = 25.0 * d2r;
  cfg.terminal_fin_limit_rad = 20.0 * d2r;
  cfg.terminal_fin_limit_qbar_pa = 600000.0;
  const jihad::gnc::StoredVec4 input(30.0 * d2r, -30.0 * d2r, 19.0 * d2r,
                                     -19.0 * d2r);
  const auto terminal =
      frg_limit_physical_fins(cfg, SixPhase::Terminal, 600001.0, input);
  EXPECT_NEAR(terminal(0), 20.0 * d2r, 1e-14);
  EXPECT_NEAR(terminal(1), -20.0 * d2r, 1e-14);
  EXPECT_DOUBLE_EQ(terminal(2), input(2));
  EXPECT_DOUBLE_EQ(terminal(3), input(3));

  const auto boost =
      frg_limit_physical_fins(cfg, SixPhase::Boost1, 700000.0, input);
  EXPECT_NEAR(boost(0), 25.0 * d2r, 1e-14);
  EXPECT_NEAR(boost(1), -25.0 * d2r, 1e-14);
}

TEST(FrgOutputAllocation, BoostAlphaGuardLatchesOnlyBeforePeak) {
  using namespace jihad::gnc_fused;
  constexpr double d2r = 0.017453292519943295;
  FrgOutputAllocationConfig cfg;
  cfg.enabled = true;
  cfg.channel_budget_rad = 24.0 * d2r;
  cfg.minimum_yaw_rad = 6.0 * d2r;
  cfg.minimum_pitch_rad = 9.0 * d2r;
  cfg.minimum_roll_rad = 9.0 * d2r;
  cfg.boost_alpha_roll_guard_enabled = true;
  cfg.boost_alpha_guard_start_s = 1.0;
  cfg.boost_alpha_guard_qbar_pa = 100000.0;
  cfg.boost_alpha_trip_rad = 7.0 * d2r;
  cfg.boost_alpha_roll_limit_rad = 4.0 * d2r;
  NavState nav;
  nav.t = 2.0;
  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, 100.0 * std::tan(8.0 * d2r));
  bool alpha_latched = false;
  const FrgFinDeflections input{0.0, 0.0, 10.0 * d2r};
  const auto tripped = frg_shape_virtual_output(
      cfg, SixPhase::Boost1, false, nav, 50000.0, alpha_latched, input);
  EXPECT_TRUE(alpha_latched);
  EXPECT_NEAR(tripped.delta_roll, 4.0 * d2r, 1e-14);

  nav.vel_ned = jihad::gnc::StoredVec3(100.0, 0.0, 0.0);
  const auto latched = frg_shape_virtual_output(
      cfg, SixPhase::Boost1, false, nav, 50000.0, alpha_latched, input);
  EXPECT_NEAR(latched.delta_roll, 4.0 * d2r, 1e-14);

  const auto after_peak = frg_shape_virtual_output(
      cfg, SixPhase::Boost1, true, nav, 50000.0, alpha_latched, input);
  EXPECT_NEAR(after_peak.delta_roll, 10.0 * d2r, 1e-14);
}

TEST(FrgOutputAllocation, BallisticNeutralizesPitchAndYawOnly) {
  using namespace jihad::gnc_fused;
  FrgOutputAllocationConfig cfg;
  cfg.enabled = true;
  cfg.channel_budget_rad = 1.0;
  cfg.zero_pitch_yaw_in_ballistic = true;
  bool alpha_latched = false;
  const auto out = frg_shape_virtual_output(cfg, SixPhase::Ballistic, true,
                                            NavState{}, 0.0, alpha_latched,
                                            FrgFinDeflections{0.2, -0.3, 0.1});
  EXPECT_DOUBLE_EQ(out.delta_pitch, 0.0);
  EXPECT_DOUBLE_EQ(out.delta_yaw, 0.0);
  EXPECT_DOUBLE_EQ(out.delta_roll, 0.1);
}

} // namespace
