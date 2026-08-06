// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/silo_launcher.cpp — Strategic / nuclear silo
// (R7.21.8, archetype #6 of 10) — first DAL-A launcher.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-SILO-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/silo_launcher.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;

void validate_config(const SiloLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.silo_depth_m));
    JIHAD_ASSERT(cfg.silo_depth_m >= 10.0);
    JIHAD_ASSERT(cfg.silo_depth_m <= 50.0);
    JIHAD_ASSERT(std::isfinite(cfg.silo_inner_diameter_m));
    JIHAD_ASSERT(cfg.silo_inner_diameter_m >= 1.0);
    JIHAD_ASSERT(cfg.silo_inner_diameter_m <= 5.0);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.silo_lid_open_duration_s));
    JIHAD_ASSERT(cfg.silo_lid_open_duration_s >= 0.0);
    JIHAD_ASSERT(cfg.silo_lid_open_duration_s <= 30.0);

    JIHAD_ASSERT(std::isfinite(cfg.eject_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa <= 1.0e7);
    JIHAD_ASSERT(std::isfinite(cfg.eject_burn_time_s));
    JIHAD_ASSERT(cfg.eject_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.eject_burn_time_s <= 10.0);

    JIHAD_ASSERT(std::isfinite(cfg.main_ignition_altitude_m));
    JIHAD_ASSERT(cfg.main_ignition_altitude_m >= 10.0);
    JIHAD_ASSERT(cfg.main_ignition_altitude_m <= 200.0);

    JIHAD_ASSERT(std::isfinite(cfg.gravity_m_s2));
    JIHAD_ASSERT(cfg.gravity_m_s2 > 0.0);
    JIHAD_ASSERT(cfg.gravity_m_s2 <= 20.0);

    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

}  // namespace

SiloLauncher::SiloLauncher() : SiloLauncher(Config{}) {}

SiloLauncher::SiloLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
SiloLauncher::SiloLauncher(const nlohmann::json& cfg)
    : SiloLauncher(parse_config(cfg)) {}

SiloLauncher::Config SiloLauncher::parse_config(const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    c.silo_depth_m = get_or("silo_depth_m", c.silo_depth_m);
    c.silo_inner_diameter_m =
        get_or("silo_inner_diameter_m", c.silo_inner_diameter_m);
    c.tube_friction_coefficient =
        get_or("tube_friction_coefficient", c.tube_friction_coefficient);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);
    c.silo_lid_open_duration_s =
        get_or("silo_lid_open_duration_s", c.silo_lid_open_duration_s);
    c.eject_pressure_peak_Pa =
        get_or("eject_pressure_peak_Pa", c.eject_pressure_peak_Pa);
    c.eject_burn_time_s = get_or("eject_burn_time_s", c.eject_burn_time_s);
    c.main_ignition_altitude_m =
        get_or("main_ignition_altitude_m", c.main_ignition_altitude_m);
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

void SiloLauncher::initialize(const Vector3& site_pos_ned,
                              const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    const Matrix3 R = ::jihad::math::quaternion_to_rotation_matrix(
        site_orient_quat);
    silo_axis_ned_ = R.col(0);
    const Scalar norm = silo_axis_ned_.norm();
    JIHAD_ASSERT(norm > 1e-10);
    silo_axis_ned_ /= norm;

    status_ = LauncherStatus{};
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;

    external_go_ = false;
    v_along_silo_ = 0.0;
    dist_along_silo_ = 0.0;
    free_fall_pos_ned_ = Vector3::Zero();
    free_fall_vel_ned_ = Vector3::Zero();
    silo_top_pos_ned_ = Vector3::Zero();
    altitude_above_silo_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
}

void SiloLauncher::set_external_command(bool go) noexcept {
    if (status_.phase == LifecyclePhase::Attached) {
        external_go_ = go;
    }
    // No-op if past Attached — cannot abort once erecting started.
}

Scalar SiloLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.silo_inner_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar SiloLauncher::current_eject_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition) return 0.0;
    if (status_.t_in_phase_s >= cfg_.eject_burn_time_s) return 0.0;
    return cfg_.eject_pressure_peak_Pa;
}

Scalar SiloLauncher::lid_open_progress() const noexcept {
    if (status_.phase == LifecyclePhase::Attached) return 0.0;
    if (status_.phase == LifecyclePhase::Erecting) {
        if (cfg_.silo_lid_open_duration_s <= 0.0) return 1.0;
        return std::min<Scalar>(
            1.0, status_.t_in_phase_s / cfg_.silo_lid_open_duration_s);
    }
    // Past Erecting → lid is fully open.
    return 1.0;
}

