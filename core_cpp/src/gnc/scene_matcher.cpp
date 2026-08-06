// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/scene_matcher.cpp — DSMAC-like scene-matching primitive
// implementation (J-R11.6.3).  See the header for design notes,
// references (Henkel 1982; DMA 1992; Lewis 1995; Wolberg 1990),
// and the catalog of public types.
//
// CATEGORY: flight_optional
//
// R11.6.4 promotion (2026-05-19): formerly `design_only`. Reclassified
// to `flight_optional` because `gnc::seeker_model` now consumes
// `match_scene` directly to implement the DSMAC position-fix branch
// for cruise-missile-class seekers (Tomahawk Block I/II/III, Storm
// Shadow). The promotion required migrating every `throw
// SceneMatcherError(...)` site to the `JIHAD_THROW_OR_TRAP` macro so
// the translation unit cross-compiles under the `mcu` profile's
// `-fno-exceptions` constraint (AGENTS.md Rule #8). No algorithmic
// change — every throw expands to a runtime `throw` on the host (so
// the legacy R11.6.3 tests that match on the exception substring keep
// passing) and to a `__builtin_trap()` on bare-metal ARM (where the
// validate-on-input gates are unreachable through the noexcept
// seeker dispatch surface).
//
// @req SR-DSN-DSMAC-001 SR-DSN-DSMAC-002 SR-DSN-DSMAC-003
// @req SR-SEE-DSMAC-001

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/scene_matcher.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <vector>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// resample_image — nearest-neighbour resample to a given scale.
//
// Output shape: `round(src.rows() · scale) × round(src.cols() · scale)`,
// clamped to at least 1 × 1.  Nearest-neighbour is chosen over
// bilinear / bicubic for the reasons documented in the header
// design-notes (bit-identical across toolchains, sub-percent NCC
// impact at ± 10 % scale on realistic terrain content,
// no anti-aliasing kernel-radius / boundary-handling subtleties).
//
// Map convention (Wolberg 1990 §3.5 — "pixel-as-area" sampling):
//
//     src_centre_y = (i + 0.5) / scale − 0.5
//     src_y        = round(src_centre_y)  (clamped to [0, src.rows()−1])
//
// This places the destination pixel at the centre of the source
// region it represents, giving symmetric upscale / downscale
// behaviour and avoiding the ½-pixel offset bias that the simpler
// `src_y = floor(i / scale)` mapping introduces.
//
// `scale == 1.0` is the identity (returns a copy of the input
// unchanged); negative or zero scale is treated as 1.0 since the
// scale list is constructed inside `match_scene` from the
// validated `multiscale_levels` field and cannot legitimately be
// non-positive.
// ---------------------------------------------------------------------------
Eigen::MatrixXd resample_image(const Eigen::MatrixXd& src, Scalar scale)
{
    if (!(scale > 0.0)) {
        return src;
    }
    if (scale == 1.0) {
        return src;
    }

    const Eigen::Index src_rows = src.rows();
    const Eigen::Index src_cols = src.cols();
    if (src_rows == 0 || src_cols == 0) {
        return src;
    }

    const Eigen::Index new_rows = std::max<Eigen::Index>(
        1, static_cast<Eigen::Index>(std::round(
               static_cast<Scalar>(src_rows) * scale)));
    const Eigen::Index new_cols = std::max<Eigen::Index>(
        1, static_cast<Eigen::Index>(std::round(
               static_cast<Scalar>(src_cols) * scale)));

    Eigen::MatrixXd dst(new_rows, new_cols);
    for (Eigen::Index i = 0; i < new_rows; ++i) {
        const Scalar src_y_real =
            (static_cast<Scalar>(i) + 0.5) / scale - 0.5;
        Eigen::Index src_y = static_cast<Eigen::Index>(
            std::round(src_y_real));
        if (src_y < 0) src_y = 0;
        if (src_y > src_rows - 1) src_y = src_rows - 1;

        for (Eigen::Index j = 0; j < new_cols; ++j) {
            const Scalar src_x_real =
                (static_cast<Scalar>(j) + 0.5) / scale - 0.5;
            Eigen::Index src_x = static_cast<Eigen::Index>(
                std::round(src_x_real));
            if (src_x < 0) src_x = 0;
            if (src_x > src_cols - 1) src_x = src_cols - 1;

            dst(i, j) = src(src_y, src_x);
        }
    }
    return dst;
}

