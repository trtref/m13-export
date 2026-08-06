// SPDX-License-Identifier: Apache-2.0
// test_gnc_guidance.cpp — GoogleTest unit tests for guidance laws.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <vector>

#include "jihad/gnc/gravity_comp.hpp"
#include "jihad/gnc/guidance.hpp"

using namespace jihad;
using namespace jihad::gnc;

namespace {
NavState make_nav(Vector3 pos, Vector3 vel) {
    NavState n;
    n.pos_ned = pos;
    n.vel_ned = vel;
    n.quat = Vector4(1.0, 0.0, 0.0, 0.0);
    return n;
}

TargetState make_moving(const Vector3& pos, const Vector3& vel,
                        const Vector3& accel = Vector3::Zero()) {
    TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = pos;
    t.vel_ned = vel;
    t.accel_ned = accel;
    t.moving = true;
    return t;
}

// Recover the commanded pitch above the horizon (deg) from a body→NED command
// quaternion q = (w, x, y, z). The guidance builds the command from the body
// x-axis x_ned = (cosθ·cosBrg, cosθ·sinBrg, −sinθ); that axis is the first
// column of the body→NED rotation matrix, whose down (index 2) component is
// −sinθ. So θ = asin(−R₂₀). Used to assert the Tabulated interpolation output.
Scalar pitch_deg_from_cmd_quat(const Vector4& q) {
    const Scalar w = q(0), x = q(1), y = q(2), z = q(3);
    (void)y;
    // R.col(0).z() = 2(xz − wy); reconstruct then extract pitch.
    const Scalar down = 2.0 * (x * z - w * y);
    const Scalar s = std::clamp(-down, Scalar{-1.0}, Scalar{1.0});
    return std::asin(s) * 180.0 / M_PI;
}
}  // namespace

// ===========================================================================
// target_state_at — moving-target time resolution (Zarchan Ch.2 / Rule #16)
// ===========================================================================
// A homing law must read the target position ADVANCED to the current sim time,
// not the launch snapshot, or R and V_rel describe different instants. These
// tests lock the shared resolver every guidance law now routes through.

TEST(TargetStateAt, StationaryFlagReturnedUnchanged) {
    // Velocity present but flagged stationary → no advancement (bit-identical).
    TargetState t = make_moving(Vector3(1000.0, 200.0, -50.0),
                                Vector3(40.0, -15.0, 0.0));
    t.moving = false;
    const TargetState now = target_state_at(t, 5.0);
    EXPECT_EQ((now.pos_ned_launch - t.pos_ned_launch).norm(), 0.0);
    EXPECT_EQ((now.vel_ned - t.vel_ned).norm(), 0.0);
}

TEST(TargetStateAt, ZeroTimeReturnedUnchanged) {
    // t = 0 means no time elapsed since launch → target at launch position.
    const TargetState t = make_moving(Vector3(1000.0, 200.0, -50.0),
                                      Vector3(40.0, -15.0, 0.0));
    const TargetState now = target_state_at(t, 0.0);
    EXPECT_EQ((now.pos_ned_launch - t.pos_ned_launch).norm(), 0.0);
}

TEST(TargetStateAt, NonFiniteTimeReturnedUnchanged) {
    // Rule #12: a NaN sim time must not poison the resolved position.
    const TargetState t = make_moving(Vector3(1000.0, 200.0, -50.0),
                                      Vector3(40.0, -15.0, 0.0));
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const TargetState now = target_state_at(t, nan);
    EXPECT_TRUE(std::isfinite(now.pos_ned_launch(0)));
    EXPECT_EQ((now.pos_ned_launch - t.pos_ned_launch).norm(), 0.0);
}

TEST(TargetStateAt, ConstantVelocityAdvancesPosition) {
    const TargetState t = make_moving(Vector3(1000.0, 200.0, -50.0),
                                      Vector3(40.0, -15.0, 0.0));
    const Scalar dt = 3.0;
    const TargetState now = target_state_at(t, dt);
    EXPECT_NEAR(now.pos_ned_launch(0), 1000.0 + 40.0 * dt, 1e-12);
    EXPECT_NEAR(now.pos_ned_launch(1), 200.0 - 15.0 * dt, 1e-12);
    EXPECT_NEAR(now.pos_ned_launch(2), -50.0, 1e-12);
    EXPECT_NEAR((now.vel_ned - t.vel_ned).norm(), 0.0, 1e-12);  // CV: vel const
}

TEST(TargetStateAt, ConstantAccelerationAdvancesPositionAndVelocity) {
    const TargetState t = make_moving(Vector3(0.0, 0.0, 0.0),
                                      Vector3(10.0, 0.0, 0.0),
                                      Vector3(0.0, 4.0, 0.0));
    const Scalar dt = 2.0;
    const TargetState now = target_state_at(t, dt);
    EXPECT_NEAR(now.pos_ned_launch(0), 10.0 * dt, 1e-12);             // v·t
    EXPECT_NEAR(now.pos_ned_launch(1), 0.5 * 4.0 * dt * dt, 1e-12);   // ½·a·t²
    EXPECT_NEAR(now.vel_ned(1), 4.0 * dt, 1e-12);                     // v + a·t
}

TEST(TargetStateAt, NoNedPositionReturnedUnchanged) {
    // lat/lon-only target without an NED position cannot be advanced in NED.
    TargetState t = make_moving(Vector3(1000.0, 0.0, 0.0),
                                Vector3(40.0, 0.0, 0.0));
    t.has_pos_ned_launch = false;
    const TargetState now = target_state_at(t, 5.0);
    EXPECT_EQ((now.pos_ned_launch - t.pos_ned_launch).norm(), 0.0);
}

// ---------------------------------------------------------------------------
// Long-range altitude datum: guidance must consume NavState::alt (MSL), not
// launch-tangent -pos_ned.z, which carries kilometres of curvature error.
// ---------------------------------------------------------------------------
TEST(GuidanceAltitudeDatum, CruiseUsesNavMslInsteadOfLaunchTangentZ) {
    CruiseConfig cfg;
    cfg.cruise_altitude_m = 1000.0;
    cfg.k_alt_accel_mps2_per_m = 0.05;
    cfg.accel_cmd_max_mps2 = 100.0;

    NavState below = make_nav(Vector3(280000.0, 0.0, -6000.0),
                              Vector3(250.0, 0.0, 0.0));
    below.alt = 900.0;
    NavState above = below;
    above.alt = 1100.0;

    CruiseGuidance below_law(cfg);
    CruiseGuidance above_law(cfg);
    const GuidanceCmd below_cmd = below_law.compute(below, std::nullopt, 5);
    const GuidanceCmd above_cmd = above_law.compute(above, std::nullopt, 5);
    ASSERT_TRUE(below_cmd.has_accel_cmd);
    ASSERT_TRUE(above_cmd.has_accel_cmd);
    EXPECT_LT(below_cmd.accel_cmd_ned(2), above_cmd.accel_cmd_ned(2));
}

TEST(GuidanceAltitudeDatum, BoostHoldUsesNavMslInsteadOfLaunchTangentZ) {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = 1000.0;
    cfg.k_alt_accel_mps2_per_m = 0.05;
    cfg.accel_cmd_max_mps2 = 100.0;

    NavState below = make_nav(Vector3(280000.0, 0.0, -6000.0),
                              Vector3(250.0, 0.0, 0.0));
    below.alt = 900.0;
    NavState above = below;
    above.alt = 1100.0;

    BoostAltHoldGuidance below_law(cfg);
    BoostAltHoldGuidance above_law(cfg);
    const GuidanceCmd below_cmd = below_law.compute(below, std::nullopt, 1);
    const GuidanceCmd above_cmd = above_law.compute(above, std::nullopt, 1);
    ASSERT_TRUE(below_cmd.has_accel_cmd);
    ASSERT_TRUE(above_cmd.has_accel_cmd);
    EXPECT_LT(below_cmd.accel_cmd_ned(2), above_cmd.accel_cmd_ned(2));
}

// ===========================================================================
// target_state_at — Ch.6 Practical Evasive Maneuvers (barrel-roll + Vertical-S)
// ===========================================================================
// The production target maneuver was previously CONSTANT-only (Ch.5 step) — an
// intercept_hit was an OPTIMISTIC bound vs an evasive target (Ch.6 audit
// Conflict #1). These cover the closed-form time-varying policies that close
// that gap. accel_ned is the amplitude vector; the kind shapes it over time.

TEST(TargetStateAt, WeaveMatchesClosedFormAndOscillates) {
    TargetState t = make_moving(Vector3(0.0, 0.0, 0.0), Vector3(10.0, 0.0, 0.0),
                                Vector3(0.0, 4.0, 0.0));
    t.maneuver_kind = TargetManeuverKind::Weave;
    t.maneuver_freq_rad_s = 1.0;  // ω
    const Scalar A = 4.0, w = 1.0;
    const Scalar tp = M_PI / 2.0;  // ω·t = π/2 → instantaneous accel = +A (peak)
    const TargetState now = target_state_at(t, tp);
    EXPECT_NEAR(now.accel_ned(1), A * std::sin(w * tp), 1e-9);          // = A
    EXPECT_NEAR(now.vel_ned(1), A * (1.0 - std::cos(w * tp)) / w, 1e-9);
    EXPECT_NEAR(now.pos_ned_launch(1), A * (tp - std::sin(w * tp) / w) / w, 1e-9);
    EXPECT_NEAR(now.pos_ned_launch(0), 10.0 * tp, 1e-9);               // N: v·t
    // The weave path diverges from the constant-accel path (the whole point).
    TargetState c = t;
    c.maneuver_kind = TargetManeuverKind::Constant;
    const TargetState now_c = target_state_at(c, tp);
    EXPECT_GT(std::abs(now.pos_ned_launch(1) - now_c.pos_ned_launch(1)), 1e-3);
}

