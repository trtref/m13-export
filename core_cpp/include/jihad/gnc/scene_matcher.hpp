/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/scene_matcher.hpp — DSMAC-like scene-matching primitive
// (J-R11.6.3, fourth and final primitive in track R11.6 after the
// 2026-05-18 scope cut; multi-mode handoff R11.6.4 was deferred).
//
// Purpose
// -------
// Mid-flight visual position fix for tactical cruise / glide weapons
// using the *Digital Scene Matching Area Correlator* (DSMAC) technique
// pioneered by the Tomahawk Block I/II/III and Storm Shadow weapon
// systems.  DSMAC is the canonical strap-down visible-seeker pattern:
// the missile carries a small database of pre-stored reference image
// patches keyed to specific points on the planned route ("scenes"),
// and at each fix opportunity the live seeker image is correlated
// against the locally relevant patch.  The position of peak
// normalised cross-correlation, mapped back to the patch's world
// coordinate, becomes the position update that re-trims the INS
// integrator.
//
// Pipeline
// --------
//
//   1. Caller supplies a `vector<ReferenceTemplate>` — typically one
//      patch per planned update point along the route.  Each entry
//      carries (a) the grayscale image, (b) the world coordinate of
//      the patch centre, and (c) the patch scale in pixels-per-metre.
//
//   2. Each fix tick the seeker hands the live image plus an
//      INS-predicted position to `match_scene`.  The matcher slides
//      every database template across the live image within a
//      ± `search_window_pixels` neighbourhood of centre, computing
//      normalised cross-correlation (NCC, Lewis 1995) at every
//      integer offset.  Optionally three scales (0.9 / 1.0 / 1.1)
//      are tested per template to absorb altitude / range error
//      (≈ ± 10 % patch size).
//
//   3. The best (template, scale, offset) triple is converted to a
//      world-frame position via the template's world coordinate and
//      pixels-per-metre.  A categorical `SceneMatchVerdict` reports
//      whether the fix is trustworthy (`Fix`), ambiguous
//      (`MultipleStrongMatches`), under threshold (`NoFix`), at the
//      edge of the scan window (`OutOfSearchWindow`), or impossible
//      because the database is empty.
//
// Normalised cross-correlation
// ----------------------------
// For two images L (live block) and R (reference template) of equal
// size, Lewis (1995) defines:
//
//     NCC(u, v) = Σ[(L(x, y) − L̄) · (R(x + u, y + v) − R̄)]
//                 / √( Σ(L − L̄)² · Σ(R − R̄)² )
//
// where (u, v) is the trial offset.  The denominator removes both
// global brightness offset (mean subtraction) and contrast (variance
// normalisation), so NCC ∈ [−1, +1] is invariant to affine intensity
// transforms — the property that lets DSMAC work across illumination,
// exposure-time, and gain-setting changes between the survey flight
// (when the reference patches were collected) and the strike flight.
//
// References
// ----------
//   * Henkel, J.C., "DSMAC: Digital Scene Matching Area Correlator",
//     Proc. SPIE Vol. 358, 1982, pp. 113–119 — the original DSMAC
//     paper presenting the area-correlation algorithm used in
//     Tomahawk Block I.  Defines the patch database, the scan-and-
//     correlate loop, and the peak-vs-runner-up ambiguity rejection.
//   * Defense Mapping Agency, "DSMAC II/III: Scene Matching Cruise
//     Missile Update", AIAA-92-1064, 1992 (declassified) — second-
//     and third-generation DSMAC, including multi-scale correlation
//     and the verdict cascade reproduced here in `match_scene`.
//   * Lewis, J.P., "Fast Normalised Cross-Correlation", Industrial
//     Light & Magic Technical Report, 1995 — the modern reference
//     for the NCC formula used in `normalised_cross_correlation`,
//     including the mean-subtracted variance-normalised form and
//     the flat-image degenerate case.
//   * Wolberg, G., "Digital Image Warping", IEEE Computer Society
//     Press, 1990, Chapter 6 — image-resampling kernels (nearest-
//     neighbour, bilinear, bicubic) used by the multi-scale
//     template variants; this header uses the simple nearest-
//     neighbour kernel.
//
// Design notes
// ------------
//   * Pure value types and free functions; no internal state.  Two
//     calls with identical inputs produce bit-identical outputs
//     under `-ffp-contract=off`.
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: DSMAC
//     supports mid-flight position-fix studies, reference-database
//     pre-flight QC, and seeker-vs-IMU trade analyses.  It never
//     enters the flight binary as-is — production DSMAC would
//     compile against a hardware-specialised FPGA correlator with
//     bit-true matching against the embedded reference store.
//   * Multi-scale resampling uses nearest-neighbour rather than
//     bilinear because:
//       (a) it is bit-identical across host / WASM / embedded toolchains
//           (no rounding mode dependence in the resample kernel itself);
//       (b) the seeker captures sufficient pixel count that the
//           anti-aliasing benefit of bilinear is dominated by detector
//           noise (see `pixel_noise.hpp`); and
//       (c) closed-form NCC differences between NN and bilinear at
//           ± 10 % scale are < 5 % NCC for realistic terrain content.
//     Bilinear / bicubic upgrades are deferred to R11.6.5+ when full
//     atmospheric-distortion compensation becomes a requirement.
//   * Throws `SceneMatcherError` directly (a `std::runtime_error`
//     subclass).  The `design_only` category does NOT use
//     `JIHAD_THROW_OR_TRAP` — that macro is reserved for flight code
//     under the `mcu` profile where exceptions are forbidden.
//
// @req SR-DSN-DSMAC-001 — Normalised cross-correlation primitive
//                           with mean-subtraction, variance
//                           normalisation, and flat-image degenerate
//                           handling (Lewis 1995 formula).
// @req SR-DSN-DSMAC-002 — Template slide-and-match with multi-scale
//                           resample, best + runner-up tracking, and
//                           world-frame position fix from the best
//                           (template, scale, offset) triple.
// @req SR-DSN-DSMAC-003 — Verdict cascade (NoFix / MultipleStrongMatches
//                           / OutOfSearchWindow / Fix / EmptyDatabase)
//                           and input validation with descriptive
//                           `SceneMatcherError` messages.

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

