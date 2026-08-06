// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-007 @req SR-MIS-008
//
// test_mission_solvers.cpp — Per-mission-type solver tests (3.5.2).

#include "jihad/mission/area_aim.hpp"
#include "jihad/mission/cruise_planner.hpp"
#include "jihad/mission/data_collection_planner.hpp"
#include "jihad/mission/glide_solver.hpp"
#include "jihad/mission/intercept_solver.hpp"
#include "jihad/mission/trajectory_designer.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::constants::PI;
using namespace jihad::mission;

namespace {
constexpr Scalar D2R = PI / 180.0;
}  // namespace

// ---------------------------------------------------------------------------
// trajectory_designer
// ---------------------------------------------------------------------------

TEST(MissionDesigner, TripletPopulatesShapesAndKPIs) {
    DesignerInput d;
    d.launch_lat_rad = 25.0 * D2R;
    d.launch_lon_rad = 45.0 * D2R;
    d.impact_lat_rad = 30.0 * D2R;
    d.impact_lon_rad = 45.0 * D2R;
    d.burnout_altitude_m = 50000.0;

    auto trip = design_ballistic_triplet(d);
    ASSERT_EQ(trip.size(), 3u);
    EXPECT_EQ(trip[0].shape, TrajectoryShape::Lofted);
    EXPECT_EQ(trip[1].shape, TrajectoryShape::MinEnergy);
    EXPECT_EQ(trip[2].shape, TrajectoryShape::Depressed);
    for (const auto& s : trip) {
        if (s.feasible) {
            EXPECT_GT(s.kpis.range_m, 0.0);
            EXPECT_GT(s.kpis.tof_s, 0.0);
            EXPECT_GT(s.kpis.max_q_pa, 0.0);
            EXPECT_GT(s.kpis.max_g, 0.0);
        }
    }
}

TEST(MissionDesigner, KpiMaxQMonotonicInBurnoutSpeed) {
    LambertOutput slow, fast;
    slow.feasible = fast.feasible = true;
    slow.burnout_speed_mps = 1500.0;
    fast.burnout_speed_mps = 3000.0;
    slow.apogee_m = fast.apogee_m = 100000.0;
    slow.tof_s   = fast.tof_s   = 300.0;
    slow.ground_range_m = fast.ground_range_m = 500000.0;

    const auto ks = estimate_kpis_from_lambert(slow);
    const auto kf = estimate_kpis_from_lambert(fast);
    EXPECT_LT(ks.max_q_pa, kf.max_q_pa);
}

// ── max-G is rocket-aware (closes the "max_g ignores the rocket" note) ──────
//
// Pre-fix max_g = 6 + 4·√(apogee/100km) — a pure apogee heuristic that read the
// SAME value for a weak and a strong rocket on the same arc. Now max-G is the
// larger of (boost axial load = rocket T/W) and (Allen-Eggers re-entry decel).

TEST(MissionDesigner, MaxGRisesWithRocketThrust) {
    LambertOutput lam;
    lam.feasible = true;
    lam.burnout_speed_mps = 800.0;
    lam.burnout_gamma_rad = 45.0 * D2R;
    lam.apogee_m = 20000.0;

    // Same impulse (Isp·prop), different burn time ⇒ different thrust ⇒ T/W.
    auto cap_with_burn = [](Scalar burn_time_s) {
        RocketCapability c;
        c.valid = true;
        RocketStageCapability s;
        s.dry_mass_kg = 50.0;
        s.propellant_mass_kg = 50.0;
        s.isp_s = 220.0;
        s.burn_time_s = burn_time_s;
        c.stages = {s};
        return c;
    };
    const auto low_tw  = estimate_kpis_from_lambert(lam, cap_with_burn(10.0));
    const auto high_tw = estimate_kpis_from_lambert(lam, cap_with_burn(3.0));

    EXPECT_GT(high_tw.max_g, low_tw.max_g);   // the ROCKET changes max-G
    EXPECT_GT(low_tw.max_g, 0.0);
    // No-rocket on the same arc reads only the (smaller) re-entry term.
    const auto no_rocket = estimate_kpis_from_lambert(lam);
    EXPECT_GT(no_rocket.max_g, 0.0);
    EXPECT_LT(no_rocket.max_g, low_tw.max_g);
}

