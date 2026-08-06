// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for word-length quantization analyzer (Stevens.G6).
//
// @req SR-DSN-WL-001, SR-DSN-WL-002, SR-DSN-WL-003

#include <gtest/gtest.h>

#include "jihad/design/word_length_analyzer.hpp"

#include <cmath>

using jihad::design::analyze_quantization;
using jihad::design::analyze_self_quantization;
using jihad::design::quantize_to_bits;
using jihad::design::quantize_vector;
using jihad::design::recommend_word_length;
using jihad::design::WordLengthError;
using jihad::design::WordLengthVerdict;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// Validation.
// ---------------------------------------------------------------------------
TEST(WordLength, RejectsNBitsBelow2) {
    EXPECT_THROW(quantize_to_bits(0.5, 1, 1.0), WordLengthError);
}

TEST(WordLength, RejectsNonPositiveRange) {
    EXPECT_THROW(quantize_to_bits(0.5, 8, 0.0), WordLengthError);
    EXPECT_THROW(quantize_to_bits(0.5, 8, -1.0), WordLengthError);
}

TEST(WordLength, RejectsEmptyReference) {
    Eigen::VectorXd empty;
    EXPECT_THROW(analyze_self_quantization(empty, 8, 1.0), WordLengthError);
}

TEST(WordLength, RejectsSizeMismatch) {
    Eigen::VectorXd a(5); a.setOnes();
    Eigen::VectorXd b(7); b.setOnes();
    EXPECT_THROW(analyze_quantization(a, b, 8, 1.0), WordLengthError);
}

TEST(WordLength, RejectsNonPositiveTolerance) {
    Eigen::VectorXd v(10); v.setOnes();
    EXPECT_THROW(recommend_word_length(v, 1.0, 0.0), WordLengthError);
    EXPECT_THROW(recommend_word_length(v, 1.0, -0.5), WordLengthError);
}

// ---------------------------------------------------------------------------
// Quantization basics.
// ---------------------------------------------------------------------------
TEST(WordLength, QuantizeZeroIsZero) {
    EXPECT_DOUBLE_EQ(quantize_to_bits(0.0, 8, 1.0), 0.0);
}

TEST(WordLength, QuantizeFullRangeMatchesEndpoint) {
    // ±range should snap to ±range or one LSB inside.
    EXPECT_NEAR(quantize_to_bits(1.0, 8, 1.0), 1.0, 1e-12);
    EXPECT_NEAR(quantize_to_bits(-1.0, 8, 1.0), -1.0, 1e-12);
}

TEST(WordLength, QuantizeSaturatesBeyondRange) {
    // |x| > range must saturate to ±range.
    EXPECT_DOUBLE_EQ(quantize_to_bits(2.0, 8, 1.0), 1.0);
    EXPECT_DOUBLE_EQ(quantize_to_bits(-2.0, 8, 1.0), -1.0);
}

TEST(WordLength, ErrorBoundedByHalfLsb) {
    // For n_bits=8, range=1: lsb ≈ 1/127 ≈ 0.00787.
    // Error should be ≤ lsb/2 for in-range values.
    constexpr Scalar lsb_8 = 1.0 / 127.0;
    for (int k = 0; k < 50; ++k) {
        Scalar x = -0.9 + 1.8 * k / 49.0;
        Scalar q = quantize_to_bits(x, 8, 1.0);
        EXPECT_LE(std::abs(q - x), lsb_8 / 2 + 1e-12);
    }
}

// ---------------------------------------------------------------------------
// Vector quantization.
// ---------------------------------------------------------------------------
TEST(WordLength, VectorQuantizationMatchesScalar) {
    Eigen::VectorXd v(5);
    v << 0.1, -0.5, 0.999, -0.999, 0.0;
    Eigen::VectorXd qv = quantize_vector(v, 8, 1.0);
    for (Eigen::Index i = 0; i < v.size(); ++i) {
        EXPECT_DOUBLE_EQ(qv(i), quantize_to_bits(v(i), 8, 1.0));
    }
}

// ---------------------------------------------------------------------------
// Verdict statistics.
// ---------------------------------------------------------------------------
TEST(WordLength, SelfQuantizationVerdictBoundedByHalfLsb) {
    // 1000 samples in [-1, +1], n_bits=12.
    Eigen::VectorXd v(1000);
    for (int i = 0; i < 1000; ++i) {
        v(i) = std::cos(0.05 * i) * 0.95;   // < 1 to avoid saturation
    }
    auto verdict = analyze_self_quantization(v, 12, 1.0);
    EXPECT_EQ(verdict.n_bits, 12);
    EXPECT_NEAR(verdict.range, 1.0, 1e-12);
    EXPECT_GT(verdict.lsb, 0);
    EXPECT_LE(verdict.peak_error_abs, verdict.lsb / 2 + 1e-12);
    EXPECT_LE(verdict.rms_error, verdict.lsb / 2);
    EXPECT_EQ(verdict.saturation_count, 0);
}

TEST(WordLength, SaturationCountReflectsOverflow) {
    Eigen::VectorXd v(10);
    v << 0.5, -0.5, 1.5, 2.0, -1.5, 0.0, 0.9, -0.9, 0.0, 0.0;
    // 3 samples (>1.0 in abs): 1.5, 2.0, -1.5.
    auto verdict = analyze_self_quantization(v, 8, 1.0);
    EXPECT_EQ(verdict.saturation_count, 3);
}

// ---------------------------------------------------------------------------
// Higher n_bits → smaller error.
// ---------------------------------------------------------------------------
TEST(WordLength, MoreBitsSmallerError) {
    Eigen::VectorXd v(500);
    for (int i = 0; i < 500; ++i) v(i) = std::sin(0.1 * i) * 0.8;

    auto v8  = analyze_self_quantization(v, 8, 1.0);
    auto v12 = analyze_self_quantization(v, 12, 1.0);
    auto v16 = analyze_self_quantization(v, 16, 1.0);

    EXPECT_GT(v8.peak_error_abs, v12.peak_error_abs);
    EXPECT_GT(v12.peak_error_abs, v16.peak_error_abs);
}

// ---------------------------------------------------------------------------
// Recommend the smallest word length to meet tolerance.
// ---------------------------------------------------------------------------
TEST(WordLength, RecommendFindsSmallestNBits) {
    Eigen::VectorXd v(500);
    for (int i = 0; i < 500; ++i) v(i) = std::sin(0.1 * i) * 0.8;
    // tol = 0.01 → smallish n_bits
    int rec = recommend_word_length(v, 1.0, 0.01);
    EXPECT_GE(rec, 2);
    EXPECT_LE(rec, 32);
    // Verify at recommended bits the tolerance holds.
    auto verdict = analyze_self_quantization(v, rec, 1.0);
    EXPECT_LE(verdict.peak_error_abs, 0.01);
    // And that one bit fewer would fail.
    if (rec > 2) {
        auto worse = analyze_self_quantization(v, rec - 1, 1.0);
        EXPECT_GT(worse.peak_error_abs, 0.01);
    }
}

TEST(WordLength, RecommendImpossibleReturnsMinusOne) {
    // Tolerance smaller than smallest possible quantisation error
    // at max_bits=8 → unattainable.
    Eigen::VectorXd v(50);
    for (int i = 0; i < 50; ++i) v(i) = 0.5;
    int rec = recommend_word_length(v, 1.0, 1e-12, 8);
    EXPECT_EQ(rec, -1);
}
