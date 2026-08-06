// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/background_clutter.cpp — Scene background clutter
// primitive implementation (J-R11.2.2). See the header for the
// derivations, references (Schmieder & Weathersby 1983;
// Watkins & Driggers 2007; Jacobs 2006; BIOWAVE 2.0), and the
// catalog of public types.
//
// CATEGORY: design_only
//
// @req SR-DSN-CLUTTER-001 SR-DSN-CLUTTER-002 SR-DSN-CLUTTER-003

#include "jihad/gnc/background_clutter.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// defaults_for_scene — Watkins 2007 Table 3 + Jacobs 2006 derived
// scene-class defaults. Quadruple ordering matches `SceneDefaults`:
// {temperature_K, emissivity, albedo, texture_std_dev_relative}.
//
// The default branch returns the Sky defaults; this is unreachable
// under normal use because `SceneType` is a strongly-typed enum,
// but the default arm exists to satisfy compilers that warn on
// non-exhaustive switch statements.
// ---------------------------------------------------------------------------
SceneDefaults defaults_for_scene(SceneType scene)
{
    switch (scene) {
        case SceneType::Sky:                return {250.0, 0.98, 0.30, 0.02};
        case SceneType::HighAltitudeCirrus: return {240.0, 0.95, 0.50, 0.05};
        case SceneType::Cloud:              return {270.0, 0.99, 0.85, 0.15};
        case SceneType::Terrain:            return {290.0, 0.95, 0.15, 0.10};
        case SceneType::DesertFlat:         return {320.0, 0.95, 0.30, 0.08};
        case SceneType::Mountain:           return {270.0, 0.90, 0.20, 0.20};
        case SceneType::Forest:             return {295.0, 0.97, 0.10, 0.15};
        case SceneType::SeaCalm:            return {288.0, 0.98, 0.05, 0.05};
        case SceneType::SeaStorm:           return {285.0, 0.98, 0.10, 0.30};
        case SceneType::UrbanCool:          return {285.0, 0.92, 0.15, 0.20};
        case SceneType::UrbanHot:           return {310.0, 0.92, 0.20, 0.25};
    }
    return {250.0, 0.98, 0.30, 0.02};
}

