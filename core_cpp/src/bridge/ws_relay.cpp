// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/ws_relay.cpp — POSIX socket listener + WS server
// thread that bridges WS clients to the BridgeDaemon's rings.
// @req SR-BRIDGE-WS-003
//
// CATEGORY: design_only
// (Ground-side WebSocket relay — DAL C, never flies. POSIX-socket server
//  bridging a browser/host sim to bench servos; a missile has no TCP/IP
//  stack, so the goto/continue + std::vector growth here are bench code,
//  exempt from the flight rules (#26/#27). Lives in jihad_core_design;
//  moved out of jihad_core_flight in J-R7.39.6 — bridge-audit H1, Rule #6.)

#include "jihad/common/no_exceptions.hpp"
#include "jihad/bridge/ws_relay.hpp"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#include <chrono>
#include <cstring>
#include <string>
#include <vector>

#include "jihad/bridge/ws_codec.hpp"
#include "jihad/bridge/ws_handshake.hpp"

namespace jihad::bridge {

namespace bv1 = jihad::protocols::bridge::v1;

namespace {

uint64_t wall_us() noexcept {
    using clock = std::chrono::steady_clock;
    static const auto t0 = clock::now();
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(
            clock::now() - t0).count());
}

// Write all `len` bytes of `buf` to `fd`.  Returns false on any short
// write or I/O error (caller treats this as "client gone").
bool write_all(int fd, const uint8_t* buf, std::size_t len) noexcept
{
    std::size_t off = 0;
    while (off < len) {
        const ssize_t n = ::send(fd, buf + off, len - off, MSG_NOSIGNAL);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return false;
        }
        off += static_cast<std::size_t>(n);
    }
    return true;
}

bool write_all(int fd, const std::string& s) noexcept {
    return write_all(fd, reinterpret_cast<const uint8_t*>(s.data()), s.size());
}

}  // namespace

WsRelay::WsRelay(WsRelayConfig cfg, BridgeDaemon& daemon)
    : cfg_(std::move(cfg))
    , daemon_(daemon)
{
}

WsRelay::~WsRelay()
{
    request_stop();
    join();
    if (listen_fd_ >= 0) {
        ::close(listen_fd_);
        listen_fd_ = -1;
    }
}

void WsRelay::start()
{
    bool expected = false;
    if (!started_.compare_exchange_strong(expected, true,
                                          std::memory_order_acq_rel)) {
        return;   // idempotent
    }

    listen_fd_ = ::socket(AF_INET, SOCK_STREAM, 0);
    if (listen_fd_ < 0) {
        started_.store(false, std::memory_order_release);
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            std::string("WsRelay::start: socket() failed: ") + std::strerror(errno)));
    }

    int one = 1;
    ::setsockopt(listen_fd_, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
#ifdef TCP_NODELAY
    ::setsockopt(listen_fd_, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
#endif

    sockaddr_in addr {};
    addr.sin_family = AF_INET;
    addr.sin_port   = htons(cfg_.listen_port);
    if (::inet_pton(AF_INET, cfg_.listen_address.c_str(), &addr.sin_addr) != 1) {
        ::close(listen_fd_);
        listen_fd_ = -1;
        started_.store(false, std::memory_order_release);
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "WsRelay::start: invalid listen_address: " + cfg_.listen_address));
    }

    if (::bind(listen_fd_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        const int e = errno;
        ::close(listen_fd_);
        listen_fd_ = -1;
        started_.store(false, std::memory_order_release);
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            std::string("WsRelay::start: bind(") + cfg_.listen_address + ":"
            + std::to_string(cfg_.listen_port) + ") failed: " + std::strerror(e)));
    }

    // Capture the actually-bound port (useful when listen_port==0 in tests).
    sockaddr_in bound {};
    socklen_t   blen = sizeof(bound);
    if (::getsockname(listen_fd_, reinterpret_cast<sockaddr*>(&bound), &blen) == 0) {
        bound_port_.store(ntohs(bound.sin_port), std::memory_order_release);
    } else {
        bound_port_.store(cfg_.listen_port, std::memory_order_release);
    }

    if (::listen(listen_fd_, cfg_.listen_backlog) < 0) {
        const int e = errno;
        ::close(listen_fd_);
        listen_fd_ = -1;
        started_.store(false, std::memory_order_release);
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            std::string("WsRelay::start: listen() failed: ") + std::strerror(e)));
    }

    running_.store(true, std::memory_order_release);
    accept_thread_ = std::thread([this] { this->accept_loop(); });
}

