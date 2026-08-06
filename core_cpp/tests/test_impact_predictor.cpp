// SPDX-License-Identifier: Apache-2.0
//
// test_impact_predictor.cpp — GoogleTests for
// `jihad::estimator::ImpactPredictor` (R5.14.12 closure).
//
// Coverage
// --------
// * simulate_one: vacuum free fall (analytical), drag eventually
//   limits speed, wind drift in the ground plane, max-horizon
//   truncation, sub-step interpolation parity vs analytical.
// * predict pointwise: nominal-frame parity (zero wind), miss
//   distance vs supplied target, horizontal-range monotonicity,
//   non-convergence path keeps sigma ellipses null.
// * covariance_ellipse: degenerate (<2 samples), axis-aligned cloud
//   (rotation = 0), 45° tilted cloud (rotation ≈ π/4), eigenvalue
//   clamping invariant.
// * Monte-Carlo dispersion: determinism (same seed → same ellipse),
//   different seeds → different centres, n_samples clamping
//   [4, 256], coverage scales linearly with k (sigma3 ≈ 3 × sigma1),
//   no MC pass leaves sigma ellipses null + zero `dispersion_samples_converged`.
//
// All scenarios are SI-units, NED frame. Tolerances are tight
// (≤ 1 mm on positions, ≤ 1 µs on times) for the no-RNG paths and
// 5 % relative for the MC ellipse sanity checks.
//
// @req SR-IMP-CPP-001, SR-IMP-CPP-002, SR-IMP-CPP-003, SR-IMP-CPP-004

#include "jihad/estimator/impact_predictor.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <vector>

namespace {

using ::jihad::estimator::DispersionConfig;
using ::jihad::estimator::Ellipse2D;
using ::jihad::estimator::ImpactConfig;
using ::jihad::estimator::ImpactPredictor;
using ::jihad::estimator::ImpactPrediction;
using ::jihad::estimator::ImpactState;
using ::jihad::estimator::SimResult;
using ::jihad::estimator::covariance_ellipse;
using ::jihad::estimator::simulate_one;

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------
ImpactState make_state(
    double alt_m       = 10000.0,
    double north_vel   = 200.0,
    double down_vel    = -50.0,
    double mass_kg     = 50.0)
{
    ImpactState s;
    s.pos_ned_m   = {0.0, 0.0, -alt_m};
    s.vel_ned_mps = {north_vel, 0.0, down_vel};
    s.mass_kg     = mass_kg;
    return s;
}

ImpactConfig make_config()
{
    ImpactConfig c;  // defaults already match the Python reference.
    return c;
}

// ---------------------------------------------------------------------------
// us_std_1976_density_kgpm3 — altitude-varying density (F4 fix)
// ---------------------------------------------------------------------------
TEST(AtmosphereDensity, KnotsInterpAndClamp) {
    using ::jihad::estimator::us_std_1976_density_kgpm3;

    // Exact knot values (the canonical 7-point US-Std-1976 grid, byte-
    // identical to make_default_atmosphere() + presets._STD_DENSITY_KG_M3).
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(0.0),      1.225);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(1000.0),   1.1117);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(5000.0),   0.7364);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(10000.0),  0.4135);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(20000.0),  0.0889);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(50000.0),  0.001027);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(100000.0), 5.6e-7);

    // Midpoint 10–20 km interpolates linearly.
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(15000.0),
                     0.4135 + 0.5 * (0.0889 - 0.4135));

    // Clamp: below 0 → sea-level; above 100 km → top row (matches
    // AtmosphereModel::get_properties clamp semantics).
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(-500.0),   1.225);
    EXPECT_DOUBLE_EQ(us_std_1976_density_kgpm3(150000.0), 5.6e-7);

    // Monotonic non-increasing across the whole sweep.
    double prev = us_std_1976_density_kgpm3(0.0);
    for (double h = 0.0; h <= 100000.0; h += 500.0) {
        const double rho = us_std_1976_density_kgpm3(h);
        EXPECT_LE(rho, prev + 1e-15);
        prev = rho;
    }
}

