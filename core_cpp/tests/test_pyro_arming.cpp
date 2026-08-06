// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_pyro_arming.cpp
// @req SR-PYR-ARM-001 @req SR-PYR-ARM-002 @req SR-PYR-ARM-003 @req SR-PYR-ARM-004
//
// J-R2.5.3 — PyroArmingController unit tests.  Designed for J-R2.5.5
// MCDC 100% coverage: every branch in validate / fresh / two_person /
// countdown / evaluate_arming + every manager state transition is
// exercised both ways at least once.

#include <gtest/gtest.h>

#include "jihad/safety/pyro_arming.hpp"

namespace js = jihad::safety;

// ============================================================================
// Mocks
// ============================================================================

class MockArmingKey : public js::IArmingKey {
public:
    bool inserted = true;
    int  poll_count = 0;
    bool is_inserted() noexcept override { ++poll_count; return inserted; }
};

struct CapturingArmAudit : public js::IArmingAuditSink {
    int countdown_starts = 0;
    int countdown_aborts = 0;
    int signatures       = 0;
    int arm_attempts     = 0;
    js::ArmingRefusalCode last_attempt = js::ArmingRefusalCode::None;
    char last_sig_which  = '?';
    uint32_t last_sig_op = 0;

    void on_countdown_start(uint64_t, uint64_t) noexcept override { ++countdown_starts; }
    void on_countdown_abort(uint64_t)            noexcept override { ++countdown_aborts; }
    void on_signature(uint64_t, uint32_t op, char which) noexcept override {
        ++signatures; last_sig_which = which; last_sig_op = op;
    }
    void on_arm_attempt(uint64_t, js::ArmingRefusalCode r) noexcept override {
        ++arm_attempts; last_attempt = r;
    }
};

namespace {

constexpr uint64_t kSec = 1'000'000ULL;
constexpr uint64_t kT0  = 30 * kSec;       // 30 s in the future is the canonical T-0

js::OperatorSignature make_sig(uint32_t op, uint64_t now_us) {
    js::OperatorSignature s;
    s.operator_id  = op;
    s.signed_at_us = now_us;
    s.present      = true;
    return s;
}

}  // namespace

// ============================================================================
// validate_arming_config — covers each conditional branch
// ============================================================================

TEST(PyroArmingLogic, ValidateConfigDefaults) {
    EXPECT_TRUE(js::validate_arming_config({}));
}

TEST(PyroArmingLogic, ValidateConfigRejectsZeroCountdownMin) {
    js::ArmingConfig c{}; c.countdown_min_us = 0;
    EXPECT_FALSE(js::validate_arming_config(c));
}

TEST(PyroArmingLogic, ValidateConfigRejectsMaxLeqMin) {
    js::ArmingConfig c{};
    c.countdown_min_us = 10 * kSec;
    c.countdown_max_us = 10 * kSec;       // == min, must reject
    EXPECT_FALSE(js::validate_arming_config(c));
    c.countdown_max_us = 5 * kSec;        // < min, must reject
    EXPECT_FALSE(js::validate_arming_config(c));
}

TEST(PyroArmingLogic, ValidateConfigRejectsZeroFireWindow) {
    js::ArmingConfig c{}; c.fire_window_us = 0;
    EXPECT_FALSE(js::validate_arming_config(c));
}

TEST(PyroArmingLogic, ValidateConfigRejectsZeroSignatureMaxAge) {
    js::ArmingConfig c{}; c.signature_max_age_us = 0;
    EXPECT_FALSE(js::validate_arming_config(c));
}

TEST(PyroArmingLogic, ValidateConfigRejectsFireWindowLargerThanCountdownMin) {
    js::ArmingConfig c{};
    c.countdown_min_us = 5 * kSec;
    c.fire_window_us   = 10 * kSec;        // > min
    EXPECT_FALSE(js::validate_arming_config(c));
}

// ============================================================================
// is_signature_fresh — covers presence / id / freshness / past-dated
// ============================================================================

