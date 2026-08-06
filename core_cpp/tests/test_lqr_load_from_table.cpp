// SPDX-License-Identifier: Apache-2.0
//
// Tests for jihad::gnc::LqrController::load_from_table — the
// R7.3.3a noexcept factory contract. Covers:
//
//   * Every LqrError value reachable from the factory has at least
//     one test that drives it.
//   * Happy path produces a controller whose K matrix matches the
//     anchor's K bit-for-bit.
//   * Output is left untouched on every failure path (caller cannot
//     consume partial state from a rejected load).
//   * Parity with in-process DARE at the baseline anchor — the
//     factory-built K equals what `solve_dare(make_default(...))`
//     produces (R7.3.1 baseline contract that R7.3.3 inherits).
//
// The factory is the first noexcept LQR API in the codebase. R7.3.3b/c
// will follow the same pattern for the remaining 24 throw sites.
//
// @req SR-CTL-LQR-LOADER-001

#include "jihad/control/gain_table.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/lqr_error.hpp"
#include "jihad/math/dare.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::control::crc32_ieee;
using jihad::control::GainTableAnchor;
using jihad::control::GainTableFooter;
using jihad::control::GainTableHeader;
using jihad::control::GainTableView;
using jihad::control::GAIN_TABLE_INPUT_DIM;
using jihad::control::GAIN_TABLE_MAGIC;
using jihad::control::GAIN_TABLE_STATE_DIM;
using jihad::control::GAIN_TABLE_VERSION_MAJOR;
using jihad::control::GAIN_TABLE_VERSION_MINOR;
using jihad::control::load_gain_table;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::LqrError;
using jihad::gnc::lqr_error_name;

namespace {

// ---------------------------------------------------------------------------
// Build a well-formed gain-table buffer containing N anchors. Anchor
// (i_mach=0, i_alt=0) carries an actual DARE-solved K matrix (the
// "baseline" anchor used by the parity test). Every other anchor
// carries a deterministic fill so tests can identify which anchor
// landed in the controller.
// ---------------------------------------------------------------------------
std::vector<std::uint8_t> make_buffer(std::uint32_t mach_count,
                                       std::uint32_t altitude_count) {
    const std::uint32_t anchor_count = mach_count * altitude_count;
    const std::size_t total =
        sizeof(GainTableHeader) +
        static_cast<std::size_t>(anchor_count) * sizeof(GainTableAnchor) +
        sizeof(GainTableFooter);

    std::vector<std::uint8_t> buf(total, 0);

    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->magic = GAIN_TABLE_MAGIC;
    h->version_major = GAIN_TABLE_VERSION_MAJOR;
    h->version_minor = GAIN_TABLE_VERSION_MINOR;
    h->state_dim = GAIN_TABLE_STATE_DIM;
    h->input_dim = GAIN_TABLE_INPUT_DIM;
    h->mach_count = mach_count;
    h->altitude_count = altitude_count;
    h->anchor_count = anchor_count;
    h->anchor_size_bytes = sizeof(GainTableAnchor);
    h->design_flags = 0;
    h->design_delta_max_rad = 0.3490658503988659;
    h->design_dt_s = 0.01;
    h->design_source_sha256[0] = 1;
    std::memcpy(h->vehicle_id, "test-vehicle", 13);
    h->attitude_unit = 1;
    h->rate_unit = 2;
    h->input_unit = 3;
    h->state_frame = 1;
    h->input_frame = 1;
    h->discretization = 1;
    h->state_order = 1;
    h->schedule_axes = 1;

    auto* a = reinterpret_cast<GainTableAnchor*>(buf.data() + sizeof(GainTableHeader));

    // Anchor 0 — solve DARE for the make_default plant so the parity
    // test can compare against an in-process DARE call.
    auto params = LqrControllerParams::make_default(0.01);
    auto res = jihad::math::solve_dare(params.A, params.B, params.Q, params.R);
    a[0].mach = 1.0;
    a[0].altitude_m = 0.0;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 6; ++c) {
            a[0].K[r][c] = res.K(r, c);
        }
    }
    for (int r = 0; r < 6; ++r) {
        for (int c = 0; c < 6; ++c) {
            a[0].P[r][c] = res.P(r, c);
            a[0].A[r][c] = params.A(r, c);
        }
        for (int c = 0; c < 3; ++c) {
            a[0].B[r][c] = params.B(r, c);
        }
    }
    for (int r = 0; r < 3; ++r) a[0].moment_max_nm[r] = params.moment_max(r);

    // Remaining anchors — deterministic fill (1000*i + j everywhere).
    for (std::uint32_t i = 0; i < mach_count; ++i) {
        for (std::uint32_t j = 0; j < altitude_count; ++j) {
            if (i == 0 && j == 0) {
                continue;  // baseline anchor already populated
            }
            auto& anchor = a[i * altitude_count + j];
            anchor.mach = 0.5 + 0.5 * i;
            anchor.altitude_m = 1000.0 * j;
            const double fill = 1000.0 * i + j;
            for (int r = 0; r < 3; ++r) {
                for (int c = 0; c < 6; ++c) {
                    anchor.K[r][c] = fill;
                }
            }
            for (int r = 0; r < 6; ++r) {
                for (int c = 0; c < 6; ++c) {
                    anchor.P[r][c] = (r == c) ? fill + 0.5 : 0.0;
                    // A deliberately simple stable discrete plant makes
                    // arbitrary deterministic K values valid fixtures.
                    anchor.A[r][c] = (r == c) ? 0.5 : 0.0;
                }
                for (int c = 0; c < 3; ++c) {
                    anchor.B[r][c] = 0.0;
                }
            }
            for (int r = 0; r < 3; ++r) anchor.moment_max_nm[r] = 5.0;
        }
    }

    const std::size_t crc_region = total - sizeof(GainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));
    return buf;
}

