// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// Contract tests for the authority-separated flight binding boundary.

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

#include "../flight_bindings.hpp"
#include "jihad/control/gain_table.hpp"
#include "jihad/control/q_normalised_three_loop_gain_table.hpp"
#include "jihad/control/three_loop_gain_table.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/runtime/gain_table_loader.hpp"

namespace jihad::runtime {
void inject_gain_table_flash_buffer_for_tests(
    const std::uint8_t* data, std::size_t len) noexcept;
}

namespace jihad::firmware {
namespace {

template <std::size_t Capacity>
void set_text(char (&target)[Capacity], const char* value) {
    std::strncpy(target, value, Capacity - 1u);
    target[Capacity - 1u] = '\0';
}

struct Packages final {
    runtime::FlightGncRuntimePackage gnc{};
};

Packages valid_packages() {
    Packages value{};
    set_text(value.gnc.navigation_id, "ekf15");
    set_text(value.gnc.control_id, "pid-cascade");
    set_text(value.gnc.allocation_id, "fins");
    value.gnc.guidance_segment_count = 1u;
    auto& segment = value.gnc.guidance_program[0];
    set_text(segment.law_id, "pn");
    set_text(segment.guard_id, "immediate");
    set_text(segment.reference_epoch, "law_default");
    set_text(segment.preactivation_policy, "law_default");
    set_text(segment.reset_policy, "law_default");
    segment.has_guard_value = false;

    value.gnc.scheduler_rates.nav_hz = 250.0;
    value.gnc.scheduler_rates.guidance_hz = 50.0;
    value.gnc.scheduler_rates.control_hz = 250.0;
    value.gnc.scheduler_rates.allocation_hz = 250.0;
    value.gnc.scheduler_rates.telemetry_hz = 10.0;
    value.gnc.scheduler_rates.health_hz = 10.0;

    for (std::size_t phase = 0u; phase < 3u; ++phase) {
        for (std::size_t sensor = 0u; sensor < 4u; ++sensor) {
            auto& row = value.gnc.sensor_acceptance[
                value.gnc.sensor_acceptance_count++];
            row.phase = static_cast<runtime::FlightSensorPhase>(phase);
            row.sensor = static_cast<runtime::FlightSensorKind>(sensor);
            row.accepted = true;
        }
    }

    return value;
}

void add_parameter(
    runtime::FlightGncRuntimePackage* package,
    const char* path,
    const char* unit,
    double value) {
    ASSERT_NE(package, nullptr);
    ASSERT_LT(package->runtime_parameter_count,
              runtime::kMaxRuntimeParameters);
    auto& parameter =
        package->runtime_parameters[package->runtime_parameter_count++];
    set_text(parameter.path, path);
    set_text(parameter.unit, unit);
    parameter.value = value;
}

void digest_to_hex(const std::uint8_t digest[32], char output[65]) {
    static constexpr char kHex[] = "0123456789abcdef";
    for (std::size_t index = 0u; index < 32u; ++index) {
        output[index * 2u] = kHex[digest[index] >> 4u];
        output[index * 2u + 1u] = kHex[digest[index] & 0x0fu];
    }
    output[64] = '\0';
}

std::vector<std::uint8_t> make_jgtb_blob(double pitch_gain) {
    using namespace jihad::control;
    const std::size_t body_size =
        sizeof(GainTableHeader) + sizeof(GainTableAnchor);
    std::vector<std::uint8_t> blob(
        body_size + sizeof(GainTableFooter), 0u);
    auto* header = reinterpret_cast<GainTableHeader*>(blob.data());
    header->magic = GAIN_TABLE_MAGIC;
    header->version_major = GAIN_TABLE_VERSION_MAJOR;
    header->version_minor = GAIN_TABLE_VERSION_MINOR;
    header->state_dim = GAIN_TABLE_STATE_DIM;
    header->input_dim = GAIN_TABLE_INPUT_DIM;
    header->mach_count = 1u;
    header->altitude_count = 1u;
    header->anchor_count = 1u;
    header->anchor_size_bytes = sizeof(GainTableAnchor);
    header->design_dt_s = 0.004;
    header->design_delta_max_rad = 0.3;
    header->design_source_sha256[0] = 1u;
    std::memcpy(header->vehicle_id, "binding-test", 13u);
    header->attitude_unit =
        static_cast<std::uint16_t>(GainTableUnit::Radian);
    header->rate_unit =
        static_cast<std::uint16_t>(GainTableUnit::RadianPerSecond);
    header->input_unit =
        static_cast<std::uint16_t>(GainTableUnit::NewtonMetre);
    header->state_frame =
        static_cast<std::uint16_t>(GainTableFrame::BodyFrd);
    header->input_frame =
        static_cast<std::uint16_t>(GainTableFrame::BodyFrd);
    header->discretization =
        static_cast<std::uint16_t>(GainTableDiscretization::ForwardEuler);
    header->state_order =
        static_cast<std::uint16_t>(
            GainTableStateOrder::AttitudeErrorThenBodyRate);
    header->schedule_axes =
        static_cast<std::uint16_t>(GainTableScheduleAxes::MachThenAltitudeM);
    auto* anchor = reinterpret_cast<GainTableAnchor*>(
        blob.data() + sizeof(GainTableHeader));
    anchor->mach = 0.5;
    anchor->altitude_m = 1000.0;
    for (std::size_t index = 0u; index < 6u; ++index) {
        anchor->A[index][index] = 0.5;
        anchor->P[index][index] = 1.0;
    }
    anchor->K[1][4] = pitch_gain;
    anchor->moment_max_nm[0] = 10.0;
    anchor->moment_max_nm[1] = 10.0;
    anchor->moment_max_nm[2] = 10.0;
    auto* footer = reinterpret_cast<GainTableFooter*>(
        blob.data() + body_size);
    footer->crc32 = crc32_ieee(blob.data(), body_size);
    return blob;
}

void bind_jgtb_artifact(
    runtime::FlightGncRuntimePackage* package,
    const std::vector<std::uint8_t>& blob) {
    ASSERT_NE(package, nullptr);
    control::GainTableView view{};
    runtime::GainTableLoadReport report{};
    ASSERT_EQ(runtime::parse_gain_table(
                  blob.data(), blob.size(), &view, &report),
              runtime::GainTableLoadStatus::Ok)
        << report.reason;
    package->gain_schedule_artifact.present = true;
    package->gain_schedule_artifact.format =
        runtime::FlightGainScheduleFormat::Jgtb;
    package->gain_schedule_artifact.byte_length =
        static_cast<std::uint32_t>(blob.size());
    package->gain_schedule_artifact.design_dt_s = 0.004;
    digest_to_hex(report.artifact_sha256,
                  package->gain_schedule_artifact.sha256);
}

std::vector<std::uint8_t> make_jtls_blob(double k_a) {
    using namespace jihad::control;
    const std::size_t body_size =
        sizeof(ThreeLoopGainTableHeader) + sizeof(ThreeLoopGainAnchor);
    std::vector<std::uint8_t> blob(
        body_size + sizeof(ThreeLoopGainTableFooter), 0u);
    auto* header =
        reinterpret_cast<ThreeLoopGainTableHeader*>(blob.data());
    header->magic = THREE_LOOP_GAIN_TABLE_MAGIC;
    header->version_major = THREE_LOOP_GAIN_TABLE_VERSION_MAJOR;
    header->version_minor = THREE_LOOP_GAIN_TABLE_VERSION_MINOR;
    header->mach_count = 1u;
    header->altitude_count = 1u;
    header->anchor_count = 1u;
    header->anchor_size_bytes = sizeof(ThreeLoopGainAnchor);
    auto* anchor = reinterpret_cast<ThreeLoopGainAnchor*>(
        blob.data() + sizeof(ThreeLoopGainTableHeader));
    anchor->mach = 0.5;
    anchor->altitude_m = 1000.0;
    anchor->k_a = k_a;
    anchor->k_q = 1.0;
    anchor->k_d = 0.5;
    anchor->k_roll = 0.3;
    anchor->moment_max[0] = 100.0;
    anchor->moment_max[1] = 100.0;
    anchor->moment_max[2] = 100.0;
    auto* footer = reinterpret_cast<ThreeLoopGainTableFooter*>(
        blob.data() + body_size);
    footer->crc32 = crc32_ieee(blob.data(), body_size);
    return blob;
}

std::vector<std::uint8_t> make_jtlq_blob(double k_a_star) {
    using namespace jihad::control;
    const std::size_t body_size = sizeof(QNormalisedThreeLoopGainTableHeader) +
                                  sizeof(QNormalisedThreeLoopGainAnchor);
    std::vector<std::uint8_t> blob(
        body_size + sizeof(QNormalisedThreeLoopGainTableFooter), 0u);
    auto* header = reinterpret_cast<QNormalisedThreeLoopGainTableHeader*>(
        blob.data());
    header->magic = Q_NORMALISED_THREE_LOOP_GAIN_TABLE_MAGIC;
    header->version_major = Q_NORMALISED_THREE_LOOP_VERSION_MAJOR;
    header->version_minor = Q_NORMALISED_THREE_LOOP_VERSION_MINOR;
    header->mach_count = 1u;
    header->altitude_count = 1u;
    header->anchor_count = 1u;
    header->anchor_size_bytes = sizeof(QNormalisedThreeLoopGainAnchor);
    auto* anchor = reinterpret_cast<QNormalisedThreeLoopGainAnchor*>(
        blob.data() + sizeof(QNormalisedThreeLoopGainTableHeader));
    anchor->mach = 0.5;
    anchor->altitude_m = 1000.0;
    anchor->k_a_star = k_a_star;
    anchor->k_q_star = 50000.0;
    anchor->k_d_star = 25000.0;
    anchor->k_roll_star = 15000.0;
    anchor->moment_max_star[0] = 5000000.0;
    anchor->moment_max_star[1] = 5000000.0;
    anchor->moment_max_star[2] = 5000000.0;
    auto* footer = reinterpret_cast<QNormalisedThreeLoopGainTableFooter*>(
        blob.data() + body_size);
    footer->crc32 = crc32_ieee(blob.data(), body_size);
    return blob;
}

void bind_three_loop_artifact(
    runtime::FlightGncRuntimePackage* package,
    const std::vector<std::uint8_t>& blob,
    runtime::FlightGainScheduleFormat format) {
    ASSERT_NE(package, nullptr);
    runtime::GainTableLoadReport report{};
    if (format == runtime::FlightGainScheduleFormat::Jtls) {
        control::ThreeLoopGainTableView view{};
        ASSERT_EQ(runtime::parse_three_loop_gain_table(
                      blob.data(), blob.size(), &view, &report),
                  runtime::GainTableLoadStatus::Ok)
            << report.reason;
    } else {
        ASSERT_EQ(format, runtime::FlightGainScheduleFormat::Jtlq);
        control::QNormalisedThreeLoopGainTableView view{};
        ASSERT_EQ(runtime::parse_q_normalised_three_loop_gain_table(
                      blob.data(), blob.size(), &view, &report),
                  runtime::GainTableLoadStatus::Ok)
            << report.reason;
    }
    package->gain_schedule_artifact.present = true;
    package->gain_schedule_artifact.format = format;
    package->gain_schedule_artifact.byte_length =
        static_cast<std::uint32_t>(blob.size());
    package->gain_schedule_artifact.design_dt_s = 0.004;
    digest_to_hex(report.artifact_sha256,
                  package->gain_schedule_artifact.sha256);
}

TEST(FlightBindingsAuthorityBoundary, SignedDomainsDispatchDirectly) {
    const Packages packages = valid_packages();
    auto owned = build_flight_bindings(packages.gnc);

    EXPECT_FALSE(owned.dispatch_report.package_translation_invalid);
    ASSERT_NE(owned.nav, nullptr);
    ASSERT_NE(owned.guidance, nullptr);
    ASSERT_NE(owned.autopilot, nullptr);
    ASSERT_NE(owned.allocator, nullptr);
    EXPECT_STREQ(owned.dispatch_report.nav_id, "ekf15");
    EXPECT_STREQ(owned.dispatch_report.guidance_id, "guidance_program");
    EXPECT_STREQ(owned.dispatch_report.autopilot_id, "pid-cascade");
    EXPECT_STREQ(owned.dispatch_report.allocator_id, "fins");
}

TEST(FlightBindingsAuthorityBoundary, UnsupportedDerivedRuntimeModelFailsClosed) {
    Packages packages = valid_packages();
    packages.gnc.derived_model_count = 1u;
    auto owned = build_flight_bindings(packages.gnc);

    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_TRUE(owned.dispatch_report.unsupported_derived_runtime_model);
    EXPECT_EQ(owned.bindings.nav, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, DuplicateRuntimeParameterFailsClosed) {
    Packages packages = valid_packages();
    packages.gnc.runtime_parameter_count = 2u;
    for (auto& parameter : packages.gnc.runtime_parameters) {
        set_text(parameter.path, "guidance.pn_gain");
        set_text(parameter.unit, "1");
        parameter.value = 3.0;
    }
    auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, PerAxisPidRuntimeParametersReachBinding) {
    Packages packages = valid_packages();
    packages.gnc.runtime_parameter_count = 3u;
    set_text(packages.gnc.runtime_parameters[0].path,
             "control.per_axis_gains.kp_pitch");
    set_text(packages.gnc.runtime_parameters[0].unit, "1");
    packages.gnc.runtime_parameters[0].value = 2.2;
    set_text(packages.gnc.runtime_parameters[1].path,
             "control.per_axis_gains.ki_yaw");
    set_text(packages.gnc.runtime_parameters[1].unit, "1/s");
    packages.gnc.runtime_parameters[1].value = 0.3;
    set_text(packages.gnc.runtime_parameters[2].path,
             "control.per_axis_gains.kd_roll");
    set_text(packages.gnc.runtime_parameters[2].unit, "s");
    packages.gnc.runtime_parameters[2].value = 0.4;

    auto owned = build_flight_bindings(packages.gnc);

    EXPECT_FALSE(owned.dispatch_report.package_translation_invalid);
    EXPECT_NE(owned.autopilot, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, AdvancedGncRuntimeParametersReachBinding) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc, "navigation.ekf_q_diag.0", "mixed", 0.05);
    add_parameter(&packages.gnc,
                  "control.attitude_loop.k_att_pitch", "1", 8.0);
    add_parameter(&packages.gnc,
                  "control.rate_loop.omega_lpf_cutoff_hz", "Hz", 40.0);
    add_parameter(&packages.gnc,
                  "control.alpha_auth.alpha_ff_limit_rad", "rad", 0.2);
    add_parameter(&packages.gnc,
                  "control.alt_hold.cmd_limit_rad", "rad", 0.17);
    add_parameter(&packages.gnc, "guidance.pn_gain", "1", 5.0);
    add_parameter(&packages.gnc,
                  "allocation.fin_delta_scale.0", "1", 0.8);

    auto owned = build_flight_bindings(packages.gnc);

    EXPECT_FALSE(owned.dispatch_report.package_translation_invalid);
    EXPECT_NE(owned.nav, nullptr);
    EXPECT_NE(owned.guidance, nullptr);
    EXPECT_NE(owned.autopilot, nullptr);
    EXPECT_NE(owned.allocator, nullptr);
    const auto* nav = dynamic_cast<const gnc::EKF15Navigation*>(owned.nav.get());
    const auto* controller =
        dynamic_cast<const gnc::PIDCascadeAutopilot*>(owned.autopilot.get());
    const auto* allocator =
        dynamic_cast<const gnc::FinAllocator*>(owned.allocator.get());
    ASSERT_NE(nav, nullptr);
    ASSERT_NE(controller, nullptr);
    ASSERT_NE(allocator, nullptr);
    EXPECT_DOUBLE_EQ(nav->config().process_noise.accel_noise_density, 0.05);
    EXPECT_DOUBLE_EQ(controller->params().K_att_pitch, 8.0);
    EXPECT_DOUBLE_EQ(controller->params().omega_lpf_cutoff_hz, 40.0);
    EXPECT_DOUBLE_EQ(controller->params().alpha_ff_limit_rad, 0.2);
    EXPECT_DOUBLE_EQ(controller->params().alt_hold_cmd_limit_rad, 0.17);
    EXPECT_DOUBLE_EQ(allocator->params().delta_scale.x(), 0.8);
}

TEST(FlightBindingsAuthorityBoundary, FinServoRuntimeParametersReachBinding) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "actuators.fin_servo.delta_max_deg", "deg", 20.0);
    add_parameter(&packages.gnc,
                  "actuators.fin_servo.delta_min_deg", "deg", -18.0);
    add_parameter(&packages.gnc,
                  "actuators.fin_servo.rate_max_dps", "deg/s", 492.0);

