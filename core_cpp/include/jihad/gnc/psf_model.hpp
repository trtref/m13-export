/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/psf_model.hpp — Point Spread Function (PSF) primitive
// (J-R11.0.2).
//
// Purpose
// -------
// Second software-only primitive in track R11 (Advanced Seeker
// Physics). Imaging seekers (IR, multispectral, optical, etc.)
// resolve a point source not as a single pixel but as a finite
// spread governed by:
//
//   1. **Aperture diffraction** — even with perfect optics, a finite
//      aperture stop diffracts the incoming wavefront. The result
//      is the "Airy disk", a Bessel-function pattern centred on the
//      geometric image point, with first-null radius
//
//          r_airy = 1.22 · λ · f / D
//
//      in the focal plane (λ wavelength, f focal length, D aperture
//      diameter). This is the diffraction-limited optical resolution
//      and the absolute floor for any imaging seeker.
//
//   2. **Atmospheric turbulence** — refractive-index fluctuations
//      along the line of sight (parameterised by the integrated
//      Cn² profile) blur the wavefront. The effective long-exposure
//      PSF is well approximated by a 2-D Gaussian whose width
//      scales inversely with the Fried parameter r₀.
//
// Sister primitive to `CameraIntrinsics` (J-R11.0.1, already
// implemented in `camera_intrinsics.hpp`). Together they form the
// image-formation foundation for image-based seekers — the
// CameraIntrinsics primitive maps world rays to pixel coordinates,
// and PsfModel describes how a point source is spread across
// neighbouring pixels by the optical chain plus atmosphere.
//
// References
// ----------
//   * Goodman, J.W., "Introduction to Fourier Optics", 4th ed.,
//     McGraw-Hill, 2017, Chapter 6 — diffraction-limited imaging
//     and Airy pattern derivation.
//   * Born, M. & Wolf, E., "Principles of Optics", 7th ed.,
//     Cambridge University Press, 1999, §8.5.2 — Airy disk closed
//     form, encircled-energy table, and FWHM-to-first-null ratio.
//   * Roggemann, M.C. & Welsh, B.M., "Imaging Through Turbulence",
//     CRC Press, 1996, Chapter 3 — atmospheric MTF, Fried
//     parameter, Strehl-ratio derivation.
//   * Fried, D.L., "Optical Resolution Through a Randomly
//     Inhomogeneous Medium for Very Long and Very Short Exposures",
//     JOSA Vol. 56, No. 10, 1965, pp. 1372–1379 — original Fried-
//     parameter definition (r₀).
//   * Marechal, A., "Étude des effets combinés de la diffraction
//     et des aberrations géométriques sur l'image d'un point
//     lumineux", Rev. Opt. 26, 257–277, 1947 — Strehl-ratio small-
//     aberration approximation.
//   * Abramowitz, M. & Stegun, I.A., "Handbook of Mathematical
//     Functions", National Bureau of Standards, 1964, §9.4 —
//     polynomial (9.4.4) and asymptotic (9.4.6) approximations
//     for the Bessel function J₁ used by the Airy intensity
//     sampler.
//
// Design notes
// ------------
//   * Pure value types and free functions; no internal state. Two
//     calls with identical inputs produce identical outputs bit-
//     for-bit (subject to `-ffp-contract=off`).
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: PSF
//     modelling supports calibration tooling, image-quality
//     budgets, and seeker simulation — it never enters the flight
//     binary as-is. Production seekers compile hardware-specialised
//     PSF tables baked into the focal-plane driver.
//   * The Strehl ratio uses the conservative Fried-style form
//
//          S = exp( -(D/r₀)^(5/3) )
//
//     rather than the (more pessimistic) Marechal small-aberration
//     form `S = exp(-3.44·(D/r₀)^(5/3))`. The conservative variant
//     under-predicts the degradation when D/r₀ is small (good
//     seeing) and under-predicts even more strongly when D/r₀ is
//     large (poor seeing) — the right call for system-level budget
//     headroom calculations where excessive pessimism hides
//     achievable performance. See `strehl_ratio_from_cn2` for the
//     derivation.
//   * Bessel J₁ is hand-rolled (A&S 9.4.4 polynomial + 9.4.6
//     asymptotic) to keep portability across toolchains. C++17
//     defines `std::cyl_bessel_j` but it is not implemented on
//     every compiler we target (MSVC, MinGW, certain ARM GCC
//     builds). A polynomial approximation with documented error
//     bounds is cheaper and identical across hosts.
//
// @req SR-DSN-PSF-001 — Airy-disk diffraction geometry (first-null
//                       radius, FWHM, encircled-energy radii) from
//                       wavelength, aperture, focal length, pixel
//                       pitch.
// @req SR-DSN-PSF-002 — Atmospheric Gaussian PSF with sigma input
//                       and Strehl ratio derived from integrated
//                       Cn² profile (Fried parameter, Marechal /
//                       Fried form).
// @req SR-DSN-PSF-003 — Composite (Airy ⊗ Gaussian) metrics and a
//                       separable 2-D Gaussian-blur convolution
//                       helper for use by simulation pipelines.

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// PsfKind — categorical label for the dominant PSF source.
//
// Used by higher-level scene-rendering code to dispatch between
// diffraction-only, atmosphere-only, and combined PSF kernels. The
// `compute_*_metrics` functions populate `CompositeMetrics::
// dominant_kind_label` so callers can pick the cheapest equivalent
// model when one source dominates.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding PsfKind requires:
//   - psf_model.cpp::compute_*_metrics branch + `dominant_kind_label`
//   - test_psf_model.cpp + centroid extractor consumers
//   - DAL D reviewer pass (design-time imaging-chain modelling)
// Rationale: 3 kernels cover the canonical PSF taxonomy (Holst §10) —
// Airy (diffraction-limited), Gaussian (atmospheric), Composite
// (convolved). A new value = a new physical blur mechanism, not an enum
// extension.
enum class PsfKind {
    Airy,        ///< Diffraction-limited (perfect optics, no atmosphere).
    Gaussian,    ///< Atmospheric or sensor blur, approximated as 2-D Gaussian.
    Composite    ///< Convolved Airy ⊗ Gaussian; dominated by whichever is wider.
};

