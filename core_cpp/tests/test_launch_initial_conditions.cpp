// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_launch_initial_conditions.cpp
//
// R3.8.4 — AirLaunchInitialCondition.  @req SR-AER-AIR-LAUNCH-001
// R3.8.5 — ShipLaunchInitialCondition. @req SR-AER-SHIP-LAUNCH-001
//
// The functions are pure (no state, no allocation) so the tests anchor:
//   - frame conventions (NED down positive, +X north on heading 0°)
//   - degenerate cases (ground at vertical, ship at rest with vertical
//     canister, air launch with zero pitch + zero heading)
//   - composition rules (vessel heading rotates ship-launch velocity,
//     vessel pitch tilts the launcher, carrier pitch rotates air-launch
//     velocity down)
//   - boundary cases (zero altitude, zero speed, vertical canister)

#include "jihad/sim/launch_initial_conditions.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::sim::AirLaunchParams;
using jihad::sim::compute_air_launch_initial_state;
using jihad::sim::compute_ground_launch_initial_state;
using jihad::sim::compute_ship_launch_initial_state;
using jihad::sim::GroundLaunchParams;
using jihad::sim::LaunchInitialState;
using jihad::sim::LaunchMode;
using jihad::sim::ShipLaunchParams;

namespace {

constexpr Scalar kTol = 1e-9;

// Helper: assert a quaternion is unit-norm to within a tight tolerance.
void ExpectUnitQuat(const Vector4& q, Scalar tol = 1e-12) {
    const Scalar n2 = q(0) * q(0) + q(1) * q(1) + q(2) * q(2) + q(3) * q(3);
    EXPECT_NEAR(n2, 1.0, tol) << "quat not unit: " << q.transpose();
}

}  // namespace

// ---------------------------------------------------------------------------
// Ground launch — sanity (the baseline that already exists today; the new
// header should reproduce the legacy Python helpers bit-by-bit).
// ---------------------------------------------------------------------------

TEST(LaunchIc_Ground, VerticalAtRest) {
    GroundLaunchParams p;  // defaults: pitch=90°, heading=0°, speed=0
    const auto ic = compute_ground_launch_initial_state(p);

    EXPECT_NEAR(ic.pos_ned.norm(), 0.0, kTol);
    EXPECT_NEAR(ic.vel_ned.norm(), 0.0, kTol);
    EXPECT_NEAR(ic.omega_body.norm(), 0.0, kTol);

    // Pitch=90°, heading=0° → body +X aligned with NED -Z (straight up).
    // Quaternion for ZYX(0, +π/2, 0) = (cos(π/4), 0, sin(π/4), 0).
    EXPECT_NEAR(ic.quat(0), std::cos(M_PI / 4.0), kTol);
    EXPECT_NEAR(ic.quat(1), 0.0,                   kTol);
    EXPECT_NEAR(ic.quat(2), std::sin(M_PI / 4.0), kTol);
    EXPECT_NEAR(ic.quat(3), 0.0,                   kTol);
    ExpectUnitQuat(ic.quat);
}

TEST(LaunchIc_Ground, InitialSpeedAlongBodyXMatchesPitchedVelocity) {
    GroundLaunchParams p;
    p.launch_pitch_deg   = 45.0;
    p.launch_heading_deg = 0.0;   // due north
    p.initial_speed_m_s  = 100.0;
    const auto ic = compute_ground_launch_initial_state(p);

    // At pitch 45° heading 0°, body +X projects to (N, E, D) =
    // (cos45°, 0, -sin45°) · 100 → ≈ (70.71, 0, -70.71).
    EXPECT_NEAR(ic.vel_ned(0), 100.0 * std::cos(M_PI / 4.0), 1e-9);
    EXPECT_NEAR(ic.vel_ned(1), 0.0,                          1e-9);
    EXPECT_NEAR(ic.vel_ned(2), -100.0 * std::sin(M_PI / 4.0), 1e-9);
}

