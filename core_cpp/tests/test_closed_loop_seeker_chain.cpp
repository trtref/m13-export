// SPDX-License-Identifier: Apache-2.0
// test_closed_loop_seeker_chain.cpp — MAJOR-A homing-loop wiring (Zarchan Ch.3
// Fig 3.1).
//
// Two layers:
//   A. Proportional navigation CONSUMES a measured LOS rate when NavState
//      carries one (has_los_rate_meas) and otherwise uses the ideal geometric
//      rate bit-exactly (the legacy path is preserved).
//   B. ClosedLoopRunner WIRES the SeekerLosModel into the tick: with a seeker
//      config + target the last NavState carries a measured LOS rate; without
//      one it does not; the wiring is deterministic (Rule #20).
//
// @req SR-SIM-SEEKER-LOS-001 SR-CTL-TB-001 Rule #16 Rule #20

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <optional>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/sensor_models/seeker_los_model.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;
using jihad::sim::sensor_models::SeekerLosConfig;

namespace {

// Closing crossing geometry: missile at origin flying North-ish toward a
// stationary target ahead and to the East ⇒ V_c > 0 and a non-zero LOS rate,
// so proportional navigation takes the active (N·V_c·ω×R̂) branch.
gnc::NavState closing_nav() {
    gnc::NavState nav;
    nav.t = 0.0;
    nav.pos_ned = gnc::StoredVec3(0.0, 0.0, 0.0);
    nav.vel_ned = gnc::StoredVec3(300.0, 0.0, 0.0);  // 300 m/s North
    return nav;
}

std::optional<gnc::TargetState> closing_target() {
    gnc::TargetState t;
    t.has_pos_ned_launch = true;
    t.pos_ned_launch = gnc::StoredVec3(1000.0, 50.0, 0.0);
    t.moving = false;
    return t;
}

}  // namespace

// =====================================================================
// A. Proportional navigation consumes the measured LOS rate
// =====================================================================
TEST(SeekerChain, PnUsesGeometricRateWhenNoMeasurement) {
    gnc::ProportionalNavigationGuidance pn{gnc::PNConfig{}};  // filter off
    const gnc::NavState nav = closing_nav();
    const auto target = closing_target();

    const gnc::GuidanceCmd cmd = pn.compute(nav, target, /*flight_phase=*/11);
    ASSERT_TRUE(cmd.has_accel_cmd);
    ASSERT_TRUE(cmd.has_los_los_rate);

    // Independent analytic LOS rate ω_z = (R×V_rel)_z / |R|².
    const Vector3 R(1000.0, 50.0, 0.0);
    const Vector3 V_rel(-300.0, 0.0, 0.0);  // target stationary − missile vel
    const Scalar omega_z = (R.x() * V_rel.y() - R.y() * V_rel.x()) /
                           R.squaredNorm();
    EXPECT_NEAR(cmd.los_los_rate.z(), omega_z, 1e-9);  // ideal geometry
}

TEST(SeekerChain, PnConsumesMeasuredLosRate) {
    gnc::ProportionalNavigationGuidance pn_geom{gnc::PNConfig{}};
    gnc::ProportionalNavigationGuidance pn_meas{gnc::PNConfig{}};

    const auto target = closing_target();
    const gnc::NavState nav = closing_nav();
    const gnc::GuidanceCmd cmd_geom =
        pn_geom.compute(nav, target, /*flight_phase=*/11);

    // Inject a measured LOS rate that is deliberately different from the
    // geometric one (a seeker would have added noise + filtered it).
    gnc::NavState nav_meas = nav;
    nav_meas.has_los_rate_meas = true;
    nav_meas.los_rate_meas_ned = gnc::StoredVec3(0.0, 0.0, 0.05);
    const gnc::GuidanceCmd cmd_meas =
        pn_meas.compute(nav_meas, target, /*flight_phase=*/11);

    ASSERT_TRUE(cmd_meas.has_accel_cmd);
    // PN echoes the LOS rate it actually used into the command — it must be the
    // measurement, not the geometric rate (proves consumption).
    EXPECT_NEAR(cmd_meas.los_los_rate.z(), 0.05, 1e-12);
    EXPECT_GT(std::abs(cmd_meas.los_los_rate.z() - cmd_geom.los_los_rate.z()),
              0.01);
    // A different LOS rate ⇒ a different acceleration command.
    const Scalar cmd_delta =
        (Vector3(cmd_meas.accel_cmd_ned) - Vector3(cmd_geom.accel_cmd_ned)).norm();
    EXPECT_GT(cmd_delta, 1.0);
}

