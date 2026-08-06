// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for CommandVerifier (R5.12 — DAL-A).
//
// @req SR-CMD-001..007

#include <gtest/gtest.h>

#include "jihad/command/command_verifier.hpp"

using jihad::command::CommandStage;
using jihad::command::CommandTimeouts;
using jihad::command::CommandTransitionEvent;
using jihad::command::CommandVerifier;
using jihad::command::CommandVerifierError;
using jihad::command::is_terminal;
using jihad::command::is_terminal_failure;
using jihad::command::is_terminal_success;

constexpr std::int64_t MS = 1'000'000LL;   // 1 ms in ns

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, RejectsBadTimeouts) {
    CommandTimeouts t; t.uplink_to_ack_ms = 0;
    EXPECT_THROW(CommandVerifier(1, t), CommandVerifierError);
    t.uplink_to_ack_ms = 100; t.ack_to_executing_ms = -10;
    EXPECT_THROW(CommandVerifier(1, t), CommandVerifierError);
}

TEST(CommandVerifier, InitialStageIsLoaded) {
    CommandVerifier cv(42);
    EXPECT_EQ(cv.stage(), CommandStage::Loaded);
    EXPECT_EQ(cv.seq_id(), 42u);
    EXPECT_FALSE(cv.last_event().has_value());
}

// ---------------------------------------------------------------------------
// Happy path: LOADED → UPLINKED → ACKED → EXECUTING → COMPLETED.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, HappyPathTransitions) {
    CommandVerifier cv(7);
    auto e1 = cv.mark_uplinked(100 * MS);
    EXPECT_EQ(cv.stage(), CommandStage::Uplinked);
    EXPECT_EQ(e1.from_stage, CommandStage::Loaded);
    EXPECT_EQ(e1.to_stage, CommandStage::Uplinked);
    EXPECT_EQ(e1.seq_id, 7u);

    auto e2 = cv.mark_acked(200 * MS);
    EXPECT_EQ(cv.stage(), CommandStage::AckedByFc);
    EXPECT_EQ(e2.from_stage, CommandStage::Uplinked);

    auto e3 = cv.mark_executing(300 * MS);
    EXPECT_EQ(cv.stage(), CommandStage::Executing);

    auto e4 = cv.mark_completed(500 * MS);
    EXPECT_EQ(cv.stage(), CommandStage::Completed);
    EXPECT_TRUE(is_terminal_success(cv.stage()));
    EXPECT_TRUE(is_terminal(cv.stage()));
}

// ---------------------------------------------------------------------------
// Stage-skipping is rejected.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, CannotSkipUplink) {
    CommandVerifier cv(1);
    EXPECT_THROW(cv.mark_acked(100 * MS), CommandVerifierError);
}

TEST(CommandVerifier, CannotSkipAck) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    EXPECT_THROW(cv.mark_executing(200 * MS), CommandVerifierError);
}

TEST(CommandVerifier, CannotSkipExecuting) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_acked(200 * MS);
    EXPECT_THROW(cv.mark_completed(300 * MS), CommandVerifierError);
}

// ---------------------------------------------------------------------------
// Failure transitions from any non-terminal stage.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, NackFromUplinked) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    auto e = cv.mark_nack(150 * MS, "checksum mismatch");
    EXPECT_EQ(cv.stage(), CommandStage::Nack);
    EXPECT_TRUE(is_terminal_failure(cv.stage()));
    ASSERT_TRUE(e.reason.has_value());
    EXPECT_EQ(*e.reason, "checksum mismatch");
}

TEST(CommandVerifier, RejectedFromAcked) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_acked(200 * MS);
    cv.mark_rejected(250 * MS, "safety inhibit");
    EXPECT_EQ(cv.stage(), CommandStage::Rejected);
}

TEST(CommandVerifier, FailedFromExecuting) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_acked(200 * MS);
    cv.mark_executing(300 * MS);
    cv.mark_failed(350 * MS, "low battery");
    EXPECT_EQ(cv.stage(), CommandStage::Failed);
}

// ---------------------------------------------------------------------------
// Cannot transition from terminal state.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, CannotTransitionFromCompleted) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_acked(200 * MS);
    cv.mark_executing(300 * MS);
    cv.mark_completed(400 * MS);
    EXPECT_THROW(cv.mark_timeout(500 * MS), CommandVerifierError);
}

TEST(CommandVerifier, CannotTransitionFromFailed) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_nack(150 * MS, "x");
    EXPECT_THROW(cv.mark_acked(200 * MS), CommandVerifierError);
    EXPECT_THROW(cv.mark_failed(200 * MS, "y"), CommandVerifierError);
}

