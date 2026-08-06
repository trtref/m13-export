// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_seeker_smoke_integration.cpp — End-to-end
// integration tests for the SmokeObscurationModel ↔ SeekerModel
// pipeline (J-R11.5.2-INTEGRATION, DAL B).
//
// Companion to `test_seeker_model.cpp` (R3.6.3) and
// `test_smoke_obscuration.cpp` (R11.5.1-NEW). Those files verify
// the two primitives in isolation; this file verifies that
// `SeekerModel::measure()` actually pulls smoke-induced
// transmittance into its SNR/lock pipeline and surfaces
// `ObscuredByCountermeasure` when the LOS-integrated transmittance
// falls below `SeekerSpec::low_transmittance_threshold`.
//
// @req SR-SEE-SMOKE-001  (DAL B) — Seeker SNR pipeline must reduce
//   signal-to-noise ratio by the LOS-integrated visible-band
//   transmittance from any deployed `SmokeInstance`s, trip
//   `ObscuredByCountermeasure` when below the configured
//   transmittance floor, and remain bit-identical to the
//   pre-J-R11.5.2 SNR for the empty-smoke-screens default path.

#include "jihad/gnc/seeker_model.hpp"
#include "jihad/gnc/smoke_obscuration.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <vector>

using jihad::Scalar;
using jihad::gnc::NavState;
using jihad::gnc::SeekerInputs;
using jihad::gnc::SeekerKind;
using jihad::gnc::SeekerMeasurement;
using jihad::gnc::SeekerModel;
using jihad::gnc::SeekerSpec;
using jihad::gnc::SmokeInstance;
using jihad::gnc::SmokeKind;
using jihad::gnc::TargetState;

namespace {

constexpr Scalar PI = 3.14159265358979323846;

// Optical seeker spec sized so a 500 m forward target lands at
// p_lock = 1 cleanly and a single CS canister with the default
// 0.5 kg/m³ density makes the SNR collapse far below threshold.
SeekerSpec optical_spec()
{
    SeekerSpec s;
    s.kind = SeekerKind::Optical;
    s.fov_half_angle_rad = 30.0 * PI / 180.0;
    s.snr_threshold_db   = 5.0;
    s.snr_saturation_db  = 25.0;
    s.reference_range_m  = 1000.0;
    s.nominal_snr_db     = 20.0;
    s.range_snr_exponent = 2.0;
    s.arw_sigma_rad      = 0.0;
    s.bias_sigma_rad     = 0.0;
    s.daylight_zenith_max_rad = PI / 2.0;
    s.low_transmittance_threshold = 0.05;
    return s;
}

NavState vehicle_at_origin_pointing_north()
{
    NavState v;
    v.pos_ned[0] = 0.0; v.pos_ned[1] = 0.0; v.pos_ned[2] = 0.0;
    v.vel_ned[0] = 100.0; v.vel_ned[1] = 0.0; v.vel_ned[2] = 0.0;
    // Identity quaternion ⇒ body frame == NED frame.
    v.quat[0] = 1.0; v.quat[1] = 0.0; v.quat[2] = 0.0; v.quat[3] = 0.0;
    return v;
}

TargetState target_north(Scalar range_m)
{
    TargetState t;
    t.pos_ned_launch[0] = range_m;
    t.pos_ned_launch[1] = 0.0;
    t.pos_ned_launch[2] = 0.0;
    t.has_pos_ned_launch = true;
    return t;
}

// Build a smoke instance with the buoyancy bias pinned to zero so
// the analytic LOS geometry stays predictable. `radius` selects the
// initial-density-vs-extinction operating point: small densities
// for "partial transmittance" tests, large densities for "lock
// destroyed" tests.
SmokeInstance smoke_on_los(SmokeKind kind,
                           Scalar centre_x,
                           Scalar density_kg_m3 = 0.5,
                           Scalar max_radius_m  = 30.0)
{
    SmokeInstance inst;
    inst.deploy_time_s                       = 0.0;
    inst.deploy_position_m                   = Eigen::Vector3d(centre_x, 0.0, 0.0);
    inst.spec.kind                           = kind;
    inst.spec.initial_density_kg_m3          = density_kg_m3;
    inst.spec.expansion_rate_m_s             = 1.5;
    inst.spec.max_radius_m                   = max_radius_m;
    inst.spec.density_decay_tau_s            = 60.0;
    inst.spec.drift_velocity_x_m_s           = 0.0;
    inst.spec.drift_velocity_y_m_s           = 0.0;
    inst.spec.drift_velocity_z_m_s           = 0.0;
    inst.spec.visible_extinction_per_density = 0.0;  // use kind default
    return inst;
}

}  // namespace

