// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/cal_signature.cpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// Phase 4 (J-CAL.K4) — independent CAL Ed25519 signature verifier.
//
// Defines the `kCalibrationPublicKey` symbol — DISTINCT from the
// build's public key (defined in `embedded/bootloader/signature_verify/`,
// see the build-key family there). The Rule #87 chain link 8
// (`tools/check_board_payload_inventory.py::_check_axiom_3b_cal_key_
// independence`) verifies the symbol's existence + distinctness.
//
// The default host backend loads libsodium dynamically. That keeps the
// runtime target buildable on machines without sodium.h while still
// exercising a real Ed25519 verifier when libsodium.so is present. On ARM
// the default backend is `CalibrationMonocypherVerifier` — the real
// constant-time Ed25519 verifier — mirroring payload_signature.cpp's ARM
// branch (J-BPI.3e.5). It delegates to the SAME crypto core the FLASH-
// payload verifier uses (`monocypher_ed25519_verify_detached`), so no
// Ed25519 code is duplicated (Rule #23). Before this branch existed ARM
// fell into the fail-closed UnavailableVerifier `#else`, so a real signed
// CalibrationRecord never verified on silicon and the flight EKF ran
// zero-bias — the operator's bench calibration never reached the filter.

#include "jihad/runtime/cal_signature.hpp"

#include <cstddef>

#include "jihad/runtime/generated_calibration_public_key.hpp"
#include "jihad/runtime/monocypher_verifier.hpp"  // shared Ed25519 core (Rule #23)

#if defined(__linux__) && !defined(__ARM_ARCH)
#include <dlfcn.h>
#endif

namespace jihad::runtime {

const std::array<std::uint8_t, kCalibrationPublicKeySize>
    kCalibrationPublicKey = kGeneratedCalibrationPublicKey;

namespace {

bool structurally_valid(const CalibrationRecord& record) noexcept {
    bool signature_all_zero = true;
    for (auto b : record.signature) {
        if (b != 0u) {
            signature_all_zero = false;
            break;
        }
    }
    if (signature_all_zero) return false;

    constexpr std::size_t kSignedPayloadSize =
        sizeof(CalibrationRecord) - sizeof(record.signature);
    if (record.payload_size != kSignedPayloadSize) return false;
    if (record.magic != kCalibrationMagic) return false;
    if (record.schema_version != kCalibrationSchemaVersion) return false;
    return true;
}

#if defined(__linux__) && !defined(__ARM_ARCH)
class DynamicLibsodiumVerifier final : public ICalibrationEd25519Verifier {
public:
    DynamicLibsodiumVerifier() noexcept {
        handle_ = dlopen("libsodium.so.23", RTLD_LAZY | RTLD_LOCAL);
        if (handle_ == nullptr) {
            handle_ = dlopen("libsodium.so", RTLD_LAZY | RTLD_LOCAL);
        }
        if (handle_ == nullptr) return;

        auto* init_sym = dlsym(handle_, "sodium_init");
        auto* verify_sym = dlsym(handle_, "crypto_sign_verify_detached");
        if (init_sym == nullptr || verify_sym == nullptr) return;

        sodium_init_ = reinterpret_cast<SodiumInitFn>(init_sym);
        verify_detached_ = reinterpret_cast<VerifyDetachedFn>(verify_sym);
        initialized_ = (sodium_init_() >= 0);
    }

    bool verify(const std::uint8_t* message,
                std::size_t message_len,
                const std::uint8_t signature[64],
                const std::uint8_t public_key[32]) noexcept override {
        if (!initialized_ || verify_detached_ == nullptr) return false;
        if (message == nullptr && message_len > 0u) return false;
        if (signature == nullptr || public_key == nullptr) return false;
        const int rc = verify_detached_(
            signature,
            message,
            static_cast<unsigned long long>(message_len),
            public_key);
        return rc == 0;
    }

    const char* name() const noexcept override {
        return initialized_ ? "libsodium-dlopen" : "unavailable";
    }

    bool available() const noexcept { return initialized_ && verify_detached_ != nullptr; }

private:
    using SodiumInitFn = int (*)();
    using VerifyDetachedFn = int (*)(
        const unsigned char*,
        const unsigned char*,
        unsigned long long,
        const unsigned char*);

    void* handle_ = nullptr;
    SodiumInitFn sodium_init_ = nullptr;
    VerifyDetachedFn verify_detached_ = nullptr;
    bool initialized_ = false;
};
#endif

class UnavailableVerifier final : public ICalibrationEd25519Verifier {
public:
    bool verify(const std::uint8_t*,
                std::size_t,
                const std::uint8_t[64],
                const std::uint8_t[32]) noexcept override {
        return false;
    }

    const char* name() const noexcept override { return "unavailable"; }
};

ICalibrationEd25519Verifier& default_verifier() noexcept {
#if defined(__linux__) && !defined(__ARM_ARCH)
    static DynamicLibsodiumVerifier verifier;  // allow-nondeterminism: stateless Ed25519 verifier singleton — no mutable state after one-time dlopen probe
    return verifier;
#elif defined(__ARM_ARCH)
    static CalibrationMonocypherVerifier verifier;  // real Ed25519 on ARM — allow-nondeterminism: stateless verifier singleton, no mutable state after construction
    return verifier;
#else
    static UnavailableVerifier verifier;  // allow-nondeterminism: stateless fail-loud sentinel singleton, no mutable state
    return verifier;
#endif
}

bool default_verifier_available() noexcept {
#if defined(__linux__) && !defined(__ARM_ARCH)
    auto& verifier = static_cast<DynamicLibsodiumVerifier&>(default_verifier());
    return verifier.available();
#elif defined(__ARM_ARCH)
    // Monocypher is statically linked into the flight image — the backend
    // is always present (mirrors payload_signature_backend_available()).
    return true;
#else
    return false;
#endif
}

}  // namespace

bool CalibrationMonocypherVerifier::verify(
    const std::uint8_t* message,
    std::size_t message_len,
    const std::uint8_t signature[64],
    const std::uint8_t public_key[32]) noexcept {
    // Thin adapter — delegates to the shared Ed25519 core so the
    // calibration verifier and the FLASH-payload MonocypherVerifier use
    // exactly one constant-time crypto implementation (Rule #23).
    return monocypher_ed25519_verify_detached(
        message, message_len, signature, public_key);
}

bool verify_signature(const CalibrationRecord& record) noexcept {
    return verify_signature_with_public_key(
        record, kCalibrationPublicKey.data(), default_verifier());
}

bool verify_signature_with_public_key(
    const CalibrationRecord& record,
    const std::uint8_t public_key[kCalibrationPublicKeySize],
    ICalibrationEd25519Verifier& verifier) noexcept {
    if (public_key == nullptr) return false;
    if (!structurally_valid(record)) return false;
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(&record);
    return verifier.verify(bytes, record.payload_size, record.signature, public_key);
}

bool calibration_signature_backend_available() noexcept {
    return default_verifier_available();
}

const char* calibration_signature_backend_name() noexcept {
    return default_verifier().name();
}

ICalibrationEd25519Verifier& calibration_signature_default_verifier() noexcept {
    return default_verifier();
}

}  // namespace jihad::runtime
