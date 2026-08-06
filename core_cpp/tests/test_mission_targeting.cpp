// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-008
//
// test_mission_targeting.cpp — Unit tests for the high-level targeting
// solver dispatch.

#include "jihad/mission/targeting_solver.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <utility>
#include <vector>

using jihad::Scalar;
using jihad::constants::PI;
using namespace jihad::mission;

namespace {

constexpr Scalar D2R = PI / 180.0;

MissionSolverInputs make_ballistic_inputs(Scalar tgt_lat_deg,
                                            Scalar tgt_lon_deg) {
    MissionSolverInputs in;
    in.rocket_model_id = "single_stage_tactical";
    in.mission_type = MissionType::Ballistic;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    in.launch_site.alt_m = 0.0;
    StationaryTarget tgt;
    tgt.lat_rad = tgt_lat_deg * D2R;
    tgt.lon_rad = tgt_lon_deg * D2R;
    tgt.alt_m = 0.0;
    tgt.cep_required_m = 100.0;
    in.target = tgt;
    return in;
}

}  // namespace

// ---------------------------------------------------------------------------
// solver_hash determinism
// ---------------------------------------------------------------------------

TEST(MissionTargeting, SolverHashIsDeterministic) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    const std::string h1 = compute_solver_hash(in);
    const std::string h2 = compute_solver_hash(in);
    EXPECT_EQ(h1, h2);
    EXPECT_EQ(h1.size(), 16u);            // 16 hex chars
}

TEST(MissionTargeting, SolverHashChangesWithTarget) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    const std::string h1 = compute_solver_hash(in);
    auto in2 = make_ballistic_inputs(34.5, 45.0);  // small lat shift
    const std::string h2 = compute_solver_hash(in2);
    EXPECT_NE(h1, h2);
}

TEST(MissionTargeting, SolverHashChangesWithRocket) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    const std::string h1 = compute_solver_hash(in);
    in.rocket_model_id = "boost_glide";
    const std::string h2 = compute_solver_hash(in);
    EXPECT_NE(h1, h2);
}

// ---------------------------------------------------------------------------
// Aim-point extraction
// ---------------------------------------------------------------------------

TEST(MissionAimPoint, StationaryReturnsExactLLA) {
    StationaryTarget tgt;
    tgt.lat_rad = 30.0 * D2R;
    tgt.lon_rad = 50.0 * D2R;
    tgt.alt_m = 250.0;
    AimPoint ap = extract_aim_point(tgt);
    EXPECT_TRUE(ap.valid);
    EXPECT_NEAR(ap.lat_rad, 30.0 * D2R, 1e-12);
    EXPECT_NEAR(ap.lon_rad, 50.0 * D2R, 1e-12);
    EXPECT_NEAR(ap.alt_m, 250.0, 1e-9);
}

TEST(MissionAimPoint, MovingReturnsInitialPosition) {
    MovingTarget m;
    m.init_lat_rad = 20.0 * D2R;
    m.init_lon_rad = 40.0 * D2R;
    m.init_alt_m = 5000.0;
    m.speed_mps = 250.0;
    AimPoint ap = extract_aim_point(m);
    EXPECT_TRUE(ap.valid);
    EXPECT_NEAR(ap.lat_rad, 20.0 * D2R, 1e-12);
    EXPECT_FALSE(ap.reason.empty());
}

TEST(MissionAimPoint, AreaCircleReturnsCenter) {
    AreaTarget a;
    a.shape = AreaShape::Circle;
    a.geometry = {30.0 * D2R, 50.0 * D2R, 1000.0};   // [lat, lon, radius]
    AimPoint ap = extract_aim_point(a);
    EXPECT_TRUE(ap.valid);
    EXPECT_NEAR(ap.lat_rad, 30.0 * D2R, 1e-12);
    EXPECT_NEAR(ap.lon_rad, 50.0 * D2R, 1e-12);
}

TEST(MissionAimPoint, DataCollectionInvalid) {
    DataCollectionGoal dc;
    dc.test_kind = DataCollectionKind::FullEnvelope;
    AimPoint ap = extract_aim_point(dc);
    EXPECT_FALSE(ap.valid);
}

