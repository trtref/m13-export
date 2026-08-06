/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/visual_signature.hpp — Visible-band target signature
// primitive (J-R11.1.3, P19b).
//
// Purpose
// -------
// Third primitive in track R11.1 (Target Signature Modelling). Given
// a target's surface albedo, silhouette area, aspect dependence, and
// the solar / observer geometry, compute the reflected radiance and
// radiant intensity that a daytime optical seeker (Spice GPS+EO,
// GBU-39, AGM-130 daytime mode) would receive in the visible band
// (0.4-0.7 µm).
//
// Sister primitives in `core_cpp/include/jihad/gnc/`:
//   * `ir_signature.hpp`              — infrared radiance (R11.1.1) ✓
//   * `rcs_model.hpp`                 — radar cross section (R11.1.2)
//   * `point_spread_function.hpp`     — optical blur kernel (R11.0.2)
//
// Physics
// -------
// Lambertian (matte) reflectance from a gray-body surface — McCluney
// (2014) Ch. 7, eq. 7.18:
//
//     L_diffuse(θ_s) = (1 − f_s) · ρ · E(θ_s) / π        [W/(m²·sr)]
//
// where ρ ∈ [0, 1] is the albedo (diffuse reflectance), f_s ∈ [0, 1]
// is the specular fraction, and E is the incident irradiance on the
// surface.
//
// Specular (mirror-like) reflection approximated by a Phong cosine-
// power lobe — Holst (2017) §4.5:
//
//     L_specular(φ) = f_s · ρ · E · cos^{n_s}(φ) / (2π)  [W/(m²·sr)]
//
// where n_s is the specular sharpness exponent and φ is the angle
// between the specular reflection direction (target-to-sun mirrored
// about the surface normal) and the target-to-observer direction.
// For a flat plate viewed at normal incidence the implementation
// uses `sun_to_observer_angle_rad` directly as a proxy for φ, which
// is exact when the surface normal bisects the sun-target-observer
// angle (the common "head-on" engagement assumption).
//
// Irradiance on the target plane from a directional source at zenith
// angle θ_s — Wolfe (1998) §2.3:
//
//     E(θ_s) = E_solar · max(cos θ_s, 0)                 [W/m²]
//
// Projected silhouette area with aspect dependence (CIE 85 §3 /
// Holst 2017 §3.2):
//
//     A_eff(θ_v) = A · max(cos θ_v, 0)^{n_v}             [m²]
//
// Radiant intensity (point-source equivalent at engagement ranges):
//
//     I = (L_diffuse + L_specular) · A_eff               [W/sr]
//
// Solar spectrum constants (CIE Publication 85, Table 2):
//   * Total solar constant (top of atmosphere):  1361 W/m²
//   * Visible-band fraction (0.4-0.7 µm):       ≈ 46.5 %
//   * Visible solar irradiance (default):       ≈ 633 W/m²
//
// Verdict heuristics (Holst 2017 §3.6, EO engagement envelopes):
//   * sun_zenith > 90°        → Night          (sun below horizon)
//   * sun_zenith ∈ [80°, 90°] → LowSun         (long shadow, low contrast)
//   * cos(view)  ≤ 0          → Shadowed       (target back face)
//   * sun_to_obs > 135°       → Backlit        (sun roughly behind target)
//   * otherwise               → DirectSunlight
//
// References
// ----------
//   * McCluney, W. R., "Introduction to Radiometry and Photometry",
//     2nd ed., Artech House, 2014, Chapters 5 & 7 — definitive
//     radiometric reference; Lambertian reflection, projected area,
//     intensity-radiance relationship.
//   * Wolfe, W. L., "Introduction to Radiometry", SPIE Press, 1998,
//     §2.3 — solar irradiance values and air-mass corrections used
//     for the 633 W/m² default visible-band figure.
//   * Holst, G. C., "Electro-Optical Imaging System Performance",
//     6th ed., SPIE Press, 2017, §3.2 & §4.5 — practical EO seeker
//     performance, aspect-dependent silhouette, simplified Phong
//     specular lobe for tactical scene modelling.
//   * CIE Publication 85, "Solar Spectral Irradiance", 1989,
//     Table 2 — visible-band fraction (≈ 46.5 %) of the solar
//     constant used here as the design-time default.
//
// Design notes
// ------------
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this code
//     supports daytime EO seeker simulation, signature trade studies,
//     and engagement-envelope analysis; flight seekers compile pre-
//     tabulated reflectance maps and never run this simplified Phong
//     model at update rate.
//   * Pure value types; no internal state. Two calls with identical
//     inputs produce bit-identical outputs under `-ffp-contract=off`.
//   * Specular sharpness n_s = 50 was chosen as a representative
//     "shiny metal" exponent (Holst 2017 §4.5 Fig. 4.12). Larger
//     values (≈ 100-500) model mirror-like polish; smaller values
//     (≈ 5-10) model brushed paint. We omit anisotropic terms and
//     wavelength-dependent Fresnel coefficients — both are out of
//     scope for a band-integrated tactical model.
//   * Sister to `IRSignature` — same Spec/Result/Error/validation
//     idiom, same C++17 patterns, same error class hierarchy
//     (`std::runtime_error` subclass, never `JIHAD_THROW_OR_TRAP`
//     because design-only code is allowed to throw).
//
// @req SR-DSN-VISIG-001 — Lambertian + simplified Phong specular
//                          reflectance with solar irradiance and
//                          zenith-angle dependence.
// @req SR-DSN-VISIG-002 — Aspect-dependent silhouette projection
//                          A_eff = A · cos^n(view_angle) with
//                          back-face clamping.
// @req SR-DSN-VISIG-003 — Engagement-envelope verdict
//                          (DirectSunlight / LowSun / Backlit /
//                          Night / Shadowed) and full input
//                          validation via `VisualSignatureError`.

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Solar spectrum constants — CIE Publication 85 (1989) / Wolfe (1998) §2.3.
//
// Top-of-atmosphere total solar constant (1361 W/m²), visible-band
// fraction (≈ 46.5 % of total power lies in 0.4-0.7 µm per CIE 85
// Table 2), and the rounded design-time default for the visible-
// band irradiance figure (633 W/m²) used by `VisualSignatureSpec::
// solar_irradiance_W_per_m2`. Declared `constexpr` so callers
// (parity tests, future pybind wrapper, downstream SNR computation)
// can reference them without an extra link dependency.
// ---------------------------------------------------------------------------
constexpr Scalar SOLAR_CONSTANT_W_PER_M2 = 1361.0;  // top of atmosphere, total
constexpr Scalar SOLAR_VISIBLE_FRACTION  = 0.465;   // CIE 85 Table 2
constexpr Scalar SOLAR_VISIBLE_W_PER_M2  = 633.0;   // = 1361 · 0.465 (rounded)

