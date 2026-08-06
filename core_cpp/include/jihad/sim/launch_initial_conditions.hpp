/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launch_initial_conditions.hpp — Pure functions that derive the
// (pos_ned, vel_ned, quat, omega_body) tuple that ``Simulator::initialize``
// expects, given a launch mode + its parameters.
//
// R3.8.4 — AirLaunchInitialCondition  (drop from carrier aircraft).
// R3.8.5 — ShipLaunchInitialCondition (vessel motion + canister eject).
// Plus the ground-launch baseline so all three modes go through one API.
//
// Why pure inline functions and not classes:
//   - The transform is stateless: (params) → 4-tuple, single call site
//     per run, no caching to amortise.
//   - Header-only keeps the link surface tiny + makes the same math
//     reachable from the WASM binding without an extra .cpp in the
//     embind target.
//   - Matches the policy already adopted by ``default_sim_factory.hpp``
//     (single source of truth for native + WASM parity).
//
// Frame conventions (identical to ``Simulator::initialize`` callers):
//   - NED at the launch site (north, east, down).
//   - Body axes: +X = nose, +Z = down (aligned with NED -down at vertical
//     launch with body +X pointing up means body +Z points horizontal).
//   - Quaternion ``q`` = [w, x, y, z], scalar-first, body→NED.
//   - All angles are degrees on the public surface (matches the wizard +
//     pydantic schemas) and converted internally with kDegToRad.
//
// References:
//   - DESIGN_VISION §4 (Stage 2 wizard).
//   - shared/schemas/universal_spec_v2.json#/properties/launch
//     (discriminator already defines `mode ∈ {ground, air, ship, ...}`).
//   - SR-AER-AIR-LAUNCH-001 (DAL C).
//   - SR-AER-SHIP-LAUNCH-001 (DAL C).

#pragma once

#include <Eigen/Geometry>
#include <cmath>

#include "jihad/common/types.hpp"

namespace jihad::sim {

// ---------------------------------------------------------------------------
// Public enumerations + structs
// ---------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding sim::LaunchMode requires:
//   - launch_initial_conditions.cpp dispatch branch per mode
//   - shared/schemas/enums/vehicle.yaml::launch_mode (TS + Pydantic)
//   - Stage 2.3 launch-setup UI + presets.py mode handling
//   - app.py::compute_air_launch_initial_state mapping
//   - DAL B reviewer pass (drives initial-state composition — Rule #41)
// Rationale: 3 modes (Ground / Air / Ship) are the wired-through subset
// of universal_spec_v2.json. Submarine + Shoulder are schema-declared
// but server-rejected (HTTP 400) until use case materialises — adding
// either to this enum = wiring the dynamics + Stage 2 UI.
// Subset of the launch modes defined by ``universal_spec_v2.json``. Submarine
// + shoulder are documented at the schema level but not yet wired through to
// the dynamics — they will land as ``LaunchMode::Submarine`` /
// ``LaunchMode::Shoulder`` once a real use case shows up. Until then the
// schema accepts them and the server rejects with HTTP 400.
enum class LaunchMode : int {
    Ground = 0,
    Air    = 1,
    Ship   = 2,
};

// Inputs for ground-launch. Mirrors the legacy
// ``launch_pitch_deg`` / ``launch_heading_deg`` / ``initial_speed_m_s`` flat
// fields on ``RunRequest`` so the new pipeline is bit-exact to the old one
// when ``LaunchMode::Ground`` is selected.
struct GroundLaunchParams {
    Scalar launch_pitch_deg   = 90.0;  // elevation; 90° = straight up
    Scalar launch_heading_deg = 0.0;   // compass heading; 0° = north
    Scalar initial_speed_m_s  = 0.0;   // along body +X (rare; usually 0)
};

// R3.8.4 — Drop from a carrier aircraft. The rocket starts rigidly attached
// to the carrier so its body velocity == carrier velocity and its body
// attitude == carrier flight-path attitude at release. ``drop_delay_s`` is
// purely informational at the IC layer — the actual "free fall before
// ignition" behaviour is honoured by the propulsion model via flight-phase
// gating; the IC only encodes the *initial* kinematic state.
struct AirLaunchParams {
    // Carrier kinematics at release. The carrier flies along its body +X.
    Scalar carrier_altitude_m  = 6000.0;  // AGL release altitude (m)
    Scalar carrier_speed_mps   = 250.0;   // true airspeed (m/s)
    Scalar carrier_heading_deg = 0.0;     // 0° = due north
    Scalar carrier_pitch_deg   = 0.0;     // 0° = level flight; +ve = climb
    Scalar carrier_bank_deg    = 0.0;     // 0° = wings level