// =====================================================================
// B. ClosedLoopRunner wiring
// =====================================================================
namespace {

struct ChainFixture {
    DefaultSimBundle bundle;
    std::shared_ptr<gnc::TruthNavigation> nav;
    std::shared_ptr<gnc::ProportionalNavigationGuidance> guidance;
    std::shared_ptr<gnc::PassthroughAutopilot> autopilot;
    std::shared_ptr<gnc::BallisticPassthroughAllocator> allocator;

    ChainFixture() : bundle(build_default_simulator(SimConfig{})) {
        nav = std::make_shared<gnc::TruthNavigation>();
        guidance =
            std::make_shared<gnc::ProportionalNavigationGuidance>(gnc::PNConfig{});
        autopilot = std::make_shared<gnc::PassthroughAutopilot>();
        allocator =
            std::make_shared<gnc::BallisticPassthroughAllocator>(Vector4::Zero());
        bundle.simulator->initialize(Vector3(0.0, 0.0, -5000.0),
                                     Vector3(500.0, 0.0, 0.0),
                                     Vector4(1.0, 0.0, 0.0, 0.0),
                                     Vector3::Zero());
    }

    static gnc::TargetState target() {
        gnc::TargetState t;
        t.has_pos_ned_launch = true;
        t.pos_ned_launch = gnc::StoredVec3(2000.0, 0.0, -5300.0);
        t.moving = false;
        return t;
    }
};

}  // namespace

TEST(SeekerChain, RunnerWithoutSeekerHasNoMeasuredRate) {
    ChainFixture fix;
    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target());
    runner.run();
    EXPECT_FALSE(runner.uses_seeker_los());
    EXPECT_FALSE(runner.last_nav().has_los_rate_meas);
}

TEST(SeekerChain, RunnerWithSeekerPopulatesMeasuredRate) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;  // Zarchan Ch.7 nominal memory factor
    cfg.seed = 4242;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(),
                            /*imu_config=*/std::nullopt,
                            /*rates=*/std::nullopt,
                            /*seeker_los=*/cfg);
    runner.run();

    EXPECT_TRUE(runner.uses_seeker_los());
    EXPECT_TRUE(runner.last_nav().has_los_rate_meas);
    const gnc::StoredVec3 r = runner.last_nav().los_rate_meas_ned;
    EXPECT_TRUE(std::isfinite(r.x()) && std::isfinite(r.y()) &&
                std::isfinite(r.z()));
}

// J-R7.CH8.1 — a GATING seeker that cannot acquire the target (max_range far
// below the ~2 km engagement) produces NO measured LOS, and the runner flags
// NavState::seeker_gated so guidance coasts (no ideal-truth fallback).
TEST(SeekerChain, RunnerGatingSeekerOutOfRangeNeverAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.max_range_m = 50.0;  // target is ~2 km away → always out of range
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(),
                            /*imu_config=*/std::nullopt,
                            /*rates=*/std::nullopt,
                            /*seeker_los=*/cfg);
    runner.run();

    EXPECT_TRUE(runner.uses_seeker_los());
    EXPECT_TRUE(runner.seeker_gating_active());
    // Never acquired ⇒ no measured rate, but the gating flag IS set so PN coasts
    // (it must NOT fall back to the ideal truth LOS).
    EXPECT_FALSE(runner.last_nav().has_los_rate_meas);
    EXPECT_TRUE(runner.last_nav().seeker_gated);
    EXPECT_EQ(runner.seeker_fires(), 0);  // seeker_fires now counts ACQUIRED
}

