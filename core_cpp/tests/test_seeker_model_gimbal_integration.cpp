// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_seeker_model_gimbal_integration.cpp —
// J-R11.3.3 integration tests for SeekerModel × GimbalControlLoop.
//
// Coverage:
//   * Strap-down branch (is_gimballed = false) is bit-exact with
//     the legacy R3.6.3 / R11.5.2 / R11.6.4 measurement contract.
//   * Gimballed branch (is_gimballed = true) replaces the optical
//     FOV half-angle gate with the gimbal's mechanical envelope
//     (`spec.gimbal.dynamics.angle_limit_rad`).
//   * Variant-orthogonal failure modes (SNR, range, daylight, jam)
//     still trip ahead of the gimbal gate — the gimbal is NOT an
//     override for the other gates.
//
// @req SR-DSN-GIMBAL-INTEGRATION-001
// @req SR-DSN-GIMBAL-CTRL-001
// @req SR-SEE-001 @req SR-SEE-002 @req SR-SEE-003 @req SR-SEE-004

#include "jihad/gnc/gimbal_control.hpp"
#include "jihad/gnc/seeker_model.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::gnc::AzEl;
using jihad::gnc::GimbalControlSpec;
using jihad::gnc::GimbalSpec;
using jihad::gnc::NavState;
using jihad::gnc::SeekerInputs;
using jihad::gnc::SeekerKind;
using jihad::gnc::SeekerMeasurement;
using jihad::gnc::SeekerModel;
using jihad::gnc::SeekerSpec;
using jihad::gnc::TargetState;
using jihad::gnc::los_unit_to_az_el;

namespace {

constexpr Scalar PI = 3.14159265358979323846;

SeekerSpec ir_spec_narrow_fov()
{
    SeekerSpec s;
    s.kind = SeekerKind::IR;
    // ±5° optical FOV — a target at 30° az is OUTSIDE the strap-
    // down FOV but well inside the ±60° gimbal envelope we attach
    // below, so the two branches diverge sharply.
    s.fov_half_angle_rad = 5.0 * PI / 180.0;
    s.snr_threshold_db   = 5.0;
    s.snr_saturation_db  = 25.0;
    s.reference_range_m  = 1000.0;
    s.nominal_snr_db     = 20.0;
    s.range_snr_exponent = 2.0;
    s.arw_sigma_rad      = 0.0;     // deterministic
    s.bias_sigma_rad     = 0.0;
    return s;
}

// Valid mechanical gimbal spec with ±60° az / ±60° el envelope —
// substantially wider than the optical FOV above so the
// gimbal-branch tests exercise the envelope itself rather than the
// SNR / range / daylight gates.
GimbalSpec wide_gimbal()
{
    GimbalSpec g;
    g.axis_inertia_kg_m2         = {0.005, 0.005};
    g.damping_coefficient_Nms    = {0.05,  0.05};
    g.spring_constant_Nm_per_rad = {2.0,   2.0};
    g.slew_rate_max_rad_s        = {5.0,   5.0};
    g.accel_max_rad_s2           = {50.0,  50.0};
    g.cross_coupling_factor      = 0.0;
    g.body_isolation_factor      = 0.95;
    g.angle_limit_rad            = {PI / 3.0, PI / 3.0};  // ±60° / ±60°
    return g;
}

NavState vehicle_at_origin_pointing_north()
{
    NavState v;
    v.pos_ned[0] = 0.0; v.pos_ned[1] = 0.0; v.pos_ned[2] = 0.0;
    v.vel_ned[0] = 0.0; v.vel_ned[1] = 0.0; v.vel_ned[2] = 0.0;
    // Identity quaternion ⇒ body frame == NED frame.
    v.quat[0] = 1.0; v.quat[1] = 0.0; v.quat[2] = 0.0; v.quat[3] = 0.0;
    return v;
}

// Place a target at (cos(az)·cos(el), sin(az)·cos(el), −sin(el)) ·
// range in NED. Because the vehicle quaternion is identity the body-
// frame LOS unit vector equals (cos(az)·cos(el), sin(az)·cos(el),
// −sin(el)) directly, which `los_unit_to_az_el` decodes back to
// the original (az, el).
TargetState target_at_az_el(Scalar az_rad, Scalar el_rad, Scalar range_m)
{
    TargetState t;
    const Scalar ce = std::cos(el_rad);
    const Scalar se = std::sin(el_rad);
    const Scalar ca = std::cos(az_rad);
    const Scalar sa = std::sin(az_rad);
    t.pos_ned_launch[0] = range_m * ce * ca;
    t.pos_ned_launch[1] = range_m * ce * sa;
    t.pos_ned_launch[2] = range_m * (-se);  // NED z is DOWN; +el lifts the nose
    t.has_pos_ned_launch = true;
    return t;
}

}  // namespace

