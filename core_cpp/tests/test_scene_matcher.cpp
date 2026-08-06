// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_scene_matcher.cpp — Unit tests for the DSMAC-
// like scene-matching primitive (J-R11.6.3).
//
// Covers the three SR levels:
//
//   * NCC primitive  (identity / inverted / uncorrelated)
//   * slide_template (deterministic best-offset on a synthetic
//                     terrain image, with and without additive
//                     Gaussian noise)
//   * match_scene    (full verdict cascade: Fix / NoFix /
//                     EmptyDatabase / OutOfSearchWindow, plus
//                     world-frame position fix + heuristic error
//                     reporter)
//   * Validation     (size-mismatch throw)
//
// References: Henkel (1982); DMA (1992); Lewis (1995); Wolberg
// (1990) — see the header for full citations.
//
// @req SR-DSN-DSMAC-001 @req SR-DSN-DSMAC-002 @req SR-DSN-DSMAC-003

#include "jihad/gnc/scene_matcher.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

#include <cmath>
#include <random>
#include <vector>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// ---------------------------------------------------------------------------
// make_terrain_with_feature — deterministic synthetic terrain patch
// with a unique bright Gaussian feature at (feature_x, feature_y).
//
// feature_x is the COLUMN index (j) and feature_y is the ROW index
// (i) so a call site reading "feature at column 40, row 32" matches
// the natural left-to-right, top-to-bottom image layout used by all
// the offset / verdict tests below.
//
// Three components combine additively:
//   * Smooth diagonal gradient 0.5·(i + j) for spatial coherence.
//   * Low-amplitude sinusoid 30·sin(0.1·i + 0.07·j) for background
//     texture (gives the NCC variance term something to bite on).
//   * High-amplitude Gaussian feature centred on (feature_x,
//     feature_y) with peak 200 and Gaussian width sqrt(8) ≈ 2.83
//     pixels.  The feature is what `slide_template` locks onto.
// ---------------------------------------------------------------------------
Eigen::MatrixXd make_terrain_with_feature(int rows, int cols,
                                          int feature_x, int feature_y,
                                          double feature_intensity = 200.0,
                                          double background_amp = 30.0)
{
    Eigen::MatrixXd img(rows, cols);
    for (int i = 0; i < rows; ++i) {
        for (int j = 0; j < cols; ++j) {
            const double dx = static_cast<double>(j) - feature_x;
            const double dy = static_cast<double>(i) - feature_y;
            const double r2 = dx * dx + dy * dy;
            const double gradient = 0.5 * (i + j);
            img(i, j) = gradient
                      + background_amp *
                            std::sin(i * 0.1 + j * 0.07)
                      + feature_intensity *
                            std::exp(-r2 / 8.0);
        }
    }
    return img;
}

}  // namespace

// ===========================================================================
// NCC primitive (tests 1–3)
// ===========================================================================

// Test 1 — NCC of an image with itself is exactly +1.
//
// For a = b the formula collapses to
//     NCC = Σ(a−ā)² / √(Σ(a−ā)²·Σ(a−ā)²) = 1.
// Floating-point round-off in the mean / variance accumulators bounds
// the residual at < 1 ULP × N; 1e-12 is comfortably above that for an
// 8x8 = 64-sample image.
TEST(SceneMatcher, NccIdentityIsOne)
{
    const Eigen::MatrixXd img = make_terrain_with_feature(8, 8, 4, 4);
    const Scalar ncc = normalised_cross_correlation(img, img);
    EXPECT_NEAR(ncc, 1.0, 1e-12);
}

