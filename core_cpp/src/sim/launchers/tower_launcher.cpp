// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/tower_launcher.cpp — Launch Tower
// (R7.21.10, archetype #8 of 10) — second DAL-A launcher; first
// archetype with multi-engine count + combined trigger AND-logic.
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-TOWER-001 SR-LAUNCH-IFACE-001

#include "jihad/sim/launchers/tower_launcher.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <string>

#include "jihad/common/assert.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::sim::launchers {

namespace {

constexpr Scalar kPi = 3.141592653589793238462643383279502884;

void validate_config(const TowerLauncher::Config& cfg) {
    JIHAD_ASSERT(std::isfinite(cfg.tower_height_m));
    JIHAD_ASSERT(cfg.tower_height_m >= 10.0);
    JIHAD_ASSERT(cfg.tower_height_m <= 200.0);
    JIHAD_ASSERT(std::isfinite(cfg.bore_diameter_m));
    JIHAD_ASSERT(cfg.bore_diameter_m >= 0.1);
    JIHAD_ASSERT(cfg.bore_diameter_m <= 3.0);
    JIHAD_ASSERT(std::isfinite(cfg.tip_off_time_constant_s));
    JIHAD_ASSERT(cfg.tip_off_time_constant_s >= 0.0);
    JIHAD_ASSERT(cfg.tip_off_time_constant_s <= 1.0);

    JIHAD_ASSERT(cfg.num_engines >= 1);
    JIHAD_ASSERT(cfg.num_engines <= 33);

    JIHAD_ASSERT(std::isfinite(cfg.pre_ignition_align_time_s));
    JIHAD_ASSERT(cfg.pre_ignition_align_time_s >= 0.0);
    JIHAD_ASSERT(cfg.pre_ignition_align_time_s <= 600.0);

    JIHAD_ASSERT(std::isfinite(cfg.chamber_pressure_per_engine_peak_Pa));
    JIHAD_ASSERT(cfg.chamber_pressure_per_engine_peak_Pa >= 1.0e6);
    JIHAD_ASSERT(cfg.chamber_pressure_per_engine_peak_Pa <= 3.0e7);
    JIHAD_ASSERT(std::isfinite(cfg.chamber_burn_time_s));
    JIHAD_ASSERT(cfg.chamber_burn_time_s >= 0.0);
    JIHAD_ASSERT(cfg.chamber_burn_time_s <= 600.0);
    JIHAD_ASSERT(std::isfinite(cfg.t_w_release_threshold));
    JIHAD_ASSERT(cfg.t_w_release_threshold >= 0.5);
    JIHAD_ASSERT(cfg.t_w_release_threshold <= 5.0);

    JIHAD_ASSERT(std::isfinite(cfg.swing_arm_retraction_time_s));
    JIHAD_ASSERT(cfg.swing_arm_retraction_time_s >= 0.0);
    JIHAD_ASSERT(cfg.swing_arm_retraction_time_s <= 30.0);
    JIHAD_ASSERT(std::isfinite(cfg.swing_arm_eccentric_offset_m));
    JIHAD_ASSERT(cfg.swing_arm_eccentric_offset_m >= 0.0);
    JIHAD_ASSERT(cfg.swing_arm_eccentric_offset_m <= 1.0);

    JIHAD_ASSERT(std::isfinite(cfg.gravity_m_s2));
    JIHAD_ASSERT(cfg.gravity_m_s2 > 0.0);
    JIHAD_ASSERT(cfg.gravity_m_s2 <= 20.0);

    JIHAD_ASSERT(std::isfinite(cfg.trigger.threshold));
    JIHAD_ASSERT(std::isfinite(cfg.trigger.fallback_time_s));
    JIHAD_ASSERT(cfg.trigger.fallback_time_s >= 0.0);
    JIHAD_ASSERT(cfg.trigger.fallback_time_s <= 60.0);
}

}  // namespace

TowerLauncher::TowerLauncher() : TowerLauncher(Config{}) {}

TowerLauncher::TowerLauncher(const Config& cfg) : cfg_(cfg) {
    validate_config(cfg_);
}

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
TowerLauncher::TowerLauncher(const nlohmann::json& cfg)
    : TowerLauncher(parse_config(cfg)) {}