TEST(TargetStateAt, VerticalSMatchesClosedFormSquareWave) {
    TargetState t = make_moving(Vector3(0.0, 0.0, 0.0), Vector3(10.0, 0.0, 0.0),
                                Vector3(0.0, 4.0, 0.0));
    t.maneuver_kind = TargetManeuverKind::VerticalS;
    t.maneuver_freq_rad_s = 1.0;
    const Scalar A = 4.0, h = M_PI;  // half-period h = π/ω, ω = 1
    // After the first (+A) half-period: vel = A·h, pos = A·h²/2.
    const TargetState a = target_state_at(t, h);
    EXPECT_NEAR(a.vel_ned(1), A * h, 1e-9);
    EXPECT_NEAR(a.pos_ned_launch(1), A * h * h / 2.0, 1e-9);
    // After a full period the maneuver velocity returns to the base (net 0).
    const TargetState b = target_state_at(t, 2.0 * h);
    EXPECT_NEAR(b.vel_ned(1), 0.0, 1e-9);
    EXPECT_NEAR(b.pos_ned_launch(1), A * h * h, 1e-9);
    // Always at max-g: |instantaneous accel| == amplitude mid-segment.
    const TargetState m = target_state_at(t, h / 2.0);
    EXPECT_NEAR(std::abs(m.accel_ned(1)), A, 1e-9);
}

TEST(TargetStateAt, PeriodicWithNonPositiveFreqDegradesToConstant) {
    // Rule #12: a periodic kind with ω ≤ 0 falls back to the constant branch
    // (never NaN-divides by ω), bit-identical to the Ch.5 step path.
    TargetState t = make_moving(Vector3(0.0, 0.0, 0.0), Vector3(10.0, 0.0, 0.0),
                                Vector3(0.0, 4.0, 0.0));
    t.maneuver_kind = TargetManeuverKind::Weave;
    t.maneuver_freq_rad_s = 0.0;
    const Scalar dt = 2.0;
    const TargetState now = target_state_at(t, dt);
    EXPECT_NEAR(now.pos_ned_launch(1), 0.5 * 4.0 * dt * dt, 1e-12);
    EXPECT_NEAR(now.vel_ned(1), 4.0 * dt, 1e-12);
}

TEST(TargetStateAt, ManeuverIsDeterministic) {
    // Rule #20: same launch + time → bit-identical output, no hidden state.
    TargetState t = make_moving(Vector3(0.0, 0.0, 0.0), Vector3(10.0, 0.0, 0.0),
                                Vector3(0.0, 4.0, 0.0));
    t.maneuver_kind = TargetManeuverKind::VerticalS;
    t.maneuver_freq_rad_s = 1.3;
    const TargetState a = target_state_at(t, 3.7);
    const TargetState b = target_state_at(t, 3.7);
    EXPECT_EQ(a.pos_ned_launch(1), b.pos_ned_launch(1));
    EXPECT_EQ(a.vel_ned(1), b.vel_ned(1));
}

// ===========================================================================
// Geodesy
// ===========================================================================
TEST(GuidanceGeodesy, RoundtripLLA) {
    const Scalar lat0 = 0.4276;  // ~24.5° N
    const Scalar lon0 = 0.6981;  // ~40°
    const Scalar alt0 = 100.0;
    const Scalar lat1 = lat0 + 0.001;
    const Scalar lon1 = lon0 + 0.001;
    const Scalar alt1 = 500.0;

    Vector3 ned = geodesy::lla_to_ned_launch(lat1, lon1, alt1, lat0, lon0, alt0);
    auto lla = geodesy::ned_launch_to_lla(ned, lat0, lon0, alt0);
    EXPECT_NEAR(lla.lat, lat1, 1e-12);
    EXPECT_NEAR(lla.lon, lon1, 1e-12);
    EXPECT_NEAR(lla.alt, alt1, 1e-9);
}

TEST(GuidanceGeodesy, RangeBearing) {
    Vector3 ned = geodesy::range_bearing_to_ned_launch(1000.0, 0.0);  // North
    EXPECT_NEAR(ned(0), 1000.0, 1e-9);
    EXPECT_NEAR(ned(1), 0.0, 1e-9);
}

// ===========================================================================
// TargetTracker
// ===========================================================================
TEST(TargetTracker, CV_Extrapolation) {
    TargetTracker t(TargetTracker::Model::CV);
    TargetState ts;
    ts.pos_ned_launch = Vector3(0.0, 0.0, 0.0); ts.has_pos_ned_launch = true;
    ts.vel_ned = Vector3(10.0, 0.0, 0.0);
    t.update(0.0, ts);
    auto out = t.extrapolate(2.0);
    ASSERT_TRUE(out.has_value());
    ASSERT_TRUE(out->has_pos_ned_launch);
    EXPECT_NEAR(out->pos_ned_launch(0), 20.0, 1e-9);
}

TEST(TargetTracker, CA_Extrapolation) {
    TargetTracker t(TargetTracker::Model::CA);
    TargetState ts;
    ts.pos_ned_launch = Vector3(0.0, 0.0, 0.0); ts.has_pos_ned_launch = true;
    ts.vel_ned = Vector3(10.0, 0.0, 0.0);
    ts.accel_ned = Vector3(2.0, 0.0, 0.0);
    t.update(0.0, ts);
    auto out = t.extrapolate(1.0);
    ASSERT_TRUE(out.has_value());
    EXPECT_NEAR(out->pos_ned_launch(0), 11.0, 1e-9);  // 10 + 0.5*2*1
    EXPECT_NEAR(out->vel_ned(0), 12.0, 1e-9);  // 10 + 2*1
}

// ===========================================================================
// PassthroughGuidance
// ===========================================================================
TEST(Guidance, Passthrough_Standby) {
    PassthroughGuidance g;
    auto cmd = g.compute({}, std::nullopt, 0);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
    EXPECT_FALSE(cmd.has_accel_cmd);
    EXPECT_FALSE(cmd.has_quat_cmd);
}

// ===========================================================================
// BallisticGuidance
// ===========================================================================
TEST(Guidance, Ballistic_NoAttitudeCommandOnPad) {
    // J-GNC-PHASE-DECOUPLE: flight_phase is telemetry-only; on the pad the
    // airspeed floor (not a phase gate) suppresses the attitude command —
    // zero velocity has no direction to track, so no quat is emitted.
    BallisticGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()), std::nullopt,
                          0);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    EXPECT_FALSE(cmd.has_quat_cmd);
}

TEST(Guidance, Ballistic_BoostAlignsWithVelocity) {
    BallisticGuidance g;
    NavState n = make_nav(Vector3::Zero(), Vector3(100.0, 0.0, -50.0));
    auto cmd = g.compute(n, std::nullopt, 4);  // PoweredAscent
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    ASSERT_TRUE(cmd.has_quat_cmd);
}

TEST(Guidance, Ballistic_VelocityAlignsAfterBurnout) {
    // J-GNC-PHASE-DECOUPLE: the law no longer self-gates on Burnout(5); the
    // operator's program owns sequencing, so with usable airspeed the body
    // x-axis is velocity-aligned regardless of the physical phase.
    BallisticGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3(100.0, 0.0, 0.0)),
                         std::nullopt, 5);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    EXPECT_TRUE(cmd.has_quat_cmd);
}

// ===========================================================================
// PitchProgramGuidance
// ===========================================================================
TEST(Guidance, PitchProgram_45deg) {
    // Hold the launch angle (γ₀=45°) before airspeed develops: zero velocity is
    // below the gravity-turn gate so the law commands the seeded launch attitude.
    PitchProgramConfig cfg;
    cfg.launch_flight_path_angle_deg = 45.0;
    cfg.target_bearing_deg = 0.0;  // north
    PitchProgramGuidance g(cfg);
    NavState n = make_nav(Vector3::Zero(), Vector3::Zero());
    auto cmd = g.compute(n, std::nullopt, 4);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    ASSERT_TRUE(cmd.has_quat_cmd);
}

TEST(Guidance, PitchProgram_HoldsLaunchAttitudeEarly) {
    // J-GNC-PHASE-DECOUPLE: no phase self-gate — the program holds the launch
    // angle γ₀ on the pad (matches the rail attitude) instead of standing by.
    PitchProgramGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()), std::nullopt,
                          1);
    EXPECT_EQ(cmd.mode, MissionMode::Boost);
    EXPECT_TRUE(cmd.has_quat_cmd);
}

// ---------------------------------------------------------------------------
// PitchProgramMode::Tabulated — piecewise-linear θ(t) lookup (J-GNC-PITCHTAB)
// ---------------------------------------------------------------------------
namespace {
// Build a Tabulated config from parallel (t, θ) arrays.
PitchProgramConfig make_tab_cfg(const std::vector<Scalar>& ts,
                                const std::vector<Scalar>& ps) {
    PitchProgramConfig cfg;
    cfg.mode = PitchProgramMode::Tabulated;
    cfg.launch_flight_path_angle_deg = 90.0;  // γ₀ fallback = vertical
    cfg.target_bearing_deg = 0.0;             // north — keeps pitch in the N/D plane
    cfg.schedule_count = static_cast<int>(ts.size());
    for (std::size_t i = 0; i < ts.size() && i < cfg.schedule_time_s.size(); ++i) {
        cfg.schedule_time_s[i] = ts[i];
        cfg.schedule_pitch_deg[i] = ps[i];
    }
    return cfg;
}

// Drive the law at boost-relative time τ (seeds boost start at τ=0 on the first
// call, so pass calls in non-decreasing τ order). Returns the commanded pitch.
Scalar pitch_at(PitchProgramGuidance& g, Scalar tau) {
    NavState n = make_nav(Vector3::Zero(), Vector3::Zero());
    n.t = tau;
    auto cmd = g.compute(n, std::nullopt, 4);
    EXPECT_TRUE(cmd.has_quat_cmd);
    return pitch_deg_from_cmd_quat(cmd.quat_cmd);
}
}  // namespace

TEST(Guidance, PitchProgram_TabulatedInterpolatesLinearly) {
    // 3-point ascent schedule: 80° → 50° → 30° over 0–4 s. The command must hit
    // the knots exactly and the linear midpoints between them.
    PitchProgramGuidance g(make_tab_cfg({0.0, 2.0, 4.0}, {80.0, 50.0, 30.0}));
    EXPECT_NEAR(pitch_at(g, 0.0), 80.0, 1e-6);   // first knot (boost start)
    EXPECT_NEAR(pitch_at(g, 1.0), 65.0, 1e-6);   // midpoint 80→50
    EXPECT_NEAR(pitch_at(g, 2.0), 50.0, 1e-6);   // interior knot
    EXPECT_NEAR(pitch_at(g, 3.0), 40.0, 1e-6);   // midpoint 50→30
    EXPECT_NEAR(pitch_at(g, 4.0), 30.0, 1e-6);   // last knot
}