// ---------------------------------------------------------------------------
// VisualSignatureSpec — input parameters to `compute_visual_signature`.
//
// Defaults represent a non-reflective, zero-area inert target so that
// downstream code that constructs the spec member-by-member never
// produces a spurious bright reflection from partially-initialised
// fields. The two angle-related defaults (`cosine_exponent = 1`,
// `solar_irradiance_W_per_m2 = 633`, `color_temperature_K = 5778`)
// are the canonical "flat plate / clear noon / solar spectrum"
// engagement assumption.
// ---------------------------------------------------------------------------
struct VisualSignatureSpec {
    /// Lambertian gray-body diffuse reflectance ρ ∈ [0, 1].
    /// Typical values: white paint 0.80, olive drab 0.05, snow 0.85,
    /// asphalt 0.10 (McCluney 2014 Table 5.2). Must lie in [0, 1].
    Scalar albedo = 0.0;

    /// Specular fraction f_s ∈ [0, 1]: fraction of reflected energy
    /// routed into the mirror-like Phong lobe vs the pure Lambertian
    /// diffuse term.
    ///   0 = pure matte (Lambertian only)
    ///   1 = pure mirror (Phong specular only)
    Scalar specular_fraction = 0.0;

    /// Projected silhouette area (m²) at view_angle = 0 (head-on).
    /// For an aircraft this is the wing-span × fuselage area
    /// projected onto a plane perpendicular to the line-of-sight;
    /// it varies with aspect via the cosine factor below. Must be
    /// ≥ 0. A value of 0 is legal (inert sub-pixel target).
    Scalar silhouette_area_m2 = 0.0;