// Helper to materialise a loaded GainTableView from a raw buffer.
GainTableView load_view(const std::vector<std::uint8_t>& buf) {
    GainTableView view;
    auto rc = load_gain_table(buf.data(), buf.size(), &view);
    EXPECT_EQ(rc, jihad::control::GainTableLoadResult::Ok)
        << "test setup: gain-table buffer is malformed";
    return view;
}

}  // namespace

// ---------------------------------------------------------------------------
// 1. Happy path
// ---------------------------------------------------------------------------

TEST(LqrLoadFromTable, AcceptsValidAnchorAtIndexZero) {
    auto buf = make_buffer(/*mach=*/2, /*alt=*/2);  // 4 anchors
    auto view = load_view(buf);

    LqrController ctrl;
    auto err = LqrController::load_from_table(view, 0, &ctrl);
    EXPECT_EQ(err, LqrError::Ok) << lqr_error_name(err);
    EXPECT_EQ(ctrl.gain().rows(), 3);
    EXPECT_EQ(ctrl.gain().cols(), 6);
    EXPECT_EQ(ctrl.cost_to_go().rows(), 6);
    EXPECT_EQ(ctrl.cost_to_go().cols(), 6);
    EXPECT_EQ(ctrl.dare_iterations(), 0);  // no DARE ran
}

TEST(LqrLoadFromTable, AcceptsValidAnchorAtArbitraryIndex) {
    auto buf = make_buffer(/*mach=*/4, /*alt=*/3);  // 12 anchors
    auto view = load_view(buf);

    LqrController ctrl;
    // Anchor (i_mach=2, i_alt=1) → index 2*3 + 1 = 7, K[*][*] = 2001
    auto err = LqrController::load_from_table(view, 7, &ctrl);
    EXPECT_EQ(err, LqrError::Ok) << lqr_error_name(err);
    EXPECT_DOUBLE_EQ(ctrl.gain()(0, 0), 2001.0);
    EXPECT_DOUBLE_EQ(ctrl.gain()(2, 5), 2001.0);
    EXPECT_DOUBLE_EQ(ctrl.cost_to_go()(5, 5), 2001.5);
}

TEST(LqrLoadFromTable, RepeatLoadIsAllocationFree) {
    // Two consecutive successful loads — the second should reuse the
    // first's K_/P_ storage (Eigen resize is a no-op when dims match).
    // We can't observe allocations directly from gtest, but the same
    // controller surviving back-to-back loads with different anchors
    // is a smoke test of the pattern.
    auto buf = make_buffer(2, 2);
    auto view = load_view(buf);

    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl), LqrError::Ok);
    const double k00_first = ctrl.gain()(0, 0);
    EXPECT_EQ(LqrController::load_from_table(view, 3, &ctrl), LqrError::Ok);
    const double k00_second = ctrl.gain()(0, 0);
    EXPECT_NE(k00_first, k00_second);  // different anchor → different K
    EXPECT_EQ(ctrl.gain().rows(), 3);  // shape preserved
}

