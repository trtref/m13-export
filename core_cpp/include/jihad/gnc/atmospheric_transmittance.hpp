/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/atmospheric_transmittance.hpp — Atmospheric transmittance
// primitive (J-R11.2.1, P19b track R11.2).
//
// Purpose
// -------
// First primitive in track R11.2 (Atmospheric Propagation + Background
// Clutter). Given a slant path through the atmosphere, computes the
// fraction τ ∈ [0, 1] of incident EO/IR/radar radiance that survives
// propagation through molecular absorbers (H₂O, CO₂, O₃), molecular
// scattering (Rayleigh), aerosol/Mie scattering, fog droplets, cloud,
// and rain. The output replaces the present hard-coded τ = 1.0 used
// in the seeker SNR computation (R11.2.3) and will compose with the
// other R11.x primitives (IR signature, PSF, detector noise) into a
// fully physics-based seeker model.
//
// Sister primitives in `core_cpp/include/jihad/gnc/`:
//   * `ir_signature.hpp`        — band-integrated target radiance     (R11.1.1)
//   * `psf_model.hpp`           — diffraction blur kernel             (R11.0.2)
//   * `pixel_detector_noise.hpp`— pixel-level photon + read noise     (R11.1.3)
//
// Physics
// -------
// Beer–Lambert exponential attenuation (Thomas & Stamnes 1999 §2):
//
//     τ(λ, L) = exp( −α(λ) · L )
//
// where α(λ) [1/m] is the total volume extinction coefficient — the
// linear sum of molecular absorption + Rayleigh + Mie + hydrometeor
// extinction. MODTRAN tabulates α band by band for the standard
// 1976 US atmosphere (Kneizys 1996 Table 4.2); this primitive
// reproduces those band averages as the sea-level "baseline" and
// adds a weather modifier on top.
//
// Slant-path air-mass scaling follows the secant approximation
// (Thomas & Stamnes 1999 §11.3):
//
//     L_slant = L_horizontal · sec(z)              for z ≲ 80°
//
// with cos(z) clamped at 0.01 to avoid the geometric singularity at
// the horizon (grazing rays). At greater zenith angles the secant
// approximation breaks down because Earth-curvature and refraction
// dominate; a full Chapman function would be required for surveying
// limb-viewing geometries — out of scope for this primitive.
//
// Visibility ↔ extinction is the Koschmieder relation (Middleton
// 1952; Kneizys 1996 §4.2):
//
//     v_km = 3.91 / α_vis(1/km)            (3.91 = ln 50, 2 % contrast)
//
// Altitude correction uses a single exponential scale-height H ≈ 8 km
// for water vapour (the dominant variable absorber in the IR
// windows) — this collapses the LOWTRAN 7 profile family to a
// one-parameter model adequate for tactical engagement ranges.
//
// References
// ----------
//   * Kneizys, F.X. et al., "The MODTRAN 2/3 Report and LOWTRAN 7
//     Model", Phillips Lab / AFRL PL-TR-96-2148, 1996 — definitive
//     atmospheric transmittance model and the band-averaged
//     extinction coefficients used as the baseline table here
//     (Tables 4.1 / 4.2 / 6.1).
//   * Berk, A. et al., "MODTRAN 5: 2006 Update", Proc. SPIE 6233,
//     2008 — modern correlated-k band model, MERIS aerosol library,
//     and improved water-vapour continuum used as cross-reference.
//   * Thomas, G.E. & Stamnes, K., "Radiative Transfer in the
//     Atmosphere and Ocean", Cambridge University Press, 1999 —
//     Beer–Lambert (§2), slant-path air-mass (§11.3), Mie scattering
//     (§3) and rain-droplet extinction (§7).
//   * Middleton, W.E.K., "Vision Through the Atmosphere", U. Toronto
//     Press, 1952 — original Koschmieder visibility–extinction
//     relation (3.91 = ln 50 for the 2 % contrast threshold).
//   * MIL-HDBK-310, "Global Climatic Data for Developing Military
//     Products", 1997 — RAL Climate Reference Atmosphere used to
//     validate default profile ranges (humidity, temperature).
//
// Design notes
// ------------
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this code
//     supports seeker simulation, weather trade studies, and the
//     R11.2.3 SNR replacement work. It does NOT enter the flight
//     binary; flight code consumes a pre-tabulated lookup compiled
//     from this model.
//   * Pure value types; no internal state. Two calls with identical
//     inputs produce bit-identical outputs under `-ffp-contract=off`.
//   * `SpectralBand` is intentionally re-used from `ir_signature.hpp`
//     so that the R11.x primitives share a single band taxonomy and
//     cannot drift apart — the IRSignature and AtmosphericTrans-
//     mittance computations must agree on band boundaries.
//   * Throws `AtmosphericTransmittanceError` on invalid input
//     (mirroring the `IRSignatureError` / `PsfModelError` pattern).
//     `JIHAD_THROW_OR_TRAP` is reserved for flight-essential code
//     under the `mcu` profile and is therefore not used here.
//
// @req SR-DSN-ATMOS-001 — Beer–Lambert exponential extinction with
//                          MODTRAN-derived per-band sea-level
//                          baseline (Kneizys 1996 Table 4.2) and
//                          full input validation via
//                          `AtmosphericTransmittanceError`.
// @req SR-DSN-ATMOS-002 — Weather modifier covering visibility
//                          (Koschmieder), humidity (H₂O continuum),
//                          cloud cover, rain rate, fog, and overcast
//                          shortcuts on a per-band basis.
// @req SR-DSN-ATMOS-003 — Slant-path air-mass scaling with grazing-
//                          zenith clamp, exponential altitude scale-
//                          height correction, and below-detection
//                          threshold flag (τ < 1e-4).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/ir_signature.hpp"  // reuse SpectralBand enum + band_limits

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// WeatherCondition — coarse meteorological classification used to
// trigger condition-specific extinction modifiers on top of the
// continuous visibility / humidity / cloud / rain modifiers.
//
//   * Clear       : visibility > 20 km, no clouds, no precipitation
//   * Hazy        : visibility 5 – 20 km (aerosol-dominated)
//   * Foggy       : visibility < 5 km (water droplets — large modifier)
//   * LightRain   : 1 – 5 mm/h (handled mostly via rain_rate term)
//   * HeavyRain   : > 10 mm/h (extra convective extinction)
//   * Cloudy      : overcast (cloud_cover_fraction > 0.7)
//   * Snow        : not modelled exactly; treated as a heavy-rain
//                   proxy with a slightly different additive bias
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding WeatherCondition requires:
//   - atmospheric_transmittance.cpp::compute_extinction switch
//   - test_atmospheric_transmittance.cpp + R11 wizard weather picker
//   - DAL D reviewer pass (design-time meteorological scene picker)
// Rationale: 7 conditions cover the MIL-HDBK-310 standard atmospheric
// classification (clear/haze/fog/light-rain/heavy-rain/cloudy/snow).
// Adding a new value = new meteorological regime with bespoke extinction
// modelling, not an enum extension.
enum class WeatherCondition {
    Clear,
    Hazy,
    Foggy,
    LightRain,
    HeavyRain,
    Cloudy,
    Snow
};