#include <stdexcept>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SceneMatcherSpec — algorithmic configuration shared across all
// `match_scene` invocations for a single mission.  Independent of any
// particular reference template or live frame.
//
//   * `correlation_threshold` ∈ [0, 1] — minimum peak NCC for a `Fix`
//     verdict.  Tomahawk DSMAC II ground tests used 0.65–0.75 for
//     daylight visible-band patches over agricultural / suburban
//     terrain (Henkel 1982; declassified DMA 1992).
//   * `search_window_pixels` — half-extent of the integer-offset
//     scan area, centred on the INS-predicted position.  Total scan
//     count = (2 W + 1)² per (template, scale).  Realistic INS drift
//     over a 100 km Tomahawk leg projects to ≈ ± 50 m on the ground,
//     which at 1 px/m is W ≈ 50; the 16-pixel default suits the
//     small reference patches used in this primitive's unit tests.
//   * `grid_size_m` — resolution of the reported position fix.  The
//     true sub-pixel accuracy is set by NCC peak interpolation
//     (deferred to R11.6.5); here we expose only the integer-pixel
//     grid quantisation as a constant.
//   * `min_template_size_pixels` / `max_template_size_pixels` —
//     defensive guards.  Tiny templates have insufficient signal
//     content (NCC dominated by detector noise); huge templates
//     blow the compute budget.  Tomahawk uses 64-pixel-square
//     templates as the production sweet spot.
//   * `enable_multiscale` + `multiscale_levels` — span the ± 10 %
//     altitude error envelope by trialling 3 (or N) scales between
//     0.9 and 1.1.  Disabling drops the cost from 3 NCC sweeps
//     per template to one at the cost of brittleness under
//     range-rate uncertainty.
// ---------------------------------------------------------------------------
struct SceneMatcherSpec {
    /// Minimum peak NCC for a valid `Fix` verdict.  Lewis 1995 § 4
    /// recommends 0.7 for natural terrain; tactical literature uses
    /// 0.65–0.85 depending on the reference-patch quality.
    Scalar correlation_threshold = 0.7;

