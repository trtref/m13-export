// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/ir_signature.cpp — Infrared target signature primitive
// implementation (J-R11.1.1). See the header for design notes,
// references (Hudson Ch. 3; Wolfe & Zissis 1985; NATO STO TR-SET-200;
// Vincent 2016), and coordinate conventions.
//
// CATEGORY: design_only
//
// @req SR-DSN-IRSIG-001 SR-DSN-IRSIG-002 SR-DSN-IRSIG-003

#include "jihad/gnc/ir_signature.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// band_limits — Vincent (2016) / MIL-STD-1972 detector band edges.
//
// The 5–8 μm gap is intentionally omitted as a band because
// atmospheric H₂O makes that window largely opaque at sea level
// (Hudson §4.3). Anything outside the listed cases falls through to
// MWIR — this is unreachable under normal use because `SpectralBand`
// is a strongly-typed enum; the default branch exists only to
// satisfy compilers that warn on non-exhaustive switch statements.
// ---------------------------------------------------------------------------
SpectralBandLimits band_limits(SpectralBand band)
{
    switch (band) {
        case SpectralBand::Visible: return {0.40e-6, 0.70e-6};
        case SpectralBand::NIR:     return {0.70e-6, 1.40e-6};
        case SpectralBand::SWIR:    return {1.40e-6, 3.00e-6};
        case SpectralBand::MWIR:    return {3.00e-6, 5.00e-6};
        case SpectralBand::LWIR:    return {8.00e-6, 12.0e-6};
    }
    return {3.00e-6, 5.00e-6};
}