TEST(MissionDesigner, MaxGReentryRisesWithEntryEnergy) {
    // With no rocket, max-G is the Allen-Eggers re-entry deceleration, which
    // rises with entry velocity + steepness (β-independent by construction).
    LambertOutput shallow_slow, steep_fast;
    shallow_slow.feasible = steep_fast.feasible = true;
    shallow_slow.burnout_speed_mps = 1000.0;
    shallow_slow.burnout_gamma_rad = 20.0 * D2R;
    shallow_slow.apogee_m = 30000.0;
    steep_fast.burnout_speed_mps = 4000.0;
    steep_fast.burnout_gamma_rad = 60.0 * D2R;
    steep_fast.apogee_m = 400000.0;

    const auto k_low  = estimate_kpis_from_lambert(shallow_slow);
    const auto k_high = estimate_kpis_from_lambert(steep_fast);
    EXPECT_GT(k_high.max_g, k_low.max_g);
    EXPECT_GT(k_low.max_g, 0.0);
}

TEST(MissionDesigner, MaxGAdversarialInputsStayFinite) {
    // Degenerate Lambert + a zero-everything stage must not produce NaN/Inf
    // (Rule #12) — both terms contribute 0, max-G stays finite + non-negative.
    LambertOutput lam;
    lam.feasible = true;
    lam.burnout_speed_mps = 0.0;
    lam.burnout_gamma_rad = 0.0;
    lam.apogee_m = 0.0;
    RocketCapability degenerate;
    degenerate.valid = true;
    degenerate.stages = {RocketStageCapability{}};   // all zeros

    const auto k = estimate_kpis_from_lambert(lam, degenerate);
    EXPECT_TRUE(std::isfinite(k.max_g));
    EXPECT_GE(k.max_g, 0.0);
}

TEST(MissionDesigner, ConstraintViolationFlagsInfeasible) {
    DesignerInput d;
    d.launch_lat_rad = 25.0 * D2R;
    d.launch_lon_rad = 45.0 * D2R;
    d.impact_lat_rad = 35.0 * D2R;     // ≈ 1100 km north
    d.impact_lon_rad = 45.0 * D2R;
    d.burnout_altitude_m = 50000.0;
    d.constraints.max_q_pa = 1.0;        // impossibly tight
    auto trip = design_ballistic_triplet(d);
    for (const auto& s : trip) {
        EXPECT_FALSE(s.feasible);
        EXPECT_NE(s.infeasibility_reason.find("max-Q"), std::string::npos);
    }
}

// ---------------------------------------------------------------------------
// intercept_solver
// ---------------------------------------------------------------------------

TEST(MissionIntercept, ConstantVelocityPropagationMovesEast) {
    MovingTarget tgt;
    tgt.init_lat_rad = 0.0;
    tgt.init_lon_rad = 0.0;
    tgt.init_alt_m   = 5000.0;
    tgt.speed_mps   = 200.0;
    tgt.heading_rad = 90.0 * D2R;            // due east
    auto p = propagate_target_lla(tgt, 30.0);
    EXPECT_NEAR(p(0), 0.0, 1e-6);             // lat unchanged
    EXPECT_GT(p(1), 0.0);                     // lon increased (east)
}

TEST(MissionIntercept, ZeroDtReturnsInitialPosition) {
    MovingTarget tgt;
    tgt.init_lat_rad = 30.0 * D2R;
    tgt.init_lon_rad = 50.0 * D2R;
    auto p = propagate_target_lla(tgt, 0.0);
    EXPECT_NEAR(p(0), 30.0 * D2R, 1e-12);
    EXPECT_NEAR(p(1), 50.0 * D2R, 1e-12);
}