// ---------------------------------------------------------------------------
// AiryDiskSpec — geometric inputs for diffraction-limited PSF.
//
// All distances in metres. The wavelength is the OBSERVATION
// wavelength (≈ 4 µm for MWIR seekers, ≈ 10 µm for LWIR, ≈ 0.55 µm
// for visible green). The aperture is the entrance-pupil diameter
// (D), focal length is the effective EFL of the optical train, and
// pixel pitch converts focal-plane metres to pixels.
// ---------------------------------------------------------------------------
struct AiryDiskSpec {
    /// Observation wavelength (metres). Must be > 0.
    Scalar wavelength_m        = 0.0;
    /// Entrance-pupil diameter D (metres). Must be > 0.
    Scalar aperture_diameter_m = 0.0;
    /// Effective focal length f (metres). Must be > 0.
    Scalar focal_length_m      = 0.0;
    /// Detector pixel pitch (metres). Must be > 0.
    Scalar pixel_pitch_m       = 0.0;
};

// ---------------------------------------------------------------------------
// GaussianPsfSpec — sigma + optional atmospheric inputs.
//
//   * `sigma_pixels` is the RMS spread of the 2-D rotationally
//     symmetric Gaussian in pixel units (this is the σ that drives
//     `apply_gaussian_blur`).
//   * `cn2_m2_per_3` is the line-of-sight integrated refractive-
//     index structure parameter ∫Cn²(h) dh, in m^(1/3) (the usual
//     atmospheric-turbulence parameter). 0 means "clean air" and
//     forces Strehl = 1.
//   * `wavelength_m` and `aperture_diameter_m` are required when
//     `cn2_m2_per_3 > 0` to compute the Fried parameter r₀ and the
//     Strehl ratio. They may be left at 0 when the caller does not
//     want a Strehl computation.
// ---------------------------------------------------------------------------
struct GaussianPsfSpec {
    /// 1-D RMS spread (pixels). Must be ≥ 0; 0 is an identity blur.
    Scalar sigma_pixels        = 0.0;
    /// Line-of-sight integrated Cn² (m^(1/3)). 0 ⇒ Strehl = 1.
    Scalar cn2_m2_per_3        = 0.0;
    /// Wavelength for Strehl/Fried calculation (metres). Optional.
    Scalar wavelength_m        = 0.0;
    /// Aperture diameter for Strehl/Fried (metres). Optional.
    Scalar aperture_diameter_m = 0.0;
};

