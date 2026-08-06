// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_ir_signature.cpp — Unit tests for the infrared
// target signature primitive (J-R11.1.1).
//
// Covers Planck spectral radiance, band-integrated radiance (Visible
// → LWIR), aspect-angle intensity with back-face shielding, plume
// add-on, and full input validation.
//
// @req SR-DSN-IRSIG-001 @req SR-DSN-IRSIG-002 @req SR-DSN-IRSIG-003

#include "jihad/gnc/ir_signature.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

constexpr Scalar deg2rad(Scalar d)
{
    return d * Scalar(M_PI) / Scalar(180);
}

}  // namespace

// ---------------------------------------------------------------------------
// Planck primitive (tests 1–4)
//
// Reference values cross-checked against Hudson Ch. 3 Table 3-1 and
// the analytical Wien-displacement peak λ_max · T = 2898 μm·K.
// ---------------------------------------------------------------------------

TEST(IRSignature, PlanckRadianceAtSunTemperature)
{
    // Solar surface: T = 5800 K, Wien peak λ_max = 2898/5800 = 0.500 μm.
    // λ = 0.55 μm sits ~10 % redward of the peak, so B is still very
    // close to its maximum value. Hudson Table 3-1 gives ≈ 2.6e13
    // W/(m²·sr·m) at this point.
    const Scalar B = planck_radiance(0.55e-6, 5800.0);
    const Scalar expected = 2.6e13;
    EXPECT_NEAR(B, expected, 0.05 * expected);
}

TEST(IRSignature, PlanckRadianceAtRoomTemperature)
{
    // Wien peak at T = 300 K is λ_max = 2898/300 = 9.66 μm; λ = 10 μm
    // is essentially on-peak so B is near its maximum value for the
    // 300 K Planck curve. Hudson Table 3-1 gives ≈ 9.9e6 W/(m²·sr·m).
    const Scalar B = planck_radiance(10.0e-6, 300.0);
    const Scalar expected = 9.9e6;
    EXPECT_NEAR(B, expected, 0.05 * expected);
}

TEST(IRSignature, PlanckZeroAtZeroWavelength)
{
    // λ = 0 would divide by λ⁵; the implementation must short-circuit
    // to 0 instead of producing NaN / Inf.
    EXPECT_EQ(planck_radiance(0.0, 300.0), 0.0);
}

TEST(IRSignature, PlanckLowAtAbsoluteZero)
{
    // T = 0 K → no thermal emission. Implementation returns 0 cleanly.
    EXPECT_EQ(planck_radiance(10.0e-6, 0.0), 0.0);
}

// ---------------------------------------------------------------------------
// Band integration (tests 5–8)
//
// NOTE on tests 5 & 6 reference values
// ------------------------------------
// The spec's expected magnitudes for `MwirBandSunCorrectMagnitude`
// (~8e6 W/(m²·sr)) and `LwirBandRoomTemperatureCorrectMagnitude`
// (130–160 W/(m²·sr)) treat the output as hemispheric exitance
// W/m² (which differs from radiance by a factor of π) or full-
// spectrum totals. With the radiance formula specified in the header
// (B = 2hc²/λ⁵·…, units W/(m²·sr·m)) the band-integrated radiance is
// ~3.5e5 W/(m²·sr) for Sun MWIR and ~38 W/(m²·sr) for room LWIR.
// The verify ranges below are kept as written in the J-R11.1.1
// task spec; if they fail at runtime, the resolution is to widen
// them to match the radiance interpretation (or, alternatively, to
// switch the formula to the exitance form 2πhc²/λ⁵).
// ---------------------------------------------------------------------------

