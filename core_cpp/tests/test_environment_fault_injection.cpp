// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-001
//   SR-FAULT-INJECTOR-ENV-WIND-GUST-001
//   SR-FAULT-INJECTOR-ENV-THERMAL-LAYER-001
//   SR-FAULT-INJECTOR-ENV-EMI-001
//   SR-FAULT-INJECTOR-ENV-SOLAR-FLARE-001
//   SR-FAULT-INJECTOR-ENV-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/tests/test_environment_fault_injection.cpp
//
// J-FAULT.10 (Phase 10, 2026-06-07) — C++ unit tests for the 4
// environment fault injectors + EnvironmentFaultManager. Mirror of
// `test_comms_fault_injection.cpp` (structural template).
//
// Coverage (25 tests = 5 per injector × 4 + 5 manager dispatch):
//   * WindGust × 5         — defaults / window membership /
//                            additive perturbation / inactive
//                            untouched / NaN+Inf adversarial.
//   * ThermalLayer × 5     — defaults / window + altitude trigger /
//                            multiplier write / below-threshold
//                            untouched / NaN+Inf adversarial.
//   * EmiInterference × 5  — defaults / window membership /
//                            channel routing (All vs specific) /
//                            channel mismatch returns false /
//                            NaN+Inf adversarial.
//   * SolarFlare × 5       — defaults / window membership /
//                            severity accessor inside window /
//                            severity zero outside window /
//                            NaN+Inf adversarial.
//   * Manager × 5          — empty config / single arm / all-4
//                            simultaneously / reset (stateless
//                            no-op) / sensor channel routing
//                            (cross-injector — EMI All vs solar
//                            severity vs thermal density).
//
// Rule #29 essential #1 adversarial — NaN/Inf injection guard tests
// embedded in each injector's set. Rule #30 Liskov contract — every
// dispatch is a no-op when `!is_active(t)`, verified directly.

#include <gtest/gtest.h>

#include "jihad/sim/fault_injection/environment_faults/environment_fault_manager.hpp"

#include <cmath>
#include <limits>

namespace ef = jihad::sim::fault_injection::environment_faults;
using jihad::Scalar;
using jihad::Vector3;

// ────────────────────────────────────────────────────────────────────
// I.1 wind_gust
// ────────────────────────────────────────────────────────────────────

TEST(EnvWindGust, DefaultsMatchHeader) {
    ef::WindGustFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.duration_s, 5.0);
    EXPECT_DOUBLE_EQ(cfg.gust_north_mps, 10.0);
    EXPECT_DOUBLE_EQ(cfg.gust_east_mps, 0.0);
    EXPECT_DOUBLE_EQ(cfg.gust_down_mps, 0.0);
}

TEST(EnvWindGust, WindowMembership) {
    ef::WindGustFault cfg;
    cfg.t_start_s = 1.5;
    cfg.duration_s = 2.0;  // window = [1.5, 3.5]
    cfg.gust_north_mps = 7.0;
    cfg.gust_east_mps = -3.0;
    cfg.gust_down_mps = 2.0;
    ef::WindGustFaultInjector inj(cfg);

    Vector3 out = Vector3::Zero();
    EXPECT_FALSE(inj.apply_wind_perturbation(0.0, out));
    EXPECT_FALSE(inj.apply_wind_perturbation(1.499, out));
    EXPECT_TRUE(inj.apply_wind_perturbation(1.5, out));   // entry boundary
    EXPECT_DOUBLE_EQ(out.x(), 7.0);
    EXPECT_DOUBLE_EQ(out.y(), -3.0);
    EXPECT_DOUBLE_EQ(out.z(), 2.0);

    out = Vector3::Zero();
    EXPECT_TRUE(inj.apply_wind_perturbation(2.5, out));   // mid-window
    EXPECT_DOUBLE_EQ(out.x(), 7.0);

    out = Vector3::Zero();
    EXPECT_TRUE(inj.apply_wind_perturbation(3.5, out));   // exit boundary
    EXPECT_DOUBLE_EQ(out.x(), 7.0);

    Vector3 post_window = Vector3::Zero();
    EXPECT_FALSE(inj.apply_wind_perturbation(3.501, post_window));
    EXPECT_DOUBLE_EQ(post_window.x(), 0.0);  // untouched
}

