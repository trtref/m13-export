// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_pixel_noise.cpp — Unit tests for the
// detector pixel-noise primitive (J-R11.0.3).
//
// @req SR-DSN-DETNOISE-001 @req SR-DSN-DETNOISE-002 @req SR-DSN-DETNOISE-003

#include "jihad/gnc/pixel_noise.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// ---------------------------------------------------------------------------
// Cooled scientific-CMOS reference (Andor Zyla / Hamamatsu ORCA
// class). Very low read noise, near-zero dark current, sub-percent
// FPN, 50 ke- full well, no ADC quantisation.
// ---------------------------------------------------------------------------
DetectorNoiseSpec make_scientific_cmos()
{
    DetectorNoiseSpec s;
    s.read_noise_e_rms          = 2.0;
    s.dark_current_rate_e_per_s = 0.01;   // cooled
    s.reference_temperature_C   = -10.0;
    s.dark_current_doubling_K   = 7.0;
    s.fpn_fraction_of_signal    = 0.001;  // 0.1 % PRNU-corrected
    s.full_well_e               = 50000.0;
    s.adc_gain_e_per_adu        = 0.0;    // continuous output
    return s;
}

// ---------------------------------------------------------------------------
// Uncooled MWIR microbolometer reference (FLIR Boson / Tau class).
// High read noise, enormous dark current, 1 Me- full well.
// ---------------------------------------------------------------------------
DetectorNoiseSpec make_uncooled_mwir()
{
    DetectorNoiseSpec s;
    s.read_noise_e_rms          = 200.0;
    s.dark_current_rate_e_per_s = 1.0e6;
    s.reference_temperature_C   = 25.0;
    s.dark_current_doubling_K   = 7.0;
    s.fpn_fraction_of_signal    = 0.005;
    s.full_well_e               = 1.0e7;
    s.adc_gain_e_per_adu        = 0.0;
    return s;
}

}  // namespace

// ===========================================================================
// Noise components — individual regime tests (1–4)
// ===========================================================================

// Test 1 — Read-noise floor dominates at signal ≈ 1 e-.
//
// Regime arithmetic at signal=1, t=0.01 s, T=−10 °C (= T_ref):
//   dark_e = 0.01 · 0.01 · 2^0 = 1e-4 ≈ 0
//   shot²  = 1 + 1e-4 ≈ 1.0001
//   read²  = 4
//   fpn²   = (0.001 · 1)² = 1e-6
//   read² > shot² + fpn²  ⇒ 4 > 1.0001 + 1e-6 = TRUE ⇒ ReadNoiseLimited
//   total  = sqrt(4 + 1.0001 + 1e-6) ≈ 2.236
//
// Original task spec used signal=10 which puts shot²=10 > read²=4
// (so the regime would actually be ShotNoiseLimited). The spec
// itself flagged this and prescribed signal=1; we adopt that
// adjustment with the expected total ≈ 2.236 e-.
TEST(PixelNoise, ReadNoiseLimitedAtLowSignal)
{
    const auto spec = make_scientific_cmos();
    const auto c    = compute_noise_components(spec,
                                               /*signal=*/1.0,
                                               /*integration=*/0.01,
                                               /*T=*/-10.0);
    EXPECT_EQ(c.dominant_regime, NoiseRegime::ReadNoiseLimited);
    EXPECT_NEAR(c.total_noise_e, std::sqrt(5.0001), 0.01);
    EXPECT_NEAR(c.read_noise_e,  2.0, 1e-12);
}

