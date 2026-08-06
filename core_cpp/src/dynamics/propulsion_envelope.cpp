// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/propulsion_envelope.cpp — Implementation of the
// operating-envelope checker for air-breathing / rocket propulsion.
//
// @req SR-DSN-ENVELOPE-001 SR-DSN-ENVELOPE-002 SR-DSN-ENVELOPE-003
//
// CATEGORY: design_only
//
// Algorithm summary (cited inline at each step)
// ---------------------------------------------
//   1. validate_envelope(env)                                 (spec sanity)
//   2. reject NaN state fields                                (input sanity)
//   3. classify each axis into an EnvelopeAxisStatus
//      (Heiser & Pratt §11.3, "operating-box" decomposition)
//   4. derive a per-axis candidate verdict, then combine under the
//      documented severity ordering:
//
//          Outside  >  Flameout  >  Unstart  >  NearLimit  >  Nominal
//
//      Engineering rationale for the ordering:
//
//        * Flameout beats Unstart because flow separation off the cowl
//          lip is more time-critical than ignition failure — an Unstart
//          is recoverable by a re-ignition cycle (typical < 100 ms with
//          a torch igniter on a ducted-rocket); a Flameout following
//          flow separation often is not (the inlet must first re-attach
//          its shock train).
//
//        * Outside outranks both because we have departed the operating
//          box for non-recoverable reasons (thermal / structural Mach
//          ceiling, atmospheric density limits): no amount of pilot or
//          autopilot input on the propulsion controls will recover the
//          condition; the health layer reports the departure without
//          carrying post-launch command authority.
//
//        * NearLimit is strictly informational; it never out-ranks an
//          out-of-bounds verdict.
//
//   5. tie-break offending_axis under the canonical axis order
//      (mach, altitude, alpha, beta).
//   6. envelope_score = min over axes of (1 - clamp(normalised_distance,
//      0, 1)); 1.0 ⇔ all axes centred, 0.0 ⇔ at least one axis at or
//      past its limit.
//
// Numerical robustness
// --------------------
// All per-axis formulas use stable scalar arithmetic; no allocations and
// no transcendentals.  std::isnan rejects garbage state inputs early so
// the verdict pipeline only sees finite numbers.
//
// References cited in factory helpers
// -----------------------------------
//   * Heiser & Pratt "Hypersonic Airbreathing Propulsion" §11.3
//   * McClinton et al. X-43A flight-test reports (AIAA-2005-3370)
//   * Sutton "Rocket Propulsion Elements" 9th ed. Ch. 12

#include "jihad/dynamics/propulsion_envelope.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// ---------------------------------------------------------------------------
// Local constants — kept anonymous so they cannot leak into the public ABI.
// ---------------------------------------------------------------------------
constexpr Scalar kHalfPi = Scalar(M_PI) / Scalar(2);

// Small epsilon used purely to avoid 0/0 in the "below-min" Mach branch
// where the envelope's lower bound itself is zero (solid-rocket case).
constexpr Scalar kSmallDenom = Scalar(1e-12);

// ---------------------------------------------------------------------------
// Severity weight for a verdict.  Higher value = more severe.  See header
// comment for the engineering rationale behind the ordering.
// ---------------------------------------------------------------------------
int severity_of(EnvelopeVerdict v) {
    switch (v) {
        case EnvelopeVerdict::Outside:   return 4;
        case EnvelopeVerdict::Flameout:  return 3;
        case EnvelopeVerdict::Unstart:   return 2;
        case EnvelopeVerdict::NearLimit: return 1;
        case EnvelopeVerdict::Nominal:   return 0;
    }
    return 0;
}

// ---------------------------------------------------------------------------
// Throw helper — emits a uniform "Envelope: <field> = <value> violates
// requirement (<rule>)" message for all spec / state invariant failures.
// ---------------------------------------------------------------------------
[[noreturn]] void throw_bad_field(const char* field, Scalar value,
                                  const char* requirement) {
    std::ostringstream oss;
    oss << "Envelope: " << field << " = " << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw EnvelopeError(oss.str());
}