    auto owned = build_flight_bindings(packages.gnc);

    EXPECT_FALSE(owned.dispatch_report.package_translation_invalid);
    EXPECT_NE(owned.allocator, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, ServoLagIsDesignOnlyAndFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "actuators.fin_servo.tau_servo_s", "s", 0.031);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, UnknownGuidanceLawFailsClosed) {
    Packages packages = valid_packages();
    set_text(packages.gnc.guidance_program[0].law_id, "not-a-flight-law");
    auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.guidance, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, NonIntegralSchedulerRateFailsClosed) {
    Packages packages = valid_packages();
    packages.gnc.scheduler_rates.control_hz = 249.5;
    packages.gnc.scheduler_rates.allocation_hz = 249.5;
    auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, MissingSensorAcceptanceRowFailsClosed) {
    Packages packages = valid_packages();
    --packages.gnc.sensor_acceptance_count;
    auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary,
     ParameterForInactiveControllerFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc, "control.smc.k_pitch", "rad/s2", 3.0);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsAuthorityBoundary,
     ParameterForInactiveGuidanceLawFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "guidance.optimal_pn_n_prime", "1", 5.0);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.guidance, nullptr);
}

TEST(FlightBindingsAuthorityBoundary,
     ParameterForInactiveNavigationBackendFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc, "navigation.ukf15_alpha", "1", 0.2);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.nav, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, UnknownSuffixFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "control.attitude_loop.k_att_pitch_typo", "1", 8.0);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, WrongUnitFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "control.attitude_loop.k_att_pitch", "Hz", 8.0);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, OutOfRangeIndexFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "navigation.ekf_q_diag.7", "mixed", 0.01);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, RawControlParamsFailClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc, "control.params.kp", "1", 3.0);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, FusedTopologyFailsClosedOnBoard) {
    Packages packages = valid_packages();
    packages.gnc.fused_reserve_topology = true;
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_TRUE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsAuthorityBoundary, NonBinaryBooleanFailsClosed) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "control.alt_hold.direct_fin_output", "bool", 0.5);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary, NonIntegralQpIterationCountFailsClosed) {
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "linear-mpc");
    add_parameter(&packages.gnc,
                  "control.lmpc.qp_max_iters", "count", 20.5);
    EXPECT_TRUE(build_flight_bindings(packages.gnc)
                    .dispatch_report.package_translation_invalid);
}

