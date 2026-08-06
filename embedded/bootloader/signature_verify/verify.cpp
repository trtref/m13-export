// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/verify.cpp
// @req SR-BRD-003 SR-BRD-004
//
// Orchestrator: validate header → check signer-key pin → recompute
// payload SHA-256 → invoke Ed25519 verifier. Fail-closed on every
// error path.

#include "verify.hpp"

#include <cstring>

#include "sha256.hpp"

namespace jihad::bootloader {

// ─────────────────────────────────────────────────────────────────────
// Header validation
// ─────────────────────────────────────────────────────────────────────

VerifyResult validate_header(const FirmwareHeader& hdr,
                             std::size_t max_payload_bytes) noexcept {
    if (hdr.magic != kFirmwareHeaderMagic) {
        return VerifyResult::BadMagic;
    }
    if (hdr.header_version != kFirmwareHeaderVersion) {
        return VerifyResult::UnsupportedHeaderVersion;
    }
    if (hdr.payload_size_bytes == 0u ||
        hdr.payload_size_bytes > max_payload_bytes) {
        return VerifyResult::PayloadSizeInvalid;
    }
    return VerifyResult::Ok;
}

// ─────────────────────────────────────────────────────────────────────
// Constant-time public-key pin check.
//
// Implementation: XOR every pair of bytes, accumulate into `diff`;
// any non-zero bit anywhere makes diff non-zero. Always runs the full
// loop — never short-circuits. This denies an attacker the ability to
// probe the authorised key one byte at a time via timing.
// ─────────────────────────────────────────────────────────────────────

bool signer_key_matches(const FirmwareHeader& hdr,
                        const uint8_t authorized_key[kEd25519PubKeyBytes]) noexcept {
    uint8_t diff = 0u;
    for (std::size_t i = 0; i < kEd25519PubKeyBytes; ++i) {
        diff |= static_cast<uint8_t>(hdr.signer_public_key[i] ^ authorized_key[i]);
    }
    return diff == 0u;
}

// ─────────────────────────────────────────────────────────────────────
// Full orchestrator
// ─────────────────────────────────────────────────────────────────────

VerifyResult verify_firmware(const FirmwareHeader& hdr,
                             const uint8_t* payload,
                             std::size_t    payload_len,
                             const uint8_t  authorized_key[kEd25519PubKeyBytes],
                             IEd25519Verifier& verifier,
                             std::size_t       max_payload_bytes) noexcept {
    // 1. Validate header magic + version + size.
    const auto hdr_result = validate_header(hdr, max_payload_bytes);
    if (hdr_result != VerifyResult::Ok) {
        return hdr_result;
    }

    // 2. Caller MUST provide a payload buffer of the exact declared
    //    size. Mismatched length is a misconfigured boot path —
    //    treat as corrupted firmware.
    if (payload == nullptr || authorized_key == nullptr) {
        return VerifyResult::NullArgument;
    }
    if (payload_len != hdr.payload_size_bytes) {
        return VerifyResult::PayloadSizeInvalid;
    }

    // 3. Recompute SHA-256 over the payload and compare to header.
    //    Constant-time comparison so a tampered payload can't leak
    //    the expected hash one byte at a time.
    uint8_t computed_hash[kSha256DigestBytes];
    sha256(payload, payload_len, computed_hash);
    {
        uint8_t diff = 0u;
        for (std::size_t i = 0; i < kSha256DigestBytes; ++i) {
            diff |= static_cast<uint8_t>(computed_hash[i] ^ hdr.payload_sha256[i]);
        }
        if (diff != 0u) {
            return VerifyResult::PayloadHashMismatch;
        }
    }

    // 4. Check the signer key pin.
    if (!signer_key_matches(hdr, authorized_key)) {
        return VerifyResult::SignerKeyNotAuthorized;
    }

    // 5. Verify the Ed25519 signature over the signed-message slice.
    //    The signature covers bytes [0..72) of the header — i.e.
    //    everything up to and including payload_sha256, but NOT the
    //    signature itself, the signer_public_key (which is pinned
    //    above), or the trailing reserved bytes.
    const auto* header_bytes = reinterpret_cast<const uint8_t*>(&hdr);
    const bool sig_ok = verifier.verify(
        header_bytes,
        kFirmwareHeaderSignedMessageBytes,
        hdr.signature,
        authorized_key);  // pass pinned key, not on-flash key
    if (!sig_ok) {
        return VerifyResult::SignatureInvalid;
    }

    return VerifyResult::Ok;
}

// ─────────────────────────────────────────────────────────────────────
// Stringification
// ─────────────────────────────────────────────────────────────────────

const char* result_str(VerifyResult r) noexcept {
    switch (r) {
        case VerifyResult::Ok:                       return "Ok";
        case VerifyResult::BadMagic:                 return "BadMagic";
        case VerifyResult::UnsupportedHeaderVersion: return "UnsupportedHeaderVersion";
        case VerifyResult::PayloadSizeInvalid:       return "PayloadSizeInvalid";
        case VerifyResult::PayloadHashMismatch:      return "PayloadHashMismatch";
        case VerifyResult::SignerKeyNotAuthorized:   return "SignerKeyNotAuthorized";
        case VerifyResult::SignatureInvalid:         return "SignatureInvalid";
        case VerifyResult::NullArgument:             return "NullArgument";
    }
    return "Unknown";
}

}  // namespace jihad::bootloader
