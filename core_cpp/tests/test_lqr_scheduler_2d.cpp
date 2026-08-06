/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::LqrScheduler2D.
//
// Mirrors test_lqr_scheduler.cpp (16 cases for the 1-D Mach-only
// scheduler) and adds 2-D-specific coverage: per-axis duplicate /
// unsorted rejection, row-major self-consistency, bilinear at the
// four corners + center, edge clamping on BOTH axes, the noexcept
// factory variants, and the Rule #12 adversarial fixtures the spec
// pins to this surface.
//
// Coverage:
//   * Constructor validation (both axes + anchor list).
//   * Single-point / single-axis degenerate schedules.
//   * Bilinear interpolation at the 4 corners + center.
//   * Edge clamping (low / high on both Mach and altitude).
//   * Exact-match queries on grid lines.
//   * Lipschitz continuity in each axis independently.
//   * Row-major layout preservation (Rule #14).
//   * `try_from_points` noexcept happy path + error mapping.
//   * Adversarial: NaN throws, ±Inf clamps, empty anchors.
//   * Hand-computed bilinear reference.
//
// @req SR-CTL-LQR-SCHED2D-001, SR-CTL-LQR-SCHED2D-002

#include <gtest/gtest.h>

#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <cmath>
#include <limits>
#include <vector>

using jihad::Scalar;
using jihad::gnc::LqrError;
using jihad::gnc::LqrScheduler2D;
using jihad::gnc::LqrSchedule2DError;
using jihad::gnc::LqrSchedule2DPoint;

namespace {

// Build a single anchor with mach + altitude metadata + a constant K
// matrix filled with `k_value` (so a test can read K(0,0) as a proxy
// for the whole matrix). Default shape 3 × 6 matches the LQR
// attitude regulator used by the J-GS plan.
LqrSchedule2DPoint mk_anchor(Scalar mach,
                              Scalar altitude_m,
                              Scalar k_value,
                              int rows = 3,
                              int cols = 6) {
    LqrSchedule2DPoint p;
    p.mach = mach;
    p.altitude_m = altitude_m;
    p.K = Eigen::MatrixXd::Constant(rows, cols, k_value);
    return p;
}

// Build a row-major grid where the K value at cell (i_mach, i_alt)
// is `k_base + 100*i_mach + i_alt` — gives every anchor a unique
// value so swap / row-vs-column bugs surface immediately.
std::vector<LqrSchedule2DPoint> build_unique_grid(
        const std::vector<Scalar>& mach_axis,
        const std::vector<Scalar>& alt_axis,
        Scalar k_base = 0) {
    std::vector<LqrSchedule2DPoint> anchors;
    anchors.reserve(mach_axis.size() * alt_axis.size());
    for (std::size_t i_mach = 0; i_mach < mach_axis.size(); ++i_mach) {
        for (std::size_t i_alt = 0; i_alt < alt_axis.size(); ++i_alt) {
            const Scalar value = k_base
                + Scalar{100} * static_cast<Scalar>(i_mach)
                + static_cast<Scalar>(i_alt);
            anchors.push_back(mk_anchor(mach_axis[i_mach],
                                         alt_axis[i_alt],
                                         value));
        }
    }
    return anchors;
}

}  // namespace

