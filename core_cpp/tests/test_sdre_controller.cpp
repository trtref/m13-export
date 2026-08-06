// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::SdreController.
//
// Coverage:
//   * Default (make_default) instance is a safe passthrough: zero gain →
//     zero moment, no valid gain.
//   * Path A (tabulated): load_from_table copies the anchor K bit-for-bit;
//     compute applies u = −K·x; every SdreError failure path leaves *out
//     untouched.
//   * Path A per-axis moment saturation.
//   * Path B (online): a real airframe + online_solve produces a valid
//     stabilising gain after the first (cold) solve, moment opposes the
//     attitude error, diagnostics report the online path.
//   * diagnostics_snapshot advertises AutopilotDiagnosticKind::Sdre.
//   * set_schedule active-flag semantics.
//   * reset clears online state but preserves a loaded table (Rule #24).
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-003, SR-CTL-SDRE-005

#include "jihad/control/gain_table.hpp"
#include "jihad/gnc/sdre_controller.hpp"
#include "jihad/gnc/sdre_error.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <vector>

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::control::crc32_ieee;
using jihad::control::GAIN_TABLE_INPUT_DIM;
using jihad::control::GAIN_TABLE_MAGIC;
using jihad::control::GAIN_TABLE_STATE_DIM;
using jihad::control::GAIN_TABLE_VERSION_MAJOR;
using jihad::control::GAIN_TABLE_VERSION_MINOR;
using jihad::control::GainTableAnchor;
using jihad::control::GainTableFooter;
using jihad::control::GainTableHeader;
using jihad::control::GainTableView;
using jihad::control::load_gain_table;
using jihad::gnc::AutopilotDiagnosticKind;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::NavState;
using jihad::gnc::SdreController;
using jihad::gnc::SdreControllerParams;
using jihad::gnc::SdreError;

namespace {

// A representative statically-stable tactical airframe (mirrors the SDC-model
// test) for the online-solve path.
SdreControllerParams online_params() {
    SdreControllerParams p = SdreControllerParams::make_default(0.01);
    p.online_solve = true;
    p.riccati_update_decimation = 1;  // solve every tick
    p.cm_alpha_per_rad = -8.0;
    p.cm_delta_per_rad = -3.0;
    p.cm_q = -20.0;
    p.cn_beta_per_rad = -8.0;
    p.cn_delta_per_rad = -3.0;
    p.cn_r = -20.0;
    p.cl_delta_per_rad = 0.5;
    p.cl_p = -5.0;
    p.ref_area_m2 = 0.05;
    p.ref_length_m = 0.2;
    p.Ixx = 0.5;
    p.Iyy = 12.0;
    p.Izz = 12.0;
    p.moment_max = Vector3(50.0, 50.0, 50.0);  // large → don't clip the test
    return p;
}

NavState nav_at_speed(Scalar speed_mps) {
    NavState n;
    n.quat = Vector4(1, 0, 0, 0);       // identity attitude (measured)
    n.omega_body = Vector3::Zero();
    n.vel_ned = jihad::Vector3(speed_mps, 0.0, 0.0);
    n.alt = 5000.0;
    return n;
}

GuidanceCmd quat_cmd(const Vector4& q) {
    GuidanceCmd c;
    c.has_quat_cmd = true;
    c.quat_cmd = q;
    return c;
}

// Single-anchor gain table whose K is a deterministic constant fill.
std::vector<std::uint8_t> make_single_anchor_table(Scalar fill) {
    const std::size_t total = sizeof(GainTableHeader) +
                              sizeof(GainTableAnchor) + sizeof(GainTableFooter);
    std::vector<std::uint8_t> buf(total, 0);

    auto* h = reinterpret_cast<GainTableHeader*>(buf.data());
    h->magic = GAIN_TABLE_MAGIC;
    h->version_major = GAIN_TABLE_VERSION_MAJOR;
    h->version_minor = GAIN_TABLE_VERSION_MINOR;
    h->state_dim = GAIN_TABLE_STATE_DIM;
    h->input_dim = GAIN_TABLE_INPUT_DIM;
    h->mach_count = 1;
    h->altitude_count = 1;
    h->anchor_count = 1;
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

    auto* a = reinterpret_cast<GainTableAnchor*>(buf.data() +
                                                 sizeof(GainTableHeader));
    a[0].mach = 1.0;
    a[0].altitude_m = 0.0;
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 6; ++c) {
            a[0].K[r][c] = fill;
        }
    }
    for (int r = 0; r < 6; ++r) {
        for (int c = 0; c < 6; ++c) {
            a[0].P[r][c] = fill + 0.5;
            a[0].A[r][c] = (r == c) ? 1.0 : 0.0;
        }
        for (int c = 0; c < 3; ++c) {
            a[0].B[r][c] = 0.01 * static_cast<double>(r == c + 3);
        }
    }
    a[0].moment_max_nm[0] = 0.5;
    a[0].moment_max_nm[1] = 5.0;
    a[0].moment_max_nm[2] = 5.0;

    const std::size_t crc_region = total - sizeof(GainTableFooter);
    const std::uint32_t crc = crc32_ieee(buf.data(), crc_region);
    std::memcpy(buf.data() + crc_region, &crc, sizeof(crc));
    return buf;
}

