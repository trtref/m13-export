// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/aircraft_rail_launcher.cpp — Aircraft rail
// (powered) launcher (R7.21.12, archetype #10 of 10 — LAST).
//
// Synthesis of AircraftPylonLauncher's carrier-velocity inheritance +
// RailLauncher's 1-DOF rail traversal with chamber-pressure thrust.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-AIRCRAFT-RAIL-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/aircraft_rail_launcher.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;
constexpr Scalar kDeg2Rad = kPi / 180.0;

void validate_config(const AircraftRailLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.carrier_velocity_m_s));
    JIHAD_ASSERT(cfg.carrier_velocity_m_s >= 0.0);
    JIHAD_ASSERT(cfg.carrier_velocity_m_s <= 1000.0);
    JIHAD_ASSERT(std::isfinite(cfg.carrier_heading_deg));
    JIHAD_ASSERT(cfg.carrier_heading_deg >= -180.0);
    JIHAD_ASSERT(cfg.carrier_heading_deg <= 360.0);
    JIHAD_ASSERT(std::isfinite(cfg.carrier_pitch_deg));
    JIHAD_ASSERT(cfg.carrier_pitch_deg >= -90.0);
    JIHAD_ASSERT(cfg.carrier_pitch_deg <= 90.0);
    JIHAD_ASSERT(std::isfinite(cfg.carrier_bank_deg));
    JIHAD_ASSERT(cfg.carrier_bank_deg >= -180.0);
    JIHAD_ASSERT(cfg.carrier_bank_deg <= 180.0);

    JIHAD_ASSERT(std::isfinite(cfg.release_pitch_offset_deg));
    JIHAD_ASSERT(cfg.release_pitch_offset_deg >= -30.0);
    JIHAD_ASSERT(cfg.release_pitch_offset_deg <= 30.0);
    JIHAD_ASSERT(std::isfinite(cfg.release_heading_offset_deg));
    JIHAD_ASSERT(cfg.release_heading_offset_deg >= -30.0);
    JIHAD_ASSERT(cfg.release_heading_offset_deg <= 30.0);

    JIHAD_ASSERT(std::isfinite(cfg.rail_length_m));
    JIHAD_ASSERT(cfg.rail_length_m >= 0.3);
    JIHAD_ASSERT(cfg.rail_length_m <= 5.0);
    JIHAD_ASSERT(std::isfinite(cfg.bore_diameter_m));
    JIHAD_ASSERT(cfg.bore_diameter_m >= 0.05);
    JIHAD_ASSERT(cfg.bore_diameter_m <= 0.5);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.chamber_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa >= 1.0e6);
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa <= 5.0e7);
    JIHAD_ASSERT(std::isfinite(cfg.chamber_burn_time_s));
    JIHAD_ASSERT(cfg.chamber_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.chamber_burn_time_s <= 30.0);

    JIHAD_ASSERT(std::isfinite(cfg.gravity_m_s2));
    JIHAD_ASSERT(cfg.gravity_m_s2 > 0.0);
    JIHAD_ASSERT(cfg.gravity_m_s2 <= 20.0);

    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

// Yaw-pitch-bank → quaternion (Z-Y-X intrinsic, Hamilton scalar-first).
// Shared with AircraftPylonLauncher.
Vector4 quat_from_ypb(Scalar yaw_deg, Scalar pitch_deg, Scalar bank_deg) {
    const Scalar y = yaw_deg * kDeg2Rad * 0.5;
    const Scalar p = pitch_deg * kDeg2Rad * 0.5;
    const Scalar r = bank_deg * kDeg2Rad * 0.5;
    const Scalar cy = std::cos(y), sy = std::sin(y);
    const Scalar cp = std::cos(p), sp = std::sin(p);
    const Scalar cr = std::cos(r), sr = std::sin(r);
    return Vector4(
        cy * cp * cr + sy * sp * sr,
        cy * cp * sr - sy * sp * cr,
        cy * sp * cr + sy * cp * sr,
        sy * cp * cr - cy * sp * sr);
}

}  // namespace

AircraftRailLauncher::AircraftRailLauncher()
    : AircraftRailLauncher(Config{}) {}

AircraftRailLauncher::AircraftRailLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
AircraftRailLauncher::AircraftRailLauncher(const nlohmann::json& cfg)
    : AircraftRailLauncher(parse_config(cfg)) {}

