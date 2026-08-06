// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// embedded/fc_stub/cli/fc_stub_cli.cpp — Minimal CLI driver for the
// host-side stub Flight Computer.
//
// Purpose
// -------
// Used by Python parity tests to drive the stub from outside the C++
// process boundary. Emits one JSON object per ack frame on stdout, one
// per line. The Python ground CommandVerifier consumes those lines
// and drives its state machine — proving that the C++ wire shape
// matches the Python ground contract.
//
// Usage
// -----
//   fc_stub_cli <seq_id> [--nack <reason>] [--exec-fail <reason>]
//
// Output (one JSON object per line)
// ---------------------------------
//   {"seq_id":42,"kind":"ack","timestamp_ns":1700000000020000000,"reason":""}
//   {"seq_id":42,"kind":"exec_start","timestamp_ns":...,"reason":""}
//   {"seq_id":42,"kind":"exec_done","timestamp_ns":...,"reason":""}
//
// @req SR-CMD-008

#include "jihad/fc_stub/command_ack_emitter.hpp"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

using namespace jihad::fc_stub;

namespace {

const char* kind_to_str(AckKind k) {
    switch (k) {
        case AckKind::Ack:       return "ack";
        case AckKind::Nack:      return "nack";
        case AckKind::ExecStart: return "exec_start";
        case AckKind::ExecDone:  return "exec_done";
        case AckKind::ExecFail:  return "exec_fail";
    }
    return "unknown";
}

void print_frame(const CommandAckFrame& f) {
    // Manual JSON to keep the CLI dependency-free.
    std::string reason_escaped;
    reason_escaped.reserve(f.reason.size());
    for (char c : f.reason) {
        if (c == '"' || c == '\\') reason_escaped.push_back('\\');
        reason_escaped.push_back(c);
    }
    std::fprintf(stdout,
                 "{\"seq_id\":%llu,\"kind\":\"%s\",\"timestamp_ns\":%lld,"
                 "\"reason\":\"%s\"}\n",
                 static_cast<unsigned long long>(f.seq_id),
                 kind_to_str(f.kind),
                 static_cast<long long>(f.timestamp_ns),
                 reason_escaped.c_str());
}

class StdoutSink final : public TransportSink {
   public:
    void send(const CommandAckFrame& frame) override { print_frame(frame); }
};

void usage(const char* argv0) {
    std::fprintf(stderr,
                 "usage: %s <seq_id> [--nack <reason>] [--exec-fail <reason>]\n",
                 argv0);
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        usage(argv[0]);
        return 2;
    }

    std::uint64_t seq_id = 0;
    try {
        seq_id = std::stoull(argv[1]);
    } catch (...) {
        std::fprintf(stderr, "invalid seq_id: %s\n", argv[1]);
        return 2;
    }

    FcStubConfig cfg;
    for (int i = 2; i < argc; ++i) {
        const char* arg = argv[i];
        if (std::strcmp(arg, "--nack") == 0 && i + 1 < argc) {
            cfg.next_nack_reason = std::string(argv[++i]);
        } else if (std::strcmp(arg, "--exec-fail") == 0 && i + 1 < argc) {
            cfg.next_exec_fail_reason = std::string(argv[++i]);
        } else {
            usage(argv[0]);
            return 2;
        }
    }

    auto sink = std::make_shared<StdoutSink>();
    FcStubAckEmitter emitter(sink, cfg);

    const auto now = std::chrono::system_clock::now().time_since_epoch();
    const std::int64_t now_ns =
        std::chrono::duration_cast<std::chrono::nanoseconds>(now).count();

    std::size_t emitted = emitter.process(seq_id, now_ns);
    std::fflush(stdout);
    return emitted == 0 ? 1 : 0;
}
