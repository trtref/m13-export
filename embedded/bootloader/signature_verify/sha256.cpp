// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bootloader/signature_verify/sha256.cpp
// @req SR-BRD-004
//
// FIPS PUB 180-4 SHA-256 implementation. See sha256.hpp for design
// rationale. Verified against the FIPS test vectors in
// `tests/test_sha256.cpp`.

#include "sha256.hpp"

#include <cstring>

namespace jihad::bootloader {

namespace {

// SHA-256 initial hash values per FIPS 180-4 §5.3.3 (first 32 bits
// of the fractional parts of the square roots of the first 8 primes).
constexpr uint32_t kInitialH[8] = {
    0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
    0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u,
};

// SHA-256 round constants per FIPS 180-4 §4.2.2 (first 32 bits of
// the fractional parts of the cube roots of the first 64 primes).
constexpr uint32_t kK[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
    0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
    0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
    0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
    0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
    0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
    0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
    0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
    0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
};

// Right rotate (FIPS notation ROTR^n(x)).
constexpr uint32_t rotr(uint32_t x, unsigned n) noexcept {
    return (x >> n) | (x << (32u - n));
}

// Choice + Majority per FIPS §4.1.2.
constexpr uint32_t Ch(uint32_t x, uint32_t y, uint32_t z) noexcept {
    return (x & y) ^ (~x & z);
}
constexpr uint32_t Maj(uint32_t x, uint32_t y, uint32_t z) noexcept {
    return (x & y) ^ (x & z) ^ (y & z);
}

// Capital-Sigma and lower-case sigma functions per FIPS §4.1.2.
constexpr uint32_t BSig0(uint32_t x) noexcept {
    return rotr(x, 2)  ^ rotr(x, 13) ^ rotr(x, 22);
}
constexpr uint32_t BSig1(uint32_t x) noexcept {
    return rotr(x, 6)  ^ rotr(x, 11) ^ rotr(x, 25);
}
constexpr uint32_t SSig0(uint32_t x) noexcept {
    return rotr(x, 7)  ^ rotr(x, 18) ^ (x >> 3);
}
constexpr uint32_t SSig1(uint32_t x) noexcept {
    return rotr(x, 17) ^ rotr(x, 19) ^ (x >> 10);
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Lifecycle
// ─────────────────────────────────────────────────────────────────────

Sha256::Sha256() noexcept { reset(); }

void Sha256::reset() noexcept {
    for (int i = 0; i < 8; ++i) {
        h_[i] = kInitialH[i];
    }
    buffer_len_  = 0;
    total_bytes_ = 0;
}

// ─────────────────────────────────────────────────────────────────────
// Streaming absorption
// ─────────────────────────────────────────────────────────────────────

void Sha256::update(const uint8_t* data, std::size_t len) noexcept {
    if (len == 0u) return;
    total_bytes_ += len;

    // Fill the partial buffer first if non-empty.
    if (buffer_len_ > 0u) {
        const std::size_t need = kSha256BlockBytes - buffer_len_;
        const std::size_t take = (len < need) ? len : need;
        std::memcpy(buffer_ + buffer_len_, data, take);
        buffer_len_ += take;
        data        += take;
        len         -= take;
        if (buffer_len_ == kSha256BlockBytes) {
            compress_(buffer_);
            buffer_len_ = 0;
        }
    }

    // Process full blocks in place — avoids copying into buffer_.
    while (len >= kSha256BlockBytes) {
        compress_(data);
        data += kSha256BlockBytes;
        len  -= kSha256BlockBytes;
    }

    // Stash any tail bytes for the next update() / finalize().
    if (len > 0u) {
        std::memcpy(buffer_, data, len);
        buffer_len_ = len;
    }
}

// ─────────────────────────────────────────────────────────────────────
// Finalization — append padding + length, emit digest
// ─────────────────────────────────────────────────────────────────────

void Sha256::finalize(uint8_t out[kSha256DigestBytes]) noexcept {
    // Append 0x80, then zero-pad so the total message length (mod 64)
    // == 56, then append the 64-bit big-endian bit-length suffix.
    const uint64_t bit_len = total_bytes_ * 8u;

    buffer_[buffer_len_++] = 0x80u;
    if (buffer_len_ > 56u) {
        // Not enough room for the length suffix in this block — pad
        // out, compress, then start a fresh padding block.
        while (buffer_len_ < kSha256BlockBytes) {
            buffer_[buffer_len_++] = 0x00u;
        }
        compress_(buffer_);
        buffer_len_ = 0;
    }
    while (buffer_len_ < 56u) {
        buffer_[buffer_len_++] = 0x00u;
    }

    // 64-bit big-endian length suffix.
    for (int i = 7; i >= 0; --i) {
        buffer_[buffer_len_++] =
            static_cast<uint8_t>((bit_len >> (i * 8)) & 0xFFu);
    }
    compress_(buffer_);

    // Emit h_ as big-endian uint32_t array.
    for (int i = 0; i < 8; ++i) {
        out[i * 4 + 0] = static_cast<uint8_t>((h_[i] >> 24) & 0xFFu);
        out[i * 4 + 1] = static_cast<uint8_t>((h_[i] >> 16) & 0xFFu);
        out[i * 4 + 2] = static_cast<uint8_t>((h_[i] >>  8) & 0xFFu);
        out[i * 4 + 3] = static_cast<uint8_t>( h_[i]        & 0xFFu);
    }
}

// ─────────────────────────────────────────────────────────────────────
// Block compression — FIPS 180-4 §6.2.2
// ─────────────────────────────────────────────────────────────────────

void Sha256::compress_(const uint8_t block[kSha256BlockBytes]) noexcept {
    // 1. Prepare message schedule W[0..63].
    uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<uint32_t>(block[i * 4 + 0]) << 24) |
               (static_cast<uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<uint32_t>(block[i * 4 + 2]) <<  8) |
                static_cast<uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 64; ++i) {
        w[i] = SSig1(w[i - 2]) + w[i - 7] + SSig0(w[i - 15]) + w[i - 16];
    }

    // 2. Initialise working variables from current hash state.
    uint32_t a = h_[0], b = h_[1], c = h_[2], d = h_[3];
    uint32_t e = h_[4], f = h_[5], g = h_[6], hh = h_[7];

    // 3. 64-round compression.
    for (int i = 0; i < 64; ++i) {
        const uint32_t T1 = hh + BSig1(e) + Ch(e, f, g) + kK[i] + w[i];
        const uint32_t T2 = BSig0(a) + Maj(a, b, c);
        hh = g;
        g  = f;
        f  = e;
        e  = d  + T1;
        d  = c;
        c  = b;
        b  = a;
        a  = T1 + T2;
    }

    // 4. Add compressed chunk to the current hash state.
    h_[0] += a;
    h_[1] += b;
    h_[2] += c;
    h_[3] += d;
    h_[4] += e;
    h_[5] += f;
    h_[6] += g;
    h_[7] += hh;
}

// ─────────────────────────────────────────────────────────────────────
// One-shot wrapper
// ─────────────────────────────────────────────────────────────────────

void sha256(const uint8_t* data,
            std::size_t    len,
            uint8_t        out[kSha256DigestBytes]) noexcept {
    Sha256 h;
    h.update(data, len);
    h.finalize(out);
}

}  // namespace jihad::bootloader