// ---------------------------------------------------------------------------
// compute_bounded_axis_status — classify an axis with explicit lower
// and upper bounds (Mach, altitude).
//
//   value <  min  →  out_of_bounds, normalised_distance = (min - value)
//                    scaled to a value > 1 (deficit-distance).
//   value >  max  →  out_of_bounds, normalised_distance = value / max
//                    (excess-distance > 1 when above).
//   min <= value <= max  →  inside, normalised_distance = |value - centre|
//                            / half-width; near_limit when that ratio
//                            exceeds `warning_fraction`.
//
// The "below-min" branch deliberately adds 1.0 to the deficit ratio so
// the consumer of `normalised_distance` can use the universal rule
// "distance > 1 ⇒ outside", regardless of which side of the box was
// breached.
// ---------------------------------------------------------------------------
EnvelopeAxisStatus compute_bounded_axis_status(Scalar value, Scalar min_val,
                                               Scalar max_val,
                                               Scalar warning_fraction) {
    EnvelopeAxisStatus s;

    if (value < min_val) {
        s.out_of_bounds = true;
        const Scalar denom = std::max(std::abs(min_val), kSmallDenom);
        s.normalised_distance = (min_val - value) / denom + Scalar(1);
        return s;
    }

    if (value > max_val) {
        s.out_of_bounds = true;
        const Scalar denom = std::max(std::abs(max_val), kSmallDenom);
        s.normalised_distance = value / denom;
        return s;
    }

    // Inside the box — measure distance from the centre, normalised by
    // the half-width.  half = (max - min)/2 is guaranteed > 0 because
    // validate_envelope rejected max <= min.
    const Scalar half = (max_val - min_val) / Scalar(2);
    const Scalar centre = (max_val + min_val) / Scalar(2);
    s.normalised_distance = std::abs(value - centre) / half;
    s.near_limit = (s.normalised_distance > warning_fraction);
    return s;
}

// ---------------------------------------------------------------------------
// compute_symmetric_axis_status — classify an axis whose envelope is a
// symmetric absolute-value bound (AoA, side-slip).
//
//   |value| > limit  →  out_of_bounds, normalised_distance = |value|/limit > 1
//   |value| <= limit →  inside, normalised_distance = |value|/limit; near_limit
//                       when |value|/limit exceeds `warning_fraction`.
// ---------------------------------------------------------------------------
EnvelopeAxisStatus compute_symmetric_axis_status(Scalar value, Scalar limit,
                                                 Scalar warning_fraction) {
    EnvelopeAxisStatus s;
    const Scalar abs_value = std::abs(value);
    s.normalised_distance = abs_value / limit;
    if (abs_value > limit) {
        s.out_of_bounds = true;
    } else {
        s.near_limit = (s.normalised_distance > warning_fraction);
    }
    return s;
}

// ---------------------------------------------------------------------------
// Per-axis candidate verdict derivation.  Each helper looks at the axis
// status + the original state to disambiguate (e.g. for Mach, knowing
// whether we are below mach_min or above mach_max selects between
// Unstart and Outside).
// ---------------------------------------------------------------------------
EnvelopeVerdict mach_candidate(const EnvelopeAxisStatus& status,
                               const PropulsionState& state,
                               const PropulsionEnvelope& env) {
    if (status.out_of_bounds) {
        // Below ignition threshold ⇒ Unstart (recoverable by re-igniter).
        // Above thermal ceiling   ⇒ Outside (structural / material limit).
        return (state.mach < env.mach_min) ? EnvelopeVerdict::Unstart
                                           : EnvelopeVerdict::Outside;
    }
    return status.near_limit ? EnvelopeVerdict::NearLimit
                             : EnvelopeVerdict::Nominal;
}

EnvelopeVerdict altitude_candidate(const EnvelopeAxisStatus& status) {
    // Both density-too-low (upper) and q-too-high (lower) collapse to
    // Outside — no recovery path from either failure mode.
    if (status.out_of_bounds) {
        return EnvelopeVerdict::Outside;
    }
    return status.near_limit ? EnvelopeVerdict::NearLimit
                             : EnvelopeVerdict::Nominal;
}

EnvelopeVerdict aoa_candidate(const EnvelopeAxisStatus& status) {
    // |α| past the bound ⇒ flow separation at the inlet (Anderson Ch. 4
    // attached-shock deflection limit).  Flameout regardless of sign.
    if (status.out_of_bounds) {
        return EnvelopeVerdict::Flameout;
    }
    return status.near_limit ? EnvelopeVerdict::NearLimit
                             : EnvelopeVerdict::Nominal;
}

