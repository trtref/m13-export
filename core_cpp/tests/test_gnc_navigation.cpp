// SPDX-License-Identifier: Apache-2.0
// test_gnc_navigation.cpp — GoogleTest unit tests for navigation backends.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::gnc::CKF15NavConfig;
using jihad::gnc::CKF15Navigation;
using jihad::gnc::EKF15NavConfig;
using jihad::gnc::EKF15Navigation;
using jihad::gnc::EKF22NavConfig;
using jihad::gnc::EKF22Navigation;
using jihad::gnc::EstimatorChainNavigation;
using jihad::gnc::NavState;
using jihad::gnc::NoisyTruthConfig;
using jihad::gnc::NoisyTruthNavigation;
using jihad::gnc::SimSnapshot;
using jihad::gnc::StoredVec3;
using jihad::gnc::StoredVec4;
using jihad::gnc::TruthNavigation;
using jihad::gnc::UKF15NavConfig;
using jihad::gnc::UKF15Navigation;

namespace {
class CountingNavigationImu final : public jihad::hal::IIMU {
public:
  jihad::hal::HalStatus init() override { return jihad::hal::HalStatus::OK; }
  jihad::hal::ImuSample read() override {
    ++reads;
    jihad::hal::ImuSample sample;
    sample.status = jihad::hal::HalStatus::OK;
    sample.gyro_rad_s = {0.01, -0.02, 0.03};
    sample.accel_m_s2 = {0.0, 0.0, -9.80665};
    sample.timestamp_us = static_cast<jihad::hal::Timestamp>(reads * 10000);
    sample.sample_count = static_cast<std::uint32_t>(reads);
    return sample;
  }
  double nominal_rate_hz() const override { return 100.0; }
  const char *name() const override { return "counting-navigation-imu"; }
  int reads = 0;
};
} // namespace

// ===========================================================================
// Helpers
// ===========================================================================
static SimSnapshot make_truth_snapshot() {
  SimSnapshot s;
  s.position = Vector3(100.0, 200.0, -1500.0); // NED, alt = +1500 m
  s.velocity = Vector3(50.0, 0.0, -30.0);
  s.quaternion = Vector4(0.9962, 0.0, 0.0872, 0.0);
  s.angular_velocity = Vector3(0.05, 0.1, -0.02);
  s.mass = 130.0;
  s.thrust = 5000.0;
  return s;
}

static NoisyTruthConfig make_zero_noise_config(std::uint64_t seed) {
  NoisyTruthConfig cfg;
  cfg.seed = seed;
  cfg.sig_accel_bias_x = 0.0;
  cfg.sig_accel_bias_y = 0.0;
  cfg.sig_accel_bias_z = 0.0;
  cfg.sig_gyro_bias_x = 0.0;
  cfg.sig_gyro_bias_y = 0.0;
  cfg.sig_gyro_bias_z = 0.0;
  cfg.sig_accel_noise = 0.0;
  cfg.sig_gyro_noise = 0.0;
  cfg.sig_pos_noise = 0.0;
  cfg.sig_vel_noise = 0.0;
  cfg.sig_quat_noise = 0.0;
  return cfg;
}

TEST(EstimatorChainNavigation, PropagatesSharedImuToEveryChildEstimator) {
  jihad::gnc::ChainStageConfig stage;
  stage.backend_id = "ekf15";
  stage.flight_phase = -1;
  stage.enabled = true;
  EstimatorChainNavigation nav(false, {stage}, 1234);
  CountingNavigationImu imu;
  ASSERT_EQ(imu.init(), jihad::hal::HalStatus::OK);
  nav.set_imu(&imu);

  SimSnapshot snapshot = make_truth_snapshot();
  snapshot.has_accel_body = true;
  snapshot.accel_body = Vector3(0.0, 0.0, -9.80665);
  (void)nav.update(0.0, snapshot);   // estimator bootstrap
  (void)nav.update(0.01, snapshot);  // first predict must read shared IIMU

  EXPECT_GT(imu.reads, 0)
      << "chain child fell back to SimSnapshot truth instead of shared IIMU";
}

template <typename NavT>
static NavState run_navigation_series(NavT &nav, const SimSnapshot &sample,
                                      Scalar dt, int steps) {
  NavState ns = nav.update(0.0, sample);
  Scalar t = 0.0;
  for (int i = 1; i <= steps; ++i) {
    t += dt;
    ns = nav.update(t, sample);
  }
  return ns;
}

// ===========================================================================
// TruthNavigation
// ===========================================================================
TEST(TruthNav, NameAndPassthrough) {
  TruthNavigation nav(false);
  EXPECT_STREQ(nav.name(), "truth");

  auto s = make_truth_snapshot();
  NavState ns = nav.update(2.5, s);

  EXPECT_DOUBLE_EQ(ns.t, 2.5);
  EXPECT_TRUE(ns.pos_ned.isApprox(s.position));
  EXPECT_TRUE(ns.vel_ned.isApprox(s.velocity));
  EXPECT_TRUE(ns.quat.isApprox(s.quaternion));
  EXPECT_TRUE(ns.omega_body.isApprox(s.angular_velocity));
  EXPECT_DOUBLE_EQ(ns.mass, 130.0);
  EXPECT_DOUBLE_EQ(ns.thrust, 5000.0);
  EXPECT_DOUBLE_EQ(ns.alt, 1500.0); // -z = +alt
  EXPECT_FALSE(ns.has_accel_body);  // truth doesn't fabricate accel
}

TEST(TruthNav, LongRangeAltitude) {
  TruthNavigation nav(true);

  SimSnapshot s = make_truth_snapshot();
  s.long_range_mode = true;
  s.altitude_km = 25.0;
  s.has_altitude_km = true;
  s.vel_ned_launch = Vector3(60.0, 5.0, -40.0);
  s.has_vel_ned_launch = true;

  NavState ns = nav.update(1.0, s);
  EXPECT_DOUBLE_EQ(ns.alt, 25000.0);
  EXPECT_TRUE(ns.vel_ned.isApprox(s.vel_ned_launch));
}

// ===========================================================================
// NoisyTruthNavigation
// ===========================================================================
TEST(NoisyNav, BiasesPersistAcrossUpdates) {
  NoisyTruthConfig cfg;
  cfg.seed = 42;
  NoisyTruthNavigation nav(false, cfg);

  Vector3 b1 = nav.accel_bias();
  Vector3 g1 = nav.gyro_bias();

  auto s = make_truth_snapshot();
  for (int i = 0; i < 50; ++i) {
    nav.update(0.001 * i, s);
  }
  EXPECT_TRUE(b1.isApprox(nav.accel_bias()));
  EXPECT_TRUE(g1.isApprox(nav.gyro_bias()));
}

