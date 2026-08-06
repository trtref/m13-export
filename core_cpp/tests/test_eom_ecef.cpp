// SPDX-License-Identifier: Apache-2.0
// test_eom_ecef.cpp — J-GEO-ECEF.TRUE-INTEGRATOR slice 1a.
//
// Verifies the isolated true-ECEF translational acceleration core
// `RocketDynamics::translational_accel_ecef`. The point of the round-earth
// integrator is to evaluate every term (gravity + apparent forces + body force
// rotation) in ECEF at the TRUE position, eliminating the launch-fixed-NED
// basis-rotation error that the legacy `calculate_derivatives` carries (it adds
// LOCAL-NED gravity to launch-NED forces — a ~0.46 m/s² / 4.7%-of-g spurious
// horizontal at 300 km). These tests lock:
//   1. Origin equivalence — at the launch point local-NED == launch-NED, so the
//      ECEF accel rotated to launch-NED equals the legacy NED accel.
//   2. Frame honesty — at 300 km downrange the new gravity (in launch-NED) is
//      the consistent `C_launch · g_ecef`, NOT the legacy local-NED `gravity_j2`
//      value, and the two differ by the documented ~0.46 m/s² horizontal.
//   3. Body-force rotation body→local-NED→ECEF.
//   4. NaN-safety (Rule #12).
//
// @req SR-PER-005 Rule #20 Rule #12 Rule #36

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/dynamics/earth_model.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/gravity.hpp"

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::EarthModel;
using jihad::dynamics::GravityModel;
using jihad::dynamics::RocketDynamics;
using jihad::dynamics::RocketDynamicsConfig;

namespace {

constexpr Scalar kMass = 100.0;

RocketDynamicsConfig make_config(const Vector3& origin_lla, GravityModel grav,
                                 bool coriolis, bool centrifugal) {
    RocketDynamicsConfig cfg;
    cfg.mass_dry = kMass;
    cfg.mass_propellant = 0.0;
    cfg.Ixx = cfg.Iyy = cfg.Izz = 1.0;
    cfg.burn_time = 5.0;
    cfg.gravity_model = grav;
    cfg.origin_lla = origin_lla;
    cfg.enable_coriolis_force = coriolis;
    cfg.enable_centrifugal_force = centrifugal;
    cfg.use_inertia_derivative = false;
    return cfg;
}

// Riyadh-ish launch origin (24.7°N, 46.7°E, MSL), radians.
const Vector3 kOriginLla(24.7 * M_PI / 180.0, 46.7 * M_PI / 180.0, 0.0);
const Vector4 kIdentityQ(1.0, 0.0, 0.0, 0.0);  // body == NED

}  // namespace

// ---------------------------------------------------------------------------
// 1. At the launch origin, local-NED == launch-NED, so the ECEF accel rotated
//    back to launch-NED must equal the legacy `calculate_derivatives` accel.
// ---------------------------------------------------------------------------
TEST(EomEcef, OriginEquivalence_J2_GravityPlusBodyForce) {
    const auto cfg = make_config(kOriginLla, GravityModel::J2,
                                 /*coriolis=*/false, /*centrifugal=*/false);
    const RocketDynamics dyn(cfg);
    const EarthModel earth(kOriginLla);

    const Vector3 pos_ned = Vector3::Zero();          // at the pad
    const Vector3 vel_ned = Vector3::Zero();
    const Vector3 r_ecef = earth.ned_to_ecef(pos_ned);
    const Vector3 F_body(kMass * 5.0, 0.0, 0.0);      // 5 m/s² along body +x

    // Legacy path (launch-NED): velocity_dot is segment [3..5] of the 13-vector.
    const auto d = dyn.calculate_derivatives(pos_ned, vel_ned, kIdentityQ,
                                             Vector3::Zero(), F_body,
                                             Vector3::Zero(), kMass);
    const Vector3 a_legacy_ned = d.segment<3>(3);

    // New path (ECEF), rotated back into launch-NED for comparison.
    const Vector3 a_ecef =
        dyn.translational_accel_ecef(r_ecef, /*v_ecef=*/Vector3::Zero(),
                                     kIdentityQ, F_body, kMass);
    const Vector3 a_new_launch_ned = earth.C_ecef_to_ned() * a_ecef;

    EXPECT_NEAR(a_new_launch_ned(0), a_legacy_ned(0), 1e-6);
    EXPECT_NEAR(a_new_launch_ned(1), a_legacy_ned(1), 1e-6);
    EXPECT_NEAR(a_new_launch_ned(2), a_legacy_ned(2), 1e-6);
}