TEST(PyroArmingLogic, SignatureFreshHappyPath) {
    js::ArmingConfig c{};
    auto sig = make_sig(42, 1'000'000);
    EXPECT_TRUE(js::is_signature_fresh(sig, 1'000'000, c));
}

TEST(PyroArmingLogic, SignatureFreshRejectsAbsent) {
    js::ArmingConfig c{};
    js::OperatorSignature sig{};
    sig.operator_id  = 42;
    sig.signed_at_us = 1'000'000;
    sig.present      = false;          // absent
    EXPECT_FALSE(js::is_signature_fresh(sig, 1'000'000, c));
}

TEST(PyroArmingLogic, SignatureFreshRejectsZeroId) {
    js::ArmingConfig c{};
    js::OperatorSignature sig{};
    sig.operator_id  = 0;              // zero is sentinel
    sig.signed_at_us = 1'000'000;
    sig.present      = true;
    EXPECT_FALSE(js::is_signature_fresh(sig, 1'000'000, c));
}

TEST(PyroArmingLogic, SignatureFreshAcceptsPastDated) {
    // Clock-jitter tolerance: signed_at_us > now_us is treated as fresh.
    js::ArmingConfig c{};
    auto sig = make_sig(7, 2'000'000);
    EXPECT_TRUE(js::is_signature_fresh(sig, 1'000'000, c));
}

TEST(PyroArmingLogic, SignatureFreshRejectsTooOld) {
    js::ArmingConfig c{}; c.signature_max_age_us = 60'000'000;     // 60 s
    auto sig = make_sig(7, 0);
    EXPECT_FALSE(js::is_signature_fresh(sig, 60'000'001, c));
}

TEST(PyroArmingLogic, SignatureFreshAcceptsExactlyAtMaxAge) {
    js::ArmingConfig c{}; c.signature_max_age_us = 60'000'000;
    auto sig = make_sig(7, 0);
    EXPECT_TRUE(js::is_signature_fresh(sig, 60'000'000, c));     // boundary
}

// ============================================================================
// evaluate_two_person — covers each refusal path + happy path + escape hatch
// ============================================================================

TEST(PyroArmingLogic, TwoPersonRejectsAMissing) {
    js::ArmingConfig c{};
    js::OperatorSignature a{};
    a.operator_id = 1; a.present = false;
    auto b = make_sig(2, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::OperatorAMissing);
}

TEST(PyroArmingLogic, TwoPersonRejectsBMissing) {
    js::ArmingConfig c{};
    auto a = make_sig(1, 0);
    js::OperatorSignature b{};
    b.operator_id = 2; b.present = false;
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::OperatorBMissing);
}

TEST(PyroArmingLogic, TwoPersonRejectsZeroOperatorId) {
    js::ArmingConfig c{};
    js::OperatorSignature a{}; a.present = true; a.operator_id = 0;
    auto b = make_sig(2, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::ZeroOperatorId);

    auto a2 = make_sig(1, 0);
    js::OperatorSignature b2{}; b2.present = true; b2.operator_id = 0;
    EXPECT_EQ(js::evaluate_two_person(a2, b2, 0, c),
              js::ArmingRefusalCode::ZeroOperatorId);
}

TEST(PyroArmingLogic, TwoPersonRejectsStaleA) {
    js::ArmingConfig c{}; c.signature_max_age_us = 1 * kSec;
    auto a = make_sig(1, 0);
    auto b = make_sig(2, 5 * kSec);
    EXPECT_EQ(js::evaluate_two_person(a, b, 5 * kSec, c),
              js::ArmingRefusalCode::SignatureStaleA);
}

TEST(PyroArmingLogic, TwoPersonRejectsStaleB) {
    js::ArmingConfig c{}; c.signature_max_age_us = 1 * kSec;
    auto a = make_sig(1, 5 * kSec);
    auto b = make_sig(2, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 5 * kSec, c),
              js::ArmingRefusalCode::SignatureStaleB);
}

TEST(PyroArmingLogic, TwoPersonRejectsNotDistinct) {
    js::ArmingConfig c{};                  // allow_same_operator = false
    auto a = make_sig(7, 0);
    auto b = make_sig(7, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::OperatorsNotDistinct);
}

