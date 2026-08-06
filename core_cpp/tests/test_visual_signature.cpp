// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_visual_signature.cpp — Unit tests for the
// visible-band target signature primitive (J-R11.1.3).
//
// Covers nominal radiance / intensity calculation under overhead
// and low-sun conditions, verdict transitions (Night / LowSun /
// Backlit / Shadowed / DirectSunlight), the simplified Phong
// specular spike at retro-reflection, and input validation.
//
// @req SR-DSN-VISIG-001 @req SR-DSN-VISIG-002 @req SR-DSN-VISIG-003

#include "jihad/gnc/visual_signature.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

constexpr Scalar deg2rad_v(Scalar d)
{
    return d * Scalar(M_PI) / 180.0;
}

// Representative white-painted aircraft (≈ F-16 head-on silhouette).
// Albedo 0.80 matches typical light-grey tactical paint (McCluney
// 2014 Table 5.2); a 5 % specular fraction captures the small
// glossy contribution from canopy + leading edges.
static VisualSignatureSpec make_white_aircraft()
{
    VisualSignatureSpec s;
    s.albedo                    = 0.80;
    s.specular_fraction         = 0.05;
    s.silhouette_area_m2        = 25.0;
    s.cosine_exponent           = 1.0;
    s.solar_irradiance_W_per_m2 = 633.0;
    s.color_temperature_K       = 5778.0;
    return s;
}