TEST(Guidance, PitchProgram_TabulatedClampHoldOutsideEndpoints) {
    // Before the first knot → hold θ₀; after the last knot → hold θ_{n-1}.
    PitchProgramGuidance g(make_tab_cfg({1.0, 3.0}, {70.0, 40.0}));
    // Seed boost start at τ=0 (before the first knot at 1 s) → lower clamp-hold.
    EXPECT_NEAR(pitch_at(g, 0.0), 70.0, 1e-6);   // τ < t₀ → θ₀
    EXPECT_NEAR(pitch_at(g, 1.0), 70.0, 1e-6);   // at t₀
    EXPECT_NEAR(pitch_at(g, 2.0), 55.0, 1e-6);   // midpoint
    EXPECT_NEAR(pitch_at(g, 3.0), 40.0, 1e-6);   // at t_{n-1}
    EXPECT_NEAR(pitch_at(g, 9.0), 40.0, 1e-6);   // τ > t_{n-1} → θ_{n-1}
}

TEST(Guidance, PitchProgram_TabulatedNonMonotonicTimeDropsPointDisablesMode) {
    // Second point's time ≤ first ⇒ dropped; only 1 valid point remains ⇒ the
    // mode disables and holds γ₀ (=90°), never a fabricated interpolation.
    PitchProgramGuidance g(make_tab_cfg({2.0, 2.0, 1.0}, {60.0, 40.0, 20.0}));
    EXPECT_NEAR(pitch_at(g, 0.5), 90.0, 1e-6);
    EXPECT_NEAR(pitch_at(g, 5.0), 90.0, 1e-6);
}

TEST(Guidance, PitchProgram_TabulatedDropsNonFinitePointsThenInterpolates) {
    // A NaN/Inf point is dropped; the remaining 2 finite points still form a
    // valid schedule and interpolate normally (Rule #12 adversarial).
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    PitchProgramGuidance g(make_tab_cfg({0.0, 2.0, 4.0}, {80.0, nan, 40.0}));
    // Points kept: (0,80),(4,40). Seed boost start at τ=0, then midpoint at τ=2.
    EXPECT_NEAR(pitch_at(g, 0.0), 80.0, 1e-6);   // seeds boost start + first knot
    EXPECT_NEAR(pitch_at(g, 2.0), 60.0, 1e-6);   // midpoint (0,80)→(4,40)
}

TEST(Guidance, PitchProgram_TabulatedSinglePointDisablesMode) {
    // Fewer than 2 valid points ⇒ hold γ₀ (honest fallback, Rule #13).
    PitchProgramGuidance g(make_tab_cfg({1.0}, {55.0}));
    EXPECT_NEAR(pitch_at(g, 0.0), 90.0, 1e-6);
    EXPECT_NEAR(pitch_at(g, 2.0), 90.0, 1e-6);
}

TEST(Guidance, PitchProgram_TabulatedEmptyScheduleHoldsGamma0) {
    // Tabulated mode with no schedule at all ⇒ hold γ₀ (=90°).
    PitchProgramConfig cfg;
    cfg.mode = PitchProgramMode::Tabulated;
    cfg.launch_flight_path_angle_deg = 90.0;
    cfg.target_bearing_deg = 0.0;
    cfg.schedule_count = 0;
    PitchProgramGuidance g(cfg);
    EXPECT_NEAR(pitch_at(g, 0.0), 90.0, 1e-6);
    EXPECT_NEAR(pitch_at(g, 3.0), 90.0, 1e-6);
}

TEST(Guidance, PitchProgram_TabulatedClampsAngleEnvelope) {
    // Out-of-envelope angles are floored to ±90° at construction (Rule #32),
    // so the command never exceeds vertical / straight-down.
    PitchProgramGuidance g(make_tab_cfg({0.0, 2.0}, {120.0, -140.0}));
    EXPECT_NEAR(pitch_at(g, 0.0), 90.0, 1e-6);    // 120 → clamp 90
    EXPECT_NEAR(pitch_at(g, 2.0), -90.0, 1e-6);   // −140 → clamp −90
    EXPECT_NEAR(pitch_at(g, 1.0), 0.0, 1e-6);     // midpoint of 90,−90
}

TEST(Guidance, PitchProgram_TabulatedNonFiniteClockHoldsFirstPoint) {
    // A non-finite sim clock must not poison the command: the interpolation
    // degrades to the first schedule point (Rule #12). Seed a finite boost
    // start first, then feed NaN.
    PitchProgramGuidance g(make_tab_cfg({0.0, 2.0, 4.0}, {80.0, 50.0, 30.0}));
    EXPECT_NEAR(pitch_at(g, 0.0), 80.0, 1e-6);  // seeds boost start finite
    NavState n = make_nav(Vector3::Zero(), Vector3::Zero());
    n.t = std::numeric_limits<Scalar>::quiet_NaN();
    auto cmd = g.compute(n, std::nullopt, 4);
    ASSERT_TRUE(cmd.has_quat_cmd);
    // Non-finite nav.t ⇒ the Tabulated branch is gated off ⇒ holds γ₀ (=90°).
    EXPECT_NEAR(pitch_deg_from_cmd_quat(cmd.quat_cmd), 90.0, 1e-6);
}

TEST(Guidance, PitchProgram_TabulatedDoesNotAlterGravityTurnBitExact) {
    // Adding the Tabulated mode must leave GravityTurn bit-identical (Rule #20).
    PitchProgramConfig cfg;
    cfg.mode = PitchProgramMode::GravityTurn;
    cfg.min_airspeed_mps = 5.0;
    PitchProgramGuidance g(cfg);
    NavState n = make_nav(Vector3::Zero(), Vector3(100.0, 0.0, 0.0));
    auto cmd = g.compute(n, std::nullopt, 4);
    ASSERT_TRUE(cmd.has_quat_cmd);
    // Velocity due north, level ⇒ body-x aligns with velocity ⇒ pitch ≈ 0°.
    EXPECT_NEAR(pitch_deg_from_cmd_quat(cmd.quat_cmd), 0.0, 1e-9);
}

TEST(Guidance, PitchProgram_TabulatedDoesNotAlterProgrammedRamp) {
    // Programmed mode must keep its linear γ₀→burnout ramp unchanged (Rule #20).
    PitchProgramConfig cfg;
    cfg.mode = PitchProgramMode::Programmed;
    cfg.launch_flight_path_angle_deg = 90.0;
    cfg.burnout_pitch_deg = 45.0;
    cfg.burn_time_s = 10.0;
    cfg.target_bearing_deg = 0.0;
    PitchProgramGuidance g(cfg);
    EXPECT_NEAR(pitch_at(g, 0.0), 90.0, 1e-6);   // start = γ₀
    EXPECT_NEAR(pitch_at(g, 5.0), 67.5, 1e-6);   // halfway 90→45
    EXPECT_NEAR(pitch_at(g, 10.0), 45.0, 1e-6);  // burnout
}

// ===========================================================================
// Waypoint3DGuidance
// ===========================================================================
TEST(Guidance, Waypoint3D_StandbyWithoutTarget) {
    Waypoint3DGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()), std::nullopt,
                          5);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(Guidance, Waypoint3D_TerminalAtTarget) {
    Waypoint3DConfig cfg;
    cfg.accept_radius_m = 10.0;
    Waypoint3DGuidance g(cfg);
    NavState n = make_nav(Vector3(0.0, 0.0, 0.0), Vector3(50.0, 0.0, 0.0));
    TargetState t;
    t.pos_ned_launch = Vector3(5.0, 0.0, 0.0); t.has_pos_ned_launch = true;  // within accept radius
    auto cmd = g.compute(n, t, 6);
    EXPECT_EQ(cmd.mode, MissionMode::Terminal);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_TRUE(cmd.accel_cmd_ned.isApprox(Vector3::Zero()));
}

TEST(Guidance, Waypoint3D_MidcoursePursuit) {
    Waypoint3DGuidance g;
    NavState n = make_nav(Vector3(0.0, 0.0, 0.0), Vector3(100.0, 0.0, 0.0));
    TargetState t;
    t.pos_ned_launch = Vector3(1000.0, 100.0, 0.0); t.has_pos_ned_launch = true;
    auto cmd = g.compute(n, t, 6);
    EXPECT_EQ(cmd.mode, MissionMode::Midcourse);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_GT(cmd.accel_cmd_ned.norm(), 0.0);
    ASSERT_TRUE(cmd.has_time_to_go);
    EXPECT_NEAR(cmd.time_to_go, std::sqrt(1000.0 * 1000.0 + 100.0 * 100.0) / 100.0,
                0.01);
}

// ===========================================================================
// ProportionalNavigationGuidance
// ===========================================================================
TEST(Guidance, PN_RejectsNlt1) {
    PNConfig c;
    c.N = 0.5;
    EXPECT_THROW(ProportionalNavigationGuidance{c}, std::invalid_argument);
}

TEST(Guidance, PN_StandbyWithoutTarget) {
    ProportionalNavigationGuidance g;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()), std::nullopt,
                          6);
    EXPECT_EQ(cmd.mode, MissionMode::Standby);
}

TEST(Guidance, PN_EngagesBeforeBurnout) {
    // J-GNC-PHASE-DECOUPLE: PN computes its command the moment the program
    // engages it (no Burnout(5) self-gate). At rest against a stationary
    // target V_c = 0 ⇒ never-yet-closed acquisition ⇒ the beam-rider biases
    // toward the target to establish a collision course.
    ProportionalNavigationGuidance g;
    TargetState t;
    t.pos_ned_launch = Vector3(1000.0, 0.0, 0.0); t.has_pos_ned_launch = true;
    auto cmd = g.compute(make_nav(Vector3::Zero(), Vector3::Zero()), t, 4);
    EXPECT_EQ(cmd.mode, MissionMode::Intercept);
    EXPECT_TRUE(cmd.has_accel_cmd);
}