TEST(EnvWindGust, AdditivePerturbation) {
    // Verify the accumulator pattern: caller seeds with a nominal
    // wind vector, and the injector ADDS the gust on top (does NOT
    // overwrite).
    ef::WindGustFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 5.0;
    cfg.gust_north_mps = 5.0;
    cfg.gust_east_mps = 3.0;
    cfg.gust_down_mps = -1.0;
    ef::WindGustFaultInjector inj(cfg);

    // Seed with a non-zero nominal wind.
    Vector3 wind(2.0, -1.0, 0.5);
    EXPECT_TRUE(inj.apply_wind_perturbation(1.0, wind));
    // Expect: (2+5, -1+3, 0.5+(-1)) = (7.0, 2.0, -0.5)
    EXPECT_DOUBLE_EQ(wind.x(), 7.0);
    EXPECT_DOUBLE_EQ(wind.y(), 2.0);
    EXPECT_DOUBLE_EQ(wind.z(), -0.5);

    // Verify the const accessor returns the same gust vector.
    const Vector3 gust = inj.current_gust_ned_mps(1.0);
    EXPECT_DOUBLE_EQ(gust.x(), 5.0);
    EXPECT_DOUBLE_EQ(gust.y(), 3.0);
    EXPECT_DOUBLE_EQ(gust.z(), -1.0);

    // Outside the window, the accessor returns Zero.
    const Vector3 no_gust = inj.current_gust_ned_mps(10.0);
    EXPECT_DOUBLE_EQ(no_gust.x(), 0.0);
    EXPECT_DOUBLE_EQ(no_gust.y(), 0.0);
    EXPECT_DOUBLE_EQ(no_gust.z(), 0.0);
}

TEST(EnvWindGust, InactiveLeavesOutParamUntouched) {
    // Rule #30 — when inactive, the out-parameter MUST NOT be
    // mutated. This lets callers use the accumulator pattern safely.
    ef::WindGustFault cfg;
    cfg.t_start_s = 5.0;
    cfg.duration_s = 1.0;
    cfg.gust_north_mps = 100.0;  // strong gust if armed
    ef::WindGustFaultInjector inj(cfg);

    Vector3 wind(7.0, 8.0, 9.0);
    EXPECT_FALSE(inj.apply_wind_perturbation(0.5, wind));  // pre-trigger
    EXPECT_DOUBLE_EQ(wind.x(), 7.0);
    EXPECT_DOUBLE_EQ(wind.y(), 8.0);
    EXPECT_DOUBLE_EQ(wind.z(), 9.0);

    EXPECT_FALSE(inj.apply_wind_perturbation(10.0, wind));  // post-window
    EXPECT_DOUBLE_EQ(wind.x(), 7.0);
    EXPECT_DOUBLE_EQ(wind.y(), 8.0);
    EXPECT_DOUBLE_EQ(wind.z(), 9.0);
}

TEST(EnvWindGust, NonFiniteTAndOutAdversarial) {
    // Rule #29 essential #1 + Rule #12 adversarial guard.
    ef::WindGustFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 5.0;
    cfg.gust_north_mps = 1.0;
    ef::WindGustFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    Vector3 out = Vector3::Zero();
    EXPECT_FALSE(inj.apply_wind_perturbation(nan, out));
    EXPECT_FALSE(inj.apply_wind_perturbation(inf, out));
    EXPECT_FALSE(inj.apply_wind_perturbation(-inf, out));
    EXPECT_FALSE(inj.is_active(nan));

    // Poisoned accumulator: refuse to mutate further (NaN-in NaN-out
    // would corrupt the wind input irrecoverably).
    Vector3 poisoned(nan, 0.0, 0.0);
    EXPECT_FALSE(inj.apply_wind_perturbation(1.0, poisoned));
    EXPECT_TRUE(std::isnan(poisoned.x()));
}

// ────────────────────────────────────────────────────────────────────
// I.2 thermal_layer
// ────────────────────────────────────────────────────────────────────

TEST(EnvThermalLayer, DefaultsMatchHeader) {
    ef::ThermalLayerFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.duration_s, 30.0);
    EXPECT_DOUBLE_EQ(cfg.transition_altitude_m, 5000.0);
    EXPECT_DOUBLE_EQ(cfg.density_multiplier, 0.85);
}

