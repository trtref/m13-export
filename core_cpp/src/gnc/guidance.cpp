// SPDX-License-Identifier: Apache-2.0
// jihad/gnc/guidance.cpp — Implementation of guidance laws.
//
// CATEGORY: flight_essential

#include "jihad/common/assert.hpp"
#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/gravity_comp.hpp"
#include "jihad/gnc/guidance.hpp"

#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

GuidanceOutputDomain guidance_command_output_domains(
    const GuidanceCmd& command) noexcept {
    GuidanceOutputDomain domains = GuidanceOutputDomain::Dynamic;
    if (command.has_accel_cmd) {
        domains = domains | GuidanceOutputDomain::AccelerationNed;
    }
    if (command.has_quat_cmd) {
        domains = domains | GuidanceOutputDomain::AttitudeQuaternion;
    }
    if (command.has_omega_cmd) {
        domains = domains | GuidanceOutputDomain::BodyRate;
    }
    if (command.has_angular_accel_cmd) {
        domains = domains | GuidanceOutputDomain::AngularAccelerationBody;
    }
    if (command.has_fin_cmd_direct) {
        domains = domains | GuidanceOutputDomain::DirectFin;
    }
    if (command.has_alt_setpoint) {
        domains = domains | GuidanceOutputDomain::AltitudeSetpoint;
    }
    if (command.has_thrust_cmd) {
        domains = domains | GuidanceOutputDomain::Thrust;
    }
    return domains;
}

GuidanceCmd canonicalize_guidance_command(
    const GuidanceCmd& command, GuidanceOutputDomain authoritative_domains,
    GuidanceOutputComposition composition,
    GuidanceOutputDomain selected_alternative) {
    if (!guidance_output_composition_matches_domains(authoritative_domains,
                                                     composition)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Guidance output contract has invalid domains/composition"));
    }

    const GuidanceOutputDomain present =
        guidance_command_output_domains(command);
    if (authoritative_domains == GuidanceOutputDomain::Dynamic) {
        if (present != GuidanceOutputDomain::Dynamic) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "No-command guidance contract emitted an authority command"));
        }
        return command;
    }

    GuidanceOutputDomain effective_domains = authoritative_domains;
    if (selected_alternative != GuidanceOutputDomain::Dynamic) {
        if (composition != GuidanceOutputComposition::Alternatives ||
            guidance_output_domain_count(selected_alternative) != 1u ||
            !guidance_output_domain_is_valid(selected_alternative) ||
            (selected_alternative & authoritative_domains) !=
                selected_alternative) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Selected guidance output is outside the law contract"));
        }
        effective_domains = selected_alternative;
    }

    // An inactive / unavailable law may legitimately emit no command.  But if
    // it emits command data, at least one declared authoritative channel must
    // be present.  Otherwise the contract is wrong and continuing would make
    // a telemetry twin silently drive the vehicle.
    if (present != GuidanceOutputDomain::Dynamic &&
        (present & effective_domains) == GuidanceOutputDomain::Dynamic) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Guidance law emitted no command in its declared authority domain"));
    }
    if (present != GuidanceOutputDomain::Dynamic &&
        composition == GuidanceOutputComposition::Compound &&
        (present & authoritative_domains) != authoritative_domains) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Compound guidance output omitted an authoritative channel"));
    }

    GuidanceCmd result = command;
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::AccelerationNed)) {
        result.accel_cmd_raw_ned = StoredVec3::Zero();
        result.has_accel_cmd_raw = false;
        result.accel_cmd_limited = false;
        result.accel_cmd_ned = StoredVec3::Zero();
        result.has_accel_cmd = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::AttitudeQuaternion)) {
        result.quat_cmd = StoredVec4(1.0, 0.0, 0.0, 0.0);
        result.has_quat_cmd = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::BodyRate)) {
        result.omega_cmd = StoredVec3::Zero();
        result.has_omega_cmd = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains,
            GuidanceOutputDomain::AngularAccelerationBody)) {
        result.angular_accel_cmd_raw_body = StoredVec3::Zero();
        result.has_angular_accel_cmd_raw = false;
        result.angular_accel_cmd_limited = false;
        result.angular_accel_cmd_body = StoredVec3::Zero();
        result.has_angular_accel_cmd = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::DirectFin)) {
        result.fin_cmd_direct = StoredVec4::Zero();
        result.has_fin_cmd_direct = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::AltitudeSetpoint)) {
        result.alt_setpoint_m = Scalar{0};
        result.alt_datum_m = Scalar{0};
        result.air_alt_msl_offset_m = Scalar{0};
        result.has_alt_setpoint = false;
    }
    if (!guidance_output_domain_contains(
            effective_domains, GuidanceOutputDomain::Thrust)) {
        result.thrust_cmd = Scalar{0};
        result.has_thrust_cmd = false;
    }
    return result;
}

bool guidance_crossfade_domains_compatible(GuidanceOutputDomain from,
                                           GuidanceOutputDomain to) noexcept {
    return from != GuidanceOutputDomain::Dynamic && from == to &&
           guidance_output_domain_is_valid(from);
}

bool guidance_crossfade_contracts_compatible(
    GuidanceOutputDomain from, GuidanceOutputComposition from_composition,
    GuidanceOutputDomain to, GuidanceOutputComposition to_composition) noexcept {
    // @req SR-GUI-REF-HANDOFF-001
    return from_composition == to_composition &&
           (from_composition == GuidanceOutputComposition::Single ||
            from_composition == GuidanceOutputComposition::Compound) &&
           guidance_crossfade_domains_compatible(from, to);
}

// ===========================================================================
// Geodesy helpers
// ===========================================================================
namespace geodesy {

Vector3 lla_to_ned_launch(Scalar lat, Scalar lon, Scalar alt,
                          Scalar lat0, Scalar lon0, Scalar alt0) {
    const Scalar dN = EARTH_R * (lat - lat0);
    const Scalar dE = EARTH_R * std::cos(lat0) * (lon - lon0);
    const Scalar dD = -(alt - alt0);
    return Vector3(dN, dE, dD);
}

LLA ned_launch_to_lla(const Vector3& ned, Scalar lat0, Scalar lon0, Scalar alt0) {
    LLA r{};
    r.lat = lat0 + ned(0) / EARTH_R;
    const Scalar c0 = std::cos(lat0);
    r.lon = (std::abs(c0) < 1e-12) ? lon0 : lon0 + ned(1) / (EARTH_R * c0);
    r.alt = alt0 - ned(2);
    return r;
}

Vector3 range_bearing_to_ned_launch(Scalar range_m, Scalar bearing_rad,
                                     Scalar alt_diff_m) {
    return Vector3(range_m * std::cos(bearing_rad),
                   range_m * std::sin(bearing_rad),
                   -alt_diff_m);
}

}  // namespace geodesy

// ===========================================================================
// TargetTracker
// ===========================================================================
void TargetTracker::update(Scalar t, const TargetState& target) {
    t_last_ = t;
    target_last_ = target;
}

std::optional<TargetState> TargetTracker::extrapolate(Scalar t) const {
    if (!target_last_.has_value() || !t_last_.has_value()) return std::nullopt;
    const Scalar dt = t - *t_last_;
    if (dt <= 0.0) return *target_last_;

    const auto& tgt = *target_last_;
    if (!tgt.has_pos_ned_launch) return tgt;

    Vector3 new_pos = tgt.pos_ned_launch + tgt.vel_ned * dt;
    Vector3 new_vel = tgt.vel_ned;
    if (model_ == Model::CA) {
        new_pos += 0.5 * tgt.accel_ned * dt * dt;
        new_vel += tgt.accel_ned * dt;
    }

    TargetState out = tgt;
    out.pos_ned_launch = new_pos;
    out.vel_ned = new_vel;
    return out;
}

// ===========================================================================
// Quaternion-from-body-x helper (matches Python Shepperd-style construction).
// ===========================================================================
namespace {
Vector4 mat_to_quat(const Matrix3& R, std::optional<Vector4> prev) {
    const Scalar tr = R(0, 0) + R(1, 1) + R(2, 2);
    Vector4 q;
    if (tr > 0.0) {
        const Scalar s = std::sqrt(tr + 1.0) * 2.0;
        q(0) = 0.25 * s;
        q(1) = (R(2, 1) - R(1, 2)) / s;
        q(2) = (R(0, 2) - R(2, 0)) / s;
        q(3) = (R(1, 0) - R(0, 1)) / s;
    } else if (R(0, 0) > R(1, 1) && R(0, 0) > R(2, 2)) {
        const Scalar s = std::sqrt(1.0 + R(0, 0) - R(1, 1) - R(2, 2)) * 2.0;
        q(0) = (R(2, 1) - R(1, 2)) / s;
        q(1) = 0.25 * s;
        q(2) = (R(0, 1) + R(1, 0)) / s;
        q(3) = (R(0, 2) + R(2, 0)) / s;
    } else if (R(1, 1) > R(2, 2)) {
        const Scalar s = std::sqrt(1.0 + R(1, 1) - R(0, 0) - R(2, 2)) * 2.0;
        q(0) = (R(0, 2) - R(2, 0)) / s;
        q(1) = (R(0, 1) + R(1, 0)) / s;
        q(2) = 0.25 * s;
        q(3) = (R(1, 2) + R(2, 1)) / s;
    } else {
        const Scalar s = std::sqrt(1.0 + R(2, 2) - R(0, 0) - R(1, 1)) * 2.0;
        q(0) = (R(1, 0) - R(0, 1)) / s;
        q(1) = (R(0, 2) + R(2, 0)) / s;
        q(2) = (R(1, 2) + R(2, 1)) / s;
        q(3) = 0.25 * s;
    }
    const Scalar n = q.norm();
    if (n > 1e-9) q /= n;
    if (prev.has_value() && q.dot(*prev) < 0.0) q = -q;
    return q;
}
}  // namespace

Vector4 quat_from_body_x(const Vector3& x_hat_ned, std::optional<Vector4> prev) {
    Vector3 x = x_hat_ned;
    const Scalar nx = x.norm();
    if (nx < 1e-9) {
        return prev.value_or(Vector4(1.0, 0.0, 0.0, 0.0));
    }
    x /= nx;
    Vector3 d(0.0, 0.0, 1.0);
    if (std::abs(x.dot(d)) > 0.999) d = Vector3(1.0, 0.0, 0.0);
    Vector3 y = d.cross(x);
    y.normalize();
    Vector3 z = x.cross(y);
    Matrix3 R;
    R.col(0) = x;
    R.col(1) = y;
    R.col(2) = z;
    return mat_to_quat(R, prev);
}

Vector4 quat_from_body_x_horizon(const Vector3& x_hat_ned,
                                  std::optional<Vector4> prev) {
    // Same construction — body Y is horizontal (perpendicular to x and down).
    return quat_from_body_x(x_hat_ned, prev);
}

// ===========================================================================
// BallisticGuidance
// ===========================================================================
GuidanceCmd BallisticGuidance::compute(const NavState& nav,
                                        const std::optional<TargetState>&,
                                        int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only and must NOT
    // gate steering (the operator's guidance program owns sequencing via
    // segment guards). The law velocity-aligns the body x-axis whenever it
    // has usable airspeed; below the airspeed floor there is no velocity
    // direction to track, so it emits no attitude command. On the pad the
    // velocity is ~0 ⇒ this naturally yields the no-command branch (the old
    // `flight_phase < 3` pad gate is subsumed by the airspeed floor).
    (void)flight_phase;
    GuidanceCmd c;
    const Scalar v_mag = nav.vel_ned.norm();
    if (v_mag < min_airspeed_) {
        c.mode = MissionMode::Boost;
        return c;
    }
    const Vector3 x_hat = nav.vel_ned / v_mag;
    Vector4 q = quat_from_body_x(x_hat, last_quat_);
    last_quat_ = q;
    c.mode = MissionMode::Boost;
    c.quat_cmd = q;
    c.has_quat_cmd = true;
    return c;
}

// ===========================================================================
// PitchProgramGuidance — gravity turn (Zarchan Ch.12) + programmed θ(t)
// ===========================================================================
namespace {
// Physical envelope for a flight-path / pitch angle above the local horizon
// (Rule #32): ±90° is the absolute limit (90 = vertical, -90 = straight down).
constexpr Scalar kPitchAngleMinDeg = -90.0;
constexpr Scalar kPitchAngleMaxDeg = 90.0;
constexpr Scalar kDegToRad = 0.017453292519943295;
// Safe defaults when a config angle is non-finite (Rule #12 — never propagate
// NaN into a commanded attitude).
constexpr Scalar kDefaultGamma0Deg = 90.0;       // vertical
constexpr Scalar kDefaultBurnoutDeg = 45.0;      // 45° loft
constexpr Scalar kDefaultMinAirspeedMps = 5.0;
}  // namespace

PitchProgramGuidance::PitchProgramGuidance(PitchProgramConfig cfg) : cfg_(cfg) {
    // Rule #32 — floor seed angles to the physical envelope; a non-finite config
    // angle degrades to a safe default rather than poisoning the command.
    const Scalar g0_deg = std::isfinite(cfg.launch_flight_path_angle_deg)
                              ? std::clamp(cfg.launch_flight_path_angle_deg,
                                           kPitchAngleMinDeg, kPitchAngleMaxDeg)
                              : kDefaultGamma0Deg;
    const Scalar bo_deg = std::isfinite(cfg.burnout_pitch_deg)
                              ? std::clamp(cfg.burnout_pitch_deg,
                                           kPitchAngleMinDeg, kPitchAngleMaxDeg)
                              : kDefaultBurnoutDeg;
    gamma0_rad_ = g0_deg * kDegToRad;
    burnout_pitch_rad_ = bo_deg * kDegToRad;
    if (std::isfinite(cfg.target_bearing_deg)) {
        bearing_rad_ = cfg.target_bearing_deg * kDegToRad;
    }
    // Sanitize the derived scalars read on the hot path (Rule #12): a negative
    // or non-finite burn time disables the programmed ramp (hold γ₀, Rule #13);
    // a bad airspeed gate falls back to the default.
    if (!std::isfinite(cfg_.burn_time_s) || cfg_.burn_time_s < Scalar{0}) {
        cfg_.burn_time_s = Scalar{0};
    }
    if (!std::isfinite(cfg_.min_airspeed_mps) || cfg_.min_airspeed_mps < Scalar{0}) {
        cfg_.min_airspeed_mps = kDefaultMinAirspeedMps;
    }
    // Sanitize the Tabulated schedule (Rule #12 adversarial hardening). Copy the
    // authored points in order, rejecting any that break the invariants:
    //   - both time + pitch finite (drop NaN/Inf points),
    //   - strictly increasing time (drop a point whose time ≤ the last kept),
    //   - pitch floored to the [-90, 90]° envelope (Rule #32).
    // Angles convert to rad up-front so the hot path is a pure lerp (Rule #26).
    // Fewer than 2 valid points ⇒ DISABLE the mode: schedule_count_ = 0 so
    // compute() holds γ₀ (honest open-loop fallback, Rule #13 — never a
    // fabricated or extrapolated command).
    schedule_count_ = 0;
    const int authored = (cfg.schedule_count < 0)
                             ? 0
                             : (cfg.schedule_count > PitchProgramConfig::kMaxSchedulePoints
                                    ? PitchProgramConfig::kMaxSchedulePoints
                                    : cfg.schedule_count);
    bool bearing_schedule_all_finite = (cfg.schedule_bearing_count == cfg.schedule_count);
    for (int i = 0; i < authored; ++i) {
        const Scalar t_i = cfg.schedule_time_s[static_cast<std::size_t>(i)];
        const Scalar p_i = cfg.schedule_pitch_deg[static_cast<std::size_t>(i)];
        if (!std::isfinite(t_i) || !std::isfinite(p_i)) {
            continue;  // drop a non-finite point (Rule #12)
        }
        if (schedule_count_ > 0 &&
            t_i <= schedule_time_s_[static_cast<std::size_t>(schedule_count_ - 1)]) {
            continue;  // drop a non-increasing time (keeps the lerp well-posed)
        }
        const Scalar p_clamped =
            std::clamp(p_i, kPitchAngleMinDeg, kPitchAngleMaxDeg);  // Rule #32
        schedule_time_s_[static_cast<std::size_t>(schedule_count_)] = t_i;
        schedule_pitch_rad_[static_cast<std::size_t>(schedule_count_)] =
            p_clamped * kDegToRad;
        if (bearing_schedule_all_finite) {
            const Scalar b_i =
                cfg.schedule_bearing_deg[static_cast<std::size_t>(i)];
            if (std::isfinite(b_i)) {
                schedule_bearing_rad_[static_cast<std::size_t>(schedule_count_)] =
                    b_i * kDegToRad;
            } else {
                bearing_schedule_all_finite = false;
            }
        }
        ++schedule_count_;
    }
    schedule_has_bearing_ = bearing_schedule_all_finite;
    if (schedule_count_ < 2) {
        schedule_count_ = 0;  // disable: degenerate table ⇒ hold γ₀ (Rule #13)
        schedule_has_bearing_ = false;
    }
    if (schedule_has_bearing_ && cfg.schedule_bearing_count != cfg.schedule_count) {
        schedule_has_bearing_ = false;
    }
    JIHAD_ASSERT(std::isfinite(gamma0_rad_) && std::isfinite(burnout_pitch_rad_));
    JIHAD_ASSERT(schedule_count_ == 0 ||
                 (schedule_count_ >= 2 &&
                  schedule_count_ <= PitchProgramConfig::kMaxSchedulePoints));
}

