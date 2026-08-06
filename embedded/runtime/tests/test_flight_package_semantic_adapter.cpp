// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-PACKAGE-002

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>
#include <string>

#include "jihad/runtime/flight_package_semantic_adapter.hpp"

namespace {

using namespace jihad::runtime;

constexpr char kGncJson[] =
    "{"
    "\"allocation_id\":\"fins\","
    "\"compiler_version\":\"test-1\","
    "\"control_id\":\"pid-cascade\","
    "\"created_at\":\"2026-08-04T00:00:00Z\","
    "\"derived_runtime_models\":[],"
    "\"execution_topology\":\"separated\","
    "\"gnc_design_hash\":"
      "\"5555555555555555555555555555555555555555555555555555555555555555\","
    "\"guidance_program\":[{"
      "\"guard\":\"immediate\","
      "\"guard_dwell_s\":0,"
      "\"guard_value\":null,"
      "\"handoff_duration_s\":0,"
      "\"handoff_slew_rate_mps3\":0,"
      "\"handoff_type\":\"immediate\","
      "\"law_id\":\"pn\","
      "\"preactivation_policy\":\"law_default\","
      "\"reference_epoch\":\"law_default\","
      "\"reset_policy\":\"law_default\"}],"
    "\"navigation_id\":\"ekf15\","
    "\"package_id\":\"gnc-1\","
    "\"qualified_envelope\":{"
      "\"allowed_launch_modes\":[\"ground\"],"
      "\"altitude_m_max\":100000,"
      "\"altitude_m_min\":0,"
      "\"mach_max\":10,"
      "\"mach_min\":0,"
      "\"mass_kg_max\":1000,"
      "\"mass_kg_min\":10,"
      "\"max_target_range_m\":200000,"
      "\"max_waypoints\":8,"
      "\"qbar_pa_max\":200000,"
      "\"qbar_pa_min\":0,"
      "\"speed_m_s_max\":3000,"
      "\"speed_m_s_min\":0},"
    "\"runtime_parameters\":[],"
    "\"scheduler_rates\":{"
      "\"allocation_hz\":200,"
      "\"control_hz\":200,"
      "\"guidance_hz\":50,"
      "\"health_hz\":10,"
      "\"nav_hz\":100,"
      "\"telemetry_hz\":20},"
    "\"schema_version\":\"m13.flight-gnc-package.v1\","
    "\"sensor_acceptance_matrix\":[]}"
;

constexpr char kExecutionJson[] =
    "{"
    "\"board_profiles\":[\"pixhawk-6x\"],"
    "\"capabilities\":[{"
      "\"acknowledgement_required\":true,"
      "\"allowed_phases\":[\"boost\"],"
      "\"capability_id\":\"stage-sep\","
      "\"continuity_required\":true,"
      "\"event_type\":\"separate_stage\","
      "\"hal_endpoint\":\"endpoint/board/pyro-1\","
      "\"max_retries\":1,"
      "\"timeout_ms\":100}],"
    "\"compatible_firmware_hashes\":["
      "\"3333333333333333333333333333333333333333333333333333333333333333\"],"
    "\"compiler_version\":\"test-1\","
    "\"created_at\":\"2026-08-04T00:00:00Z\","
    "\"event_profiles\":[{"
      "\"capability_ids\":[\"stage-sep\"],"
      "\"max_event_offset_s\":30,"
      "\"min_event_offset_s\":0,"
      "\"profile_id\":\"nominal\"}],"
    "\"flight_gnc_package_hash\":"
      "\"1111111111111111111111111111111111111111111111111111111111111111\","
    "\"flight_phase_policy\":{"
      "\"burnout_accel_g\":1,"
      "\"burnout_detection_ratio\":1,"
      "\"burnout_hold_s\":0.2,"
      "\"stage_burnout_times_s\":[5],"
      "\"stage_ignition_delays_s\":[0],"
      "\"start_in_free_flight\":false},"
    "\"hardware_configuration_hash\":"
      "\"4444444444444444444444444444444444444444444444444444444444444444\","
    "\"lifecycle\":[{"
      "\"dwell_s\":0,"
      "\"from_phase\":\"boost\","
      "\"guard\":\"burnout\","
      "\"guard_value\":null,"
      "\"to_phase\":\"coast\"}],"
    "\"package_id\":\"execution-1\","
    "\"schema_version\":\"m13.flight-execution-package.v2\"}"
;

constexpr char kBoardEventJson[] =
    "{"
    "\"board_component_id\":\"board/pixhawk-6x\","
    "\"board_profile\":\"mcu\","
    "\"created_at\":\"2026-08-06T00:00:00Z\","
    "\"event_bindings\":[{"
      "\"acknowledgement\":\"required\","
      "\"board_endpoint_id\":\"endpoint/pixhawk-6x/igniter0\","
      "\"component_instance_id\":\"igniter0\","
      "\"component_role\":\"propulsion-interface\","
      "\"continuity\":\"required\","
      "\"depends_on\":[],"
      "\"driver_id\":\"driver/stm32/gpio\","
      "\"event_id\":\"ignite\","
      "\"event_type\":\"ignite_stage\","
      "\"logical_capability_id\":\"stage0.ignite\","
      "\"max_attempts\":1,"
      "\"predicates\":[{"
        "\"kind\":\"operator_release\","
        "\"producer\":\"operations_gcs\","
        "\"release\":\"pre_t0_event_authorized\"}],"
      "\"refusal_policy\":\"fail_closed\","
      "\"timeout_s\":2,"
      "\"transport\":\"gpio\""
    "},{"
      "\"acknowledgement\":\"not_expected\","
      "\"board_endpoint_id\":\"endpoint/pixhawk-6x/pyro0\","
      "\"component_instance_id\":\"pyro0\","
      "\"component_role\":\"pyro\","
      "\"continuity\":\"required\","
      "\"depends_on\":[\"ignite\"],"
      "\"driver_id\":\"driver/stm32/gpio\","
      "\"event_id\":\"separate\","
      "\"event_type\":\"separate_stage\","
      "\"logical_capability_id\":\"stage0.separate\","
      "\"max_attempts\":1,"
      "\"predicates\":[{"
        "\"event_id\":\"ignite\","
        "\"kind\":\"elapsed_since_event\","
        "\"min_elapsed_s\":1,"
        "\"producer\":\"event_coordinator\""
      "},{"
        "\"dwell_s\":0.2,"
        "\"fact\":\"separation_confirmed\","
        "\"kind\":\"sensor_fact\","
        "\"producer\":\"board_safety_monitor\"}],"
      "\"refusal_policy\":\"fail_closed\","
      "\"timeout_s\":1,"
      "\"transport\":\"gpio\""
    "}],"
    "\"firmware_sha256\":"
      "\"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc\","
    "\"flight_event_plan_hash\":"
      "\"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee\","
    "\"flight_event_plan_id\":\"events-v1\","
    "\"flight_event_plan_schema\":\"m13.flight-event-plan.v1\","
    "\"flight_gnc_package_hash\":"
      "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\","
    "\"flight_gnc_package_id\":\"gnc.pkg.1\","
    "\"hardware_configuration_hash\":"
      "\"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\","
    "\"hardware_configuration_id\":\"hw.pixhawk.1\","
    "\"package_id\":\"beb-events-v1\","
    "\"schema_version\":\"m13.board-event-binding-package.v1\"}"
;

FlightPackageWireView view(
    FlightPackageWireKind kind,
    const char* json) {
    FlightPackageWireView result{};
    result.kind = kind;
    result.payload = reinterpret_cast<const std::uint8_t*>(json);
    result.payload_size = std::strlen(json);
    return result;
}

std::string replace_once(
    const char* input,
    const char* from,
    const char* to) {
    std::string result(input);
    const auto position = result.find(from);
    EXPECT_NE(position, std::string::npos);
    if (position != std::string::npos) {
        result.replace(position, std::strlen(from), to);
    }
    return result;
}

TEST(FlightPackageSemanticAdapter, ContainsExecutionV2ByBoundedMarkerOnly) {
    FlightPackageSemanticReport report{};
    ASSERT_EQ(decode_flight_execution_package(
                  view(FlightPackageWireKind::FlightExecution, kExecutionJson),
                  &report),
              FlightPackageSemanticStatus::ContainedSchema)
        << report.field << ": " << report.reason << " @" << report.byte_offset;
    EXPECT_STREQ(report.field, "schema_version");
    EXPECT_STREQ(report.reason, "flight_execution_v2_contained");
    EXPECT_STREQ(
        flight_package_semantic_status_name(report.status),
        "contained_schema");
}

TEST(FlightPackageSemanticAdapter, DecodesGncIntoBoundedRuntimeTypes) {
    FlightGncRuntimePackage package{};
    FlightPackageSemanticReport report{};
    ASSERT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, kGncJson),
                  &package, &report),
              FlightPackageSemanticStatus::Ok)
        << report.field << ": " << report.reason << " @" << report.byte_offset;
    EXPECT_STREQ(package.package_id, "gnc-1");
    EXPECT_STREQ(package.navigation_id, "ekf15");
    ASSERT_EQ(package.guidance_segment_count, 1u);
    EXPECT_STREQ(package.guidance_program[0].law_id, "pn");
    EXPECT_TRUE(package.qualified_envelope.allow_ground_launch);
    EXPECT_FALSE(package.gain_schedule_artifact.present);
}