// ---------------------------------------------------------------------------
// Constructor validation — axes
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, RejectsEmptyMachAxis) {
    EXPECT_THROW(LqrScheduler2D({}, {0.0}, {mk_anchor(0, 0, 1.0)}),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsEmptyAltitudeAxis) {
    EXPECT_THROW(LqrScheduler2D({1.0}, {}, {mk_anchor(1.0, 0, 1.0)}),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsNonFiniteMachAxis) {
    std::vector<Scalar> mach_axis = {1.0, std::nan("")};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(std::nan(""), 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsNonFiniteAltitudeAxis) {
    std::vector<Scalar> mach_axis = {1.0};
    std::vector<Scalar> alt_axis = {0.0, std::numeric_limits<Scalar>::infinity()};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(1.0, std::numeric_limits<Scalar>::infinity(), 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsDuplicateMachAxis) {
    std::vector<Scalar> mach_axis = {1.0, 1.0};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(1.0, 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsDuplicateAltitudeAxis) {
    std::vector<Scalar> mach_axis = {1.0};
    std::vector<Scalar> alt_axis = {0.0, 0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(1.0, 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsUnsortedMachAxis) {
    // The spec says out-of-order axes are REJECTED (not normalised).
    // This documents the choice and locks it as a regression gate.
    std::vector<Scalar> mach_axis = {2.0, 1.0};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(2.0, 0.0, 1.0),
        mk_anchor(1.0, 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsUnsortedAltitudeAxis) {
    std::vector<Scalar> mach_axis = {1.0};
    std::vector<Scalar> alt_axis = {5000.0, 0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 5000.0, 1.0),
        mk_anchor(1.0, 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

// ---------------------------------------------------------------------------
// Constructor validation — anchors
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, RejectsAnchorCountMismatch) {
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0, 5000.0};
    // 3 anchors instead of the 4 the 2 × 2 grid requires.
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(1.0, 5000.0, 2.0),
        mk_anchor(2.0, 0.0, 3.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsKShapeMismatch) {
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0, /*rows=*/3, /*cols=*/6),
        mk_anchor(2.0, 0.0, 2.0, /*rows=*/2, /*cols=*/6),  // wrong shape
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsEmptyKMatrix) {
    std::vector<Scalar> mach_axis = {1.0};
    std::vector<Scalar> alt_axis = {0.0};
    LqrSchedule2DPoint p;
    p.mach = 1.0;
    p.altitude_m = 0.0;
    // K left empty
    std::vector<LqrSchedule2DPoint> anchors = {p};
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsNonFiniteKEntry) {
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(2.0, 0.0, std::nan("")),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsAnchorMachMetadataMismatch) {
    // Row-major position (0, 0) demands anchor.mach == mach_axis[0]
    // == 1.0, but we deliberately stamp it 999.0 to verify the
    // row-major self-consistency check fires (Rule #14 — silent
    // layout drift here would feed the wrong K at runtime).
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(999.0, 0.0, 1.0),  // mach disagrees with axis[0]
        mk_anchor(2.0, 0.0, 2.0),
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

TEST(LqrScheduler2D, RejectsAnchorAltMetadataMismatch) {
    std::vector<Scalar> mach_axis = {1.0};
    std::vector<Scalar> alt_axis = {0.0, 5000.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0, 1.0),
        mk_anchor(1.0, 9999.0, 2.0),  // altitude disagrees with axis[1]
    };
    EXPECT_THROW(LqrScheduler2D(std::move(mach_axis),
                                 std::move(alt_axis),
                                 std::move(anchors)),
                 LqrSchedule2DError);
}

// ---------------------------------------------------------------------------
// Single-point / single-axis schedules
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, SinglePointScheduleSnapsAllQueries) {
    LqrScheduler2D s({1.5}, {0.0}, {mk_anchor(1.5, 0.0, 5.0)});
    EXPECT_EQ(s.gain_at(-10.0, -5000.0)(0, 0), 5.0);
    EXPECT_EQ(s.gain_at(1.5, 0.0)(0, 0), 5.0);
    EXPECT_EQ(s.gain_at(99.0, 99000.0)(0, 0), 5.0);
}

TEST(LqrScheduler2D, SinglePointScheduleFlagsClampedQueries) {
    LqrScheduler2D s({1.5}, {0.0}, {mk_anchor(1.5, 0.0, 5.0)});

    const auto q_low = s.query(0.5, -1000.0);
    EXPECT_TRUE(q_low.clamped_mach_low);
    EXPECT_TRUE(q_low.clamped_alt_low);

    const auto q_high = s.query(3.0, 5000.0);
    EXPECT_TRUE(q_high.clamped_mach_high);
    EXPECT_TRUE(q_high.clamped_alt_high);

    const auto q_exact = s.query(1.5, 0.0);
    EXPECT_FALSE(q_exact.clamped_mach_low);
    EXPECT_FALSE(q_exact.clamped_mach_high);
    EXPECT_FALSE(q_exact.clamped_alt_low);
    EXPECT_FALSE(q_exact.clamped_alt_high);
}

TEST(LqrScheduler2D, SingleMachMultiAltInterpolatesAlongAltOnly) {
    // 1 × 3 grid: Mach axis degenerate, altitude varies linearly.
    LqrScheduler2D s(
        {1.0},
        {0.0, 5000.0, 10000.0},
        {
            mk_anchor(1.0, 0.0, 10.0),
            mk_anchor(1.0, 5000.0, 20.0),
            mk_anchor(1.0, 10000.0, 30.0),
        });
    // Midpoint of the lower altitude bracket.
    EXPECT_NEAR(s.gain_at(1.0, 2500.0)(0, 0), 15.0, 1e-12);
    // Midpoint of the upper altitude bracket.
    EXPECT_NEAR(s.gain_at(1.0, 7500.0)(0, 0), 25.0, 1e-12);
    // Mach query at a different value still snaps to the only column.
    EXPECT_NEAR(s.gain_at(99.0, 2500.0)(0, 0), 15.0, 1e-12);
}

TEST(LqrScheduler2D, MultiMachSingleAltInterpolatesAlongMachOnly) {
    LqrScheduler2D s(
        {1.0, 2.0, 3.0},
        {0.0},
        {
            mk_anchor(1.0, 0.0, 100.0),
            mk_anchor(2.0, 0.0, 200.0),
            mk_anchor(3.0, 0.0, 300.0),
        });
    EXPECT_NEAR(s.gain_at(1.5, 0.0)(0, 0), 150.0, 1e-12);
    EXPECT_NEAR(s.gain_at(2.5, 0.0)(0, 0), 250.0, 1e-12);
    // Altitude clamp doesn't change the Mach interpolation.
    EXPECT_NEAR(s.gain_at(1.5, 99999.0)(0, 0), 150.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Bilinear correctness — 2 × 2 grid
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, BilinearAtCornersRecoversAnchors) {
    // Four corners with hand-picked K values let us spot any
    // swap / row-vs-column bug instantly.
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0, 1000.0};
    std::vector<LqrSchedule2DPoint> anchors = {
        mk_anchor(1.0, 0.0,     10.0),   // (0,0)
        mk_anchor(1.0, 1000.0,  20.0),   // (0,1)
        mk_anchor(2.0, 0.0,     30.0),   // (1,0)
        mk_anchor(2.0, 1000.0,  40.0),   // (1,1)
    };
    LqrScheduler2D s(std::move(mach_axis),
                      std::move(alt_axis),
                      std::move(anchors));
    EXPECT_NEAR(s.gain_at(1.0, 0.0)(0, 0),    10.0, 1e-12);
    EXPECT_NEAR(s.gain_at(1.0, 1000.0)(0, 0), 20.0, 1e-12);
    EXPECT_NEAR(s.gain_at(2.0, 0.0)(0, 0),    30.0, 1e-12);
    EXPECT_NEAR(s.gain_at(2.0, 1000.0)(0, 0), 40.0, 1e-12);
}

TEST(LqrScheduler2D, BilinearAtCenterEqualsCornerAverage) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,     10.0),
            mk_anchor(1.0, 1000.0,  20.0),
            mk_anchor(2.0, 0.0,     30.0),
            mk_anchor(2.0, 1000.0,  40.0),
        });
    // Center of the cell — bilinear with αm = αh = 0.5 must give
    // the arithmetic mean of the 4 corners.
    const Scalar expected = (10.0 + 20.0 + 30.0 + 40.0) / 4.0;
    EXPECT_NEAR(s.gain_at(1.5, 500.0)(0, 0), expected, 1e-12);
}

TEST(LqrScheduler2D, MomentLimitsInterpolateWithTheSameBilinearWeightsAsK) {
    auto p00 = mk_anchor(1.0, 0.0, 10.0);
    auto p01 = mk_anchor(1.0, 1000.0, 20.0);
    auto p10 = mk_anchor(2.0, 0.0, 30.0);
    auto p11 = mk_anchor(2.0, 1000.0, 40.0);
    p00.moment_max = jihad::Vector3(1.0, 2.0, 3.0);
    p01.moment_max = jihad::Vector3(3.0, 4.0, 5.0);
    p10.moment_max = jihad::Vector3(5.0, 6.0, 7.0);
    p11.moment_max = jihad::Vector3(7.0, 8.0, 9.0);
    LqrScheduler2D s({1.0, 2.0}, {0.0, 1000.0},
                     {p00, p01, p10, p11});
    const auto q = s.query(1.5, 500.0);
    EXPECT_TRUE(q.moment_max.isApprox(jihad::Vector3(4.0, 5.0, 6.0),
                                      1.0e-12));
}

TEST(LqrScheduler2D, BilinearVsHandComputed) {
    // Asymmetric αm = 0.25, αh = 0.75 query — verify the closed-form
    // (1−αm)(1−αh)·K00 + αm(1−αh)·K10 + (1−αm)αh·K01 + αm·αh·K11.
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,     10.0),
            mk_anchor(1.0, 1000.0,  20.0),
            mk_anchor(2.0, 0.0,     30.0),
            mk_anchor(2.0, 1000.0,  40.0),
        });
    const Scalar mach = 1.25;     // αm = 0.25
    const Scalar alt  = 750.0;    // αh = 0.75
    const Scalar expected =
          (1 - 0.25) * (1 - 0.75) * 10.0
        + (0.25)     * (1 - 0.75) * 30.0
        + (1 - 0.25) * (0.75)     * 20.0
        + (0.25)     * (0.75)     * 40.0;
    EXPECT_NEAR(s.gain_at(mach, alt)(0, 0), expected, 1e-12);

    const auto q = s.query(mach, alt);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 1);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 1);
    EXPECT_NEAR(q.alpha_mach, 0.25, 1e-12);
    EXPECT_NEAR(q.alpha_alt, 0.75, 1e-12);
}