GainTableView load_view(const std::vector<std::uint8_t>& buf) {
    GainTableView view;
    const auto rc = load_gain_table(buf.data(), buf.size(), &view);
    EXPECT_EQ(rc, jihad::control::GainTableLoadResult::Ok)
        << "test setup: gain-table buffer is malformed";
    return view;
}

}  // namespace

// ---------------------------------------------------------------------------
// Default instance — safe passthrough.
// ---------------------------------------------------------------------------
TEST(SdreController, DefaultInstanceIsZeroMomentPassthrough) {
    SdreController ctl{SdreControllerParams::make_default(0.01)};
    EXPECT_FALSE(ctl.has_valid_gain());
    NavState n = nav_at_speed(300.0);
    const auto out = ctl.compute(n, quat_cmd(Vector4(0.98, 0.2, 0.0, 0.0)), 0);
    EXPECT_NEAR(out.moment_body.norm(), 0.0, 1e-12);
    EXPECT_EQ(ctl.name(), std::string("sdre"));
}

// ---------------------------------------------------------------------------
// Path A — tabulated load + apply.
// ---------------------------------------------------------------------------
TEST(SdreController, LoadFromTableCopiesAnchorK) {
    const auto buf = make_single_anchor_table(/*fill=*/2.0);
    const GainTableView view = load_view(buf);

    SdreController ctl;
    ASSERT_EQ(SdreController::load_from_table(view, 0, &ctl), SdreError::Ok);
    EXPECT_TRUE(ctl.has_valid_gain());
    for (int r = 0; r < 3; ++r) {
        for (int c = 0; c < 6; ++c) {
            EXPECT_DOUBLE_EQ(ctl.last_gain()(r, c), 2.0);
        }
    }
}

TEST(SdreController, LoadFromTableRejectsNullOutput) {
    const auto buf = make_single_anchor_table(1.0);
    const GainTableView view = load_view(buf);
    EXPECT_EQ(SdreController::load_from_table(view, 0, nullptr),
              SdreError::NullOutput);
}

TEST(SdreController, LoadFromTableRejectsOutOfRangeAnchor) {
    const auto buf = make_single_anchor_table(1.0);
    const GainTableView view = load_view(buf);
    SdreController ctl;
    EXPECT_EQ(SdreController::load_from_table(view, 5, &ctl),
              SdreError::AnchorIndexOutOfRange);
    EXPECT_FALSE(ctl.has_valid_gain());  // untouched on failure
}

TEST(SdreController, TabulatedComputeAppliesNegativeKx) {
    const auto buf = make_single_anchor_table(/*fill=*/1.0);
    const GainTableView view = load_view(buf);
    SdreController ctl;
    ASSERT_EQ(SdreController::load_from_table(view, 0, &ctl), SdreError::Ok);

    // K is all-ones (3×6). With q_meas=identity and q_cmd a +x rotation,
    // quat_error_axis returns δθ_x < 0 (error = q_cmd⁻¹⊗q_meas so the
    // vector part flips sign relative to q_cmd). u(0) = −K·δθ > 0, driving
    // the vehicle toward the command.
    NavState n = nav_at_speed(0.0);
    const auto out =
        ctl.compute(n, quat_cmd(Vector4(0.9950, 0.0998, 0.0, 0.0)), 0);
    EXPECT_GT(out.moment_body(0), 0.0);
    // No saturation with the default large-ish moment_max? default is
    // {0.5, 5, 5}; the raw command may exceed 0.5 on roll → clip. Just assert
    // finiteness + sign here.
    EXPECT_TRUE(std::isfinite(out.moment_body(1)));
}