// ---------------------------------------------------------------------------
// 2. THE CORE LOCK — at 300 km downrange the new method's gravity is the
//    frame-consistent launch-NED `C_launch · g_ecef`, NOT the legacy local-NED
//    `gravity_j2`, and the two differ by the documented ~0.46 m/s² horizontal.
// ---------------------------------------------------------------------------
TEST(EomEcef, FrameHonest_LaunchConsistentGravity_NotLocalNed_At300km) {
    const auto cfg = make_config(kOriginLla, GravityModel::J2,
                                 /*coriolis=*/false, /*centrifugal=*/false);
    const RocketDynamics dyn(cfg);
    const EarthModel earth(kOriginLla);

    // 300 km due north, 10 km altitude.
    const Vector3 pos_ned(300.0e3, 0.0, -10.0e3);
    const Vector3 r_ecef = earth.ned_to_ecef(pos_ned);

    // New method, gravity only (no body force, no apparent forces).
    const Vector3 a_ecef = dyn.translational_accel_ecef(
        r_ecef, Vector3::Zero(), kIdentityQ, Vector3::Zero(), kMass);
    const Vector3 a_new_launch_ned = earth.C_ecef_to_ned() * a_ecef;

    // Independent expected value: the consistent launch-NED gravity.
    const Vector3 g_ecef = jihad::math::gravity_ecef(r_ecef, "j2");
    const Vector3 expect_launch_ned = earth.C_ecef_to_ned() * g_ecef;
    EXPECT_NEAR(a_new_launch_ned(0), expect_launch_ned(0), 1e-9);
    EXPECT_NEAR(a_new_launch_ned(1), expect_launch_ned(1), 1e-9);
    EXPECT_NEAR(a_new_launch_ned(2), expect_launch_ned(2), 1e-9);

    // The LEGACY (buggy) value: local-NED gravity consumed as launch-NED.
    const Vector3 g_legacy_local_ned =
        jihad::math::gravity_j2(r_ecef, kMass) / kMass;

    // The fix must DIFFER from the bug by a real horizontal (N/E) magnitude —
    // the documented ~0.46 m/s² (4.7% of g) basis error at 300 km.
    const Vector3 delta = a_new_launch_ned - g_legacy_local_ned;
    const Scalar horiz = std::hypot(delta(0), delta(1));
    EXPECT_GT(horiz, 0.40);
    EXPECT_LT(horiz, 0.55);
    // The new value carries a real southward (negative-north) gravity pull that
    // the legacy local-NED value almost entirely misses.
    EXPECT_LT(a_new_launch_ned(0), -0.30);
    EXPECT_GT(g_legacy_local_ned(0), -0.10);
}

// ---------------------------------------------------------------------------
// 3. Body force rotates body→local-NED→ECEF correctly (identity attitude at
//    the pad ⇒ body +x maps to local north).
// ---------------------------------------------------------------------------
TEST(EomEcef, BodyForceRotation_ThroughLocalNed) {
    const auto cfg = make_config(kOriginLla, GravityModel::Constant,
                                 /*coriolis=*/false, /*centrifugal=*/false);
    const RocketDynamics dyn(cfg);
    const EarthModel earth(kOriginLla);
    const Vector3 r_ecef = earth.ned_to_ecef(Vector3::Zero());  // pad

    const Vector3 F_body(kMass * 3.0, 0.0, 0.0);  // 3 m/s² body +x
    const Vector3 a_ecef = dyn.translational_accel_ecef(
        r_ecef, Vector3::Zero(), kIdentityQ, F_body, kMass);

    // Subtract gravity to isolate the body-force contribution, then rotate to
    // launch-NED: body +x at the pad with identity attitude == local north.
    const Vector3 g_ecef = jihad::math::gravity_ecef(r_ecef, "constant");
    const Vector3 body_only_launch_ned = earth.C_ecef_to_ned() * (a_ecef - g_ecef);
    EXPECT_NEAR(body_only_launch_ned(0), 3.0, 1e-6);   // north
    EXPECT_NEAR(body_only_launch_ned(1), 0.0, 1e-6);   // east
    EXPECT_NEAR(body_only_launch_ned(2), 0.0, 1e-6);   // down
}

