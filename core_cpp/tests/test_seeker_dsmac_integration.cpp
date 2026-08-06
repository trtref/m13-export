// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_seeker_dsmac_integration.cpp
//
// J-R11.6.4 — SeekerModel × DSMAC (scene_matcher) integration tests.
//
// Covers the wiring between `SeekerModel::measure()` and
// `match_scene` (`jihad/gnc/scene_matcher.hpp`) added in J-R11.6.4:
//
//   T1: enable_dsmac == false (default) — measurement is bit-identical
//       to the pre-J-R11.6.4 behaviour.  Regression guard for the
//       12-month-old SR-SEE-001..004 contract.
//   T2: enable_dsmac == true with empty `current_image` — DSMAC
//       short-circuits, has_position_fix stays false, the standard
//       angle-tracking path still locks normally.
//   T3: enable_dsmac == true with empty scene database — DSMAC
//       short-circuits, has_position_fix stays false, no crash, the
//       angle-tracking path is unaffected.
//   T4: enable_dsmac == true with a known synthetic patch matching a
//       known template at known offset — has_position_fix becomes
//       true, position_fix_world is within 50 m of truth.
//   T5: enable_dsmac == true with an uncorrelated (random) live
//       image — peak NCC stays below dsmac_min_correlation,
//       has_position_fix stays false.
//   T6: Determinism — running the same input twice produces a
//       bit-identical `dsmac_correlation`.
//
// References:
//   * Henkel, J.C., "DSMAC", Proc. SPIE 358, 1982 — the canonical
//     DSMAC paper this integration consumes.
//   * DMA, "DSMAC II/III: Scene Matching Cruise Missile Update",
//     AIAA-92-1064, 1992 — the second-generation matcher pipeline.
//   * Zarchan, "Tactical and Strategic Missile Guidance", 6th ed.,
//     ch. 16 — the SeekerModel contract.
//
// @req SR-SEE-DSMAC-001  — DAL B
// @req SR-DSN-DSMAC-001 @req SR-DSN-DSMAC-002 @req SR-DSN-DSMAC-003

#include "jihad/gnc/scene_matcher.hpp"
#include "jihad/gnc/seeker_model.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

#include <cmath>
#include <random>
#include <vector>

using jihad::Scalar;
using jihad::gnc::NavState;
using jihad::gnc::ReferenceTemplate;
using jihad::gnc::SceneMatcherSpec;
using jihad::gnc::SeekerInputs;
using jihad::gnc::SeekerKind;
using jihad::gnc::SeekerMeasurement;
using jihad::gnc::SeekerModel;
using jihad::gnc::SeekerSpec;
using jihad::gnc::TargetState;

namespace {

constexpr Scalar kPI = 3.14159265358979323846;

// ---------------------------------------------------------------------------
// make_terrain_with_feature — same recipe as test_scene_matcher.cpp.
// Deterministic synthetic terrain patch with a unique bright Gaussian
// feature at (feature_x, feature_y).  Reproduced here (rather than
// shared via a helper header) so the DSMAC integration tests stay
// self-contained — they fail in isolation if the upstream patch
// recipe ever drifts, which would otherwise mask a real integration
// regression.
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

// Common Optical seeker spec — large FOV, deterministic noise off,
// passive radiometric SNR law.  Mirrors the helper used in
// test_seeker_model.cpp.
SeekerSpec optical_spec()
{
    SeekerSpec s;
    s.kind                = SeekerKind::Optical;
    s.fov_half_angle_rad  = 30.0 * kPI / 180.0;
    s.snr_threshold_db    = 5.0;
    s.snr_saturation_db   = 25.0;
    s.reference_range_m   = 1000.0;
    s.nominal_snr_db      = 20.0;
    s.range_snr_exponent  = 2.0;
    s.arw_sigma_rad       = 0.0;
    s.bias_sigma_rad      = 0.0;
    return s;
}

SeekerInputs nominal_inputs(Scalar range_m)
{
    SeekerInputs in;
    in.vehicle.pos_ned[0] = 0.0;
    in.vehicle.pos_ned[1] = 0.0;
    in.vehicle.pos_ned[2] = 0.0;
    in.vehicle.vel_ned[0] = 100.0;
    in.vehicle.vel_ned[1] = 0.0;
    in.vehicle.vel_ned[2] = 0.0;
    in.vehicle.quat[0] = 1.0;
    in.vehicle.quat[1] = 0.0;
    in.vehicle.quat[2] = 0.0;
    in.vehicle.quat[3] = 0.0;

    in.target.pos_ned_launch[0] = range_m;
    in.target.pos_ned_launch[1] = 0.0;
    in.target.pos_ned_launch[2] = 0.0;
    in.target.has_pos_ned_launch = true;

    in.sun_zenith_rad = 0.5;       // sun high → daylight gate OK
    return in;
}

}  // namespace

