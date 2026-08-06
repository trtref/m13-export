// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_cal_signature.cpp
// @req SR-CAL-001
// @req SR-DEP-001
//
// J-BPI.7.5.CAL-K4-INDEPENDENT-SIG — CAL Ed25519 verification tests.

#include "jihad/runtime/cal_signature.hpp"
#include "jihad/runtime/calibration_loader.hpp"
#include "jihad/runtime/monocypher_verifier.hpp"  // shared Ed25519 core

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cstring>

namespace {

using jihad::runtime::CalibrationRecord;

constexpr std::array<std::uint8_t, 32> kTestPublicKey = {
    0x21, 0x52, 0xf8, 0xd1, 0x9b, 0x79, 0x1d, 0x24,
    0x45, 0x32, 0x42, 0xe1, 0x5f, 0x2e, 0xab, 0x6c,
    0xb7, 0xcf, 0xfa, 0x7b, 0x6a, 0x5e, 0xd3, 0x00,
    0x97, 0x96, 0x0e, 0x06, 0x98, 0x81, 0xdb, 0x12,
};

constexpr std::array<std::uint8_t, 64> kTestSignature = {
    0x61, 0x2d, 0x64, 0x50, 0x8d, 0x4b, 0x6d, 0xe8,
    0x7f, 0x12, 0x80, 0xa8, 0x21, 0xed, 0xeb, 0x7c,
    0x6f, 0x0e, 0x46, 0xd2, 0xa7, 0xe3, 0x11, 0x59,
    0xad, 0xc1, 0x6e, 0x58, 0x58, 0xf7, 0x1f, 0x73,
    0xc2, 0x43, 0xff, 0x26, 0x73, 0x62, 0x3e, 0x44,
    0xeb, 0xcb, 0x55, 0x1a, 0x22, 0xa1, 0x44, 0xb8,
    0x22, 0x1c, 0xc2, 0x97, 0x8e, 0x0e, 0x8a, 0xdb,
    0xa2, 0xcf, 0xb7, 0xd6, 0x2a, 0x8b, 0x46, 0x04,
};

CalibrationRecord signed_record() {
    CalibrationRecord rec {};
    rec.magic = jihad::runtime::kCalibrationMagic;
    rec.schema_version = jihad::runtime::kCalibrationSchemaVersion;
    rec.payload_size = sizeof(CalibrationRecord) - sizeof(rec.signature);
    rec.reserved_header = 7u;
    rec.gyro_bias_x = 0.01f;
    rec.gyro_bias_y = -0.02f;
    rec.gyro_bias_z = 0.03f;
    rec.accel_bias_x = 0.10f;
    rec.accel_bias_y = -0.20f;
    rec.accel_bias_z = 0.30f;
    rec.accel_scale_x = 1.01f;
    rec.accel_scale_y = 0.99f;
    rec.accel_scale_z = 1.02f;
    rec.imu_temp_c = 22.5f;
    rec.mag_hard_iron_x = 4.0f;
    rec.mag_hard_iron_y = -5.0f;
    rec.mag_hard_iron_z = 6.0f;
    rec.mag_soft_iron[0] = 1.0f;
    rec.mag_soft_iron[1] = 0.01f;
    rec.mag_soft_iron[2] = 0.0f;
    rec.mag_soft_iron[3] = 0.02f;
    rec.mag_soft_iron[4] = 1.0f;
    rec.mag_soft_iron[5] = 0.03f;
    rec.mag_soft_iron[6] = 0.0f;
    rec.mag_soft_iron[7] = 0.04f;
    rec.mag_soft_iron[8] = 1.0f;
    rec.baro_offset_pa = 12.0f;
    rec.pitot_zero_pa = -3.0f;
    rec.calibrated_at_unix_s = 1'781'000'000ull;
    std::copy(kTestSignature.begin(), kTestSignature.end(), rec.signature);
    return rec;
}

void require_backend() {
    if (!jihad::runtime::calibration_signature_backend_available()) {
        GTEST_SKIP() << "CAL Ed25519 backend unavailable: "
                     << jihad::runtime::calibration_signature_backend_name();
    }
}

}  // namespace

TEST(CalSignature, BackendIsRealWhenAvailable) {
    require_backend();
    EXPECT_STREQ(jihad::runtime::calibration_signature_backend_name(),
                 "libsodium-dlopen");
}

TEST(CalSignature, VerifiesKnownEd25519Record) {
    require_backend();
    auto rec = signed_record();
    auto& verifier = jihad::runtime::calibration_signature_default_verifier();

    EXPECT_TRUE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignature, RejectsTamperedPayload) {
    require_backend();
    auto rec = signed_record();
    rec.gyro_bias_y += 0.5f;
    auto& verifier = jihad::runtime::calibration_signature_default_verifier();

    EXPECT_FALSE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignature, RejectsStructuralStubSignature) {
    require_backend();
    auto rec = signed_record();
    for (std::size_t i = 0; i < sizeof(rec.signature); ++i) {
        rec.signature[i] = static_cast<std::uint8_t>(0xA0u + (i & 0x0Fu));
    }
    auto& verifier = jihad::runtime::calibration_signature_default_verifier();

    EXPECT_FALSE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignature, LoaderRejectsBadSignatureAndKeepsGoodSignature) {
    require_backend();
    auto rec = signed_record();
    auto& verifier = jihad::runtime::calibration_signature_default_verifier();

    CalibrationRecord loaded {};
    EXPECT_EQ(jihad::runtime::load_calibration_with_signature_verifier(
                  &rec, sizeof(rec), &loaded, kTestPublicKey.data(), verifier),
              jihad::runtime::LoadResult::OK);
    EXPECT_FLOAT_EQ(loaded.gyro_bias_y, rec.gyro_bias_y);

    rec.signature[0] ^= 0x01u;
    EXPECT_EQ(jihad::runtime::load_calibration_with_signature_verifier(
                  &rec, sizeof(rec), &loaded, kTestPublicKey.data(), verifier),
              jihad::runtime::LoadResult::SignatureUnverified);
}