    /// Half-extent of the offset scan (pixels).  Total trials per
    /// (template, scale) = (2·W + 1)².
    int search_window_pixels = 16;

    /// Position-fix grid resolution (metres).  Used by the heuristic
    /// `position_error_estimate_m` reporter; does NOT alter the
    /// integer-pixel scan itself.
    Scalar grid_size_m = 50.0;

    /// Reject templates with min(rows, cols) below this; below ~16
    /// pixels the variance term in NCC is dominated by noise.
    int min_template_size_pixels = 16;

    /// Reject templates with max(rows, cols) above this; cap on the
    /// per-frame correlation compute cost.
    int max_template_size_pixels = 512;

    /// Enable the 3-scale (or N-scale) DSMAC-II multi-resolution
    /// sweep.  Off ⇒ scan only at scale 1.0.
    bool enable_multiscale = true;

    /// Number of scales tested when `enable_multiscale = true`.
    /// 1 ⇒ {1.0}; 3 ⇒ {0.9, 1.0, 1.1}; N (3 ≤ N ≤ 9) ⇒ uniformly
    /// spaced between 0.9 and 1.1 inclusive.
    int multiscale_levels = 3;
};

// ---------------------------------------------------------------------------
// ReferenceTemplate — a single patch in the DSMAC database.
//
// `image` is the grayscale reference at the survey-flight scale.
// `world_position_m` is the (x, y) coordinate of the patch *centre*
// in the local world frame (typically NED tangent-plane metres).
// `pixels_per_meter` is the inverse ground-sample distance — i.e.
// the image scale at the altitude / sensor combination assumed by
// the survey flight.
// ---------------------------------------------------------------------------
struct ReferenceTemplate {
    /// Grayscale reference patch.  No specific intensity range — NCC
    /// is invariant to affine transforms so any consistent encoding
    /// (raw counts, normalised, calibrated radiance) works.
    Eigen::MatrixXd image;

    /// World-frame (x, y) of the patch centre in metres.  Convention
    /// matches the caller's `query.expected_position_m`.
    Eigen::Vector2d world_position_m = Eigen::Vector2d::Zero();

    /// Image scale: pixels per metre on the ground.  Used to convert
    /// the best-match pixel offset into a metre-domain world delta.
    Scalar pixels_per_meter = 1.0;
};

// ---------------------------------------------------------------------------
// SceneMatcherQuery — per-tick input bundle to `match_scene`.
//
// The live image is the current seeker frame, grayscale, at the
// strike-flight scale (which may differ from the survey scale and
// is the reason for the multi-scale sweep).  The expected position
// is the INS prediction at fix time — the search window is centred
// on it so the matcher only has to absorb the INS drift since the
// last fix, not the full mission range.
// ---------------------------------------------------------------------------
struct SceneMatcherQuery {
    /// Current grayscale seeker frame.  Must be non-empty.
    Eigen::MatrixXd live_image;

    /// INS-predicted (x, y) position at fix time, world frame.
    Eigen::Vector2d expected_position_m = Eigen::Vector2d::Zero();

    /// Live-image scale: pixels per metre.  Typically equal to the
    /// reference template's `pixels_per_meter` — when it is not, the
    /// multi-scale sweep is the only protection against scale
    /// mismatch.
    Scalar expected_pixels_per_meter = 1.0;
};

// ---------------------------------------------------------------------------
// SceneMatchVerdict — categorical outcome of a single `match_scene`
// invocation, drawn directly from the Tomahawk DSMAC II ground-test
// taxonomy (declassified DMA 1992).
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding SceneMatchVerdict requires:
//   - scene_matcher.cpp::match_scene branch (gating logic)
//   - test_scene_matcher.cpp + INS-fix application policy
//   - DAL B reviewer pass (drives INS-fix application — wrong fix can
//     corrupt navigation by km)
// Rationale: 5 verdicts mirror the declassified DSMAC II taxonomy
// (Tomahawk II ground-test report, DMA 1992) — Fix (apply), NoFix,
// MultipleStrongMatches (repetitive-terrain bug), OutOfSearchWindow,
// EmptyDatabase. A new value = new DSMAC failure mode not in the
// industrial taxonomy.
enum class SceneMatchVerdict {
    /// Peak NCC ≥ threshold AND clearly above runner-up AND not at
    /// scan-window edge — caller may safely apply the position fix
    /// to the INS integrator.
    Fix,