// ---------------------------------------------------------------------------
// CompositePsfSpec — Airy ⊗ Gaussian combined PSF inputs.
// ---------------------------------------------------------------------------
struct CompositePsfSpec {
    AiryDiskSpec    airy;
    GaussianPsfSpec gauss;
};

// ---------------------------------------------------------------------------
// AiryMetrics — geometric measures of a diffraction-limited PSF.
//
//   * `airy_radius_m` is the canonical Airy-disk radius
//     r = 1.22·λ·f/D — the first null of the Airy intensity
//     pattern, expressed in metres at the focal plane.
//   * `airy_radius_pixels` is the same radius divided by the pixel
//     pitch; values < 1 mean the diffraction core is sub-pixel and
//     the detector itself is the limiting resolution stage.
//   * `fwhm_pixels ≈ 1.029 · airy_radius_pixels` — Born & Wolf
//     §8.5.2, the ratio of FWHM to first-null radius for the ideal
//     Airy intensity.
//   * `peak_intensity_normalised` is 1 for an ideal Airy pattern;
//     when nested inside a CompositeMetrics it may be attenuated
//     by the atmospheric Strehl ratio.
//   * `encircled_energy_50pct_pixels` and `_80pct_pixels` are the
//     radii containing 50 % and ≈ 80 % of the total Airy flux,
//     using the conventional Born & Wolf approximations
//     EE50 ≈ 0.835·r and EE80 ≈ 1.18·r (the latter is close to the
//     first-dark-ring radius).
// ---------------------------------------------------------------------------
struct AiryMetrics {
    Scalar airy_radius_m                  = 0.0;
    Scalar airy_radius_pixels             = 0.0;
    Scalar fwhm_pixels                    = 0.0;
    Scalar peak_intensity_normalised      = 1.0;
    Scalar encircled_energy_50pct_pixels  = 0.0;
    Scalar encircled_energy_80pct_pixels  = 0.0;
};

// ---------------------------------------------------------------------------
// GaussianMetrics — width + Strehl ratio for a Gaussian PSF.
//
// FWHM = 2·√(2·ln 2)·σ ≈ 2.3548·σ for a 1-D Gaussian (and the same
// factor applies to the radial half-width-at-half-maximum of the
// rotationally symmetric 2-D Gaussian).
// ---------------------------------------------------------------------------
struct GaussianMetrics {
    Scalar sigma_pixels = 0.0;
    Scalar fwhm_pixels  = 0.0;
    Scalar strehl_ratio = 1.0;  ///< 1 = perfect, 0 = totally washed out.
};

// ---------------------------------------------------------------------------
// CompositeMetrics — both PSF components plus the convolved width.
//
//   * `effective_fwhm_pixels = √(fwhm_airy² + fwhm_gauss²)` — exact
//     for two Gaussians (sum-of-variances identity), accurate to
//     ~10 % when one component is the Airy core (which is itself
//     close to Gaussian near the peak).
//   * `dominant_kind_label`:
//        0   → airy-dominated (gauss FWHM ≤ ½ airy FWHM)
//        1   → gauss-dominated (gauss FWHM ≥ 2 × airy FWHM)
//        0.5 → comparable widths (one within a factor of two of
//              the other).
// ---------------------------------------------------------------------------
struct CompositeMetrics {
    AiryMetrics     airy;
    GaussianMetrics gauss;
    Scalar          effective_fwhm_pixels = 0.0;
    Scalar          dominant_kind_label   = 0.0;
};

// ---------------------------------------------------------------------------
// PsfModelError — thrown on invalid spec parameters or out-of-range
// inputs to the convolution helpers.
//
// `design_only` code uses `std::runtime_error` subclasses directly
// — NOT the `JIHAD_THROW_OR_TRAP` macro (which is reserved for
// flight code where exceptions are forbidden under the mcu profile).
// ---------------------------------------------------------------------------
class PsfModelError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_airy_spec — sanity-check Airy disk inputs.
//
// Throws `PsfModelError` when wavelength_m, aperture_diameter_m,
// focal_length_m, or pixel_pitch_m is ≤ 0. Each check uses the
// pattern `!(x > 0)` so that a NaN in any field is also rejected
// (NaN comparisons return false).
// ---------------------------------------------------------------------------
void validate_airy_spec(const AiryDiskSpec& spec);