Scalar PitchProgramGuidance::resolve_bearing_rad_(
    const std::optional<TargetState>& target) const {
    if (bearing_rad_.has_value()) {
        return *bearing_rad_;
    }
    if (target.has_value() && target->has_pos_ned_launch) {
        const Vector3 p = target->pos_ned_launch;
        // NaN-safe + degenerate-safe: only steer toward a finite, non-zero
        // horizontal offset (Rule #12 — atan2(0,0) is 0 but a NaN poisons it).
        if (std::isfinite(p(0)) && std::isfinite(p(1)) &&
            (p(0) != Scalar{0} || p(1) != Scalar{0})) {
            return std::atan2(p(1), p(0));
        }
    }
    return Scalar{0};  // due north
}

GuidanceCmd PitchProgramGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only; the program
    // owns when this law is active (segment guards). The pitch program holds
    // its launch angle γ₀ on the pad (harmless — matches the rail attitude)
    // and ramps θ(t) over its configured burn window; it no longer self-
    // gates on the physical phase.
    (void)flight_phase;
    GuidanceCmd c;

    // Record boost start once (caller-owned state → deterministic, Rule #20),
    // guarded against a non-finite sim clock (Rule #12).
    if (!t_boost_start_.has_value() && std::isfinite(nav.t)) {
        t_boost_start_ = nav.t;
    }

    Scalar brg = resolve_bearing_rad_(target);
    Scalar pitch_rad = gamma0_rad_;  // default = launch angle γ₀ (Rule #41 seed)

    if (cfg_.mode == PitchProgramMode::GravityTurn) {
        // Zarchan Ch.12: align the body +X with the velocity vector (zero AoA)
        // once airspeed develops, so gravity turns the trajectory over. Before
        // that, fall through and hold γ₀ (the turn is seeded by the launch angle).
        const Vector3 v = nav.vel_ned;
        const Scalar v_mag = v.norm();
        if (std::isfinite(v_mag) && v_mag >= cfg_.min_airspeed_mps) {
            const Vector3 x_hat = v / v_mag;
            Vector4 q = quat_from_body_x(x_hat, last_quat_);
            last_quat_ = q;
            c.mode = MissionMode::Boost;
            c.quat_cmd = q;
            c.has_quat_cmd = true;
            JIHAD_ASSERT(std::isfinite(q(0)) && std::isfinite(q(1)) &&
                         std::isfinite(q(2)) && std::isfinite(q(3)));
            return c;
        }
        // else: airspeed too low / non-finite → hold γ₀ below.
    } else if (cfg_.mode == PitchProgramMode::Tabulated) {
        // J-GNC-PITCHTAB — piecewise-linear θ(t) lookup with clamp-hold. A valid
        // schedule (≥2 sanitised points) drives the commanded pitch; a disabled
        // schedule (schedule_count_ == 0, set by the constructor for a
        // degenerate table) HOLDS γ₀ — an honest open-loop fallback, never the
        // Programmed ramp (Rule #13/#101). Guard the clock too (Rule #12).
        if (schedule_count_ >= 2 && t_boost_start_.has_value() &&
            std::isfinite(nav.t)) {
            const Scalar t_boost = nav.t - *t_boost_start_;
            pitch_rad = interp_schedule_rad_(t_boost);
            brg = interp_bearing_schedule_rad_(t_boost, brg);
        }
        // else: disabled schedule / unknown clock → hold γ₀ (Rule #13).
    } else {  // PitchProgramMode::Programmed — linear θ(t) ramp γ₀ → burnout
        if (cfg_.burn_time_s > Scalar{0} && t_boost_start_.has_value() &&
            std::isfinite(nav.t)) {
            const Scalar t_boost = nav.t - *t_boost_start_;
            // clamp keeps frac ∈ [0,1] AND turns a NaN t_boost into the floor 0
            // is NOT guaranteed by std::clamp (NaN propagates), so guard first.
            const Scalar frac = std::isfinite(t_boost)
                                    ? std::clamp(t_boost / cfg_.burn_time_s,
                                                 Scalar{0}, Scalar{1})
                                    : Scalar{0};
            pitch_rad = gamma0_rad_ + frac * (burnout_pitch_rad_ - gamma0_rad_);
        }
        // else: unknown burn time / clock → hold γ₀ (honest fallback, Rule #13).
    }

    JIHAD_ASSERT(std::isfinite(pitch_rad) && std::isfinite(brg));
    const Scalar cp = std::cos(pitch_rad);
    const Scalar sp = std::sin(pitch_rad);
    const Vector3 x_ned(cp * std::cos(brg), cp * std::sin(brg), -sp);
    Vector4 q = quat_from_body_x_horizon(x_ned, nav.quat);
    last_quat_ = q;
    c.mode = MissionMode::Boost;
    c.quat_cmd = q;
    c.has_quat_cmd = true;
    return c;
}

Scalar PitchProgramGuidance::interp_schedule_rad_(Scalar t_boost) const {
    // Precondition (guaranteed by the caller): the schedule is enabled with
    // 2..kMaxSchedulePoints strictly-increasing, finite, envelope-clamped
    // points. This keeps the body a pure lookup + lerp (Rule #26 — no heap, no
    // divisions that can trap: every denominator t_{i+1}−t_i is strictly > 0
    // because the constructor dropped non-increasing times).
    JIHAD_ASSERT(schedule_count_ >= 2 &&
                 schedule_count_ <= PitchProgramConfig::kMaxSchedulePoints);
    const std::size_t n = static_cast<std::size_t>(schedule_count_);

    // NaN-safe clamp-hold at the endpoints (Rule #12): a non-finite t_boost or
    // one at/below the first knot returns θ₀; at/above the last knot returns
    // θ_{n-1}. Guard isfinite FIRST — std::clamp propagates NaN.
    if (!std::isfinite(t_boost) || t_boost <= schedule_time_s_[0]) {
        return schedule_pitch_rad_[0];  // lower clamp-hold
    }
    if (t_boost >= schedule_time_s_[n - 1]) {
        return schedule_pitch_rad_[n - 1];  // upper clamp-hold
    }
    // Interior: find the bracketing segment [t_i, t_{i+1}] (linear scan — n ≤ 16
    // so this is bounded + branch-predictable, Rule #26) and lerp.
    for (std::size_t i = 0; i + 1 < n; ++i) {
        const Scalar t_lo = schedule_time_s_[i];
        const Scalar t_hi = schedule_time_s_[i + 1];
        if (t_boost >= t_lo && t_boost <= t_hi) {
            const Scalar dt = t_hi - t_lo;  // > 0 by construction (no /0)
            const Scalar frac = (t_boost - t_lo) / dt;
            const Scalar p_lo = schedule_pitch_rad_[i];
            const Scalar p_hi = schedule_pitch_rad_[i + 1];
            const Scalar out = p_lo + frac * (p_hi - p_lo);
            JIHAD_ASSERT(std::isfinite(out));
            return out;
        }
    }
    // Unreachable given the endpoint clamps + strictly increasing knots, but
    // return the last point rather than fall through (Rule #13/#44 — no silent
    // undefined path).
    return schedule_pitch_rad_[n - 1];
}

Scalar PitchProgramGuidance::interp_bearing_schedule_rad_(
    Scalar t_boost, Scalar fallback_bearing_rad) const {
    if (!schedule_has_bearing_ || schedule_count_ < 2) {
        return fallback_bearing_rad;
    }
    const std::size_t n = static_cast<std::size_t>(schedule_count_);
    if (!std::isfinite(t_boost) || t_boost <= schedule_time_s_[0]) {
        return schedule_bearing_rad_[0];
    }
    if (t_boost >= schedule_time_s_[n - 1]) {
        return schedule_bearing_rad_[n - 1];
    }
    for (std::size_t i = 0; i + 1 < n; ++i) {
        const Scalar t_lo = schedule_time_s_[i];
        const Scalar t_hi = schedule_time_s_[i + 1];
        if (t_boost >= t_lo && t_boost <= t_hi) {
            const Scalar frac = (t_boost - t_lo) / (t_hi - t_lo);
            const Scalar b_lo = schedule_bearing_rad_[i];
            const Scalar b_hi = schedule_bearing_rad_[i + 1];
            const Scalar out = b_lo + frac * (b_hi - b_lo);
            JIHAD_ASSERT(std::isfinite(out));
            return out;
        }
    }
    return schedule_bearing_rad_[n - 1];
}

// ===========================================================================
// Waypoint3DGuidance
// ===========================================================================
GuidanceCmd Waypoint3DGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only; the program
    // owns sequencing. Without a target there is nothing to steer toward;
    // the low-airspeed branch below keeps the pad safe (no phase gate).
    (void)flight_phase;
    GuidanceCmd c;
    if (!target.has_value()) {
        c.mode = MissionMode::Standby;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // a moving waypoint advances by its velocity; stationary waypoints and
    // t = 0 are returned unchanged (bit-identical legacy path).
    const TargetState tgt = target_state_at(*target, nav.t);

    Vector3 target_ned;
    if (tgt.has_pos_ned_launch) {
        target_ned = tgt.pos_ned_launch;
    } else {
        target_ned = geodesy::lla_to_ned_launch(
            tgt.lat, tgt.lon, tgt.alt, cfg_.launch_lat_rad,
            cfg_.launch_lon_rad, cfg_.launch_alt_m);
    }

    const Vector3 r = target_ned - nav.pos_ned;
    const Scalar r_mag = r.norm();
    // Rule #12 — poisoned geometry cannot steer: a NaN/Inf position or
    // velocity propagates through r̂, t_go and the command into the autopilot.
    // Emit no command for this tick (the I10 contract invariant).
    if (!std::isfinite(r_mag) || !Vector3(nav.vel_ned).allFinite()) {
        c.mode = MissionMode::Standby;
        return c;
    }
    if (r_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0.0;
        c.has_time_to_go = true;
        return c;
    }

    const Vector3 v = nav.vel_ned;
    const Scalar v_mag = v.norm();

    // Telemetry mode label is range-based (Terminal is emitted above when the
    // accept radius is reached); mid-flight it is Midcourse. No flight_phase.
    const MissionMode mode = MissionMode::Midcourse;

    if (v_mag < 1.0) {
        const Vector3 r_hat = r / r_mag;
        c.mode = mode;
        c.accel_cmd_ned = r_hat * cfg_.accel_cmd_max * 0.1;
        c.has_accel_cmd = true;
        return c;
    }

    const Vector3 v_hat = v / v_mag;
    const Vector3 r_hat = r / r_mag;
    const Vector3 e_cross = r_hat - v_hat;
    const Scalar tgo = r_mag / v_mag;
    Vector3 a_cmd = cfg_.K_p * (v_mag / std::max(tgo, Scalar(0.05))) * e_cross;
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
    }
    c.mode = mode;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.time_to_go = tgo;
    c.has_time_to_go = true;
    return c;
}

// ===========================================================================
// GlideGuidance + CruiseGuidance shared helpers (J-AIR.2.1 / 3.1, G3/G4)
// ===========================================================================
namespace {

// Physical envelope for an unpowered glide L/D (Rule #32): bombs/darts ≈ 1–2,
// hypersonic glide vehicles ≈ 2–4, high-aspect gliders up to ≈ 10. A non-finite
// or out-of-envelope config L/D floors to this range (atan(1/10)=5.7°,
// atan(1/0.5)=63° glide slopes).
constexpr Scalar kGlideLDMin = 0.5;
constexpr Scalar kGlideLDMax = 10.0;
constexpr Scalar kGlideTiny = 1e-9;
constexpr Scalar kGlidePi = 3.14159265358979323846;

// Resolve a target's horizontal bearing — shared by glide + cruise (Rule #23).
// Resolves the target to the current sim time (Rule #23 target_state_at) and
// returns: whether a usable target exists, the slant range, the absolute
// bearing toward it (rad, CW from north), and whether the missile is inside the
// accept radius (so the caller hands off to terminal). The glide / cruise laws
// command ATTITUDE (quaternion), so the bearing — not a lateral accel — is what
// they need: the autopilot tracks the commanded heading robustly.
struct TargetBearing {
    Scalar range_m = 0.0;
    Scalar bearing_rad = 0.0;
    // los_elevation_rad — elevation of the line-of-sight to the target above the
    // local horizon (rad, +up). Negative ⇒ the target is below the missile (the
    // normal glide/cruise terminal geometry). This is what lets a glide DIVE onto
    // a reachable target instead of holding its max-range equilibrium slope and
    // overflying it at altitude (J-AIR.2/3 realization).
    Scalar los_elevation_rad = 0.0;
    bool has_target = false;
    bool has_bearing = false;
    bool has_los = false;
    bool reached = false;
};

TargetBearing resolve_target_bearing(const NavState& nav,
                                     const std::optional<TargetState>& target,
                                     Scalar accept_radius_m,
                                     Scalar launch_lat_rad, Scalar launch_lon_rad,
                                     Scalar launch_alt_m) {
    TargetBearing out;
    if (!target.has_value()) return out;
    out.has_target = true;

    const TargetState tgt = target_state_at(*target, nav.t);
    Vector3 tgt_ned;
    if (tgt.has_pos_ned_launch) {
        tgt_ned = tgt.pos_ned_launch;
    } else {
        tgt_ned = geodesy::lla_to_ned_launch(tgt.lat, tgt.lon, tgt.alt,
                                             launch_lat_rad, launch_lon_rad,
                                             launch_alt_m);
    }
    const Vector3 r = tgt_ned - nav.pos_ned;
    const Scalar r_mag = r.norm();
    out.range_m = r_mag;
    if (!std::isfinite(r_mag)) {  // Rule #12 — non-finite range cannot steer.
        out.has_target = false;
        return out;
    }
    if (r_mag < accept_radius_m) {
        out.reached = true;
        return out;
    }
    const Scalar horiz = std::hypot(r(0), r(1));
    if (std::isfinite(horiz) && horiz > kGlideTiny) {
        out.bearing_rad = std::atan2(r(1), r(0));  // (East, North) → CW from N
        out.has_bearing = true;
        // LOS elevation above horizon: r(2) is NED-down (+down), so −r(2) is the
        // target's height above the missile. Negative ⇒ target below (dive geometry).
        const Scalar los = std::atan2(-r(2), horiz);
        if (std::isfinite(los)) {
            out.los_elevation_rad = los;
            out.has_los = true;
        }
    }
    return out;
}

// Build a body→NED attitude command pointing the nose at (bearing, elevation),
// continuity-matched to the previous quaternion. elevation = nose angle above
// the local horizon (rad); bearing = compass heading (rad, CW from north).
Vector4 attitude_from_bearing_elevation(Scalar bearing_rad, Scalar elevation_rad,
                                        const Vector4& prev_quat) {
    const Scalar ce = std::cos(elevation_rad);
    const Scalar se = std::sin(elevation_rad);
    const Vector3 x_ned(ce * std::cos(bearing_rad), ce * std::sin(bearing_rad), -se);
    return quat_from_body_x_horizon(x_ned, prev_quat);
}

}  // namespace

