// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/verify.hpp
// @req SR-BRD-003 SR-BRD-004
//
// Orchestrator: takes a FirmwareHeader + payload + IEd25519Verifier and
// answers "is this image authorised to run?".
//
// Failure mode is FAIL-CLOSED: any check failure → result NOT OK.
// Caller (board_init.cpp / dedicated bootloader) decides what to do:
//   * COTS boards (Pixhawk 6X / MicoAir H743): record result in
//     attestation block for telemetry forward; operator policy decides
//     whether to brick the board or just log.

#pragma once

#include <cstddef>
#include <cstdint>

#include "firmware_header.hpp"
#include "verifier.hpp"

namespace jihad::bootloader {

// Typed result code so the caller can distinguish failure modes.
// Numeric values are stable across releases — used by telemetry +
// boot-log analysers.
enum class VerifyResult : int {
    Ok                       = 0,
    BadMagic                 = 1,   // header magic != 'JFW1'
    UnsupportedHeaderVersion = 2,   // header_version != 1
    PayloadSizeInvalid       = 3,   // payload_size_bytes == 0 or
                                    // unreasonably large (sanity bound)
    PayloadHashMismatch      = 4,   // computed SHA-256 != header field
    SignerKeyNotAuthorized   = 5,   // signer_public_key != hardcoded
                                    // authorised key
    SignatureInvalid         = 6,   // Ed25519 verify rejected
    NullArgument             = 7,   // null header, payload, verifier
                                    // when len > 0
};

// Sanity bound on payload size — 4 MB. Catches obviously-corrupt
// headers that would otherwise cause us to hash gigabytes of
// random memory before failing. Boards with larger app images can
// raise this in board_init.cpp's call.
constexpr std::size_t kPayloadMaxBytesDefault = 4u * 1024u * 1024u;

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC: validate header magic + version + size bounds.
// Exposed for tests; verify() calls it first.
// ─────────────────────────────────────────────────────────────────────
[[nodiscard]] VerifyResult validate_header(
    const FirmwareHeader& hdr,
    std::size_t           max_payload_bytes = kPayloadMaxBytesDefault) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC: check the signer's on-flash public key against the
// hardcoded `authorized_key`. Constant-time comparison so a malicious
// image can't probe the key byte-by-byte via timing.
//
// `authorized_key` MUST point to at least `kEd25519PubKeyBytes` bytes.
// On real flight builds this is a static constexpr array initialised
// from the project-pinned Ed25519 public key.
// ─────────────────────────────────────────────────────────────────────
[[nodiscard]] bool signer_key_matches(
    const FirmwareHeader& hdr,
    const uint8_t         authorized_key[kEd25519PubKeyBytes]) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Full orchestrator. Recomputes SHA-256 over `payload[0..payload_len)`,
// confirms it matches `hdr.payload_sha256`, checks the signer key
// pin, then invokes the verifier on the signed-message slice
// (`hdr` bytes [0..kFirmwareHeaderSignedMessageBytes)).
//
// Arguments:
//   hdr             — on-flash firmware header (typically read from a
//                     fixed flash address; on COTS boards the header
//                     sits immediately after the vector table).
//   payload         — pointer to the application image bytes.
//   payload_len     — must equal `hdr.payload_size_bytes`.
//   authorized_key  — hardcoded project Ed25519 public key.
//   verifier        — concrete IEd25519Verifier (mock on host tests,
//                     PKA peripheral driver on flight).
//   max_payload_bytes — sanity bound; defaults to 4 MB.
// ─────────────────────────────────────────────────────────────────────
[[nodiscard]] VerifyResult verify_firmware(
    const FirmwareHeader& hdr,
    const uint8_t*        payload,
    std::size_t           payload_len,
    const uint8_t         authorized_key[kEd25519PubKeyBytes],
    IEd25519Verifier&     verifier,
    std::size_t           max_payload_bytes = kPayloadMaxBytesDefault) noexcept;

// Convenience accessor for tests + telemetry: stringify a VerifyResult.
const char* result_str(VerifyResult r) noexcept;

}  // namespace jihad::bootloader