// ---------------------------------------------------------------------------
// build_scale_set — produce the multi-scale factor list driven by
// `SceneMatcherSpec::enable_multiscale` and `multiscale_levels`.
//
//   * !enable_multiscale            ⇒ {1.0}
//   *  multiscale_levels == 1       ⇒ {1.0}
//   *  multiscale_levels == 3       ⇒ {0.9, 1.0, 1.1} (DMA 1992 default)
//   *  multiscale_levels  > 1, ≠ 3  ⇒ N values uniformly between 0.9
//                                     and 1.1 inclusive (allows the
//                                     user to densify the sweep at the
//                                     cost of correlation time)
// ---------------------------------------------------------------------------
std::vector<Scalar> build_scale_set(const SceneMatcherSpec& spec)
{
    std::vector<Scalar> scales;
    if (!spec.enable_multiscale || spec.multiscale_levels <= 1) {
        scales.push_back(1.0);
        return scales;
    }
    if (spec.multiscale_levels == 3) {
        scales.push_back(0.9);
        scales.push_back(1.0);
        scales.push_back(1.1);
        return scales;
    }
    const int N = spec.multiscale_levels;
    constexpr Scalar kMinScale = 0.9;
    constexpr Scalar kMaxScale = 1.1;
    for (int k = 0; k < N; ++k) {
        const Scalar t = static_cast<Scalar>(k) /
                         static_cast<Scalar>(N - 1);
        scales.push_back(kMinScale + (kMaxScale - kMinScale) * t);
    }
    return scales;
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_scene_matcher_spec
//
// Every guard uses the negated-positive idiom so NaN inputs are
// rejected as well as out-of-range values (IEEE-754: NaN
// comparisons return false).  Error messages are descriptive
// enough to identify the offending field without source-line
// inspection.
// ---------------------------------------------------------------------------
void validate_scene_matcher_spec(const SceneMatcherSpec& spec)
{
    if (!(spec.correlation_threshold >= 0.0 &&
          spec.correlation_threshold <= 1.0)) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: correlation_threshold must be in "
               "[0, 1], got " << spec.correlation_threshold;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (spec.search_window_pixels < 0) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: search_window_pixels must be >= 0, "
               "got " << spec.search_window_pixels;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (!(spec.grid_size_m > 0.0)) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: grid_size_m must be > 0, got "
            << spec.grid_size_m;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (spec.min_template_size_pixels < 1) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: min_template_size_pixels must be "
               ">= 1, got " << spec.min_template_size_pixels;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (spec.max_template_size_pixels <= spec.min_template_size_pixels) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: max_template_size_pixels ("
            << spec.max_template_size_pixels
            << ") must be strictly greater than min_template_size_pixels ("
            << spec.min_template_size_pixels << ")";
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (spec.multiscale_levels < 1 || spec.multiscale_levels > 9) {
        std::ostringstream oss;
        oss << "SceneMatcherSpec: multiscale_levels must be in [1, 9], "
               "got " << spec.multiscale_levels;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
}

// ---------------------------------------------------------------------------
// normalised_cross_correlation
//
// Lewis (1995) "Fast Normalised Cross-Correlation":
//
//     NCC(a, b) = Σ[(a − ā) · (b − b̄)]
//                 / √( Σ(a − ā)² · Σ(b − b̄)² )
//
// Numerical guards:
//   * Size mismatch ⇒ throw (caller bug — caught at unit-test time).
//   * Either image's variance below 1e-12 ⇒ return 0 (the flat-image
//     degenerate case; NCC is mathematically undefined as 0/0 but
//     downstream reductions are well-behaved if we report 0
//     correlation rather than NaN).
// ---------------------------------------------------------------------------
Scalar normalised_cross_correlation(
    const Eigen::Ref<const Eigen::MatrixXd>& a,
    const Eigen::Ref<const Eigen::MatrixXd>& b)
{
    if (a.size() == 0) {
        JIHAD_THROW_OR_TRAP(SceneMatcherError(
            "normalised_cross_correlation: input matrix a is empty"));
    }
    if (a.rows() != b.rows() || a.cols() != b.cols()) {
        std::ostringstream oss;
        oss << "normalised_cross_correlation: size mismatch — a is "
            << a.rows() << "x" << a.cols() << ", b is "
            << b.rows() << "x" << b.cols();
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }

    const Scalar a_mean = a.mean();
    const Scalar b_mean = b.mean();
    const Eigen::MatrixXd a_zero = (a.array() - a_mean).matrix();
    const Eigen::MatrixXd b_zero = (b.array() - b_mean).matrix();

    const Scalar numerator =
        (a_zero.array() * b_zero.array()).sum();
    const Scalar a_norm = std::sqrt(
        (a_zero.array() * a_zero.array()).sum());
    const Scalar b_norm = std::sqrt(
        (b_zero.array() * b_zero.array()).sum());

    constexpr Scalar kFlatVarianceFloor = 1e-12;
    if (a_norm < kFlatVarianceFloor || b_norm < kFlatVarianceFloor) {
        return 0.0;
    }
    return numerator / (a_norm * b_norm);
}

// ---------------------------------------------------------------------------
// slide_template
//
// Geometry — see header comment block.  The natural centred
// placement of the template inside the live image is at
//
//     top_left = ((live.rows() − templ.rows()) / 2,
//                 (live.cols() − templ.cols()) / 2).
//
// The reported `best_offset_x` / `best_offset_y` are the (dx, dy)
// deltas applied to that natural centre.  This convention makes the
// "no displacement" answer exactly (0, 0) regardless of template
// or live size, which is what the downstream verdict cascade and
// world-position conversion in `match_scene` assume.
//
// Best / runner-up tracking — see Henkel (1982) § 5.  The runner-up
// is kept to support the cross-template ambiguity check in
// `match_scene` (`MultipleStrongMatches` verdict) AND to expose the
// within-template second peak for diagnostic plots.  When the same
// offset wins on multiple ties (degenerate flat-image cases) the
// runner-up may equal the best.
// ---------------------------------------------------------------------------
TemplateMatchResult slide_template(
    const Eigen::Ref<const Eigen::MatrixXd>& live,
    const Eigen::Ref<const Eigen::MatrixXd>& templ,
    int search_window_pixels)
{
    if (search_window_pixels < 0) {
        std::ostringstream oss;
        oss << "slide_template: search_window_pixels must be >= 0, "
               "got " << search_window_pixels;
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (templ.rows() > live.rows() || templ.cols() > live.cols()) {
        std::ostringstream oss;
        oss << "slide_template: template (" << templ.rows() << "x"
            << templ.cols() << ") is larger than live image ("
            << live.rows() << "x" << live.cols() << ")";
        JIHAD_THROW_OR_TRAP(SceneMatcherError(oss.str()));
    }
    if (templ.size() == 0 || live.size() == 0) {
        JIHAD_THROW_OR_TRAP(SceneMatcherError(
            "slide_template: template or live image is empty"));
    }

    const Eigen::Index centre_y = (live.rows() - templ.rows()) / 2;
    const Eigen::Index centre_x = (live.cols() - templ.cols()) / 2;
    const Eigen::Index max_top_left_y = live.rows() - templ.rows();
    const Eigen::Index max_top_left_x = live.cols() - templ.cols();

    TemplateMatchResult result;
    bool any_valid = false;
    for (int dy = -search_window_pixels;
         dy <= search_window_pixels; ++dy) {
        const Eigen::Index top_left_y = centre_y + dy;
        if (top_left_y < 0 || top_left_y > max_top_left_y) {
            continue;
        }
        for (int dx = -search_window_pixels;
             dx <= search_window_pixels; ++dx) {
            const Eigen::Index top_left_x = centre_x + dx;
            if (top_left_x < 0 || top_left_x > max_top_left_x) {
                continue;
            }

            const Scalar ncc = normalised_cross_correlation(
                live.block(top_left_y, top_left_x,
                           templ.rows(), templ.cols()),
                templ);

            if (!any_valid || ncc > result.best_ncc) {
                result.runner_up_ncc = any_valid
                    ? result.best_ncc
                    : Scalar(-1.0);
                result.best_ncc = ncc;
                result.best_offset_x = dx;
                result.best_offset_y = dy;
                any_valid = true;
            } else if (ncc > result.runner_up_ncc) {
                result.runner_up_ncc = ncc;
            }
        }
    }
    return result;
}

// ---------------------------------------------------------------------------
// match_scene
//
// Pipeline order chosen to match the spec § 11.6.3 — validate the
// spec first (any structural error is the caller's bug and must
// surface immediately), then short-circuit on empty database
// BEFORE the live-image validation so a caller that intentionally
// passes an empty database (e.g. database not yet loaded at boot)
// gets a clean `EmptyDatabase` verdict instead of an exception.
//
// Best / runner-up tracking
// -------------------------
// We collapse the multi-scale sweep per template (taking the best
// NCC across {0.9, 1.0, 1.1}) BEFORE comparing against the running
// best across templates.  This is the right call because:
//
//   * The cross-template runner-up is what the
//     `MultipleStrongMatches` verdict cares about (repetitive
//     terrain mapped to two distinct database entries).
//
//   * If we let multi-scale variants of the SAME template compete
//     for the runner-up slot we would routinely fire
//     `MultipleStrongMatches` on a perfectly clean match — any
//     reasonable resample at ± 10 % scale will produce an NCC
//     within 0.05 of the s = 1.0 peak on smooth terrain, which is
//     a false ambiguity signal.
//
// Position-fix conversion
// -----------------------
// The best (template, scale, offset) triple maps to a world
// position via the template's centre coordinate and the inverse of
// its `pixels_per_meter`:
//
//     position_fix.x = template.world_position.x + dx / ppm
//     position_fix.y = template.world_position.y + dy / ppm
//
// A non-positive `pixels_per_meter` (caller bug or default-
// constructed entry) is silently treated as 1.0 to avoid a
// divide-by-zero — the resulting fix is still in metres, just at
// the pixel scale, which is enough for the verdict cascade and the
// position-error reporter to function.
// ---------------------------------------------------------------------------
SceneMatchResult match_scene(
    const SceneMatcherSpec& spec,
    const std::vector<ReferenceTemplate>& database,
    const SceneMatcherQuery& query)
{
    // ---------- STEP 1 — Spec validation. --------------------------------
    validate_scene_matcher_spec(spec);

    // ---------- STEP 2 — Empty-database short circuit. -------------------
    SceneMatchResult result;
    result.verdict = SceneMatchVerdict::EmptyDatabase;
    if (database.empty()) {
        return result;
    }

    // ---------- STEP 3 — Live-image non-empty validation. ----------------
    if (query.live_image.size() == 0) {
        JIHAD_THROW_OR_TRAP(SceneMatcherError(
            "match_scene: query.live_image must be non-empty"));
    }

    // ---------- STEP 4 — Multi-scale sweep. ------------------------------
    const std::vector<Scalar> scales = build_scale_set(spec);

    Scalar overall_best_ncc = -2.0;     // sentinel — any real NCC > -1.
    Scalar overall_runner_up_ncc = -2.0;
    int    best_template_index = -1;
    int    best_offset_x = 0;
    int    best_offset_y = 0;
    Scalar best_scale = 1.0;

    for (std::size_t i = 0; i < database.size(); ++i) {
        const ReferenceTemplate& tmpl = database[i];
        if (tmpl.image.size() == 0) {
            continue;
        }
        const Eigen::Index tmpl_min_dim =
            std::min(tmpl.image.rows(), tmpl.image.cols());
        const Eigen::Index tmpl_max_dim =
            std::max(tmpl.image.rows(), tmpl.image.cols());
        if (tmpl_min_dim < spec.min_template_size_pixels ||
            tmpl_max_dim > spec.max_template_size_pixels) {
            continue;
        }

        Scalar this_tmpl_best_ncc = -2.0;
        int    this_tmpl_offset_x = 0;
        int    this_tmpl_offset_y = 0;
        Scalar this_tmpl_best_scale = 1.0;

        for (const Scalar s : scales) {
            Eigen::MatrixXd scaled = (s == 1.0)
                ? tmpl.image
                : resample_image(tmpl.image, s);

            if (scaled.rows() > query.live_image.rows() ||
                scaled.cols() > query.live_image.cols()) {
                continue;
            }
            if (scaled.size() == 0) {
                continue;
            }

            const TemplateMatchResult tm = slide_template(
                query.live_image, scaled, spec.search_window_pixels);

            if (tm.best_ncc > this_tmpl_best_ncc) {
                this_tmpl_best_ncc = tm.best_ncc;
                this_tmpl_offset_x = tm.best_offset_x;
                this_tmpl_offset_y = tm.best_offset_y;
                this_tmpl_best_scale = s;
            }
        }

        if (this_tmpl_best_ncc <= -1.5) {
            continue;  // every scale was filtered out by fit check.
        }

        if (this_tmpl_best_ncc > overall_best_ncc) {
            overall_runner_up_ncc = overall_best_ncc;
            overall_best_ncc = this_tmpl_best_ncc;
            best_template_index = static_cast<int>(i);
            best_offset_x = this_tmpl_offset_x;
            best_offset_y = this_tmpl_offset_y;
            best_scale = this_tmpl_best_scale;
        } else if (this_tmpl_best_ncc > overall_runner_up_ncc) {
            overall_runner_up_ncc = this_tmpl_best_ncc;
        }
    }

    if (best_template_index < 0) {
        // No template was usable (every entry filtered by size guard
        // or empty image).  Treat as EmptyDatabase — same semantics
        // for the caller as if the database vector were itself empty.
        return result;
    }

    // ---------- STEP 5 — World-frame position fix. -----------------------
    const ReferenceTemplate& best_tmpl = database[best_template_index];
    const Scalar ppm = (best_tmpl.pixels_per_meter > 0.0)
        ? best_tmpl.pixels_per_meter
        : Scalar(1.0);
    result.position_fix_m.x() = best_tmpl.world_position_m.x() +
                                 static_cast<Scalar>(best_offset_x) / ppm;
    result.position_fix_m.y() = best_tmpl.world_position_m.y() +
                                 static_cast<Scalar>(best_offset_y) / ppm;

    result.peak_correlation = overall_best_ncc;
    result.runner_up_correlation =
        std::max(Scalar(0), overall_runner_up_ncc);
    result.best_template_index = best_template_index;
    result.best_scale = best_scale;

    // ---------- STEP 6 — Verdict cascade. --------------------------------
    // Order: NoFix → MultipleStrongMatches → OutOfSearchWindow → Fix.
    //
    // The "edge of search window" check uses |offset| >= W - 1 so
    // that a peak landing on either of the two outermost columns of
    // the scan grid is flagged.  When W == 0 (single-position scan)
    // the edge check is suppressed — there is no meaningful "edge"
    // when the entire scan is a single sample.
    if (overall_best_ncc < spec.correlation_threshold) {
        result.verdict = SceneMatchVerdict::NoFix;
    } else if (overall_runner_up_ncc >= spec.correlation_threshold &&
               (overall_best_ncc - overall_runner_up_ncc) < 0.05) {
        result.verdict = SceneMatchVerdict::MultipleStrongMatches;
    } else if (spec.search_window_pixels > 0 &&
               (std::abs(best_offset_x) >=
                    spec.search_window_pixels - 1 ||
                std::abs(best_offset_y) >=
                    spec.search_window_pixels - 1)) {
        result.verdict = SceneMatchVerdict::OutOfSearchWindow;
    } else {
        result.verdict = SceneMatchVerdict::Fix;
    }

    // ---------- STEP 7 — Heuristic 1-σ position-error estimate. ----------
    // Higher peak NCC ⇒ tighter error.  The `max(1, ncc · 5)`
    // denominator floors the divisor at 1 so the reported error
    // never grows above `grid_size_m` even when NCC dips below the
    // calibration sweet spot.
    result.position_error_estimate_m =
        spec.grid_size_m /
        std::max(Scalar(1), overall_best_ncc * Scalar(5));

    return result;
}

}  // namespace jihad::gnc
