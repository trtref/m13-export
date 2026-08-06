// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_payload_signature.cpp
// @req SR-BRD-004
// @req SR-DEP-001
//
// J-BPI.3e.5 — real Ed25519 verification tests for the shared payload
// verifier (payload_signature.{hpp,cpp}).
//
// The runtime verifier loads libsodium via dlopen; this test loads libsodium
// the same way to SIGN test vectors at runtime, so the round-trip is robust
// to schema/byte-layout changes (no precomputed constants to drift). When no
// libsodium backend is available the crypto tests SKIP — exactly like
// test_cal_signature.cpp's require_backend() guard.

#include "jihad/runtime/payload_signature.hpp"
#include "jihad/runtime/monocypher_verifier.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

#include <dlfcn.h>

namespace {

using jihad::runtime::default_payload_verifier;
using jihad::runtime::payload_signature_backend_available;
using jihad::runtime::verify_ed25519_trailer;

// A runtime Ed25519 signer backed by dlopen'd libsodium — mirrors the
// verifier's dynamic-load strategy so the test needs no link-time libsodium.
class Ed25519Signer {
public:
    Ed25519Signer() noexcept {
        handle_ = dlopen("libsodium.so.23", RTLD_LAZY | RTLD_LOCAL);
        if (handle_ == nullptr) handle_ = dlopen("libsodium.so", RTLD_LAZY | RTLD_LOCAL);
        if (handle_ == nullptr) return;
        auto* init = dlsym(handle_, "sodium_init");
        auto* kp = dlsym(handle_, "crypto_sign_keypair");
        auto* sign = dlsym(handle_, "crypto_sign_detached");
        if (init == nullptr || kp == nullptr || sign == nullptr) return;
        init_ = reinterpret_cast<InitFn>(init);
        keypair_ = reinterpret_cast<KeypairFn>(kp);
        sign_ = reinterpret_cast<SignFn>(sign);
        ok_ = (init_() >= 0);
    }

    bool available() const noexcept { return ok_; }

    // Generates a fresh keypair; fills pk (32) and stores the 64-byte sk.
    void keypair(std::array<std::uint8_t, 32>& pk) noexcept {
        keypair_(pk.data(), sk_.data());
    }

    // Signs message[0..len) into sig (64 bytes) with the last keypair's sk.
    void sign(const std::uint8_t* msg, std::size_t len,
              std::uint8_t sig[64]) noexcept {
        unsigned long long sig_len = 0;
        sign_(sig, &sig_len, msg, static_cast<unsigned long long>(len),
              sk_.data());
    }

private:
    using InitFn = int (*)();
    using KeypairFn = int (*)(unsigned char*, unsigned char*);
    using SignFn = int (*)(unsigned char*, unsigned long long*,
                           const unsigned char*, unsigned long long,
                           const unsigned char*);
    void* handle_ = nullptr;
    InitFn init_ = nullptr;
    KeypairFn keypair_ = nullptr;
    SignFn sign_ = nullptr;
    std::array<std::uint8_t, 64> sk_{};
    bool ok_ = false;
};

void require_backend(const Ed25519Signer& signer) {
    if (!payload_signature_backend_available() || !signer.available()) {
        GTEST_SKIP() << "Ed25519 backend unavailable: "
                     << jihad::runtime::payload_signature_backend_name();
    }
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Shared verifier — crypto core
// ─────────────────────────────────────────────────────────────────────
TEST(PayloadSignature, BackendIsLibsodiumWhenAvailable) {
    if (!payload_signature_backend_available()) {
        GTEST_SKIP() << "no libsodium backend on this host";
    }
    EXPECT_STREQ(jihad::runtime::payload_signature_backend_name(),
                 "libsodium-dlopen");
}

TEST(PayloadSignature, AcceptsValidSignature) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200);
    for (std::size_t i = 0; i < msg.size(); ++i)
        msg[i] = static_cast<std::uint8_t>(i * 7 + 3);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);

    EXPECT_TRUE(verify_ed25519_trailer(msg.data(), msg.size(), sig, pk.data(),
                                       default_payload_verifier()));
}

TEST(PayloadSignature, RejectsTamperedMessage) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200, 0x11);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);
    msg[100] ^= 0x01;  // tamper one byte after signing

    EXPECT_FALSE(verify_ed25519_trailer(msg.data(), msg.size(), sig, pk.data(),
                                        default_payload_verifier()));
}

TEST(PayloadSignature, RejectsAllZeroSignatureSentinel) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200, 0x22);
    std::uint8_t zero_sig[64] = {};
    EXPECT_FALSE(verify_ed25519_trailer(msg.data(), msg.size(), zero_sig,
                                        pk.data(), default_payload_verifier()));
}

TEST(PayloadSignature, RejectsWrongKey) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk_a{};
    signer.keypair(pk_a);
    std::vector<std::uint8_t> msg(200, 0x33);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);

    std::array<std::uint8_t, 32> pk_b{};
    signer.keypair(pk_b);  // new keypair → sig no longer matches
    EXPECT_FALSE(verify_ed25519_trailer(msg.data(), msg.size(), sig,
                                        pk_b.data(), default_payload_verifier()));
}

// ─────────────────────────────────────────────────────────────────────
// J-BPI.3e.5-ARM — MonocypherVerifier direct tests.
//
// These tests exercise the MonocypherVerifier class directly.  They sign
// with libsodium (via the dlopen signer above) and verify with
// MonocypherVerifier, proving cross-library compatibility: a signature
// produced by libsodium on the host/server side verifies correctly on
// the ARM board side with monocypher.
// ─────────────────────────────────────────────────────────────────────
TEST(MonocypherVerifier, CrossCompatWithLibsodiumSignature) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200);
    for (std::size_t i = 0; i < msg.size(); ++i)
        msg[i] = static_cast<std::uint8_t>(i * 7 + 3);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);

    jihad::runtime::MonocypherVerifier mono;
    EXPECT_TRUE(mono.verify(msg.data(), msg.size(), sig, pk.data()));
}

TEST(MonocypherVerifier, RejectsTamperedMessage) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200, 0x11);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);
    msg[100] ^= 0x01;

    jihad::runtime::MonocypherVerifier mono;
    EXPECT_FALSE(mono.verify(msg.data(), msg.size(), sig, pk.data()));
}

TEST(MonocypherVerifier, RejectsAllZeroSignature) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk{};
    signer.keypair(pk);

    std::vector<std::uint8_t> msg(200, 0x22);
    std::uint8_t zero_sig[64] = {};
    jihad::runtime::MonocypherVerifier mono;
    EXPECT_FALSE(mono.verify(msg.data(), msg.size(), zero_sig, pk.data()));
}

TEST(MonocypherVerifier, RejectsWrongKey) {
    Ed25519Signer signer;
    require_backend(signer);
    std::array<std::uint8_t, 32> pk_a{};
    signer.keypair(pk_a);
    std::vector<std::uint8_t> msg(200, 0x33);
    std::uint8_t sig[64];
    signer.sign(msg.data(), msg.size(), sig);

    std::array<std::uint8_t, 32> pk_b{};
    signer.keypair(pk_b);
    jihad::runtime::MonocypherVerifier mono;
    EXPECT_FALSE(mono.verify(msg.data(), msg.size(), sig, pk_b.data()));
}

TEST(MonocypherVerifier, NameIsMonocypher) {
    jihad::runtime::MonocypherVerifier mono;
    EXPECT_STREQ(mono.name(), "monocypher");
}