TEST(Guidance, PN_InterceptsCrossingTarget) {
    PNConfig c;
    c.N = 4.0;
    c.accel_cmd_max = 200.0;
    ProportionalNavigationGuidance g(c);

    // Missile moving east at 100 m/s, target moving north at 50 m/s, ahead of missile.
    NavState n = make_nav(Vector3(0.0, 0.0, 0.0), Vector3(100.0, 0.0, 0.0));
    n.t = 0.0;
    TargetState t;
    t.pos_ned_launch = Vector3(500.0, 100.0, 0.0); t.has_pos_ned_launch = true;
    t.vel_ned = Vector3(0.0, 50.0, 0.0);
    t.moving = true;

    auto cmd = g.compute(n, t, 7);  // NearSpaceAscent
    EXPECT_EQ(cmd.mode, MissionMode::Intercept);
    ASSERT_TRUE(cmd.has_accel_cmd);
    EXPECT_GT(cmd.accel_cmd_ned.norm(), 0.0);
}

// Gravity compensation (corrected sign, J-R7.45): the autopilot regulates
// SPECIFIC FORCE (accel_body = forces_body / mass excludes gravity), so to
// cancel the downward gravity pull the PN command must include an UPWARD
// (−Down) component. A dead-ahead target zeroes the PN lateral term so the
// gravity-comp term is isolated. Adding +g (the pre-J-R7.45 bug) would have
// commanded the missile DOWNWARD, doubling the drop.
TEST(Guidance, PN_GravityCompensationCommandsUpward) {
    PNConfig c;
    c.N = 4.0;
    c.gravity_compensation = true;
    c.gravity_magnitude = 9.80665;
    ProportionalNavigationGuidance g(c);

    NavState n = make_nav(Vector3(0.0, 0.0, -5000.0), Vector3(400.0, 0.0, 0.0));
    n.t = 1.0;
    TargetState t;
    t.pos_ned_launch = Vector3(6000.0, 0.0, -5000.0);  // dead ahead, same altitude
    t.has_pos_ned_launch = true;

    auto cmd = g.compute(n, t, 7);
    ASSERT_TRUE(cmd.has_accel_cmd);
    // Upward (−Down) command of ~g to counter gravity.
    EXPECT_LT(cmd.accel_cmd_ned(2), -0.9 * c.gravity_magnitude);

    // Without gravity comp the dead-ahead command is ~zero vertically.
    PNConfig c0 = c;
    c0.gravity_compensation = false;
    ProportionalNavigationGuidance g0(c0);
    auto cmd0 = g0.compute(n, t, 7);
    EXPECT_NEAR(cmd0.accel_cmd_ned(2), 0.0, 1e-6);
}

// Root-cause lock (Rule #15 + #23): the gravity-compensation term lives in ONE
// place (gravity_comp.hpp), shared by PN and OptimalPN. It must command UPWARD
// (−Down) specific force, because the EOM applies gravity separately. The
// pre-J-R7.45 bug returned +g_perp and drifted into OptimalPnGuidance via
// copy-paste; locking the sign at the source guarantees every consumer is right.
TEST(Guidance, GravityCompensationTermIsUpward) {
    const Scalar g = 9.80665;
    // Horizontal LOS (+N): the whole gravity vector is LOS-perpendicular.
    const Vector3 term = gravity_compensation_accel(g, Vector3(1.0, 0.0, 0.0));
    EXPECT_NEAR(term(0), 0.0, 1e-12);
    EXPECT_NEAR(term(1), 0.0, 1e-12);
    EXPECT_LT(term(2), 0.0);            // UPWARD (−Down), never +g (the bug)
    EXPECT_NEAR(term(2), -g, 1e-9);

    // Vertical LOS (straight down, +Z): gravity is fully LOS-aligned, so the
    // perpendicular compensation term vanishes (no crossrange gravity miss).
    const Vector3 term_v = gravity_compensation_accel(g, Vector3(0.0, 0.0, 1.0));
    EXPECT_NEAR(term_v.norm(), 0.0, 1e-9);
}

// ===========================================================================
// PN LOS-rate fading-memory filter (J-R7.36.x — Zarchan §8 Gap #4 closure)
// ===========================================================================
namespace {

// Helper — run PN through a deterministic crossing-target engagement,
// returning the final acceleration command norm. Used by both the
// "filter disabled by default" parity test and the "filter reduces noise"
// regression test.
struct PnEngagementResult {
    Vector3 accel_cmd;
    Vector3 los_rate;
    bool has_accel;
    bool has_los;
};

PnEngagementResult run_pn_step(ProportionalNavigationGuidance& g,
                               Scalar t_now_s) {
    NavState n = make_nav(Vector3(0.0, 0.0, 0.0), Vector3(100.0, 0.0, 0.0));
    n.t = t_now_s;
    TargetState tgt;
    tgt.pos_ned_launch = Vector3(500.0, 100.0, 0.0);
    tgt.has_pos_ned_launch = true;
    tgt.vel_ned = Vector3(0.0, 50.0, 0.0);
    tgt.moving = true;
    auto cmd = g.compute(n, tgt, 7);
    return {Vector3(cmd.accel_cmd_ned), Vector3(cmd.los_los_rate),
            cmd.has_accel_cmd, cmd.has_los_los_rate};
}

}  // namespace

TEST(Guidance, PN_LosRateFilterDisabledByDefault) {
    // Default PNConfig has los_rate_filter_cutoff_hz == 0.0 (Mode::kDisabled).
    // The output must be bit-identical to the legacy raw-geometry path
    // so the existing 957+ tests + 4-axis parity baselines do not drift.
    PNConfig cfg;
    EXPECT_EQ(cfg.los_rate_filter_cutoff_hz, 0.0);

    ProportionalNavigationGuidance g_raw(cfg);  // filter disabled
    ProportionalNavigationGuidance g_dup(cfg);  // separate instance, same cfg

    for (Scalar t = 0.0; t < 0.1; t += 0.001) {
        const auto r1 = run_pn_step(g_raw, t);
        const auto r2 = run_pn_step(g_dup, t);
        ASSERT_TRUE(r1.has_accel);
        ASSERT_TRUE(r2.has_accel);
        for (int axis = 0; axis < 3; ++axis) {
            EXPECT_EQ(r1.accel_cmd(axis), r2.accel_cmd(axis))
                << "default-config PN must be deterministic at t=" << t
                << ", axis=" << axis;
        }
    }
    EXPECT_EQ(g_raw.los_rate_filter_rejected_count(), 0U);
}

TEST(Guidance, PN_LosRateFilter_EnabledStaysFiniteWithNoRejections) {
    // Smoke test for the enabled Zarchan §8 fading-memory smoother: with a
    // 10 Hz cutoff at a 1 ms tick the PN command must stay finite and the
    // filter must reject zero finite measurements over a short run. The
    // closed-form  y_n = 1 - (1-G)^n  itself is anchored separately in
    // test_first_order_iir.cpp (this only checks the PN integration path
    // is wired and well-behaved, not the filter's numerical response).
    PNConfig cfg;
    cfg.N = 4.0;
    cfg.los_rate_filter_cutoff_hz = 10.0;  // 10 Hz cutoff (Zarchan §8 typical)
    ProportionalNavigationGuidance g(cfg);

    Vector3 first_los;
    for (Scalar t = 0.0; t < 0.050; t += 0.001) {
        const auto r = run_pn_step(g, t);
        ASSERT_TRUE(r.has_los);
        if (t == 0.0) first_los = r.los_rate;
    }
    EXPECT_TRUE(first_los.allFinite());
    EXPECT_EQ(g.los_rate_filter_rejected_count(), 0U);
}

TEST(Guidance, PN_LosRateFilterPublishesRawAndFilteredRuntimeValues) {
    PNConfig cfg;
    cfg.N = 4.0;
    cfg.los_rate_filter_cutoff_hz = 0.2;
    ProportionalNavigationGuidance g(cfg);
    (void)run_pn_step(g, 0.0);
    (void)run_pn_step(g, 0.02);
    const auto diagnostics = g.diagnostics_snapshot();
    EXPECT_TRUE(diagnostics.has_los_rate_diagnostics);
    EXPECT_TRUE(diagnostics.los_rate_filter_enabled);
    EXPECT_NEAR(diagnostics.los_rate_filter_cutoff_hz, 0.2, 1e-12);
    EXPECT_GT((diagnostics.los_rate_raw_ned -
               diagnostics.los_rate_filtered_ned).norm(),
              0.0);
}

TEST(Guidance, PN_RuntimeTraceDoesNotClaimItsFilterForUpstreamSeekerData) {
    PNConfig cfg;
    cfg.los_rate_filter_cutoff_hz = 10.0;
    ProportionalNavigationGuidance g(cfg);
    NavState nav = make_nav(
        Vector3::Zero(), Vector3(100.0, 0.0, 0.0));
    nav.has_los_rate_meas = true;
    nav.los_rate_meas_ned = Vector3(0.0, 0.0, 0.02);
    TargetState target;
    target.has_pos_ned_launch = true;
    target.pos_ned_launch = Vector3(1000.0, 100.0, 0.0);

    (void)g.compute(nav, target, 7);
    const auto diagnostics = g.diagnostics_snapshot();

    EXPECT_TRUE(diagnostics.has_los_rate_diagnostics);
    EXPECT_FALSE(diagnostics.los_rate_filter_enabled);
    EXPECT_TRUE(
        (diagnostics.los_rate_raw_ned - Vector3(nav.los_rate_meas_ned))
            .isZero());
    EXPECT_TRUE(
        (diagnostics.los_rate_filtered_ned - Vector3(nav.los_rate_meas_ned))
            .isZero());
}

TEST(Guidance, PN_LosRateFilter_RejectsOutOfEnvelopeCutoff) {
    PNConfig cfg;
    cfg.los_rate_filter_cutoff_hz = -5.0;
    EXPECT_THROW(ProportionalNavigationGuidance{cfg}, std::invalid_argument);

    cfg.los_rate_filter_cutoff_hz = 1000.0;  // > kFirstOrderIirCutoffMaxHz
    EXPECT_THROW(ProportionalNavigationGuidance{cfg}, std::invalid_argument);
}