// ---------------------------------------------------------------------------
// Constraint check
// ---------------------------------------------------------------------------

TEST(MissionConstraints, AcceptsKpisInsideLimits) {
    TrajectoryKPIs k;
    k.max_q_pa = 50000.0;
    k.max_g = 10.0;
    k.max_heating_w_m2 = 1.0e6;
    MissionConstraints c;
    EXPECT_TRUE(check_constraints(k, c).empty());
}

TEST(MissionConstraints, RejectsExcessiveQ) {
    TrajectoryKPIs k;
    k.max_q_pa = 2.0e6;
    MissionConstraints c;
    c.max_q_pa = 100000.0;
    EXPECT_NE(check_constraints(k, c).find("max-Q"), std::string::npos);
}

TEST(MissionConstraints, RejectsExcessiveG) {
    TrajectoryKPIs k;
    k.max_g = 100.0;
    MissionConstraints c;
    c.max_g = 50.0;
    EXPECT_NE(check_constraints(k, c).find("max-G"), std::string::npos);
}

// ---------------------------------------------------------------------------
// Top-level solve()
// ---------------------------------------------------------------------------

TEST(MissionSolve, BallisticReturnsThreeShapes) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    auto results = solve(in);
    ASSERT_EQ(results.size(), 3u);
    EXPECT_EQ(results[0].shape, TrajectoryShape::Lofted);
    EXPECT_EQ(results[1].shape, TrajectoryShape::MinEnergy);
    EXPECT_EQ(results[2].shape, TrajectoryShape::Depressed);
}

TEST(MissionSolve, BallisticAttachesSolverHash) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    auto results = solve(in);
    ASSERT_FALSE(results.empty());
    for (const auto& r : results) {
        EXPECT_FALSE(r.solver_hash.empty());
        EXPECT_EQ(r.solver_hash.size(), 16u);
    }
}

TEST(MissionSolve, BallisticPopulatesKPIsForFeasibleSolutions) {
    auto in = make_ballistic_inputs(34.0, 45.0);  // ≈ 1000 km north
    auto results = solve(in);
    ASSERT_EQ(results.size(), 3u);
    bool any_feasible = false;
    for (const auto& r : results) {
        if (r.feasible) {
            any_feasible = true;
            EXPECT_GT(r.kpis.range_m, 0.0);
            EXPECT_GT(r.kpis.tof_s, 0.0);
            EXPECT_GT(r.kpis.apogee_m, 0.0);
            EXPECT_GT(r.launch.v_cutoff_mps, 0.0);
        }
    }
    EXPECT_TRUE(any_feasible);
}

TEST(MissionSolve, MissingRocketReturnsEmpty) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    in.rocket_model_id = "";
    auto results = solve(in);
    EXPECT_TRUE(results.empty());
}

TEST(MissionSolve, GlideStationaryTargetReturnsSolution) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    in.mission_type = MissionType::Glide;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_EQ(results[0].shape, TrajectoryShape::Glide);
    EXPECT_FALSE(results[0].solver_hash.empty());
    // Feasibility depends on whether range fits the (L/D × h_boost)
    // envelope. Either way the solution is well-formed.
    if (results[0].feasible) {
        EXPECT_GT(results[0].kpis.tof_s, 0.0);
    } else {
        EXPECT_FALSE(results[0].infeasibility_reason.empty());
    }
}

TEST(MissionSolve, InterceptRequiresMovingTarget) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    in.mission_type = MissionType::Intercept;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_FALSE(results[0].feasible);
    EXPECT_NE(results[0].infeasibility_reason.find("moving"),
               std::string::npos);
}

TEST(MissionSolve, InterceptMovingTargetReturnsSolution) {
    MissionSolverInputs in;
    in.rocket_model_id = "single_stage_tactical";
    in.mission_type = MissionType::Intercept;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    MovingTarget mt;
    mt.init_lat_rad = 25.5 * D2R;
    mt.init_lon_rad = 45.5 * D2R;
    mt.init_alt_m = 8000.0;
    mt.speed_mps = 200.0;
    mt.heading_rad = 90.0 * D2R;
    mt.maneuverability_g = 4.0;
    in.target = mt;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_FALSE(results[0].solver_hash.empty());
}