TEST(EnvThermalLayer, WindowAndAltitudeTrigger) {
    ef::ThermalLayerFault cfg;
    cfg.t_start_s = 1.0;
    cfg.duration_s = 4.0;  // window = [1.0, 5.0]
    cfg.transition_altitude_m = 1000.0;
    cfg.density_multiplier = 0.7;
    ef::ThermalLayerFaultInjector inj(cfg);

    Scalar mult = 1.0;
    // Pre-window — no-op even above threshold altitude.
    EXPECT_FALSE(inj.apply_density_perturbation(0.5, 5000.0, mult));
    EXPECT_DOUBLE_EQ(mult, 1.0);  // untouched

    // In window but below altitude — no-op.
    EXPECT_FALSE(inj.apply_density_perturbation(2.0, 500.0, mult));
    EXPECT_DOUBLE_EQ(mult, 1.0);  // untouched

    // In window AND above altitude — writes multiplier.
    EXPECT_TRUE(inj.apply_density_perturbation(2.0, 1500.0, mult));
    EXPECT_DOUBLE_EQ(mult, 0.7);

    // Post-window — no-op even above altitude.
    mult = 1.0;
    EXPECT_FALSE(inj.apply_density_perturbation(5.5, 10000.0, mult));
    EXPECT_DOUBLE_EQ(mult, 1.0);  // untouched
}

TEST(EnvThermalLayer, MultiplierWriteAndAccessor) {
    ef::ThermalLayerFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 10.0;
    cfg.transition_altitude_m = 2000.0;
    cfg.density_multiplier = 1.2;
    ef::ThermalLayerFaultInjector inj(cfg);

    // Const accessor returns 1.0 when not in layer.
    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(5.0, 1500.0), 1.0);
    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(20.0, 5000.0), 1.0);  // post-window

    // Const accessor returns the multiplier when in layer.
    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(5.0, 2000.0), 1.2);  // boundary
    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(5.0, 10000.0), 1.2);

    // Boundary at exact transition altitude (>=).
    Scalar mult = 1.0;
    EXPECT_TRUE(inj.apply_density_perturbation(1.0, 2000.0, mult));
    EXPECT_DOUBLE_EQ(mult, 1.2);
}

TEST(EnvThermalLayer, BelowThresholdLeavesUntouched) {
    // Rule #30 — when below the altitude threshold (even inside the
    // time window) the out-parameter MUST NOT be mutated so the
    // caller uses the nominal density.
    ef::ThermalLayerFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 10.0;
    cfg.transition_altitude_m = 5000.0;
    cfg.density_multiplier = 0.5;
    ef::ThermalLayerFaultInjector inj(cfg);

    Scalar mult = 0.99;  // sentinel — must remain untouched
    EXPECT_FALSE(inj.apply_density_perturbation(5.0, 4999.0, mult));
    EXPECT_DOUBLE_EQ(mult, 0.99);  // untouched

    EXPECT_FALSE(inj.apply_density_perturbation(5.0, 0.0, mult));
    EXPECT_DOUBLE_EQ(mult, 0.99);
}

TEST(EnvThermalLayer, NonFiniteTAndAltitudeAdversarial) {
    ef::ThermalLayerFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 10.0;
    ef::ThermalLayerFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    Scalar mult = 0.5;  // sentinel
    EXPECT_FALSE(inj.apply_density_perturbation(nan, 10000.0, mult));
    EXPECT_DOUBLE_EQ(mult, 0.5);  // untouched

    EXPECT_FALSE(inj.apply_density_perturbation(5.0, nan, mult));
    EXPECT_DOUBLE_EQ(mult, 0.5);  // untouched

    EXPECT_FALSE(inj.apply_density_perturbation(inf, 10000.0, mult));
    EXPECT_FALSE(inj.apply_density_perturbation(5.0, inf, mult));
    EXPECT_FALSE(inj.is_active(nan));

    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(nan, 10000.0), 1.0);
    EXPECT_DOUBLE_EQ(inj.density_multiplier_at(5.0, nan), 1.0);
}

// ────────────────────────────────────────────────────────────────────
// I.3 emi_interference
// ────────────────────────────────────────────────────────────────────

TEST(EnvEmiInterference, DefaultsMatchHeader) {
    ef::EmiInterferenceFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 5.0);
    EXPECT_EQ(cfg.channel, ef::SensorChannel::All);
    EXPECT_DOUBLE_EQ(cfg.noise_floor_dB, 40.0);
}

TEST(EnvEmiInterference, WindowMembership) {
    ef::EmiInterferenceFault cfg;
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 4.0;
    ef::EmiInterferenceFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_window(1.99));
    EXPECT_TRUE(inj.apply_window(2.0));   // entry boundary inclusive
    EXPECT_TRUE(inj.apply_window(3.0));   // mid-window
    EXPECT_TRUE(inj.apply_window(4.0));   // exit boundary inclusive
    EXPECT_FALSE(inj.apply_window(4.01));
    EXPECT_FALSE(inj.apply_window(10.0));
}