// Test 2 — Shot noise dominates at moderate signal levels.
//   signal=1000 ⇒ shot ≈ sqrt(1000) ≈ 31.62
//   read² + fpn² = 4 + (0.001·1000)² = 5  ⇒ shot dominates.
//   total ≈ sqrt(1000 + 4 + 1) ≈ 31.70
TEST(PixelNoise, ShotNoiseLimitedAtMediumSignal)
{
    const auto spec = make_scientific_cmos();
    const auto c    = compute_noise_components(spec,
                                               /*signal=*/1000.0,
                                               /*integration=*/0.01,
                                               /*T=*/-10.0);
    EXPECT_EQ(c.dominant_regime, NoiseRegime::ShotNoiseLimited);
    EXPECT_NEAR(c.shot_noise_e, std::sqrt(1000.0001), 0.01);
    EXPECT_NEAR(c.total_noise_e, std::sqrt(1005.0001), 0.05);
}

// Test 3 — FPN dominates at very bright scenes with sloppy PRNU
// correction (10 % FPN).
//   signal=100k ⇒ shot ≈ 316.23, fpn = 10 000 (≈ 31× shot)
//   regime should evaluate the FPN branch (fpn > 1.5·shot ⇒ TRUE).
TEST(PixelNoise, FpnLimitedAtHighSignal)
{
    DetectorNoiseSpec spec;
    spec.read_noise_e_rms          = 2.0;
    spec.dark_current_rate_e_per_s = 0.0;
    spec.fpn_fraction_of_signal    = 0.10;
    spec.full_well_e               = 1.0e9;
    spec.adc_gain_e_per_adu        = 0.0;

    const auto c = compute_noise_components(spec,
                                            /*signal=*/100000.0,
                                            /*integration=*/0.001,
                                            /*T=*/20.0);
    EXPECT_EQ(c.dominant_regime, NoiseRegime::FpnLimited);
    EXPECT_NEAR(c.fpn_noise_e,  10000.0, 1.0);
    EXPECT_NEAR(c.shot_noise_e, std::sqrt(100000.0), 0.1);
    EXPECT_GT(c.fpn_noise_e, c.shot_noise_e * 30.0);
}

// Test 4 — Dark current obeys the 2× per 7 K doubling law.
//   Uncooled MWIR: 1e6 e-/s at 25 °C, integration 0.01 s
//   ⇒ dark_e(25 °C) = 1e4
//   ⇒ dark_e(32 °C) = 2e4  (one doubling up)
//   ⇒ dark_e(18 °C) = 5e3  (one doubling down)
TEST(PixelNoise, DarkCurrentScalingWithTemperature)
{
    const auto spec = make_uncooled_mwir();
    const Scalar t  = 0.01;

    EXPECT_NEAR(dark_signal_electrons(spec, t, 25.0), 1.0e4, 1.0);
    EXPECT_NEAR(dark_signal_electrons(spec, t, 32.0), 2.0e4, 1.0);
    EXPECT_NEAR(dark_signal_electrons(spec, t, 18.0), 5.0e3, 1.0);
}

// ===========================================================================
// Noise injection — statistical / determinism / clamping tests (5–7)
// ===========================================================================

// Test 5 — Injected per-pixel sample std matches the analytical
// total noise within Monte Carlo tolerance.
//   spec: scientific CMOS, signal = 500 e- per pixel, t = 0.001 s,
//   T = −10 °C, seed = 42, 100×100 = 10 000 samples.
//   Expected total = sqrt(500 + 4 + 0.25) ≈ 22.46 e-.
//   Sampling error of an unbiased std estimator with N = 10 000 is
//   ≈ std/sqrt(2N) ≈ 0.16 e- ⇒ 10 % tolerance (≈ 2.25 e-) is loose.
TEST(PixelNoise, InjectedNoiseMatchesComponents)
{
    const auto spec = make_scientific_cmos();
    const Scalar signal = 500.0;
    const Scalar t      = 0.001;
    const Scalar T      = -10.0;

    Eigen::MatrixXd img = Eigen::MatrixXd::Constant(100, 100, signal);
    const auto noisy = inject_detector_noise(img, spec, t, T, /*seed=*/42ULL);

    const NoiseComponents c = compute_noise_components(spec, signal, t, T);

    Eigen::MatrixXd diff = noisy.array() - signal;
    const Scalar sample_mean = diff.mean();
    const Scalar var = (diff.array() - sample_mean).square().sum()
                     / static_cast<Scalar>(diff.size() - 1);
    const Scalar sample_std = std::sqrt(var);

    EXPECT_NEAR(sample_std, c.total_noise_e, c.total_noise_e * 0.10);
}