    /// Aspect-angle exponent in A_eff = A · cos^n(view_angle).
    ///   n = 1 → flat-plate Lambertian (true Lambertian projection)
    ///   n ≈ 2 → elongated missile body (Holst 2017 §3.2)
    /// Must be ≥ 0. Fractional values are allowed for empirical
    /// fits to measured aspect curves.
    Scalar cosine_exponent = 1.0;

    /// Solar irradiance at the target plane in the visible band
    /// (W/m² over 0.4-0.7 µm). Default 633 W/m² is the top-of-
    /// atmosphere visible-band fraction of the 1361 W/m² total
    /// solar constant; reduce to ≈ 500 for sea-level mid-latitude
    /// noon after atmospheric attenuation, ≈ 100 for overcast
    /// (CIE 85 §4). Must be ≥ 0.
    Scalar solar_irradiance_W_per_m2 = 633.0;

    /// Color temperature (K) of the source spectrum — useful only
    /// for downstream consumers that compute RGB ratios. Does NOT
    /// enter the radiance calculation here.
    ///   5778 K = solar surface (default)
    ///   4500 K = late afternoon (reddened by long air path)
    ///   6500 K = noon overcast / D65 standard illuminant
    /// Must be > 0.
    Scalar color_temperature_K = 5778.0;
};

// ---------------------------------------------------------------------------
// VisualVerdict — qualitative engagement envelope for a daytime EO
// seeker.
//
// Tags an evaluated geometry as one of five regimes so a downstream
// engagement planner can decide between optical, IR, or radar
// guidance without re-deriving the geometry. The thresholds are the
// Holst (2017) §3.6 heuristic values used by daytime EO seekers.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding VisualVerdict requires:
//   - visual_signature.cpp::compute_visual_signature classification
//   - test_visual_signature.cpp + engagement planner consumers
//   - DAL D reviewer pass (engagement-window classification, design-time)
// Rationale: 5 regimes cover the Holst §3.6 daytime EO seeker taxonomy
// (DirectSunlight / LowSun / Backlit / Night / Shadowed). A new value =
// new lighting geometry classification, not an enum extension.
enum class VisualVerdict {
    DirectSunlight,  ///< sun above 80° elevation, target front-lit, clear LOS
    LowSun,          ///< sun zenith ∈ [80°, 90°] — long shadow, low contrast
    Backlit,         ///< sun roughly behind target (sun-target-observer > 135°)
    Night,           ///< sun zenith > 90° — sun below horizon, only ambient
    Shadowed         ///< target back face — cos(view_angle) ≤ 0
};

