// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-FLIGHT-PACKAGE-002
//
// Bounded semantic decoding for active JGNC payloads plus a marker-only
// containment check for historical JEXE v2 envelopes. The cryptographic
// loader must run first. These adapters accept no VehicleDesignDraft,
// SimulationScenario, catalog, operational mission, or retired aggregate
// payload.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/flight_package_wire_loader.hpp"
#include "jihad/runtime/board_event_coordinator.hpp"

namespace jihad::runtime {

inline constexpr std::size_t kSemanticHashTextBytes = 65u;
inline constexpr std::size_t kSemanticTimestampBytes = 40u;
inline constexpr std::size_t kSemanticProfileBytes = 64u;
inline constexpr std::size_t kSemanticIdBytes = 48u;
// Mirrors the signed GNC authoring/runtime cap and the core guidance
// sequencer. Keeping this equal prevents a package that decodes but cannot be
// consumed by the flight program.
inline constexpr std::size_t kMaxFlightGncGuidanceSegments = 16u;
inline constexpr std::size_t kMaxRuntimeParameters = 192u;
inline constexpr std::size_t kMaxSensorAcceptanceRows = 32u;
inline constexpr std::size_t kMaxDerivedRuntimeModels = 32u;

enum class FlightPackageSemanticStatus : std::uint8_t {
    Ok = 0u,
    NullArgument,
    WrongPackageKind,
    InvalidJson,
    MissingField,
    DuplicateField,
    UnknownField,
    BoundsExceeded,
    SchemaMismatch,
    InvalidValue,
    AuthorityBindingMismatch,
    // The wire payload is structurally valid, but its schema has been
    // withdrawn from flight authority.  Callers must treat this exactly like
    // every other non-Ok status and must not activate the decoded values.
    ContainedSchema,
};

struct FlightPackageSemanticReport final {
    FlightPackageSemanticStatus status =
        FlightPackageSemanticStatus::NullArgument;
    const char* field = "";
    const char* reason = "not_decoded";
    std::size_t byte_offset = 0u;
};

struct FlightSchedulerRates final {
    double nav_hz = 0.0;
    double guidance_hz = 0.0;
    double control_hz = 0.0;
    double allocation_hz = 0.0;
    double telemetry_hz = 0.0;
    double health_hz = 0.0;
};

struct FlightQualifiedEnvelope final {
    double altitude_m_min = 0.0;
    double altitude_m_max = 0.0;
    double speed_m_s_min = 0.0;
    double speed_m_s_max = 0.0;
    double mach_min = 0.0;
    double mach_max = 0.0;
    double qbar_pa_min = 0.0;
    double qbar_pa_max = 0.0;
    double mass_kg_min = 0.0;
    double mass_kg_max = 0.0;
    double max_target_range_m = 0.0;
    std::uint32_t max_waypoints = 0u;
    bool allow_ground_launch = false;
    bool allow_air_launch = false;
    bool allow_sea_launch = false;
};

struct FlightGuidanceSegment final {
    char law_id[kSemanticIdBytes] = {};
    char guard_id[kSemanticIdBytes] = {};
    bool has_guard_value = false;
    double guard_value = 0.0;
    char reference_epoch[kSemanticIdBytes] = {};
    char preactivation_policy[kSemanticIdBytes] = {};
    char reset_policy[kSemanticIdBytes] = {};
    double guard_dwell_s = 0.0;
    bool crossfade_handoff = false;
    double handoff_duration_s = 0.0;
    double handoff_slew_rate_mps3 = 0.0;
};

struct FlightRuntimeParameter final {
    char path[128] = {};
    double value = 0.0;
    char unit[32] = {};
};

enum class FlightSensorPhase : std::uint8_t { Boost = 0u, Coast = 1u, Terminal = 2u };
enum class FlightSensorKind : std::uint8_t { Imu = 0u, Baro = 1u, Mag = 2u, Gps = 3u };

struct FlightSensorAcceptance final {
    FlightSensorPhase phase = FlightSensorPhase::Boost;
    FlightSensorKind sensor = FlightSensorKind::Imu;
    bool accepted = false;
};

struct FlightDerivedRuntimeModel final {
    char field_id[kSemanticIdBytes] = {};
    double value = 0.0;
    char unit[32] = {};
    char frame[32] = {};
    char derivation_id[kSemanticIdBytes] = {};
    char source_hash[kSemanticHashTextBytes] = {};
};

enum class FlightGainScheduleFormat : std::uint8_t {
    Jgtb = 0u,
    Jtls = 1u,
    Jtlq = 2u,
};

// Exact binding for a separately stored scheduled-gain artifact. The binding
// itself is part of the signed FlightGncPackage body; the board must recompute
// the artifact digest and compare all four fields before mounting any table.
struct FlightGainScheduleArtifact final {
    bool present = false;
    FlightGainScheduleFormat format = FlightGainScheduleFormat::Jgtb;
    char sha256[kSemanticHashTextBytes] = {};
    std::uint32_t byte_length = 0u;
    double design_dt_s = 0.0;
};

struct FlightSeekerRuntimeConfig final {
    bool present = false;
    char kind[24] = {};
    char activation_guard[kSemanticIdBytes] = {};
    bool has_activation_guard_value = false;
    double activation_guard_value = 0.0;
    double fov_half_angle_rad = 0.0;
    double boresight_az_rad = 0.0;
    double boresight_el_rad = 0.0;
    double min_range_m = 0.0;
    double max_range_m = 0.0;
};

struct FlightGncRuntimePackage final {
    char package_id[kSemanticIdBytes] = {};
    char compiler_version[kSemanticProfileBytes] = {};
    char created_at[kSemanticTimestampBytes] = {};
    char navigation_id[kSemanticIdBytes] = {};
    char control_id[kSemanticIdBytes] = {};
    char allocation_id[kSemanticIdBytes] = {};
    bool fused_reserve_topology = false;
    FlightGuidanceSegment
        guidance_program[kMaxFlightGncGuidanceSegments] = {};
    std::size_t guidance_segment_count = 0u;
    FlightRuntimeParameter runtime_parameters[kMaxRuntimeParameters] = {};
    std::size_t runtime_parameter_count = 0u;
    FlightSchedulerRates scheduler_rates{};
    FlightSensorAcceptance sensor_acceptance[kMaxSensorAcceptanceRows] = {};
    std::size_t sensor_acceptance_count = 0u;
    FlightSeekerRuntimeConfig seeker{};
    FlightDerivedRuntimeModel derived_models[kMaxDerivedRuntimeModels] = {};
    std::size_t derived_model_count = 0u;
    FlightGainScheduleArtifact gain_schedule_artifact{};
    FlightQualifiedEnvelope qualified_envelope{};
    char gnc_design_hash[kSemanticHashTextBytes] = {};
};

FlightPackageSemanticStatus decode_flight_execution_package(
    const FlightPackageWireView& view,
    FlightPackageSemanticReport* report) noexcept;

FlightPackageSemanticStatus decode_flight_gnc_package(
    const FlightPackageWireView& view,
    FlightGncRuntimePackage* output,
    FlightPackageSemanticReport* report) noexcept;

struct BoardEventBindingPins final {
    char package_id[kSemanticIdBytes] = {};
    char flight_event_plan_id[kSemanticIdBytes] = {};
    char flight_event_plan_hash[kSemanticHashTextBytes] = {};
    char flight_gnc_package_id[kSemanticIdBytes] = {};
    char flight_gnc_package_hash[kSemanticHashTextBytes] = {};
    char hardware_configuration_id[kSemanticIdBytes] = {};
    char hardware_configuration_hash[kSemanticHashTextBytes] = {};
    char firmware_sha256[kSemanticHashTextBytes] = {};
};

struct BoardEventBindingDecodeExpectations final {
    const char* flight_gnc_package_id = nullptr;
    const char* flight_gnc_package_hash = nullptr;
    const char* hardware_configuration_id = nullptr;
    const char* hardware_configuration_hash = nullptr;
    const char* firmware_sha256 = nullptr;
};

FlightPackageSemanticStatus decode_board_event_binding_package(
    const FlightPackageWireView& view,
    const BoardEventBindingDecodeExpectations& expectations,
    BoardEventRuntimePackage* output,
    BoardEventBindingPins* pins,
    FlightPackageSemanticReport* report) noexcept;

const char* flight_package_semantic_status_name(
    FlightPackageSemanticStatus status) noexcept;

}  // namespace jihad::runtime