    // Rocket body offset at release. 0/0/0 means the rocket points *along*
    // the carrier velocity vector (standard wing-pylon drop). A pop-up
    // launch (e.g. AIM-9 rail) can tilt the nose +X above the velocity vec
    // by setting ``release_pitch_offset_deg``; AGM-88 drops with the same.
    Scalar release_pitch_offset_deg   = 0.0;
    Scalar release_heading_offset_deg = 0.0;

    // Mass-induced separation impulse (m/s, downward in body axes — usually
    // gravity-released, occasionally ejector-cartridge boosted).
    Scalar release_separation_mps = 0.0;

    // Reserved for documentation / propulsion gating (not used here).
    Scalar drop_delay_s = 0.0;
};

// R3.8.5 — Ship / canister launch. Three contributions to the IC:
//   1. The deck is at altitude ``deck_altitude_m`` above MSL (or local
//      ground reference); pos_ned.D = -deck_altitude_m.
//   2. The vessel is moving (``vessel_speed_mps`` along its heading) and
//      rocking (pitch + roll amplitudes). The vessel velocity adds to the
//      rocket's initial velocity. The pitch + roll values are *applied* —
//      they represent the rocket's tilt at the moment of canister fire, not
//      a future amplitude.
//   3. The cold-launch canister ejects the rocket upward at
//      ``canister_eject_velocity_mps`` (typical: 10–40 m/s for VLS, 25–35
//      for Tomahawk-class). The motor ignites *after* the eject; the IC
//      only captures the velocity at the moment the rocket leaves the
//      canister.
struct ShipLaunchParams {
    Scalar deck_altitude_m            = 20.0;  // freeboard + canister height
    Scalar vessel_heading_deg         = 0.0;   // 0° = due north
    Scalar vessel_speed_mps           = 0.0;   // surface velocity
    Scalar vessel_pitch_deg           = 0.0;   // +ve = bow up (rocked by wave)
    Scalar vessel_roll_deg            = 0.0;   // +ve = starboard down
    Scalar canister_eject_velocity_mps = 30.0; // upward (NED -D direction)

