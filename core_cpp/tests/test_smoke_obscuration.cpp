// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_smoke_obscuration.cpp — Unit tests for the
// SmokeObscurationModel primitive (J-R11.5.1-NEW). See
// `smoke_obscuration.hpp` for the underlying derivations and the
// open-literature sources for the per-kind extinction coefficients
// (Vincent 2016 §11, FM 3-50 §2-3, Lentz & Hubbard 1985,
// Pfannenstiel 1994, Hagan 2007).
//
// @req SR-DSN-SMOKE-001 @req SR-DSN-SMOKE-002 @req SR-DSN-SMOKE-003

#include "jihad/gnc/smoke_obscuration.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// Canonical CS canister at the origin, no horizontal wind, with the
// standard 0.5 m/s vertical buoyancy bias from the header. The
// per-test code overrides the buoyancy when clean LOS geometry is
// required (the geometry tests pin the centre to z = 0 so the LOS
// chord is analytically tractable).
static SmokeInstance make_cs_at_origin() {
    SmokeInstance inst;
    inst.deploy_time_s                       = 0.0;
    inst.deploy_position_m                   = Eigen::Vector3d(0, 0, 0);
    inst.spec.kind                           = SmokeKind::CS;
    inst.spec.initial_density_kg_m3          = 0.5;
    inst.spec.expansion_rate_m_s             = 1.5;
    inst.spec.max_radius_m                   = 30.0;
    inst.spec.density_decay_tau_s            = 60.0;
    inst.spec.drift_velocity_x_m_s           = 0.0;
    inst.spec.drift_velocity_y_m_s           = 0.0;
    inst.spec.drift_velocity_z_m_s           = 0.5;
    inst.spec.visible_extinction_per_density = 0.0;   // use kind default
    return inst;
}

// 0.5 m integration step keeps the chord-discretisation error within
// one step (≈ 3 % of a 15 m diameter chord), small enough for the
// pass/fail margins of every assertion below.
static SmokeObscurationQuery los_through_origin(double t_now,
                                                 Eigen::Vector3d observer,
                                                 Eigen::Vector3d target) {
    SmokeObscurationQuery q;
    q.t_now_s             = t_now;
    q.observer_position_m = observer;
    q.target_position_m   = target;
    q.integration_step_m  = 0.5;
    return q;
}

}  // namespace

// ---------------------------------------------------------------------------
// CLOUD EVOLUTION (3 tests)
// ---------------------------------------------------------------------------

// Cloud has not yet been released: dt = t_now − deploy_time < 0.
// `evaluate_cloud_at` returns radius = 0 and density = 0 at the
// (un-drifted) deploy position, and `evaluate_single_instance` short-
// circuits to transmittance = 1 with zero path through smoke. This
// matches the operational semantics: a canister staged at t = 10 s
// produces no obscuration at t = 5 s.
TEST(SmokeObscuration, CloudNotYetReleased) {
    SmokeInstance inst = make_cs_at_origin();
    inst.deploy_time_s = 10.0;

    const CloudStateAtTime snap = evaluate_cloud_at(inst, 5.0);
    EXPECT_NEAR(snap.current_radius_m,      0.0, 1e-12);
    EXPECT_NEAR(snap.current_density_kg_m3, 0.0, 1e-12);
    EXPECT_NEAR(snap.centre_position_m.x(), 0.0, 1e-12);
    EXPECT_NEAR(snap.centre_position_m.y(), 0.0, 1e-12);
    EXPECT_NEAR(snap.centre_position_m.z(), 0.0, 1e-12);

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));
    const SmokeObscurationResult r = evaluate_single_instance(inst, q);
    EXPECT_NEAR(r.transmittance, 1.0, 1e-12);
    EXPECT_NEAR(r.optical_depth, 0.0, 1e-12);
    EXPECT_NEAR(r.accumulated_path_through_smoke_m, 0.0, 1e-12);
    EXPECT_EQ(r.instances_intersected, 0);
    EXPECT_FALSE(r.below_detection_threshold);
}