// ---------------------------------------------------------------------------
// Air launch — R3.8.4
// ---------------------------------------------------------------------------

TEST(LaunchIc_Air, AltitudeMapsToNedDownNegative) {
    AirLaunchParams p;
    p.carrier_altitude_m  = 6000.0;
    p.carrier_speed_mps   = 0.0;     // pretend the carrier is hovering
    p.carrier_heading_deg = 0.0;
    p.carrier_pitch_deg   = 0.0;
    const auto ic = compute_air_launch_initial_state(p);

    EXPECT_NEAR(ic.pos_ned(0),  0.0,     kTol);
    EXPECT_NEAR(ic.pos_ned(1),  0.0,     kTol);
    EXPECT_NEAR(ic.pos_ned(2), -6000.0,  kTol);  // NED down is positive
}

TEST(LaunchIc_Air, LevelCarrierFlyingNorthInheritsVelocityNorth) {
    AirLaunchParams p;
    p.carrier_altitude_m  = 6000.0;
    p.carrier_speed_mps   = 250.0;
    p.carrier_heading_deg = 0.0;     // due north
    p.carrier_pitch_deg   = 0.0;     // level
    const auto ic = compute_air_launch_initial_state(p);

    // Velocity should be entirely along +N (no E, no D component).
    EXPECT_NEAR(ic.vel_ned(0),  250.0, 1e-9);
    EXPECT_NEAR(ic.vel_ned(1),  0.0,   1e-9);
    EXPECT_NEAR(ic.vel_ned(2),  0.0,   1e-9);
}

TEST(LaunchIc_Air, CarrierHeading90DegYieldsEastwardVelocity) {
    AirLaunchParams p;
    p.carrier_altitude_m  = 6000.0;
    p.carrier_speed_mps   = 200.0;
    p.carrier_heading_deg = 90.0;   // due east
    p.carrier_pitch_deg   = 0.0;
    const auto ic = compute_air_launch_initial_state(p);

    EXPECT_NEAR(ic.vel_ned(0),   0.0, 1e-9);
    EXPECT_NEAR(ic.vel_ned(1), 200.0, 1e-9);
    EXPECT_NEAR(ic.vel_ned(2),   0.0, 1e-9);
}

TEST(LaunchIc_Air, DiveAngleAddsDownwardVelocity) {
    AirLaunchParams p;
    p.carrier_altitude_m  = 6000.0;
    p.carrier_speed_mps   = 200.0;
    p.carrier_heading_deg = 0.0;
    p.carrier_pitch_deg   = -30.0;  // 30° nose-down dive
    const auto ic = compute_air_launch_initial_state(p);

    // v_NED = R_yaw(0) · R_pitch(-30°) · (200, 0, 0)
    //       = (200·cos30°, 0, 200·sin30°)   (down-positive)
    EXPECT_NEAR(ic.vel_ned(0),  200.0 * std::cos(30.0 * M_PI / 180.0), 1e-9);
    EXPECT_NEAR(ic.vel_ned(1),  0.0,                                    1e-9);
    EXPECT_NEAR(ic.vel_ned(2),  200.0 * std::sin(30.0 * M_PI / 180.0), 1e-9);
}

TEST(LaunchIc_Air, ReleaseSeparationAddsDownwardImpulseInLevelFlight) {
    AirLaunchParams p;
    p.carrier_altitude_m       = 6000.0;
    p.carrier_speed_mps        = 0.0;    // isolate the separation term
    p.carrier_pitch_deg        = 0.0;
    p.carrier_heading_deg      = 0.0;
    p.release_separation_mps   = 5.0;    // 5 m/s gravity drop
    const auto ic = compute_air_launch_initial_state(p);

    // In level flight, body +Z = NED +D (down) → +5 m/s on the D axis.
    EXPECT_NEAR(ic.vel_ned(0), 0.0, 1e-9);
    EXPECT_NEAR(ic.vel_ned(1), 0.0, 1e-9);
    EXPECT_NEAR(ic.vel_ned(2), 5.0, 1e-9);
}

