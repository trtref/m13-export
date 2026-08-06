/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/background_clutter.hpp — Scene background clutter
// primitive (J-R11.2.2, second primitive in track R11.2).
//
// Purpose
// -------
// Models the radiance and spatial texture coming from the scene
// behind the target. Together with `atmospheric_transmittance.hpp`
// (R11.2.1) and `ir_signature.hpp` (R11.1.1) it provides the three
// ingredients needed to replace the hard-coded `nominal_snr_db`
// constant in `seeker_model.cpp` (R11.2.3):
//
//     target_intensity      — from compute_ir_signature
//     path_transmittance    — from atmospheric_transmittance
//     background_clutter    — this primitive
//
// The seeker SNR will then be derived from
//
//     signal     = transmittance · target_intensity / range²
//     bg_noise   = clutter_radiance · pixel_solid_angle
//     SNR_db     = 20·log10(signal / sqrt(bg_noise² + detector²))
//
// Physics
// -------
// A scene background contributes two distinct disturbances to a
// pointing / tracking measurement:
//
//   1. Mean radiance L_bg(λ, T_scene, ε, albedo) — biases the
//      photometric centroid; even if uniform it still consumes
//      detector well-capacity. Computed via
//        * Reflected solar (Visible / NIR):
//             L_bg = ρ · E_sun · cos(θ_sun) / π
//        * Self-emission (SWIR / MWIR / LWIR):
//             L_bg = ε · ∫B(λ, T_scene) dλ
//
//   2. Spatial texture σ_bg — random pixel-to-pixel variation that
//      acts as a noise floor for any matched-filter detector.
//      Schmieder & Weathersby (1983) introduced the "contrast
//      floor" metric Δ_contrast ≈ σ_intensity / mean_intensity
//      averaged over a ~1° angular cell; we model it as
//             σ_bg = texture_std_dev_relative · L_bg
//      which keeps the noise term dimensionally consistent with
//      the mean radiance.
//
// Scene-class defaults follow Watkins & Driggers (2007) Table 3
// (background radiance models for IR sensors) and Jacobs (2006)
// thermal characterisation of ground targets and backgrounds. Sea-
// state spray defaults are cross-referenced against the BIOWAVE 2.0
// extinction tables. The 11 scene classes span the practical
// engagement envelopes for tactical seekers:
//
//   Sky / HighAltitudeCirrus / Cloud  — air-to-air look-up engagements
//   Terrain / DesertFlat / Mountain / Forest — air-to-ground look-down
//   SeaCalm / SeaStorm                — over-water engagements
//   UrbanCool / UrbanHot              — urban / battlefield look-down
//
// References
// ----------
//   * Schmieder, D.E. & Weathersby, M.R., "Detection Performance in
//     Clutter with Variable Resolution", IEEE Trans. Aerospace &
//     Electronic Systems, Vol. AES-19, No. 4, 1983, pp. 622–630 —
//     definitive paper on the clutter "contrast floor" metric used
//     here, and the empirical relation σ_bg ≈ texture · mean used
//     in the per-pixel noise calculation.
//   * Watkins, W.R. & Driggers, R.G., "Background Radiance Models
//     for Infrared Sensors", Proc. SPIE Vol. 6533, 2007 —
//     practical scene-class background radiance spectra including
//     sea state defaults (Table 3) and the cool-vs-hot urban
//     dichotomy used here.
//   * Jacobs, P.A., "Thermal Infrared Characterisation of Ground
//     Targets and Backgrounds", 2nd ed., SPIE Press, 2006 —
//     terrain, forest, desert, mountain, and urban temperature /
//     emissivity defaults.
//   * BIOWAVE 2.0 sea-state extinction tables (US Navy NRL, 1996)
//     — foam-cover fraction and spray-induced texture variance
//     used for the SeaCalm / SeaStorm defaults.
//   * Hudson, R.D., "Infrared System Engineering", Wiley, 1969,
//     Chapter 3 — Planck-integral basis (reused via
//     `ir_signature.hpp`).
//
// Design notes
// ------------
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this
//     code supports seeker simulation and the R11.2.3 SNR
//     replacement; it never enters the flight binary. Flight
//     seekers will read pre-computed clutter maps from
//     mission-specific lookup tables.
//   * Pure value types; no internal state. Two calls with
//     identical inputs are bit-identical under `-ffp-contract=off`.
//   * `SpectralBand` reuse: we import the band taxonomy and the
//     `band_integrated_radiance` Planck integrator from
//     `ir_signature.hpp` so a single source of truth governs
//     spectral conventions across the R11 track.
//   * SWIR is treated as thermal-only here (no solar reflection
//     component) — matching MODTRAN's standard tabulation in
//     which the SWIR transition is folded into the long-wave
//     Planck integral for tactical engagement scenarios
//     (Watkins 2007 §3.1).
//
// @req SR-DSN-CLUTTER-001 — Scene-class background radiance for
//                            Visible / NIR / SWIR / MWIR / LWIR
//                            bands with user-overridable
//                            temperature, emissivity, and albedo.
// @req SR-DSN-CLUTTER-002 — Spatial clutter noise via Schmieder
//                            contrast-floor metric and pixel-
//                            solid-angle scaling for per-detector
//                            noise budgets.
// @req SR-DSN-CLUTTER-003 — Input validation with
//                            `BackgroundClutterError`, 11 named
//                            scene defaults, and explicit
//                            user-override-wins precedence.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/ir_signature.hpp"

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SceneType — coarse classification of the background environment.
//
// Each scene maps to a default temperature / emissivity / albedo /
// texture quadruple via `defaults_for_scene`. The defaults follow
// Watkins 2007 Table 3 and Jacobs 2006; users can override any
// individual field on `ClutterSpec` while leaving the others at the
// scene default.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SceneType requires:
//   - background_clutter.cpp::defaults_for_scene switch (each scene
//     populates a 4-tuple of physical parameters)
//   - test_background_clutter.cpp + R11 wizard scene picker
//   - DAL D reviewer pass (design-time scene generator, no flight binary)
// Rationale: 11 scenes cover the Watkins 2007 / Jacobs 2006 standard
// industrial taxonomy (sky/cirrus/cloud/terrain/desert/mountain/forest/
// sea-calm/sea-storm/urban-cool/urban-hot). A new value = a new scene
// class with its own physical-parameter tuple.
enum class SceneType {
    Sky,                 // open sky — uniform low-clutter (best for tracking)
    HighAltitudeCirrus,  // thin cirrus — still uniform but warmer in MWIR/LWIR
    Cloud,               // dense cumulus — high thermal contrast, opaque
    Terrain,             // generic land — natural variation, vegetation/rocks
    DesertFlat,          // hot uniform desert — high MWIR background
    Mountain,            // high contrast (peaks vs shadows) + cold high-altitude
    Forest,              // moderate thermal mixing (leaves vs trunks)
    SeaCalm,             // moderate sun-glint, smooth surface
    SeaStorm,            // high spray, sun-glint, foam — most cluttered sea state
    UrbanCool,           // night-time city — heated buildings (high MWIR clutter)
    UrbanHot             // day-time city — paved surfaces, vehicles, exhaust
};

