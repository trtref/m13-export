// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/soft_launch_tube_launcher.cpp — Soft-launch tube
// (R7.21.6, archetype #4 of 10) — three-phase implementation:
//   eject (1-DOF in tube) → free-fall (3D ballistic) → main ignition.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-SOFTTUBE-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/soft_launch_tube_launcher.hpp"

#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;

// PHYSICAL_ENVELOPE bounds (Rule #32). See PHYSICAL_ENVELOPE.yaml::
// launcher-soft-tube-* (J-R7.21.6 entries).
void validate_config(const SoftLaunchTubeLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.tube_length_m));
    JIHAD_ASSERT(cfg.tube_length_m >= 0.3);
    JIHAD_ASSERT(cfg.tube_length_m <= 5.0);
    JIHAD_ASSERT(std::isfinite(cfg.tube_inner_diameter_m));
    JIHAD_ASSERT(cfg.tube_inner_diameter_m >= 0.04);
    JIHAD_ASSERT(cfg.tube_inner_diameter_m <= 0.30);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.eject_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.eject_pressure_peak_Pa <= 1.0e7);  // 10 MPa low-pressure
    JIHAD_ASSERT(std::isfinite(cfg.eject_burn_time_s));
    JIHAD_ASSERT(cfg.eject_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.eject_burn_time_s <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.main_ignition_distance_m));
    JIHAD_ASSERT(cfg.main_ignition_distance_m >= 0.0);
    JIHAD_ASSERT(cfg.main_ignition_distance_m <= 50.0);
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

}  // namespace

SoftLaunchTubeLauncher::SoftLaunchTubeLauncher()
    : SoftLaunchTubeLauncher(Config{}) {}

SoftLaunchTubeLauncher::SoftLaunchTubeLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
SoftLaunchTubeLauncher::SoftLaunchTubeLauncher(const nlohmann::json& cfg)
    : SoftLaunchTubeLauncher(parse_config(cfg)) {}

SoftLaunchTubeLauncher::Config SoftLaunchTubeLauncher::parse_config(
    const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    c.tube_length_m = get_or("tube_length_m", c.tube_length_m);
    c.tube_inner_diameter_m =
        get_or("tube_inner_diameter_m", c.tube_inner_diameter_m);
    c.tube_friction_coefficient =
        get_or("tube_friction_coefficient", c.tube_friction_coefficient);
    c.eject_pressure_peak_Pa =
        get_or("eject_pressure_peak_Pa", c.eject_pressure_peak_Pa);
    c.eject_burn_time_s =
        get_or("eject_burn_time_s", c.eject_burn_time_s);
    c.main_ignition_distance_m =
        get_or("main_ignition_distance_m", c.main_ignition_distance_m);
    c.gravity_m_s2 = get_or("gravity_m_s2", c.gravity_m_s2);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);

    auto trig_it = cfg.find("trigger");
    if (trig_it != cfg.end() && trig_it->is_object()) {
        auto kind_it = trig_it->find("kind");
        if (kind_it != trig_it->end() && kind_it->is_string()) {
            const std::string kind = kind_it->get<std::string>();
            if (kind == "exit_velocity") c.trigger.kind = TriggerKind::ExitVelocity;
            else if (kind == "time") c.trigger.kind = TriggerKind::Time;
            else if (kind == "thrust_to_weight") c.trigger.kind = TriggerKind::ThrustToWeight;
            // ChamberPressure / ExternalCommand silently ignored — not
            // SoftTube triggers (gas pulse is too brief, no RSO command path).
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

void SoftLaunchTubeLauncher::initialize(const Vector3& site_pos_ned,
                                       const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    const Matrix3 R = ::jihad::math::quaternion_to_rotation_matrix(
        site_orient_quat);
    tube_axis_ned_ = R.col(0);
    const Scalar norm = tube_axis_ned_.norm();
    JIHAD_ASSERT(norm > 1e-10);
    tube_axis_ned_ /= norm;

    status_ = LauncherStatus{};
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;

    v_along_tube_ = 0.0;
    dist_along_tube_ = 0.0;
    free_fall_pos_ned_ = Vector3::Zero();
    free_fall_vel_ned_ = Vector3::Zero();
    tube_exit_pos_ned_ = Vector3::Zero();
    dist_after_exit_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
}

Scalar SoftLaunchTubeLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.tube_inner_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar SoftLaunchTubeLauncher::current_eject_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition) return 0.0;
    if (status_.t_in_phase_s >= cfg_.eject_burn_time_s) return 0.0;
    return cfg_.eject_pressure_peak_Pa;
}