TEST(LaunchIc_Air, QuaternionIsUnitForArbitraryCarrierAttitudes) {
    AirLaunchParams p;
    p.carrier_altitude_m         = 8000.0;
    p.carrier_speed_mps          = 280.0;
    p.carrier_heading_deg        = 137.0;
    p.carrier_pitch_deg          = -12.0;
    p.carrier_bank_deg           = 30.0;
    p.release_pitch_offset_deg   = 5.0;
    p.release_heading_offset_deg = -2.0;
    const auto ic = compute_air_launch_initial_state(p);

    ExpectUnitQuat(ic.quat);
}

TEST(LaunchIc_Air, ZeroParamsAreIdenticalToHoverDrop) {
    AirLaunchParams p{};  // all zeros except struct defaults
    p.carrier_altitude_m = 0.0;
    p.carrier_speed_mps  = 0.0;
    const auto ic = compute_air_launch_initial_state(p);

    EXPECT_NEAR(ic.pos_ned.norm(), 0.0, kTol);
    EXPECT_NEAR(ic.vel_ned.norm(), 0.0, kTol);
    EXPECT_NEAR(ic.quat(0), 1.0, kTol);  // identity quaternion
    EXPECT_NEAR(ic.quat.tail<3>().norm(), 0.0, kTol);
}

// ---------------------------------------------------------------------------
// Ship launch — R3.8.5
// ---------------------------------------------------------------------------

TEST(LaunchIc_Ship, DeckAltitudeMapsToNedDownNegative) {
    ShipLaunchParams p;
    p.deck_altitude_m              = 20.0;
    p.vessel_speed_mps             = 0.0;
    p.canister_eject_velocity_mps  = 0.0;
    const auto ic = compute_ship_launch_initial_state(p);

    EXPECT_NEAR(ic.pos_ned(2), -20.0, kTol);
}

TEST(LaunchIc_Ship, CanisterEjectIsStraightUpForLevelVesselVerticalCanister) {
    ShipLaunchParams p;
    p.deck_altitude_m             = 20.0;
    p.vessel_speed_mps            = 0.0;     // ship at anchor
    p.vessel_pitch_deg            = 0.0;
    p.vessel_roll_deg             = 0.0;
    p.launcher_elevation_deg      = 90.0;    // vertical
    p.launcher_azimuth_deg        = 0.0;
    p.canister_eject_velocity_mps = 30.0;
    const auto ic = compute_ship_launch_initial_state(p);

    // Vertical canister at rest → eject is entirely along -D (NED up).
    EXPECT_NEAR(ic.vel_ned(0),  0.0,  1e-9);
    EXPECT_NEAR(ic.vel_ned(1),  0.0,  1e-9);
    EXPECT_NEAR(ic.vel_ned(2), -30.0, 1e-9);  // NED down is positive; up = -30
}

TEST(LaunchIc_Ship, VesselHeadingRotatesForwardVelocity) {
    ShipLaunchParams p;
    p.vessel_heading_deg           = 45.0;
    p.vessel_speed_mps             = 10.0;
    p.canister_eject_velocity_mps  = 0.0;   // isolate the forward term
    p.launcher_elevation_deg       = 90.0;
    const auto ic = compute_ship_launch_initial_state(p);

    const Scalar s = 10.0 / std::sqrt(2.0);
    EXPECT_NEAR(ic.vel_ned(0), s,   1e-9);
    EXPECT_NEAR(ic.vel_ned(1), s,   1e-9);
    EXPECT_NEAR(ic.vel_ned(2), 0.0, 1e-9);
}