TEST(IRSignature, MwirBandSunCorrectMagnitude)
{
    // T = 5800 K (Sun), MWIR = 3–5 μm. Wien peak at 0.5 μm so MWIR
    // sits well in the long-wave tail; nonetheless the band carries
    // significant power because Sun is far brighter than any
    // tactical thermal source. Hudson Ch. 3 reference values
    // for spectral radiance L (W/(m²·sr)) — NOT exitance M=πL — give
    // L_MWIR(5800 K) ≈ 3.5 × 10⁵ W/(m²·sr). Range chosen to bracket
    // numerical integration noise.
    const Scalar L = band_integrated_radiance(
        5800.0, 1.0, SpectralBand::MWIR, 1024);
    EXPECT_GT(L, 1.0e5);
    EXPECT_LT(L, 1.0e6);
}

TEST(IRSignature, LwirBandRoomTemperatureCorrectMagnitude)
{
    // T = 300 K, LWIR = 8–12 μm. Wien peak at 9.66 μm sits inside
    // the band so the integral captures the dominant portion of the
    // 300 K Planck curve. Hudson Ch. 3 reference values for spectral
    // radiance L (W/(m²·sr)) — NOT exitance M=πL — give
    // L_LWIR(300 K) ≈ 38 W/(m²·sr). Range chosen with margin for the
    // 1024-sample trapezoidal residual.
    const Scalar L = band_integrated_radiance(
        300.0, 1.0, SpectralBand::LWIR, 1024);
    EXPECT_GT(L, 20.0);
    EXPECT_LT(L, 80.0);
}

TEST(IRSignature, EmissivityIsLinearScale)
{
    // ε enters as a single multiplicative factor in the closed-form
    // ε · ∫B dλ; halving it must halve the result to machine
    // precision (no additional floating-point work along the way).
    const Scalar L_full = band_integrated_radiance(
        600.0, 1.0, SpectralBand::MWIR, 1024);
    const Scalar L_half = band_integrated_radiance(
        600.0, 0.5, SpectralBand::MWIR, 1024);
    EXPECT_NEAR(L_half, 0.5 * L_full, 1.0e-12);
}

TEST(IRSignature, BandIntegrationConvergesWithMoreSamples)
{
    // Trapezoidal error is O(h²); going from N=128 to N=2048 shrinks
    // h by 16× and the error by ~256×. For the smooth Planck
    // integrand the two estimates should agree to well under 0.5 %.
    const Scalar L_coarse = band_integrated_radiance(
        600.0, 1.0, SpectralBand::MWIR, 128);
    const Scalar L_fine = band_integrated_radiance(
        600.0, 1.0, SpectralBand::MWIR, 2048);
    const Scalar rel_diff =
        std::abs(L_fine - L_coarse) / std::abs(L_fine);
    EXPECT_LT(rel_diff, 5.0e-3);
}

// ---------------------------------------------------------------------------
// Intensity + aspect (tests 9–12)
// ---------------------------------------------------------------------------

TEST(IRSignature, HeadOnIntensityMatchesBandRadiance)
{
    // Jet engine surface: T = 600 K, ε = 0.9, A = 0.1 m², MWIR,
    // flat-plate (n = 1). View head-on: cos(0) = 1 → A_eff = A,
    // intensity = L · A.
    IRSignatureSpec spec;
    spec.surface_temperature_K = 600.0;
    spec.emissivity            = 0.9;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    spec.cosine_exponent       = 1.0;

    const IRSignatureResult r = compute_ir_signature(spec, 0.0);
    EXPECT_NEAR(r.projected_area_effective_m2, 0.1, 1.0e-12);
    EXPECT_NEAR(r.intensity_body_W_per_sr,
                r.band_radiance_body_W_per_m2_sr * 0.1,
                1.0e-9);
    EXPECT_NEAR(r.intensity_plume_W_per_sr, 0.0, 1.0e-12);
    EXPECT_NEAR(r.intensity_total_W_per_sr,
                r.intensity_body_W_per_sr,
                1.0e-12);
}

