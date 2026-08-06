// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/payload_signature.cpp
// @req SR-BRD-004
// @req SR-DEP-001
//
// Phase 3e.5 (J-BPI.3e.5) — shared Ed25519 verifier for the four signed
// FLASH payloads. See payload_signature.hpp for the design rationale.
//
// Mirrors cal_signature.cpp: a dlopen libsodium backend on the host, a
// fail-closed UnavailableVerifier on ARM / hosts without libsodium.

#include "jihad/runtime/payload_signature.hpp"

#if defined(__linux__) && !defined(__ARM_ARCH)
#include <dlfcn.h>
#endif

#if defined(__ARM_ARCH)
#include "jihad/runtime/monocypher_verifier.hpp"
#endif

namespace jihad::runtime {

namespace {

#if defined(__linux__) && !defined(__ARM_ARCH)
class DynamicLibsodiumVerifier final : public IPayloadEd25519Verifier {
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
                const std::uint8_t signature[kPayloadSignatureSize],
                const std::uint8_t public_key[kPayloadPublicKeySize])
        noexcept override {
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

    bool available() const noexcept {
        return initialized_ && verify_detached_ != nullptr;
    }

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

class UnavailableVerifier final : public IPayloadEd25519Verifier {
public:
    bool verify(const std::uint8_t*,
                std::size_t,
                const std::uint8_t[kPayloadSignatureSize],
                const std::uint8_t[kPayloadPublicKeySize])
        noexcept override {
        return false;
    }

    const char* name() const noexcept override { return "unavailable"; }
};

}  // namespace

IPayloadEd25519Verifier& default_payload_verifier() noexcept {
#if defined(__linux__) && !defined(__ARM_ARCH)
    static DynamicLibsodiumVerifier verifier;  // allow-nondeterminism: stateless Ed25519 verifier singleton — no mutable state after one-time dlopen probe
    return verifier;
#elif defined(__ARM_ARCH)
    static MonocypherVerifier verifier;  // allow-nondeterminism: stateless Ed25519 verifier singleton — no mutable state after construction
    return verifier;
#else
    static UnavailableVerifier verifier;  // allow-nondeterminism: stateless fail-loud sentinel singleton, no mutable state
    return verifier;
#endif
}

bool payload_signature_backend_available() noexcept {
#if defined(__linux__) && !defined(__ARM_ARCH)
    auto& verifier =
        static_cast<DynamicLibsodiumVerifier&>(default_payload_verifier());
    return verifier.available();
#elif defined(__ARM_ARCH)
    return true;
#else
    return false;
#endif
}

const char* payload_signature_backend_name() noexcept {
    return default_payload_verifier().name();
}

bool verify_ed25519_trailer(
    const std::uint8_t* message,
    std::size_t         signed_len,
    const std::uint8_t  signature[kPayloadSignatureSize],
    const std::uint8_t  public_key[kPayloadPublicKeySize],
    IPayloadEd25519Verifier& verifier) noexcept {
    if (message == nullptr || signature == nullptr || public_key == nullptr) {
        return false;
    }
    // Reject the all-zero sentinel: never a valid Ed25519 signature, and it
    // is the dev/test fixture marker. Accepting it under a real key is the
    // exact stub hole this module closes.
    bool signature_all_zero = true;
    for (std::size_t i = 0; i < kPayloadSignatureSize; ++i) {
        if (signature[i] != 0u) { signature_all_zero = false; break; }
    }
    if (signature_all_zero) return false;

    return verifier.verify(message, signed_len, signature, public_key);
}

}  // namespace jihad::runtime