// ---------------------------------------------------------------------------
// T1 — Empty smoke_screens + countermeasure=false: bit-identical
// SNR to the pre-J-R11.5.2 pipeline. Regression guard for the
// default-path short-circuit in `SeekerModel::measure()`.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, EmptySmokeMatchesLegacySnr)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    // smoke_screens default-initialised to empty.

    const SeekerMeasurement out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    // 20 + 10·2·log10(1000/500) ≈ 26.0206 — same formula as
    // `test_seeker_model.cpp` IRSeeker.LocksAtMidRangeForwardTarget.
    EXPECT_NEAR(out.snr_db, 26.0206, 1e-3);
    EXPECT_DOUBLE_EQ(out.smoke_transmittance, 1.0);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::None);
}

// ---------------------------------------------------------------------------
// T2 — Empty smoke_screens + countermeasure=true: the legacy RF
// jamming shortcut must still trip for RFActive / RFSemiActive,
// independent of the smoke pipeline. Optical seekers ignore the
// flag (matches pre-J-R11.5.2 behaviour).
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, LegacyCountermeasureShortcutPreserved)
{
    SeekerModel m;

    SeekerSpec s_rf = optical_spec();
    s_rf.kind = SeekerKind::RFActive;
    s_rf.range_snr_exponent = 4.0;

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(2000.0);
    in.countermeasure = true;

    const SeekerMeasurement out = m.measure(s_rf, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::Jammed);
    EXPECT_DOUBLE_EQ(out.smoke_transmittance, 1.0);
}

// ---------------------------------------------------------------------------
// T3 — Single CS canister directly on the LOS at moderate density
// (0.05 kg/m³): transmittance lands between 0.05 and 1.0 (partial
// obscuration regime) and the seeker remains locked with SNR
// dropped by at least 3 dB compared to the clear baseline.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, CsOnLosDropsSnrByThreeDb)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();
    s.low_transmittance_threshold = 0.001;  // stay locked for this test

    SeekerInputs base;
    base.vehicle = vehicle_at_origin_pointing_north();
    base.target  = target_north(500.0);

    SeekerInputs with_smoke = base;
    // CS canister 250 m down the LOS, ~5 s old → r = 7.5 m, density
    // exp(-5/60) · 0.05 ≈ 0.046 kg/m³. Chord ≈ 15 m, ext_per_m =
    // 3.0 · 0.046 ≈ 0.138 /m, optical_depth ≈ 2.07,
    // transmittance ≈ 0.126.
    with_smoke.smoke_screens.push_back(
        smoke_on_los(SmokeKind::CS, 250.0, /*density*/ 0.05));
    with_smoke.t_now_s                = 5.0;
    with_smoke.smoke_integration_step_m = 0.5;

    const SeekerMeasurement clean   = m.measure(s, base);
    const SeekerMeasurement smoked  = m.measure(s, with_smoke);

    ASSERT_TRUE(clean.locked);
    EXPECT_GT(smoked.smoke_transmittance, 0.05);
    EXPECT_LT(smoked.smoke_transmittance, 0.5);
    EXPECT_LT(smoked.snr_db, clean.snr_db - 3.0);
    EXPECT_EQ(smoked.fail_reason, SeekerMeasurement::FailReason::None);
}

// ---------------------------------------------------------------------------
// T4 — Dense WP screen on the LOS: transmittance collapses far
// below the 0.05 threshold and the seeker reports
// ObscuredByCountermeasure with locked=false.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, DenseWpKillsLock)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();
    s.low_transmittance_threshold = 0.05;

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    // WP shell at 250 m, default density 0.5 kg/m³ — at t=5 s the
    // chord transmittance from `test_smoke_obscuration.cpp` lands
    // at ~1e-9 (PerpendicularLosThroughCloud baseline scaled by
    // WP/CS extinction ratio 5/3 → even darker).
    in.smoke_screens.push_back(
        smoke_on_los(SmokeKind::WhitePhosphorus, 250.0, /*density*/ 0.5));
    in.t_now_s                = 5.0;
    in.smoke_integration_step_m = 0.5;

    const SeekerMeasurement out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason,
              SeekerMeasurement::FailReason::ObscuredByCountermeasure);
    EXPECT_LT(out.smoke_transmittance, s.low_transmittance_threshold);
    EXPECT_DOUBLE_EQ(out.p_lock, 0.0);
}

// ---------------------------------------------------------------------------
// T5 — Smoke far off the LOS: the cloud sphere never reaches the
// missile→target ray, so transmittance ≈ 1.0 and SNR is bit-
// identical (within float epsilon) to the clean run.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, OffLosSmokeHasNoEffect)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();

    SeekerInputs base;
    base.vehicle = vehicle_at_origin_pointing_north();
    base.target  = target_north(500.0);

    SeekerInputs with_smoke = base;
    // Cloud centre at y=500 m perpendicular to the LOS, 30 m max
    // radius → never intersects the x-axis LOS from (0,0,0) to
    // (500,0,0).
    SmokeInstance inst = smoke_on_los(SmokeKind::HC, 250.0);
    inst.deploy_position_m = Eigen::Vector3d(250.0, 500.0, 0.0);
    with_smoke.smoke_screens.push_back(inst);
    with_smoke.t_now_s = 5.0;

    const SeekerMeasurement clean   = m.measure(s, base);
    const SeekerMeasurement smoked  = m.measure(s, with_smoke);

    ASSERT_TRUE(smoked.locked);
    EXPECT_NEAR(smoked.smoke_transmittance, 1.0, 1e-12);
    EXPECT_NEAR(smoked.snr_db, clean.snr_db, 1e-12);
}

