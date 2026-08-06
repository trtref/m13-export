// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/canister_vls_launcher.cpp — Canister / VLS launcher
// (R7.21.7, archetype #5 of 10) — mode-dispatched: Hot (Mk 41) vs
// Cold (Sylver UVLS) launch.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-VLS-001 SR-LAUNCH-VLS-002 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/canister_vls_launcher.hpp"

#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;

// PHYSICAL_ENVELOPE bounds (Rule #32). See PHYSICAL_ENVELOPE.yaml::
// launcher-canister-vls-* (J-R7.21.7 entries).
void validate_config(const CanisterVlsLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.canister_length_m));
    JIHAD_ASSERT(cfg.canister_length_m >= 1.0);
    JIHAD_ASSERT(cfg.canister_length_m <= 15.0);
    JIHAD_ASSERT(std::isfinite(cfg.canister_inner_diameter_m));
    JIHAD_ASSERT(cfg.canister_inner_diameter_m >= 0.3);
    JIHAD_ASSERT(cfg.canister_inner_diameter_m <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    // Hot mode parameters
    JIHAD_ASSERT(std::isfinite(cfg.chamber_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.chamber_pressure_peak_Pa <= 1.0e7);  // 10 MPa
    JIHAD_ASSERT(std::isfinite(cfg.chamber_burn_time_s));
    JIHAD_ASSERT(cfg.chamber_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.chamber_burn_time_s <= 60.0);
    JIHAD_ASSERT(std::isfinite(cfg.lid_blow_pressure_Pa));
    JIHAD_ASSERT(cfg.lid_blow_pressure_Pa >= 0.0);
    JIHAD_ASSERT(cfg.lid_blow_pressure_Pa <= 1.0e7);
    // Lid blow pressure must be ≤ chamber peak — else the lid will never
    // blow and the rocket is permanently held down. Allow lid_blow=peak
    // (edge case: lid blows exactly at peak).
    JIHAD_ASSERT(cfg.lid_blow_pressure_Pa <= cfg.chamber_pressure_peak_Pa ||
                 cfg.launch_mode == LaunchMode::Cold);

    // Cold mode parameters
    JIHAD_ASSERT(std::isfinite(cfg.eject_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa <= 1.0e7);
    JIHAD_ASSERT(std::isfinite(cfg.eject_burn_time_s));
    JIHAD_ASSERT(cfg.eject_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.eject_burn_time_s <= 5.0);
    JIHAD_ASSERT(std::isfinite(cfg.main_ignition_altitude_m));
    JIHAD_ASSERT(cfg.main_ignition_altitude_m >= 0.0);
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

CanisterVlsLauncher::CanisterVlsLauncher() : CanisterVlsLauncher(Config{}) {}

CanisterVlsLauncher::CanisterVlsLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
CanisterVlsLauncher::CanisterVlsLauncher(const nlohmann::json& cfg)
    : CanisterVlsLauncher(parse_config(cfg)) {}

CanisterVlsLauncher::Config CanisterVlsLauncher::parse_config(
    const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    // Mode dispatch (string-keyed enum).
    auto mode_it = cfg.find("launch_mode");
    if (mode_it != cfg.end() && mode_it->is_string()) {
        const std::string mode = mode_it->get<std::string>();
        if (mode == "hot") c.launch_mode = LaunchMode::Hot;
        else if (mode == "cold") c.launch_mode = LaunchMode::Cold;
        // Unknown → keep default (Hot).
    }

    c.canister_length_m =
        get_or("canister_length_m", c.canister_length_m);
    c.canister_inner_diameter_m =
        get_or("canister_inner_diameter_m", c.canister_inner_diameter_m);
    c.tube_friction_coefficient =
        get_or("tube_friction_coefficient", c.tube_friction_coefficient);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);

    c.chamber_pressure_peak_Pa =
        get_or("chamber_pressure_peak_Pa", c.chamber_pressure_peak_Pa);
    c.chamber_burn_time_s =
        get_or("chamber_burn_time_s", c.chamber_burn_time_s);
    c.lid_blow_pressure_Pa =
        get_or("lid_blow_pressure_Pa", c.lid_blow_pressure_Pa);

    c.eject_pressure_peak_Pa =
        get_or("eject_pressure_peak_Pa", c.eject_pressure_peak_Pa);
    c.eject_burn_time_s =
        get_or("eject_burn_time_s", c.eject_burn_time_s);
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

void CanisterVlsLauncher::initialize(const Vector3& site_pos_ned,
                                     const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    const Matrix3 R = ::jihad::math::quaternion_to_rotation_matrix(
        site_orient_quat);
    canister_axis_ned_ = R.col(0);
    const Scalar norm = canister_axis_ned_.norm();
    JIHAD_ASSERT(norm > 1e-10);
    canister_axis_ned_ /= norm;

    status_ = LauncherStatus{};
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;

    v_along_tube_ = 0.0;
    dist_along_tube_ = 0.0;
    lid_blown_ = false;
    free_fall_pos_ned_ = Vector3::Zero();
    free_fall_vel_ned_ = Vector3::Zero();
    canister_exit_pos_ned_ = Vector3::Zero();
    altitude_above_canister_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
}

Scalar CanisterVlsLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.canister_inner_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar CanisterVlsLauncher::current_chamber_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (cfg_.launch_mode != LaunchMode::Hot) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition) return 0.0;
    if (status_.t_in_phase_s >= cfg_.chamber_burn_time_s) return 0.0;
    return cfg_.chamber_pressure_peak_Pa;
}

Scalar CanisterVlsLauncher::current_eject_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (cfg_.launch_mode != LaunchMode::Cold) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition) return 0.0;
    if (status_.t_in_phase_s >= cfg_.eject_burn_time_s) return 0.0;
    return cfg_.eject_pressure_peak_Pa;
}