TEST(FlightPackageSemanticAdapter, DecodesExactGainScheduleBinding) {
    const std::string json = replace_once(
        kGncJson,
        "\"guidance_program\":[{",
        "\"gain_schedule_artifact\":{" 
          "\"byte_length\":4096,"
          "\"design_dt_s\":0.005,"
          "\"format\":\"jgtb\","
          "\"sha256\":"
            "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"},"
        "\"guidance_program\":[{");
    FlightGncRuntimePackage package{};
    FlightPackageSemanticReport report{};
    ASSERT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, &report),
              FlightPackageSemanticStatus::Ok)
        << report.field << ": " << report.reason;
    EXPECT_TRUE(package.gain_schedule_artifact.present);
    EXPECT_EQ(package.gain_schedule_artifact.format,
              FlightGainScheduleFormat::Jgtb);
    EXPECT_EQ(package.gain_schedule_artifact.byte_length, 4096u);
    EXPECT_DOUBLE_EQ(package.gain_schedule_artifact.design_dt_s, 0.005);
}

TEST(FlightPackageSemanticAdapter, RejectsUnknownGainScheduleFormat) {
    const std::string json = replace_once(
        kGncJson, "\"guidance_program\":[{",
        "\"gain_schedule_artifact\":{" 
          "\"byte_length\":4,\"design_dt_s\":0.01,"
          "\"format\":\"unknown\","
          "\"sha256\":"
            "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"},"
        "\"guidance_program\":[{");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::InvalidValue);
}