// ---------------------------------------------------------------------------
// 4. NaN-safety (Rule #12): a non-finite body force contributes nothing rather
//    than poisoning v̇; the gravity term survives finite.
// ---------------------------------------------------------------------------
TEST(EomEcef, NanSafe_NonFiniteBodyForce_FallsBackToGravity) {
    const auto cfg = make_config(kOriginLla, GravityModel::J2,
                                 /*coriolis=*/false, /*centrifugal=*/false);
    const RocketDynamics dyn(cfg);
    const EarthModel earth(kOriginLla);
    const Vector3 r_ecef = earth.ned_to_ecef(Vector3(50.0e3, 0.0, -20.0e3));

    const Vector3 F_nan(std::nan(""), 0.0, 0.0);
    const Vector3 a_ecef = dyn.translational_accel_ecef(
        r_ecef, Vector3::Zero(), kIdentityQ, F_nan, kMass);

    EXPECT_TRUE(std::isfinite(a_ecef(0)));
    EXPECT_TRUE(std::isfinite(a_ecef(1)));
    EXPECT_TRUE(std::isfinite(a_ecef(2)));
    // With the body force dropped, the result is exactly the gravity term.
    const Vector3 g_ecef = jihad::math::gravity_ecef(r_ecef, "j2");
    EXPECT_NEAR(a_ecef(0), g_ecef(0), 1e-9);
    EXPECT_NEAR(a_ecef(1), g_ecef(1), 1e-9);
    EXPECT_NEAR(a_ecef(2), g_ecef(2), 1e-9);
}

// ===========================================================================
// Slice 1b-A — the EOM-level gating flag `frame_honest_gravity`, the path the
// simulator's ecef frame actually drives (state stays launch-NED).
// ===========================================================================

// 5. With the flag set, calculate_derivatives' translational accel uses the
//    frame-consistent launch-NED gravity (= C_launch · g_ecef), fixing the
//    long-range basis error vs the legacy local-NED gravity.
TEST(EomEcef, CalcDerivatives_FrameHonestGravity_FixesLongRangeBasisError) {
    const EarthModel earth(kOriginLla);
    const Vector3 pos_ned(300.0e3, 0.0, -10.0e3);  // 300 km north, 10 km up

    auto cfg_legacy = make_config(kOriginLla, GravityModel::J2, false, false);
    auto cfg_honest = cfg_legacy;
    cfg_honest.frame_honest_gravity = true;
    const RocketDynamics dyn_legacy(cfg_legacy);
    const RocketDynamics dyn_honest(cfg_honest);

    const Vector3 a_legacy =
        dyn_legacy
            .calculate_derivatives(pos_ned, Vector3::Zero(), kIdentityQ,
                                   Vector3::Zero(), Vector3::Zero(),
                                   Vector3::Zero(), kMass)
            .segment<3>(3);
    const Vector3 a_honest =
        dyn_honest
            .calculate_derivatives(pos_ned, Vector3::Zero(), kIdentityQ,
                                   Vector3::Zero(), Vector3::Zero(),
                                   Vector3::Zero(), kMass)
            .segment<3>(3);

    // Honest path == C_launch · g_ecef (the consistent launch-NED gravity).
    const Vector3 r_ecef = earth.ned_to_ecef(pos_ned);
    const Vector3 expect =
        earth.C_ecef_to_ned() * jihad::math::gravity_ecef(r_ecef, "j2");
    EXPECT_NEAR(a_honest(0), expect(0), 1e-9);
    EXPECT_NEAR(a_honest(1), expect(1), 1e-9);
    EXPECT_NEAR(a_honest(2), expect(2), 1e-9);

    // The fix moves the horizontal accel by the documented ~0.46 m/s².
    const Scalar horiz =
        std::hypot(a_honest(0) - a_legacy(0), a_honest(1) - a_legacy(1));
    EXPECT_GT(horiz, 0.40);
    EXPECT_LT(horiz, 0.55);
}