// Rule #20 (Determinism) / J-R7.49 — an OMITTED seed must default to a FIXED
// canonical value, NOT the wall clock. Before the fix `pick_noisy_seed` used
// `high_resolution_clock::now().time_since_epoch()`, so two identical-input
// un-seeded runs produced DIFFERENT noise (non-reproducible, F16). These
// guard that an un-seeded NoisyTruth is now bit-identical across constructions.
TEST(NoisyNav, UnseededIsReproducible) {
  NoisyTruthConfig cfg; // seed deliberately left as std::nullopt
  NoisyTruthNavigation a(false, cfg);
  NoisyTruthNavigation b(false, cfg);

  // Biases are drawn from the RNG at construction — a wall-clock fallback
  // would make these differ between a and b.
  EXPECT_TRUE(a.accel_bias().isApprox(b.accel_bias()));
  EXPECT_TRUE(a.gyro_bias().isApprox(b.gyro_bias()));

  // The per-update noisy output must track bit-for-bit too.
  auto s = make_truth_snapshot();
  for (int i = 0; i < 25; ++i) {
    NavState na = a.update(0.01 * i, s);
    NavState nb = b.update(0.01 * i, s);
    EXPECT_TRUE(na.pos_ned.isApprox(nb.pos_ned));
    EXPECT_TRUE(na.vel_ned.isApprox(nb.vel_ned));
  }
}

TEST(NoisyNav, UnseededEqualsExplicitCanonicalSeed) {
  // The fixed canonical default must equal an explicit "NOISY" seed so the
  // contract is documented + greppable (mirrors navigation.cpp resolve_seed).
  NoisyTruthConfig with_default; // nullopt → canonical
  NoisyTruthConfig with_explicit;
  with_explicit.seed = 0x4E4F495359ULL; // "NOISY"
  NoisyTruthNavigation a(false, with_default);
  NoisyTruthNavigation b(false, with_explicit);
  EXPECT_TRUE(a.accel_bias().isApprox(b.accel_bias()));
  EXPECT_TRUE(a.gyro_bias().isApprox(b.gyro_bias()));
}

TEST(NoisyNav, ResetResamplesBiases) {
  NoisyTruthConfig cfg;
  cfg.seed = 12345;
  NoisyTruthNavigation nav(false, cfg);

  Vector3 b1 = nav.accel_bias();
  nav.reset();
  Vector3 b2 = nav.accel_bias();
  // Statistically should differ; tolerate the (vanishingly rare) tie.
  EXPECT_FALSE(b1.isApprox(b2, 1e-12));
}

TEST(NoisyNav, GpsRateGatesPosition) {
  NoisyTruthConfig cfg;
  cfg.seed = 7;
  cfg.gps_update_hz = 10.0; // 100 ms period
  cfg.sig_pos_noise = 1.0;
  cfg.sig_vel_noise = 0.0;
  cfg.sig_quat_noise = 0.0;
  cfg.sig_gyro_noise = 0.0;
  cfg.sig_accel_noise = 0.0;
  NoisyTruthNavigation nav(false, cfg);

  auto s = make_truth_snapshot();
  NavState ns1 = nav.update(0.0, s);
  // Same input within GPS period → identical pos_ned (zero-order hold)
  NavState ns2 = nav.update(0.05, s);
  EXPECT_TRUE(ns1.pos_ned.isApprox(ns2.pos_ned));
  // After period crosses → new noise sample
  NavState ns3 = nav.update(0.15, s);
  EXPECT_FALSE(ns1.pos_ned.isApprox(ns3.pos_ned, 1e-12));
}

TEST(NoisyNav, MeanConvergesToTruth) {
  NoisyTruthConfig cfg;
  cfg.seed = 1;
  cfg.sig_accel_bias_x = 0.0; // disable biases
  cfg.sig_accel_bias_y = 0.0;
  cfg.sig_accel_bias_z = 0.0;
  cfg.sig_gyro_bias_x = 0.0;
  cfg.sig_gyro_bias_y = 0.0;
  cfg.sig_gyro_bias_z = 0.0;
  cfg.sig_pos_noise = 1.0;
  cfg.sig_vel_noise = 0.5;
  // This exercises the per-sample GPS noise *statistics* (zero-mean), so it
  // needs a fresh draw every tick (max independent samples). The C1 fix
  // (J-R7.50) made the default cadence 10 Hz, which would hold each fix for
  // 100 ticks and collapse N=5000 ticks → 50 fixes; set 0.0 (no gating)
  // explicitly to keep testing the noise model rather than the rate gate.
  cfg.gps_update_hz = 0.0;
  NoisyTruthNavigation nav(false, cfg);

  auto s = make_truth_snapshot();
  Vector3 sum_pos = Vector3::Zero();
  constexpr int N = 5000;
  for (int i = 0; i < N; ++i) {
    sum_pos += nav.update(0.001 * i, s).pos_ned;
  }
  Vector3 mean_pos = sum_pos / static_cast<double>(N);
  // SE of mean = sigma / sqrt(N) = 1.0 / sqrt(5000) ≈ 0.014 → 5σ tolerance.
  for (int i = 0; i < 3; ++i) {
    EXPECT_NEAR(mean_pos(i), s.position(i), 0.07);
  }
}

// C1 fix (J-R7.50): the default GPS cadence must be a real GNSS rate, not 0
// (every tick). An every-tick GPS re-draws a fresh σ fix each integration
// step, so the injected noise energy scales with the sim step dt — the exact
// dt-dependence Zarchan Ch.4 (Noise Analysis) warns against. The BOM u-blox
// ZED-F9P runs 10 Hz; this matches the EKF/UKF/CKF NavConfig defaults too.
TEST(NoisyNav, DefaultGpsRateIsPhysicalNotEveryTick) {
  NoisyTruthConfig cfg;
  EXPECT_DOUBLE_EQ(cfg.gps_update_hz, 10.0);
  EXPECT_GT(cfg.gps_update_hz, 0.0); // 0.0 = every-tick = the C1 bug
}