// Representative dark-painted ground vehicle viewed from above
// (3.5 m × 2.0 m top-down silhouette). Pure Lambertian — olive
// drab has negligible specular contribution.
static VisualSignatureSpec make_dark_tank()
{
    VisualSignatureSpec s;
    s.albedo                    = 0.05;
    s.specular_fraction         = 0.0;
    s.silhouette_area_m2        = 7.0;
    s.cosine_exponent           = 1.0;
    s.solar_irradiance_W_per_m2 = 633.0;
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// Nominal operation (tests 1–3)
// ---------------------------------------------------------------------------

TEST(VisualSignature, NoonOverheadSunMaxIrradiance)
{
    // Overhead sun (zenith = 0), head-on view, observer 90° off the
    // sun direction so the Phong lobe contributes essentially nothing
    // (cos(π/2)^50 ≈ 0). Closed-form expectations:
    //   E_target  = 633 · cos(0)             = 633 W/m²
    //   L_diffuse = (1 − 0.05) · 0.80 · 633 / π ≈ 153.13 W/(m²·sr)
    //   L_specular ≈ 0
    //   I         = L_diffuse · 25            ≈ 3828 W/sr
    // verdict = DirectSunlight per Holst §3.6.
    const VisualSignatureSpec spec = make_white_aircraft();
    const VisualSignatureResult r = compute_visual_signature(
        spec,
        /*sun_zenith=*/ 0.0,
        /*view=*/       0.0,
        /*sun_to_obs=*/ Scalar(M_PI) / 2.0);

    const Scalar E_expected      = 633.0;
    const Scalar L_diff_expected = (1.0 - 0.05) * 0.80 * 633.0 / Scalar(M_PI);
    const Scalar I_expected      = L_diff_expected * 25.0;

    EXPECT_NEAR(r.irradiance_on_target_W_per_m2, E_expected,      1.0e-9);
    EXPECT_NEAR(r.diffuse_radiance_W_per_m2_sr,  L_diff_expected, 1.0e-9);
    EXPECT_LT (r.specular_radiance_W_per_m2_sr,  1.0e-10);
    EXPECT_NEAR(r.total_radiance_W_per_m2_sr,    L_diff_expected, 1.0e-9);
    EXPECT_NEAR(r.projected_area_effective_m2,   25.0,            1.0e-12);
    EXPECT_NEAR(r.intensity_W_per_sr,            I_expected,      1.0e-9);
    EXPECT_EQ  (r.verdict, VisualVerdict::DirectSunlight);
    EXPECT_NEAR(r.intensity_W_per_sr, 3828.0, 5.0);
}

TEST(VisualSignature, ZeroAlbedoZeroSignature)
{
    // Pure black surface: no reflected energy regardless of geometry.
    // Both diffuse and specular terms carry an explicit ρ factor so
    // the result must collapse to exact zero (the multiplication
    // 0 · x is bit-exact in IEEE-754).
    VisualSignatureSpec spec = make_dark_tank();
    spec.albedo = 0.0;

    const VisualSignatureResult r = compute_visual_signature(
        spec,
        /*sun_zenith=*/ 0.0,
        /*view=*/       0.0,
        /*sun_to_obs=*/ Scalar(M_PI) / 2.0);

    EXPECT_NEAR(r.diffuse_radiance_W_per_m2_sr,  0.0, 1.0e-12);
    EXPECT_NEAR(r.specular_radiance_W_per_m2_sr, 0.0, 1.0e-12);
    EXPECT_NEAR(r.total_radiance_W_per_m2_sr,    0.0, 1.0e-12);
    EXPECT_NEAR(r.intensity_W_per_sr,            0.0, 1.0e-12);
}

TEST(VisualSignature, LowSunAtZenith80)
{
    // Sun 85° from zenith (5° above horizon) → "low sun" envelope
    // per Holst §3.6. Irradiance scales by cos(85°) ≈ 0.0872, so the
    // total intensity drops to ~333 W/sr for the same aircraft that
    // produced ~3828 W/sr at noon.
    const VisualSignatureSpec spec = make_white_aircraft();
    const Scalar sun_zenith = deg2rad_v(85.0);

    const VisualSignatureResult r = compute_visual_signature(
        spec, sun_zenith, 0.0, Scalar(M_PI) / 2.0);

    const Scalar cos_sun_expected = std::cos(sun_zenith);
    const Scalar E_expected       = 633.0 * cos_sun_expected;
    const Scalar L_diff_expected  =
        (1.0 - 0.05) * 0.80 * E_expected / Scalar(M_PI);
    const Scalar I_expected       = L_diff_expected * 25.0;

    EXPECT_NEAR(r.irradiance_on_target_W_per_m2, E_expected, 1.0e-9);
    EXPECT_NEAR(r.intensity_W_per_sr,            I_expected, 1.0e-9);
    EXPECT_EQ  (r.verdict, VisualVerdict::LowSun);
    // Spec hand-calculation cross-check: ~333 W/sr.
    EXPECT_NEAR(r.intensity_W_per_sr, 333.0, 5.0);
}

// ---------------------------------------------------------------------------
// Verdict transitions (tests 4–6)
// ---------------------------------------------------------------------------

TEST(VisualSignature, NightSunBelowHorizon)
{
    // Sun zenith = 100° → 10° below the local horizon. cos(100°) ≈
    // −0.174 is clamped to 0, so the target receives no direct
    // solar irradiance and the entire signature collapses to zero.
    const VisualSignatureSpec spec = make_white_aircraft();
    const VisualSignatureResult r = compute_visual_signature(
        spec,
        /*sun_zenith=*/ deg2rad_v(100.0),
        /*view=*/       0.0,
        /*sun_to_obs=*/ Scalar(M_PI) / 2.0);

    EXPECT_NEAR(r.irradiance_on_target_W_per_m2,  0.0, 1.0e-9);
    EXPECT_NEAR(r.diffuse_radiance_W_per_m2_sr,   0.0, 1.0e-9);
    EXPECT_NEAR(r.specular_radiance_W_per_m2_sr,  0.0, 1.0e-9);
    EXPECT_NEAR(r.intensity_W_per_sr,             0.0, 1.0e-9);
    EXPECT_EQ  (r.verdict, VisualVerdict::Night);
}

TEST(VisualSignature, BacklitDetected)
{
    // Sun 45° from zenith (well above the LowSun threshold), head-on
    // view, but the sun-to-observer angle of 170° puts the sun
    // almost directly behind the target. The engagement planner
    // should be told "Backlit" so it can switch tactics (e.g., wait
    // for the sun to move, or hand off to an IR seeker that does
    // not rely on reflected light).
    const VisualSignatureSpec spec = make_white_aircraft();
    const VisualSignatureResult r = compute_visual_signature(
        spec,
        /*sun_zenith=*/ Scalar(M_PI) / 4.0,
        /*view=*/       0.0,
        /*sun_to_obs=*/ deg2rad_v(170.0));

    EXPECT_EQ(r.verdict, VisualVerdict::Backlit);
}

TEST(VisualSignature, ShadowedDetected)
{
    // Same daytime sun geometry but the observer is looking through
    // the back face of the target (view = π). cos(π) = −1, clamped
    // to 0, so the projected effective area collapses and the
    // intensity must be exactly zero.
    const VisualSignatureSpec spec = make_white_aircraft();
    const VisualSignatureResult r = compute_visual_signature(
        spec,
        /*sun_zenith=*/ Scalar(M_PI) / 4.0,
        /*view=*/       Scalar(M_PI),
        /*sun_to_obs=*/ Scalar(M_PI) / 2.0);

    EXPECT_EQ  (r.verdict, VisualVerdict::Shadowed);
    EXPECT_NEAR(r.projected_area_effective_m2, 0.0, 1.0e-12);
    EXPECT_NEAR(r.intensity_W_per_sr,          0.0, 1.0e-9);
}

// ---------------------------------------------------------------------------
// Specular geometry (test 7)
// ---------------------------------------------------------------------------

TEST(VisualSignature, SpecularSpikeAtRetroreflection)
{
    // Pure-mirror surface (f_s = 1, ρ = 1) at retro-reflection
    // geometry (sun_to_obs = 0). The Phong factor cos(0)^50 = 1, so
    // the specular radiance equals ρ · E / (2π) = (633 · cos 30°)
    // / (2π) ≈ 87.3 W/(m²·sr). Moving the observer to a 45° offset
    // attenuates the lobe by cos(45°)^50 ≈ 3 × 10⁻⁸ → essentially
    // zero, which is exactly the "narrow specular spike" behaviour
    // a mirror is supposed to exhibit (Holst 2017 §4.5).
    VisualSignatureSpec spec;
    spec.albedo                    = 1.0;
    spec.specular_fraction         = 1.0;
    spec.silhouette_area_m2        = 5.0;
    spec.cosine_exponent           = 1.0;
    spec.solar_irradiance_W_per_m2 = 633.0;
    spec.color_temperature_K       = 5778.0;

    const VisualSignatureResult on_axis = compute_visual_signature(
        spec,
        /*sun_zenith=*/ deg2rad_v(30.0),
        /*view=*/       0.0,
        /*sun_to_obs=*/ 0.0);

    // Diffuse term vanishes because (1 − f_s) = 0 exactly.
    EXPECT_NEAR(on_axis.diffuse_radiance_W_per_m2_sr, 0.0, 1.0e-12);
    // The bright specular spike should clear 50 W/(m²·sr) easily.
    EXPECT_GT  (on_axis.specular_radiance_W_per_m2_sr, 50.0);

    const VisualSignatureResult off_axis = compute_visual_signature(
        spec,
        /*sun_zenith=*/ deg2rad_v(30.0),
        /*view=*/       0.0,
        /*sun_to_obs=*/ Scalar(M_PI) / 4.0);

    // Off-axis by 45°: cos(45°)^50 ≈ 3e-8 → radiance drops well
    // below any tactical detection floor.
    EXPECT_LT(off_axis.specular_radiance_W_per_m2_sr, 1.0e-3);
}

// ---------------------------------------------------------------------------
// Validation (test 8)
// ---------------------------------------------------------------------------

TEST(VisualSignature, ThrowsOnAlbedoOutOfRange)
{
    // Albedo > 1 implies more reflected energy than incident energy
    // (physically impossible). The validator must reject it
    // synchronously rather than letting a downstream consumer
    // compute a nonsense radiance.
    VisualSignatureSpec spec;
    spec.albedo = 1.5;
    EXPECT_THROW(validate_visual_signature_spec(spec),
                 VisualSignatureError);
}