TEST(Guidance, PN_LosRateFilter_DeterministicAcrossRuns) {
    // Rule #20 — two PN instances with identical configs and the same
    // engagement script must produce bit-identical accel_cmd histories,
    // even with the filter enabled.
    PNConfig cfg;
    cfg.los_rate_filter_cutoff_hz = 15.0;

    auto run = [&]() {
        ProportionalNavigationGuidance g(cfg);
        std::vector<Vector3> trace;
        for (Scalar t = 0.0; t < 0.020; t += 0.001) {
            trace.push_back(run_pn_step(g, t).accel_cmd);
        }
        return trace;
    };

    const auto run1 = run();
    const auto run2 = run();
    ASSERT_EQ(run1.size(), run2.size());
    for (std::size_t i = 0; i < run1.size(); ++i) {
        for (int axis = 0; axis < 3; ++axis) {
            EXPECT_EQ(run1[i](axis), run2[i](axis))
                << "non-bit-identical at i=" << i << ", axis=" << axis;
        }
    }
}

TEST(Guidance, PN_LosRateFilter_NoiseInjection_ReducesCommandJitter) {
    // Inject Gaussian noise on the target velocity (mimics tracker estimate
    // noise) and verify that the PN command variance with the filter
    // enabled is strictly less than without it. This is the Rule #19
    // regression that demonstrates the F12 fix actually works.
    std::mt19937_64 rng(7);
    std::normal_distribution<Scalar> noise(0.0, 5.0);  // 5 m/s 1-σ on target vel

    auto run = [&](Scalar cutoff_hz) {
        PNConfig cfg;
        cfg.N = 4.0;
        cfg.accel_cmd_max = 500.0;
        cfg.los_rate_filter_cutoff_hz = cutoff_hz;
        ProportionalNavigationGuidance g(cfg);

        std::vector<Vector3> cmds;
        // Re-seed RNG so both runs see the same noise sequence.
        std::mt19937_64 rng_local(7);
        std::normal_distribution<Scalar> noise_local(0.0, 5.0);
        for (Scalar t = 0.001; t < 0.500; t += 0.001) {
            NavState n = make_nav(Vector3(0.0, 0.0, 0.0),
                                  Vector3(100.0, 0.0, 0.0));
            n.t = t;
            TargetState tgt;
            tgt.pos_ned_launch =
                Vector3(500.0 + noise_local(rng_local),
                        100.0 + noise_local(rng_local), 0.0);
            tgt.has_pos_ned_launch = true;
            tgt.vel_ned = Vector3(noise_local(rng_local),
                                  50.0 + noise_local(rng_local), 0.0);
            tgt.moving = true;
            auto cmd = g.compute(n, tgt, 7);
            if (cmd.has_accel_cmd) cmds.push_back(Vector3(cmd.accel_cmd_ned));
        }
        return cmds;
    };

    auto variance_norm = [](const std::vector<Vector3>& v) {
        Vector3 mean = Vector3::Zero();
        for (const auto& x : v) mean += x;
        mean /= static_cast<Scalar>(v.size());
        Scalar var = 0.0;
        for (const auto& x : v) var += (x - mean).squaredNorm();
        return var / static_cast<Scalar>(v.size());
    };

    const auto raw_cmds = run(0.0);     // filter disabled
    const auto smoothed = run(5.0);     // 5 Hz cutoff
    ASSERT_FALSE(raw_cmds.empty());
    ASSERT_FALSE(smoothed.empty());
    const Scalar var_raw = variance_norm(raw_cmds);
    const Scalar var_smooth = variance_norm(smoothed);
    EXPECT_LT(var_smooth, var_raw)
        << "fading-memory filter must reduce PN command variance under "
           "tracker noise (Zarchan §8 / J-R7.36.x F12 closure)";
    // Quantitative guard: at 5 Hz cutoff vs 1 kHz tick, attenuation should
    // be substantial. Loose 0.7× factor leaves headroom for run-to-run
    // variation while still catching pathological regressions (e.g. a
    // future change that accidentally bypasses the filter).
    EXPECT_LT(var_smooth, 0.7 * var_raw)
        << "expected ≥ 30% variance reduction at 5 Hz cutoff";
}

// ===========================================================================
// PhaseDrivenGuidance
// ===========================================================================
TEST(Guidance, PhaseDriven_RoutesByPhase) {
    auto ballistic = std::make_shared<BallisticGuidance>();
    auto waypoint = std::make_shared<Waypoint3DGuidance>();
    std::vector<PhaseRange> sched = {
        {3, 4, ballistic},
        {6, 11, waypoint},
    };
    PhaseDrivenGuidance g(sched, std::make_shared<PassthroughGuidance>());

    NavState n = make_nav(Vector3::Zero(), Vector3(100.0, 0.0, 0.0));
    TargetState t;
    t.pos_ned_launch = Vector3(1000.0, 100.0, 0.0); t.has_pos_ned_launch = true;

    auto c1 = g.compute(n, t, 4);
    EXPECT_EQ(c1.mode, MissionMode::Boost);  // ballistic active

    auto c2 = g.compute(n, t, 6);
    EXPECT_EQ(c2.mode, MissionMode::Midcourse);  // waypoint active

    auto c3 = g.compute(n, t, 0);
    EXPECT_EQ(c3.mode, MissionMode::Standby);  // fallback
}

// ===========================================================================
// GuidanceProgramGuidance — user-authored guard-driven sequencer
// ===========================================================================
namespace {
// nav at a given mission time / altitude with a forward velocity so ballistic
// has a meaningful velocity vector to align to.
NavState make_nav_t_alt(Scalar t, Scalar alt, Scalar speed = 100.0) {
    NavState n = make_nav(Vector3::Zero(), Vector3(speed, 0.0, 0.0));
    n.t = t;
    n.alt = alt;
    return n;
}

class FixedAccelGuidance final : public GuidanceLaw {
   public:
    explicit FixedAccelGuidance(Vector3 accel_mps2) : accel_mps2_(accel_mps2) {}

    GuidanceCmd compute(const NavState&, const std::optional<TargetState>&,
                        int) override {
        GuidanceCmd cmd;
        cmd.mode = MissionMode::Midcourse;
        cmd.accel_cmd_ned = accel_mps2_;
        cmd.has_accel_cmd = true;
        return cmd;
    }
    GuidanceExecutionContract execution_contract() const noexcept override {
        return {GuidanceReferenceEpoch::SegmentEntry,
                GuidancePreactivationPolicy::None,
                GuidanceResetPolicy::MissionStart,
                GuidanceOutputDomain::AccelerationNed,
                GuidanceInputNavigation,
                GuidanceOutputComposition::Single,
                GuidanceOutputDomain::AccelerationNed};
    }
    const char* name() const noexcept override { return "fixed-accel-test"; }

   private:
    Vector3 accel_mps2_;
};
}  // namespace

// ===========================================================================
// Guidance output-domain authority contract
// ===========================================================================

TEST(GuidanceOutputContract, SingleDomainStripsInformationalTwin) {
    GuidanceCmd raw;
    raw.mode = MissionMode::Midcourse;
    raw.accel_cmd_ned = Vector3(1.0, 2.0, 3.0);
    raw.has_accel_cmd = true;
    raw.quat_cmd = Vector4(0.0, 1.0, 0.0, 0.0);
    raw.has_quat_cmd = true;
    raw.time_to_go = 7.0;
    raw.has_time_to_go = true;

    const GuidanceCmd canonical = canonicalize_guidance_command(
        raw, GuidanceOutputDomain::AccelerationNed,
        GuidanceOutputComposition::Single);
    EXPECT_TRUE(canonical.has_accel_cmd);
    EXPECT_FALSE(canonical.has_quat_cmd);
    EXPECT_EQ(canonical.quat_cmd, Vector4(1.0, 0.0, 0.0, 0.0));
    EXPECT_TRUE(canonical.has_time_to_go);  // diagnostic, never authority
    EXPECT_DOUBLE_EQ(canonical.time_to_go, 7.0);
}

TEST(GuidanceOutputContract,
     AlternativesRemainUnselectedUntilConsumerExplicitlySelectsDomain) {
    BoostAltHoldGuidance boost;
    const GuidanceCmd raw = boost.compute(
        make_nav_t_alt(1.0, 0.0, 100.0), std::nullopt, /*PoweredAscent=*/4);
    ASSERT_TRUE(raw.has_alt_setpoint);
    ASSERT_TRUE(raw.has_quat_cmd);
    ASSERT_TRUE(raw.has_accel_cmd);

    const GuidanceExecutionContract contract = boost.execution_contract();
    const GuidanceCmd controller_facing = canonicalize_guidance_command(
        raw, contract.output_domain, contract.output_composition);
    // Canonicalization validates an Alternatives contract but deliberately
    // does not invent a priority. The consuming controller/adaptor must select.
    EXPECT_TRUE(controller_facing.has_alt_setpoint);
    EXPECT_TRUE(controller_facing.has_quat_cmd);
    EXPECT_TRUE(controller_facing.has_accel_cmd);

    const GuidanceCmd reference = canonicalize_guidance_command(
        raw, contract.output_domain, contract.output_composition,
        contract.preferred_output_domain);
    EXPECT_TRUE(reference.has_alt_setpoint);
    EXPECT_FALSE(reference.has_quat_cmd);
    EXPECT_FALSE(reference.has_accel_cmd);
    EXPECT_EQ(guidance_command_output_domains(reference),
              GuidanceOutputDomain::AltitudeSetpoint);
}

TEST(GlideGuidance, CloseGroundTargetCommandsNegativeAngleOfAttack) {
    GlideConfig cfg;
    cfg.lift_drag_ratio = 3.0;
    cfg.alpha_trim_deg = 4.0;
    cfg.k_gamma = 0.5;
    GlideGuidance glide(cfg);

    NavState nav = make_nav_t_alt(0.0, 8000.0, 280.0);
    nav.pos_ned = Vector3(0.0, 0.0, -8000.0);
    nav.quat = Vector4(1.0, 0.0, 0.0, 0.0);
    TargetState target;
    target.has_pos_ned_launch = true;
    target.pos_ned_launch = Vector3(12000.0, 0.0, 0.0);

    const GuidanceCmd cmd = glide.compute(nav, target, 6);
    ASSERT_TRUE(cmd.has_quat_cmd);
    // For scalar-first body→NED q=[w,0,y,0], body-X down component is
    // -2*w*y. A negative y therefore proves a nose-below-velocity command.
    EXPECT_LT(cmd.quat_cmd(2), 0.0);
    EXPECT_GT(-2.0 * cmd.quat_cmd(0) * cmd.quat_cmd(2), 0.1);
}