// ---------------------------------------------------------------------------
// 2. Parity: factory K equals in-process DARE K at baseline anchor.
//
// The R7.3.1 baseline contract (`test_dare_offline_runner.py::
// test_baseline_anchor_matches_lqr_make_default_K`) guarantees the
// offline runner produces the same K matrix as the in-process DARE
// for the make_default plant. R7.3.3a inherits that contract — the
// factory-built controller's K MUST equal what the legacy DARE-in-
// constructor controller produces.
//
// This is what makes the in-process → load-from-table swap safe.
// ---------------------------------------------------------------------------
TEST(LqrLoadFromTable, KMatchesInProcessDareAtBaselineAnchor) {
    auto buf = make_buffer(2, 2);
    auto view = load_view(buf);

    // Factory-built controller — reads K from the table.
    LqrController via_factory;
    ASSERT_EQ(LqrController::load_from_table(view, 0, &via_factory),
              LqrError::Ok);

    // Legacy controller — runs DARE in constructor.
    auto params = LqrControllerParams::make_default(0.01);
    LqrController via_dare(params);

    // K must be byte-equivalent. (The buffer's anchor 0 was populated
    // from the same DARE call, so any drift here is a bug in the
    // factory's matrix-copy loop.)
    ASSERT_EQ(via_factory.gain().rows(), via_dare.gain().rows());
    ASSERT_EQ(via_factory.gain().cols(), via_dare.gain().cols());
    for (Eigen::Index r = 0; r < via_factory.gain().rows(); ++r) {
        for (Eigen::Index c = 0; c < via_factory.gain().cols(); ++c) {
            EXPECT_DOUBLE_EQ(via_factory.gain()(r, c), via_dare.gain()(r, c))
                << "K[" << r << "][" << c << "] drift";
        }
    }
}

// ---------------------------------------------------------------------------
// 3. Rejection branches — every LqrError value the factory can
//    return must have a test that drives it.
// ---------------------------------------------------------------------------

TEST(LqrLoadFromTableRejection, NullOutputPointer) {
    auto buf = make_buffer(1, 1);
    auto view = load_view(buf);
    EXPECT_EQ(LqrController::load_from_table(view, 0, nullptr),
              LqrError::NullOutput);
}

TEST(LqrLoadFromTableRejection, NullHeader) {
    GainTableView view;
    view.header = nullptr;
    view.anchors = reinterpret_cast<const GainTableAnchor*>(0xDEADBEEF);
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::NullTableHeader);
}

TEST(LqrLoadFromTableRejection, NullAnchors) {
    GainTableHeader h{};
    h.magic = GAIN_TABLE_MAGIC;
    h.anchor_count = 1;
    h.state_dim = GAIN_TABLE_STATE_DIM;
    h.input_dim = GAIN_TABLE_INPUT_DIM;
    GainTableView view;
    view.header = &h;
    view.anchors = nullptr;
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::NullTableAnchors);
}

TEST(LqrLoadFromTableRejection, EmptyTable) {
    // Forge a view that points at a header claiming 0 anchors.
    GainTableHeader h{};
    h.magic = GAIN_TABLE_MAGIC;
    h.anchor_count = 0;
    h.state_dim = GAIN_TABLE_STATE_DIM;
    h.input_dim = GAIN_TABLE_INPUT_DIM;
    GainTableAnchor dummy{};
    GainTableView view;
    view.header = &h;
    view.anchors = &dummy;
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::TableEmpty);
}

TEST(LqrLoadFromTableRejection, IndexOutOfRange) {
    auto buf = make_buffer(2, 2);  // 4 anchors → valid indices 0..3
    auto view = load_view(buf);
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 4, &ctrl),
              LqrError::AnchorIndexOutOfRange);
    EXPECT_EQ(LqrController::load_from_table(view, 99, &ctrl),
              LqrError::AnchorIndexOutOfRange);
}

