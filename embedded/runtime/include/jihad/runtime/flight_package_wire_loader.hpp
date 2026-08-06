// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002
//
// Fail-closed loader for the active JGNC and JBEB envelopes plus the contained
// historical JEXE envelope. It validates the fixed wire boundary without
// allocating or parsing design data. No GCS mission wire kind exists in this
// board loader; any future transport requires its own explicit contract.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/payload_signature.hpp"

namespace jihad::runtime {

inline constexpr std::size_t kFlightPackageWireHeaderBytes = 144u;
inline constexpr std::size_t kFlightPackageDigestBytes = 32u;
inline constexpr std::size_t kFlightPackageMaxPayloadBytes =
    128u * 1024u - kFlightPackageWireHeaderBytes;

enum class FlightPackageWireKind : std::uint8_t {
    FlightGnc = 0u,
    FlightExecution = 1u,
    BoardEventBinding = 2u,
};

enum class FlightPackageWireStatus : std::uint8_t {
    Ok = 0u,
    NullArgument,
    Truncated,
    MagicMismatch,
    VersionMismatch,
    HeaderSizeMismatch,
    PayloadSizeInvalid,
    Crc32Mismatch,
    Sha256Mismatch,
    AuthorityKeyMismatch,
    SignatureMismatch,
};

const char* flight_package_wire_status_name(FlightPackageWireStatus status) noexcept;

struct FlightPackageWireView final {
    FlightPackageWireKind kind = FlightPackageWireKind::FlightGnc;
    const std::uint8_t* payload = nullptr;
    std::size_t payload_size = 0u;
    std::uint8_t payload_sha256[kFlightPackageDigestBytes] = {};
    std::size_t envelope_size = 0u;
};

struct FlightPackageWireReport final {
    FlightPackageWireStatus status = FlightPackageWireStatus::NullArgument;
    const char* reason = "not_loaded";
};

// `partition_length` may include erased flash after the envelope. The loader
// uses the signed header's bounded payload length and returns envelope_size.
// The caller supplies an independently provisioned authority key: the key
// carried in the envelope never becomes its own trust root.
FlightPackageWireStatus load_flight_package_wire(
    const std::uint8_t* partition,
    std::size_t partition_length,
    FlightPackageWireKind expected_kind,
    const std::uint8_t trusted_public_key[kPayloadPublicKeySize],
    IPayloadEd25519Verifier& verifier,
    FlightPackageWireView* out_view,
    FlightPackageWireReport* out_report) noexcept;

}  // namespace jihad::runtime
