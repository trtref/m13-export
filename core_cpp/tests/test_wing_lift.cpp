// SPDX-License-Identifier: Apache-2.0
// test_wing_lift.cpp — Lifting-surface (wing) estimator contract.
//
// Coverage map (Rule #29 essential tests for a design_only estimator):
//   #1 Adversarial      — span/chord/AR = 0/NaN/Inf → constrained, no crash
//   #2 Industry baseline — Helmbold/Polhamus CL_alpha table (frozen CSV anchor)
//                          + independent Jones (AR->0) and Prandtl (AR->inf)
//                          asymptotic limits
//   #5 Physics coupling  — the wing shifts the static-margin CP (Rule #18)
//   #9 Reproducibility   — same inputs → bit-identical outputs (Rule #20)
//
// Rule #19 industry anchor: the `kClBaseline` table below is the FROZEN output
// of the published Helmbold equation (Anderson, Fundamentals of Aerodynamics,
// Eq. 5.70) + Polhamus NACA TN 1862 swept-wing form + Prandtl-Glauert. wing_lift
// is design_only, so its anchor lives in this test + APPROXIMATION_REGISTRY.yaml
// (id: wing_lift), not in the flight-only core_cpp/tests/baselines/ registry.
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <limits>

#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"
#include "jihad/design/wing_lift.hpp"

using namespace jihad::design;

namespace {

// Build a RECTANGULAR wing (root == tip) whose aspect ratio equals `ar`
// exactly: AR = 2b/(Cr+Ct) = 2*ar/(1+1) = ar with chords = 1 m, span = ar.
WingSetGeom rect_wing(double ar, double sweep_deg) {
    WingSetGeom w;
    w.count                = 2;
    w.root_chord_m         = 1.0;
    w.tip_chord_m          = 1.0;
    w.span_m               = ar;
    w.sweep_deg            = sweep_deg;
    w.position_from_nose_m = 2.0;
    return w;
}

struct ClRow {
    double ar;
    double sweep_deg;
    double mach;
    double cl_alpha;  // expected, per rad
};

// Mirror of finite_wing_cl_alpha.csv (Helmbold/Polhamus published equation).
constexpr std::array<ClRow, 8> kClBaseline = {{
    {2, 0, 0.0, 2.60256},
    {4, 0, 0.0, 3.88321},
    {6, 0, 0.0, 4.52864},
    {8, 0, 0.0, 4.90573},
    {4, 30, 0.0, 3.57346},
    {4, 45, 0.0, 3.14159},
    {4, 0, 0.6, 4.35226},
    {4, 0, 0.8, 4.90478},
}};

}  // namespace

// ---------------------------------------------------------------------------
// #2 Industry baseline — Helmbold/Polhamus CL_alpha table (±2%).
// ---------------------------------------------------------------------------
TEST(WingLiftBaseline, HelmboldPolhamusClAlphaTable) {
    for (const auto& r : kClBaseline) {
        const auto w  = rect_wing(r.ar, r.sweep_deg);
        const double cl = wing_lift_curve_slope_per_rad(w, r.mach);
        const double tol = 0.02 * r.cl_alpha;  // ±2%
        EXPECT_NEAR(cl, r.cl_alpha, tol)
            << "AR=" << r.ar << " sweep=" << r.sweep_deg << " M=" << r.mach;
    }
}

// Independent asymptotic limits (NOT the same equation by construction).
TEST(WingLiftBaseline, JonesSlenderWingLimit) {
    // R.T. Jones slender-wing theory: AR -> 0 ⇒ CL_alpha -> pi*AR/2.
    const double ar = 0.5;
    const auto w    = rect_wing(ar, 0.0);
    const double cl = wing_lift_curve_slope_per_rad(w, 0.0);
    const double jones = M_PI * ar / 2.0;  // 0.7854
    EXPECT_NEAR(cl, jones, 0.05 * jones);
}

TEST(WingLiftBaseline, PrandtlTwoDLimit) {
    // Prandtl thin-airfoil: AR -> inf ⇒ CL_alpha -> 2*pi.
    const auto w    = rect_wing(200.0, 0.0);
    const double cl = wing_lift_curve_slope_per_rad(w, 0.0);
    EXPECT_NEAR(cl, 2.0 * M_PI, 0.03 * 2.0 * M_PI);
}

