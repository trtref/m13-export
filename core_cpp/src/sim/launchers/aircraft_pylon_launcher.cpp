// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/aircraft_pylon_launcher.cpp — Aircraft pylon
// (drop-class) launcher (R7.21.11, archetype #9 of 10).
//
// First AIR-launched archetype + first with non-zero initial velocity +
// first with ejector cartridge dynamics + first with carrier-frame
// orientation inheritance.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-PYLON-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/aircraft_pylon_launcher.hpp"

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

void validate_config(const AircraftPylonLauncher::Config& cfg) {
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

    JIHAD_ASSERT(std::isfinite(cfg.ejector_velocity_m_s));
    JIHAD_ASSERT(cfg.ejector_velocity_m_s >= 0.0);
    JIHAD_ASSERT(cfg.ejector_velocity_m_s <= 20.0);
    JIHAD_ASSERT(std::isfinite(cfg.ejector_burn_time_s));
    JIHAD_ASSERT(cfg.ejector_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.ejector_burn_time_s <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.coast_time_s));
    JIHAD_ASSERT(cfg.coast_time_s >= 0.0);
    JIHAD_ASSERT(cfg.coast_time_s <= 10.0);

    JIHAD_ASSERT(std::isfinite(cfg.gravity_m_s2));
    JIHAD_ASSERT(cfg.gravity_m_s2 > 0.0);
    JIHAD_ASSERT(cfg.gravity_m_s2 <= 20.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

// Yaw-pitch-bank → quaternion (intrinsic ZYX, Hamilton scalar-first).
// Used to compute carrier attitude in NED.
Vector4 quat_from_ypb(Scalar yaw_deg, Scalar pitch_deg, Scalar bank_deg) {
    const Scalar y = yaw_deg * kDeg2Rad * 0.5;
    const Scalar p = pitch_deg * kDeg2Rad * 0.5;
    const Scalar r = bank_deg * kDeg2Rad * 0.5;
    const Scalar cy = std::cos(y), sy = std::sin(y);
    const Scalar cp = std::cos(p), sp = std::sin(p);
    const Scalar cr = std::cos(r), sr = std::sin(r);
    // Z-Y-X intrinsic, body→NED.
    return Vector4(
        cy * cp * cr + sy * sp * sr,
        cy * cp * sr - sy * sp * cr,
        cy * sp * cr + sy * cp * sr,
        sy * cp * cr - cy * sp * sr);
}

}  // namespace

AircraftPylonLauncher::AircraftPylonLauncher()
    : AircraftPylonLauncher(Config{}) {}

AircraftPylonLauncher::AircraftPylonLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
AircraftPylonLauncher::AircraftPylonLauncher(const nlohmann::json& cfg)
    : AircraftPylonLauncher(parse_config(cfg)) {}

AircraftPylonLauncher::Config AircraftPylonLauncher::parse_config(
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
    c.ejector_velocity_m_s =
        get_or("ejector_velocity_m_s", c.ejector_velocity_m_s);
    c.ejector_burn_time_s =
        get_or("ejector_burn_time_s", c.ejector_burn_time_s);
    c.coast_time_s = get_or("coast_time_s", c.coast_time_s);
    c.gravity_m_s2 = get_or("gravity_m_s2", c.gravity_m_s2);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);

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

void AircraftPylonLauncher::initialize(const Vector3& site_pos_ned,
                                       const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;
    store_pos_ned_ = site_pos_ned_;

    // Carrier attitude quaternion (heading + pitch + bank).
    const Vector4 carrier_quat = quat_from_ypb(
        cfg_.carrier_heading_deg,
        cfg_.carrier_pitch_deg,
        cfg_.carrier_bank_deg);

    // Carrier velocity in NED: R_carrier · (V, 0, 0) where +X = forward.
    const Matrix3 R_carrier = ::jihad::math::quaternion_to_rotation_matrix(
        carrier_quat);
    carrier_vel_ned_ = R_carrier * Vector3(cfg_.carrier_velocity_m_s, 0.0, 0.0);
    store_vel_ned_ = carrier_vel_ned_;

    // Ejector axis = carrier body +Z, expressed in NED. For level flight
    // this is (0, 0, 1) = NED down (toward the ground).
    ejector_axis_body_z_ned_ = R_carrier * Vector3(0.0, 0.0, 1.0);
    const Scalar n = ejector_axis_body_z_ned_.norm();
    JIHAD_ASSERT(n > 1e-10);
    ejector_axis_body_z_ned_ /= n;

    // Rocket body quat = carrier quat × release offset (small additional
    // yaw/pitch from pylon cant). Apply offsets as a small post-rotation.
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
    released_ = false;
    release_time_s_ = 0.0;
}