// ---------------------------------------------------------------------------
// Edge clamping
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, ClampsBelowMachMin) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const auto q = s.query(0.3, 500.0);
    EXPECT_EQ(q.mach_lo_index, 0);
    EXPECT_EQ(q.mach_hi_index, 0);
    EXPECT_TRUE(q.clamped_mach_low);
    EXPECT_FALSE(q.clamped_mach_high);
    // Mach snaps to column 0; altitude still interpolates at 500
    // (αh = 0.5) → mean of K[0,0] = 10 and K[0,1] = 20.
    EXPECT_NEAR(q.K(0, 0), 15.0, 1e-12);
}

TEST(LqrScheduler2D, ClampsAboveMachMax) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const auto q = s.query(5.0, 500.0);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 1);
    EXPECT_TRUE(q.clamped_mach_high);
    EXPECT_NEAR(q.K(0, 0), 35.0, 1e-12);  // mean of 30 and 40
}

TEST(LqrScheduler2D, ClampsBelowAltitudeMin) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const auto q = s.query(1.5, -500.0);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 0);
    EXPECT_TRUE(q.clamped_alt_low);
    EXPECT_NEAR(q.K(0, 0), 20.0, 1e-12);  // mean of K[0,0]=10, K[1,0]=30
}

TEST(LqrScheduler2D, ClampsAboveAltitudeMax) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const auto q = s.query(1.5, 99999.0);
    EXPECT_EQ(q.alt_lo_index, 1);
    EXPECT_EQ(q.alt_hi_index, 1);
    EXPECT_TRUE(q.clamped_alt_high);
    EXPECT_NEAR(q.K(0, 0), 30.0, 1e-12);  // mean of K[0,1]=20, K[1,1]=40
}