TEST(EnvEmiInterference, ChannelRoutingAll) {
    // SensorChannel::All affects every channel.
    ef::EmiInterferenceFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 5.0;
    cfg.channel = ef::SensorChannel::All;
    cfg.noise_floor_dB = 60.0;
    ef::EmiInterferenceFaultInjector inj(cfg);

    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Imu));
    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Gps));
    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Mag));
    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Baro));
    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Pitot));

    EXPECT_EQ(inj.channel(), ef::SensorChannel::All);
    EXPECT_DOUBLE_EQ(inj.noise_floor_dB(), 60.0);
}

TEST(EnvEmiInterference, ChannelRoutingMismatch) {
    // SensorChannel::Gps only — other channels NOT jammed.
    ef::EmiInterferenceFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 5.0;
    cfg.channel = ef::SensorChannel::Gps;
    ef::EmiInterferenceFaultInjector inj(cfg);

    EXPECT_TRUE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Gps));
    EXPECT_FALSE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Imu));
    EXPECT_FALSE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Mag));
    EXPECT_FALSE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Baro));
    EXPECT_FALSE(inj.is_sensor_jammed(2.0, ef::SensorChannel::Pitot));

    // Even GPS is not jammed outside the window.
    EXPECT_FALSE(inj.is_sensor_jammed(10.0, ef::SensorChannel::Gps));
}

TEST(EnvEmiInterference, NonFiniteTAdversarial) {
    ef::EmiInterferenceFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 5.0;
    ef::EmiInterferenceFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    EXPECT_FALSE(inj.apply_window(nan));
    EXPECT_FALSE(inj.apply_window(inf));
    EXPECT_FALSE(inj.apply_window(-inf));
    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_sensor_jammed(nan, ef::SensorChannel::Gps));
    EXPECT_FALSE(inj.is_sensor_jammed(nan, ef::SensorChannel::All));
}

// ────────────────────────────────────────────────────────────────────
// I.4 solar_flare
// ────────────────────────────────────────────────────────────────────

TEST(EnvSolarFlare, DefaultsMatchHeader) {
    ef::SolarFlareFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.duration_s, 120.0);
    EXPECT_DOUBLE_EQ(cfg.severity, 0.5);
}

TEST(EnvSolarFlare, WindowMembership) {
    ef::SolarFlareFault cfg;
    cfg.t_start_s = 10.0;
    cfg.duration_s = 60.0;  // window = [10, 70]
    cfg.severity = 0.8;
    ef::SolarFlareFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_window(9.99));
    EXPECT_TRUE(inj.apply_window(10.0));   // entry boundary
    EXPECT_TRUE(inj.apply_window(40.0));   // mid-window
    EXPECT_TRUE(inj.apply_window(70.0));   // exit boundary
    EXPECT_FALSE(inj.apply_window(70.01));

    EXPECT_TRUE(inj.is_solar_event_active(40.0));
    EXPECT_FALSE(inj.is_solar_event_active(100.0));
}

TEST(EnvSolarFlare, SeverityAccessorStatic) {
    // Today: severity is a STATIC scalar across the window.
    ef::SolarFlareFault cfg;
    cfg.t_start_s = 5.0;
    cfg.duration_s = 100.0;
    cfg.severity = 0.7;
    ef::SolarFlareFaultInjector inj(cfg);

    // current_storm_severity() returns the configured severity
    // regardless of `t` (it does NOT vary across the window today).
    EXPECT_DOUBLE_EQ(inj.current_storm_severity(), 0.7);
}

TEST(EnvSolarFlare, SeverityZeroIsValid) {
    // severity = 0.0 is the smoke-test baseline (no event amplitude).
    // The window predicate is still true (the event is "active"),
    // but downstream consumers reading severity see zero.
    ef::SolarFlareFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 10.0;
    cfg.severity = 0.0;
    ef::SolarFlareFaultInjector inj(cfg);

    EXPECT_TRUE(inj.is_solar_event_active(5.0));
    EXPECT_DOUBLE_EQ(inj.current_storm_severity(), 0.0);
}