TEST(FlightPackageSemanticAdapter, RejectsIncompleteGainScheduleEvidence) {
    const std::string json = replace_once(
        kGncJson, "\"guidance_program\":[{",
        "\"gain_schedule_artifact\":{" 
          "\"byte_length\":0,\"design_dt_s\":0,\"format\":\"jtls\","
          "\"sha256\":\"not-a-hash\"},"
        "\"guidance_program\":[{");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::InvalidValue);
}

TEST(FlightPackageSemanticAdapter, RejectsUnknownGainScheduleField) {
    const std::string json = replace_once(
        kGncJson, "\"guidance_program\":[{",
        "\"gain_schedule_artifact\":{" 
          "\"byte_length\":4,\"design_dt_s\":0.01,\"format\":\"jtlq\","
          "\"sha256\":"
            "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\","
          "\"vehicle\":\"forbidden\"},"
        "\"guidance_program\":[{");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::UnknownField);
}

TEST(FlightPackageSemanticAdapter, RejectsDuplicateGainScheduleField) {
    const std::string json = replace_once(
        kGncJson, "\"guidance_program\":[{",
        "\"gain_schedule_artifact\":{" 
          "\"byte_length\":4,\"byte_length\":4,\"design_dt_s\":0.01,"
          "\"format\":\"jgtb\","
          "\"sha256\":"
            "\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"},"
        "\"guidance_program\":[{");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::DuplicateField);
}

TEST(FlightPackageSemanticAdapter, RejectsDuplicateRootField) {
    const std::string json = replace_once(
        kGncJson,
        "\"allocation_id\":\"fins\",",
        "\"allocation_id\":\"fins\",\"allocation_id\":\"fins\",");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::DuplicateField);
}

TEST(FlightPackageSemanticAdapter, RejectsTrailingBytes) {
    const std::string json = std::string(kGncJson) + " trailing";
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::InvalidJson);
}

TEST(FlightPackageSemanticAdapter, RejectsRetiredBoardFieldInGncPackage) {
    const std::string json = replace_once(
        kGncJson,
        "\"allocation_id\":\"fins\",",
        "\"allocation_id\":\"fins\",\"board_profiles\":[\"pixhawk-6x\"],");
    FlightGncRuntimePackage package{};
    EXPECT_EQ(decode_flight_gnc_package(
                  view(FlightPackageWireKind::FlightGnc, json.c_str()),
                  &package, nullptr),
              FlightPackageSemanticStatus::UnknownField);
}

TEST(FlightPackageSemanticAdapter, ContainsMarkerWithBoundedWhitespace) {
    constexpr char json[] =
        "{\"unparsed_body\":false,\"schema_version\" : \n"
        " \"m13.flight-execution-package.v2\"}";
    EXPECT_EQ(decode_flight_execution_package(
                  view(FlightPackageWireKind::FlightExecution, json), nullptr),
              FlightPackageSemanticStatus::ContainedSchema);
}

TEST(FlightPackageSemanticAdapter, RejectsUnknownExecutionSchemaMarker) {
    constexpr char json[] =
        "{\"schema_version\":\"m13.flight-execution-package.v3\"}";
    EXPECT_EQ(decode_flight_execution_package(
                  view(FlightPackageWireKind::FlightExecution, json), nullptr),
              FlightPackageSemanticStatus::SchemaMismatch);
}