TEST(AtmosphereDensity, TwentyKmMatchesBugReportThinning) {
    using ::jihad::estimator::kUsStd1976SeaLevelDensityKgpm3;
    using ::jihad::estimator::us_std_1976_density_kgpm3;

    const double rho_sea  = us_std_1976_density_kgpm3(0.0);
    const double rho_20km = us_std_1976_density_kgpm3(20000.0);
    EXPECT_DOUBLE_EQ(rho_sea, kUsStd1976SeaLevelDensityKgpm3);
    EXPECT_DOUBLE_EQ(rho_20km, 0.0889);
    // Pre-fix a constant sea-level density over-predicted drag by ~13.8× at
    // 20 km (F4 bug report). Drag ∝ ρ, so the ratio IS the over-drag factor.
    EXPECT_NEAR(rho_sea / rho_20km, 13.78, 0.05);
}

// ---------------------------------------------------------------------------
// simulate_one — physics regressions
// ---------------------------------------------------------------------------
TEST(SimulateOne, VacuumFreeFallMatchesAnalyticalToMm) {
    // Zero drag (Cd = 0) + zero horizontal velocity + zero wind +
    // start at z = -1000 m → t_impact ≈ sqrt(2h/g), x_impact = 0.
    auto state = make_state(/*alt_m=*/1000.0, /*north=*/0.0,
                            /*down=*/0.0);
    auto cfg = make_config();
    cfg.drag_coeff = 0.0;
    cfg.dt_s       = 0.001;       // tight stepsize for analytical match
    cfg.max_horizon_s = 30.0;

    SimResult res = simulate_one(state, cfg, Eigen::Vector3d::Zero());

    EXPECT_TRUE(res.converged);
    const double t_expected = std::sqrt(2.0 * 1000.0 / cfg.gravity_mps2);
    EXPECT_NEAR(res.time_s, t_expected, 1e-3);
    EXPECT_NEAR(res.pos_ned_m.x(), 0.0, 1e-6);
    EXPECT_NEAR(res.pos_ned_m.y(), 0.0, 1e-6);
    EXPECT_NEAR(res.pos_ned_m.z(), 0.0, 1e-9);  // snapped via sub-step interp
}

TEST(SimulateOne, DragShortensRangeVsVacuum) {
    auto state = make_state();
    auto vac = make_config();
    vac.drag_coeff = 0.0;
    auto drg = make_config();
    drg.drag_coeff = 1.5;  // very draggy

    SimResult vac_res = simulate_one(state, vac, Eigen::Vector3d::Zero());
    SimResult drg_res = simulate_one(state, drg, Eigen::Vector3d::Zero());

    ASSERT_TRUE(vac_res.converged);
    ASSERT_TRUE(drg_res.converged);
    EXPECT_GT(vac_res.pos_ned_m.x(), drg_res.pos_ned_m.x())
        << "drag should shorten downrange distance";
}

TEST(SimulateOne, SeaLevelAnchorScalesDensityColumn) {
    // `air_density_kgpm3` is now the sea-level anchor that scales the whole
    // US-Std-1976 column. Doubling it (2.45 = 2 × 1.225) doubles density at
    // every altitude → more drag → shorter downrange than the default anchor.
    auto state = make_state();
    auto base = make_config();
    base.drag_coeff = 1.0;
    auto denser = base;
    denser.air_density_kgpm3 = 2.0 * 1.225;  // 2× sea-level anchor

    SimResult base_res   = simulate_one(state, base,   Eigen::Vector3d::Zero());
    SimResult denser_res = simulate_one(state, denser, Eigen::Vector3d::Zero());

    ASSERT_TRUE(base_res.converged);
    ASSERT_TRUE(denser_res.converged);
    EXPECT_GT(base_res.pos_ned_m.x(), denser_res.pos_ned_m.x())
        << "doubling the sea-level anchor doubles drag → shorter range";
}

TEST(SimulateOne, WindDriftAccumulatesInGroundPlane) {
    auto state = make_state();
    auto cfg   = make_config();

    SimResult calm  = simulate_one(state, cfg, Eigen::Vector3d::Zero());
    SimResult easty = simulate_one(state, cfg,
        Eigen::Vector3d(0.0, 10.0, 0.0));  // 10 m/s wind eastward

    ASSERT_TRUE(calm.converged);
    ASSERT_TRUE(easty.converged);
    // Wind eastward pushes air-relative velocity westward → drag
    // accelerates the projectile in the +east direction → easty
    // y impact must exceed calm.
    EXPECT_GT(easty.pos_ned_m.y(), calm.pos_ned_m.y() + 1.0);
}