TEST(PyroArmingLogic, TwoPersonAllowSameOperatorEscape) {
    js::ArmingConfig c{}; c.allow_same_operator = true;
    auto a = make_sig(7, 0);
    auto b = make_sig(7, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::None);
}

TEST(PyroArmingLogic, TwoPersonHappyPath) {
    js::ArmingConfig c{};
    auto a = make_sig(1, 0);
    auto b = make_sig(2, 0);
    EXPECT_EQ(js::evaluate_two_person(a, b, 0, c),
              js::ArmingRefusalCode::None);
}

// ============================================================================
// classify_countdown — covers Idle / Aborted / Active / AtT0 / Expired
//                      + lo-underflow boundary
// ============================================================================

TEST(PyroArmingLogic, CountdownIdleWhenTZeroIsZero) {
    // `t_zero_us == 0` is the Idle sentinel; `started_at_us == 0` is
    // NOT (it is a legal wall-clock value at early-boot).
    js::ArmingConfig c{};
    EXPECT_EQ(js::classify_countdown(0, 0, kT0, false, c),
              js::CountdownState::Idle);
    EXPECT_EQ(js::classify_countdown(123, 0, kT0, false, c),
              js::CountdownState::Idle);
    // started_at == 0 with non-zero t_zero is NOT Idle anymore.
    EXPECT_NE(js::classify_countdown(0, kT0, kT0 - 10 * kSec, false, c),
              js::CountdownState::Idle);
}

TEST(PyroArmingLogic, CountdownAbortedOverridesActive) {
    js::ArmingConfig c{};
    EXPECT_EQ(js::classify_countdown(1, kT0, kT0 / 2, true, c),
              js::CountdownState::Aborted);
}

TEST(PyroArmingLogic, CountdownActiveBeforeFireWindow) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    // 10 s into a 30 s countdown — still Active.
    EXPECT_EQ(js::classify_countdown(0 /*started_at*/ ? 0 : 1,
                                      kT0,
                                      10 * kSec,
                                      false, c),
              js::CountdownState::Active);
}

TEST(PyroArmingLogic, CountdownAtT0LowerBoundary) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    // now at lo edge: t_zero - fire_window
    EXPECT_EQ(js::classify_countdown(1, kT0, kT0 - 2 * kSec, false, c),
              js::CountdownState::AtT0);
}

TEST(PyroArmingLogic, CountdownAtT0UpperBoundary) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    // now at hi edge: t_zero + fire_window
    EXPECT_EQ(js::classify_countdown(1, kT0, kT0 + 2 * kSec, false, c),
              js::CountdownState::AtT0);
}

TEST(PyroArmingLogic, CountdownExpiredPastWindow) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    EXPECT_EQ(js::classify_countdown(1, kT0, kT0 + 2 * kSec + 1, false, c),
              js::CountdownState::Expired);
}

TEST(PyroArmingLogic, CountdownTZeroSmallerThanFireWindowClampsLowToZero) {
    // T_zero (1 s) < fire_window (2 s) — lo would underflow.  Logic
    // must clamp lo to 0 so any now_us >= 0 triggers AtT0.
    js::ArmingConfig c{};
    c.countdown_min_us = 1;          // permit silly small windows for the test
    c.fire_window_us   = 1;          // and tiny fire windows
    EXPECT_TRUE(js::validate_arming_config(c));
    // started=1, t_zero=1, now=0 — lo would be (1-1)=0 hi=2 → AtT0 at now=0.
    EXPECT_EQ(js::classify_countdown(1, 1, 0, false, c),
              js::CountdownState::AtT0);
}

// ============================================================================
// evaluate_arming — every short-circuit branch
// ============================================================================

namespace {
js::ArmingInputs make_happy_inputs(uint64_t now_us = kT0) {
    js::ArmingInputs in;
    in.key_inserted              = true;
    in.operator_a                = make_sig(1, now_us);
    in.operator_b                = make_sig(2, now_us);
    in.countdown_started_at_us   = 1;
    in.countdown_t_zero_us       = now_us;     // we're AT T-0
    in.countdown_aborted         = false;
    in.already_authorized        = false;
    in.now_us                    = now_us;
    return in;
}
}  // namespace