// Test 2 — NCC of an image and (max − image) is exactly −1.
//
// b = max − a ⇒ b̄ = max − ā ⇒ (b − b̄) = −(a − ā), so
//     numerator   = Σ(a−ā)·−(a−ā) = −Σ(a−ā)²
//     denominator = √(Σ(a−ā)² · Σ(a−ā)²) = Σ(a−ā)²
//     NCC         = −1.
// The constant offset (max) is absorbed by the mean subtraction; the
// negative slope (−1) flips the sign of the correlation.  1e-9
// tolerance allows for max() round-off and the squared sum.
TEST(SceneMatcher, NccInvertedIsMinusOne)
{
    const Eigen::MatrixXd img = make_terrain_with_feature(8, 8, 4, 4);
    const double max_val = img.maxCoeff();
    const Eigen::MatrixXd inverted =
        Eigen::MatrixXd::Constant(8, 8, max_val) - img;
    const Scalar ncc = normalised_cross_correlation(img, inverted);
    EXPECT_NEAR(ncc, -1.0, 1e-9);
}

// Test 3 — Two independently seeded uniform-random matrices should
// have NCC near zero.
//
// For N = 16x16 = 256 samples the sampling standard deviation of an
// NCC computed on truly uncorrelated data is ≈ 1/√(N − 1) ≈ 0.0626,
// so |NCC| < 0.3 corresponds to a ~ 4.8-sigma envelope — comfortably
// non-vacuous and stable across compiler RNG implementations.
TEST(SceneMatcher, NccUncorrelatedNearZero)
{
    std::mt19937 g1(42);
    std::mt19937 g2(123);
    std::uniform_real_distribution<double> dist(0.0, 1.0);

    Eigen::MatrixXd a(16, 16);
    Eigen::MatrixXd b(16, 16);
    for (int i = 0; i < 16; ++i) {
        for (int j = 0; j < 16; ++j) {
            a(i, j) = dist(g1);
            b(i, j) = dist(g2);
        }
    }
    const Scalar ncc = normalised_cross_correlation(a, b);
    EXPECT_LT(std::abs(ncc), 0.3);
}

// ===========================================================================
// slide_template (tests 4–5)
// ===========================================================================

// Test 4 — A template that IS the central 16x16 block of the live
// image should be located at offset (0, 0).
//
// In the centred-placement convention used by slide_template, offset
// (0, 0) corresponds to top_left = ((64 − 16) / 2, (64 − 16) / 2) =
// (24, 24), which is exactly where the template was extracted from.
// The NCC at that offset is mathematically 1, dropping monotonically
// as the template slides off the feature; the integer-pixel grid
// thus locks onto (0, 0) with no ambiguity.
TEST(SceneMatcher, SlideTemplateFindsItself)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ = live.block(24, 24, 16, 16);
    const TemplateMatchResult tm = slide_template(live, templ, 16);
    EXPECT_LE(std::abs(tm.best_offset_x), 1);
    EXPECT_LE(std::abs(tm.best_offset_y), 1);
    EXPECT_GT(tm.best_ncc, 0.99);
}

// Test 5 — Adding sigma = 5 Gaussian noise to the live image should
// degrade the peak NCC but leave the best offset within ±2 pixels of
// the true location.
//
// With feature intensity 200 and noise sigma 5 the per-pixel SNR is
// ~40 inside the feature core, so the correlation surface is still
// strongly dominated by the feature peak.  The ±2-pixel tolerance
// matches typical DSMAC II tracking residuals reported in DMA 1992
// for moderately noisy reference patches.
TEST(SceneMatcher, SlideTemplateNoiseRobust)
{
    Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ = live.block(24, 24, 16, 16);

    std::mt19937 gen(2026);
    std::normal_distribution<double> noise(0.0, 5.0);
    for (int i = 0; i < live.rows(); ++i) {
        for (int j = 0; j < live.cols(); ++j) {
            live(i, j) += noise(gen);
        }
    }
    const TemplateMatchResult tm = slide_template(live, templ, 16);
    EXPECT_LE(std::abs(tm.best_offset_x), 2);
    EXPECT_LE(std::abs(tm.best_offset_y), 2);
}

// ===========================================================================
// match_scene — verdict cascade (tests 6–9)
// ===========================================================================