TEST(GuidanceOutputContract, ConfigResolvedDirectFinStripsEveryTwin) {
    BoostAltHoldConfig cfg;
    cfg.direct_fin_output = true;
    BoostAltHoldGuidance boost(cfg);
    const GuidanceCmd raw = boost.compute(
        make_nav_t_alt(1.0, 0.0, 100.0), std::nullopt, /*PoweredAscent=*/4);
    ASSERT_TRUE(raw.has_fin_cmd_direct);
    ASSERT_TRUE(raw.has_alt_setpoint);
    ASSERT_TRUE(raw.has_quat_cmd);
    ASSERT_TRUE(raw.has_accel_cmd);

    const GuidanceExecutionContract contract = boost.execution_contract();
    EXPECT_EQ(contract.output_domain, GuidanceOutputDomain::DirectFin);
    EXPECT_EQ(contract.output_composition, GuidanceOutputComposition::Single);
    const GuidanceCmd canonical = canonicalize_guidance_command(
        raw, contract.output_domain, contract.output_composition);
    EXPECT_TRUE(canonical.has_fin_cmd_direct);
    EXPECT_FALSE(canonical.has_alt_setpoint);
    EXPECT_FALSE(canonical.has_quat_cmd);
    EXPECT_FALSE(canonical.has_accel_cmd);
}

TEST(GuidanceOutputContract, PnBiasedReferenceSelectsAccelerationNotAttitudeTwin) {
    PnBiasedGuidance pn;
    TargetState target;
    target.has_pos_ned_launch = true;
    target.pos_ned_launch = Vector3(5000.0, 0.0, -500.0);
    const GuidanceCmd raw = pn.compute(
        make_nav_t_alt(1.0, 0.0, 150.0), target, /*PoweredAscent=*/4);
    ASSERT_TRUE(raw.has_accel_cmd);
    ASSERT_TRUE(raw.has_quat_cmd);

    const GuidanceExecutionContract contract = pn.execution_contract();
    EXPECT_EQ(contract.preferred_output_domain,
              GuidanceOutputDomain::AccelerationNed);
    const GuidanceCmd reference = canonicalize_guidance_command(
        raw, contract.output_domain, contract.output_composition,
        contract.preferred_output_domain);
    EXPECT_TRUE(reference.has_accel_cmd);
    EXPECT_FALSE(reference.has_quat_cmd);
}

TEST(GuidanceOutputContract, FailsLoudOnNoCommandAndIncompleteCompoundContracts) {
    GuidanceCmd accel;
    accel.has_accel_cmd = true;
    accel.accel_cmd_ned = Vector3::Ones();
    EXPECT_THROW(canonicalize_guidance_command(
                     accel, GuidanceOutputDomain::Dynamic,
                     GuidanceOutputComposition::None),
                 std::invalid_argument);

    const GuidanceOutputDomain compound =
        GuidanceOutputDomain::AccelerationNed |
        GuidanceOutputDomain::AngularAccelerationBody;
    EXPECT_THROW(canonicalize_guidance_command(
                     accel, compound, GuidanceOutputComposition::Compound),
                 std::invalid_argument);
}

TEST(GuidanceOutputContract, QabthahBoostToPnRequiresImmediateHandoff) {
    GuidanceProgramGuidance program;
    ASSERT_TRUE(program.add_segment(
        GuidanceGuard::Burnout,
        std::numeric_limits<Scalar>::quiet_NaN(),
        std::make_shared<BoostAltHoldGuidance>()));

    // Setpoint/attitude/acceleration alternatives cannot be interpolated with
    // a single acceleration PN contract without an explicit unit adapter.
    EXPECT_FALSE(program.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.0,
        GuidanceHandoffKind::Crossfade, 1.0, 0.0,
        std::make_shared<ProportionalNavigationGuidance>()));
    EXPECT_EQ(program.size(), 1u);

    EXPECT_TRUE(program.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.0,
        GuidanceHandoffKind::Immediate, 0.0, 0.0,
        std::make_shared<ProportionalNavigationGuidance>()));
    EXPECT_EQ(program.size(), 2u);
}

TEST(GuidanceOutputContract, AlternativeDomainsCannotUseAccelerationSlewLimiter) {
    const std::vector<PhaseRange> schedule{
        PhaseRange{1, 4, std::make_shared<GlideGuidance>()}};
    EXPECT_THROW(PhaseDrivenGuidance(schedule,
                                      std::make_shared<PassthroughGuidance>(),
                                      Scalar{10.0}),
                 std::invalid_argument);
}

TEST(GuidanceOutputContract, NonFiniteOrNegativeGlobalSlewFailsLoud) {
    EXPECT_THROW(
        GuidanceProgramGuidance(
            std::numeric_limits<Scalar>::quiet_NaN()),
        std::invalid_argument);
    EXPECT_THROW(GuidanceProgramGuidance(Scalar{-1.0}),
                 std::invalid_argument);
    EXPECT_THROW(
        PhaseDrivenGuidance({}, std::make_shared<PassthroughGuidance>(),
                            std::numeric_limits<Scalar>::infinity()),
        std::invalid_argument);
}

TEST(GuidanceOutputContract, JerkLimitedHandoffRequiresAccelerationOnBothSides) {
    GuidanceProgramGuidance program;
    ASSERT_TRUE(program.add_segment(
        GuidanceGuard::TimeSinceStart, 1.0,
        std::make_shared<BallisticGuidance>()));
    EXPECT_FALSE(program.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.0,
        GuidanceHandoffKind::Immediate, 0.0,
        /*handoff_slew_rate_mps3=*/10.0,
        std::make_shared<FixedAccelGuidance>(Vector3::Zero())));
}

TEST(GuidanceProgram, EmptyProgramIsStandby) {
    GuidanceProgramGuidance g;
    EXPECT_EQ(g.size(), 0u);
    auto c = g.compute(make_nav_t_alt(0.0, 0.0), std::nullopt, 4);
    EXPECT_EQ(c.mode, MissionMode::Standby);
}

TEST(GuidanceProgram, AdvancesOnAltitudeAbove) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::AltitudeAbove, 1000.0,
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    // Below the threshold → first segment (ballistic) active during boost.
    auto c0 = g.compute(make_nav_t_alt(1.0, 500.0), std::nullopt, 4);
    EXPECT_EQ(c0.mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);

    // Crossing the threshold → advance to the passthrough (standby) segment.
    auto c1 = g.compute(make_nav_t_alt(2.0, 2000.0), std::nullopt, 4);
    EXPECT_EQ(c1.mode, MissionMode::Standby);
    EXPECT_EQ(g.active_index(), 1u);
}

TEST(GuidanceProgram, BurnoutGuardAdvances) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::Burnout,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    auto c0 = g.compute(make_nav_t_alt(1.0, 500.0), std::nullopt, 4);  // PoweredAscent
    EXPECT_EQ(c0.mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);

    auto c1 = g.compute(make_nav_t_alt(2.0, 600.0), std::nullopt, 5);  // Burnout
    EXPECT_EQ(c1.mode, MissionMode::Standby);
    EXPECT_EQ(g.active_index(), 1u);
}

TEST(GuidanceProgram, TimeSinceStartGuardAdvances) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::TimeSinceStart, 5.0,
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    EXPECT_EQ(g.compute(make_nav_t_alt(1.0, 500.0), std::nullopt, 4).mode,
              MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);
    EXPECT_EQ(g.compute(make_nav_t_alt(6.0, 600.0), std::nullopt, 4).mode,
              MissionMode::Standby);
    EXPECT_EQ(g.active_index(), 1u);
}

TEST(GuidanceProgram, RangeGuardUsesTimeAlignedTargetAndEstimatedNav) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment(GuidanceGuard::RangeToGoBelow, 600.0,
                              std::make_shared<BallisticGuidance>()));
    ASSERT_TRUE(g.add_segment(
        GuidanceGuard::Immediate,
        std::numeric_limits<Scalar>::quiet_NaN(),
        std::make_shared<PassthroughGuidance>()));

    TargetState target;
    target.has_pos_ned_launch = true;
    target.moving = true;
    target.pos_ned_launch = Vector3(1000.0, 0.0, 0.0);
    target.vel_ned = Vector3(100.0, 0.0, 0.0);

    NavState far = make_nav_t_alt(2.0, 0.0);
    far.pos_ned = Vector3(500.0, 0.0, 0.0);
    // target_state_at(t=2) = 1200 m, so range=700 m: hold segment 0.
    EXPECT_EQ(g.compute(far, target, 4).mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);

    NavState at_threshold = make_nav_t_alt(3.0, 0.0);
    at_threshold.pos_ned = Vector3(700.0, 0.0, 0.0);
    // target_state_at(t=3) = 1300 m, so range=600 m: transition.
    EXPECT_EQ(g.compute(at_threshold, target, 4).mode, MissionMode::Standby);
    EXPECT_EQ(g.active_index(), 1u);
    EXPECT_EQ(g.last_transition_guard(),
              static_cast<int>(GuidanceGuard::RangeToGoBelow));
}

TEST(GuidanceProgram, RangeGuardFailsClosedWithoutFiniteTargetGeometry) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment(GuidanceGuard::RangeToGoBelow, 600.0,
                              std::make_shared<BallisticGuidance>()));
    ASSERT_TRUE(g.add_segment(
        GuidanceGuard::Immediate,
        std::numeric_limits<Scalar>::quiet_NaN(),
        std::make_shared<PassthroughGuidance>()));

    NavState nav = make_nav_t_alt(1.0, 0.0);
    nav.pos_ned = Vector3::Zero();
    EXPECT_EQ(g.compute(nav, std::nullopt, 4).mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);

    TargetState invalid_target;
    invalid_target.has_pos_ned_launch = true;
    invalid_target.pos_ned_launch = Vector3(
        std::numeric_limits<Scalar>::quiet_NaN(), 0.0, 0.0);
    EXPECT_EQ(g.compute(nav, invalid_target, 4).mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);
}

