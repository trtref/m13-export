// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_ws_relay.cpp — Integration tests: TCP client →
// WS handshake → bridge_v1 frame → daemon HAL → feedback → client.
// @req SR-BRIDGE-WS-003

#include <gtest/gtest.h>

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <chrono>
#include <cstring>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include "jihad/bridge/bridge_daemon.hpp"
#include "jihad/bridge/mock_servo_hal.hpp"
#include "jihad/bridge/ws_codec.hpp"
#include "jihad/bridge/ws_handshake.hpp"
#include "jihad/bridge/ws_relay.hpp"

namespace bridge = jihad::bridge;
namespace ws     = jihad::bridge::ws;
namespace bv1    = jihad::protocols::bridge::v1;

namespace {

// Connect a TCP client to 127.0.0.1:port. Returns the socket fd or -1.
int tcp_connect_local(uint16_t port) {
    int fd = ::socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port   = htons(port);
    ::inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
    if (::connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        ::close(fd);
        return -1;
    }
    return fd;
}

bool send_all(int fd, const void* buf, std::size_t len) {
    const auto* p = static_cast<const uint8_t*>(buf);
    std::size_t off = 0;
    while (off < len) {
        const ssize_t n = ::send(fd, p + off, len - off, 0);
        if (n <= 0) return false;
        off += static_cast<std::size_t>(n);
    }
    return true;
}

// Read up to `len` bytes (blocking).  Returns -1 on error, 0 on EOF,
// positive count on success.
ssize_t read_some(int fd, void* buf, std::size_t len) {
    return ::recv(fd, buf, len, 0);
}

// Read until the HTTP response ends with "\r\n\r\n".  Bounded.
std::string read_http_response(int fd) {
    std::string out;
    char        chunk[256];
    while (out.size() < 4096u) {
        const ssize_t n = read_some(fd, chunk, sizeof(chunk));
        if (n <= 0) break;
        out.append(chunk, chunk + n);
        if (out.find("\r\n\r\n") != std::string::npos) break;
    }
    return out;
}

// Build a masked client → server binary frame.
std::vector<uint8_t> build_client_binary(const std::vector<uint8_t>& payload,
                                          uint8_t mask[4]) {
    std::vector<uint8_t> out;
    out.push_back(0x82u);
    if (payload.size() <= 125u) {
        out.push_back(static_cast<uint8_t>(0x80u | payload.size()));
    } else {
        out.push_back(static_cast<uint8_t>(0x80u | 126u));
        out.push_back(static_cast<uint8_t>((payload.size() >> 8) & 0xFFu));
        out.push_back(static_cast<uint8_t>(payload.size() & 0xFFu));
    }
    out.insert(out.end(), mask, mask + 4);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        out.push_back(static_cast<uint8_t>(payload[i] ^ mask[i & 0x3u]));
    }
    return out;
}

// Encode a ServoCommandFrame and wrap it in a WS client frame.
std::vector<uint8_t> ws_wrap_command(const bv1::ServoCommandFrame& cmd) {
    uint8_t bytes[bv1::kServoCommandBytes];
    if (!bv1::encode(cmd, bytes, sizeof(bytes))) {
        return {};
    }
    std::vector<uint8_t> payload(bytes, bytes + sizeof(bytes));
    uint8_t mask[4] = {0xA1, 0xB2, 0xC3, 0xD4};
    return build_client_binary(payload, mask);
}