// ---------------------------------------------------------------------------
// ClutterSpec — describes the scene that contributes background
// radiance and texture noise.
//
// `background_temperature_K == 0` is the conventional "use scene
// default" sentinel; any positive value is taken as a user
// override. Emissivity, albedo, texture, and solar irradiance are
// always taken from the spec (the user-supplied value wins, with
// no override sentinel — set them to the scene default explicitly
// if that is what you want).
// ---------------------------------------------------------------------------
struct ClutterSpec {
    SceneType scene_type = SceneType::Sky;

    // Background apparent temperature (K) — drives Planck radiance
    // for IR bands. Caller may set explicitly; otherwise a default
    // for the scene is used (0 sentinel).
    Scalar background_temperature_K = 0.0;

    // Background emissivity for IR (0..1).
    Scalar background_emissivity = 1.0;

    // Visible-band reflectance / albedo of the background (0..1).
    Scalar background_albedo = 0.10;

    // Visual texture variance — standard deviation of pixel
    // intensity over a ~1° angular FOV, normalised to the mean
    // (Schmieder 1983 contrast-floor metric). 0 = uniform; large
    // = noisy.
    Scalar texture_std_dev_relative = 0.05;

    // Solar irradiance at the scene (W/m²) for Visible / NIR
    // bands. 633 W/m² is the standard "1 sun, moderate
    // atmosphere, AM 1.5" diffuse-plus-direct value used in
    // target-acquisition trade studies; replace with a site-
    // specific value when needed.
    Scalar solar_irradiance_W_per_m2 = 633.0;
};