TEST(MissionIntercept, EstimateInterceptTimeHeadOnApproach) {
    LaunchSite ls;
    ls.lat_rad = 0.0;
    ls.lon_rad = 0.0;
    MovingTarget tgt;
    tgt.init_lat_rad = 0.0;
    tgt.init_lon_rad = 1.0 * D2R;     // ~ 111 km east
    tgt.init_alt_m   = 1000.0;
    tgt.speed_mps   = 200.0;
    tgt.heading_rad = 270.0 * D2R;    // moving west toward launch
    Scalar t = estimate_intercept_time_s(ls, tgt, 1500.0);
    EXPECT_GT(t, 0.0);
    EXPECT_LT(t, 200.0);                  // ~ 65 s expected (closing fast)
}

TEST(MissionIntercept, SolveProducesAimPoint) {
    InterceptInput in;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    in.target.init_lat_rad = 25.5 * D2R;
    in.target.init_lon_rad = 45.5 * D2R;
    in.target.init_alt_m   = 8000.0;
    in.target.speed_mps   = 250.0;
    in.target.heading_rad = 0.0;
    in.target.maneuverability_g = 4.0;
    auto sol = solve_intercept(in);
    EXPECT_GT(sol.t_intercept_s, 0.0);
    EXPECT_GT(sol.handoff_range_m, 0.0);
    EXPECT_LT(sol.handoff_range_m, sol.traj.kpis.range_m + 1.0);
}

// ---------------------------------------------------------------------------
// cruise_planner
// ---------------------------------------------------------------------------

TEST(MissionCruise, EmptyWaypointsInfeasible) {
    CruiseInput in;
    in.launch_site.lat_rad = 0.0;
    in.launch_site.lon_rad = 0.0;
    in.waypoints.cruise_alt_m = 5000.0;
    in.waypoints.cruise_mach  = 0.85;
    auto plan = plan_cruise(in);
    EXPECT_FALSE(plan.traj.feasible);
}

TEST(MissionCruise, SingleWaypointReturnsOneLeg) {
    CruiseInput in;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    jihad::Vector3 wp;
    wp << 26.0 * D2R, 46.0 * D2R, 5000.0;
    in.waypoints.waypoints_lla.push_back(wp);
    in.waypoints.cruise_alt_m = 5000.0;
    in.waypoints.cruise_mach  = 0.8;
    auto plan = plan_cruise(in);
    ASSERT_EQ(plan.legs.size(), 1u);
    EXPECT_GT(plan.total_distance_m, 100000.0);
    EXPECT_GT(plan.total_time_s, 100.0);
}

// Rule #37 (J-R7.40.5) — cruise max-heating is DERIVED (Sutton-Graves) from
// Mach + altitude, not the legacy flat 1e4. A faster cruise heats more.
TEST(MissionCruise, MaxHeatingDerivedFromMach) {
    auto fly = [](Scalar mach) {
        CruiseInput in;
        in.launch_site.lat_rad = 25.0 * D2R;
        in.launch_site.lon_rad = 45.0 * D2R;
        jihad::Vector3 wp;
        wp << 26.0 * D2R, 46.0 * D2R, 5000.0;
        in.waypoints.waypoints_lla.push_back(wp);
        in.waypoints.cruise_alt_m = 5000.0;
        in.waypoints.cruise_mach = mach;
        return plan_cruise(in).traj.kpis;
    };
    const auto slow = fly(0.5);
    const auto fast = fly(0.9);
    EXPECT_NE(slow.max_heating_w_m2, 1.0e4);          // no longer the flat constant
    EXPECT_GT(slow.max_heating_w_m2, 0.0);
    EXPECT_GT(fast.max_heating_w_m2, slow.max_heating_w_m2);  // ∝ v³
    EXPECT_GT(fast.max_q_pa, slow.max_q_pa);          // 0.5·ρ·v² also rises
}

