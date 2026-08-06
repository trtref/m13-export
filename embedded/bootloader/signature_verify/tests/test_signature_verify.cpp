// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bootloader/signature_verify/tests/test_signature_verify.cpp
// @req SR-BRD-003 SR-BRD-004
//
// Test plan:
//   * SHA-256 — FIPS PUB 180-4 published vectors (empty / "abc" / 56-char
//     block-boundary / 1M 'a' stress) + streaming-equivalence proofs.
//   * FirmwareHeader — layout asserts + offset sanity.
//   * validate_header — every reject path (magic / version / size).
//   * signer_key_matches — constant-time semantics, accept + reject.
//   * verify_firmware — full happy path + every failure mode.
//
// All tests run on host; no real Ed25519 library is linked. The
// MockSignatureVerifier defined locally accepts or rejects based on
// the configured policy.

#include <gtest/gtest.h>

#include <array>
#include <cstring>
#include <string>
#include <vector>

#include "sha256.hpp"
#include "firmware_header.hpp"
#include "verifier.hpp"
#include "verify.hpp"

namespace bl = jihad::bootloader;

namespace {

// ─────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────

std::string hex_of(const uint8_t* digest, std::size_t len) {
    static const char* kHex = "0123456789abcdef";
    std::string s;
    s.reserve(len * 2);
    for (std::size_t i = 0; i < len; ++i) {
        s.push_back(kHex[digest[i] >> 4]);
        s.push_back(kHex[digest[i] & 0x0Fu]);
    }
    return s;
}

bool digest_matches_hex(const uint8_t* digest, const char* hex) {
    return hex_of(digest, bl::kSha256DigestBytes) == std::string(hex);
}

// Mock Ed25519 verifier. Test sets `policy`:
//   * AcceptAll  — every verify() call returns true.
//   * RejectAll  — every verify() call returns false.
//   * MatchKnown — accepts iff the signature first byte matches a
//                  per-instance "magic" byte. Useful to prove the
//                  orchestrator passes the right bytes to the verifier.
class MockSignatureVerifier : public bl::IEd25519Verifier {
 public:
    enum class Policy { AcceptAll, RejectAll, MatchKnown };

    explicit MockSignatureVerifier(Policy p, uint8_t expected_sig_first_byte = 0u) noexcept
        : policy_(p), expected_(expected_sig_first_byte) {}

    bool verify(const uint8_t* message,
                std::size_t    message_len,
                const uint8_t  signature[bl::kEd25519SignBytes],
                const uint8_t  public_key[bl::kEd25519PubKeyBytes]) noexcept override {
        ++call_count_;
        last_message_len_ = message_len;
        if (message_len > 0 && message != nullptr) {
            last_message_first_byte_ = message[0];
        }
        if (signature != nullptr) {
            last_signature_first_byte_ = signature[0];
        }
        if (public_key != nullptr) {
            last_pubkey_first_byte_ = public_key[0];
        }
        switch (policy_) {
            case Policy::AcceptAll:  return true;
            case Policy::RejectAll:  return false;
            case Policy::MatchKnown: return (signature != nullptr) &&
                                            signature[0] == expected_;
        }
        return false;
    }

    const char* name() const noexcept override { return "mock"; }

    int      call_count() const noexcept                  { return call_count_; }
    std::size_t last_message_len() const noexcept         { return last_message_len_; }
    uint8_t  last_message_first_byte() const noexcept     { return last_message_first_byte_; }
    uint8_t  last_signature_first_byte() const noexcept   { return last_signature_first_byte_; }
    uint8_t  last_pubkey_first_byte() const noexcept      { return last_pubkey_first_byte_; }

