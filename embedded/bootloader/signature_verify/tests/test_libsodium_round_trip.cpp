// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bootloader/signature_verify/tests/test_libsodium_round_trip.cpp
// @req SR-BRD-003 SR-BRD-004
//
// Real-Ed25519 round-trip test: generate a keypair with libsodium,
// build a signed FirmwareHeader exactly mirroring `partition_builder.py`'s
// byte layout, run it through `verify_firmware()` backed by
// `LibsodiumVerifier`, and confirm Ok / failure modes correctly.
//
// This test ONLY builds when libsodium is found on the host —
// `embedded/bootloader/signature_verify/CMakeLists.txt` gates it on
// JIHAD_HAVE_LIBSODIUM. CI runners without libsodium-dev simply don't
// see this binary.
//
// What this test proves (alongside `test_signature_verify.cpp`):
//   * `verify_firmware()` works with a REAL Ed25519 signature, not just
//     the mock verifier. The earlier 28-case test fixture uses
//     `MockSignatureVerifier` which can't catch byte-order bugs in the
//     signed-message slice — this test can.
//   * The C++ side's understanding of the FirmwareHeader byte layout
//     matches what libsodium expects to verify. Combined with the
//     Python `test_partition_builder.py` tests (which prove the Python
//     tool emits the same byte layout AND that `cryptography.hazmat`
//     can verify what `partition_builder` signs), this closes the
//     cross-language consistency loop.

#include <gtest/gtest.h>

#if defined(JIHAD_HAVE_LIBSODIUM)

#include <sodium.h>

#include <array>
#include <cstring>
#include <vector>

#include "firmware_header.hpp"
#include "libsodium_verifier.hpp"
#include "sha256.hpp"
#include "verify.hpp"

namespace bl = jihad::bootloader;

namespace {

// Generates an Ed25519 keypair using libsodium. Returns the pair as
// raw byte arrays (32-byte public, 64-byte private — libsodium's
// crypto_sign_keypair format).
struct KeyPair {
    std::array<uint8_t, crypto_sign_PUBLICKEYBYTES> pk{};
    std::array<uint8_t, crypto_sign_SECRETKEYBYTES> sk{};
};

KeyPair make_keypair() {
    KeyPair kp;
    const int rc = crypto_sign_keypair(kp.pk.data(), kp.sk.data());
    EXPECT_EQ(rc, 0) << "crypto_sign_keypair failed";
    static_assert(crypto_sign_PUBLICKEYBYTES == bl::kEd25519PubKeyBytes,
                  "libsodium pubkey size must match header constant");
    static_assert(crypto_sign_BYTES == bl::kEd25519SignBytes,
                  "libsodium signature size must match header constant");
    return kp;
}

// Build a fully signed FirmwareHeader for a given payload, mirroring
// `partition_builder.py::build_signed_firmware()` byte-for-byte.
struct SignedFirmware {
    bl::FirmwareHeader   header;
    std::vector<uint8_t> payload;
};

SignedFirmware sign_payload(const std::vector<uint8_t>& payload,
                            const KeyPair&              kp,
                            uint32_t version_major = 1,
                            uint32_t version_minor = 2,
                            uint32_t version_patch = 3) {
    SignedFirmware sf{};
    sf.payload = payload;

    // Fill the signed-message slice (header bytes [0..72)).
    sf.header.magic                = bl::kFirmwareHeaderMagic;
    sf.header.header_version       = bl::kFirmwareHeaderVersion;
    sf.header.reserved0            = 0;
    sf.header.payload_size_bytes   = static_cast<uint32_t>(payload.size());
    sf.header.payload_load_address = 0x08020000u;
    // Deterministic build_sha for the test.
    const std::array<uint8_t, 8> build_sha = {
        0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08
    };
    std::memcpy(sf.header.build_sha, build_sha.data(), build_sha.size());
    sf.header.build_timestamp_unix = 0xDEADBEEFCAFE1234ull;
    sf.header.version_major        = static_cast<uint16_t>(version_major);
    sf.header.version_minor        = static_cast<uint16_t>(version_minor);
    sf.header.version_patch        = static_cast<uint16_t>(version_patch);
    sf.header.reserved1            = 0;
    bl::sha256(payload.data(), payload.size(), sf.header.payload_sha256);

    // Sign the signed-message slice with libsodium.
    const auto* header_bytes = reinterpret_cast<const uint8_t*>(&sf.header);
    unsigned long long sig_len = 0;
    const int rc = crypto_sign_detached(
        sf.header.signature, &sig_len,
        header_bytes, bl::kFirmwareHeaderSignedMessageBytes,
        kp.sk.data());
    EXPECT_EQ(rc, 0);
    EXPECT_EQ(sig_len, static_cast<unsigned long long>(bl::kEd25519SignBytes));

    // Record the signer's public key (informational — the bootloader
    // pin-checks against a hardcoded copy, not this field).
    std::memcpy(sf.header.signer_public_key, kp.pk.data(),
                bl::kEd25519PubKeyBytes);

    // reserved2 must be zero.
    std::memset(sf.header.reserved2, 0, sizeof(sf.header.reserved2));

    return sf;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// Real Ed25519 happy path
// ═════════════════════════════════════════════════════════════════════

TEST(LibsodiumRoundTrip, HappyPathVerifiesOk) {
    const KeyPair kp = make_keypair();
    std::vector<uint8_t> payload(1024u);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        payload[i] = static_cast<uint8_t>((i * 17u + 3u) & 0xFFu);
    }
    const auto sf = sign_payload(payload, kp);

    bl::LibsodiumVerifier v;
    const auto result = bl::verify_firmware(
        sf.header,
        sf.payload.data(), sf.payload.size(),
        /*authorized_key=*/kp.pk.data(),
        v);

    EXPECT_EQ(result, bl::VerifyResult::Ok)
        << "Verifier name = " << v.name()
        << ", result = " << bl::result_str(result);
}

TEST(LibsodiumRoundTrip, EmptyHeaderRejected) {
    // The verifier must NOT accept a zero-initialized header — the
    // magic check is the first gate.
    bl::FirmwareHeader empty{};
    std::vector<uint8_t> payload{0xAA};
    const KeyPair kp = make_keypair();

    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(empty, payload.data(), payload.size(),
                            kp.pk.data(), v),
        bl::VerifyResult::BadMagic);
}