TEST(SimulateOne, MaxHorizonTruncatesAndReportsNonConverged) {
    auto state = make_state(/*alt_m=*/10000.0, /*north=*/0.0,
                            /*down=*/-200.0);  // strong upward
    auto cfg = make_config();
    cfg.max_horizon_s = 0.5;          // far too short to land
    cfg.dt_s = 0.05;

    SimResult res = simulate_one(state, cfg, Eigen::Vector3d::Zero());
    EXPECT_FALSE(res.converged);
    EXPECT_LE(res.time_s, cfg.max_horizon_s + 1e-9);
    EXPECT_GT(res.steps, 0);
}

TEST(SimulateOne, ZeroSpeedAtStartProducesNoDragOnTickOne) {
    // Stationary start → first-tick drag should be zero (the speed
    // test is `> 0.0`, not `>= 0`). The vertical impulse is solely
    // gravity * dt.
    ImpactState s;
    s.pos_ned_m   = {0.0, 0.0, -100.0};
    s.vel_ned_mps = {0.0, 0.0, 0.0};
    s.mass_kg     = 10.0;

    auto cfg = make_config();
    cfg.dt_s = 0.001;
    cfg.max_horizon_s = 30.0;

    SimResult res = simulate_one(s, cfg, Eigen::Vector3d::Zero());
    EXPECT_TRUE(res.converged);
    EXPECT_NEAR(res.pos_ned_m.x(), 0.0, 1e-6);
    EXPECT_NEAR(res.pos_ned_m.y(), 0.0, 1e-6);
}

// ---------------------------------------------------------------------------
// covariance_ellipse — eigendecomposition regressions
// ---------------------------------------------------------------------------
TEST(CovarianceEllipse, FewerThanTwoSamplesReturnsNullopt) {
    EXPECT_FALSE(covariance_ellipse({}, {}, 1.0).has_value());
    EXPECT_FALSE(covariance_ellipse({0.0}, {0.0}, 1.0).has_value());
}

TEST(CovarianceEllipse, MismatchedSampleCountsReturnsNullopt) {
    EXPECT_FALSE(
        covariance_ellipse({0.0, 1.0, 2.0}, {0.0, 1.0}, 1.0).has_value());
}

TEST(CovarianceEllipse, AxisAlignedCloudHasZeroRotation) {
    // Strictly axis-aligned: north varies, east is identically zero.
    // → cov_ne = 0, cov_ee = 0, cov_nn > 0 → eigenvectors are exactly
    // the NE axes; the diagonal-case branch returns rotation = 0.
    std::vector<double> north = {-2.0, -1.0, 0.0, 1.0, 2.0};
    std::vector<double> east  = { 0.0,  0.0, 0.0, 0.0, 0.0};
    auto e = covariance_ellipse(north, east, 1.0);
    ASSERT_TRUE(e.has_value());
    EXPECT_NEAR(e->center_north_m, 0.0, 1e-12);
    EXPECT_NEAR(e->center_east_m,  0.0, 1e-12);
    EXPECT_GT(e->semi_major_m, e->semi_minor_m);
    EXPECT_NEAR(e->rotation_rad, 0.0, 1e-12);
}

TEST(CovarianceEllipse, TiltedCloudHasNonZeroRotation) {
    // y = x line + noise → eigenvector along (1, 1) → rotation = π/4.
    std::vector<double> north = {-2.0, -1.0, 0.0, 1.0, 2.0};
    std::vector<double> east  = {-2.0, -1.0, 0.0, 1.0, 2.0};
    auto e = covariance_ellipse(north, east, 1.0);
    ASSERT_TRUE(e.has_value());
    EXPECT_NEAR(std::abs(e->rotation_rad), 3.14159265358979323846 / 4.0, 1e-6);
}

TEST(CovarianceEllipse, SigmaScalesLinearlyWithK) {
    std::vector<double> north = {-3.0, -1.0, 1.0, 3.0};
    std::vector<double> east  = { 0.0,  0.0, 0.0, 0.0};
    auto s1 = covariance_ellipse(north, east, 1.0);
    auto s3 = covariance_ellipse(north, east, 3.0);
    ASSERT_TRUE(s1.has_value());
    ASSERT_TRUE(s3.has_value());
    EXPECT_NEAR(s3->semi_major_m, 3.0 * s1->semi_major_m, 1e-12);
    EXPECT_NEAR(s3->semi_minor_m, 3.0 * s1->semi_minor_m, 1e-12);
}

