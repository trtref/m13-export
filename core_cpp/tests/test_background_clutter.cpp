// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_background_clutter.cpp — Unit tests for the
// background clutter primitive (J-R11.2.2). See
// `background_clutter.hpp` for the underlying derivations and
// references (Schmieder & Weathersby 1983; Watkins & Driggers 2007;
// Jacobs 2006; BIOWAVE 2.0).
//
// Covers scene-class defaults (sky vs desert vs sea state),
// Visible-band reflected-solar radiance, IR thermal-emission
// radiance, user-override-wins precedence, pixel solid-angle
// scaling, and input validation.
//
// @req SR-DSN-CLUTTER-001 @req SR-DSN-CLUTTER-002 @req SR-DSN-CLUTTER-003

#include "jihad/gnc/background_clutter.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// Build a ClutterSpec whose four scene-driven fields are set to
// the canonical scene defaults; solar_irradiance_W_per_m2 inherits
// the struct default (633 W/m²). Use this in tests where we want
// "vanilla" scene behaviour without manually copying the four
// defaults at every call site.
static ClutterSpec spec_for(SceneType s)
{
    ClutterSpec spec;
    spec.scene_type = s;
    auto def = defaults_for_scene(s);
    spec.background_temperature_K   = def.background_temperature_K;
    spec.background_emissivity      = def.background_emissivity;
    spec.background_albedo          = def.background_albedo;
    spec.texture_std_dev_relative   = def.texture_std_dev_relative;
    return spec;
}

static ClutterQuery default_query(SpectralBand band)
{
    ClutterQuery q;
    q.band                  = band;
    q.pixel_solid_angle_sr  = 1e-6;
    q.sun_zenith_rad        = 0.0;
    return q;
}

}  // namespace

// ---------------------------------------------------------------------------
// Scene comparisons (tests 1–4)
// ---------------------------------------------------------------------------

TEST(BackgroundClutter, SkyHasLowerLwirRadianceThanDesert)
{
    // 250 K (Sky) vs 320 K (DesertFlat) → Wien peaks at 11.6 µm
    // and 9.06 µm respectively; both fall inside or near LWIR
    // (8–12 µm), but the integrated Planck power scales roughly as
    // T⁴ over this range, so the 70 K hotter desert is many times
    // brighter than the cold sky. We assert at least a 2× factor;
    // the realised ratio is ~12× from the Planck integral.
    const auto sky_spec    = spec_for(SceneType::Sky);
    const auto desert_spec = spec_for(SceneType::DesertFlat);
    const auto q           = default_query(SpectralBand::LWIR);

    const auto sky    = compute_clutter(sky_spec, q);
    const auto desert = compute_clutter(desert_spec, q);

    EXPECT_GT(desert.background_radiance_W_per_m2_sr,
              sky.background_radiance_W_per_m2_sr);
    EXPECT_GT(desert.background_radiance_W_per_m2_sr,
              2.0 * sky.background_radiance_W_per_m2_sr);
}

TEST(BackgroundClutter, SeaStormHasHigherTextureThanSeaCalm)
{
    // SeaCalm texture (0.05) vs SeaStorm texture (0.30) → pure
    // texture ratio is exactly 6. The mean radiances differ
    // slightly because SeaCalm (288 K) is warmer than SeaStorm
    // (285 K), so the realised clutter ratio is ~5.3× rather than
    // 6×. We assert the storm-dominates band [4.0, 7.0] which
    // brackets the texture-dominant regime without being brittle.
    // BIOWAVE 2.0 Beaufort 7+ vs Beaufort 0–2.
    const auto calm  = spec_for(SceneType::SeaCalm);
    const auto storm = spec_for(SceneType::SeaStorm);
    const auto q     = default_query(SpectralBand::MWIR);

    const auto r_calm  = compute_clutter(calm, q);
    const auto r_storm = compute_clutter(storm, q);

    EXPECT_GT(r_storm.clutter_noise_W_per_m2_sr,
              r_calm.clutter_noise_W_per_m2_sr);

    const Scalar ratio = r_storm.clutter_noise_W_per_m2_sr /
                         r_calm.clutter_noise_W_per_m2_sr;
    EXPECT_GT(ratio, 4.0);
    EXPECT_LT(ratio, 7.0);
}

TEST(BackgroundClutter, UrbanHotMwirRadianceExceedsTerrain)
{
    // UrbanHot 310 K (paved + vehicle exhaust) vs Terrain 290 K
    // (vegetation/rocks). The 20 K gap pushes UrbanHot's Wien
    // peak toward the short-wave edge of MWIR (3–5 µm) so the
    // band integral is strictly larger even after the small
    // emissivity penalty (0.92 vs 0.95).
    const auto urban   = spec_for(SceneType::UrbanHot);
    const auto terrain = spec_for(SceneType::Terrain);
    const auto q       = default_query(SpectralBand::MWIR);

    const auto r_urban   = compute_clutter(urban, q);
    const auto r_terrain = compute_clutter(terrain, q);

    EXPECT_GT(r_urban.background_radiance_W_per_m2_sr,
              r_terrain.background_radiance_W_per_m2_sr);
}

TEST(BackgroundClutter, UniformSkyHasLowContrastFloor)
{
    // Sky default texture_std_dev_relative = 0.02 → contrast
    // floor is exactly 2 % of mean radiance (the relation is
    // contrast_floor = mean · texture by Schmieder 1983
    // definition, so the ratio is the texture parameter itself
    // up to one fused multiply-divide of floating-point
    // rounding).
    const auto sky = spec_for(SceneType::Sky);
    const auto q   = default_query(SpectralBand::LWIR);

    const auto r = compute_clutter(sky, q);
    ASSERT_GT(r.background_radiance_W_per_m2_sr, 0.0);
    const Scalar ratio = r.contrast_floor /
                         r.background_radiance_W_per_m2_sr;
    EXPECT_NEAR(ratio, 0.02, 1.0e-12);
}