TEST(FlightBindingsAuthorityBoundary,
     SignedRatesAndControlDelayReachRuntimeBindings) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "control.control_start_delay_s", "s", 1.75);
    const auto owned = build_flight_bindings(packages.gnc);
    ASSERT_FALSE(owned.dispatch_report.package_translation_invalid);
    EXPECT_EQ(owned.bindings.scheduler_rates.nav_rate_hz, 250u);
    EXPECT_EQ(owned.bindings.scheduler_rates.guidance_rate_hz, 50u);
    EXPECT_EQ(owned.bindings.scheduler_rates.control_rate_hz, 250u);
    EXPECT_EQ(owned.bindings.scheduler_rates.telemetry_rate_hz, 10u);
    EXPECT_EQ(owned.bindings.scheduler_rates.health_rate_hz, 10u);
    EXPECT_DOUBLE_EQ(owned.bindings.control_not_before_s, 1.75);
}

TEST(FlightBindingsAuthorityBoundary, PidAntiWindupValuesReachController) {
    Packages packages = valid_packages();
    add_parameter(&packages.gnc,
                  "control.attitude_loop.kaw_att_back_calc_pitch",
                  "1/s", 0.7);
    add_parameter(&packages.gnc,
                  "control.rate_loop.kaw_back_calc_yaw", "1/s", 0.9);
    const auto owned = build_flight_bindings(packages.gnc);
    const auto* controller =
        dynamic_cast<const gnc::PIDCascadeAutopilot*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_DOUBLE_EQ(controller->params().Kaw_att_back_calc.y(), 0.7);
    EXPECT_DOUBLE_EQ(controller->params().Kaw_back_calc.z(), 0.9);
}