// C1 fix (J-R7.50, Zarchan Ch.4): the injected GPS noise ENERGY must be
// invariant to the simulator step dt. A real receiver emits fixes at a fixed
// cadence (gps_update_hz), not once per integration step. We count the number
// of fresh GPS position fixes over a fixed 1-second wall-clock window at two
// different tick rates and assert the count is the same (≈10). Before the fix
// (default 0.0 = every tick) this was 100 fixes at dt=10 ms vs 1000 at dt=1 ms
// — the effective measurement information rate (and noise energy) scaled
// with dt.
TEST(NoisyNav, GpsFixCountIsDtIndependent) {
  auto count_fresh_fixes = [](Scalar dt, int n_steps) {
    NoisyTruthConfig cfg; // default gps_update_hz = 10.0 (C1 fix)
    cfg.seed = 4242;
    cfg.sig_pos_noise = 1.0;
    cfg.sig_vel_noise = 0.0;
    cfg.sig_quat_noise = 0.0;
    cfg.sig_gyro_noise = 0.0;
    cfg.sig_accel_noise = 0.0;
    NoisyTruthNavigation nav(false, cfg);
    auto s = make_truth_snapshot();
    Vector3 prev = Vector3::Zero();
    bool first = true;
    int fresh = 0;
    for (int i = 0; i < n_steps; ++i) {
      Vector3 p = nav.update(dt * static_cast<Scalar>(i), s).pos_ned;
      if (first || !p.isApprox(prev)) {
        ++fresh;
        prev = p;
        first = false;
      }
    }
    return fresh;
  };
  const int fixes_100hz = count_fresh_fixes(0.01, 100);  // 1 s @ 100 Hz tick
  const int fixes_1khz = count_fresh_fixes(0.001, 1000); // 1 s @ 1 kHz tick
  // 10 Hz cadence over 1 s ⇒ ~10 fixes regardless of the integration step.
  EXPECT_NEAR(fixes_100hz, 10, 1);
  EXPECT_NEAR(fixes_1khz, 10, 1);
  const int diff = fixes_100hz > fixes_1khz ? fixes_100hz - fixes_1khz
                                            : fixes_1khz - fixes_100hz;
  EXPECT_LE(diff, 1); // dt-independent (was 900 before the fix)
}

TEST(NoisyNav, AccelMeasurementIncludesBias) {
  NoisyTruthConfig cfg;
  cfg.seed = 9;
  cfg.sig_accel_bias_x = 0.1;
  cfg.sig_accel_bias_y = 0.1;
  cfg.sig_accel_bias_z = 0.1;
  cfg.sig_accel_noise = 0.0; // no white noise → bias is pure
  cfg.sig_gyro_noise = 0.0;
  cfg.sig_pos_noise = 0.0;
  cfg.sig_vel_noise = 0.0;
  cfg.sig_quat_noise = 0.0;
  NoisyTruthNavigation nav(false, cfg);

  auto s = make_truth_snapshot();
  NavState ns = nav.update(0.0, s);
  ASSERT_TRUE(ns.has_accel_body);
  EXPECT_TRUE(ns.accel_body.isApprox(nav.accel_bias()));
}

TEST(NoisyNav, ImuFullScaleLimitsReachNavigationOutput) {
  NoisyTruthConfig cfg = make_zero_noise_config(91);
  cfg.imu_accel_limit_m_s2 = 2.0;
  cfg.imu_gyro_limit_rad_s = 0.04;
  NoisyTruthNavigation nav(false, cfg);

  auto s = make_truth_snapshot();
  s.has_accel_body = true;
  s.accel_body = StoredVec3(9.0, -3.0, 1.0);
  s.angular_velocity = StoredVec3(0.2, -0.1, 0.02);
  const NavState ns = nav.update(0.0, s);

  EXPECT_TRUE(ns.accel_body.isApprox(Vector3(2.0, -2.0, 1.0)));
  EXPECT_TRUE(ns.omega_body.isApprox(Vector3(0.04, -0.04, 0.02)));
}

TEST(NoisyNav, ImuUpdateRateHoldsNavigationMeasurement) {
  NoisyTruthConfig cfg = make_zero_noise_config(92);
  cfg.imu_update_hz = 10.0;
  NoisyTruthNavigation nav(false, cfg);

  auto s = make_truth_snapshot();
  s.has_accel_body = true;
  s.accel_body = StoredVec3(1.0, 2.0, 3.0);
  s.angular_velocity = StoredVec3(0.01, 0.02, 0.03);
  const NavState first = nav.update(0.0, s);

  s.accel_body = StoredVec3(7.0, 8.0, 9.0);
  s.angular_velocity = StoredVec3(0.07, 0.08, 0.09);
  const NavState held = nav.update(0.05, s);
  const NavState refreshed = nav.update(0.11, s);

  EXPECT_TRUE(held.accel_body.isApprox(first.accel_body));
  EXPECT_TRUE(held.omega_body.isApprox(first.omega_body));
  EXPECT_TRUE(refreshed.accel_body.isApprox(Vector3(7.0, 8.0, 9.0)));
  EXPECT_TRUE(refreshed.omega_body.isApprox(Vector3(0.07, 0.08, 0.09)));
}

TEST(NoisyNav, ImuBandwidthAttenuatesNavigationStep) {
  NoisyTruthConfig raw_cfg = make_zero_noise_config(93);
  NoisyTruthConfig filtered_cfg = raw_cfg;
  filtered_cfg.imu_bandwidth_hz = 1.0;
  NoisyTruthNavigation raw(false, raw_cfg);
  NoisyTruthNavigation filtered(false, filtered_cfg);

  auto s = make_truth_snapshot();
  s.has_accel_body = true;
  s.accel_body = StoredVec3::Zero();
  s.angular_velocity = StoredVec3::Zero();
  raw.update(0.0, s);
  filtered.update(0.0, s);

  s.accel_body = StoredVec3(10.0, 0.0, 0.0);
  s.angular_velocity = StoredVec3(1.0, 0.0, 0.0);
  const NavState raw_step = raw.update(0.01, s);
  const NavState filtered_step = filtered.update(0.01, s);

  EXPECT_DOUBLE_EQ(raw_step.accel_body(0), 10.0);
  EXPECT_DOUBLE_EQ(raw_step.omega_body(0), 1.0);
  EXPECT_GT(filtered_step.accel_body(0), 0.0);
  EXPECT_LT(filtered_step.accel_body(0), raw_step.accel_body(0));
  EXPECT_GT(filtered_step.omega_body(0), 0.0);
  EXPECT_LT(filtered_step.omega_body(0), raw_step.omega_body(0));
}

// ===========================================================================
// EKF15Navigation — Phase 8 wiring (now backed by jihad::nav::Ekf15)
// ===========================================================================
TEST(EKF15, FirstUpdateInitializesFromTruth) {
  EKF15Navigation nav;
  SimSnapshot s;
  s.position = StoredVec3(10.0, 20.0, -100.0);
  s.velocity = StoredVec3(2.0, 0.0, -1.0);
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_NEAR(ns.pos_ned(0), 10.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(1), 20.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(2), -100.0, 1e-9);
  EXPECT_NEAR(ns.vel_ned(0), 2.0, 1e-9);
  EXPECT_EQ(std::string(nav.name()), "ekf15");
}