// ─────────────────────────────────────────────────────────────────────
// J-CRT — CalibrationMonocypherVerifier (the ARM CAL verifier) tests.
//
// These drive the REAL Monocypher-backed CAL verifier + the shared
// `monocypher_ed25519_verify_detached` core directly. They do NOT use
// require_backend() (which gates on dlopen'd libsodium): Monocypher is
// statically linked into jihad_embedded_runtime on EVERY target, so these
// tests run unconditionally on host CI — giving the exact ARM
// `default_verifier()` path real coverage even though the `#elif
// defined(__ARM_ARCH)` selection only compiles for the cross target.
//
// The fixture (`kTestSignature` over `kTestPublicKey`) is a real RFC 8032
// Ed25519 signature produced offline by libsodium; that it verifies under
// monocypher's `crypto_ed25519_check` (the SHA-512 / RFC 8032 variant)
// proves server-side libsodium ↔ board-side Monocypher cross-compatibility
// for the CAL key — exactly what closes the C4 reach gap.
// ─────────────────────────────────────────────────────────────────────
TEST(CalSignatureMonocypher, BackendNameIsMonocypher) {
    jihad::runtime::CalibrationMonocypherVerifier verifier;
    EXPECT_STREQ(verifier.name(), "monocypher");
}

TEST(CalSignatureMonocypher, VerifiesKnownEd25519Record) {
    auto rec = signed_record();
    jihad::runtime::CalibrationMonocypherVerifier verifier;

    EXPECT_TRUE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignatureMonocypher, RejectsTamperedPayload) {
    auto rec = signed_record();
    rec.gyro_bias_y += 0.5f;
    jihad::runtime::CalibrationMonocypherVerifier verifier;

    EXPECT_FALSE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignatureMonocypher, RejectsAllZeroSignatureSentinel) {
    // Fail-closed semantics preserved: the all-zero sentinel is rejected
    // by structurally_valid() BEFORE the real verifier ever runs.
    auto rec = signed_record();
    std::fill(rec.signature, rec.signature + sizeof(rec.signature),
              static_cast<std::uint8_t>(0));
    jihad::runtime::CalibrationMonocypherVerifier verifier;

    EXPECT_FALSE(jihad::runtime::verify_signature_with_public_key(
        rec, kTestPublicKey.data(), verifier));
}

TEST(CalSignatureMonocypher, RejectsWrongKey) {
    auto rec = signed_record();
    auto wrong_key = kTestPublicKey;
    wrong_key[0] ^= 0x01u;
    jihad::runtime::CalibrationMonocypherVerifier verifier;

    EXPECT_FALSE(jihad::runtime::verify_signature_with_public_key(
        rec, wrong_key.data(), verifier));
}

TEST(CalSignatureMonocypher, LoaderRoundTripRejectsBadKeepsGood) {
    auto rec = signed_record();
    jihad::runtime::CalibrationMonocypherVerifier verifier;

    CalibrationRecord loaded {};
    EXPECT_EQ(jihad::runtime::load_calibration_with_signature_verifier(
                  &rec, sizeof(rec), &loaded, kTestPublicKey.data(), verifier),
              jihad::runtime::LoadResult::OK);
    EXPECT_FLOAT_EQ(loaded.gyro_bias_y, rec.gyro_bias_y);
    EXPECT_FLOAT_EQ(loaded.accel_scale_x, rec.accel_scale_x);

    rec.signature[0] ^= 0x01u;
    EXPECT_EQ(jihad::runtime::load_calibration_with_signature_verifier(
                  &rec, sizeof(rec), &loaded, kTestPublicKey.data(), verifier),
              jihad::runtime::LoadResult::SignatureUnverified);
}

TEST(CalSignatureMonocypher, SharedCoreVerifiesSameFixture) {
    // Prove the shared core (which the FLASH-payload MonocypherVerifier
    // ALSO delegates to — Rule #23) verifies the CAL fixture, and tamper
    // flips it false. The signed message is the first payload_size bytes.
    auto rec = signed_record();
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(&rec);

    EXPECT_TRUE(jihad::runtime::monocypher_ed25519_verify_detached(
        bytes, rec.payload_size, rec.signature, kTestPublicKey.data()));

    rec.gyro_bias_y += 0.5f;
    EXPECT_FALSE(jihad::runtime::monocypher_ed25519_verify_detached(
        bytes, rec.payload_size, rec.signature, kTestPublicKey.data()));
}