void AircraftPylonLauncher::set_external_command(bool go) noexcept {
    if (status_.phase == LifecyclePhase::Attached) {
        external_go_ = go;
    }
}

Scalar AircraftPylonLauncher::ejector_progress() const noexcept {
    if (status_.phase == LifecyclePhase::Attached) return 0.0;
    if (status_.phase == LifecyclePhase::Ignition) {
        if (cfg_.ejector_burn_time_s <= 0.0) return 1.0;
        return std::min<Scalar>(
            1.0, status_.t_in_phase_s / cfg_.ejector_burn_time_s);
    }
    return 1.0;
}

Scalar AircraftPylonLauncher::coast_progress() const noexcept {
    if (status_.phase != LifecyclePhase::Releasing) {
        return released_ ? 1.0 : 0.0;
    }
    if (cfg_.coast_time_s <= 0.0) return 1.0;
    return std::min<Scalar>(1.0, status_.t_in_phase_s / cfg_.coast_time_s);
}

Scalar AircraftPylonLauncher::separation_distance_m() const noexcept {
    return (store_pos_ned_ - site_pos_ned_).norm();
}

bool AircraftPylonLauncher::step(Scalar t_s, Scalar dt_s,
                                  ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        state.pos_ned = store_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = rocket_quat_;
        return true;
    }

    // External thrust hint deliberately ignored — pylon-mounted stores
    // do not fire their main motor until release. Same contract as the
    // cold-launch family.
    (void)state.thrust_N;

    status_.t_in_phase_s = t_s - status_.t_phase_start_s;

    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (t_s >= cfg_.trigger.fallback_time_s);

    // -------------------------------------------------------------------
    // Attached — pilot weapon release authority. Store still on pylon,
    // moving with carrier.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        // Store inherits carrier kinematics (constant velocity in carrier
        // frame, but we only track release-time conditions — the carrier
        // is assumed to move independently).
        state.pos_ned = store_pos_ned_;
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
            // velocity (no ejector boost).
            store_vel_ned_ = carrier_vel_ned_;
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
    // Ignition — ejector cartridge firing. Constant acceleration in
    // carrier +Z direction (NED-mapped via ejector_axis_body_z_ned_).
    // The total ΔV applied over `ejector_burn_time_s` is the configured
    // `ejector_velocity_m_s`.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        // Constant accel = ejector_velocity / ejector_burn_time.
        Scalar accel_along_z = 0.0;
        if (cfg_.ejector_burn_time_s > 0.0) {
            accel_along_z = cfg_.ejector_velocity_m_s /
                            cfg_.ejector_burn_time_s;
        }

        const Vector3 a_ned =
            accel_along_z * ejector_axis_body_z_ned_ +
            Vector3(0.0, 0.0, cfg_.gravity_m_s2);  // gravity also acts

        store_vel_ned_ += a_ned * dt_s;
        store_pos_ned_ += store_vel_ned_ * dt_s;

        state.pos_ned = store_pos_ned_;
        state.vel_ned = store_vel_ned_;
        state.quat = rocket_quat_;
        state.omega_body = Vector3::Zero();

        if (status_.t_in_phase_s >= cfg_.ejector_burn_time_s) {
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_releasing = true;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Releasing — coasting in carrier wake. Gravity-only 3D ballistic
    // free-fall for `coast_time_s` before main motor lights.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        const Vector3 g_ned(0.0, 0.0, cfg_.gravity_m_s2);

        store_vel_ned_ += g_ned * dt_s;
        store_pos_ned_ += store_vel_ned_ * dt_s;

        state.pos_ned = store_pos_ned_;
        state.vel_ned = store_vel_ned_;
        state.quat = rocket_quat_;
        state.omega_body = Vector3::Zero();

        if (status_.t_in_phase_s >= cfg_.coast_time_s) {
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

    return false;
}

ReleaseEvent AircraftPylonLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;
    if (!released_) return evt;

    // Tip-off — for pylon-drop class the dominant contribution is the
    // ejector-cartridge asymmetry (one piston fires slightly before the
    // other), modeled here as a moment proportional to the ejector
    // velocity divided by a characteristic moment-arm-like length set by
    // tip_off_time_constant_s. For perfectly-symmetric ejectors this is
    // zero. Real-world weapon separation tests show ω ≤ 0.1 rad/s
    // typical (AIAA 2014-1066 F-18 separation tests).
    const Scalar omega_pitch =
        cfg_.ejector_velocity_m_s * cfg_.tip_off_time_constant_s;
    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
