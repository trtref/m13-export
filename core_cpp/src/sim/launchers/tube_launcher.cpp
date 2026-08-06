// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/tube_launcher.cpp — Tube launcher implementation
// (R7.21.5, archetype #3 of 10).
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-TUBE-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/tube_launcher.hpp"

#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;

// PHYSICAL_ENVELOPE bounds (Rule #32). These mirror the SchemaSpec field
// constraints in `py_glue/m13_py/server/schemas.py::TubeLauncherParams` —
// see PHYSICAL_ENVELOPE.yaml::launcher-tube-* (J-R7.21.5 entries).
void validate_config(const TubeLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.tube_length_m));
    JIHAD_ASSERT(cfg.tube_length_m >= 0.3);
    JIHAD_ASSERT(cfg.tube_length_m <= 25.0);
    JIHAD_ASSERT(std::isfinite(cfg.tube_inner_diameter_m));
    // 0.04 m lower bound covers RPG-7 (40 mm bore, smallest tactical
    // tube system in widespread service). The original plan §schema said
    // 0.05; J-R7.21.5 implementation revises down so the published
    // RPG-7 anchor (Russian export brochure 117 m/s muzzle) fits.
    JIHAD_ASSERT(cfg.tube_inner_diameter_m >= 0.04);
    JIHAD_ASSERT(cfg.tube_inner_diameter_m <= 2.5);
    JIHAD_ASSERT(std::isfinite(cfg.tube_friction_coefficient));
    JIHAD_ASSERT(cfg.tube_friction_coefficient >= 0.0);
    JIHAD_ASSERT(cfg.tube_friction_coefficient <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.barrel_pressure_peak_Pa));
    JIHAD_ASSERT(cfg.barrel_pressure_peak_Pa >= 0.0);
    JIHAD_ASSERT(cfg.barrel_pressure_peak_Pa <= 5.0e7);
    JIHAD_ASSERT(std::isfinite(cfg.barrel_burn_time_s));
    JIHAD_ASSERT(cfg.barrel_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.barrel_burn_time_s <= 10.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);
    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

}  // namespace

TubeLauncher::TubeLauncher() : TubeLauncher(Config{}) {}

TubeLauncher::TubeLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
TubeLauncher::TubeLauncher(const nlohmann::json& cfg)
    : TubeLauncher(parse_config(cfg)) {}

TubeLauncher::Config TubeLauncher::parse_config(const nlohmann::json& cfg) {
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
    c.barrel_pressure_peak_Pa =
        get_or("barrel_pressure_peak_Pa", c.barrel_pressure_peak_Pa);
    c.barrel_burn_time_s =
        get_or("barrel_burn_time_s", c.barrel_burn_time_s);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);

    auto trig_it = cfg.find("trigger");
    if (trig_it != cfg.end() && trig_it->is_object()) {
        auto kind_it = trig_it->find("kind");
        if (kind_it != trig_it->end() && kind_it->is_string()) {
            const std::string kind = kind_it->get<std::string>();
            if (kind == "time") c.trigger.kind = TriggerKind::Time;
            else if (kind == "exit_velocity") c.trigger.kind = TriggerKind::ExitVelocity;
            else if (kind == "chamber_pressure") c.trigger.kind = TriggerKind::ChamberPressure;
            else if (kind == "thrust_to_weight") c.trigger.kind = TriggerKind::ThrustToWeight;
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

void TubeLauncher::initialize(const Vector3& site_pos_ned,
                              const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    // Tube axis = body-X in NED, identical to the rail axis derivation.
    // The launcher orientation quaternion is fed by the launch site
    // (Page 2.3 elevation + azimuth picker).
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

    v_along_ = 0.0;
    dist_along_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
}

Scalar TubeLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.tube_inner_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar TubeLauncher::current_barrel_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition) return 0.0;
    if (status_.t_in_phase_s >= cfg_.barrel_burn_time_s) return 0.0;
    return cfg_.barrel_pressure_peak_Pa;
}