AircraftRailLauncher::Config AircraftRailLauncher::parse_config(
    const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    c.carrier_velocity_m_s = get_or("carrier_velocity_m_s", c.carrier_velocity_m_s);
    c.carrier_heading_deg = get_or("carrier_heading_deg", c.carrier_heading_deg);
    c.carrier_pitch_deg = get_or("carrier_pitch_deg", c.carrier_pitch_deg);
    c.carrier_bank_deg = get_or("carrier_bank_deg", c.carrier_bank_deg);
    c.release_pitch_offset_deg =
        get_or("release_pitch_offset_deg", c.release_pitch_offset_deg);
    c.release_heading_offset_deg =
        get_or("release_heading_offset_deg", c.release_heading_offset_deg);
    c.rail_length_m = get_or("rail_length_m", c.rail_length_m);
    c.bore_diameter_m = get_or("bore_diameter_m", c.bore_diameter_m);
    c.tube_friction_coefficient =
        get_or("tube_friction_coefficient", c.tube_friction_coefficient);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);
    c.chamber_pressure_peak_Pa =
        get_or("chamber_pressure_peak_Pa", c.chamber_pressure_peak_Pa);
    c.chamber_burn_time_s = get_or("chamber_burn_time_s", c.chamber_burn_time_s);
    c.gravity_m_s2 = get_or("gravity_m_s2", c.gravity_m_s2);

    auto trig_it = cfg.find("trigger");
    if (trig_it != cfg.end() && trig_it->is_object()) {
        auto kind_it = trig_it->find("kind");
        if (kind_it != trig_it->end() && kind_it->is_string()) {
            const std::string kind = kind_it->get<std::string>();
            if (kind == "time") c.trigger.kind = TriggerKind::Time;
            else if (kind == "exit_velocity") c.trigger.kind = TriggerKind::ExitVelocity;
            else if (kind == "thrust_to_weight") c.trigger.kind = TriggerKind::ThrustToWeight;
            else if (kind == "chamber_pressure") c.trigger.kind = TriggerKind::ChamberPressure;
            else if (kind == "external_command") c.trigger.kind = TriggerKind::ExternalCommand;
        }
        auto thr_it = trig_it->find("threshold");
        if (thr_it != trig_it->end() && thr_it->is_number()) {
            c.trigger.threshold = thr_it->get<Scalar>();
        }
        auto fb_it = trig_it->find("fallback_time_s");
        if (fb_it != trig_it->end() && fb_it->is_number()) {
            c.trigger.fallback_time_s = fb_it->get<Scalar>();
        }
    }
    return c;
}
#endif

void AircraftRailLauncher::initialize(const Vector3& site_pos_ned,
                                      const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    // Carrier attitude quaternion (heading + pitch + bank).
    const Vector4 carrier_quat = quat_from_ypb(
        cfg_.carrier_heading_deg,
        cfg_.carrier_pitch_deg,
        cfg_.carrier_bank_deg);

    const Matrix3 R_carrier = ::jihad::math::quaternion_to_rotation_matrix(
        carrier_quat);

    // Carrier velocity in NED: forward unit vector × magnitude.
    carrier_vel_ned_ = R_carrier * Vector3(cfg_.carrier_velocity_m_s, 0.0, 0.0);

    // Rail axis = carrier +X (forward direction) in NED. The rocket
    // accelerates along this axis under chamber-pressure thrust.
    rail_axis_ned_ = R_carrier * Vector3(1.0, 0.0, 0.0);
    const Scalar n = rail_axis_ned_.norm();
    JIHAD_ASSERT(n > 1e-10);
    rail_axis_ned_ /= n;

    // Rocket body quat = carrier quat × release offset (small additional
    // yaw/pitch from rail cant).
    const Vector4 offset_quat = quat_from_ypb(
        cfg_.release_heading_offset_deg,
        cfg_.release_pitch_offset_deg,
        0.0);
    rocket_quat_ = ::jihad::math::quaternion_multiply(carrier_quat, offset_quat);

    status_ = LauncherStatus{};
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;

    external_go_ = false;
    v_along_rail_ = 0.0;
    dist_along_rail_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
}

void AircraftRailLauncher::set_external_command(bool go) noexcept {
    if (status_.phase == LifecyclePhase::Attached) {
        external_go_ = go;
    }
}

Scalar AircraftRailLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.bore_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar AircraftRailLauncher::current_chamber_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition &&
        status_.phase != LifecyclePhase::Releasing) {
        return 0.0;
    }
    if (status_.t_in_phase_s >= cfg_.chamber_burn_time_s) return 0.0;
    return cfg_.chamber_pressure_peak_Pa;
}

