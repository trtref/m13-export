// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/monocypher_verifier.cpp
// @req SR-BRD-004
// @req SR-DEP-001
//
// Monocypher-backed Ed25519 verifier — ARM constant-time backend.
// See monocypher_verifier.hpp for design rationale.

#include "jihad/runtime/monocypher_verifier.hpp"

#include <monocypher-ed25519.h>

namespace jihad::runtime {

bool monocypher_ed25519_verify_detached(
    const std::uint8_t* message,
    std::size_t         message_len,
    const std::uint8_t  signature[64],
    const std::uint8_t  public_key[32]) noexcept {

    if (message == nullptr && message_len > 0u) return false;
    if (signature == nullptr || public_key == nullptr) return false;

    // crypto_ed25519_check returns 0 for a valid signature, -1 for any
    // forgery or malformed input.  We collapse both to a boolean.
    const int rc = crypto_ed25519_check(
        signature,
        public_key,
        message,
        static_cast<size_t>(message_len));
    return rc == 0;
}

bool MonocypherVerifier::verify(
    const std::uint8_t* message,
    std::size_t         message_len,
    const std::uint8_t  signature[kPayloadSignatureSize],
    const std::uint8_t  public_key[kPayloadPublicKeySize]) noexcept {

    static_assert(kPayloadSignatureSize == 64u,
                  "Ed25519 detached signature is 64 bytes");
    static_assert(kPayloadPublicKeySize == 32u,
                  "Ed25519 public key is 32 bytes");

    // Thin adapter — delegates to the shared Ed25519 core so the crypto
    // lives once (Rule #23). The same core backs the CAL verifier
    // (CalibrationMonocypherVerifier, cal_signature.cpp).
    return monocypher_ed25519_verify_detached(
        message, message_len, signature, public_key);
}

}  // namespace jihad::runtime
