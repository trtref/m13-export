// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the air-capture mass-flow primitive (J-R10.0.4).
//
// Each test pins one branch of the model:
//   1. Bare formula  ṁ = ρ V A η.
//   2. Zero-velocity degenerate case.
//   3. cos^n AoA penalty (n = 2 → cos² = 0.75 at 30°).
//   4. Post-stall collapse to capture_collapse_factor.
//   5. Linear Mach off-design within tolerance.
//   6. Linear Mach off-design crossing the 0.80 verdict threshold.
//   7. AoA past the 80 %-of-critical band but before separation.
//   8. Spec validation rejects zero capture area.
//
// @req SR-DSN-AIRCAP-001
// @req SR-DSN-AIRCAP-002
// @req SR-DSN-AIRCAP-003

#include "jihad/dynamics/air_capture.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::dynamics;
using jihad::Scalar;
using jihad::constants::PI;

// ---------------------------------------------------------------------------
// (1) Bare formula — baseline=1, exponents zero ⇒ ṁ = ρVA.
// ---------------------------------------------------------------------------
TEST(AirCapture, BasicMassFlowFormula) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.05;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 0.0;
    spec.mach_loss_slope = 0.0;

    AirCaptureInputs in;
    in.density_kg_m3 = 1.225;
    in.velocity_m_s = 300.0;
    in.mach = 0.0;
    in.aoa_rad = 0.0;

    const auto r = compute_air_capture(spec, in);

    // 1.225 · 300 · 0.05 · 1.0 = 18.375 kg/s.
    EXPECT_NEAR(r.mass_flow_kg_s, 18.375, 1e-9);
    EXPECT_NEAR(r.effective_efficiency, 1.0, 1e-12);
    EXPECT_NEAR(r.aoa_factor, 1.0, 1e-12);
    EXPECT_NEAR(r.mach_factor, 1.0, 1e-12);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::Nominal);
}

// ---------------------------------------------------------------------------
// (2) Zero velocity ⇒ zero mass flow (stationary case, pad-sit).
// ---------------------------------------------------------------------------
TEST(AirCapture, ZeroVelocityZeroMassFlow) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.05;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 0.0;
    spec.mach_loss_slope = 0.0;

    AirCaptureInputs in;
    in.density_kg_m3 = 1.225;
    in.velocity_m_s = 0.0;
    in.mach = 0.0;
    in.aoa_rad = 0.0;

    const auto r = compute_air_capture(spec, in);

    EXPECT_EQ(r.mass_flow_kg_s, 0.0);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::Nominal);
}

// ---------------------------------------------------------------------------
// (3) AoA penalty: n = 2, α = 30°  ⇒  cos²(30°) = 0.75.
// ---------------------------------------------------------------------------
TEST(AirCapture, AoACosineLossExponentTwo) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.1;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 2.0;
    spec.aoa_critical_rad = PI / 3.0;  // 60°

    AirCaptureInputs in;
    in.density_kg_m3 = 1.0;
    in.velocity_m_s = 100.0;
    in.mach = 0.0;
    in.aoa_rad = PI / 6.0;  // 30° (well below 80 % of critical = 48°)

    const auto r = compute_air_capture(spec, in);

    // cos²(30°) = (√3/2)² = 0.75 exactly in real arithmetic; std::cos has
    // a few ULP of FP rounding so we use 1e-9 tolerance per task spec.
    EXPECT_NEAR(r.aoa_factor, 0.75, 1e-9);
    // ṁ = 1.0 · 100 · 0.1 · 0.75 = 7.5 kg/s.
    EXPECT_NEAR(r.mass_flow_kg_s, 7.5, 1e-9);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::Nominal);
}