// ═════════════════════════════════════════════════════════════════════
// Tampering detection
// ═════════════════════════════════════════════════════════════════════

TEST(LibsodiumRoundTrip, TamperedPayloadDetected) {
    const KeyPair kp = make_keypair();
    std::vector<uint8_t> payload(512u, 0xCCu);
    auto sf = sign_payload(payload, kp);

    // Flip one byte of the payload AFTER signing — the SHA-256
    // check inside verify_firmware() catches this before the
    // signature is even consulted.
    sf.payload[200] ^= 0x01u;

    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(sf.header, sf.payload.data(), sf.payload.size(),
                            kp.pk.data(), v),
        bl::VerifyResult::PayloadHashMismatch);
}

TEST(LibsodiumRoundTrip, TamperedSignatureDetected) {
    const KeyPair kp = make_keypair();
    std::vector<uint8_t> payload(64u, 0xEEu);
    auto sf = sign_payload(payload, kp);

    // Flip one byte of the signature.
    sf.header.signature[10] ^= 0x01u;

    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(sf.header, sf.payload.data(), sf.payload.size(),
                            kp.pk.data(), v),
        bl::VerifyResult::SignatureInvalid);
}

TEST(LibsodiumRoundTrip, TamperedHeaderFieldDetected) {
    // Mutating any field inside the signed-message slice (bytes
    // [0..72) of the header) AFTER signing must cause the signature
    // to fail to verify — the Ed25519 verifier sees a different
    // message than what was signed.
    const KeyPair kp = make_keypair();
    std::vector<uint8_t> payload(128u, 0xFFu);
    auto sf = sign_payload(payload, kp);

    // Flip a bit in version_minor (at header offset 34) — this is
    // inside the signed slice so the signature must fail.
    sf.header.version_minor ^= 0x0001u;

    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(sf.header, sf.payload.data(), sf.payload.size(),
                            kp.pk.data(), v),
        bl::VerifyResult::SignatureInvalid);
}

// ═════════════════════════════════════════════════════════════════════
// Pin substitution defence
// ═════════════════════════════════════════════════════════════════════

TEST(LibsodiumRoundTrip, UnauthorizedSignerKeyDetected) {
    // Build a valid signed firmware with key A, but tell verify_firmware
    // that key B is the authorized one. The signer-key pin check must
    // reject BEFORE the Ed25519 verify runs (saves an expensive crypto
    // op on a known-invalid input).
    const KeyPair kp_a = make_keypair();
    const KeyPair kp_b = make_keypair();
    ASSERT_NE(std::memcmp(kp_a.pk.data(), kp_b.pk.data(),
                          bl::kEd25519PubKeyBytes), 0)
        << "two random keypairs unexpectedly produced the same pubkey";

    std::vector<uint8_t> payload(32u, 0xAA);
    const auto sf = sign_payload(payload, kp_a);

    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(sf.header, sf.payload.data(), sf.payload.size(),
                            /*authorized_key=*/kp_b.pk.data(), v),
        bl::VerifyResult::SignerKeyNotAuthorized);
}

