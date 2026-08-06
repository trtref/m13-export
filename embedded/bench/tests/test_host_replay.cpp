// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Host replay of the production authority-separated binding boundary.

#include <gtest/gtest.h>

#include <atomic>
#include <cmath>
#include <cstring>
#include <vector>

#include "host_replay.hpp"
#include "embedded/firmware/flight_bindings.hpp"
#include "jihad/runtime/sim_snapshot_source.hpp"

namespace {

using jihad::Scalar;
using jihad::bench::CannedImuSample;
using jihad::bench::HostReplayConfig;
using jihad::bench::run_host_replay;

template <std::size_t Capacity>
void set_text(char (&target)[Capacity], const char* value) noexcept {
    std::strncpy(target, value, Capacity - 1u);
    target[Capacity - 1u] = '\0';
}

struct RuntimePackages final {
    jihad::runtime::FlightGncRuntimePackage gnc{};
};

RuntimePackages valid_packages() noexcept {
    RuntimePackages packages{};
    set_text(packages.gnc.navigation_id, "ekf15");
    set_text(packages.gnc.control_id, "pid-cascade");
    set_text(packages.gnc.allocation_id, "fins");
    packages.gnc.guidance_segment_count = 1u;
    auto& segment = packages.gnc.guidance_program[0];
    set_text(segment.law_id, "pn");
    set_text(segment.guard_id, "immediate");
    set_text(segment.reference_epoch, "law_default");
    set_text(segment.preactivation_policy, "law_default");
    set_text(segment.reset_policy, "law_default");
    packages.gnc.scheduler_rates = {1000.0, 100.0, 250.0, 250.0, 50.0, 10.0};
    packages.gnc.runtime_parameter_count = 2u;
    set_text(packages.gnc.runtime_parameters[0].path, "guidance.pn_gain");
    set_text(packages.gnc.runtime_parameters[0].unit, "1");
    packages.gnc.runtime_parameters[0].value = 5.0;
    set_text(packages.gnc.runtime_parameters[1].path,
             "guidance.accel_cmd_max");
    set_text(packages.gnc.runtime_parameters[1].unit, "m/s2");
    packages.gnc.runtime_parameters[1].value = 80.0;
    for (std::size_t phase = 0u; phase < 3u; ++phase) {
        for (std::size_t sensor = 0u; sensor < 4u; ++sensor) {
            auto& row = packages.gnc.sensor_acceptance[
                packages.gnc.sensor_acceptance_count++];
            row.phase = static_cast<jihad::runtime::FlightSensorPhase>(phase);
            row.sensor = static_cast<jihad::runtime::FlightSensorKind>(sensor);
            row.accepted = true;
        }
    }
    return packages;
}

void add_parameter(
    jihad::runtime::FlightGncRuntimePackage* package,
    const char* path,
    const char* unit,
    double value) {
    ASSERT_NE(package, nullptr);
    ASSERT_LT(package->runtime_parameter_count,
              jihad::runtime::kMaxRuntimeParameters);
    auto& parameter =
        package->runtime_parameters[package->runtime_parameter_count++];
    set_text(parameter.path, path);
    set_text(parameter.unit, unit);
    parameter.value = value;
}

std::vector<CannedImuSample> make_stream(std::size_t count) {
    std::vector<CannedImuSample> samples;
    samples.reserve(count);
    for (std::size_t index = 0u; index < count; ++index) {
        CannedImuSample sample{};
        sample.t = static_cast<Scalar>(index) * Scalar{0.001};
        sample.accel[2] = Scalar{-9.80665};
        samples.push_back(sample);
    }
    return samples;
}

class KinematicSnapshotSource final
    : public jihad::runtime::ISimSnapshotSource {
public:
    jihad::gnc::SimSnapshot latest() noexcept override {
        const auto index = counter_.fetch_add(1u, std::memory_order_relaxed);
        const Scalar time = static_cast<Scalar>(index) * Scalar{0.001};
        jihad::gnc::SimSnapshot sample{};
        sample.position = jihad::gnc::StoredVec3(250.0 * time, 0.0, 0.0);
        sample.velocity = jihad::gnc::StoredVec3(250.0, 0.0, 0.0);
        sample.quaternion = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        sample.accel_body = jihad::gnc::StoredVec3(0.0, 0.0, -9.80665);
        sample.has_accel_body = true;
        sample.mass = 85.0;
        sample.flight_phase = 5;
        return sample;
    }

private:
    std::atomic<std::size_t> counter_{0u};
};

}  // namespace

TEST(HostReplay, EmptyStreamFailsLoud) {
    const auto packages = valid_packages();
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    const auto result = run_host_replay(owned.bindings, {});
    EXPECT_FALSE(result.ok);
    EXPECT_FALSE(result.error.empty());
}

