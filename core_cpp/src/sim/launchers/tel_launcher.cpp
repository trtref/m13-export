// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/tel_launcher.cpp — Transporter-Erector-Launcher
// (R7.21.9, archetype #7 of 10) — first archetype to use all 6
// lifecycle states.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-TEL-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/tel_launcher.hpp"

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

void validate_config(const TelLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.rail_length_m));
    JIHAD_ASSERT(cfg.rail_length_m >= 1.0);
    JIHAD_ASSERT(cfg.rail_length_m <= 30.0);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.start_erection_angle_deg));
    JIHAD_ASSERT(cfg.start_erection_angle_deg >= 0.0);
    JIHAD_ASSERT(cfg.start_erection_angle_deg <= 89.0);
    JIHAD_ASSERT(std::isfinite(cfg.target_erection_angle_deg));
    JIHAD_ASSERT(cfg.target_erection_angle_deg >
                 cfg.start_erection_angle_deg);
    JIHAD_ASSERT(cfg.target_erection_angle_deg <= 90.0);

    JIHAD_ASSERT(std::isfinite(cfg.erection_time_s));
    JIHAD_ASSERT(cfg.erection_time_s >= 10.0);
    JIHAD_ASSERT(cfg.erection_time_s <= 600.0);
    JIHAD_ASSERT(std::isfinite(cfg.alignment_time_s));
    JIHAD_ASSERT(cfg.alignment_time_s >= 0.0);
    JIHAD_ASSERT(cfg.alignment_time_s <= 600.0);

    JIHAD_ASSERT(std::isfinite(cfg.chamber_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa <= 1.0e8);
    JIHAD_ASSERT(std::isfinite(cfg.chamber_burn_time_s));
    JIHAD_ASSERT(cfg.chamber_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.chamber_burn_time_s <= 60.0);
    JIHAD_ASSERT(std::isfinite(cfg.bore_diameter_m));
    JIHAD_ASSERT(cfg.bore_diameter_m >= 0.05);
    JIHAD_ASSERT(cfg.bore_diameter_m <= 3.0);

    JIHAD_ASSERT(std::isfinite(cfg.gravity_m_s2));
    JIHAD_ASSERT(cfg.gravity_m_s2 > 0.0);
    JIHAD_ASSERT(cfg.gravity_m_s2 <= 20.0);

    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

// Construct a body→NED quaternion that takes the body-X axis (horizontal
// when erection_angle=0, vertical when erection_angle=90) and rotates it
// in the world. The truck sits flat on the ground (site_orient_quat is
// identity in the canonical test case), with body-X along the truck's
// long axis. As erection_angle increases, the erector rotates the rocket
// body about the truck's pitch axis (body-Y).
//
// Pre: site_orient_quat is the truck-on-ground attitude
// erection_angle_deg = 0  → rocket body-X aligned with truck body-X
//                            (horizontal, pointing forward along truck)
// erection_angle_deg = 90 → rocket body-X aligned with truck up
//                            (vertical, pointing skyward)
Vector4 compute_erected_quat(const Vector4& site_orient_quat,
                              Scalar erection_angle_deg) {
    // Pitch-up rotation about body-Y. In aerospace NED conventions a
    // positive rotation about +Y takes body-X from north (1,0,0) to
    // up (0,0,-1). The unit quaternion for +θ rotation about +Y is
    // (cos(θ/2), 0, sin(θ/2), 0).
    const Scalar half = erection_angle_deg * kDeg2Rad * 0.5;
    const Vector4 pitch_up_quat(std::cos(half), 0.0, std::sin(half), 0.0);
    return ::jihad::math::quaternion_multiply(site_orient_quat, pitch_up_quat);
}

}  // namespace

TelLauncher::TelLauncher() : TelLauncher(Config{}) {}

TelLauncher::TelLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
TelLauncher::TelLauncher(const nlohmann::json& cfg)
    : TelLauncher(parse_config(cfg)) {}