// J-R7.CH8.1 — a GATING seeker with a wide-enough envelope DOES acquire the
// ~2 km target: it measures + the gating flag is set (so a later break-lock
// would coast, but here it tracks).
TEST(SeekerChain, RunnerGatingSeekerWideEnvelopeAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.max_range_m = 10000.0;             // well beyond the ~2 km target
    cfg.fov_half_angle_rad = 1.2;          // ~69° wide cone
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(),
                            /*imu_config=*/std::nullopt,
                            /*rates=*/std::nullopt,
                            /*seeker_los=*/cfg);
    runner.run();

    EXPECT_TRUE(runner.seeker_gating_active());
    EXPECT_TRUE(runner.last_nav().has_los_rate_meas);  // acquired + measured
    EXPECT_GT(runner.seeker_fires(), 0);
}

// J-R7.CH8.2 — a GATING seeker whose range-dependent SNR at the ~2 km
// engagement is far below threshold (FOV + range gates OFF, so ONLY the SNR
// gate governs) NEVER acquires → NavState::seeker_gated → PN coasts. The live
// analogue of the post-run report's FailReason::SnrTooLow (Skolnik R^-n).
TEST(SeekerChain, RunnerSnrLimitedSeekerNeverAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.nominal_snr_db = 0.0;
    cfg.reference_range_m = 200.0;  // SNR gate ON; FOV + range gates OFF
    cfg.range_snr_exponent = 6.0;
    cfg.snr_threshold_db = 50.0;    // lock range ~29 m ≪ the ~2 km target
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();

    EXPECT_TRUE(runner.seeker_gating_active());
    EXPECT_FALSE(runner.last_nav().has_los_rate_meas);
    EXPECT_TRUE(runner.last_nav().seeker_gated);
    EXPECT_EQ(runner.seeker_fires(), 0);  // SNR never met threshold
}

// J-R7.CH8.2 — a strong-SNR seeker (same FOV + range gates OFF) DOES lock the
// ~2 km target across the engagement (no SNR false negative).
TEST(SeekerChain, RunnerStrongSnrSeekerAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.nominal_snr_db = 40.0;
    cfg.reference_range_m = 5000.0;  // SNR ≫ threshold across the engagement
    cfg.range_snr_exponent = 2.0;
    cfg.snr_threshold_db = 5.0;
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();

    EXPECT_TRUE(runner.seeker_gating_active());
    EXPECT_TRUE(runner.last_nav().has_los_rate_meas);
    EXPECT_GT(runner.seeker_fires(), 0);
}

// J-R7.CH8.3 — a spectrally-blind seeker (RF under jamming) NEVER acquires
// regardless of geometry → NavState::seeker_gated → PN coasts → miss. The live
// analogue of the post-run report's FailReason::Jammed (shared spectral gate).
TEST(SeekerChain, RunnerJammedRfSeekerNeverAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindRFActive;
    cfg.countermeasure = true;  // jammer → spectrally blind (FOV/range OFF)
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();

    EXPECT_TRUE(runner.seeker_gating_active());
    EXPECT_FALSE(runner.last_nav().has_los_rate_meas);
    EXPECT_TRUE(runner.last_nav().seeker_gated);
    EXPECT_EQ(runner.seeker_fires(), 0);  // jammed → never detected
}

// J-R7.CH8.3 — the SAME RF seeker WITHOUT jamming acquires (no spectral false
// negative; jamming alone caused the miss above).
TEST(SeekerChain, RunnerUnjammedRfSeekerAcquires) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindRFActive;
    cfg.countermeasure = false;  // no jammer → spectrally available
    cfg.los_rate_filter_beta = 0.0;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();

    EXPECT_TRUE(runner.seeker_gating_active());
    EXPECT_TRUE(runner.last_nav().has_los_rate_meas);
    EXPECT_GT(runner.seeker_fires(), 0);
}

