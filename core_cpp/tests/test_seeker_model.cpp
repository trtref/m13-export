// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_seeker_model.cpp — R3.6.3 unit tests.
// @req SR-SEE-001 @req SR-SEE-002 @req SR-SEE-003 @req SR-SEE-004

#include "jihad/gnc/seeker_model.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::gnc::NavState;
using jihad::gnc::SeekerInputs;
using jihad::gnc::SeekerKind;
using jihad::gnc::SeekerMeasurement;
using jihad::gnc::SeekerModel;
using jihad::gnc::SeekerSpec;
using jihad::gnc::TargetState;

namespace {

constexpr Scalar PI = 3.14159265358979323846;

SeekerSpec ir_spec()
{
    SeekerSpec s;
    s.kind = SeekerKind::IR;
    s.fov_half_angle_rad = 30.0 * PI / 180.0;   // ±30° (generous for tests)
    s.snr_threshold_db = 5.0;
    s.snr_saturation_db = 25.0;
    s.reference_range_m = 1000.0;
    s.nominal_snr_db = 20.0;
    s.range_snr_exponent = 2.0;                  // radiometric
    s.arw_sigma_rad = 0.0;                       // deterministic for tests
    s.bias_sigma_rad = 0.0;
    return s;
}

SeekerSpec rf_active_spec()
{
    SeekerSpec s = ir_spec();
    s.kind = SeekerKind::RFActive;
    s.range_snr_exponent = 4.0;                  // radar-return ~R^4
    s.min_range_m = 50.0;
    s.max_range_m = 30000.0;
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
    t.pos_ned_launch[0] = range_m; t.pos_ned_launch[1] = 0.0;
    t.pos_ned_launch[2] = 0.0;
    t.has_pos_ned_launch = true;
    return t;
}

}  // namespace

// ─────────────────────────── Free helpers ────────────────────────────

TEST(SeekerHelpers, SmoothstepClampsAtBounds)
{
    EXPECT_DOUBLE_EQ(SeekerModel::p_lock_from_snr(2.0, 5.0, 25.0), 0.0);
    EXPECT_DOUBLE_EQ(SeekerModel::p_lock_from_snr(30.0, 5.0, 25.0), 1.0);
    EXPECT_GT(SeekerModel::p_lock_from_snr(15.0, 5.0, 25.0), 0.0);
    EXPECT_LT(SeekerModel::p_lock_from_snr(15.0, 5.0, 25.0), 1.0);
}

TEST(SeekerHelpers, SmoothstepIsMonotonic)
{
    Scalar prev = SeekerModel::p_lock_from_snr(5.0, 5.0, 25.0);
    for (Scalar s = 5.5; s <= 25.5; s += 0.5) {
        Scalar p = SeekerModel::p_lock_from_snr(s, 5.0, 25.0);
        EXPECT_GE(p, prev - 1e-12);
        prev = p;
    }
}

TEST(SeekerHelpers, SnrFollowsRangeLaw)
{
    // Doubling range with n=2 ⇒ −6.02 dB SNR drop.
    const Scalar near_snr = SeekerModel::snr_db_at_range(20.0, 1000.0,
                                                          1000.0, 2.0);
    const Scalar far_snr  = SeekerModel::snr_db_at_range(20.0, 1000.0,
                                                          2000.0, 2.0);
    EXPECT_NEAR(near_snr - far_snr, 6.020599, 1e-4);

    // n=4 ⇒ doubling range loses 12.04 dB.
    const Scalar n4_near = SeekerModel::snr_db_at_range(20.0, 1000.0,
                                                          1000.0, 4.0);
    const Scalar n4_far  = SeekerModel::snr_db_at_range(20.0, 1000.0,
                                                          2000.0, 4.0);
    EXPECT_NEAR(n4_near - n4_far, 12.041199, 1e-4);
}

TEST(SeekerHelpers, FovGateAxialBoresight)
{
    // Boresight forward (+X), LOS forward → in FOV.
    Eigen::Matrix<Scalar, 3, 1> los_fwd; los_fwd << 1.0, 0.0, 0.0;
    EXPECT_TRUE(SeekerModel::in_fov(los_fwd, 0.0, 0.0, 0.1));

    // LOS at 0.2 rad off-axis with FOV ±0.1 rad → out.
    Eigen::Matrix<Scalar, 3, 1> los_off;
    los_off << std::cos(0.2), std::sin(0.2), 0.0;
    EXPECT_FALSE(SeekerModel::in_fov(los_off, 0.0, 0.0, 0.1));

    // FOV widened to ±0.3 rad → in.
    EXPECT_TRUE(SeekerModel::in_fov(los_off, 0.0, 0.0, 0.3));
}