// ===========================================================================
// T1 — Backward compatibility (enable_dsmac = false)
// ===========================================================================
//
// With `enable_dsmac == false` (the default after this session) and
// an empty scene database, `measure()` must produce the same
// measurement as the pre-J-R11.6.4 implementation: locked = true,
// has_position_fix = false, and all DSMAC outputs at their zero
// defaults.  This is the hard regression contract for the SR-SEE
// requirements that pre-date this session.
TEST(SeekerDsmac, DefaultIsBackwardCompatible)
{
    SeekerModel seeker;
    const SeekerSpec spec = optical_spec();    // enable_dsmac defaults to false.
    const SeekerInputs in = nominal_inputs(500.0);

    const SeekerMeasurement m = seeker.measure(spec, in);

    EXPECT_TRUE(m.locked);
    EXPECT_FALSE(m.has_position_fix);
    EXPECT_DOUBLE_EQ(m.dsmac_correlation, 0.0);
    EXPECT_DOUBLE_EQ(m.dsmac_position_error_estimate_m, 0.0);
    EXPECT_DOUBLE_EQ(m.position_fix_world.x(), 0.0);
    EXPECT_DOUBLE_EQ(m.position_fix_world.y(), 0.0);
    EXPECT_DOUBLE_EQ(m.position_fix_world.z(), 0.0);
}

// ===========================================================================
// T2 — DSMAC enabled but no current_image supplied
// ===========================================================================
//
// The seeker user has opted into DSMAC and pre-loaded a scene
// database, but the live frame is unavailable (pre-acquisition,
// shutter blanking, etc.).  The DSMAC branch must short-circuit
// without crashing, has_position_fix must stay false, and the
// standard angle-tracking path must still lock normally — the
// missile cannot lose its lock just because a DSMAC frame was
// missed.
TEST(SeekerDsmac, EnabledWithEmptyImageSkipsDsmacButStillLocks)
{
    SeekerModel seeker;
    SeekerSpec spec = optical_spec();
    spec.enable_dsmac = true;

    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image            = make_terrain_with_feature(24, 24, 12, 12);
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    seeker.load_scene_database(db);
    EXPECT_EQ(seeker.scene_database_size(), 1u);

    SeekerInputs in = nominal_inputs(500.0);
    // current_image left default-constructed (empty).

    const SeekerMeasurement m = seeker.measure(spec, in);

    EXPECT_TRUE(m.locked);
    EXPECT_FALSE(m.has_position_fix);
    EXPECT_DOUBLE_EQ(m.dsmac_correlation, 0.0);
}

// ===========================================================================
// T3 — DSMAC enabled but no scene database loaded
// ===========================================================================
//
// `enable_dsmac == true` plus a non-empty `current_image` but no
// `load_scene_database` call (database empty at boot / route preload
// failure).  Must short-circuit cleanly: has_position_fix stays
// false, no crash, angle-tracking still locks.
TEST(SeekerDsmac, EnabledWithEmptyDatabaseSkipsDsmac)
{
    SeekerModel seeker;
    SeekerSpec spec = optical_spec();
    spec.enable_dsmac = true;
    EXPECT_EQ(seeker.scene_database_size(), 0u);

    SeekerInputs in = nominal_inputs(500.0);
    in.current_image = make_terrain_with_feature(64, 64, 32, 32);

    const SeekerMeasurement m = seeker.measure(spec, in);

    EXPECT_TRUE(m.locked);
    EXPECT_FALSE(m.has_position_fix);
    EXPECT_DOUBLE_EQ(m.dsmac_correlation, 0.0);
}