// ---------------------------------------------------------------------------
// Visible band (tests 5–6)
// ---------------------------------------------------------------------------

TEST(BackgroundClutter, CloudAlbedoIncreasesVisibleRadiance)
{
    // Sun directly overhead (cos = 1). Reflected-solar radiance
    // is L = ρ · E_sun / π so the cloud/sky ratio reduces to the
    // albedo ratio:
    //     0.85 / 0.30 = 2.8333…
    // Solar irradiance is the same in both specs (struct default
    // 633 W/m²) so it cancels out, giving a clean closed-form
    // expected value.
    const auto cloud = spec_for(SceneType::Cloud);
    const auto sky   = spec_for(SceneType::Sky);
    auto q           = default_query(SpectralBand::Visible);
    q.sun_zenith_rad = 0.0;

    const auto r_cloud = compute_clutter(cloud, q);
    const auto r_sky   = compute_clutter(sky, q);

    EXPECT_GT(r_cloud.background_radiance_W_per_m2_sr,
              r_sky.background_radiance_W_per_m2_sr);
    const Scalar ratio = r_cloud.background_radiance_W_per_m2_sr /
                         r_sky.background_radiance_W_per_m2_sr;
    EXPECT_NEAR(ratio, 0.85 / 0.30, 1.0e-9);
}

TEST(BackgroundClutter, NightVisibleHasZeroRadiance)
{
    // sun_zenith = π (antipodal): cos = -1, clamped to 0 →
    // reflected-solar radiance is exactly 0 regardless of
    // albedo, and the clutter σ derived from it is exactly 0 as
    // well. This is the bookkeeping case that lets a night-time
    // engagement collapse the Visible/NIR clutter terms to zero
    // without a special branch in the caller.
    const auto sky   = spec_for(SceneType::Sky);
    auto q           = default_query(SpectralBand::Visible);
    q.sun_zenith_rad = M_PI;

    const auto r = compute_clutter(sky, q);
    EXPECT_EQ(r.background_radiance_W_per_m2_sr, 0.0);
    EXPECT_EQ(r.clutter_noise_W_per_m2_sr, 0.0);
    EXPECT_EQ(r.effective_clutter_per_pixel_W_per_sr, 0.0);
}

// ---------------------------------------------------------------------------
// Override behaviour (tests 7–8)
// ---------------------------------------------------------------------------

TEST(BackgroundClutter, UserTemperatureOverridesDefault)
{
    // Cloud scene default T = 270 K. User asks for 350 K (hot
    // overcast — pathological test condition). The result must
    // echo 350 K, not 270 K — user-override-wins precedence is
    // a contract of the public API.
    auto spec = spec_for(SceneType::Cloud);
    spec.background_temperature_K = 350.0;
    const auto q = default_query(SpectralBand::MWIR);

    const auto r = compute_clutter(spec, q);
    EXPECT_DOUBLE_EQ(r.applied_temperature_K, 350.0);
    EXPECT_EQ(r.applied_scene, SceneType::Cloud);
}

TEST(BackgroundClutter, ZeroTemperatureUsesDefault)
{
    // background_temperature_K = 0 is the documented "use scene
    // default" sentinel; applied_temperature_K must equal the
    // Cloud default (270 K).
    auto spec = spec_for(SceneType::Cloud);
    spec.background_temperature_K = 0.0;
    const auto q = default_query(SpectralBand::MWIR);

    const auto r = compute_clutter(spec, q);
    EXPECT_DOUBLE_EQ(r.applied_temperature_K, 270.0);
}

// ---------------------------------------------------------------------------
// Pixel angle scaling (test 9)
// ---------------------------------------------------------------------------

TEST(BackgroundClutter, EffectivePerPixelScalesWithSolidAngle)
{
    // Per-pixel effective clutter is linear in
    // pixel_solid_angle_sr: 10× wider pixel ⇒ 10× more
    // background photons accumulated. Same spec on both calls, so
    // the mean radiance and clutter σ are identical and the ratio
    // is exactly 10 (IEEE-754 doubles satisfy 10.0 · 1e-6 == 1e-5
    // bit-exactly).
    const auto spec = spec_for(SceneType::Terrain);
    auto q1 = default_query(SpectralBand::LWIR);
    q1.pixel_solid_angle_sr = 1e-6;
    auto q2 = q1;
    q2.pixel_solid_angle_sr = 1e-5;

    const auto r1 = compute_clutter(spec, q1);
    const auto r2 = compute_clutter(spec, q2);

    EXPECT_NEAR(r2.effective_clutter_per_pixel_W_per_sr,
                10.0 * r1.effective_clutter_per_pixel_W_per_sr,
                1.0e-12);
}

// ---------------------------------------------------------------------------
// Validation (test 10)
// ---------------------------------------------------------------------------

TEST(BackgroundClutter, ThrowsOnEmissivityOutOfRange)
{
    // ε = 1.5 violates [0, 1] — the direct validator must throw
    // and `compute_clutter` must delegate to the validator before
    // doing any work, so a bad spec never produces a silently-
    // wrong radiance.
    ClutterSpec spec;
    spec.scene_type            = SceneType::Terrain;
    spec.background_emissivity = 1.5;

    EXPECT_THROW(validate_clutter_spec(spec), BackgroundClutterError);

    ClutterQuery q;
    q.band                  = SpectralBand::MWIR;
    q.pixel_solid_angle_sr  = 1e-6;
    EXPECT_THROW(compute_clutter(spec, q), BackgroundClutterError);
}