TEST(LqrLoadFromTableRejection, BadStateDim) {
    GainTableHeader h{};
    h.magic = GAIN_TABLE_MAGIC;
    h.anchor_count = 1;
    h.state_dim = 12;  // not 6
    h.input_dim = GAIN_TABLE_INPUT_DIM;
    GainTableAnchor dummy{};
    GainTableView view;
    view.header = &h;
    view.anchors = &dummy;
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::BadStateDim);
}

TEST(LqrLoadFromTableRejection, BadInputDim) {
    GainTableHeader h{};
    h.magic = GAIN_TABLE_MAGIC;
    h.anchor_count = 1;
    h.state_dim = GAIN_TABLE_STATE_DIM;
    h.input_dim = 4;  // not 3
    GainTableAnchor dummy{};
    GainTableView view;
    view.header = &h;
    view.anchors = &dummy;
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::BadInputDim);
}

TEST(LqrLoadFromTableRejection, NonFiniteKEntry) {
    auto buf = make_buffer(1, 1);
    auto view = load_view(buf);
    // Mutate the anchor's K[0][0] to NaN — the loader doesn't re-CRC
    // (we mutate the view's underlying byte buffer in place; the
    // GainTableView was already validated, so the loader's CRC pass
    // is irrelevant to this branch).
    auto* mut_anchors = const_cast<GainTableAnchor*>(view.anchors);
    mut_anchors[0].K[0][0] = std::nan("");
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::NonFiniteAnchor);
}

TEST(LqrLoadFromTableRejection, NonFinitePEntry) {
    auto buf = make_buffer(1, 1);
    auto view = load_view(buf);
    auto* mut_anchors = const_cast<GainTableAnchor*>(view.anchors);
    mut_anchors[0].P[3][3] = std::numeric_limits<double>::infinity();
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::NonFiniteAnchor);
}

TEST(LqrLoadFromTableRejection, AsymmetricPIsRejectedAndOutputUntouched) {
    auto valid_buf = make_buffer(1, 1);
    auto valid_view = load_view(valid_buf);
    LqrController ctrl;
    ASSERT_EQ(LqrController::load_from_table(valid_view, 0, &ctrl),
              LqrError::Ok);
    const Eigen::MatrixXd original_gain = ctrl.gain();

    auto bad_buf = make_buffer(1, 1);
    auto bad_view = load_view(bad_buf);
    auto* anchors = const_cast<GainTableAnchor*>(bad_view.anchors);
    anchors[0].P[0][1] += 0.25;
    EXPECT_EQ(LqrController::load_from_table(bad_view, 0, &ctrl),
              LqrError::PNotSymmetric);
    EXPECT_TRUE(ctrl.gain().isApprox(original_gain, 0.0));
}

TEST(LqrLoadFromTableRejection, IndefinitePIsRejectedAndOutputUntouched) {
    auto valid_buf = make_buffer(1, 1);
    auto valid_view = load_view(valid_buf);
    LqrController ctrl;
    ASSERT_EQ(LqrController::load_from_table(valid_view, 0, &ctrl),
              LqrError::Ok);
    const Eigen::MatrixXd original_cost = ctrl.cost_to_go();

    auto bad_buf = make_buffer(1, 1);
    auto bad_view = load_view(bad_buf);
    auto* anchors = const_cast<GainTableAnchor*>(bad_view.anchors);
    for (int r = 0; r < 6; ++r) {
        for (int c = 0; c < 6; ++c) {
            anchors[0].P[r][c] = 0.0;
        }
    }
    anchors[0].P[0][0] = -1.0;
    EXPECT_EQ(LqrController::load_from_table(bad_view, 0, &ctrl),
              LqrError::PNotPositiveSemidefinite);
    EXPECT_TRUE(ctrl.cost_to_go().isApprox(original_cost, 0.0));
}

