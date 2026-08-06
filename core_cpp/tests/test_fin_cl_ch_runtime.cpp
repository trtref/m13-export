// test_fin_cl_ch_runtime.cpp — J-CATALOG-WIRE.2.B-CPP
//
// Closes the C++ runtime half of MOCK_DEBT::catalog-fin-cl-d-ch-d-cpp-wire-
// pending. The Python parser (J-CATALOG-WIRE.2.FIN-CL-CH) captured the
// 7-col fin table's Cl_d (cross-coupling roll from a PITCH deflection) +
// CH_d (hinge moment, servo torque) but left them inert: the C++
// AerodynamicsModel had no AeroTables field or compute_state path to
// consume them. This suite proves the new wire is live AND that it stays
// bit-exact when the optional tables are absent (Rule #20).
//
// Physics contract proven here:
//   * cll_delta_2d folds into the BODY roll moment (M_roll / Cl).
//   * ch_delta_2d is reported PER FIN in AeroState.hinge_moment_coeff and
//     is NEVER added to the body moments (it is the servo's internal load).
//   * Both absent ⇒ byte-for-byte identical to the pre-wire output.

#include <array>
#include <optional>
#include <utility>
#include <vector>

#include <gtest/gtest.h>

#include "jihad/dynamics/aerodynamics.hpp"

namespace {

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::dynamics::AeroState;
using jihad::dynamics::AeroTables;
using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::BoundedGridInterpolator;

// Axes shared by every table in the fixture.
const std::vector<double> kMach{0.3, 0.6, 0.9, 1.2};
const std::vector<double> kAlpha{0.0, 5.0, 10.0, 20.0};
const std::vector<double> kDelta{0.0, 5.0, 10.0, 20.0};

// Build a baseline AeroTables with the required + a couple of optional
// tables, then let the caller bolt on cll_delta_2d / ch_delta_2d.
AeroTables make_base_tables() {
    const std::size_t nm = kMach.size();
    const std::size_t na = kAlpha.size();
    const std::size_t nd = kDelta.size();

    std::vector<double> ca(nm * na, 0.30);
    std::vector<double> cn(nm * na);
    std::vector<double> cm(nm * na);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t ai = 0; ai < na; ++ai) {
            cn[mi * na + ai] = 0.10 * kAlpha[ai];
            cm[mi * na + ai] = -0.05 * kAlpha[ai];
        }
    }
    // Fin effectiveness so the pitch channel produces a real deflection.
    std::vector<double> cn_delta(nm * nd);
    std::vector<double> cm_delta(nm * nd);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t di = 0; di < nd; ++di) {
            cn_delta[mi * nd + di] = 0.20 * std::abs(kDelta[di]);
            cm_delta[mi * nd + di] = -0.04 * std::abs(kDelta[di]);
        }
    }

    AeroTables t;
    t.ca = BoundedGridInterpolator({kMach, kAlpha}, std::move(ca));
    t.cn = BoundedGridInterpolator({kMach, kAlpha}, std::move(cn));
    t.cm = BoundedGridInterpolator({kMach, kAlpha}, std::move(cm));
    t.cn_delta = BoundedGridInterpolator({kMach, kDelta}, std::move(cn_delta));
    t.cm_delta = BoundedGridInterpolator({kMach, kDelta}, std::move(cm_delta));
    return t;
}

// 2-D (Mach, delta) table = slope * |delta| (sign carried by `slope`).
BoundedGridInterpolator make_delta_table(double slope) {
    const std::size_t nm = kMach.size();
    const std::size_t nd = kDelta.size();
    std::vector<double> g(nm * nd);
    for (std::size_t mi = 0; mi < nm; ++mi) {
        for (std::size_t di = 0; di < nd; ++di) {
            g[mi * nd + di] = slope * std::abs(kDelta[di]);
        }
    }
    return BoundedGridInterpolator({kMach, kDelta}, std::move(g));
}

AerodynamicsConfig make_cfg() {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.05;
    cfg.L_ref = 0.20;
    cfg.D_body = 0.20;
    cfg.fin_config = jihad::dynamics::FinConfig::X;
    cfg.fin_location = jihad::dynamics::FinLocation::Tail;
    cfg.n_fins = 4;
    return cfg;
}