// ---------------------------------------------------------------------------
// AtmosphereState — surface/altitude meteorological inputs.
//
// The defaults describe a benign daytime engagement environment
// (MIL-HDBK-310 mid-latitude summer): sea level, 50 % relative
// humidity, no precipitation, no cloud, 20 km visibility, 15 °C.
// ---------------------------------------------------------------------------
struct AtmosphereState {
    /// Observer altitude (m, geometric above mean sea level).
    Scalar altitude_m            = 0.0;
    /// Relative humidity ∈ [0, 1]; drives water-vapour continuum.
    Scalar humidity_fraction     = 0.5;
    /// Precipitation intensity (mm/h); ≥ 0.
    Scalar rain_rate_mm_per_h    = 0.0;
    /// Fractional sky coverage ∈ [0, 1]; multiplies cloud extinction.
    Scalar cloud_cover_fraction  = 0.0;
    /// Surface meteorological visibility (km) — Koschmieder distance.
    Scalar visibility_km         = 20.0;
    /// Coarse weather class; supplies additive modifier shortcuts.
    WeatherCondition weather     = WeatherCondition::Clear;
    /// Surface temperature (°C); reserved for future H₂O partial-
    /// pressure scaling (Clausius–Clapeyron). Validated to a sane
    /// envelope today but not yet folded into the extinction formula.
    Scalar temperature_C         = 15.0;
};

// ---------------------------------------------------------------------------
// TransmittanceQuery — single per-band per-path query.
//
// The `zenith_angle_rad` is measured from the local zenith (vertical):
//   * 0     = vertical look-up (shortest air mass through atmosphere)
//   * π/2   = horizontal slant (longest air mass)
// The path-length `range_m` is measured along the line of sight and
// is multiplied by sec(z) to obtain the equivalent vertical column.
// ---------------------------------------------------------------------------
struct TransmittanceQuery {
    Scalar range_m            = 0.0;
    SpectralBand band         = SpectralBand::MWIR;
    AtmosphereState atmos;
    Scalar zenith_angle_rad   = 0.0;
};