// ---------------------------------------------------------------------------
// LEGACY STRAP-DOWN BIT-EXACT (test 1)
// ---------------------------------------------------------------------------

TEST(SeekerGimbalIntegration, StrapdownIsBitExactWithLegacy)
{
    // Two SeekerSpecs in the SAME strap-down configuration but
    // with WILDLY different `gimbal` member values. Because
    // `is_gimballed = false` in both, the `gimbal` struct is
    // unread by `measure()` and the outputs must be bit-identical.
    //
    // This is the F1 (integration-gap) defensive test: ensure that
    // simply adding the gimbal field did NOT leak any code path
    // into the strap-down hot path.
    SeekerModel m;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(0.0, 0.0, 500.0);

    SeekerSpec spec_a;     // default constructed — is_gimballed=false, gimbal={}
    spec_a.kind = SeekerKind::IR;
    spec_a.arw_sigma_rad = 0.0;
    spec_a.bias_sigma_rad = 0.0;

    SeekerSpec spec_b = spec_a;
    spec_b.gimbal.dynamics = wide_gimbal();   // valid but unused
    spec_b.gimbal.kp_az = 12345.0;             // garbage PI gains
    spec_b.gimbal.ki_el = -7777.0;             // intentionally absurd
    spec_b.gimbal.integrator_clamp = 99.0;
    ASSERT_FALSE(spec_a.is_gimballed);
    ASSERT_FALSE(spec_b.is_gimballed);

    const auto out_a = m.measure(spec_a, in);
    const auto out_b = m.measure(spec_b, in);

    EXPECT_EQ(out_a.locked, out_b.locked);
    EXPECT_EQ(out_a.fail_reason, out_b.fail_reason);
    EXPECT_DOUBLE_EQ(out_a.los_unit_body[0], out_b.los_unit_body[0]);
    EXPECT_DOUBLE_EQ(out_a.los_unit_body[1], out_b.los_unit_body[1]);
    EXPECT_DOUBLE_EQ(out_a.los_unit_body[2], out_b.los_unit_body[2]);
    EXPECT_DOUBLE_EQ(out_a.range_m, out_b.range_m);
    EXPECT_DOUBLE_EQ(out_a.snr_db,  out_b.snr_db);
    EXPECT_DOUBLE_EQ(out_a.p_lock,  out_b.p_lock);
}

// ---------------------------------------------------------------------------
// GIMBALLED FOV WIDENING (tests 2–4)
// ---------------------------------------------------------------------------

TEST(SeekerGimbalIntegration, GimballedSeekerLocksWhenLosWithinGimbalEnvelope)
{
    // Target at az = 30° — well OUTSIDE the ±5° optical FOV in
    // strap-down mode, but well INSIDE the ±60° gimbal envelope.
    // The gimbal-branch FOV gate widens to ±60° so the seeker
    // locks.
    SeekerModel m;
    SeekerSpec s = ir_spec_narrow_fov();
    s.is_gimballed = true;
    s.gimbal.dynamics = wide_gimbal();

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(30.0 * PI / 180.0, 0.0, 500.0);

    const auto out = m.measure(s, in);

    EXPECT_TRUE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::None);

    // Sanity: the same scenario in strap-down mode would FAIL the
    // ±5° FOV gate. This documents the behavioural delta between
    // the two paths.
    SeekerSpec s_legacy = s;
    s_legacy.is_gimballed = false;
    const auto legacy = m.measure(s_legacy, in);
    EXPECT_FALSE(legacy.locked);
    EXPECT_EQ(legacy.fail_reason, SeekerMeasurement::FailReason::OutOfFov);
}

TEST(SeekerGimbalIntegration, GimballedSeekerFailsWhenLosBeyondGimbalEnvelope)
{
    // Target at az = 70° — outside BOTH the optical FOV (±5°)
    // AND the ±60° gimbal envelope. The seeker must report
    // OutOfFov regardless of which branch ran.
    SeekerModel m;
    SeekerSpec s = ir_spec_narrow_fov();
    s.is_gimballed = true;
    s.gimbal.dynamics = wide_gimbal();   // ±60° az limit

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(70.0 * PI / 180.0, 0.0, 500.0);

    const auto out = m.measure(s, in);

    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::OutOfFov);
}

