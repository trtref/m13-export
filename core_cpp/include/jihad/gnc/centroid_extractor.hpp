/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/centroid_extractor.hpp — Sub-pixel centroid extraction
// primitive for image-based seekers (J-R11.4.1).
//
// Purpose
// -------
// First primitive in track R11.4 (Image Processing Pipeline). Takes
// a small grayscale image (e.g. 64 × 64 around a tracked bright
// spot detected by the upstream search filter) and returns the
// sub-pixel centroid of the dominant blob. The seeker pipeline
// uses this centroid to convert "where is the brightest pixel"
// into a precise line-of-sight (LOS) angle once paired with
// `CameraIntrinsics` (J-R11.0.1).
//
// Sister to `CameraIntrinsics` (J-R11.0.1), `PsfModel`
// (J-R11.0.2), and `PixelNoise` (J-R11.0.3). Critical for the
// visible-light tactical seekers in the Spice / Switchblade /
// Lancet class.
//
// Pipeline overview
// -----------------
//   1. Threshold the image to obtain a binary mask separating
//      foreground pixels from background.
//   2. Locate the brightest pixel that passes the threshold and
//      flood-fill (4-connected) to gather the connected component.
//   3. Estimate the centroid of that blob at sub-pixel precision
//      via either moments ("IntensityWeighted") or a 3-point
//      logarithm-quadratic fit ("GaussianFit", Stone 1989).
//   4. Compute SNR against a background re-sampled from the pixels
//      outside the blob; an SNR below 3 trips the `LowSnr` verdict
//      while still returning the centroid for diagnostic display.
//
// Thresholding options
// --------------------
//   * Otsu (1979): chooses the threshold that maximises the
//     between-class variance
//
//        σ²_b(t) = w_0(t) · w_1(t) · (μ_0(t) − μ_1(t))²
//
//     of pixels split by t. Ties (a wide intensity valley in a
//     bimodal histogram) are broken by averaging the tied
//     indices, which is the numerically stable choice per
//     Sezgin & Sankur 2004 §4.1.
//   * Fixed: caller-supplied scalar in image units.
//   * Adaptive: `local_mean + k · local_sigma` using whole-window
//     statistics — a global Niblack-style rule that works well
//     for small (≤ 128 × 128) tiles where the background is
//     approximately stationary.
//
// Sub-pixel methods
// -----------------
//   * IntensityWeighted (moments): centroid = Σ(p · I(p)) / Σ I(p)
//     over pixels in the blob. Rais et al. 2012 cite ~0.1 px
//     residual on synthetic stars for high-SNR blobs ≥ 9 pixels.
//   * GaussianFit (3-point log-quadratic): fits a parabola in
//     log-intensity around the brightest pixel along each axis
//     (Stone 1989 §3.2),
//
//        δ = ½ · (ln I_{−1} − ln I_{+1}) /
//                (ln I_{−1} − 2 ln I_0 + ln I_{+1})
//
//     For a true 2-D Gaussian PSF this recovers the centre to
//     ~0.05 px when the blob is well-resolved (FWHM ≳ 2 pixels)
//     and the SNR is high. The fit degenerates on saturation,
//     edge peaks, or zero/negative intensities; the
//     implementation then falls back to IntensityWeighted.
//
// References
// ----------
//   * Sezgin, M. & Sankur, B., "Survey over image thresholding
//     techniques and quantitative performance evaluation",
//     J. Electronic Imaging Vol. 13, No. 1, 2004, pp. 146–165 —
//     comparative survey covering Otsu, adaptive (Niblack /
//     Sauvola), and local-window methods.
//   * Otsu, N., "A threshold selection method from gray-level
//     histograms", IEEE Trans. Systems Man Cybernetics Vol. 9,
//     No. 1, 1979, pp. 62–66 — original between-class variance
//     formulation.
//   * Rais, M. et al., "Sub-pixel centroiding methods for star
//     trackers", IEEE Aerospace & Electronic Systems Magazine
//     Vol. 27, No. 6, 2012, pp. 22–30 — survey of intensity-
//     weighted, Gaussian, and matched-filter centroiding with
//     residual-error tables.
//   * Stone, R. C., "A comparison of digital centering
//     algorithms", Astronomical Journal Vol. 97, No. 4, 1989,
//     pp. 1227–1237 — classical 3-point log-quadratic
//     ("Gaussian fit") sub-pixel centroid algorithm and accuracy
//     analysis.
//
// Design notes
// ------------
//   * Pure value types and free functions; no internal state.
//     `extract_centroid` is reentrant and bit-for-bit
//     deterministic within a single process invocation.
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this
//     code supports seeker simulation, calibration, and image-
//     processing studies. Flight focal-plane drivers ship
//     hardware-specialised centroid extractors with tighter
//     timing budgets baked into the silicon.
//   * Validation pattern: every guard uses the negated-positive
//     idiom (`!(x > 0)` / `!(x >= 0)`) so NaN inputs are
//     rejected as well as the explicit out-of-range values
//     (NaN comparisons return false in IEEE-754).
//   * Image convention: `image(i, j)` indexes row i (y axis) and
//     column j (x axis). The output centroid follows the
//     `CameraIntrinsics::pixel_to_ray` convention with
//     `centroid_x = column`, `centroid_y = row`.
//
// @req SR-DSN-CENTROID-001 — Threshold selection (Otsu / Fixed /
//                            Adaptive) and 4-connected
//                            connected-component blob extraction.
// @req SR-DSN-CENTROID-002 — Sub-pixel centroid (intensity-
//                            weighted moments and Stone 1989
//                            3-point log-quadratic Gaussian fit)
//                            with rule-of-thumb fallback on
//                            degenerate fit.
// @req SR-DSN-CENTROID-003 — Verdict + SNR diagnostics
//                            (Found / BlobTooSmall / BlobTooLarge
//                            / NoBlobFound / LowSnr) with peak
//                            intensity, background mean, and
//                            background std reported to the
//                            caller.

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// ThresholdMethod — strategy for separating foreground from
// background pixels in the search window.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ThresholdMethod requires:
//   - centroid_extractor.cpp::compute_threshold switch branch
//   - test_centroid_extractor.cpp + tuning the new method's parameters
//   - DAL C reviewer pass (image-processing strategy; design-time choice)
// Rationale: 3 methods cover the standard taxonomy (Sezgin & Sankur 2004
// §6.2) — Otsu (automatic bimodal), Fixed (caller-supplied), Adaptive
// (mean+k·sigma). A new value = a new thresholding algorithm with its
// own analysis, not an enum extension.
enum class ThresholdMethod {
    Otsu,        ///< Automatic bimodal threshold (Otsu 1979).
    Fixed,       ///< Caller-supplied scalar threshold.
    Adaptive     ///< Mean + k·sigma rule using whole-window stats.
};