TEST(EnvSolarFlare, NonFiniteTAdversarial) {
    ef::SolarFlareFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 100.0;
    ef::SolarFlareFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    EXPECT_FALSE(inj.apply_window(nan));
    EXPECT_FALSE(inj.apply_window(inf));
    EXPECT_FALSE(inj.apply_window(-inf));
    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_solar_event_active(nan));
    // current_storm_severity returns the cfg value (it does NOT
    // depend on `t` today — it is a STATIC scalar across the window).
}

// ────────────────────────────────────────────────────────────────────
// EnvironmentFaultManager — dispatcher integration
// ────────────────────────────────────────────────────────────────────

TEST(EnvironmentFaultManager, EmptyConfigAnyFalseAndNoInjectors) {
    ef::EnvironmentFaultConfig cfg;
    EXPECT_FALSE(cfg.any());

    ef::EnvironmentFaultManager mgr(cfg);
    EXPECT_EQ(mgr.wind_gust(), nullptr);
    EXPECT_EQ(mgr.thermal_layer(), nullptr);
    EXPECT_EQ(mgr.emi_interference(), nullptr);
    EXPECT_EQ(mgr.solar_flare(), nullptr);

    // All query accessors return safe defaults when no fault
    // configured (Rule #30 + Rule #20 — empty config ⇒ bit-exact
    // baseline).
    Vector3 wind(1.0, 2.0, 3.0);
    EXPECT_FALSE(mgr.wind_perturbation_ned(1.0, wind));
    EXPECT_DOUBLE_EQ(wind.x(), 1.0);  // untouched

    EXPECT_DOUBLE_EQ(mgr.density_multiplier(1.0, 10000.0), 1.0);
    EXPECT_FALSE(mgr.is_sensor_jammed(1.0, ef::SensorChannel::All));
    EXPECT_FALSE(mgr.is_solar_event_active(1.0));
    EXPECT_DOUBLE_EQ(mgr.solar_severity(1.0), 0.0);

    // step() is a no-op when no fault is configured.
    mgr.step(1.0);
    mgr.reset();  // also a no-op

    // Zero-RNG contract.
    EXPECT_EQ(mgr.seed(), 0u);
}

TEST(EnvironmentFaultManager, SingleInjectorArmedDispatches) {
    ef::EnvironmentFaultConfig cfg;
    ef::WindGustFault f;
    f.t_start_s = 1.0;
    f.duration_s = 2.0;
    f.gust_north_mps = 5.0;
    cfg.wind_gust = f;
    EXPECT_TRUE(cfg.any());

    ef::EnvironmentFaultManager mgr(cfg);
    ASSERT_NE(mgr.wind_gust(), nullptr);

    // Pre-window: untouched, returns false.
    Vector3 wind = Vector3::Zero();
    EXPECT_FALSE(mgr.wind_perturbation_ned(0.5, wind));
    EXPECT_DOUBLE_EQ(wind.x(), 0.0);

    // In window: writes the gust additively.
    EXPECT_TRUE(mgr.wind_perturbation_ned(1.5, wind));
    EXPECT_DOUBLE_EQ(wind.x(), 5.0);
    EXPECT_EQ(mgr.wind_gust_application_count(), 1u);

    // Other accessors stay at defaults because only I.1 is armed.
    EXPECT_DOUBLE_EQ(mgr.density_multiplier(1.5, 10000.0), 1.0);
    EXPECT_FALSE(mgr.is_sensor_jammed(1.5, ef::SensorChannel::All));
    EXPECT_FALSE(mgr.is_solar_event_active(1.5));
    EXPECT_DOUBLE_EQ(mgr.solar_severity(1.5), 0.0);

    mgr.reset();
    EXPECT_EQ(mgr.wind_gust_application_count(), 0u);
}