// Test 6 — A template extracted from the live image at the exact
// position the matcher will search returns verdict = Fix with peak
// NCC > 0.95.
//
// 24x24 template (above the default 16-pixel size floor), single
// entry in the database centred at world (0, 0), multi-scale enabled
// so the 0.9 / 1.0 / 1.1 sweep also runs — the s = 1.0 trial is the
// perfect match and dominates the per-template best.  No other
// templates ⇒ runner-up = 0 ⇒ MultipleStrongMatches cannot fire.
TEST(SceneMatcher, FixOnPerfectMatch)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ_img = live.block(20, 20, 24, 24);

    SceneMatcherSpec spec;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image = templ_img;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    SceneMatcherQuery q;
    q.live_image = live;
    q.expected_position_m = Eigen::Vector2d::Zero();
    q.expected_pixels_per_meter = 1.0;

    const SceneMatchResult r = match_scene(spec, db, q);
    EXPECT_EQ(r.verdict, SceneMatchVerdict::Fix);
    EXPECT_GT(r.peak_correlation, 0.95);
}

// Test 7 — A template that is uncorrelated with the live image
// (uniform random patch vs structured terrain) must give peak NCC
// below the 0.7 default threshold and therefore verdict = NoFix.
//
// For a 24x24 = 576-sample template against a 64x64 live with
// 33x33 = 1089 scan positions per scale × 3 scales = 3267 trials,
// the maximum NCC under the uncorrelated null hypothesis sits at
// ≈ 4 / √576 ≈ 0.17 — far below 0.7 — so the test is robust to
// minor RNG variation across toolchains.
TEST(SceneMatcher, NoFixOnDifferentScene)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);

    Eigen::MatrixXd templ_img(24, 24);
    std::mt19937 gen(0xC0DEC0DEu);
    std::uniform_real_distribution<double> dist(-50.0, 50.0);
    for (int i = 0; i < 24; ++i) {
        for (int j = 0; j < 24; ++j) {
            templ_img(i, j) = dist(gen);
        }
    }

    const SceneMatcherSpec spec;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image = templ_img;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    SceneMatcherQuery q;
    q.live_image = live;
    q.expected_position_m = Eigen::Vector2d::Zero();
    q.expected_pixels_per_meter = 1.0;

    const SceneMatchResult r = match_scene(spec, db, q);
    EXPECT_EQ(r.verdict, SceneMatchVerdict::NoFix);
    EXPECT_LT(r.peak_correlation, spec.correlation_threshold);
}

// Test 8 — An empty database returns verdict = EmptyDatabase
// regardless of the (otherwise valid) query.
TEST(SceneMatcher, EmptyDatabaseReturnsEmptyVerdict)
{
    const SceneMatcherSpec spec;
    const std::vector<ReferenceTemplate> db;
    SceneMatcherQuery q;
    q.live_image = Eigen::MatrixXd::Zero(32, 32);
    q.expected_position_m = Eigen::Vector2d::Zero();
    q.expected_pixels_per_meter = 1.0;

    const SceneMatchResult r = match_scene(spec, db, q);
    EXPECT_EQ(r.verdict, SceneMatchVerdict::EmptyDatabase);
}

// Test 9 — A feature located exactly at the edge of the search
// window (offset 8 columns from centre, search_window = 8 pixels)
// produces verdict = OutOfSearchWindow.
//
// The template is the 16x16 patch centred on the feature in the
// live image, so at offset (dx = 8, dy = 0) the slid template
// aligns perfectly with the feature and NCC = 1.  The verdict
// cascade orders: NCC ≥ threshold (Fix-eligible) → only one
// template (no MultipleStrongMatches) → |best_offset_x| (= 8) ≥
// search_window − 1 (= 7) ⇒ OutOfSearchWindow.
TEST(SceneMatcher, OutOfSearchWindowDetected)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 40, 32);
    const Eigen::MatrixXd templ_img = live.block(24, 32, 16, 16);

    SceneMatcherSpec spec;
    spec.search_window_pixels = 8;

    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image = templ_img;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    SceneMatcherQuery q;
    q.live_image = live;
    q.expected_position_m = Eigen::Vector2d::Zero();
    q.expected_pixels_per_meter = 1.0;

    const SceneMatchResult r = match_scene(spec, db, q);
    EXPECT_EQ(r.verdict, SceneMatchVerdict::OutOfSearchWindow);
}

