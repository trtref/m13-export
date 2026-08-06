// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/centroid_extractor.cpp — Sub-pixel centroid
// extraction primitive implementation (J-R11.4.1). See the header
// for design notes, references (Sezgin & Sankur 2004; Otsu 1979;
// Rais 2012; Stone 1989), and coordinate conventions.
//
// CATEGORY: design_only
//
// @req SR-DSN-CENTROID-001 SR-DSN-CENTROID-002 SR-DSN-CENTROID-003

#include "jihad/gnc/centroid_extractor.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <limits>
#include <queue>
#include <sstream>
#include <utility>
#include <vector>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// compute_background_stats — pooled mean and standard deviation
// over the image.
//
// `use_mask == false` averages every pixel ("rough" pre-blob
// estimate used by the Adaptive threshold). `use_mask == true`
// skips any pixel whose corresponding `mask_flat` entry is
// non-zero — i.e. it averages the NON-blob pixels and gives the
// representative noise floor for the SNR calculation.
//
// Sample variance uses the unbiased N − 1 estimator (Welford
// 1962). Falls back to the population (N) form when N == 1 to
// avoid a degenerate 0/0 division.
//
// Storage convention for `mask_flat`: column-major (Eigen's
// default) — index `(i, j)` lives at `j * rows + i`.
// ---------------------------------------------------------------------------
std::pair<Scalar, Scalar> compute_background_stats(
    const Eigen::Ref<const Eigen::MatrixXd>& image,
    bool use_mask,
    const std::vector<unsigned char>& mask_flat)
{
    const Eigen::Index rows = image.rows();
    const Eigen::Index cols = image.cols();
    Scalar sum  = 0.0;
    Scalar sum2 = 0.0;
    Eigen::Index n = 0;
    for (Eigen::Index j = 0; j < cols; ++j) {
        for (Eigen::Index i = 0; i < rows; ++i) {
            if (use_mask) {
                const std::size_t idx =
                    static_cast<std::size_t>(j) *
                    static_cast<std::size_t>(rows) +
                    static_cast<std::size_t>(i);
                if (mask_flat[idx]) continue;
            }
            const Scalar v = image(i, j);
            sum  += v;
            sum2 += v * v;
            ++n;
        }
    }
    if (n == 0) {
        return {0.0, 0.0};
    }
    const Scalar mean = sum / static_cast<Scalar>(n);
    if (n == 1) {
        return {mean, 0.0};
    }
    const Scalar denom = static_cast<Scalar>(n - 1);
    const Scalar var =
        (sum2 - sum * sum / static_cast<Scalar>(n)) / denom;
    return {mean, std::sqrt(std::max(var, Scalar{0.0}))};
}

// ---------------------------------------------------------------------------
// flood_fill_blob — 4-connected flood fill on a binary mask
// starting from `(start_i, start_j)`.
//
// Uses a queue-based BFS so the recursion depth is bounded by the
// image size (Eigen tiles are typically ≤ 128 × 128, ≤ 16 k
// pixels — comfortable for `std::queue`). The mask is mutated
// in place: each enqueued pixel is set to 0 to mark it visited
// (no separate visited-set required).
//
// 4-connectivity (not 8) is the conservative choice for noisy
// imagery — a diagonal-only contact between two clusters is more
// likely to be a coincidence than a true physical connection
// (Sezgin & Sankur 2004 §7.2).
// ---------------------------------------------------------------------------
std::vector<std::pair<int, int>> flood_fill_blob(
    std::vector<unsigned char>& mask,
    int rows,
    int cols,
    int start_i,
    int start_j)
{
    std::vector<std::pair<int, int>> blob;
    if (start_i < 0 || start_i >= rows || start_j < 0 || start_j >= cols) {
        return blob;
    }
    const std::size_t seed_idx =
        static_cast<std::size_t>(start_j) *
        static_cast<std::size_t>(rows) +
        static_cast<std::size_t>(start_i);
    if (!mask[seed_idx]) return blob;

    std::queue<std::pair<int, int>> q;
    q.emplace(start_i, start_j);
    mask[seed_idx] = 0;

    while (!q.empty()) {
        const auto [i, j] = q.front();
        q.pop();
        blob.emplace_back(i, j);

        constexpr int di[4] = {-1, 1, 0, 0};
        constexpr int dj[4] = { 0, 0, -1, 1};
        for (int k = 0; k < 4; ++k) {
            const int ni = i + di[k];
            const int nj = j + dj[k];
            if (ni < 0 || ni >= rows || nj < 0 || nj >= cols) continue;
            const std::size_t nidx =
                static_cast<std::size_t>(nj) *
                static_cast<std::size_t>(rows) +
                static_cast<std::size_t>(ni);
            if (!mask[nidx]) continue;
            mask[nidx] = 0;
            q.emplace(ni, nj);
        }
    }
    return blob;
}