// J-R7.CH8.4 — a GIMBALLED seeker with a narrow travel envelope gates samples
// the wide envelope keeps (the gimbal cannot mechanically follow the LOS off
// boresight). Relative assertion — robust to the exact engagement geometry.
TEST(SeekerChain, RunnerGimballedNarrowEnvelopeGatesVsWide) {
    auto fires = [](Scalar limit_rad) {
        ChainFixture fix;
        SeekerLosConfig cfg;
        cfg.is_gimballed = true;
        cfg.gimbal_az_limit_rad = limit_rad;
        cfg.gimbal_el_limit_rad = limit_rad;
        cfg.los_rate_filter_beta = 0.0;
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator,
                                ChainFixture::target(), std::nullopt,
                                std::nullopt, cfg);
        runner.run();
        return runner.seeker_fires();
    };
    const auto wide = fires(1.5);      // ~86° — tracks throughout
    const auto narrow = fires(0.001);  // ~0.06° — gimbal can't follow
    EXPECT_GT(wide, 0u);
    EXPECT_LT(narrow, wide);  // the narrow envelope gated samples
}

// J-R7.CH8.5 — a dense, persistent, pre-deployed smoke screen large enough to
// envelop the whole engagement collapses the LOS transmittance every sample →
// the seeker NEVER locks (Beer-Lambert obscuration), vs a clear LOS that does.
TEST(SeekerChain, RunnerDenseSmokeBlocksLock) {
    auto fires = [](bool with_smoke) {
        ChainFixture fix;
        SeekerLosConfig cfg;
        cfg.fov_half_angle_rad = 1.2;  // wide so FOV does not gate
        cfg.los_rate_filter_beta = 0.0;
        if (with_smoke) {
            jihad::gnc::SmokeInstance inst;
            inst.deploy_time_s = -100.0;  // pre-deployed defender screen
            // Centre the screen ON the engagement (Down ≈ -5150). The
            // ChainFixture launches at (0,0,-5000) toward (2000,0,-5300), so the
            // whole LOS sits at ~5 km altitude. A sea-level screen (Down=0) misses
            // it — its closest approach to the LOS is ~5093 m, just outside the
            // 5 km radius — which is why this used to NOT block the lock. Placing
            // the centre at the engagement midpoint puts both endpoints ~1 km
            // inside the 5 km cloud so the LOS is fully obscured.
            inst.deploy_position_m = Eigen::Vector3d(1000.0, 0.0, -5150.0);
            inst.spec.kind = jihad::gnc::SmokeKind::WhitePhosphorus;
            inst.spec.initial_density_kg_m3 = 10.0;
            inst.spec.expansion_rate_m_s = 100.0;       // radius 5 km by t=0
            inst.spec.max_radius_m = 5000.0;            // envelops the engagement
            inst.spec.density_decay_tau_s = 100000.0;   // effectively persistent
            inst.spec.drift_velocity_x_m_s = 0.0;
            inst.spec.drift_velocity_y_m_s = 0.0;
            inst.spec.drift_velocity_z_m_s = 0.0;
            cfg.smoke_screens.push_back(inst);
        }
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator,
                                ChainFixture::target(), std::nullopt,
                                std::nullopt, cfg);
        runner.run();
        return runner.seeker_fires();
    };
    const auto clear = fires(false);
    const auto smoke = fires(true);
    EXPECT_GT(clear, 0u);
    EXPECT_EQ(smoke, 0u);  // a persistent screen over the engagement → no lock
}

TEST(SeekerChain, RunnerSeekerWiringIsDeterministic) {
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 2e-3;
    cfg.angle_bias_sigma_rad = 5e-4;
    cfg.los_rate_filter_beta = 0.85;
    cfg.seed = 777;

    auto run_once = [&cfg]() {
        ChainFixture fix;
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator,
                                ChainFixture::target(), std::nullopt,
                                std::nullopt, cfg);
        runner.run();
        return runner.last_nav().los_rate_meas_ned;
    };

    const gnc::StoredVec3 a = run_once();
    const gnc::StoredVec3 b = run_once();
    EXPECT_EQ(a.x(), b.x());  // bit-identical (Rule #20), not approximate
    EXPECT_EQ(a.y(), b.y());
    EXPECT_EQ(a.z(), b.z());
}

