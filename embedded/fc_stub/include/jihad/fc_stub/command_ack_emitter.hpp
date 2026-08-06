// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// embedded/fc_stub/include/jihad/fc_stub/command_ack_emitter.hpp
// — Host-side stub Flight Computer (J-R5.12.12).
//
// Purpose
// -------
// The ground server's `CommandVerifier` (R5.12) needs a counterparty
// that emits the **ack / exec_start / exec_done** frames the real
// Flight Computer firmware will eventually produce. Until the FC
// firmware lands (gated on the Rule #2 hardware-first board pick),
// we ship a **host-runnable C++ stub** that:
//
//   1. Receives a command (`{seq_id, payload}` from the in-memory
//      transport).
//   2. Optionally schedules failure injection (NACK / REJECT) at the
//      ack stage.
//   3. Emits `Ack`, `ExecStart`, `ExecDone` frames over a pluggable
//      `TransportSink` with configurable per-stage latency.
//
// This is **NOT flight code** — it is host-only, has no FC-specific
// includes, builds against the standard library only, and is wrapped
// in `embedded/fc_stub/` (not `embedded/firmware/` or any board's
// `firmware/` directory) so a flight-firmware build cannot
// accidentally link it in.
//
// Wiring
// ------
//
//   Ground CommandVerifier ─┐                 ┌─ FcStubAckEmitter
//                           │                 │       │
//                           ▼  Command frame  │       ▼
//                       TransportSink ────────┘   emits Ack frames
//                       (in-memory queue,
//                        UART loopback,
//                        CAN socket adapter)
//
// The `TransportSink` interface is the only contact surface. A future
// CAN/UART/Foxglove adapter can be slotted in without touching this
// header.
//
// @req SR-CMD-008 (R5.12 FC stub — DAL B; the real FC firmware will
// be DAL A but is gated on Rule #2 hardware-first board pick).

#pragma once

#include <chrono>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace jihad::fc_stub {

// ---------------------------------------------------------------------------
// Frame types — minimal CCSDS PUS-1 inspired wire shape. The real FC
// will emit a binary CAN/UART frame; the stub emits the same fields
// as a `CommandAckFrame` C++ struct (the serializer is the transport
// adapter's job).
// ---------------------------------------------------------------------------
enum class AckKind : int {
    Ack       = 1,  // FC received + parsed + safety-checked
    Nack      = 2,  // FC rejected at receipt (with reason)
    ExecStart = 3,  // FC started executing
    ExecDone  = 4,  // FC finished successfully
    ExecFail  = 5,  // FC executed but failed mid-stream
};

struct CommandAckFrame {
    std::uint64_t seq_id = 0;
    AckKind kind = AckKind::Ack;
    std::int64_t timestamp_ns = 0;   // FC monotonic clock at emission
    std::string reason;              // populated on Nack / ExecFail
};

// ---------------------------------------------------------------------------
// TransportSink — the only surface between the stub and the ground
// server. A real adapter wraps a serial port / CAN socket; the unit
// tests wire a `Deque<CommandAckFrame>`-backed sink.
// ---------------------------------------------------------------------------
class TransportSink {
   public:
    virtual ~TransportSink() = default;
    virtual void send(const CommandAckFrame& frame) = 0;
};

// Default in-memory transport — thread-safe FIFO. Useful for tests.
class MemoryTransportSink final : public TransportSink {
   public:
    void send(const CommandAckFrame& frame) override;

    // Pop the oldest frame, or std::nullopt if empty.
    std::optional<CommandAckFrame> pop();

    // Peek count without consuming.
    std::size_t size() const;

   private:
    mutable std::mutex mu_;
    std::deque<CommandAckFrame> q_;
};

// ---------------------------------------------------------------------------
// Stub config — drives latency + fault injection.
// ---------------------------------------------------------------------------
struct FcStubConfig {
    // Per-stage latency on the host clock (used directly as the
    // `timestamp_ns` advance — we do NOT actually sleep in the
    // synchronous path, so tests stay fast).
    std::chrono::nanoseconds ack_latency       = std::chrono::milliseconds(20);
    std::chrono::nanoseconds exec_start_latency = std::chrono::milliseconds(50);
    std::chrono::nanoseconds exec_done_latency  = std::chrono::milliseconds(200);

    // Fault injection — when set, the emitter emits a Nack (with the
    // given reason) instead of Ack on the next command, then clears
    // the latch (one-shot). Tests use this to drive the ground
    // verifier's NACK transition.
    std::optional<std::string> next_nack_reason;
    std::optional<std::string> next_exec_fail_reason;
};

// ---------------------------------------------------------------------------
// FcStubAckEmitter — single-instance command processor.
//
// Thread-safety: `process()` is not thread-safe; callers must serialize
// (in real life the FC has a single command-processing task).
// ---------------------------------------------------------------------------
class FcStubAckEmitter {
   public:
    explicit FcStubAckEmitter(std::shared_ptr<TransportSink> sink,
                              FcStubConfig cfg = {});

    // Process a single command: emit the configured frames into the
    // transport. The `host_clock_ns` parameter is the host monotonic
    // clock at command receipt; the stub advances it by the
    // per-stage latency and stamps each emitted frame accordingly.
    //
    // Returns the number of frames emitted (3 on happy path; 1 on
    // NACK injection; 2 on ExecFail injection).
    std::size_t process(std::uint64_t seq_id, std::int64_t host_clock_ns);

    // Mutable config — tests use this to inject faults between commands.
    FcStubConfig& config() noexcept { return cfg_; }
    const FcStubConfig& config() const noexcept { return cfg_; }

    // Count of frames emitted across the stub's lifetime.
    std::size_t frames_emitted() const noexcept { return frames_emitted_; }

   private:
    std::shared_ptr<TransportSink> sink_;
    FcStubConfig cfg_;
    std::size_t frames_emitted_ = 0;
};

}  // namespace jihad::fc_stub