// Prandtl-Glauert: subsonic compressibility raises the lift-curve slope.
TEST(WingLiftBaseline, CompressibilityRaisesSlope) {
    const auto w = rect_wing(4.0, 0.0);
    EXPECT_LT(wing_lift_curve_slope_per_rad(w, 0.0),
              wing_lift_curve_slope_per_rad(w, 0.8));
}

// ---------------------------------------------------------------------------
// Derived geometry (Rule #37): area, AR, MAC.
// ---------------------------------------------------------------------------
TEST(WingLiftGeometry, DerivedQuantities) {
    WingSetGeom w;
    w.count = 2;
    w.root_chord_m = 2.0;
    w.tip_chord_m = 1.0;
    w.span_m = 6.0;

    // S_pair = (b/2)*(Cr+Ct) = 3*(3) = 9 ; S_total = (count/2)*S_pair = 9.
    EXPECT_NEAR(wing_pair_area_m2(w), 9.0, 1e-12);
    EXPECT_NEAR(wing_total_area_m2(w), 9.0, 1e-12);
    // AR = b^2/S_pair = 36/9 = 4.
    EXPECT_NEAR(wing_aspect_ratio(w), 4.0, 1e-12);
    // MAC = (2/3)*Cr*(1+l+l^2)/(1+l), l = 0.5 → (2/3)*2*(1.75/1.5) = 1.5556.
    EXPECT_NEAR(wing_mac_m(w), (2.0 / 3.0) * 2.0 * (1.75 / 1.5), 1e-9);

    // count=4 doubles total area but keeps AR (a per-pair property).
    auto w4 = w;
    w4.count = 4;
    EXPECT_NEAR(wing_total_area_m2(w4), 18.0, 1e-12);
    EXPECT_NEAR(wing_aspect_ratio(w4), 4.0, 1e-12);
}

// Bigger span (higher AR) ⇒ higher CL_alpha (toward the 2-D limit).
TEST(WingLiftGeometry, HigherAspectRatioRaisesSlope) {
    EXPECT_LT(wing_lift_curve_slope_per_rad(rect_wing(2.0, 0.0), 0.0),
              wing_lift_curve_slope_per_rad(rect_wing(8.0, 0.0), 0.0));
}

// ---------------------------------------------------------------------------
// #1 Adversarial — degenerate / non-finite geometry ⇒ zero, never a crash.
// ---------------------------------------------------------------------------
TEST(WingLiftAdversarial, DegenerateGeometryReturnsZero) {
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    WingSetGeom zero_span = rect_wing(4.0, 0.0);
    zero_span.span_m = 0.0;
    EXPECT_EQ(wing_lift_curve_slope_per_rad(zero_span, 0.0), 0.0);
    EXPECT_EQ(wing_total_area_m2(zero_span), 0.0);
    EXPECT_EQ(wing_aspect_ratio(zero_span), 0.0);
    EXPECT_EQ(wing_contribution(zero_span, 0.5, 0.5).CN_alpha_per_rad, 0.0);

    WingSetGeom zero_count = rect_wing(4.0, 0.0);
    zero_count.count = 0;
    EXPECT_EQ(wing_total_area_m2(zero_count), 0.0);

    WingSetGeom neg_chord = rect_wing(4.0, 0.0);
    neg_chord.root_chord_m = -1.0;
    EXPECT_EQ(wing_lift_curve_slope_per_rad(neg_chord, 0.0), 0.0);

    // NaN / Inf Mach and d_ref ⇒ zero, no NaN leaks into the contribution.
    const auto good = rect_wing(4.0, 0.0);
    EXPECT_EQ(wing_lift_curve_slope_per_rad(good, nan), 0.0);
    EXPECT_EQ(wing_lift_curve_slope_per_rad(good, inf), 0.0);
    EXPECT_EQ(wing_contribution(good, 0.5, 0.0).CN_alpha_per_rad, 0.0);
    EXPECT_TRUE(std::isfinite(wing_cn_increment(good, 0.5, 0.1, 0.5)));
    EXPECT_EQ(wing_cn_increment(good, 0.5, nan, 0.5), 0.0);
    EXPECT_EQ(wing_ca_increment(good, 0.5, nan, 0.5), 0.0);
}