    /// Peak NCC below threshold — no usable correlation found.  INS
    /// continues to coast without a fix this tick.
    NoFix,

    /// Two distinct strong matches within 0.05 NCC of each other —
    /// classic repetitive-terrain failure (e.g. agricultural row
    /// crops, urban grid).  Caller should NOT apply the fix.
    MultipleStrongMatches,

    /// Peak found at the edge of the scan window — implies the true
    /// peak is probably outside the window.  Caller should widen
    /// the window or accept that INS drift exceeds the search radius.
    OutOfSearchWindow,

    /// Database is empty (or every template was filtered by the
    /// min/max size guards).  No fix possible.
    EmptyDatabase
};

// ---------------------------------------------------------------------------
// SceneMatchResult — full output bundle from a single `match_scene`
// invocation.
//
// `peak_correlation` and `runner_up_correlation` characterise the
// match quality and ambiguity.  `position_fix_m` is the recovered
// world position computed from the best (template, scale, offset)
// triple.  `best_template_index` identifies which database entry
// produced the fix (−1 when no template was usable).  `best_scale`
// reports which of the multi-scale variants won.
// `position_error_estimate_m` is the heuristic 1-σ error reported
// to the INS so it can weight the fix appropriately in its Kalman
// update.
// ---------------------------------------------------------------------------
struct SceneMatchResult {
    /// Recovered world (x, y) position in metres.  Meaningless under
    /// `EmptyDatabase` verdict (left at zero).
    Eigen::Vector2d position_fix_m = Eigen::Vector2d::Zero();

    /// Best NCC achieved across all (template, scale, offset) trials.
    Scalar peak_correlation = 0.0;

    /// Best NCC produced by any *other* template; used by the
    /// `MultipleStrongMatches` verdict.  0 when the database has one
    /// usable template (no cross-template runner-up exists).
    Scalar runner_up_correlation = 0.0;

    /// Index into the `database` vector of the template that
    /// produced `peak_correlation`.  −1 when no template was usable.
    int best_template_index = -1;

    /// Multi-scale scale factor of the winning trial (0.9 / 1.0 /
    /// 1.1 by default, or one of the N-uniform variants when
    /// `multiscale_levels` is overridden).
    Scalar best_scale = 1.0;

    /// Categorical verdict — see `SceneMatchVerdict`.
    SceneMatchVerdict verdict = SceneMatchVerdict::EmptyDatabase;

    /// Heuristic 1-σ position-error estimate (metres):
    /// `grid_size_m / max(1, best_ncc · 5)`.  Higher NCC ⇒ tighter
    /// error.  Falls back to `grid_size_m` itself when NCC < 0.2 or
    /// is undefined.
    Scalar position_error_estimate_m = 0.0;
};

// ---------------------------------------------------------------------------
// SceneMatcherError — thrown on invalid spec / query / template
// inputs.  `design_only` code uses `std::runtime_error` subclasses
// directly (not `JIHAD_THROW_OR_TRAP`, which is reserved for flight
// code under the `mcu` profile where exceptions are forbidden).
// ---------------------------------------------------------------------------
class SceneMatcherError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_scene_matcher_spec — sanity-check the algorithmic
// configuration.  Each guard uses the negated-positive idiom
// (`!(x > 0)`, `!(x >= 0 && x <= 1)`) so NaN inputs are rejected as
// well as out-of-range values (IEEE-754: NaN comparisons return
// false).
//
// Throws `SceneMatcherError` when:
//   * correlation_threshold ∉ [0, 1]
//   * search_window_pixels < 0
//   * grid_size_m <= 0
//   * min_template_size_pixels < 1
//   * max_template_size_pixels <= min_template_size_pixels
//   * multiscale_levels < 1 OR > 9
// ---------------------------------------------------------------------------
void validate_scene_matcher_spec(const SceneMatcherSpec& spec);

