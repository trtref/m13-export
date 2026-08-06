// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_ws_handshake.cpp — WS handshake + SHA1 + base64 tests.
// @req SR-BRIDGE-WS-001

#include <gtest/gtest.h>

#include <string>

#include "jihad/bridge/ws_handshake.hpp"

namespace ws = jihad::bridge::ws;

// ─────────────────────────────────────────────────────────────────────
// SHA-1 vectors (NIST FIPS-180 + RFC 3174 Appendix A.2).
// ─────────────────────────────────────────────────────────────────────

TEST(Sha1, EmptyStringDigest)
{
    const auto d = ws::detail::sha1(reinterpret_cast<const uint8_t*>(""), 0);
    // SHA-1("") = da39a3ee5e6b4b0d3255bfef95601890afd80709
    static constexpr uint8_t kExp[20] = {
        0xDA,0x39,0xA3,0xEE,0x5E,0x6B,0x4B,0x0D,0x32,0x55,
        0xBF,0xEF,0x95,0x60,0x18,0x90,0xAF,0xD8,0x07,0x09
    };
    for (std::size_t i = 0; i < 20; ++i) EXPECT_EQ(d[i], kExp[i]);
}

TEST(Sha1, AbcDigest)
{
    const std::string s = "abc";
    const auto d = ws::detail::sha1(
        reinterpret_cast<const uint8_t*>(s.data()), s.size());
    static constexpr uint8_t kExp[20] = {
        0xA9,0x99,0x3E,0x36,0x47,0x06,0x81,0x6A,0xBA,0x3E,
        0x25,0x71,0x78,0x50,0xC2,0x6C,0x9C,0xD0,0xD8,0x9D
    };
    for (std::size_t i = 0; i < 20; ++i) EXPECT_EQ(d[i], kExp[i]);
}

TEST(Sha1, LongString)
{
    const std::string s =
        "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const auto d = ws::detail::sha1(
        reinterpret_cast<const uint8_t*>(s.data()), s.size());
    static constexpr uint8_t kExp[20] = {
        0x84,0x98,0x3E,0x44,0x1C,0x3B,0xD2,0x6E,0xBA,0xAE,
        0x4A,0xA1,0xF9,0x51,0x29,0xE5,0xE5,0x46,0x70,0xF1
    };
    for (std::size_t i = 0; i < 20; ++i) EXPECT_EQ(d[i], kExp[i]);
}

// ─────────────────────────────────────────────────────────────────────
// Base64 round trips against well-known fixtures.
// ─────────────────────────────────────────────────────────────────────

TEST(Base64, Empty)
{
    EXPECT_EQ(ws::detail::base64_encode(nullptr, 0), "");
}

TEST(Base64, RfcExamples)
{
    auto enc = [](const std::string& s) {
        return ws::detail::base64_encode(
            reinterpret_cast<const uint8_t*>(s.data()), s.size());
    };
    // RFC 4648 §10 vectors.
    EXPECT_EQ(enc(""),       "");
    EXPECT_EQ(enc("f"),      "Zg==");
    EXPECT_EQ(enc("fo"),     "Zm8=");
    EXPECT_EQ(enc("foo"),    "Zm9v");
    EXPECT_EQ(enc("foob"),   "Zm9vYg==");
    EXPECT_EQ(enc("fooba"),  "Zm9vYmE=");
    EXPECT_EQ(enc("foobar"), "Zm9vYmFy");
}

// ─────────────────────────────────────────────────────────────────────
// RFC 6455 accept-key example (§1.3): the only canonical end-to-end
// fixture defined by the standard.
// ─────────────────────────────────────────────────────────────────────

TEST(WsHandshake, RfcAcceptKeyExample)
{
    // RFC 6455 §1.3:  client key  = "dGhlIHNhbXBsZSBub25jZQ=="
    //                 accept key  = "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    EXPECT_EQ(ws::compute_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
              "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");
}

// ─────────────────────────────────────────────────────────────────────
// HTTP request parsing.
// ─────────────────────────────────────────────────────────────────────

TEST(WsHandshake, ParseGoodUpgradeRequest)
{
    const std::string req =
        "GET / HTTP/1.1\r\n"
        "Host: 127.0.0.1:7400\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n";
    const auto p = ws::parse_http_upgrade_request(req);
    EXPECT_TRUE(p.request_complete);
    EXPECT_TRUE(p.upgrade_websocket);
    EXPECT_TRUE(p.connection_upgrade);
    EXPECT_EQ(p.sec_websocket_key,     "dGhlIHNhbXBsZSBub25jZQ==");
    EXPECT_EQ(p.sec_websocket_version, "13");
}

TEST(WsHandshake, ParseIncompleteRequest)
{
    const std::string req = "GET / HTTP/1.1\r\nHost: x\r\n";
    const auto p = ws::parse_http_upgrade_request(req);
    EXPECT_FALSE(p.request_complete);
}

TEST(WsHandshake, ParseConnectionTokenIsCaseInsensitive)
{
    const std::string req =
        "GET / HTTP/1.1\r\n"
        "Connection: keep-alive, Upgrade\r\n"
        "Upgrade: websocket\r\n"
        "Sec-WebSocket-Key: foo\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n";
    const auto p = ws::parse_http_upgrade_request(req);
    EXPECT_TRUE(p.connection_upgrade);
    EXPECT_TRUE(p.upgrade_websocket);
}

TEST(WsHandshake, ParseRejectsMissingUpgrade)
{
    const std::string req =
        "GET / HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: foo\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n";
    const auto p = ws::parse_http_upgrade_request(req);
    EXPECT_TRUE(p.request_complete);
    EXPECT_FALSE(p.upgrade_websocket);
}

// ─────────────────────────────────────────────────────────────────────
// Response builders contain the canonical headers.
// ─────────────────────────────────────────────────────────────────────

TEST(WsHandshake, Build101ResponseShape)
{
    const auto r = ws::build_101_response("xyz=");
    EXPECT_NE(r.find("HTTP/1.1 101 Switching Protocols"), std::string::npos);
    EXPECT_NE(r.find("Upgrade: websocket"),               std::string::npos);
    EXPECT_NE(r.find("Connection: Upgrade"),              std::string::npos);
    EXPECT_NE(r.find("Sec-WebSocket-Accept: xyz="),       std::string::npos);
    // Must end with a blank line.
    EXPECT_NE(r.find("\r\n\r\n"), std::string::npos);
}

TEST(WsHandshake, Build400ResponseShape)
{
    const auto r = ws::build_400_response("oops");
    EXPECT_NE(r.find("HTTP/1.1 400 Bad Request"), std::string::npos);
    EXPECT_NE(r.find("Content-Length: 4"),         std::string::npos);
    EXPECT_NE(r.find("oops"),                      std::string::npos);
}

TEST(WsHandshake, Build503ResponseShape)
{
    const auto r = ws::build_503_response();
    EXPECT_NE(r.find("HTTP/1.1 503 Service Unavailable"), std::string::npos);
    EXPECT_NE(r.find("Connection: close"),                std::string::npos);
}
