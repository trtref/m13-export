// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::build_sdc (State-Dependent Coefficient builder).
//
// Coverage:
//   * Nominal build: valid, A_d = I + A·dt structure, kinematics block,
//     static-stiffness sign, control effectiveness sign.
//   * Static-stiffness sign: a statically-stable airframe (Cm_α < 0)
//     produces a restoring pitch-attitude → pitch-rate coupling.
//   * Adversarial degradation (Rule #12): non-positive inertia, non-positive
//     dt, and non-finite operating point each return valid=false with an
//     identity/zero model (safe fallback).
//   * Low airspeed zeroes aerodynamic rate damping (avoids the /V blow-up).
//
// @req SR-CTL-SDRE-002

#include <gtest/gtest.h>

#include "jihad/gnc/sdre_sdc_model.hpp"

#include <cmath>
#include <limits>

using jihad::Scalar;
using jihad::gnc::build_sdc;
using jihad::gnc::SdcAeroModel;
using jihad::gnc::SdcMatrices;

namespace {

// A representative statically-stable tactical airframe.
SdcAeroModel nominal_model() {
    SdcAeroModel m;
    m.cm_alpha_per_rad = -8.0;   // statically stable in pitch
    m.cm_delta_per_rad = -3.0;   // tail-controlled
    m.cm_q = -20.0;              // pitch damping
    m.cn_beta_per_rad = -8.0;    // statically stable in yaw
    m.cn_delta_per_rad = -3.0;
    m.cn_r = -20.0;
    m.cl_delta_per_rad = 0.5;
    m.cl_p = -5.0;
    m.ref_area_m2 = 0.05;
    m.ref_length_m = 0.2;
    m.Ixx = 0.5;
    m.Iyy = 12.0;
    m.Izz = 12.0;
    return m;
}

constexpr Scalar kDt = 0.01;
constexpr Scalar kQBar = 4.0e4;      // Pa (high-q supersonic)
constexpr Scalar kAirspeed = 500.0;  // m/s

}  // namespace

TEST(SdreSdcModel, NominalBuildIsValidWithExpectedStructure) {
    const SdcAeroModel m = nominal_model();
    const SdcMatrices sdc =
        build_sdc(m, kQBar, kAirspeed, /*p=*/0.0, /*q=*/0.0, /*r=*/0.0, kDt);
    ASSERT_TRUE(sdc.valid);
    ASSERT_TRUE(sdc.A_d.allFinite());
    ASSERT_TRUE(sdc.B_d.allFinite());

    // Kinematics block A[0:3,3:6] = I → A_d has dt there.
    EXPECT_DOUBLE_EQ(sdc.A_d(0, 3), kDt);
    EXPECT_DOUBLE_EQ(sdc.A_d(1, 4), kDt);
    EXPECT_DOUBLE_EQ(sdc.A_d(2, 5), kDt);

    // Discretised diagonal starts from the identity.
    EXPECT_NEAR(sdc.A_d(0, 0), 1.0, 1e-3);

    // Control effectiveness B[4,1] = Cm_δ·q̄·S·d / Iyy, discretised ×dt.
    const Scalar eff = kQBar * m.ref_area_m2 * m.ref_length_m;
    const Scalar expected_b41 = m.cm_delta_per_rad * eff / m.Iyy * kDt;
    EXPECT_NEAR(sdc.B_d(4, 1), expected_b41, 1e-9);

    // Roll has control authority in B[3,0], none in the static-stiffness rows.
    const Scalar expected_b30 = m.cl_delta_per_rad * eff / m.Ixx * kDt;
    EXPECT_NEAR(sdc.B_d(3, 0), expected_b30, 1e-9);
}

TEST(SdreSdcModel, StaticStabilityGivesRestoringPitchCoupling) {
    const SdcAeroModel m = nominal_model();  // Cm_α = −8 (stable)
    const SdcMatrices sdc =
        build_sdc(m, kQBar, kAirspeed, 0.0, 0.0, 0.0, kDt);
    ASSERT_TRUE(sdc.valid);
    // A(4,1) = Cm_α·eff/Iyy < 0 for a stable airframe → discretised
    // A_d(4,1) = A(4,1)·dt is negative (restoring pitch-rate response to a
    // positive pitch-attitude error).
    EXPECT_LT(sdc.A_d(4, 1), 0.0);
    // Yaw is likewise statically stable.
    EXPECT_LT(sdc.A_d(5, 2), 0.0);
}

TEST(SdreSdcModel, NonPositiveInertiaRejected) {
    SdcAeroModel m = nominal_model();
    m.Iyy = 0.0;  // degenerate
    const SdcMatrices sdc =
        build_sdc(m, kQBar, kAirspeed, 0.0, 0.0, 0.0, kDt);
    EXPECT_FALSE(sdc.valid);
    EXPECT_TRUE(sdc.A_d.isIdentity());
    EXPECT_TRUE(sdc.B_d.isZero());
}

TEST(SdreSdcModel, NonPositiveDtRejected) {
    const SdcAeroModel m = nominal_model();
    const SdcMatrices sdc =
        build_sdc(m, kQBar, kAirspeed, 0.0, 0.0, 0.0, /*dt=*/0.0);
    EXPECT_FALSE(sdc.valid);
    EXPECT_TRUE(sdc.A_d.isIdentity());
}

TEST(SdreSdcModel, NonFiniteOperatingPointRejected) {
    const SdcAeroModel m = nominal_model();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const SdcMatrices sdc = build_sdc(m, kQBar, kAirspeed, nan, 0.0, 0.0, kDt);
    EXPECT_FALSE(sdc.valid);
    EXPECT_TRUE(sdc.A_d.isIdentity());
    EXPECT_TRUE(sdc.B_d.isZero());
}

TEST(SdreSdcModel, LowAirspeedZeroesAeroDamping) {
    const SdcAeroModel m = nominal_model();
    // Airspeed below the floor → damping terms must be exactly zero, so the
    // rate-block diagonal is just the identity (A(i,i)=0 → A_d(i,i)=1).
    const SdcMatrices sdc = build_sdc(m, kQBar, /*airspeed=*/0.5, 0.0, 0.0,
                                      0.0, kDt);
    ASSERT_TRUE(sdc.valid);
    EXPECT_DOUBLE_EQ(sdc.A_d(3, 3), 1.0);
    EXPECT_DOUBLE_EQ(sdc.A_d(4, 4), 1.0);
    EXPECT_DOUBLE_EQ(sdc.A_d(5, 5), 1.0);
}