// 6. Flag OFF must be byte-exact with the legacy `compute_gravity` dispatch
//    (Rule #20 — the flat_ned / tactical path is untouched).
TEST(EomEcef, CalcDerivatives_FlagOff_ByteExactLegacyGravity) {
    const EarthModel earth(kOriginLla);
    const Vector3 pos_ned(120.0e3, 35.0e3, -40.0e3);

    auto cfg = make_config(kOriginLla, GravityModel::J2, false, false);
    ASSERT_FALSE(cfg.frame_honest_gravity);
    const RocketDynamics dyn(cfg);

    const Vector3 a =
        dyn.calculate_derivatives(pos_ned, Vector3::Zero(), kIdentityQ,
                                  Vector3::Zero(), Vector3::Zero(),
                                  Vector3::Zero(), kMass)
            .segment<3>(3);
    const Vector3 g_legacy =
        earth.compute_gravity(pos_ned, kMass, GravityModel::J2) / kMass;
    EXPECT_DOUBLE_EQ(a(0), g_legacy(0));
    EXPECT_DOUBLE_EQ(a(1), g_legacy(1));
    EXPECT_DOUBLE_EQ(a(2), g_legacy(2));
}

// ---------------------------------------------------------------------------
// 7. Slice 1c CLOSURE-BY-PROOF — the attitude transport-rate term is NOT needed.
//
//    The sim integrates attitude as a quaternion q : body→launch-NED and rotates
//    the body force with it, F_ned = R(q)·F_body. Because launch-NED ↔ ECEF is a
//    CONSTANT rigid rotation C (the pad's cached `C_ecef_to_ned`), this is the
//    exact ECEF body force expressed in launch-NED:
//        body→ECEF = Cᵀ·R(q)  ⇒  C·(Cᵀ·R(q)·F_body) = R(q)·F_body.
//    A "transport-rate" correction only arises if attitude is carried in the
//    MOVING local-NED frame (the D2 design we deliberately did NOT take). This
//    test pins two facts:
//      (a) the launch-NED body force IS the frame-exact round-earth body force
//          (identity to 1e-9), and
//      (b) re-rotating it through the LOCAL-NED basis at a downrange point — what
//          a transport-rate / body→local-NED model would do — CHANGES it by a
//          large, range-growing amount. So adding the transport rate here would
//          CORRUPT a correct answer, not refine it.
// ---------------------------------------------------------------------------
TEST(EomEcef, Slice1c_TransportRateUnneeded_BodyForceFrameExactInLaunchNed) {
    const EarthModel earth(kOriginLla);

    // 300 km downrange, 80 km up — a genuinely long-range powered geometry.
    const Vector3 pos_ned(300.0e3, 50.0e3, -80.0e3);
    const Vector3 r_ecef = earth.ned_to_ecef(pos_ned);

    // Arbitrary non-trivial body attitude (normalized) and body force.
    Vector4 q(0.92, 0.10, 0.30, 0.20);
    q /= q.norm();
    const Vector3 F_body(1234.0, -567.0, 890.0);  // ~1.6 kN body force

    const Matrix3 R = RocketDynamics::quaternion_to_rotation_matrix(q);
    const Matrix3 C = earth.C_ecef_to_ned();  // constant launch rotation

    // (a) The sim's body force in launch-NED.
    const Vector3 F_launch = R * F_body;
    // Independently: express it in ECEF via the constant launch rotation, then
    // bring it back — must be identical (no transport-rate term in between).
    const Vector3 F_ecef = C.transpose() * R * F_body;  // body→ECEF · F_body
    const Vector3 F_launch_via_ecef = C * F_ecef;
    EXPECT_NEAR((F_launch - F_launch_via_ecef).norm(), 0.0, 1e-9);

    // (b) The LOCAL-NED rotation at the downrange sub-point differs from the
    //     launch rotation; routing the body force through it (the transport-rate
    //     / local-NED interpretation) yields a materially different force.
    const jihad::math::NavLLA lla = jihad::math::ecef_to_lla(r_ecef);
    const Matrix3 C_local =
        jihad::math::rot_ecef_to_ned(lla.lat_rad, lla.lon_rad);
    const Vector3 F_launch_if_local = C * (C_local.transpose() * R * F_body);
    const double delta = (F_launch_if_local - F_launch).norm();
    // ~|F|·(downrange/R_earth) ≈ 1.6 kN · 0.047 ≈ 75 N — far above any rounding.
    EXPECT_GT(delta, 10.0);
    // And the two bases genuinely differ (this is not a trivial identity).
    EXPECT_GT((C_local - C).norm(), 1e-3);
}

