// SPDX-License-Identifier: Apache-2.0
// @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002
// CATEGORY: flight_essential
//
// Boot-time authority gate for active FlightGnc plus BoardEventBinding. It
// decodes event authority for the future coordinator but never dispatches
// hardware events by itself.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/flight_package_semantic_adapter.hpp"
#include "jihad/runtime/flight_package_wire_loader.hpp"

namespace jihad::runtime {

enum class FlightPackageBootGateStatus : std::uint8_t {
    Ready = 0,
    BoardEventMissing = 1,
    InvalidArguments = 2,
    GncWireRejected = 3,
    GncSemanticRejected = 4,
    BoardEventWireRejected = 5,
    BoardEventSemanticRejected = 6,
};

const char* flight_package_boot_gate_status_name(
    FlightPackageBootGateStatus status) noexcept;

struct FlightPackageBootGateInputs final {
    const std::uint8_t* gnc_partition = nullptr;
    std::size_t gnc_partition_size = 0U;
    const std::uint8_t* gnc_authority_key = nullptr;

    // nullptr/zero or an erased (0xFF) sector means no board-event authority.
    const std::uint8_t* board_event_binding_partition = nullptr;
    std::size_t board_event_binding_partition_size = 0U;
    const std::uint8_t* board_event_binding_authority_key = nullptr;
    const char* hardware_configuration_id = nullptr;
    const char* hardware_configuration_hash = nullptr;
    const char* firmware_sha256 = nullptr;

    IPayloadEd25519Verifier* verifier = nullptr;
};

struct FlightPackageBootGateOutputs final {
    FlightPackageBootGateStatus status =
        FlightPackageBootGateStatus::InvalidArguments;
    bool gnc_ready = false;
    bool board_event_ready = false;
    FlightPackageWireStatus gnc_wire_status =
        FlightPackageWireStatus::NullArgument;
    FlightPackageSemanticStatus gnc_semantic_status =
        FlightPackageSemanticStatus::NullArgument;
    FlightPackageWireStatus board_event_binding_wire_status =
        FlightPackageWireStatus::NullArgument;
    FlightPackageSemanticStatus board_event_binding_semantic_status =
        FlightPackageSemanticStatus::NullArgument;
    FlightGncRuntimePackage gnc_package{};
    BoardEventRuntimePackage board_event_package{};
    BoardEventBindingPins board_event_pins{};
    FlightPackageWireReport gnc_wire_report{};
    FlightPackageWireReport board_event_binding_wire_report{};
    FlightPackageSemanticReport gnc_semantic_report{};
    FlightPackageSemanticReport board_event_binding_semantic_report{};
};

// Validates and decodes JGNC first. Only after GNC succeeds does it inspect
// JBEB, whose GNC pin must match the decoded JGNC package and wire hash.
FlightPackageBootGateStatus evaluate_flight_package_boot_gate(
    const FlightPackageBootGateInputs& inputs,
    FlightPackageBootGateOutputs* outputs) noexcept;

}  // namespace jihad::runtime
