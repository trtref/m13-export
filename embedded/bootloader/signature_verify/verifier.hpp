// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/verifier.hpp
// @req SR-BRD-004
//
// Abstract `IEd25519Verifier` interface. Concrete implementations:
//
//   * `MockSignatureVerifier` (host tests only) — accepts or rejects
//     based on a pre-configured fingerprint match. Lets the orchestrator
//     tests exercise the full signed-firmware flow without pulling in
//     a real Ed25519 library on the host CI runner.
//   * `Stm32H7PkaVerifier` (FUTURE — STM32H7 silicon) — wires the on-chip
//     PKA peripheral (RM0433 §49) to do constant-time Ed25519 verify.
//     Lives in `embedded/platform/stm32/pka_ed25519.{hpp,cpp}` and is
//     instantiated by the bootloader once clock_init() is done.
//   * `LibsodiumVerifier` (FUTURE — desktop simulator only) — used by
//     the host SITL backend to test signed-firmware round-trips against
//     a real Ed25519 library. NEVER linked into flight binaries.
//
// The verifier interface deliberately does NOT take a `FirmwareHeader*`
// — it operates on raw message + signature + public_key bytes so it
// can be reused for any Ed25519-signed artefact (e.g. mission file
// signatures in a future R3.x session).

#pragma once

#include <cstddef>
#include <cstdint>

#include "firmware_header.hpp"   // kEd25519SignBytes, kEd25519PubKeyBytes

namespace jihad::bootloader {

class IEd25519Verifier {
 public:
    virtual ~IEd25519Verifier() = default;

    // Returns true iff `signature` is a valid Ed25519 signature over
    // `message[0..message_len)` produced by the private key
    // corresponding to `public_key`.
    //
    // Implementations MUST be constant-time with respect to the
    // signature/public-key bytes — leaking timing information would
    // let an attacker probe valid signatures one byte at a time.
    //
    // Returns false on ANY error path (bad arg, malformed signature,
    // verifier internal failure). The caller cannot distinguish
    // "signature didn't verify" from "verifier was unavailable" —
    // both are treated as "refuse to run". Defence in depth.
    virtual bool verify(const uint8_t* message,
                        std::size_t    message_len,
                        const uint8_t  signature[kEd25519SignBytes],
                        const uint8_t  public_key[kEd25519PubKeyBytes]) noexcept = 0;

    // Human-readable name for telemetry / boot logs. e.g.
    // "stm32h7-pka", "mock-accept-all", "libsodium".
    virtual const char* name() const noexcept = 0;
};

}  // namespace jihad::bootloader