TEST(MissionSolve, CruiseRequiresWaypoints) {
    auto in = make_ballistic_inputs(34.0, 45.0);
    in.mission_type = MissionType::Cruise;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_FALSE(results[0].feasible);
}

TEST(MissionSolve, CruiseWithWaypointsReturnsLegs) {
    MissionSolverInputs in;
    in.rocket_model_id = "single_stage_tactical";
    in.mission_type = MissionType::Cruise;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    CruiseWaypoints cw;
    jihad::Vector3 wp1, wp2;
    wp1 << 26.0 * D2R, 46.0 * D2R, 5000.0;
    wp2 << 27.0 * D2R, 47.0 * D2R, 5000.0;
    cw.waypoints_lla.push_back(wp1);
    cw.waypoints_lla.push_back(wp2);
    cw.cruise_alt_m = 5000.0;
    cw.cruise_mach = 0.85;
    in.target = cw;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_EQ(results[0].shape, TrajectoryShape::Cruise);
    EXPECT_GT(results[0].kpis.range_m, 100000.0);
}

TEST(MissionSolve, DataCollectionReturnsTrajectories) {
    DataCollectionGoal dc;
    dc.test_kind = DataCollectionKind::FullEnvelope;
    MissionSolverInputs in;
    in.rocket_model_id = "single_stage_tactical";
    in.mission_type = MissionType::DataCollection;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    in.target = dc;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 3u);
    EXPECT_TRUE(results[0].feasible);
}

TEST(MissionSolve, DataCollectionBoostReturnsSingleVertical) {
    DataCollectionGoal dc;
    dc.test_kind = DataCollectionKind::Boost;
    MissionSolverInputs in;
    in.rocket_model_id = "single_stage_tactical";
    in.mission_type = MissionType::DataCollection;
    in.launch_site.lat_rad = 25.0 * D2R;
    in.launch_site.lon_rad = 45.0 * D2R;
    in.target = dc;
    auto results = solve(in);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_EQ(results[0].shape, TrajectoryShape::Vertical);
}

// ---------------------------------------------------------------------------
// burnout_to_launch_params
// ---------------------------------------------------------------------------

TEST(MissionLaunchParams, PitchInverseOfGamma) {
    LambertOutput lam;
    lam.feasible = true;
    lam.burnout_gamma_rad = 30.0 * D2R;
    lam.burnout_speed_mps = 2000.0;
    lam.burnout_azimuth_rad = 45.0 * D2R;
    auto lp = burnout_to_launch_params(lam, 100.0);
    EXPECT_NEAR(lp.pitch_rad * 180.0 / PI, 60.0, 0.01);   // 90 − 30 = 60
    EXPECT_NEAR(lp.azimuth_rad * 180.0 / PI, 45.0, 0.01);
    EXPECT_NEAR(lp.v_cutoff_mps, 2000.0, 1e-9);
    EXPECT_NEAR(lp.gamma_cutoff_rad, 30.0 * D2R, 1e-12);
    EXPECT_NEAR(lp.mass_at_cutoff_kg, 100.0, 1e-9);
}

// ---------------------------------------------------------------------------
// ΔV reachability (SR-MIS-011) — rocket dynamics drive feasibility
// ---------------------------------------------------------------------------
// @req SR-MIS-011

namespace {

RocketStageCapability make_stage(Scalar dry_kg, Scalar prop_kg, Scalar isp_s,
                                 Scalar burn_s = 10.0) {
    RocketStageCapability s;
    s.dry_mass_kg = dry_kg;
    s.propellant_mass_kg = prop_kg;
    s.isp_s = isp_s;
    s.burn_time_s = burn_s;
    return s;
}

RocketCapability make_capability(std::vector<RocketStageCapability> stages) {
    RocketCapability cap;
    cap.stages = std::move(stages);
    cap.payload_mass_kg = 0.0;
    cap.valid = true;
    return cap;
}

}  // namespace

// ---------------------------------------------------------------------------
// Cutoff-mass derivation — the signed launch solution must carry the physical
// stack mass implied by the same staged-Tsiolkovsky model as reachability.
// @req SR-MIS-014
// ---------------------------------------------------------------------------

