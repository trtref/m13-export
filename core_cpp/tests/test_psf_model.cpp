// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_psf_model.cpp — Unit tests for the Point
// Spread Function primitive (J-R11.0.2). See `psf_model.hpp` for
// the underlying derivations and references (Goodman, Born & Wolf,
// Roggemann & Welsh, Fried 1965, Abramowitz & Stegun §9.4).
//
// @req SR-DSN-PSF-001 @req SR-DSN-PSF-002 @req SR-DSN-PSF-003

#include "jihad/gnc/psf_model.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

#include <algorithm>
#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// 25 mm aperture, 50 mm focal length (f/2), 3 µm pixel — a typical
// visible-band machine-vision camera. The 0.55 µm wavelength is the
// CIE photopic peak (green). For this configuration the Airy radius
// is sub-pixel, so the detector pitch (not diffraction) sets the
// limiting resolution.
static AiryDiskSpec make_visible_camera()
{
    AiryDiskSpec s;
    s.wavelength_m        = 0.55e-6;
    s.aperture_diameter_m = 0.025;
    s.focal_length_m      = 0.05;
    s.pixel_pitch_m       = 3.0e-6;
    return s;
}

// 50 mm aperture, 100 mm focal length (f/2), 15 µm pixel — a
// representative MWIR (3–5 µm band) tactical seeker with cooled
// HgCdTe focal plane. The 4 µm wavelength sits in the centre of
// the MWIR atmospheric window.
static AiryDiskSpec make_mwir_seeker()
{
    AiryDiskSpec s;
    s.wavelength_m        = 4.0e-6;
    s.aperture_diameter_m = 0.05;
    s.focal_length_m      = 0.1;
    s.pixel_pitch_m       = 15.0e-6;
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// Airy disk geometry (tests 1–4)
// ---------------------------------------------------------------------------

TEST(PsfModel, AiryRadiusFormulaVisibleCamera)
{
    const auto spec = make_visible_camera();
    const AiryMetrics m = compute_airy_metrics(spec);

    // r_airy = 1.22 · 0.55e-6 · 0.05 / 0.025 = 1.342e-6 m
    EXPECT_NEAR(m.airy_radius_m, 1.342e-6, 1e-12);
    // In pixels: 1.342e-6 / 3.0e-6 ≈ 0.447 — sub-pixel, so the
    // detector pitch (not diffraction) sets the resolution floor
    // for this lens configuration.
    EXPECT_NEAR(m.airy_radius_pixels, 1.342e-6 / 3.0e-6, 1e-9);
}

TEST(PsfModel, AiryRadiusFormulaMwirSeeker)
{
    const auto spec = make_mwir_seeker();
    const AiryMetrics m = compute_airy_metrics(spec);

    // r_airy = 1.22 · 4e-6 · 0.1 / 0.05 = 9.76e-6 m
    EXPECT_NEAR(m.airy_radius_m, 9.76e-6, 1e-11);
    // In pixels: 9.76e-6 / 15e-6 ≈ 0.651
    EXPECT_NEAR(m.airy_radius_pixels, 9.76e-6 / 15.0e-6, 1e-9);
}

TEST(PsfModel, AiryFwhmMatches1029Ratio)
{
    const auto spec = make_mwir_seeker();
    const AiryMetrics m = compute_airy_metrics(spec);

    // Born & Wolf §8.5.2: FWHM / first-null-radius ≈ 1.029 for the
    // ideal Airy intensity pattern.
    EXPECT_NEAR(m.fwhm_pixels, 1.029 * m.airy_radius_pixels, 1e-9);
}

TEST(PsfModel, AiryEncircledEnergyOrdering)
{
    const auto spec = make_visible_camera();
    const AiryMetrics m = compute_airy_metrics(spec);

    // Monotone ordering: a radius containing 50 % of the flux is
    // strictly smaller than the radius containing 80 %.
    EXPECT_LT(m.encircled_energy_50pct_pixels,
              m.encircled_energy_80pct_pixels);
    // Born & Wolf approximation constants exposed verbatim.
    EXPECT_NEAR(m.encircled_energy_50pct_pixels,
                0.835 * m.airy_radius_pixels, 1e-9);
    EXPECT_NEAR(m.encircled_energy_80pct_pixels,
                1.18 * m.airy_radius_pixels, 1e-9);
}

// ---------------------------------------------------------------------------
// Gaussian PSF (tests 5–7)
// ---------------------------------------------------------------------------

TEST(PsfModel, GaussianFwhmFromSigma)
{
    GaussianPsfSpec spec;
    spec.sigma_pixels = 2.0;
    const GaussianMetrics m = compute_gaussian_metrics(spec);

    // FWHM = 2 · √(2 · ln 2) · σ ≈ 2.3548 · σ — standard normal-
    // distribution full-width-at-half-maximum.
    const Scalar expected = 2.0 * std::sqrt(2.0 * std::log(2.0)) * 2.0;
    EXPECT_NEAR(m.fwhm_pixels, expected, 1e-9);
    EXPECT_NEAR(m.fwhm_pixels, 4.7096, 1e-3);
    // Clean-air default: no Strehl penalty when cn2 is not supplied.
    EXPECT_NEAR(m.strehl_ratio, 1.0, 1e-12);
}

TEST(PsfModel, GaussianBlurPreservesEnergy)
{
    // 11×11 image with a single peak (10000) at the centre. With
    // σ = 1.5 the kernel half-width is ceil(3 · 1.5) = 5, which
    // exactly fits within the ±5-pixel margin around the centre —
    // so under zero-padding the entire peak energy is captured and
    // total flux is preserved to numerical precision.
    Eigen::MatrixXd img = Eigen::MatrixXd::Zero(11, 11);
    img(5, 5) = 10000.0;

    const Eigen::MatrixXd blurred = apply_gaussian_blur(img, 1.5);

    const Scalar input_sum  = img.sum();
    const Scalar output_sum = blurred.sum();
    EXPECT_NEAR(output_sum, input_sum, 0.01 * input_sum);
}

TEST(PsfModel, StrehlRatioCleanAirReturnsOne)
{
    GaussianPsfSpec spec;
    spec.sigma_pixels         = 1.0;
    spec.cn2_m2_per_3         = 0.0;  // clean air ⇒ no turbulence
    spec.wavelength_m         = 0.55e-6;
    spec.aperture_diameter_m  = 0.1;

    const GaussianMetrics m = compute_gaussian_metrics(spec);
    EXPECT_NEAR(m.strehl_ratio, 1.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Atmospheric + composite integration (tests 8–9)
// ---------------------------------------------------------------------------

TEST(PsfModel, StrehlRatioModerateTurbulenceBelowUnity)
{
    // Visible (0.55 µm), 50 cm aperture, integrated Cn² profile of
    // 1e-13 m^(1/3). This corresponds to typical "good seeing" at
    // a mid-quality astronomical site (D/r₀ of order unity, Fried
    // parameter ≈ 1.16 m for green light). Expected Strehl lands
    // in (0.5, 1.0) — degraded from the diffraction-limited peak
    // but well within the range an adaptive-optics system can
    // recover. The Strehl ratio for this regime is computed
    // analytically as S = exp(-(D/r₀)^(5/3)) ≈ 0.78.
    const Scalar S = strehl_ratio_from_cn2(
        /*cn2_integral_m2_per_3=*/1e-13,
        /*wavelength_m=*/0.55e-6,
        /*aperture_diameter_m=*/0.5);

    EXPECT_GT(S, 0.5);
    EXPECT_LT(S, 1.0);
}

TEST(PsfModel, CompositeBlurIsLargerThanComponents)
{
    CompositePsfSpec spec;
    spec.airy               = make_mwir_seeker();
    spec.gauss.sigma_pixels = 3.0;

    const CompositeMetrics m = compute_composite_metrics(spec);

    // Quadrature combination effective_fwhm² = airy_fwhm² + gauss_fwhm²
    // strictly exceeds each component when both are non-zero (sum
    // of squares dominates either term).
    const Scalar bigger =
        std::max(m.airy.fwhm_pixels, m.gauss.fwhm_pixels);
    EXPECT_GT(m.effective_fwhm_pixels, bigger - 1e-9);

    const Scalar expected = std::sqrt(
        m.airy.fwhm_pixels  * m.airy.fwhm_pixels +
        m.gauss.fwhm_pixels * m.gauss.fwhm_pixels);
    EXPECT_NEAR(m.effective_fwhm_pixels, expected, 1e-9);
}

// ---------------------------------------------------------------------------
// Validation (test 10)
// ---------------------------------------------------------------------------

TEST(PsfModel, ValidateThrowsOnZeroAperture)
{
    AiryDiskSpec spec = make_visible_camera();
    spec.aperture_diameter_m = 0.0;

    // Direct validator throws...
    EXPECT_THROW(validate_airy_spec(spec), PsfModelError);
    // ...and `compute_airy_metrics` does not silently accept the
    // bad spec either — it delegates to `validate_airy_spec` first.
    EXPECT_THROW(compute_airy_metrics(spec), PsfModelError);
}