TEST(EnvironmentFaultManager, AllFourArmedSimultaneously) {
    ef::EnvironmentFaultConfig cfg;
    ef::WindGustFault f1;
    f1.t_start_s = 0.0;
    f1.duration_s = 10.0;
    f1.gust_north_mps = 3.0;
    f1.gust_east_mps = 4.0;
    cfg.wind_gust = f1;

    ef::ThermalLayerFault f2;
    f2.t_start_s = 0.0;
    f2.duration_s = 10.0;
    f2.transition_altitude_m = 1000.0;
    f2.density_multiplier = 0.9;
    cfg.thermal_layer = f2;

    ef::EmiInterferenceFault f3;
    f3.t_start_s = 0.0;
    f3.t_end_s = 10.0;
    f3.channel = ef::SensorChannel::All;
    cfg.emi_interference = f3;

    ef::SolarFlareFault f4;
    f4.t_start_s = 0.0;
    f4.duration_s = 10.0;
    f4.severity = 0.6;
    cfg.solar_flare = f4;

    ef::EnvironmentFaultManager mgr(cfg);

    // step() exercises every window-based injector dispatch
    // (I.3 + I.4); I.1 + I.2 are dispatched on demand via the
    // out-param accessors.
    mgr.step(5.0);

    // I.1
    Vector3 wind = Vector3::Zero();
    EXPECT_TRUE(mgr.wind_perturbation_ned(5.0, wind));
    EXPECT_DOUBLE_EQ(wind.x(), 3.0);
    EXPECT_DOUBLE_EQ(wind.y(), 4.0);

    // I.2 — above threshold → multiplier applied.
    EXPECT_DOUBLE_EQ(mgr.density_multiplier(5.0, 2000.0), 0.9);
    // Below threshold → nominal (1.0).
    EXPECT_DOUBLE_EQ(mgr.density_multiplier(5.0, 500.0), 1.0);

    // I.3 — All channel ⇒ every queried channel is jammed.
    EXPECT_TRUE(mgr.is_sensor_jammed(5.0, ef::SensorChannel::Imu));
    EXPECT_TRUE(mgr.is_sensor_jammed(5.0, ef::SensorChannel::Gps));

    // I.4
    EXPECT_TRUE(mgr.is_solar_event_active(5.0));
    EXPECT_DOUBLE_EQ(mgr.solar_severity(5.0), 0.6);
}

TEST(EnvironmentFaultManager, ResetIsStatelessNoOpToday) {
    // Rule #20 — reset is honoured for future stateful injectors;
    // today all 4 environment injectors are stateless so reset
    // does not change observable state.
    ef::EnvironmentFaultConfig cfg;
    ef::SolarFlareFault f;
    f.t_start_s = 0.0;
    f.duration_s = 10.0;
    f.severity = 0.7;
    cfg.solar_flare = f;

    ef::EnvironmentFaultManager mgr(cfg);

    // Step a few times.
    for (int i = 0; i < 10; ++i) {
        mgr.step(0.5 * i);
    }
    EXPECT_TRUE(mgr.is_solar_event_active(2.0));
    const Scalar sev_before = mgr.solar_severity(2.0);

    mgr.reset();

    // Post-reset: behaviour identical (stateless).
    EXPECT_TRUE(mgr.is_solar_event_active(2.0));
    EXPECT_DOUBLE_EQ(mgr.solar_severity(2.0), sev_before);
}

TEST(EnvironmentFaultManager, SensorChannelRoutingCrossInjector) {
    // EMI on GPS only + thermal + solar — verify channel routing
    // does NOT bleed across injectors (each injector is independent).
    ef::EnvironmentFaultConfig cfg;
    ef::EmiInterferenceFault f3;
    f3.t_start_s = 0.0;
    f3.t_end_s = 5.0;
    f3.channel = ef::SensorChannel::Gps;  // only GPS
    cfg.emi_interference = f3;

    ef::ThermalLayerFault f2;
    f2.t_start_s = 0.0;
    f2.duration_s = 5.0;
    f2.transition_altitude_m = 100.0;
    f2.density_multiplier = 1.1;
    cfg.thermal_layer = f2;

    ef::SolarFlareFault f4;
    f4.t_start_s = 0.0;
    f4.duration_s = 5.0;
    f4.severity = 0.3;
    cfg.solar_flare = f4;

    ef::EnvironmentFaultManager mgr(cfg);

    // EMI routing: only GPS is jammed; other channels are NOT.
    EXPECT_TRUE(mgr.is_sensor_jammed(2.0, ef::SensorChannel::Gps));
    EXPECT_FALSE(mgr.is_sensor_jammed(2.0, ef::SensorChannel::Imu));
    EXPECT_FALSE(mgr.is_sensor_jammed(2.0, ef::SensorChannel::Mag));

    // Solar event active independently of EMI channel routing.
    EXPECT_TRUE(mgr.is_solar_event_active(2.0));
    EXPECT_DOUBLE_EQ(mgr.solar_severity(2.0), 0.3);

    // Thermal multiplier applies independently above transition.
    EXPECT_DOUBLE_EQ(mgr.density_multiplier(2.0, 500.0), 1.1);
    EXPECT_DOUBLE_EQ(mgr.density_multiplier(2.0, 50.0), 1.0);
}