bool SoftLaunchTubeLauncher::step(Scalar t_s, Scalar dt_s,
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
            state.pos_ned = site_pos_ned_ + dist_along_tube_ * tube_axis_ned_;
            state.vel_ned = Vector3::Zero();
        }
        state.omega_body = Vector3::Zero();
        state.quat = site_orient_quat_;
        return true;
    }

    // External thrust hint is *intentionally ignored* for SoftLaunchTube —
    // by contract, the simulator must not apply main-motor thrust until the
    // launcher returns false (Free phase). Eject-motor thrust is modelled
    // via the chamber-gas pressure pulse below.
    (void)state.thrust_N;

    // -------------------------------------------------------------------
    // First entry: Attached → Ignition (eject motor lit).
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

    if (status_.phase == LifecyclePhase::Ignition) {
        // -----------------------------------------------------------------
        // Phase 1 — Eject (1-DOF in tube). Same pressure-driven dynamics as
        // TubeLauncher but without external thrust (cold launch).
        // -----------------------------------------------------------------
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(tube_axis_ned_);
        const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
        const Scalar sin_angle = std::sqrt(sin_angle_sq);

        const Scalar p_now = current_eject_pressure_Pa();
        const Scalar F_pressure = p_now * bore_area_m2();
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

        // Apply 1-DOF constraint to ConstrainedState.
        state.pos_ned = site_pos_ned_ + dist_along_tube_ * tube_axis_ned_;
        state.vel_ned = v_along_tube_ * tube_axis_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        // Tube exit → transition to Releasing (free fall).
        if (dist_along_tube_ >= cfg_.tube_length_m) {
            tube_exit_pos_ned_ = state.pos_ned;
            free_fall_pos_ned_ = state.pos_ned;
            free_fall_vel_ned_ = state.vel_ned;
            dist_after_exit_ = 0.0;
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_attached = true;
            status_.is_releasing = true;
            return true;  // continue stepping in Releasing next tick
        }

        // Fallback timer applies even in Ignition — defensive shutoff.
        const Scalar t_total = t_s;  // since first step was at t_phase_start
        const bool fallback_fired =
            (cfg_.trigger.fallback_time_s > 0.0) &&
            (t_total >= cfg_.trigger.fallback_time_s);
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

    if (status_.phase == LifecyclePhase::Releasing) {
        // -----------------------------------------------------------------
        // Phase 2 — Free fall (3D ballistic). Gravity-only; attitude locked.
        // Use semi-implicit Euler so the launcher's integrator is bit-exact
        // with TubeLauncher's eject-phase pattern (same step-update order).
        // -----------------------------------------------------------------
        const Vector3 g_ned(0.0, 0.0, cfg_.gravity_m_s2);  // +Z down

        free_fall_vel_ned_ += g_ned * dt_s;
        free_fall_pos_ned_ += free_fall_vel_ned_ * dt_s;

        const Vector3 displacement = free_fall_pos_ned_ - tube_exit_pos_ned_;
        dist_after_exit_ = displacement.norm();

        // Apply free-fall state.
        state.pos_ned = free_fall_pos_ned_;
        state.vel_ned = free_fall_vel_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        const Scalar v_mag = free_fall_vel_ned_.norm();

        // -----------------------------------------------------------------
        // Release evaluation — three independent fire conditions:
        //   1. Geometric: dist_after_exit ≥ main_ignition_distance_m
        //      (the canonical SoftLaunchTube trigger — Javelin's safety).
        //   2. Configured ReleaseTrigger primary.
        //   3. Fallback timeout (always honoured).
        // -----------------------------------------------------------------
        bool primary_fired = false;
        switch (cfg_.trigger.kind) {
            case TriggerKind::ExitVelocity:
                primary_fired = (v_mag >= cfg_.trigger.threshold);
                break;
            case TriggerKind::Time:
                // Time relative to phase start (Releasing start), to keep
                // the threshold bounded by the free-fall coast duration.
                primary_fired = (status_.t_in_phase_s >= cfg_.trigger.threshold);
                break;
            case TriggerKind::ThrustToWeight: {
                // SoftLaunchTube has no live thrust during Releasing — but
                // a ThrustToWeight trigger can be configured to wait until
                // the simulator-supplied thrust hint exceeds threshold (e.g.
                // when the dynamics layer pre-stages main-motor ignition).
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
                // Not SoftTube triggers.
                break;
        }

        const bool fallback_fired =
            (cfg_.trigger.fallback_time_s > 0.0) &&
            (t_s >= cfg_.trigger.fallback_time_s);
        const bool ignition_dist_reached =
            (dist_after_exit_ >= cfg_.main_ignition_distance_m);

        if (primary_fired || fallback_fired || ignition_dist_reached) {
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

ReleaseEvent SoftLaunchTubeLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;

    if (!released_) return evt;

    // Tip-off pitch rate: same Carlucci §10.4 form. Default τ is smaller
    // for SoftLaunchTube because by the time the rocket reaches main
    // ignition it's already several metres from the launcher — geometric
    // tip-off is essentially zero. The remaining τ accounts for residual
    // attitude perturbation from the eject motor's asymmetric thrust.
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(tube_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = cfg_.gravity_m_s2 * sin_angle;
    const Scalar omega_pitch = g_perp * cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