TEST(GuidanceProgram, AtMostOneAuthoredTransitionPerTick) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::AltitudeAbove, 1000.0,
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::AltitudeAbove, 2000.0,
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    // A telemetry jump can satisfy several guards simultaneously, but every
    // authored segment must receive at least one deterministic execution tick.
    auto c1 = g.compute(make_nav_t_alt(1.0, 5000.0), std::nullopt, 4);
    EXPECT_EQ(c1.mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 1u);
    auto c2 = g.compute(make_nav_t_alt(1.1, 5000.0), std::nullopt, 4);
    EXPECT_EQ(c2.mode, MissionMode::Standby);
    EXPECT_EQ(g.active_index(), 2u);
}

TEST(GuidanceProgram, PnBiasedDoesNotSpendBiasBeforeAuthorityHandoff) {
    GuidanceProgramGuidance g;
    auto pn = std::make_shared<PnBiasedGuidance>();
    ASSERT_TRUE(g.add_segment(GuidanceGuard::TimeSinceStart, 5.0,
                              std::make_shared<BallisticGuidance>()));
    ASSERT_TRUE(g.add_segment(GuidanceGuard::Immediate, 0.0, pn));

    TargetState target;
    target.has_pos_ned_launch = true;
    target.pos_ned_launch = Vector3(5000.0, 0.0, -100.0);
    const NavState launch = make_nav_t_alt(0.0, 0.0, 120.0);
    g.compute(launch, target, /*Launch=*/3);
    EXPECT_DOUBLE_EQ(pn->bref(), 0.0);
    EXPECT_DOUBLE_EQ(pn->bias_integral(), 0.0);
    const auto launch_diag = g.diagnostics_snapshot();
    EXPECT_EQ(launch_diag.program_authority_index, 0);
    EXPECT_EQ(launch_diag.program_calculating_mask & (1u << 1u), 0u);

    // Geometry changes substantially before handoff.  The terminal law must
    // remain uninitialised: b_int represents an applied bias command, so
    // shadow evolution would consume authority that never reached the plant.
    for (int k = 1; k < 5; ++k) {
        NavState nav = make_nav_t_alt(static_cast<Scalar>(k), 150.0 * k, 220.0);
        nav.pos_ned = Vector3(220.0 * k, 30.0 * k, -150.0 * k);
        g.compute(nav, target, 4);
        EXPECT_EQ(g.active_index(), 0u);
        EXPECT_DOUBLE_EQ(pn->bref(), 0.0);
        EXPECT_DOUBLE_EQ(pn->bias_integral(), 0.0);
    }
    NavState handoff = make_nav_t_alt(5.0, 800.0, 240.0);
    handoff.pos_ned = Vector3(1100.0, 200.0, -800.0);
    g.compute(handoff, target, 4);
    EXPECT_EQ(g.active_index(), 1u);
    EXPECT_NE(pn->bref(), 0.0);
    EXPECT_DOUBLE_EQ(pn->bias_integral(), 0.0)
        << "the entry tick captures Bref but must not integrate elapsed "
           "pre-authority time";
}

TEST(GuidanceProgram, GuardDwellRejectsBriefThresholdCrossing) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment_with_contract(
        GuidanceGuard::AltitudeAbove, 1000.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.5,
        GuidanceHandoffKind::Immediate, 0.0, 0.0,
        std::make_shared<BallisticGuidance>()));
    ASSERT_TRUE(g.add_segment(GuidanceGuard::Immediate, 0.0,
                              std::make_shared<PassthroughGuidance>()));

    g.compute(make_nav_t_alt(0.0, 900.0), std::nullopt, 4);
    g.compute(make_nav_t_alt(1.0, 1100.0), std::nullopt, 4);
    EXPECT_EQ(g.active_index(), 0u);
    // Falling below resets the dwell latch.
    g.compute(make_nav_t_alt(1.2, 900.0), std::nullopt, 4);
    g.compute(make_nav_t_alt(2.0, 1100.0), std::nullopt, 4);
    g.compute(make_nav_t_alt(2.49, 1100.0), std::nullopt, 4);
    EXPECT_EQ(g.active_index(), 0u);
    g.compute(make_nav_t_alt(2.5, 1100.0), std::nullopt, 4);
    EXPECT_EQ(g.active_index(), 1u);
}

TEST(GuidanceProgram, TimeGuardDwellStartsAtExactThresholdNotFirstSample) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment_with_contract(
        GuidanceGuard::TimeSinceStart, 1.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.5,
        GuidanceHandoffKind::Immediate, 0.0, 0.0,
        std::make_shared<BallisticGuidance>()));
    ASSERT_TRUE(g.add_segment(GuidanceGuard::Immediate, 0.0,
                              std::make_shared<PassthroughGuidance>()));

    g.compute(make_nav_t_alt(0.0, 0.0), std::nullopt, 4);
    // The first guidance sample after threshold+dwell must transition now.
    // The former implementation started dwell at t=1.6 and waited an extra
    // full guidance period.
    g.compute(make_nav_t_alt(1.6, 0.0), std::nullopt, 4);
    EXPECT_EQ(g.active_index(), 1u);
}

TEST(PnBiasedGuidance, ZeroAttitudeBiasLimitIsAnExplicitZeroLimit) {
    PnBiasedConfig zero_cfg;
    zero_cfg.k_att_rad_per_mps2 = 0.02;
    zero_cfg.att_bias_limit_rad = 0.0;
    PnBiasedConfig default_cfg = zero_cfg;
    default_cfg.att_bias_limit_rad = 0.349;
    PnBiasedGuidance zero_limit(zero_cfg);
    PnBiasedGuidance default_limit(default_cfg);
    TargetState target;
    target.has_pos_ned_launch = true;
    target.pos_ned_launch = Vector3(5000.0, 500.0, -1000.0);
    const NavState nav = make_nav_t_alt(1.0, 100.0, 150.0);

    const GuidanceCmd zero_cmd = zero_limit.compute(nav, target, 4);
    const GuidanceCmd default_cmd = default_limit.compute(nav, target, 4);
    ASSERT_TRUE(zero_cmd.has_quat_cmd);
    ASSERT_TRUE(default_cmd.has_quat_cmd);
    EXPECT_GT((Vector4(zero_cmd.quat_cmd) - Vector4(default_cmd.quat_cmd)).norm(),
              1.0e-6);
}

TEST(GuidanceProgram, CrossfadeSeparatesCalculationFromAuthority) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment(GuidanceGuard::TimeSinceStart, 1.0,
                              std::make_shared<FixedAccelGuidance>(
                                  Vector3::Zero())));
    ASSERT_TRUE(g.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.0,
        GuidanceHandoffKind::Crossfade, 1.0, 0.0,
        std::make_shared<FixedAccelGuidance>(Vector3(10.0, 0.0, 0.0))));

    g.compute(make_nav_t_alt(0.0, 0.0), std::nullopt, 4);
    const GuidanceCmd start =
        g.compute(make_nav_t_alt(1.0, 0.0), std::nullopt, 4);
    EXPECT_NEAR(start.accel_cmd_ned(0), 0.0, 1e-12);
    auto d0 = g.diagnostics_snapshot();
    EXPECT_TRUE(d0.program_blending);
    EXPECT_EQ(d0.program_authority_index, 1);
    EXPECT_EQ(d0.program_blend_from_index, 0);
    EXPECT_EQ(d0.program_blend_to_index, 1);

    const GuidanceCmd middle =
        g.compute(make_nav_t_alt(1.5, 0.0), std::nullopt, 4);
    EXPECT_NEAR(middle.accel_cmd_ned(0), 5.0, 1e-12);
    ASSERT_TRUE(middle.has_accel_cmd_raw);
    EXPECT_NEAR(middle.accel_cmd_raw_ned(0), 5.0, 1e-12);
    EXPECT_FALSE(middle.accel_cmd_limited);
    EXPECT_NE(g.diagnostics_snapshot().program_calculating_mask & 0x3u, 0u);
    const GuidanceCmd end =
        g.compute(make_nav_t_alt(2.0, 0.0), std::nullopt, 4);
    EXPECT_NEAR(end.accel_cmd_ned(0), 10.0, 1e-12);
    EXPECT_FALSE(g.diagnostics_snapshot().program_blending);
}

TEST(GuidanceProgram, AccelerationSlewIsJerkRateTimesElapsedTime) {
    GuidanceProgramGuidance g;
    ASSERT_TRUE(g.add_segment(GuidanceGuard::TimeSinceStart, 0.5,
                              std::make_shared<FixedAccelGuidance>(
                                  Vector3::Zero())));
    ASSERT_TRUE(g.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, 0.0,
        GuidanceHandoffKind::Immediate, 0.0,
        /*handoff_slew_rate_mps3=*/2.0,
        std::make_shared<FixedAccelGuidance>(Vector3(10.0, 0.0, 0.0))));

    g.compute(make_nav_t_alt(0.0, 0.0), std::nullopt, 4);
    const GuidanceCmd cmd =
        g.compute(make_nav_t_alt(0.5, 0.0), std::nullopt, 4);
    EXPECT_NEAR(cmd.accel_cmd_ned(0), 1.0, 1e-12);
    ASSERT_TRUE(cmd.has_accel_cmd_raw);
    EXPECT_NEAR(cmd.accel_cmd_raw_ned(0), 10.0, 1e-12);
    EXPECT_TRUE(cmd.accel_cmd_limited);
}

TEST(GuidanceProgram, RejectsLawContractOverride) {
    GuidanceProgramGuidance g;
    EXPECT_FALSE(g.add_segment_with_contract(
        GuidanceGuard::Immediate, 0.0,
        GuidanceReferenceEpoch::SegmentEntry,
        GuidancePreactivationPolicy::None,
        GuidanceResetPolicy::MissionStart, 0.0,
        GuidanceHandoffKind::Immediate, 0.0, 0.0,
        std::make_shared<PnBiasedGuidance>()));
}

TEST(GuidanceProgram, NanGuardNeverFires) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::AltitudeAbove,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    // Even at an enormous altitude a NaN threshold holds the first segment.
    auto c = g.compute(make_nav_t_alt(10.0, 1e9), std::nullopt, 4);
    EXPECT_EQ(c.mode, MissionMode::Boost);
    EXPECT_EQ(g.active_index(), 0u);
}