// Induced drag is non-negative and quadratic-ish in alpha.
TEST(WingLiftAdversarial, InducedDragNonNegative) {
    const auto w = rect_wing(4.0, 0.0);
    const double d_ref = 0.5;
    EXPECT_GE(wing_ca_increment(w, 0.5, 0.0, d_ref), 0.0);
    const double ca_small = wing_ca_increment(w, 0.5, 0.05, d_ref);
    const double ca_big = wing_ca_increment(w, 0.5, 0.10, d_ref);
    EXPECT_GT(ca_big, ca_small);  // more alpha → more induced drag
}

// ---------------------------------------------------------------------------
// #9 Reproducibility — same inputs → bit-identical outputs.
// ---------------------------------------------------------------------------
TEST(WingLiftDeterminism, BitIdentical) {
    const auto w = rect_wing(5.0, 20.0);
    EXPECT_EQ(wing_lift_curve_slope_per_rad(w, 0.7),
              wing_lift_curve_slope_per_rad(w, 0.7));
    const auto c1 = wing_contribution(w, 0.7, 0.5);
    const auto c2 = wing_contribution(w, 0.7, 0.5);
    EXPECT_EQ(c1.CN_alpha_per_rad, c2.CN_alpha_per_rad);
    EXPECT_EQ(c1.x_cp_m_from_nose, c2.x_cp_m_from_nose);
}

// ---------------------------------------------------------------------------
// #5 Physics coupling — wing shifts the static-margin CP (Rule #18).
// ---------------------------------------------------------------------------
static DesignSpec make_winged_preset() {
    DesignSpec s;
    s.nose.shape           = NoseShape::Ogive;
    s.nose.length_m        = 0.50;
    s.nose.base_diameter_m = 0.55;
    s.body.length_m        = 3.77;
    s.body.diameter_m      = 0.55;
    s.fins_tail.count                = 4;
    s.fins_tail.root_chord_m         = 0.30;
    s.fins_tail.tip_chord_m          = 0.15;
    s.fins_tail.semi_span_m          = 0.30;
    s.fins_tail.sweep_length_m       = 0.10;
    s.fins_tail.position_from_nose_m = 3.90;
    s.mass_dry_kg          = 700.0;
    s.mass_propellant_kg   = 300.0;
    s.xcg_dry_m            = 2.10;
    s.xcg_full_m           = 2.30;
    s.thrust_max_N         = 5000.0;
    s.burn_time_s          = 100.0;
    return s;
}

TEST(WingLiftStaticMargin, WingChangesCpAndMargin) {
    const auto base = make_winged_preset();
    const auto r_nowing = compute_static_margin(base, 1.0);

    // A wing near mid-body (aft of CG) adds CN_alpha and pulls the CP aft.
    auto with_wing = base;
    with_wing.has_wing = true;
    with_wing.wing.count = 2;
    with_wing.wing.root_chord_m = 0.80;
    with_wing.wing.tip_chord_m = 0.40;
    with_wing.wing.span_m = 1.40;
    with_wing.wing.sweep_deg = 30.0;
    with_wing.wing.position_from_nose_m = 2.60;  // aft of CG (2.30)
    const auto r_wing = compute_static_margin(with_wing, 1.0);

    // Wing adds normal-force slope.
    EXPECT_GT(r_wing.CN_alpha_total_per_rad, r_nowing.CN_alpha_total_per_rad);
    // Wing aft of CG pulls CP aft → larger (more stable) margin.
    EXPECT_GT(r_wing.x_cp_m_from_nose, r_nowing.x_cp_m_from_nose);
    EXPECT_GT(r_wing.static_margin_calibers, r_nowing.static_margin_calibers);

    // A wing FORWARD of the CG instead pulls CP forward → less stable.
    auto fwd_wing = with_wing;
    fwd_wing.wing.position_from_nose_m = 0.80;  // forward of CG
    const auto r_fwd = compute_static_margin(fwd_wing, 1.0);
    EXPECT_LT(r_fwd.static_margin_calibers, r_wing.static_margin_calibers);
}

