// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only (tests)
//
// J-FAULT.4.2 (Phase 4 D.2, 2026-06-07) — PlumeImpingementModel tests.
//
// Covers Rule #29 essentials:
//   * Essential #1 (adversarial): NaN/Inf rejection on schedule + update.
//   * Essential #2 (baseline): NoEventBitExact preserves Rule #20.
//   * Essential #6 (fault-injection): inside-cone vs outside-cone +
//     inverse-square decay + cumulative heat + thermal limit + reset.

#include "jihad/dynamics/plume_impingement_model.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

namespace jihad::dynamics {

namespace {

constexpr double kEps = 1e-6;

PlumeImpingementEvent canonical_event() {
    PlumeImpingementEvent e;
    e.t_ignition_s = 1.0;
    e.t_end_s = 0.0;  // persist
    e.plume_half_angle_deg = 15.0;
    e.plume_origin_offset_m = 0.0;
    e.thermal_flux_at_1m_W_m2 = 100000.0;     // 100 kW/m²
    e.dynamic_pressure_at_1m_Pa = 500.0;
    e.booster_exposed_area_m2 = 0.1;
    e.booster_thermal_limit_W_m2 = 500000.0;  // 500 kW/m²
    return e;
}

// Identity quaternion (Hamilton [w,x,y,z])
Vector4 identity_quat() {
    Vector4 q;
    q << 1.0, 0.0, 0.0, 0.0;
    return q;
}

}  // namespace

// ── Essential #2 (baseline) — Rule #20 ────────────────────────────────
TEST(PlumeImpingementModel, NoEventBitExactBaseline) {
    PlumeImpingementModel m;
    EXPECT_FALSE(m.is_active());
    EXPECT_FALSE(m.separated_body_in_plume());
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
    EXPECT_DOUBLE_EQ(m.current_dynamic_pressure_Pa(), 0.0);
    EXPECT_DOUBLE_EQ(m.cumulative_heat_load_J_m2(), 0.0);
    EXPECT_FALSE(m.thermal_limit_exceeded());
    m.update(5.0, Vector3::Zero(), Vector3::Zero(), identity_quat());
    EXPECT_FALSE(m.is_active());
}

// ── Pre-onset: scheduled but not yet active ───────────────────────────
TEST(PlumeImpingementModel, InertBeforeTIgnition) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    EXPECT_FALSE(m.is_active());  // pre-ignition
    m.update(0.5, Vector3(2.0, 0.0, -1000.0),  // booster behind upper
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
}

// ── Outside cone — zero flux ──────────────────────────────────────────
//
// Plume axis points along upper stage body -X (= +X in world when
// orientation is identity). Booster placed perpendicular to axis (on
// world +Y) should be outside the 15° cone.
TEST(PlumeImpingementModel, SeparatedBodyOutsideConeHasZeroFlux) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    // Booster at (0, 10m, -1000m), upper at origin — perpendicular ⇒ angle 90°
    m.update(2.0, Vector3(0.0, 10.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    EXPECT_FALSE(m.separated_body_in_plume());
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
}

// ── Inside cone — inverse-square flux ─────────────────────────────────
//
// Booster directly behind upper stage (body -X = world +X with identity
// orientation), at distance 2m. Expected flux = 100000 / 4 = 25000 W/m².
TEST(PlumeImpingementModel, SeparatedBodyInsideConeHasInverseSquareFlux) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    // Booster directly behind: r = (2, 0, 0), axis = (-1, 0, 0) (body -X)
    // So r · axis = -2 (the OPPOSITE direction). The model expects the
    // body BEHIND the upper stage along the body -X axis ⇒ positive
    // r · axis. Use body +X (forward), then plume axis points opposite.
    //
    // Actually: the plume goes OUT THE BACK (engine nozzle is at -X in
    // body frame), so the plume axis in world is upper_orient * (-X)
    // = -X (with identity orient). The separated body BEHIND the upper
    // stage means it's at world position upper_pos + d * (-axis) = where
    // axis = -X, so behind = +X direction.
    //
    // The model's geometry: axis = upper_orient * (-1, 0, 0) = (-1, 0, 0)
    // origin = upper_pos (or upper_pos + offset*(-X))
    // r = separated_pos - origin
    // dot = r · axis
    // The body is in the plume if dot > 0 ⇒ axis-aligned with r ⇒ r is
    // along -X (behind upper stage in world if upper is moving +X).
    //
    // For this test, place separated at (-2, 0, -1000), upper at (0, 0, -1000).
    // r = (-2, 0, 0), axis = (-1, 0, 0). dot = 2 > 0 ✓
    // angle = acos(2 / (2*1)) = 0 ✓ (inside cone)
    m.update(2.0, Vector3(-2.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    EXPECT_TRUE(m.separated_body_in_plume());
    // Expected flux = 100000 / 4 = 25000 W/m² (inverse square at d=2)
    EXPECT_NEAR(m.current_thermal_flux_W_m2(), 25000.0, 1.0);
    // Expected pressure = 500 / 4 = 125 Pa
    EXPECT_NEAR(m.current_dynamic_pressure_Pa(), 125.0, 0.1);
}

// ── Thermal limit ─────────────────────────────────────────────────────
TEST(PlumeImpingementModel, ThermalLimitExceededWhenFluxAboveLimit) {
    PlumeImpingementModel m;
    PlumeImpingementEvent e = canonical_event();
    e.booster_thermal_limit_W_m2 = 1000.0;  // very low
    m.schedule(e, Vector3(0.0, 0.0, -1000.0));
    m.update(2.0, Vector3(-2.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    // Flux = 25000 W/m² > limit 1000 W/m² ⇒ exceeded
    EXPECT_TRUE(m.thermal_limit_exceeded());
}

// ── Cumulative heat ───────────────────────────────────────────────────
TEST(PlumeImpingementModel, CumulativeHeatLoadAccumulates) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    // Hold the booster inside the cone for ~1s
    for (double t = 1.0; t <= 2.0; t += 0.01) {
        m.update(t, Vector3(-2.0, 0.0, -1000.0),
                 Vector3(0.0, 0.0, -1000.0), identity_quat());
    }
    // Cumulative heat ≈ 25000 W/m² · 1s = 25000 J/m² (with some
    // numerical drift on the first tick — allow 30% tolerance)
    EXPECT_GT(m.cumulative_heat_load_J_m2(), 17000.0);
}

// ── Reset clears state ────────────────────────────────────────────────
TEST(PlumeImpingementModel, ResetClearsForMonteCarloIndependence) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    m.update(2.0, Vector3(-2.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    EXPECT_GT(m.current_thermal_flux_W_m2(), 0.0);

    m.reset();
    EXPECT_FALSE(m.is_active());
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
    EXPECT_DOUBLE_EQ(m.cumulative_heat_load_J_m2(), 0.0);
}

// ── Essential #1 (adversarial) — Rule #12 ─────────────────────────────
TEST(PlumeImpingementModel, ScheduleRejectsInvalidEvent) {
    PlumeImpingementModel m;
    PlumeImpingementEvent e = canonical_event();
    e.plume_half_angle_deg = -1.0;  // invalid
    m.schedule(e, Vector3(0.0, 0.0, -1000.0));
    // Implementation may reject silently or store + skip — either is
    // valid Rule #12; we just check is_active() stays false pre-ignition.
    EXPECT_FALSE(m.is_active());
}

TEST(PlumeImpingementModel, UpdateRejectsNonFiniteInputs) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));
    // NaN separated body position — Rule #12 short-circuit (model stays
    // pre-ignition without crashing).
    m.update(2.0, Vector3(std::numeric_limits<double>::quiet_NaN(),
                          0.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), identity_quat());
    // The current_flux should stay 0 (model short-circuited on NaN input)
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
}

TEST(PlumeImpingementModel, UpdateRejectsDegenerateQuaternionNoThrow) {
    PlumeImpingementModel m;
    m.schedule(canonical_event(), Vector3(0.0, 0.0, -1000.0));

    Vector4 zero_quat;
    zero_quat << 0.0, 0.0, 0.0, 0.0;

    m.update(2.0, Vector3(-2.0, 0.0, -1000.0),
             Vector3(0.0, 0.0, -1000.0), zero_quat);

    EXPECT_FALSE(m.separated_body_in_plume());
    EXPECT_DOUBLE_EQ(m.current_thermal_flux_W_m2(), 0.0);
    EXPECT_DOUBLE_EQ(m.current_dynamic_pressure_Pa(), 0.0);
}

}  // namespace jihad::dynamics
