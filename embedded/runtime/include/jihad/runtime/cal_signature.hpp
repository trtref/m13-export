// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/cal_signature.hpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// Phase 4 (J-CAL.K4) — independent CAL Ed25519 signature key.
//
// Axiom 3b (BOARD_PAYLOAD_DELIVERY_PLAN.md §1.4): calibration
// records are signed with a DIFFERENT key than the build's signed
// bundle. The build key signs operator-tuned params (read-only post-
// flash); the CAL key signs sensor calibration (writable post-flash
// in the lab). Mixing them would either break the build hash on every
// re-calibration OR weaken the build signature to allow runtime
// mutation. The separation gives each category its own audit trail.
//
// This header declares:
//   1. `kCalibrationPublicKey` — Ed25519 public key embedded in
//      firmware at build time. Mirrors the build key pattern but
//      LIVES IN A DIFFERENT SYMBOL so the Rule #87 walker (via the
//      Axiom 3b gate in `tools/check_board_payload_inventory.py`)
//      can verify the symbol's distinctness at link time.
//   2. `verify_signature` — checks the CAL record's Ed25519 signature
//      against the embedded public key. It fails closed when no real
//      verifier backend is available.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "jihad/runtime/calibration_loader.hpp"

namespace jihad::runtime {

// Ed25519 public key size — fixed by the algorithm spec (32 bytes).
inline constexpr std::size_t kCalibrationPublicKeySize = 32;

// Forward declaration; defined in cal_signature.cpp. The .cpp uses
// a constexpr std::array so the bytes live in .rodata and the linker
// can't strip them (KEEP guard in linker.ld is unnecessary).
extern const std::array<std::uint8_t, kCalibrationPublicKeySize>
    kCalibrationPublicKey;

class ICalibrationEd25519Verifier {
public:
    virtual ~ICalibrationEd25519Verifier() = default;

    virtual bool verify(const std::uint8_t* message,
                        std::size_t message_len,
                        const std::uint8_t signature[64],
                        const std::uint8_t public_key[32]) noexcept = 0;

    virtual const char* name() const noexcept = 0;
};

// ─────────────────────────────────────────────────────────────────────
// CalibrationMonocypherVerifier — the REAL Ed25519 verifier for the CAL
// record on ARM Cortex-M7. Mirrors the FLASH-payload `MonocypherVerifier`
// (payload_signature.cpp) one-for-one: the CAL key signs sensor
// calibration (Axiom 3b separation) but the algorithm is identical
// Ed25519, so both verifiers delegate to the SAME constant-time core,
// `monocypher_ed25519_verify_detached` (monocypher_verifier.cpp). No
// crypto is duplicated (Rule #23).
//
// Compiled on BOTH host and ARM — monocypher is statically linked into
// jihad_embedded_runtime on every target — so host CI exercises the exact
// verification path the ARM board takes, even though `default_verifier()`
// only SELECTS this backend under `#elif defined(__ARM_ARCH)`. Closes the
// C4 root cause: pre-fix the ARM `default_verifier()` returned the fail-
// closed UnavailableVerifier (unlike payload_signature.cpp:103-105 which
// already had the Monocypher branch), so a real signed CalibrationRecord
// never verified on silicon → `cal_loaded` stayed false → the flight EKF
// ran zero-bias on real hardware.
class CalibrationMonocypherVerifier final : public ICalibrationEd25519Verifier {
public:
    CalibrationMonocypherVerifier() noexcept = default;

    bool verify(const std::uint8_t* message,
                std::size_t message_len,
                const std::uint8_t signature[64],
                const std::uint8_t public_key[32]) noexcept override;

    const char* name() const noexcept override { return "monocypher"; }
};

// ─────────────────────────────────────────────────────────────────────
// verify_signature — check Ed25519 over CalibrationRecord using
// `kCalibrationPublicKey`. Returns true on valid signature.
//
// The signed message is exactly the first `payload_size` bytes of the
// CalibrationRecord (everything before the signature field). This
// matches `py_glue/m13_py/server/calibration_flash.py`.
// ─────────────────────────────────────────────────────────────────────
bool verify_signature(const CalibrationRecord& record) noexcept;

bool verify_signature_with_public_key(
    const CalibrationRecord& record,
    const std::uint8_t public_key[kCalibrationPublicKeySize],
    ICalibrationEd25519Verifier& verifier) noexcept;

bool calibration_signature_backend_available() noexcept;
const char* calibration_signature_backend_name() noexcept;
ICalibrationEd25519Verifier& calibration_signature_default_verifier() noexcept;

}  // namespace jihad::runtime