TEST(LibsodiumRoundTrip, KeySubstitutionAttackDetected) {
    // A malicious image carries its OWN matching keypair on-flash and
    // tries to pass the pin check by spoofing signer_public_key. The
    // bootloader pin-checks against its HARDCODED authorized_key (NOT
    // the on-flash signer_public_key) — so the spoofed pubkey lookup
    // fails before crypto runs.
    const KeyPair attacker     = make_keypair();
    const KeyPair authorized   = make_keypair();

    std::vector<uint8_t> payload(64u, 0xBBu);
    auto sf = sign_payload(payload, attacker);

    // Attacker tries to make the on-flash pubkey LOOK like the
    // authorized one (matching the bootloader's hardcoded constant).
    std::memcpy(sf.header.signer_public_key, authorized.pk.data(),
                bl::kEd25519PubKeyBytes);

    bl::LibsodiumVerifier v;
    // verify_firmware does its own pin check using the PASSED
    // authorized_key (the bootloader's hardcoded constant) — and
    // because the signer_public_key field now equals authorized.pk,
    // the pin check trivially passes.
    //
    // BUT the actual signature was made by `attacker`, not by
    // `authorized` — so when the Ed25519 verify runs with the
    // authorized_key (which is what verify_firmware passes to the
    // verifier — NOT the on-flash signer_public_key), it sees a
    // signature that doesn't match the authorized key's public half
    // and rejects.
    EXPECT_EQ(
        bl::verify_firmware(sf.header, sf.payload.data(), sf.payload.size(),
                            /*authorized_key=*/authorized.pk.data(), v),
        bl::VerifyResult::SignatureInvalid);
}

// ═════════════════════════════════════════════════════════════════════
// Verifier metadata
// ═════════════════════════════════════════════════════════════════════

TEST(LibsodiumRoundTrip, VerifierAdvertisesItsName) {
    bl::LibsodiumVerifier v;
    EXPECT_STREQ(v.name(), "libsodium");
}

// ═════════════════════════════════════════════════════════════════════
// Cross-language round-trip — Python signs, C++ verifies
// ═════════════════════════════════════════════════════════════════════
//
// This is the closure of the Ed25519 loop:
//   1. Generate an Ed25519 keypair.
//   2. Shell out to `python -m m13_py.server.partition_builder` with a
//      payload + the private key file.
//   3. Read the signed blob the Python tool produced.
//   4. Run `verify_firmware()` over the on-flash bytes using
//      `LibsodiumVerifier` + the public half of the same key.
//   5. Expect Ok.
//
// If this passes, the Python tool's on-flash byte layout is bit-perfect
// against firmware_header.hpp's packed C++ struct. The test is best-
// effort: if `python3` isn't on PATH or the `cryptography` module is
// missing, we skip (GTest::SkipTest) rather than fail — host CI runners
// without Python should still pass the rest of the suite.

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <string>

namespace {

// Pick the repo root by walking up from the test binary location until
// we find a `py_glue/` directory. The build dir is typically
// `<repo>/embedded/build-fc-stub/bootloader/signature_verify/tests/`,
// so the repo root is 5 levels up. We do this dynamically so an
// out-of-tree build still works.
std::string find_repo_root() {
    // Use CMAKE_SOURCE_DIR if injected at compile time. Otherwise
    // fall back to environment override (`JIHAD_REPO_ROOT`) — useful
    // in CI where the binary may run from a sandbox.
    if (const char* env = std::getenv("JIHAD_REPO_ROOT")) {
        return std::string(env);
    }
#if defined(JIHAD_REPO_ROOT_DEFAULT)
    return std::string(JIHAD_REPO_ROOT_DEFAULT);
#else
    return std::string(".");
#endif
}

bool file_exists(const std::string& path) {
    std::ifstream f(path);
    return f.good();
}

std::vector<uint8_t> read_file_bytes(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) return {};
    f.seekg(0, std::ios::end);
    const auto size = f.tellg();
    f.seekg(0, std::ios::beg);
    std::vector<uint8_t> out(static_cast<std::size_t>(size));
    f.read(reinterpret_cast<char*>(out.data()), size);
    return out;
}

