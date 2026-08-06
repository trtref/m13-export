// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/firmware_header.hpp
// @req SR-BRD-003 SR-BRD-004
//
// On-flash firmware header layout for boot-time signature verification.
//
// Lifecycle:
//   1. `partition_builder.py` (host tool, Python) hashes the firmware
//      `.bin` payload, signs `SHA-256(payload) || version || build_sha`
//      with the project Ed25519 key (shared root with audit chain), and
//      writes the resulting header + payload pair to the flash image.
//   2. The bootloader (or board_init.cpp on boards without a separate
//      bootloader region) reads the header from a fixed flash address,
//      recomputes SHA-256 over the payload, and invokes the
//      `IEd25519Verifier` to validate the signature.
//   3. If verification fails, the bootloader refuses to jump to the
//      application's Reset_Handler (SR-BRD-003). Concrete refuse-to-run
//      policy lives in board_init.cpp:
//        * Pixhawk 6X / MicoAir H743 (COTS): board_init.cpp calls
//          `verify_firmware()` on its own image as a self-check. On
//          failure it records the result in an `attestation` block for
//          the operator to inspect via telemetry.
//
// Layout (packed, on-flash, little-endian):
//
//   Offset  Size  Field
//   ------  ----  ------------------------------------------------
//     0     4     magic ('JFW1' = 0x3157464a in little-endian)
//     4     2     header_version  (1)
//     6     2     reserved        (0)
//     8     4     payload_size_bytes
//    12     4     payload_load_address  (where in flash payload starts)
//    16     8     build_sha (first 8 bytes of git SHA-256 of source tree)
//    24     8     build_timestamp_unix
//    32     2     version_major
//    34     2     version_minor
//    36     2     version_patch
//    38     2     reserved (0)
//    40     32    payload_sha256
//    72     64    signature (Ed25519 — over message defined below)
//   136     32    signer_public_key (Ed25519 — pinned per-build)
//   168     8     reserved2 (0)
//   ─────────────
//   176 total
//
// Signed message = magic || header_version || payload_size_bytes ||
//                  payload_load_address || build_sha || version_* ||
//                  payload_sha256
//   (i.e. everything in the header EXCEPT the signature itself and
//    the trailing reserved bytes; the signer's public key is INCLUDED
//    in the signed message via separate key-pinning step described
//    below — the on-flash signer_public_key is informational).
//
// Pin policy:
//   The bootloader has a HARDCODED `kAuthorizedSignerKey` constant
//   (project Ed25519 public key). The on-flash signer_public_key MUST
//   match it byte-for-byte; if it doesn't, verification fails BEFORE
//   the Ed25519 math runs. This eliminates the attack where a malicious
//   image carries its own valid-looking key + matching signature.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::bootloader {

// Magic bytes 'JFW1' (little-endian) — JIHAD firmware v1.
constexpr uint32_t kFirmwareHeaderMagic   = 0x3157464Au;
constexpr uint16_t kFirmwareHeaderVersion = 1u;

// Layout-locked sizes — must match every field's documented width.
constexpr std::size_t kSha256BytesField   = 32u;
constexpr std::size_t kEd25519SignBytes   = 64u;
constexpr std::size_t kEd25519PubKeyBytes = 32u;

#pragma pack(push, 1)  // allow-portability: on-flash firmware header layout is the bootloader wire contract, sizeof static_assert'd below — MOCK_DEBT::portability-pragma-pack-register-maps
struct FirmwareHeader {
    uint32_t magic;                                    // 0   'JFW1'
    uint16_t header_version;                           // 4
    uint16_t reserved0;                                // 6
    uint32_t payload_size_bytes;                       // 8
    uint32_t payload_load_address;                     // 12
    uint8_t  build_sha[8];                             // 16  first 8 bytes of git SHA
    uint64_t build_timestamp_unix;                     // 24
    uint16_t version_major;                            // 32
    uint16_t version_minor;                            // 34
    uint16_t version_patch;                            // 36
    uint16_t reserved1;                                // 38
    uint8_t  payload_sha256[kSha256BytesField];        // 40
    uint8_t  signature[kEd25519SignBytes];             // 72
    uint8_t  signer_public_key[kEd25519PubKeyBytes];   // 136
    uint8_t  reserved2[8];                             // 168
};
#pragma pack(pop)

constexpr std::size_t kFirmwareHeaderSize = 176u;
static_assert(sizeof(FirmwareHeader) == kFirmwareHeaderSize,
              "FirmwareHeader must be packed to exactly 176 bytes — "
              "this is the on-flash binary contract.");

// The signed-message slice within the FirmwareHeader (bytes 0..40 +
// the 32-byte payload_sha256). The signature covers exactly these
// bytes — NOT the signature field itself, and NOT the trailing
// signer_public_key or reserved2.
//
// On-flash offset 0  → slice byte 0     (magic + header_version + ...)
// On-flash offset 72 → end of slice    (after payload_sha256 finishes)
constexpr std::size_t kFirmwareHeaderSignedMessageBytes = 72u;

}  // namespace jihad::bootloader