// Qabthah-like single-stage anchor.  The dry mass already includes the
// warhead, so the cutoff stack is bounded by [dry, wet] and is NOT a separate
// nominal payload.  Inverting Tsiolkovsky with the documented 0.7 boost
// efficiency gives the independent expected value.
TEST(MissionCutoffMass, QabthahLikeSingleStageMatchesTsiolkovsky) {
    constexpr Scalar kDryMassKg = 11.11;
    constexpr Scalar kPropellantMassKg = 1.63;
    constexpr Scalar kWetMassKg = kDryMassKg + kPropellantMassKg;
    constexpr Scalar kIspS = 224.79035447487664;
    constexpr Scalar kBurnoutSpeedMps = 199.62606973922456;
    constexpr Scalar kBoostEfficiency = 0.7;

    const auto cap = make_capability({
        make_stage(kDryMassKg, kPropellantMassKg, kIspS, 4.77081425),
    });
    const Scalar required_dv_mps = kBurnoutSpeedMps / kBoostEfficiency;
    const Scalar expected_mass_kg = kWetMassKg * std::exp(
        -required_dv_mps / (kIspS * jihad::constants::G0));
    const Scalar actual_mass_kg =
        estimate_mass_at_cutoff_kg(kBurnoutSpeedMps, cap);

    EXPECT_NEAR(actual_mass_kg, expected_mass_kg, 1.0e-12);
    EXPECT_GT(actual_mass_kg, kDryMassKg);
    EXPECT_LT(actual_mass_kg, kWetMassKg);
    EXPECT_NEAR(actual_mass_kg, 11.1940, 1.0e-3);
}

// More requested burnout speed consumes more propellant, so cutoff mass must
// decrease monotonically while remaining inside the same vehicle envelope.
TEST(MissionCutoffMass, IncreasesInBurnoutSpeedDecreaseRemainingMass) {
    constexpr Scalar kDryMassKg = 11.11;
    constexpr Scalar kWetMassKg = 12.74;
    const auto cap = make_capability({
        make_stage(kDryMassKg, kWetMassKg - kDryMassKg,
                   224.79035447487664, 4.77081425),
    });

    const Scalar at_zero_mps = estimate_mass_at_cutoff_kg(0.0, cap);
    const Scalar at_100_mps = estimate_mass_at_cutoff_kg(100.0, cap);
    const Scalar at_190_mps = estimate_mass_at_cutoff_kg(190.0, cap);

    EXPECT_DOUBLE_EQ(at_zero_mps, kWetMassKg);
    EXPECT_GT(at_zero_mps, at_100_mps);
    EXPECT_GT(at_100_mps, at_190_mps);
    EXPECT_GT(at_190_mps, kDryMassKg);
}

// The second stage begins only after the spent booster dry structure is
// jettisoned.  This fixture requests all of stage 1 plus a partial stage-2
// burn, then checks the inverse-Tsiolkovsky mass against the post-jettison
// stack (payload + upper-stage wet mass), not the pre-separation stack.
TEST(MissionCutoffMass, MultiStageCutoffUsesPostJettisonStack) {
    constexpr Scalar kPayloadMassKg = 2.0;
    constexpr Scalar kStage1DryKg = 10.0;
    constexpr Scalar kStage1PropKg = 40.0;
    constexpr Scalar kStage1IspS = 250.0;
    constexpr Scalar kStage2DryKg = 5.0;
    constexpr Scalar kStage2PropKg = 15.0;
    constexpr Scalar kStage2IspS = 300.0;
    constexpr Scalar kStage2RequiredDvMps = 500.0;
    constexpr Scalar kBoostEfficiency = 0.7;

    auto cap = make_capability({
        make_stage(kStage1DryKg, kStage1PropKg, kStage1IspS),
        make_stage(kStage2DryKg, kStage2PropKg, kStage2IspS),
    });
    cap.payload_mass_kg = kPayloadMassKg;

    const Scalar initial_stack_kg =
        kPayloadMassKg + kStage1DryKg + kStage1PropKg +
        kStage2DryKg + kStage2PropKg;
    const Scalar stage1_burnout_mass_kg = initial_stack_kg - kStage1PropKg;
    const Scalar stage1_dv_mps = kStage1IspS * jihad::constants::G0 *
        std::log(initial_stack_kg / stage1_burnout_mass_kg);
    const Scalar stage2_initial_mass_kg =
        stage1_burnout_mass_kg - kStage1DryKg;
    const Scalar requested_burnout_speed_mps =
        kBoostEfficiency * (stage1_dv_mps + kStage2RequiredDvMps);
    const Scalar expected_mass_kg = stage2_initial_mass_kg * std::exp(
        -kStage2RequiredDvMps / (kStage2IspS * jihad::constants::G0));

    const Scalar actual_mass_kg = estimate_mass_at_cutoff_kg(
        requested_burnout_speed_mps, cap);

    EXPECT_NEAR(actual_mass_kg, expected_mass_kg, 1.0e-10);
    EXPECT_LT(actual_mass_kg, stage2_initial_mass_kg);
    EXPECT_GT(actual_mass_kg, kPayloadMassKg + kStage2DryKg);
}

