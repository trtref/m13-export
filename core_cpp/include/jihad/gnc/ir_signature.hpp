/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/ir_signature.hpp — Infrared target signature primitive
// (J-R11.1.1, P19b).
//
// Purpose
// -------
// First primitive in track R11.1 (Target Signature Modelling). Given
// a target's surface temperature, emissivity, projected area, and
// aspect angle, compute the band-integrated radiant intensity that an
// IR seeker would see in a specified spectral band (Visible, NIR,
// SWIR, MWIR, LWIR). The result will feed the seeker SNR computation
// (R11.2.3) and replace the present hard-coded `nominal_snr_db`
// constant in `seeker_model.cpp`.
//
// Sister primitives in `core_cpp/include/jihad/gnc/`:
//   * `camera_intrinsics.hpp`         — pixel ↔ ray geometry (R11.0.1)
//   * `point_spread_function.hpp`     — optical blur kernel (R11.1.2, queued)
//   * `pixel_detector_noise.hpp`      — sensor noise model  (R11.1.3, queued)
//
// Physics
// -------
// Planck's law for spectral radiance of a blackbody:
//
//     B(λ, T) = (2 h c² / λ⁵) · 1 / (exp(h c / (λ k T)) − 1)
//
// Units: W / (m² · sr · m). Constants:
//
//     h = 6.62607015e-34  J·s   (Planck constant, SI exact)
//     c = 2.99792458e8    m/s   (speed of light,   SI exact)
//     k = 1.380649e-23    J/K   (Boltzmann constant, SI exact)
//
// Band-integrated radiance (gray-body, piecewise-constant ε per band):
//
//     L(T, band) = ε · ∫_{λ_min}^{λ_max} B(λ, T) dλ        [W/(m²·sr)]
//
// We use trapezoidal integration over N ≥ 2 sub-intervals
// (default N = 1024). Real engineering data sheets specify a single
// emissivity per band, so the spectral structure of ε(λ) is folded
// into the per-band value — see Wolfe & Zissis (1985), Ch. 2.
//
// Radiant intensity (point-source approximation, Lambertian flat
// plate):
//
//     I(T, band, θ) = L(T, band) · A_projected(θ)          [W/sr]
//     A_projected(θ) = A · cos^n(θ)
//
// where n is the cosine exponent (1 for a flat plate, 0 for a
// spherical isotropic emitter fully visible at every angle).
// Backface shielding: cos(θ) ≤ 0 → A_projected = 0.
//
// Plume contribution
// ------------------
// A hot exhaust plume adds extra band radiance:
//
//     I_total(θ) = I_body(θ) + L_plume(T_plume) · A_plume · F_view
//
// where A_plume and F_view (view factor ∈ [0, 1]) are typically small
// for a side-aspect view and ≈ 1 for tail-aspect. The plume is
// treated as a separate gray-body emitter; its emissivity, area, and
// view factor are independent of the body. See NATO STO TR-SET-200
// §3 for the missile-vs-aircraft plume signature ratios that motivate
// this decomposition.
//
// References
// ----------
//   * Hudson, R.D., "Infrared System Engineering", Wiley, 1969
//     (reprint 2004), Chapter 3 — definitive radiometric reference;
//     Planck integral, band integration, emissivity & view-factor
//     models for tactical IR targets.
//   * Wolfe, W.L. & Zissis, G.J. (eds.), "The Infrared Handbook",
//     ERIM / SPIE, 1985, Chapters 2 & 5 — spectral band data and
//     plume emissivity tables for engine and exhaust components.
//   * NATO STO TR-SET-200, "EW Modelling of IR Threats", 2017
//     (declassified) — guidance on missile-vs-aircraft signature
//     ratios and aspect-angle dependence used by tactical seekers.
//   * Vincent, J.D., "Fundamentals of Infrared Detector Operation
//     and Testing", 2nd ed., Wiley, 2016 — practical detector-band
//     physics and band-limit conventions adopted here.
//
// Design notes
// ------------
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this code
//     supports seeker simulation, signature trade studies, and the
//     R11.2.3 SNR replacement work; it never enters the flight
//     binary as-is (flight seekers will compile pre-tabulated band
//     intensities, not run the Planck integral at update rate).
//   * Pure value types; no internal state. Two calls with identical
//     inputs produce bit-identical outputs under `-ffp-contract=off`.
//   * Numerical safety: `planck_radiance` returns 0 for non-positive
//     wavelength or temperature, and clamps the exp() argument at
//     700 so the result silently underflows to 0 instead of
//     overflowing IEEE-754 double. This keeps the trapezoidal loop
//     numerically robust at very low temperatures and short
//     wavelengths.
//
// @req SR-DSN-IRSIG-001 — Planck spectral radiance and band-integrated
//                          radiance over Visible / NIR / SWIR / MWIR /
//                          LWIR with piecewise-constant emissivity.
// @req SR-DSN-IRSIG-002 — Radiant intensity with aspect-angle
//                          dependence A · cos^n(θ) and back-face
//                          shielding (θ > 90° → A_eff = 0).
// @req SR-DSN-IRSIG-003 — Optional plume add-on (independent T, ε,
//                          area, view factor) and full input
//                          validation with `IRSignatureError`.

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Fundamental physical constants — SI exact values (CODATA 2019).
//
// Declared `constexpr` in the header so callers (parity tests, future
// pybind wrapper, downstream SNR computation) can reference them
// without an extra link dependency. Definitions live in
// `<cmath>`-free arithmetic so the values are independent of the
// platform's math library.
// ---------------------------------------------------------------------------
constexpr Scalar PLANCK_CONSTANT_JS         = 6.62607015e-34;  // h
constexpr Scalar LIGHT_SPEED_M_S            = 2.99792458e8;    // c
constexpr Scalar BOLTZMANN_CONSTANT_J_PER_K = 1.380649e-23;    // k

