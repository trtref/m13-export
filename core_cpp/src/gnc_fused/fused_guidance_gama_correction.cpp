/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_gama_correction.cpp — FRG midcourse
// trajectory-shaping correction (v4 Gama_correction clone). See the header for
// provenance + the honesty note (v4 defined-but-never-called; ships neutral).

#include "jihad/gnc_fused/fused_guidance_gama_correction.hpp"

#include <cmath>

namespace jihad::gnc_fused {

namespace {

// Linear interpolation with end-clamping — mirrors fused_guidance_boost.cpp
// interp_clamped (v4 gains_interpols, PILOT.CPP:1325): below the first / above
// the last breakpoint returns the endpoint value (no extrapolation). Assumes
// ascending `xs`. Kept LOCAL to keep each FRG law TU self-contained (the FRG
// dissimilar-redundancy ethos; the helper is a 15-line leaf, Rule #23 noted).
jihad::Scalar interp_clamped(const std::vector<jihad::Scalar>& xs,
                             const std::vector<jihad::Scalar>& ys,
                             jihad::Scalar x) noexcept {
    const std::size_t n = xs.size();
    if (n == 0 || ys.size() < n) return jihad::Scalar{0};
    if (n == 1 || x <= xs[0]) return ys[0];
    if (x >= xs[n - 1]) return ys[n - 1];
    std::size_t i = 1;
    while (i < n && xs[i] < x) ++i;
    const jihad::Scalar x0 = xs[i - 1];
    const jihad::Scalar x1 = xs[i];
    const jihad::Scalar y0 = ys[i - 1];
    const jihad::Scalar y1 = ys[i];
    const jihad::Scalar dx = x1 - x0;
    if (std::abs(dx) < jihad::Scalar{1e-12}) return y0;  // Rule #12 guard
    return y0 + (y1 - y0) * (x - x0) / dx;
}

}  // namespace

jihad::Scalar frg_gama_correction_stage(
    const FrgGamaCorrectionConfig& cfg, FrgGamaState& st,
    const jihad::gnc::NavState& nav) noexcept {
    // Inactive (no normaliser or no reference) ⇒ zero, no state mutation
    // (Rule #20 bit-identical when off).
    if (!cfg.active()) return jihad::Scalar{0};

    const jihad::Scalar vn = nav.vel_ned(0);
    const jihad::Scalar ve = nav.vel_ned(1);
    const jihad::Scalar vd = nav.vel_ned(2);
    const jihad::Scalar vm = std::sqrt(vn * vn + ve * ve + vd * vd);

    // ── v4 gate: only while DECELERATING (s_s>1 && vm_dot<0) ──
    // vm_dot is the speed derivative (v4 static vm_t). The scale is irrelevant
    // — only the sign gates the correction. First tick has no previous sample
    // ⇒ vm_dot = 0 ⇒ inactive that tick (and the ramp clock is seeded).
    const jihad::Scalar vm_dot =
        st.vm_prev.has_value() ? (vm - *st.vm_prev) : jihad::Scalar{0};
    st.vm_prev = vm;
    if (!(vm_dot < jihad::Scalar{0})) {
        // v4 else-branch: Gama_corec = 0; t_ramp_gama = t (ramp restarts when
        // the deceleration gate next opens).
        st.ramp_started = false;
        st.ramp_t_s = nav.t;
        return jihad::Scalar{0};
    }

    // ── Reference trajectory at the current mission time (v4 interp of
    // t_pos/x_pos/y_pos/v_pos → x0/y0/vm0) ──
    const jihad::Scalar t = nav.t;
    const jihad::Scalar x0 =
        interp_clamped(cfg.reference.time_s, cfg.reference.downrange_m, t);
    const jihad::Scalar y0 =
        interp_clamped(cfg.reference.time_s, cfg.reference.altitude_m, t);
    const jihad::Scalar vm0 =
        interp_clamped(cfg.reference.time_s, cfg.reference.speed_mps, t);

    // ── Current downrange / altitude / firing-plane speed ──
    // Downrange = horizontal range from the launch origin (NED N/E); altitude =
    // −down (NED down is +); speed = sqrt(v_downrange² + v_up²). This matches
    // v4's firing-frame `vmxy = sqrt(vmf[0]^2 + vmf[1]^2)`, not plain |v_NE|.
    const jihad::Scalar downrange =
        std::sqrt(nav.pos_ned(0) * nav.pos_ned(0) +
                  nav.pos_ned(1) * nav.pos_ned(1));
    const jihad::Scalar altitude = -nav.pos_ned(2);
    const jihad::Scalar downrange_rate =
        downrange > jihad::Scalar{0}
            ? (nav.pos_ned(0) * vn + nav.pos_ned(1) * ve) / downrange
            : std::sqrt(vn * vn + ve * ve);
    const jihad::Scalar vertical_rate = -vd;
    const jihad::Scalar vmxy =
        std::sqrt(downrange_rate * downrange_rate +
                  vertical_rate * vertical_rate);

    // ── Trajectory-tracking errors (v4 delx/dely/delv) ──
    const jihad::Scalar delx = downrange - x0;
    const jihad::Scalar dely = altitude - y0;
    const jihad::Scalar delv = vmxy - vm0;

    // ── LQR-style feedback (v4 Gama_corec) ──
    // cfg.active() guarantees L_gama > 0, so the divide is safe.
    jihad::Scalar gama =
        -(cfg.L_v * delv + cfg.L_x * delx + cfg.L_y * dely) / cfg.L_gama;

    // v4 clamp ±0.07 rad (parameterised as clamp_rad).
    if (gama > cfg.clamp_rad) gama = cfg.clamp_rad;
    if (gama < -cfg.clamp_rad) gama = -cfg.clamp_rad;

    // v4 entry ramp: fade Δγ in over ramp_s from the moment the gate opened, so
    // the coast loop is not slammed with the full correction at engagement.
    if (!st.ramp_started) {
        st.ramp_started = true;
        st.ramp_t_s = t;
    }
    const jihad::Scalar elapsed = t - st.ramp_t_s;
    if (cfg.ramp_s > jihad::Scalar{0} && elapsed < cfg.ramp_s) {
        gama *= elapsed / cfg.ramp_s;
    }

    if (!std::isfinite(gama)) return jihad::Scalar{0};  // Rule #12
    return gama;
}

}  // namespace jihad::gnc_fused
