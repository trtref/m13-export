/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/command/command_verifier.hpp — 5-Stage Command Verification
// (R5.12; Yamcs Command Verification CCSDS PUS Service-1).
//
// The problem
// -----------
// `approvals.py` records a *binary* approve/reject — not whether the
// command actually reached the Flight Computer, was acknowledged,
// executed, or completed.
//
// DAL-A scenario: operator presses "burn" → UI shows "burning" →
// reality: radio link dropped → FC never received → ground state
// disagrees with flight state.  Recipe for catastrophe.
//
// The state machine
// -----------------
//
//   LOADED ─→ UPLINKED ─→ ACKED_BY_FC ─→ EXECUTING ─→ COMPLETED
//      │           │             │             │             │
//      ▼           ▼             ▼             ▼             ▼
//    audit     TIMEOUT      NACK_BY_FC     REJECTED       FAILED
//                  │             │             │             │
//                  ▼             ▼             ▼             ▼
//               (audit row)  (with reason)  (with reason)  (with telem)
//
// Forward transitions are ENFORCED — the verifier rejects any attempt
// to skip a stage.  The 5 stages are atomic; transitions between
// them must produce audit rows (Ed25519-signed, hash-chained — handled
// by the caller via the `notify` callback).
//
// Why this lives in core_cpp
// --------------------------
// Pure C++ with **no Eigen, no allocations** in the hot path → fits in
// FC firmware and ground server identically.  The audit-chain
// integration is the *caller's* problem — the verifier just produces
// `CommandTransitionEvent` objects.
//
// @req SR-CMD-001..007 (R5.12 — DAL-A)

#pragma once

#include <chrono>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>

namespace jihad::command {

// ---------------------------------------------------------------------------
// Stages and terminal states.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CommandStage requires:
//   - command_verifier.cpp transition matrix + is_terminal_failure() branch
//   - test_command_verifier.cpp + uplink/ACK state machine
//   - DAL B reviewer pass (drives command lifecycle — uplink to execution)
//   - audit-log stable values (positive = nominal stage, negative = failure);
//     renumber = breaking change
// Rationale: 9 values cover the nominal command lifecycle (Loaded → Uplinked
// → AckedByFc → Executing → Completed) plus 4 terminal failure states
// (Timeout / Nack / Rejected / Failed). Negative IDs distinguish failure
// from nominal — convention is load-bearing. A new value = new lifecycle
// stage or failure mode.
enum class CommandStage : int {
    Loaded      = 0,
    Uplinked    = 1,
    AckedByFc   = 2,
    Executing   = 3,
    Completed   = 4,

    // Terminal failure states (any stage can transition to one of these).
    Timeout     = -1,    // expected ack/exec did not arrive within timeout
    Nack        = -2,    // FC explicitly NACKed
    Rejected    = -3,    // FC rejected (e.g., safety check failed)
    Failed      = -4,    // execution started but failed mid-stream
};

// Whether a stage is one of the terminal failure states.
inline bool is_terminal_failure(CommandStage s) noexcept {
    return s == CommandStage::Timeout || s == CommandStage::Nack ||
            s == CommandStage::Rejected || s == CommandStage::Failed;
}

// Whether a stage is the success terminal.
inline bool is_terminal_success(CommandStage s) noexcept {
    return s == CommandStage::Completed;
}

inline bool is_terminal(CommandStage s) noexcept {
    return is_terminal_failure(s) || is_terminal_success(s);
}

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class CommandVerifierError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Transition event — emitted whenever the stage changes.
// The caller is expected to forward this to the audit chain.
// ---------------------------------------------------------------------------
struct CommandTransitionEvent {
    std::uint64_t seq_id = 0;          // unique command id
    CommandStage from_stage = CommandStage::Loaded;
    CommandStage to_stage   = CommandStage::Loaded;
    std::int64_t timestamp_ns = 0;    // monotonic clock
    std::optional<std::string> reason; // populated on failure transitions
};

// ---------------------------------------------------------------------------
// Per-command timing thresholds (ms).  These are project operational
// defaults; PUS/Yamcs define configurable verification windows, not these
// three numeric values.
// ---------------------------------------------------------------------------
struct CommandTimeouts {
    std::int64_t uplink_to_ack_ms     = 500;   // Uplinked → AckedByFc
    std::int64_t ack_to_executing_ms  = 1000;  // AckedByFc → Executing
    std::int64_t executing_to_done_ms = 30000; // Executing → Completed
};

// ---------------------------------------------------------------------------
// Per-command instance.
// ---------------------------------------------------------------------------
class CommandVerifier {
   public:
    explicit CommandVerifier(std::uint64_t seq_id,
                                CommandTimeouts timeouts = {});

    // Stage of the command right now.
    CommandStage stage() const noexcept { return stage_; }
    std::uint64_t seq_id() const noexcept { return seq_id_; }
    const CommandTimeouts& timeouts() const noexcept { return timeouts_; }

    // Last transition event (most recent).  Empty initially.
    const std::optional<CommandTransitionEvent>& last_event() const noexcept {
        return last_event_;
    }

    // Monotonic clock at last stage transition (ns).
    std::int64_t last_transition_ns() const noexcept {
        return last_transition_ns_;
    }

    // Forward transitions — each enforces "no skipping".  Each returns
    // a `CommandTransitionEvent` describing the change; the caller is
    // expected to audit it.  Throws `CommandVerifierError` on illegal
    // transition or invalid timestamp.
    CommandTransitionEvent mark_uplinked(std::int64_t timestamp_ns);
    CommandTransitionEvent mark_acked(std::int64_t timestamp_ns);
    CommandTransitionEvent mark_executing(std::int64_t timestamp_ns);
    CommandTransitionEvent mark_completed(std::int64_t timestamp_ns);

    // Failure transitions — allowed from any non-terminal stage.
    CommandTransitionEvent mark_timeout(std::int64_t timestamp_ns);
    CommandTransitionEvent mark_nack(std::int64_t timestamp_ns,
                                          const std::string& reason);
    CommandTransitionEvent mark_rejected(std::int64_t timestamp_ns,
                                              const std::string& reason);
    CommandTransitionEvent mark_failed(std::int64_t timestamp_ns,
                                            const std::string& reason);

    // Non-mutating: check whether the timeout from current stage has
    // elapsed at `now_ns`.  Returns true iff a timeout transition is
    // due (the caller must then call `mark_timeout(now_ns)`).
    bool is_timeout_due(std::int64_t now_ns) const noexcept;

    // Reset the state machine to LOADED.  Use only at construction-
    // equivalent points; avoid mid-flight resets in DAL-A code.
    void reset() noexcept;

   private:
    std::uint64_t seq_id_;
    CommandTimeouts timeouts_;
    CommandStage stage_ = CommandStage::Loaded;
    std::int64_t last_transition_ns_ = 0;
    std::optional<CommandTransitionEvent> last_event_;

    CommandTransitionEvent transition_to(
        CommandStage to, std::int64_t timestamp_ns,
        std::optional<std::string> reason);
    void require_forward_from(CommandStage required_from) const;
    void require_non_terminal() const;
};

}  // namespace jihad::command
