// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/psf_model.cpp — Point Spread Function primitive
// implementation (J-R11.0.2). See the header for derivation notes,
// references, and the catalog of public types.
//
// CATEGORY: design_only
//
// @req SR-DSN-PSF-001 SR-DSN-PSF-002 SR-DSN-PSF-003

#include "jihad/gnc/psf_model.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <vector>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// bessel_j1 — Bessel function of the first kind, order 1, J₁(x).
//
// Abramowitz & Stegun §9.4 piecewise approximation:
//
//   * |x| < 3:  A&S 9.4.4 polynomial in y = (x/3)²
//
//        J₁(x)/x = ½ − 0.56249985 y + 0.21093573 y²
//                  − 0.03954289 y³ + 0.00443319 y⁴
//                  − 0.00031761 y⁵ + 0.00001109 y⁶
//
//     Reference error |ε| ≤ 1.3 × 10⁻⁸ on the interval.
//
//   * |x| ≥ 3:  A&S 9.4.6 asymptotic, with z = 3/|x|
//
//        f₁(z)  = 0.79788456 + 0.00000156 z + 0.01659667 z²
//                 + 0.00017105 z³ − 0.00249511 z⁴
//                 + 0.00113653 z⁵ − 0.00020033 z⁶
//        θ₁(x)  = |x| − 3π/4 + 0.12499612 z + 0.00005650 z²
//                 − 0.00637879 z³ + 0.00074348 z⁴
//                 + 0.00079824 z⁵ − 0.00029166 z⁶
//        J₁(x)  = sgn(x) · |x|^(-½) · f₁(z) · cos(θ₁(x))
//
//     Reference errors |ε_f| ≤ 4 × 10⁻⁸ and |ε_θ| ≤ 9 × 10⁻⁸ give
//     a combined absolute error in J₁ below 1.3 × 10⁻⁷ for the full
//     range x ≥ 3 (the worst case is the boundary x = 3 where the
//     asymptotic series is least convergent).
//
// `std::cyl_bessel_j(1, x)` is mathematically equivalent (C++17
// mathematical special functions, §29.6.5) but is not implemented
// on every toolchain we cross-compile against — MSVC, MinGW, and
// some ARM-GCC builds omit it. Hand-rolling the polynomial keeps
// behaviour identical across the host build and embedded targets,
// at a cost of < 60 floating-point operations per call.
//
// Symmetry: J₁ is odd, so J₁(−x) = −J₁(x). The polynomial branch
// is naturally odd in x (the factor `x ·` outside the polynomial
// flips sign); the asymptotic branch uses |x| in f₁ and θ₁ and
// then re-applies the sign at the end.
// ---------------------------------------------------------------------------
static double bessel_j1(double x)
{
    const double ax = std::abs(x);

    if (ax < 3.0) {
        const double y = (x / 3.0) * (x / 3.0);
        const double poly = 0.5
            + y * (-0.56249985
            + y * ( 0.21093573
            + y * (-0.03954289
            + y * ( 0.00443319
            + y * (-0.00031761
            + y *   0.00001109)))));
        return x * poly;
    }

    const double z = 3.0 / ax;
    const double f1 = 0.79788456
        + z * ( 0.00000156
        + z * ( 0.01659667
        + z * ( 0.00017105
        + z * (-0.00249511
        + z * ( 0.00113653
        + z *  -0.00020033)))));
    const double theta1 = ax - 2.35619449  // 3π/4
        + z * ( 0.12499612
        + z * ( 0.00005650
        + z * (-0.00637879
        + z * ( 0.00074348
        + z * ( 0.00079824
        + z *  -0.00029166)))));
    const double j1_abs = f1 * std::cos(theta1) / std::sqrt(ax);
    return (x < 0.0) ? -j1_abs : j1_abs;
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_airy_spec
//
// All four checks use the `!(x > 0)` form rather than `x <= 0` so
// that NaN is rejected as well — IEEE-754 NaN comparisons return
// false, and `x <= 0` would silently accept it.
// ---------------------------------------------------------------------------
void validate_airy_spec(const AiryDiskSpec& spec)
{
    if (!(spec.wavelength_m > 0.0)) {
        std::ostringstream oss;
        oss << "AiryDiskSpec: wavelength_m must be > 0, got "
            << spec.wavelength_m;
        throw PsfModelError(oss.str());
    }
    if (!(spec.aperture_diameter_m > 0.0)) {
        std::ostringstream oss;
        oss << "AiryDiskSpec: aperture_diameter_m must be > 0, got "
            << spec.aperture_diameter_m;
        throw PsfModelError(oss.str());
    }
    if (!(spec.focal_length_m > 0.0)) {
        std::ostringstream oss;
        oss << "AiryDiskSpec: focal_length_m must be > 0, got "
            << spec.focal_length_m;
        throw PsfModelError(oss.str());
    }
    if (!(spec.pixel_pitch_m > 0.0)) {
        std::ostringstream oss;
        oss << "AiryDiskSpec: pixel_pitch_m must be > 0, got "
            << spec.pixel_pitch_m;
        throw PsfModelError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// validate_gaussian_spec
//
// The optional Strehl inputs (cn2, wavelength, aperture) are NOT
// validated here — they have well-defined "absent" semantics
// (Strehl = 1 when any of the three is ≤ 0). Only `sigma_pixels`
// must be ≥ 0 (and not NaN) because that drives the convolution
// kernel size; a negative sigma has no physical meaning.
// ---------------------------------------------------------------------------
void validate_gaussian_spec(const GaussianPsfSpec& spec)
{
    if (spec.sigma_pixels < 0.0 || std::isnan(spec.sigma_pixels)) {
        std::ostringstream oss;
        oss << "GaussianPsfSpec: sigma_pixels must be >= 0, got "
            << spec.sigma_pixels;
        throw PsfModelError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// compute_airy_metrics
//
// Born & Wolf §8.5.2 closed forms:
//
//   r_airy = 1.22 · λ · f / D            (first-null radius in metres)
//   r_px   = r_airy / pixel_pitch_m      (same, in pixels)
//   FWHM   ≈ 1.029 · r_airy_pixels       (Born & Wolf table 8.2)
//   EE50   ≈ 0.835 · r_airy_pixels       (Born & Wolf §8.5 EE curve)
//   EE80   ≈ 1.18  · r_airy_pixels       (≈ first-dark-ring radius)
//
// Peak intensity normalised to 1 (ideal diffraction-limited optics
// with no apodisation and unit input flux).
// ---------------------------------------------------------------------------
AiryMetrics compute_airy_metrics(const AiryDiskSpec& spec)
{
    validate_airy_spec(spec);

    AiryMetrics m;
    m.airy_radius_m =
        1.22 * spec.wavelength_m * spec.focal_length_m / spec.aperture_diameter_m;
    m.airy_radius_pixels             = m.airy_radius_m / spec.pixel_pitch_m;
    m.fwhm_pixels                    = 1.029 * m.airy_radius_pixels;
    m.peak_intensity_normalised      = 1.0;
    m.encircled_energy_50pct_pixels  = 0.835 * m.airy_radius_pixels;
    m.encircled_energy_80pct_pixels  = 1.18  * m.airy_radius_pixels;
    return m;
}

// ---------------------------------------------------------------------------
// compute_gaussian_metrics
//
// FWHM = 2·√(2·ln 2) · σ ≈ 2.3548 · σ — the standard normal-
// distribution full-width-at-half-maximum (Roggemann & Welsh
// §3.4.1, also any statistics reference). Strehl is computed only
// when all three of (cn2, wavelength, aperture) are strictly
// positive — otherwise it stays at the struct default of 1.0
// (clean-air interpretation).
// ---------------------------------------------------------------------------
GaussianMetrics compute_gaussian_metrics(const GaussianPsfSpec& spec)
{
    validate_gaussian_spec(spec);

    GaussianMetrics m;
    m.sigma_pixels = spec.sigma_pixels;
    m.fwhm_pixels  = 2.0 * std::sqrt(2.0 * std::log(2.0)) * spec.sigma_pixels;

    if (spec.cn2_m2_per_3 > 0.0 &&
        spec.wavelength_m > 0.0 &&
        spec.aperture_diameter_m > 0.0) {
        m.strehl_ratio = strehl_ratio_from_cn2(
            spec.cn2_m2_per_3, spec.wavelength_m, spec.aperture_diameter_m);
    } else {
        m.strehl_ratio = 1.0;
    }
    return m;
}

// ---------------------------------------------------------------------------
// compute_composite_metrics
//
// Effective FWHM via quadrature addition: exact for two Gaussians
// (sum-of-variances), accurate to ~10 % when one component is the
// Airy core. The "dominant" label uses a factor-of-two threshold so
// the labelling is stable under small input perturbations near the
// crossover.
// ---------------------------------------------------------------------------
CompositeMetrics compute_composite_metrics(const CompositePsfSpec& spec)
{
    CompositeMetrics m;
    m.airy  = compute_airy_metrics(spec.airy);
    m.gauss = compute_gaussian_metrics(spec.gauss);
    m.effective_fwhm_pixels =
        std::sqrt(m.airy.fwhm_pixels  * m.airy.fwhm_pixels +
                  m.gauss.fwhm_pixels * m.gauss.fwhm_pixels);

    if (m.gauss.fwhm_pixels > 2.0 * m.airy.fwhm_pixels) {
        m.dominant_kind_label = 1.0;   // gauss-dominated
    } else if (m.airy.fwhm_pixels > 2.0 * m.gauss.fwhm_pixels) {
        m.dominant_kind_label = 0.0;   // airy-dominated
    } else {
        m.dominant_kind_label = 0.5;   // comparable widths
    }
    return m;
}

// ---------------------------------------------------------------------------
// strehl_ratio_from_cn2
//
// Fried (JOSA 1965) defines the atmospheric coherence diameter
//
//      r₀ = (0.06 · k² · ∫Cn²(h) dh)^(-3/5),   k = 2π/λ
//
// over the line of sight. The long-exposure Strehl ratio
// (Roggemann & Welsh §3.4) for a circular aperture D is then
//
//      S = exp(-(D/r₀)^(5/3))                   (conservative form)
//
// We use the conservative form deliberately — the Marechal small-
// aberration approximation S = exp(-3.44·(D/r₀)^(5/3)) decays
// faster and would over-predict the degradation, hiding achievable
// performance from system-level budgets.
//
// Returns 1 whenever cn2 ≤ 0 (clean air) or any of the three
// inputs is ≤ 0 (caller signalled "do not compute Strehl"). The
// final value is clamped into [0, 1] to defend against floating-
// point overshoot at extreme inputs.
// ---------------------------------------------------------------------------
Scalar strehl_ratio_from_cn2(Scalar cn2_integral_m2_per_3,
                              Scalar wavelength_m,
                              Scalar aperture_diameter_m)
{
    if (!(cn2_integral_m2_per_3 > 0.0)) {
        return 1.0;
    }
    if (!(wavelength_m > 0.0) || !(aperture_diameter_m > 0.0)) {
        return 1.0;
    }

    const Scalar k     = 2.0 * constants::PI / wavelength_m;
    const Scalar r0    = std::pow(0.06 * k * k * cn2_integral_m2_per_3,
                                  -3.0 / 5.0);
    const Scalar ratio = aperture_diameter_m / r0;
    const Scalar S     = std::exp(-std::pow(ratio, 5.0 / 3.0));

    if (S < 0.0) return 0.0;
    if (S > 1.0) return 1.0;
    return S;
}

// ---------------------------------------------------------------------------
// apply_gaussian_blur
//
// Algorithm:
//
//   1. Truncate the kernel at ±ceil(3·σ) (captures ≈ 99.7 % of the
//      Gaussian weight); renormalise so the truncated samples sum
//      to exactly 1.0.
//   2. Apply a 1-D convolution along rows, then along columns —
//      exploiting separability of the isotropic 2-D Gaussian:
//          exp(-(x²+y²)/(2σ²)) = exp(-x²/(2σ²)) · exp(-y²/(2σ²))
//      This reduces the cost from O(K²) to O(K) per output pixel
//      where K is the kernel length.
//   3. Zero-pad outside the image bounds. Interior pixels (those
//      at least `half_width` from every edge) always sample a full
//      normalised kernel and therefore preserve energy exactly;
//      edge pixels lose the fraction of weight that lies outside
//      the image — the documented "energy conservation modulo
//      boundary truncation" behaviour.
//
// `σ == 0` returns the input unchanged. `σ < 0` (or NaN) throws.
// The kernel half-width is clamped to ≥ 1 so the truncated kernel
// always covers at least the three pixels {−1, 0, +1}, avoiding a
// degenerate 1-tap kernel for sub-pixel sigma.
// ---------------------------------------------------------------------------
Eigen::MatrixXd apply_gaussian_blur(
    const Eigen::Ref<const Eigen::MatrixXd>& image, Scalar sigma_pixels)
{
    if (sigma_pixels < 0.0 || std::isnan(sigma_pixels)) {
        std::ostringstream oss;
        oss << "apply_gaussian_blur: sigma_pixels must be >= 0, got "
            << sigma_pixels;
        throw PsfModelError(oss.str());
    }
    if (sigma_pixels == 0.0) {
        return Eigen::MatrixXd(image);
    }

    const int half_width =
        std::max(1, static_cast<int>(std::ceil(3.0 * sigma_pixels)));
    const int kernel_len = 2 * half_width + 1;

    std::vector<Scalar> kernel(static_cast<std::size_t>(kernel_len));
    Scalar sum = 0.0;
    const Scalar inv_2sigma2 = 1.0 / (2.0 * sigma_pixels * sigma_pixels);
    for (int i = 0; i < kernel_len; ++i) {
        const Scalar d = static_cast<Scalar>(i - half_width);
        kernel[static_cast<std::size_t>(i)] = std::exp(-d * d * inv_2sigma2);
        sum += kernel[static_cast<std::size_t>(i)];
    }
    for (int i = 0; i < kernel_len; ++i) {
        kernel[static_cast<std::size_t>(i)] /= sum;
    }

    const int rows = static_cast<int>(image.rows());
    const int cols = static_cast<int>(image.cols());

    Eigen::MatrixXd horiz = Eigen::MatrixXd::Zero(rows, cols);
    for (int r = 0; r < rows; ++r) {
        for (int c = 0; c < cols; ++c) {
            Scalar acc = 0.0;
            for (int k = 0; k < kernel_len; ++k) {
                const int cc = c + (k - half_width);
                if (cc < 0 || cc >= cols) continue;
                acc += kernel[static_cast<std::size_t>(k)] * image(r, cc);
            }
            horiz(r, c) = acc;
        }
    }

    Eigen::MatrixXd output = Eigen::MatrixXd::Zero(rows, cols);
    for (int r = 0; r < rows; ++r) {
        for (int c = 0; c < cols; ++c) {
            Scalar acc = 0.0;
            for (int k = 0; k < kernel_len; ++k) {
                const int rr = r + (k - half_width);
                if (rr < 0 || rr >= rows) continue;
                acc += kernel[static_cast<std::size_t>(k)] * horiz(rr, c);
            }
            output(r, c) = acc;
        }
    }
    return output;
}

// ---------------------------------------------------------------------------
// airy_intensity_at_pixel_radius
//
//   x = π · r · D / (λ · f)    with r in metres (r_pixels · pixel_pitch_m)
//   I(r) / I_peak = (2 · J₁(x) / x)²
//
// L'Hôpital's rule gives `lim_{x→0} 2·J₁(x)/x = 1`, so the peak is
// I/I_peak = 1 — caught explicitly with the small-x branch to
// avoid a division-by-zero exception. Negative or zero radii also
// short-circuit to the peak value (the function is rotationally
// symmetric, so r = |r|).
// ---------------------------------------------------------------------------
Scalar airy_intensity_at_pixel_radius(Scalar r_pixels,
                                       const AiryDiskSpec& spec)
{
    validate_airy_spec(spec);

    if (r_pixels <= 0.0) {
        return 1.0;
    }

    const Scalar r_m = r_pixels * spec.pixel_pitch_m;
    const Scalar x   = constants::PI * r_m * spec.aperture_diameter_m /
                       (spec.wavelength_m * spec.focal_length_m);
    if (std::abs(x) < 1.0e-9) {
        return 1.0;
    }

    const double j1    = bessel_j1(static_cast<double>(x));
    const Scalar ratio = 2.0 * static_cast<Scalar>(j1) / x;
    return ratio * ratio;
}

}  // namespace jihad::gnc
