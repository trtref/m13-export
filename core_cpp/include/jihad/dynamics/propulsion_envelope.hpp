/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/propulsion_envelope.hpp — Operating-envelope checker for
// air-breathing and rocket propulsion (J-R10.0.5, DAL D, design_only).
//
// Fifth and final primitive in the R10 P18a Air-Breathing Foundation track.
// Declares the per-engine operating box on four axes (Mach, geometric
// altitude, body angle-of-attack, side-slip) and classifies a current
// flight state into one of five qualitative verdicts:
//
//   * Nominal   — every axis comfortably inside its nominal band.
//   * NearLimit — at least one axis sits inside the configurable warning
//                 band (default = last 10 % of the limit).
//   * Unstart   — Mach has dropped below the engine's lower ignition
//                 threshold; the airbreathing inlet cannot establish a
//                 captured stream-tube and the combustor extinguishes
//                 (Heiser & Pratt §11.3, "inlet-engine-airframe matching").
//   * Flameout  — body angle-of-attack or side-slip has exceeded the
//                 inlet's attached-flow envelope; the flow separates from
//                 the cowl lip and combustion can no longer be sustained
//                 (Anderson, "Modern Compressible Flow", Ch. 4, on
//                 oblique-shock detachment limits).
//   * Outside   — the state has left the operating box for non-recoverable
//                 reasons: thermal / structural Mach ceiling, insufficient
//                 atmospheric density at the upper altitude limit, or
//                 destructive dynamic pressure / q·α at the lower altitude
//                 limit.
//
// Severity ordering (highest first; see propulsion_envelope.cpp for the
// rationale comment):
//
//     Outside  >  Flameout  >  Unstart  >  NearLimit  >  Nominal.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This primitive is part of the R10 design-time
// air-breathing toolchain and the R9 post-flight RCA pipeline.  It is NOT
// linked into any flight binary on current targets: the fleet rockets
// burn solid / liquid propellant and have no airbreathing inlets.  When
// dedicated ramjet hardware lands, the equivalent flight-side primitive
// will be re-implemented with fixed-point math and HW-validated maps.
//
// Consumer surface (Rule #10)
// ---------------------------
// Two upstream consumers in the design-time tool-chain:
//
//   * R9 diagnostic engine (post-flight RCA) — consumes the per-axis
//     status + offending_axis string to author human-readable failure
//     narratives ("inlet unstart at t = 14.3 s, Mach dropped to 1.84
//     against minimum 2.00").
//   * R10.1+ engine classes (Ramjet, Scramjet, SolidRocket) — gate their
//     internal solvers; when the verdict is Outside / Unstart / Flameout,
//     the engine's thrust / Isp computation is short-circuited to zero
//     and a fault flag is raised on the propulsion state-bus.
//
// References
// ----------
//   * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion,"
//     AIAA Education Series, 1994, §11.3 (Inlet-engine-airframe matching
//     and the operating-box concept).
//   * Anderson, J. D., "Modern Compressible Flow: With Historical
//     Perspective," 3rd ed., McGraw-Hill, 2003, Ch. 4 (Oblique-shock
//     attached / detached transition — sets the AoA flameout limit).
//   * McClinton, C. R. et al., "X-43A Hyper-X Flight Test Results,"
//     AIAA-2005-3370 and JPP 2006 — Mach 6.8 / 9.6 flight envelopes,
//     reference scramjet operating-box numbers.
//
// @req SR-DSN-ENVELOPE-001
// @req SR-DSN-ENVELOPE-002
// @req SR-DSN-ENVELOPE-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>
#include <string>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// EnvelopeVerdict — qualitative classification of an operating point.
//
// Severity ordering used by `check_envelope` is:
//
//     Outside  >  Flameout  >  Unstart  >  NearLimit  >  Nominal.
//
// See propulsion_envelope.cpp for the engineering rationale (why Flameout
// beats Unstart, and why Outside outranks both).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding EnvelopeVerdict requires:
//   - propulsion_envelope.cpp cascade ordering (Outside > Flameout > ...)
//   - test_propulsion_envelope.cpp + engine pipeline mapping
//   - DAL B reviewer pass (drives engine-envelope reporting)
// Rationale: 5 verdicts cover the propulsion envelope severity ladder
// (Nominal < NearLimit < Unstart < Flameout < Outside). The ordering is
// load-bearing — reordering breaks the cascade in compute_envelope.
// A new value = new envelope-failure mode.
enum class EnvelopeVerdict {
    Nominal,    ///< All axes within nominal bounds, comfortable margin.
    NearLimit,  ///< Any axis within the warning band (default last 10 %).
    Unstart,    ///< Mach < ignition threshold — engine cannot ingest enough air.
    Flameout,   ///< |α| or |β| beyond envelope — inlet flow separates.
    Outside,    ///< Outside the absolute operating box on any axis.
};

