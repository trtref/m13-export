/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/pixel_noise.hpp — Detector pixel-noise primitive
// (J-R11.0.3). Third primitive in track R11 (P19a Image Formation
// Foundation). Sister to `CameraIntrinsics` (J-R11.0.1) and
// `PointSpreadFunction` (J-R11.0.2).
//
// Purpose
// -------
// Models the four noise sources that combine in quadrature to set
// the noise floor of an imaging detector (CMOS / CCD / cooled IR
// FPA). Determines the SNR of the seeker's raw signal chain before
// any matched-filter or detection-statistic processing.
//
// Noise model (electrons rms)
// ---------------------------
//
//     N_total² = N_read² + N_shot² + N_dark² + N_fpn²
//     N_shot   = sqrt(signal_e + dark_e)        Poisson sigma
//     N_dark   = sqrt(dark_e)                   informational (already in N_shot)
//     N_fpn    = fpn_fraction · signal_e        pixel-to-pixel sensitivity scatter
//     SNR      = signal_e / N_total
//
// Note: N_dark is reported separately as a diagnostic; the
// quadrature sum does NOT double-count it because the dark
// electrons are already folded into N_shot via signal_e + dark_e.
//
// Dark-current temperature law (Arrhenius-like doubling)
// ------------------------------------------------------
//
//     I_d(T) = I_d(T_ref) · 2^((T − T_ref) / T_d)
//
// Typical silicon T_d ≈ 7 K (Holst Ch. 4, Janesick Ch. 4); cooled
// HgCdTe arrays follow the same form with sensor-specific T_d.
//
// References
// ----------
//   * Janesick, J.R., "Photon Transfer", SPIE PM170, 2007 — the
//     definitive reference on the four detector noise sources and
//     their quadrature combination. Chapters 3–5 cover read,
//     shot, dark, and fixed-pattern noise; Chapter 7 covers ADC
//     quantisation.
//   * Holst, G.C., "CCD Arrays, Cameras, and Displays", 3rd ed.,
//     SPIE/JCD, 2007 — practical CMOS / CCD design including
//     typical noise figures by sensor class.
//   * Rogalski, A., "Infrared Detectors", 2nd ed., CRC Press,
//     2010 — cooled IR FPA physics, dark-current vs cooling.
//   * FLIR Systems, Boson / Tau / Lepton data sheets — typical
//     commercial uncooled MWIR noise figures used by `make_uncooled_mwir`
//     in the unit tests.
//
// Design notes
// ------------
//   * Pure value types; the spec struct is plain data. Noise
//     injection takes an explicit seed so repeated invocations
//     with identical inputs produce bit-identical outputs (subject
//     to `-ffp-contract=off`).
//   * Shot noise is approximated as Gaussian with sigma = sqrt(mean).
//     This matches the Poisson distribution to better than 1 % for
//     mean > ~10 electrons. Below that the Poisson tail differs but
//     the Gaussian model is standard in detector engineering for
//     simulation use (Janesick §5.2).
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this
//     code supports seeker simulation, calibration, and image-quality
//     budgeting. It does not enter the flight binary.
//
// @req SR-DSN-DETNOISE-001 — Four-source quadrature noise model
//                             (read, shot, dark, FPN) with SNR
//                             accessor.
// @req SR-DSN-DETNOISE-002 — Dark current temperature scaling via
//                             the doubling law I_d(T) = I_d(T_ref) ·
//                             2^((T − T_ref) / T_d).
// @req SR-DSN-DETNOISE-003 — Deterministic noise injection
//                             (std::mt19937_64 + Gaussian shot
//                             approximation) with saturation clamp
//                             and optional ADC quantisation.

#pragma once

#include "jihad/common/types.hpp"