// ===========================================================================
// match_scene — position-fix reporter (tests 10–11)
// ===========================================================================

// Test 10 — A template centred at world (100, 200) and matched at
// offset (0, 0) produces position_fix_m == (100, 200) within the
// grid-size tolerance.
//
// The world-position conversion in match_scene is
//     position_fix = template.world_position + offset / ppm
// so a (0, 0) offset returns the template's centre coordinate
// exactly (modulo the grid_size_m quantisation reported as the
// error estimate, which is a separate output field).
TEST(SceneMatcher, PositionFixComputed)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ_img = live.block(20, 20, 24, 24);

    SceneMatcherSpec spec;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image = templ_img;
        t.world_position_m = Eigen::Vector2d(100.0, 200.0);
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    SceneMatcherQuery q;
    q.live_image = live;
    q.expected_position_m = Eigen::Vector2d(100.0, 200.0);
    q.expected_pixels_per_meter = 1.0;

    const SceneMatchResult r = match_scene(spec, db, q);
    EXPECT_EQ(r.verdict, SceneMatchVerdict::Fix);
    EXPECT_NEAR(r.position_fix_m.x(), 100.0, spec.grid_size_m);
    EXPECT_NEAR(r.position_fix_m.y(), 200.0, spec.grid_size_m);
}

// Test 11 — Higher peak NCC ⇒ smaller position_error_estimate_m.
//
// Scenario A: live = clean terrain ⇒ peak NCC ≈ 1.0 ⇒
//             error ≈ grid_size_m / 5 = 10 m.
// Scenario B: live = clean + sigma 30 Gaussian noise ⇒ peak NCC
//             drops to roughly 0.80–0.90 ⇒ error ≈ grid_size_m /
//             (peak·5) > 10 m.
// Both peaks must remain strictly below 1.0 for the noisy case
// (which is guaranteed by the additive noise) for the error
// inequality to be strict.
TEST(SceneMatcher, PositionErrorEstimateScales)
{
    const Eigen::MatrixXd live_clean =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ_img = live_clean.block(20, 20, 24, 24);

    SceneMatcherSpec spec;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image = templ_img;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }

    SceneMatcherQuery q_clean;
    q_clean.live_image = live_clean;
    q_clean.expected_position_m = Eigen::Vector2d::Zero();
    q_clean.expected_pixels_per_meter = 1.0;
    const SceneMatchResult r_clean = match_scene(spec, db, q_clean);

    Eigen::MatrixXd live_noisy = live_clean;
    std::mt19937 gen(0xABCDu);
    std::normal_distribution<double> noise(0.0, 30.0);
    for (int i = 0; i < live_noisy.rows(); ++i) {
        for (int j = 0; j < live_noisy.cols(); ++j) {
            live_noisy(i, j) += noise(gen);
        }
    }
    SceneMatcherQuery q_noisy;
    q_noisy.live_image = live_noisy;
    q_noisy.expected_position_m = Eigen::Vector2d::Zero();
    q_noisy.expected_pixels_per_meter = 1.0;
    const SceneMatchResult r_noisy = match_scene(spec, db, q_noisy);

    EXPECT_GT(r_clean.peak_correlation, r_noisy.peak_correlation);
    EXPECT_LT(r_clean.position_error_estimate_m,
              r_noisy.position_error_estimate_m);
}

// ===========================================================================
// Validation (test 12)
// ===========================================================================

// Test 12 — Mismatched input dimensions to NCC throw
// SceneMatcherError.
TEST(SceneMatcher, NccThrowsOnSizeMismatch)
{
    const Eigen::MatrixXd a = Eigen::MatrixXd::Zero(4, 4);
    const Eigen::MatrixXd b = Eigen::MatrixXd::Zero(5, 5);
    EXPECT_THROW(normalised_cross_correlation(a, b),
                 SceneMatcherError);
}