// ---------------------------------------------------------------------------
// intensity_weighted_centroid — first moments of the blob (Rais
// 2012, eq. 1):
//
//     x̂ = Σ j · I(i, j) / Σ I(i, j)
//     ŷ = Σ i · I(i, j) / Σ I(i, j)
//
// `sum_w` is strictly positive whenever at least one blob pixel
// has positive intensity (the seeded peak does by construction,
// since the threshold mask required `image(i, j) > threshold ≥ 0`
// and the spec validator forbids `fixed_threshold < 0`). If by
// some pathological combination of inputs the sum is non-positive
// we fall back to the geometric centre of the blob — this
// guarantees a finite return value while the higher-level verdict
// will already be `LowSnr` or `NoBlobFound`.
// ---------------------------------------------------------------------------
std::pair<Scalar, Scalar> intensity_weighted_centroid(
    const Eigen::Ref<const Eigen::MatrixXd>& image,
    const std::vector<std::pair<int, int>>& blob)
{
    Scalar sum_w = 0.0;
    Scalar sum_x = 0.0;
    Scalar sum_y = 0.0;
    for (const auto& [i, j] : blob) {
        const Scalar w = image(i, j);
        sum_w += w;
        sum_x += static_cast<Scalar>(j) * w;
        sum_y += static_cast<Scalar>(i) * w;
    }
    if (sum_w > 0.0) {
        return {sum_x / sum_w, sum_y / sum_w};
    }
    if (blob.empty()) {
        return {0.0, 0.0};
    }
    Scalar gx = 0.0;
    Scalar gy = 0.0;
    for (const auto& [i, j] : blob) {
        gx += static_cast<Scalar>(j);
        gy += static_cast<Scalar>(i);
    }
    const Scalar n = static_cast<Scalar>(blob.size());
    return {gx / n, gy / n};
}

// ---------------------------------------------------------------------------
// gaussian_fit_subpixel — Stone 1989 §3.2 log-quadratic 3-point
// fit applied independently along each image axis around the
// brightest pixel:
//
//     δ = ½ · (ln I_{−1} − ln I_{+1}) /
//             (ln I_{−1} − 2 ln I_0 + ln I_{+1})
//
// Returns `(x̂, ŷ) = (j_peak + δ_x, i_peak + δ_y)`. The fit is
// undefined when:
//
//   * the peak sits on the image border so that I_{−1} or
//     I_{+1} is unavailable; or
//   * any of the three log arguments is non-positive; or
//   * the denominator |D| is below a small floor (1e-12) — a
//     near-zero second log-derivative makes the fit infinitely
//     sensitive to noise; or
//   * the resulting |δ| exceeds 1 px — a 3-point parabolic fit
//     cannot legitimately shift the peak by more than one
//     sample, and Stone 1989 §3.2 explicitly warns against
//     accepting such fits.
//
// In every failure mode the function reports `ok = false` and
// the caller falls back to the intensity-weighted centroid.
// ---------------------------------------------------------------------------
struct GaussianFitOutcome {
    Scalar x;
    Scalar y;
    bool   ok;
};