bool SiloLauncher::step(Scalar t_s, Scalar dt_s, ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        // Held-down failsafe.
        if (status_.phase == LifecyclePhase::Releasing) {
            state.pos_ned = free_fall_pos_ned_;
        } else {
            state.pos_ned = site_pos_ned_ + dist_along_silo_ * silo_axis_ned_;
        }
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = site_orient_quat_;
        return true;
    }

    // External thrust hint deliberately ignored during attached phases
    // (same contract as SoftLaunchTube + CanisterVLS cold).
    (void)state.thrust_N;

    // Update t_in_phase_s for the current phase.
    status_.t_in_phase_s = t_s - status_.t_phase_start_s;

    // Shared fallback check (applies in any phase).
    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (t_s >= cfg_.trigger.fallback_time_s);

    // -------------------------------------------------------------------
    // Attached — wait for ExternalCommand authority.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        // Hold rocket at silo bottom.
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        bool authority_granted = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ExternalCommand:
                authority_granted = external_go_;
                break;
            case TriggerKind::Time:
                // Time-based authority (rare for silo, but supported for
                // automated test scenarios).
                authority_granted = (t_s >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ChamberPressure:
            case TriggerKind::ExitVelocity:
            case TriggerKind::ThrustToWeight:
                // Physical triggers don't apply in Attached — the rocket
                // hasn't moved yet. Fall through to fallback.
                break;
        }

        if (fallback_fired) {
            // Auto-abort: skip directly to Free without erection or eject.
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
            status_.phase = LifecyclePhase::Erecting;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = true;
            status_.is_releasing = false;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Erecting — silo lid opening. Rocket is stationary at silo bottom.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Erecting) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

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

        if (status_.t_in_phase_s >= cfg_.silo_lid_open_duration_s) {
            status_.phase = LifecyclePhase::Ignition;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = true;
            status_.is_releasing = false;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Ignition — eject piston firing inside silo (1-DOF + cold gas).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(silo_axis_ned_);
        const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
        const Scalar sin_angle = std::sqrt(sin_angle_sq);

        const Scalar p_now = current_eject_pressure_Pa();
        const Scalar F_pressure = p_now * bore_area_m2();
        const Scalar F_gravity_along =
            state.mass_kg * cfg_.gravity_m_s2 * cos_angle;
        const Scalar normal_force =
            state.mass_kg * cfg_.gravity_m_s2 * sin_angle;

        Scalar F_friction = 0.0;
        if (std::abs(v_along_silo_) > 1e-6) {
            F_friction = -cfg_.tube_friction_coefficient * normal_force *
                         std::copysign(1.0, v_along_silo_);
        }

        const Scalar F_net = F_pressure + F_gravity_along + F_friction;
        Scalar accel_along = F_net / state.mass_kg;

        if (v_along_silo_ <= 0.0 && accel_along < 0.0) {
            v_along_silo_ = 0.0;
            accel_along = 0.0;
        }

        v_along_silo_ += accel_along * dt_s;
        if (v_along_silo_ < 0.0) v_along_silo_ = 0.0;
        dist_along_silo_ += v_along_silo_ * dt_s;

        state.pos_ned = site_pos_ned_ + dist_along_silo_ * silo_axis_ned_;
        state.vel_ned = v_along_silo_ * silo_axis_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        // Silo exit transition → Releasing.
        if (dist_along_silo_ >= cfg_.silo_depth_m) {
            silo_top_pos_ned_ = state.pos_ned;
            free_fall_pos_ned_ = state.pos_ned;
            free_fall_vel_ned_ = state.vel_ned;
            altitude_above_silo_ = 0.0;
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = true;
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
    // Releasing — free-fall above silo (3D ballistic, gravity-only).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        const Vector3 g_ned(0.0, 0.0, cfg_.gravity_m_s2);

        free_fall_vel_ned_ += g_ned * dt_s;
        free_fall_pos_ned_ += free_fall_vel_ned_ * dt_s;

        const Vector3 displacement = free_fall_pos_ned_ - silo_top_pos_ned_;
        altitude_above_silo_ = displacement.dot(silo_axis_ned_);

        state.pos_ned = free_fall_pos_ned_;
        state.vel_ned = free_fall_vel_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        const bool ignition_alt_reached =
            (altitude_above_silo_ >= cfg_.main_ignition_altitude_m);

        if (ignition_alt_reached || fallback_fired) {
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

    // Defensive: unreachable.
    return false;
}

ReleaseEvent SiloLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;

    if (!released_) return evt;

    // Tip-off — silos have the tightest guidance of all archetypes
    // (typical τ ~3 ms). For a vertical silo on level ground the moment
    // is identically zero.
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(silo_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = cfg_.gravity_m_s2 * sin_angle;
    const Scalar omega_pitch = g_perp * cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