// ---------------------------------------------------------------------------
// VisualSignatureResult — output of `compute_visual_signature`.
//
// All radiance quantities are band-integrated over the visible band
// (units W/(m²·sr)); intensity is the point-source equivalent
// (W/sr); irradiance is the visible-band power per unit area at the
// target plane (W/m²). The verdict tag captures the qualitative
// engagement envelope so callers do not need to re-derive it.
// ---------------------------------------------------------------------------
struct VisualSignatureResult {
    /// Solar irradiance on the target plane after the cos(sun_zenith)
    /// projection and below-horizon clamping (W/m²).
    Scalar irradiance_on_target_W_per_m2  = 0.0;
    /// Diffuse Lambertian radiance L_d = (1 − f_s) · ρ · E / π.
    Scalar diffuse_radiance_W_per_m2_sr   = 0.0;
    /// Specular Phong-like radiance L_s = f_s · ρ · E · cos^{n_s}(φ) / (2π).
    Scalar specular_radiance_W_per_m2_sr  = 0.0;
    /// Total reflected band radiance L = L_d + L_s.
    Scalar total_radiance_W_per_m2_sr     = 0.0;
    /// Projected effective area A_eff = A · cos^n(view); 0 when shielded.
    Scalar projected_area_effective_m2    = 0.0;
    /// Radiant intensity I = L · A_eff (W/sr) — what the seeker sees.
    Scalar intensity_W_per_sr             = 0.0;
    /// Echoed sun zenith angle (rad) for traceability.
    Scalar sun_zenith_rad                 = 0.0;
    /// Engagement-envelope tag for downstream mode selection.
    VisualVerdict verdict = VisualVerdict::DirectSunlight;
};

// ---------------------------------------------------------------------------
// VisualSignatureError — thrown on invalid `VisualSignatureSpec`
// fields or non-finite geometry inputs.
//
// `design_only` code uses `std::runtime_error` subclasses directly
// — NOT the `JIHAD_THROW_OR_TRAP` macro (which is reserved for
// flight code under the `mcu` profile where exceptions are
// forbidden). See `docs/system/SOURCE_CATEGORIES.md` §4.
// ---------------------------------------------------------------------------
class VisualSignatureError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_visual_signature_spec — range-check all parameters.
//
// Throws `VisualSignatureError` on:
//   * albedo                    ∉ [0, 1]
//   * specular_fraction         ∉ [0, 1]
//   * silhouette_area_m2        < 0
//   * cosine_exponent           < 0
//   * solar_irradiance_W_per_m2 < 0
//   * color_temperature_K       ≤ 0
//
// The negated-positive idiom (`!(x >= 0 && x <= 1)`) rejects NaN
// inputs as well as out-of-range values (NaN comparisons return
// false in IEEE-754).
// ---------------------------------------------------------------------------
void validate_visual_signature_spec(const VisualSignatureSpec& spec);

// ---------------------------------------------------------------------------
// compute_visual_signature — full reflected visible-band signature.
//
// Angles (radians):
//   sun_zenith_rad             : 0   = sun directly overhead;
//                                π/2 = horizon;
//                                > π/2 = below horizon (night).
//   target_view_angle_rad      : angle between line-of-sight and the
//                                target surface normal; 0 = head-on,
//                                π/2 = edge-on, > π/2 = back face.
//   sun_to_observer_angle_rad  : angle between (target-to-sun) and
//                                (target-to-observer) directions.
//                                0 = retro-reflection geometry
//                                    (maximum specular spike);
//                                π = sun directly behind the target
//                                    (full backlit / silhouette).
//
// Algorithm (cross-referenced with the physics section above):
//   1. validate_visual_signature_spec(spec)
//   2. all three angles must be finite (otherwise throws)
//   3. E_target  = E_solar · max(cos θ_s, 0)
//   4. L_diffuse = (1 − f_s) · ρ · E_target / π
//   5. L_specular = f_s · ρ · E_target · max(cos φ, 0)^{n_s} / (2π)
//                  with n_s = 50 (Holst 2017 §4.5, "shiny metal")
//   6. L_total   = L_diffuse + L_specular
//   7. A_eff     = A · max(cos θ_v, 0)^{n_v}
//   8. I         = L_total · A_eff
//   9. verdict   = (see Holst §3.6 heuristics in header overview)
//
// Throws `VisualSignatureError` on invalid spec or non-finite inputs.
// ---------------------------------------------------------------------------
[[nodiscard]] VisualSignatureResult compute_visual_signature(
    const VisualSignatureSpec& spec,
    Scalar sun_zenith_rad,
    Scalar target_view_angle_rad,
    Scalar sun_to_observer_angle_rad);

}  // namespace jihad::gnc
