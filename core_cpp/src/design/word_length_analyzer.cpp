// SPDX-License-Identifier: Apache-2.0
//
// Implementation of word-length quantization analysis (Stevens.G6).
//
// @req SR-DSN-WL-001, SR-DSN-WL-002, SR-DSN-WL-003
//
// CATEGORY: design_only

#include "jihad/design/word_length_analyzer.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::design {

namespace {

// LSB step for a signed `n_bits` fixed-point in [-range, +range].
//
//   levels = 2^(n_bits-1) - 1   (positive levels excluding zero)
//   lsb    = range / levels
//
// For n_bits=8 and range=1: levels=127, lsb≈0.00787.
inline Scalar compute_lsb(int n_bits, Scalar range) {
    if (n_bits < 2) {
        throw WordLengthError("quantize: n_bits must be ≥ 2");
    }
    if (!(range > 0)) {
        throw WordLengthError("quantize: range must be > 0");
    }
    const Scalar levels = std::ldexp(Scalar{1}, n_bits - 1) - Scalar{1};
    return range / levels;
}

}  // namespace

Scalar quantize_to_bits(Scalar x, int n_bits, Scalar range) {
    const Scalar lsb = compute_lsb(n_bits, range);
    // Saturate.
    Scalar x_clamped = std::clamp(x, -range, range);
    // Banker's rounding: round-to-nearest-even via std::nearbyint
    // (uses current rounding mode, default FE_TONEAREST).
    const Scalar n = std::nearbyint(x_clamped / lsb);
    return n * lsb;
}

Eigen::VectorXd quantize_vector(const Eigen::VectorXd& v, int n_bits,
                                  Scalar range) {
    const Scalar lsb = compute_lsb(n_bits, range);
    Eigen::VectorXd out(v.size());
    for (Eigen::Index i = 0; i < v.size(); ++i) {
        const Scalar x_clamped = std::clamp(v(i), -range, range);
        out(i) = std::nearbyint(x_clamped / lsb) * lsb;
    }
    return out;
}

WordLengthVerdict analyze_quantization(
    const Eigen::VectorXd& reference, const Eigen::VectorXd& quantized,
    int n_bits, Scalar range) {
    if (reference.size() == 0) {
        throw WordLengthError("analyze_quantization: reference is empty");
    }
    if (reference.size() != quantized.size()) {
        std::ostringstream oss;
        oss << "analyze_quantization: size mismatch (reference="
            << reference.size() << ", quantized=" << quantized.size() << ")";
        throw WordLengthError(oss.str());
    }
    const Scalar lsb = compute_lsb(n_bits, range);

    WordLengthVerdict v;
    v.n_bits = n_bits;
    v.range  = range;
    v.lsb    = lsb;
    v.sample_count = static_cast<int>(reference.size());

    Scalar peak = 0;
    Scalar sum_sq = 0;
    int sat_count = 0;
    for (Eigen::Index i = 0; i < reference.size(); ++i) {
        const Scalar err = quantized(i) - reference(i);
        const Scalar abs_err = std::abs(err);
        peak = std::max(peak, abs_err);
        sum_sq += err * err;
        if (std::abs(reference(i)) > range) ++sat_count;
    }
    v.peak_error_abs = peak;
    v.rms_error = std::sqrt(sum_sq / static_cast<Scalar>(v.sample_count));
    v.saturation_count = sat_count;
    return v;
}

WordLengthVerdict analyze_self_quantization(
    const Eigen::VectorXd& reference, int n_bits, Scalar range) {
    Eigen::VectorXd q = quantize_vector(reference, n_bits, range);
    return analyze_quantization(reference, q, n_bits, range);
}

int recommend_word_length(const Eigen::VectorXd& reference, Scalar range,
                            Scalar tolerance, int max_bits) {
    if (reference.size() == 0) {
        throw WordLengthError("recommend_word_length: reference is empty");
    }
    if (!(tolerance > 0)) {
        throw WordLengthError(
            "recommend_word_length: tolerance must be > 0");
    }
    if (max_bits < 2) {
        throw WordLengthError(
            "recommend_word_length: max_bits must be ≥ 2");
    }

    // Linear search from low → high; first n_bits that meets tolerance wins.
    for (int n_bits = 2; n_bits <= max_bits; ++n_bits) {
        WordLengthVerdict v =
            analyze_self_quantization(reference, n_bits, range);
        if (v.peak_error_abs <= tolerance) {
            return n_bits;
        }
    }
    return -1;
}

}  // namespace jihad::design