// =====================================================================
// C. Seeker sample-rate decoupling — Zarchan Ch.7 "Ts/H must be a large
//    integer" (J-R7.CH7.4). The seeker samples at a FIXED Ts decoupled from
//    the integration step H; the filter is driven with that fixed Ts.
// @req SR-SIM-SEEKER-LOS-004 Rule #16 Rule #20 Rule #32
// =====================================================================

// Legacy default (no sample_interval_s) ⇒ stride 0 ⇒ the seeker samples every
// guidance tick — the bit-exact pre-J-R7.CH7.4 path.
TEST(SeekerChain, RunnerSeekerLegacySamplesEveryTick) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.seed = 4242;  // sample_interval_s defaults to 0 (every-tick sentinel)

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();
    EXPECT_EQ(runner.seeker_stride(), 0);
    EXPECT_EQ(runner.seeker_sample_interval_s(), 0.0);
    ASSERT_GT(runner.tick_count(), 1);
    // Single-rate: the seeker fires on every guidance tick.
    EXPECT_EQ(runner.seeker_fires(), runner.tick_count());
}

// Fixed Ts = 0.05 s with dt = 0.01 s ⇒ stride 5: the seeker samples once every
// 5 integration ticks (Ts/H = 5), NOT every tick, and the filter runs at the
// fixed 0.05 s. This is the core decoupling the fix delivers.
TEST(SeekerChain, RunnerSeekerSamplesAtStrideNotEveryTick) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.sample_interval_s = 0.05;  // dt = 0.01 ⇒ Ts/H = 5 (Zarchan integer ratio)
    cfg.seed = 4242;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();

    EXPECT_EQ(runner.seeker_stride(), 5);
    EXPECT_NEAR(runner.seeker_sample_interval_s(), 0.05, 1e-12);
    ASSERT_GT(runner.tick_count(), 1);
    // Fires on ticks 0, 5, 10, … ⇒ (T-1)/stride + 1 samples (integer division).
    const int expected = (runner.tick_count() - 1) / 5 + 1;
    EXPECT_EQ(runner.seeker_fires(), expected);
    // Strictly fewer than every-tick — the sample-and-hold is now modelled.
    EXPECT_LT(runner.seeker_fires(), runner.tick_count());
    EXPECT_TRUE(runner.last_nav().has_los_rate_meas);
}

// A positive Ts that is NOT an integer multiple of dt is a config error
// (Zarchan: Ts/H must be an integer) — fail loud at the gate (Rule #13).
TEST(SeekerChain, RunnerRejectsNonIntegerSampleInterval) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.sample_interval_s = 0.015;  // dt = 0.01 ⇒ 1.5×, not an integer multiple

    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance,
                         fix.autopilot, fix.allocator, ChainFixture::target(),
                         std::nullopt, std::nullopt, cfg),
        std::invalid_argument);
}

// Ts beyond the seeker envelope (> 0.1 s) is rejected by the model ctor and
// propagates out of the runner ctor (Rule #32 + Rule #13).
TEST(SeekerChain, RunnerRejectsOutOfEnvelopeSampleInterval) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.sample_interval_s = 0.2;  // > kSeekerLosSampleIntervalMaxS (0.1 s)

    EXPECT_THROW(
        ClosedLoopRunner(*fix.bundle.simulator, fix.nav, fix.guidance,
                         fix.autopilot, fix.allocator, ChainFixture::target(),
                         std::nullopt, std::nullopt, cfg),
        std::invalid_argument);
}

// Determinism (Rule #20): a fixed-Ts seeker run is bit-identical across runs.
TEST(SeekerChain, RunnerSeekerStrideIsDeterministic) {
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 2e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.sample_interval_s = 0.05;
    cfg.seed = 777;

    auto run_once = [&cfg]() {
        ChainFixture fix;
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator,
                                ChainFixture::target(), std::nullopt,
                                std::nullopt, cfg);
        runner.run();
        return runner.last_nav().los_rate_meas_ned;
    };
    const gnc::StoredVec3 a = run_once();
    const gnc::StoredVec3 b = run_once();
    EXPECT_EQ(a.x(), b.x());
    EXPECT_EQ(a.y(), b.y());
    EXPECT_EQ(a.z(), b.z());
}

