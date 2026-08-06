// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/atmospheric_transmittance.cpp — Atmospheric transmittance
// primitive implementation (J-R11.2.1). See the header for derivation
// notes, references, and the catalog of public types.
//
// CATEGORY: design_only
//
// @req SR-DSN-ATMOS-001 SR-DSN-ATMOS-002 SR-DSN-ATMOS-003

#include "jihad/gnc/atmospheric_transmittance.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Local numerical constants.
//
//   * 3.91   = ln(50). Koschmieder's 2 % contrast threshold —
//              the visibility–extinction relation
//              v_km = 3.91 / α_vis(1/km)    (Middleton 1952).
//   * 4.343  = 10 / ln(10). dB ↔ 1/m conversion factor:
//              α(dB/km) = 4.343 · α(1/km).
//   * 8000.0 = H₂O exponential scale height (m). Single-parameter
//              collapse of the LOWTRAN 7 profile family — adequate
//              for tactical engagement ranges (< 100 km) but not
//              for limb-viewing / surveying geometries.
//   * 0.01   = cos(z) floor for the grazing-zenith clamp. Caps the
//              slant_path_factor at 100, preventing 1/cos blow-up
//              when zenith → π/2. Equivalent to "treat any look
//              shallower than ~89.4° as 89.4°".
//   * 1.0e-4 = "below detection" τ threshold. Below this level the
//              channel is effectively opaque; the SNR computation
//              will saturate to the noise floor regardless.
//   * 1.0e7  = sanity clamp on range_m (10 000 km — well past any
//              useful slant path through Earth's atmosphere).
// ---------------------------------------------------------------------------
constexpr Scalar KOSCHMIEDER_LN50    = 3.91;
constexpr Scalar DB_PER_INVKM        = 4.343;
constexpr Scalar H2O_SCALE_HEIGHT_M  = 8000.0;
constexpr Scalar COS_ZENITH_FLOOR    = 0.01;
constexpr Scalar DETECTION_THRESHOLD = 1.0e-4;
constexpr Scalar RANGE_MAX_M         = 1.0e7;

// ---------------------------------------------------------------------------
// compute_air_mass_factor — secant approximation with grazing clamp.
//
//     m(z) = 1 / max( cos(z), COS_ZENITH_FLOOR )
//
// Valid for z ≲ 89°. Beyond that, Earth-curvature and refraction
// dominate and a Chapman function would be required (out of scope
// for tactical engagement geometries). See Thomas & Stamnes 1999
// §11.3 for the limits of the plane-parallel atmosphere model.
// ---------------------------------------------------------------------------
Scalar compute_air_mass_factor(Scalar zenith_rad) {
    Scalar cos_z = std::cos(zenith_rad);
    if (cos_z < COS_ZENITH_FLOOR) {
        cos_z = COS_ZENITH_FLOOR;
    }
    return Scalar(1.0) / cos_z;
}

// ---------------------------------------------------------------------------
// koschmieder_band_factor — band-dependent multiplier applied to
// the visible-band Koschmieder extinction when converting visibility
// to per-band aerosol contribution.
//
// Mie scattering by aerosol particles is wavelength-dependent: longer
// wavelengths scatter less. The factors follow the
// MODTRAN rural-aerosol model (Kneizys 1996 §4.3, Table 4.6) — the
// IR bands inherit roughly 30 – 70 % of the visible-band aerosol
// extinction depending on size distribution.
// ---------------------------------------------------------------------------
Scalar koschmieder_band_factor(SpectralBand band) {
    switch (band) {
        case SpectralBand::Visible: return 1.0;
        case SpectralBand::NIR:     return 0.7;
        case SpectralBand::SWIR:    return 0.5;
        case SpectralBand::MWIR:    return 0.4;
        case SpectralBand::LWIR:    return 0.3;
    }
    return 1.0;
}