// Radius grows linearly at expansion_rate until clipped at
// max_radius_m. With the CS defaults (1.5 m/s, 30 m cap) the radius
// is 15 m at t = 10 s (still expanding) and is exactly 30 m at any
// t ≥ 20 s (capped). 1.5 · 30 = 45 m → clipped to 30 m at t = 30 s.
TEST(SmokeObscuration, CloudExpandsThenCaps) {
    const SmokeInstance inst = make_cs_at_origin();

    const CloudStateAtTime snap_10 = evaluate_cloud_at(inst, 10.0);
    EXPECT_NEAR(snap_10.current_radius_m, 15.0, 1e-12);

    const CloudStateAtTime snap_30 = evaluate_cloud_at(inst, 30.0);
    EXPECT_NEAR(snap_30.current_radius_m, 30.0, 1e-12);
}

// At t = τ (the exponential time constant) the density has dropped
// by 1/e ≈ 0.36788, so density(τ) = initial / e ≈ 0.18394 kg/m³.
// The 1 % tolerance accommodates round-trip rounding through the
// `std::exp` call — well above the unit-of-least-precision of the
// double-precision evaluation.
TEST(SmokeObscuration, CloudDensityDecays) {
    const SmokeInstance inst = make_cs_at_origin();

    const CloudStateAtTime snap = evaluate_cloud_at(inst, 60.0);
    const Scalar expected = 0.5 / std::exp(1.0);   // ≈ 0.183940
    EXPECT_NEAR(snap.current_density_kg_m3, expected, expected * 0.01);
}

// ---------------------------------------------------------------------------
// OBSCURATION (4 tests)
// ---------------------------------------------------------------------------

// Sanity: an LOS that exists entirely before deploy time produces no
// obscuration — same dt < 0 logic as `CloudNotYetReleased`, exercised
// through the LOS entry point with a different geometry (vertical
// look-down, observer above target).
TEST(SmokeObscuration, NoSmokeNoObscuration) {
    const SmokeInstance inst = make_cs_at_origin();   // deploy_time = 0
    const SmokeObscurationQuery q = los_through_origin(
        -1.0,                                          // t_now < deploy_time
        Eigen::Vector3d(0.0, 0.0, 100.0),
        Eigen::Vector3d(0.0, 0.0, 0.0));

    const SmokeObscurationResult r = evaluate_single_instance(inst, q);
    EXPECT_NEAR(r.transmittance, 1.0, 1e-12);
    EXPECT_NEAR(r.accumulated_path_through_smoke_m, 0.0, 1e-12);
    EXPECT_EQ(r.instances_intersected, 0);
    EXPECT_FALSE(r.below_detection_threshold);
}

// Perpendicular LOS through the full diameter of a CS cloud (drift
// zeroed so the centre stays at the origin).
//
// At t = 5 s with CS defaults:
//   * radius  = 1.5 · 5     = 7.5 m
//   * density = 0.5 · e^{-5/60} ≈ 0.45971 kg/m³
//
// Chord through the diameter = 2 · 7.5 = 15 m. With a 0.5 m
// midpoint-rule discretisation the path picks up exactly 30 step
// centres → accumulated_path = 15.0 m (matches the analytic chord).
//
//   ext_per_m     = 3.0 · 0.45971  ≈ 1.379 / m       (CS default)
//   optical_depth ≈ 1.379 · 15     ≈ 20.69
//   τ             ≈ exp(−20.69)    ≈ 1.0 e-9
//
// τ is many orders of magnitude below the 1e-4 detection threshold,
// so `below_detection_threshold` must be raised. The path tolerance
// is one integration step (0.5 m).
TEST(SmokeObscuration, PerpendicularLosThroughCloud) {
    SmokeInstance inst = make_cs_at_origin();
    inst.spec.drift_velocity_z_m_s = 0.0;   // pin centre at origin

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));

    const SmokeObscurationResult r = evaluate_single_instance(inst, q);
    EXPECT_NEAR(r.accumulated_path_through_smoke_m, 15.0, 0.5);
    EXPECT_LT(r.transmittance, 1.0e-4);
    EXPECT_TRUE(r.below_detection_threshold);
    EXPECT_EQ(r.instances_intersected, 1);
    EXPECT_NEAR(r.optical_depth, -std::log(r.transmittance), 1e-12);
}