TEST(MissionCruise, MultipleWaypointsAggregateDistance) {
    CruiseInput in;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    jihad::Vector3 wp1, wp2, wp3;
    wp1 << 26.0 * D2R, 46.0 * D2R, 5000.0;
    wp2 << 27.0 * D2R, 47.0 * D2R, 5000.0;
    wp3 << 28.0 * D2R, 48.0 * D2R, 5000.0;
    in.waypoints.waypoints_lla.push_back(wp1);
    in.waypoints.waypoints_lla.push_back(wp2);
    in.waypoints.waypoints_lla.push_back(wp3);
    in.waypoints.cruise_alt_m = 5000.0;
    in.waypoints.cruise_mach  = 0.8;
    auto plan = plan_cruise(in);
    ASSERT_EQ(plan.legs.size(), 3u);
    EXPECT_GT(plan.total_distance_m, 300000.0);
}

// ---------------------------------------------------------------------------
// glide_solver
// ---------------------------------------------------------------------------

TEST(MissionGlide, RangeScalesWithLDxAltitude) {
    GlideInput in;
    in.launch_site.lat_rad = 0.0;
    in.launch_site.lon_rad = 0.0;
    in.target.lat_rad = 0.0;
    in.target.lon_rad = 1.0 * D2R;
    in.boost_out_altitude_m = 50000.0;
    in.lift_drag_ratio = 3.0;
    auto br = estimate_glide_range(in);
    EXPECT_NEAR(br.glide_range_m, 150000.0, 1.0);   // 3 × 50 km
    EXPECT_GT(br.total_range_m, br.glide_range_m);
}

TEST(MissionGlide, OutOfReachInfeasible) {
    GlideInput in;
    in.launch_site.lat_rad = 0.0;
    in.launch_site.lon_rad = 0.0;
    in.target.lat_rad = 5.0 * D2R;            // ~ 555 km
    in.target.lon_rad = 0.0;
    in.boost_out_altitude_m = 30000.0;
    in.lift_drag_ratio = 2.0;                 // R ≈ 60 km only
    auto sol = solve_glide(in);
    EXPECT_FALSE(sol.feasible);
    EXPECT_NE(sol.infeasibility_reason.find("out of glide reach"),
               std::string::npos);
}

TEST(MissionGlide, ReachableRangeIsFeasible) {
    GlideInput in;
    in.launch_site.lat_rad = 0.0;
    in.launch_site.lon_rad = 0.0;
    in.target.lat_rad = 1.0 * D2R;            // ~ 111 km
    in.target.lon_rad = 0.0;
    in.boost_out_altitude_m = 60000.0;
    in.lift_drag_ratio = 3.0;
    auto sol = solve_glide(in);
    EXPECT_TRUE(sol.feasible) << sol.infeasibility_reason;
    EXPECT_GT(sol.kpis.tof_s, 0.0);
}

