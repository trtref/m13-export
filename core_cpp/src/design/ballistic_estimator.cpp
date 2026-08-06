/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/common/types.hpp"
#include "jihad/dynamics/rk4_integrator.hpp"
//
// CATEGORY: design_only
//
// Integrator: classical 4th-order Runge–Kutta (RK4) — O(h^4) local truncation.
//
// History (2026-05-25, J-R7.36.4 partial — Zarchan Ch.1 audit Gap #1 closure):
//   Pre-refactor used semi-implicit Euler (O(h)) with dt=0.05 s default.
//   That gave ±15% drift vs full sim (documented in the header comment).
//   The integrator was promoted into operator-facing surfaces (badges,
//   max_q review, control-authority adjacent fields) — Rule #34 founding
//   instance. The output ABI is unchanged so all WASM consumers continue
//   to work bit-shape-identically; the values themselves are now near-
//   converged at the legacy dt=0.05 default (RK4 at 0.05 ≈ Euler at
//   ~0.0005 for the same global error budget).
//
//   The dt-halving fixture in `tests/test_design_ballistic_convergence.cpp`
//   proves monotonic shrinking error consistent with the O(h^4) order
//   across (0.10, 0.05, 0.025, 0.0125, 0.00625) s.

#include <algorithm>
#include <cmath>
#include <utility>

namespace jihad::design {

// ─────────────────────────────────────────────────────────────────────────────
// Atmosphere helpers
// ─────────────────────────────────────────────────────────────────────────────

double atmo_density(double altitude_m) {
    // Exponential atmosphere: rho = rho_0 * exp(-h / H), scale height
    // H ≈ 8500 m (troposphere average).
    //
    // Approximation regime (J-ATM-UNIFY.4.8, Rule #34/#72): this exp is
    // accurate < 5 % only in [0, ~8 km]; it OVER-estimates ρ by +31 % @ 20 km
    // and +99 % @ 30 km vs US-Standard-1976 (the SAME `1.225·exp(-h/8500)` copy
    // tracked as the shared ISA boundary in
    // APPROXIMATION_REGISTRY.yaml::scheduler-air-data-isa). KEPT on exp (NOT
    // migrated to the sealed table): this is a design_only, advisory_only
    // apogee / max-Q ESTIMATE (±5 % budget), NOT a flight/truth path — the
    // authoritative trajectory is the 6-DOF Simulator (mission_envelope,
    // surfaced beside the estimate via the F-5 disclosure). The estimator's
    // DECLARED regime (subsonic tactical, apogee ≲ 9 km) stays in the
    // troposphere where exp ≤ 5 %; a trajectory that climbs past ~13 km is
    // out-of-declared-regime and the 6-DOF truth-line governs. See
    // APPROXIMATION_REGISTRY.yaml::ballistic_estimator_3dof.
    constexpr double rho_0 = 1.225;    // Sea-level density [kg/m³]
    constexpr double H     = 8500.0;   // Scale height [m]
    if (altitude_m < 0.0) altitude_m = 0.0;
    return rho_0 * std::exp(-altitude_m / H);
}

double speed_of_sound(double altitude_m) {
    // Simplified ISA: temperature drops linearly in troposphere,
    // then constant in lower stratosphere.
    constexpr double T0       = 288.15;   // Sea-level temp [K]
    constexpr double lapse    = 0.0065;   // Lapse rate [K/m]
    constexpr double T_tropo  = 216.65;   // Tropopause temp [K]
    constexpr double gamma_air = 1.4;
    constexpr double R_air    = 287.058;  // Specific gas constant [J/(kg·K)]
    constexpr double h_tropo  = 11000.0;  // Tropopause altitude [m]

    double T;
    if (altitude_m < 0.0) {
        T = T0;
    } else if (altitude_m <= h_tropo) {
        T = T0 - lapse * altitude_m;
    } else {
        T = T_tropo;
    }
    return std::sqrt(gamma_air * R_air * T);
}

double estimate_cd_from_fineness(double fineness_ratio) {
    // Empirical correlation for slender bodies:
    //   Cd ≈ 0.3 for FR >= 14 (very slender)
    //   Cd ≈ 0.5 for FR <= 6 (stubby)
    //   Linear interpolation between.
    if (fineness_ratio <= 6.0) return 0.50;
    if (fineness_ratio >= 14.0) return 0.30;
    return 0.50 - (fineness_ratio - 6.0) * (0.20 / 8.0);
}

// ─────────────────────────────────────────────────────────────────────────────
// Internal RK4 state + parameter types
// ─────────────────────────────────────────────────────────────────────────────
namespace {

// 2-D integration state: along-trajectory velocity + position.
// Defined as a POD with the minimal operator set required by the
// `jihad::dynamics::rk4_step<Vec, DerivFn>` template — namely:
//   - Vec + Vec → Vec
//   - Scalar * Vec → Vec
//   - copy constructor (defaulted)
struct State {
    double v;    // [m/s] along-trajectory velocity
    double pos;  // [m]   along-trajectory position