EnvelopeVerdict beta_candidate(const EnvelopeAxisStatus& status) {
    if (status.out_of_bounds) {
        return EnvelopeVerdict::Flameout;
    }
    return status.near_limit ? EnvelopeVerdict::NearLimit
                             : EnvelopeVerdict::Nominal;
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_envelope — see header for the full requirement list.
// ---------------------------------------------------------------------------
void validate_envelope(const PropulsionEnvelope& env) {
    if (std::isnan(env.mach_min) || env.mach_min < Scalar(0)) {
        throw_bad_field("mach_min", env.mach_min, ">= 0");
    }
    if (std::isnan(env.mach_max) || !(env.mach_max > env.mach_min)) {
        throw_bad_field("mach_max", env.mach_max, "> mach_min");
    }
    if (std::isnan(env.altitude_min_m)) {
        throw_bad_field("altitude_min_m", env.altitude_min_m, "finite");
    }
    if (std::isnan(env.altitude_max_m)
        || !(env.altitude_max_m > env.altitude_min_m)) {
        throw_bad_field("altitude_max_m", env.altitude_max_m,
                        "> altitude_min_m");
    }
    if (!(env.alpha_max_rad > Scalar(0)) || env.alpha_max_rad > kHalfPi) {
        throw_bad_field("alpha_max_rad", env.alpha_max_rad, "in (0, pi/2]");
    }
    if (!(env.beta_max_rad > Scalar(0)) || env.beta_max_rad > kHalfPi) {
        throw_bad_field("beta_max_rad", env.beta_max_rad, "in (0, pi/2]");
    }
    if (!(env.near_limit_fraction > Scalar(0))
        || env.near_limit_fraction > Scalar(1)) {
        throw_bad_field("near_limit_fraction", env.near_limit_fraction,
                        "in (0, 1]");
    }
}

// ---------------------------------------------------------------------------
// check_envelope — main entry point.
// ---------------------------------------------------------------------------
EnvelopeCheckResult check_envelope(const PropulsionEnvelope& env,
                                   const PropulsionState& state) {
    // (1) Spec validation.
    validate_envelope(env);

    // (2) State validation — reject only NaN.  Out-of-range *values* are
    //     detected by the verdict pipeline, not rejected here.
    if (std::isnan(state.mach)) {
        throw_bad_field("state.mach", state.mach, "finite");
    }
    if (std::isnan(state.altitude_m)) {
        throw_bad_field("state.altitude_m", state.altitude_m, "finite");
    }
    if (std::isnan(state.alpha_rad)) {
        throw_bad_field("state.alpha_rad", state.alpha_rad, "finite");
    }
    if (std::isnan(state.beta_rad)) {
        throw_bad_field("state.beta_rad", state.beta_rad, "finite");
    }

    // (3) Per-axis classification.
    EnvelopeCheckResult out;
    out.mach_status = compute_bounded_axis_status(
        state.mach, env.mach_min, env.mach_max, env.near_limit_fraction);
    out.altitude_status = compute_bounded_axis_status(
        state.altitude_m, env.altitude_min_m, env.altitude_max_m,
        env.near_limit_fraction);
    out.alpha_status = compute_symmetric_axis_status(
        state.alpha_rad, env.alpha_max_rad, env.near_limit_fraction);
    out.beta_status = compute_symmetric_axis_status(
        state.beta_rad, env.beta_max_rad, env.near_limit_fraction);

    // (4) Per-axis candidate verdict.
    struct AxisVerdict {
        const char* name;
        EnvelopeVerdict verdict;
    };
    const AxisVerdict candidates[4] = {
        {"mach",     mach_candidate(out.mach_status, state, env)},
        {"altitude", altitude_candidate(out.altitude_status)},
        {"alpha",    aoa_candidate(out.alpha_status)},
        {"beta",     beta_candidate(out.beta_status)},
    };

    // (5) Combine under the documented severity ordering:
    //
    //         Outside > Flameout > Unstart > NearLimit > Nominal
    //
    //     and pick offending_axis from the highest-severity entry.
    //     Ties broken by the canonical axis order (mach, altitude,
    //     alpha, beta) — see header docstring.
    EnvelopeVerdict worst = EnvelopeVerdict::Nominal;
    const char* worst_axis = "";
    int worst_score = severity_of(worst);
    for (const auto& c : candidates) {
        const int s = severity_of(c.verdict);
        if (s > worst_score) {
            worst = c.verdict;
            worst_axis = c.name;
            worst_score = s;
        }
    }
    out.verdict = worst;
    out.offending_axis = std::string(worst_axis);

    // (6) Aggregate envelope score — min over axes of (1 - clamp(d, 0, 1)).
    //
    //     1.0 ⇔ every axis sits at the centre of its bounded range
    //         (or at zero for symmetric axes);
    //     0.0 ⇔ at least one axis is at or past its limit.
    auto clamped = [](Scalar v) {
        return std::min(std::max(v, Scalar(0)), Scalar(1));
    };
    const Scalar mach_score = Scalar(1) - clamped(out.mach_status.normalised_distance);
    const Scalar alt_score  = Scalar(1) - clamped(out.altitude_status.normalised_distance);
    const Scalar a_score    = Scalar(1) - clamped(out.alpha_status.normalised_distance);
    const Scalar b_score    = Scalar(1) - clamped(out.beta_status.normalised_distance);
    out.envelope_score = std::min({mach_score, alt_score, a_score, b_score});

    return out;
}

// ---------------------------------------------------------------------------
// Factory: ramjet — Heiser & Pratt §11.3 typical operating box.
// Mach [2.0, 5.0], altitude [0, 30 km], α 15°, β 5°.
// ---------------------------------------------------------------------------
PropulsionEnvelope envelope_for_ramjet() {
    PropulsionEnvelope env;
    env.mach_min = 2.0;
    env.mach_max = 5.0;
    env.mach_design = 3.5;
    env.altitude_min_m = 0.0;
    env.altitude_max_m = 30000.0;  // allow-hardcoded-physics: ramjet flight-envelope ceiling (Heiser & Pratt §11.3) — per-propulsion-type limit, not a per-vehicle output
    env.alpha_max_rad = Scalar(15) * Scalar(M_PI) / Scalar(180);  // ≈ 0.2618
    env.beta_max_rad  = Scalar(5)  * Scalar(M_PI) / Scalar(180);  // ≈ 0.0873
    env.near_limit_fraction = 0.90;
    return env;
}

// ---------------------------------------------------------------------------
// Factory: scramjet — X-43A / X-51A flight envelope (Mach 5–15, dual-mode).
// Altitude band [20 km, 80 km] = lower edge of supersonic combustion
// chemistry, upper edge of useful atmospheric density.
// ---------------------------------------------------------------------------
PropulsionEnvelope envelope_for_scramjet() {
    PropulsionEnvelope env;
    env.mach_min = 5.0;
    env.mach_max = 15.0;
    env.mach_design = 8.0;
    env.altitude_min_m = 20000.0;  // allow-hardcoded-physics: scramjet supersonic-combustion floor (X-43A/X-51A envelope) — per-propulsion-type limit
    env.altitude_max_m = 80000.0;  // allow-hardcoded-physics: scramjet useful-density ceiling (X-43A/X-51A envelope) — per-propulsion-type limit
    env.alpha_max_rad = Scalar(8) * Scalar(M_PI) / Scalar(180);  // ≈ 0.1396
    env.beta_max_rad  = Scalar(3) * Scalar(M_PI) / Scalar(180);  // ≈ 0.0524
    env.near_limit_fraction = 0.90;
    return env;
}

// ---------------------------------------------------------------------------
// Factory: solid rocket — Sutton 9th ed. Ch. 12 generic high-performance
// sounding rocket box.  No lower-Mach ignition limit (motor lights at
// rest); upper Mach pinned by typical nose-tip ablation envelope.
// ---------------------------------------------------------------------------
PropulsionEnvelope envelope_for_solid_rocket() {
    PropulsionEnvelope env;
    env.mach_min = 0.0;
    env.mach_max = 6.0;
    env.mach_design = 3.0;
    env.altitude_min_m = 0.0;
    env.altitude_max_m = 50000.0;  // allow-hardcoded-physics: solid-rocket nose-ablation envelope ceiling (Sutton 9th ed. Ch.12) — per-propulsion-type limit
    env.alpha_max_rad = Scalar(25) * Scalar(M_PI) / Scalar(180);  // ≈ 0.4363
    env.beta_max_rad  = Scalar(10) * Scalar(M_PI) / Scalar(180);  // ≈ 0.1745
    env.near_limit_fraction = 0.90;
    return env;
}

}  // namespace jihad::dynamics