TEST(FlightPackageSemanticAdapter, TruncatedExecutionMarkerStaysBounded) {
    constexpr char json[] = "{\"schema_version\":\"m13.flight-execution";
    EXPECT_EQ(decode_flight_execution_package(
                  view(FlightPackageWireKind::FlightExecution, json),
                  nullptr),
              FlightPackageSemanticStatus::SchemaMismatch);
}

TEST(FlightPackageSemanticAdapter, DecodesBoardEventBindingIntoRuntimePackage) {
    BoardEventRuntimePackage package{};
    BoardEventBindingPins pins{};
    FlightPackageSemanticReport report{};
    BoardEventBindingDecodeExpectations expectations{};
    expectations.flight_gnc_package_id = "gnc.pkg.1";
    expectations.flight_gnc_package_hash =
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    expectations.hardware_configuration_id = "hw.pixhawk.1";
    expectations.hardware_configuration_hash =
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    expectations.firmware_sha256 =
        "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";

    ASSERT_EQ(decode_board_event_binding_package(
                  view(FlightPackageWireKind::BoardEventBinding,
                       kBoardEventJson),
                  expectations, &package, &pins, &report),
              FlightPackageSemanticStatus::Ok)
        << report.field << ": " << report.reason << " @" << report.byte_offset;

    EXPECT_TRUE(package.present);
    EXPECT_EQ(package.event_count, 2U);
    EXPECT_STREQ(pins.package_id, "beb-events-v1");
    EXPECT_STREQ(package.events[0].event_id, "ignite");
    EXPECT_STREQ(package.events[0].board_endpoint_id,
                 "endpoint/pixhawk-6x/igniter0");
    EXPECT_STREQ(package.events[0].driver_id, "driver/stm32/gpio");
    EXPECT_STREQ(package.events[0].transport, "gpio");
    EXPECT_EQ(package.events[0].event_type, BoardEventType::IgniteStage);
    EXPECT_EQ(package.events[0].endpoint_role,
              BoardEventEndpointRole::PropulsionInterface);
    EXPECT_EQ(package.events[0].predicate_count, 1U);
    EXPECT_EQ(package.events[0].predicates[0].kind,
              BoardEventPredicateKind::OperatorRelease);

    EXPECT_STREQ(package.events[1].event_id, "separate");
    EXPECT_EQ(package.events[1].dependency_count, 1U);
    EXPECT_EQ(package.events[1].dependencies[0], 0U);
    EXPECT_EQ(package.events[1].predicates[0].kind,
              BoardEventPredicateKind::ElapsedSinceEvent);
    EXPECT_EQ(package.events[1].predicates[0].reference_event_index, 0U);
    EXPECT_EQ(package.events[1].predicates[1].kind,
              BoardEventPredicateKind::SensorFact);
    EXPECT_DOUBLE_EQ(package.events[1].predicates[1].dwell_s, 0.2);
}

TEST(FlightPackageSemanticAdapter, RejectsBoardEventBindingPinMismatch) {
    BoardEventRuntimePackage package{};
    BoardEventBindingPins pins{};
    BoardEventBindingDecodeExpectations expectations{};
    expectations.firmware_sha256 =
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";

    EXPECT_EQ(decode_board_event_binding_package(
                  view(FlightPackageWireKind::BoardEventBinding,
                       kBoardEventJson),
                  expectations, &package, &pins, nullptr),
              FlightPackageSemanticStatus::AuthorityBindingMismatch);
}

TEST(FlightPackageSemanticAdapter, RejectsBoardEventBindingNonPriorDependency) {
    const std::string json = replace_once(
        kBoardEventJson, "\"depends_on\":[\"ignite\"]",
        "\"depends_on\":[\"missing\"]");
    BoardEventRuntimePackage package{};
    BoardEventBindingPins pins{};
    BoardEventBindingDecodeExpectations expectations{};

    EXPECT_EQ(decode_board_event_binding_package(
                  view(FlightPackageWireKind::BoardEventBinding, json.c_str()),
                  expectations, &package, &pins, nullptr),
              FlightPackageSemanticStatus::InvalidValue);
}

TEST(FlightPackageSemanticAdapter, RejectsBoardEventBindingWrongKind) {
    BoardEventRuntimePackage package{};
    BoardEventBindingPins pins{};
    BoardEventBindingDecodeExpectations expectations{};
    EXPECT_EQ(decode_board_event_binding_package(
                  view(FlightPackageWireKind::FlightGnc, kBoardEventJson),
                  expectations, &package, &pins, nullptr),
              FlightPackageSemanticStatus::WrongPackageKind);
}

TEST(FlightPackageSemanticAdapter, RejectsWrongEnvelopeKind) {
    EXPECT_EQ(decode_flight_execution_package(
                  view(FlightPackageWireKind::FlightGnc, kExecutionJson),
                  nullptr),
              FlightPackageSemanticStatus::WrongPackageKind);
}

}  // namespace