// Grazing LOS that clips just ~2 m of the cloud. With the perpendicular
// LOS displaced to z = 7.4 m (cloud radius 7.5 m, drift zeroed), the
// analytic chord is 2 · √(7.5² − 7.4²) ≈ 2.45 m. The 0.5 m midpoint
// discretisation captures 4 step centres → accumulated_path = 2.0 m,
// giving:
//
//   optical_depth ≈ 1.379 · 2 ≈ 2.76
//   τ             ≈ exp(−2.76) ≈ 0.063
//
// The pass band 0.01 < τ < 0.20 accommodates a ± 1 step-centre
// discretisation drift (between 1 and 5 step centres inside the
// sphere) without false negatives.
TEST(SmokeObscuration, SmallPathThroughCloudPartial) {
    SmokeInstance inst = make_cs_at_origin();
    inst.spec.drift_velocity_z_m_s = 0.0;

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 7.4),
        Eigen::Vector3d(50.0, 0.0, 7.4));

    const SmokeObscurationResult r = evaluate_single_instance(inst, q);
    EXPECT_NEAR(r.accumulated_path_through_smoke_m, 2.0, 0.5);
    EXPECT_GT(r.transmittance, 0.01);
    EXPECT_LT(r.transmittance, 0.20);
    EXPECT_EQ(r.instances_intersected, 1);
    EXPECT_FALSE(r.below_detection_threshold);
}

// Same geometry (drift zeroed, LOS through diameter), swap CS for
// WP. WP has a higher visible-band mass extinction coefficient
// (5.0 m²/kg vs CS's 3.0 m²/kg, Pfannenstiel 1994), so for the same
// chord and density the optical depth scales by 5/3 and the
// transmittance is strictly smaller. This is the visible-band reason
// WP shells dominate the "block-the-target" doctrine in FM 3-50.
TEST(SmokeObscuration, WpDarkerThanCs) {
    SmokeInstance cs = make_cs_at_origin();
    cs.spec.drift_velocity_z_m_s = 0.0;

    SmokeInstance wp = cs;
    wp.spec.kind = SmokeKind::WhitePhosphorus;

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));

    const SmokeObscurationResult r_cs = evaluate_single_instance(cs, q);
    const SmokeObscurationResult r_wp = evaluate_single_instance(wp, q);

    EXPECT_LT(r_wp.transmittance, r_cs.transmittance);
    EXPECT_GT(r_wp.optical_depth, r_cs.optical_depth);
    // Ratio matches the per-kind default coefficient ratio
    // (5.0 / 3.0 ≈ 1.6667) since path and density are identical.
    EXPECT_NEAR(r_wp.optical_depth / r_cs.optical_depth, 5.0 / 3.0, 1e-9);
}

// ---------------------------------------------------------------------------
// MULTIPLE INSTANCES (2 tests)
// ---------------------------------------------------------------------------

// Two non-overlapping CS clouds on the LOS. Each is exercised at a
// lower initial density (0.05 kg/m³) than the default so the
// single-instance transmittance is in the 0.1 – 0.2 range — easily
// representable as a double and well clear of `below_detection_threshold`.
// The multi-instance combination must equal the product of the two
// single-instance transmittances (Beer–Lambert: parallel slabs
// multiply) and the sum of the two single-instance optical depths.
TEST(SmokeObscuration, TwoCloudsCombinedMultiplicatively) {
    SmokeInstance inst1 = make_cs_at_origin();
    inst1.spec.drift_velocity_z_m_s  = 0.0;
    inst1.spec.initial_density_kg_m3 = 0.05;   // partial transmittance

    SmokeInstance inst2 = inst1;
    inst2.deploy_position_m = Eigen::Vector3d(20.0, 0.0, 0.0);

    const std::vector<SmokeInstance> instances = {inst1, inst2};

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));

    const SmokeObscurationResult r1    = evaluate_single_instance(inst1, q);
    const SmokeObscurationResult r2    = evaluate_single_instance(inst2, q);
    const SmokeObscurationResult multi = evaluate_multiple_instances(instances, q);

    ASSERT_GT(r1.accumulated_path_through_smoke_m, 0.0);
    ASSERT_GT(r2.accumulated_path_through_smoke_m, 0.0);
    EXPECT_NEAR(multi.transmittance,
                r1.transmittance * r2.transmittance, 1e-12);
    EXPECT_NEAR(multi.optical_depth,
                r1.optical_depth + r2.optical_depth, 1e-12);
    EXPECT_EQ(multi.instances_intersected, 2);
    EXPECT_NEAR(multi.accumulated_path_through_smoke_m,
                r1.accumulated_path_through_smoke_m +
                r2.accumulated_path_through_smoke_m,
                1e-12);
}