 private:
    Policy   policy_;
    uint8_t  expected_;
    int      call_count_              = 0;
    std::size_t last_message_len_     = 0;
    uint8_t  last_message_first_byte_   = 0;
    uint8_t  last_signature_first_byte_ = 0;
    uint8_t  last_pubkey_first_byte_    = 0;
};

constexpr uint8_t kAuthorizedKey[bl::kEd25519PubKeyBytes] = {
    // 32 deterministic bytes — not a real Ed25519 key, but the
    // signer-key pin check only compares for byte-equality.
    0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
    0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f, 0x10,
    0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18,
    0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f, 0x20,
};

// Build a well-formed FirmwareHeader for a given payload. `signer_key`
// defaults to kAuthorizedKey so signer_key_matches() passes. Tests
// that want to mutate fields can do so after construction.
bl::FirmwareHeader make_header(const std::vector<uint8_t>& payload,
                               const uint8_t* signer_key = nullptr) {
    bl::FirmwareHeader h{};
    h.magic                = bl::kFirmwareHeaderMagic;
    h.header_version       = bl::kFirmwareHeaderVersion;
    h.payload_size_bytes   = static_cast<uint32_t>(payload.size());
    h.payload_load_address = 0x08020000u;
    h.version_major        = 1u;
    h.version_minor        = 2u;
    h.version_patch        = 3u;
    h.build_timestamp_unix = 1700000000ull;
    bl::sha256(payload.data(), payload.size(), h.payload_sha256);
    // Signature bytes — set first byte to 0xAB so MatchKnown
    // tests can distinguish "verifier was called with right blob".
    h.signature[0] = 0xABu;
    std::memcpy(h.signer_public_key,
                signer_key != nullptr ? signer_key : kAuthorizedKey,
                bl::kEd25519PubKeyBytes);
    return h;
}

}  // namespace

// ═════════════════════════════════════════════════════════════════════
// SHA-256 — FIPS PUB 180-4 published test vectors
// ═════════════════════════════════════════════════════════════════════