// Rule #37 (J-R7.40.2) — boost_time + KPIs are DERIVED from the vehicle's
// boost-out state, not the legacy flat constants (60 s / 60 kPa / 8 g / 4 MW).
TEST(MissionGlide, KpisDerivedFromVehicleState) {
    auto make = [](double alt, double speed, double ld) {
        GlideInput in;
        in.launch_site.lat_rad = 0.0;
        in.launch_site.lon_rad = 0.0;
        in.target.lat_rad = 0.5 * D2R;  // ~55 km — within reach
        in.target.lon_rad = 0.0;
        in.boost_out_altitude_m = alt;
        in.boost_out_speed_mps = speed;
        in.lift_drag_ratio = ld;
        in.constraints.max_q_pa = 1e9;        // don't gate this test on feasibility
        in.constraints.max_g = 1e3;
        in.constraints.max_heating_w_m2 = 1e12;
        return in;
    };

    // boost_time is NOT the flat 60 s and grows with a longer/slower boost.
    const auto br_fast = estimate_glide_range(make(60000, 2400, 3.0));
    const auto br_slow = estimate_glide_range(make(60000, 1200, 3.0));
    EXPECT_NE(br_fast.boost_time_s, 60.0);
    EXPECT_GT(br_slow.boost_time_s, br_fast.boost_time_s);  // slower ⇒ longer boost

    // max_q = 0.5·ρ·v² ⇒ a faster glide entry has higher dynamic pressure.
    const auto q_fast = solve_glide(make(60000, 2400, 3.0)).kpis.max_q_pa;
    const auto q_slow = solve_glide(make(60000, 1200, 3.0)).kpis.max_q_pa;
    EXPECT_GT(q_fast, q_slow);
    EXPECT_NE(q_fast, 60000.0);

    // max_g = sqrt(1+(1/(L/D))²) ⇒ a LOWER L/D pulls more g (steeper glide).
    const auto g_hi_ld = solve_glide(make(60000, 1800, 4.0)).kpis.max_g;
    const auto g_lo_ld = solve_glide(make(60000, 1800, 2.0)).kpis.max_g;
    EXPECT_GT(g_lo_ld, g_hi_ld);
    EXPECT_NEAR(g_lo_ld, std::sqrt(1.0 + 0.25), 1e-6);  // L/D=2 ⇒ sqrt(1.25)
    EXPECT_NE(g_lo_ld, 8.0);

    // max_heating ∝ v³ ⇒ a faster glide entry heats far more.
    const auto h_fast = solve_glide(make(60000, 2400, 3.0)).kpis.max_heating_w_m2;
    const auto h_slow = solve_glide(make(60000, 1200, 3.0)).kpis.max_heating_w_m2;
    EXPECT_GT(h_fast, h_slow);
    EXPECT_NE(h_fast, 4.0e6);
}

// ---------------------------------------------------------------------------
// area_aim
// ---------------------------------------------------------------------------

TEST(MissionArea, CircleResolvesToCenter) {
    AreaTarget t;
    t.shape = AreaShape::Circle;
    t.geometry = {30.0 * D2R, 50.0 * D2R, 1500.0};
    auto r = resolve_area_aim(t);
    EXPECT_TRUE(r.valid);
    EXPECT_NEAR(r.lat_rad, 30.0 * D2R, 1e-12);
    EXPECT_NEAR(r.lon_rad, 50.0 * D2R, 1e-12);
    EXPECT_NEAR(area_acceptance_radius_m(t), 1500.0, 1e-9);
}

TEST(MissionArea, RectangleHalfDiagonal) {
    AreaTarget t;
    t.shape = AreaShape::Rectangle;
    t.geometry = {0.0, 0.0, 300.0, 400.0};   // 3-4-5 triangle
    EXPECT_NEAR(area_acceptance_radius_m(t), 500.0, 1e-9);
}

TEST(MissionArea, PolygonCentroidWithinBounds) {
    AreaTarget t;
    t.shape = AreaShape::Polygon;
    t.geometry = {
        25.0 * D2R, 45.0 * D2R,
        26.0 * D2R, 45.0 * D2R,
        26.0 * D2R, 46.0 * D2R,
        25.0 * D2R, 46.0 * D2R,
    };
    auto r = resolve_area_aim(t);
    ASSERT_TRUE(r.valid);
    EXPECT_NEAR(r.lat_rad, 25.5 * D2R, 1e-12);
    EXPECT_NEAR(r.lon_rad, 45.5 * D2R, 1e-12);
    EXPECT_GT(area_acceptance_radius_m(t), 50000.0);   // ≥ 50 km half-diag
}

TEST(MissionArea, PolygonTooFewVerticesRejected) {
    AreaTarget t;
    t.shape = AreaShape::Polygon;
    t.geometry = {0.0, 0.0, 1.0, 1.0};
    auto r = resolve_area_aim(t);
    EXPECT_FALSE(r.valid);
}

// ---------------------------------------------------------------------------
// data_collection_planner
// ---------------------------------------------------------------------------

TEST(MissionDataCollection, BoostReturnsSingleVertical) {
    DataCollectionInput in;
    in.goal.test_kind = DataCollectionKind::Boost;
    auto out = plan_data_collection(in);
    ASSERT_EQ(out.size(), 1u);
    EXPECT_EQ(out[0].shape, TrajectoryShape::Vertical);
    EXPECT_NEAR(out[0].launch.pitch_rad, 0.0, 1e-9);
}

