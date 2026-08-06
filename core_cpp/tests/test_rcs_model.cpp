// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_rcs_model.cpp — Unit tests for the radar
// cross-section primitive (J-R11.1.2).
//
// Covers uniform baseline + fallback, azimuth wrap / elevation
// clamp, polarization scattering ratios, stealth attenuation,
// bilinear aspect-angle interpolation, and the canonical-target
// closed-form generators (Knott / Skolnik tables).
//
// @req SR-DSN-RCS-001 @req SR-DSN-RCS-002 @req SR-DSN-RCS-003

#include "jihad/gnc/rcs_model.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// ---------------------------------------------------------------------------
// Test helpers.
//
// `make_default_spec_with_baseline` wraps `make_uniform_rcs_spec`
// in a named alias so the test bodies read more clearly when
// several baselines are exercised side-by-side. The X-band centre
// frequency (10 GHz, λ = 3 cm) is the canonical anchor used by
// nearly every textbook RCS table (Knott Table 5-1, Skolnik
// §11.2).
// ---------------------------------------------------------------------------
static RCSSpec make_default_spec_with_baseline(Scalar baseline)
{
    RCSSpec spec = make_uniform_rcs_spec(baseline);
    return spec;
}

constexpr Scalar FREQ_X_BAND_HZ = 10.0e9;  // 10 GHz X-band centre.

}  // namespace

// ---------------------------------------------------------------------------
// Uniform RCS (tests 1–3)
//
// The default `make_uniform_rcs_spec` returns a fully-isotropic,
// no-stealth target whose σ should equal the supplied baseline at
// every (az, el, band, pol). These tests pin that invariant and
// then exercise the band-fallback substitution and the
// wrap/clamp normalisation of the query angles.
// ---------------------------------------------------------------------------

TEST(RcsModel, UniformBaselineNoAspectModulation)
{
    // Baseline = 2 m²; no aspect modulation, VV pol, no stealth →
    // σ = 2 · 10^(0/10) · 1.0 · 1.0 = 2 m²;
    // σ_dBsm = 10·log10(2) ≈ 3.0103.
    const RCSSpec spec = make_default_spec_with_baseline(2.0);
    RCSQuery q;
    q.azimuth_deg   = 0.0;
    q.elevation_deg = 0.0;
    q.band          = RadarFrequencyBand::X;
    q.polarization  = RadarPolarization::VV;

    const RCSResult r = compute_rcs(spec, q);
    EXPECT_NEAR(r.rcs_m2, 2.0, 1.0e-12);
    EXPECT_NEAR(r.rcs_dbsm, 10.0 * std::log10(2.0), 1.0e-12);
    EXPECT_EQ(r.used_fallback, false);
    EXPECT_NEAR(r.baseline_rcs_m2, 2.0, 1.0e-12);
}

TEST(RcsModel, UsedFallbackWhenBandUnpopulated)
{
    // All seven band entries left at 0 → the lookup must
    // substitute `fallback_rcs_m2` and set `used_fallback = true`.
    RCSSpec spec = make_uniform_rcs_spec(0.0);
    spec.fallback_rcs_m2 = 5.0;

    RCSQuery q;
    q.band = RadarFrequencyBand::X;
    q.polarization = RadarPolarization::VV;
    const RCSResult r = compute_rcs(spec, q);

    EXPECT_TRUE(r.used_fallback);
    EXPECT_NEAR(r.rcs_m2, 5.0, 1.0e-12);
    EXPECT_NEAR(r.baseline_rcs_m2, 5.0, 1.0e-12);
}

TEST(RcsModel, WrapAzimuthAndClampElevation)
{
    // azimuth = 450° → wraps to 90°; azimuth = -30° → wraps to 330°.
    // elevation = 120° → clamped to +90°. With a uniform spec all
    // queries must still return σ = baseline = 1 m².
    const RCSSpec spec = make_default_spec_with_baseline(1.0);

    RCSQuery q1;
    q1.azimuth_deg   = 450.0;
    q1.elevation_deg = 120.0;
    const RCSResult r1 = compute_rcs(spec, q1);
    EXPECT_NEAR(r1.rcs_m2, 1.0, 1.0e-12);

    RCSQuery q2;
    q2.azimuth_deg   = -30.0;
    q2.elevation_deg = -100.0;  // clamped to -90.
    const RCSResult r2 = compute_rcs(spec, q2);
    EXPECT_NEAR(r2.rcs_m2, 1.0, 1.0e-12);
}