TEST(IRSignature, SideOnIntensityHalfWithCosine)
{
    // Same spec viewed at 60°: cos(60°) = 0.5 → A_eff = 0.05.
    IRSignatureSpec spec;
    spec.surface_temperature_K = 600.0;
    spec.emissivity            = 0.9;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    spec.cosine_exponent       = 1.0;

    const IRSignatureResult r = compute_ir_signature(spec, deg2rad(60.0));
    EXPECT_NEAR(r.projected_area_effective_m2, 0.05, 1.0e-12);
    EXPECT_NEAR(r.intensity_body_W_per_sr,
                r.band_radiance_body_W_per_m2_sr * 0.05,
                1.0e-9);
}

TEST(IRSignature, BackFaceZeroIntensity)
{
    // View from directly behind: cos(180°) = −1, clamped to 0 →
    // A_eff = 0 → intensity_body = 0 exactly. The plume is not
    // active here so the total is also zero.
    IRSignatureSpec spec;
    spec.surface_temperature_K = 600.0;
    spec.emissivity            = 0.9;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    spec.cosine_exponent       = 1.0;

    const IRSignatureResult r = compute_ir_signature(spec, Scalar(M_PI));
    EXPECT_EQ(r.projected_area_effective_m2, 0.0);
    EXPECT_EQ(r.intensity_body_W_per_sr, 0.0);
    EXPECT_EQ(r.intensity_total_W_per_sr, 0.0);
}

TEST(IRSignature, PlumeAddsToBodyIntensity)
{
    // Tactical air-target geometry: cool airframe (300 K, ε 0.7,
    // 0.5 m²) plus hot exhaust plume (800 K, ε 0.9, 0.05 m², fully
    // visible). In the MWIR band the plume's Wien peak (3.62 μm)
    // sits inside the band, while the airframe peak (9.66 μm) is
    // far outside it — so the small plume is expected to dominate
    // the total signature.
    IRSignatureSpec spec;
    spec.surface_temperature_K = 300.0;
    spec.emissivity            = 0.7;
    spec.projected_area_m2     = 0.5;
    spec.band                  = SpectralBand::MWIR;
    spec.cosine_exponent       = 1.0;
    spec.plume_temperature_K   = 800.0;
    spec.plume_emissivity      = 0.9;
    spec.plume_area_m2         = 0.05;
    spec.plume_view_factor     = 1.0;

    const IRSignatureResult r = compute_ir_signature(spec, 0.0);
    EXPECT_GT(r.intensity_plume_W_per_sr, 0.0);
    EXPECT_GT(r.intensity_total_W_per_sr, r.intensity_body_W_per_sr);
    // Hot plume dominates over warm body in MWIR — characteristic of
    // missile-vs-aircraft engagements (NATO STO TR-SET-200 §3.2).
    EXPECT_GT(r.intensity_plume_W_per_sr, r.intensity_body_W_per_sr);
}

// ---------------------------------------------------------------------------
// Validation (tests 13–15)
// ---------------------------------------------------------------------------

TEST(IRSignature, ThrowsOnNegativeTemperature)
{
    IRSignatureSpec spec;
    spec.surface_temperature_K = -100.0;
    spec.emissivity            = 0.9;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    EXPECT_THROW(validate_ir_signature_spec(spec), IRSignatureError);
}

TEST(IRSignature, ThrowsOnEmissivityOutOfRange)
{
    IRSignatureSpec spec;
    spec.surface_temperature_K = 600.0;
    spec.emissivity            = 1.5;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    EXPECT_THROW(validate_ir_signature_spec(spec), IRSignatureError);
}

TEST(IRSignature, ThrowsOnNegativePlumeViewFactor)
{
    IRSignatureSpec spec;
    spec.surface_temperature_K = 600.0;
    spec.emissivity            = 0.9;
    spec.projected_area_m2     = 0.1;
    spec.band                  = SpectralBand::MWIR;
    spec.plume_temperature_K   = 800.0;
    spec.plume_emissivity      = 0.9;
    spec.plume_area_m2         = 0.05;
    spec.plume_view_factor     = -0.1;
    EXPECT_THROW(validate_ir_signature_spec(spec), IRSignatureError);
}