// ---------------------------------------------------------------------------
// TransmittanceResult — output of `compute_transmittance`.
//
// All fields are derived deterministically from the query:
//   * transmittance               τ = exp(−α · L_slant)
//   * optical_depth               −ln τ
//   * absorption_coeff_per_m      α (1/m) — convenience for callers
//   * slant_path_factor           sec(z) after grazing clamp
//   * surface_visibility_km       echoed from the AtmosphereState
//   * below_detection_threshold   τ < 1e-4  (effectively opaque)
// ---------------------------------------------------------------------------
struct TransmittanceResult {
    Scalar transmittance               = 0.0;
    Scalar optical_depth               = 0.0;
    Scalar absorption_coeff_per_m      = 0.0;
    Scalar slant_path_factor           = 1.0;
    Scalar surface_visibility_km       = 0.0;
    bool   below_detection_threshold   = false;
};

// ---------------------------------------------------------------------------
// AtmosphericTransmittanceError — thrown on invalid `AtmosphereState`
// or invalid `TransmittanceQuery` (e.g. negative range).
//
// `design_only` code uses `std::runtime_error` subclasses directly;
// `JIHAD_THROW_OR_TRAP` is reserved for flight-essential code under
// the `mcu` profile where exceptions are forbidden.
// ---------------------------------------------------------------------------
class AtmosphericTransmittanceError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_atmosphere_state — range-check all `AtmosphereState` fields.
//
// Throws `AtmosphericTransmittanceError` on:
//   * humidity_fraction       outside [0, 1]
//   * rain_rate_mm_per_h      < 0
//   * cloud_cover_fraction    outside [0, 1]
//   * visibility_km           ≤ 0           (zero is unphysical)
//   * temperature_C           outside [−100, 100] °C
// ---------------------------------------------------------------------------
void validate_atmosphere_state(const AtmosphereState& state);

// ---------------------------------------------------------------------------
// compute_transmittance — single-path single-band query.
//
// Algorithm:
//   1. validate_atmosphere_state(query.atmos)
//   2. throw on range_m < 0
//   3. clamp range to [0, 1e7] m (10 000 km — sanity guard)
//   4. range_km   = range_m / 1000
//   5. slant      = sec(zenith), with cos(zenith) clamped at 0.01
//   6. α_per_km   = baseline_extinction(band)
//                  + weather_modifier(band, atmos)
//   7. α_per_km  *= exp(−altitude_m / 8000)         (H₂O scale height)
//   8. optical_depth   = α_per_km · range_km · slant
//   9. τ          = clamp( exp(−optical_depth), [0, 1] )
//  10. below_detection_threshold = (τ < 1e-4)
//
// Throws on any invalid input.
// ---------------------------------------------------------------------------
[[nodiscard]] TransmittanceResult compute_transmittance(const TransmittanceQuery& query);

// ---------------------------------------------------------------------------
// baseline_extinction_per_km — sea-level horizontal extinction
// coefficient at 50 % relative humidity, 15 °C, for each detector
// band (Kneizys 1996 Table 4.2, MODTRAN band averages).
//
// Units: 1/km. Returned values:
//
//     Visible : 0.10   — Rayleigh + minimal aerosol
//     NIR     : 0.05   — minimal molecular absorption
//     SWIR    : 0.08   — H₂O lines around 1.4 µm and 1.9 µm
//     MWIR    : 0.04   — atmospheric window (3 – 5 µm)
//     LWIR    : 0.03   — thermal window (8 – 12 µm)
//
// Exposed for diagnostics, parity tests, and downstream callers that
// want to compose their own modifier on top of the baseline.
// ---------------------------------------------------------------------------
Scalar baseline_extinction_per_km(SpectralBand band);

// ---------------------------------------------------------------------------
// weather_modifier_per_km — additional extinction (1/km) on top of
// the baseline, accounting for the meteorological state of the
// atmosphere along the path.
//
// Total path extinction:
//
//     α_per_km = baseline_extinction_per_km(band)
//              + weather_modifier_per_km(band, state)
//
// The modifier combines:
//   * Koschmieder visibility-aerosol term      (band-dependent scaling)
//   * Humidity-driven H₂O continuum            (SWIR most affected)
//   * Cloud-cover bonus                         (≈ 30/km per unit)
//   * Rain extinction in dB/km → 1/km          (0.5 dB/km per mm/h, vis)
//   * WeatherCondition shortcuts (fog, snow, heavy rain, cloudy)
// ---------------------------------------------------------------------------
Scalar weather_modifier_per_km(SpectralBand band, const AtmosphereState& state);

}  // namespace jihad::gnc