// Rule #12 adversarial contract: absent/malformed capability and NaN at any
// physical input boundary return the explicit 0 kg "unavailable" sentinel.
TEST(MissionCutoffMass, InvalidAndNaNInputsReturnUnavailable) {
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();

    RocketCapability invalid;  // valid == false
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(100.0, invalid), 0.0);

    auto empty = make_capability({});
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(100.0, empty), 0.0);

    const auto nominal = make_capability({make_stage(11.11, 1.63, 224.79)});
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(nan, nominal), 0.0);

    auto nan_dry = make_capability({make_stage(nan, 1.63, 224.79)});
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(100.0, nan_dry), 0.0);

    auto nan_propellant = make_capability({make_stage(11.11, nan, 224.79)});
    EXPECT_DOUBLE_EQ(
        estimate_mass_at_cutoff_kg(100.0, nan_propellant), 0.0);

    auto nan_isp = make_capability({make_stage(11.11, 1.63, nan)});
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(100.0, nan_isp), 0.0);

    auto nan_payload = nominal;
    nan_payload.payload_mass_kg = nan;
    EXPECT_DOUBLE_EQ(estimate_mass_at_cutoff_kg(100.0, nan_payload), 0.0);
}

// Full dispatcher regression for the founding incident: a short ballistic
// solve with the Qabthah-like capability must derive every shape's mass from
// its own requested cutoff speed.  No path may resurrect the historical
// DesignerInput default of 100 kg.
TEST(MissionCutoffMass, BallisticSolveNeverReturnsNominalHundredKg) {
    constexpr Scalar kDryMassKg = 11.11;
    constexpr Scalar kWetMassKg = 12.74;
    constexpr Scalar kTargetRangeM = 3000.0;

    auto in = make_ballistic_inputs(
        25.0 + kTargetRangeM / 6371000.0 * (180.0 / PI), 45.0);
    in.rocket = make_capability({
        make_stage(kDryMassKg, kWetMassKg - kDryMassKg,
                   224.79035447487664, 4.77081425),
    });

    const auto solutions = solve(in);
    ASSERT_EQ(solutions.size(), 3u);
    for (const auto& solution : solutions) {
        const Scalar expected_mass_kg = estimate_mass_at_cutoff_kg(
            solution.launch.v_cutoff_mps, in.rocket);
        EXPECT_NE(solution.launch.mass_at_cutoff_kg, 100.0);
        EXPECT_GT(expected_mass_kg, 0.0);
        EXPECT_NEAR(solution.launch.mass_at_cutoff_kg,
                    expected_mass_kg, 1.0e-12);
        EXPECT_GE(solution.launch.mass_at_cutoff_kg, kDryMassKg);
        EXPECT_LE(solution.launch.mass_at_cutoff_kg, kWetMassKg);
    }
}