    // Initial launcher azimuth/elevation, applied *relative to* the deck.
    // 0/90 means "vertical-launch canister" (the common case).
    Scalar launcher_elevation_deg = 90.0;
    Scalar launcher_azimuth_deg   = 0.0;
};

// Result tuple consumed by ``Simulator::initialize(pos, vel, quat, omega)``.
struct LaunchInitialState {
    Vector3 pos_ned    = Vector3::Zero();
    Vector3 vel_ned    = Vector3::Zero();
    Vector4 quat       = Vector4(1.0, 0.0, 0.0, 0.0);
    Vector3 omega_body = Vector3::Zero();
};

// ---------------------------------------------------------------------------
// Implementation helpers
// ---------------------------------------------------------------------------

namespace detail {

constexpr Scalar kDegToRad = static_cast<Scalar>(M_PI / 180.0);

// Body→NED quaternion from a ZYX (yaw → pitch → roll) Euler triplet, all in
// degrees. Matches ``jihad::math::euler_to_quaternion`` semantics so the
// pybind-exposed ``m13_py.math.euler_to_quaternion`` and the WASM path
// produce bit-equal quats.
inline Vector4 euler_zyx_to_quat_deg(Scalar roll_deg, Scalar pitch_deg,
                                     Scalar yaw_deg) noexcept {
    const Scalar half_roll  = 0.5 * roll_deg  * kDegToRad;
    const Scalar half_pitch = 0.5 * pitch_deg * kDegToRad;
    const Scalar half_yaw   = 0.5 * yaw_deg   * kDegToRad;
    const Scalar cr = std::cos(half_roll),  sr = std::sin(half_roll);
    const Scalar cp = std::cos(half_pitch), sp = std::sin(half_pitch);
    const Scalar cy = std::cos(half_yaw),   sy = std::sin(half_yaw);
    Vector4 q;
    q(0) = cr * cp * cy + sr * sp * sy;  // w
    q(1) = sr * cp * cy - cr * sp * sy;  // x (roll)
    q(2) = cr * sp * cy + sr * cp * sy;  // y (pitch)
    q(3) = cr * cp * sy - sr * sp * cy;  // z (yaw)
    return q;
}

// Body→NED rotation matrix from the same Euler triplet (degrees).
inline Eigen::Matrix<Scalar, 3, 3> euler_zyx_to_R_deg(Scalar roll_deg,
                                                     Scalar pitch_deg,
                                                     Scalar yaw_deg) noexcept {
    const Vector4 q = euler_zyx_to_quat_deg(roll_deg, pitch_deg, yaw_deg);
    Eigen::Quaternion<Scalar> eq(q(0), q(1), q(2), q(3));
    return eq.toRotationMatrix();
}

}  // namespace detail

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

// Legacy ground launch — pos at origin, velocity along body +X (rare), quat
// from pitch + heading. Equivalent to the Python ``_quat_from_launch_angles``
// + ``_initial_velocity`` helpers in ``server/app.py``.
inline LaunchInitialState compute_ground_launch_initial_state(
    const GroundLaunchParams& p) noexcept {
    LaunchInitialState ic;
    ic.quat = detail::euler_zyx_to_quat_deg(0.0, p.launch_pitch_deg,
                                            p.launch_heading_deg);
    if (p.initial_speed_m_s != 0.0) {
        const auto R = detail::euler_zyx_to_R_deg(0.0, p.launch_pitch_deg,
                                                  p.launch_heading_deg);
        ic.vel_ned = R * Vector3(p.initial_speed_m_s, 0.0, 0.0);
    }
    // pos_ned + omega_body stay at zero.
    return ic;
}

// R3.8.4 — Air launch. The rocket inherits the carrier flight-path velocity
// and attitude; the release offsets tilt it relative to that flight path.
inline LaunchInitialState compute_air_launch_initial_state(
    const AirLaunchParams& p) noexcept {
    LaunchInitialState ic;

    // pos.D = -altitude (NED down positive); pos.N + pos.E stay 0 so the
    // launch-site frame is centred on the release point.
    ic.pos_ned = Vector3(0.0, 0.0, -p.carrier_altitude_m);

    // Carrier velocity in NED: body +X rotated by (heading, pitch, bank).
    // The carrier flies along body +X regardless of bank, so a bank angle
    // does not change ``vel_ned`` magnitude — it only flips the lift vector
    // (which we do not model here).
    const auto R_carrier = detail::euler_zyx_to_R_deg(
        p.carrier_bank_deg, p.carrier_pitch_deg, p.carrier_heading_deg);
    ic.vel_ned = R_carrier * Vector3(p.carrier_speed_mps, 0.0, 0.0);

    // Separation impulse acts along carrier body +Z (toward the ground in
    // level flight). Mass-released drops are gravity-only → 0 m/s here; we
    // expose it for ejector-cartridge bombs (Mk 80 series-style) so the
    // analyst can model a 5–10 m/s downward kick at t=0.
    if (p.release_separation_mps != 0.0) {
        ic.vel_ned += R_carrier * Vector3(0.0, 0.0, p.release_separation_mps);
    }

    // Rocket attitude = carrier attitude + release offset, applied in body
    // pitch + yaw of the carrier frame.
    ic.quat = detail::euler_zyx_to_quat_deg(
        p.carrier_bank_deg,
        p.carrier_pitch_deg + p.release_pitch_offset_deg,
        p.carrier_heading_deg + p.release_heading_offset_deg);

    return ic;
}

// R3.8.5 — Ship launch. The deck is at ``deck_altitude_m``; the rocket
// inherits the vessel forward velocity, gets the canister eject impulse
// upward, and starts tilted by the vessel pitch + roll at the moment of
// fire (the launcher elevation + azimuth ride on top of that).
inline LaunchInitialState compute_ship_launch_initial_state(
    const ShipLaunchParams& p) noexcept {
    LaunchInitialState ic;

    ic.pos_ned = Vector3(0.0, 0.0, -p.deck_altitude_m);

    // Vessel velocity in NED — vessel body +X is along its heading; vessel
    // pitch/roll do not contribute to translation (they roll the deck under
    // the rocket, not the rocket through space).
    const auto R_vessel_yaw = detail::euler_zyx_to_R_deg(
        0.0, 0.0, p.vessel_heading_deg);
    ic.vel_ned = R_vessel_yaw * Vector3(p.vessel_speed_mps, 0.0, 0.0);

    // Launcher attitude = vessel attitude composed with launcher
    // azimuth/elevation. The launcher's body +X points along its own line
    // of sight (elevation = pitch up from horizontal, azimuth = yaw from
    // vessel heading). For a vertical-launch canister (90° elev, 0° az on
    // a level ship) the result is straight up regardless of heading — the
    // ship's heading only matters once the vessel is moving or rocking.
    const Scalar effective_pitch_deg = p.vessel_pitch_deg
                                       + p.launcher_elevation_deg;
    const Scalar effective_yaw_deg   = p.vessel_heading_deg
                                       + p.launcher_azimuth_deg;
    ic.quat = detail::euler_zyx_to_quat_deg(
        p.vessel_roll_deg, effective_pitch_deg, effective_yaw_deg);

    // Canister eject impulse along the launcher body +X (i.e. along ic.quat
    // body +X). For a vertical canister at rest this is straight up.
    if (p.canister_eject_velocity_mps != 0.0) {
        const auto R_launcher = detail::euler_zyx_to_R_deg(
            p.vessel_roll_deg, effective_pitch_deg, effective_yaw_deg);
        ic.vel_ned += R_launcher
                      * Vector3(p.canister_eject_velocity_mps, 0.0, 0.0);
    }

    return ic;
}

}  // namespace jihad::sim