TelLauncher::Config TelLauncher::parse_config(const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    c.rail_length_m = get_or("rail_length_m", c.rail_length_m);
    c.tube_friction_coefficient =
        get_or("tube_friction_coefficient", c.tube_friction_coefficient);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);
    c.start_erection_angle_deg =
        get_or("start_erection_angle_deg", c.start_erection_angle_deg);
    c.target_erection_angle_deg =
        get_or("target_erection_angle_deg", c.target_erection_angle_deg);
    c.erection_time_s = get_or("erection_time_s", c.erection_time_s);
    c.alignment_time_s = get_or("alignment_time_s", c.alignment_time_s);
    c.chamber_pressure_peak_Pa =
        get_or("chamber_pressure_peak_Pa", c.chamber_pressure_peak_Pa);
    c.chamber_burn_time_s = get_or("chamber_burn_time_s", c.chamber_burn_time_s);
    c.bore_diameter_m = get_or("bore_diameter_m", c.bore_diameter_m);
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

void TelLauncher::initialize(const Vector3& site_pos_ned,
                              const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;
    erection_angle_deg_ = cfg_.start_erection_angle_deg;
    current_body_quat_ =
        compute_erected_quat(site_orient_quat_, erection_angle_deg_);

    update_rail_axis();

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

void TelLauncher::update_rail_axis() {
    // Rail axis = body-X axis in world (NED). Body-X = (1, 0, 0) → world
    // is the first column of R_body_to_ned.
    const Matrix3 R =
        ::jihad::math::quaternion_to_rotation_matrix(current_body_quat_);
    rail_axis_ned_ = R.col(0);
    const Scalar n = rail_axis_ned_.norm();
    JIHAD_ASSERT(n > 1e-10);
    rail_axis_ned_ /= n;
}

void TelLauncher::set_external_command(bool go) noexcept {
    if (status_.phase == LifecyclePhase::Attached) {
        external_go_ = go;
    }
}

Scalar TelLauncher::erection_progress() const noexcept {
    const Scalar span =
        cfg_.target_erection_angle_deg - cfg_.start_erection_angle_deg;
    if (span <= 0.0) return 1.0;
    const Scalar progress =
        (erection_angle_deg_ - cfg_.start_erection_angle_deg) / span;
    return std::clamp<Scalar>(progress, 0.0, 1.0);
}

Scalar TelLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.bore_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar TelLauncher::current_chamber_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition &&
        status_.phase != LifecyclePhase::Releasing) {
        return 0.0;
    }
    if (status_.t_in_phase_s >= cfg_.chamber_burn_time_s) return 0.0;
    return cfg_.chamber_pressure_peak_Pa;
}