#include <cstdint>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// DetectorNoiseSpec — the four noise sources + saturation ceiling
// + optional ADC quantisation that fully characterise a detector
// for first-order SNR analysis.
//
// All electron quantities are in elementary charges (e-); rates are
// in e- per pixel per second; temperatures are in degrees Celsius
// to match the convention used by detector data sheets (FLIR,
// Teledyne, Sony).
// ---------------------------------------------------------------------------
struct DetectorNoiseSpec {
    /// Read noise — constant Gaussian per readout, electrons rms.
    /// CMOS scientific: 1–3 e-; consumer CMOS: 5–15 e-; cooled IR
    /// FPA: 100–500 e- (Janesick §5.1, Holst §4.5).
    Scalar read_noise_e_rms = 0.0;

    /// Dark current rate at the reference temperature, electrons
    /// per pixel per second. Cooled silicon at −60 °C: 0.001 e-/s;
    /// consumer CMOS at 20 °C: 100 e-/s; uncooled MWIR: ~1e6 e-/s
    /// (Rogalski §3.7, FLIR Boson DS).
    Scalar dark_current_rate_e_per_s = 0.0;

    /// Reference temperature (deg C) at which `dark_current_rate_e_per_s`
    /// is specified.
    Scalar reference_temperature_C = 20.0;

    /// Dark-current doubling interval (kelvins). Typical silicon
    /// ≈ 7 K (Janesick §4.4); HgCdTe varies by composition. Must
    /// be strictly positive.
    Scalar dark_current_doubling_K = 7.0;

    /// Fixed-pattern noise as a fraction of signal level. Modern
    /// CMOS with PRNU correction: 0.001 (0.1 %); without correction:
    /// 0.01–0.05; cheap IR FPA: 0.05–0.10 (Janesick §4.3).
    Scalar fpn_fraction_of_signal = 0.01;

    /// Full-well capacity (electrons) — the saturation ceiling.
    /// Typical 10 000–100 000 for CMOS, ~1e6 for IR FPA. Must be
    /// strictly positive.
    Scalar full_well_e = 100000.0;

    /// ADC quantisation step in electrons per ADU. Zero disables
    /// quantisation (continuous-valued output). Janesick §7.2
    /// recommends gain in the 1–10 e-/ADU range to keep
    /// quantisation noise well below read noise.
    Scalar adc_gain_e_per_adu = 0.0;
};

// ---------------------------------------------------------------------------
// NoiseRegime — categorical verdict identifying which noise source
// dominates the total noise budget. Useful for sensor-selection
// trade studies and for the seeker SNR dashboard.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding NoiseRegime requires:
//   - pixel_noise.cpp::compute_noise_components classification branch
//   - test_pixel_noise.cpp + AGC verdict mapping
//   - DAL D reviewer pass (design-time sensor noise modelling)
// Rationale: 5 regimes cover the Holst §11.2 sensor noise lattice
// (Read / Shot / FPN / DarkCurrent / Saturated). Each maps to a
// dominant physical mechanism. A new value = a new noise mechanism not
// in the standard CCD/CMOS budget.
enum class NoiseRegime {
    ReadNoiseLimited,    ///< signal < read²; SNR ≈ signal / read_noise.
    ShotNoiseLimited,    ///< signal >> read²; SNR ≈ sqrt(signal).
    FpnLimited,          ///< FPN > 1.5 · sqrt(signal) at bright scenes.
    DarkCurrentLimited,  ///< Long integration in a warm detector.
    Saturated            ///< signal + dark > full_well_e.
};

// ---------------------------------------------------------------------------
// NoiseComponents — full per-pixel noise breakdown returned by
// `compute_noise_components`. Each *_e field is in electrons rms;
// `snr_db` uses the optical convention 20·log10(signal / noise)
// (Holst §11.2).
// ---------------------------------------------------------------------------
struct NoiseComponents {
    Scalar read_noise_e  = 0.0;
    Scalar shot_noise_e  = 0.0;
    Scalar dark_noise_e  = 0.0;
    Scalar fpn_noise_e   = 0.0;
    Scalar total_noise_e = 0.0;
    Scalar snr_db        = 0.0;
    Scalar snr_linear    = 0.0;

    /// Mean dark electrons accumulated during the exposure
    /// (rate × time × temperature factor). Already folded into
    /// `shot_noise_e`; reported separately for diagnostics.
    Scalar dark_signal_e = 0.0;

