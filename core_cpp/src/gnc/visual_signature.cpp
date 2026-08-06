// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/visual_signature.cpp — Visible-band target signature
// primitive implementation (J-R11.1.3). See the header for design
// notes, references (McCluney 2014; Wolfe 1998; Holst 2017; CIE 85),
// and coordinate conventions.
//
// CATEGORY: design_only
//
// @req SR-DSN-VISIG-001 SR-DSN-VISIG-002 SR-DSN-VISIG-003

#include "jihad/gnc/visual_signature.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Internal constants — verdict thresholds and Phong sharpness.
//
// `kLowSunZenithRad` (80°) and `kBacklitAngleRad` (135°) come from
// the Holst (2017) §3.6 daytime EO engagement-envelope heuristics.
// `kPhongSharpness = 50` represents a moderately polished surface
// per Holst §4.5 Fig. 4.12; see the header "Design notes" section
// for the full rationale (a single design-time exponent kept
// constant to preserve bit-identical outputs across calls).
// ---------------------------------------------------------------------------
constexpr Scalar kLowSunZenithRad = 80.0  * constants::PI / 180.0;
constexpr Scalar kBacklitAngleRad = 135.0 * constants::PI / 180.0;
constexpr Scalar kPhongSharpness  = 50.0;

}  // namespace

