// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/ws_handshake.cpp — RFC 6455 server handshake +
// SHA-1 + Base64 helpers (no external crypto deps).
// @req SR-BRIDGE-WS-001
//
// CATEGORY: design_only
// (Ground-side WebSocket relay support — DAL C, never flies. SHA-1 +
//  Base64 + HTTP parsing are for the localhost handshake only. Lives in
//  jihad_core_design; moved out of jihad_core_flight in J-R7.39.6 to
//  close bridge-audit H1 — Rule #6.)

#include "jihad/bridge/ws_handshake.hpp"

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cstring>
#include <sstream>
#include <string>

namespace jihad::bridge::ws {

// ─────────────────────────────────────────────────────────────────────
// SHA-1 (RFC 3174 reference algorithm — public-domain math; this
// implementation is JIHAD-authored and contains no upstream copyright).
// Used only for the WebSocket handshake; not a cryptographic primitive
// for the flight authority chain.
// ─────────────────────────────────────────────────────────────────────
namespace detail {

namespace {

inline uint32_t rotl(uint32_t v, int n) noexcept {
    return (v << n) | (v >> (32 - n));
}

void sha1_compress(uint32_t state[5], const uint8_t block[64]) noexcept
{
    uint32_t w[80];
    for (int i = 0; i < 16; ++i) {
        w[i] = (static_cast<uint32_t>(block[i * 4    ]) << 24)
             | (static_cast<uint32_t>(block[i * 4 + 1]) << 16)
             | (static_cast<uint32_t>(block[i * 4 + 2]) <<  8)
             |  static_cast<uint32_t>(block[i * 4 + 3]);
    }
    for (int i = 16; i < 80; ++i) {
        w[i] = rotl(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    }

    uint32_t a = state[0], b = state[1], c = state[2], d = state[3], e = state[4];
    for (int i = 0; i < 80; ++i) {
        uint32_t f, k;
        if (i < 20)      { f = (b & c) | ((~b) & d); k = 0x5A827999u; }
        else if (i < 40) { f =  b ^ c ^ d;            k = 0x6ED9EBA1u; }
        else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDCu; }
        else             { f =  b ^ c ^ d;            k = 0xCA62C1D6u; }

        const uint32_t t = rotl(a, 5) + f + e + k + w[i];
        e = d;
        d = c;
        c = rotl(b, 30);
        b = a;
        a = t;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d; state[4] += e;
}

}  // namespace

std::array<uint8_t, 20> sha1(const uint8_t* data, std::size_t len)
{
    uint32_t state[5] = {0x67452301u, 0xEFCDAB89u, 0x98BADCFEu,
                         0x10325476u, 0xC3D2E1F0u};

    // Process complete 64-byte blocks.
    const std::size_t n_blocks = len / 64;
    for (std::size_t i = 0; i < n_blocks; ++i) {
        sha1_compress(state, data + i * 64);
    }

    // Final block(s) — pad with 0x80, zeros, and 64-bit BE bit-length.
    uint8_t           tail[128] = {0};
    const std::size_t tail_len  = len - n_blocks * 64;
    std::memcpy(tail, data + n_blocks * 64, tail_len);
    tail[tail_len] = 0x80u;

    const uint64_t bit_len = static_cast<uint64_t>(len) * 8u;
    // Decide if we need 1 or 2 final blocks.
    const std::size_t nblocks_final = (tail_len + 1 + 8 <= 64) ? 1 : 2;
    const std::size_t total_len     = nblocks_final * 64;

    for (int i = 0; i < 8; ++i) {
        tail[total_len - 8 + i] =
            static_cast<uint8_t>((bit_len >> (8 * (7 - i))) & 0xFFu);
    }
    for (std::size_t i = 0; i < nblocks_final; ++i) {
        sha1_compress(state, tail + i * 64);
    }

    std::array<uint8_t, 20> digest;
    for (int i = 0; i < 5; ++i) {
        digest[i * 4    ] = static_cast<uint8_t>((state[i] >> 24) & 0xFFu);
        digest[i * 4 + 1] = static_cast<uint8_t>((state[i] >> 16) & 0xFFu);
        digest[i * 4 + 2] = static_cast<uint8_t>((state[i] >>  8) & 0xFFu);
        digest[i * 4 + 3] = static_cast<uint8_t>( state[i]        & 0xFFu);
    }
    return digest;
}

std::string base64_encode(const uint8_t* data, std::size_t len)
{
    static constexpr char kAlphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

    std::string out;
    out.reserve(((len + 2) / 3) * 4);

    std::size_t i = 0;
    for (; i + 3 <= len; i += 3) {
        const uint32_t v = (static_cast<uint32_t>(data[i    ]) << 16)
                         | (static_cast<uint32_t>(data[i + 1]) <<  8)
                         |  static_cast<uint32_t>(data[i + 2]);
        out.push_back(kAlphabet[(v >> 18) & 0x3Fu]);
        out.push_back(kAlphabet[(v >> 12) & 0x3Fu]);
        out.push_back(kAlphabet[(v >>  6) & 0x3Fu]);
        out.push_back(kAlphabet[ v        & 0x3Fu]);
    }
    if (i < len) {
        uint32_t v = static_cast<uint32_t>(data[i]) << 16;
        if (i + 1 < len) v |= static_cast<uint32_t>(data[i + 1]) << 8;
        out.push_back(kAlphabet[(v >> 18) & 0x3Fu]);
        out.push_back(kAlphabet[(v >> 12) & 0x3Fu]);
        if (i + 1 < len) {
            out.push_back(kAlphabet[(v >> 6) & 0x3Fu]);
        } else {
            out.push_back('=');
        }
        out.push_back('=');
    }
    return out;
}

}  // namespace detail

// ─────────────────────────────────────────────────────────────────────
// HTTP request parsing.
// ─────────────────────────────────────────────────────────────────────

namespace {

std::string trim(std::string s) {
    auto not_space = [](unsigned char c) {
        return !std::isspace(c);
    };
    s.erase(s.begin(), std::find_if(s.begin(), s.end(), not_space));
    s.erase(std::find_if(s.rbegin(), s.rend(), not_space).base(), s.end());
    return s;
}

std::string lower(std::string s) {
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

bool contains_token(const std::string& header_value, const std::string& token) {
    // Tokens are comma-separated; case-insensitive.
    const std::string lo = lower(header_value);
    const std::string lt = lower(token);
    std::size_t pos = 0;
    while (pos < lo.size()) {
        std::size_t next = lo.find(',', pos);
        if (next == std::string::npos) next = lo.size();
        const std::string elem = trim(lo.substr(pos, next - pos));
        if (elem == lt) return true;
        pos = next + 1;
    }
    return false;
}

}  // namespace

ParsedRequest parse_http_upgrade_request(const std::string& buf)
{
    ParsedRequest pr;

    // Look for end of headers (blank line "\r\n\r\n").
    const std::size_t eoh = buf.find("\r\n\r\n");
    if (eoh == std::string::npos) {
        pr.request_complete = false;
        return pr;
    }
    pr.request_complete = true;

    // Iterate over header lines.  We don't validate the request line
    // beyond requiring it exists; the WS server only reads GET requests
    // anyway and the relay logic checks the upgrade headers.
    std::size_t pos = buf.find("\r\n");
    if (pos == std::string::npos) return pr;
    pos += 2;   // skip request line

    while (pos < eoh) {
        const std::size_t line_end = buf.find("\r\n", pos);
        if (line_end == std::string::npos || line_end > eoh) break;

        const std::string line = buf.substr(pos, line_end - pos);
        pos = line_end + 2;

        const std::size_t colon = line.find(':');
        if (colon == std::string::npos) continue;
        const std::string name  = lower(trim(line.substr(0, colon)));
        const std::string value = trim(line.substr(colon + 1));

        if (name == "upgrade") {
            if (lower(value).find("websocket") != std::string::npos) {
                pr.upgrade_websocket = true;
            }
        } else if (name == "connection") {
            if (contains_token(value, "Upgrade")) {
                pr.connection_upgrade = true;
            }
        } else if (name == "sec-websocket-key") {
            pr.sec_websocket_key = value;
        } else if (name == "sec-websocket-version") {
            pr.sec_websocket_version = value;
        }
    }
    return pr;
}

// ─────────────────────────────────────────────────────────────────────
// Accept-key + response builders.
// ─────────────────────────────────────────────────────────────────────

std::string compute_accept_key(const std::string& sec_websocket_key)
{
    // Magic GUID per RFC 6455 §4.2.2.
    static constexpr const char kMagic[] =
        "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    std::string concat = sec_websocket_key + kMagic;
    auto digest = detail::sha1(
        reinterpret_cast<const uint8_t*>(concat.data()), concat.size());
    return detail::base64_encode(digest.data(), digest.size());
}

std::string build_101_response(const std::string& accept_key)
{
    std::ostringstream oss;
    oss << "HTTP/1.1 101 Switching Protocols\r\n"
        << "Upgrade: websocket\r\n"
        << "Connection: Upgrade\r\n"
        << "Sec-WebSocket-Accept: " << accept_key << "\r\n"
        << "\r\n";
    return oss.str();
}

std::string build_400_response(const std::string& reason)
{
    std::ostringstream oss;
    oss << "HTTP/1.1 400 Bad Request\r\n"
        << "Content-Type: text/plain; charset=utf-8\r\n"
        << "Content-Length: " << reason.size() << "\r\n"
        << "Connection: close\r\n"
        << "\r\n"
        << reason;
    return oss.str();
}

std::string build_503_response()
{
    static constexpr const char kBody[] =
        "Bridge relay is already serving a client.\n";
    std::ostringstream oss;
    oss << "HTTP/1.1 503 Service Unavailable\r\n"
        << "Content-Type: text/plain; charset=utf-8\r\n"
        << "Content-Length: " << (sizeof(kBody) - 1) << "\r\n"
        << "Connection: close\r\n"
        << "\r\n"
        << kBody;
    return oss.str();
}

}  // namespace jihad::bridge::ws