// ---------------------------------------------------------------------------
// Bit-exact: has_wing=false ⇒ identical to the pre-wing roll-up (Rule #20).
// ---------------------------------------------------------------------------
TEST(WingLiftStaticMargin, NoWingIsBitExact) {
    auto a = make_winged_preset();
    auto b = make_winged_preset();
    // Populate b.wing with junk but leave has_wing=false: must be ignored.
    b.has_wing = false;
    b.wing.count = 4;
    b.wing.span_m = 99.0;
    b.wing.root_chord_m = 5.0;
    const auto ra = compute_static_margin(a, 1.0);
    const auto rb = compute_static_margin(b, 1.0);
    EXPECT_EQ(ra.CN_alpha_total_per_rad, rb.CN_alpha_total_per_rad);
    EXPECT_EQ(ra.x_cp_m_from_nose, rb.x_cp_m_from_nose);
    EXPECT_EQ(ra.static_margin_calibers, rb.static_margin_calibers);
}

// ---------------------------------------------------------------------------
// Rule #72 (Approximation Regime Coverage) — SG-8 closure (J-R7.RULE72.1).
//
// Pre-fix, the wing branch was evaluated at a hardcoded Mach=0.3 regardless
// of the operator's actual cruise / max Mach. Post-fix:
//   1. Bit-exact: compute_static_margin(s, frac)               == compute_static_margin(s, frac, 0.3)
//   2. Mach-sensitive: a winged airframe at Mach 0.7 (LRASM cruise) MUST
//      yield a different SM than at Mach 0.3 (Prandtl-Glauert raises CL_α).
//   3. Wingless airframes MUST be bit-exact-identical across all Mach
//      values (no aliasing — the fin + nose branches don't see Mach).
//   4. The envelope variant picks the WORST (least-stable) sample in the
//      requested range.
//   5. Result struct exposes the Mach used (Rule #36 output provenance).
// ---------------------------------------------------------------------------

TEST(WingLiftStaticMargin, Rule72_DefaultMachIsBitExactBaseline) {
    // The default-arg overload MUST be bit-exact to passing 0.3 explicitly —
    // every pre-J-R7.RULE72.1 caller relies on this.
    auto spec = make_winged_preset();
    spec.has_wing = true;
    spec.wing.count = 2;
    spec.wing.root_chord_m = 0.80;
    spec.wing.tip_chord_m  = 0.40;
    spec.wing.span_m       = 1.40;
    spec.wing.sweep_deg    = 30.0;
    spec.wing.position_from_nose_m = 2.60;

    const auto r_default  = compute_static_margin(spec, 1.0);
    const auto r_explicit = compute_static_margin(spec, 1.0, kDefaultDesignTimeMach);

    EXPECT_DOUBLE_EQ(r_default.CN_alpha_total_per_rad, r_explicit.CN_alpha_total_per_rad);
    EXPECT_DOUBLE_EQ(r_default.x_cp_m_from_nose,       r_explicit.x_cp_m_from_nose);
    EXPECT_DOUBLE_EQ(r_default.static_margin_calibers, r_explicit.static_margin_calibers);
    EXPECT_DOUBLE_EQ(r_default.mach,                   kDefaultDesignTimeMach);
}