TEST(EKF15, TracksTruthOverShortHorizon) {
  // No measurement noise → EKF should track sim_state extremely tightly.
  EKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 10.0;
  cfg.baro_update_hz = 20.0;
  cfg.gate_innovations = false;
  cfg.seed = 42;
  EKF15Navigation nav(false, cfg);

  Scalar dt = 0.01;
  for (int k = 0; k <= 100; ++k) {
    Scalar t = k * dt;
    SimSnapshot s;
    // Stationary truth: pos=0, vel=0, quat=identity, accel=-g (rest).
    s.has_accel_body = true;
    s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
    nav.update(t, s);
  }

  NavState last = nav.update(1.0, [] {
    SimSnapshot s;
    s.has_accel_body = true;
    s.accel_body = StoredVec3(0, 0, -9.80665);
    return s;
  }());
  EXPECT_LT(last.pos_ned.norm(), 1.0);
  EXPECT_LT(last.vel_ned.norm(), 0.5);
}

TEST(EKF15, SensorNoiseSeedAndFilterRHaveIndependentInfluence) {
  // Run-wire name: NavigationParams.sensor_noise_seed. The factory maps that
  // field onto this native config's generic `seed` member.
  auto cfg = EKF15NavConfig{};
  cfg.seed = 73;
  cfg.add_measurement_noise = true;
  cfg.gps_update_hz = 100.0;
  cfg.baro_update_hz = 0.0;
  cfg.gps_pos_noise_sigma_m = 5.0;
  cfg.gps_vel_noise_sigma_m_s = 0.5;
  cfg.gps_pos_sigma_m = 2.0;
  cfg.gps_vel_sigma_m_s = 0.2;

  auto other_seed_cfg = cfg;
  other_seed_cfg.seed = 74;
  auto high_r_cfg = cfg;
  high_r_cfg.gps_pos_sigma_m = 20.0;

  EKF15Navigation canonical(false, cfg);
  EKF15Navigation other_seed(false, other_seed_cfg);
  EKF15Navigation high_r(false, high_r_cfg);
  const auto sample = make_truth_snapshot();
  (void)canonical.update(0.0, sample);
  (void)other_seed.update(0.0, sample);
  (void)high_r.update(0.0, sample);
  const auto a = canonical.update(0.01, sample);
  const auto b = other_seed.update(0.01, sample);
  const auto r = high_r.update(0.01, sample);

  EXPECT_FALSE(a.pos_ned.isApprox(b.pos_ned, 1e-12));
  EXPECT_FALSE(a.pos_ned.isApprox(r.pos_ned, 1e-12));
  EXPECT_DOUBLE_EQ(cfg.gps_pos_noise_sigma_m,
                   high_r_cfg.gps_pos_noise_sigma_m);
}

TEST(EKF15, GpsInstallationCalibrationIsCompensatedAtFilterEpoch) {
  EKF15NavConfig baseline_cfg;
  baseline_cfg.gps_update_hz = 10.0;
  baseline_cfg.baro_update_hz = 0.0;
  baseline_cfg.gate_innovations = false;
  baseline_cfg.add_measurement_noise = false;
  baseline_cfg.seed = 77;

  EKF15NavConfig installed_cfg = baseline_cfg;
  installed_cfg.sensor_model.gps_lever_arm_body_m =
      StoredVec3(2.0, -0.5, 0.25);
  installed_cfg.sensor_model.gps_latency_s = 0.2;

  EKF15Navigation baseline(false, baseline_cfg);
  EKF15Navigation installed_a(false, installed_cfg);
  EKF15Navigation installed_b(false, installed_cfg);
  SimSnapshot s = make_truth_snapshot();
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  baseline.update(0.0, s);
  installed_a.update(0.0, s);
  installed_b.update(0.0, s);
  const NavState base = baseline.update(0.1, s);
  const NavState a = installed_a.update(0.1, s);
  const NavState b = installed_b.update(0.1, s);

  // The receiver still owns a delayed antenna measurement, but the Kalman
  // wrapper knows both the latency and lever arm and must align that PVT to
  // the current IMU/CG epoch before updating its current-state filter.
  EXPECT_TRUE(a.pos_ned.isApprox(base.pos_ned, 1e-12));
  EXPECT_TRUE(a.vel_ned.isApprox(base.vel_ned, 1e-12));
  EXPECT_TRUE(a.pos_ned.isApprox(b.pos_ned, 1e-15));
  EXPECT_TRUE(a.vel_ned.isApprox(b.vel_ned, 1e-15));
}

TEST(EKF15, MagneticInstallationCalibrationMovesAttitude) {
  EKF15NavConfig baseline_cfg;
  baseline_cfg.gps_update_hz = 0.0;
  baseline_cfg.baro_update_hz = 0.0;
  baseline_cfg.mag_update_hz = 10.0;
  baseline_cfg.mag_sigma_nt = 100.0;
  baseline_cfg.synthesize_mag = true;
  baseline_cfg.gate_innovations = false;
  baseline_cfg.add_measurement_noise = false;
  baseline_cfg.seed = 91;
  EKF15NavConfig distorted_cfg = baseline_cfg;
  distorted_cfg.sensor_model.mag_hard_iron_body_nt =
      StoredVec3(5000.0, -2500.0, 1000.0);
  distorted_cfg.sensor_model.mag_soft_iron_xy = 0.15;

  EKF15Navigation baseline(false, baseline_cfg);
  EKF15Navigation distorted(false, distorted_cfg);
  SimSnapshot s = make_truth_snapshot();
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  baseline.update(0.0, s);
  distorted.update(0.0, s);
  const NavState base = baseline.update(0.1, s);
  const NavState changed = distorted.update(0.1, s);
  EXPECT_GT((changed.quat - base.quat).norm(), 1e-8);
}

// Rule #112 / J-NAV-GPS-OUTAGE-REACQ — a planned GNSS outage must not make
// the first returning physical fix look like an outlier merely because the
// filter propagated on IMU alone.  Recovery inflates P from elapsed outage
// kinematics; it never copies plant truth into the nominal state.
TEST(EKF15, FirstGpsFixAfterOutageReopensCovarianceAndIsAccepted) {
  EKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 10.0;
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = true;
  cfg.reacquire_att_sigma_rad = 0.2;
  cfg.reacquire_gyro_bias_sigma_rad_s = 0.02;
  cfg.seed = 42;
  EKF15Navigation nav(false, cfg);

  SimSnapshot truth;
  truth.position = StoredVec3::Zero();
  truth.velocity = StoredVec3::Zero();
  truth.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  truth.has_accel_body = true;
  truth.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  truth.baro_available = false;
  nav.update(0.0, truth);

  SimSnapshot outage = truth;
  outage.gps_available = false;
  outage.accel_body = StoredVec3(5.0, 0.0, -9.80665);
  NavState drifted;
  for (int k = 1; k <= 40; ++k) {
    drifted = nav.update(0.1 * static_cast<Scalar>(k), outage);
  }
  ASSERT_GT(std::abs(drifted.pos_ned(0)), 20.0);
  ASSERT_GT(std::abs(drifted.vel_ned(0)), 10.0);

  const int rejected_before = nav.diagnostics_snapshot().rejections_total;
  const NavState corrected = nav.update(4.1, truth);
  const auto diagnostics = nav.diagnostics_snapshot();

  EXPECT_EQ(diagnostics.rejections_total, rejected_before);
  EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Healthy);
  EXPECT_LT(std::abs(corrected.pos_ned(0)), std::abs(drifted.pos_ned(0)));
  EXPECT_LT(std::abs(corrected.vel_ned(0)), std::abs(drifted.vel_ned(0)));
}

