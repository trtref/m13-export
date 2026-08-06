// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/sim/payload_trajectory.hpp — Phase F.9 Session 1 payload integrator.
//
// @req SR-DSN-MULTISTAGE-MIRV-001
//
//
// Models a single ballistic-payload trajectory after MIRV/PBV release. The
// Simulator owns a vector<PayloadTrajectory> when the active vehicle's
// `release` phase produces sub-bodies. Each payload propagates under
// gravity + simple drag until it impacts the local NED ground plane.

#pragma once

#include "jihad/common/types.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace jihad::sim {

// Documented operational clamp on MIRV payload count. Used by
// Simulator::set_mirv_payload_count() to refuse pathological inputs
// (count=0 deploys nothing; count>16 exceeds the bus dispense rate
// of any realistic PBV).
inline constexpr std::size_t kMirvPayloadMin = 1;
inline constexpr std::size_t kMirvPayloadMax = 16;

struct PayloadTrajectory {
    std::string name;
    Vector3 pos_ned       = Vector3::Zero();
    Vector3 vel_ned       = Vector3::Zero();
    Scalar  mass          = 0.0;
    bool    active        = false;
    bool    impacted      = false;
    Vector3 impact_pos_ned = Vector3::Zero();
    Scalar  impact_time   = 0.0;

    // Spawn a new payload from a parent (bus) state + delta-v offset.
    // The parent_vel + dv_offset becomes the payload's initial velocity.
    static PayloadTrajectory spawn(std::string name,
                                    const Vector3& parent_pos,
                                    const Vector3& parent_vel,
                                    const Vector3& dv_offset,
                                    Scalar mass);

    // Advance the payload by dt using classical RK4 integration with
    // constant gravity + simple drag (Zarchan Ch.1: second-order Runge-Kutta
    // minimum). rho is local density (kg/m^3), cd_a is
    // the drag coefficient × reference area (m^2). Impact is detected
    // when NED z crosses back >= 0 with downward velocity; on impact
    // `active=false`, `impacted=true`, `impact_pos_ned` captured. The
    // caller fills `impact_time` from the global tick clock.
    void step(Scalar dt, Scalar rho, Scalar cd_a);
};

// Compute a fan of delta-v vectors for MIRV deployment. The fan is
// distributed symmetrically across [-half_angle, +half_angle] in the
// horizontal plane built from the bus velocity. count=1 → single
// payload at theta=0; count>=2 → endpoints inclusive at ±half_angle.
std::vector<Vector3> compute_mirv_fan_dv(std::size_t count,
                                          const Vector3& bus_vel_ned,
                                          Scalar dv_magnitude_mps,
                                          Scalar half_angle_rad);

}  // namespace jihad::sim