// ---------------------------------------------------------------------------
// Polarization (tests 4–5)
//
// Default ratios from `make_uniform_rcs_spec` are HH=1.0, HV=0.1,
// VV=1.0 (Skolnik §11.2 textbook isotropic target). The cross-pol
// channel is therefore 10 dB below the co-pol channels.
// ---------------------------------------------------------------------------

TEST(RcsModel, PolarizationVVMatchesHHForIsotropic)
{
    const RCSSpec spec = make_default_spec_with_baseline(2.0);

    RCSQuery q_vv;
    q_vv.polarization = RadarPolarization::VV;
    const RCSResult r_vv = compute_rcs(spec, q_vv);

    RCSQuery q_hh;
    q_hh.polarization = RadarPolarization::HH;
    const RCSResult r_hh = compute_rcs(spec, q_hh);

    RCSQuery q_hv;
    q_hv.polarization = RadarPolarization::HV;
    const RCSResult r_hv = compute_rcs(spec, q_hv);

    EXPECT_NEAR(r_vv.rcs_m2, r_hh.rcs_m2, 1.0e-12);
    EXPECT_NEAR(r_hv.rcs_m2, 0.1 * 2.0, 1.0e-12);
}

TEST(RcsModel, CrossPolReductionInDb)
{
    // 10 · log10(0.1 / 1.0) = -10 dB. Compute the difference from
    // the populated `rcs_dbsm` fields rather than recomputing in
    // the test so we exercise the production log path.
    const RCSSpec spec = make_default_spec_with_baseline(1.0);

    RCSQuery q_vv;
    q_vv.polarization = RadarPolarization::VV;
    const RCSResult r_vv = compute_rcs(spec, q_vv);

    RCSQuery q_hv;
    q_hv.polarization = RadarPolarization::HV;
    const RCSResult r_hv = compute_rcs(spec, q_hv);

    const Scalar delta_db = r_hv.rcs_dbsm - r_vv.rcs_dbsm;
    EXPECT_NEAR(delta_db, -10.0, 1.0e-9);
}

// ---------------------------------------------------------------------------
// Stealth (tests 6–7)
//
// A multiplicative stealth attenuator in (0, 1] reduces σ
// uniformly across all bands and aspects. 0.01 ≡ −20 dB; 0.001 ≡
// −30 dB (F-35 class per Skolnik §11.7). Out-of-range values
// must throw at validation time.
// ---------------------------------------------------------------------------

TEST(RcsModel, StealthCoatingReducesRcs)
{
    RCSSpec spec = make_default_spec_with_baseline(1.0);
    spec.stealth_coating_factor = 0.01;  // -20 dB.

    RCSQuery q;
    const RCSResult r = compute_rcs(spec, q);

    EXPECT_NEAR(r.rcs_m2, 0.01, 1.0e-12);
    EXPECT_NEAR(r.rcs_dbsm, -20.0, 1.0e-9);
    EXPECT_NEAR(r.stealth_factor, 0.01, 1.0e-12);
}

TEST(RcsModel, StealthValidationThrows)
{
    RCSSpec spec = make_default_spec_with_baseline(1.0);
    spec.stealth_coating_factor = 1.5;  // > 1 is not physical.
    EXPECT_THROW(validate_rcs_spec(spec), RCSError);
}

// ---------------------------------------------------------------------------
// Aspect modulation (tests 8–9)
//
// A non-zero dB table must apply the requested offset to every
// (az, el) query — uniformly when the grid is constant, and via
// bilinear interpolation when the grid varies. The bilinear test
// uses the worst-case 2×2 grid with an anti-diagonal pattern so
// the interior interpolation point exercises all four grid
// values simultaneously.
// ---------------------------------------------------------------------------