// ---------------------------------------------------------------------------
// SubPixelMethod — choice of sub-pixel centroid estimator.
//
//   * GaussianFit reaches ~0.05 px at high SNR (Rais 2012 §3)
//     but requires a well-resolved Gaussian-shaped blob and falls
//     back to IntensityWeighted on degenerate input (peak on the
//     image border, non-positive log argument, etc.).
//   * IntensityWeighted is robust to non-Gaussian PSFs and
//     reaches ~0.1 px; it always succeeds when at least one blob
//     pixel exists.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SubPixelMethod requires:
//   - centroid_extractor.cpp::extract_centroid sub-pixel branch + fallback
//   - test_centroid_extractor.cpp + accuracy benchmark
//   - DAL C reviewer pass (image-processing strategy; design-time choice)
// Rationale: 2 methods cover the canonical sub-pixel estimator pair
// (Stone 1989 + moments). A new value = a new estimator (e.g. matched
// filter), an architectural research direction.
enum class SubPixelMethod {
    GaussianFit,         ///< 3-point log-quadratic fit (Stone 1989).
    IntensityWeighted    ///< Moments-based weighted average.
};

// ---------------------------------------------------------------------------
// CentroidSpec — configuration for `extract_centroid`. Defaults
// are chosen for a typical 64 × 64 visible-light tactical seeker
// tile.
// ---------------------------------------------------------------------------
struct CentroidSpec {
    ThresholdMethod threshold_method = ThresholdMethod::Otsu;
    SubPixelMethod  sub_pixel_method = SubPixelMethod::IntensityWeighted;

    /// Threshold value when `threshold_method == Fixed`.
    Scalar fixed_threshold = 128.0;

    /// Adaptive rule: `threshold = local_mean + adaptive_k_sigma
    /// * local_sigma`. `k = 2` rejects ~97.7 % of Gaussian
    /// background pixels (Sezgin & Sankur 2004 §6.2).
    Scalar adaptive_k_sigma = 2.0;

    /// Reject blobs with fewer pixels than this — typical noise
    /// spikes have 1–3 connected pixels above threshold.
    int min_blob_pixels = 4;

    /// Reject blobs with more pixels than this — catches
    /// degenerate cases where the threshold lets the entire
    /// background through.
    int max_blob_pixels = 4096;

    /// Reserved for downstream gating; the current implementation
    /// always reports SNR diagnostics regardless of this flag.
    bool compute_snr = true;
};