void WsRelay::request_stop() noexcept
{
    stop_flag_.store(true, std::memory_order_release);
    // Unblock accept() in the worker thread.
    if (listen_fd_ >= 0) {
        ::shutdown(listen_fd_, SHUT_RDWR);
    }
    // Unblock any in-flight recv() in the per-client reader.  A
    // shutdown() makes future reads return 0 (EOF) immediately.  We
    // never close() here — the owning thread cleans the fd up.
    const int active = active_client_fd_.load(std::memory_order_acquire);
    if (active >= 0) {
        ::shutdown(active, SHUT_RDWR);
    }
}

void WsRelay::join()
{
    if (accept_thread_.joinable()) {
        accept_thread_.join();
    }
    if (session_thread_.joinable()) {
        session_thread_.join();
    }
    running_.store(false, std::memory_order_release);
}

WsRelayStats WsRelay::stats() const noexcept
{
    WsRelayStats s;
    s.connected_clients   = connected_clients_.load(std::memory_order_acquire);
    s.frames_in           = frames_in_.load(std::memory_order_acquire);
    s.frames_in_dropped   = frames_in_dropped_.load(std::memory_order_acquire);
    s.frames_out          = frames_out_.load(std::memory_order_acquire);
    s.decode_errors       = decode_errors_.load(std::memory_order_acquire);
    s.bad_handshakes      = bad_handshakes_.load(std::memory_order_acquire);
    s.rejected_concurrent = rejected_concurrent_.load(std::memory_order_acquire);
    s.last_disconnect_us  = last_disconnect_us_.load(std::memory_order_acquire);
    return s;
}

void WsRelay::accept_loop()
{
    while (!stop_flag_.load(std::memory_order_acquire)) {
        sockaddr_in peer {};
        socklen_t   peer_len = sizeof(peer);
        int client_fd = ::accept(
            listen_fd_, reinterpret_cast<sockaddr*>(&peer), &peer_len);
        if (client_fd < 0) {
            if (stop_flag_.load(std::memory_order_acquire)) break;
            if (errno == EINTR || errno == EAGAIN) continue;
            // Listening socket likely shut down for stop; bail out.
            break;
        }

        // Single-client policy: if a client is already connected,
        // reject the new one with HTTP 503 + close.
        if (connected_.load(std::memory_order_acquire)) {
            const std::string resp = ws::build_503_response();
            (void)write_all(client_fd, resp);
            rejected_concurrent_.fetch_add(1, std::memory_order_release);
            ::close(client_fd);
            continue;
        }

        // Join the prior session thread (it is guaranteed done since
        // connected_=false reached us before we got here).
        if (session_thread_.joinable()) session_thread_.join();

        connected_.store(true, std::memory_order_release);
        connected_clients_.fetch_add(1, std::memory_order_release);
        active_client_fd_.store(client_fd, std::memory_order_release);

        // Spawn the session thread so the accept_loop can keep
        // accepting new connections (and reject them with 503 via the
        // connected_ check above).
        session_thread_ = std::thread([this, client_fd]() {
            serve_client(client_fd);
            active_client_fd_.store(-1, std::memory_order_release);
            connected_.store(false, std::memory_order_release);
            last_disconnect_us_.store(wall_us(), std::memory_order_release);
            ::close(client_fd);
        });
    }
}