// =====================================================================
// D. Target-maneuver estimator (Zarchan Ch.7 Listing 7.4) — J-R7.CH7.5.
//    APN/OPN consume the ESTIMATE (NavState::target_accel_est_ned) when wired.
// @req SR-GUI-TGT-MANEUVER-001 SR-GUI-TGT-MANEUVER-002 Rule #16 Rule #20
// =====================================================================

// APN consumes the estimated target accel from NavState when present (the
// runtime-reach proof: the estimate actually changes the command).
TEST(SeekerChain, ApnConsumesTargetAccelEstimate) {
    gnc::AugmentedPnGuidance apn_truth{gnc::PNConfig{}};  // use_apn forced true
    gnc::AugmentedPnGuidance apn_est{gnc::PNConfig{}};

    const auto target = closing_target();      // default truth accel = 0
    const gnc::NavState nav = closing_nav();
    const gnc::GuidanceCmd cmd_truth = apn_truth.compute(nav, target, 11);

    // Inject a large estimated maneuver perpendicular to the LOS (R is in the
    // x-y plane, so a z-axis maneuver is fully LOS-perpendicular).
    gnc::NavState nav_est = nav;
    nav_est.has_target_accel_est = true;
    nav_est.target_accel_est_ned = gnc::StoredVec3(0.0, 0.0, 60.0);
    const gnc::GuidanceCmd cmd_est = apn_est.compute(nav_est, target, 11);

    ASSERT_TRUE(cmd_truth.has_accel_cmd && cmd_est.has_accel_cmd);
    const Scalar delta =
        (Vector3(cmd_est.accel_cmd_ned) - Vector3(cmd_truth.accel_cmd_ned)).norm();
    EXPECT_GT(delta, 1.0)
        << "APN must consume NavState::target_accel_est_ned when present";
}

TEST(SeekerChain, RunnerWithEstimatorPopulatesTargetAccel) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.estimate_target_maneuver = true;  // opt-in (Zarchan Ch.7 Listing 7.4)
    cfg.seed = 4242;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();
    EXPECT_TRUE(runner.uses_target_maneuver_estimator());
    EXPECT_TRUE(runner.last_nav().has_target_accel_est);
    const gnc::StoredVec3 a = runner.last_nav().target_accel_est_ned;
    EXPECT_TRUE(std::isfinite(a.x()) && std::isfinite(a.y()) &&
                std::isfinite(a.z()));
}

TEST(SeekerChain, RunnerWithoutEstimatorHasNoTargetAccel) {
    ChainFixture fix;
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    // estimate_target_maneuver defaults to false.
    cfg.seed = 4242;

    ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                            fix.autopilot, fix.allocator,
                            ChainFixture::target(), std::nullopt, std::nullopt,
                            cfg);
    runner.run();
    EXPECT_FALSE(runner.uses_target_maneuver_estimator());
    EXPECT_FALSE(runner.last_nav().has_target_accel_est);
}

TEST(SeekerChain, RunnerEstimatorIsDeterministic) {
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 2e-3;
    cfg.los_rate_filter_beta = 0.8;
    cfg.estimate_target_maneuver = true;
    cfg.seed = 777;

    auto run_once = [&cfg]() {
        ChainFixture fix;
        ClosedLoopRunner runner(*fix.bundle.simulator, fix.nav, fix.guidance,
                                fix.autopilot, fix.allocator,
                                ChainFixture::target(), std::nullopt,
                                std::nullopt, cfg);
        runner.run();
        return runner.last_nav().target_accel_est_ned;
    };
    const gnc::StoredVec3 a = run_once();
    const gnc::StoredVec3 b = run_once();
    EXPECT_EQ(a.x(), b.x());
    EXPECT_EQ(a.y(), b.y());
    EXPECT_EQ(a.z(), b.z());
}