// Two clouds positioned far away from the LOS (cloud 1 at
// (100, 100, 100), cloud 2 at (200, 0, 0); LOS is the x-axis at
// z = 0 from −50 to +50). Even with the 30 m maximum cloud radius
// and any reasonable evolution time, neither cloud sphere can reach
// the LOS — total transmittance must remain 1.0 and no instance is
// counted as intersected.
TEST(SmokeObscuration, NonIntersectingInstancesNoEffect) {
    SmokeInstance inst1 = make_cs_at_origin();
    inst1.deploy_position_m = Eigen::Vector3d(100.0, 100.0, 100.0);

    SmokeInstance inst2 = make_cs_at_origin();
    inst2.deploy_position_m = Eigen::Vector3d(200.0, 0.0, 0.0);

    const std::vector<SmokeInstance> instances = {inst1, inst2};

    const SmokeObscurationQuery q = los_through_origin(
        10.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));

    const SmokeObscurationResult r = evaluate_multiple_instances(instances, q);
    EXPECT_NEAR(r.transmittance, 1.0, 1e-12);
    EXPECT_NEAR(r.optical_depth, 0.0, 1e-12);
    EXPECT_NEAR(r.accumulated_path_through_smoke_m, 0.0, 1e-12);
    EXPECT_EQ(r.instances_intersected, 0);
    EXPECT_FALSE(r.below_detection_threshold);
}

// ---------------------------------------------------------------------------
// DEFAULTS (2 tests)
// ---------------------------------------------------------------------------

// Per-kind default mass extinction coefficients (m²/kg). Sources are
// cited in the header — these are literal constants and must match
// the header table to the unit-of-least-precision.
TEST(SmokeObscuration, DefaultExtinctionPerKind) {
    EXPECT_NEAR(default_visible_extinction(SmokeKind::CS),              3.0, 1e-12);
    EXPECT_NEAR(default_visible_extinction(SmokeKind::WhitePhosphorus), 5.0, 1e-12);
    EXPECT_NEAR(default_visible_extinction(SmokeKind::HC),              4.0, 1e-12);
    EXPECT_NEAR(default_visible_extinction(SmokeKind::DieselFog),       2.5, 1e-12);
    EXPECT_NEAR(default_visible_extinction(SmokeKind::Custom),          0.0, 1e-12);
}

// A `Custom` kind with caller-supplied 7.5 m²/kg must use the
// override (not the 0 default). Compared against a CS cloud with
// identical geometry and density, the optical-depth ratio equals the
// extinction ratio 7.5 / 3.0 = 2.5 — the cleanest possible check
// that the override took effect rather than the per-kind default.
TEST(SmokeObscuration, CustomExtinctionUsed) {
    SmokeInstance inst_cs = make_cs_at_origin();
    inst_cs.spec.drift_velocity_z_m_s = 0.0;

    SmokeInstance inst_custom = inst_cs;
    inst_custom.spec.kind                           = SmokeKind::Custom;
    inst_custom.spec.visible_extinction_per_density = 7.5;

    const SmokeObscurationQuery q = los_through_origin(
        5.0,
        Eigen::Vector3d(-50.0, 0.0, 0.0),
        Eigen::Vector3d(50.0, 0.0, 0.0));

    const SmokeObscurationResult r_cs     = evaluate_single_instance(inst_cs, q);
    const SmokeObscurationResult r_custom = evaluate_single_instance(inst_custom, q);

    EXPECT_LT(r_custom.transmittance, r_cs.transmittance);
    EXPECT_GT(r_custom.optical_depth, r_cs.optical_depth);
    EXPECT_NEAR(r_custom.optical_depth / r_cs.optical_depth, 7.5 / 3.0, 1e-9);
}

// ---------------------------------------------------------------------------
// VALIDATION (1 test)
// ---------------------------------------------------------------------------

// A negative density-decay time constant is unphysical (the
// exponential would grow without bound). `validate_smoke_spec` must
// raise the dedicated `SmokeObscurationError` so the seeker pipeline
// can surface a clean diagnostic instead of an unspecified runtime
// failure or a NaN propagation downstream.
TEST(SmokeObscuration, ThrowsOnNegativeDecayTau) {
    SmokeSpec bad;                     // defaults match the CS canister
    bad.density_decay_tau_s = -1.0;
    EXPECT_THROW(validate_smoke_spec(bad), SmokeObscurationError);
}
