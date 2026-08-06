// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/monocypher_verifier.hpp
// @req SR-BRD-004
// @req SR-DEP-001
//
// J-BPI.3e.5-ARM — Monocypher-backed Ed25519 verifier for ARM Cortex-M7.
//
// Closes MOCK_DEBT::chain-bin-ed25519-real-arm-pending + the 3 sibling
// per-loader signature stubs (mission / params / catalog).  Monocypher
// is a ~2000-LOC portable C library (BSD-2 / CC0) that provides
// `crypto_ed25519_check()` — a constant-time Ed25519 verification
// compatible with RFC 8032 and libsodium's `crypto_sign_verify_detached`.
//
// This verifier is compiled for BOTH host and ARM.  On the host the
// dlopen-libosium path remains the default (faster, already proven);
// on ARM this MonocypherVerifier becomes the default, replacing the
// fail-closed UnavailableVerifier.  The 4 loaders (mission / params /
// catalog / chain) call `default_payload_verifier()` which selects the
// appropriate backend at compile time.

#pragma once

#include <cstddef>
#include <cstdint>

#include "jihad/runtime/payload_signature.hpp"

namespace jihad::runtime {

// Shared constant-time Ed25519 (RFC 8032, SHA-512) detached-signature
// verify core. This is the SINGLE crypto implementation backing BOTH
// Ed25519 verifier interfaces on ARM:
//   * `MonocypherVerifier`            (IPayloadEd25519Verifier — the 4
//                                      signed FLASH payloads), and
//   * `CalibrationMonocypherVerifier` (ICalibrationEd25519Verifier — the
//                                      CAL record, cal_signature.cpp).
// Both interfaces are thin adapters that delegate here so the crypto
// lives exactly once (Rule #23, no duplicated Ed25519 code). It wraps
// monocypher's `crypto_ed25519_check` (the SHA-512 / libsodium-compatible
// variant, NOT the BLAKE2b `crypto_eddsa_check`). Returns true only on a
// cryptographically valid signature; collapses every error/forgery path
// to false (defence in depth — the caller cannot distinguish "invalid"
// from "malformed", both mean "refuse").
bool monocypher_ed25519_verify_detached(
    const std::uint8_t* message,
    std::size_t         message_len,
    const std::uint8_t  signature[64],
    const std::uint8_t  public_key[32]) noexcept;

class MonocypherVerifier final : public IPayloadEd25519Verifier {
public:
    MonocypherVerifier() noexcept = default;

    bool verify(const std::uint8_t* message,
                std::size_t         message_len,
                const std::uint8_t  signature[kPayloadSignatureSize],
                const std::uint8_t  public_key[kPayloadPublicKeySize])
        noexcept override;

    const char* name() const noexcept override { return "monocypher"; }
};

}  // namespace jihad::runtime