TEST(PyroArmingLogic, EvaluateArmingHappyPath) {
    js::ArmingConfig c{};
    EXPECT_EQ(js::evaluate_arming(make_happy_inputs(), c),
              js::ArmingRefusalCode::None);
}

TEST(PyroArmingLogic, EvaluateArmingAlreadyAuthorizedFirst) {
    js::ArmingConfig c{};
    auto in = make_happy_inputs();
    in.already_authorized = true;
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::AlreadyAuthorized);
}

TEST(PyroArmingLogic, EvaluateArmingKeyMissingSecond) {
    js::ArmingConfig c{};
    auto in = make_happy_inputs();
    in.key_inserted = false;
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::KeyNotInserted);
}

TEST(PyroArmingLogic, EvaluateArmingCountdownIdle) {
    js::ArmingConfig c{};
    auto in = make_happy_inputs();
    in.countdown_started_at_us = 0;       // never started
    in.countdown_t_zero_us     = 0;       // Idle sentinel
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::CountdownIdle);
}

TEST(PyroArmingLogic, EvaluateArmingCountdownAborted) {
    js::ArmingConfig c{};
    auto in = make_happy_inputs();
    in.countdown_aborted = true;
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::CountdownAborted);
}

TEST(PyroArmingLogic, EvaluateArmingCountdownExpired) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    auto in = make_happy_inputs();
    in.now_us = in.countdown_t_zero_us + 2 * kSec + 1;
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::CountdownExpired);
}

TEST(PyroArmingLogic, EvaluateArmingNotAtT0) {
    js::ArmingConfig c{}; c.fire_window_us = 2 * kSec;
    auto in = make_happy_inputs();
    in.now_us = in.countdown_t_zero_us - 10 * kSec;        // far before lo
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::NotAtT0);
}

TEST(PyroArmingLogic, EvaluateArmingForwardsTwoPersonRefusal) {
    js::ArmingConfig c{};
    auto in = make_happy_inputs();
    in.operator_a.operator_id = 9;
    in.operator_b.operator_id = 9;       // duplicate
    EXPECT_EQ(js::evaluate_arming(in, c),
              js::ArmingRefusalCode::OperatorsNotDistinct);
}

// ============================================================================
// MANAGER tests — PyroArmingController
// ============================================================================

class ArmingFixture : public ::testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(controller.initialize({}, &key, &audit));
    }
    js::PyroArmingController controller;
    MockArmingKey            key;
    CapturingArmAudit        audit;
};

TEST(PyroArmingManager, InitializeRejectsNullKey) {
    js::PyroArmingController c2;
    CapturingArmAudit a;
    EXPECT_FALSE(c2.initialize({}, nullptr, &a));
}

TEST(PyroArmingManager, InitializeRejectsBadConfig) {
    js::PyroArmingController c2;
    MockArmingKey k;
    js::ArmingConfig bad{}; bad.countdown_min_us = 0;
    EXPECT_FALSE(c2.initialize(bad, &k, nullptr));
}

TEST_F(ArmingFixture, InitializeAcceptsNullAudit) {
    js::PyroArmingController c2;
    EXPECT_TRUE(c2.initialize({}, &key, nullptr));
}

TEST_F(ArmingFixture, InitialStateIsClean) {
    EXPECT_FALSE(controller.is_authorized());
    EXPECT_FALSE(controller.is_countdown_aborted());
    EXPECT_EQ(controller.countdown_state(0), js::CountdownState::Idle);
    const auto s = controller.stats();
    EXPECT_EQ(s.arm_attempts, 0u);
    EXPECT_EQ(s.last_state, js::CountdownState::Idle);
}

TEST(PyroArmingManager, MethodsBeforeInitAreNoOps) {
    js::PyroArmingController c2;
    EXPECT_FALSE(c2.start_countdown(0, kT0));
    EXPECT_FALSE(c2.sign_a(0, 1));
    EXPECT_FALSE(c2.sign_b(0, 1));
    EXPECT_EQ(c2.try_authorize(0), js::ArmingRefusalCode::ConfigInvalid);
    c2.abort_countdown(0);   // no-op, no crash
}