TEST(LqrLoadFromTableRejection, UnstableStampedClosedLoopIsRejected) {
    auto buf = make_buffer(1, 1);
    auto view = load_view(buf);
    auto* anchors = const_cast<GainTableAnchor*>(view.anchors);
    // An unstable uncontrollable mode cannot be hidden behind a valid P/K.
    anchors[0].A[0][0] = 1.1;
    for (int r = 0; r < 6; ++r) {
        for (int c = 0; c < 3; ++c) anchors[0].B[r][c] = 0.0;
    }
    LqrController ctrl;
    EXPECT_EQ(LqrController::load_from_table(view, 0, &ctrl),
              LqrError::NonStabilisable);
}

// ---------------------------------------------------------------------------
// 4. lqr_error_name — diagnostic helper
// ---------------------------------------------------------------------------

TEST(LqrErrorName, EveryEnumValueHasAName) {
    // The switch in lqr_error_name MUST cover every declared value.
    // We enumerate them here so adding a new value without updating
    // the name table is caught immediately.
    EXPECT_STREQ(lqr_error_name(LqrError::Ok), "LqrError::Ok");
    EXPECT_STREQ(lqr_error_name(LqrError::NullOutput), "LqrError::NullOutput");
    EXPECT_STREQ(lqr_error_name(LqrError::NullTableHeader),
                 "LqrError::NullTableHeader");
    EXPECT_STREQ(lqr_error_name(LqrError::NullTableAnchors),
                 "LqrError::NullTableAnchors");
    EXPECT_STREQ(lqr_error_name(LqrError::TableEmpty), "LqrError::TableEmpty");
    EXPECT_STREQ(lqr_error_name(LqrError::AnchorIndexOutOfRange),
                 "LqrError::AnchorIndexOutOfRange");
    EXPECT_STREQ(lqr_error_name(LqrError::BadStateDim),
                 "LqrError::BadStateDim");
    EXPECT_STREQ(lqr_error_name(LqrError::BadInputDim),
                 "LqrError::BadInputDim");
    EXPECT_STREQ(lqr_error_name(LqrError::BadKShape), "LqrError::BadKShape");
    EXPECT_STREQ(lqr_error_name(LqrError::BadPShape), "LqrError::BadPShape");
    EXPECT_STREQ(lqr_error_name(LqrError::NonFiniteAnchor),
                 "LqrError::NonFiniteAnchor");
    EXPECT_STREQ(lqr_error_name(LqrError::SolverDidNotConverge),
                 "LqrError::SolverDidNotConverge");
    EXPECT_STREQ(lqr_error_name(LqrError::NonStabilisable),
                 "LqrError::NonStabilisable");
    EXPECT_STREQ(lqr_error_name(LqrError::DegenerateQuaternion),
                 "LqrError::DegenerateQuaternion");
    EXPECT_STREQ(lqr_error_name(LqrError::PNotSymmetric),
                 "LqrError::PNotSymmetric");
    EXPECT_STREQ(lqr_error_name(LqrError::PNotPositiveSemidefinite),
                 "LqrError::PNotPositiveSemidefinite");
    EXPECT_STREQ(lqr_error_name(LqrError::GainTableGridMismatch),
                 "LqrError::GainTableGridMismatch");
    EXPECT_STREQ(lqr_error_name(LqrError::ArtifactIdentityMismatch),
                 "LqrError::ArtifactIdentityMismatch");
    EXPECT_STREQ(lqr_error_name(LqrError::BadMomentLimit),
                 "LqrError::BadMomentLimit");
    EXPECT_STREQ(lqr_error_name(LqrError::BadArtifactModel),
                 "LqrError::BadArtifactModel");
}

TEST(LqrErrorName, UnknownEnumReturnsSentinel) {
    // Cast a bogus value — the default branch must return the
    // sentinel rather than crashing or returning a nullptr.
    const auto bogus = static_cast<LqrError>(0xFF);
    EXPECT_STREQ(lqr_error_name(bogus), "LqrError::Unknown");
}

// ---------------------------------------------------------------------------
// 5. Compile-time hygiene — `load_from_table` must be noexcept.
//    (If anyone removes `noexcept`, this static_assert fails before
//    a single test runs.)
// ---------------------------------------------------------------------------
static_assert(noexcept(LqrController::load_from_table(
    std::declval<const GainTableView&>(),
    std::declval<std::uint32_t>(),
    std::declval<LqrController*>())),
    "LqrController::load_from_table must remain noexcept "
    "(AGENTS.md Rule #8 — mcu profile forbids exceptions)");