// ---------------------------------------------------------------------------
// ClutterQuery — per-call observation parameters.
//
// Separated from `ClutterSpec` because they change every frame
// (or every detector pixel) while the scene description is shared
// across a wave of queries.
// ---------------------------------------------------------------------------
struct ClutterQuery {
    SpectralBand band = SpectralBand::MWIR;

    // Pixel field-of-view in steradians. 1 µsr ≈ 60 µrad pixel
    // (typical for a 25-mrad FOV 256×256 IR seeker). Must be > 0.
    Scalar pixel_solid_angle_sr = 1e-6;

    // Sun zenith angle (rad) for Visible / NIR reflected-solar
    // radiance. 0 = sun directly overhead; π/2 = horizon; π =
    // antipodal (night side) → cos clamps to 0.
    Scalar sun_zenith_rad = 0.0;
};

// ---------------------------------------------------------------------------
// ClutterResult — radiance and texture-noise outputs.
//
// `background_radiance_W_per_m2_sr` is the mean scene radiance
// integrated over the requested band.
// `clutter_noise_W_per_m2_sr` is the Schmieder contrast-floor σ
// (relative texture times mean).
// `effective_clutter_per_pixel_W_per_sr` is the radiometric noise
// projected onto a single detector pixel via the pixel solid
// angle.
// ---------------------------------------------------------------------------
struct ClutterResult {
    Scalar background_radiance_W_per_m2_sr      = 0.0;  // mean radiance from the scene
    Scalar clutter_noise_W_per_m2_sr            = 0.0;  // σ of spatial variation
    Scalar effective_clutter_per_pixel_W_per_sr = 0.0;  // noise × pixel solid angle
    Scalar contrast_floor                       = 0.0;  // empirical Schmieder metric
    SceneType applied_scene                     = SceneType::Sky;  // echoed scene
    Scalar applied_temperature_K                = 0.0;  // echoed or default-resolved
};

// ---------------------------------------------------------------------------
// BackgroundClutterError — thrown on invalid `ClutterSpec` /
// `ClutterQuery`.
//
// `design_only` code uses `std::runtime_error` subclasses directly,
// NOT the `JIHAD_THROW_OR_TRAP` macro (which is reserved for flight
// code under the `mcu` profile where exceptions are forbidden).
// ---------------------------------------------------------------------------
class BackgroundClutterError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// SceneDefaults — defaults for a `SceneType`. Each field maps
// directly onto the corresponding `ClutterSpec` field.
// ---------------------------------------------------------------------------
struct SceneDefaults {
    Scalar background_temperature_K;
    Scalar background_emissivity;
    Scalar background_albedo;
    Scalar texture_std_dev_relative;
};

// ---------------------------------------------------------------------------
// validate_clutter_spec — range-check ClutterSpec fields.
//
// Throws `BackgroundClutterError` on:
//   * background_emissivity outside [0, 1]
//   * background_albedo outside [0, 1]
//   * texture_std_dev_relative < 0
//   * solar_irradiance_W_per_m2 < 0
//   * background_temperature_K < 0 (0 is allowed — treated as
//     "use scene default")
// ---------------------------------------------------------------------------
void validate_clutter_spec(const ClutterSpec& spec);