// ---------------------------------------------------------------------------
// validate_ir_signature_spec
//
// Every guard uses the negated-positive idiom (`!(x > 0)`,
// `!(x >= 0 && x <= 1)`) so NaN inputs are rejected as well as
// out-of-range values (NaN comparisons return false in IEEE-754).
// ---------------------------------------------------------------------------
void validate_ir_signature_spec(const IRSignatureSpec& spec)
{
    if (!(spec.surface_temperature_K > 0.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: surface_temperature_K must be > 0, got "
            << spec.surface_temperature_K;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.emissivity >= 0.0 && spec.emissivity <= 1.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: emissivity must be in [0, 1], got "
            << spec.emissivity;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.projected_area_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: projected_area_m2 must be >= 0, got "
            << spec.projected_area_m2;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.cosine_exponent >= 0.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: cosine_exponent must be >= 0, got "
            << spec.cosine_exponent;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.plume_temperature_K >= 0.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: plume_temperature_K must be >= 0, got "
            << spec.plume_temperature_K;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.plume_emissivity >= 0.0 && spec.plume_emissivity <= 1.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: plume_emissivity must be in [0, 1], got "
            << spec.plume_emissivity;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.plume_area_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: plume_area_m2 must be >= 0, got "
            << spec.plume_area_m2;
        throw IRSignatureError(oss.str());
    }
    if (!(spec.plume_view_factor >= 0.0 && spec.plume_view_factor <= 1.0)) {
        std::ostringstream oss;
        oss << "IRSignatureSpec: plume_view_factor must be in [0, 1], got "
            << spec.plume_view_factor;
        throw IRSignatureError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// planck_radiance
//
// Hudson Ch. 3, eq. 3-6 (spectral radiance form):
//
//     B(λ, T) = (2 h c² / λ⁵) · 1 / (exp(h c / (λ k T)) − 1)
//
// Numerical guards:
//   * Degenerate inputs (λ ≤ 0, T ≤ 0) return 0 so the integrand
//     vanishes cleanly without throwing — the trapezoidal loop in
//     `band_integrated_radiance` validates T separately and never
//     calls this with T ≤ 0 anyway.
//   * Very large `c2 = hc/(λkT)` (cold target, short wavelength)
//     would overflow exp() at ≈ 709.78 for IEEE-754 double. We clip
//     at 700 (B is then < 1e-300 W/(m²·sr·m), well below any
//     conceivable measurement floor).
//   * `denom == 0` after the subtraction is impossible for c2 > 0
//     but the guard keeps Coverity quiet and protects against
//     subnormal underflow on exotic platforms.
// ---------------------------------------------------------------------------
Scalar planck_radiance(Scalar wavelength_m, Scalar temperature_K)
{
    if (!(wavelength_m > 0.0) || !(temperature_K > 0.0)) {
        return 0.0;
    }

    // c1 = 2 h c²  — first radiation constant (radiance form, no π).
    const Scalar c1 =
        2.0 * PLANCK_CONSTANT_JS * LIGHT_SPEED_M_S * LIGHT_SPEED_M_S;
    // c2_arg = h c / (λ k T) — dimensionless exponent.
    const Scalar c2_arg =
        (PLANCK_CONSTANT_JS * LIGHT_SPEED_M_S) /
        (wavelength_m * BOLTZMANN_CONSTANT_J_PER_K * temperature_K);

    if (c2_arg > 700.0) {
        return 0.0;
    }
    const Scalar denom = std::exp(c2_arg) - 1.0;
    if (!(denom > 0.0)) {
        return 0.0;
    }
    const Scalar lambda5 = std::pow(wavelength_m, 5.0);
    return c1 / (lambda5 * denom);
}

// ---------------------------------------------------------------------------
// band_integrated_radiance
//
// Trapezoidal rule over N evenly-spaced samples, factored as
//
//     L = ε · dλ · (½·B(λ₀) + B(λ₁) + … + B(λ_{N-2}) + ½·B(λ_{N-1}))
//
// We accumulate the half-weighted endpoints first, then the
// (N − 2) interior samples in a single tight loop. This form keeps
// the floating-point operation order identical to the textbook
// definition, which matters for ULP-level parity once the algorithm
// is mirrored in Python / WASM (Track B Rule §2).
// ---------------------------------------------------------------------------
Scalar band_integrated_radiance(Scalar temperature_K,
                                Scalar emissivity,
                                SpectralBand band,
                                int samples)
{
    if (samples < 2) {
        std::ostringstream oss;
        oss << "band_integrated_radiance: samples must be >= 2, got "
            << samples;
        throw IRSignatureError(oss.str());
    }
    if (!(emissivity >= 0.0 && emissivity <= 1.0)) {
        std::ostringstream oss;
        oss << "band_integrated_radiance: emissivity must be in [0, 1], got "
            << emissivity;
        throw IRSignatureError(oss.str());
    }
    if (!(temperature_K > 0.0)) {
        std::ostringstream oss;
        oss << "band_integrated_radiance: temperature_K must be > 0, got "
            << temperature_K;
        throw IRSignatureError(oss.str());
    }

    const SpectralBandLimits lims = band_limits(band);
    const Scalar dlambda =
        (lims.lambda_max_m - lims.lambda_min_m) /
        static_cast<Scalar>(samples - 1);

    Scalar integral =
        0.5 * (planck_radiance(lims.lambda_min_m, temperature_K) +
               planck_radiance(lims.lambda_max_m, temperature_K));

    for (int i = 1; i < samples - 1; ++i) {
        const Scalar lambda =
            lims.lambda_min_m + static_cast<Scalar>(i) * dlambda;
        integral += planck_radiance(lambda, temperature_K);
    }
    integral *= dlambda;

    return emissivity * integral;
}

// ---------------------------------------------------------------------------
// compute_ir_signature
//
// Body and plume are combined additively per Hudson §3.5 / NATO STO
// TR-SET-200 §3.2: the seeker sees the sum of radiant intensities
// because the two emitters occupy distinct (mostly non-overlapping)
// regions of the resolved scene at typical engagement ranges.
//
// Back-face shielding: `cos(view_angle) < 0` is clamped to 0 BEFORE
// raising to `cosine_exponent`. Without the clamp, an even exponent
// would silently lose the sign and re-illuminate the back face; an
// odd exponent would give a negative projected area. Clamping to 0
// keeps the model physically meaningful for any non-negative
// exponent. The plume is NOT clamped — for a tail-on view (θ ≈ π)
// the plume is in front and fully visible even though the body's
// back face is hidden. The user encodes that via `plume_view_factor`.
// ---------------------------------------------------------------------------
IRSignatureResult compute_ir_signature(const IRSignatureSpec& spec,
                                       Scalar view_angle_rad)
{
    validate_ir_signature_spec(spec);

    IRSignatureResult r;
    r.view_angle_rad = view_angle_rad;

    Scalar cos_theta = std::cos(view_angle_rad);
    if (cos_theta < 0.0) {
        cos_theta = 0.0;
    }
    const Scalar A_eff =
        spec.projected_area_m2 * std::pow(cos_theta, spec.cosine_exponent);
    r.projected_area_effective_m2 = A_eff;

    r.band_radiance_body_W_per_m2_sr = band_integrated_radiance(
        spec.surface_temperature_K, spec.emissivity, spec.band);
    r.intensity_body_W_per_sr =
        r.band_radiance_body_W_per_m2_sr * A_eff;

    const bool plume_active = (spec.plume_temperature_K > 0.0) &&
                              (spec.plume_emissivity   > 0.0) &&
                              (spec.plume_area_m2      > 0.0);
    if (plume_active) {
        r.band_radiance_plume_W_per_m2_sr = band_integrated_radiance(
            spec.plume_temperature_K, spec.plume_emissivity, spec.band);
        r.intensity_plume_W_per_sr =
            r.band_radiance_plume_W_per_m2_sr *
            spec.plume_area_m2 *
            spec.plume_view_factor;
    }

    r.intensity_total_W_per_sr =
        r.intensity_body_W_per_sr + r.intensity_plume_W_per_sr;
    return r;
}

}  // namespace jihad::gnc