// ---------------------------------------------------------------------------
// 8. Attitude-rate frame contract — q is body→launch-fixed-NED and omega_body
//    is the BODY rate RELATIVE TO that same frame.  The round-Earth flags
//    affect translation; they must not silently reinterpret omega as an
//    inertial rate or inject Earth rotation into q_dot.
// ---------------------------------------------------------------------------
TEST(EomEcef, AttitudeRateContract_ZeroRelativeRateHasZeroDerivative) {
    auto cfg = make_config(kOriginLla, GravityModel::J2,
                           /*coriolis=*/true, /*centrifugal=*/true);
    cfg.frame_honest_gravity = true;
    const RocketDynamics dyn(cfg);

    Vector4 q(0.92, 0.10, 0.30, 0.20);
    q /= q.norm();
    const auto derivative =
        dyn.calculate_derivatives(Vector3::Zero(), Vector3::Zero(), q,
                                  Vector3::Zero(), Vector3::Zero(),
                                  Vector3::Zero(), kMass);

    const Vector4 q_dot = derivative.segment<4>(6);
    EXPECT_DOUBLE_EQ(q_dot(0), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(1), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(2), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(3), 0.0);
}

// A non-zero relative rate still follows the standard Hamilton derivative.
// Pin the one-step direction and the unit/orthonormal invariants requested by
// the rotating-frame audit without changing the flat-NED arithmetic path.
TEST(EomEcef, AttitudeRateContract_OneStepPreservesRotationInvariants) {
    const Vector4 q = kIdentityQ;
    const Vector3 omega_relative_body(0.0, 0.0, 0.2);
    const Vector4 q_dot =
        RocketDynamics::quaternion_derivative(q, omega_relative_body);

    EXPECT_DOUBLE_EQ(q_dot(0), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(1), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(2), 0.0);
    EXPECT_DOUBLE_EQ(q_dot(3), 0.1);
    EXPECT_DOUBLE_EQ(q.dot(q_dot), 0.0);

    constexpr Scalar kStepS = 0.01;
    const Vector4 q_next = (q + kStepS * q_dot).normalized();
    const Matrix3 rotation =
        RocketDynamics::quaternion_to_rotation_matrix(q_next);
    const Matrix3 orthogonality_error =
        rotation.transpose() * rotation - Matrix3::Identity();

    EXPECT_NEAR(q_next.norm(), 1.0, 1e-15);
    EXPECT_LT(orthogonality_error.norm(), 1e-14);
    EXPECT_NEAR(rotation.determinant(), 1.0, 1e-14);
    EXPECT_GT(rotation(1, 0), 0.0);
}