// ===========================================================================
// GlideGuidance (J-AIR.2.1, G3) — equilibrium-glide range management
// ===========================================================================
GlideGuidance::GlideGuidance(GlideConfig cfg) : cfg_(cfg) {
    // Rule #32 — floor L/D to the physical envelope; a non-finite config L/D
    // degrades to the MVP default 3.0 (matches glide_solver.hpp) rather than
    // poisoning the commanded glide slope (Rule #12).
    const Scalar ld = std::isfinite(cfg.lift_drag_ratio)
                          ? std::clamp(cfg.lift_drag_ratio, kGlideLDMin, kGlideLDMax)
                          : Scalar{3.0};
    cfg_.lift_drag_ratio = ld;
    // Sänger equilibrium-glide slope: γ_glide = atan(D/L) = atan(1/(L/D)).
    gamma_glide_rad_ = std::atan(Scalar{1.0} / ld);
    if (!std::isfinite(cfg_.k_gamma) || cfg_.k_gamma < Scalar{0}) cfg_.k_gamma = Scalar{0.5};
    if (!std::isfinite(cfg_.k_lateral) || cfg_.k_lateral < Scalar{0}) cfg_.k_lateral = Scalar{1.0};
    if (!std::isfinite(cfg_.alpha_trim_deg)) cfg_.alpha_trim_deg = Scalar{4.0};
    if (!std::isfinite(cfg_.max_alpha_deg) || cfg_.max_alpha_deg <= Scalar{0}) {
        cfg_.max_alpha_deg = Scalar{15.0};
    }
    if (!std::isfinite(cfg_.min_airspeed_mps) || cfg_.min_airspeed_mps < Scalar{0}) {
        cfg_.min_airspeed_mps = Scalar{5.0};
    }
    JIHAD_ASSERT(std::isfinite(gamma_glide_rad_) && gamma_glide_rad_ > 0.0);
}

GuidanceCmd GlideGuidance::compute(const NavState& nav,
                                   const std::optional<TargetState>& target,
                                   int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only; the operator's
    // guidance program owns when the glide segment is active (segment guards).
    // The airspeed floor below keeps the law safe before free flight develops
    // (no glide slope to hold at ~0 airspeed) without reading the phase.
    (void)flight_phase;
    GuidanceCmd c;

    const Vector3 v = nav.vel_ned;
    const Scalar v_mag = v.norm();
    // NaN-safe (Rule #12): a non-finite / too-slow velocity has no glide slope to
    // hold — coast (no command) until airspeed develops.
    if (!std::isfinite(v_mag) || v_mag < cfg_.min_airspeed_mps) {
        c.mode = MissionMode::Coast;
        return c;
    }

    // Current flight-path elevation above the local horizon (rad, +up):
    // fpa = atan2(−v_down, v_horiz). Descending ⇒ fpa < 0.
    const Scalar v_horiz = std::hypot(v(0), v(1));
    const Scalar fpa_above = std::atan2(-v(2), std::max(v_horiz, kGlideTiny));

    // Bearing toward the target (else hold current heading). Inside the accept
    // radius ⇒ hand off to the terminal law (Rule #23 shared resolver).
    const Scalar deg2rad = kGlidePi / 180.0;
    // Telemetry label is range-based: Terminal once the accept radius is
    // reached (below), Midcourse otherwise. No flight_phase coupling.
    MissionMode mode = MissionMode::Midcourse;
    const TargetBearing tb = resolve_target_bearing(
        nav, target, cfg_.accept_radius_m,
        cfg_.launch_lat_rad, cfg_.launch_lon_rad, cfg_.launch_alt_m);
    if (tb.has_target && tb.reached) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0.0;
        c.has_time_to_go = true;
        return c;
    }
    Scalar bearing = std::atan2(v(1), v(0));  // current heading (NaN-safe below)
    if (!std::isfinite(bearing)) bearing = 0.0;
    if (tb.has_bearing) {
        // Steer the heading toward the target bearing, rate-limited by k_lateral
        // (a fraction of the bearing error per tick) so the turn is smooth.
        Scalar dpsi = tb.bearing_rad - bearing;
        while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
        while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
        bearing += std::clamp(cfg_.k_lateral, Scalar{0}, Scalar{1}) * dpsi;
    }

    // Reference flight-path angle to TRACK (J-AIR.2 realization — glide-to-target,
    // not glide-for-range). Default = the Sänger equilibrium slope −γ_glide (the
    // SHALLOWEST sustainable descent = max range). When a target line-of-sight is
    // known, descend straight at it: γ_ref = min(los_above, −γ_glide). Both are
    // ≤ 0 (descending); `min` picks the STEEPER of the two — so a reachable
    // target (LOS steeper than the best glide) is dived onto, while a target
    // beyond glide range (LOS shallower) falls back to the best-glide slope (best
    // effort, honest short-fall — Rule #38). This is what makes the glide HIT a
    // target placed short of max reach instead of overflying it at altitude.
    Scalar gamma_ref = -gamma_glide_rad_;
    if (tb.has_los) {
        gamma_ref = std::min(tb.los_elevation_rad, -gamma_glide_rad_);
    }

    // Angle of attack to hold (nose above velocity): trim α + a γ-tracking term
    // that drives the flight path toward γ_ref. A symmetric missile can command
    // either lift sign: a close target below the current glide cone requires
    // negative α (downward lift), not merely zero lift and a slow gravity-only
    // sink. Bound both signs by the same catalog max-α envelope (Rule #32).
    // The command is an ATTITUDE — the autopilot tracks the commanded quaternion
    // robustly (a stable airframe under-tracks a perpendicular-accel demand).
    const Scalar alpha_trim_rad = cfg_.alpha_trim_deg * deg2rad;
    const Scalar max_alpha_rad = cfg_.max_alpha_deg * deg2rad;
    const Scalar fpa_err = gamma_ref - fpa_above;  // >0 ⇒ shallower than ref
    Scalar alpha_cmd = alpha_trim_rad + cfg_.k_gamma * fpa_err;
    alpha_cmd = std::clamp(alpha_cmd, -max_alpha_rad, max_alpha_rad);

    // Commanded nose elevation above horizon = velocity elevation + α.
    Scalar elevation = fpa_above + alpha_cmd;
    elevation = std::clamp(elevation, -Scalar{80.0} * deg2rad, Scalar{80.0} * deg2rad);

    const Vector4 q = attitude_from_bearing_elevation(bearing, elevation, nav.quat);
    JIHAD_ASSERT(std::isfinite(q(0)) && std::isfinite(q(1)) &&
                 std::isfinite(q(2)) && std::isfinite(q(3)));
    c.mode = mode;
    c.quat_cmd = q;
    c.has_quat_cmd = true;

    // ALSO emit a perpendicular-lift acceleration command so an ACCEL autopilot
    // (three-loop / pid — the crash-free default) realises the glide lift
    // directly. The attitude command above serves the quat-tracking family
    // (LQR/H∞ via the pass-through adapter). a_lift = g·cos(γ) (sustain) + a
    // bounded γ-correction (flatten when steeper than equilibrium), applied
    // perpendicular to velocity in the vertical plane (toward up). Lateral
    // cross-track turns the heading toward the target bearing.
    const Vector3 v_hat = v / v_mag;
    const Vector3 up_ned(0.0, 0.0, -1.0);
    Vector3 n_lift = up_ned - up_ned.dot(v_hat) * v_hat;
    const Scalar n_lift_norm = n_lift.norm();
    if (std::isfinite(n_lift_norm) && n_lift_norm > kGlideTiny) {
        n_lift /= n_lift_norm;
        const Scalar gamma_now = -fpa_above;          // below-horizon descent (rad)
        const Scalar gamma_ref_below = -gamma_ref;    // target/equilibrium descent
        // Pull up (more lift) when descending SHALLOWER than the reference (need
        // to steepen toward a closer target) ⇒ negative; reduce lift when too
        // steep ⇒ positive correction. Tracks the same γ_ref as the attitude path.
        // Rule #99: k_gamma_accel exposes the accel-path γ-tracking gain to
        // config/operator. Default 2.0 preserves the legacy hard-coded gain.
        Scalar a_corr = cfg_.k_gamma_accel * cfg_.gravity_magnitude * (gamma_now - gamma_ref_below);
        const Scalar a_corr_max = cfg_.k_gamma_accel * cfg_.gravity_magnitude;
        a_corr = std::clamp(a_corr, -a_corr_max, a_corr_max);
        const Scalar a_lift = cfg_.gravity_magnitude * std::cos(gamma_now) + a_corr;
        Vector3 a_cmd = a_lift * n_lift;
        if (tb.has_bearing && v_horiz > kGlideTiny) {
            Vector3 h_hat(-v(1), v(0), 0.0);
            h_hat /= v_horiz;
            Scalar dpsi = tb.bearing_rad - std::atan2(v(1), v(0));
            while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
            while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
            a_cmd += std::clamp(dpsi * v_mag, -cfg_.accel_cmd_max_mps2,
                                cfg_.accel_cmd_max_mps2) * h_hat;
        }
        c.accel_cmd_raw_ned = a_cmd;
        c.has_accel_cmd_raw = true;
        const Scalar a_mag = a_cmd.norm();
        if (std::isfinite(a_mag) && a_mag > cfg_.accel_cmd_max_mps2) {
            a_cmd *= cfg_.accel_cmd_max_mps2 / a_mag;
            c.accel_cmd_limited = true;
        }
        if (std::isfinite(a_cmd(0)) && std::isfinite(a_cmd(1)) && std::isfinite(a_cmd(2))) {
            c.accel_cmd_ned = a_cmd;
            c.has_accel_cmd = true;
        }
    }
    if (tb.has_target && v_mag > kGlideTiny) {
        c.time_to_go = tb.range_m / v_mag;
        c.has_time_to_go = true;
    }
    return c;
}

// ===========================================================================
// CruiseGuidance (J-AIR.3.1, G4) — level / altitude-hold cruise to a waypoint
// ===========================================================================
CruiseGuidance::CruiseGuidance(CruiseConfig cfg) : cfg_(cfg) {
    if (!std::isfinite(cfg_.k_alt) || cfg_.k_alt < Scalar{0}) cfg_.k_alt = Scalar{0.002};
    if (!std::isfinite(cfg_.k_vz) || cfg_.k_vz < Scalar{0}) cfg_.k_vz = Scalar{0.02};
    if (!std::isfinite(cfg_.k_lateral) || cfg_.k_lateral < Scalar{0}) cfg_.k_lateral = Scalar{1.0};
    if (!std::isfinite(cfg_.alpha_trim_deg)) cfg_.alpha_trim_deg = Scalar{3.0};
    if (!std::isfinite(cfg_.max_alpha_deg) || cfg_.max_alpha_deg <= Scalar{0}) {
        cfg_.max_alpha_deg = Scalar{15.0};
    }
    if (!std::isfinite(cfg_.min_airspeed_mps) || cfg_.min_airspeed_mps < Scalar{0}) {
        cfg_.min_airspeed_mps = Scalar{5.0};
    }
    // A finite, positive configured altitude is captured eagerly so the law is
    // deterministic from tick 0 (Rule #20); 0 ⇒ capture at first guided call.
    // Stored separately in config_altitude_m_ so reset() restores the SAME
    // configured altitude instead of falling back to capture-at-first-call
    // (the pre-fix init/reset asymmetry lost the sea-skim altitude on re-run).
    if (std::isfinite(cfg_.sea_skim_altitude_m) && cfg_.sea_skim_altitude_m > 0.0) {
        config_altitude_m_ = cfg_.sea_skim_altitude_m;
    } else if (std::isfinite(cfg_.cruise_altitude_m) && cfg_.cruise_altitude_m > 0.0) {
        config_altitude_m_ = cfg_.cruise_altitude_m;
    }
    held_altitude_m_ = config_altitude_m_;
}

Scalar CruiseGuidance::resolve_hold_altitude_(Scalar current_altitude_m) {
    if (!held_altitude_m_.has_value()) {
        // Capture the handoff altitude once (caller-owned, deterministic #20).
        held_altitude_m_ = std::isfinite(current_altitude_m) ? current_altitude_m
                                                             : Scalar{0};
    }
    return *held_altitude_m_;
}