TEST(HostReplay, SignedPackagesDriveProductionFlightLoop) {
    const auto packages = valid_packages();
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    ASSERT_NE(owned.bindings.nav, nullptr);
    ASSERT_NE(owned.bindings.guidance, nullptr);
    ASSERT_NE(owned.bindings.autopilot, nullptr);
    ASSERT_NE(owned.bindings.allocator, nullptr);

    KinematicSnapshotSource source;
    owned.bindings.sim_source = &source;
    HostReplayConfig config{};
    config.max_control_samples = 24u;
    config.wallclock_budget_ms = 3000;
    const auto result = run_host_replay(
        owned.bindings, make_stream(5000u), config);

    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_GT(result.nav_ticks, 0u);
    EXPECT_GT(result.guidance_ticks, 0u);
    EXPECT_GT(result.control_ticks, 0u);
    ASSERT_FALSE(result.fin_commands.empty());
    for (double value : result.fin_commands) {
        EXPECT_TRUE(std::isfinite(value));
    }
}

TEST(HostReplay, UnknownPackageBackendCannotReachScheduler) {
    auto packages = valid_packages();
    set_text(packages.gnc.control_id, "retired-controller");
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
    const auto result = run_host_replay(owned.bindings, make_stream(100u));
    EXPECT_FALSE(result.ok);
}

TEST(HostReplay, ZeroCaptureBoundFailsLoud) {
    const auto packages = valid_packages();
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    HostReplayConfig config{};
    config.max_control_samples = 0u;
    const auto result = run_host_replay(
        owned.bindings, make_stream(100u), config);
    EXPECT_FALSE(result.ok);
    EXPECT_NE(result.error.find("max_control_samples"), std::string::npos);
}

TEST(HostReplay, FractionalFallbackRateFailsLoud) {
    const auto packages = valid_packages();
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    HostReplayConfig config{};
    config.control_rate_hz = 249.5;
    const auto result = run_host_replay(
        owned.bindings, make_stream(100u), config);
    EXPECT_FALSE(result.ok);
    EXPECT_NE(result.error.find("positive integers"), std::string::npos);
}

TEST(HostReplay, SignedPackageRatesOverrideConflictingHarnessDefaults) {
    auto packages = valid_packages();
    packages.gnc.scheduler_rates = {
        1000.0, 100.0, 250.0, 250.0, 50.0, 10.0};
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    ASSERT_EQ(owned.bindings.scheduler_rates.control_rate_hz, 250u);
    KinematicSnapshotSource source;
    owned.bindings.sim_source = &source;
    HostReplayConfig config{};
    config.max_control_samples = 5u;
    config.wallclock_budget_ms = 400;
    config.nav_rate_hz = 1.0;
    config.guidance_rate_hz = 1.0;
    config.control_rate_hz = 1.0;
    const auto result = run_host_replay(
        owned.bindings, make_stream(2000u), config);
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_EQ(result.fin_commands.size(), 5u);
    EXPECT_GE(result.control_ticks, 5u);
}

TEST(HostReplay, HarnessRatesRemainFallbackWhenNoSignedOverrideExists) {
    const auto packages = valid_packages();
    auto owned = jihad::firmware::build_flight_bindings(packages.gnc);
    owned.bindings.scheduler_rates = {};
    KinematicSnapshotSource source;
    owned.bindings.sim_source = &source;
    HostReplayConfig config{};
    config.max_control_samples = 5u;
    config.wallclock_budget_ms = 100;
    config.nav_rate_hz = 20.0;
    config.guidance_rate_hz = 20.0;
    config.control_rate_hz = 20.0;
    const auto result = run_host_replay(
        owned.bindings, make_stream(2000u), config);
    ASSERT_TRUE(result.ok) << result.error;
    EXPECT_LT(result.fin_commands.size(), 5u);
}

TEST(HostReplay, SignedControlDelaySuppressesPrematureActuation) {
    auto immediate_packages = valid_packages();
    auto immediate = jihad::firmware::build_flight_bindings(
        immediate_packages.gnc);
    KinematicSnapshotSource immediate_source;
    immediate.bindings.sim_source = &immediate_source;

    auto delayed_packages = valid_packages();
    add_parameter(&delayed_packages.gnc,
                  "control.control_start_delay_s", "s", 10.0);
    auto delayed = jihad::firmware::build_flight_bindings(
        delayed_packages.gnc);
    ASSERT_DOUBLE_EQ(delayed.bindings.control_not_before_s, 10.0);
    KinematicSnapshotSource delayed_source;
    delayed.bindings.sim_source = &delayed_source;

    HostReplayConfig config{};
    config.max_control_samples = 5u;
    config.wallclock_budget_ms = 250;
    const auto immediate_result = run_host_replay(
        immediate.bindings, make_stream(2000u), config);
    const auto delayed_result = run_host_replay(
        delayed.bindings, make_stream(2000u), config);
    ASSERT_TRUE(immediate_result.ok) << immediate_result.error;
    ASSERT_TRUE(delayed_result.ok) << delayed_result.error;
    EXPECT_EQ(immediate_result.fin_commands.size(), 5u);
    EXPECT_EQ(immediate_result.neutralized_control_ticks, 0u);
    EXPECT_GT(delayed_result.neutralized_control_ticks, 0u);
    for (double value : delayed_result.fin_commands) {
        EXPECT_DOUBLE_EQ(value, 0.0);
    }
    EXPECT_GT(delayed_result.control_ticks, 0u);
}