// ---------------------------------------------------------------------------
// CentroidVerdict — categorical outcome of `extract_centroid`.
//
//   * Found        — centroid valid and SNR ≥ 3.
//   * BlobTooSmall — blob_pixel_count < spec.min_blob_pixels.
//   * BlobTooLarge — blob_pixel_count > spec.max_blob_pixels.
//   * NoBlobFound  — no pixel exceeded the threshold.
//   * LowSnr       — centroid computed but SNR < 3 (the rule-of-
//                    thumb astronomical detection floor: ROC
//                    analyses for a false-alarm rate of 1e-3
//                    converge near SNR = 3).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CentroidVerdict requires:
//   - centroid_extractor.cpp::extract_centroid result classification
//   - test_centroid_extractor.cpp + downstream tracker handover policy
//   - DAL C reviewer pass (centroid quality drives tracker confidence)
// Rationale: 5 verdicts cover the standard centroid extractor taxonomy
// (Rais 2012 + astronomical detection floor) — Found, BlobTooSmall,
// BlobTooLarge, NoBlobFound, LowSnr. A new value = new failure mode
// requiring new diagnostic logic.
enum class CentroidVerdict {
    Found,
    BlobTooSmall,
    BlobTooLarge,
    NoBlobFound,
    LowSnr
};

// ---------------------------------------------------------------------------
// CentroidResult — full output of `extract_centroid`. Coordinates
// are in IMAGE PIXEL units with `centroid_x = column` (Eigen's
// second axis) and `centroid_y = row` (first axis); this matches
// the convention used by `CameraIntrinsics::pixel_to_ray`
// downstream.
// ---------------------------------------------------------------------------
struct CentroidResult {
    Scalar centroid_x        = 0.0;    ///< Sub-pixel column (x).
    Scalar centroid_y        = 0.0;    ///< Sub-pixel row    (y).
    Scalar snr               = 0.0;    ///< (peak − bg_mean) / max(bg_std, 1).
    Scalar peak_intensity    = 0.0;    ///< Brightest blob pixel value.
    Scalar background_mean   = 0.0;    ///< Mean of non-blob pixels.
    Scalar background_std    = 0.0;    ///< Std  of non-blob pixels.
    int    blob_pixel_count  = 0;      ///< Pixels in connected component.
    Scalar applied_threshold = 0.0;    ///< Threshold actually used.
    CentroidVerdict verdict  = CentroidVerdict::NoBlobFound;
};

// ---------------------------------------------------------------------------
// CentroidExtractorError — thrown on invalid spec parameters or
// invalid image shape. `design_only` code uses `std::runtime_error`
// subclasses directly; `JIHAD_THROW_OR_TRAP` is reserved for the
// flight binary under the `mcu` profile.
// ---------------------------------------------------------------------------
class CentroidExtractorError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_centroid_spec — sanity-check the configuration.
//
// Throws `CentroidExtractorError` when:
//   * min_blob_pixels < 1
//   * max_blob_pixels <= min_blob_pixels
//   * adaptive_k_sigma < 0   (or NaN)
//   * fixed_threshold  < 0   (or NaN)
// ---------------------------------------------------------------------------
void validate_centroid_spec(const CentroidSpec& spec);

// ---------------------------------------------------------------------------
// extract_centroid — compute the sub-pixel centroid of a
// grayscale image.
//
//   image — grayscale tile (rows × cols), Scalar values typically
//           in [0, ~65535] for 16-bit detectors.
//   spec  — thresholding and sub-pixel method configuration.
//
// Throws `CentroidExtractorError` on:
//   * invalid spec (via `validate_centroid_spec`)
//   * empty image (rows == 0 or cols == 0)
// ---------------------------------------------------------------------------
[[nodiscard]] CentroidResult extract_centroid(
    const Eigen::Ref<const Eigen::MatrixXd>& image,
    const CentroidSpec& spec);

// ---------------------------------------------------------------------------
// otsu_threshold — standalone Otsu 1979 between-class-variance
// threshold selector.
//
//   image           — grayscale tile.
//   histogram_bins  — number of bins used to discretise the
//                     image range. 256 matches an 8-bit display;
//                     for higher-bit data the bin count can be
//                     raised to recover precision. Must be ≥ 2.
//
// Returns the optimal threshold mapped back into image units.
// For constant images (max − min == 0) the threshold equals the
// constant value itself; downstream `image > threshold` then
// yields an empty mask and `extract_centroid` reports
// `NoBlobFound`.
//
// Throws `CentroidExtractorError` on empty image or
// `histogram_bins < 2`.
// ---------------------------------------------------------------------------
Scalar otsu_threshold(const Eigen::Ref<const Eigen::MatrixXd>& image,
                      int histogram_bins = 256);

}  // namespace jihad::gnc
