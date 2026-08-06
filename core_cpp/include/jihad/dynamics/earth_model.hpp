/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/earth_model.hpp — Stateful Earth-frame helper.
//
// Thin wrapper that caches a launch-site origin (lat/lon/alt) and exposes
// the gravity-model dispatch + NED↔ECEF conversions used by RocketDynamics.
//
// Pure math functions live in `jihad/math/geodesy.hpp` and
// `jihad/math/gravity.hpp`; this class just adds the launch-site state and
// the `compute_gravity(pos_ned, mass, model)` dispatch from the legacy
// EarthModel.compute_gravity helper.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::dynamics {

// CLOSED-ENUM (Rule #24): adding GravityModel requires:
//   - earth_model.cpp::compute_gravity dispatch branch + math/gravity.hpp
//   - test_earth_model.cpp + 4-axis parity (R2) for new model
//   - DAL B reviewer pass (gravity model drives every state propagation)
// Rationale: these models cover the canonical aerospace-gravity hierarchy
// (Constant flat earth / Somigliana ellipsoidal / WGS-84 J2 oblateness /
// recovered firing-frame J2 / J2J3J4 higher-order). A new value = new gravity
// expansion or an independently authored Earth-field convention with its own
// coefficients and coordinates (J5+, EGM2008, source-deck firing frame, etc.).
enum class GravityModel {
    Constant,
    Somigliana,
    J2,
    // Axisymmetric J2 law used by recovered firing-frame source decks. This
    // is a general Earth-field profile, not a vehicle-specific correction:
    // the launch latitude/altitude and live NED position remain inputs.
    FiringFrameJ2,
    J2J3J4,
};

class EarthModel {
   public:
    // Default origin = (0, 0, 0) — equator, prime meridian, sea level.
    EarthModel();
    explicit EarthModel(const Vector3& origin_lla);
    EarthModel(const Vector3& origin_lla, GravityModel frame_profile);

    // ----- Cached launch site -----------------------------------------------
    const Vector3& origin_lla() const noexcept { return origin_lla_; }
    const Vector3& origin_ecef() const noexcept { return origin_ecef_; }
    const Matrix3& C_ecef_to_ned() const noexcept { return C_ecef_to_ned_; }
    Scalar rotation_rate_rad_s() const noexcept { return rotation_rate_rad_s_; }

    // ----- Frame transforms ------------------------------------------------
    // Convert NED position (relative to origin) → ECEF (m).
    Vector3 ned_to_ecef(const Vector3& pos_ned) const;

    // Canonical inputs to the apparent-acceleration terms. Normal operation
    // is WGS-84. The recovered firing-frame profile carries its source Earth
    // figure and rotation rate without changing geodetic telemetry.
    Vector3 rotating_frame_position_ecef(const Vector3& pos_ned) const;
    Vector3 coriolis_acceleration_ecef(const Vector3& vel_ecef) const;
    Vector3 centrifugal_acceleration_ecef(const Vector3& pos_ecef) const;
    // Coordinates at a later time of a vector held fixed in the inertial
    // frame, given its launch-NED coordinates at the boundary time.
    Vector3 inertial_held_vector_ned_at_offset(
        const Vector3& boundary_vector_ned, Scalar time_offset_s) const;

    // Reproduce the source-deck geodetic altitude from a live launch-NED
    // position. This is intentionally available only on a FiringFrameJ2
    // EarthModel. Simulator selects it automatically with that Earth profile;
    // WGS-84 J2 keeps the canonical NED→ECEF→LLA atmosphere bridge.
    Scalar recovered_firing_frame_geodetic_altitude_m(
        const Vector3& pos_ned, Scalar firing_heading_rad) const;

    // ----- Gravity dispatch ------------------------------------------------
    // Returns gravity force in NED (Newtons) for the chosen model.
    Vector3 compute_gravity(const Vector3& pos_ned, Scalar mass,
                            GravityModel model = GravityModel::Constant) const;

    // String → enum helper (for config parsing).
    static GravityModel parse_model(const char* name);

   private:
    Vector3 origin_lla_;
    Vector3 origin_ecef_;
    Matrix3 C_ecef_to_ned_;
    Vector3 rotating_frame_origin_ecef_;
    Scalar rotation_rate_rad_s_;
    GravityModel frame_profile_;
};

}  // namespace jihad::dynamics