TEST(MissionDataCollection, FullEnvelopeReturnsThreeShapes) {
    DataCollectionInput in;
    in.goal.test_kind = DataCollectionKind::FullEnvelope;
    auto out = plan_data_collection(in);
    ASSERT_EQ(out.size(), 3u);
    EXPECT_EQ(out[0].shape, TrajectoryShape::Lofted);
    EXPECT_EQ(out[1].shape, TrajectoryShape::MinEnergy);
    EXPECT_EQ(out[2].shape, TrajectoryShape::Depressed);
}

TEST(MissionDataCollection, EnduranceReturnsCruise) {
    DataCollectionInput in;
    in.goal.test_kind = DataCollectionKind::Endurance;
    auto out = plan_data_collection(in);
    ASSERT_EQ(out.size(), 1u);
    EXPECT_EQ(out[0].shape, TrajectoryShape::Cruise);
}

// Rule #37 (J-R7.40.4) — data-collection KPIs are DERIVED from each profile's
// boost kinematics, not the legacy flat 30 kPa / 5 g / 100 kW.
TEST(MissionDataCollection, KpisDerivedFromBoostKinematics) {
    DataCollectionInput boost_in;
    boost_in.goal.test_kind = DataCollectionKind::Boost;       // v=300, t=4
    const auto boost = plan_data_collection(boost_in);
    ASSERT_EQ(boost.size(), 1u);

    DataCollectionInput env_in;
    env_in.goal.test_kind = DataCollectionKind::FullEnvelope;  // v=800, t=6 ×3
    const auto env = plan_data_collection(env_in);
    ASSERT_EQ(env.size(), 3u);

    // No KPI is the legacy flat constant any more — every one is finite + > 0.
    for (const auto& s : {boost[0], env[0], env[1], env[2]}) {
        EXPECT_NE(s.kpis.max_q_pa, 30000.0);
        EXPECT_NE(s.kpis.max_g, 5.0);
        EXPECT_NE(s.kpis.max_heating_w_m2, 1.0e5);
        EXPECT_GT(s.kpis.max_q_pa, 0.0);
        EXPECT_GT(s.kpis.max_g, 0.0);
        EXPECT_GT(s.kpis.max_heating_w_m2, 0.0);
    }

    // max_g = a_boost/g0 = v/(t·g0): the slower/short-burn Boost (300/4) is a
    // LOWER load factor than the FullEnvelope shapes (800/6).
    EXPECT_LT(boost[0].kpis.max_g, env[0].kpis.max_g);
    EXPECT_NEAR(boost[0].kpis.max_g, 300.0 / (4.0 * 9.80665), 1e-6);

    // max_heating ∝ v³: FullEnvelope (800 m/s) heats far more than Boost (300).
    EXPECT_GT(env[0].kpis.max_heating_w_m2, boost[0].kpis.max_heating_w_m2);

    // Within FullEnvelope (same v, t) a steeper climb reaches thinner air, so
    // Depressed (env[2], γ_cutoff 65°, highest burnout altitude) has a LOWER
    // boost dynamic pressure than the shallow Lofted shape (env[0], γ 20°).
    EXPECT_GT(env[0].kpis.max_q_pa, env[2].kpis.max_q_pa);

    // tof scales with apogee (burn + ballistic descent), not a flat +30 s coast:
    // env[0] apogee 25 km falls longer than env[2] apogee 5 km.
    EXPECT_GT(env[0].kpis.tof_s, env[2].kpis.tof_s);
    EXPECT_NEAR(env[0].kpis.tof_s,
                6.0 + std::sqrt(2.0 * 25000.0 / 9.80665), 1e-3);  // burn + descent
    EXPECT_NE(env[2].kpis.tof_s, 6.0 + 30.0);  // not the legacy flat coast
}