// ---------------------------------------------------------------------------
// validate_visual_signature_spec
//
// Every guard uses the negated-positive idiom (`!(x >= 0 && x <= 1)`,
// `!(x > 0)`) so NaN inputs are rejected as well as out-of-range
// values (NaN comparisons return false in IEEE-754). Ordering of
// the checks follows the struct declaration order so a verbose
// integration-test crash log reports the first bad field rather
// than a "downstream" one.
// ---------------------------------------------------------------------------
void validate_visual_signature_spec(const VisualSignatureSpec& spec)
{
    if (!(spec.albedo >= 0.0 && spec.albedo <= 1.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: albedo must be in [0, 1], got "
            << spec.albedo;
        throw VisualSignatureError(oss.str());
    }
    if (!(spec.specular_fraction >= 0.0 && spec.specular_fraction <= 1.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: specular_fraction must be in [0, 1], got "
            << spec.specular_fraction;
        throw VisualSignatureError(oss.str());
    }
    if (!(spec.silhouette_area_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: silhouette_area_m2 must be >= 0, got "
            << spec.silhouette_area_m2;
        throw VisualSignatureError(oss.str());
    }
    if (!(spec.cosine_exponent >= 0.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: cosine_exponent must be >= 0, got "
            << spec.cosine_exponent;
        throw VisualSignatureError(oss.str());
    }
    if (!(spec.solar_irradiance_W_per_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: solar_irradiance_W_per_m2 must be >= 0, "
               "got "
            << spec.solar_irradiance_W_per_m2;
        throw VisualSignatureError(oss.str());
    }
    if (!(spec.color_temperature_K > 0.0)) {
        std::ostringstream oss;
        oss << "VisualSignatureSpec: color_temperature_K must be > 0, got "
            << spec.color_temperature_K;
        throw VisualSignatureError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// compute_visual_signature
//
// Mirrors the IRSignature flow: validate the spec, sanity-check the
// geometry, then assemble the result step-by-step. Back-face
// shielding for the silhouette is implemented identically — clamp
// cos to 0 BEFORE pow — which keeps the model physically meaningful
// for any non-negative exponent (see `ir_signature.cpp` for the long
// form of the argument).
//
// The verdict tree resolves above-/below-horizon first (sun zenith),
// then the geometry-based diagnostics. The ordering matters: a
// `Night` engagement is always Night regardless of how the target
// faces the observer — a back-face check at night would produce a
// misleading `Shadowed` verdict because there is no light to cast a
// shadow. Likewise `LowSun` outranks `Shadowed` so the planner can
// decide whether to switch to IR before the silhouette geometry
// matters.
// ---------------------------------------------------------------------------
VisualSignatureResult compute_visual_signature(
    const VisualSignatureSpec& spec,
    Scalar sun_zenith_rad,
    Scalar target_view_angle_rad,
    Scalar sun_to_observer_angle_rad)
{
    validate_visual_signature_spec(spec);

    if (!std::isfinite(sun_zenith_rad)) {
        throw VisualSignatureError(
            "compute_visual_signature: sun_zenith_rad is not finite");
    }
    if (!std::isfinite(target_view_angle_rad)) {
        throw VisualSignatureError(
            "compute_visual_signature: target_view_angle_rad is not finite");
    }
    if (!std::isfinite(sun_to_observer_angle_rad)) {
        throw VisualSignatureError(
            "compute_visual_signature: sun_to_observer_angle_rad is not "
            "finite");
    }

    VisualSignatureResult r;
    r.sun_zenith_rad = sun_zenith_rad;

    // Step 3: solar irradiance on the target plane (Wolfe 1998 §2.3).
    // Sub-horizon sun gives cos < 0; clamp to 0 so the integrand
    // vanishes cleanly without producing negative irradiance.
    Scalar cos_sun = std::cos(sun_zenith_rad);
    if (cos_sun < 0.0) {
        cos_sun = 0.0;
    }
    r.irradiance_on_target_W_per_m2 =
        spec.solar_irradiance_W_per_m2 * cos_sun;

    // Step 4: Lambertian diffuse radiance (McCluney 2014 eq. 7.18).
    // The (1 − f_s) factor preserves total reflected energy when a
    // non-zero specular fraction is also active.
    r.diffuse_radiance_W_per_m2_sr =
        (1.0 - spec.specular_fraction) *
        spec.albedo *
        r.irradiance_on_target_W_per_m2 /
        constants::PI;

    // Step 5: simplified Phong specular lobe (Holst 2017 §4.5).
    // Sun-to-observer angle ≥ π/2 puts the source and observer on
    // opposite hemispheres relative to the surface; clamp the
    // cosine to 0 so pow() never receives a negative base.
    Scalar cos_specular = std::cos(sun_to_observer_angle_rad);
    if (cos_specular < 0.0) {
        cos_specular = 0.0;
    }
    r.specular_radiance_W_per_m2_sr =
        spec.specular_fraction *
        spec.albedo *
        r.irradiance_on_target_W_per_m2 *
        std::pow(cos_specular, kPhongSharpness) /
        (2.0 * constants::PI);

    // Step 6: total reflected band radiance.
    r.total_radiance_W_per_m2_sr =
        r.diffuse_radiance_W_per_m2_sr +
        r.specular_radiance_W_per_m2_sr;

    // Step 7: projected silhouette area with back-face clamp
    // (CIE 85 §3 / Holst 2017 §3.2). Clamping cos_view BEFORE pow
    // means an even cosine_exponent never silently re-illuminates
    // the back face, and an odd exponent never gives a negative
    // projected area — both are required by the physical model.
    Scalar cos_view = std::cos(target_view_angle_rad);
    if (cos_view < 0.0) {
        cos_view = 0.0;
    }
    r.projected_area_effective_m2 =
        spec.silhouette_area_m2 *
        std::pow(cos_view, spec.cosine_exponent);

    // Step 8: radiant intensity (point-source equivalent at typical
    // engagement ranges where the seeker IFOV resolves to a point).
    r.intensity_W_per_sr =
        r.total_radiance_W_per_m2_sr *
        r.projected_area_effective_m2;

    // Step 9: engagement-envelope verdict (Holst §3.6 heuristics).
    if (sun_zenith_rad > constants::PI / 2.0) {
        r.verdict = VisualVerdict::Night;
    } else if (sun_zenith_rad > kLowSunZenithRad) {
        r.verdict = VisualVerdict::LowSun;
    } else if (cos_view <= 0.0) {
        r.verdict = VisualVerdict::Shadowed;
    } else if (sun_to_observer_angle_rad > kBacklitAngleRad) {
        r.verdict = VisualVerdict::Backlit;
    } else {
        r.verdict = VisualVerdict::DirectSunlight;
    }

    return r;
}

}  // namespace jihad::gnc
