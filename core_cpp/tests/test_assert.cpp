// SPDX-License-Identifier: Apache-2.0
// test_assert.cpp — JIHAD_ASSERT macro contract tests.
// @req SR-CMN-ASSERT-001
//
// Test priority (AGENTS.md Rule #29):
//   essential #6  fault inject — false predicate is fail-loud (Rule #13)
//   essential #9  reproducible — pass leg is a no-op, single evaluation
//
// These tests run on the host (exceptions enabled), where the fail-stop leg is
// `throw std::invalid_argument`. The freestanding leg (`__builtin_trap`) is not
// host-testable by construction; it is covered structurally by the ARM canary
// STRICT build (tools/check_arm_canary.sh).

#include <gtest/gtest.h>

#include <stdexcept>
#include <string>

#include "jihad/common/assert.hpp"

namespace {

TEST(JihadAssert, PassesWhenPredicateTrue) {
    EXPECT_NO_THROW(JIHAD_ASSERT(1 == 1));
    EXPECT_NO_THROW(JIHAD_ASSERT(true));
}

TEST(JihadAssert, ThrowsInvalidArgumentWhenPredicateFalse) {
    EXPECT_THROW(JIHAD_ASSERT(1 == 2), std::invalid_argument);
    EXPECT_THROW(JIHAD_ASSERT(false), std::invalid_argument);
}

TEST(JihadAssert, MessageCarriesStringifiedPredicate) {
    try {
        JIHAD_ASSERT(2 > 3);
        FAIL() << "expected JIHAD_ASSERT(2 > 3) to throw";
    } catch (const std::invalid_argument& e) {
        const std::string what = e.what();
        EXPECT_NE(what.find("JIHAD_ASSERT failed:"), std::string::npos);
        EXPECT_NE(what.find("2 > 3"), std::string::npos);
    }
}

// Rule #12 contract: the Boolean predicate is evaluated exactly once, so an
// assertion never doubles a (forbidden but cheap-to-detect) side effect.
TEST(JihadAssert, EvaluatesPredicateExactlyOnceOnPass) {
    int calls = 0;
    auto predicate_true = [&calls]() {
        ++calls;
        return true;
    };
    JIHAD_ASSERT(predicate_true());
    EXPECT_EQ(calls, 1);
}

TEST(JihadAssert, EvaluatesPredicateExactlyOnceOnFail) {
    int calls = 0;
    auto predicate_false = [&calls]() {
        ++calls;
        return false;
    };
    EXPECT_THROW(JIHAD_ASSERT(predicate_false()), std::invalid_argument);
    EXPECT_EQ(calls, 1);
}

// `do { } while (0)` hygiene: an assertion is a single statement that composes
// correctly inside an unbraced if/else without swallowing the else.
TEST(JihadAssert, ComposesInUnbracedIfElse) {
    bool else_taken = false;
    if (false)
        JIHAD_ASSERT(true);
    else
        else_taken = true;
    EXPECT_TRUE(else_taken);
}

}  // namespace