GuidanceCmd CruiseGuidance::compute(const NavState& nav,
                                    const std::optional<TargetState>& target,
                                    int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only; the operator's
    // guidance program owns when the cruise segment is active (segment
    // guards), so the law steers the moment the program hands it control —
    // it no longer waits for Burnout(5). The airspeed floor below keeps it
    // safe before flight develops (was the old `flight_phase < 5` gate).
    (void)flight_phase;
    GuidanceCmd c;

    const Vector3 v = nav.vel_ned;
    const Scalar v_mag = v.norm();
    if (!std::isfinite(v_mag) || v_mag < cfg_.min_airspeed_mps) {
        c.mode = MissionMode::Coast;
        return c;
    }

    const Scalar deg2rad = kGlidePi / 180.0;
    // NavState::alt is the navigation contract's MSL altitude. In long-range
    // ECEF flight, launch-tangent -pos_ned.z accumulates Earth-curvature error.
    const Scalar alt_now = nav.alt;
    const Scalar alt_hold = resolve_hold_altitude_(alt_now);
    const Scalar alt_err = std::isfinite(alt_now) ? (alt_hold - alt_now) : Scalar{0};
    const Scalar vz_down = v(2);                      // +down (descending > 0)
    const Scalar v_horiz = std::hypot(v(0), v(1));
    const Scalar fpa_above = std::atan2(-v(2), std::max(v_horiz, kGlideTiny));

    // Bearing toward the target (else hold current heading); terminal handoff
    // inside the accept radius (shared resolver, Rule #23). Telemetry label is
    // range-based (Terminal once reached, below); Midcourse otherwise. No
    // flight_phase coupling (J-GNC-PHASE-DECOUPLE).
    MissionMode mode = MissionMode::Midcourse;
    const TargetBearing tb = resolve_target_bearing(
        nav, target, cfg_.accept_radius_m,
        cfg_.launch_lat_rad, cfg_.launch_lon_rad, cfg_.launch_alt_m);
    if (tb.has_target && tb.reached) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0.0;
        c.has_time_to_go = true;
        return c;
    }
    Scalar bearing = std::atan2(v(1), v(0));
    if (!std::isfinite(bearing)) bearing = 0.0;
    if (tb.has_bearing) {
        Scalar dpsi = tb.bearing_rad - bearing;
        while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
        while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
        bearing += std::clamp(cfg_.k_lateral, Scalar{0}, Scalar{1}) * dpsi;
    }

    // Angle of attack to hold level cruise: trim α + altitude PD. Pull the nose
    // up (more α ⇒ more lift) when below the hold altitude (alt_err > 0) or
    // descending (vz_down > 0); push down when above / climbing. The held lift
    // ≈ weight ⇒ load factor n ≈ 1 g (Rule #19 cruise baseline). α floored at 0
    // ... capped at max_alpha (stall guard, Rule #32). ATTITUDE command (robust
    // autopilot tracking).
    const Scalar alpha_trim_rad = cfg_.alpha_trim_deg * deg2rad;
    const Scalar max_alpha_rad = cfg_.max_alpha_deg * deg2rad;

    // Terminal dive (J-AIR.3 realization) — HORIZONTAL-range trigger, not LOS
    // angle. A cruise missile holds its (low) cruise altitude until it is
    // horizontally CLOSE to the target, then dives; an LOS-angle trigger fails
    // both ways (a high release dives from t=0 and overflies under thrust; a low
    // sea-skim never reaches the dive angle and overflies level). Dive once the
    // horizontal range is within a ~45° dive cone from the current altitude — i.e.
    // continuing level would overfly. Far ⇒ level altitude-hold cruise (A3 level
    // flight demonstrated en route); the descent to the cruise altitude is the
    // altitude-hold PD below.
    const Scalar horiz_to_tgt = tb.has_los
                                    ? tb.range_m * std::cos(tb.los_elevation_rad)
                                    : tb.range_m;
    // The dive cone is sized from the CRUISE (hold) altitude, not the current
    // altitude: a missile released high first DESCENDS to its cruise band (the
    // altitude-hold PD below), cruises level, and only dives in the last
    // ~alt_hold metres. Sizing it off alt_now would make a high release dive from
    // t=0 and overfly the target under thrust (the lrasm failure mode).
    const Scalar dive_range_m = std::max(alt_hold, Scalar{200.0});  // ~45° cone
    const bool diving = tb.has_los && std::isfinite(horiz_to_tgt) &&
                        (horiz_to_tgt < dive_range_m);

    // Commanded nose elevation above horizon = velocity elevation + α. Level
    // cruise: trim α + altitude PD (fpa_above ≈ 0 ⇒ nose holds α above horizon).
    // Diving: point the velocity at the target LOS + a small trim α for control.
    Scalar elevation{};
    if (diving) {
        elevation = tb.los_elevation_rad + alpha_trim_rad;
    } else {
        // Reusable altitude-hold law (Rule #23): the vertical twin of the
        // Autothrottle. Built lazily so its target is the captured hold altitude.
        // With cfg_.k_i == 0 the law is the SAME clamped PD as the legacy inline
        // expression (alpha_trim + k_alt·(alt_hold − alt_now) − k_vz·vz_down) ⇒
        // bit-exact for every existing finite-input run (Rule #20); k_i > 0 adds
        // the integral-as-trim for vehicles whose autopilot can track it.
        if (!alt_hold_law_.has_value()) {
            AltitudeHoldConfig ah;
            ah.target_altitude_m = alt_hold;
            ah.k_alt = cfg_.k_alt;
            ah.k_vz = cfg_.k_vz;
            ah.k_i = cfg_.k_i;
            ah.alpha_trim_rad = alpha_trim_rad;
            ah.max_alpha_rad = max_alpha_rad;
            ah.integral_clamp_rad = max_alpha_rad;
            alt_hold_law_.emplace(ah);
        }
        const Scalar dt_s = (last_t_s_.has_value() && nav.t > *last_t_s_)
                                ? (nav.t - *last_t_s_)
                                : Scalar{0};
        last_t_s_ = nav.t;
        const Scalar alpha_cmd = alt_hold_law_->compute(alt_now, vz_down, dt_s);
        elevation = fpa_above + alpha_cmd;
    }
    elevation = std::clamp(elevation, -Scalar{80.0} * deg2rad, Scalar{80.0} * deg2rad);

    const Vector4 q = attitude_from_bearing_elevation(bearing, elevation, nav.quat);
    JIHAD_ASSERT(std::isfinite(q(0)) && std::isfinite(q(1)) &&
                 std::isfinite(q(2)) && std::isfinite(q(3)));
    c.mode = mode;
    c.quat_cmd = q;
    c.has_quat_cmd = true;

    // ALSO emit a vertical-lift acceleration command so an ACCEL autopilot
    // (three-loop / pid — the crash-free default) realises the altitude-hold
    // lift directly (the attitude command serves the quat-tracking family).
    // Straight-and-level cruise ⇒ upward specific force = g (n ≈ 1 g, Rule #19);
    // an altitude PD pulls up below the hold altitude / when descending:
    //   a_z = −g − k·alt_err − k·vz_down   (NED down-positive)
    // In the terminal dive the vertical PD is replaced by a γ-tracking term that
    // steers the velocity onto the target LOS (same structure as the glide), so
    // an ACCEL autopilot dives onto the target instead of holding altitude.
    {
        Scalar a_z{};
        if (diving) {
            const Scalar gamma_now = -fpa_above;             // descent (rad, +)
            const Scalar gamma_ref_below = -tb.los_elevation_rad;  // LOS descent
            // Rule #99: k_gamma_accel exposes the accel-path γ-tracking gain to
            // config/operator. Default 2.0 preserves the legacy hard-coded gain.
            Scalar a_corr = cfg_.k_gamma_accel * cfg_.gravity_magnitude *
                            (gamma_now - gamma_ref_below);
            const Scalar a_corr_max = cfg_.k_gamma_accel * cfg_.gravity_magnitude;
            a_corr = std::clamp(a_corr, -a_corr_max, a_corr_max);
            a_z = -(cfg_.gravity_magnitude * std::cos(gamma_now) + a_corr);
        } else {
            // Rule #99: k_alt_accel / k_vz_accel expose the accel-path PD gains
            // to config/operator (twins of attitude-path k_alt/k_vz). Defaults
            // 0.5 / 1.5 preserve the legacy hard-coded gains ⇒ bit-exact.
            a_z = -(cfg_.gravity_magnitude)
                  - cfg_.k_alt_accel_mps2_per_m  * alt_err
                  - cfg_.k_vz_accel_mps2_per_mps * vz_down;
        }
        Vector3 a_cmd(0.0, 0.0, a_z);
        if (tb.has_bearing && v_horiz > kGlideTiny) {
            Vector3 h_hat(-v(1), v(0), 0.0);
            h_hat /= v_horiz;
            Scalar dpsi = tb.bearing_rad - std::atan2(v(1), v(0));
            while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
            while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
            a_cmd += std::clamp(dpsi * v_mag, -cfg_.accel_cmd_max_mps2,
                                cfg_.accel_cmd_max_mps2) * h_hat;
        }
        const Scalar a_mag = a_cmd.norm();
        if (std::isfinite(a_mag) && a_mag > cfg_.accel_cmd_max_mps2) {
            a_cmd *= cfg_.accel_cmd_max_mps2 / a_mag;
        }
        if (std::isfinite(a_cmd(2))) {
            c.accel_cmd_ned = a_cmd;
            c.has_accel_cmd = true;
        }
    }
    if (tb.has_target && v_mag > kGlideTiny) {
        c.time_to_go = tb.range_m / v_mag;
        c.has_time_to_go = true;
    }
    return c;
}

// ===========================================================================
// BoostAltHoldGuidance (J-M130-FIX2) — boost-phase climb / altitude-hold law
// ===========================================================================
namespace {
// M130 q̄ scale bridge (J-M130-PORT-AUDIT §5.1). The reference DOCSTRING claims
// q [kgf/cm²] = q_dyn/98066.5, but its EXECUTED code (m130_autopilot.py:472)
// divides q_dyn by 1e4 — the /98066.5 kgf path (L51) is commented-out dead code.
// Every reference coefficient (kp_per_qbar_kgf, the ±5.5·q̄ clamp, the IIR pole)
// was tuned against q_dyn/1e4 (= N/cm²), so a faithful mirror MUST divide by 1e4;
// the previous 98066.5 made every q̄-fed gain ×9.8 too weak. Anchored to the
// executed code, not the docstring (Rule #19/#35).
constexpr Scalar kM130QbarScalePa = 1.0e4;
}  // namespace

BoostAltHoldGuidance::BoostAltHoldGuidance(BoostAltHoldConfig cfg) : cfg_(cfg) {
    // Envelope-sanitise the M130 coefficients (Rule #32): non-finite or
    // negative gains fall back to the reference values so a corrupted wire
    // payload cannot invert the loop sign.
    if (!std::isfinite(cfg_.kp_per_qbar_kgf) || cfg_.kp_per_qbar_kgf < Scalar{0}) {
        cfg_.kp_per_qbar_kgf = Scalar{0.15075};
    }
    if (!std::isfinite(cfg_.ki) || cfg_.ki < Scalar{0}) cfg_.ki = Scalar{0.034};
    if (!std::isfinite(cfg_.kd) || cfg_.kd < Scalar{0}) cfg_.kd = Scalar{0.25};
    if (!std::isfinite(cfg_.err_norm_scale) || cfg_.err_norm_scale <= Scalar{0}) {
        cfg_.err_norm_scale = Scalar{1.8};
    }
    if (!std::isfinite(cfg_.integral_clamp) || cfg_.integral_clamp <= Scalar{0}) {
        cfg_.integral_clamp = Scalar{1.5};
    }
    if (!std::isfinite(cfg_.p_term_clamp_rad) || cfg_.p_term_clamp_rad <= Scalar{0}) {
        cfg_.p_term_clamp_rad = Scalar{0.15};
    }
    if (!std::isfinite(cfg_.d_term_clamp_rad) || cfg_.d_term_clamp_rad <= Scalar{0}) {
        cfg_.d_term_clamp_rad = Scalar{0.3};
    }
    if (!std::isfinite(cfg_.cmd_limit_rad) || cfg_.cmd_limit_rad <= Scalar{0}) {
        cfg_.cmd_limit_rad = Scalar{0.174533};
    }
    if (!std::isfinite(cfg_.alpha_trim_deg)) cfg_.alpha_trim_deg = Scalar{2.0};
    if (!std::isfinite(cfg_.k_lateral) || cfg_.k_lateral < Scalar{0}) {
        cfg_.k_lateral = Scalar{1.0};
    }
    if (!std::isfinite(cfg_.min_airspeed_mps) || cfg_.min_airspeed_mps < Scalar{0}) {
        cfg_.min_airspeed_mps = Scalar{5.0};
    }
    if (!std::isfinite(cfg_.max_elevation_deg) || cfg_.max_elevation_deg <= Scalar{0}) {
        cfg_.max_elevation_deg = Scalar{80.0};
    }
    // Eager capture of a finite positive configured altitude (Rule #20 —
    // deterministic from tick 0; same contract as CruiseGuidance).
    //
    // J-BOOST-ALT-HOLD-DATUM (Rule #2/#41/#101) — hold_altitude_m is authored as
    // height ABOVE THE LAUNCH SITE (AGL). The loop runs ENTIRELY in AGL: the
    // configured hold altitude stays the raw AGL value here, and compute()
    // converts the nav.alt feedback to AGL (subtracting the surveyed launch-site
    // altitude when nav.alt is MSL) before forming the ratio-normalised error.
    // Referencing BOTH sides to the launch datum keeps the error's dynamic range
    // frame-invariant: the denominator is the AGL hold height (e.g. 200 m), not
    // the MSL setpoint (~2455 m at a 2255 m site) which would otherwise crush the
    // error ~12x (the residual the earlier setpoint-reconciliation missed). On
    // the flat-NED path the datum is 0 ⇒ bit-identical (Rule #20). Mirrors a real
    // flight computer holding a QFE (height-above-field) altitude, not an MSL one.
    if (std::isfinite(cfg_.hold_altitude_m) && cfg_.hold_altitude_m > Scalar{0}) {
        config_altitude_m_ = cfg_.hold_altitude_m;
    }
    held_altitude_m_ = config_altitude_m_;
}

Scalar BoostAltHoldGuidance::resolve_hold_altitude_(Scalar current_altitude_m) {
    if (!held_altitude_m_.has_value()) {
        held_altitude_m_ = std::isfinite(current_altitude_m) ? current_altitude_m
                                                             : Scalar{0};
    }
    return *held_altitude_m_;
}

GuidanceCmd BoostAltHoldGuidance::compute(const NavState& nav,
                                          const std::optional<TargetState>& target,
                                          int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — flight_phase is TELEMETRY only; the program's
    // `burnout` exit guard owns when this law stops driving. The airspeed
    // floor below keeps the rail departure safe.
    (void)flight_phase;
    GuidanceCmd c;

    const Vector3 v = nav.vel_ned;
    const Scalar v_mag = v.norm();
    if (!std::isfinite(v_mag) || v_mag < cfg_.min_airspeed_mps) {
        c.mode = MissionMode::Coast;
        return c;
    }

    const Scalar deg2rad = kGlidePi / 180.0;
    // J-BOOST-ALT-HOLD-DATUM — run the loop in AGL. NavState::alt is MSL on the
    // long-range/ECEF nav path, so subtract the surveyed launch-site altitude to
    // recover height-above-launch; on the flat-NED path nav.alt is already pad-
    // relative ⇒ datum 0 ⇒ alt_now unchanged (Rule #20 bit-identical). The
    // density/q̄ schedule below still reads the MSL nav.alt (true local air).
    const Scalar ground_datum_m =
        (cfg_.nav_alt_is_msl && std::isfinite(cfg_.launch_alt_m))
            ? cfg_.launch_alt_m
            : Scalar{0};
    const Scalar alt_now = nav.alt - ground_datum_m;
    const Scalar alt_hold = std::max(resolve_hold_altitude_(alt_now), Scalar{1.0});
    // J-BOOST-ALT-HOLD-DATUM — dual of ground_datum_m: the air-data lookups
    // need TRUE MSL. On the flat path nav.alt is pad-relative while the
    // physics flies in site air (Simulator adds launch_altitude_m), so ADD
    // the surveyed site altitude before the ISA density/Mach derivation; on
    // the MSL/ECEF path nav.alt is already MSL ⇒ offset 0. Sea-level flat
    // sites (launch_alt_m = 0) stay bit-identical (Rule #20).
    const Scalar air_msl_offset_m =
        (!cfg_.nav_alt_is_msl && std::isfinite(cfg_.launch_alt_m))
            ? cfg_.launch_alt_m
            : Scalar{0};

    // Hand the target altitude DOWN to the control layer (Rule #102: guidance
    // decides WHERE — the hold altitude — the autopilot decides HOW to hold
    // it). When the catalog routes altitude hold through the PID-cascade
    // autopilot (alt_hold_direct_fin_output), the controller closes this
    // setpoint on fin authority via the SAME shared helper this law uses
    // (altitude_hold_pid.hpp), so the migrated gains reproduce the direct-fin
    // numbers bit-for-bit. Consumers that do not opt in ignore it —
    // has_alt_setpoint + alt_hold_kp_per_qbar>0 gate the control-layer branch,
    // so every other catalog stays bit-identical (Rule #20).
    c.alt_setpoint_m = alt_hold;        // AGL hold height (shares the launch datum)
    c.has_alt_setpoint = true;
    c.alt_datum_m = ground_datum_m;     // control-layer subtracts this to reach AGL
    c.air_alt_msl_offset_m = air_msl_offset_m;  // control-layer adds this for air data

    const Scalar vz_down = v(2);
    const Scalar v_horiz = std::hypot(v(0), v(1));
    const Scalar fpa_above = std::atan2(-v(2), std::max(v_horiz, kGlideTiny));

    // q̄ from the shared ISA helper (Rule #23 — same derivation the pid/LQR/
    // three-loop schedulers use), scaled to the M130 reference's tuning unit
    // (q_dyn/1e4 = N/cm²) so the reference coefficients apply unchanged
    // (Rule #19 anchoring — see kM130QbarScalePa). Named q_kgf for continuity
    // with the reference symbol; physically it is N/cm². The MSL offset
    // corrects the flat path's pad-relative nav.alt to true site air.
    const SchedulerAirData air =
        derive_scheduler_air_data_at_boundary(
            nav, DynamicPressureSampleBoundary::CurrentSchedulerTick,
            air_msl_offset_m);
    const Scalar q_kgf = std::isfinite(air.q_dynamic_pa)
                             ? std::max(air.q_dynamic_pa, Scalar{0}) / kM130QbarScalePa
                             : Scalar{0};

    // ── M130 _altitude_autopilot PID — SHARED core (Rule #23/#15) ────────
    // The full q̄-scheduled altitude PID (speed-scaled I, q̄-weighted-IIR D,
    // inner pitch-rate damping) lives in altitude_hold_pid.hpp so this
    // guidance-embedded path and the control-layer path (PIDCascadeAutopilot,
    // J-CTRL-ALT-HOLD) run the IDENTICAL loop and can never drift. The gains
    // mirror the M130 BoostAltHoldConfig coefficients 1:1; q_kgf is passed in
    // the M130 tuning unit (N/cm²) computed above.
    AltitudeHoldPidGains alt_gains;
    alt_gains.kp_per_qbar = cfg_.kp_per_qbar_kgf;
    alt_gains.ki = cfg_.ki;
    alt_gains.kd = cfg_.kd;
    alt_gains.err_norm_scale = cfg_.err_norm_scale;
    alt_gains.integral_clamp = cfg_.integral_clamp;
    alt_gains.p_term_clamp_rad = cfg_.p_term_clamp_rad;
    alt_gains.d_term_clamp_rad = cfg_.d_term_clamp_rad;
    alt_gains.k_rate_damp = cfg_.k_rate_damp_rad_per_radps;
    alt_gains.rate_filter_beta = cfg_.rate_filter_beta;
    alt_gains.cmd_limit_rad = cfg_.cmd_limit_rad;
    const Scalar u_cmd = altitude_hold_pid_compute(
        alt_gains, alt_pid_state_, nav.t, alt_now, alt_hold, v_mag,
        body_pitch_rate_rad_s(nav.omega_body), q_kgf);
    JIHAD_ASSERT(std::isfinite(u_cmd));

    // ── J-M130-DIRECT-FIN — fin-level output (architectural, not a bypass) ─
    // BoostAltHoldGuidance is a Stage-1 (fin-level) autopilot, mirroring
    // M130's _altitude_autopilot which writes fin deflections directly (L613:
    // delec0 = −u_cmd). This is the RIGHT primitive for altitude-hold
    // controllers on airframes with strong pitch authority: the loop
    // measures altitude error and closes on fin deflection in one shot,
    // without the cascade's accel→attitude→rate→moment→fin translation
    // (which would need per-airframe cascade retuning for adequate authority
    // at high-elevation launches). Cascade-based laws (PN, PN-biased, cruise)
    // still use the Stage-2 cascade path — the two paths coexist by design.
    // The runner picks direct-fin only when the configured execution contract
    // selects it. The quat/accel/setpoint realizations below are raw law-local
    // alternatives; canonicalization removes them before execution and trace
    // whenever direct-fin is the configured single authority domain.
    {
        const Scalar delta_pitch_rad = -u_cmd;  // M130 sign convention (L613)
        c.fin_cmd_direct = inverse_mix(delta_pitch_rad, Scalar{0}, Scalar{0},
                                       FinLayout::X);
        c.has_fin_cmd_direct = cfg_.direct_fin_output;
    }

    // ── Lateral: steer toward the target bearing (cruise parity) ─────────
    const TargetBearing tb = resolve_target_bearing(
        nav, target, /*accept_radius_m=*/Scalar{0},
        cfg_.launch_lat_rad, cfg_.launch_lon_rad, cfg_.launch_alt_m);
    Scalar bearing = std::atan2(v(1), v(0));
    if (!std::isfinite(bearing)) bearing = 0.0;
    if (tb.has_bearing) {
        Scalar dpsi = tb.bearing_rad - bearing;
        while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
        while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
        bearing += std::clamp(cfg_.k_lateral, Scalar{0}, Scalar{1}) * dpsi;
    }

    // ── Attitude realization alternative (Rule #99):
    // nose elevation = flight path + trim α + u_cmd, clamped by the
    // configurable max_elevation_deg envelope. Populated so downstream
    // consumers (attitude viewer, HUD, tests) see the intended nose
    // attitude for controller families that explicitly select this domain.
    const Scalar alpha_trim_rad = cfg_.alpha_trim_deg * deg2rad;
    Scalar elevation = fpa_above + alpha_trim_rad + u_cmd;
    const Scalar elev_lim = cfg_.max_elevation_deg * deg2rad;
    elevation = std::clamp(elevation, -elev_lim, elev_lim);
    const Vector4 q = attitude_from_bearing_elevation(bearing, elevation, nav.quat);
    JIHAD_ASSERT(std::isfinite(q(0)) && std::isfinite(q(1)) &&
                 std::isfinite(q(2)) && std::isfinite(q(3)));
    c.mode = MissionMode::Boost;
    c.quat_cmd = q;
    c.has_quat_cmd = true;

    // ── Acceleration realization alternative (Rule #99): metre-domain PD ──
    {
        const Scalar alt_err_m = std::isfinite(alt_now) ? (alt_hold - alt_now)
                                                        : Scalar{0};
        // Climb PD in NED (down-positive): pull up (more negative a_z) when
        // below the hold altitude, damp with the climb rate (vz_down +down).
        const Scalar a_z = -(cfg_.gravity_magnitude)
                           - cfg_.k_alt_accel_mps2_per_m  * alt_err_m
                           - cfg_.k_vz_accel_mps2_per_mps * vz_down;
        Vector3 a_cmd(0.0, 0.0, a_z);
        if (tb.has_bearing && v_horiz > kGlideTiny) {
            Vector3 h_hat(-v(1), v(0), 0.0);
            h_hat /= v_horiz;
            Scalar dpsi = tb.bearing_rad - std::atan2(v(1), v(0));
            while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
            while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
            a_cmd += std::clamp(dpsi * v_mag, -cfg_.accel_cmd_max_mps2,
                                cfg_.accel_cmd_max_mps2) * h_hat;
        }
        const Scalar a_mag = a_cmd.norm();
        if (std::isfinite(a_mag) && a_mag > cfg_.accel_cmd_max_mps2) {
            a_cmd *= cfg_.accel_cmd_max_mps2 / a_mag;
        }
        if (std::isfinite(a_cmd(2))) {
            c.accel_cmd_ned = a_cmd;
            c.has_accel_cmd = true;
        }
    }
    if (tb.has_target && v_mag > kGlideTiny) {
        c.time_to_go = tb.range_m / v_mag;
        c.has_time_to_go = true;
    }
    return c;
}

