// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-FLIGHT-PACKAGE-001 SR-FLIGHT-PACKAGE-002

#include "jihad/runtime/flight_package_wire_loader.hpp"

#include "bootloader/signature_verify/sha256.hpp"

namespace jihad::runtime {
namespace {

constexpr std::size_t kDigestOffset = 12u;
constexpr std::size_t kSignatureOffset = 44u;
constexpr std::size_t kPublicKeyOffset = 108u;
constexpr std::size_t kCrcOffset = 140u;
constexpr std::uint16_t kWireVersion = 1u;

constexpr std::uint8_t kMagic[3][4] = {
    {'J', 'G', 'N', 'C'},
    {'J', 'E', 'X', 'E'},
    {'J', 'B', 'E', 'B'},
};

std::uint16_t read_u16_le(const std::uint8_t* bytes) noexcept {
    return static_cast<std::uint16_t>(bytes[0]) |
           static_cast<std::uint16_t>(
               static_cast<std::uint16_t>(bytes[1]) << 8u);
}

std::uint32_t read_u32_le(const std::uint8_t* bytes) noexcept {
    return static_cast<std::uint32_t>(bytes[0]) |
           (static_cast<std::uint32_t>(bytes[1]) << 8u) |
           (static_cast<std::uint32_t>(bytes[2]) << 16u) |
           (static_cast<std::uint32_t>(bytes[3]) << 24u);
}

std::uint32_t crc32_update(
    std::uint32_t state,
    const std::uint8_t* bytes,
    std::size_t length) noexcept {
    for (std::size_t i = 0u; i < length; ++i) {
        state ^= static_cast<std::uint32_t>(bytes[i]);
        for (std::uint8_t bit = 0u; bit < 8u; ++bit) {
            const std::uint32_t mask = 0u - (state & 1u);
            state = (state >> 1u) ^ (0xEDB88320u & mask);
        }
    }
    return state;
}

bool constant_time_equal(
    const std::uint8_t* left,
    const std::uint8_t* right,
    std::size_t length) noexcept {
    std::uint8_t difference = 0u;
    for (std::size_t i = 0u; i < length; ++i) {
        difference = static_cast<std::uint8_t>(
            difference | static_cast<std::uint8_t>(left[i] ^ right[i]));
    }
    return difference == 0u;
}

void digest_to_hex(
    const std::uint8_t digest[kFlightPackageDigestBytes],
    std::uint8_t output[kFlightPackageDigestBytes * 2u]) noexcept {
    constexpr char kHex[] = "0123456789abcdef";
    for (std::size_t i = 0u; i < kFlightPackageDigestBytes; ++i) {
        output[i * 2u] = static_cast<std::uint8_t>(kHex[digest[i] >> 4u]);
        output[i * 2u + 1u] =
            static_cast<std::uint8_t>(kHex[digest[i] & 0x0Fu]);
    }
}

FlightPackageWireStatus fail(
    FlightPackageWireStatus status,
    const char* reason,
    FlightPackageWireReport* report) noexcept {
    if (report != nullptr) {
        report->status = status;
        report->reason = reason;
    }
    return status;
}

}  // namespace

const char* flight_package_wire_status_name(
    FlightPackageWireStatus status) noexcept {
    switch (status) {
        case FlightPackageWireStatus::Ok: return "ok";
        case FlightPackageWireStatus::NullArgument: return "null_argument";
        case FlightPackageWireStatus::Truncated: return "truncated";
        case FlightPackageWireStatus::MagicMismatch: return "magic_mismatch";
        case FlightPackageWireStatus::VersionMismatch: return "version_mismatch";
        case FlightPackageWireStatus::HeaderSizeMismatch: return "header_size_mismatch";
        case FlightPackageWireStatus::PayloadSizeInvalid: return "payload_size_invalid";
        case FlightPackageWireStatus::Crc32Mismatch: return "crc32_mismatch";
        case FlightPackageWireStatus::Sha256Mismatch: return "sha256_mismatch";
        case FlightPackageWireStatus::AuthorityKeyMismatch: return "authority_key_mismatch";
        case FlightPackageWireStatus::SignatureMismatch: return "signature_mismatch";
    }
    return "unknown";
}

FlightPackageWireStatus load_flight_package_wire(
    const std::uint8_t* partition,
    std::size_t partition_length,
    FlightPackageWireKind expected_kind,
    const std::uint8_t trusted_public_key[kPayloadPublicKeySize],
    IPayloadEd25519Verifier& verifier,
    FlightPackageWireView* out_view,
    FlightPackageWireReport* out_report) noexcept {
    if (partition == nullptr || trusted_public_key == nullptr ||
        out_view == nullptr) {
        return fail(FlightPackageWireStatus::NullArgument,
                    "required argument is null", out_report);
    }
    if (partition_length < kFlightPackageWireHeaderBytes) {
        return fail(FlightPackageWireStatus::Truncated,
                    "partition is shorter than header", out_report);
    }
    const std::size_t kind_index = static_cast<std::size_t>(expected_kind);
    if (kind_index >= 3u ||
        !constant_time_equal(partition, kMagic[kind_index], 4u)) {
        return fail(FlightPackageWireStatus::MagicMismatch,
                    "package magic is not allowed here", out_report);
    }
    if (read_u16_le(partition + 4u) != kWireVersion) {
        return fail(FlightPackageWireStatus::VersionMismatch,
                    "unsupported wire version", out_report);
    }
    if (read_u16_le(partition + 6u) != kFlightPackageWireHeaderBytes) {
        return fail(FlightPackageWireStatus::HeaderSizeMismatch,
                    "wire header size mismatch", out_report);
    }
    const std::size_t payload_size = read_u32_le(partition + 8u);
    if (payload_size == 0u || payload_size > kFlightPackageMaxPayloadBytes ||
        payload_size > partition_length - kFlightPackageWireHeaderBytes) {
        return fail(FlightPackageWireStatus::PayloadSizeInvalid,
                    "declared payload size is invalid", out_report);
    }
    const std::uint8_t* payload = partition + kFlightPackageWireHeaderBytes;
    std::uint32_t crc = crc32_update(0xFFFFFFFFu, partition, kCrcOffset);
    crc = crc32_update(crc, payload, payload_size) ^ 0xFFFFFFFFu;
    if (crc != read_u32_le(partition + kCrcOffset)) {
        return fail(FlightPackageWireStatus::Crc32Mismatch,
                    "package CRC32 mismatch", out_report);
    }
    std::uint8_t measured_digest[kFlightPackageDigestBytes] = {};
    jihad::bootloader::sha256(payload, payload_size, measured_digest);
    if (!constant_time_equal(measured_digest, partition + kDigestOffset,
                             kFlightPackageDigestBytes)) {
        return fail(FlightPackageWireStatus::Sha256Mismatch,
                    "package SHA-256 mismatch", out_report);
    }
    if (!constant_time_equal(partition + kPublicKeyOffset, trusted_public_key,
                             kPayloadPublicKeySize)) {
        return fail(FlightPackageWireStatus::AuthorityKeyMismatch,
                    "package signer is not the provisioned authority",
                    out_report);
    }
    std::uint8_t digest_hex[kFlightPackageDigestBytes * 2u] = {};
    digest_to_hex(measured_digest, digest_hex);
    if (!verify_ed25519_trailer(
            digest_hex, sizeof(digest_hex), partition + kSignatureOffset,
            trusted_public_key, verifier)) {
        return fail(FlightPackageWireStatus::SignatureMismatch,
                    "package Ed25519 signature mismatch", out_report);
    }
    out_view->kind = expected_kind;
    out_view->payload = payload;
    out_view->payload_size = payload_size;
    out_view->envelope_size = kFlightPackageWireHeaderBytes + payload_size;
    for (std::size_t i = 0u; i < kFlightPackageDigestBytes; ++i) {
        out_view->payload_sha256[i] = measured_digest[i];
    }
    if (out_report != nullptr) {
        out_report->status = FlightPackageWireStatus::Ok;
        out_report->reason = "";
    }
    return FlightPackageWireStatus::Ok;
}

}  // namespace jihad::runtime