// ---------------------------------------------------------------------------
// validate_clutter_spec
//
// Every guard uses the negated-positive idiom (`!(x >= 0)`,
// `!(x >= 0 && x <= 1)`) so NaN inputs are rejected as well as
// out-of-range values (NaN comparisons return false in IEEE-754).
//
// `background_temperature_K == 0` is the conventional "use scene
// default" sentinel and is therefore allowed; only strictly
// negative temperatures are rejected.
// ---------------------------------------------------------------------------
void validate_clutter_spec(const ClutterSpec& spec)
{
    if (!(spec.background_emissivity >= 0.0 &&
          spec.background_emissivity <= 1.0)) {
        std::ostringstream oss;
        oss << "ClutterSpec: background_emissivity must be in [0, 1], got "
            << spec.background_emissivity;
        throw BackgroundClutterError(oss.str());
    }
    if (!(spec.background_albedo >= 0.0 &&
          spec.background_albedo <= 1.0)) {
        std::ostringstream oss;
        oss << "ClutterSpec: background_albedo must be in [0, 1], got "
            << spec.background_albedo;
        throw BackgroundClutterError(oss.str());
    }
    if (!(spec.texture_std_dev_relative >= 0.0)) {
        std::ostringstream oss;
        oss << "ClutterSpec: texture_std_dev_relative must be >= 0, got "
            << spec.texture_std_dev_relative;
        throw BackgroundClutterError(oss.str());
    }
    if (!(spec.solar_irradiance_W_per_m2 >= 0.0)) {
        std::ostringstream oss;
        oss << "ClutterSpec: solar_irradiance_W_per_m2 must be >= 0, got "
            << spec.solar_irradiance_W_per_m2;
        throw BackgroundClutterError(oss.str());
    }
    if (!(spec.background_temperature_K >= 0.0)) {
        std::ostringstream oss;
        oss << "ClutterSpec: background_temperature_K must be >= 0 "
               "(0 = use scene default), got "
            << spec.background_temperature_K;
        throw BackgroundClutterError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// compute_clutter
//
// Visible / NIR bands use a Lambertian reflected-solar model
//
//     L_bg = ρ · E_sun · max(cos(θ_sun), 0) / π                [W/(m²·sr)]
//
// where the max() handles the night-side / horizon-below cases
// (cos < 0 → no direct illumination). SWIR / MWIR / LWIR bands
// integrate the Planck function over the band via the
// `band_integrated_radiance` routine exposed by `ir_signature.hpp`:
//
//     L_bg = ε · ∫_{λ_min}^{λ_max} B(λ, T_scene) dλ           [W/(m²·sr)]
//
// SWIR is treated as thermal-only — matching the standard MODTRAN
// tabulation in which the solar reflection component at 1.4–3.0 µm
// is folded into the long-wave Planck integral for tactical
// engagement scenarios (Watkins 2007 §3.1).
//
// The Schmieder & Weathersby (1983) contrast-floor metric is
// applied directly:
//
//     σ_bg = L_bg · texture_std_dev_relative
//
// and the per-pixel effective clutter is the projection onto a
// single detector solid-angle cell:
//
//     C_pixel = σ_bg · pixel_solid_angle_sr                    [W/sr]
//
// The contrast_floor field equals σ_bg by construction — it is
// retained as a separately-named output so downstream consumers
// can distinguish "spatial-statistics noise" from "radiometric
// per-pixel noise" without re-deriving the relation.
// ---------------------------------------------------------------------------
ClutterResult compute_clutter(const ClutterSpec& spec,
                              const ClutterQuery& query)
{
    validate_clutter_spec(spec);

    if (!(query.pixel_solid_angle_sr > 0.0)) {
        std::ostringstream oss;
        oss << "ClutterQuery: pixel_solid_angle_sr must be > 0, got "
            << query.pixel_solid_angle_sr;
        throw BackgroundClutterError(oss.str());
    }
    if (!std::isfinite(query.sun_zenith_rad)) {
        std::ostringstream oss;
        oss << "ClutterQuery: sun_zenith_rad must be finite, got "
            << query.sun_zenith_rad;
        throw BackgroundClutterError(oss.str());
    }

    const SceneDefaults def = defaults_for_scene(spec.scene_type);

    const Scalar T = (spec.background_temperature_K > 0.0)
                         ? spec.background_temperature_K
                         : def.background_temperature_K;
    const Scalar eps     = spec.background_emissivity;
    const Scalar albedo  = spec.background_albedo;
    const Scalar texture = spec.texture_std_dev_relative;

    Scalar radiance_mean = 0.0;
    if (query.band == SpectralBand::Visible ||
        query.band == SpectralBand::NIR) {
        const Scalar cos_sun =
            std::max(Scalar(0.0), std::cos(query.sun_zenith_rad));
        const Scalar E_target =
            spec.solar_irradiance_W_per_m2 * cos_sun;
        radiance_mean = albedo * E_target / constants::PI;
    } else {
        radiance_mean =
            jihad::gnc::band_integrated_radiance(T, eps, query.band);
    }

    const Scalar clutter_sigma   = radiance_mean * texture;
    const Scalar contrast_floor  = clutter_sigma;
    const Scalar per_pixel       = clutter_sigma * query.pixel_solid_angle_sr;

    ClutterResult result;
    result.background_radiance_W_per_m2_sr      = radiance_mean;
    result.clutter_noise_W_per_m2_sr            = clutter_sigma;
    result.effective_clutter_per_pixel_W_per_sr = per_pixel;
    result.contrast_floor                       = contrast_floor;
    result.applied_scene                        = spec.scene_type;
    result.applied_temperature_K                = T;
    return result;
}

}  // namespace jihad::gnc