// ---------------------------------------------------------------------------
// Exact-match on grid line — interp only along the other axis.
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, ExactMatchOnMachGridLineInterpsAltOnly) {
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    // Mach = 1.0 (exact match); altitude = 250 (αh = 0.25)
    // → expect (1 - 0.25) * 10 + 0.25 * 20 = 12.5
    EXPECT_NEAR(s.gain_at(1.0, 250.0)(0, 0), 12.5, 1e-12);
}

// ---------------------------------------------------------------------------
// 3 × 3 grid bracket selection (Rule #14 — verify the right cell is
// picked when there are multiple candidate brackets).
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, MultiPointGridPicksRightCell) {
    std::vector<Scalar> mach_axis = {0.5, 1.0, 1.5};
    std::vector<Scalar> alt_axis = {0.0, 1000.0, 2000.0};
    auto anchors = build_unique_grid(mach_axis, alt_axis);
    // anchors[i_mach * 3 + i_alt] = 100 * i_mach + i_alt
    //  (1,1) = 100 * 1 + 1 = 101
    //  (1,2) = 100 * 1 + 2 = 102
    //  (2,1) = 100 * 2 + 1 = 201
    //  (2,2) = 100 * 2 + 2 = 202
    LqrScheduler2D s(std::move(mach_axis),
                      std::move(alt_axis),
                      std::move(anchors));
    // Query inside cell (i_mach in [1,2], i_alt in [1,2]) — center.
    const auto q = s.query(1.25, 1500.0);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 2);
    EXPECT_EQ(q.alt_lo_index, 1);
    EXPECT_EQ(q.alt_hi_index, 2);
    EXPECT_NEAR(q.alpha_mach, 0.5, 1e-12);
    EXPECT_NEAR(q.alpha_alt, 0.5, 1e-12);
    const Scalar expected = (101.0 + 102.0 + 201.0 + 202.0) / 4.0;
    EXPECT_NEAR(q.K(0, 0), expected, 1e-12);
}

