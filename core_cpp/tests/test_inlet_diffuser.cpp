// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the supersonic-inlet pressure-recovery primitive
// (J-R10.0.1 — `compute_inlet_diffuser`).
//
// Reference recovery values come from NACA Report 1135 (1953) normal-
// shock tables for γ = 1.4:
//
//   M = 1.5  →  P_t2/P_t1 = 0.9298
//   M = 2.0  →  P_t2/P_t1 = 0.7209
//   M = 3.0  →  P_t2/P_t1 = 0.3283
//
// Oblique-shock / two-shock / ramp tests rely on monotonicity properties
// (multi-shock recovery always beats single normal at the same freestream
// Mach) rather than on hand-tabulated single values, because no single
// canonical table covers the full (cone, ramp, M) parameter space.
//
// @req SR-DSN-INLET-001
// @req SR-DSN-INLET-002
// @req SR-DSN-INLET-003

#include "jihad/dynamics/inlet_diffuser.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;

namespace {

constexpr Scalar deg2rad(Scalar d) {
    return d * Scalar(M_PI) / Scalar(180);
}

// Convenience: standard sea-level freestream condition + a Mach knob.
InletFreestream sea_level(Scalar mach) {
    InletFreestream fs;
    fs.mach = mach;
    fs.static_pressure_Pa = 101325.0;
    fs.static_temperature_K = 288.15;
    return fs;
}

}  // namespace

// ===========================================================================
// SUBSONIC REGIME (3 tests)
// ===========================================================================

// (1) Pitot at M = 0.5 → isentropic capture, η_d = 1, verdict Subsonic.
TEST(InletDiffuser, SubsonicPitotIsentropic) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    const auto r = compute_inlet_diffuser(g, sea_level(0.5));

    EXPECT_NEAR(r.pressure_recovery, 1.0, 1e-9);
    EXPECT_NEAR(r.total_pressure_out_Pa, r.total_pressure_in_Pa, 1e-6);
    EXPECT_NEAR(r.mach_at_throat, 0.5, 1e-12);
    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Subsonic);
}

// (2) Conical inlet at M = 0.7 — geometry irrelevant in subsonic regime,
// η_d should still be exactly 1 (we short-circuit before the shock train).
TEST(InletDiffuser, SubsonicCone) {
    InletGeometry g;
    g.kind = InletKind::OneShockCone;
    g.capture_area_m2 = 0.01;
    g.cone_half_angle_rad = deg2rad(15.0);

    const auto r = compute_inlet_diffuser(g, sea_level(0.7));

    EXPECT_NEAR(r.pressure_recovery, 1.0, 1e-9);
    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Subsonic);
}

// (3) Just below sonic — boundary case M = 0.999 → still Subsonic.
TEST(InletDiffuser, SubsonicAtMachOne) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    const auto r = compute_inlet_diffuser(g, sea_level(0.999));

    EXPECT_NEAR(r.pressure_recovery, 1.0, 1e-9);
    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Subsonic);
    EXPECT_NEAR(r.mach_at_throat, 0.999, 1e-12);
}

// ===========================================================================
// PITOT SUPERSONIC — NACA 1135 reference values (4 tests)
// ===========================================================================

// (4) Pitot M = 1.5 → η_d ≈ 0.9298 (NACA 1135 normal-shock table).
TEST(InletDiffuser, PitotMach1_5RecoveryAt0_9298) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    const auto r = compute_inlet_diffuser(g, sea_level(1.5));

    EXPECT_NEAR(r.pressure_recovery, 0.9298, 1e-3);
    EXPECT_LT(r.mach_at_throat, 1.0);
}

// (5) Pitot M = 2.0 → η_d ≈ 0.7209 (NACA 1135).
TEST(InletDiffuser, PitotMach2_0RecoveryAt0_7209) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    const auto r = compute_inlet_diffuser(g, sea_level(2.0));

    EXPECT_NEAR(r.pressure_recovery, 0.7209, 1e-3);
    EXPECT_LT(r.mach_at_throat, 1.0);
}

// (6) Pitot M = 3.0 → η_d ≈ 0.3283 (NACA 1135).  Borderline-Unstart but
// the η_d-based gate is "< 0.30", so 0.3283 is still nominal.
TEST(InletDiffuser, PitotMach3_0RecoveryAt0_3283) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    const auto r = compute_inlet_diffuser(g, sea_level(3.0));

    EXPECT_NEAR(r.pressure_recovery, 0.3283, 1e-3);
    EXPECT_GT(r.pressure_recovery, 0.30);
}

// (7) Default verdict with no design Mach declared → Critical when
// η_d ≥ 0.30.
TEST(InletDiffuser, PitotVerdictCriticalByDefault) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;
    // g.design_mach left at 0 (unspecified).

    const auto r = compute_inlet_diffuser(g, sea_level(2.0));

    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Critical);
}

// ===========================================================================
// OBLIQUE-SHOCK CONE / RAMP (4 tests)
// ===========================================================================

// (8) Cone of 10° at M = 2 must strictly beat pure Pitot at the same M.
//     This is the engineering whole point of a fore-body compression:
//     splitting one normal shock into oblique + normal recovers entropy.
TEST(InletDiffuser, OneShockConeM2RecoveryBeatsPitot) {
    InletGeometry pitot;
    pitot.kind = InletKind::Pitot;
    pitot.capture_area_m2 = 0.01;

    InletGeometry cone;
    cone.kind = InletKind::OneShockCone;
    cone.capture_area_m2 = 0.01;
    cone.cone_half_angle_rad = deg2rad(10.0);

    const auto r_pitot = compute_inlet_diffuser(pitot, sea_level(2.0));
    const auto r_cone = compute_inlet_diffuser(cone, sea_level(2.0));

    // Pitot anchored to NACA value 0.7209.
    EXPECT_NEAR(r_pitot.pressure_recovery, 0.7209, 1e-3);
    EXPECT_GT(r_cone.pressure_recovery, r_pitot.pressure_recovery);
    EXPECT_LT(r_cone.pressure_recovery, 1.0);
}