// ===========================================================================
// PnBiasedGuidance (J-M130-FIX3) — biased PN + impact-angle from authority entry
// ===========================================================================
PnBiasedGuidance::PnBiasedGuidance(PnBiasedConfig cfg) : cfg_(cfg) {
    // Envelope-sanitise the M130 coefficients (Rule #32): a corrupted wire
    // payload must not invert the loop sign or blow up the bias integrator.
    if (!std::isfinite(cfg_.N) || cfg_.N < Scalar{1.0}) cfg_.N = Scalar{3.0};
    if (!std::isfinite(cfg_.tau_bias_s) || cfg_.tau_bias_s <= Scalar{0}) {
        cfg_.tau_bias_s = Scalar{15.0};
    }
    if (!std::isfinite(cfg_.impact_angle_deg)) cfg_.impact_angle_deg = Scalar{-60.0};
    if (!std::isfinite(cfg_.accel_cmd_max_g) || cfg_.accel_cmd_max_g <= Scalar{0}) {
        cfg_.accel_cmd_max_g = Scalar{8.0};
    }
    if (!std::isfinite(cfg_.accel_cmd_max_mps2) || cfg_.accel_cmd_max_mps2 <= Scalar{0}) {
        cfg_.accel_cmd_max_mps2 = Scalar{300.0};
    }
    if (!std::isfinite(cfg_.accept_radius_m) || cfg_.accept_radius_m < Scalar{0}) {
        cfg_.accept_radius_m = Scalar{5.0};
    }
    if (!std::isfinite(cfg_.k_att_rad_per_mps2) || cfg_.k_att_rad_per_mps2 < Scalar{0}) {
        cfg_.k_att_rad_per_mps2 = Scalar{0.02};
    }
    // Zero is an explicit operator command: suppress the attitude bias. Only
    // an absent wire uses the struct default; negative/non-finite input is
    // invalid and falls back defensively here.
    if (!std::isfinite(cfg_.att_bias_limit_rad) || cfg_.att_bias_limit_rad < Scalar{0}) {
        cfg_.att_bias_limit_rad = Scalar{0.349};
    }
    if (!std::isfinite(cfg_.alpha_trim_deg)) cfg_.alpha_trim_deg = Scalar{0.0};
    if (!std::isfinite(cfg_.max_elevation_deg) || cfg_.max_elevation_deg <= Scalar{0}) {
        cfg_.max_elevation_deg = Scalar{85.0};
    }
    if (!std::isfinite(cfg_.min_range_floor_m) || cfg_.min_range_floor_m <= Scalar{0}) {
        cfg_.min_range_floor_m = Scalar{10.0};
    }
    if (!std::isfinite(cfg_.min_airspeed_mps) || cfg_.min_airspeed_mps < Scalar{0}) {
        cfg_.min_airspeed_mps = Scalar{1.0};
    }
    if (!std::isfinite(cfg_.k_lateral) || cfg_.k_lateral < Scalar{0}) {
        cfg_.k_lateral = Scalar{1.0};
    }
    if (!std::isfinite(cfg_.gravity_magnitude) || cfg_.gravity_magnitude <= Scalar{0}) {
        cfg_.gravity_magnitude = Scalar{9.80665};
    }
}

bool PnBiasedGuidance::initialize_reference(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    (void)flight_phase;
    if (initialized_) return true;
    if (!target.has_value() || !nav.vel_ned.allFinite() ||
        !nav.pos_ned.allFinite() || !std::isfinite(nav.t)) {
        return false;
    }

    const TargetState tgt_ext = target_state_at(*target, nav.t);
    Vector3 tgt_ned;
    if (tgt_ext.has_pos_ned_launch) {
        tgt_ned = tgt_ext.pos_ned_launch;
    } else {
        tgt_ned = geodesy::lla_to_ned_launch(
            tgt_ext.lat, tgt_ext.lon, tgt_ext.alt, cfg_.launch_lat_rad,
            cfg_.launch_lon_rad, cfg_.launch_alt_m);
    }
    const Vector3 relative_position_ned_m = tgt_ned - nav.pos_ned;
    if (!relative_position_ned_m.allFinite()) return false;

    const Scalar velocity_horizontal_mps =
        std::hypot(nav.vel_ned(0), nav.vel_ned(1));
    const Scalar range_horizontal_m =
        std::hypot(relative_position_ned_m(0), relative_position_ned_m(1));
    const Scalar flight_path_angle_rad = std::atan2(
        -nav.vel_ned(2), std::max(velocity_horizontal_mps, kGlideTiny));
    const Scalar los_elevation_rad = std::atan2(
        -relative_position_ned_m(2),
        std::max(range_horizontal_m, kGlideTiny));
    if (!std::isfinite(flight_path_angle_rad) ||
        !std::isfinite(los_elevation_rad)) {
        return false;
    }

    const Scalar impact_angle_rad =
        cfg_.impact_angle_deg * kGlidePi / Scalar{180.0};
    bref_ = (Scalar{1.0} - cfg_.N) * impact_angle_rad -
            flight_path_angle_rad + cfg_.N * los_elevation_rad;
    if (!std::isfinite(bref_)) return false;

    initialized_ = true;
    last_t_s_ = nav.t;
    b_int_ = Scalar{0};
    b1_ = Scalar{0};
    closure_.reset();
    return true;
}

GuidanceCmd PnBiasedGuidance::compute(const NavState& nav,
                                      const std::optional<TargetState>& target,
                                      int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — flight_phase is TELEMETRY only; the program's
    // segment guard owns when this law drives. A composed program initializes
    // the law at authority entry; standalone use initializes on its first call.
    (void)flight_phase;
    GuidanceCmd c;
    if (!target.has_value()) {
        c.mode = MissionMode::Standby;
        return c;
    }
    // Standalone use keeps first-call initialization. A composed program calls
    // initialize_reference() at the declared segment-entry epoch, immediately
    // before granting authority, so no unapplied bias is consumed in shadow.
    if (!initialize_reference(nav, target, flight_phase)) {
        c.mode = MissionMode::Standby;
        return c;
    }
    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23).
    const TargetState tgt_ext = target_state_at(*target, nav.t);
    Vector3 tgt_ned;
    if (tgt_ext.has_pos_ned_launch) {
        tgt_ned = tgt_ext.pos_ned_launch;
    } else {
        tgt_ned = geodesy::lla_to_ned_launch(
            tgt_ext.lat, tgt_ext.lon, tgt_ext.alt, cfg_.launch_lat_rad,
            cfg_.launch_lon_rad, cfg_.launch_alt_m);
    }

    const Vector3 v = nav.vel_ned;
    const Vector3 R = tgt_ned - nav.pos_ned;
    const Scalar R_mag = R.norm();
    const Scalar V_raw = v.norm();
    // Rule #12 — poisoned geometry/velocity cannot steer: emit no command.
    if (!std::isfinite(R_mag) || !R.allFinite() || !std::isfinite(V_raw) ||
        !v.allFinite()) {
        c.mode = MissionMode::Standby;
        return c;
    }
    const Scalar V = std::max(V_raw, cfg_.min_airspeed_mps);

    // CPA phase tracking (Zarchan Ch.2). A NaN closing term yields false.
    const Vector3 V_rel = tgt_ext.vel_ned - v;
    const Scalar R_safe = std::max(R_mag, kGlideTiny);
    const Scalar V_c = -V_rel.dot(R / R_safe);
    closure_.update(R_mag, /*closing_now=*/V_c > 0.0);

    // Active mode — the cascade gates on Standby, so every guidance law
    // that intends the autopilot to track its commands must set a non-Standby
    // mode.  Midcourse is correct for PN-class laws (loft + intercept).
    c.mode = MissionMode::Midcourse;

    // Terminal hand-off inside the accept radius.
    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0.0;
        c.has_time_to_go = true;
        return c;
    }

    // ── Planar geometry (NED, up-positive elevation) ─────────────────────
    const Scalar v_horiz = std::hypot(v(0), v(1));
    const Scalar R_horiz = std::hypot(R(0), R(1));
    const Scalar gamma = std::atan2(-v(2), std::max(v_horiz, kGlideTiny));
    const Scalar dh = -R(2);  // target altitude above missile (+ = higher)
    const Scalar lambda = std::atan2(dh, std::max(R_horiz, kGlideTiny));
    const Scalar r_los = std::max(R_mag, cfg_.min_range_floor_m);

    // ── M130 pn2 bias integrator (Bref) ──────────────────────────────────
    const Scalar dt = (last_t_s_.has_value() && nav.t > *last_t_s_)
                          ? (nav.t - *last_t_s_)
                          : Scalar{0};
    last_t_s_ = nav.t;
    const Scalar e_bias = bref_ - b_int_;
    Scalar b1 = e_bias / cfg_.tau_bias_s;
    const Scalar b1_max = cfg_.accel_cmd_max_g * cfg_.gravity_magnitude / V;
    b1 = std::clamp(b1, -b1_max, b1_max);
    if (!std::isfinite(b1)) b1 = Scalar{0};
    b_int_ += b1 * dt;
    b1_ = b1;

    // The program contract forbids shadow evolution for this command-effect
    // integrator: every increment of b_int must correspond to a bias command
    // delivered while this law owns authority. Measurement validity remains a
    // separate gate; a blind seeker must never steer from truth.
    if (nav.has_los_rate_meas && !nav.los_rate_meas_ned.allFinite()) {
        c.mode = MissionMode::Standby;
        return c;
    }
    if (nav.seeker_gated && !nav.has_los_rate_meas) {
        c.mode = MissionMode::Coast;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        return c;
    }

    // ── PN + bias perpendicular-acceleration command ─────────────────────
    const Scalar sin_diff = std::sin(gamma - lambda);
    Scalar lambda_dot = -V * sin_diff / r_los;
    if (nav.has_los_rate_meas) {
        // For u=(cos(lambda)cos(psi), cos(lambda)sin(psi), -sin(lambda))
        // in NED, the elevation rate is omega_LOS·h_hat, where h_hat is the
        // horizontal normal to the current LOS plane. Use the truth LOS only
        // to define that plane; the steering rate itself comes from the
        // seeker measurement.
        if (R_horiz > kGlideTiny) {
            const Vector3 h_hat(-R(1) / R_horiz, R(0) / R_horiz, 0.0);
            lambda_dot = Vector3(nav.los_rate_meas_ned).dot(h_hat);
        } else {
            lambda_dot = Scalar{0};
        }
        if (!std::isfinite(lambda_dot)) {
            c.mode = MissionMode::Standby;
            return c;
        }
    }
    const Scalar gamma_dot = cfg_.N * lambda_dot;
    Scalar a_com = gamma_dot * V + b1_ * V;
    const Scalar a_com_lim = cfg_.accel_cmd_max_g * cfg_.gravity_magnitude;
    a_com = std::clamp(a_com, -a_com_lim, a_com_lim);
    if (!std::isfinite(a_com)) a_com = Scalar{0};

    // Vertical-plane "up" normal: for a top-attack/loft law, positive a_com
    // must push the flight path UP (climb) without introducing lateral bias.
    // We use a pure NED-up unit vector — projecting through the current
    // velocity would fold any lateral drift back into n_up and reinforce it
    // (positive-feedback → 900m east miss on a straight-ahead engagement).
    // Horizontal steering is the job of the lateral bearing term below.
    Vector3 n_up(0.0, 0.0, -1.0);
    const Scalar g_comp =
        cfg_.gravity_compensation ? cfg_.gravity_magnitude * std::cos(gamma)
                                  : Scalar{0};
    Vector3 a_cmd = (a_com + g_comp) * n_up;

    // ── Lateral: steer toward the target bearing (cruise/glide parity) ───
    const TargetBearing tb = resolve_target_bearing(
        nav, target, /*accept_radius_m=*/Scalar{0}, cfg_.launch_lat_rad,
        cfg_.launch_lon_rad, cfg_.launch_alt_m);
    Scalar bearing = std::atan2(v(1), v(0));
    if (!std::isfinite(bearing)) bearing = 0.0;
    if (tb.has_bearing && v_horiz > kGlideTiny) {
        Vector3 h_hat(-v(1), v(0), 0.0);
        h_hat /= v_horiz;
        Scalar dpsi = tb.bearing_rad - std::atan2(v(1), v(0));
        while (dpsi > kGlidePi) dpsi -= 2.0 * kGlidePi;
        while (dpsi < -kGlidePi) dpsi += 2.0 * kGlidePi;
        const Scalar k_lat = std::clamp(cfg_.k_lateral, Scalar{0}, Scalar{1});
        a_cmd += std::clamp(k_lat * dpsi * V, -cfg_.accel_cmd_max_mps2,
                            cfg_.accel_cmd_max_mps2) *
                 h_hat;
        bearing += k_lat * dpsi;
    }

    // Hard NED clamp (belt-and-suspenders over the g clamp).
    const Scalar a_mag = a_cmd.norm();
    if (std::isfinite(a_mag) && a_mag > cfg_.accel_cmd_max_mps2) {
        a_cmd *= cfg_.accel_cmd_max_mps2 / a_mag;
    }
    if (a_cmd.allFinite()) {
        c.accel_cmd_ned = a_cmd;
        c.has_accel_cmd = true;
    }

    // ── Attitude twin (Rule #99): a_com folds into the commanded nose
    // elevation so the operator input reaches the attitude autopilot too.
    const Scalar deg2rad = kGlidePi / Scalar{180.0};
    const Scalar alpha_trim_rad = cfg_.alpha_trim_deg * deg2rad;
    Scalar att_bias = std::clamp(cfg_.k_att_rad_per_mps2 * a_com,
                                 -cfg_.att_bias_limit_rad,
                                 cfg_.att_bias_limit_rad);
    if (!std::isfinite(att_bias)) att_bias = Scalar{0};
    Scalar elevation = gamma + alpha_trim_rad + att_bias;
    const Scalar elev_lim = cfg_.max_elevation_deg * deg2rad;
    elevation = std::clamp(elevation, -elev_lim, elev_lim);
    const Vector4 q = attitude_from_bearing_elevation(bearing, elevation, nav.quat);
    if (q.allFinite()) {
        c.quat_cmd = q;
        c.has_quat_cmd = true;
    }

    if (V > kGlideTiny) {
        c.time_to_go = R_mag / V;
        c.has_time_to_go = true;
    }
    return c;
}