TEST(SeekerHelpers, LosRateFromCrossProduct)
{
    Eigen::Matrix<Scalar, 3, 1> r; r << 100.0, 0.0, 0.0;
    Eigen::Matrix<Scalar, 3, 1> v; v << 0.0, 50.0, 0.0;
    auto omega = SeekerModel::los_rate_body(r, v);
    // |omega| = |v|/|r| = 0.5 rad/s; direction +Z body
    EXPECT_NEAR(omega.norm(), 0.5, 1e-12);
    EXPECT_NEAR(omega[2], 0.5, 1e-12);
}

// ─────────────────────────── Spec validation ─────────────────────────

TEST(SeekerModel, RejectsZeroFov)
{
    SeekerSpec bad = ir_spec(); bad.fov_half_angle_rad = 0.0;
    SeekerInputs in;
    SeekerModel m;
    EXPECT_THROW(m.measure(bad, in), std::invalid_argument);
}

TEST(SeekerModel, RejectsSaturationBelowThreshold)
{
    SeekerSpec bad = ir_spec();
    bad.snr_saturation_db = 1.0;
    bad.snr_threshold_db = 5.0;
    SeekerInputs in;
    SeekerModel m;
    EXPECT_THROW(m.measure(bad, in), std::invalid_argument);
}

TEST(SeekerModel, RejectsInvalidRangeBounds)
{
    SeekerSpec bad = ir_spec();
    bad.min_range_m = 100.0;
    bad.max_range_m = 50.0;
    SeekerInputs in;
    SeekerModel m;
    EXPECT_THROW(m.measure(bad, in), std::invalid_argument);
}

// ─────────────────────────── IR seeker ───────────────────────────────

TEST(IRSeeker, LocksAtMidRangeForwardTarget)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);

    auto out = m.measure(s, in);
    EXPECT_TRUE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::None);
    // No range for IR.
    EXPECT_LT(out.range_m, 0.0);
    // SNR @500 m, n=2: 20 + 10*2*log10(1000/500) = 20 + 6.02 ≈ 26.02 → P=1.
    EXPECT_NEAR(out.snr_db, 26.02, 0.05);
    EXPECT_NEAR(out.p_lock, 1.0, 1e-12);
    // LOS body should equal +X (vehicle pointing north).
    EXPECT_NEAR(out.los_unit_body[0], 1.0, 1e-9);
    EXPECT_NEAR(out.los_unit_body[1], 0.0, 1e-9);
}

TEST(IRSeeker, OutOfFovWhenTargetSidewaysAndNarrowFov)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.fov_half_angle_rad = 5.0 * PI / 180.0;     // ±5°
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    // Target 90° off-axis (east of vehicle): pos = (0, 500, 0)
    in.target.pos_ned_launch[0] = 0.0;
    in.target.pos_ned_launch[1] = 500.0;
    in.target.pos_ned_launch[2] = 0.0;
    in.target.has_pos_ned_launch = true;

    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::OutOfFov);
}

TEST(IRSeeker, FailsAtVeryLongRangeFromSnr)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(1.0e6);            // 1000 km
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::SnrTooLow);
}

// ─────────────────────────── RF Active seeker ────────────────────────

TEST(RFActiveSeeker, ProvidesRangeWhenLocked)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(2000.0);

    auto out = m.measure(s, in);
    EXPECT_TRUE(out.locked);
    EXPECT_NEAR(out.range_m, 2000.0, 1e-9);
}

TEST(RFActiveSeeker, OutOfRangeBelowMin)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(10.0);              // < 50 m min
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::OutOfRange);
}

TEST(RFActiveSeeker, OutOfRangeAboveMax)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(50000.0);           // > 30 km max
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::OutOfRange);
}

TEST(RFActiveSeeker, JammedFails)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(2000.0);
    in.countermeasure = true;
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::Jammed);
}

// ─────────────────────────── RF Semi-Active seeker ───────────────────

TEST(RFSemiActiveSeeker, FailsWithoutIlluminator)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    s.kind = SeekerKind::RFSemiActive;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(2000.0);
    in.illuminator_on = false;
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason, SeekerMeasurement::FailReason::IlluminatorOff);
}

TEST(RFSemiActiveSeeker, LocksWhenIlluminated)
{
    SeekerModel m;
    SeekerSpec s = rf_active_spec();
    s.kind = SeekerKind::RFSemiActive;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(2000.0);
    in.illuminator_on = true;
    auto out = m.measure(s, in);
    EXPECT_TRUE(out.locked);
}