// Wait for `pred()` to become true, polling at 1 ms.  Fails the test
// if `timeout_ms` elapses first.
template <typename Pred>
bool wait_for(Pred pred, int timeout_ms) {
    using clock = std::chrono::steady_clock;
    const auto deadline = clock::now() + std::chrono::milliseconds(timeout_ms);
    while (clock::now() < deadline) {
        if (pred()) return true;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return pred();
}

bridge::BridgeDaemonConfig make_daemon_cfg() {
    bridge::BridgeDaemonConfig cfg;
    cfg.tick_period      = std::chrono::microseconds(500);
    // Very long watchdog timeout so the relay tests don't trip while
    // the test client is busy doing the handshake.
    cfg.watchdog.timeout = std::chrono::seconds(60);
    return cfg;
}

bridge::WsRelayConfig make_relay_cfg(uint16_t port = 0) {
    bridge::WsRelayConfig rcfg;
    rcfg.listen_address = "127.0.0.1";
    rcfg.listen_port    = port;     // 0 = let OS pick free port
    return rcfg;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Lifecycle.
// ─────────────────────────────────────────────────────────────────────

TEST(WsRelay, StartBindsEphemeralPort)
{
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(make_daemon_cfg(), std::move(hal));

    bridge::WsRelay relay(make_relay_cfg(0), d);
    relay.start();
    EXPECT_TRUE(relay.running());
    EXPECT_GT(relay.bound_port(), 0u);

    relay.request_stop();
    relay.join();
    EXPECT_FALSE(relay.running());
}

TEST(WsRelay, RejectsBadHandshakeWith400)
{
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(make_daemon_cfg(), std::move(hal));
    bridge::WsRelay relay(make_relay_cfg(0), d);
    relay.start();

    int fd = tcp_connect_local(relay.bound_port());
    ASSERT_GT(fd, -1);

    // Missing Upgrade header → 400.
    const std::string bad_req =
        "GET / HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Connection: keep-alive\r\n"
        "\r\n";
    ASSERT_TRUE(send_all(fd, bad_req.data(), bad_req.size()));

    const auto resp = read_http_response(fd);
    EXPECT_NE(resp.find("400 Bad Request"), std::string::npos);
    ::close(fd);

    EXPECT_TRUE(wait_for([&] { return relay.stats().bad_handshakes >= 1u; }, 1000));

    relay.request_stop();
    relay.join();
}

// ─────────────────────────────────────────────────────────────────────
// Round-trip: client → handshake → command → daemon → feedback → client.
// ─────────────────────────────────────────────────────────────────────

TEST(WsRelay, RoundTripCommandToFeedback)
{
    auto hal_owned = std::make_unique<bridge::MockServoHal>();
    auto* hal_raw  = hal_owned.get();
    bridge::BridgeDaemon d(make_daemon_cfg(), std::move(hal_owned));
    d.start();

    bridge::WsRelay relay(make_relay_cfg(0), d);
    relay.start();

    int fd = tcp_connect_local(relay.bound_port());
    ASSERT_GT(fd, -1);

    // Send the canonical RFC 6455 example handshake.
    const std::string req =
        "GET / HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n";
    ASSERT_TRUE(send_all(fd, req.data(), req.size()));

    const auto resp = read_http_response(fd);
    EXPECT_NE(resp.find("101 Switching Protocols"),       std::string::npos);
    EXPECT_NE(resp.find("Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo="),
              std::string::npos);

    // Send a ServoCommandFrame wrapped in a masked WS binary frame.
    bv1::ServoCommandFrame cmd;
    cmd.schema_version = bv1::kSchemaVersion;
    cmd.seq            = 4242;
    cmd.sim_time_us    = 1000;
    cmd.wall_time_us   = 1000;
    cmd.mode           = bv1::ControlMode::Auto;
    cmd.watchdog_ms    = 100;
    cmd.fin_rad        = {0.10, -0.20, 0.30, -0.40};

    const auto wire = ws_wrap_command(cmd);
    ASSERT_FALSE(wire.empty());
    ASSERT_TRUE(send_all(fd, wire.data(), wire.size()));

    // Wait for the daemon's HAL to record the command.
    EXPECT_TRUE(wait_for(
        [&] { return hal_raw->command_count() >= 1u; }, 2000));

    auto log = hal_raw->snapshot_command_log();
    ASSERT_GE(log.size(), 1u);
    EXPECT_EQ(log[0].seq, 4242u);
    EXPECT_DOUBLE_EQ(log[0].fin_rad[0],  0.10);
    EXPECT_DOUBLE_EQ(log[0].fin_rad[1], -0.20);
    EXPECT_DOUBLE_EQ(log[0].fin_rad[2],  0.30);
    EXPECT_DOUBLE_EQ(log[0].fin_rad[3], -0.40);

    // Stats should reflect the inbound frame.
    EXPECT_TRUE(wait_for(
        [&] { return relay.stats().frames_in >= 1u; }, 1000));

    // Read a feedback frame back from the relay (server → client).
    // It is unmasked (server frames per RFC).  Up to 2+128 bytes.
    std::vector<uint8_t> rx(256);
    int total = 0;
    {
        using clock = std::chrono::steady_clock;
        const auto deadline = clock::now() + std::chrono::milliseconds(2000);
        while (clock::now() < deadline) {
            const ssize_t n = read_some(fd, rx.data() + total, rx.size() - total);
            if (n <= 0) break;
            total += static_cast<int>(n);
            if (total >= 4 + bv1::kServoFeedbackBytes) break;
        }
    }
    EXPECT_GE(total, 4 + static_cast<int>(bv1::kServoFeedbackBytes));

    auto dec = ws::decode(rx.data(), static_cast<std::size_t>(total),
                          /*is_from_client=*/false);
    ASSERT_TRUE(dec.frame.has_value());
    EXPECT_EQ(dec.frame->opcode, ws::Opcode::Binary);
    ASSERT_EQ(dec.frame->payload.size(), bv1::kServoFeedbackBytes);

    // Decode the bridge_v1 feedback and check it matches the command.
    auto fb = bv1::decode_feedback(dec.frame->payload.data(),
                                   dec.frame->payload.size());
    ASSERT_TRUE(fb.has_value());
    EXPECT_EQ(fb->seq, 4242u);
    // MockServoHal default lag_factor=0 → fin_meas equals commanded.
    EXPECT_DOUBLE_EQ(fb->fin_meas_rad[0],  0.10);
    EXPECT_DOUBLE_EQ(fb->fin_meas_rad[3], -0.40);

    EXPECT_TRUE(wait_for(
        [&] { return relay.stats().frames_out >= 1u; }, 1000));

    ::close(fd);
    relay.request_stop();
    relay.join();
    d.request_stop();
    d.join();
}

// ─────────────────────────────────────────────────────────────────────
// Single-client policy — a second connection during an active session
// receives 503.
// ─────────────────────────────────────────────────────────────────────

TEST(WsRelay, RejectsSecondConcurrentClient)
{
    auto hal = std::make_unique<bridge::MockServoHal>();
    bridge::BridgeDaemon d(make_daemon_cfg(), std::move(hal));
    bridge::WsRelay relay(make_relay_cfg(0), d);
    relay.start();

    // Open client 1 and complete the handshake.
    int fd1 = tcp_connect_local(relay.bound_port());
    ASSERT_GT(fd1, -1);
    const std::string req1 =
        "GET / HTTP/1.1\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n";
    ASSERT_TRUE(send_all(fd1, req1.data(), req1.size()));
    const auto resp1 = read_http_response(fd1);
    EXPECT_NE(resp1.find("101 Switching Protocols"), std::string::npos);

    EXPECT_TRUE(wait_for(
        [&] { return relay.client_connected(); }, 1000));

    // Client 2 attempts to connect — must be rejected with 503.
    int fd2 = tcp_connect_local(relay.bound_port());
    ASSERT_GT(fd2, -1);
    ASSERT_TRUE(send_all(fd2, req1.data(), req1.size()));
    const auto resp2 = read_http_response(fd2);
    EXPECT_NE(resp2.find("503 Service Unavailable"), std::string::npos);
    ::close(fd2);

    EXPECT_TRUE(wait_for(
        [&] { return relay.stats().rejected_concurrent >= 1u; }, 1000));

    ::close(fd1);
    relay.request_stop();
    relay.join();
}