TEST(SeekerGimbalIntegration, GimballedSeekerFailsWhenLosBeyondElLimit)
{
    // Target at el = −70° (target below us) — outside the ±60°
    // elevation envelope of the gimbal. AZ axis is on-bore (0°)
    // so the failure is unambiguously the EL limit, not the AZ
    // one.
    SeekerModel m;
    SeekerSpec s = ir_spec_narrow_fov();
    s.is_gimballed = true;
    s.gimbal.dynamics = wide_gimbal();   // ±60° el limit

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(0.0, -70.0 * PI / 180.0, 500.0);

    const auto out = m.measure(s, in);

    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::OutOfFov);

    // Cross-check: dropping the el angle to −50° (inside ±60°
    // envelope) returns a lock — confirming the previous failure
    // was specifically the EL limit, not some other gate.
    in.target = target_at_az_el(0.0, -50.0 * PI / 180.0, 500.0);
    const auto inside = m.measure(s, in);
    EXPECT_TRUE(inside.locked);
}

// ---------------------------------------------------------------------------
// CROSS-CHECK: GIMBAL DOES NOT OVERRIDE OTHER GATES (test 5)
// ---------------------------------------------------------------------------

TEST(SeekerGimbalIntegration, GimballedSeekerStillFailsOnLowSNR)
{
    // Target straight ahead (LOS = +X, az = 0, el = 0) — well
    // inside the gimbal envelope — but at 1000 km range so the
    // SNR drops to ≈ −40 dB, far below the 5 dB threshold. The
    // gimbal gate passes; the SNR gate must still trip.
    SeekerModel m;
    SeekerSpec s = ir_spec_narrow_fov();
    s.is_gimballed = true;
    s.gimbal.dynamics = wide_gimbal();

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(0.0, 0.0, 1.0e6);

    const auto out = m.measure(s, in);

    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::SnrTooLow);
}

// ---------------------------------------------------------------------------
// DEFENSIVE: LEGACY PATH UNAFFECTED (tests 6–7)
// ---------------------------------------------------------------------------

TEST(SeekerGimbalIntegration, LegacyStrapdownPathIgnoresGimbalConfig)
{
    // `is_gimballed = false` with a deliberately INVALID gimbal
    // spec (zero inertia / zero angle limits — would throw on
    // `validate_gimbal_spec`). The strap-down branch must NOT
    // call the validator and must NOT fail. The legacy ±5° FOV
    // gate runs as usual; target at az=0 locks.
    SeekerModel m;
    SeekerSpec s = ir_spec_narrow_fov();
    s.is_gimballed = false;
    s.gimbal.dynamics.axis_inertia_kg_m2 = {0.0, 0.0};   // would throw
    s.gimbal.dynamics.angle_limit_rad    = {0.0, 0.0};   // would throw
    s.gimbal.dynamics.slew_rate_max_rad_s = {0.0, 0.0};
    s.gimbal.dynamics.accel_max_rad_s2   = {0.0, 0.0};

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_at_az_el(0.0, 0.0, 500.0);

    // Must NOT throw — the strap-down branch never reads the
    // gimbal spec.
    EXPECT_NO_THROW({
        const auto out = m.measure(s, in);
        EXPECT_TRUE(out.locked);
        EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::None);
    });
}

TEST(SeekerGimbalIntegration, IsGimballedDefaultsToFalse)
{
    // The brand-new `is_gimballed` member must default to `false`
    // so that EVERY existing R3.6.3 / R11.5.2 / R11.6.4 caller —
    // none of which sets the field — stays on the strap-down
    // branch.
    SeekerSpec s;
    EXPECT_FALSE(s.is_gimballed);
}

// ---------------------------------------------------------------------------
// FAIL-REASON CONSISTENCY (test 8)
// ---------------------------------------------------------------------------

TEST(SeekerGimbalIntegration, OutOfFovReasonReportedConsistently)
{
    // Both branches report `OutOfFov` when the LOS exceeds the
    // applicable angle gate (optical for strap-down, mechanical
    // for gimballed). Downstream telemetry that bins fail
    // reasons must not have to special-case the two paths.
    SeekerModel m;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();

    // Strap-down fail at 30° az (FOV = ±5°).
    {
        SeekerSpec s = ir_spec_narrow_fov();
        s.is_gimballed = false;
        in.target = target_at_az_el(30.0 * PI / 180.0, 0.0, 500.0);
        const auto out = m.measure(s, in);
        EXPECT_FALSE(out.locked);
        EXPECT_EQ(out.fail_reason,
                  SeekerMeasurement::FailReason::OutOfFov);
    }
    // Gimballed fail at 70° az (gimbal env = ±60°).
    {
        SeekerSpec s = ir_spec_narrow_fov();
        s.is_gimballed = true;
        s.gimbal.dynamics = wide_gimbal();
        in.target = target_at_az_el(70.0 * PI / 180.0, 0.0, 500.0);
        const auto out = m.measure(s, in);
        EXPECT_FALSE(out.locked);
        EXPECT_EQ(out.fail_reason,
                  SeekerMeasurement::FailReason::OutOfFov);
    }
}
