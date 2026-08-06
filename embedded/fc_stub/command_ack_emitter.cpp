// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// embedded/fc_stub/command_ack_emitter.cpp — implementation of the
// host-side stub Flight Computer.
//
// @req SR-CMD-008 (R5.12 — DAL B; the real FC firmware will be DAL A
// but is gated on Rule #2 hardware-first board pick).

#include "jihad/fc_stub/command_ack_emitter.hpp"

#include <utility>

namespace jihad::fc_stub {

// ---------------------------------------------------------------------------
// MemoryTransportSink
// ---------------------------------------------------------------------------
void MemoryTransportSink::send(const CommandAckFrame& frame) {
    std::lock_guard<std::mutex> lk(mu_);
    q_.push_back(frame);
}

std::optional<CommandAckFrame> MemoryTransportSink::pop() {
    std::lock_guard<std::mutex> lk(mu_);
    if (q_.empty()) {
        return std::nullopt;
    }
    auto front = q_.front();
    q_.pop_front();
    return front;
}

std::size_t MemoryTransportSink::size() const {
    std::lock_guard<std::mutex> lk(mu_);
    return q_.size();
}

// ---------------------------------------------------------------------------
// FcStubAckEmitter
// ---------------------------------------------------------------------------
FcStubAckEmitter::FcStubAckEmitter(std::shared_ptr<TransportSink> sink,
                                       FcStubConfig cfg)
    : sink_(std::move(sink)), cfg_(std::move(cfg)) {}

std::size_t FcStubAckEmitter::process(std::uint64_t seq_id,
                                            std::int64_t host_clock_ns) {
    std::size_t emitted = 0;

    // ── 1. NACK injection (one-shot) — emit and bail. ────────────────────
    if (cfg_.next_nack_reason.has_value()) {
        CommandAckFrame f;
        f.seq_id = seq_id;
        f.kind = AckKind::Nack;
        f.timestamp_ns = host_clock_ns + cfg_.ack_latency.count();
        f.reason = *cfg_.next_nack_reason;
        sink_->send(f);
        ++emitted;
        ++frames_emitted_;
        cfg_.next_nack_reason.reset();
        return emitted;
    }

    // ── 2. Happy path Ack. ────────────────────────────────────────────────
    {
        CommandAckFrame f;
        f.seq_id = seq_id;
        f.kind = AckKind::Ack;
        f.timestamp_ns = host_clock_ns + cfg_.ack_latency.count();
        sink_->send(f);
        ++emitted;
    }

    // ── 3. ExecStart. ─────────────────────────────────────────────────────
    {
        CommandAckFrame f;
        f.seq_id = seq_id;
        f.kind = AckKind::ExecStart;
        f.timestamp_ns = host_clock_ns + cfg_.ack_latency.count()
                          + cfg_.exec_start_latency.count();
        sink_->send(f);
        ++emitted;
    }

    // ── 4. ExecFail injection (one-shot) — terminal failure. ─────────────
    if (cfg_.next_exec_fail_reason.has_value()) {
        CommandAckFrame f;
        f.seq_id = seq_id;
        f.kind = AckKind::ExecFail;
        f.timestamp_ns = host_clock_ns + cfg_.ack_latency.count()
                          + cfg_.exec_start_latency.count()
                          + cfg_.exec_done_latency.count();
        f.reason = *cfg_.next_exec_fail_reason;
        sink_->send(f);
        ++emitted;
        frames_emitted_ += emitted;
        cfg_.next_exec_fail_reason.reset();
        return emitted;
    }

    // ── 5. ExecDone (happy path terminal). ────────────────────────────────
    {
        CommandAckFrame f;
        f.seq_id = seq_id;
        f.kind = AckKind::ExecDone;
        f.timestamp_ns = host_clock_ns + cfg_.ack_latency.count()
                          + cfg_.exec_start_latency.count()
                          + cfg_.exec_done_latency.count();
        sink_->send(f);
        ++emitted;
    }

    frames_emitted_ += emitted;
    return emitted;
}

}  // namespace jihad::fc_stub
