// SPDX-License-Identifier: Apache-2.0
// @req SR-PHYS-DIST-002
// R4.4.2 — Unit tests for MassPropertiesModel::shift_cg() and friends.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/common/types.hpp"
#include "jihad/dynamics/mass_properties.hpp"

using jihad::Matrix3;
using jihad::Scalar;
using jihad::Vector3;
using jihad::dynamics::MassPropertiesConfig;
using jihad::dynamics::MassPropertiesModel;
using jihad::dynamics::StagePropertiesConfig;

namespace {

// Single-stage Qabthah1-equivalent mass model (matches default_sim_factory).
MassPropertiesModel make_model() {
    StagePropertiesConfig stage;
    stage.mass_dry        = 80.0;
    stage.mass_propellant = 50.0;
    stage.Ixx_full        = 5.0;
    stage.Iyy_full        = 60.0;
    stage.Izz_full        = 60.0;
    stage.Ixx_empty       = 3.5;
    stage.Iyy_empty       = 35.0;
    stage.Izz_empty       = 35.0;
    stage.xcg_full        = 1.5;
    stage.xcg_empty       = 1.2;
    stage.burn_time       = 6.0;

    MassPropertiesConfig cfg;
    cfg.stages.push_back(stage);
    return MassPropertiesModel(cfg);
}

}  // namespace

// ---------------------------------------------------------------------------
// Baseline: no shift → nominal CG is returned
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, NominalWhenNoShift) {
    auto m = make_model();
    EXPECT_EQ(m.cg_shift()(0), 0.0);
    EXPECT_EQ(m.cg_shift()(1), 0.0);
    EXPECT_EQ(m.cg_shift()(2), 0.0);

    const Scalar cg_nominal = m.get_cg_location(0.0);
    EXPECT_DOUBLE_EQ(cg_nominal, 1.5);  // xcg_full at t=0
}

// ---------------------------------------------------------------------------
// Longitudinal shift affects get_cg_location
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, LongitudinalShiftAffectsCg) {
    auto m = make_model();
    m.shift_cg(0.05, 0.0, 0.0);
    EXPECT_DOUBLE_EQ(m.cg_shift()(0), 0.05);

    const Scalar cg = m.get_cg_location(0.0);
    EXPECT_DOUBLE_EQ(cg, 1.5 + 0.05);
}

// ---------------------------------------------------------------------------
// Lateral shifts DO NOT affect the scalar longitudinal CG (by contract)
// — they affect inertia only.
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, LateralShiftDoesNotAffectScalarCg) {
    auto m = make_model();
    m.shift_cg(0.0, 0.03, 0.02);  // y, z shift only

    const Scalar cg = m.get_cg_location(0.0);
    EXPECT_DOUBLE_EQ(cg, 1.5);  // unchanged in longitudinal
}

// ---------------------------------------------------------------------------
// Shifts accumulate
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, ShiftsAccumulate) {
    auto m = make_model();
    m.shift_cg(0.01, 0.0, 0.0);
    m.shift_cg(0.02, 0.0, 0.0);
    m.shift_cg(0.03, 0.0, 0.0);
    EXPECT_DOUBLE_EQ(m.cg_shift()(0), 0.06);
    EXPECT_DOUBLE_EQ(m.get_cg_location(0.0), 1.5 + 0.06);
}

// ---------------------------------------------------------------------------
// reset_cg_shift() zeros the shift
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, ResetClearsShift) {
    auto m = make_model();
    m.shift_cg(0.1, 0.05, -0.02);
    m.reset_cg_shift();
    EXPECT_DOUBLE_EQ(m.cg_shift()(0), 0.0);
    EXPECT_DOUBLE_EQ(m.cg_shift()(1), 0.0);
    EXPECT_DOUBLE_EQ(m.cg_shift()(2), 0.0);
    EXPECT_DOUBLE_EQ(m.get_cg_location(0.0), 1.5);

    // Idempotent.
    m.reset_cg_shift();
    EXPECT_DOUBLE_EQ(m.cg_shift().norm(), 0.0);
}

// ---------------------------------------------------------------------------
// Negative shift
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, NegativeShift) {
    auto m = make_model();
    m.shift_cg(-0.04, 0.0, 0.0);
    EXPECT_DOUBLE_EQ(m.get_cg_location(0.0), 1.5 - 0.04);
}

