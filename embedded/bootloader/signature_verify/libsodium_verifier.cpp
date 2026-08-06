// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/libsodium_verifier.cpp
// @req SR-BRD-004
//
// libsodium-backed Ed25519 verifier. Host-only — see header.

#include "libsodium_verifier.hpp"

#if defined(JIHAD_HAVE_LIBSODIUM)

#include <sodium.h>

namespace jihad::bootloader {

LibsodiumVerifier::LibsodiumVerifier() noexcept {
    // sodium_init() returns:
    //   0 on success (also when already initialised),
    //   1 if already initialised (also success),
    //  -1 on failure.
    // We treat both 0 and 1 as success.
    const int rc = sodium_init();
    initialized_ = (rc >= 0);
}

bool LibsodiumVerifier::verify(
    const uint8_t* message,
    std::size_t    message_len,
    const uint8_t  signature[kEd25519SignBytes],
    const uint8_t  public_key[kEd25519PubKeyBytes]) noexcept {
    if (!initialized_) return false;
    if (message == nullptr && message_len > 0) return false;
    if (signature == nullptr || public_key == nullptr) return false;

    // libsodium's signature size constant matches our header constant
    // by inspection — but cross-check at runtime so a hypothetical
    // future libsodium ABI change couldn't silently break us.
    static_assert(kEd25519SignBytes   == 64u,
                  "Ed25519 detached signature is 64 bytes");
    static_assert(kEd25519PubKeyBytes == 32u,
                  "Ed25519 public key is 32 bytes");

    const int rc = crypto_sign_verify_detached(
        signature,
        message,
        static_cast<unsigned long long>(message_len),
        public_key);
    return rc == 0;
}

}  // namespace jihad::bootloader

#endif   // JIHAD_HAVE_LIBSODIUM
