// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/payload_signature.hpp
// @req SR-BRD-004
// @req SR-DEP-001
//
// Shared on-board Ed25519 verifier used by the signed flight-package wire
// loader. Package-kind authority and keys are selected by the caller before
// semantic decoding.
//
//   * On the host (`__linux__` && !`__ARM_ARCH`) it loads libsodium
//     dynamically (`dlopen`) and calls `crypto_sign_verify_detached`. This
//     keeps the runtime target buildable on machines without `sodium.h`
//     while still exercising a real verifier whenever `libsodium.so` is
//     present.
//   * On ARM (`__ARM_ARCH` defined) the default verifier is
//     `MonocypherVerifier` — a vendored monocypher 4.x port
//     (`embedded/_deps/monocypher/`) that provides constant-time
//     Ed25519 verification (`crypto_ed25519_check`) with no heap
//     allocation, no recursion, and no exceptions (Rule #26 compliant).
// The verifier deliberately operates on raw message + signature + public-key
// bytes so it is reusable for any Ed25519-signed artefact. It is DISTINCT
// from `cal_signature.cpp`'s CAL-key verifier (Axiom 3b §1.4 key separation)
// — that one verifies sensor calibration with `kCalibrationPublicKey`; this
// one verifies authority-separated packages with the caller-supplied key.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

// Ed25519 sizes — fixed by the algorithm spec.
inline constexpr std::size_t kPayloadPublicKeySize = 32;
inline constexpr std::size_t kPayloadSignatureSize = 64;

// Abstract verifier. Implementations MUST be constant-time w.r.t. the
// signature/public-key bytes and MUST collapse every error path to `false`
// (the caller cannot distinguish "signature invalid" from "verifier
// unavailable" — both mean "refuse to arm"). Defence in depth.
class IPayloadEd25519Verifier {
public:
    virtual ~IPayloadEd25519Verifier() = default;

    virtual bool verify(const std::uint8_t* message,
                        std::size_t         message_len,
                        const std::uint8_t  signature[kPayloadSignatureSize],
                        const std::uint8_t  public_key[kPayloadPublicKeySize])
        noexcept = 0;

    virtual const char* name() const noexcept = 0;
};

// Process-wide default verifier (libsodium-dlopen on host, fail-closed
// UnavailableVerifier on ARM / no-libsodium). Returns a reference to a
// function-local static — safe to call from any loader.
IPayloadEd25519Verifier& default_payload_verifier() noexcept;

// True iff a REAL Ed25519 backend is wired (host with libsodium). When this
// is false every signed-payload verification fails closed.
bool payload_signature_backend_available() noexcept;

// Telemetry / boot-log name of the active backend
// ("libsodium-dlopen" | "unavailable").
const char* payload_signature_backend_name() noexcept;

// Verify a detached Ed25519 signature trailer: `signature` (64 bytes) over
// `message[0 .. signed_len)`, against `public_key` (32 bytes). Returns true
// only on a cryptographically valid signature.
//
// Rejects the all-zero signature sentinel up front: a zero signature is never
// a valid Ed25519 signature, and it is the dev/test fixture marker — accepting
// it under a real key is precisely the hole this module closes.
bool verify_ed25519_trailer(
    const std::uint8_t* message,
    std::size_t         signed_len,
    const std::uint8_t  signature[kPayloadSignatureSize],
    const std::uint8_t  public_key[kPayloadPublicKeySize],
    IPayloadEd25519Verifier& verifier) noexcept;

}  // namespace jihad::runtime