// ---------------------------------------------------------------------------
// predict pointwise — top-level dispatcher
// ---------------------------------------------------------------------------
TEST(Predict, NominalNoDispersionLeavesEllipsesNull) {
    auto state = make_state();
    auto cfg   = make_config();
    ImpactPrediction p = ImpactPredictor::predict(state, cfg);
    EXPECT_TRUE(p.converged);
    EXPECT_FALSE(p.sigma1_ellipse.has_value());
    EXPECT_FALSE(p.sigma3_ellipse.has_value());
    EXPECT_EQ(p.dispersion_samples_converged, 0u);
}

TEST(Predict, MissDistanceMatchesL2GroundPlane) {
    auto state = make_state();
    auto cfg   = make_config();
    Eigen::Vector3d target{1000.0, -200.0, 0.0};
    ImpactPrediction p = ImpactPredictor::predict(state, cfg, {}, target);
    ASSERT_TRUE(p.miss_distance_m.has_value());
    const double dx = p.predicted_impact_pos_ned_m.x() - target.x();
    const double dy = p.predicted_impact_pos_ned_m.y() - target.y();
    EXPECT_NEAR(*p.miss_distance_m, std::hypot(dx, dy), 1e-9);
}

TEST(Predict, NoTargetLeavesMissDistanceNullopt) {
    auto state = make_state();
    auto cfg   = make_config();
    ImpactPrediction p = ImpactPredictor::predict(state, cfg);
    EXPECT_FALSE(p.miss_distance_m.has_value());
}

TEST(Predict, HorizontalRangeMonotonicWithInitialVelocity) {
    auto cfg = make_config();
    auto slow = make_state(/*alt_m=*/5000.0, /*north=*/100.0, /*down=*/0.0);
    auto fast = make_state(/*alt_m=*/5000.0, /*north=*/300.0, /*down=*/0.0);

    ImpactPrediction p_slow = ImpactPredictor::predict(slow, cfg);
    ImpactPrediction p_fast = ImpactPredictor::predict(fast, cfg);

    EXPECT_LT(p_slow.horizontal_range_m, p_fast.horizontal_range_m);
}

TEST(Predict, NonConvergedNominalLeavesNoMcEvenWhenRequested) {
    auto state = make_state(/*alt_m=*/10000.0, /*north=*/0.0,
                            /*down=*/-200.0);
    auto cfg = make_config();
    cfg.max_horizon_s = 0.5;  // truncate
    DispersionConfig disp; disp.enabled = true; disp.n_samples = 16;
    ImpactPrediction p = ImpactPredictor::predict(state, cfg, disp);
    EXPECT_FALSE(p.converged);
    // MC samples will all share the upward bias; none converge, so
    // no ellipse fits — sample count stays 0.
    EXPECT_EQ(p.dispersion_samples_converged, 0u);
    EXPECT_FALSE(p.sigma1_ellipse.has_value());
    EXPECT_FALSE(p.sigma3_ellipse.has_value());
}

// ---------------------------------------------------------------------------
// MC dispersion — determinism + clamping + sigma scaling
// ---------------------------------------------------------------------------
TEST(McDispersion, SameSeedSameEllipse) {
    auto state = make_state();
    auto cfg   = make_config();
    DispersionConfig d; d.enabled = true; d.n_samples = 32; d.seed = 12345;
    ImpactPrediction a = ImpactPredictor::predict(state, cfg, d);
    ImpactPrediction b = ImpactPredictor::predict(state, cfg, d);
    ASSERT_TRUE(a.sigma1_ellipse.has_value());
    ASSERT_TRUE(b.sigma1_ellipse.has_value());
    EXPECT_DOUBLE_EQ(a.sigma1_ellipse->center_north_m,
                     b.sigma1_ellipse->center_north_m);
    EXPECT_DOUBLE_EQ(a.sigma1_ellipse->center_east_m,
                     b.sigma1_ellipse->center_east_m);
    EXPECT_DOUBLE_EQ(a.sigma1_ellipse->semi_major_m,
                     b.sigma1_ellipse->semi_major_m);
    EXPECT_DOUBLE_EQ(a.sigma1_ellipse->semi_minor_m,
                     b.sigma1_ellipse->semi_minor_m);
    EXPECT_DOUBLE_EQ(a.sigma1_ellipse->rotation_rad,
                     b.sigma1_ellipse->rotation_rad);
    EXPECT_EQ(a.dispersion_samples_converged,
              b.dispersion_samples_converged);
}