// ---------------------------------------------------------------------------
// (4) Flow separation: |α| ≥ critical ⇒ collapse_factor and Separated.
// ---------------------------------------------------------------------------
TEST(AirCapture, AoAFlowSeparation) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.1;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 2.0;
    spec.aoa_critical_rad = PI / 3.0;  // 60°
    spec.capture_collapse_factor = 0.10;

    AirCaptureInputs in;
    in.density_kg_m3 = 1.0;
    in.velocity_m_s = 100.0;
    in.mach = 0.0;
    in.aoa_rad = PI / 2.0;  // 90° — well past critical

    const auto r = compute_air_capture(spec, in);

    EXPECT_EQ(r.aoa_factor, 0.10);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::Separated);
    // ṁ = 1.0 · 100 · 0.1 · (1.0 · 0.10 · 1.0) = 1.0 kg/s.
    EXPECT_NEAR(r.mass_flow_kg_s, 1.0, 1e-9);
}

// ---------------------------------------------------------------------------
// (5) Mach off-design within the 0.80 verdict band — still Nominal.
// ---------------------------------------------------------------------------
TEST(AirCapture, MachDesignPenalty) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.05;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 0.0;
    spec.mach_design = 3.0;
    spec.mach_loss_slope = 0.05;

    AirCaptureInputs in;
    in.density_kg_m3 = 0.4;
    in.velocity_m_s = 900.0;
    in.mach = 2.0;
    in.aoa_rad = 0.0;

    const auto r = compute_air_capture(spec, in);

    // mach_dev = 1.0  ⇒  mach_factor = 1 − 0.05 · 1 = 0.95  (≥ 0.80).
    EXPECT_NEAR(r.mach_factor, 0.95, 1e-12);
    // ṁ = 0.4 · 900 · 0.05 · 0.95 = 17.1 kg/s.
    EXPECT_NEAR(r.mass_flow_kg_s, 17.1, 1e-9);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::Nominal);
}

// ---------------------------------------------------------------------------
// (6) Mach off-design below 0.80 threshold ⇒ OffDesignMach verdict.
// ---------------------------------------------------------------------------
TEST(AirCapture, OffDesignVerdictBelowThreshold) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.05;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 0.0;
    spec.mach_design = 3.0;
    spec.mach_loss_slope = 0.30;

    AirCaptureInputs in;
    in.density_kg_m3 = 0.4;
    in.velocity_m_s = 900.0;
    in.mach = 2.0;
    in.aoa_rad = 0.0;

    const auto r = compute_air_capture(spec, in);

    // mach_dev = 1.0  ⇒  mach_factor = 1 − 0.30 · 1 = 0.70  (< 0.80).
    EXPECT_NEAR(r.mach_factor, 0.70, 1e-12);
    EXPECT_EQ(r.verdict, AirCaptureVerdict::OffDesignMach);
}

// ---------------------------------------------------------------------------
// (7) Past 80 % of critical AoA but still attached ⇒ HighAlphaLoss.
// ---------------------------------------------------------------------------
TEST(AirCapture, HighAlphaButAttachedVerdict) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.05;
    spec.baseline_efficiency = 1.0;
    spec.aoa_loss_exponent = 1.5;
    spec.aoa_critical_rad = PI / 3.0;  // 60°

    AirCaptureInputs in;
    in.density_kg_m3 = 1.0;
    in.velocity_m_s = 100.0;
    in.mach = 0.0;
    // 0.85 × critical → just past the 80 % HighAlphaLoss band but still
    // below separation.
    in.aoa_rad = 0.85 * (PI / 3.0);

    const auto r = compute_air_capture(spec, in);

    EXPECT_EQ(r.verdict, AirCaptureVerdict::HighAlphaLoss);
    // Sanity: flow is still attached so aoa_factor must exceed the
    // collapse residual.
    EXPECT_GT(r.aoa_factor, spec.capture_collapse_factor);
}

// ---------------------------------------------------------------------------
// (8) Spec validation: zero capture area is non-physical.
// ---------------------------------------------------------------------------
TEST(AirCapture, ThrowsOnZeroCaptureArea) {
    AirCaptureSpec spec;
    spec.capture_area_m2 = 0.0;

    AirCaptureInputs in;
    in.density_kg_m3 = 1.225;
    in.velocity_m_s = 300.0;

    EXPECT_THROW(compute_air_capture(spec, in), AirCaptureError);
}