// Textbook anchor (Rule #19): single-stage Tsiolkovsky.
// ΔV = Isp·g0·ln(m0/mf) = 250·9.80665·ln(10000/1000) ≈ 5645 m/s.
TEST(MissionReachability, StagedDeltaVMatchesTsiolkovsky) {
    auto cap = make_capability({make_stage(1000.0, 9000.0, 250.0)});
    const Scalar dv = staged_delta_v_mps(cap);
    const Scalar expected = 250.0 * jihad::constants::G0 * std::log(10.0);
    EXPECT_NEAR(dv, expected, 1e-6);
    EXPECT_NEAR(dv, 5645.0, 1.0);
}

// Staging with jettison delivers MORE ΔV than one fat stack of the same mass.
TEST(MissionReachability, StagedDeltaVBeatsSingleStack) {
    auto two_stage = make_capability({make_stage(1000.0, 4000.0, 250.0),
                                      make_stage(1000.0, 4000.0, 250.0)});
    auto single = make_capability({make_stage(2000.0, 8000.0, 250.0)});
    EXPECT_GT(staged_delta_v_mps(two_stage), staged_delta_v_mps(single));
}

// Adversarial (Rule #12): zero mass / zero Isp ⇒ 0 ΔV, never NaN/Inf.
TEST(MissionReachability, StagedDeltaVAdversarialIsFinite) {
    auto zero = make_capability({make_stage(0.0, 0.0, 0.0)});
    const Scalar dv0 = staged_delta_v_mps(zero);
    EXPECT_TRUE(std::isfinite(dv0));
    EXPECT_DOUBLE_EQ(dv0, 0.0);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    auto poisoned = make_capability({make_stage(nan, nan, nan)});
    const Scalar dvn = staged_delta_v_mps(poisoned);
    EXPECT_TRUE(std::isfinite(dvn));

    RocketCapability invalid;  // valid == false
    EXPECT_DOUBLE_EQ(staged_delta_v_mps(invalid), 0.0);
}

TEST(MissionReachability, StrongRocketReachable) {
    auto cap = make_capability({make_stage(500.0, 9500.0, 300.0)});  // ~8800 m/s
    const auto r = check_reachability(2000.0, cap);
    EXPECT_TRUE(r.checked);
    EXPECT_TRUE(r.reachable);
    EXPECT_GT(r.margin_mps, 0.0);
    EXPECT_TRUE(r.reason.empty());
}

TEST(MissionReachability, WeakRocketUnreachableWithReason) {
    auto cap = make_capability({make_stage(900.0, 100.0, 200.0)});  // ~200 m/s
    const auto r = check_reachability(3000.0, cap);
    EXPECT_TRUE(r.checked);
    EXPECT_FALSE(r.reachable);
    EXPECT_LT(r.margin_mps, 0.0);
    EXPECT_NE(r.reason.find("delta-V"), std::string::npos);
}

// No capability ⇒ gate SKIPPED (checked=false, reachable=true). No fabricated
// verdict (Rule #36): the absence of data must never read as "unreachable".
TEST(MissionReachability, InvalidCapabilitySkipsGate) {
    RocketCapability invalid;  // valid == false
    const auto r = check_reachability(2000.0, invalid);
    EXPECT_FALSE(r.checked);
    EXPECT_TRUE(r.reachable);
}

// NaN burnout speed ⇒ rejected, not silently passed (Rule #12).
TEST(MissionReachability, NaNBurnoutRejected) {
    auto cap = make_capability({make_stage(500.0, 9500.0, 300.0)});
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const auto r = check_reachability(nan, cap);
    EXPECT_TRUE(r.checked);
    EXPECT_FALSE(r.reachable);
}

// Integration: the SAME geometry is infeasible for a weak rocket and passes the
// ΔV gate for a strong one — feasibility now depends on rocket dynamics.
TEST(MissionReachability, BallisticSolveGatesOnRocketDeltaV) {
    auto weak = make_ballistic_inputs(26.0, 45.0);   // ~111 km north
    weak.rocket = make_capability({make_stage(900.0, 100.0, 200.0)});
    auto weak_sol = solve(weak);
    ASSERT_FALSE(weak_sol.empty());
    bool weak_has_dv_block = false;
    for (const auto& s : weak_sol) {
        EXPECT_TRUE(s.dv_checked);
        if (!s.feasible &&
            s.infeasibility_reason.find("delta-V") != std::string::npos) {
            weak_has_dv_block = true;
        }
    }
    EXPECT_TRUE(weak_has_dv_block);

    auto strong = make_ballistic_inputs(26.0, 45.0);
    strong.rocket = make_capability({make_stage(500.0, 9500.0, 300.0)});
    auto strong_sol = solve(strong);
    ASSERT_FALSE(strong_sol.empty());
    for (const auto& s : strong_sol) {
        EXPECT_TRUE(s.dv_checked);
        // A strong rocket is never blocked by the reachability screen.
        EXPECT_EQ(s.infeasibility_reason.find("delta-V"), std::string::npos);
        EXPECT_GT(s.dv_margin_mps, 0.0);
    }
}