TEST(FlightBindingsAuthorityBoundary, IndiDampingReachesController) {
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "dynamic-inversion");
    add_parameter(&packages.gnc,
                  "control.indi.g_pinv_damping", "1", 0.0125);
    const auto owned = build_flight_bindings(packages.gnc);
    const auto* controller =
        dynamic_cast<const gnc::IndiAutopilot*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_DOUBLE_EQ(controller->params().g_pinv_damping, 0.0125);
}

TEST(FlightBindingsAuthorityBoundary, LmpcQpValuesReachController) {
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "linear-mpc");
    add_parameter(&packages.gnc,
                  "control.lmpc.qp_max_iters", "count", 37.0);
    add_parameter(&packages.gnc, "control.lmpc.qp_eps_pri", "1", 1.0e-5);
    add_parameter(&packages.gnc, "control.lmpc.qp_eps_dual", "1", 2.0e-5);
    add_parameter(&packages.gnc, "control.lmpc.qp_rho", "1", 0.75);
    const auto owned = build_flight_bindings(packages.gnc);
    const auto* controller =
        dynamic_cast<const gnc::LinearMpcController*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_EQ(controller->params().qp_opts.max_iters, 37);
    EXPECT_DOUBLE_EQ(controller->params().qp_opts.eps_pri, 1.0e-5);
    EXPECT_DOUBLE_EQ(controller->params().qp_opts.eps_dual, 2.0e-5);
    EXPECT_DOUBLE_EQ(controller->params().qp_opts.rho, 0.75);
}