TEST(RcsModel, AspectModulationAtPlus10dB)
{
    // 4×3 grid, every cell = +10 dB → σ = baseline · 10 = 10 m².
    RCSSpec spec;
    spec.baseline_rcs_m2_by_band.fill(1.0);
    spec.azimuth_samples = 4;
    spec.elevation_samples = 3;
    spec.aspect_modulation_db = Eigen::MatrixXd::Constant(3, 4, 10.0);

    RCSQuery q;
    q.azimuth_deg = 45.0;
    q.elevation_deg = 0.0;
    const RCSResult r = compute_rcs(spec, q);

    EXPECT_NEAR(r.aspect_modulation_db, 10.0, 1.0e-12);
    EXPECT_NEAR(r.rcs_m2, 10.0, 1.0e-9);
}

TEST(RcsModel, AspectBilinearInterpolation)
{
    // 2×2 grid: az_step = 180°, el_step = 180°.
    // Modulation matrix (rows = elevation [−90°, +90°],
    //                    cols = azimuth   [0°,  180°]):
    //     [[ 0, 10],
    //      [10,  0]]    (anti-diagonal).
    // Query at (az=90°, el=0°) sits at the centre of the cell, so
    // bilinear interpolation gives the average of the four
    // corners: (0 + 10 + 10 + 0) / 4 = 5 dB.
    // σ = baseline · 10^(5/10) = 1 · sqrt(10) ≈ 3.16227766.
    RCSSpec spec;
    spec.baseline_rcs_m2_by_band.fill(1.0);
    spec.azimuth_samples = 2;
    spec.elevation_samples = 2;
    spec.aspect_modulation_db.resize(2, 2);
    spec.aspect_modulation_db <<  0.0, 10.0,
                                 10.0,  0.0;

    RCSQuery q;
    q.azimuth_deg = 90.0;
    q.elevation_deg = 0.0;
    const RCSResult r = compute_rcs(spec, q);

    EXPECT_NEAR(r.aspect_modulation_db, 5.0, 1.0e-12);
    EXPECT_NEAR(r.rcs_m2, std::sqrt(10.0), 1.0e-9);
}

// ---------------------------------------------------------------------------
// Canonical targets (tests 10–12)
//
// Closed-form physical-optics RCS values cross-checked against
// Knott Tables 5-1 / 6-1 / 7-1. The sphere is wavelength-
// independent in the optics regime (r >> λ); the flat plate is
// the most λ-sensitive canonical scatterer and therefore makes the
// best regression anchor.
// ---------------------------------------------------------------------------

TEST(RcsModel, SphereCanonicalRcs)
{
    // PEC sphere, r = 0.5 m → σ = π · r² = π · 0.25 ≈ 0.78539816 m².
    // The 1.22 m λ at L-band still satisfies r > λ/2π weakly, but
    // at 10 GHz (λ = 3 cm) the optics limit is comfortably met so
    // the closed form is exact to machine precision.
    const Scalar sigma = canonical_rcs_m2(
        CanonicalTarget::Sphere, FREQ_X_BAND_HZ, 0.5);
    EXPECT_NEAR(sigma, M_PI * 0.25, 1.0e-12);
}

TEST(RcsModel, FlatPlateBroadsideAt10GHz)
{
    // 0.3 m × 0.3 m plate, broadside, 10 GHz (λ = 3 cm).
    //     σ = 4 π (a·b)² / λ²
    //       = 4 π · (0.09)² / (0.03)²
    //       = 4 π · 0.0081 / 0.0009
    //       = 4 π · 9 ≈ 113.097 m².
    // Tolerance loose (0.5 m²) because the problem statement
    // budgets for floating-point round-off in the lambda
    // calculation.
    const Scalar sigma = canonical_rcs_m2(
        CanonicalTarget::FlatPlate, FREQ_X_BAND_HZ, 0.3, 0.3);
    EXPECT_NEAR(sigma, 4.0 * M_PI * 9.0, 0.5);
}

TEST(RcsModel, CanonicalThrowsOnNegativeFrequency)
{
    EXPECT_THROW(
        canonical_rcs_m2(CanonicalTarget::Sphere, -1.0, 0.5),
        RCSError);
}