// ===========================================================================
// ProportionalNavigationGuidance
// ===========================================================================
ProportionalNavigationGuidance::ProportionalNavigationGuidance(PNConfig cfg)
    : cfg_(cfg),
      los_rate_filter_(
          cfg.los_rate_filter_cutoff_hz > 0.0
              ? FirstOrderIir<Vector3>::from_cutoff_hz(
                    cfg.los_rate_filter_cutoff_hz)
              : FirstOrderIir<Vector3>::disabled()) {
    // Raw struct floor (N ≥ 1): the law is defined for N ≥ 1; this guards
    // internal/test callers that construct PNConfig directly. The OPERATOR floor
    // is higher — the run-wire GuidanceParams.pn_gain enforces ge=2.0 (PN does
    // not converge for N ≤ 2) and the wizard/UI clamp to [2, 10]. Zarchan Ch.6:
    // N ≥ 3 (constant), N > 3 (ramp), N = 5 (parabolic) to null the miss.
    if (cfg_.N < 1.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument("PN constant N must be >= 1"));
    }
    // Defensive — `from_cutoff_hz` throws on out-of-envelope values
    // (Rule #32 PHYSICAL_ENVELOPE), but we double-check here so the
    // PNConfig contract is enforced at the gate even if a future caller
    // mutates the field after construction via the pybind setter.
    if (cfg_.los_rate_filter_cutoff_hz < 0.0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PNConfig.los_rate_filter_cutoff_hz must be >= 0 "
            "(0 = disabled, > 0 enables Zarchan §8 fading memory)"));
    }
}

GuidanceCmd ProportionalNavigationGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    // J-GNC-PHASE-DECOUPLE — `flight_phase` is TELEMETRY only; the operator's
    // guidance program owns when PN is active (segment guards). With no target
    // there is nothing to home on; otherwise PN computes its command the
    // moment the program engages it (was gated on Burnout(5)).
    (void)flight_phase;
    GuidanceCmd c;
    has_los_rate_diagnostics_ = false;
    last_los_rate_filter_applied_ = false;
    last_los_rate_raw_ = Vector3::Zero();
    last_los_rate_filtered_ = Vector3::Zero();
    if (!target.has_value()) {
        c.mode = MissionMode::Standby;
        return c;
    }

    // Resolve the target to the current sim time (Zarchan Ch.2 / Rule #23):
    // advance pos_ned_launch by vel_ned over the elapsed flight time so R and
    // V_rel below describe the same instant. Stationary targets and t = 0 are
    // returned unchanged (bit-identical legacy path).
    const TargetState tgt_ext = target_state_at(*target, nav.t);

    Vector3 tgt_ned;
    if (tgt_ext.has_pos_ned_launch) {
        tgt_ned = tgt_ext.pos_ned_launch;
    } else {
        tgt_ned = geodesy::lla_to_ned_launch(
            tgt_ext.lat, tgt_ext.lon, tgt_ext.alt, cfg_.launch_lat_rad,
            cfg_.launch_lon_rad, cfg_.launch_alt_m);
    }

    const Vector3 R = tgt_ned - nav.pos_ned;
    const Vector3 V_rel = tgt_ext.vel_ned - nav.vel_ned;
    const Scalar R_mag = R.norm();

    // Rule #12 — poisoned geometry cannot steer: a NaN/Inf position or
    // velocity propagates through R̂, V_c and ω_LOS into the command (the
    // NaN V_c slips past `V_c <= 0` — IEEE 754 comparisons are false — and
    // reaches the closing-branch math). Emit no command for this tick.
    if (!std::isfinite(R_mag) || !V_rel.allFinite()) {
        c.mode = MissionMode::Standby;
        return c;
    }

    if (R_mag < cfg_.accept_radius_m) {
        c.mode = MissionMode::Terminal;
        c.accel_cmd_raw_ned = Vector3::Zero();
        c.has_accel_cmd_raw = true;
        c.accel_cmd_ned = Vector3::Zero();
        c.has_accel_cmd = true;
        c.time_to_go = 0.0;
        c.has_time_to_go = true;
        return c;
    }

    const Vector3 R_hat = R / R_mag;
    const Scalar V_c = -V_rel.dot(R_hat);
    // Track the closest-point-of-approach phase (Zarchan Ch.2). `closing_now`
    // is the PN closing predicate; a NaN V_c yields false (IEEE 754) so a
    // poisoned tick never marks the engagement as closing (Rule #12).
    closure_.update(R_mag, /*closing_now=*/V_c > 0.0);

    // J-R7.CH8.1 — BLIND-SEEKER predicate: a gating seeker is wired and has
    // never acquired (no measured LOS rate). Every command path that consumes
    // TRUTH target information (not just the LOS rate) must be gated by this,
    // otherwise a missile whose seeker cannot see the target still steers at
    // it (defeating the operator's FOV/range spec). Used below to gate the
    // pre-closure acquisition beam-rider and the APN truth-accel fallback.
    const bool seeker_blind = nav.seeker_gated && !nav.has_los_rate_meas;

    Vector3 omega_LOS;
    Vector3 omega_LOS_raw = Vector3::Zero();
    if (nav.has_los_rate_meas) {
        // MAJOR-A closure — realistic homing loop (Zarchan Ch.3 Fig 3.1). A
        // seeker measured the LOS, differentiated it, and the noise filter
        // smoothed the rate UPSTREAM (SeekerLosModel in the ClosedLoopRunner),
        // so proportional navigation consumes that measurement directly — no
        // second filtering stage. The closing predicate, V_c and R̂ stay from
        // the geometry (Zarchan's simplest loop treats range/closing-speed as
        // known; the noisy quantity is the LOS rate). Legacy callers leave
        // has_los_rate_meas false and keep the bit-exact ideal path below.
        // After a BREAK-LOCK this is the last good rate held by the runner's ZOH
        // (J-R7.CH8.1) — PN coasts on the stale rate; the terminal miss grows.
        omega_LOS_raw = Vector3(nav.los_rate_meas_ned);
        omega_LOS = omega_LOS_raw;
        has_los_rate_diagnostics_ = true;
    } else if (nav.seeker_gated) {
        // J-R7.CH8.1 — a GATING seeker (FOV/range) that NEVER acquired the
        // target (out of FOV / beyond detection range from launch): there is no
        // measured LOS, and we must NOT fall back to the ideal truth LOS below
        // (that would defeat the seeker and let a blind missile intercept). The
        // homing loop COASTS: zero LOS rate ⇒ zero PN lateral command ⇒
        // ballistic flight ⇒ the realistic "blind seeker misses" outcome. This
        // is the runtime gate that makes the operator's FOV/range spec actually
        // govern the intercept (closes MOCK_DEBT::seeker-acquisition-not-gating-
        // guidance). Rule #12: a finite zero, never a poisoned value.
        omega_LOS = Vector3::Zero();
    } else if (los_rate_filter_.mode() ==
               FirstOrderIir<Vector3>::Mode::kDisabled) {
        // J-R7.36.x — Zarchan §8 fading-memory smoothing on ω_LOS.
        // When `cfg_.los_rate_filter_cutoff_hz == 0.0` the filter is in
        // Mode::kDisabled and `update()` returns the raw input unchanged,
        // so the legacy bit-exact PN command path is preserved.
        omega_LOS_raw = R.cross(V_rel) / (R_mag * R_mag);
        omega_LOS = omega_LOS_raw;
        has_los_rate_diagnostics_ = true;
    } else {
        omega_LOS_raw = R.cross(V_rel) / (R_mag * R_mag);
        // dt for the Ts-aware filter: difference between successive nav.t.
        // First call after reset uses the configured nominal cutoff with a
        // 1 ms dt as a safe default (matches the canonical 1 kHz autopilot
        // tick); subsequent calls use the actual sim-time delta.
        // (Rule #20 — sim time only, never wall clock.)
        Scalar dt_s = 0.001;
        if (last_nav_t_.has_value()) {
            const Scalar candidate = nav.t - *last_nav_t_;
            // Reject non-monotonic / out-of-envelope deltas: a sim restart
            // (nav.t resets to zero) or a sample skip should re-seed the
            // filter, not corrupt it. Inside the envelope, use the actual
            // delta.
            if (std::isfinite(candidate) &&
                candidate >= kFirstOrderIirDtMinS &&
                candidate <= kFirstOrderIirDtMaxS) {
                dt_s = candidate;
            } else {
                los_rate_filter_.reset();  // re-seed on next sample
            }
        }
        omega_LOS = los_rate_filter_.update(omega_LOS_raw, dt_s);
        has_los_rate_diagnostics_ = true;
        last_los_rate_filter_applied_ = true;
        last_nav_t_ = nav.t;
    }
    last_los_rate_raw_ = omega_LOS_raw;
    last_los_rate_filtered_ = omega_LOS;

    Vector3 a_cmd = Vector3::Zero();
    MissionMode mode = MissionMode::Standby;
    if (V_c <= 0.0) {
        // Not closing. Zarchan Ch.2 resolves the engagement at the V_c sign
        // change (closest point of approach). Two cases:
        if (closure_.has_begun_closing()) {
            // Was closing, now receding → past CPA. The 6-DOF loop cannot
            // terminate like the textbook 2-D sim, so COAST (no lateral
            // command) instead of commanding max-g along the LOS toward a
            // receding target — that pursuit thrashes the airframe and masks
            // the miss. PN resumes automatically if V_c recovers (> 0), so a
            // transient closing-velocity dip on a maneuvering target does not
            // abandon a still-winnable intercept.
            a_cmd = Vector3::Zero();
            mode = MissionMode::Coast;
        } else if (seeker_blind) {
            // J-R7.CH8.1 — a blind seeker has no target bearing, so the
            // acquisition beam-rider (which steers along the TRUTH R̂) must
            // not fire: that would let a missile that never saw the target
            // home on privileged geometry. Coast instead (ballistic), the
            // same outcome as the gated closing branch (ω_LOS = 0).
            a_cmd = Vector3::Zero();
            mode = MissionMode::Coast;
        } else {
            // Pre-closure acquisition: bias toward the target to establish a
            // collision course (legacy beam-rider — unchanged behaviour for
            // the never-yet-closed geometry).
            a_cmd = cfg_.accel_cmd_max * R_hat;
            mode = MissionMode::Intercept;
        }
    } else {
        a_cmd = cfg_.N * V_c * omega_LOS.cross(R_hat);

        if (cfg_.use_apn) {
            // J-R7.CH7.5 (Zarchan Ch.7) — APN augments with the TARGET maneuver
            // (½·N·a_T,perp). Consume the three-state target-maneuver estimator's
            // output (NavState::target_accel_est_ned) when the opt-in estimator
            // is wired in the runner; otherwise fall back to the supplied target
            // acceleration (truth in the sim — the deterministic default). The
            // estimator closes the Ch.7 gap that angle-only sensing cannot
            // estimate the maneuver: a radar seeker's range × LOS pseudo-
            // measurement + the known missile accel isolates a_T.
            // J-R7.CH8.1 — a blind seeker has no maneuver observability, so
            // the truth-accel fallback is gated too: estimator output (built
            // from real seeker samples) is always legitimate; the truth
            // TargetState accel is only legitimate when no gating seeker is
            // wired (the deterministic legacy sim default).
            Vector3 a_t = Vector3::Zero();
            if (nav.has_target_accel_est) {
                a_t = Vector3(nav.target_accel_est_ned);
            } else if (!seeker_blind) {
                a_t = Vector3(tgt_ext.accel_ned);
            }
            const Vector3 a_t_perp = a_t - a_t.dot(R_hat) * R_hat;
            a_cmd += 0.5 * cfg_.N * a_t_perp;
        }

        if (cfg_.gimbal_angle_compensation) {
            const Vector3 v_m = nav.vel_ned;
            const Scalar v_m_norm = v_m.norm();
            if (v_m_norm > 1.0) {
                const Scalar cos_phi = v_m.dot(R_hat) / v_m_norm;
                const Scalar cos_phi_eff = std::max(cfg_.cos_phi_min, cos_phi);
                a_cmd /= cos_phi_eff;
            }
        }

        if (cfg_.gravity_compensation) {
            // Specific-force gravity compensation — shared single source of
            // truth (gravity_comp.hpp, J-R7.45 sign). The autopilot regulates
            // specific force (gravity excluded; the EOM applies it separately),
            // so the term commands an UPWARD acceleration. Bit-identical to the
            // former `a_cmd -= g_perp` since `+= (−g_perp)` ≡ `-= g_perp`.
            a_cmd += gravity_compensation_accel(cfg_.gravity_magnitude, R_hat);
        }

        // Telemetry label is range-based (Terminal is emitted above once the
        // accept radius is reached); Intercept while closing. No flight_phase.
        mode = MissionMode::Intercept;
    }

    c.accel_cmd_raw_ned = a_cmd;
    c.has_accel_cmd_raw = true;
    const Scalar a_mag = a_cmd.norm();
    if (a_mag > cfg_.accel_cmd_max) {
        a_cmd *= cfg_.accel_cmd_max / a_mag;
        c.accel_cmd_limited = true;
    }

    c.mode = mode;
    c.accel_cmd_ned = a_cmd;
    c.has_accel_cmd = true;
    c.los_los_rate = omega_LOS;
    c.has_los_los_rate = true;
    if (V_c > 0.1) {
        c.time_to_go = R_mag / V_c;
        c.has_time_to_go = true;
    }
    return c;
}