// A rejected GNSS sample is not a fix. Cadence attempts continue at 10 Hz,
// while the accepted-fix epoch must remain frozen so outage covariance grows
// until the physical measurement can re-enter the chi-square gate. An
// accepted barometer sample on the same tick must not mask the GNSS lockout.
TEST(EKF15, RejectedGpsAttemptsDoNotResetAcceptedFixOutageClock) {
  EKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 10.0;
  cfg.baro_update_hz = 10.0;
  cfg.gate_innovations = true;
  cfg.reacquire_att_sigma_rad = 0.5;
  cfg.reacquire_gyro_bias_sigma_rad_s = 0.05;
  cfg.reacquire_rejection_accum_threshold = 30.0;
  cfg.reacquire_rejection_decay = 0.9;
  cfg.seed = 42;
  EKF15Navigation nav(false, cfg);

  SimSnapshot truth;
  truth.position = StoredVec3::Zero();
  truth.velocity = StoredVec3::Zero();
  truth.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  truth.has_accel_body = true;
  truth.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  nav.update(0.0, truth);

  // One large unmodelled impulse pushes the first scheduled GNSS innovation
  // outside the gate. Subsequent modest IMU bias keeps propagation drifting
  // while zero-position/velocity GNSS remains physically available.
  SimSnapshot biased = truth;
  biased.accel_body = StoredVec3(100.0, 0.0, -9.80665);
  (void)nav.update(0.1, biased);
  biased.accel_body = StoredVec3(5.0, 0.0, -9.80665);
  for (int k = 2; k <= 80; ++k) {
    (void)nav.update(0.1 * static_cast<Scalar>(k), biased);
  }

  const auto diagnostics = nav.diagnostics_snapshot();
  EXPECT_GT(diagnostics.gps.rejected, 0);
  EXPECT_GT(diagnostics.gps.accepted, 0)
      << "outage covariance never reopened the GNSS innovation gate";
  EXPECT_LT(nav.update(8.1, truth).pos_ned.norm(), 100.0);
}

// A no-aid scheduler tick provides no evidence that a rejected solution has
// recovered.  Health therefore stays Degraded until an actual aid is accepted.
TEST(EKF15, NoAidingTickDoesNotEraseDegradedHealth) {
  EKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 10.0;
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = true;
  cfg.seed = 42;
  EKF15Navigation nav(false, cfg);

  SimSnapshot truth;
  truth.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  truth.has_accel_body = true;
  truth.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  truth.baro_available = false;
  nav.update(0.0, truth);

  SimSnapshot outlier = truth;
  outlier.position = StoredVec3(1000.0, 0.0, 0.0);
  nav.update(0.1, outlier);
  ASSERT_EQ(nav.diagnostics_snapshot().health,
            jihad::gnc::NavigationHealth::Degraded);

  SimSnapshot no_aid = truth;
  no_aid.gps_available = false;
  nav.update(0.2, no_aid);
  EXPECT_EQ(nav.diagnostics_snapshot().health,
            jihad::gnc::NavigationHealth::Degraded);
}

// NHC is a steady/free-flight pseudo-measurement. Applying it while the motor
// is producing a commanded boost manoeuvre falsely rotates the attitude
// estimate toward the instantaneous velocity and feeds that error back into
// control. The physical phase, rather than elapsed time, owns eligibility.
TEST(EKF15, AttitudePseudoMeasurementIsGatedUntilBurnout) {
  EKF15NavConfig with_nhc;
  with_nhc.add_measurement_noise = false;
  with_nhc.gps_update_hz = 0.0;
  with_nhc.baro_update_hz = 0.0;
  with_nhc.mag_update_hz = 0.0;
  with_nhc.velocity_attitude_aoa_tol_rad = 0.105;
  with_nhc.velocity_attitude_min_speed_m_s = 30.0;
  with_nhc.seed = 42;
  EKF15NavConfig without_nhc = with_nhc;
  without_nhc.velocity_attitude_aoa_tol_rad = 0.0;

  EKF15Navigation gated(false, with_nhc);
  EKF15Navigation reference(false, without_nhc);
  SimSnapshot s;
  s.velocity = StoredVec3(100.0, 40.0, 0.0);
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  s.gps_available = false;
  s.baro_available = false;
  s.mag_available = false;
  s.flight_phase =
      static_cast<int>(jihad::dynamics::FlightPhase::PoweredAscent);

  gated.update(0.0, s);
  reference.update(0.0, s);
  const NavState powered_gated = gated.update(0.01, s);
  const NavState powered_reference = reference.update(0.01, s);
  EXPECT_TRUE(powered_gated.vel_ned.isApprox(powered_reference.vel_ned, 0.0));
  EXPECT_TRUE(powered_gated.quat.isApprox(powered_reference.quat, 0.0));
  EXPECT_TRUE(
      gated.ekf().covariance().isApprox(reference.ekf().covariance(), 0.0));

  s.flight_phase = static_cast<int>(jihad::dynamics::FlightPhase::CoastAscent);
  const NavState coast_gated = gated.update(0.02, s);
  const NavState coast_reference = reference.update(0.02, s);
  EXPECT_GT((coast_gated.quat - coast_reference.quat).norm(), 1e-6);
}

// The real-flight sensor-only carrier must forward the same physical phase;
// otherwise simulation would be fixed while the board still applied NHC in
// boost.
TEST(EKF15, FlightInputCarriesPhaseIntoPseudoMeasurementGate) {
  EKF15NavConfig with_nhc;
  with_nhc.add_measurement_noise = false;
  with_nhc.gps_update_hz = 0.0;
  with_nhc.baro_update_hz = 0.0;
  with_nhc.mag_update_hz = 0.0;
  with_nhc.velocity_attitude_aoa_tol_rad = 0.105;
  with_nhc.velocity_attitude_min_speed_m_s = 30.0;
  with_nhc.seed = 42;
  EKF15NavConfig without_nhc = with_nhc;
  without_nhc.velocity_attitude_aoa_tol_rad = 0.0;

  EKF15Navigation gated(false, with_nhc);
  EKF15Navigation reference(false, without_nhc);
  jihad::gnc::FlightNavInput input;
  input.imu_valid = true;
  input.accel_body_m_s2 = StoredVec3(0.0, 0.0, -9.80665);
  input.imu_sample_time_s = 0.0;
  input.gps_valid = true;
  input.gps_sample_time_s = 0.0;
  input.gps_velocity_ned_m_s = StoredVec3(100.0, 40.0, 0.0);
  input.alignment_valid = true;
  input.alignment_sample_time_s = 0.0;
  input.flight_phase =
      static_cast<int>(jihad::dynamics::FlightPhase::PoweredAscent);
  gated.update_flight(0.0, input);
  reference.update_flight(0.0, input);

  input.gps_valid = false;
  input.imu_sample_time_s = 0.01;
  const NavState powered_gated = gated.update_flight(0.01, input);
  const NavState powered_reference = reference.update_flight(0.01, input);
  EXPECT_TRUE(powered_gated.quat.isApprox(powered_reference.quat, 0.0));

  input.flight_phase =
      static_cast<int>(jihad::dynamics::FlightPhase::CoastAscent);
  input.imu_sample_time_s = 0.02;
  const NavState coast_gated = gated.update_flight(0.02, input);
  const NavState coast_reference = reference.update_flight(0.02, input);
  EXPECT_GT((coast_gated.quat - coast_reference.quat).norm(), 1e-6);
}

