// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/pixel_noise.cpp — Detector pixel-noise primitive
// implementation (J-R11.0.3). See the header for the noise model,
// references, and design notes.
//
// CATEGORY: design_only
//
// @req SR-DSN-DETNOISE-001 SR-DSN-DETNOISE-002 SR-DSN-DETNOISE-003

#include "jihad/gnc/pixel_noise.hpp"

#include <algorithm>
#include <cmath>
#include <random>
#include <sstream>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// validate_detector_spec
//
// Range checks. The pattern `!(x >= 0)` (instead of `x < 0`) is
// used for the non-negative fields so that a NaN injected into the
// spec is also rejected — NaN comparisons return false.
// ---------------------------------------------------------------------------
void validate_detector_spec(const DetectorNoiseSpec& spec)
{
    if (!(spec.read_noise_e_rms >= 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: read_noise_e_rms must be >= 0, got "
            << spec.read_noise_e_rms;
        throw PixelNoiseError(oss.str());
    }
    if (!(spec.dark_current_rate_e_per_s >= 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: dark_current_rate_e_per_s must be >= 0, got "
            << spec.dark_current_rate_e_per_s;
        throw PixelNoiseError(oss.str());
    }
    if (!(spec.dark_current_doubling_K > 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: dark_current_doubling_K must be > 0, got "
            << spec.dark_current_doubling_K;
        throw PixelNoiseError(oss.str());
    }
    if (!(spec.fpn_fraction_of_signal >= 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: fpn_fraction_of_signal must be >= 0, got "
            << spec.fpn_fraction_of_signal;
        throw PixelNoiseError(oss.str());
    }
    if (!(spec.full_well_e > 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: full_well_e must be > 0, got "
            << spec.full_well_e;
        throw PixelNoiseError(oss.str());
    }
    if (!(spec.adc_gain_e_per_adu >= 0.0)) {
        std::ostringstream oss;
        oss << "DetectorNoiseSpec: adc_gain_e_per_adu must be >= 0, got "
            << spec.adc_gain_e_per_adu;
        throw PixelNoiseError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// dark_signal_electrons
//
// Doubling law (Holst §4.5, Janesick §4.4):
//
//     I_d(T) = I_d(T_ref) · 2^((T − T_ref) / T_d)
//     dark_e = I_d(T) · t_int
//
// Returns 0 outright when the rate is exactly zero so callers can
// disable dark current with a single field assignment without
// having to also fiddle with the reference temperature.
// ---------------------------------------------------------------------------
Scalar dark_signal_electrons(const DetectorNoiseSpec& spec,
                             Scalar integration_time_s,
                             Scalar temperature_C)
{
    if (spec.dark_current_rate_e_per_s == 0.0) {
        return 0.0;
    }
    const Scalar dT     = temperature_C - spec.reference_temperature_C;
    const Scalar dark_T = spec.dark_current_rate_e_per_s
                        * std::pow(2.0, dT / spec.dark_current_doubling_K);
    return dark_T * integration_time_s;
}

// ---------------------------------------------------------------------------
// compute_noise_components
//
// Quadrature sum (Janesick Ch. 5, eq. 5.5):
//
//     N_total² = N_read² + N_shot² + N_fpn²
//     N_shot   = sqrt(signal_e + dark_e)
//     N_fpn    = fpn_fraction · signal_e
//
// `dark_noise_e = sqrt(dark_e)` is reported separately for
// diagnostics but NOT added to the quadrature sum — the dark
// electrons are already inside `N_shot²` through `signal + dark`.
// Double-counting would inflate the noise estimate.
//
// SNR in dB uses the optical convention SNR_dB = 20·log10(signal /
// noise) (Holst §11.2); both signal and noise are in electrons so
// the ratio is dimensionless.
//
// Regime classification (after the saturation early-out):
//   1. read² > shot² + fpn²            → ReadNoiseLimited
//   2. fpn   > shot · 1.5              → FpnLimited
//   3. sqrt(dark_e) > sqrt(signal)     → DarkCurrentLimited
//   4. otherwise                       → ShotNoiseLimited
//
// The 1.5× margin in step 2 keeps the verdict stable against
// floating-point ties; the dark check in step 3 compares against
// the signal-only shot component so a long-integration warm
// detector with low signal still gets the right verdict.
// ---------------------------------------------------------------------------
NoiseComponents compute_noise_components(const DetectorNoiseSpec& spec,
                                        Scalar signal_electrons,
                                        Scalar integration_time_s,
                                        Scalar temperature_C)
{
    validate_detector_spec(spec);

    if (signal_electrons < 0.0 || integration_time_s < 0.0) {
        std::ostringstream oss;
        oss << "PixelNoise: signal_electrons (" << signal_electrons
            << ") and integration_time_s (" << integration_time_s
            << ") must be >= 0.";
        throw PixelNoiseError(oss.str());
    }

    const Scalar dark_e = dark_signal_electrons(spec,
                                                integration_time_s,
                                                temperature_C);
    const Scalar read  = spec.read_noise_e_rms;
    const Scalar shot  = std::sqrt(signal_electrons + dark_e);
    const Scalar darkn = std::sqrt(dark_e);
    const Scalar fpn   = spec.fpn_fraction_of_signal * signal_electrons;
    const Scalar total = std::sqrt(read * read + shot * shot + fpn * fpn);

    const Scalar snr_linear =
        signal_electrons / std::max(total, Scalar{1e-30});
    const Scalar snr_db =
        20.0 * std::log10(std::max(snr_linear, Scalar{1e-30}));

    NoiseComponents c;
    c.read_noise_e  = read;
    c.shot_noise_e  = shot;
    c.dark_noise_e  = darkn;
    c.fpn_noise_e   = fpn;
    c.total_noise_e = total;
    c.snr_linear    = snr_linear;
    c.snr_db        = snr_db;
    c.dark_signal_e = dark_e;

    if (signal_electrons + dark_e > spec.full_well_e) {
        c.dominant_regime = NoiseRegime::Saturated;
        return c;
    }

    const Scalar read_sq = read * read;
    const Scalar shot_sq = shot * shot;
    const Scalar fpn_sq  = fpn * fpn;
    const Scalar shot_pure_signal = std::sqrt(signal_electrons);

    if (read_sq > shot_sq + fpn_sq) {
        c.dominant_regime = NoiseRegime::ReadNoiseLimited;
    } else if (fpn > shot * 1.5) {
        c.dominant_regime = NoiseRegime::FpnLimited;
    } else if (darkn > shot_pure_signal) {
        c.dominant_regime = NoiseRegime::DarkCurrentLimited;
    } else {
        c.dominant_regime = NoiseRegime::ShotNoiseLimited;
    }

    return c;
}

// ---------------------------------------------------------------------------
// inject_detector_noise
//
// Per-pixel Gaussian draws:
//
//     shot ~ N(mean,        sqrt(mean + eps))    mean = signal + dark
//     read ~ N(0,           read_noise_e_rms)
//     fpn  ~ N(0,           fpn_fraction · signal)
//     y    = clamp(shot + read + fpn, 0, full_well_e)
//     y    = adc_gain · floor(y / adc_gain)      iff adc_gain > 0
//
// `std::mt19937_64` is used (not `mt19937`) so that the seed
// argument is the full `uint64_t` of the API — gives ~2⁶⁴ distinct
// reproducible runs vs ~2³² for the 32-bit variant. The shot
// distribution carries the mean inside it (rather than centred at
// zero) so a single draw produces the noisy sample directly.
//
// Janesick §7.2 specifies `floor` for ADC quantisation (truncation
// toward zero on the positive side, matching real ADC behaviour).
// `std::clamp` runs before quantisation so saturated pixels land
// exactly on `full_well_e` regardless of the ADU step size.
// ---------------------------------------------------------------------------
Eigen::MatrixXd inject_detector_noise(
    const Eigen::Ref<const Eigen::MatrixXd>& image_electrons,
    const DetectorNoiseSpec& spec,
    Scalar integration_time_s,
    Scalar temperature_C,
    uint64_t seed)
{
    validate_detector_spec(spec);

    if (integration_time_s < 0.0) {
        std::ostringstream oss;
        oss << "PixelNoise: integration_time_s must be >= 0, got "
            << integration_time_s;
        throw PixelNoiseError(oss.str());
    }

    const Scalar dark_e = dark_signal_electrons(spec,
                                                integration_time_s,
                                                temperature_C);

    std::mt19937_64 rng(seed);

    Eigen::MatrixXd out(image_electrons.rows(), image_electrons.cols());

    for (Eigen::Index j = 0; j < image_electrons.cols(); ++j) {
        for (Eigen::Index i = 0; i < image_electrons.rows(); ++i) {
            const Scalar signal = image_electrons(i, j);
            const Scalar mean   = signal + dark_e;

            std::normal_distribution<double> shot_dist(
                mean, std::sqrt(mean + 1e-30));
            std::normal_distribution<double> read_dist(
                0.0, spec.read_noise_e_rms);
            std::normal_distribution<double> fpn_dist(
                0.0, spec.fpn_fraction_of_signal * signal);

            Scalar noisy = shot_dist(rng) + read_dist(rng) + fpn_dist(rng);

            noisy = std::clamp(noisy, Scalar{0.0}, spec.full_well_e);

            if (spec.adc_gain_e_per_adu > 0.0) {
                noisy = spec.adc_gain_e_per_adu
                      * std::floor(noisy / spec.adc_gain_e_per_adu);
            }

            out(i, j) = noisy;
        }
    }

    return out;
}

}  // namespace jihad::gnc