TEST(FlightBindingsGainSchedule, LqrWithoutArtifactFailsClosed) {
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "lqr");
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::Missing);
    EXPECT_TRUE(owned.dispatch_report.gain_schedule_blocks_arming());
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, ExactSignedJgtbIsMounted) {
    auto blob = make_jgtb_blob(2.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "lqr");
    bind_jgtb_artifact(&packages.gnc, blob);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::Ready);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_anchor_count, 1);
    const auto* controller =
        dynamic_cast<const gnc::LqrController*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_TRUE(controller->scheduling_active());
}

TEST(FlightBindingsGainSchedule, DigestMismatchFailsBeforeMount) {
    auto blob = make_jgtb_blob(2.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "lqr");
    bind_jgtb_artifact(&packages.gnc, blob);
    packages.gnc.gain_schedule_artifact.sha256[0] =
        packages.gnc.gain_schedule_artifact.sha256[0] == '0' ? '1' : '0';
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::DigestRejected);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_anchor_count, 0);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, SignedLengthMismatchFailsClosed) {
    auto blob = make_jgtb_blob(2.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "lqr");
    bind_jgtb_artifact(&packages.gnc, blob);
    ++packages.gnc.gain_schedule_artifact.byte_length;
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::LengthRejected);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, SignedTimingMismatchFailsClosed) {
    auto blob = make_jgtb_blob(2.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "lqr");
    bind_jgtb_artifact(&packages.gnc, blob);
    packages.gnc.gain_schedule_artifact.design_dt_s = 0.005;
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::TimingRejected);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, ArtifactFormatMustMatchController) {
    auto blob = make_jgtb_blob(2.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "three-loop");
    bind_jgtb_artifact(&packages.gnc, blob);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::FormatMismatch);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, JtlsIsMountedOnThreeLoopController) {
    auto blob = make_jtls_blob(1.25);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "three-loop");
    bind_three_loop_artifact(
        &packages.gnc, blob, runtime::FlightGainScheduleFormat::Jtls);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::Ready);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_anchor_count, 1);
    const auto* controller =
        dynamic_cast<const gnc::ThreeLoopAutopilot*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_TRUE(controller->scheduling_active());
    EXPECT_FALSE(controller->q_normalised_scheduling_active());
}