TEST(EKF15, FDIRRecoversFromDivergentImuBias) {
  EKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 0.0; // remove aiding so bias drives the prediction path
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = false;
  cfg.seed = 7;
  cfg.max_position_norm_m = 1.0;
  cfg.max_velocity_norm_m_s = 2.0;
  EKF15Navigation nav(false, cfg);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_TRUE(ns.pos_ned.isApprox(Vector3::Zero()));

  SimSnapshot biased = s;
  // Persistent x bias should force IMU-driven divergence unless FDIR recovers.
  biased.accel_body = StoredVec3(500.0, 0.0, -9.80665);

  constexpr Scalar dt = 0.01;
  for (int i = 1; i <= 300; ++i) {
    ns = nav.update(dt * static_cast<Scalar>(i), biased);
    EXPECT_TRUE(ns.pos_ned.allFinite());
    EXPECT_LT(ns.pos_ned.norm(), cfg.max_position_norm_m + 1.0e-6);
  }

  EXPECT_LT(std::abs(ns.pos_ned(0)), cfg.max_position_norm_m);
  EXPECT_LT(std::abs(ns.vel_ned(0)), 2.0);
}

TEST(UKF15, FDIRRecoversFromDivergentImuBias) {
  UKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 0.0; // remove aiding so bias drives the prediction path
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = false;
  cfg.seed = 7;
  cfg.max_position_norm_m = 1.0;
  cfg.max_velocity_norm_m_s = 2.0;
  UKF15Navigation nav(false, cfg);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_TRUE(ns.pos_ned.isApprox(Vector3::Zero()));

  SimSnapshot biased = s;
  // Persistent x bias should force IMU-driven divergence unless FDIR recovers.
  biased.accel_body = StoredVec3(500.0, 0.0, -9.80665);

  constexpr Scalar dt = 0.01;
  for (int i = 1; i <= 300; ++i) {
    ns = nav.update(dt * static_cast<Scalar>(i), biased);
    EXPECT_TRUE(ns.pos_ned.allFinite());
    EXPECT_LT(ns.pos_ned.norm(), cfg.max_position_norm_m + 1.0e-6);
  }

  EXPECT_LT(std::abs(ns.pos_ned(0)), cfg.max_position_norm_m);
  EXPECT_LT(std::abs(ns.vel_ned(0)), 2.0);
}

TEST(UKF15, Rule99DifferentialNoiseVarianceFlipsTrajectory) {
  UKF15NavConfig cfg_quiet;
  cfg_quiet.seed = 123;
  cfg_quiet.add_measurement_noise = true;
  cfg_quiet.gps_update_hz = 0.0;
  cfg_quiet.baro_update_hz = 0.0;
  cfg_quiet.gate_innovations = false;
  cfg_quiet.imu_accel_noise = 0.0;

  UKF15NavConfig cfg_noisy = cfg_quiet;
  cfg_noisy.imu_accel_noise = 8.0;

  UKF15Navigation nav_quiet(false, cfg_quiet);
  UKF15Navigation nav_noisy(false, cfg_noisy);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState quiet = run_navigation_series(nav_quiet, s, 0.05, 400);
  NavState noisy = run_navigation_series(nav_noisy, s, 0.05, 400);

  EXPECT_TRUE(quiet.pos_ned.allFinite());
  EXPECT_TRUE(noisy.pos_ned.allFinite());
  EXPECT_GT((quiet.pos_ned - noisy.pos_ned).norm(), 1e-3);
}

// ===========================================================================
// CKF15Navigation — R3.5.2 wiring (cubature-point predict)
// ===========================================================================
TEST(CKF15, FirstUpdateInitializesFromTruth) {
  jihad::gnc::CKF15Navigation nav;
  SimSnapshot s;
  s.position = StoredVec3(10.0, 20.0, -100.0);
  s.velocity = StoredVec3(2.0, 0.0, -1.0);
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_NEAR(ns.pos_ned(0), 10.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(1), 20.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(2), -100.0, 1e-9);
  EXPECT_NEAR(ns.vel_ned(0), 2.0, 1e-9);
  EXPECT_EQ(std::string(nav.name()), "ckf15");
}

TEST(CKF15, FDIRRecoversFromDivergentImuBias) {
  CKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 0.0; // remove aiding so bias drives the prediction path
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = false;
  cfg.seed = 7;
  cfg.max_position_norm_m = 1.0;
  cfg.max_velocity_norm_m_s = 2.0;
  CKF15Navigation nav(false, cfg);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_TRUE(ns.pos_ned.isApprox(Vector3::Zero()));

  SimSnapshot biased = s;
  // Persistent x bias should force IMU-driven divergence unless FDIR recovers.
  biased.accel_body = StoredVec3(500.0, 0.0, -9.80665);

  constexpr Scalar dt = 0.01;
  for (int i = 1; i <= 300; ++i) {
    ns = nav.update(dt * static_cast<Scalar>(i), biased);
    EXPECT_TRUE(ns.pos_ned.allFinite());
    EXPECT_LT(ns.pos_ned.norm(), cfg.max_position_norm_m + 1.0e-6);
  }

  EXPECT_LT(std::abs(ns.pos_ned(0)), cfg.max_position_norm_m);
  EXPECT_LT(std::abs(ns.vel_ned(0)), 2.0);
}