// ---------------------------------------------------------------------------
// PropulsionEnvelope — static description of an engine's operating box.
//
// Populated once per engine instance from engineering-textbook envelopes
// (see `envelope_for_ramjet` / `envelope_for_scramjet` /
// `envelope_for_solid_rocket` factory helpers below) or from a fleet
// rocket YAML configuration.  All fields have explicit units; defaults
// are all zero so an uninitialised envelope fails `validate_envelope`
// loudly rather than silently passing every state.
// ---------------------------------------------------------------------------
struct PropulsionEnvelope {
    // -- Mach axis ------------------------------------------------------
    /// Lower Mach limit [-].  Below this the engine cannot ignite (ramjet
    /// stream-tube collapse, scramjet combustion blow-out) and the
    /// verdict is `Unstart`.  Must satisfy `mach_min >= 0`.
    Scalar mach_min = 0.0;

    /// Upper Mach limit [-].  Above this the verdict is `Outside`
    /// (thermal / structural ceiling — combustor exit temperature
    /// exceeds material limits, inlet lip stagnation heating exceeds
    /// allowables).  Must satisfy `mach_max > mach_min`.
    Scalar mach_max = 0.0;

    /// Design Mach [-], informational only.  Centre of the efficient band
    /// — not used by `check_envelope`, but consumed by the R9 diagnostic
    /// narrator and by the R10.1+ engine classes for off-design penalty
    /// modelling.
    Scalar mach_design = 0.0;

    // -- Altitude axis --------------------------------------------------
    /// Lower geometric altitude [m].  Below this the verdict is
    /// `Outside`: dynamic pressure q = 0.5·ρ·V² and q·α exceed
    /// structural / load-path limits; for scramjets the combustor exit
    /// pressure also exceeds the nozzle structural envelope.  Negative
    /// values are permitted (Dead Sea, dry-lake test ranges) — only NaN
    /// is rejected.
    Scalar altitude_min_m = 0.0;

    /// Upper geometric altitude [m].  Above this the verdict is
    /// `Outside`: ρ_∞ is too low for the air-breather to capture useful
    /// mass-flow, or for a solid rocket the recovery atmosphere is no
    /// longer dense enough for stable parachute deploy.  Must satisfy
    /// `altitude_max_m > altitude_min_m`.
    Scalar altitude_max_m = 0.0;

    // -- Angle-of-attack axis -------------------------------------------
    /// Symmetric AoA limit [rad].  `|state.alpha_rad| > alpha_max_rad`
    /// triggers `Flameout` (flow separation off the cowl lip; the
    /// oblique shock becomes detached and the captured stream-tube
    /// collapses — Anderson Ch. 4).  Must satisfy `0 < alpha_max_rad <=
    /// π/2`; no real engine tolerates |α| ≥ 90 ° in flight.
    Scalar alpha_max_rad = 0.0;

    // -- Side-slip axis -------------------------------------------------
    /// Symmetric side-slip limit [rad].  `|state.beta_rad| >
    /// beta_max_rad` triggers `Flameout` for the same reasons as the
    /// AoA axis (asymmetric inlet capture, side-spillage, asymmetric
    /// shock train).  Must satisfy `0 < beta_max_rad <= π/2`.
    Scalar beta_max_rad = 0.0;

    // -- Warning band ---------------------------------------------------
    /// Fraction of the per-axis limit at which the `NearLimit` verdict
    /// is raised [-].  Default 0.90 ⇒ "the last 10 % of any axis range
    /// counts as NearLimit".  Must lie in (0, 1].
    Scalar near_limit_fraction = 0.90;
};

// ---------------------------------------------------------------------------
// PropulsionState — per-call snapshot of the vehicle's flight condition.
//
// Typically populated from the 6-DoF state vector + atmosphere model:
//   * `mach`      = ‖V_inertial − V_wind‖ / a(altitude)
//   * `alpha_rad` = atan2(V_body_z, V_body_x)
//   * `beta_rad`  = asin(V_body_y / ‖V_body‖)
// ---------------------------------------------------------------------------
struct PropulsionState {
    /// Freestream Mach number [-].
    Scalar mach = 0.0;

    /// Geometric altitude above the WGS-84 reference ellipsoid [m].
    Scalar altitude_m = 0.0;

    /// Body angle-of-attack [rad], signed.  Only |α| is compared against
    /// `alpha_max_rad`; the envelope check is symmetric.
    Scalar alpha_rad = 0.0;

    /// Body side-slip angle [rad], signed.  Only |β| is compared against
    /// `beta_max_rad`.
    Scalar beta_rad = 0.0;
};

// ---------------------------------------------------------------------------
// EnvelopeAxisStatus — per-axis breakdown returned in
// `EnvelopeCheckResult` for diagnostic narration (R9 RCA pipeline).
// ---------------------------------------------------------------------------
struct EnvelopeAxisStatus {
    /// `true` when the axis value has left its absolute operating bounds.
    bool out_of_bounds = false;