// A scenario with a non-zero PITCH deflection so delta_pitch_deg > 0 and the
// cross-coupling / hinge tables have a signal to read. X-mixing:
// delta_pitch = 0.25*(-c0 - c1 + c2 + c3); ctrl = {-0.1,-0.1,+0.1,+0.1} ⇒
// delta_pitch = 0.25*(0.1+0.1+0.1+0.1) = 0.1 rad (~5.7°), delta_roll = 0.
AeroState run(const AeroTables& tables_proto) {
    // Copy the proto tables into a fresh model (AeroTables holds optionals
    // by value; the model takes ownership).
    AeroTables t = tables_proto;  // BoundedGridInterpolator is copyable.
    AerodynamicsModel model(make_cfg(), std::move(t));

    const Vector3 vel_ned(220.0, 0.0, 0.0);
    const Vector3 omega(0.0, 0.0, 0.0);
    const Vector4 quat(1.0, 0.0, 0.0, 0.0);
    const std::array<Scalar, 4> ctrl{-0.1, -0.1, 0.1, 0.1};
    const Scalar q_dyn = 0.5 * 1.225 * 220.0 * 220.0;
    return model.compute_state(vel_ned, omega, quat, q_dyn, 1.225, ctrl,
                               /*motor_on=*/false, /*sound=*/340.0);
}

// ---------------------------------------------------------------------------

// Rule #20 — with neither optional table set, the output is bit-exact with
// the legacy path: zero hinge coefficients and the unchanged roll moment.
TEST(FinClChRuntime, AbsentTablesAreBitExactBaseline) {
    const AeroState s = run(make_base_tables());
    for (int i = 0; i < 4; ++i) {
        EXPECT_DOUBLE_EQ(s.hinge_moment_coeff[i], 0.0);
    }
    // No cll_roll + no cll_delta_2d ⇒ no control roll moment; with zero roll
    // rate there is no roll damping either, so the roll moment is exactly 0.
    EXPECT_DOUBLE_EQ(s.M_roll, 0.0);
}

// cll_delta_2d injects a body roll moment from the PITCH deflection.
TEST(FinClChRuntime, CllDelta2dChangesBodyRollMoment) {
    const AeroState baseline = run(make_base_tables());

    AeroTables t = make_base_tables();
    t.cll_delta_2d = make_delta_table(-0.03);  // tail-fin sign convention (<0)
    const AeroState wired = run(t);

    // The pitch deflection is positive (delta_pitch = +0.1 rad), so
    // Cl_control += pitch_sign(+1) * Cl_d(<0) ⇒ a NEGATIVE roll moment that
    // the baseline (0.0) did not have.
    EXPECT_LT(wired.M_roll, baseline.M_roll);
    EXPECT_LT(wired.Cl, 0.0);
    EXPECT_NE(wired.M_roll, 0.0);
}

// ch_delta_2d populates the per-fin hinge coefficients WITHOUT touching the
// body moments — the physics invariant that a servo load is not a body
// moment.
TEST(FinClChRuntime, ChDelta2dPopulatesHingeButNotBodyMoments) {
    const AeroState baseline = run(make_base_tables());

    AeroTables t = make_base_tables();
    t.ch_delta_2d = make_delta_table(0.02);
    const AeroState wired = run(t);

    // Every deflected fin carries a non-zero hinge coefficient; the four
    // |ctrl[i]| are all 0.1 rad, so all four are equal + positive.
    for (int i = 0; i < 4; ++i) {
        EXPECT_GT(wired.hinge_moment_coeff[i], 0.0);
    }
    // Body moments + forces are byte-for-byte the baseline (hinge is NOT a
    // body moment).
    EXPECT_DOUBLE_EQ(wired.M_roll, baseline.M_roll);
    EXPECT_DOUBLE_EQ(wired.M_pitch, baseline.M_pitch);
    EXPECT_DOUBLE_EQ(wired.M_yaw, baseline.M_yaw);
    EXPECT_DOUBLE_EQ(wired.forces.x(), baseline.forces.x());
    EXPECT_DOUBLE_EQ(wired.forces.z(), baseline.forces.z());
}

// The hinge coefficient scales monotonically with deflection magnitude
// (larger |δ| ⇒ larger servo load) — proves the table is actually read at
// the per-fin deflection, not a constant.
TEST(FinClChRuntime, HingeCoeffScalesWithDeflection) {
    AeroTables t = make_base_tables();
    t.ch_delta_2d = make_delta_table(0.02);
    AerodynamicsModel model(make_cfg(), std::move(t));

    const Vector3 vel_ned(220.0, 0.0, 0.0);
    const Vector3 omega(0.0, 0.0, 0.0);
    const Vector4 quat(1.0, 0.0, 0.0, 0.0);
    const Scalar q_dyn = 0.5 * 1.225 * 220.0 * 220.0;

    const std::array<Scalar, 4> small{0.05, 0.05, 0.05, 0.05};
    const std::array<Scalar, 4> large{0.15, 0.15, 0.15, 0.15};
    const AeroState s_small =
        model.compute_state(vel_ned, omega, quat, q_dyn, 1.225, small, false, 340.0);
    const AeroState s_large =
        model.compute_state(vel_ned, omega, quat, q_dyn, 1.225, large, false, 340.0);

    EXPECT_GT(s_large.hinge_moment_coeff[0], s_small.hinge_moment_coeff[0]);
}

}  // namespace
