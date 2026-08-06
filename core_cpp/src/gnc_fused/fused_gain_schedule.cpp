/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_gain_schedule.cpp — FRG per-phase gain schedule.
//
// Implements the scheduling concept: per-phase page → q-invariant factor
// (scalar base, or 2D Mach×altitude bilinear when filled) → divide by q̄.
// All pages ship EMPTY (form None) ⇒ resolve() returns zeros.

#include "jihad/gnc_fused/fused_gain_schedule.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>

namespace jihad::gnc_fused {

namespace {

bool has_nonzero_coefficients(const FrgQRational &gain) noexcept {
    return std::any_of(gain.num.begin(), gain.num.end(),
                       [](jihad::Scalar value) noexcept {
                           return value != jihad::Scalar{0};
                       });
}

}  // namespace

FrgThreeLoopGains FrgThreeLoopGains::over_qbar(
    jihad::Scalar q_dynamic_pa, jihad::Scalar q_floor_pa) const noexcept {
    const jihad::Scalar q = std::max(q_dynamic_pa, q_floor_pa);
    FrgThreeLoopGains out;
    out.k_att = k_att / q;
    out.k_rate = k_rate / q;
    out.k_int = k_int / q;
    out.k_roll = k_roll / q;
    out.k_att_yaw = k_att_yaw / q;
    out.k_rate_yaw = k_rate_yaw / q;
    out.k_int_yaw = k_int_yaw / q;
    out.k_inner_pitch = k_inner_pitch / q;
    out.k_inner_yaw = k_inner_yaw / q;
    out.k_roll_att = k_roll_att / q;
    out.k_roll_int = k_roll_int / q;
    out.split_axes = split_axes;
    out.scheduled_roll_loop = scheduled_roll_loop;
    return out;
}

// ---------------------------------------------------------------------------
// FrgQRational::eval — Horner evaluation of num(q̄)/den(q̄) with the input q̄
// clamped to q_floor (v4 clamps q at low speed) and the denominator floored
// away from zero (Rule #12: a non-finite result yields 0, never NaN/Inf into
// the fin command).
// ---------------------------------------------------------------------------
jihad::Scalar FrgQRational::eval(jihad::Scalar q_dynamic_pa,
                                 jihad::Scalar q_floor_pa) const noexcept {
    if (num.empty()) return jihad::Scalar{0};  // empty channel ⇒ no gain
    const jihad::Scalar q = std::max(q_dynamic_pa, q_floor_pa);

    // Horner over ASCENDING-power coefficients: p(q) = a₀ + q(a₁ + q(a₂ + …)).
    jihad::Scalar n = jihad::Scalar{0};
    for (std::size_t k = num.size(); k-- > 0;) n = n * q + num[k];

    jihad::Scalar d = jihad::Scalar{1};  // empty den ⇒ pure polynomial (den = 1)
    if (!den.empty()) {
        d = jihad::Scalar{0};
        for (std::size_t k = den.size(); k-- > 0;) d = d * q + den[k];
    }

    // Floor |den| away from zero (also catches NaN via the negated compare).
    constexpr jihad::Scalar kDenEps = jihad::Scalar{1e-9};
    if (!(std::abs(d) >= kDenEps)) {
        d = std::copysign(kDenEps, d < jihad::Scalar{0} ? jihad::Scalar{-1}
                                                        : jihad::Scalar{1});
    }
    const jihad::Scalar k = n / d;
    return std::isfinite(k) ? k : jihad::Scalar{0};
}

FrgThreeLoopGains FrgRationalGains::eval(
    jihad::Scalar q_dynamic_pa, jihad::Scalar q_floor_pa) const noexcept {
    FrgThreeLoopGains out;
    out.k_att = k_att.eval(q_dynamic_pa, q_floor_pa);
    out.k_rate = k_rate.eval(q_dynamic_pa, q_floor_pa);
    out.k_int = k_int.eval(q_dynamic_pa, q_floor_pa);
    out.k_roll = k_roll.eval(q_dynamic_pa, q_floor_pa);
    out.k_att_yaw = k_att_yaw.eval(q_dynamic_pa, q_floor_pa);
    out.k_rate_yaw = k_rate_yaw.eval(q_dynamic_pa, q_floor_pa);
    out.k_int_yaw = k_int_yaw.eval(q_dynamic_pa, q_floor_pa);
    out.k_inner_pitch = k_inner_pitch.eval(q_dynamic_pa, q_floor_pa);
    out.k_inner_yaw = k_inner_yaw.eval(q_dynamic_pa, q_floor_pa);
    out.k_roll_att = k_roll_att.eval(q_dynamic_pa, q_floor_pa);
    out.k_roll_int = k_roll_int.eval(q_dynamic_pa, q_floor_pa);
    out.split_axes = !k_att_yaw.num.empty() || !k_rate_yaw.num.empty() ||
                     !k_int_yaw.num.empty();
    out.scheduled_roll_loop = has_nonzero_coefficients(k_roll_att) ||
                              has_nonzero_coefficients(k_roll_int);
    return out;
}

namespace {

// Linear interpolation between two gain sets.
FrgThreeLoopGains lerp_gains(const FrgThreeLoopGains& a,
                             const FrgThreeLoopGains& b,
                             jihad::Scalar t) noexcept {
    FrgThreeLoopGains out;
    out.k_att = a.k_att + (b.k_att - a.k_att) * t;
    out.k_rate = a.k_rate + (b.k_rate - a.k_rate) * t;
    out.k_int = a.k_int + (b.k_int - a.k_int) * t;
    out.k_roll = a.k_roll + (b.k_roll - a.k_roll) * t;
    out.k_att_yaw = a.k_att_yaw + (b.k_att_yaw - a.k_att_yaw) * t;
    out.k_rate_yaw = a.k_rate_yaw + (b.k_rate_yaw - a.k_rate_yaw) * t;
    out.k_int_yaw = a.k_int_yaw + (b.k_int_yaw - a.k_int_yaw) * t;
    out.k_inner_pitch =
        a.k_inner_pitch + (b.k_inner_pitch - a.k_inner_pitch) * t;
    out.k_inner_yaw =
        a.k_inner_yaw + (b.k_inner_yaw - a.k_inner_yaw) * t;
    out.k_roll_att = a.k_roll_att + (b.k_roll_att - a.k_roll_att) * t;
    out.k_roll_int = a.k_roll_int + (b.k_roll_int - a.k_roll_int) * t;
    out.split_axes = a.split_axes || b.split_axes;
    out.scheduled_roll_loop =
        a.scheduled_roll_loop || b.scheduled_roll_loop;
    return out;
}

// Lower-bracket index i such that axis[i] <= x < axis[i+1], clamped so that
// i and i+1 are both valid (axis.size() >= 2 is guaranteed by the caller).
std::size_t lower_bracket(const std::vector<jihad::Scalar>& axis,
                          jihad::Scalar x) noexcept {
    std::size_t i = 0;
    while (i + 2 < axis.size() && axis[i + 1] <= x) ++i;
    return i;
}

// Normalised position of x within [axis[i], axis[i+1]], clamped to [0, 1].
jihad::Scalar frac(const std::vector<jihad::Scalar>& axis, std::size_t i,
                   jihad::Scalar x) noexcept {
    const jihad::Scalar lo = axis[i];
    const jihad::Scalar hi = axis[i + 1];
    if (hi <= lo) return jihad::Scalar{0};
    return std::clamp((x - lo) / (hi - lo), jihad::Scalar{0}, jihad::Scalar{1});
}

// Bilinear over the (Mach × altitude) anchor grid (row-major
// [altitude][mach]). The caller guarantees both axes have >= 2 entries and
// anchors.size() == mach_axis.size() * altitude_axis_m.size().
FrgThreeLoopGains bilinear_anchor(const FrgPhaseSchedule& s, jihad::Scalar mach,
                                  jihad::Scalar altitude_m) noexcept {
    const std::size_t n_mach = s.mach_axis.size();
    const std::size_t i = lower_bracket(s.altitude_axis_m, altitude_m);
    const std::size_t j = lower_bracket(s.mach_axis, mach);
    const jihad::Scalar th = frac(s.altitude_axis_m, i, altitude_m);
    const jihad::Scalar tm = frac(s.mach_axis, j, mach);
    const FrgThreeLoopGains& a00 = s.anchors[i * n_mach + j];
    const FrgThreeLoopGains& a01 = s.anchors[i * n_mach + (j + 1)];
    const FrgThreeLoopGains& a10 = s.anchors[(i + 1) * n_mach + j];
    const FrgThreeLoopGains& a11 = s.anchors[(i + 1) * n_mach + (j + 1)];
    const FrgThreeLoopGains top = lerp_gains(a00, a01, tm);
    const FrgThreeLoopGains bot = lerp_gains(a10, a11, tm);
    return lerp_gains(top, bot, th);
}

}  // namespace

void FrgPhaseSchedule::apply_gain_limits(
    FrgThreeLoopGains& gains) const noexcept {
    const auto clamp_channel =
        [this](jihad::Scalar value, FrgGainChannel channel) noexcept {
            const jihad::Scalar limit =
                gain_max_abs[static_cast<std::size_t>(channel)];
            if (!(std::isfinite(limit) && limit > jihad::Scalar{0})) {
                return value;
            }
            return std::clamp(value, -limit, limit);
        };
    gains.k_att = clamp_channel(gains.k_att, FrgGainChannel::Att);
    gains.k_rate = clamp_channel(gains.k_rate, FrgGainChannel::Rate);
    gains.k_int = clamp_channel(gains.k_int, FrgGainChannel::Integral);
    gains.k_roll = clamp_channel(gains.k_roll, FrgGainChannel::RollRate);
    gains.k_att_yaw =
        clamp_channel(gains.k_att_yaw, FrgGainChannel::AttYaw);
    gains.k_rate_yaw =
        clamp_channel(gains.k_rate_yaw, FrgGainChannel::RateYaw);
    gains.k_int_yaw =
        clamp_channel(gains.k_int_yaw, FrgGainChannel::IntegralYaw);
    gains.k_inner_pitch =
        clamp_channel(gains.k_inner_pitch, FrgGainChannel::InnerPitch);
    gains.k_inner_yaw =
        clamp_channel(gains.k_inner_yaw, FrgGainChannel::InnerYaw);
    gains.k_roll_att =
        clamp_channel(gains.k_roll_att, FrgGainChannel::RollAtt);
    gains.k_roll_int =
        clamp_channel(gains.k_roll_int, FrgGainChannel::RollIntegral);
}

FrgThreeLoopGains FrgPhaseSchedule::resolve(
    jihad::Scalar mach, jihad::Scalar altitude_m,
    jihad::Scalar q_dynamic_pa) const noexcept {
    if (form == FrgGainForm::None) return {};  // no control → neutral

    // QRational — the v4-EXACT form: each channel is its own num(q̄)/den(q̄), so
    // the ÷q̄ is ALREADY encoded per gain (some /q, some /(q+c), some none). Do
    // NOT apply over_qbar again.
    if (form == FrgGainForm::QRational) {
        FrgThreeLoopGains gains =
            rational.eval(q_dynamic_pa, q_floor_pa);
        apply_gain_limits(gains);
        return gains;
    }

    // 2D refinement only when the grid is fully specified (>=2 on each axis and
    // a matching anchor count); otherwise fall back to the scalar base — which
    // is itself EMPTY (zeros) until the values are ported.
    const bool grid_ok =
        form == FrgGainForm::QNorm2D && mach_axis.size() >= 2 &&
        altitude_axis_m.size() >= 2 &&
        anchors.size() == mach_axis.size() * altitude_axis_m.size();

    const FrgThreeLoopGains k_invariant =
        grid_ok ? bilinear_anchor(*this, mach, altitude_m) : base;
    FrgThreeLoopGains gains =
        k_invariant.over_qbar(q_dynamic_pa, q_floor_pa);
    apply_gain_limits(gains);
    return gains;
}

FrgPhaseSchedule& FrgGainSchedule::page(SixPhase p) noexcept {
    return pages_[static_cast<std::size_t>(p)];
}

const FrgPhaseSchedule& FrgGainSchedule::page(SixPhase p) const noexcept {
    return pages_[static_cast<std::size_t>(p)];
}

FrgThreeLoopGains FrgGainSchedule::at(SixPhase p, jihad::Scalar mach,
                                      jihad::Scalar altitude_m,
                                      jihad::Scalar q_dynamic_pa) const noexcept {
    return page(p).resolve(mach, altitude_m, q_dynamic_pa);
}

}  // namespace jihad::gnc_fused