TEST(LaunchIc_Ship, VesselPitchTiltsCanisterEject) {
    ShipLaunchParams p;
    p.deck_altitude_m             = 20.0;
    p.vessel_speed_mps            = 0.0;
    p.vessel_pitch_deg            = 10.0;   // bow up 10°
    p.launcher_elevation_deg      = 90.0;   // canister still vertical
    p.canister_eject_velocity_mps = 30.0;

    const auto ic = compute_ship_launch_initial_state(p);

    // Eject vector now along euler(0, 100°, 0) · (30, 0, 0).
    // euler_to_quaternion semantics: pitch>0 rotates body +X toward NED -Z
    // (i.e. "up"). 100° > 90° → body +X points slightly aft (negative N)
    // and very strongly up. So vel_NED.N < 0, vel_NED.D < 0.
    EXPECT_LT(ic.vel_ned(0), 0.0);     // tilted aft
    EXPECT_LT(ic.vel_ned(2), -29.0);   // still mostly up

    // Magnitude is preserved.
    EXPECT_NEAR(ic.vel_ned.norm(), 30.0, 1e-9);
}

TEST(LaunchIc_Ship, ZeroParamsProducesIdentityIcExceptDeck) {
    ShipLaunchParams p{};
    p.deck_altitude_m              = 0.0;
    p.canister_eject_velocity_mps  = 0.0;
    p.launcher_elevation_deg       = 0.0;   // horizontal (degenerate, but allowed)
    const auto ic = compute_ship_launch_initial_state(p);

    EXPECT_NEAR(ic.pos_ned.norm(),    0.0, kTol);
    EXPECT_NEAR(ic.vel_ned.norm(),    0.0, kTol);
    EXPECT_NEAR(ic.omega_body.norm(), 0.0, kTol);
    ExpectUnitQuat(ic.quat);
}

// ---------------------------------------------------------------------------
// Cross-mode sanity — the three launch-mode functions never return a
// non-unit quaternion or a NaN component.
// ---------------------------------------------------------------------------

TEST(LaunchIc_AllModes, NeverReturnsNonUnitQuat) {
    {
        GroundLaunchParams p;
        for (double pitch : {0.0, 45.0, 75.0, 90.0, 120.0}) {
            for (double yaw : {-180.0, -90.0, 0.0, 90.0, 180.0}) {
                p.launch_pitch_deg = pitch;
                p.launch_heading_deg = yaw;
                ExpectUnitQuat(compute_ground_launch_initial_state(p).quat,
                               1e-10);
            }
        }
    }
    {
        AirLaunchParams p;
        for (double pitch : {-30.0, -10.0, 0.0, 10.0, 30.0}) {
            for (double bank : {-45.0, -20.0, 0.0, 20.0, 45.0}) {
                p.carrier_pitch_deg = pitch;
                p.carrier_bank_deg  = bank;
                ExpectUnitQuat(compute_air_launch_initial_state(p).quat,
                               1e-10);
            }
        }
    }
    {
        ShipLaunchParams p;
        for (double pitch : {-15.0, -5.0, 0.0, 5.0, 15.0}) {
            for (double roll : {-30.0, -10.0, 0.0, 10.0, 30.0}) {
                for (double elev : {30.0, 60.0, 90.0}) {
                    p.vessel_pitch_deg       = pitch;
                    p.vessel_roll_deg        = roll;
                    p.launcher_elevation_deg = elev;
                    ExpectUnitQuat(compute_ship_launch_initial_state(p).quat,
                                   1e-10);
                }
            }
        }
    }
}

TEST(LaunchIc_LaunchMode, EnumValuesMatchSchema) {
    // Lock the enum integer values — server depends on them via the pybind
    // exposure, and the schema's string enum order must agree.
    EXPECT_EQ(static_cast<int>(LaunchMode::Ground), 0);
    EXPECT_EQ(static_cast<int>(LaunchMode::Air),    1);
    EXPECT_EQ(static_cast<int>(LaunchMode::Ship),   2);
}
