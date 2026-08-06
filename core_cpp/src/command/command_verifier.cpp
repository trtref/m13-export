// SPDX-License-Identifier: Apache-2.0
//
// Implementation of CommandVerifier (R5.12 — DAL-A).
//
// @req SR-CMD-001..007
//
// CATEGORY: flight_essential

#include "jihad/common/no_exceptions.hpp"
#include "jihad/command/command_verifier.hpp"

#include <sstream>

namespace jihad::command {

namespace {

const char* stage_name(CommandStage s) noexcept {
    switch (s) {
        case CommandStage::Loaded:    return "LOADED";
        case CommandStage::Uplinked:  return "UPLINKED";
        case CommandStage::AckedByFc: return "ACKED_BY_FC";
        case CommandStage::Executing: return "EXECUTING";
        case CommandStage::Completed: return "COMPLETED";
        case CommandStage::Timeout:   return "TIMEOUT";
        case CommandStage::Nack:      return "NACK";
        case CommandStage::Rejected:  return "REJECTED";
        case CommandStage::Failed:    return "FAILED";
        default:                      return "UNKNOWN";  // out-of-range cast
    }
}

}  // namespace

CommandVerifier::CommandVerifier(std::uint64_t seq_id,
                                       CommandTimeouts timeouts)
    : seq_id_(seq_id), timeouts_(timeouts) {
    if (timeouts_.uplink_to_ack_ms <= 0 ||
        timeouts_.ack_to_executing_ms <= 0 ||
        timeouts_.executing_to_done_ms <= 0) {
        JIHAD_THROW_OR_TRAP(CommandVerifierError(
            "CommandVerifier: all timeouts must be > 0 ms"));
    }
}

void CommandVerifier::reset() noexcept {
    stage_ = CommandStage::Loaded;
    last_transition_ns_ = 0;
    last_event_.reset();
}

void CommandVerifier::require_forward_from(CommandStage required_from) const {
    if (stage_ != required_from) {
        std::ostringstream oss;
        oss << "CommandVerifier seq=" << seq_id_
            << ": illegal forward transition (current=" << stage_name(stage_)
            << ", expected=" << stage_name(required_from) << ")";
        JIHAD_THROW_OR_TRAP(CommandVerifierError(oss.str()));
    }
}

void CommandVerifier::require_non_terminal() const {
    if (is_terminal(stage_)) {
        std::ostringstream oss;
        oss << "CommandVerifier seq=" << seq_id_
            << ": cannot transition from terminal stage "
            << stage_name(stage_);
        JIHAD_THROW_OR_TRAP(CommandVerifierError(oss.str()));
    }
}

CommandTransitionEvent CommandVerifier::transition_to(
    CommandStage to, std::int64_t timestamp_ns,
    std::optional<std::string> reason) {
    if (timestamp_ns < last_transition_ns_) {
        std::ostringstream oss;
        oss << "CommandVerifier seq=" << seq_id_
            << ": timestamp regression (last=" << last_transition_ns_
            << ", new=" << timestamp_ns << ")";
        JIHAD_THROW_OR_TRAP(CommandVerifierError(oss.str()));
    }
    CommandTransitionEvent ev;
    ev.seq_id = seq_id_;
    ev.from_stage = stage_;
    ev.to_stage = to;
    ev.timestamp_ns = timestamp_ns;
    ev.reason = std::move(reason);

    stage_ = to;
    last_transition_ns_ = timestamp_ns;
    last_event_ = ev;
    return ev;
}

CommandTransitionEvent CommandVerifier::mark_uplinked(
    std::int64_t timestamp_ns) {
    require_forward_from(CommandStage::Loaded);
    return transition_to(CommandStage::Uplinked, timestamp_ns, std::nullopt);
}

CommandTransitionEvent CommandVerifier::mark_acked(
    std::int64_t timestamp_ns) {
    require_forward_from(CommandStage::Uplinked);
    return transition_to(CommandStage::AckedByFc, timestamp_ns, std::nullopt);
}

CommandTransitionEvent CommandVerifier::mark_executing(
    std::int64_t timestamp_ns) {
    require_forward_from(CommandStage::AckedByFc);
    return transition_to(CommandStage::Executing, timestamp_ns, std::nullopt);
}

CommandTransitionEvent CommandVerifier::mark_completed(
    std::int64_t timestamp_ns) {
    require_forward_from(CommandStage::Executing);
    return transition_to(CommandStage::Completed, timestamp_ns, std::nullopt);
}

CommandTransitionEvent CommandVerifier::mark_timeout(
    std::int64_t timestamp_ns) {
    require_non_terminal();
    return transition_to(CommandStage::Timeout, timestamp_ns,
                          std::string{"timeout"});
}

CommandTransitionEvent CommandVerifier::mark_nack(
    std::int64_t timestamp_ns, const std::string& reason) {
    require_non_terminal();
    return transition_to(CommandStage::Nack, timestamp_ns, reason);
}

CommandTransitionEvent CommandVerifier::mark_rejected(
    std::int64_t timestamp_ns, const std::string& reason) {
    require_non_terminal();
    return transition_to(CommandStage::Rejected, timestamp_ns, reason);
}

CommandTransitionEvent CommandVerifier::mark_failed(
    std::int64_t timestamp_ns, const std::string& reason) {
    require_non_terminal();
    return transition_to(CommandStage::Failed, timestamp_ns, reason);
}

bool CommandVerifier::is_timeout_due(std::int64_t now_ns) const noexcept {
    if (is_terminal(stage_)) return false;
    if (now_ns < last_transition_ns_) return false;

    const std::int64_t elapsed_ms =
        (now_ns - last_transition_ns_) / 1'000'000;

    switch (stage_) {
        case CommandStage::Loaded:
            // Don't time out a never-uplinked command — that's a
            // controller decision, not a verifier decision.
            return false;
        case CommandStage::Uplinked:
            return elapsed_ms > timeouts_.uplink_to_ack_ms;
        case CommandStage::AckedByFc:
            return elapsed_ms > timeouts_.ack_to_executing_ms;
        case CommandStage::Executing:
            return elapsed_ms > timeouts_.executing_to_done_ms;
        default:
            return false;   // terminal stages handled above
    }
}

}  // namespace jihad::command
