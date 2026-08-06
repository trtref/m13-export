// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/bridge/ws_handshake.hpp — Server-side RFC 6455
// handshake helpers for the bridge WS relay (J-R4.8.4).
//
// CATEGORY: design_only  (ground-side WS relay support — never flies; see the .cpp)
//
// @req SR-BRIDGE-WS-001
//
// The relay is localhost-only.  We do not implement TLS, origin
// checking, or extension negotiation.  Subprotocol negotiation also
// not supported; a future v2 may add bridge_v1 as a subprotocol.

#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>

namespace jihad::bridge::ws {

// Inputs parsed from a client's `GET / HTTP/1.1 ...` request.
struct ParsedRequest {
    std::string sec_websocket_key      {};
    std::string sec_websocket_version  {};
    bool        upgrade_websocket      {false};
    bool        connection_upgrade     {false};
    bool        request_complete       {false};   // true if blank line seen
};

// Result of parsing a partial-or-complete HTTP request buffer.
ParsedRequest parse_http_upgrade_request(const std::string& buf);

// Compute `Sec-WebSocket-Accept` per RFC 6455 §4.2.2:
//     base64(SHA1(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
std::string compute_accept_key(const std::string& sec_websocket_key);

// Build a `101 Switching Protocols` response for the given accept key.
// Returns the raw HTTP/1.1 bytes ready for write().
std::string build_101_response(const std::string& accept_key);

// Build a `400 Bad Request` response.  Emit on malformed handshake.
std::string build_400_response(const std::string& reason);

// Build a `503 Service Unavailable` response.  Emit when the relay is
// already serving its single allowed client.
std::string build_503_response();

// Internal helpers (exposed for unit tests).
namespace detail {

// 20-byte SHA1 digest.
std::array<uint8_t, 20> sha1(const uint8_t* data, std::size_t len);

// Base64 (standard alphabet, no URL-safe variants).
std::string base64_encode(const uint8_t* data, std::size_t len);

}  // namespace detail

}  // namespace jihad::bridge::ws