// ===========================================================================
// PhaseDrivenGuidance
// ===========================================================================
PhaseDrivenGuidance::PhaseDrivenGuidance(
    std::vector<PhaseRange> schedule,
    std::shared_ptr<GuidanceLaw> fallback,
    std::optional<Scalar> transition_rate_limit)
    : schedule_(std::move(schedule)),
      fallback_(fallback ? fallback : std::make_shared<PassthroughGuidance>()),
      transition_rate_limit_(transition_rate_limit) {
    if (transition_rate_limit_.has_value() &&
        (!std::isfinite(*transition_rate_limit_) ||
         *transition_rate_limit_ < Scalar{0})) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PhaseDrivenGuidance transition limit must be finite and non-negative"));
    }
    const auto validate_law = [&](const std::shared_ptr<GuidanceLaw>& law) {
        if (!law) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "PhaseDrivenGuidance schedule contains a null law"));
        }
        const GuidanceExecutionContract contract = law->execution_contract();
        if (!guidance_output_contract_is_valid(
                contract.output_domain, contract.output_composition,
                contract.preferred_output_domain)) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "PhaseDrivenGuidance child has an invalid output contract"));
        }
        if (transition_rate_limit_.has_value() &&
            !((contract.output_domain == GuidanceOutputDomain::AccelerationNed &&
               contract.output_composition == GuidanceOutputComposition::Single) ||
              (contract.output_domain == GuidanceOutputDomain::Dynamic &&
               contract.output_composition == GuidanceOutputComposition::None))) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "PhaseDrivenGuidance m/s^3 slew limit requires acceleration-only children"));
        }
    };
    for (const PhaseRange& range : schedule_) validate_law(range.law);
    validate_law(fallback_);
}

void PhaseDrivenGuidance::reset() {
    last_accel_.reset();
    last_law_name_.clear();
    transition_blending_ = false;
    last_active_law_ = nullptr;
    for (auto& r : schedule_) r.law->reset();
    if (fallback_) fallback_->reset();
}

GuidanceLaw& PhaseDrivenGuidance::select_law(int flight_phase) {
    for (auto& r : schedule_) {
        if (flight_phase >= r.low && flight_phase <= r.high) return *r.law;
    }
    return *fallback_;
}

GuidanceCmd PhaseDrivenGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    GuidanceLaw& law = select_law(flight_phase);
    last_active_law_ = &law;
    GuidanceCmd cmd = canonicalize_guidance_command(
        law.compute(nav, target, flight_phase), law.active_output_domain(),
        law.active_output_composition());

    // Law-handoff slew limiter. The pre-fix version clamped ONLY on the tick
    // the law name changed, so the full command step landed unlimited one tick
    // later (the limiter merely delayed the slam it was meant to prevent).
    // Now the blend LATCHES at the switch and keeps clamping the per-tick step
    // until the new law's command is within the limit — a true multi-tick
    // slew from the old command to the new one.
    if (transition_rate_limit_.has_value() && cmd.has_accel_cmd &&
        last_accel_.has_value()) {
        if (last_law_name_ != law.name()) transition_blending_ = true;
        if (transition_blending_) {
            Vector3 delta = cmd.accel_cmd_ned - *last_accel_;
            const Scalar d_mag = delta.norm();
            if (d_mag > *transition_rate_limit_) {
                if (!cmd.has_accel_cmd_raw) {
                    cmd.accel_cmd_raw_ned = cmd.accel_cmd_ned;
                    cmd.has_accel_cmd_raw = true;
                }
                delta *= *transition_rate_limit_ / d_mag;
                cmd.accel_cmd_ned = *last_accel_ + delta;
                cmd.accel_cmd_limited = true;
            } else {
                transition_blending_ = false;  // converged — hand over fully
            }
        }
    }

    if (cmd.has_accel_cmd) {
        last_accel_ = cmd.accel_cmd_ned;
    }
    last_law_name_ = law.name();
    return cmd;
}

GuidanceDiagnostics PhaseDrivenGuidance::diagnostics_snapshot() const noexcept {
    if (last_active_law_ != nullptr) {
        return last_active_law_->diagnostics_snapshot();
    }
    if (fallback_) {
        return fallback_->diagnostics_snapshot();
    }
    return {};
}

// ===========================================================================
// GuidanceProgramGuidance — guard-driven guidance sequencer (flight program)
// ===========================================================================
namespace {
// Mirror of dynamics::FlightPhase ordinals consumed by the guard evaluator.
// Kept as local constants (not an #include of dynamics/flight_phase.hpp) so the
// gnc layer stays free of a dynamics dependency — the same convention the other
// guidance laws already use when they gate on `flight_phase >= 5`. FlightPhase
// is a CLOSED enum (Rule #24), so these ordinals are stable.
constexpr int kFlightPhaseLaunch = 3;   // FlightPhase::Launch  (ignited, powered)
constexpr int kFlightPhaseBurnout = 5;  // FlightPhase::Burnout
constexpr Scalar kMaxGuardDwellS = 60.0;
constexpr Scalar kMaxHandoffDurationS = 30.0;
constexpr Scalar kMaxHandoffSlewRateMps3 = 10000.0;

Scalar smoothstep01(Scalar x) noexcept {
    const Scalar a = std::clamp(x, Scalar{0}, Scalar{1});
    return a * a * (Scalar{3} - Scalar{2} * a);
}
}  // namespace

// Shared guard evaluator (SSOT, Rule #23) — see guidance.hpp GuardContext doc.
bool evaluate_guard(GuidanceGuard guard, Scalar guard_value, const NavState& nav,
                    int flight_phase, const GuardContext& ctx) noexcept {
    // NaN-safe by construction: every comparison against a non-finite
    // guard_value or telemetry value evaluates false (IEEE 754) (Rule #12).
    const Scalar v = guard_value;
    switch (guard) {
        case GuidanceGuard::Immediate:
        case GuidanceGuard::Manual:
            return false;  // non-conditional sentinels — consumer interprets
        case GuidanceGuard::TimeSinceStart:
            return nav.t >= v;
        case GuidanceGuard::TimeSinceIgnition:
            return ctx.t_ignition.has_value() && (nav.t - *ctx.t_ignition) >= v;
        case GuidanceGuard::AltitudeAbove:
            return nav.alt >= v;
        case GuidanceGuard::AltitudeBelow:
            return nav.alt <= v;
        case GuidanceGuard::VelocityAbove:
            return Vector3(nav.vel_ned).norm() >= v;
        case GuidanceGuard::VelocityBelow:
            return Vector3(nav.vel_ned).norm() <= v;
        case GuidanceGuard::Burnout:
            return flight_phase >= kFlightPhaseBurnout;
        case GuidanceGuard::FlightPhaseReached:
            return std::isfinite(v) && flight_phase >= static_cast<int>(v);
        case GuidanceGuard::RangeToGoBelow:
            // Context-gated: both the guidance sequencer and seeker supply a
            // range derived from data available at their respective compute
            // sites. Missing/non-finite context fails closed (IEEE comparison).
            return ctx.range_to_target_m.has_value() &&
                   *ctx.range_to_target_m <= v;
    }
    return false;  // unreachable for a valid closed enum
}

GuidanceProgramGuidance::GuidanceProgramGuidance(
    std::optional<Scalar> transition_rate_limit)
    : transition_rate_limit_(transition_rate_limit) {
    if (transition_rate_limit_.has_value() &&
        (!std::isfinite(*transition_rate_limit_) ||
         *transition_rate_limit_ < Scalar{0} ||
         *transition_rate_limit_ > kMaxHandoffSlewRateMps3)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "GuidanceProgramGuidance slew rate must be finite and within its physical envelope"));
    }
}

bool GuidanceProgramGuidance::add_segment(GuidanceGuard guard,
                                          Scalar guard_value,
                                          std::shared_ptr<GuidanceLaw> law) {
    return add_segment_with_contract(
        guard, guard_value, GuidanceReferenceEpoch::LawDefault,
        GuidancePreactivationPolicy::LawDefault,
        GuidanceResetPolicy::LawDefault, Scalar{0},
        GuidanceHandoffKind::Immediate, Scalar{0}, Scalar{0}, std::move(law));
}

bool GuidanceProgramGuidance::add_segment_with_contract(
    GuidanceGuard guard, Scalar guard_value,
    GuidanceReferenceEpoch reference_epoch,
    GuidancePreactivationPolicy preactivation,
    GuidanceResetPolicy reset_policy, Scalar guard_dwell_s,
    GuidanceHandoffKind handoff_kind, Scalar handoff_duration_s,
    Scalar handoff_slew_rate_mps3, std::shared_ptr<GuidanceLaw> law) {
    JIHAD_ASSERT(law != nullptr);  // a segment without a law is a programming error
    if (count_ >= kMaxGuidanceSegments || law == nullptr) return false;
    const auto guard_raw = static_cast<std::uint8_t>(guard);
    const auto reference_raw = static_cast<std::uint8_t>(reference_epoch);
    const auto preactivation_raw = static_cast<std::uint8_t>(preactivation);
    const auto reset_raw = static_cast<std::uint8_t>(reset_policy);
    const auto handoff_raw = static_cast<std::uint8_t>(handoff_kind);
    if (guard_raw > static_cast<std::uint8_t>(GuidanceGuard::RangeToGoBelow) ||
        reference_raw >
            static_cast<std::uint8_t>(GuidanceReferenceEpoch::SegmentEntry) ||
        preactivation_raw > static_cast<std::uint8_t>(
                                GuidancePreactivationPolicy::FullStateEvolution) ||
        reset_raw > static_cast<std::uint8_t>(GuidanceResetPolicy::SegmentEntry) ||
        handoff_raw >
            static_cast<std::uint8_t>(GuidanceHandoffKind::Crossfade)) {
        return false;
    }
    if (!std::isfinite(guard_dwell_s) || guard_dwell_s < Scalar{0} ||
        guard_dwell_s > kMaxGuardDwellS ||
        !std::isfinite(handoff_duration_s) || handoff_duration_s < Scalar{0} ||
        handoff_duration_s > kMaxHandoffDurationS ||
        !std::isfinite(handoff_slew_rate_mps3) ||
        handoff_slew_rate_mps3 < Scalar{0} ||
        handoff_slew_rate_mps3 > kMaxHandoffSlewRateMps3) {
        return false;
    }
    if ((handoff_kind == GuidanceHandoffKind::Crossfade &&
         handoff_duration_s <= Scalar{0}) ||
        (handoff_kind == GuidanceHandoffKind::Immediate &&
         handoff_duration_s != Scalar{0})) {
        return false;
    }

    const GuidanceExecutionContract contract = law->execution_contract();
    if (!guidance_output_contract_is_valid(
            contract.output_domain, contract.output_composition,
            contract.preferred_output_domain)) {
        return false;
    }
    // Crossfade has no implicit adapter or unit conversion. Alternative
    // contracts require an explicit downstream selector, which the authored
    // handoff does not carry, so they are rejected rather than blending an
    // arbitrary channel. Single and compound contracts must match exactly.
    if (handoff_kind == GuidanceHandoffKind::Crossfade) {
        if (count_ == 0u ||
            !guidance_crossfade_contracts_compatible(
                segments_[count_ - 1u].output_domain,
                segments_[count_ - 1u].output_composition,
                contract.output_domain, contract.output_composition)) {
            return false;
        }
    }
    // The only authored slew unit is m/s^3. It is meaningful solely for a
    // single NED-acceleration authority channel.
    if ((handoff_slew_rate_mps3 > Scalar{0} ||
         transition_rate_limit_.has_value()) &&
        (contract.output_domain != GuidanceOutputDomain::AccelerationNed ||
         contract.output_composition != GuidanceOutputComposition::Single)) {
        return false;
    }
    if (handoff_slew_rate_mps3 > Scalar{0} &&
        (count_ == 0u ||
         segments_[count_ - 1u].output_domain !=
             GuidanceOutputDomain::AccelerationNed ||
         segments_[count_ - 1u].output_composition !=
             GuidanceOutputComposition::Single)) {
        // A jerk-limited handoff requires acceleration on BOTH sides.  If the
        // previous segment has no acceleration authority, apply_slew_limit()
        // has no physical initial value and would silently deliver the full
        // step despite a configured m/s^3 promise.
        return false;
    }
    const GuidanceReferenceEpoch resolved_reference =
        reference_epoch == GuidanceReferenceEpoch::LawDefault
            ? contract.reference_epoch
            : reference_epoch;
    const GuidancePreactivationPolicy resolved_preactivation =
        preactivation == GuidancePreactivationPolicy::LawDefault
            ? contract.preactivation
            : preactivation;
    const GuidanceResetPolicy resolved_reset =
        reset_policy == GuidanceResetPolicy::LawDefault
            ? contract.reset_policy
            : reset_policy;

    // A segment may state the contract explicitly for provenance, but cannot
    // redefine a law's mathematics.  New law variants should expose a distinct
    // contract instead of relying on an unsafe runtime override.
    if (resolved_reference != contract.reference_epoch ||
        resolved_preactivation != contract.preactivation ||
        resolved_reset != contract.reset_policy) {
        return false;
    }

    GuidanceProgramSegment segment;
    segment.guard = guard;
    segment.guard_value = guard_value;
    segment.law = std::move(law);
    segment.reference_epoch = resolved_reference;
    segment.preactivation = resolved_preactivation;
    segment.reset_policy = resolved_reset;
    segment.output_domain = contract.output_domain;
    segment.output_composition = contract.output_composition;
    segment.preferred_output_domain = contract.preferred_output_domain;
    segment.required_inputs = contract.required_inputs;
    segment.guard_dwell_s = guard_dwell_s;
    segment.handoff_kind = handoff_kind;
    segment.handoff_duration_s = handoff_duration_s;
    segment.handoff_slew_rate_mps3 = handoff_slew_rate_mps3;
    segments_[count_] = std::move(segment);
    ++count_;
    return true;
}

void GuidanceProgramGuidance::reset() {
    active_ = 0;
    t_ignition_.reset();
    mission_start_nav_.reset();
    launch_nav_.reset();
    mission_start_phase_ = 0;
    launch_phase_ = 0;
    transition_blending_ = false;
    blend_from_index_ = 0;
    blend_to_index_ = 0;
    blend_start_t_s_ = 0.0;
    blend_duration_s_ = 0.0;
    blend_slew_rate_mps3_ = 0.0;
    blend_alpha_ = 0.0;
    last_output_cmd_.reset();
    last_output_t_s_.reset();
    calculating_mask_ = 0u;
    transition_blocked_ = false;
    last_transition_guard_ = -1;
    last_transition_value_ = std::numeric_limits<Scalar>::quiet_NaN();
    for (std::size_t i = 0; i < count_; ++i) {
        initialized_[i] = false;
        guard_true_since_s_[i].reset();
        has_shadow_cmd_[i] = false;
        if (segments_[i].law) segments_[i].law->reset();
    }
}

bool GuidanceProgramGuidance::guard_fires(const GuidanceProgramSegment& seg,
                                          const NavState& nav,
                                          const std::optional<TargetState>& target,
                                          int flight_phase) const {
    // Compute range from the same estimated navigation state and time-aligned
    // target state consumed by the active guidance law. This is available to
    // flight code and does not read simulator plant truth (Rules #15/#112).
    std::optional<Scalar> range_to_target_m;
    if (target.has_value() && target->has_pos_ned_launch &&
        std::isfinite(nav.t) && Vector3(nav.pos_ned).allFinite()) {
        const TargetState target_now = target_state_at(*target, nav.t);
        const Vector3 target_pos_ned = target_now.pos_ned_launch;
        if (target_pos_ned.allFinite()) {
            const Scalar slant_range_m =
                (target_pos_ned - Vector3(nav.pos_ned)).norm();
            if (std::isfinite(slant_range_m)) {
                range_to_target_m = slant_range_m;
            }
        }
    }
    return evaluate_guard(seg.guard, seg.guard_value, nav, flight_phase,
                          GuardContext{t_ignition_, range_to_target_m});
}

bool GuidanceProgramGuidance::initialize_segment(
    std::size_t index, const NavState& nav,
    const std::optional<TargetState>& target, int flight_phase) {
    JIHAD_ASSERT(index < count_);
    if (initialized_[index]) return true;
    GuidanceProgramSegment& segment = segments_[index];
    if ((segment.required_inputs & GuidanceInputTarget) != 0u &&
        !target.has_value()) {
        return false;
    }

    const NavState* reference_nav = nullptr;
    int reference_phase = flight_phase;
    switch (segment.reference_epoch) {
        case GuidanceReferenceEpoch::MissionStart:
            if (mission_start_nav_.has_value()) {
                reference_nav = &*mission_start_nav_;
                reference_phase = mission_start_phase_;
            }
            break;
        case GuidanceReferenceEpoch::Launch:
            if (launch_nav_.has_value()) {
                reference_nav = &*launch_nav_;
                reference_phase = launch_phase_;
            }
            break;
        case GuidanceReferenceEpoch::SegmentEntry:
            if (index == active_ || index == active_ + 1u) reference_nav = &nav;
            break;
        case GuidanceReferenceEpoch::LawDefault:
            return false;  // resolved at add_segment_with_contract()
    }
    if (reference_nav == nullptr) return false;
    if (segment.reset_policy == GuidanceResetPolicy::SegmentEntry &&
        segment.reference_epoch == GuidanceReferenceEpoch::SegmentEntry) {
        segment.law->reset();
    }
    initialized_[index] =
        segment.law->initialize_reference(*reference_nav, target, reference_phase);
    return initialized_[index];
}