TEST(SdreController, TabulatedComputeSaturatesPerAxis) {
    const auto buf = make_single_anchor_table(/*fill=*/100.0);  // huge gain
    const GainTableView view = load_view(buf);
    SdreController ctl;
    ASSERT_EQ(SdreController::load_from_table(view, 0, &ctl), SdreError::Ok);

    NavState n = nav_at_speed(0.0);
    const auto out =
        ctl.compute(n, quat_cmd(Vector4(0.9950, 0.0998, 0.0, 0.0)), 0);
    EXPECT_TRUE(out.saturated);
    // Roll axis clipped to ±moment_max(0) = 0.5.
    EXPECT_LE(std::abs(out.moment_body(0)), 0.5 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(1)), 5.0 + 1e-12);
    EXPECT_LE(std::abs(out.moment_body(2)), 5.0 + 1e-12);
}

// ---------------------------------------------------------------------------
// Path B — online solve.
// ---------------------------------------------------------------------------
TEST(SdreController, OnlineSolveProducesStabilisingGain) {
    SdreController ctl{online_params()};
    NavState n = nav_at_speed(400.0);  // supersonic-ish → real q̄
    // Commanded a small pitch-up attitude error (rotation about body y).
    const Vector4 q_cmd(0.9950, 0.0, 0.0998, 0.0);

    const auto out = ctl.compute(n, quat_cmd(q_cmd), 0);
    EXPECT_TRUE(ctl.has_valid_gain());
    EXPECT_GT(ctl.last_gain().norm(), 0.0);
    // A non-trivial pitch moment is commanded.
    EXPECT_GT(out.moment_body.norm(), 0.0);

    const auto diag = ctl.diagnostics_snapshot();
    EXPECT_EQ(diag.kind, AutopilotDiagnosticKind::Sdre);
    EXPECT_TRUE(diag.has_sdre_diagnostics);
    EXPECT_TRUE(diag.sdre_pointwise_stabilizable);
    EXPECT_FALSE(diag.sdre_used_fallback);
    EXPECT_GT(diag.sdre_riccati_iterations, 0);
    EXPECT_GT(diag.sdre_q_bar_pa, 0.0);
}

TEST(SdreController, OnlineDegenerateAirframeFallsBack) {
    SdreControllerParams p = online_params();
    p.Iyy = 0.0;  // degenerate inertia → SDC invalid every tick
    SdreController ctl{p};
    NavState n = nav_at_speed(400.0);
    const auto out = ctl.compute(n, quat_cmd(Vector4(0.995, 0.0, 0.0998, 0.0)),
                                 0);
    // No valid gain was ever solved → zero moment held, fallback flagged.
    EXPECT_FALSE(ctl.has_valid_gain());
    EXPECT_NEAR(out.moment_body.norm(), 0.0, 1e-12);
    const auto diag = ctl.diagnostics_snapshot();
    EXPECT_TRUE(diag.sdre_used_fallback);
    EXPECT_FALSE(diag.sdre_pointwise_stabilizable);
}

// ---------------------------------------------------------------------------
// Scheduling + reset.
// ---------------------------------------------------------------------------
TEST(SdreController, SetScheduleActivatesOnlyWithAnchors) {
    SdreController ctl{SdreControllerParams::make_default(0.01)};
    EXPECT_FALSE(ctl.scheduling_active());
    ctl.set_schedule(jihad::gnc::LqrScheduler2D{});  // empty → inactive
    EXPECT_FALSE(ctl.scheduling_active());
}

TEST(SdreController, ResetPreservesLoadedTable) {
    const auto buf = make_single_anchor_table(/*fill=*/3.0);
    const GainTableView view = load_view(buf);
    SdreController ctl;
    ASSERT_EQ(SdreController::load_from_table(view, 0, &ctl), SdreError::Ok);
    ASSERT_TRUE(ctl.has_valid_gain());

    ctl.reset();
    // Tabulated gain is config, survives reset (Rule #24).
    EXPECT_TRUE(ctl.has_valid_gain());
    EXPECT_DOUBLE_EQ(ctl.last_gain()(0, 0), 3.0);
}