TEST(CKF15, Rule99DifferentialNoiseVarianceFlipsTrajectory) {
  CKF15NavConfig cfg_quiet;
  cfg_quiet.seed = 456;
  cfg_quiet.add_measurement_noise = true;
  cfg_quiet.gps_update_hz = 0.0;
  cfg_quiet.baro_update_hz = 0.0;
  cfg_quiet.gate_innovations = false;
  cfg_quiet.imu_accel_noise = 0.0;

  CKF15NavConfig cfg_noisy = cfg_quiet;
  cfg_noisy.imu_accel_noise = 8.0;

  CKF15Navigation nav_quiet(false, cfg_quiet);
  CKF15Navigation nav_noisy(false, cfg_noisy);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState quiet = run_navigation_series(nav_quiet, s, 0.05, 400);
  NavState noisy = run_navigation_series(nav_noisy, s, 0.05, 400);

  EXPECT_TRUE(quiet.pos_ned.allFinite());
  EXPECT_TRUE(noisy.pos_ned.allFinite());
  EXPECT_GT((quiet.pos_ned - noisy.pos_ned).norm(), 1e-3);
}

TEST(CKF15, TracksTruthOverShortHorizon) {
  // No measurement noise → CKF should track sim_state extremely tightly,
  // matching EKF/UKF behaviour on the linear-measurement regime.
  jihad::gnc::CKF15NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 10.0;
  cfg.baro_update_hz = 20.0;
  cfg.gate_innovations = false;
  cfg.seed = 42;
  jihad::gnc::CKF15Navigation nav(false, cfg);

  Scalar dt = 0.01;
  for (int k = 0; k <= 100; ++k) {
    Scalar t = k * dt;
    SimSnapshot s;
    s.has_accel_body = true;
    s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
    nav.update(t, s);
  }

  NavState last = nav.update(1.0, [] {
    SimSnapshot s;
    s.has_accel_body = true;
    s.accel_body = StoredVec3(0, 0, -9.80665);
    return s;
  }());
  EXPECT_LT(last.pos_ned.norm(), 1.0);
  EXPECT_LT(last.vel_ned.norm(), 0.5);
}

TEST(CKF15, ResetClearsState) {
  jihad::gnc::CKF15Navigation nav;
  SimSnapshot s;
  s.position = StoredVec3(50.0, 0.0, -200.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  nav.update(0.0, s);
  nav.update(0.5, s);

  nav.reset();
  // After reset, the next update should re-bootstrap from truth.
  SimSnapshot s2;
  s2.position = StoredVec3(100.0, 200.0, -300.0);
  s2.has_accel_body = true;
  s2.accel_body = StoredVec3(0.0, 0.0, -9.80665);
  NavState out = nav.update(0.0, s2);
  EXPECT_NEAR(out.pos_ned(0), 100.0, 1e-9);
  EXPECT_NEAR(out.pos_ned(1), 200.0, 1e-9);
  EXPECT_NEAR(out.pos_ned(2), -300.0, 1e-9);
}

TEST(CKF15, IsRegisteredAsNavigationBackend) {
  // Type-2 Vaporware guard: the wrapper must inherit from NavigationBackend
  // so GNCManager can hold it via shared_ptr<NavigationBackend>.
  auto nav = std::make_shared<jihad::gnc::CKF15Navigation>();
  std::shared_ptr<jihad::gnc::NavigationBackend> base = nav;
  ASSERT_NE(base, nullptr);
  EXPECT_EQ(std::string(base->name()), "ckf15");
}

// ===========================================================================
// EKF22Navigation — extended-state EKF22 wiring
// ==========================================================================
TEST(EKF22, FirstUpdateInitializesFromTruth) {
  EKF22Navigation nav;
  SimSnapshot s;
  s.position = StoredVec3(10.0, 20.0, -100.0);
  s.velocity = StoredVec3(2.0, 0.0, -1.0);
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_NEAR(ns.pos_ned(0), 10.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(1), 20.0, 1e-9);
  EXPECT_NEAR(ns.pos_ned(2), -100.0, 1e-9);
  EXPECT_EQ(std::string(nav.name()), "ekf22");
}

TEST(EKF22, FDIRRecoversFromDivergentImuBias) {
  EKF22NavConfig cfg;
  cfg.add_measurement_noise = false;
  cfg.gps_update_hz = 0.0; // remove aiding so bias drives the prediction path
  cfg.baro_update_hz = 0.0;
  cfg.gate_innovations = false;
  cfg.seed = 7;
  cfg.max_position_norm_m = 1.0;
  cfg.max_velocity_norm_m_s = 2.0;
  EKF22Navigation nav(false, cfg);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState ns = nav.update(0.0, s);
  EXPECT_TRUE(ns.pos_ned.isApprox(Vector3::Zero()));

  SimSnapshot biased = s;
  // Persistent x bias should force IMU-driven divergence unless FDIR recovers.
  biased.accel_body = StoredVec3(500.0, 0.0, -9.80665);

  constexpr Scalar dt = 0.01;
  for (int i = 1; i <= 300; ++i) {
    ns = nav.update(dt * static_cast<Scalar>(i), biased);
    EXPECT_TRUE(ns.pos_ned.allFinite());
    EXPECT_LT(ns.pos_ned.norm(), cfg.max_position_norm_m + 1.0e-6);
  }

  EXPECT_LT(std::abs(ns.pos_ned(0)), cfg.max_position_norm_m);
  EXPECT_LT(std::abs(ns.vel_ned(0)), 2.0);
}

TEST(EKF22, Rule99DifferentialNoiseVarianceFlipsTrajectory) {
  EKF22NavConfig cfg_quiet;
  cfg_quiet.seed = 789;
  cfg_quiet.add_measurement_noise = true;
  cfg_quiet.gps_update_hz = 0.0;
  cfg_quiet.baro_update_hz = 0.0;
  cfg_quiet.gate_innovations = false;
  cfg_quiet.imu_accel_noise = 0.0;

  EKF22NavConfig cfg_noisy = cfg_quiet;
  cfg_noisy.imu_accel_noise = 8.0;

  EKF22Navigation nav_quiet(false, cfg_quiet);
  EKF22Navigation nav_noisy(false, cfg_noisy);

  SimSnapshot s;
  s.position = StoredVec3::Zero();
  s.velocity = StoredVec3::Zero();
  s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
  s.has_accel_body = true;
  s.accel_body = StoredVec3(0.0, 0.0, -9.80665);

  NavState quiet = run_navigation_series(nav_quiet, s, 0.05, 400);
  NavState noisy = run_navigation_series(nav_noisy, s, 0.05, 400);

  EXPECT_TRUE(quiet.pos_ned.allFinite());
  EXPECT_TRUE(noisy.pos_ned.allFinite());
  EXPECT_GT((quiet.pos_ned - noisy.pos_ned).norm(), 1e-3);
}

// ===========================================================================
// J-R7.62 — NavConfig.process_noise reaches the INNER filter (wrapper→inner
// copy in the ctor). The factory sets the wrapper config's process_noise from
// NavigationParams.ekf_q_diag; this locks that the ctor forwards it into the
// Kalman filter that actually builds Q (dt-safe σ²·dt). R sigmas were already
// forwarded (used to build GpsMeas) — covered by the existing GPS tests.
// @req SR-NAV-WIRE-PARAMS-001 Rule #16
// ===========================================================================
TEST(NavQrWiring, Ekf15ProcessNoiseReachesInnerFilter) {
  EKF15NavConfig cfg;
  cfg.process_noise.accel_noise_density = 0.321;
  cfg.process_noise.gyro_bias_random_walk = 7.0e-4;
  EKF15Navigation nav(/*long_range_mode=*/false, cfg);
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.accel_noise_density, 0.321);
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.gyro_bias_random_walk,
                   7.0e-4);
}