// The stored rate is relative to launch-fixed NED, but Euler's equation is an
// inertial angular-momentum balance. This one-step identity is the decisive
// rotating-frame closure: converting the returned relative derivative back to
// the inertial derivative must reproduce Euler exactly.
TEST(EomEcef, RotatingFrameRigidBodyRhsMatchesInertialEuler) {
    Matrix3 inertia = Matrix3::Zero();
    inertia.diagonal() = Vector3(2.0, 3.0, 5.0);
    Matrix3 inertia_dot = Matrix3::Zero();
    inertia_dot.diagonal() = Vector3(-0.02, -0.03, -0.05);
    const Vector3 omega_relative(0.12, -0.21, 0.34);
    const Vector3 frame_omega_body(
        2.7e-5, -6.5e-5, -1.9e-5);
    const Vector3 moment_body(0.7, -0.4, 0.2);

    const Vector3 relative_acceleration =
        RocketDynamics::relative_angular_acceleration_body(
            inertia, inertia_dot, omega_relative, frame_omega_body,
            moment_body, /*use_inertia_derivative=*/true);

    const Vector3 omega_inertial =
        omega_relative + frame_omega_body;
    const Vector3 inertial_acceleration_from_relative =
        relative_acceleration -
        omega_relative.cross(frame_omega_body);
    const Vector3 inertial_acceleration_from_euler =
        inertia.colPivHouseholderQr().solve(
            moment_body -
            omega_inertial.cross(inertia * omega_inertial) -
            inertia_dot * omega_inertial);

    EXPECT_LT(
        (inertial_acceleration_from_relative -
         inertial_acceleration_from_euler).norm(),
        1.0e-14);
}

TEST(EomEcef, RotatingFrameRigidBodyRhsInverseRecoversHeldMoment) {
    Matrix3 inertia = Matrix3::Zero();
    inertia.diagonal() = Vector3(1.5, 4.0, 6.0);
    Matrix3 inertia_dot = Matrix3::Zero();
    inertia_dot.diagonal() = Vector3(-0.01, -0.04, -0.06);
    const Vector3 omega_relative(-0.31, 0.17, 0.09);
    const Vector3 frame_omega_body(
        1.1e-5, -3.2e-5, 6.4e-5);
    const Vector3 moment_body(-0.2, 0.8, -0.5);

    const Vector3 relative_acceleration =
        RocketDynamics::relative_angular_acceleration_body(
            inertia, inertia_dot, omega_relative, frame_omega_body,
            moment_body, /*use_inertia_derivative=*/true);
    const Vector3 recovered_moment =
        RocketDynamics::moment_from_relative_angular_acceleration_body(
            inertia, inertia_dot, omega_relative, frame_omega_body,
            relative_acceleration, /*use_inertia_derivative=*/true);

    EXPECT_LT((recovered_moment - moment_body).norm(), 1.0e-13);
}

TEST(EomEcef, ZeroFrameRateRetainsEstablishedEulerEquation) {
    Matrix3 inertia = Matrix3::Zero();
    inertia.diagonal() = Vector3(2.0, 3.0, 4.0);
    const Vector3 omega(0.2, -0.3, 0.4);
    const Vector3 moment(0.5, -0.1, 0.7);
    const Vector3 expected =
        inertia.colPivHouseholderQr().solve(
            moment - omega.cross(inertia * omega));
    const Vector3 actual =
        RocketDynamics::relative_angular_acceleration_body(
            inertia, Matrix3::Zero(), omega, Vector3::Zero(), moment,
            /*use_inertia_derivative=*/false);

    EXPECT_DOUBLE_EQ(actual(0), expected(0));
    EXPECT_DOUBLE_EQ(actual(1), expected(1));
    EXPECT_DOUBLE_EQ(actual(2), expected(2));
}

TEST(EomEcef, RotatingFrameRigidBodyRhsRejectsNonFiniteInput) {
    Matrix3 inertia = Matrix3::Identity();
    Vector3 poisoned_rate = Vector3::Zero();
    poisoned_rate(1) = std::numeric_limits<Scalar>::quiet_NaN();

    EXPECT_THROW(
        RocketDynamics::relative_angular_acceleration_body(
            inertia, Matrix3::Zero(), poisoned_rate, Vector3::Zero(),
            Vector3::Zero(), /*use_inertia_derivative=*/false),
        std::invalid_argument);
}