void WsRelay::serve_client(int client_fd)
{
    // ─── 1. Read HTTP upgrade request (single recv buffer; bounded) ────
    std::string req_buf;
    req_buf.reserve(1024);
    ws::ParsedRequest parsed;
    while (req_buf.size() < 8192u && !stop_flag_.load(std::memory_order_acquire)) {
        char chunk[512];
        const ssize_t n = ::recv(client_fd, chunk, sizeof(chunk), 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return;   // client disconnected before completing handshake
        }
        req_buf.append(chunk, chunk + n);
        parsed = ws::parse_http_upgrade_request(req_buf);
        if (parsed.request_complete) break;
    }
    if (!parsed.request_complete ||
        !parsed.upgrade_websocket ||
        !parsed.connection_upgrade ||
        parsed.sec_websocket_version != "13" ||
        parsed.sec_websocket_key.empty()) {
        const std::string resp = ws::build_400_response(
            "Bad WebSocket upgrade request\n");
        (void)write_all(client_fd, resp);
        bad_handshakes_.fetch_add(1, std::memory_order_release);
        return;
    }

    // ─── 2. Send 101 Switching Protocols. ─────────────────────────────
    const std::string accept_key = ws::compute_accept_key(parsed.sec_websocket_key);
    const std::string resp = ws::build_101_response(accept_key);
    if (!write_all(client_fd, resp)) {
        return;
    }

    // ─── 3. Spawn a writer thread that drains daemon.fb_ring() to WS. ─
    std::atomic<bool> writer_stop {false};
    std::thread writer([&]() {
        while (!writer_stop.load(std::memory_order_acquire) &&
               !stop_flag_.load(std::memory_order_acquire)) {
            bv1::ServoFeedbackFrame fb;
            if (!daemon_.fb_ring().try_pop(fb)) {
                std::this_thread::sleep_for(std::chrono::microseconds(200));
                continue;
            }
            // J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate.
            // Skip the outbound frame when telemetry is suppressed.
            if (telemetry_suppressed_.load(std::memory_order_acquire)) {
                continue;
            }
            uint8_t fb_bytes[bv1::kServoFeedbackBytes];
            if (!bv1::encode(fb, fb_bytes, sizeof(fb_bytes))) {
                continue;   // should not happen — encoder rejects bad frames
            }
            const auto ws_frame =
                ws::encode_binary_to_client(fb_bytes, sizeof(fb_bytes));
            if (!write_all(client_fd, ws_frame.data(), ws_frame.size())) {
                writer_stop.store(true, std::memory_order_release);
                break;
            }
            frames_out_.fetch_add(1, std::memory_order_release);
        }
    });

    // ─── 4. Reader loop: WS frames → cmd_ring. ────────────────────────
    std::vector<uint8_t> read_buf;
    read_buf.reserve(cfg_.recv_buf_bytes * 2);

    while (!stop_flag_.load(std::memory_order_acquire)) {
        std::vector<uint8_t> chunk(cfg_.recv_buf_bytes);
        const ssize_t n = ::recv(
            client_fd, chunk.data(), chunk.size(), 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            break;   // client disconnected
        }
        read_buf.insert(read_buf.end(),
                        chunk.begin(), chunk.begin() + n);

        // Drain as many complete frames as possible.
        for (;;) {
            const auto dec = ws::decode(
                read_buf.data(), read_buf.size(), /*is_from_client=*/true);
            if (!dec.frame.has_value()) {
                if (dec.error == ws::DecodeError::NeedMoreData) break;
                if (dec.error == ws::DecodeError::Fragmented ||
                    dec.error == ws::DecodeError::UnsupportedOp ||
                    dec.error == ws::DecodeError::UnmaskedClient ||
                    dec.error == ws::DecodeError::BadFormat) {
                    const auto close_frame =
                        ws::encode_close_to_client(ws::kCloseProtocolError);
                    (void)write_all(
                        client_fd, close_frame.data(), close_frame.size());
                    writer_stop.store(true, std::memory_order_release);
                    goto done_reading;
                }
                break;
            }

            const auto& f = *dec.frame;
            switch (f.opcode) {
                case ws::Opcode::Binary: {
                    auto cmd = bv1::decode_command(
                        f.payload.data(), f.payload.size());
                    if (cmd.has_value()) {
                        if (!daemon_.cmd_ring().try_push(*cmd)) {
                            frames_in_dropped_.fetch_add(
                                1, std::memory_order_release);
                        }
                        frames_in_.fetch_add(1, std::memory_order_release);
                    } else {
                        decode_errors_.fetch_add(1, std::memory_order_release);
                        const auto close_frame = ws::encode_close_to_client(
                            ws::kCloseUnsupportedData,
                            "bridge_v1 decode failed");
                        (void)write_all(
                            client_fd, close_frame.data(), close_frame.size());
                        writer_stop.store(true, std::memory_order_release);
                        goto done_reading;
                    }
                    break;
                }
                case ws::Opcode::Ping: {
                    const auto pong = ws::encode_pong_to_client(f.payload);
                    if (!write_all(client_fd, pong.data(), pong.size())) {
                        writer_stop.store(true, std::memory_order_release);
                        goto done_reading;
                    }
                    break;
                }
                case ws::Opcode::Close:
                    writer_stop.store(true, std::memory_order_release);
                    goto done_reading;
                case ws::Opcode::Text:
                case ws::Opcode::Pong:
                case ws::Opcode::Continuation:
                    // Text + Pong are silently ignored.
                    break;
            }

            // Drop consumed bytes from the read buffer.
            read_buf.erase(
                read_buf.begin(),
                read_buf.begin() + dec.bytes_consumed);
            if (read_buf.empty()) break;
        }
    }
done_reading:

    // ─── 5. Tear down the writer thread cleanly. ──────────────────────
    writer_stop.store(true, std::memory_order_release);
    if (writer.joinable()) writer.join();
}

}  // namespace jihad::bridge