// ---------------------------------------------------------------------------
// normalised_cross_correlation — Lewis (1995) NCC of two equal-size
// images.
//
// Returns NCC ∈ [−1, +1]; +1 means perfect match (a is an affine
// transform of b with positive slope), 0 means uncorrelated, −1
// means perfect anti-correlation (a is an affine transform of b
// with negative slope, e.g. b = constant − a).
//
// When either image is flat (zero variance) NCC is mathematically
// undefined (0 / 0); we return 0 in that case to keep downstream
// reductions well-behaved.
//
// Throws `SceneMatcherError` when the sizes mismatch or either
// image is empty.
// ---------------------------------------------------------------------------
Scalar normalised_cross_correlation(
    const Eigen::Ref<const Eigen::MatrixXd>& a,
    const Eigen::Ref<const Eigen::MatrixXd>& b);

// ---------------------------------------------------------------------------
// TemplateMatchResult — output of a single `slide_template` call.
//
// `best_offset_x` and `best_offset_y` are integer pixel offsets from
// the natural centred placement of the template inside the live
// image (top-left at `((rows_live − rows_templ) / 2 + dy,
// (cols_live − cols_templ) / 2 + dx)`).  An offset of (0, 0) means
// the template's centre aligns with the live image's centre.
//
// `best_ncc` and `runner_up_ncc` are the best and second-best NCC
// values observed across all scanned offsets.  Initial sentinel
// values are −1 (well below any real NCC) so the first sample
// always updates `best_ncc`.
// ---------------------------------------------------------------------------
struct TemplateMatchResult {
    int best_offset_x = 0;
    int best_offset_y = 0;
    Scalar best_ncc = -1.0;
    Scalar runner_up_ncc = -1.0;
};

// ---------------------------------------------------------------------------
// slide_template — scan a template across a search area in the live
// image and return the offset with the best NCC, plus the second-
// best NCC for in-template ambiguity tracking.
//
// Scanning convention
//   * `centre_y = (live.rows() − templ.rows()) / 2`
//   * `centre_x = (live.cols() − templ.cols()) / 2`
//   * For each integer (dy, dx) with |dy|, |dx| ≤ search_window:
//        top_left_y = centre_y + dy
//        top_left_x = centre_x + dx
//        if the placement fits within the live image, evaluate NCC
//        between `live.block(top_left_y, top_left_x, templ.rows(),
//        templ.cols())` and `templ`.
//   * Track the best and second-best NCC across the entire scan.
//
// Throws `SceneMatcherError` when the template is larger than the
// live image in either dimension, or when `search_window_pixels < 0`.
// ---------------------------------------------------------------------------
[[nodiscard]] TemplateMatchResult slide_template(
    const Eigen::Ref<const Eigen::MatrixXd>& live,
    const Eigen::Ref<const Eigen::MatrixXd>& templ,
    int search_window_pixels);

// ---------------------------------------------------------------------------
// match_scene — top-level DSMAC entry point.
//
// Pipeline (cf. Henkel 1982 / DMA 1992):
//   1. Validate `spec`.
//   2. Empty database ⇒ early-return with `EmptyDatabase` verdict.
//   3. Validate the live image is non-empty.
//   4. For every template that passes the min/max size guards, sweep
//      across the multi-scale set {0.9 / 1.0 / 1.1} (or N-uniform
//      between 0.9 and 1.1 when `multiscale_levels ≠ 3`).
//   5. Track the best (template, scale, offset, ncc) tuple and the
//      best NCC produced by any *other* template (cross-template
//      runner-up — used by the `MultipleStrongMatches` verdict).
//   6. Convert the winning offset to a world-frame position via the
//      template's `world_position_m` and `pixels_per_meter`.
//   7. Run the verdict cascade and compute the heuristic 1-σ
//      position-error estimate.
//
// Throws `SceneMatcherError` when the spec is invalid or the live
// image is empty.
// ---------------------------------------------------------------------------
[[nodiscard]] SceneMatchResult match_scene(
    const SceneMatcherSpec& spec,
    const std::vector<ReferenceTemplate>& database,
    const SceneMatcherQuery& query);

}  // namespace jihad::gnc