TEST(Sha256Vectors, EmptyString) {
    uint8_t digest[bl::kSha256DigestBytes];
    bl::sha256(nullptr, 0, digest);
    // FIPS 180-4: SHA-256("") =
    EXPECT_TRUE(digest_matches_hex(
        digest,
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"));
}

TEST(Sha256Vectors, Abc) {
    uint8_t digest[bl::kSha256DigestBytes];
    const uint8_t msg[] = {'a', 'b', 'c'};
    bl::sha256(msg, sizeof(msg), digest);
    // FIPS Appendix B.1: SHA-256("abc") =
    EXPECT_TRUE(digest_matches_hex(
        digest,
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
}

TEST(Sha256Vectors, FiftySixCharBlockBoundary) {
    // FIPS Appendix B.2 — exactly 56 chars so padding spills into a
    // second block.
    const std::string msg =
        "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    uint8_t digest[bl::kSha256DigestBytes];
    bl::sha256(reinterpret_cast<const uint8_t*>(msg.data()), msg.size(),
               digest);
    EXPECT_TRUE(digest_matches_hex(
        digest,
        "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"));
}

TEST(Sha256Vectors, OneMillionAStress) {
    // FIPS Appendix B.3 — 1,000,000 'a' characters. Catches integer
    // overflow in the bit-length accumulator (8,000,000 bits fits in
    // 32 bits, but the algorithm is specified to handle full 64 bits).
    std::vector<uint8_t> msg(1'000'000u, 'a');
    uint8_t digest[bl::kSha256DigestBytes];
    bl::sha256(msg.data(), msg.size(), digest);
    EXPECT_TRUE(digest_matches_hex(
        digest,
        "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"));
}

// ═════════════════════════════════════════════════════════════════════
// SHA-256 streaming equivalence
// ═════════════════════════════════════════════════════════════════════

TEST(Sha256Streaming, ByteByByteEqualsOneShot) {
    // Hash "Hello, world!" both ways and confirm equality.
    const std::string msg = "Hello, world!";
    uint8_t oneshot[bl::kSha256DigestBytes];
    bl::sha256(reinterpret_cast<const uint8_t*>(msg.data()), msg.size(),
               oneshot);

    uint8_t streamed[bl::kSha256DigestBytes];
    bl::Sha256 h;
    for (char c : msg) {
        const auto b = static_cast<uint8_t>(c);
        h.update(&b, 1);
    }
    h.finalize(streamed);

    EXPECT_EQ(0, std::memcmp(oneshot, streamed, bl::kSha256DigestBytes));
}

TEST(Sha256Streaming, ChunkedEqualsOneShot) {
    // 100 KB of pseudo-random data; hash one-shot vs in 7-byte chunks.
    std::vector<uint8_t> data(100u * 1024u);
    for (std::size_t i = 0; i < data.size(); ++i) {
        data[i] = static_cast<uint8_t>((i * 31u + 7u) ^ (i >> 8));
    }

    uint8_t oneshot[bl::kSha256DigestBytes];
    bl::sha256(data.data(), data.size(), oneshot);

    uint8_t streamed[bl::kSha256DigestBytes];
    bl::Sha256 h;
    for (std::size_t i = 0; i < data.size(); i += 7u) {
        const std::size_t take = std::min<std::size_t>(7u, data.size() - i);
        h.update(data.data() + i, take);
    }
    h.finalize(streamed);

    EXPECT_EQ(0, std::memcmp(oneshot, streamed, bl::kSha256DigestBytes));
}

TEST(Sha256Streaming, ResetAllowsReuse) {
    bl::Sha256 h;
    uint8_t out1[bl::kSha256DigestBytes];
    uint8_t out2[bl::kSha256DigestBytes];

    h.update(reinterpret_cast<const uint8_t*>("abc"), 3);
    h.finalize(out1);

    h.reset();
    h.update(reinterpret_cast<const uint8_t*>("abc"), 3);
    h.finalize(out2);

    EXPECT_EQ(0, std::memcmp(out1, out2, bl::kSha256DigestBytes))
        << "reset() then re-hashing the same input must produce the "
           "same digest";
}

// ═════════════════════════════════════════════════════════════════════
// FirmwareHeader layout asserts
// ═════════════════════════════════════════════════════════════════════

TEST(FirmwareHeaderLayout, SizeIs176) {
    EXPECT_EQ(sizeof(bl::FirmwareHeader), 176u)
        << "On-flash binary contract — bumping size requires a header "
           "version bump in firmware_header.hpp.";
}

TEST(FirmwareHeaderLayout, MagicIsJfw1LittleEndian) {
    EXPECT_EQ(bl::kFirmwareHeaderMagic, 0x3157464Au);
    const auto* p = reinterpret_cast<const uint8_t*>(&bl::kFirmwareHeaderMagic);
    EXPECT_EQ(p[0], 'J');
    EXPECT_EQ(p[1], 'F');
    EXPECT_EQ(p[2], 'W');
    EXPECT_EQ(p[3], '1');
}

TEST(FirmwareHeaderLayout, SignedMessageSliceIsBytesZeroToSeventyTwo) {
    bl::FirmwareHeader h{};
    const auto* base = reinterpret_cast<const uint8_t*>(&h);
    const auto* sig  = reinterpret_cast<const uint8_t*>(&h.signature);
    EXPECT_EQ(static_cast<std::size_t>(sig - base), 72u)
        << "Signature begins at byte 72 — the signed-message slice "
           "is bytes [0..72) of the header.";
    EXPECT_EQ(bl::kFirmwareHeaderSignedMessageBytes, 72u);
}

// ═════════════════════════════════════════════════════════════════════
// validate_header reject paths
// ═════════════════════════════════════════════════════════════════════

TEST(ValidateHeader, AcceptsWellFormed) {
    std::vector<uint8_t> payload{0xDE, 0xAD, 0xBE, 0xEF};
    auto h = make_header(payload);
    EXPECT_EQ(bl::validate_header(h), bl::VerifyResult::Ok);
}

TEST(ValidateHeader, RejectsBadMagic) {
    std::vector<uint8_t> payload{0xDE};
    auto h  = make_header(payload);
    h.magic = 0xDEADBEEFu;
    EXPECT_EQ(bl::validate_header(h), bl::VerifyResult::BadMagic);
}

TEST(ValidateHeader, RejectsUnsupportedHeaderVersion) {
    std::vector<uint8_t> payload{0xDE};
    auto h           = make_header(payload);
    h.header_version = 0xBEEFu;
    EXPECT_EQ(bl::validate_header(h),
              bl::VerifyResult::UnsupportedHeaderVersion);
}

TEST(ValidateHeader, RejectsZeroPayloadSize) {
    std::vector<uint8_t> payload;
    auto h               = make_header(payload);
    h.payload_size_bytes = 0u;
    EXPECT_EQ(bl::validate_header(h), bl::VerifyResult::PayloadSizeInvalid);
}

TEST(ValidateHeader, RejectsOversizedPayload) {
    std::vector<uint8_t> payload{0xDE};
    auto h               = make_header(payload);
    h.payload_size_bytes = 5u * 1024u * 1024u;   // > 4 MB default cap
    EXPECT_EQ(bl::validate_header(h), bl::VerifyResult::PayloadSizeInvalid);
}

TEST(ValidateHeader, AcceptsAtCustomBoundary) {
    std::vector<uint8_t> payload{0xAA};
    auto h               = make_header(payload);
    h.payload_size_bytes = 100u * 1024u * 1024u;   // 100 MB
    // Default cap rejects:
    EXPECT_EQ(bl::validate_header(h), bl::VerifyResult::PayloadSizeInvalid);
    // Custom cap accepts:
    EXPECT_EQ(bl::validate_header(h, /*max_payload_bytes=*/200u * 1024u * 1024u),
              bl::VerifyResult::Ok);
}

// ═════════════════════════════════════════════════════════════════════
// signer_key_matches
// ═════════════════════════════════════════════════════════════════════

TEST(SignerKeyMatches, ExactMatchAccepts) {
    std::vector<uint8_t> payload{0xDE};
    auto h = make_header(payload, kAuthorizedKey);
    EXPECT_TRUE(bl::signer_key_matches(h, kAuthorizedKey));
}

TEST(SignerKeyMatches, OneByteDifferenceRejects) {
    std::vector<uint8_t> payload{0xDE};
    auto h = make_header(payload, kAuthorizedKey);
    // Flip one byte of the on-flash signer key.
    h.signer_public_key[15] ^= 0x01u;
    EXPECT_FALSE(bl::signer_key_matches(h, kAuthorizedKey));
}

TEST(SignerKeyMatches, AllBytesDifferentRejects) {
    std::vector<uint8_t> payload{0xDE};
    uint8_t alt_key[bl::kEd25519PubKeyBytes];
    for (std::size_t i = 0; i < bl::kEd25519PubKeyBytes; ++i) {
        alt_key[i] = static_cast<uint8_t>(0xFFu - i);   // ≠ kAuthorizedKey
    }
    auto h = make_header(payload, alt_key);
    EXPECT_FALSE(bl::signer_key_matches(h, kAuthorizedKey));
}

// ═════════════════════════════════════════════════════════════════════
// verify_firmware — happy path
// ═════════════════════════════════════════════════════════════════════

TEST(VerifyFirmware, FullHappyPath) {
    std::vector<uint8_t> payload(1024u);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        payload[i] = static_cast<uint8_t>(i & 0xFFu);
    }
    auto h = make_header(payload);

    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::Ok);

    EXPECT_EQ(v.call_count(), 1)
        << "Happy path must invoke the verifier exactly once.";
    EXPECT_EQ(v.last_message_len(), bl::kFirmwareHeaderSignedMessageBytes)
        << "Verifier must see exactly the signed-message slice "
           "(72 bytes — header up to payload_sha256).";
    EXPECT_EQ(v.last_message_first_byte(), 'J')
        << "First byte of message must be 'J' (magic 'JFW1').";
    EXPECT_EQ(v.last_signature_first_byte(), 0xABu)
        << "Verifier must receive the on-flash signature bytes.";
    EXPECT_EQ(v.last_pubkey_first_byte(), kAuthorizedKey[0])
        << "Verifier must receive the PINNED key (not on-flash) to "
           "defend against key-substitution attacks.";
}

// ═════════════════════════════════════════════════════════════════════
// verify_firmware — failure modes
// ═════════════════════════════════════════════════════════════════════

TEST(VerifyFirmware, RejectsBadMagic) {
    std::vector<uint8_t> payload{0xDE};
    auto h  = make_header(payload);
    h.magic = 0xFEEDFACEu;
    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::BadMagic);
    EXPECT_EQ(v.call_count(), 0)
        << "Verifier must NOT be invoked when header validation fails.";
}

TEST(VerifyFirmware, RejectsNullPayload) {
    std::vector<uint8_t> payload{0xDE};
    auto h = make_header(payload);
    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, /*payload=*/nullptr, payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::NullArgument);
    EXPECT_EQ(v.call_count(), 0);
}