// ---------------------------------------------------------------------------
// Timestamp regression rejected.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, RejectsTimestampRegression) {
    CommandVerifier cv(1);
    cv.mark_uplinked(200 * MS);
    EXPECT_THROW(cv.mark_acked(100 * MS), CommandVerifierError);
}

// ---------------------------------------------------------------------------
// Equal timestamps allowed (tied transitions).
// ---------------------------------------------------------------------------
TEST(CommandVerifier, EqualTimestampsAllowed) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    EXPECT_NO_THROW(cv.mark_acked(100 * MS));
}

// ---------------------------------------------------------------------------
// is_timeout_due reports correctly.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, TimeoutDueAfterUplinkAckWindow) {
    CommandTimeouts t; t.uplink_to_ack_ms = 500;
    CommandVerifier cv(1, t);
    cv.mark_uplinked(0);
    EXPECT_FALSE(cv.is_timeout_due(100 * MS));
    EXPECT_FALSE(cv.is_timeout_due(500 * MS));   // exact = not yet
    EXPECT_TRUE(cv.is_timeout_due(501 * MS));
}

TEST(CommandVerifier, TimeoutDueFalseInLoaded) {
    CommandVerifier cv(1);
    EXPECT_FALSE(cv.is_timeout_due(1'000'000 * MS));
}

TEST(CommandVerifier, TimeoutDueFalseInTerminal) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_nack(150 * MS, "x");
    EXPECT_FALSE(cv.is_timeout_due(1'000'000 * MS));
}

// ---------------------------------------------------------------------------
// Reset returns to Loaded.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, ResetReturnsToLoaded) {
    CommandVerifier cv(1);
    cv.mark_uplinked(100 * MS);
    cv.mark_acked(200 * MS);
    cv.reset();
    EXPECT_EQ(cv.stage(), CommandStage::Loaded);
    EXPECT_EQ(cv.last_transition_ns(), 0);
    EXPECT_FALSE(cv.last_event().has_value());
}

// ---------------------------------------------------------------------------
// Concurrent commands: separate state machines don't cross-contaminate.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, ConcurrentCommandsIndependent) {
    CommandVerifier a(1);
    CommandVerifier b(2);
    CommandVerifier c(3);

    a.mark_uplinked(100 * MS);
    b.mark_uplinked(150 * MS);
    a.mark_acked(200 * MS);
    c.mark_uplinked(250 * MS);
    b.mark_nack(300 * MS, "bad");

    EXPECT_EQ(a.stage(), CommandStage::AckedByFc);
    EXPECT_EQ(b.stage(), CommandStage::Nack);
    EXPECT_EQ(c.stage(), CommandStage::Uplinked);
    EXPECT_EQ(a.seq_id(), 1u);
    EXPECT_EQ(b.seq_id(), 2u);
    EXPECT_EQ(c.seq_id(), 3u);
}

// ---------------------------------------------------------------------------
// Last event tracked correctly.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, LastEventTracksTransition) {
    CommandVerifier cv(99);
    cv.mark_uplinked(100 * MS);
    ASSERT_TRUE(cv.last_event().has_value());
    EXPECT_EQ(cv.last_event()->seq_id, 99u);
    EXPECT_EQ(cv.last_event()->to_stage, CommandStage::Uplinked);
    cv.mark_acked(200 * MS);
    EXPECT_EQ(cv.last_event()->to_stage, CommandStage::AckedByFc);
    EXPECT_EQ(cv.last_event()->from_stage, CommandStage::Uplinked);
}

// ---------------------------------------------------------------------------
// All terminal-state predicates work.
// ---------------------------------------------------------------------------
TEST(CommandVerifier, TerminalPredicates) {
    EXPECT_TRUE(is_terminal_success(CommandStage::Completed));
    EXPECT_TRUE(is_terminal_failure(CommandStage::Timeout));
    EXPECT_TRUE(is_terminal_failure(CommandStage::Nack));
    EXPECT_TRUE(is_terminal_failure(CommandStage::Rejected));
    EXPECT_TRUE(is_terminal_failure(CommandStage::Failed));
    EXPECT_FALSE(is_terminal(CommandStage::Loaded));
    EXPECT_FALSE(is_terminal(CommandStage::Uplinked));
    EXPECT_FALSE(is_terminal(CommandStage::AckedByFc));
    EXPECT_FALSE(is_terminal(CommandStage::Executing));
}