    /// `true` when the axis value is inside the warning band (only set
    /// when `out_of_bounds == false`).
    bool near_limit = false;

    /// Normalised distance to the limit [-]:
    ///   * Bounded axis (Mach / altitude):
    ///       0  ⇒ centred between min and max,
    ///       1  ⇒ at min or max,
    ///       >1 ⇒ outside.
    ///   * Symmetric axis (AoA / side-slip):
    ///       |value| / limit  ⇒ 0 centred, 1 at limit, >1 outside.
    Scalar normalised_distance = 0.0;
};

// ---------------------------------------------------------------------------
// EnvelopeCheckResult — output of `check_envelope`.
// ---------------------------------------------------------------------------
struct EnvelopeCheckResult {
    /// Combined verdict under the documented severity ordering.
    EnvelopeVerdict verdict = EnvelopeVerdict::Nominal;

    // Per-axis breakdown — useful for the R9 diagnostic narrator.
    EnvelopeAxisStatus mach_status;
    EnvelopeAxisStatus altitude_status;
    EnvelopeAxisStatus alpha_status;
    EnvelopeAxisStatus beta_status;

    /// Name of the axis that triggered the worst-severity verdict, one of
    /// `"mach"`, `"altitude"`, `"alpha"`, `"beta"`, or the empty string
    /// when `verdict == Nominal`.  Ties broken by the canonical axis
    /// ordering above (mach, altitude, alpha, beta).
    std::string offending_axis;

    /// Numeric envelope score in [0, 1] —
    ///   1.0 ⇒ perfectly centred on every axis,
    ///   0.5 ⇒ roughly at the warning-band edge on the worst axis,
    ///   0.0 ⇒ at or past the limit on at least one axis.
    /// Computed as `min over axes of (1 - clamp(normalised_distance, 0,
    /// 1))`.
    Scalar envelope_score = 1.0;
};

// ---------------------------------------------------------------------------
// EnvelopeError — invariant violation in the envelope spec or in the
// supplied state (NaN field).  All envelope routines throw this type
// directly; we deliberately do NOT route through `JIHAD_THROW_OR_TRAP`
// because this primitive is design_only and the host-side test harness
// expects standard C++ exceptions.
// ---------------------------------------------------------------------------
class EnvelopeError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_envelope — throws `EnvelopeError` on any non-physical field:
//
//   * mach_min < 0  OR  mach_max <= mach_min
//   * NaN altitude bound  OR  altitude_max_m <= altitude_min_m
//   * alpha_max_rad <= 0  OR  alpha_max_rad > π/2
//   * beta_max_rad  <= 0  OR  beta_max_rad  > π/2
//   * near_limit_fraction ∉ (0, 1]
//
// Called automatically from `check_envelope`; exposed publicly so callers
// can validate a configuration at boot before the first state arrives.
// ---------------------------------------------------------------------------
void validate_envelope(const PropulsionEnvelope& env);

// ---------------------------------------------------------------------------
// check_envelope — main entry point.  Validates the envelope, validates
// the state (NaN-rejects only — out-of-range states are *detected*, not
// rejected), and returns a populated `EnvelopeCheckResult` covering:
//
//   1. Per-axis `EnvelopeAxisStatus` (out_of_bounds, near_limit,
//      normalised_distance).
//   2. The combined verdict under the documented severity ordering.
//   3. The offending axis name (empty when Nominal).
//   4. An aggregate scalar envelope score in [0, 1].
//
// Throws `EnvelopeError` only on an invalid envelope spec or on a NaN
// field in `state`; any well-formed (finite) state is classified, not
// rejected.
// ---------------------------------------------------------------------------
[[nodiscard]] EnvelopeCheckResult check_envelope(
    const PropulsionEnvelope& env, const PropulsionState& state);

// ---------------------------------------------------------------------------
// Factory helpers — engineering-textbook envelopes used as defaults in
// unit tests and as starting points for fleet rocket configuration.
//
// All numbers cite Heiser & Pratt §11.3 (operating-box concept) and the
// X-43A / X-51A flight-test reports for the airbreathing cases; the
// solid rocket envelope reflects a generic high-performance sounding
// rocket envelope (Sutton, "Rocket Propulsion Elements", 9th ed., Ch.
// 12).
//
// Ramjet:       Mach [2.0,  5.0],   alt [0,     30 km],  α 15°,  β 5°.
// Scramjet:     Mach [5.0, 15.0],   alt [20,    80 km],  α  8°,  β 3°.
// SolidRocket:  Mach [0.0,  6.0],   alt [0,     50 km],  α 25°,  β 10°.
// ---------------------------------------------------------------------------
PropulsionEnvelope envelope_for_ramjet();
PropulsionEnvelope envelope_for_scramjet();
PropulsionEnvelope envelope_for_solid_rocket();

}  // namespace jihad::dynamics
