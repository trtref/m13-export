// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/libsodium_verifier.hpp
// @req SR-BRD-004
//
// Concrete `IEd25519Verifier` backed by libsodium. **HOST-ONLY** —
// NEVER linked into a flight binary. Its role is:
//
//   * Power the round-trip CI test against `partition_builder.py`
//     (Python signs with `cryptography.hazmat.Ed25519`, C++ verifies
//     with this verifier — proves the on-flash format is bit-perfect).
//   * Provide a reference implementation that a future host-side SITL
//     can use to validate signed firmware without real silicon.
//
// The flight verifier is the STM32H7 PKA peripheral driver (per
// RM0433 §49) that lives in `embedded/platform/stm32/pka_ed25519/`
// — out of scope for this session; needs real hardware to validate
// its constant-time guarantees.
//
// libsodium provides constant-time Ed25519 (`crypto_sign_verify_detached`)
// implemented in C; we don't have to handcraft the math. The dependency
// is gated on `JIHAD_HAVE_LIBSODIUM` so the build doesn't break on
// host CI runners that don't have libsodium-dev installed.

#pragma once

#include "verifier.hpp"

namespace jihad::bootloader {

#if defined(JIHAD_HAVE_LIBSODIUM)

class LibsodiumVerifier final : public IEd25519Verifier {
 public:
    // Initializes libsodium on first use. Subsequent constructions
    // are no-ops (libsodium's `sodium_init()` is idempotent + thread-
    // safe — see the libsodium docs). If init fails, `verify()` will
    // unconditionally return false.
    LibsodiumVerifier() noexcept;

    // Returns true iff `crypto_sign_verify_detached(signature,
    // message, message_len, public_key) == 0`. Any libsodium error
    // collapses to `false` — defence in depth.
    bool verify(const uint8_t* message,
                std::size_t    message_len,
                const uint8_t  signature[kEd25519SignBytes],
                const uint8_t  public_key[kEd25519PubKeyBytes]) noexcept override;

    const char* name() const noexcept override { return "libsodium"; }

 private:
    bool initialized_ = false;
};

#endif   // JIHAD_HAVE_LIBSODIUM

}  // namespace jihad::bootloader