TEST(NavQrWiring, Ukf15ProcessNoiseReachesInnerFilter) {
  jihad::gnc::UKF15NavConfig cfg;
  cfg.process_noise.gyro_noise_density = 0.0123;
  jihad::gnc::UKF15Navigation nav(false, cfg);
  EXPECT_DOUBLE_EQ(nav.ukf().config().process_noise.gyro_noise_density, 0.0123);
}

TEST(NavQrWiring, Ckf15ProcessNoiseReachesInnerFilter) {
  jihad::gnc::CKF15NavConfig cfg;
  cfg.process_noise.accel_bias_random_walk = 9.0e-4;
  jihad::gnc::CKF15Navigation nav(false, cfg);
  EXPECT_DOUBLE_EQ(nav.ckf().config().process_noise.accel_bias_random_walk,
                   9.0e-4);
}

TEST(NavQrWiring, Ekf22ProcessNoiseReachesInnerFilter) {
  jihad::gnc::EKF22NavConfig cfg;
  cfg.process_noise.baro_bias_random_walk = 0.0456;
  cfg.process_noise.mag_bias_random_walk = 2.5e-3;
  jihad::gnc::EKF22Navigation nav(false, cfg);
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.baro_bias_random_walk,
                   0.0456);
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.mag_bias_random_walk,
                   2.5e-3);
}

TEST(NavQrWiring, DefaultProcessNoiseIsBitExactLegacy) {
  // No override ⇒ the wrapper forwards a default ProcessNoise{} which equals
  // the filter's built-in densities ⇒ every legacy run is bit-exact.
  EKF15Navigation nav(false, EKF15NavConfig{});
  const jihad::nav::ProcessNoise def{};
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.accel_noise_density,
                   def.accel_noise_density);
  EXPECT_DOUBLE_EQ(nav.ekf().config().process_noise.gyro_noise_density,
                   def.gyro_noise_density);
}

// ===========================================================================
// F10 (2026-07-13, Rule #108) — altitude-dependent baro sigma
// ===========================================================================

TEST(BaroSigmaF10, UsStd1976DensityHelperPinsCanonicalNodes) {
  using jihad::dynamics::us_std_1976_density_kg_m3;
  EXPECT_DOUBLE_EQ(us_std_1976_density_kg_m3(0.0), 1.225);
  EXPECT_DOUBLE_EQ(us_std_1976_density_kg_m3(20000.0), 0.0889);
  // Linear midpoint of the 10-20 km segment.
  EXPECT_NEAR(us_std_1976_density_kg_m3(15000.0), 0.5 * (0.4135 + 0.0889),
              1e-12);
  // Clamped outside the grid (no invented exp tail — F9 lesson).
  EXPECT_DOUBLE_EQ(us_std_1976_density_kg_m3(-50.0), 1.225);
  EXPECT_DOUBLE_EQ(us_std_1976_density_kg_m3(2.0e5), 5.6e-7);
}

TEST(BaroSigmaF10, DefaultBaroSigmaPaIsZeroLegacyPath) {
  // Rule #20: baro_sigma_pa defaults to 0 on all 4 configs ⇒ every legacy
  // run keeps the fixed baro_sigma_m path bit-exact.
  EXPECT_DOUBLE_EQ(EKF15NavConfig{}.baro_sigma_pa, 0.0);
  EXPECT_DOUBLE_EQ(UKF15NavConfig{}.baro_sigma_pa, 0.0);
  EXPECT_DOUBLE_EQ(CKF15NavConfig{}.baro_sigma_pa, 0.0);
  EXPECT_DOUBLE_EQ(EKF22NavConfig{}.baro_sigma_pa, 0.0);
}

TEST(BaroSigmaF10, PressureSigmaWeakensBaroPullAtAltitude) {
  // Behavioral pin: at 20 km the true barometric gradient is
  // ρ(20km)·g0 ≈ 0.87 Pa/m, so a chip pressure noise equivalent to 1 m at
  // sea level (12.0131 Pa) means σ_h ≈ 13.78 m at altitude. A biased baro
  // (offset +100 m) must therefore pull the altitude estimate MUCH less
  // than the legacy sea-level-frozen conversion (σ_h = 1 m) did.
  // Deterministic: add_measurement_noise=false ⇒ meas = alt + offset.
  auto run_case = [](Scalar sigma_pa) {
    EKF15NavConfig cfg;
    cfg.add_measurement_noise = false;
    cfg.gps_update_hz = 0.0; // baro is the only aiding source
    cfg.baro_update_hz = 20.0;
    cfg.gate_innovations = false;
    cfg.baro_sigma_m = 1.0; // legacy sea-level-equivalent sigma
    cfg.baro_sigma_pa = sigma_pa;
    cfg.seed = 42;
    EKF15Navigation nav(false, cfg);

    SimSnapshot s;
    s.position = StoredVec3(0.0, 0.0, -20000.0); // alt = 20 km
    s.velocity = StoredVec3::Zero();
    s.quaternion = StoredVec4(1.0, 0.0, 0.0, 0.0);
    s.has_accel_body = true;
    s.accel_body = StoredVec3(0.0, 0.0, -9.80665);
    s.baro_available = true;
    s.baro_altitude_offset_m = 100.0; // biased measurement

    constexpr Scalar dt = 0.01;
    NavState ns;
    // Short horizon (3 baro updates at 20 Hz): the transient exposes
    // the Kalman-gain contrast (R ∝ σ²) before both filters converge
    // to the biased measurement asymptotically.
    for (int k = 0; k <= 10; ++k) {
      ns = nav.update(dt * static_cast<Scalar>(k), s);
    }
    // Altitude error induced by the biased baro (truth alt = 20000).
    return std::abs(-ns.pos_ned(2) - 20000.0);
  };

  // 12.0131 Pa = 1 m sea-level equivalent; at 20 km ⇒ σ_h ≈ 13.78 m.
  const Scalar pull_legacy = run_case(0.0);
  const Scalar pull_pa = run_case(1.225 * 9.80665);

  // Both get pulled toward the +100 m biased baro, but the altitude-true
  // sigma weights the measurement ~190× less (R ∝ σ²) ⇒ materially
  // smaller transient error (measured ≈ 51 m vs ≈ 100 m).
  EXPECT_GT(pull_legacy, 1.0);
  EXPECT_LT(pull_pa, pull_legacy * 0.7);
}
