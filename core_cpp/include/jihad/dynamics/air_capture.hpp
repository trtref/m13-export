/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/air_capture.hpp — Air-capture mass-flow primitive for
// air-breathing propulsion (ramjet / scramjet / ducted rocket).
//
// J-R10.0.4 (DAL D, design_only).  This is the first-stage primitive in
// the R10 Advanced Propulsion Physics track: it converts a freestream
// ambient state (ρ_∞, V_∞, M_∞, α) and a capture-geometry spec into the
// ingested air mass-flow that feeds the downstream inlet diffuser and
// combustor models.
//
// Physical model
// --------------
// The fundamental difference between rocket and air-breathing engines
// is that the latter must ingest atmospheric oxidiser.  The captured
// mass flow follows from the streamtube cross-section ahead of the
// inlet (Heiser & Pratt §2.5.1):
//
//     ṁ_air  =  ρ_∞ · V_∞ · A_capture · η_capture(α, M)
//
// where
//
//   * A_capture is the geometric capture area (usually the inlet
//     entry area projected perpendicular to the freestream — for a
//     supersonic inlet this is throat-area × capture-ratio at design
//     condition);
//   * η_capture is a dimensionless capture efficiency that lumps
//     boundary-layer ingestion, off-design spillage, and angle-of-
//     attack mis-alignment into a single multiplier.
//
// η_capture is decomposed into three independent factors:
//
//     η_capture  =  η_baseline · η_α(α) · η_M(M)
//
//   1. η_baseline — a static cleanliness multiplier (0.95–1.00 for a
//      well-designed inlet at design point).
//
//   2. η_α(α) — angle-of-attack penalty (Heiser & Pratt §2.5.3):
//
//          η_α(α)  =  cos^n(|α|)        if |α| < α_critical
//          η_α(α)  =  collapse_factor   otherwise
//
//      n = 1 reproduces the geometric cosine projection of the inlet
//      area; n ≈ 2 is typical for high-Mach pitot inlets where the
//      shock layer thickens off-axis (Hill & Peterson Ch. 4).  Above
//      a critical AoA the inlet stalls and the captured streamtube
//      detaches — η collapses to a small residual (≈ 0.10).
//
//   3. η_M(M) — off-design Mach penalty (linear de-rate model):
//
//          η_M(M)  =  max(0, 1 − slope · |M − M_design|)
//
//      Setting M_design = 0 disables the term entirely, reducing the
//      model to baseline × AoA factor — useful for low-fidelity
//      back-of-the-envelope sizing where Mach off-design isn't known.
//
// The model is **stateless**: every call to `compute_air_capture()`
// reads only the spec + per-call inputs and returns a populated result
// struct.  No internal RNG, no allocation.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This primitive is part of the design-time
// air-breathing propulsion sizing toolchain; it is **not** linked into
// the flight binary on any current target (rocket boost-glide vehicles
// in R7/R8 use solid/liquid rockets exclusively).  When R10 hardware
// targets land, the equivalent primitive will be re-implemented under
// `flight_essential` with fixed-point math and HW-validated inlet maps.
//
// Consumer surface (Rule #10)
// ---------------------------
// This file feeds two downstream primitives:
//
//   * R10.0.1 InletDiffuser  — consumes ṁ_air and computes the
//     diffuser exit total pressure / temperature.
//   * R10.0.2 Combustor      — consumes ṁ_air for fuel-air ratio
//     scheduling and combustion mass-balance.
//
// References
// ----------
// * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion",
//   AIAA Education Series, 1994, §2.5 (Inlet stream-tube capture).
// * Hill, P. G. & Peterson, C. R., "Mechanics and Thermodynamics of
//   Propulsion", 2nd ed., Addison-Wesley, 1992, Ch. 4 (Air-breathing
//   engines, capture-area definitions).
// * Anderson, J. D., "Modern Compressible Flow", 3rd ed., McGraw-Hill,
//   2003, §5.8 (Supersonic inlet operating modes).
//
// @req SR-DSN-AIRCAP-001
// @req SR-DSN-AIRCAP-002
// @req SR-DSN-AIRCAP-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// AirCaptureSpec — geometry and capture-efficiency model parameters.
//
// All fields have physical units; defaults correspond to a small clean
// supersonic pitot inlet (0 mach-design = Mach penalty disabled).
// ---------------------------------------------------------------------------
struct AirCaptureSpec {
    /// Geometric capture area [m²] — typically the inlet entry area
    /// projected perpendicular to the freestream.  For supersonic inlets
    /// this is usually the throat area times the design capture ratio.
    Scalar capture_area_m2 = 0.0;

    /// Static efficiency multiplier [-] — accounts for boundary-layer
    /// ingestion, off-design losses, and small misalignments.  Typically
    /// 0.95–1.00 for a clean inlet at design point.  Must lie in [0, 1].
    Scalar baseline_efficiency = 1.0;

    /// Angle-of-attack penalty exponent [-].  Per Heiser & Pratt §2.5.3
    /// the effective capture efficiency varies as cos^n(α):
    ///   n = 0 → no AoA dependence (debug / 1-D models),
    ///   n = 1 → pure cosine geometric projection,
    ///   n ≈ 2 → high-Mach pitot inlet (shock layer thickening off-axis).
    /// Must be ≥ 0.
    Scalar aoa_loss_exponent = 1.0;