void GuidanceProgramGuidance::evolve_shadow_segments(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    for (std::size_t i = active_ + 1u; i < count_; ++i) {
        const GuidancePreactivationPolicy policy = segments_[i].preactivation;
        if (policy == GuidancePreactivationPolicy::None) continue;
        if (!initialize_segment(i, nav, target, flight_phase)) continue;
        if (policy == GuidancePreactivationPolicy::FullStateEvolution) {
            shadow_cmd_[i] = canonicalize_guidance_command(
                segments_[i].law->compute(nav, target, flight_phase),
                segments_[i].output_domain,
                segments_[i].output_composition);
            has_shadow_cmd_[i] = true;
            calculating_mask_ |= (std::uint32_t{1} << i);
        }
    }
}

bool GuidanceProgramGuidance::qualified_guard_fires(
    std::size_t index, const NavState& nav,
    const std::optional<TargetState>& target, int flight_phase) {
    JIHAD_ASSERT(index < count_);
    if (!guard_fires(segments_[index], nav, target, flight_phase)) {
        guard_true_since_s_[index].reset();
        return false;
    }
    const Scalar dwell_s = segments_[index].guard_dwell_s;
    if (dwell_s <= Scalar{0}) return true;
    if (!std::isfinite(nav.t)) return false;
    if (!guard_true_since_s_[index].has_value()) {
        Scalar first_true_s = nav.t;
        // For deterministic clock guards the exact truth-crossing time is
        // known. Starting dwell at the first guidance sample added one whole
        // guidance period to every transition. Physical-state guards retain
        // sampled semantics because their between-sample crossing is unknown.
        if (segments_[index].guard == GuidanceGuard::TimeSinceStart) {
            first_true_s = segments_[index].guard_value;
        } else if (segments_[index].guard == GuidanceGuard::TimeSinceIgnition &&
                   t_ignition_.has_value()) {
            first_true_s = *t_ignition_ + segments_[index].guard_value;
        }
        guard_true_since_s_[index] = std::min(first_true_s, nav.t);
    }
    return nav.t >= *guard_true_since_s_[index] &&
           nav.t - *guard_true_since_s_[index] >= dwell_s;
}

GuidanceCmd GuidanceProgramGuidance::blend_commands(
    const GuidanceCmd& from, const GuidanceCmd& to,
    GuidanceOutputDomain domains, GuidanceOutputComposition composition,
    Scalar alpha) const {
    if (!guidance_output_contract_is_valid(
            domains, composition,
            composition == GuidanceOutputComposition::Compound
                ? domains
                : domains) ||
        !guidance_crossfade_contracts_compatible(
            domains, composition, domains, composition)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Guidance crossfade requested for an incompatible output contract"));
    }
    const Scalar a = smoothstep01(alpha);
    if (a >= Scalar{1}) return to;

    GuidanceCmd out = to;
    const GuidanceOutputDomain from_present =
        guidance_command_output_domains(from);
    const GuidanceOutputDomain to_present = guidance_command_output_domains(to);
    if ((from_present & domains) != domains || (to_present & domains) != domains) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "Guidance crossfade command is missing a declared authority channel"));
    }

    if (guidance_output_domain_contains(domains,
                                        GuidanceOutputDomain::DirectFin)) {
        out.fin_cmd_direct =
            (Scalar{1} - a) * Vector4(from.fin_cmd_direct) +
            a * Vector4(to.fin_cmd_direct);
        out.has_fin_cmd_direct = true;
    }
    if (guidance_output_domain_contains(domains,
                                        GuidanceOutputDomain::AccelerationNed)) {
        out.accel_cmd_ned =
            (Scalar{1} - a) * Vector3(from.accel_cmd_ned) +
            a * Vector3(to.accel_cmd_ned);
        out.has_accel_cmd = true;
        const Vector3 from_raw = from.has_accel_cmd_raw
            ? Vector3(from.accel_cmd_raw_ned)
            : Vector3(from.accel_cmd_ned);
        const Vector3 to_raw = to.has_accel_cmd_raw
            ? Vector3(to.accel_cmd_raw_ned)
            : Vector3(to.accel_cmd_ned);
        out.accel_cmd_raw_ned = (Scalar{1} - a) * from_raw + a * to_raw;
        out.has_accel_cmd_raw = true;
        out.accel_cmd_limited =
            from.accel_cmd_limited || to.accel_cmd_limited;
    }
    if (guidance_output_domain_contains(
            domains, GuidanceOutputDomain::AttitudeQuaternion)) {
        Vector4 q0 = from.quat_cmd;
        Vector4 q1 = to.quat_cmd;
        if (q0.dot(q1) < Scalar{0}) q1 = -q1;
        Vector4 q = (Scalar{1} - a) * q0 + a * q1;
        const Scalar q_norm = q.norm();
        if (q_norm > kGlideTiny && std::isfinite(q_norm)) q /= q_norm;
        out.quat_cmd = q;
        out.has_quat_cmd = true;
    }
    if (guidance_output_domain_contains(domains,
                                        GuidanceOutputDomain::BodyRate)) {
        out.omega_cmd = (Scalar{1} - a) * Vector3(from.omega_cmd) +
                        a * Vector3(to.omega_cmd);
        out.has_omega_cmd = true;
    }
    if (guidance_output_domain_contains(
            domains, GuidanceOutputDomain::AngularAccelerationBody)) {
        out.angular_accel_cmd_body =
            (Scalar{1} - a) * Vector3(from.angular_accel_cmd_body) +
            a * Vector3(to.angular_accel_cmd_body);
        out.has_angular_accel_cmd = true;
        const Vector3 from_raw = from.has_angular_accel_cmd_raw
            ? Vector3(from.angular_accel_cmd_raw_body)
            : Vector3(from.angular_accel_cmd_body);
        const Vector3 to_raw = to.has_angular_accel_cmd_raw
            ? Vector3(to.angular_accel_cmd_raw_body)
            : Vector3(to.angular_accel_cmd_body);
        out.angular_accel_cmd_raw_body =
            (Scalar{1} - a) * from_raw + a * to_raw;
        out.has_angular_accel_cmd_raw = true;
        out.angular_accel_cmd_limited =
            from.angular_accel_cmd_limited || to.angular_accel_cmd_limited;
    }
    if (guidance_output_domain_contains(domains,
                                        GuidanceOutputDomain::AltitudeSetpoint)) {
        if (std::abs(from.alt_datum_m - to.alt_datum_m) > Scalar{1e-9} ||
            std::abs(from.air_alt_msl_offset_m - to.air_alt_msl_offset_m) >
                Scalar{1e-9}) {
            JIHAD_THROW_OR_TRAP(std::invalid_argument(
                "Altitude-setpoint crossfade requires an identical altitude datum"));
        }
        out.alt_setpoint_m =
            (Scalar{1} - a) * from.alt_setpoint_m + a * to.alt_setpoint_m;
        out.has_alt_setpoint = true;
    }
    if (guidance_output_domain_contains(domains,
                                        GuidanceOutputDomain::Thrust)) {
        out.thrust_cmd =
            (Scalar{1} - a) * from.thrust_cmd + a * to.thrust_cmd;
        out.has_thrust_cmd = true;
    }
    return canonicalize_guidance_command(out, domains, composition);
}

GuidanceCmd GuidanceProgramGuidance::apply_slew_limit(
    GuidanceCmd cmd, Scalar now_s, Scalar slew_rate_mps3) {
    if (slew_rate_mps3 <= Scalar{0} || !last_output_cmd_.has_value() ||
        !last_output_t_s_.has_value() || !cmd.has_accel_cmd ||
        !last_output_cmd_->has_accel_cmd || !std::isfinite(now_s) ||
        now_s <= *last_output_t_s_) {
        return cmd;
    }
    const Scalar dt_s = now_s - *last_output_t_s_;
    const Scalar max_delta_mps2 = slew_rate_mps3 * dt_s;
    Vector3 delta = Vector3(cmd.accel_cmd_ned) -
                    Vector3(last_output_cmd_->accel_cmd_ned);
    const Scalar delta_magnitude_mps2 = delta.norm();
    if (std::isfinite(delta_magnitude_mps2) &&
        delta_magnitude_mps2 > max_delta_mps2 &&
        max_delta_mps2 >= Scalar{0}) {
        if (!cmd.has_accel_cmd_raw) {
            cmd.accel_cmd_raw_ned = cmd.accel_cmd_ned;
            cmd.has_accel_cmd_raw = true;
        }
        delta *= max_delta_mps2 / delta_magnitude_mps2;
        cmd.accel_cmd_ned = Vector3(last_output_cmd_->accel_cmd_ned) + delta;
        cmd.accel_cmd_limited = true;
    }
    return cmd;
}

GuidanceCmd GuidanceProgramGuidance::compute(
    const NavState& nav, const std::optional<TargetState>& target,
    int flight_phase) {
    if (count_ == 0) {
        return idle_.compute(nav, target, flight_phase);  // STANDBY
    }
    calculating_mask_ = 0u;
    transition_blocked_ = false;
    if (!mission_start_nav_.has_value()) {
        mission_start_nav_ = nav;
        mission_start_phase_ = flight_phase;
    }
    // Latch ignition/launch geometry exactly once for laws whose declared
    // reference epoch requires that snapshot. Segment-entry laws use the live
    // navigation state when authority transfers.
    if (!t_ignition_.has_value() && flight_phase >= kFlightPhaseLaunch) {
        t_ignition_ = nav.t;
        launch_nav_ = nav;
        launch_phase_ = flight_phase;
    }

    if (!initialize_segment(active_, nav, target, flight_phase)) {
        transition_blocked_ = true;
        return idle_.compute(nav, target, flight_phase);
    }
    evolve_shadow_segments(nav, target, flight_phase);

    GuidanceCmd active_cmd;
    if (has_shadow_cmd_[active_]) {
        active_cmd = shadow_cmd_[active_];
        has_shadow_cmd_[active_] = false;
    } else {
        active_cmd = canonicalize_guidance_command(
            segments_[active_].law->compute(nav, target, flight_phase),
            segments_[active_].output_domain,
            segments_[active_].output_composition);
        calculating_mask_ |= (std::uint32_t{1} << active_);
    }

    GuidanceCmd cmd = active_cmd;
    Scalar active_slew_rate_mps3 = segments_[active_].handoff_slew_rate_mps3;

    if (transition_blending_) {
        GuidanceCmd from_cmd = canonicalize_guidance_command(
            segments_[blend_from_index_].law->compute(
                nav, target, flight_phase),
            segments_[blend_from_index_].output_domain,
            segments_[blend_from_index_].output_composition);
        calculating_mask_ |= (std::uint32_t{1} << blend_from_index_);
        const Scalar elapsed_s = std::max(nav.t - blend_start_t_s_, Scalar{0});
        blend_alpha_ = blend_duration_s_ > Scalar{0}
                           ? std::clamp(elapsed_s / blend_duration_s_, Scalar{0},
                                        Scalar{1})
                           : Scalar{1};
        cmd = blend_commands(
            from_cmd, active_cmd, segments_[blend_to_index_].output_domain,
            segments_[blend_to_index_].output_composition, blend_alpha_);
        active_slew_rate_mps3 = blend_slew_rate_mps3_;
        if (blend_alpha_ >= Scalar{1}) {
            transition_blending_ = false;
            cmd = active_cmd;
        }
    } else if (active_ + 1u < count_ &&
               qualified_guard_fires(active_, nav, target, flight_phase)) {
        const std::size_t previous_index = active_;
        const std::size_t next_index = active_ + 1u;
        // A fired guard cannot grant authority to an uninitialised law.  Hold
        // the current segment and expose the blocked state until its declared
        // epoch inputs become available.
        if (!initialize_segment(next_index, nav, target, flight_phase)) {
            transition_blocked_ = true;
        } else {
            last_transition_guard_ =
                static_cast<int>(segments_[previous_index].guard);
            last_transition_value_ = segments_[previous_index].guard_value;
            active_ = next_index;

            GuidanceCmd next_cmd;
            if (has_shadow_cmd_[next_index]) {
                next_cmd = shadow_cmd_[next_index];
                has_shadow_cmd_[next_index] = false;
            } else {
                next_cmd = canonicalize_guidance_command(
                    segments_[next_index].law->compute(
                        nav, target, flight_phase),
                    segments_[next_index].output_domain,
                    segments_[next_index].output_composition);
                calculating_mask_ |= (std::uint32_t{1} << next_index);
            }
            active_slew_rate_mps3 =
                segments_[next_index].handoff_slew_rate_mps3;
            if (segments_[next_index].handoff_kind ==
                    GuidanceHandoffKind::Crossfade &&
                segments_[next_index].handoff_duration_s > Scalar{0}) {
                transition_blending_ = true;
                blend_from_index_ = previous_index;
                blend_to_index_ = next_index;
                blend_start_t_s_ = nav.t;
                blend_duration_s_ = segments_[next_index].handoff_duration_s;
                blend_slew_rate_mps3_ = active_slew_rate_mps3;
                blend_alpha_ = Scalar{0};
                cmd = blend_commands(
                    active_cmd, next_cmd, segments_[next_index].output_domain,
                    segments_[next_index].output_composition, Scalar{0});
            } else {
                cmd = next_cmd;
            }
        }
    }

    if (active_slew_rate_mps3 <= Scalar{0} &&
        transition_rate_limit_.has_value()) {
        active_slew_rate_mps3 = *transition_rate_limit_;
    }
    cmd = apply_slew_limit(cmd, nav.t, active_slew_rate_mps3);
    last_output_cmd_ = cmd;
    last_output_t_s_ = nav.t;
    return cmd;
}

GuidanceDiagnostics GuidanceProgramGuidance::diagnostics_snapshot() const noexcept {
    // J-GNC-FP (plan §4.2) — surface the active segment + transition cause so
    // the runner trace / sim log can show the operator which AUTHORED step is
    // driving, distinct from the physical FlightPhase. Delegate to the active
    // segment's law first so its own diagnostics (PN/OPN min-range, t_go, …)
    // still flow through when the program is running e.g. a PN terminal step,
    // then overlay the program-sequencer fields.
    GuidanceDiagnostics d;
    if (count_ > 0 && segments_[active_].law) {
        d = segments_[active_].law->diagnostics_snapshot();
    }
    d.has_program = true;
    d.program_active_index = static_cast<int>(active_);
    d.program_segment_count = static_cast<int>(count_);
    if (count_ > 0) {
        d.program_active_guard = static_cast<int>(segments_[active_].guard);
        d.program_active_guard_value = segments_[active_].guard_value;
    }
    d.program_last_transition_guard = last_transition_guard_;
    d.program_last_transition_value = last_transition_value_;
    d.program_active_law_name = active_law_name();
    d.program_calculating_mask = calculating_mask_;
    d.program_authority_index = static_cast<int>(active_);
    if (count_ > 0) {
        d.program_reference_epoch =
            static_cast<int>(segments_[active_].reference_epoch);
        d.program_preactivation_policy =
            static_cast<int>(segments_[active_].preactivation);
        d.program_output_domains_mask =
            static_cast<std::uint16_t>(segments_[active_].output_domain);
        d.program_output_composition =
            static_cast<int>(segments_[active_].output_composition);
        d.program_reference_output_domain_mask =
            static_cast<std::uint16_t>(
                segments_[active_].preferred_output_domain);
    }
    d.program_blending = transition_blending_;
    d.program_blend_from_index = transition_blending_
                                     ? static_cast<int>(blend_from_index_)
                                     : -1;
    d.program_blend_to_index = transition_blending_
                                   ? static_cast<int>(blend_to_index_)
                                   : -1;
    d.program_blend_alpha = blend_alpha_;
    d.program_transition_blocked = transition_blocked_;
    return d;
}

}  // namespace jihad::gnc