    State operator+(const State& o) const noexcept {
        return {v + o.v, pos + o.pos};
    }
};

inline State operator*(double s, const State& x) noexcept {
    return {s * x.v, s * x.pos};
}

inline State operator*(const State& x, double s) noexcept { return s * x; }

// Parameters that stay constant within one estimator call.
// Carried via lambda capture into the RK4 derivative function so that
// burn-time mass depletion + thrust cut-off are evaluated correctly at
// each RK4 substage (especially at the t+0.5*dt mid-point).
struct Params {
    double m_total;    // [kg] dry + full propellant
    double m_dry;      // [kg]
    double m_prop;     // [kg]
    double burn_t;     // [s]
    double thrust;     // [N]
    double Cd;         // [-]
    double S_ref;      // [m^2]
    double sin_theta;  // [-]
};

inline double mass_at(double t, const Params& p) noexcept {
    if (t < p.burn_t) {
        // Linear depletion during burn.
        const double depleted = p.m_prop * (t / p.burn_t);
        return p.m_total - depleted;
    }
    return p.m_dry;
}

inline double axial_acceleration(const State& s, double t, const Params& p) noexcept {
    const double alt = s.pos * p.sin_theta;
    const double rho = atmo_density(alt);
    const double q   = 0.5 * rho * s.v * s.v;
    const double mass = mass_at(t, p);

    const double T_axial = (t < p.burn_t) ? p.thrust : 0.0;
    // Aerodynamic drag opposes motion in BOTH directions: magnitude q·Cd·S,
    // directed against the along-trajectory velocity. `copysign(., s.v)` gives
    // the drag the SAME sign as v, so subtracting it always DECELERATES the
    // vehicle — on ascent (v>0) and on descent (v<0). A prior version zeroed
    // drag for v<0, which modelled an unphysical drag-free free-fall (inflated
    // descent speed, flight_time, and any descent-phase q/Mach). q ∝ v² so the
    // magnitude is sign-agnostic; the direction comes solely from copysign.
    // At v=0 the magnitude is 0, so the term vanishes (no apex discontinuity).
    const double drag_mag = q * p.Cd * p.S_ref;
    const double D_axial = std::copysign(drag_mag, s.v);
    const double W_axial = mass * jihad::constants::G0 * p.sin_theta;

    return (T_axial - D_axial - W_axial) / mass;
}

// Right-hand side of dx/dt = f(x, t) for use with rk4_step.
inline State rhs(const State& s, double t, const Params& p) noexcept {
    return {axial_acceleration(s, t, p), s.v};
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────────────
// Main estimator
// ─────────────────────────────────────────────────────────────────────────────

BallisticResult estimate_ballistic_3dof(
    const DesignSpec& spec,
    const BallisticOptions& opt)
{
    BallisticResult result{};

    Params p;
    p.m_total = total_mass_kg(spec, 1.0);  // dry + payload + full propellant
    p.m_dry   = total_dry_mass_kg(spec);   // dry + payload (J-R7.10.6)
    p.m_prop  = spec.mass_propellant_kg;
    p.burn_t  = spec.burn_time_s;
    p.thrust  = spec.thrust_max_N;

    const double d_ref   = reference_diameter_m(spec);
    p.S_ref = 0.25 * jihad::constants::PI * d_ref * d_ref;
    const double total_L = total_length_m(spec);
    const double fineness = (d_ref > 0.0) ? total_L / d_ref : 10.0;

    p.Cd = (opt.cd_override > 0.0)
        ? opt.cd_override
        : estimate_cd_from_fineness(fineness);

    const double theta = opt.launch_angle_deg * (jihad::constants::PI / 180.0);
    p.sin_theta = std::sin(theta);

    State x{0.0, 0.0};
    double t = 0.0;
    const double dt = opt.dt_s;
    const double max_t = opt.max_t_s;
    bool burnout_recorded = false;

    // Capture-by-reference: `p` is stable for the whole call, the lambda
    // is consumed inline by `rk4_step` (no escape, no heap, no alloc).
    auto deriv = [&p](const State& xs, double ts) noexcept {
        return rhs(xs, ts, p);
    };

    while (t < max_t) {
        const double alt = x.pos * p.sin_theta;

        // Terminate if we've passed apogee and returned to ground.
        if (t > 0.0 && alt <= 0.0 && x.v <= 0.0) {
            result.flight_time_s = t;
            result.impact_speed_mps = std::abs(x.v);
            break;
        }

        // Track apogee + envelope KPIs sampled at the current state
        // (this is the k1-stage sample; for RK4 it is the canonical
        // "step start" instant, identical to the previous Euler hook).
        if (alt > result.apogee_m) {
            result.apogee_m = alt;
        }

        const double rho = atmo_density(alt);
        const double a_sound = speed_of_sound(alt);
        const double q = 0.5 * rho * x.v * x.v;
        if (q > result.max_q_pa) {
            result.max_q_pa = q;
        }
        const double mach = (a_sound > 0.0) ? x.v / a_sound : 0.0;
        if (mach > result.max_mach) {
            result.max_mach = mach;
        }

        // max_g is the axial LOAD FACTOR — the sensed specific force (thrust −
        // drag, gravity EXCLUDED) over g0 — i.e. what an accelerometer / the
        // airframe actually feels. This matches the 6-DOF Simulator's
        // SR-CONS-GLOAD-001 convention ("specific force in body frame,
        // normalised by Earth's surface gravity"), NOT the kinematic
        // acceleration. axial_acceleration() returns the kinematic RHS
        // (T−D−W)/m for the integrator; the specific force adds back the
        // gravity term it subtracts: (T−D)/m = a + g0·sinθ. During coast it
        // reads the small drag deceleration (≈0 in free-fall), not ≈1 g.
        const double a = axial_acceleration(x, t, p);
        const double specific_force = a + jihad::constants::G0 * p.sin_theta;
        const double g_load = std::abs(specific_force) / jihad::constants::G0;
        if (g_load > result.max_g) {
            result.max_g = g_load;
        }

        if (!burnout_recorded && t >= p.burn_t) {
            result.burnout_alt_m = alt;
            result.burnout_speed_mps = x.v;
            burnout_recorded = true;
        }

        // RK4 step (classical 4-stage Butcher tableau, header-only template).
        // Evaluates `deriv` at t, t+dt/2 (twice), t+dt — the t+dt/2
        // samples correctly straddle burn cutoff when the step contains it.
        x = jihad::dynamics::rk4_step(x, t, dt, deriv);
        t += dt;

        // Ground-impact detection: descending and we have re-entered
        // the ground plane (alt <= 0) post-burnout.
        const double alt_new = x.pos * p.sin_theta;
        if (x.v < 0.0 && alt_new <= 0.0 && t > p.burn_t) {
            result.flight_time_s = t;
            result.impact_speed_mps = std::abs(x.v);
            break;
        }
    }

    if (result.flight_time_s == 0.0) {
        result.flight_time_s = max_t;
    }

    if (!burnout_recorded) {
        result.burnout_alt_m = x.pos * p.sin_theta;
        result.burnout_speed_mps = x.v;
    }

    return result;
}

}  // namespace jihad::design