// ===========================================================================
// T4 — Synthetic patch matches a known template → position fix
// ===========================================================================
//
// The live image contains a feature at (column 32, row 32) and the
// reference template is the 24×24 patch centred on that feature.
// The matcher locates the perfect match at offset (0, 0) of the
// centred placement; with the template's `world_position_m` at
// (100, 200) the recovered fix is (100, 200) within `grid_size_m`
// (50 m default).  The peak NCC sits at ≈ 1.0, comfortably above the
// 0.6 default `dsmac_min_correlation`.
TEST(SeekerDsmac, PerfectMatchProducesPositionFix)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ = live.block(20, 20, 24, 24);

    SeekerModel seeker;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image            = templ;
        t.world_position_m = Eigen::Vector2d(100.0, 200.0);
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    seeker.load_scene_database(std::move(db));

    SeekerSpec spec = optical_spec();
    spec.enable_dsmac           = true;
    spec.dsmac_search_window_px = 8;
    spec.dsmac_min_correlation  = 0.6;

    SeekerInputs in = nominal_inputs(500.0);
    in.current_image          = live;
    in.current_image_ppm      = 1.0;
    in.expected_position_m    << 100.0, 200.0;

    const SeekerMeasurement m = seeker.measure(spec, in);

    EXPECT_TRUE(m.locked);
    EXPECT_TRUE(m.has_position_fix);
    EXPECT_GT(m.dsmac_correlation, 0.95);
    EXPECT_NEAR(m.position_fix_world.x(), 100.0, 50.0);
    EXPECT_NEAR(m.position_fix_world.y(), 200.0, 50.0);
    EXPECT_DOUBLE_EQ(m.position_fix_world.z(), 0.0);
    EXPECT_GT(m.dsmac_position_error_estimate_m, 0.0);
}

// ===========================================================================
// T5 — Noisy / uncorrelated image → no fix
// ===========================================================================
//
// The reference template is the same structured 24×24 patch, but
// the live image is uncorrelated uniform random noise.  Peak NCC
// must stay well below the 0.6 threshold (≈ 4/√576 ≈ 0.17 under the
// uncorrelated null hypothesis with 33² × 3-scale = 3267 trials)
// and `has_position_fix` must therefore stay false.
TEST(SeekerDsmac, UncorrelatedImageReportsNoFix)
{
    const Eigen::MatrixXd templ =
        make_terrain_with_feature(24, 24, 12, 12);

    Eigen::MatrixXd live(64, 64);
    std::mt19937 gen(0xC0FFEEu);
    std::uniform_real_distribution<double> dist(-50.0, 50.0);
    for (int i = 0; i < live.rows(); ++i) {
        for (int j = 0; j < live.cols(); ++j) {
            live(i, j) = dist(gen);
        }
    }

    SeekerModel seeker;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image            = templ;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    seeker.load_scene_database(std::move(db));

    SeekerSpec spec = optical_spec();
    spec.enable_dsmac          = true;
    spec.dsmac_min_correlation = 0.6;

    SeekerInputs in = nominal_inputs(500.0);
    in.current_image     = live;
    in.current_image_ppm = 1.0;

    const SeekerMeasurement m = seeker.measure(spec, in);

    EXPECT_TRUE(m.locked);
    EXPECT_FALSE(m.has_position_fix);
    EXPECT_LT(m.dsmac_correlation, spec.dsmac_min_correlation);
}

// ===========================================================================
// T6 — Determinism (same inputs → same dsmac_correlation, bit-identical)
// ===========================================================================
//
// The integration is required to be bit-deterministic under the
// JIHAD FP determinism flags (-ffp-contract=off etc.).  Two calls
// with byte-identical inputs must produce byte-identical DSMAC
// outputs.  Uses EXPECT_EQ (not _NEAR) to catch any non-reproducible
// reduction order or RNG seeding bug in the matcher.
TEST(SeekerDsmac, DeterministicAcrossRepeatedCalls)
{
    const Eigen::MatrixXd live =
        make_terrain_with_feature(64, 64, 32, 32);
    const Eigen::MatrixXd templ = live.block(20, 20, 24, 24);

    SeekerModel seeker;
    std::vector<ReferenceTemplate> db;
    {
        ReferenceTemplate t;
        t.image            = templ;
        t.world_position_m = Eigen::Vector2d::Zero();
        t.pixels_per_meter = 1.0;
        db.push_back(t);
    }
    seeker.load_scene_database(std::move(db));

    SeekerSpec spec = optical_spec();
    spec.enable_dsmac           = true;
    spec.dsmac_search_window_px = 8;
    spec.dsmac_min_correlation  = 0.6;

    SeekerInputs in = nominal_inputs(500.0);
    in.current_image     = live;
    in.current_image_ppm = 1.0;

    const SeekerMeasurement m1 = seeker.measure(spec, in);
    const SeekerMeasurement m2 = seeker.measure(spec, in);

    EXPECT_EQ(m1.has_position_fix, m2.has_position_fix);
    EXPECT_EQ(m1.dsmac_correlation, m2.dsmac_correlation);
    EXPECT_EQ(m1.dsmac_position_error_estimate_m,
              m2.dsmac_position_error_estimate_m);
    EXPECT_EQ(m1.position_fix_world.x(), m2.position_fix_world.x());
    EXPECT_EQ(m1.position_fix_world.y(), m2.position_fix_world.y());
}