// Test 6 — Same seed + same inputs ⇒ bit-identical matrices.
// The Mersenne Twister state plus the standard normal_distribution
// are fully deterministic within a single process invocation.
TEST(PixelNoise, InjectionIsDeterministicGivenSeed)
{
    const auto spec = make_scientific_cmos();
    Eigen::MatrixXd img = Eigen::MatrixXd::Constant(32, 48, 250.0);
    const auto a = inject_detector_noise(img, spec, 0.001, -10.0, 12345ULL);
    const auto b = inject_detector_noise(img, spec, 0.001, -10.0, 12345ULL);
    EXPECT_TRUE(a.isApprox(b, 1e-15));
}

// Test 7 — Saturation clamp keeps every pixel inside [0, full_well].
//   Use a tiny full well (1000 e-) and an absurd read-noise budget
//   (500 e- rms) so a large fraction of the Gaussian tail wants to
//   exceed the ceiling; clamp must catch them all.
TEST(PixelNoise, InjectionRespectsSaturationClamp)
{
    DetectorNoiseSpec spec      = make_scientific_cmos();
    spec.full_well_e            = 1000.0;
    spec.read_noise_e_rms       = 500.0;
    Eigen::MatrixXd img = Eigen::MatrixXd::Constant(50, 50, 999.9);

    const auto noisy = inject_detector_noise(img, spec, 0.001, -10.0, 7ULL);

    EXPECT_LE(noisy.maxCoeff(), spec.full_well_e + 1e-9);
    EXPECT_GE(noisy.minCoeff(), 0.0 - 1e-9);
}

// ===========================================================================
// Validation + regime + ADC tests (8–10)
// ===========================================================================

// Test 8 — Signal above full-well capacity flips the verdict to
// `Saturated` before any of the "largest-component" logic runs.
TEST(PixelNoise, SaturationVerdictTriggered)
{
    const auto spec = make_scientific_cmos();  // full_well = 50 000
    const auto c    = compute_noise_components(spec,
                                               /*signal=*/60000.0,
                                               /*integration=*/0.001,
                                               /*T=*/-10.0);
    EXPECT_EQ(c.dominant_regime, NoiseRegime::Saturated);
}

// Test 9 — Negative read noise must be rejected at validation time.
TEST(PixelNoise, ValidateThrowsOnNegativeReadNoise)
{
    DetectorNoiseSpec spec = make_scientific_cmos();
    spec.read_noise_e_rms  = -1.0;
    EXPECT_THROW(validate_detector_spec(spec), PixelNoiseError);
}

// Test 10 — ADC quantisation makes every output a multiple of the
// ADU step (100 e- here). The floor() convention means (out / 100)
// is exactly an integer once the cast through Scalar settles, so
// fractional residue should be 0 (or below 1e-9 to allow for any
// tiny FP rounding from the multiplication).
TEST(PixelNoise, AdcQuantisationProducesSteps)
{
    DetectorNoiseSpec spec      = make_scientific_cmos();
    spec.adc_gain_e_per_adu     = 100.0;
    Eigen::MatrixXd img = Eigen::MatrixXd::Constant(50, 50, 550.0);
    const auto noisy = inject_detector_noise(img, spec, 0.001, -10.0, 99ULL);

    for (Eigen::Index j = 0; j < noisy.cols(); ++j) {
        for (Eigen::Index i = 0; i < noisy.rows(); ++i) {
            const Scalar v   = noisy(i, j);
            const Scalar div = v / 100.0;
            const Scalar frac = div - std::floor(div);
            EXPECT_LT(frac, 1e-9) << "pixel (" << i << "," << j
                                  << ") = " << v << " not on 100 e- grid";
        }
    }
}