// ---------------------------------------------------------------------------
// Inertia tensor gains mass*|shift|² on diagonal (parallel-axis theorem)
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, InertiaGetsParallelAxisCorrection) {
    auto m = make_model();
    const Matrix3 I0 = m.get_inertia_matrix(0.0);

    // Apply a 10 cm longitudinal shift.
    const Scalar dx = 0.10;
    m.shift_cg(dx, 0.0, 0.0);
    const Matrix3 I1 = m.get_inertia_matrix(0.0);

    // Correction = m·(‖s‖² I − s sᵀ) with s = (dx, 0, 0), m = 130 kg.
    //  = 130 · (dx² I − [[dx², 0, 0],[0,0,0],[0,0,0]])
    //  = 130·dx²·diag(0, 1, 1)
    // So Ixx unchanged, Iyy and Izz each grow by 130·dx².
    const Scalar mass = m.get_mass(0.0);
    EXPECT_DOUBLE_EQ(mass, 130.0);
    const Scalar expected_delta = mass * dx * dx;

    EXPECT_NEAR(I1(0, 0) - I0(0, 0), 0.0,             1e-12);
    EXPECT_NEAR(I1(1, 1) - I0(1, 1), expected_delta,  1e-12);
    EXPECT_NEAR(I1(2, 2) - I0(2, 2), expected_delta,  1e-12);
    // Off-diagonals unchanged by a pure longitudinal shift.
    EXPECT_NEAR(I1(0, 1), I0(0, 1), 1e-12);
    EXPECT_NEAR(I1(0, 2), I0(0, 2), 1e-12);
    EXPECT_NEAR(I1(1, 2), I0(1, 2), 1e-12);
}

// ---------------------------------------------------------------------------
// Lateral shift produces off-diagonal inertia changes
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, LateralShiftProducesOffDiagonalInertia) {
    auto m = make_model();
    const Matrix3 I0 = m.get_inertia_matrix(0.0);

    // 5 cm body-y shift.
    const Scalar dy = 0.05;
    m.shift_cg(0.0, dy, 0.0);
    const Matrix3 I1 = m.get_inertia_matrix(0.0);

    const Scalar mass = m.get_mass(0.0);
    const Scalar expected = mass * dy * dy;

    // For s = (0, dy, 0): s sᵀ is zero except (1,1) = dy². So correction =
    //   mass · (dy² I − s sᵀ) = mass·dy² · diag(1, 0, 1).
    EXPECT_NEAR(I1(0, 0) - I0(0, 0), expected, 1e-12);
    EXPECT_NEAR(I1(1, 1) - I0(1, 1), 0.0,      1e-12);
    EXPECT_NEAR(I1(2, 2) - I0(2, 2), expected, 1e-12);
}

// ---------------------------------------------------------------------------
// Mass-driven inertia path also sees the correction
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, InertiaFromMassReceivesCorrection) {
    auto m = make_model();
    const Scalar current_mass = 100.0;
    const Matrix3 I0 = m.get_inertia_matrix_from_mass(current_mass);

    const Scalar dz = 0.04;
    m.shift_cg(0.0, 0.0, dz);
    const Matrix3 I1 = m.get_inertia_matrix_from_mass(current_mass);

    // s = (0, 0, dz): correction = m·(dz² I − s sᵀ) = m·dz²·diag(1, 1, 0).
    const Scalar expected = current_mass * dz * dz;
    EXPECT_NEAR(I1(0, 0) - I0(0, 0), expected, 1e-12);
    EXPECT_NEAR(I1(1, 1) - I0(1, 1), expected, 1e-12);
    EXPECT_NEAR(I1(2, 2) - I0(2, 2), 0.0,      1e-12);
}

// ---------------------------------------------------------------------------
// reset() (multi-stage reset) does NOT clear CG shift (by contract)
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, StageResetDoesNotClearShift) {
    auto m = make_model();
    m.shift_cg(0.07, 0.0, 0.0);
    m.reset();
    EXPECT_DOUBLE_EQ(m.cg_shift()(0), 0.07);  // preserved
}

// ---------------------------------------------------------------------------
// Input validation
// ---------------------------------------------------------------------------
TEST(MassPropertiesCgShift, RejectsNonFiniteShift) {
    auto m = make_model();
    const Scalar nan = std::nan("");
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    EXPECT_THROW(m.shift_cg(nan, 0.0, 0.0), std::invalid_argument);
    EXPECT_THROW(m.shift_cg(0.0, inf, 0.0), std::invalid_argument);
    EXPECT_THROW(m.shift_cg(0.0, 0.0, nan), std::invalid_argument);
    EXPECT_DOUBLE_EQ(m.cg_shift().norm(), 0.0);
}