// ---------------------------------------------------------------------------
// SpectralBand — enumerated detector bands.
//
// Boundaries follow the Vincent (2016) convention also used by the
// MIL-STD-1972 detector taxonomy:
//
//     Visible : 0.40 – 0.70 μm     human eye / Si-CCD
//     NIR     : 0.70 – 1.40 μm     Si extended / InGaAs short
//     SWIR    : 1.40 – 3.00 μm     extended InGaAs / cooled InSb short
//     MWIR    : 3.00 – 5.00 μm     InSb / HgCdTe — engine hot parts
//     LWIR    : 8.00 – 12.0 μm     HgCdTe / microbolometer — body skin
//
// The 5–8 μm gap is intentionally NOT a separate band because
// atmospheric water vapour makes it largely opaque at sea level.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SpectralBand requires:
//   - ir_signature.cpp::SpectralBandLimits table + radiance integration
//   - test_ir_signature.cpp + atmospheric_transmittance / pixel_noise
//   - DAL D reviewer pass (design-time IR signature modelling)
// Rationale: 5 bands cover the standard EO/IR detector taxonomy
// (Visible / NIR / SWIR / MWIR / LWIR). The 5–8 μm gap is intentional
// (opaque atmosphere). A new value would need a new physical detector
// technology + atmospheric transmittance curve.
enum class SpectralBand {
    Visible,
    NIR,
    SWIR,
    MWIR,
    LWIR
};

// ---------------------------------------------------------------------------
// SpectralBandLimits — wavelength bounds of a band, in metres.
// ---------------------------------------------------------------------------
struct SpectralBandLimits {
    Scalar lambda_min_m = 0.0;
    Scalar lambda_max_m = 0.0;
};

// ---------------------------------------------------------------------------
// IRSignatureSpec — input parameters to `compute_ir_signature`.
//
// The body model is a Lambertian gray-body flat plate; the plume is
// an independent gray-body emitter mixed in by the
// `plume_view_factor`. Setting `plume_temperature_K = 0` (the
// default) disables the plume term entirely so the call collapses to
// the body-only signature.
// ---------------------------------------------------------------------------
struct IRSignatureSpec {
    /// Body skin / surface temperature in Kelvin. Must be > 0.
    Scalar surface_temperature_K = 0.0;

    /// Body emissivity in [0, 1] — Lambertian gray-body approximation.
    /// Real targets average 0.6 – 0.95 depending on paint, oxidation,
    /// and skin condition (Wolfe & Zissis §2.4).
    Scalar emissivity = 0.0;

    /// Physical projected area at view_angle = 0 (m²). Must be ≥ 0.
    /// A value of 0 is legal (inert sub-pixel target).
    Scalar projected_area_m2 = 0.0;

    /// Detector spectral band of interest.
    SpectralBand band = SpectralBand::MWIR;

    /// Aspect-angle dependence exponent in A · cos^n(θ).
    ///   n = 1 → flat plate (true Lambertian projection)
    ///   n = 0 → spherical / isotropic emitter (no angle dependence)
    /// Must be ≥ 0. Fractional values are allowed for empirical fits
    /// to measured RCS-style aspect curves.
    Scalar cosine_exponent = 1.0;

    /// Plume add-on parameters. Plume contributes only when
    /// `plume_temperature_K > 0` AND `plume_emissivity > 0` AND
    /// `plume_area_m2 > 0`.
    Scalar plume_temperature_K = 0.0;   ///< Plume effective temperature (K).
    Scalar plume_emissivity    = 0.0;   ///< Plume emissivity in [0, 1].
    Scalar plume_area_m2       = 0.0;   ///< Plume area (m²).
    /// View-factor accounts for geometric exposure of the plume to
    /// the seeker (≈ 1 tail-on, ≈ 0 nose-on). Must lie in [0, 1].
    Scalar plume_view_factor   = 1.0;
};