TEST(FlightBindingsGainSchedule, JtlqIsMountedOnThreeLoopController) {
    auto blob = make_jtlq_blob(50000.0);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "three-loop");
    bind_three_loop_artifact(
        &packages.gnc, blob, runtime::FlightGainScheduleFormat::Jtlq);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::Ready);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_anchor_count, 1);
    const auto* controller =
        dynamic_cast<const gnc::ThreeLoopAutopilot*>(owned.autopilot.get());
    ASSERT_NE(controller, nullptr);
    EXPECT_FALSE(controller->scheduling_active());
    EXPECT_TRUE(controller->q_normalised_scheduling_active());
}

TEST(FlightBindingsGainSchedule, EnabledWithoutArtifactFailsClosed) {
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "three-loop");
    add_parameter(&packages.gnc,
                  "control.gain_schedule_enabled", "bool", 1.0);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::Missing);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, DisabledArtifactFailsClosed) {
    auto blob = make_jtls_blob(1.25);
    runtime::inject_gain_table_flash_buffer_for_tests(blob.data(), blob.size());
    Packages packages = valid_packages();
    set_text(packages.gnc.control_id, "three-loop");
    add_parameter(&packages.gnc,
                  "control.gain_schedule_enabled", "bool", 0.0);
    bind_three_loop_artifact(
        &packages.gnc, blob, runtime::FlightGainScheduleFormat::Jtls);
    const auto owned = build_flight_bindings(packages.gnc);
    EXPECT_EQ(owned.dispatch_report.gain_schedule_status,
              GainScheduleBindStatus::BackendMismatch);
    EXPECT_EQ(owned.bindings.autopilot, nullptr);
}