TEST(LqrScheduler2D, RowMajorLayoutPreservedOnAllAnchors) {
    // Build a 2 × 3 grid with unique K values per cell, then query
    // at every exact grid point — proves the row-major addressing
    // is intact (anchors[i_mach * N_alt + i_alt] reads the right K).
    std::vector<Scalar> mach_axis = {1.0, 2.0};
    std::vector<Scalar> alt_axis = {0.0, 1000.0, 2000.0};
    auto anchors = build_unique_grid(mach_axis, alt_axis);
    LqrScheduler2D s(std::move(mach_axis),
                      std::move(alt_axis),
                      std::move(anchors));
    for (int i_mach = 0; i_mach < 2; ++i_mach) {
        for (int i_alt = 0; i_alt < 3; ++i_alt) {
            const Scalar mach = s.mach_axis()[i_mach];
            const Scalar alt  = s.altitude_axis()[i_alt];
            const Scalar expected =
                100.0 * static_cast<Scalar>(i_mach)
                + static_cast<Scalar>(i_alt);
            EXPECT_NEAR(s.gain_at(mach, alt)(0, 0), expected, 1e-12)
                << "row-major drift at (i_mach=" << i_mach
                << ", i_alt=" << i_alt << ")";
        }
    }
}

// ---------------------------------------------------------------------------
// Lipschitz continuity — small Δ produces proportionally small ΔK.
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, GainIsLipschitzInMach) {
    // Mach slope between anchors = (200 − 100) / (2.0 − 1.0) = 100 K/Mach.
    // A 0.01 Mach step at fixed altitude must therefore move K by
    // exactly 1.0 per entry; the Frobenius norm scales by sqrt(N).
    LqrScheduler2D s(
        {1.0, 2.0},
        {0.0},
        {
            mk_anchor(1.0, 0.0, 100.0),
            mk_anchor(2.0, 0.0, 200.0),
        });
    const auto K1 = s.gain_at(1.5, 0.0);
    const auto K2 = s.gain_at(1.51, 0.0);
    const Scalar expected = std::sqrt(static_cast<Scalar>(K1.size())) * 1.0;
    EXPECT_NEAR((K2 - K1).norm(), expected, 1e-9);
}

