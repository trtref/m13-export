// SPDX-License-Identifier: Apache-2.0
// jihad/sim/payload_trajectory.cpp — Phase F.9 Session 1 implementation.
//
// CATEGORY: design_only
// (MIRV payload ballistic propagation — sim/analysis path, never linked
//  into the flight binary; Rule #6)
//
// @req SR-DSN-MULTISTAGE-MIRV-001

#include "jihad/sim/payload_trajectory.hpp"

#include "jihad/dynamics/rk4_integrator.hpp"

#include <cmath>
#include <vector>

namespace jihad::sim {

PayloadTrajectory PayloadTrajectory::spawn(std::string name,
                                            const Vector3& parent_pos,
                                            const Vector3& parent_vel,
                                            const Vector3& dv_offset,
                                            Scalar mass) {
    PayloadTrajectory p;
    p.name = std::move(name);
    p.pos_ned = parent_pos;
    p.vel_ned = parent_vel + dv_offset;
    p.mass = mass;
    p.active = true;
    p.impacted = false;
    return p;
}

void PayloadTrajectory::step(Scalar dt, Scalar rho, Scalar cd_a) {
    if (!active || impacted) return;
    if (dt <= 0.0) return;

    constexpr Scalar g0 = 9.80665;  // m/s² downward (NED +z)
    const Vector3 g_vec(0.0, 0.0, g0);

    // Classical RK4 over the [position; velocity] state (Zarchan Ch.1:
    // second-order Runge-Kutta is the minimum acceptable integrator; we use
    // 4th-order). Gravity is constant and drag is a pure function of velocity
    // (rho, cd_a held constant across the step), so the derivative closure is
    // side-effect free and RK4 stays bit-reproducible (Rule #20).
    using State6 = Eigen::Matrix<Scalar, 6, 1>;
    const Scalar inv_mass = (mass > 0.0) ? (1.0 / mass) : 0.0;
    auto deriv = [&](const State6& s, Scalar /*t*/) -> State6 {
        const Vector3 v = s.segment<3>(3);
        Vector3 accel = g_vec;
        const Scalar v_mag = v.norm();
        if (v_mag > 1e-6 && rho > 0.0 && cd_a > 0.0 && inv_mass > 0.0) {
            const Scalar drag_force = 0.5 * rho * v_mag * v_mag * cd_a;
            accel += -(drag_force * inv_mass) * (v / v_mag);
        }
        State6 d;
        d.segment<3>(0) = v;
        d.segment<3>(3) = accel;
        return d;
    };

    State6 s0;
    s0.segment<3>(0) = pos_ned;
    s0.segment<3>(3) = vel_ned;
    const State6 s1 =
        ::jihad::dynamics::rk4_step(s0, Scalar(0.0), dt, deriv);
    pos_ned = s1.segment<3>(0);
    vel_ned = s1.segment<3>(3);

    // Impact detection: NED z-axis points DOWN (positive z = below
    // launch altitude). A payload "impacts" when it crosses back
    // below z=0 (== launch altitude). We also require downward
    // velocity to avoid latching on the ascent phase (operator may
    // spawn a payload at low altitude with upward velocity).
    if (pos_ned.z() >= 0.0 && vel_ned.z() > 0.0) {
        impacted = true;
        active = false;
        impact_pos_ned = pos_ned;
        // impact_time is filled by the Simulator caller (which knows
        // the global tick time t_).
    }
}

std::vector<Vector3> compute_mirv_fan_dv(std::size_t count,
                                          const Vector3& bus_vel_ned,
                                          Scalar dv_magnitude_mps,
                                          Scalar half_angle_rad) {
    std::vector<Vector3> out;
    if (count == 0) return out;
    out.reserve(count);

    // Build a basis: x_hat = bus velocity direction; y_hat = the
    // in-horizontal-plane perpendicular obtained via x_hat × down.
    // (Rule #15 root-cause: putting the fan in the local horizontal
    // matches operator intent for MIRV deployment — bus-relative
    // lateral spread, not vertical.)
    const Scalar v_mag = bus_vel_ned.norm();
    Vector3 x_hat;
    if (v_mag > 1e-6) {
        x_hat = bus_vel_ned / v_mag;
    } else {
        x_hat = Vector3(1.0, 0.0, 0.0);  // NED-north fallback
    }

    const Vector3 down(0.0, 0.0, 1.0);
    Vector3 y_hat = x_hat.cross(down);
    const Scalar y_mag = y_hat.norm();
    if (y_mag > 1e-6) {
        y_hat /= y_mag;
    } else {
        // Bus velocity straight down → fall back to NED-east.
        y_hat = Vector3(0.0, 1.0, 0.0);
    }

    // Distribute count angles symmetrically across [-half, +half].
    // For count=1, single payload at theta=0 (no spread).
    // For count>=2, endpoints inclusive at ±half_angle.
    for (std::size_t i = 0; i < count; ++i) {
        Scalar theta = 0.0;
        if (count > 1) {
            const Scalar t =
                static_cast<Scalar>(i) / static_cast<Scalar>(count - 1);
            theta = (-half_angle_rad) + t * (2.0 * half_angle_rad);
        }
        Vector3 dv = std::cos(theta) * x_hat + std::sin(theta) * y_hat;
        dv *= dv_magnitude_mps;
        out.push_back(dv);
    }
    return out;
}

}  // namespace jihad::sim