// (9) Two-shock cone (10° + 15°) at M = 3 beats single 10° cone at M = 3.
//     Adding a second oblique shock further splits the entropy rise
//     between shocks ⇒ higher total recovery (Oswatitsch principle).
TEST(InletDiffuser, TwoShockConeM3RecoveryBeatsOneShock) {
    InletGeometry one;
    one.kind = InletKind::OneShockCone;
    one.capture_area_m2 = 0.01;
    one.cone_half_angle_rad = deg2rad(10.0);

    InletGeometry two = one;
    two.kind = InletKind::TwoShockCone;
    two.second_cone_half_angle_rad = deg2rad(15.0);

    const auto r_one = compute_inlet_diffuser(one, sea_level(3.0));
    const auto r_two = compute_inlet_diffuser(two, sea_level(3.0));

    EXPECT_GT(r_two.pressure_recovery, r_one.pressure_recovery);
    EXPECT_LT(r_two.pressure_recovery, 1.0);
    EXPECT_GT(r_two.pressure_recovery, 0.30);
}

// (10) Planar 12° ramp at M = 2.5 — must beat Pitot at the same M and
//      stay strictly below the isentropic ceiling.
TEST(InletDiffuser, TwoDimensionalRampMatchesConeApprox) {
    InletGeometry pitot;
    pitot.kind = InletKind::Pitot;
    pitot.capture_area_m2 = 0.01;

    InletGeometry ramp;
    ramp.kind = InletKind::TwoDimensionalRamp;
    ramp.capture_area_m2 = 0.01;
    ramp.ramp_angle_rad = deg2rad(12.0);

    const auto r_pitot = compute_inlet_diffuser(pitot, sea_level(2.5));
    const auto r_ramp = compute_inlet_diffuser(ramp, sea_level(2.5));

    EXPECT_GT(r_ramp.pressure_recovery, r_pitot.pressure_recovery);
    EXPECT_LT(r_ramp.pressure_recovery, 1.0);
}

// (11) Bisection sanity — cone 20° at M = 4 (well within the maximum-
//      deflection envelope) must produce a finite recovery in (0, 1)
//      with a subsonic throat Mach.  This is the smoke test for the
//      θ-β-M solver convergence.
TEST(InletDiffuser, ObliqueShockSolverConverges) {
    InletGeometry g;
    g.kind = InletKind::OneShockCone;
    g.capture_area_m2 = 0.01;
    g.cone_half_angle_rad = deg2rad(20.0);

    InletFreestream fs;
    fs.mach = 4.0;
    fs.static_pressure_Pa = 30000.0;     // ~10 km altitude
    fs.static_temperature_K = 220.0;

    const auto r = compute_inlet_diffuser(g, fs);

    EXPECT_TRUE(std::isfinite(r.pressure_recovery));
    EXPECT_GT(r.pressure_recovery, 0.0);
    EXPECT_LT(r.pressure_recovery, 1.0);
    EXPECT_LT(r.mach_at_throat, 1.0);
    EXPECT_GT(r.mach_at_throat, 0.0);
}

// ===========================================================================
// VERDICT TRANSITIONS (2 tests)
// ===========================================================================

// (12) Pitot at M = 5 → η_d ≈ 0.06 (NACA 1135) — well below the 0.30
//      unstart threshold; verdict must be Unstart.
TEST(InletDiffuser, SupercriticalUnstartAtVeryHighMach) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;
    g.design_mach = 5.0;   // even at design, Pitot at M=5 is unstartable

    const auto r = compute_inlet_diffuser(g, sea_level(5.0));

    EXPECT_LT(r.pressure_recovery, 0.10);
    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Unstart);
}

// (13) Cone of 12° with design_mach = 3, freestream M = 2 → operating
//      below design; verdict must be Subcritical (|ΔM| > 0.05, M < design).
TEST(InletDiffuser, SubcriticalBelowDesignMach) {
    InletGeometry g;
    g.kind = InletKind::OneShockCone;
    g.capture_area_m2 = 0.01;
    g.cone_half_angle_rad = deg2rad(12.0);
    g.design_mach = 3.0;

    const auto r = compute_inlet_diffuser(g, sea_level(2.0));

    EXPECT_GT(r.pressure_recovery, 0.30);
    EXPECT_EQ(r.verdict, InletDiffuserVerdict::Subcritical);
}

// ===========================================================================
// INPUT VALIDATION (2 tests)
// ===========================================================================

// (14) capture_area_m2 = 0 must throw.
TEST(InletDiffuser, ThrowsOnZeroCaptureArea) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.0;       // invalid

    EXPECT_THROW(compute_inlet_diffuser(g, sea_level(2.0)),
                 InletDiffuserError);
}

// (15) Negative freestream Mach must throw.
TEST(InletDiffuser, ThrowsOnNegativeMach) {
    InletGeometry g;
    g.kind = InletKind::Pitot;
    g.capture_area_m2 = 0.01;

    InletFreestream fs = sea_level(1.0);
    fs.mach = -1.0;                // invalid

    EXPECT_THROW(compute_inlet_diffuser(g, fs), InletDiffuserError);
}