TEST(LqrScheduler2D, GainIsLipschitzInAltitude) {
    // Altitude slope = (200 − 100) / 1000 = 0.1 K per metre. A 10 m
    // altitude step moves each K entry by 1.0.
    LqrScheduler2D s(
        {1.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0, 100.0),
            mk_anchor(1.0, 1000.0, 200.0),
        });
    const auto K1 = s.gain_at(1.0, 500.0);
    const auto K2 = s.gain_at(1.0, 510.0);
    const Scalar expected = std::sqrt(static_cast<Scalar>(K1.size())) * 1.0;
    EXPECT_NEAR((K2 - K1).norm(), expected, 1e-9);
}

// ---------------------------------------------------------------------------
// `try_from_points` — noexcept factory
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, TryFromPointsHappyPathReturnsOk) {
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        {1.0, 2.0},
        {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0,    10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0,    30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        },
        &out);
    EXPECT_EQ(err, LqrError::Ok);
    EXPECT_EQ(out.mach_count(), 2);
    EXPECT_EQ(out.altitude_count(), 2);
    EXPECT_EQ(out.gain_rows(), 3);
    EXPECT_EQ(out.gain_cols(), 6);
    EXPECT_NEAR(out.gain_at(1.5, 500.0)(0, 0), 25.0, 1e-12);
}

TEST(LqrScheduler2D, TryFromPointsNullOutputReturnsNullOutput) {
    const LqrError err = LqrScheduler2D::try_from_points(
        {1.0}, {0.0}, {mk_anchor(1.0, 0.0, 1.0)},
        /*out=*/nullptr);
    EXPECT_EQ(err, LqrError::NullOutput);
}

TEST(LqrScheduler2D, TryFromPointsEmptyAnchorsReturnsError) {
    // Spec essential: `EmptyAnchors_TryFromPoints_ReturnsError`.
    // mach + alt axes non-empty, but the anchor list is empty so
    // the count mismatch surfaces as BadKShape (validate_grid
    // rejects 0 ≠ 1×1).
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        {1.0}, {0.0}, {}, &out);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(LqrScheduler2D, TryFromPointsEmptyAxesReturnsScheduleEmpty) {
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        {}, {}, {}, &out);
    EXPECT_EQ(err, LqrError::ScheduleEmpty);
}

TEST(LqrScheduler2D, TryFromPointsBadShapeReturnsBadKShape) {
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        {1.0, 2.0},
        {0.0},
        {
            mk_anchor(1.0, 0.0, 1.0, /*rows=*/3, /*cols=*/6),
            mk_anchor(2.0, 0.0, 2.0, /*rows=*/2, /*cols=*/6),
        },
        &out);
    EXPECT_EQ(err, LqrError::BadKShape);
}

TEST(LqrScheduler2D, TryFromPointsDuplicateAxisReturnsDuplicateMach) {
    // The DuplicateMach error code is overloaded for both axes —
    // verify the altitude-axis path surfaces it.
    LqrScheduler2D out;
    const LqrError err = LqrScheduler2D::try_from_points(
        {1.0}, {0.0, 0.0},
        {
            mk_anchor(1.0, 0.0, 1.0),
            mk_anchor(1.0, 0.0, 2.0),
        },
        &out);
    EXPECT_EQ(err, LqrError::DuplicateMach);
}