    NoiseRegime dominant_regime = NoiseRegime::ReadNoiseLimited;
};

// ---------------------------------------------------------------------------
// PixelNoiseError — thrown on invalid spec parameters or invalid
// integration / signal values. `design_only` code uses
// `std::runtime_error` subclasses directly (not `JIHAD_THROW_OR_TRAP`
// which is reserved for flight code under the `mcu` profile).
// ---------------------------------------------------------------------------
class PixelNoiseError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_detector_spec
//
// Throws `PixelNoiseError` when:
//   * read_noise_e_rms < 0
//   * dark_current_rate_e_per_s < 0
//   * dark_current_doubling_K <= 0
//   * fpn_fraction_of_signal < 0
//   * full_well_e <= 0
//   * adc_gain_e_per_adu < 0
//
// `reference_temperature_C` is unconstrained — sensors operate
// from cryogenic IR FPAs (< −100 °C) to high-temperature
// applications (+85 °C) and the doubling law remains the same.
// ---------------------------------------------------------------------------
void validate_detector_spec(const DetectorNoiseSpec& spec);

// ---------------------------------------------------------------------------
// compute_noise_components
//
// Compute the noise floor for a single pixel given its mean signal
// level, the integration time, and the operating temperature.
//
//   signal_electrons   — mean photoelectrons accumulated during
//                        exposure (NOT including dark current; dark
//                        is added internally via the spec).
//   integration_time_s — exposure duration in seconds (≥ 0).
//   temperature_C      — detector operating temperature (deg C).
//
// Throws `PixelNoiseError` on invalid spec or negative
// signal_electrons / integration_time_s.
// ---------------------------------------------------------------------------
NoiseComponents compute_noise_components(
    const DetectorNoiseSpec& spec,
    Scalar signal_electrons,
    Scalar integration_time_s,
    Scalar temperature_C);

// ---------------------------------------------------------------------------
// inject_detector_noise
//
// Inject noise into an image *deterministically* using a
// caller-supplied seed. Uses `std::mt19937_64` +
// `std::normal_distribution` for read / FPN / Gaussian-approximated
// shot noise (avoids the slow Poisson sampler for large lambda;
// Gaussian sqrt(mean) is exact for mean > ~10, Janesick §5.2).
//
//   image_electrons    — matrix of mean signal levels (electrons
//                        per pixel, NOT including dark current).
//   spec               — detector specification.
//   integration_time_s — exposure duration in seconds (≥ 0).
//   temperature_C      — detector operating temperature (deg C).
//   seed               — reproducibility key. Same seed + same
//                        inputs ⇒ bit-exact same output.
//
// Each output pixel is clamped to [0, full_well_e]. If
// `spec.adc_gain_e_per_adu > 0` the value is then floored to the
// nearest ADU step (Janesick §7.2 convention: floor, not round).
//
// Throws `PixelNoiseError` on invalid spec or negative
// integration_time_s.
// ---------------------------------------------------------------------------
Eigen::MatrixXd inject_detector_noise(
    const Eigen::Ref<const Eigen::MatrixXd>& image_electrons,
    const DetectorNoiseSpec& spec,
    Scalar integration_time_s,
    Scalar temperature_C,
    uint64_t seed);

// ---------------------------------------------------------------------------
// dark_signal_electrons
//
// Compute the mean dark electron count for the given integration
// time and temperature using the doubling law:
//
//     I_d(T) = I_d(T_ref) · 2^((T − T_ref) / T_d)
//     dark_e = I_d(T) · integration_time_s
//
// Returns 0 when `dark_current_rate_e_per_s == 0` (treats a zero
// rate as "no dark current" regardless of temperature).
//
// Used internally by `compute_noise_components` and
// `inject_detector_noise`; exposed in the public API so tests and
// reporting tools can query the dark contribution directly.
// ---------------------------------------------------------------------------
Scalar dark_signal_electrons(
    const DetectorNoiseSpec& spec,
    Scalar integration_time_s,
    Scalar temperature_C);

}  // namespace jihad::gnc