bool TubeLauncher::step(Scalar t_s, Scalar dt_s, ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        state.pos_ned = site_pos_ned_ + dist_along_ * tube_axis_ned_;
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = site_orient_quat_;
        return true;
    }

    const Scalar thrust_hint =
        (std::isfinite(state.thrust_N) && state.thrust_N > 0.0)
            ? state.thrust_N
            : 0.0;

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
    // 1-DOF tube dynamics. The driving force is the sum of:
    //
    //   F_thrust   = thrust_N (external, used for hot-launch motor inside tube)
    //   F_pressure = p(t) × A_bore   (chamber-gas pulse — rectangular profile
    //                                  for `barrel_burn_time_s`, then 0)
    //   F_gravity  = m*g*(down·n̂)    (sign: negative when tube points up)
    //   F_friction = -μ*N*sign(v)     (Coulomb)
    //   N          = m*g*sin(θ)       (perpendicular weight)
    //
    // Two practical configurations:
    //   * **Cold launch** (RPG-7 boost, mortar): thrust_N=0, p_peak ≠ 0.
    //   * **Hot launch** (Stinger): thrust_N ≠ 0, p_peak ≠ 0 (the small
    //     ignition-shock pulse adds to the running motor thrust).
    //   * **Pressure-only** (degenerate tube, e.g. testing): both can be 0.
    //
    // The user picks the configuration via Config; the dynamics layer is
    // model-agnostic — both terms simply add up.
    // -------------------------------------------------------------------
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(tube_axis_ned_);
    const Scalar sin_angle_sq = std::max(0.0, 1.0 - cos_angle * cos_angle);
    const Scalar sin_angle = std::sqrt(sin_angle_sq);

    const Scalar p_now = current_barrel_pressure_Pa();
    const Scalar F_pressure = p_now * bore_area_m2();
    const Scalar F_thrust_along = thrust_hint + F_pressure;
    const Scalar F_gravity_along = state.mass_kg * g0_ * cos_angle;
    const Scalar normal_force = state.mass_kg * g0_ * sin_angle;

    Scalar F_friction = 0.0;
    if (std::abs(v_along_) > 1e-6) {
        F_friction = -cfg_.tube_friction_coefficient * normal_force *
                     std::copysign(1.0, v_along_);
    }

    const Scalar F_net = F_thrust_along + F_gravity_along + F_friction;
    Scalar accel_along = F_net / state.mass_kg;

    if (v_along_ <= 0.0 && accel_along < 0.0) {
        v_along_ = 0.0;
        accel_along = 0.0;
    }

    // Semi-implicit Euler (matches RailLauncher integrator → bit-exact
    // shared-test reuse).
    v_along_ += accel_along * dt_s;
    if (v_along_ < 0.0) v_along_ = 0.0;
    dist_along_ += v_along_ * dt_s;

    // Apply constraint to ConstrainedState.
    state.pos_ned = site_pos_ned_ + dist_along_ * tube_axis_ned_;
    state.vel_ned = v_along_ * tube_axis_ned_;
    state.quat = site_orient_quat_;
    state.omega_body = Vector3::Zero();

    // -------------------------------------------------------------------
    // Release trigger evaluation. The Tube archetype owns ChamberPressure
    // (which Rail rejected as not-its-business) — when configured, the
    // trigger fires when *current* chamber pressure exceeds the threshold,
    // i.e. it is a *gating* trigger that fires at p > p_threshold rising
    // edge. Useful for "wait until the launch motor reaches full thrust
    // before letting go".
    // -------------------------------------------------------------------
    bool primary_fired = false;
    switch (cfg_.trigger.kind) {
        case TriggerKind::Time:
            primary_fired = (status_.t_in_phase_s >= cfg_.trigger.threshold);
            break;
        case TriggerKind::ExitVelocity:
            primary_fired = (v_along_ >= cfg_.trigger.threshold);
            break;
        case TriggerKind::ChamberPressure:
            primary_fired = (p_now >= cfg_.trigger.threshold);
            break;
        case TriggerKind::ThrustToWeight: {
            const Scalar tw =
                (state.mass_kg > 0.0)
                    ? F_thrust_along / (state.mass_kg * g0_)
                    : 0.0;
            primary_fired = (tw >= cfg_.trigger.threshold);
            break;
        }
        case TriggerKind::ExternalCommand:
            // Tube does not own ExternalCommand — Silo / RSO does.
            break;
    }

    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (status_.t_in_phase_s >= cfg_.trigger.fallback_time_s);
    const bool exit_dist_reached = (dist_along_ >= cfg_.tube_length_m);

    if (primary_fired || fallback_fired || exit_dist_reached) {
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

ReleaseEvent TubeLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;

    if (!released_) return evt;
    if (v_along_ < 1e-6) return evt;

    // Tip-off pitch rate: same Carlucci §10.4 form as RailLauncher, but
    // Tubes typically have smaller τ because the projectile body is in
    // close fit with the tube along its full length (no "free flight on
    // rail" interval). Default 0.02 s vs 0.05 s for rails.
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(tube_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = g0_ * sin_angle;
    const Scalar omega_pitch = g_perp * cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_pitch, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
