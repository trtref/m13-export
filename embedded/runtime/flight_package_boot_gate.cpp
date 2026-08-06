// SPDX-License-Identifier: Apache-2.0
// @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002
// CATEGORY: flight_essential

#include "jihad/runtime/flight_package_boot_gate.hpp"

namespace jihad::runtime {
namespace {

bool package_slot_is_absent(const std::uint8_t* partition,
                            std::size_t size) noexcept {
    if (partition == nullptr || size == 0U) {
        return true;
    }
    if (size < 4U) {
        return false;
    }
    for (std::size_t index = 0U; index < 4U; ++index) {
        if (partition[index] != 0xFFU) {
            return false;
        }
    }
    return true;
}

void digest_to_hex(const std::uint8_t digest[kFlightPackageDigestBytes],
                   char output[65]) noexcept {
    constexpr char kHex[] = "0123456789abcdef";
    for (std::size_t index = 0U; index < kFlightPackageDigestBytes; ++index) {
        output[index * 2U] = kHex[digest[index] >> 4U];
        output[index * 2U + 1U] = kHex[digest[index] & 0x0FU];
    }
    output[64U] = '\0';
}

FlightPackageBootGateStatus finish(
    FlightPackageBootGateOutputs* outputs,
    FlightPackageBootGateStatus status) noexcept {
    outputs->status = status;
    return status;
}

}  // namespace

const char* flight_package_boot_gate_status_name(
    FlightPackageBootGateStatus status) noexcept {
    switch (status) {
        case FlightPackageBootGateStatus::Ready:
            return "ready";
        case FlightPackageBootGateStatus::BoardEventMissing:
            return "board_event_missing";
        case FlightPackageBootGateStatus::InvalidArguments:
            return "invalid_arguments";
        case FlightPackageBootGateStatus::GncWireRejected:
            return "gnc_wire_rejected";
        case FlightPackageBootGateStatus::GncSemanticRejected:
            return "gnc_semantic_rejected";
        case FlightPackageBootGateStatus::BoardEventWireRejected:
            return "board_event_wire_rejected";
        case FlightPackageBootGateStatus::BoardEventSemanticRejected:
            return "board_event_semantic_rejected";
    }
    return "unknown";
}

FlightPackageBootGateStatus evaluate_flight_package_boot_gate(
    const FlightPackageBootGateInputs& inputs,
    FlightPackageBootGateOutputs* outputs) noexcept {
    if (outputs == nullptr) {
        return FlightPackageBootGateStatus::InvalidArguments;
    }
    *outputs = FlightPackageBootGateOutputs{};
    if (inputs.gnc_partition == nullptr ||
        inputs.gnc_authority_key == nullptr ||
        inputs.board_event_binding_authority_key == nullptr ||
        inputs.verifier == nullptr) {
        return finish(outputs,
                      FlightPackageBootGateStatus::InvalidArguments);
    }

    FlightPackageWireView gnc_view{};
    outputs->gnc_wire_status = load_flight_package_wire(
        inputs.gnc_partition, inputs.gnc_partition_size,
        FlightPackageWireKind::FlightGnc, inputs.gnc_authority_key,
        *inputs.verifier, &gnc_view, &outputs->gnc_wire_report);
    if (outputs->gnc_wire_status != FlightPackageWireStatus::Ok) {
        return finish(outputs,
                      FlightPackageBootGateStatus::GncWireRejected);
    }
    outputs->gnc_semantic_status = decode_flight_gnc_package(
        gnc_view, &outputs->gnc_package, &outputs->gnc_semantic_report);
    if (outputs->gnc_semantic_status != FlightPackageSemanticStatus::Ok) {
        return finish(outputs,
                      FlightPackageBootGateStatus::GncSemanticRejected);
    }
    outputs->gnc_ready = true;

    if (package_slot_is_absent(
            inputs.board_event_binding_partition,
            inputs.board_event_binding_partition_size)) {
        return finish(outputs, FlightPackageBootGateStatus::BoardEventMissing);
    }

    FlightPackageWireView board_event_view{};
    outputs->board_event_binding_wire_status = load_flight_package_wire(
        inputs.board_event_binding_partition,
        inputs.board_event_binding_partition_size,
        FlightPackageWireKind::BoardEventBinding,
        inputs.board_event_binding_authority_key, *inputs.verifier,
        &board_event_view, &outputs->board_event_binding_wire_report);
    if (outputs->board_event_binding_wire_status != FlightPackageWireStatus::Ok) {
        return finish(outputs,
                      FlightPackageBootGateStatus::BoardEventWireRejected);
    }

    char gnc_hash_hex[65] = {};
    digest_to_hex(gnc_view.payload_sha256, gnc_hash_hex);
    BoardEventBindingDecodeExpectations expectations{};
    expectations.flight_gnc_package_id = outputs->gnc_package.package_id;
    expectations.flight_gnc_package_hash = gnc_hash_hex;
    expectations.hardware_configuration_id = inputs.hardware_configuration_id;
    expectations.hardware_configuration_hash = inputs.hardware_configuration_hash;
    expectations.firmware_sha256 = inputs.firmware_sha256;
    outputs->board_event_binding_semantic_status =
        decode_board_event_binding_package(
            board_event_view, expectations, &outputs->board_event_package,
            &outputs->board_event_pins,
            &outputs->board_event_binding_semantic_report);
    if (outputs->board_event_binding_semantic_status !=
            FlightPackageSemanticStatus::Ok) {
        return finish(outputs,
                      FlightPackageBootGateStatus::BoardEventSemanticRejected);
    }
    outputs->board_event_ready = true;
    return finish(outputs, FlightPackageBootGateStatus::Ready);
}

}  // namespace jihad::runtime
