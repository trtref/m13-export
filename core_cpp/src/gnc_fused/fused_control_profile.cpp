/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

#include "jihad/gnc_fused/fused_control_profile.hpp"
#include "jihad/math/quaternion.hpp"
#include <algorithm>
#include <cmath>
#include <limits>

namespace jihad::gnc_fused {

FrgInnerRateIntegratorConfig frg_resolve_inner_rate_integrator(
    const FrgInnerRateIntegratorConfig& authored, SixPhase phase,
    bool boost_peak_latched) noexcept {
    FrgInnerRateIntegratorConfig resolved = authored;
    if (phase == SixPhase::Boost1 && !boost_peak_latched) {
        resolved.pitch_enabled = false;
    }
    return resolved;
}

namespace {

std::uint16_t increment_bounded(std::uint16_t value) noexcept {
    return value == std::numeric_limits<std::uint16_t>::max()
               ? value
               : static_cast<std::uint16_t>(value + 1u);
}

bool launch_is_held(const FrgLaunchGateConfig& cfg,
                    FrgPressureTrackingState& state,
                    const jihad::gnc::NavState& nav) noexcept {
    if (!cfg.active()) return false;
    const jihad::Scalar north = nav.pos_ned(0);
    const jihad::Scalar east = nav.pos_ned(1);
    jihad::Scalar downrange =
        std::numeric_limits<jihad::Scalar>::infinity();
    if (std::isfinite(north) && std::isfinite(east)) {
        if (cfg.distance_metric ==
            FrgLaunchDistanceMetric::FiringFrameLongitudinal) {
            if (!state.launch_firing_azimuth_initialized) {
                const auto euler = jihad::math::quaternion_to_euler(
                    jihad::Vector4(nav.quat));
                if (std::isfinite(euler.yaw)) {
                    state.launch_firing_azimuth_rad = euler.yaw;
                    state.launch_firing_azimuth_initialized = true;
                }
            }
            if (state.launch_firing_azimuth_initialized) {
                const jihad::Scalar az =
                    state.launch_firing_azimuth_rad;
                downrange = std::fabs(
                    north * std::cos(az) + east * std::sin(az));
            }
        } else {
            downrange = std::hypot(north, east);
        }
    }
    return std::isfinite(nav.t) && nav.t <= cfg.max_hold_time_s &&
           downrange <= cfg.max_hold_downrange_m;
}

std::size_t lower_index(const std::vector<jihad::Scalar>& axis,
                        jihad::Scalar value) noexcept {
    std::size_t index = 0;
    while (index + 2 < axis.size() && axis[index + 1] <= value) ++index;
    return index;
}

jihad::Scalar bounded_fraction(const std::vector<jihad::Scalar>& axis,
                               std::size_t index,
                               jihad::Scalar value) noexcept {
    const jihad::Scalar lo = axis[index];
    const jihad::Scalar hi = axis[index + 1];
    if (!(hi > lo)) return jihad::Scalar{0};
    return std::clamp((value - lo) / (hi - lo),
                      jihad::Scalar{0}, jihad::Scalar{1});
}

void assign_surface_gain(FrgThreeLoopGains& gains, FrgGainChannel channel,
                         jihad::Scalar value) noexcept {
    switch (channel) {
        case FrgGainChannel::Att: gains.k_att = value; break;
        case FrgGainChannel::Rate: gains.k_rate = value; break;
        case FrgGainChannel::Integral: gains.k_int = value; break;
        case FrgGainChannel::RollRate: gains.k_roll = value; break;
        case FrgGainChannel::AttYaw:
            gains.k_att_yaw = value;
            gains.split_axes = true;
            break;
        case FrgGainChannel::RateYaw:
            gains.k_rate_yaw = value;
            gains.split_axes = true;
            break;
        case FrgGainChannel::IntegralYaw:
            gains.k_int_yaw = value;
            gains.split_axes = true;
            break;
        case FrgGainChannel::InnerPitch:
            gains.k_inner_pitch = value;
            break;
        case FrgGainChannel::InnerYaw:
            gains.k_inner_yaw = value;
            break;
        case FrgGainChannel::RollAtt:
            gains.k_roll_att = value;
            gains.scheduled_roll_loop = true;
            break;
        case FrgGainChannel::RollIntegral:
            gains.k_roll_int = value;
            gains.scheduled_roll_loop = true;
            break;
    }
}

}  // namespace

jihad::Scalar FrgGainSurface2D::eval(
    jihad::Scalar mach, jihad::Scalar altitude_m) const noexcept {
    const std::size_t n_mach = mach_axis.size();
    const std::size_t n_alt = altitude_axis_m.size();
    if (!enabled || n_mach < 2 || n_alt < 2 ||
        values.size() != n_mach * n_alt) {
        return jihad::Scalar{0};
    }
    const std::size_t im = lower_index(mach_axis, mach);
    const std::size_t ia = lower_index(altitude_axis_m, altitude_m);
    const jihad::Scalar fm = bounded_fraction(mach_axis, im, mach);
    const jihad::Scalar fa =
        bounded_fraction(altitude_axis_m, ia, altitude_m);
    const jihad::Scalar v00 = values[im * n_alt + ia];
    const jihad::Scalar v01 = values[im * n_alt + ia + 1];
    const jihad::Scalar v10 = values[(im + 1) * n_alt + ia];
    const jihad::Scalar v11 = values[(im + 1) * n_alt + ia + 1];
    const jihad::Scalar low = v00 + (v01 - v00) * fa;
    const jihad::Scalar high = v10 + (v11 - v10) * fa;
    const jihad::Scalar result = (low + (high - low) * fm) * output_scale;
    return std::isfinite(result) ? result : jihad::Scalar{0};
}

FrgThreeLoopGains FrgRegimeGainPage::resolve(
    jihad::Scalar mach, jihad::Scalar altitude_m,
    jihad::Scalar q_pa) const noexcept {
    FrgThreeLoopGains gains =
        schedule.resolve(mach, altitude_m, q_pa);
    for (std::size_t index = 0; index < gain_surfaces.size(); ++index) {
        const FrgGainSurface2D& surface = gain_surfaces[index];
        if (!surface.enabled) continue;
        assign_surface_gain(
            gains, static_cast<FrgGainChannel>(index),
            surface.eval(mach, altitude_m));
    }
    // A surface is an alternate authored source for the same resolved
    // channel, so it must not bypass the page's magnitude limit.
    schedule.apply_gain_limits(gains);
    return gains;
}

bool FrgRegimeGainSchedule::covers(
    SixPhase phase, FrgPressureRegime regime) const noexcept {
    jihad::Scalar next_q_min = jihad::Scalar{0};
    bool saw_page = false;
    bool saw_unbounded = false;
    for (std::size_t band = 0; band < kFrgRegimeBandCount; ++band) {
        const FrgRegimeGainPage& candidate = page(phase, regime, band);
        if (!candidate.enabled) {
            // Loader and native authoring use dense band indices. Rejecting a
            // hole makes the runtime selection order unambiguous.
            for (std::size_t later = band + 1;
                 later < kFrgRegimeBandCount; ++later) {
                if (page(phase, regime, later).enabled) return false;
            }
            break;
        }
        if (saw_unbounded || candidate.q_min_pa != next_q_min) return false;
        saw_page = true;
        if (candidate.q_max_pa <= jihad::Scalar{0}) {
            saw_unbounded = true;
        } else {
            next_q_min = candidate.q_max_pa;
        }
    }
    return saw_page && saw_unbounded;
}

bool FrgCausalControlProfile::complete() const noexcept {
    if (!active()) return true;
    const auto has = [this](SixPhase phase, FrgPressureRegime regime) {
        return regime_gains.covers(phase, regime);
    };
    return
        has(SixPhase::Boost1, FrgPressureRegime::PrePeakLowQ) &&
        has(SixPhase::Boost1, FrgPressureRegime::PrePeakHighQ) &&
        has(SixPhase::Boost1, FrgPressureRegime::PostPeak) &&
        has(SixPhase::Boost2, FrgPressureRegime::PrePeakLowQ) &&
        has(SixPhase::Boost2, FrgPressureRegime::PrePeakHighQ) &&
        has(SixPhase::Boost2, FrgPressureRegime::PostPeak) &&
        has(SixPhase::MidcourseAsc, FrgPressureRegime::Nominal) &&
        has(SixPhase::Ballistic, FrgPressureRegime::Nominal) &&
        has(SixPhase::DescentLowQ, FrgPressureRegime::Nominal) &&
        has(SixPhase::Terminal, FrgPressureRegime::TerminalRisingQ) &&
        has(SixPhase::Terminal, FrgPressureRegime::TerminalFallingQ);
}

namespace {

jihad::Scalar finite_nonnegative(jihad::Scalar value) noexcept {
    return std::isfinite(value) && value > jihad::Scalar{0}
               ? value
               : jihad::Scalar{0};
}

jihad::Scalar symmetric_limit(jihad::Scalar value,
                              jihad::Scalar magnitude) noexcept {
    const jihad::Scalar limit = finite_nonnegative(magnitude);
    return limit > jihad::Scalar{0}
               ? std::clamp(value, -limit, limit)
               : value;
}

jihad::Scalar estimated_alpha_rad(
    const jihad::gnc::NavState& nav) noexcept {
    if (!nav.vel_ned.allFinite() || !nav.quat.allFinite()) {
        return jihad::Scalar{0};
    }
    const jihad::Scalar norm_sq = nav.quat.squaredNorm();
    if (!std::isfinite(norm_sq) ||
        norm_sq <= jihad::Scalar{1e-24}) {
        return jihad::Scalar{0};
    }
    const jihad::Scalar inv_norm = jihad::Scalar{1} / std::sqrt(norm_sq);
    const jihad::Scalar w = nav.quat(0) * inv_norm;
    const jihad::Scalar x = nav.quat(1) * inv_norm;
    const jihad::Scalar y = nav.quat(2) * inv_norm;
    const jihad::Scalar z = nav.quat(3) * inv_norm;
    jihad::Matrix3 body_to_ned;
    body_to_ned <<
        jihad::Scalar{1} - jihad::Scalar{2} * (y * y + z * z),
        jihad::Scalar{2} * (x * y - w * z),
        jihad::Scalar{2} * (x * z + w * y),
        jihad::Scalar{2} * (x * y + w * z),
        jihad::Scalar{1} - jihad::Scalar{2} * (x * x + z * z),
        jihad::Scalar{2} * (y * z - w * x),
        jihad::Scalar{2} * (x * z - w * y),
        jihad::Scalar{2} * (y * z + w * x),
        jihad::Scalar{1} - jihad::Scalar{2} * (x * x + y * y);
    const jihad::Vector3 velocity_body =
        body_to_ned.transpose() * jihad::Vector3(nav.vel_ned);
    return std::atan2(velocity_body(2), velocity_body(0));
}

}  // namespace

FrgFinDeflections frg_shape_virtual_output(
    const FrgOutputAllocationConfig& cfg, SixPhase phase,
    bool boost_peak_latched, const jihad::gnc::NavState& nav,
    jihad::Scalar q_dynamic_pa, bool& boost_alpha_guard_latched,
    const FrgFinDeflections& input) noexcept {
    if (!cfg.active()) return input;

    FrgFinDeflections out = input;
    const jihad::Scalar budget =
        finite_nonnegative(cfg.channel_budget_rad);

    // Exact executable order from PILOT.CPP::Outputs():
    // yaw/rudder first, pitch/elevator second, roll/aileron last.
    jihad::Scalar yaw_limit =
        budget - (std::abs(out.delta_pitch) + std::abs(out.delta_roll));
    yaw_limit = std::max(yaw_limit, cfg.minimum_yaw_rad);
    out.delta_yaw = symmetric_limit(out.delta_yaw, yaw_limit);
    const jihad::Scalar yaw_headroom =
        cfg.minimum_yaw_rad - std::abs(out.delta_yaw);

    jihad::Scalar pitch_limit =
        budget - (std::abs(out.delta_roll) + std::abs(out.delta_yaw));
    pitch_limit = std::max(pitch_limit, cfg.minimum_pitch_rad);
    out.delta_pitch = symmetric_limit(out.delta_pitch, pitch_limit);
    const jihad::Scalar pitch_headroom =
        cfg.minimum_pitch_rad - std::abs(out.delta_pitch);

    jihad::Scalar roll_limit =
        budget - std::max(std::abs(out.delta_pitch),
                          std::abs(out.delta_yaw));
    if (roll_limit >= cfg.minimum_roll_rad) {
        roll_limit = cfg.minimum_roll_rad + yaw_headroom + pitch_headroom;
    }
    roll_limit = std::max(roll_limit, cfg.minimum_roll_rad);

    const jihad::Scalar q =
        std::isfinite(q_dynamic_pa) ? q_dynamic_pa : jihad::Scalar{0};
    const bool alpha_guard_window =
        cfg.boost_alpha_roll_guard_enabled &&
        phase == SixPhase::Boost1 && !boost_peak_latched &&
        std::isfinite(nav.t) &&
        nav.t > cfg.boost_alpha_guard_start_s &&
        q < cfg.boost_alpha_guard_qbar_pa;
    if (alpha_guard_window) {
        if (estimated_alpha_rad(nav) > cfg.boost_alpha_trip_rad) {
            boost_alpha_guard_latched = true;
        }
        if (boost_alpha_guard_latched) {
            roll_limit = cfg.boost_alpha_roll_limit_rad;
        }
    }
    out.delta_roll = symmetric_limit(out.delta_roll, roll_limit);

    if (cfg.zero_pitch_yaw_in_ballistic &&
        phase == SixPhase::Ballistic) {
        out.delta_pitch = jihad::Scalar{0};
        out.delta_yaw = jihad::Scalar{0};
    }
    return out;
}

jihad::gnc::StoredVec4 frg_limit_physical_fins(
    const FrgOutputAllocationConfig& cfg, SixPhase phase,
    jihad::Scalar q_dynamic_pa,
    const jihad::gnc::StoredVec4& input) noexcept {
    if (!cfg.active()) return input;
    jihad::Scalar limit = finite_nonnegative(cfg.fin_limit_rad);
    if (phase == SixPhase::Terminal &&
        std::isfinite(q_dynamic_pa) &&
        q_dynamic_pa > cfg.terminal_fin_limit_qbar_pa &&
        cfg.terminal_fin_limit_rad > jihad::Scalar{0}) {
        limit = cfg.terminal_fin_limit_rad;
    }
    if (!(limit > jihad::Scalar{0})) return input;
    jihad::gnc::StoredVec4 out = input;
    for (Eigen::Index index = 0; index < out.size(); ++index) {
        out(index) = std::clamp(out(index), -limit, limit);
    }
    return out;
}

FrgPressureRegime frg_update_pressure_regime(
    const FrgLaunchGateConfig& launch,
    const FrgPressureTrackingConfig& cfg,
    FrgPressureTrackingState& state,
    SixPhase phase,
    const jihad::gnc::NavState& nav,
    jihad::Scalar q_dynamic_pa) noexcept {
    // Release is a one-way latch: navigation noise cannot re-arm a launch hold.
    if (!state.launch_released) {
        if (launch_is_held(launch, state, nav)) {
            state.regime = FrgPressureRegime::LaunchHold;
            return state.regime;
        }
        state.launch_released = true;
    }

    if (!cfg.active()) {
        state.regime = FrgPressureRegime::Nominal;
        return state.regime;
    }

    const jihad::Scalar q =
        (std::isfinite(q_dynamic_pa) && q_dynamic_pa > jihad::Scalar{0})
            ? q_dynamic_pa
            : jihad::Scalar{0};
    if (!state.q_initialized) {
        state.previous_q_pa = q;
        state.peak_q_pa = q;
        state.q_initialized = true;
    }
    if (!state.phase_initialized) {
        state.previous_phase = phase;
        state.phase_initialized = true;
    } else if (phase != state.previous_phase) {
        // Boost1→Boost2 preserves the legacy pik_q latch. Other phase
        // transitions start their own consecutive-slope detector so a q drop
        // across a phase boundary cannot manufacture a falling-q event.
        const bool boost_to_boost =
            (state.previous_phase == SixPhase::Boost1 ||
             state.previous_phase == SixPhase::Boost2) &&
            (phase == SixPhase::Boost1 || phase == SixPhase::Boost2);
        if (!boost_to_boost) state.boost_falling_samples = 0;
        if (phase == SixPhase::Terminal) {
            state.terminal_falling_samples = 0;
            state.terminal_falling_latched = false;
        }
        state.previous_q_pa = q;
        state.previous_phase = phase;
    }

    const bool falling = q < state.previous_q_pa;
    state.peak_q_pa = std::max(state.peak_q_pa, q);
    if (phase == SixPhase::Boost1 || phase == SixPhase::Boost2) {
        state.boost_falling_samples =
            falling ? increment_bounded(state.boost_falling_samples) : 0u;
        const std::uint16_t confirm =
            std::max<std::uint16_t>(1u, cfg.boost_falling_confirm_samples);
        if (state.boost_falling_samples >= confirm) {
            state.boost_peak_latched = true;
        }
    }
    if (phase == SixPhase::Terminal) {
        state.terminal_falling_samples =
            falling ? increment_bounded(state.terminal_falling_samples) : 0u;
        const std::uint16_t confirm =
            std::max<std::uint16_t>(1u, cfg.terminal_falling_confirm_samples);
        if (state.terminal_falling_samples >= confirm) {
            state.terminal_falling_latched = true;
        }
    }
    state.previous_q_pa = q;

    if (phase == SixPhase::Boost1 || phase == SixPhase::Boost2) {
        if (state.boost_peak_latched) {
            state.regime = FrgPressureRegime::PostPeak;
        } else if (q < cfg.boost_low_q_threshold_pa) {
            state.regime = FrgPressureRegime::PrePeakLowQ;
        } else {
            state.regime = FrgPressureRegime::PrePeakHighQ;
        }
    } else if (phase == SixPhase::Terminal) {
        state.regime = state.terminal_falling_latched
                           ? FrgPressureRegime::TerminalFallingQ
                           : FrgPressureRegime::TerminalRisingQ;
    } else {
        state.regime = FrgPressureRegime::Nominal;
    }
    return state.regime;
}

jihad::Scalar frg_effective_qbar(const FrgPressureTrackingConfig& cfg,
                                 SixPhase phase,
                                 jihad::Scalar q_dynamic_pa) noexcept {
    const jihad::Scalar q =
        (std::isfinite(q_dynamic_pa) && q_dynamic_pa > jihad::Scalar{0})
            ? q_dynamic_pa
            : jihad::Scalar{0};
    const jihad::Scalar general_floor =
        (std::isfinite(cfg.q_floor_pa) &&
         cfg.q_floor_pa > jihad::Scalar{0})
            ? cfg.q_floor_pa
            : jihad::Scalar{1};
    const jihad::Scalar boost1_floor =
        (std::isfinite(cfg.boost1_q_floor_pa) &&
         cfg.boost1_q_floor_pa > jihad::Scalar{0})
            ? cfg.boost1_q_floor_pa
            : general_floor;
    return std::max(q, phase == SixPhase::Boost1 ? boost1_floor
                                                 : general_floor);
}

jihad::Scalar frg_control_pressure_coordinate_pa(
    const FrgPressureTrackingConfig& cfg,
    const jihad::gnc::NavState& nav,
    jihad::Scalar altitude_msl_m,
    jihad::Scalar physical_q_dynamic_pa) noexcept {
    if (cfg.coordinate !=
        FrgControlPressureCoordinate::RecoveredV4ControllerCoordinate) {
        return physical_q_dynamic_pa;
    }
    const jihad::Scalar speed_squared = nav.vel_ned.squaredNorm();
    if (!std::isfinite(speed_squared) || speed_squared < jihad::Scalar{0} ||
        !std::isfinite(altitude_msl_m)) {
        return jihad::Scalar{0};
    }

    // Literal transcription of active Raj PILOT.CPP::DynPress.  Do not fold
    // the two pow calls into an atmospheric-density approximation: the old
    // law used this coordinate directly to select and evaluate its gains.
    jihad::Scalar exponent = jihad::Scalar{0};
    if (altitude_msl_m < jihad::Scalar{4000}) {
        exponent = jihad::Scalar{13.99548426} +
                   altitude_msl_m * jihad::Scalar{1.450427886e-4};
    } else if (altitude_msl_m < jihad::Scalar{11000}) {
        exponent = jihad::Scalar{13.90685586} +
                   altitude_msl_m * jihad::Scalar{1.672038698e-4};
    } else {
        exponent = jihad::Scalar{13.238985471 + .003} +
                   altitude_msl_m * jihad::Scalar{2.2792106e-4};
    }
    const jihad::Scalar integer_part = std::floor(exponent);
    const jihad::Scalar divisor =
        std::pow(jihad::Scalar{2}, exponent - integer_part) *
        std::pow(jihad::Scalar{2}, integer_part);
    if (!std::isfinite(divisor) || divisor <= jihad::Scalar{0}) {
        return jihad::Scalar{0};
    }
    // Source output is N/cm^2; convert only the scale, not the semantics.
    return (speed_squared / divisor) * jihad::Scalar{10000};
}

}  // namespace jihad::gnc_fused
