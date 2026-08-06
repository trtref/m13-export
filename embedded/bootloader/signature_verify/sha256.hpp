// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/sha256.hpp
// @req SR-BRD-004 (signature shall use Ed25519 over the SHA-256 hash)
//
// Pure-C++ SHA-256 implementation per FIPS PUB 180-4.
//
// Why pure-C++ rather than mbedtls / OpenSSL:
//   * The bootloader runs from a 16-32 KB ROM region BEFORE the
//     application's heap allocator exists. Linking against mbedtls
//     would pull in malloc + sprintf + most of the C library.
//   * We need bit-exact reproducibility between (a) the host build's
//     `partition_builder.py` tool that hashes the firmware blob to
//     produce the signature payload, and (b) the on-chip bootloader
//     that recomputes the hash to verify it. Pure C++ with documented
//     FIPS test vectors is the simplest way to prove that.
//   * On STM32H7 a future session can replace this implementation
//     with the on-chip HASH peripheral (RM0433 §47). The header
//     contract stays the same; only sha256.cpp gets swapped.
//
// API design:
//   * Allocation-free, exception-free, RTTI-free (-fno-exceptions
//     -fno-rtti clean on arm-none-eabi-g++).
//   * Sha256 class is a one-shot Hasher (init → update → finalize)
//     PLUS a free-function `sha256(data, len, digest)` convenience for
//     callers that hash one contiguous blob.
//   * Test vectors live in `tests/test_sha256.cpp` and cover the three
//     FIPS-published examples (empty / "abc" / 56-char / 1M 'a').
//
// PROVENANCE: FIPS PUB 180-4 (Aug 2015) Sec. 6.2. Public-domain
// constants. JIHAD-authored implementation; no copy from any
// existing library.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::bootloader {

// SHA-256 produces a 32-byte (256-bit) digest.
constexpr std::size_t kSha256DigestBytes = 32u;

// Block size is 64 bytes (512 bits) per FIPS 180-4 §5.1.1.
constexpr std::size_t kSha256BlockBytes = 64u;

// ─────────────────────────────────────────────────────────────────────
// Hasher class — streaming API.
//
// Usage:
//   Sha256 h;
//   h.update(data1, len1);
//   h.update(data2, len2);
//   uint8_t digest[kSha256DigestBytes];
//   h.finalize(digest);
//
// After `finalize()` the hasher MUST NOT be used again without
// calling `reset()` first.
// ─────────────────────────────────────────────────────────────────────
class Sha256 {
 public:
    Sha256() noexcept;

    // Re-arm for a fresh hash.
    void reset() noexcept;

    // Absorb `len` bytes from `data`. May be called multiple times.
    // `data` may be null iff `len == 0`. Tolerates large inputs by
    // processing one 64-byte block at a time.
    void update(const uint8_t* data, std::size_t len) noexcept;

    // Append the FIPS-180-4 padding + length, run the final
    // compression(s), and emit the 32-byte digest into `out`.
    //
    // `out` must point to at least `kSha256DigestBytes` bytes.
    void finalize(uint8_t out[kSha256DigestBytes]) noexcept;

 private:
    void compress_(const uint8_t block[kSha256BlockBytes]) noexcept;

    // Working state per FIPS 180-4 §6.2.1. Initial values seeded by
    // reset().
    uint32_t h_[8];

    // Pending bytes that haven't formed a full 64-byte block yet.
    uint8_t  buffer_[kSha256BlockBytes];
    std::size_t buffer_len_;

    // Total number of bytes absorbed so far. Used by finalize() to
    // emit the 64-bit big-endian length suffix.
    uint64_t total_bytes_;
};

// ─────────────────────────────────────────────────────────────────────
// One-shot convenience wrapper.
//
// Equivalent to:
//   Sha256 h; h.update(data, len); h.finalize(out);
//
// `out` must point to at least `kSha256DigestBytes` bytes. `data`
// may be null iff `len == 0`.
// ─────────────────────────────────────────────────────────────────────
void sha256(const uint8_t* data,
            std::size_t    len,
            uint8_t        out[kSha256DigestBytes]) noexcept;

}  // namespace jihad::bootloader