// ---------------------------------------------------------------------------
// Adversarial — Rule #12
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, NaNInputThrows) {
    // Matches the 1-D `require_finite` pattern: a NaN Mach in a
    // flight gain query is a programming error that must halt the
    // controller. The 2-D scheduler narrows the check to NaN only
    // (Inf clamps), so this test pins the NaN-throws contract.
    LqrScheduler2D s({1.0, 2.0}, {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0, 10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0, 30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    EXPECT_THROW(s.gain_at(std::nan(""), 500.0), LqrSchedule2DError);
    EXPECT_THROW(s.gain_at(1.5, std::nan("")), LqrSchedule2DError);
}

TEST(LqrScheduler2D, PositiveInfMachClampsToTopEdge) {
    LqrScheduler2D s({1.0, 2.0}, {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0, 10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0, 30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const Scalar pos_inf = std::numeric_limits<Scalar>::infinity();
    const auto q = s.query(pos_inf, 500.0);
    EXPECT_EQ(q.mach_lo_index, 1);
    EXPECT_EQ(q.mach_hi_index, 1);
    EXPECT_TRUE(q.clamped_mach_high);
    // Snapped to the top Mach column (K = 30, 40), interp at αh = 0.5
    // → K(0,0) = mean = 35.
    EXPECT_NEAR(q.K(0, 0), 35.0, 1e-12);
}

TEST(LqrScheduler2D, NegativeInfAltitudeClampsToBottomEdge) {
    LqrScheduler2D s({1.0, 2.0}, {0.0, 1000.0},
        {
            mk_anchor(1.0, 0.0, 10.0),
            mk_anchor(1.0, 1000.0, 20.0),
            mk_anchor(2.0, 0.0, 30.0),
            mk_anchor(2.0, 1000.0, 40.0),
        });
    const Scalar neg_inf = -std::numeric_limits<Scalar>::infinity();
    const auto q = s.query(1.5, neg_inf);
    EXPECT_EQ(q.alt_lo_index, 0);
    EXPECT_EQ(q.alt_hi_index, 0);
    EXPECT_TRUE(q.clamped_alt_low);
    // Bottom altitude column: K[0,0] = 10, K[1,0] = 30, αm = 0.5
    // → mean = 20.
    EXPECT_NEAR(q.K(0, 0), 20.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Accessors
// ---------------------------------------------------------------------------

TEST(LqrScheduler2D, AccessorsRoundTripAxesAndShape) {
    LqrScheduler2D s(
        {0.5, 1.0, 1.5, 2.0},
        {0.0, 5000.0, 10000.0},
        build_unique_grid({0.5, 1.0, 1.5, 2.0},
                          {0.0, 5000.0, 10000.0}));
    EXPECT_EQ(s.mach_count(), 4);
    EXPECT_EQ(s.altitude_count(), 3);
    EXPECT_EQ(s.gain_rows(), 3);
    EXPECT_EQ(s.gain_cols(), 6);
    EXPECT_EQ(s.mach_min(), 0.5);
    EXPECT_EQ(s.mach_max(), 2.0);
    EXPECT_EQ(s.altitude_min_m(), 0.0);
    EXPECT_EQ(s.altitude_max_m(), 10000.0);
    ASSERT_EQ(static_cast<int>(s.anchors().size()), 12);
    // Spot-check the row-major addressing one more time at the
    // accessor surface (not just the gain_at path).
    EXPECT_EQ(s.anchors()[0].mach, 0.5);
    EXPECT_EQ(s.anchors()[0].altitude_m, 0.0);
    EXPECT_EQ(s.anchors()[11].mach, 2.0);          // i_mach=3, i_alt=2 → 3*3+2
    EXPECT_EQ(s.anchors()[11].altitude_m, 10000.0);
}