    /// Critical AoA before flow separation [rad].  If |α| ≥ this value
    /// the inlet stalls and the captured streamtube detaches; η collapses
    /// to `capture_collapse_factor`.  Default 0.349 rad ≈ 20°.  Must be > 0.
    Scalar aoa_critical_rad = 0.349;

    /// Residual efficiency after separation [-] — typically 0.05–0.15
    /// for a stalled inlet (much of the streamtube spills around the
    /// cowl lip).  Must lie in [0, 1].
    Scalar capture_collapse_factor = 0.10;

    /// Mach number at which the inlet is designed [-].  Set to 0 to
    /// disable Mach-dependent de-rate (model reduces to baseline × AoA).
    Scalar mach_design = 0.0;

    /// Linear off-design slope [per unit Mach].  Used as
    ///   η_M(M) = max(0, 1 − slope · |M − M_design|).
    /// E.g. 0.05 means 5 % efficiency loss per unit-Mach away from
    /// design.  Ignored when `mach_design == 0`.  Must be ≥ 0.
    Scalar mach_loss_slope = 0.0;
};

// ---------------------------------------------------------------------------
// AirCaptureInputs — per-call freestream ambient state.
//
// Typically populated from `AtmosphereModel` sampled at the current
// altitude, with `velocity_m_s` = true airspeed and `aoa_rad` from the
// 6-DoF orientation.
// ---------------------------------------------------------------------------
struct AirCaptureInputs {
    /// Freestream static density [kg/m³].  Must be ≥ 0.
    Scalar density_kg_m3 = 0.0;

    /// Freestream true airspeed magnitude |V_∞| [m/s].  Must be ≥ 0
    /// (zero permitted for the stationary / pad case).
    Scalar velocity_m_s = 0.0;

    /// Freestream Mach number [-].  Informational and used for the
    /// off-design Mach de-rate term.
    Scalar mach = 0.0;

    /// Body angle-of-attack [rad].  Sign-agnostic — only |α| is used.
    Scalar aoa_rad = 0.0;
};

// ---------------------------------------------------------------------------
// AirCaptureVerdict — qualitative classification of the operating point.
//
// Priority for combination of independent verdicts (AoA & Mach):
//   Separated > OffDesignMach > HighAlphaLoss > Nominal.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding AirCaptureVerdict requires:
//   - air_capture.cpp::compute_air_capture classification branch
//   - cascade priority (Separated > OffDesignMach > HighAlphaLoss > Nominal)
//   - test_air_capture.cpp + engine pipeline integration
//   - DAL B reviewer pass (drives capture-efficiency → thrust degradation)
// Rationale: 4 verdicts cover the inlet capture taxonomy on (α, Mach).
// Severity ordering is load-bearing for the cascade combine. A new
// value = new combined failure mode.
enum class AirCaptureVerdict {
    Nominal,         ///< |α| < critical AND η > 0.50; inlet near design.
    OffDesignMach,   ///< Mach mismatch dropped η_M below 0.80.
    HighAlphaLoss,   ///< |α| within 80 % of critical; flow attached but lossy.
    Separated,       ///< |α| ≥ critical; inlet stalled, η collapsed.
};

// ---------------------------------------------------------------------------
// AirCaptureResult — output of `compute_air_capture()`.
// ---------------------------------------------------------------------------
struct AirCaptureResult {
    /// Captured air mass-flow ṁ_air [kg/s].
    Scalar mass_flow_kg_s = 0.0;

    /// Effective capture efficiency η_capture actually used [-]; equal
    /// to baseline_efficiency · aoa_factor · mach_factor.
    Scalar effective_efficiency = 0.0;

    /// AoA factor cos^n(α) (or `capture_collapse_factor` if separated) [-].
    Scalar aoa_factor = 0.0;

    /// Mach off-design factor (1.0 when disabled) [-].
    Scalar mach_factor = 0.0;

    /// Qualitative verdict for telemetry / GUI annotation.
    AirCaptureVerdict verdict = AirCaptureVerdict::Nominal;
};

// ---------------------------------------------------------------------------
// AirCaptureError — invariant violation in spec or inputs.
// ---------------------------------------------------------------------------
class AirCaptureError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_air_capture_spec — throws `AirCaptureError` if any field of
// the spec is non-physical:
//   * capture_area_m2 ≤ 0
//   * baseline_efficiency ∉ [0, 1]
//   * aoa_loss_exponent < 0
//   * aoa_critical_rad ≤ 0
//   * capture_collapse_factor ∉ [0, 1]
//   * mach_loss_slope < 0
// ---------------------------------------------------------------------------
void validate_air_capture_spec(const AirCaptureSpec& spec);

// ---------------------------------------------------------------------------
// compute_air_capture — main entry point.  Validates `spec` and `inputs`,
// then computes ṁ_air and a populated `AirCaptureResult`.  Throws
// `AirCaptureError` on a bad spec or on physically nonsensical inputs
// (negative density or velocity).
// ---------------------------------------------------------------------------
[[nodiscard]] AirCaptureResult compute_air_capture(
    const AirCaptureSpec& spec, const AirCaptureInputs& inputs);

}  // namespace jihad::dynamics