TEST(WingLiftStaticMargin, Rule72_MachAffectsWingedAirframe) {
    // LRASM-class scenario: cruise Mach 0.7 raises CL_alpha ~14% via
    // Prandtl-Glauert (β = sqrt(1-0.49) ≈ 0.714). The wing's contribution
    // therefore changes, shifting the SM. The exact direction depends on
    // wing-vs-CG geometry; the contract here is "SG-8 silent equivalence
    // is broken" — the two Mach values produce demonstrably different SM.
    auto spec = make_winged_preset();
    spec.has_wing = true;
    spec.wing.count = 2;
    spec.wing.root_chord_m = 0.80;
    spec.wing.tip_chord_m  = 0.40;
    spec.wing.span_m       = 1.40;
    spec.wing.sweep_deg    = 30.0;
    spec.wing.position_from_nose_m = 2.60;

    const auto r_subsonic = compute_static_margin(spec, 1.0, 0.30);
    const auto r_cruise   = compute_static_margin(spec, 1.0, 0.70);

    // The two Mach values MUST yield a measurably different result (the SG-8
    // bug was that they were silently equal). Tolerance is generous so the
    // test doesn't lock the exact Prandtl-Glauert magnitude — it only locks
    // "Mach matters now".
    EXPECT_NE(r_subsonic.static_margin_calibers,
              r_cruise.static_margin_calibers);
    EXPECT_NE(r_subsonic.CN_alpha_total_per_rad,
              r_cruise.CN_alpha_total_per_rad);
    EXPECT_NE(r_subsonic.x_cp_m_from_nose, r_cruise.x_cp_m_from_nose);
    EXPECT_DOUBLE_EQ(r_subsonic.mach, 0.30);
    EXPECT_DOUBLE_EQ(r_cruise.mach,   0.70);
}

TEST(WingLiftStaticMargin, Rule72_WinglessAirframeIsMachInvariant) {
    // No-wing path must be bit-exact-identical across ALL Mach values —
    // the fin + nose branches are Barrowman slender-body, Mach-free.
    // This protects every existing wingless rocket from any aliasing the
    // new Mach parameter could introduce.
    auto spec = make_winged_preset();
    spec.has_wing = false;
    spec.wing.count = 6;  // junk — has_wing=false, must be ignored
    spec.wing.span_m = 99.0;

    const auto r_low  = compute_static_margin(spec, 1.0, 0.30);
    const auto r_mid  = compute_static_margin(spec, 1.0, 0.85);
    const auto r_high = compute_static_margin(spec, 1.0, 2.50);

    EXPECT_EQ(r_low.CN_alpha_total_per_rad, r_mid.CN_alpha_total_per_rad);
    EXPECT_EQ(r_low.CN_alpha_total_per_rad, r_high.CN_alpha_total_per_rad);
    EXPECT_EQ(r_low.x_cp_m_from_nose,       r_mid.x_cp_m_from_nose);
    EXPECT_EQ(r_low.x_cp_m_from_nose,       r_high.x_cp_m_from_nose);
    EXPECT_EQ(r_low.static_margin_calibers, r_mid.static_margin_calibers);
    EXPECT_EQ(r_low.static_margin_calibers, r_high.static_margin_calibers);
}

TEST(WingLiftStaticMargin, Rule72_EnvelopePicksWorstSample) {
    // The envelope variant samples N points uniformly across the range and
    // returns the LEAST-stable sample. Build a vehicle whose SM is genuinely
    // Mach-sensitive (winged), sweep across a wide range, verify:
    //   * The reported `worst_case.static_margin_calibers` <= every sample.
    //   * The reported `worst_case.mach` is one of the sampled Mach values.
    //   * `samples` matches the requested N.
    auto spec = make_winged_preset();
    spec.has_wing = true;
    spec.wing.count = 2;
    spec.wing.root_chord_m = 0.80;
    spec.wing.tip_chord_m  = 0.40;
    spec.wing.span_m       = 1.40;
    spec.wing.sweep_deg    = 30.0;
    spec.wing.position_from_nose_m = 2.60;

    const int N = 11;
    const double M_lo = 0.30, M_hi = 1.50;
    const auto env = compute_static_margin_envelope(spec, 1.0, M_lo, M_hi, N);

    EXPECT_EQ(env.samples, N);
    EXPECT_DOUBLE_EQ(env.mach_min, M_lo);
    EXPECT_DOUBLE_EQ(env.mach_max, M_hi);
    EXPECT_GE(env.worst_case.mach, M_lo);
    EXPECT_LE(env.worst_case.mach, M_hi);

    // Manually verify: the worst case <= every sample's SM.
    const double dM = (M_hi - M_lo) / static_cast<double>(N - 1);
    for (int i = 0; i < N; ++i) {
        const double M = M_lo + i * dM;
        const auto   s = compute_static_margin(spec, 1.0, M);
        EXPECT_LE(env.worst_case.static_margin_calibers,
                  s.static_margin_calibers)
            << "envelope worst should be <= sample at Mach " << M;
    }
}