// ---------------------------------------------------------------------------
// validate_gaussian_spec — sanity-check Gaussian PSF inputs.
//
// Throws `PsfModelError` when `sigma_pixels < 0` (or NaN). The
// optional Strehl-calculation inputs (cn2_m2_per_3, wavelength_m,
// aperture_diameter_m) may all be 0 — the caller has chosen not to
// compute Strehl.
// ---------------------------------------------------------------------------
void validate_gaussian_spec(const GaussianPsfSpec& spec);

// ---------------------------------------------------------------------------
// compute_airy_metrics — closed-form Airy disk geometry.
//
// Throws `PsfModelError` via `validate_airy_spec` for ill-formed
// input.
// ---------------------------------------------------------------------------
AiryMetrics compute_airy_metrics(const AiryDiskSpec& spec);

// ---------------------------------------------------------------------------
// compute_gaussian_metrics — Gaussian PSF width + optional Strehl.
//
// Strehl is computed only when all three of (cn2, wavelength,
// aperture) are strictly positive; otherwise `strehl_ratio` remains
// at its default value of 1.0.
// ---------------------------------------------------------------------------
GaussianMetrics compute_gaussian_metrics(const GaussianPsfSpec& spec);

// ---------------------------------------------------------------------------
// compute_composite_metrics — both components combined.
// ---------------------------------------------------------------------------
CompositeMetrics compute_composite_metrics(const CompositePsfSpec& spec);

// ---------------------------------------------------------------------------
// strehl_ratio_from_cn2 — long-exposure Strehl ratio from
// integrated turbulence.
//
//   Fried parameter:  r₀ = (0.06 · k² · ∫Cn²)^(-3/5),   k = 2π/λ
//   Conservative Strehl: S = exp(-(D/r₀)^(5/3))
//
// (The Marechal small-aberration form S = exp(-3.44·(D/r₀)^(5/3))
// is more pessimistic; we use the conservative variant so system
// resolution budgets retain headroom — see header design notes.)
//
// Returns 1 when `cn2_integral_m2_per_3 ≤ 0` or when either of
// `wavelength_m` / `aperture_diameter_m` is ≤ 0 (caller chose to
// suppress the Strehl penalty). Output clamped to [0, 1].
// ---------------------------------------------------------------------------
Scalar strehl_ratio_from_cn2(Scalar cn2_integral_m2_per_3,
                              Scalar wavelength_m,
                              Scalar aperture_diameter_m);

// ---------------------------------------------------------------------------
// apply_gaussian_blur — 2-D separable Gaussian convolution.
//
// Output has the same shape as the input. Kernel half-width is
// `ceil(3·σ)` (captures ≈ 99.7 % of the Gaussian's analytical
// weight) and the truncated kernel is renormalised so its discrete
// sum is exactly 1.0.
//
// Boundary handling: ZERO-PADDING outside the image. Interior
// pixels (those at least `half_width` from every edge) always see
// the full normalised kernel and therefore preserve energy
// exactly; edge pixels lose a small fraction of energy whose
// contribution falls off the image — the "energy conservation
// modulo boundary truncation" behaviour exercised by the unit
// tests.
//
// `σ == 0` is the identity (returns a copy of the input
// unchanged). `σ < 0` (or NaN) throws `PsfModelError`.
// ---------------------------------------------------------------------------
Eigen::MatrixXd apply_gaussian_blur(
    const Eigen::Ref<const Eigen::MatrixXd>& image, Scalar sigma_pixels);

// ---------------------------------------------------------------------------
// airy_intensity_at_pixel_radius — analytical Airy intensity at a
// given focal-plane radius.
//
//   x = π · (r_pixels · pixel_pitch_m) · D / (λ · f)
//   I(r) / I_peak = ( 2 · J₁(x) / x )²
//
// Closed-form sample of the Airy pattern. Returns 1 at r = 0
// (limit `lim_{x→0} 2·J₁(x)/x = 1`) and falls to its first null at
// the canonical Airy radius r = 1.22·λ·f/D in metres.
// ---------------------------------------------------------------------------
Scalar airy_intensity_at_pixel_radius(Scalar r_pixels,
                                       const AiryDiskSpec& spec);

}  // namespace jihad::gnc