TEST(VerifyFirmware, RejectsNullAuthorizedKey) {
    std::vector<uint8_t> payload{0xDE};
    auto h = make_header(payload);
    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  /*authorized_key=*/nullptr, v),
              bl::VerifyResult::NullArgument);
}

TEST(VerifyFirmware, RejectsPayloadSizeMismatch) {
    std::vector<uint8_t> payload(1024u, 0xCCu);
    auto h = make_header(payload);
    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    // Lie about payload size: tell verify_firmware the buffer is shorter
    // than the header declares. Must reject.
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size() - 1u,
                                  kAuthorizedKey, v),
              bl::VerifyResult::PayloadSizeInvalid);
}

TEST(VerifyFirmware, RejectsPayloadHashMismatch) {
    std::vector<uint8_t> payload(1024u, 0xCCu);
    auto h = make_header(payload);

    // Tamper with the payload (flip one bit) AFTER the header was
    // built. The recomputed SHA-256 will not match the header field.
    payload[500] ^= 0x01u;

    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::PayloadHashMismatch);
    EXPECT_EQ(v.call_count(), 0)
        << "Verifier must NOT be invoked when payload hash fails — "
           "saves an expensive Ed25519 verify on garbage input.";
}

TEST(VerifyFirmware, RejectsUnauthorizedSignerKey) {
    std::vector<uint8_t> payload{0xDE};

    // Build a header whose on-flash signer key is NOT kAuthorizedKey.
    uint8_t bogus_key[bl::kEd25519PubKeyBytes];
    for (std::size_t i = 0; i < bl::kEd25519PubKeyBytes; ++i) {
        bogus_key[i] = 0xFFu;
    }
    auto h = make_header(payload, bogus_key);

    MockSignatureVerifier v(MockSignatureVerifier::Policy::AcceptAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::SignerKeyNotAuthorized);
    EXPECT_EQ(v.call_count(), 0)
        << "Verifier must NOT run when signer key fails the pin check.";
}