// ---------------------------------------------------------------------------
// defaults_for_scene — scene-class default temperature,
// emissivity, albedo, and relative texture standard deviation.
//
// References for each scene:
//
//   Sky                 (250 K, 0.98, 0.30, 0.02) — cold uniform
//                       sky with high albedo from cloud diffusion;
//                       Watkins 2007 Table 3 "clear sky" row.
//   HighAltitudeCirrus  (240 K, 0.95, 0.50, 0.05) — thin cirrus
//                       is colder than clear sky but warmer in
//                       MWIR/LWIR; Watkins 2007 §4.2.
//   Cloud               (270 K, 0.99, 0.85, 0.15) — dense cumulus,
//                       high thermal contrast vs warmer surface;
//                       Jacobs 2006 §5.1 "boundary-layer cumulus".
//   Terrain             (290 K, 0.95, 0.15, 0.10) — generic land
//                       with vegetation/rocks; Jacobs 2006 Table 2
//                       "mixed-cover terrain".
//   DesertFlat          (320 K, 0.95, 0.30, 0.08) — hot uniform
//                       desert with high MWIR background; Jacobs
//                       2006 §3.4 "Sahel / playa".
//   Mountain            (270 K, 0.90, 0.20, 0.20) — high contrast
//                       (peaks vs shadows) + cold high altitude;
//                       Jacobs 2006 §6 "alpine terrain".
//   Forest              (295 K, 0.97, 0.10, 0.15) — moderate
//                       thermal mixing between leaves and trunks;
//                       Jacobs 2006 §4.2 "temperate broadleaf".
//   SeaCalm             (288 K, 0.98, 0.05, 0.05) — moderate sun-
//                       glint over a smooth surface; BIOWAVE 2.0
//                       Beaufort 0–2.
//   SeaStorm            (285 K, 0.98, 0.10, 0.30) — foam + spray
//                       = highest texture; BIOWAVE 2.0 Beaufort 7+,
//                       Watkins 2007 Table 3 "rough sea".
//   UrbanCool           (285 K, 0.92, 0.15, 0.20) — night-time
//                       city, heated buildings dominate MWIR;
//                       Jacobs 2006 §7.3 "urban thermal IR".
//   UrbanHot            (310 K, 0.92, 0.20, 0.25) — day-time city,
//                       paved surfaces / vehicles / exhaust;
//                       Jacobs 2006 §7.4 "diurnal urban canyon".
// ---------------------------------------------------------------------------
SceneDefaults defaults_for_scene(SceneType scene);

// ---------------------------------------------------------------------------
// compute_clutter — full clutter computation for the requested
// scene + spectral band.
//
// Algorithm:
//   1. validate_clutter_spec(spec)
//   2. validate query (pixel_solid_angle_sr > 0; sun_zenith finite)
//   3. resolve scene defaults
//   4. resolve actual temperature:
//        T = (spec.background_temperature_K > 0)
//            ? spec.background_temperature_K
//            : defaults_for_scene(spec.scene_type).background_temperature_K
//   5. compute mean background radiance:
//        Visible / NIR     → reflected solar:
//             L_bg = ρ · E_sun · max(cos(θ_sun), 0) / π
//        SWIR / MWIR / LWIR → ε · ∫B(λ, T) dλ via
//             band_integrated_radiance(T, ε, band)
//   6. clutter_sigma = radiance_mean · texture_std_dev_relative
//      (Schmieder 1983 contrast-floor metric)
//   7. effective_clutter_per_pixel =
//        clutter_sigma · pixel_solid_angle_sr
//   8. populate ClutterResult and return.
//
// Throws `BackgroundClutterError` on invalid spec or query.
// ---------------------------------------------------------------------------
[[nodiscard]] ClutterResult compute_clutter(const ClutterSpec& spec, const ClutterQuery& query);

}  // namespace jihad::gnc