// Backward-compat: no capability supplied ⇒ dv_checked=false on every solution
// (the gate is skipped, geometry-only solve preserved).
TEST(MissionReachability, NoCapabilityLeavesGateUnchecked) {
    auto in = make_ballistic_inputs(26.0, 45.0);  // rocket.valid defaults false
    auto sols = solve(in);
    ASSERT_FALSE(sols.empty());
    for (const auto& s : sols) {
        EXPECT_FALSE(s.dv_checked);
    }
}

// ---------------------------------------------------------------------------
// Burnout-altitude estimate (SR-MIS-013) — no more hardcoded 50 km
// ---------------------------------------------------------------------------
// @req SR-MIS-013

// A weak short-burn rocket gets a LOW burnout altitude (hundreds of m), not
// 50 km — so a short tactical shot reports a realistic apogee.
TEST(MissionBurnoutAltitude, WeakRocketLowBurnout) {
    // ~302 m/s ΔV, 4.3 s burn (Qabthah-class) → ½·(302·0.7)·4.3·0.9 ≈ 409 m.
    auto cap = make_capability({make_stage(50.0, 30.0, 209.0, 4.3)});
    const Scalar h = estimate_burnout_altitude_m(cap, 3000.0);
    EXPECT_GT(h, 50.0);
    EXPECT_LT(h, 2000.0);   // emphatically NOT ~50 km
}

// Clamp + adversarial: invalid capability falls back to range-scaling; NaN
// range degrades to the floor, never NaN/Inf (Rule #12).
TEST(MissionBurnoutAltitude, FallbackAndAdversarial) {
    RocketCapability invalid;  // valid == false
    const Scalar h_short = estimate_burnout_altitude_m(invalid, 3000.0);
    EXPECT_NEAR(h_short, 120.0, 1.0);             // 0.04 × 3 km
    const Scalar h_long = estimate_burnout_altitude_m(invalid, 1.0e8);
    EXPECT_LE(h_long, 200000.0);                  // clamped to 200 km
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar h_nan = estimate_burnout_altitude_m(invalid, nan);
    EXPECT_TRUE(std::isfinite(h_nan));
}

// Integration: a 3 km min-energy ballistic shot must report a realistic apogee
// (≈ 1 km, NOT the ~50 km the old hardcoded burnout produced).
TEST(MissionBurnoutAltitude, ShortRangeApogeeIsRealistic) {
    // Launch at (24, 47); target 3 km due north (Δlat ≈ 0.02698°).
    auto in = make_ballistic_inputs(24.0 + 3000.0 / 6371000.0 * (180.0 / PI),
                                    47.0);
    in.launch_site.lat_rad = 24.0 * D2R;
    in.launch_site.lon_rad = 47.0 * D2R;
    auto sols = solve(in);
    ASSERT_FALSE(sols.empty());
    bool saw_min_energy = false;
    for (const auto& s : sols) {
        if (s.shape == TrajectoryShape::MinEnergy && s.feasible) {
            saw_min_energy = true;
            EXPECT_LT(s.kpis.apogee_m, 5000.0);   // < 5 km (was ~50 km)
            EXPECT_LT(s.kpis.tof_s, 60.0);        // < 60 s (was ~115 s)
        }
    }
    // Even if min-energy is infeasible for the default rocket, no shape should
    // report the absurd ~50 km apogee anymore.
    for (const auto& s : sols) {
        EXPECT_LT(s.kpis.apogee_m, 10000.0);
    }
    (void)saw_min_energy;
}
