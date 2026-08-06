// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/bridge/ws_relay.hpp — Localhost WebSocket
// relay between WASM browser sims and the bridge daemon (J-R4.8.4).
//
// CATEGORY: design_only  (ground-side WS relay — never flies; see the .cpp)
//
// @req SR-BRIDGE-WS-003
//
// Architecture:
//
//   [ WASM sim in browser ]
//          │  ws://127.0.0.1:7400  (binary frames carrying bridge_v1 payloads)
//          ▼
//   ┌─────────────────────────────┐
//   │      WsRelay                │
//   │  ┌─── accept thread ────┐   │   Performs RFC 6455 handshake.
//   │  │                      │   │   At most one active client.
//   │  └──────────────────────┘   │
//   │  ┌─── reader thread ────┐   │   Reads WS frames, decodes them
//   │  │  ws → cmd_ring       │   │   to ServoCommandFrames, and
//   │  └──────────────────────┘   │   pushes into daemon.cmd_ring().
//   │  ┌─── writer thread ────┐   │   Polls daemon.fb_ring(), encodes
//   │  │  fb_ring → ws        │   │   ServoFeedbackFrames as WS
//   │  └──────────────────────┘   │   binary frames, writes to client.
//   └─────────────────────────────┘
//          │
//          ▼
//   [ BridgeDaemon (J-R4.8.2) ]
//
// Watchdog interaction:  if the client disconnects, the reader thread
// exits and stops pushing to cmd_ring → R4.8.3 watchdog trips within
// `WatchdogConfig::timeout` (default 100 ms) → daemon writes neutral
// to the HAL.  The relay does NOT need to talk to the watchdog
// directly — disconnection alone is the trip signal.
//
// Single-client policy: the relay accepts at most one active client.
// Subsequent connect attempts during a session receive HTTP 503 in the
// handshake response and the socket is closed.  This matches the bench
// use case (one WASM sim per daemon) and avoids the broadcast latency
// + ordering complexity of multi-client.

#pragma once

#include <atomic>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>

#include "protocols/bridge_v1.hpp"   // -I<repo>/embedded (CMake + canary)
#include "bridge_daemon.hpp"

namespace jihad::bridge {

struct WsRelayConfig {
    // Listen address.  "127.0.0.1" by default — the relay is local-only.
    // Use "0.0.0.0" to expose on all interfaces (lab debugging only).
    std::string listen_address {"127.0.0.1"};
    uint16_t    listen_port    {7400};

    // Accept backlog passed to listen(2).  Single-client policy means
    // the queue depth is small; 4 leaves room for a transient close +
    // immediate reconnect race.
    int         listen_backlog {4};

    // Receive buffer size for client → server reads.  bridge_v1
    // ServoCommandFrame is 72 bytes + a small WS header; 1 KiB is
    // generous and lets us ingest a few frames per recv() call.
    std::size_t recv_buf_bytes {1024};
};

struct WsRelayStats {
    uint64_t connected_clients   {0};   // 0 or 1 today
    uint64_t frames_in           {0};   // WS binary frames decoded
    uint64_t frames_in_dropped   {0};   // cmd_ring full
    uint64_t frames_out          {0};   // WS binary frames written
    uint64_t decode_errors       {0};   // bridge_v1 decode failed
    uint64_t bad_handshakes      {0};   // 400-response sent
    uint64_t rejected_concurrent {0};   // 503 sent (already serving)
    uint64_t last_disconnect_us  {0};   // wall_us, 0 until first disconnect
};

class WsRelay {
public:
    WsRelay(WsRelayConfig cfg, BridgeDaemon& daemon);
    ~WsRelay();

    WsRelay(const WsRelay&)            = delete;
    WsRelay& operator=(const WsRelay&) = delete;
    WsRelay(WsRelay&&)                 = delete;
    WsRelay& operator=(WsRelay&&)      = delete;

    // Open the listening socket and start the accept thread.
    // Idempotent; second call is a no-op.  Throws std::runtime_error
    // if bind/listen fail (port in use, permission denied, etc.).
    void start();

    // Async-signal-safe stop request.  Atomic flag + shutdown() the
    // listening socket so the accept() in the worker unblocks.
    void request_stop() noexcept;

    // Block until accept thread + active reader/writer threads exit.
    void join();

    bool running() const noexcept {
        return running_.load(std::memory_order_acquire);
    }

    // Lock-free stats snapshot.
    WsRelayStats stats() const noexcept;

    // True if a client is currently connected (had its handshake
    // accepted and the reader/writer threads are active).  Lock-free.
    bool client_connected() const noexcept {
        return connected_.load(std::memory_order_acquire);
    }

    // Listen address actually bound (after start()).  If the requested
    // port was 0 (ephemeral), the OS-assigned port is reflected here
    // — the WS relay's tests use this to get a free port.
    uint16_t bound_port() const noexcept {
        return bound_port_.load(std::memory_order_acquire);
    }

    // J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss gate.
    // When true, the writer thread skips outbound feedback frames
    // (simulates ground-link downlink loss). Set from the Python side
    // via the pybind binding when CommsFaultManager.is_telemetry_down(t)
    // is true and the channel includes Ws.
    void set_telemetry_suppressed(bool v) noexcept {
        telemetry_suppressed_.store(v, std::memory_order_release);
    }
    bool telemetry_suppressed() const noexcept {
        return telemetry_suppressed_.load(std::memory_order_acquire);
    }

private:
    void accept_loop();
    void serve_client(int client_fd);

    WsRelayConfig    cfg_;
    BridgeDaemon&    daemon_;

    int              listen_fd_       {-1};
    std::thread      accept_thread_;
    // Session thread runs serve_client() for the active client so the
    // accept_loop is free to keep accepting new connections (and reject
    // the second one with 503).  At most one session thread is alive
    // at any time; we join the prior session before spawning a new one.
    std::thread      session_thread_;
    std::atomic<bool> stop_flag_      {false};
    std::atomic<bool> running_        {false};
    std::atomic<bool> started_        {false};
    std::atomic<bool> connected_      {false};
    std::atomic<uint16_t> bound_port_ {0};
    // Active client socket so request_stop() can shutdown() it and
    // unblock the reader's recv() from any thread.  -1 when no client
    // is currently being served.
    std::atomic<int>  active_client_fd_ {-1};

    // J-FAULT.7.3.WIDER-SWEEP — F.3 telemetry_loss suppression flag.
    // When true, the writer thread skips outbound feedback frames.
    std::atomic<bool> telemetry_suppressed_ {false};

    // Stats — written from the relay threads, read from any thread.
    alignas(kCacheLineBytes) std::atomic<uint64_t> connected_clients_   {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> frames_in_           {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> frames_in_dropped_   {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> frames_out_          {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> decode_errors_       {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> bad_handshakes_      {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> rejected_concurrent_ {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> last_disconnect_us_  {0};
};

}  // namespace jihad::bridge