bool TelLauncher::step(Scalar t_s, Scalar dt_s, ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = current_body_quat_;
        return true;
    }

    // External thrust hint deliberately ignored during attached phases.
    (void)state.thrust_N;

    status_.t_in_phase_s = t_s - status_.t_phase_start_s;

    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (t_s >= cfg_.trigger.fallback_time_s);

    // -------------------------------------------------------------------
    // Attached — operator must call set_external_command(true).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = current_body_quat_;
        state.omega_body = Vector3::Zero();

        bool authority_granted = external_go_;
        // Allow Time trigger as authority for automated tests (cf. Silo).
        if (cfg_.trigger.kind == TriggerKind::Time) {
            authority_granted = authority_granted ||
                                (t_s >= cfg_.trigger.threshold);
        }

        if (authority_granted) {
            status_.phase = LifecyclePhase::Erecting;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Erecting — hydraulic ram rotates body from start to target angle.
    //   Body-X rotates from forward to upward (horizontal → vertical).
    //   Rocket is otherwise stationary at the truck position.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Erecting) {
        const Scalar span =
            cfg_.target_erection_angle_deg - cfg_.start_erection_angle_deg;
        const Scalar progress =
            std::clamp<Scalar>(status_.t_in_phase_s / cfg_.erection_time_s,
                               0.0, 1.0);
        erection_angle_deg_ = cfg_.start_erection_angle_deg + progress * span;
        current_body_quat_ =
            compute_erected_quat(site_orient_quat_, erection_angle_deg_);
        update_rail_axis();

        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = current_body_quat_;
        state.omega_body = Vector3::Zero();

        if (status_.t_in_phase_s >= cfg_.erection_time_s) {
            erection_angle_deg_ = cfg_.target_erection_angle_deg;
            current_body_quat_ =
                compute_erected_quat(site_orient_quat_, erection_angle_deg_);
            update_rail_axis();
            status_.phase = LifecyclePhase::Aligned;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Aligned — INS settles; rocket holds erected attitude, stationary.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Aligned) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = current_body_quat_;
        state.omega_body = Vector3::Zero();

        if (status_.t_in_phase_s >= cfg_.alignment_time_s) {
            status_.phase = LifecyclePhase::Ignition;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Ignition — main motor lit, rocket climbs rail (1-DOF + chamber
    // pressure forcing + gravity component along rail + Coulomb friction).
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(rail_axis_ned_);
        const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
        const Scalar sin_angle = std::sqrt(sin_angle_sq);

        const Scalar p_now = current_chamber_pressure_Pa();
        const Scalar F_pressure = p_now * bore_area_m2();
        const Scalar F_gravity_along =
            state.mass_kg * cfg_.gravity_m_s2 * cos_angle;
        const Scalar normal_force =
            state.mass_kg * cfg_.gravity_m_s2 * sin_angle;

        Scalar F_friction = 0.0;
        if (std::abs(v_along_rail_) > 1e-6) {
            F_friction = -cfg_.tube_friction_coefficient * normal_force *
                         std::copysign(1.0, v_along_rail_);
        }

        const Scalar F_net = F_pressure + F_gravity_along + F_friction;
        Scalar accel_along = F_net / state.mass_kg;

        if (v_along_rail_ <= 0.0 && accel_along < 0.0) {
            v_along_rail_ = 0.0;
            accel_along = 0.0;
        }

        v_along_rail_ += accel_along * dt_s;
        if (v_along_rail_ < 0.0) v_along_rail_ = 0.0;
        dist_along_rail_ += v_along_rail_ * dt_s;

        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = v_along_rail_ * rail_axis_ned_;
        state.quat = current_body_quat_;
        state.omega_body = Vector3::Zero();

        // ReleaseTrigger evaluation (advances to Releasing). For TEL the
        // canonical primary is `rail_length_m` geometric, with the
        // ReleaseTrigger as a safety overlay.
        const bool rail_exit = (dist_along_rail_ >= cfg_.rail_length_m);
        bool trigger_fired = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ChamberPressure:
                trigger_fired = (p_now >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ExitVelocity:
                trigger_fired = (v_along_rail_ >= cfg_.trigger.threshold);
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
                trigger_fired = false;  // Reserved for RSO command path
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
    // Releasing — rocket transitions off rail. Position + velocity
    // continue along rail axis (no free-fall transient — TEL releases
    // are abrupt). Single-tick phase: returns false on the next step.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        // Continue rail traversal for one final tick to record geometry.
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(rail_axis_ned_);

        // Apply gravity component only (chamber pressure ramps down).
        const Scalar accel_along = cfg_.gravity_m_s2 * cos_angle;
        v_along_rail_ += accel_along * dt_s;
        dist_along_rail_ += v_along_rail_ * dt_s;

        state.pos_ned = site_pos_ned_ + dist_along_rail_ * rail_axis_ned_;
        state.vel_ned = v_along_rail_ * rail_axis_ned_;
        state.quat = current_body_quat_;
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

ReleaseEvent TelLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;
    if (!released_) return evt;

    // Tip-off — Carlucci §10.4: τ × g_perp. Same formula as Rail/Tube.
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