// ---------------------------------------------------------------------------
// IRSignatureResult — output of `compute_ir_signature`.
//
// All radiance quantities are band-integrated (units W/(m²·sr));
// intensities are point-source equivalents (units W/sr).
// ---------------------------------------------------------------------------
struct IRSignatureResult {
    /// Body band radiance L_body = ε_body · ∫B(λ, T_body) dλ.
    Scalar band_radiance_body_W_per_m2_sr  = 0.0;
    /// Plume band radiance L_plume (0 when the plume term is disabled).
    Scalar band_radiance_plume_W_per_m2_sr = 0.0;
    /// Body intensity I_body = L_body · A · cos^n(θ).
    Scalar intensity_body_W_per_sr         = 0.0;
    /// Plume intensity I_plume = L_plume · A_plume · F_view.
    Scalar intensity_plume_W_per_sr        = 0.0;
    /// Sum of body and plume intensities — what the seeker actually sees.
    Scalar intensity_total_W_per_sr        = 0.0;
    /// Projected body area A · cos^n(θ) (m²); 0 when back-face shielded.
    Scalar projected_area_effective_m2     = 0.0;
    /// Echoed view angle (rad) for traceability.
    Scalar view_angle_rad                  = 0.0;
};

// ---------------------------------------------------------------------------
// IRSignatureError — thrown on invalid `IRSignatureSpec`.
//
// `design_only` code uses `std::runtime_error` subclasses directly,
// NOT the `JIHAD_THROW_OR_TRAP` macro (which is reserved for flight
// code under the `mcu` profile where exceptions are forbidden).
// ---------------------------------------------------------------------------
class IRSignatureError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// band_limits — wavelength bounds for the given detector band.
// ---------------------------------------------------------------------------
SpectralBandLimits band_limits(SpectralBand band);

// ---------------------------------------------------------------------------
// validate_ir_signature_spec — range-check all parameters.
//
// Throws `IRSignatureError` on:
//   * surface_temperature_K ≤ 0
//   * emissivity outside [0, 1]
//   * projected_area_m2 < 0          (zero allowed)
//   * cosine_exponent  < 0
//   * plume_temperature_K < 0        (zero allowed = plume disabled)
//   * plume_emissivity outside [0, 1]
//   * plume_area_m2    < 0           (zero allowed)
//   * plume_view_factor outside [0, 1]
// ---------------------------------------------------------------------------
void validate_ir_signature_spec(const IRSignatureSpec& spec);

// ---------------------------------------------------------------------------
// planck_radiance — spectral radiance at a single wavelength.
//
//     B(λ, T) = (2 h c² / λ⁵) · 1 / (exp(h c / (λ k T)) − 1)
//
// Units: W / (m² · sr · m).
//
// Returns 0 for non-positive λ or T (so the integrand silently
// vanishes for degenerate inputs instead of throwing or producing
// NaN). Also returns 0 when the exp() argument exceeds 700, which
// would overflow IEEE-754 double — in that regime B is effectively
// zero anyway.
// ---------------------------------------------------------------------------
Scalar planck_radiance(Scalar wavelength_m, Scalar temperature_K);

// ---------------------------------------------------------------------------
// band_integrated_radiance — trapezoidal integration of ε · B(λ, T)
// over the band.
//
//     L(T, band) = ε · ∫_{λ_min}^{λ_max} B(λ, T) dλ      [W / (m² · sr)]
//
// `samples` is the number of evaluation points (≥ 2). The default
// N = 1024 keeps the relative truncation error below 1e-3 for all
// supported bands and temperatures in [100 K, 10000 K]; reducing to
// 128 typically costs another ~0.5 % accuracy (see test
// `BandIntegrationConvergesWithMoreSamples`).
//
// Throws `IRSignatureError` on samples < 2, T ≤ 0, or ε ∉ [0, 1].
// ---------------------------------------------------------------------------
Scalar band_integrated_radiance(
    Scalar temperature_K,
    Scalar emissivity,
    SpectralBand band,
    int samples = 1024);

// ---------------------------------------------------------------------------
// compute_ir_signature — full body + plume signature at a view angle.
//
// `view_angle_rad` is the angle between the line-of-sight and the
// body's surface normal: 0 = head-on (maximum projected area), π/2 =
// edge-on (zero projected area), > π/2 = back face (shielded).
//
// Algorithm:
//   1. validate_ir_signature_spec(spec)
//   2. cos_theta = max(cos(view_angle_rad), 0)        — back-face clamp
//   3. A_eff    = projected_area_m2 · cos_theta^n
//   4. L_body   = band_integrated_radiance(T_body, ε_body, band)
//   5. I_body   = L_body · A_eff
//   6. if plume parameters non-zero:
//          L_plume = band_integrated_radiance(T_plume, ε_plume, band)
//          I_plume = L_plume · A_plume · F_view
//   7. I_total = I_body + I_plume
//
// Throws `IRSignatureError` on any invalid input (delegates to
// `validate_ir_signature_spec`).
// ---------------------------------------------------------------------------
[[nodiscard]] IRSignatureResult compute_ir_signature(
    const IRSignatureSpec& spec,
    Scalar view_angle_rad);

}  // namespace jihad::gnc
