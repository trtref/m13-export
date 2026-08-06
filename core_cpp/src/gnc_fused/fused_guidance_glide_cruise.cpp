/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_glide_cruise.cpp — FRG terminal glide-cruise
// (v4 control_altitude clone + homing_phase gate). See the header for the
// provenance + the declared simplifications (Rule #34/#36).

#include "jihad/gnc_fused/fused_guidance_glide_cruise.hpp"

#include "jihad/math/quaternion.hpp"

#include <cmath>

namespace jihad::gnc_fused {

namespace {
constexpr jihad::Scalar kG = 9.80665;  // m/s²

jihad::Scalar clampv(jihad::Scalar x, jihad::Scalar lim) noexcept {
    if (x > lim) return lim;
    if (x < -lim) return -lim;
    return x;
}
}  // namespace

namespace {

// v4 applies the q-scheduled clamp from the rising/falling page that covers the
// live q̄ (GUIDANCE.cpp:684-693). No covering band ⇒ no inner clamp.
jihad::Scalar inner_limit_g(const FrgGlideCruiseLimitEnvelope& envelope,
                            jihad::Scalar qbar_pa, bool falling_q) noexcept {
    const std::vector<FrgGlideCruiseLimitBand>& page =
        falling_q ? envelope.falling_q : envelope.rising_q;
    for (const FrgGlideCruiseLimitBand& band : page) {
        if (!band.covers(qbar_pa)) continue;
        if (band.limit_g.num.empty()) return jihad::Scalar{0};
        const jihad::Scalar value =
            band.limit_g.eval(qbar_pa, envelope.q_floor_pa);
        return (std::isfinite(value) && value > jihad::Scalar{0})
                   ? value
                   : jihad::Scalar{0};
    }
    return jihad::Scalar{0};
}

}  // namespace

FrgGuidanceCmd frg_glide_cruise_stage(const FrgGlideCruiseConfig& cfg,
                                      const jihad::gnc::NavState& nav,
                                      jihad::Scalar qbar_pa,
                                      bool falling_q) noexcept {
    FrgGuidanceCmd cmd;  // {0, 0}
    if (!cfg.active()) return cmd;  // INACTIVE ⇒ neutral (Rule #20)

    // Altitude + climb rate (NED, down positive ⇒ up = negation).
    const jihad::Scalar h = -nav.pos_ned(2);        // current altitude (m)
    const jihad::Scalar h_dot = -nav.vel_ned(2);    // climb rate (m/s, up +)
    const jihad::Scalar vn = nav.vel_ned(0);
    const jihad::Scalar ve = nav.vel_ned(1);
    const jihad::Scalar vxy = std::sqrt(vn * vn + ve * ve);  // horizontal speed
    const jihad::Scalar gama = std::atan2(h_dot, vxy);       // flight-path angle

    // Gravity feed-forward reference. The generic default keeps cos(γ); the
    // recovered source projects through the BODY pitch attitude instead.
    jihad::Scalar grav = std::cos(gama);
    if (cfg.gravity_reference ==
        FrgGlideGravityReference::BodyAttitudeProjection) {
        const jihad::math::EulerRPY euler =
            jihad::math::quaternion_to_euler(jihad::Vector4(nav.quat));
        grav = std::cos(euler.pitch);
    }
    // v4 normalises the feed-forward by AGRAV together with the rate term.
    if (cfg.gravity_normalized_by_g) grav /= kG;

    // v4 swaps the outer scale on the low-q page once the terminal pressure
    // peak has latched (`q < 10 && flg_q`).
    jihad::Scalar scale = cfg.outer_scale;
    if (falling_q && cfg.low_q_outer_scale > jihad::Scalar{0} &&
        cfg.low_q_qbar_pa > jihad::Scalar{0} &&
        qbar_pa < cfg.low_q_qbar_pa) {
        scale = cfg.low_q_outer_scale;
    }

    // Cascade-P altitude hold (v4 control_altitude): altitude error → desired
    // climb rate, then climb-rate error → load-factor increment. The gravity
    // feed-forward carries the term that holds level flight (Rule #108 g-
    // convention, consistent with ac_pitch + the Azb/Ayb load factor).
    const jihad::Scalar eh = cfg.k_alt * (cfg.cruise_altitude_m - h);  // climb-rate cmd
    jihad::Scalar n_cmd =
        scale * (grav + cfg.k_alt_rate * (eh - h_dot) / kG);  // load factor (g)

    // v4 order: q-scheduled clamp, THEN the fixed cap, THEN the post-scale.
    if (!cfg.inner_limit.empty()) {
        const jihad::Scalar inner =
            inner_limit_g(cfg.inner_limit, qbar_pa, falling_q);
        if (inner > jihad::Scalar{0}) n_cmd = clampv(n_cmd, inner);
    }
    n_cmd = clampv(n_cmd, cfg.accel_limit_g) * cfg.post_clamp_scale;

    cmd.du_pitch = n_cmd;  // g command (same domain as ac_pitch)
    cmd.du_yaw = jihad::Scalar{0};
    return cmd;
}

bool frg_glide_should_home(
    const FrgGlideCruiseConfig& cfg, FrgGlideCruiseState& st,
    const jihad::gnc::NavState& nav,
    const std::optional<jihad::gnc::TargetState>& target) noexcept {
    if (st.homing) return true;      // v4 homing_phase is one-way ⇒ latched
    if (!cfg.active()) return true;  // no glide authored ⇒ PN immediately

    // Active glide but no usable target ⇒ cannot cruise toward a point ⇒ home.
    if (!target.has_value() || !target->has_pos_ned_launch) {
        st.homing = true;
        st.homing_entry_t = nav.t;
        return true;
    }

    if (!st.entry_position_initialized) {
        st.entry_position_initialized = true;
        st.entry_north_m = nav.pos_ned(0);
        st.entry_east_m = nav.pos_ned(1);
    }

    // Slant range to the target (v4 homing_phase cond2 dominant term).
    const jihad::Scalar dN = target->pos_ned_launch(0) - nav.pos_ned(0);
    const jihad::Scalar dE = target->pos_ned_launch(1) - nav.pos_ned(1);
    const jihad::Scalar dD = target->pos_ned_launch(2) - nav.pos_ned(2);
    const jihad::Scalar slant = std::sqrt(dN * dN + dE * dE + dD * dD);

    const jihad::Scalar speed = nav.vel_ned.norm();
    const jihad::Scalar tgo =
        speed > jihad::Scalar{1e-6} ? std::fabs(slant / speed)
                                    : jihad::Scalar{1e9};
    const jihad::Scalar traveled = std::hypot(
        nav.pos_ned(0) - st.entry_north_m,
        nav.pos_ned(1) - st.entry_east_m);
    const bool range_gate =
        slant < cfg.homing_range_scale * cfg.homing_range_m &&
        (!(cfg.homing_range_max_tgo_s > jihad::Scalar{0}) ||
         tgo <= cfg.homing_range_max_tgo_s);
    const bool traveled_gate =
        cfg.traveled_range_gate_m > jihad::Scalar{0} &&
        traveled > cfg.traveled_range_gate_m &&
        (!(cfg.traveled_range_max_tgo_s > jihad::Scalar{0}) ||
         tgo <= cfg.traveled_range_max_tgo_s);
    const bool speed_gate = cfg.speed_gate_mps > jihad::Scalar{0} &&
                            speed < cfg.speed_gate_mps;

    if (range_gate || traveled_gate || speed_gate) {
        st.homing = true;             // latch the hand-off (v4 homing_phase = 1)
        st.homing_entry_t = nav.t;    // v4 tt (blend start)
        return true;
    }
    return false;  // keep gliding (altitude-hold cruise)
}

}  // namespace jihad::gnc_fused