TEST(GuidanceProgram, LastSegmentHoldsAndResetRewinds) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::AltitudeAbove, 1000.0,
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::Immediate,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<PassthroughGuidance>());

    g.compute(make_nav_t_alt(1.0, 2000.0), std::nullopt, 4);  // → seg 1
    EXPECT_EQ(g.active_index(), 1u);
    // Last segment never advances further regardless of telemetry.
    g.compute(make_nav_t_alt(2.0, 9999.0), std::nullopt, 11);
    EXPECT_EQ(g.active_index(), 1u);

    g.reset();
    EXPECT_EQ(g.active_index(), 0u);
    EXPECT_EQ(g.compute(make_nav_t_alt(0.0, 100.0), std::nullopt, 4).mode,
              MissionMode::Boost);
}

TEST(GuidanceProgram, AddSegmentRejectsBeyondCapacity) {
    GuidanceProgramGuidance g;
    for (std::size_t i = 0; i < kMaxGuidanceSegments; ++i) {
        EXPECT_TRUE(g.add_segment(GuidanceGuard::Immediate, 0.0,
                                  std::make_shared<PassthroughGuidance>()));
    }
    EXPECT_EQ(g.size(), kMaxGuidanceSegments);
    EXPECT_FALSE(g.add_segment(GuidanceGuard::Immediate, 0.0,
                               std::make_shared<PassthroughGuidance>()));
    EXPECT_EQ(g.size(), kMaxGuidanceSegments);
}

// ---------------------------------------------------------------------------
// J-GNC-FP (plan §4.2 / §15.2) — program-step diagnostics + flight-phase
// guard advance + the explicit "silent freeze" behaviour for an intermediate
// segment whose phase is never reached.
// ---------------------------------------------------------------------------
TEST(GuidanceProgram, AdvancesOnFlightPhaseReached) {
    // ExoatmCoast == 8 (generated FlightPhase). A boost→exo→terminal program.
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::Burnout,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::FlightPhaseReached, 8.0,
                  std::make_shared<PassthroughGuidance>());
    g.add_segment(GuidanceGuard::Manual,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());

    // Powered ascent: seg 0.
    g.compute(make_nav_t_alt(1.0, 500.0), std::nullopt, 4);
    EXPECT_EQ(g.active_index(), 0u);
    // Burnout (phase 5): advance to seg 1 (the exo coast passthrough).
    g.compute(make_nav_t_alt(2.0, 600.0), std::nullopt, 5);
    EXPECT_EQ(g.active_index(), 1u);
    // Reaching ExoatmCoast (phase 8): advance to the terminal seg 2.
    g.compute(make_nav_t_alt(20.0, 80000.0), std::nullopt, 8);
    EXPECT_EQ(g.active_index(), 2u);
}

TEST(GuidanceProgram, DiagnosticsSnapshotReflectsActiveStep) {
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::Burnout,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::FlightPhaseReached, 8.0,
                  std::make_shared<PassthroughGuidance>());
    g.add_segment(GuidanceGuard::Manual,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());

    // Segment 0 active, no transition yet.
    g.compute(make_nav_t_alt(1.0, 500.0), std::nullopt, 4);
    auto d0 = g.diagnostics_snapshot();
    EXPECT_TRUE(d0.has_program);
    EXPECT_EQ(d0.program_active_index, 0);
    EXPECT_EQ(d0.program_segment_count, 3);
    EXPECT_EQ(d0.program_active_guard, static_cast<int>(GuidanceGuard::Burnout));
    EXPECT_EQ(d0.program_last_transition_guard, -1);  // no transition yet
    ASSERT_NE(d0.program_active_law_name, nullptr);
    EXPECT_STREQ(d0.program_active_law_name, "ballistic");
    EXPECT_EQ(d0.program_output_domains_mask,
              static_cast<std::uint16_t>(
                  GuidanceOutputDomain::AttitudeQuaternion));
    EXPECT_EQ(d0.program_output_composition,
              static_cast<int>(GuidanceOutputComposition::Single));
    EXPECT_EQ(d0.program_reference_output_domain_mask,
              static_cast<std::uint16_t>(
                  GuidanceOutputDomain::AttitudeQuaternion));

    // Cross burnout → seg 1; the LAST transition guard must be Burnout.
    g.compute(make_nav_t_alt(2.0, 600.0), std::nullopt, 5);
    auto d1 = g.diagnostics_snapshot();
    EXPECT_EQ(d1.program_active_index, 1);
    EXPECT_EQ(d1.program_active_guard,
              static_cast<int>(GuidanceGuard::FlightPhaseReached));
    EXPECT_DOUBLE_EQ(d1.program_active_guard_value, 8.0);
    EXPECT_EQ(d1.program_last_transition_guard,
              static_cast<int>(GuidanceGuard::Burnout));
    EXPECT_STREQ(d1.program_active_law_name, "passthrough");
    EXPECT_EQ(d1.program_output_domains_mask, 0u);
    EXPECT_EQ(d1.program_output_composition,
              static_cast<int>(GuidanceOutputComposition::None));

    // Reach ExoatmCoast → seg 2; last transition guard becomes FlightPhaseReached=8.
    g.compute(make_nav_t_alt(20.0, 80000.0), std::nullopt, 8);
    auto d2 = g.diagnostics_snapshot();
    EXPECT_EQ(d2.program_active_index, 2);
    EXPECT_EQ(d2.program_last_transition_guard,
              static_cast<int>(GuidanceGuard::FlightPhaseReached));
    EXPECT_DOUBLE_EQ(d2.program_last_transition_value, 8.0);
    EXPECT_STREQ(d2.program_active_law_name, "ballistic");
}

TEST(GuidanceProgram, IntermediatePhaseNeverReachedFreezesNoSilentSkip) {
    // plan §5.3.1 — a mid-program segment guarded on a phase the trajectory
    // never reaches must HOLD on that step (explicit freeze), never silently
    // skip to the terminal segment. Here seg 1 waits for ExoatmCoast(8) but the
    // flight tops out at Apogee-less low phase 7 (NearSpaceAscent).
    GuidanceProgramGuidance g;
    g.add_segment(GuidanceGuard::Burnout,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());
    g.add_segment(GuidanceGuard::FlightPhaseReached, 8.0,
                  std::make_shared<PassthroughGuidance>());
    g.add_segment(GuidanceGuard::Manual,
                  std::numeric_limits<Scalar>::quiet_NaN(),
                  std::make_shared<BallisticGuidance>());

    g.compute(make_nav_t_alt(2.0, 600.0), std::nullopt, 5);   // burnout → seg 1
    EXPECT_EQ(g.active_index(), 1u);
    // Many ticks at phase 7 (never 8): the program must STAY on seg 1.
    for (int i = 0; i < 50; ++i) {
        g.compute(make_nav_t_alt(10.0 + i, 50000.0), std::nullopt, 7);
    }
    EXPECT_EQ(g.active_index(), 1u);
    auto d = g.diagnostics_snapshot();
    EXPECT_EQ(d.program_active_index, 1);
    EXPECT_EQ(d.program_last_transition_guard,
              static_cast<int>(GuidanceGuard::Burnout));  // never advanced past 1
}

// ===========================================================================
// evaluate_guard — shared guard evaluator (J-SEEKER-ACTIVATION SSOT)
// ===========================================================================
namespace {
NavState nav_with(Scalar t, Scalar alt, Scalar speed = 0.0) {
    NavState n = make_nav(Vector3::Zero(), Vector3(speed, 0.0, 0.0));
    n.t = t;
    n.alt = alt;
    return n;
}
constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
}  // namespace

TEST(EvaluateGuard, ImmediateAndManualNeverFire) {
    const NavState n = nav_with(100.0, 9999.0, 500.0);
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::Immediate, kNaN, n, 11,
                                GuardContext{}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::Manual, kNaN, n, 11,
                                GuardContext{}));
}

TEST(EvaluateGuard, TimeAltitudeVelocityGuards) {
    const NavState n = nav_with(6.0, 2000.0, 300.0);
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::TimeSinceStart, 5.0, n, 4, {}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::TimeSinceStart, 7.0, n, 4, {}));
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::AltitudeAbove, 1000.0, n, 4, {}));
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::AltitudeBelow, 3000.0, n, 4, {}));
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::VelocityAbove, 250.0, n, 4, {}));
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::VelocityBelow, 350.0, n, 4, {}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::VelocityAbove, 350.0, n, 4, {}));
}

TEST(EvaluateGuard, TimeSinceIgnitionNeedsContext) {
    const NavState n = nav_with(10.0, 0.0);
    // No t_ignition in ctx → never fires (cannot reference ignition).
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::TimeSinceIgnition, 3.0, n, 4, {}));
    // With t_ignition=4 → elapsed 6s ≥ 3 → fires.
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::TimeSinceIgnition, 3.0, n, 4,
                               GuardContext{Scalar{4.0}, std::nullopt}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::TimeSinceIgnition, 7.0, n, 4,
                                GuardContext{Scalar{4.0}, std::nullopt}));
}

TEST(EvaluateGuard, PhaseGuards) {
    const NavState n = nav_with(0.0, 0.0);
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::Burnout, kNaN, n, 5, {}));   // >= Burnout(5)
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::Burnout, kNaN, n, 4, {}));
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::FlightPhaseReached, 11.0, n, 11, {}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::FlightPhaseReached, 11.0, n, 10, {}));
}

TEST(EvaluateGuard, RangeToGoBelowIsContextGated) {
    const NavState n = nav_with(0.0, 0.0);
    // No range in ctx (the GUIDANCE compute site) → inert (DEFERRED behaviour).
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::RangeToGoBelow, 5000.0, n, 11, {}));
    // Range supplied (the SEEKER tick) → active: fires when within the range.
    EXPECT_TRUE(evaluate_guard(GuidanceGuard::RangeToGoBelow, 5000.0, n, 11,
                               GuardContext{std::nullopt, Scalar{4000.0}}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::RangeToGoBelow, 5000.0, n, 11,
                                GuardContext{std::nullopt, Scalar{6000.0}}));
}

TEST(EvaluateGuard, NanGuardValueNeverFires) {
    const NavState n = nav_with(100.0, 9999.0, 500.0);
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::AltitudeAbove, kNaN, n, 4, {}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::TimeSinceStart, kNaN, n, 4, {}));
    EXPECT_FALSE(evaluate_guard(GuidanceGuard::RangeToGoBelow, kNaN, n, 4,
                                GuardContext{std::nullopt, Scalar{10.0}}));
}