// ---------------------------------------------------------------------------
// humidity_band_factor — humidity-driven water-vapour continuum
// extinction coefficient per unit relative humidity.
//
// SWIR (1.4 – 3 µm) is dominated by strong H₂O absorption bands;
// LWIR has the 9 – 10 µm continuum; MWIR sits in the "transparent"
// window but still picks up the wings of the 6.3 µm H₂O bending
// band and the wings of the CO₂ 4.3 µm band. See Berk et al. 2008
// §3 for the underlying band model and Kneizys 1996 §4.4 for the
// water-vapour continuum tabulation.
// ---------------------------------------------------------------------------
Scalar humidity_band_factor(SpectralBand band) {
    switch (band) {
        case SpectralBand::SWIR: return 2.0;
        case SpectralBand::MWIR: return 0.5;
        case SpectralBand::LWIR: return 0.3;
        case SpectralBand::Visible:
        case SpectralBand::NIR:
        default: return 0.1;
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_atmosphere_state
// ---------------------------------------------------------------------------
void validate_atmosphere_state(const AtmosphereState& state) {
    if (!(state.humidity_fraction >= 0.0 && state.humidity_fraction <= 1.0)) {
        std::ostringstream msg;
        msg << "AtmosphereState.humidity_fraction (" << state.humidity_fraction
            << ") must lie in [0, 1].";
        throw AtmosphericTransmittanceError(msg.str());
    }
    if (state.rain_rate_mm_per_h < 0.0) {
        std::ostringstream msg;
        msg << "AtmosphereState.rain_rate_mm_per_h (" << state.rain_rate_mm_per_h
            << ") must be >= 0.";
        throw AtmosphericTransmittanceError(msg.str());
    }
    if (!(state.cloud_cover_fraction >= 0.0 && state.cloud_cover_fraction <= 1.0)) {
        std::ostringstream msg;
        msg << "AtmosphereState.cloud_cover_fraction (" << state.cloud_cover_fraction
            << ") must lie in [0, 1].";
        throw AtmosphericTransmittanceError(msg.str());
    }
    if (!(state.visibility_km > 0.0)) {
        std::ostringstream msg;
        msg << "AtmosphereState.visibility_km (" << state.visibility_km
            << ") must be > 0.";
        throw AtmosphericTransmittanceError(msg.str());
    }
    if (state.temperature_C < -100.0 || state.temperature_C > 100.0) {
        std::ostringstream msg;
        msg << "AtmosphereState.temperature_C (" << state.temperature_C
            << ") must lie in [-100, 100] degC.";
        throw AtmosphericTransmittanceError(msg.str());
    }
}

// ---------------------------------------------------------------------------
// baseline_extinction_per_km — MODTRAN sea-level band averages
// (Kneizys 1996 Table 4.2). Units: 1/km.
// ---------------------------------------------------------------------------
Scalar baseline_extinction_per_km(SpectralBand band) {
    switch (band) {
        case SpectralBand::Visible: return 0.10;
        case SpectralBand::NIR:     return 0.05;
        case SpectralBand::SWIR:    return 0.08;
        case SpectralBand::MWIR:    return 0.04;
        case SpectralBand::LWIR:    return 0.03;
    }
    return 0.5;
}

// ---------------------------------------------------------------------------
// weather_modifier_per_km — additive extinction (1/km) from
// visibility, humidity, clouds, rain, and condition shortcuts.
//
// See the header for the formula breakdown; see Kneizys 1996 §4.3
// (aerosols), §4.4 (water-vapour continuum), and Thomas & Stamnes
// 1999 §7 (rain/cloud Mie extinction) for the underlying physics.
// ---------------------------------------------------------------------------
Scalar weather_modifier_per_km(SpectralBand band, const AtmosphereState& state) {
    Scalar modifier = 0.0;

    // Visibility-driven aerosol extinction (Koschmieder + Mie
    // band scaling). Caller has already validated visibility > 0.
    const Scalar vis_extinction = KOSCHMIEDER_LN50 / state.visibility_km;
    const Scalar band_factor    = koschmieder_band_factor(band);
    modifier += vis_extinction * band_factor;

    // Water-vapour continuum (Kneizys 1996 §4.4).
    modifier += state.humidity_fraction * humidity_band_factor(band);

    // Cloud cover: opaque if > 0.7. Use ~30/km per cloud-cover unit
    // to bring τ < 1e-3 for any non-trivial path through a single
    // cloud layer (Thomas & Stamnes 1999 §7.2).
    modifier += state.cloud_cover_fraction * 30.0;

    // Rain: empirical 0.5 dB/km per mm/h in the visible (Mie scatter
    // by 1 – 5 mm droplets). Band-dependent via the same Koschmieder
    // factor (longer wavelength → smaller geometric cross section
    // relative to droplet diameter). Convert dB → 1/km via 4.343.
    const Scalar rain_db_per_km = state.rain_rate_mm_per_h * 0.5 * band_factor;
    modifier += rain_db_per_km / DB_PER_INVKM;

    // WeatherCondition shortcuts (additive on top of the continuous
    // modifiers above; the Clear / Hazy / LightRain cases rely
    // entirely on the visibility/humidity/rain terms).
    switch (state.weather) {
        case WeatherCondition::Foggy:
            modifier += 5.0;
            break;
        case WeatherCondition::HeavyRain:
            modifier += 1.5;
            break;
        case WeatherCondition::Snow:
            modifier += 2.0;
            break;
        case WeatherCondition::Cloudy:
            modifier += state.cloud_cover_fraction * 5.0;
            break;
        case WeatherCondition::Clear:
        case WeatherCondition::Hazy:
        case WeatherCondition::LightRain:
            break;
    }

    return modifier;
}

// ---------------------------------------------------------------------------
// compute_transmittance — main entry point.
// ---------------------------------------------------------------------------
TransmittanceResult compute_transmittance(const TransmittanceQuery& query) {
    validate_atmosphere_state(query.atmos);

    if (query.range_m < 0.0) {
        std::ostringstream msg;
        msg << "TransmittanceQuery.range_m (" << query.range_m
            << ") must be >= 0.";
        throw AtmosphericTransmittanceError(msg.str());
    }

    const Scalar range_m  = std::clamp(query.range_m, Scalar(0.0), RANGE_MAX_M);
    const Scalar range_km = range_m / Scalar(1000.0);

    const Scalar slant_factor    = compute_air_mass_factor(query.zenith_angle_rad);
    const Scalar slant_range_km  = range_km * slant_factor;

    Scalar alpha_per_km =
        baseline_extinction_per_km(query.band) +
        weather_modifier_per_km(query.band, query.atmos);

    // Altitude correction: exponential decay with H₂O scale height.
    // Above ~16 km (2 H), the extinction has dropped by 1/e² ≈ 13 %.
    const Scalar altitude_scale =
        std::exp(-query.atmos.altitude_m / H2O_SCALE_HEIGHT_M);
    alpha_per_km *= altitude_scale;

    TransmittanceResult result;
    result.absorption_coeff_per_m = alpha_per_km / Scalar(1000.0);
    result.slant_path_factor      = slant_factor;
    result.surface_visibility_km  = query.atmos.visibility_km;
    result.optical_depth          = alpha_per_km * slant_range_km;
    result.transmittance          = std::clamp(
        std::exp(-result.optical_depth), Scalar(0.0), Scalar(1.0));
    result.below_detection_threshold =
        result.transmittance < DETECTION_THRESHOLD;

    return result;
}

}  // namespace jihad::gnc