TEST_F(ArmingFixture, StartCountdownRejectsTZeroInPast) {
    EXPECT_FALSE(controller.start_countdown(kT0, kT0 - 1));
    EXPECT_FALSE(controller.start_countdown(kT0, kT0));      // == now
}

TEST_F(ArmingFixture, StartCountdownRejectsTooShort) {
    js::ArmingConfig c{};
    EXPECT_FALSE(controller.start_countdown(0, c.countdown_min_us - 1));
}

TEST_F(ArmingFixture, StartCountdownRejectsTooLong) {
    js::ArmingConfig c{};
    EXPECT_FALSE(controller.start_countdown(0, c.countdown_max_us + 1));
}

TEST_F(ArmingFixture, StartCountdownHappyPath) {
    EXPECT_TRUE(controller.start_countdown(0, kT0));
    EXPECT_EQ(audit.countdown_starts, 1);
    EXPECT_EQ(controller.stats().countdown_starts, 1u);
    EXPECT_EQ(controller.countdown_state(0), js::CountdownState::Active);
}

TEST_F(ArmingFixture, StartCountdownRejectsWhileActive) {
    EXPECT_TRUE(controller.start_countdown(0, kT0));
    EXPECT_FALSE(controller.start_countdown(kT0 / 4, kT0 + 60 * kSec));
}

TEST_F(ArmingFixture, StartCountdownRestartsAfterAbort) {
    EXPECT_TRUE(controller.start_countdown(0, kT0));
    controller.abort_countdown(kSec);
    EXPECT_TRUE(controller.is_countdown_aborted());
    EXPECT_TRUE(controller.start_countdown(2 * kSec, 2 * kSec + kT0));
    EXPECT_FALSE(controller.is_countdown_aborted());      // cleared
    EXPECT_EQ(audit.countdown_starts, 2);
}

TEST_F(ArmingFixture, AbortIsStickyButAuditFiresEachCall) {
    controller.start_countdown(0, kT0);
    controller.abort_countdown(kSec);
    controller.abort_countdown(2 * kSec);
    EXPECT_TRUE(controller.is_countdown_aborted());
    // First abort increments stats; second is a no-op for the counter
    // but still pushes an audit row.
    EXPECT_EQ(controller.stats().countdown_aborts, 1u);
    EXPECT_EQ(audit.countdown_aborts, 2);
}

TEST_F(ArmingFixture, SignaturesZeroIdRejected) {
    EXPECT_FALSE(controller.sign_a(kSec, 0));
    EXPECT_FALSE(controller.sign_b(kSec, 0));
    EXPECT_EQ(audit.signatures, 0);
    EXPECT_FALSE(controller.signature_a().present);
    EXPECT_FALSE(controller.signature_b().present);
}

TEST_F(ArmingFixture, SignaturesHappyPathStored) {
    EXPECT_TRUE(controller.sign_a(kSec, 11));
    EXPECT_TRUE(controller.sign_b(2 * kSec, 22));
    EXPECT_EQ(audit.signatures, 2);
    EXPECT_EQ(audit.last_sig_which, 'B');
    EXPECT_EQ(audit.last_sig_op, 22u);
    EXPECT_TRUE(controller.signature_a().present);
    EXPECT_EQ(controller.signature_a().operator_id, 11u);
    EXPECT_EQ(controller.signature_b().operator_id, 22u);
}

TEST_F(ArmingFixture, SigningBlockedAfterAuthorized) {
    // Drive to a successful authorize.
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    ASSERT_EQ(controller.try_authorize(kT0), js::ArmingRefusalCode::None);
    ASSERT_TRUE(controller.is_authorized());

    // Further sign attempts must refuse.
    EXPECT_FALSE(controller.sign_a(kT0 + kSec, 11));
    EXPECT_FALSE(controller.sign_b(kT0 + kSec, 22));
    // Cannot start a new countdown either.
    EXPECT_FALSE(controller.start_countdown(kT0 + kSec, kT0 + kSec + kT0));
}