GaussianFitOutcome gaussian_fit_subpixel(
    const Eigen::Ref<const Eigen::MatrixXd>& image,
    int i_peak,
    int j_peak)
{
    const Eigen::Index rows = image.rows();
    const Eigen::Index cols = image.cols();
    if (i_peak <= 0 || i_peak >= rows - 1 ||
        j_peak <= 0 || j_peak >= cols - 1) {
        return {0.0, 0.0, false};
    }
    const Scalar I_xm = image(i_peak,     j_peak - 1);
    const Scalar I_x0 = image(i_peak,     j_peak    );
    const Scalar I_xp = image(i_peak,     j_peak + 1);
    const Scalar I_ym = image(i_peak - 1, j_peak    );
    const Scalar I_yp = image(i_peak + 1, j_peak    );

    if (!(I_xm > 0.0) || !(I_x0 > 0.0) || !(I_xp > 0.0) ||
        !(I_ym > 0.0) || !(I_yp > 0.0)) {
        return {0.0, 0.0, false};
    }

    const Scalar lxm = std::log(I_xm);
    const Scalar lx0 = std::log(I_x0);
    const Scalar lxp = std::log(I_xp);
    const Scalar lym = std::log(I_ym);
    const Scalar lyp = std::log(I_yp);

    const Scalar den_x = lxm - 2.0 * lx0 + lxp;
    const Scalar den_y = lym - 2.0 * lx0 + lyp;
    constexpr Scalar kMinDenom = 1e-12;
    if (std::abs(den_x) < kMinDenom || std::abs(den_y) < kMinDenom) {
        return {0.0, 0.0, false};
    }

    const Scalar dx = 0.5 * (lxm - lxp) / den_x;
    const Scalar dy = 0.5 * (lym - lyp) / den_y;

    if (std::abs(dx) > 1.0 || std::abs(dy) > 1.0) {
        return {0.0, 0.0, false};
    }

    return {static_cast<Scalar>(j_peak) + dx,
            static_cast<Scalar>(i_peak) + dy,
            true};
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_centroid_spec
//
// Negated-positive idiom (`!(x >= 0)` instead of `x < 0`) so NaN
// inputs are also rejected — NaN comparisons return false in
// IEEE-754.
// ---------------------------------------------------------------------------
void validate_centroid_spec(const CentroidSpec& spec)
{
    if (!(spec.min_blob_pixels >= 1)) {
        std::ostringstream oss;
        oss << "CentroidSpec: min_blob_pixels must be >= 1, got "
            << spec.min_blob_pixels;
        throw CentroidExtractorError(oss.str());
    }
    if (!(spec.max_blob_pixels > spec.min_blob_pixels)) {
        std::ostringstream oss;
        oss << "CentroidSpec: max_blob_pixels (" << spec.max_blob_pixels
            << ") must be > min_blob_pixels (" << spec.min_blob_pixels
            << ")";
        throw CentroidExtractorError(oss.str());
    }
    if (!(spec.adaptive_k_sigma >= 0.0)) {
        std::ostringstream oss;
        oss << "CentroidSpec: adaptive_k_sigma must be >= 0, got "
            << spec.adaptive_k_sigma;
        throw CentroidExtractorError(oss.str());
    }
    if (!(spec.fixed_threshold >= 0.0)) {
        std::ostringstream oss;
        oss << "CentroidSpec: fixed_threshold must be >= 0, got "
            << spec.fixed_threshold;
        throw CentroidExtractorError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// otsu_threshold — Otsu 1979 between-class-variance maximisation.
//
// The histogram is built by linearly mapping image values onto
// the integer interval [0, B − 1]. The classical one-pass
// recurrence accumulates the cumulative weight w(t) and the
// cumulative first moment μw(t):
//
//     w(t)   = Σ_{b ≤ t} h(b)
//     μw(t)  = Σ_{b ≤ t} b · h(b)
//     μ_0(t) = μw(t) / w(t)
//     μ_1(t) = (μw_total − μw(t)) / (1 − w(t))
//     σ²_b(t) = w(t) · (1 − w(t)) · (μ_0 − μ_1)²
//
// The argmax over t = 0 … B − 2 is the optimal threshold in bin
// index space. Bin t = B − 1 is never tested because class 1
// would be empty and σ²_b would degenerate.
//
// Tie-breaking: a perfectly bimodal histogram with a wide
// intensity valley (the case shown in Sezgin & Sankur 2004
// Fig. 3) produces a flat plateau of tied σ²_b values across the
// valley. The "first argmax" convention places the threshold at
// the edge of the valley — physically meaningless. We instead
// average the bin indices of every t whose σ²_b lies within
// `ε = max · 1e-12` of the peak, which puts the returned
// threshold near the centre of the valley (Sezgin & Sankur 2004
// §4.1). For unimodal distributions or sharp histograms with a
// unique argmax the average is trivially the single tied index.
//
// Conversion back to image scale: bin `t` covers image values in
// `[v_min + t/B · range, v_min + (t+1)/B · range)`. The returned
// threshold is the upper boundary of the averaged bin, so the
// downstream rule `image > threshold` is equivalent to "the
// pixel's histogram bin index is strictly greater than the
// averaged t*".
// ---------------------------------------------------------------------------
Scalar otsu_threshold(const Eigen::Ref<const Eigen::MatrixXd>& image,
                      int histogram_bins)
{
    if (image.rows() <= 0 || image.cols() <= 0) {
        throw CentroidExtractorError(
            "otsu_threshold: image must be non-empty");
    }
    if (!(histogram_bins >= 2)) {
        std::ostringstream oss;
        oss << "otsu_threshold: histogram_bins must be >= 2, got "
            << histogram_bins;
        throw CentroidExtractorError(oss.str());
    }

    const Scalar v_min = image.minCoeff();
    const Scalar v_max = image.maxCoeff();
    if (!(v_max > v_min)) {
        return v_min;
    }

    const Scalar range = v_max - v_min;
    const int    B     = histogram_bins;
    std::vector<Scalar> hist(static_cast<std::size_t>(B), 0.0);
    const Eigen::Index N = image.size();
    for (Eigen::Index j = 0; j < image.cols(); ++j) {
        for (Eigen::Index i = 0; i < image.rows(); ++i) {
            int b = static_cast<int>(
                std::floor((image(i, j) - v_min) / range *
                           static_cast<Scalar>(B)));
            if (b < 0) b = 0;
            if (b >= B) b = B - 1;
            hist[static_cast<std::size_t>(b)] += 1.0;
        }
    }
    const Scalar inv_N = 1.0 / static_cast<Scalar>(N);
    Scalar mu_total = 0.0;
    for (int b = 0; b < B; ++b) {
        hist[static_cast<std::size_t>(b)] *= inv_N;
        mu_total +=
            static_cast<Scalar>(b) * hist[static_cast<std::size_t>(b)];
    }

    std::vector<Scalar> bcv(static_cast<std::size_t>(B), 0.0);
    Scalar w_cum   = 0.0;
    Scalar mu_cum  = 0.0;
    Scalar max_bcv = -1.0;
    for (int t = 0; t < B - 1; ++t) {
        w_cum  += hist[static_cast<std::size_t>(t)];
        mu_cum += static_cast<Scalar>(t) *
                  hist[static_cast<std::size_t>(t)];
        const Scalar w0 = w_cum;
        const Scalar w1 = 1.0 - w0;
        if (w0 <= 0.0 || w1 <= 0.0) {
            bcv[static_cast<std::size_t>(t)] = 0.0;
            continue;
        }
        const Scalar mu0 = mu_cum / w0;
        const Scalar mu1 = (mu_total - mu_cum) / w1;
        const Scalar d   = mu0 - mu1;
        const Scalar v   = w0 * w1 * d * d;
        bcv[static_cast<std::size_t>(t)] = v;
        if (v > max_bcv) max_bcv = v;
    }

    if (!(max_bcv > 0.0)) {
        return v_min + 0.5 * range;
    }

    const Scalar eps = std::max(max_bcv * 1e-12, Scalar{1e-15});
    Scalar sum_t   = 0.0;
    int    count_t = 0;
    for (int t = 0; t < B - 1; ++t) {
        if (bcv[static_cast<std::size_t>(t)] >= max_bcv - eps) {
            sum_t += static_cast<Scalar>(t);
            ++count_t;
        }
    }
    const Scalar avg_t = sum_t / static_cast<Scalar>(count_t);
    return v_min + (avg_t + 1.0) / static_cast<Scalar>(B) * range;
}

// ---------------------------------------------------------------------------
// extract_centroid
//
// Walks the pipeline described at the top of the header:
//
//   1. validate spec, reject empty images
//   2. rough whole-image background stats (used for Adaptive)
//   3. select threshold per `spec.threshold_method`
//   4. build binary mask `image > threshold` and locate the
//      brightest masked pixel as the seed
//   5. 4-connected flood fill from the seed
//   6. compute sub-pixel centroid (chosen method + fallback)
//   7. early-exit verdict for blob-size violations
//   8. refine background stats using ONLY non-blob pixels
//      (much better noise estimate than the whole-image figure
//      when the blob carries significant intensity)
//   9. SNR = (peak_intensity − bg_mean) / max(bg_std, 1.0)
//  10. final verdict (Found vs LowSnr)
//
// Note the deliberate ordering: the centroid is computed BEFORE
// the size verdicts so that callers diagnosing a `BlobTooSmall`
// or `BlobTooLarge` failure still receive a valid centroid
// estimate for diagnostic display (as the J-R11.4.1 task spec
// requires).
// ---------------------------------------------------------------------------
CentroidResult extract_centroid(
    const Eigen::Ref<const Eigen::MatrixXd>& image,
    const CentroidSpec& spec)
{
    validate_centroid_spec(spec);

    if (image.rows() <= 0 || image.cols() <= 0) {
        throw CentroidExtractorError(
            "extract_centroid: image must be non-empty");
    }

    const int rows = static_cast<int>(image.rows());
    const int cols = static_cast<int>(image.cols());
    CentroidResult result;

    std::vector<unsigned char> empty_mask;
    const auto [rough_mean, rough_std] =
        compute_background_stats(image, /*use_mask=*/false, empty_mask);
    result.background_mean = rough_mean;
    result.background_std  = rough_std;

    Scalar threshold = 0.0;
    switch (spec.threshold_method) {
        case ThresholdMethod::Otsu:
            threshold = otsu_threshold(image, 256);
            break;
        case ThresholdMethod::Fixed:
            threshold = spec.fixed_threshold;
            break;
        case ThresholdMethod::Adaptive:
            threshold = rough_mean + spec.adaptive_k_sigma * rough_std;
            break;
    }
    result.applied_threshold = threshold;

    std::vector<unsigned char> mask_flat(
        static_cast<std::size_t>(rows) * static_cast<std::size_t>(cols), 0);
    Scalar peak_val = -std::numeric_limits<Scalar>::infinity();
    int    i_peak   = -1;
    int    j_peak   = -1;
    for (int j = 0; j < cols; ++j) {
        for (int i = 0; i < rows; ++i) {
            const Scalar v = image(i, j);
            if (v > threshold) {
                const std::size_t idx =
                    static_cast<std::size_t>(j) *
                    static_cast<std::size_t>(rows) +
                    static_cast<std::size_t>(i);
                mask_flat[idx] = 1;
                if (v > peak_val) {
                    peak_val = v;
                    i_peak   = i;
                    j_peak   = j;
                }
            }
        }
    }

    if (i_peak < 0) {
        result.verdict = CentroidVerdict::NoBlobFound;
        return result;
    }

    const auto blob =
        flood_fill_blob(mask_flat, rows, cols, i_peak, j_peak);
    result.blob_pixel_count = static_cast<int>(blob.size());

    Scalar blob_peak = -std::numeric_limits<Scalar>::infinity();
    for (const auto& [i, j] : blob) {
        const Scalar v = image(i, j);
        if (v > blob_peak) blob_peak = v;
    }
    if (blob_peak == -std::numeric_limits<Scalar>::infinity()) {
        blob_peak = 0.0;
    }
    result.peak_intensity = blob_peak;

    const auto compute_subpixel = [&]() {
        if (spec.sub_pixel_method == SubPixelMethod::GaussianFit) {
            const auto fit = gaussian_fit_subpixel(image, i_peak, j_peak);
            if (fit.ok) {
                result.centroid_x = fit.x;
                result.centroid_y = fit.y;
                return;
            }
        }
        const auto [cx, cy] = intensity_weighted_centroid(image, blob);
        result.centroid_x = cx;
        result.centroid_y = cy;
    };
    compute_subpixel();

    if (result.blob_pixel_count < spec.min_blob_pixels) {
        result.verdict = CentroidVerdict::BlobTooSmall;
        return result;
    }
    if (result.blob_pixel_count > spec.max_blob_pixels) {
        result.verdict = CentroidVerdict::BlobTooLarge;
        return result;
    }

    std::vector<unsigned char> blob_mask(
        static_cast<std::size_t>(rows) * static_cast<std::size_t>(cols), 0);
    for (const auto& [i, j] : blob) {
        const std::size_t idx =
            static_cast<std::size_t>(j) *
            static_cast<std::size_t>(rows) +
            static_cast<std::size_t>(i);
        blob_mask[idx] = 1;
    }
    const auto [bg_mean, bg_std] =
        compute_background_stats(image, /*use_mask=*/true, blob_mask);
    result.background_mean = bg_mean;
    result.background_std  = bg_std;

    const Scalar snr_denom = std::max(bg_std, Scalar{1.0});
    const Scalar snr = (result.peak_intensity - bg_mean) / snr_denom;
    result.snr = snr;

    if (snr < 3.0) {
        result.verdict = CentroidVerdict::LowSnr;
    } else {
        result.verdict = CentroidVerdict::Found;
    }
    return result;
}

}  // namespace jihad::gnc