// ─────────────────────────── Optical seeker ──────────────────────────

TEST(OpticalSeeker, FailsAtNight)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.kind = SeekerKind::Optical;
    s.daylight_zenith_max_rad = PI / 2.0;        // sun above horizon
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    in.sun_zenith_rad = 2.5;                      // sun well below horizon
    auto out = m.measure(s, in);
    EXPECT_FALSE(out.locked);
    EXPECT_EQ(out.fail_reason,
              SeekerMeasurement::FailReason::DaylightFailure);
}

TEST(OpticalSeeker, LocksAtNoon)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.kind = SeekerKind::Optical;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    in.sun_zenith_rad = 0.1;
    auto out = m.measure(s, in);
    EXPECT_TRUE(out.locked);
}

// ─────────────────────────── Multispectral seeker ────────────────────

TEST(MultispectralSeeker, IgnoresDaylightGate)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.kind = SeekerKind::Multispectral;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    in.sun_zenith_rad = 3.0;                     // night
    auto out = m.measure(s, in);
    EXPECT_TRUE(out.locked);
}

// ─────────────────────────── LOS rate ────────────────────────────────

TEST(SeekerModel, LosRateNonZeroForCrossingTarget)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target.pos_ned_launch[0] = 1000.0;
    in.target.pos_ned_launch[1] = 0.0;
    in.target.pos_ned_launch[2] = 0.0;
    in.target.has_pos_ned_launch = true;
    in.target.vel_ned[0] = 0.0;
    in.target.vel_ned[1] = 50.0;                  // crossing east
    in.target.vel_ned[2] = 0.0;
    auto out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    EXPECT_GT(std::abs(out.los_rate_body_dps[2]), 0.5);
}

TEST(SeekerModel, LosRateZeroForCollinearApproach)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(1000.0);
    in.target.vel_ned[0] = -50.0;                 // closing head-on
    auto out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    EXPECT_NEAR(out.los_rate_body_dps.norm(), 0.0, 1e-9);
}

// ─────────────────────────── Noise injection ─────────────────────────

TEST(SeekerModel, ZeroNoiseSamplesGiveExactLOS)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.arw_sigma_rad = 0.01;
    s.bias_sigma_rad = 0.01;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    auto out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    EXPECT_NEAR(out.los_unit_body[0], 1.0, 1e-9);
}

TEST(SeekerModel, NoiseSamplesPerturbLOS)
{
    SeekerModel m;
    SeekerSpec s = ir_spec();
    s.arw_sigma_rad = 0.01;
    s.bias_sigma_rad = 0.0;
    SeekerInputs in;
    in.vehicle = vehicle_at_origin_pointing_north();
    in.target  = target_north(500.0);
    in.arw_body[1] = 1.0;                         // 1 σ on Y axis
    auto out = m.measure(s, in);
    ASSERT_TRUE(out.locked);
    // Expect Y component non-zero (perturbed LOS).
    EXPECT_GT(std::abs(out.los_unit_body[1]), 1e-4);
}

// ─────────────────────────── Labels ──────────────────────────────────

TEST(SeekerLabels, KindNamesNonEmpty)
{
    using jihad::gnc::seeker_kind_name;
    EXPECT_STRNE(seeker_kind_name(SeekerKind::IR), "");
    EXPECT_STRNE(seeker_kind_name(SeekerKind::RFActive), "");
    EXPECT_STRNE(seeker_kind_name(SeekerKind::RFSemiActive), "");
    EXPECT_STRNE(seeker_kind_name(SeekerKind::Optical), "");
    EXPECT_STRNE(seeker_kind_name(SeekerKind::Multispectral), "");
}

TEST(SeekerLabels, FailReasonLabelsNonEmpty)
{
    using jihad::gnc::fail_reason_label;
    using FR = SeekerMeasurement::FailReason;
    EXPECT_STRNE(fail_reason_label(FR::None), "");
    EXPECT_STRNE(fail_reason_label(FR::OutOfFov), "");
    EXPECT_STRNE(fail_reason_label(FR::OutOfRange), "");
    EXPECT_STRNE(fail_reason_label(FR::SnrTooLow), "");
    EXPECT_STRNE(fail_reason_label(FR::IlluminatorOff), "");
    EXPECT_STRNE(fail_reason_label(FR::Jammed), "");
    EXPECT_STRNE(fail_reason_label(FR::DaylightFailure), "");
}