TEST(WingLiftStaticMargin, Rule72_EnvelopeWinglessIsConstant) {
    // Wingless airframe: every Mach sample is identical, so the envelope
    // returns the function value (constant across the range) — and it MUST
    // NOT crash on degenerate-but-trivial input.
    auto spec = make_winged_preset();
    spec.has_wing = false;

    const auto env = compute_static_margin_envelope(spec, 1.0, 0.30, 2.50, 9);
    const auto direct = compute_static_margin(spec, 1.0, 0.30);

    EXPECT_EQ(env.samples, 9);
    EXPECT_DOUBLE_EQ(env.worst_case.static_margin_calibers,
                     direct.static_margin_calibers);
}

TEST(WingLiftStaticMargin, Rule72_EnvelopeDegenerateInputFallsBackGracefully) {
    // Garbage inputs (N<2, or max<=min) must not crash. Contract: fall back
    // to a single-point eval at mach_min, report `samples=1` so the caller
    // can detect the degeneracy if they care.
    auto spec = make_winged_preset();
    spec.has_wing = false;

    // N=1 → single eval
    auto env1 = compute_static_margin_envelope(spec, 1.0, 0.5, 1.5, 1);
    EXPECT_EQ(env1.samples, 1);
    EXPECT_DOUBLE_EQ(env1.worst_case.mach, 0.5);

    // max < min → single eval at min
    auto env2 = compute_static_margin_envelope(spec, 1.0, 2.0, 1.0, 11);
    EXPECT_EQ(env2.samples, 1);
    EXPECT_DOUBLE_EQ(env2.worst_case.mach, 2.0);

    // max == min → single eval (degenerate range)
    auto env3 = compute_static_margin_envelope(spec, 1.0, 0.7, 0.7, 11);
    EXPECT_EQ(env3.samples, 1);
    EXPECT_DOUBLE_EQ(env3.worst_case.mach, 0.7);
}

TEST(WingLiftStaticMargin, Rule72_ResultExposesMachUsed) {
    // Rule #36 output provenance — every result carries the input Mach so
    // downstream UI can render "+0.4 cal @ Mach 0.9" instead of a naked
    // number with no regime context.
    auto spec = make_winged_preset();
    spec.has_wing = false;

    const auto r1 = compute_static_margin(spec, 1.0, 0.5);
    const auto r2 = compute_static_margin(spec, 1.0, 1.7);
    EXPECT_DOUBLE_EQ(r1.mach, 0.5);
    EXPECT_DOUBLE_EQ(r2.mach, 1.7);
}

TEST(WingLiftStaticMargin, Rule72_ConvenienceWrappersMatchOverload) {
    auto spec = make_winged_preset();
    spec.has_wing = true;
    spec.wing.count = 2;
    spec.wing.root_chord_m = 0.80;
    spec.wing.tip_chord_m  = 0.40;
    spec.wing.span_m       = 1.40;
    spec.wing.sweep_deg    = 30.0;
    spec.wing.position_from_nose_m = 2.60;

    // Backward-compat: legacy wrappers MUST use kDefaultDesignTimeMach.
    EXPECT_DOUBLE_EQ(
        compute_static_margin_calibers_full_tank(spec),
        compute_static_margin(spec, 1.0, kDefaultDesignTimeMach).static_margin_calibers);
    EXPECT_DOUBLE_EQ(
        compute_static_margin_calibers_dry(spec),
        compute_static_margin(spec, 0.0, kDefaultDesignTimeMach).static_margin_calibers);

    // Rule #72 Mach-aware wrappers MUST match the explicit-Mach overload.
    EXPECT_DOUBLE_EQ(
        compute_static_margin_calibers_full_tank_at_mach(spec, 0.85),
        compute_static_margin(spec, 1.0, 0.85).static_margin_calibers);
    EXPECT_DOUBLE_EQ(
        compute_static_margin_calibers_dry_at_mach(spec, 1.7),
        compute_static_margin(spec, 0.0, 1.7).static_margin_calibers);
}