TEST(FlightBindingsGainSchedule, AuthoredGainChangesFlightCommand) {
    Packages low_packages = valid_packages();
    set_text(low_packages.gnc.control_id, "lqr");
    auto low_blob = make_jgtb_blob(1.0);
    runtime::inject_gain_table_flash_buffer_for_tests(
        low_blob.data(), low_blob.size());
    bind_jgtb_artifact(&low_packages.gnc, low_blob);
    auto low = build_flight_bindings(low_packages.gnc);

    Packages high_packages = valid_packages();
    set_text(high_packages.gnc.control_id, "lqr");
    auto high_blob = make_jgtb_blob(3.0);
    runtime::inject_gain_table_flash_buffer_for_tests(
        high_blob.data(), high_blob.size());
    bind_jgtb_artifact(&high_packages.gnc, high_blob);
    auto high = build_flight_bindings(high_packages.gnc);

    ASSERT_NE(low.autopilot, nullptr);
    ASSERT_NE(high.autopilot, nullptr);
    gnc::NavState nav{};
    nav.omega_body.y() = 1.0;
    nav.alt = 1000.0;
    nav.air_data.valid = true;
    nav.air_data.mach = 0.5;
    gnc::GuidanceCmd command{};
    const auto low_output = low.autopilot->compute(nav, command, 0);
    const auto high_output = high.autopilot->compute(nav, command, 0);
    EXPECT_DOUBLE_EQ(low_output.moment_body.y(), -1.0);
    EXPECT_DOUBLE_EQ(high_output.moment_body.y(), -3.0);
}

}  // namespace
}  // namespace jihad::firmware