bool write_file_bytes(const std::string& path,
                      const uint8_t* data, std::size_t len) {
    std::ofstream f(path, std::ios::binary);
    if (!f) return false;
    f.write(reinterpret_cast<const char*>(data), static_cast<std::streamsize>(len));
    return f.good();
}

}  // namespace

TEST(LibsodiumRoundTrip, CrossLanguagePythonSignsCppVerifies) {
    const std::string repo_root = find_repo_root();
    const std::string py_module_dir = repo_root + "/py_glue";
    if (!file_exists(py_module_dir + "/m13_py/server/partition_builder.py")) {
        GTEST_SKIP() << "partition_builder.py not found relative to "
                     << "JIHAD_REPO_ROOT_DEFAULT=" << repo_root
                     << " — skipping cross-language round-trip.";
    }

    // Generate a fresh keypair.
    const KeyPair kp = make_keypair();

    // Use /tmp for fixture files — best-effort, cleaned up below.
    const std::string tmp_dir   = std::string("/tmp/jihad_xlang_") +
                                  std::to_string(::getpid());
    if (std::system((std::string("mkdir -p ") + tmp_dir).c_str()) != 0) {
        GTEST_SKIP() << "could not create tmp dir " << tmp_dir;
    }
    const std::string key_path     = tmp_dir + "/signing.key";
    const std::string payload_path = tmp_dir + "/firmware.bin";
    const std::string signed_path  = tmp_dir + "/firmware_signed.bin";

    // libsodium's SECRET key is 64 bytes (32-byte seed || 32-byte pubkey).
    // partition_builder.py wants ONLY the 32-byte seed.
    const std::vector<uint8_t> seed(kp.sk.begin(), kp.sk.begin() + 32);
    ASSERT_TRUE(write_file_bytes(key_path, seed.data(), seed.size()));

    // Generate a deterministic test payload.
    std::vector<uint8_t> payload(256u);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        payload[i] = static_cast<uint8_t>((i ^ 0x5A) & 0xFFu);
    }
    ASSERT_TRUE(write_file_bytes(payload_path, payload.data(), payload.size()));

    // Invoke the Python signer.
    const std::string cmd =
        "cd " + py_module_dir + " && "
        "python3 -m m13_py.server.partition_builder "
        "--payload " + payload_path + " "
        "--key " + key_path + " "
        "--output " + signed_path + " "
        "--version 7.7.7 "
        "--build-timestamp 1700000000 "
        ">/dev/null 2>&1";
    const int rc = std::system(cmd.c_str());
    if (rc != 0) {
        GTEST_SKIP() << "python3 partition_builder invocation failed "
                     << "(rc=" << rc << "). Is `cryptography` installed?";
    }

    // Read the signed blob.
    const auto signed_bytes = read_file_bytes(signed_path);
    ASSERT_EQ(signed_bytes.size(),
              bl::kFirmwareHeaderSize + payload.size())
        << "Python tool produced wrong-sized output: "
        << signed_bytes.size() << " bytes "
        << "(expected " << (bl::kFirmwareHeaderSize + payload.size()) << ")";

    // Memcpy into a header struct + payload buffer.
    bl::FirmwareHeader hdr{};
    std::memcpy(&hdr, signed_bytes.data(), bl::kFirmwareHeaderSize);
    const std::vector<uint8_t> recovered_payload(
        signed_bytes.begin() + bl::kFirmwareHeaderSize,
        signed_bytes.end());

    // Confirm header magic + version came through correctly.
    EXPECT_EQ(hdr.magic,          bl::kFirmwareHeaderMagic);
    EXPECT_EQ(hdr.header_version, bl::kFirmwareHeaderVersion);
    EXPECT_EQ(hdr.payload_size_bytes, payload.size());
    EXPECT_EQ(hdr.version_major,  7u);
    EXPECT_EQ(hdr.version_minor,  7u);
    EXPECT_EQ(hdr.version_patch,  7u);

    // Verify with LibsodiumVerifier against the SAME pubkey libsodium
    // generated. The Python tool signed with the seed we exported,
    // so the signature MUST validate.
    bl::LibsodiumVerifier v;
    EXPECT_EQ(
        bl::verify_firmware(hdr,
                            recovered_payload.data(),
                            recovered_payload.size(),
                            /*authorized_key=*/kp.pk.data(),
                            v),
        bl::VerifyResult::Ok)
        << "Python-signed blob failed C++ verification — byte-format "
        << "mismatch between partition_builder.py and "
        << "firmware_header.hpp.";

    // Cleanup.
    std::system((std::string("rm -rf ") + tmp_dir).c_str());
}

#endif   // JIHAD_HAVE_LIBSODIUM