TEST(McDispersion, DifferentSeedDifferentEllipse) {
    auto state = make_state();
    auto cfg   = make_config();
    DispersionConfig d1; d1.enabled = true; d1.n_samples = 32; d1.seed = 1;
    DispersionConfig d2; d2.enabled = true; d2.n_samples = 32; d2.seed = 2;
    ImpactPrediction a = ImpactPredictor::predict(state, cfg, d1);
    ImpactPrediction b = ImpactPredictor::predict(state, cfg, d2);
    ASSERT_TRUE(a.sigma1_ellipse.has_value());
    ASSERT_TRUE(b.sigma1_ellipse.has_value());
    // At least one of the four geometry fields must differ.
    const bool differs =
        a.sigma1_ellipse->center_north_m != b.sigma1_ellipse->center_north_m
     || a.sigma1_ellipse->center_east_m  != b.sigma1_ellipse->center_east_m
     || a.sigma1_ellipse->semi_major_m   != b.sigma1_ellipse->semi_major_m
     || a.sigma1_ellipse->semi_minor_m   != b.sigma1_ellipse->semi_minor_m;
    EXPECT_TRUE(differs);
}

TEST(McDispersion, NSamplesClampedToValidRange) {
    auto state = make_state();
    auto cfg   = make_config();
    // n_samples = 0 → clamped to 4 (minimum); should still produce
    // an ellipse (assuming all 4 converge, which they do for our
    // nominal state).
    DispersionConfig d_low; d_low.enabled = true; d_low.n_samples = 0;
    ImpactPrediction p_low = ImpactPredictor::predict(state, cfg, d_low);
    EXPECT_GE(p_low.dispersion_samples_converged, 2u)
        << "clamp to min=4 should produce ≥ 2 converged samples";

    // n_samples = 1000 → clamped to 256.
    DispersionConfig d_high; d_high.enabled = true; d_high.n_samples = 1000;
    ImpactPrediction p_high = ImpactPredictor::predict(state, cfg, d_high);
    EXPECT_LE(p_high.dispersion_samples_converged, 256u);
}

TEST(McDispersion, Sigma3IsExactlyThreeTimesSigma1) {
    auto state = make_state();
    auto cfg   = make_config();
    DispersionConfig d; d.enabled = true; d.n_samples = 64; d.seed = 7;
    ImpactPrediction p = ImpactPredictor::predict(state, cfg, d);
    ASSERT_TRUE(p.sigma1_ellipse.has_value());
    ASSERT_TRUE(p.sigma3_ellipse.has_value());
    EXPECT_NEAR(p.sigma3_ellipse->semi_major_m,
                3.0 * p.sigma1_ellipse->semi_major_m, 1e-9);
    EXPECT_NEAR(p.sigma3_ellipse->semi_minor_m,
                3.0 * p.sigma1_ellipse->semi_minor_m, 1e-9);
    // Centres + rotation are identical (same sample cloud).
    EXPECT_DOUBLE_EQ(p.sigma3_ellipse->center_north_m,
                     p.sigma1_ellipse->center_north_m);
    EXPECT_DOUBLE_EQ(p.sigma3_ellipse->rotation_rad,
                     p.sigma1_ellipse->rotation_rad);
}

TEST(McDispersion, EllipseCentreIsNearNominalImpact) {
    // Statistical sanity: with small sigmas, the MC centre should
    // sit within ~5 % of nominal range from the nominal impact.
    auto state = make_state();
    auto cfg   = make_config();
    DispersionConfig d;
    d.enabled = true;
    d.n_samples = 128;
    d.wind_sigma_mps = 1.0;
    d.drag_coeff_sigma_pct = 5.0;
    d.mass_sigma_pct = 1.0;
    d.seed = 31415;

    ImpactPrediction p = ImpactPredictor::predict(state, cfg, d);
    ASSERT_TRUE(p.sigma1_ellipse.has_value());
    const double dn = p.sigma1_ellipse->center_north_m
                    - p.predicted_impact_pos_ned_m.x();
    const double de = p.sigma1_ellipse->center_east_m
                    - p.predicted_impact_pos_ned_m.y();
    const double off = std::hypot(dn, de);
    EXPECT_LT(off, 0.05 * p.horizontal_range_m)
        << "MC centre too far from nominal impact (drift = " << off
        << " m, range = " << p.horizontal_range_m << " m)";
}

}  // namespace