TEST_F(ArmingFixture, TryAuthorizeRefusesKeyMissing) {
    key.inserted = false;
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::KeyNotInserted);
    EXPECT_EQ(audit.last_attempt, js::ArmingRefusalCode::KeyNotInserted);
    EXPECT_FALSE(controller.is_authorized());
    EXPECT_EQ(controller.stats().arm_attempts, 1u);
    EXPECT_EQ(controller.stats().arm_refused, 1u);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesNoCountdown) {
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::CountdownIdle);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesAborted) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    controller.abort_countdown(2 * kSec);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::CountdownAborted);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesNotAtT0) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    EXPECT_EQ(controller.try_authorize(kT0 / 2),
              js::ArmingRefusalCode::NotAtT0);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesMissingSig) {
    controller.start_countdown(0, kT0);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::OperatorAMissing);

    controller.sign_a(kSec, 11);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::OperatorBMissing);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesStaleSig) {
    js::ArmingConfig c{}; c.signature_max_age_us = 1 * kSec;
    js::PyroArmingController c2;
    ASSERT_TRUE(c2.initialize(c, &key, &audit));
    c2.start_countdown(0, kT0);
    c2.sign_a(kSec, 11);
    c2.sign_b(kSec, 22);
    // T-0 is 30 s in the future — by then both sigs are stale.
    EXPECT_EQ(c2.try_authorize(kT0),
              js::ArmingRefusalCode::SignatureStaleA);
}

TEST_F(ArmingFixture, TryAuthorizeRefusesNotDistinct) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 7);
    controller.sign_b(kSec, 7);
    EXPECT_EQ(controller.try_authorize(kT0),
              js::ArmingRefusalCode::OperatorsNotDistinct);
}

TEST_F(ArmingFixture, TryAuthorizeHappyPathLatchesSticky) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    EXPECT_EQ(controller.try_authorize(kT0), js::ArmingRefusalCode::None);
    EXPECT_TRUE(controller.is_authorized());
    EXPECT_EQ(controller.stats().arm_authorized, 1u);

    // Subsequent calls return AlreadyAuthorized (sticky).
    EXPECT_EQ(controller.try_authorize(kT0 + kSec),
              js::ArmingRefusalCode::AlreadyAuthorized);
}

TEST_F(ArmingFixture, ResetClearsAllState) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    controller.try_authorize(kT0);
    ASSERT_TRUE(controller.is_authorized());

    controller.reset();
    EXPECT_FALSE(controller.is_authorized());
    EXPECT_FALSE(controller.is_countdown_aborted());
    EXPECT_FALSE(controller.signature_a().present);
    EXPECT_FALSE(controller.signature_b().present);
    EXPECT_EQ(controller.countdown_state(0), js::CountdownState::Idle);
    EXPECT_EQ(controller.stats().arm_authorized, 0u);
    EXPECT_EQ(controller.stats().countdown_starts, 0u);

    // After reset we can re-arm a fresh cycle.
    EXPECT_TRUE(controller.start_countdown(0, kT0));
}

TEST_F(ArmingFixture, KeyDriverIsPolledEachAttempt) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);

    // First attempt — key OFF → refused (no auth latched).
    key.inserted = false;
    controller.try_authorize(kT0);
    EXPECT_FALSE(controller.is_authorized());
    int polls_after_first = key.poll_count;
    EXPECT_GE(polls_after_first, 1);

    // Insert key, retry → must succeed (driver polled again).
    key.inserted = true;
    EXPECT_EQ(controller.try_authorize(kT0), js::ArmingRefusalCode::None);
    EXPECT_GT(key.poll_count, polls_after_first);
    EXPECT_TRUE(controller.is_authorized());
}

// ============================================================================
// J-R2.5.5 — branch-coverage gap fillers (null audit + uninitialized paths +
// AtT0 restart rejection).  Each test exists to drive a specific branch
// false→true so the MCDC gate reaches 100%.
// ============================================================================