// ---------------------------------------------------------------------------
// T6 — Two CS canisters on the LOS stack multiplicatively
// (Beer–Lambert): the combined transmittance must equal the
// product of the two single-instance transmittances. Confirms the
// seeker is calling `evaluate_multiple_instances`, not aggregating
// in some other way.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, MultipleScreensCombineMultiplicatively)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();
    s.low_transmittance_threshold = 1e-9;  // keep the lock for the math check

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    // Two non-overlapping CS canisters (centres 100 m apart, radius
    // 7.5 m at t=5 s → no sphere overlap) so the combined optical
    // depth is the sum of the two single-instance depths.
    in.smoke_screens.push_back(
        smoke_on_los(SmokeKind::CS, 150.0, /*density*/ 0.05));
    in.smoke_screens.push_back(
        smoke_on_los(SmokeKind::CS, 350.0, /*density*/ 0.05));
    in.t_now_s                = 5.0;
    in.smoke_integration_step_m = 0.5;

    const SeekerMeasurement combined = m.measure(s, in);
    ASSERT_GT(combined.smoke_transmittance, 0.0);

    SeekerInputs in_first = in;
    in_first.smoke_screens = {in.smoke_screens[0]};
    SeekerInputs in_second = in;
    in_second.smoke_screens = {in.smoke_screens[1]};

    const SeekerMeasurement first  = m.measure(s, in_first);
    const SeekerMeasurement second = m.measure(s, in_second);

    EXPECT_NEAR(combined.smoke_transmittance,
                first.smoke_transmittance * second.smoke_transmittance,
                1e-12);
}

// ---------------------------------------------------------------------------
// T7 — Fully dissipated smoke (large age relative to the decay tau)
// has density → 0 so transmittance ≈ 1.0. Exercises the
// short-circuit path inside `evaluate_single_instance` where the
// cloud density underflows to a level the seeker treats as
// effectively no obscuration.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, DissipatedSmokeIsTransparent)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);

    // CS canister with τ = 5 s, queried at t = 200 s → density has
    // decayed by e^{-40} ≈ 4e-18 kg/m³. The cloud radius is capped
    // at 30 m and is still nominally on the LOS, but the optical
    // depth contribution α·L ≈ 3 · 4e-18 · 15 ≈ 2e-16 — exp(−τ)
    // rounds to 1.0 at double precision.
    SmokeInstance inst = smoke_on_los(SmokeKind::CS, 250.0, /*density*/ 0.5);
    inst.spec.density_decay_tau_s = 5.0;
    in.smoke_screens.push_back(inst);
    in.t_now_s                = 200.0;
    in.smoke_integration_step_m = 0.5;

    const SeekerMeasurement out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    EXPECT_NEAR(out.smoke_transmittance, 1.0, 1e-12);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::None);
}

// ---------------------------------------------------------------------------
// T8 — Determinism: two back-to-back `measure()` calls with
// identical `SeekerInputs` produce bit-identical SNR + transmittance
// + LOS unit. No internal RNG, no stochastic regression — the
// J-R3.6.3 deterministic contract carries through the smoke
// integration unchanged.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, Deterministic)
{
    SeekerModel m;
    SeekerSpec  s = optical_spec();
    s.low_transmittance_threshold = 0.001;

    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    in.smoke_screens.push_back(
        smoke_on_los(SmokeKind::HC, 250.0, /*density*/ 0.05));
    in.t_now_s                = 5.0;
    in.smoke_integration_step_m = 0.5;

    const SeekerMeasurement a = m.measure(s, in);
    const SeekerMeasurement b = m.measure(s, in);

    EXPECT_DOUBLE_EQ(a.snr_db,              b.snr_db);
    EXPECT_DOUBLE_EQ(a.smoke_transmittance, b.smoke_transmittance);
    EXPECT_DOUBLE_EQ(a.p_lock,              b.p_lock);
    EXPECT_EQ(a.locked,                     b.locked);
    EXPECT_EQ(a.fail_reason,                b.fail_reason);
    for (int i = 0; i < 3; ++i) {
        EXPECT_DOUBLE_EQ(a.los_unit_body[i], b.los_unit_body[i]);
    }
}

// ---------------------------------------------------------------------------
// Label coverage — confirm the new FailReason carries a non-empty
// stringification. Parity with `SeekerLabels.FailReasonLabelsNonEmpty`
// from `test_seeker_model.cpp`.
// ---------------------------------------------------------------------------
TEST(SeekerSmokeIntegration, ObscuredFailReasonHasLabel)
{
    using jihad::gnc::fail_reason_label;
    EXPECT_STRNE(
        fail_reason_label(SeekerMeasurement::FailReason::ObscuredByCountermeasure),
        "");
}