bool AircraftRailLauncher::step(Scalar t_s, Scalar dt_s,
                                ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = rocket_quat_;
        return true;
    }

    // External thrust hint deliberately ignored — AircraftRail owns its
    // chamber-pressure-driven thrust model.
    (void)state.thrust_N;

    status_.t_in_phase_s = t_s - status_.t_phase_start_s;

    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (t_s >= cfg_.trigger.fallback_time_s);

    // -------------------------------------------------------------------
    // Attached — pilot weapon release authority. Store on rail, moving
    // with carrier.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = carrier_vel_ned_;
        state.quat = rocket_quat_;
        state.omega_body = Vector3::Zero();

        bool authority_granted = external_go_;
        if (cfg_.trigger.kind == TriggerKind::Time) {
            authority_granted = authority_granted ||
                                (t_s >= cfg_.trigger.threshold);
        }

        if (fallback_fired) {
            // Auto-abort: skip directly to Free with carrier-inherited
            // velocity (no rail traversal).
            status_.phase = LifecyclePhase::Free;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = false;
            status_.is_releasing = false;
            released_ = true;
            release_time_s_ = t_s;
            return false;
        }

        if (authority_granted) {
            status_.phase = LifecyclePhase::Ignition;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Ignition — main motor lit, rocket accelerates along rail under
    // chamber-pressure thrust. 1-DOF rail traversal with friction.
    // v_along_rail is the velocity component along rail axis RELATIVE to
    // the carrier (the rail itself is moving with the carrier).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        const Scalar p_now = current_chamber_pressure_Pa();
        const Scalar F_thrust = p_now * bore_area_m2();

        // Gravity component along rail axis. Note: this is the projection
        // of gravity onto the rail in carrier-relative frame, but since
        // the rail orientation is fixed relative to NED (constant during
        // Ignition), we can project NED gravity directly.
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(rail_axis_ned_);
        const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
        const Scalar sin_angle = std::sqrt(sin_angle_sq);
        const Scalar F_gravity_along =
            state.mass_kg * cfg_.gravity_m_s2 * cos_angle;

        const Scalar normal_force =
            state.mass_kg * cfg_.gravity_m_s2 * sin_angle;
        Scalar F_friction = 0.0;
        if (std::abs(v_along_rail_) > 1e-6) {
            F_friction = -cfg_.tube_friction_coefficient * normal_force *
                         std::copysign(1.0, v_along_rail_);
        }

        const Scalar F_net = F_thrust + F_gravity_along + F_friction;
        Scalar accel_along = F_net / state.mass_kg;

        if (v_along_rail_ <= 0.0 && accel_along < 0.0) {
            v_along_rail_ = 0.0;
            accel_along = 0.0;
        }

        v_along_rail_ += accel_along * dt_s;
        if (v_along_rail_ < 0.0) v_along_rail_ = 0.0;
        dist_along_rail_ += v_along_rail_ * dt_s;

        // Total NED velocity = carrier velocity + along-rail × rail axis.
        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = carrier_vel_ned_ + v_along_rail_ * rail_axis_ned_;
        state.quat = rocket_quat_;
        state.omega_body = Vector3::Zero();

        const bool rail_exit = (dist_along_rail_ >= cfg_.rail_length_m);
        bool trigger_fired = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ExitVelocity:
                trigger_fired = (v_along_rail_ >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ChamberPressure:
                trigger_fired = (p_now >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ThrustToWeight:
                trigger_fired = (state.mass_kg > 0.0 &&
                    p_now * bore_area_m2() /
                    (state.mass_kg * cfg_.gravity_m_s2) >=
                    cfg_.trigger.threshold);
                break;
            case TriggerKind::Time:
                trigger_fired = (status_.t_in_phase_s >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ExternalCommand:
                trigger_fired = false;
                break;
        }

        if (rail_exit || trigger_fired) {
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_releasing = true;
            return true;
        }

        if (fallback_fired) {
            status_.phase = LifecyclePhase::Free;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = false;
            status_.is_releasing = false;
            released_ = true;
            release_time_s_ = t_s;
            return false;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Releasing — single tick to Free (rail exit is essentially
    // instantaneous for tactical missiles).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = carrier_vel_ned_ + v_along_rail_ * rail_axis_ned_;
        state.quat = rocket_quat_;
        state.omega_body = Vector3::Zero();

        status_.phase = LifecyclePhase::Free;
        status_.t_phase_start_s = t_s;
        status_.t_in_phase_s = 0.0;
        status_.is_attached = false;
        status_.is_releasing = false;
        released_ = true;
        release_time_s_ = t_s;
        return false;
    }

    return false;
}

ReleaseEvent AircraftRailLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;
    if (!released_) return evt;

    // Tip-off — Carlucci §10.4: τ × g_perp. Same formula as RailLauncher
    // but applied to the carrier-frame rail axis.
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(rail_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = cfg_.gravity_m_s2 * sin_angle;
    const Scalar omega_pitch = g_perp * cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