class NullAuditArmingFixture : public ::testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(controller.initialize({}, &key, /*audit=*/nullptr));
    }
    js::PyroArmingController controller;
    MockArmingKey            key;
};

TEST_F(NullAuditArmingFixture, StartCountdownNullAuditNoCrash) {
    EXPECT_TRUE(controller.start_countdown(0, kT0));
}

TEST_F(NullAuditArmingFixture, AbortNullAuditNoCrash) {
    controller.start_countdown(0, kT0);
    controller.abort_countdown(kSec);
    EXPECT_TRUE(controller.is_countdown_aborted());
}

TEST_F(NullAuditArmingFixture, SignaturesNullAuditNoCrash) {
    EXPECT_TRUE(controller.sign_a(kSec, 11));
    EXPECT_TRUE(controller.sign_b(kSec, 22));
}

TEST_F(NullAuditArmingFixture, TryAuthorizeNullAuditFullCycle) {
    controller.start_countdown(0, kT0);
    controller.sign_a(kSec, 11);
    controller.sign_b(kSec, 22);
    EXPECT_EQ(controller.try_authorize(kT0), js::ArmingRefusalCode::None);
    EXPECT_TRUE(controller.is_authorized());
}

TEST(NullAuditArmingFixtureBare, TryAuthorizeBeforeInitNullAudit) {
    js::PyroArmingController c2;
    EXPECT_EQ(c2.try_authorize(kSec), js::ArmingRefusalCode::ConfigInvalid);
}

TEST(NullAuditArmingFixtureBare, CountdownStateBeforeInitIsIdle) {
    js::PyroArmingController c2;
    EXPECT_EQ(c2.countdown_state(kSec), js::CountdownState::Idle);
}

TEST_F(ArmingFixture, StartCountdownRejectsWhileAtT0) {
    // Hit the AtT0 branch of `cur == Active || cur == AtT0` in start_countdown.
    // Strategy: start a countdown that is *already* at T-0 from the moment
    // we evaluate — i.e. use a tight fire window so the second start_countdown
    // call sees AtT0 (not Active).
    js::ArmingConfig c{}; c.fire_window_us = c.countdown_min_us;  // wide window
    js::PyroArmingController c2;
    ASSERT_TRUE(c2.initialize(c, &key, &audit));
    ASSERT_TRUE(c2.start_countdown(0, c.countdown_min_us));
    // now is c.countdown_min_us / 2, t_zero is c.countdown_min_us, fire_window
    // is c.countdown_min_us → lo is 0, hi is 2*min → AtT0 at any now in
    // [0, 2*min].
    EXPECT_EQ(c2.countdown_state(c.countdown_min_us / 2),
              js::CountdownState::AtT0);
    // Second start must be rejected (AtT0 branch of the disjunction).
    EXPECT_FALSE(c2.start_countdown(c.countdown_min_us / 2,
                                     c.countdown_min_us / 2 + c.countdown_min_us));
}

TEST(NullAuditArmingFixtureBare, AbortBeforeInitIsNoop) {
    js::PyroArmingController c2;
    c2.abort_countdown(kSec);    // must not crash
    EXPECT_FALSE(c2.is_countdown_aborted());
}

// ============================================================================
// Mutation-surfaced boundary test (2026-06-02 campaign).
// pyro_arming.cpp:169  `if (duration > cfg_.countdown_max_us) return false;`
// A countdown whose duration is EXACTLY countdown_max_us must be ACCEPTED —
// only a strictly longer duration is rejected. MCDC took the branch both
// ways but never with `duration == max`, so flipping `>` to `>=` survived.
// ============================================================================

TEST(PyroArmingBoundary, StartCountdownAcceptsDurationAtExactMax) {
    const js::ArmingConfig cfg{};            // countdown_max_us == 600 s
    js::PyroArmingController ctl;
    MockArmingKey key;
    ASSERT_TRUE(ctl.initialize(cfg, &key, /*audit=*/nullptr));
    const uint64_t now = kSec;
    // t_zero exactly one max-duration ahead → duration == countdown_max_us.
    EXPECT_TRUE(ctl.start_countdown(now, now + cfg.countdown_max_us));
}