TEST(VerifyFirmware, RejectsSignatureInvalid) {
    std::vector<uint8_t> payload{0xDE, 0xAD};
    auto h = make_header(payload);

    MockSignatureVerifier v(MockSignatureVerifier::Policy::RejectAll);
    EXPECT_EQ(bl::verify_firmware(h, payload.data(), payload.size(),
                                  kAuthorizedKey, v),
              bl::VerifyResult::SignatureInvalid);
    EXPECT_EQ(v.call_count(), 1)
        << "Verifier IS invoked — its rejection is what fails the call.";
}

// ═════════════════════════════════════════════════════════════════════
// Stringification
// ═════════════════════════════════════════════════════════════════════

TEST(ResultStr, AllEnumValuesHaveStrings) {
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::Ok),                       "Ok");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::BadMagic),                 "BadMagic");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::UnsupportedHeaderVersion), "UnsupportedHeaderVersion");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::PayloadSizeInvalid),       "PayloadSizeInvalid");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::PayloadHashMismatch),      "PayloadHashMismatch");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::SignerKeyNotAuthorized),   "SignerKeyNotAuthorized");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::SignatureInvalid),         "SignatureInvalid");
    EXPECT_STREQ(bl::result_str(bl::VerifyResult::NullArgument),             "NullArgument");
}