TowerLauncher::Config TowerLauncher::parse_config(const nlohmann::json& cfg) {
    Config c;
    if (!cfg.is_object()) return c;

    auto get_or = [&cfg](const char* key, Scalar fallback) -> Scalar {
        auto it = cfg.find(key);
        if (it == cfg.end() || it->is_null()) return fallback;
        if (it->is_number()) return it->get<Scalar>();
        return std::numeric_limits<Scalar>::quiet_NaN();
    };

    c.tower_height_m = get_or("tower_height_m", c.tower_height_m);
    c.bore_diameter_m = get_or("bore_diameter_m", c.bore_diameter_m);
    c.tip_off_time_constant_s =
        get_or("tip_off_time_constant_s", c.tip_off_time_constant_s);

    {
        auto it = cfg.find("num_engines");
        if (it != cfg.end() && it->is_number_integer()) {
            c.num_engines = it->get<int>();
        }
    }

    c.pre_ignition_align_time_s =
        get_or("pre_ignition_align_time_s", c.pre_ignition_align_time_s);
    c.chamber_pressure_per_engine_peak_Pa = get_or(
        "chamber_pressure_per_engine_peak_Pa",
        c.chamber_pressure_per_engine_peak_Pa);
    c.chamber_burn_time_s = get_or("chamber_burn_time_s", c.chamber_burn_time_s);
    c.t_w_release_threshold =
        get_or("t_w_release_threshold", c.t_w_release_threshold);
    c.swing_arm_retraction_time_s =
        get_or("swing_arm_retraction_time_s", c.swing_arm_retraction_time_s);
    c.swing_arm_eccentric_offset_m =
        get_or("swing_arm_eccentric_offset_m", c.swing_arm_eccentric_offset_m);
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

void TowerLauncher::initialize(const Vector3& site_pos_ned,
                                const Vector4& site_orient_quat) {
    JIHAD_ASSERT(site_pos_ned.allFinite());
    JIHAD_ASSERT(site_orient_quat.allFinite());

    site_pos_ned_ = site_pos_ned;
    site_orient_quat_ = site_orient_quat;

    // Tower axis = body-X axis in world. For a vertical tower with
    // site_orient_quat encoding "rocket-pointing-up", body-X = first
    // column of R(site_orient_quat) → vertical up in NED is (0, 0, -1).
    const Matrix3 R = ::jihad::math::quaternion_to_rotation_matrix(
        site_orient_quat);
    tower_axis_ned_ = R.col(0);
    const Scalar n = tower_axis_ned_.norm();
    JIHAD_ASSERT(n > 1e-10);
    tower_axis_ned_ /= n;

    status_ = LauncherStatus{};
    status_.phase = LifecyclePhase::Attached;
    status_.t_phase_start_s = 0.0;
    status_.t_in_phase_s = 0.0;
    status_.is_attached = true;
    status_.is_releasing = false;

    external_go_ = false;
    v_vertical_ = 0.0;
    dist_above_pad_ = 0.0;
    released_ = false;
    release_time_s_ = 0.0;
    ignition_start_time_s_ = 0.0;
}

void TowerLauncher::set_external_command(bool go) noexcept {
    if (status_.phase == LifecyclePhase::Attached) {
        external_go_ = go;
    }
}

Scalar TowerLauncher::bore_area_m2() const noexcept {
    const Scalar D = cfg_.bore_diameter_m;
    return 0.25 * kPi * D * D;
}

Scalar TowerLauncher::combined_chamber_pressure_Pa() const noexcept {
    if (released_) return 0.0;
    if (status_.phase != LifecyclePhase::Ignition &&
        status_.phase != LifecyclePhase::Releasing) {
        return 0.0;
    }
    if (status_.t_in_phase_s >= cfg_.chamber_burn_time_s &&
        status_.phase == LifecyclePhase::Ignition) {
        return 0.0;
    }
    // Combined pressure across all engines (simple sum model — each
    // engine contributes its peak pressure once lit).
    return cfg_.num_engines * cfg_.chamber_pressure_per_engine_peak_Pa;
}

Scalar TowerLauncher::total_thrust_N() const noexcept {
    return combined_chamber_pressure_Pa() * bore_area_m2();
}

Scalar TowerLauncher::current_t_w_ratio(Scalar mass_kg) const noexcept {
    if (!std::isfinite(mass_kg) || mass_kg <= 0.0) return 0.0;
    return total_thrust_N() / (mass_kg * cfg_.gravity_m_s2);
}

Scalar TowerLauncher::swing_arm_retraction_progress() const noexcept {
    if (status_.phase != LifecyclePhase::Releasing) {
        return released_ ? 1.0 : 0.0;
    }
    if (cfg_.swing_arm_retraction_time_s <= 0.0) return 1.0;
    return std::min<Scalar>(
        1.0, status_.t_in_phase_s / cfg_.swing_arm_retraction_time_s);
}

bool TowerLauncher::step(Scalar t_s, Scalar dt_s, ConstrainedState& state) {
    if (released_) return false;

    JIHAD_ASSERT(std::isfinite(t_s));
    JIHAD_ASSERT(std::isfinite(dt_s));
    JIHAD_ASSERT(dt_s > 0.0);

    const bool mass_ok = std::isfinite(state.mass_kg) && state.mass_kg > 0.0;
    if (!mass_ok) {
        state.pos_ned = site_pos_ned_ + dist_above_pad_ * tower_axis_ned_;
        state.vel_ned = Vector3::Zero();
        state.omega_body = Vector3::Zero();
        state.quat = site_orient_quat_;
        return true;
    }

    // External thrust hint deliberately ignored — Tower owns its own
    // multi-engine pressure model. Same contract as Silo + TEL + cold-
    // launch family.
    (void)state.thrust_N;

    status_.t_in_phase_s = t_s - status_.t_phase_start_s;

    const bool fallback_fired =
        (cfg_.trigger.fallback_time_s > 0.0) &&
        (t_s - ignition_start_time_s_ >= cfg_.trigger.fallback_time_s) &&
        (status_.phase == LifecyclePhase::Ignition);

    // -------------------------------------------------------------------
    // Attached — LCC GO order required.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Attached) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        bool authority_granted = external_go_;
        if (cfg_.trigger.kind == TriggerKind::Time) {
            authority_granted = authority_granted ||
                                (t_s >= cfg_.trigger.threshold);
        }

        if (authority_granted) {
            status_.phase = LifecyclePhase::Aligned;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Aligned — pre-ignition checks + INS settling. Rocket stationary
    // on the pad, hold-down clamps still engaged, engines off.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Aligned) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        if (status_.t_in_phase_s >= cfg_.pre_ignition_align_time_s) {
            status_.phase = LifecyclePhase::Ignition;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            ignition_start_time_s_ = t_s;
        }
        return true;
    }

    // -------------------------------------------------------------------
    // Ignition — engines lit, chamber pressure building, hold-down
    // clamps STILL ENGAGED. Rocket does not move. Release requires
    // chamber_pressure >= trigger.threshold AND T/W >= t_w_threshold.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Ignition) {
        state.pos_ned = site_pos_ned_;
        state.vel_ned = Vector3::Zero();
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        const Scalar p_combined = combined_chamber_pressure_Pa();
        const Scalar tw_ratio = current_t_w_ratio(state.mass_kg);

        // Combined trigger: ChamberPressure AND T/W.
        const bool chamber_ok = (p_combined >= cfg_.trigger.threshold);
        const bool tw_ok = (tw_ratio >= cfg_.t_w_release_threshold);

        if (chamber_ok && tw_ok) {
            status_.phase = LifecyclePhase::Releasing;
            status_.t_phase_start_s = t_s;
            status_.t_in_phase_s = 0.0;
            status_.is_releasing = true;
            return true;
        }

        if (fallback_fired) {
            // Auto-abort: skip directly to Free.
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
    // Releasing — hold-down clamps disengaged, swing-arms retracting,
    // rocket starts to accelerate upward under engine thrust + gravity.
    // Transitions to Free when dist_above_pad ≥ tower_height_m.
    // -------------------------------------------------------------------
    if (status_.phase == LifecyclePhase::Releasing) {
        const Vector3 down_ned(0.0, 0.0, 1.0);
        const Scalar cos_angle = down_ned.dot(tower_axis_ned_);
        const Scalar p_combined = combined_chamber_pressure_Pa();
        const Scalar F_thrust = p_combined * bore_area_m2();
        const Scalar F_gravity_along =
            state.mass_kg * cfg_.gravity_m_s2 * cos_angle;

        const Scalar F_net = F_thrust + F_gravity_along;
        const Scalar accel_along = F_net / state.mass_kg;

        v_vertical_ += accel_along * dt_s;
        if (v_vertical_ < 0.0) v_vertical_ = 0.0;
        dist_above_pad_ += v_vertical_ * dt_s;

        state.pos_ned = site_pos_ned_ + dist_above_pad_ * tower_axis_ned_;
        state.vel_ned = v_vertical_ * tower_axis_ned_;
        state.quat = site_orient_quat_;
        state.omega_body = Vector3::Zero();

        if (dist_above_pad_ >= cfg_.tower_height_m) {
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

ReleaseEvent TowerLauncher::compute_release_event() const {
    ReleaseEvent evt{};
    evt.release_time_s = release_time_s_;
    if (!released_) return evt;

    // Tip-off contribution 1: gravity asymmetry (same as Rail/Tube/TEL).
    const Vector3 down_ned(0.0, 0.0, 1.0);
    const Scalar cos_angle = down_ned.dot(tower_axis_ned_);
    const Scalar sin_angle =
        std::sqrt(std::max(0.0, 1.0 - cos_angle * cos_angle));
    const Scalar g_perp = cfg_.gravity_m_s2 * sin_angle;
    const Scalar omega_gravity = g_perp * cfg_.tip_off_time_constant_s;

    // Tip-off contribution 2: swing-arm eccentric offset. The swing-arm
    // retraction creates an eccentric impulse during Releasing — the
    // arm contacts the rocket at an offset `swing_arm_eccentric_offset_m`
    // from the centerline, producing a moment as it retracts. For a
    // perfectly-vertical tower this is the dominant contribution.
    //
    // Approximate: ω_swing = swing_arm_eccentric_offset / tower_height ×
    //                       (1 / tip_off_time_constant_s)
    // This captures the "moment arm × dt^-1" structure documented in
    // SpaceX Falcon 9 user guide §3.2.
    const Scalar omega_swing =
        cfg_.swing_arm_eccentric_offset_m / cfg_.tower_height_m *
        cfg_.tip_off_time_constant_s;

    evt.tip_off_omega_body = Vector3(0.0, omega_gravity + omega_swing, 0.0);
    evt.exit_velocity_error = Vector3::Zero();
    return evt;
}

}  // namespace jihad::sim::launchers