bool CanisterVlsLauncher::step(Scalar t_s, Scalar dt_s,
                               ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        // Held-down failsafe: freeze in current phase.
        if (status_.phase == LifecyclePhase::Releasing) {
            state.pos_ned = free_fall_pos_ned_;
            state.vel_ned = Vector3::Zero();
        } else {
            state.pos_ned = site_pos_ned_ + dist_along_tube_ * canister_axis_ned_;
            state.vel_ned = Vector3::Zero();
        }
        state.omega_body = Vector3::Zero();
        state.quat = site_orient_quat_;
        return true;
    }

    // External thrust hint deliberately ignored — same contract as
    // SoftLaunchTubeLauncher. The simulator must NOT apply main motor
    // forces until the launcher returns false.
    (void)state.thrust_N;

    // -------------------------------------------------------------------
    // First entry: Attached → Ignition.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        status_.phase = LifecyclePhase::Ignition;
        status_.t_phase_start_s = t_s;
        status_.t_in_phase_s = 0.0;
        status_.is_attached = true;
        status_.is_releasing = false;
    } else {
        status_.t_in_phase_s = t_s - status_.t_phase_start_s;
    }

    // -------------------------------------------------------------------
    // Phase 1 — Ignition (inside canister). Mode-dispatched dynamics:
    //   Hot:  lid sealed → chamber pressurizes → lid blows → 1-DOF accel.
    //   Cold: eject motor pushes rocket vertically out of canister.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(canister_axis_ned_);
        const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
        const Scalar sin_angle = std::sqrt(sin_angle_sq);

        Scalar F_pressure = 0.0;
        if (cfg_.launch_mode == LaunchMode::Hot) {
            // Lid blow-out check: rocket is held in place until chamber
            // pressure exceeds the frangible-rupture threshold.
            const Scalar p_now = current_chamber_pressure_Pa();
            if (!lid_blown_) {
                if (p_now >= cfg_.lid_blow_pressure_Pa) {
                    lid_blown_ = true;
                } else {
                    // Lid still sealed — rocket cannot move.
                    state.pos_ned = site_pos_ned_;
                    state.vel_ned = Vector3::Zero();
                    state.quat = site_orient_quat_;
                    state.omega_body = Vector3::Zero();
                    return true;  // hold-down
                }
            }
            F_pressure = p_now * bore_area_m2();
        } else {
            // Cold mode: lid is open immediately (passive lid; the eject
            // motor's plenum vents to atmosphere — no rupture disk).
            lid_blown_ = true;
            F_pressure = current_eject_pressure_Pa() * bore_area_m2();
        }

        const Scalar F_gravity_along = state.mass_kg * cfg_.gravity_m_s2 * cos_angle;
        const Scalar normal_force = state.mass_kg * cfg_.gravity_m_s2 * sin_angle;

        Scalar F_friction = 0.0;
        if (std::abs(v_along_tube_) > 1e-6) {
            F_friction = -cfg_.tube_friction_coefficient * normal_force *
                         std::copysign(1.0, v_along_tube_);
        }

        const Scalar F_net = F_pressure + F_gravity_along + F_friction;
        Scalar accel_along = F_net / state.mass_kg;

        if (v_along_tube_ <= 0.0 && accel_along < 0.0) {
            v_along_tube_ = 0.0;
            accel_along = 0.0;
        }

        v_along_tube_ += accel_along * dt_s;
        if (v_along_tube_ < 0.0) v_along_tube_ = 0.0;
        dist_along_tube_ += v_along_tube_ * dt_s;

        // Apply 1-DOF constraint.
        state.pos_ned = site_pos_ned_ + dist_along_tube_ * canister_axis_ned_;
        state.vel_ned = v_along_tube_ * canister_axis_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        // -----------------------------------------------------------------
        // Canister exit transition — mode-dependent next phase:
        //   Hot:   Ignition → Free (canonical Tube-style exit)
        //   Cold:  Ignition → Releasing (free-fall above canister)
        // -----------------------------------------------------------------
        if (dist_along_tube_ >= cfg_.canister_length_m) {
            if (cfg_.launch_mode == LaunchMode::Hot) {
                status_.phase = LifecyclePhase::Free;
                status_.t_phase_start_s = t_s;
                status_.t_in_phase_s = 0.0;
                status_.is_attached = false;
                status_.is_releasing = false;
                released_ = true;
                release_time_s_ = t_s;
                return false;
            }
            // Cold: enter Releasing (free-fall above canister).
            canister_exit_pos_ned_ = state.pos_ned;
            free_fall_pos_ned_ = state.pos_ned;
            free_fall_vel_ned_ = state.vel_ned;
            altitude_above_canister_ = 0.0;
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = true;
            status_.is_releasing = true;
            return true;
        }

        // -----------------------------------------------------------------
        // Trigger evaluation (Ignition / inside canister).
        //
        // Hot: ChamberPressure trigger reads `current_chamber_pressure_Pa`.
        // Both modes: ExitVelocity, Time, ThrustToWeight, fallback.
        // -----------------------------------------------------------------
        const Scalar v_mag = std::abs(v_along_tube_);
        bool primary_fired = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ChamberPressure: {
                const Scalar p_now =
                    (cfg_.launch_mode == LaunchMode::Hot)
                        ? current_chamber_pressure_Pa()
                        : current_eject_pressure_Pa();
                primary_fired = (p_now >= cfg_.trigger.threshold);
                break;
            }
            case TriggerKind::ExitVelocity:
                primary_fired = (v_mag >= cfg_.trigger.threshold);
                break;
            case TriggerKind::Time:
                primary_fired = (t_s >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ThrustToWeight: {
                const Scalar thrust =
                    (std::isfinite(state.thrust_N) && state.thrust_N > 0.0)
                        ? state.thrust_N : 0.0;
                const Scalar tw =
                    (state.mass_kg > 0.0)
                        ? thrust / (state.mass_kg * cfg_.gravity_m_s2)
                        : 0.0;
                primary_fired = (tw >= cfg_.trigger.threshold);
                break;
            }
            case TriggerKind::ExternalCommand:
                // Not auto-fired by launcher. Reserved for RSO command path.
                break;
        }

        const bool fallback_fired =
            (cfg_.trigger.fallback_time_s > 0.0) &&
            (t_s >= cfg_.trigger.fallback_time_s);

        if (primary_fired || fallback_fired) {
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
    // Phase 2 — Releasing (Cold mode only). Free-fall above canister.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        const Vector3 g_ned(0.0, 0.0, cfg_.gravity_m_s2);  // +Z down

        free_fall_vel_ned_ += g_ned * dt_s;
        free_fall_pos_ned_ += free_fall_vel_ned_ * dt_s;

        // Altitude above canister exit = projection along -canister_axis
        // (the canister axis points UP for vertical VLS, which is -Z in
        // NED, so the rocket's "altitude above exit" is the displacement
        // along the canister axis from the exit position).
        const Vector3 displacement = free_fall_pos_ned_ - canister_exit_pos_ned_;
        altitude_above_canister_ = displacement.dot(canister_axis_ned_);

        // Apply free-fall state.
        state.pos_ned = free_fall_pos_ned_;
        state.vel_ned = free_fall_vel_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        const Scalar v_mag = free_fall_vel_ned_.norm();

        bool primary_fired = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ExitVelocity:
                primary_fired = (v_mag >= cfg_.trigger.threshold);
                break;
            case TriggerKind::Time:
                primary_fired = (status_.t_in_phase_s >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ThrustToWeight: {
                const Scalar thrust =
                    (std::isfinite(state.thrust_N) && state.thrust_N > 0.0)
                        ? state.thrust_N : 0.0;
                const Scalar tw =
                    (state.mass_kg > 0.0)
                        ? thrust / (state.mass_kg * cfg_.gravity_m_s2)
                        : 0.0;
                primary_fired = (tw >= cfg_.trigger.threshold);
                break;
            }
            case TriggerKind::ChamberPressure:
            case TriggerKind::ExternalCommand:
                // Not applicable in Releasing phase.
                break;
        }

        const bool fallback_fired =
            (cfg_.trigger.fallback_time_s > 0.0) &&
            (t_s >= cfg_.trigger.fallback_time_s);
        const bool ignition_alt_reached =
            (altitude_above_canister_ >= cfg_.main_ignition_altitude_m);

        if (primary_fired || fallback_fired || ignition_alt_reached) {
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

ReleaseEvent CanisterVlsLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;

    if (!released_) return evt;

    // Tip-off pitch rate (Carlucci §10.4 form, same as Rail/Tube/SoftTube).
    // VLS tip-off is small (τ ≈ 5 ms) because the canister provides tight
    // axial guidance.
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(canister_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = cfg_.gravity_m_s2 * sin_angle;
    const Scalar omega_pitch = g_perp * cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
