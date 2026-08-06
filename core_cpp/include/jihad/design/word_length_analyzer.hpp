// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/word_length_analyzer.hpp — Fixed-point word-length analysis
// (Stevens.G6; Mitra "Digital Signal Processing" §9.4; Oppenheim-Schafer
// §9.7 "Effects of Coefficient Quantization").
//
// The problem
// -----------
// JIHAD's GNC is implemented in float64 on x86_64.  When porting to:
//   * Cortex-M4 (Q-format fixed-point, no FPU)
//   * STM32F4 (single-precision FPU)
//   * Custom ASIC (configurable bit width)
//
// the *quantisation error* in coefficients and arithmetic propagates
// through filters and can destabilise tightly-tuned controllers.
//
// What this header provides
// -------------------------
//
//   1. `quantize_to_bits(x, n_bits, range)` — round float to n-bit
//      fixed-point representation, return the quantised float.
//
//   2. `quantize_vector(v, n_bits, range)` — vectorised version.
//
//   3. `WordLengthAnalyzer` — runs a synthetic signal through a
//      reference (float64) implementation and a quantised
//      implementation, reports peak/RMS error and saturation count.
//
// Reference vs. quantised
// -----------------------
// The "reference" is the user's float64 implementation, considered
// ground truth.  The "quantised" runs the same operation but rounds
// each input/output to `n_bits` resolution.  The analyzer compares
// the two over a user-supplied input sequence.
//
// Verdicts
// --------
// `WordLengthVerdict` reports:
//   * `peak_error_abs`   — max |y_quantised - y_reference|
//   * `rms_error`        — root-mean-square error
//   * `saturation_count` — samples that hit ±range (overflow)
//   * `n_bits`, `range` — config echoed back
//
// Use case
// --------
// A designer wants to choose `n_bits` for their target DSP.  They
// run their reference filter through the analyzer with `n_bits = 16,
// 12, 10, 8` and see how peak error grows.  The smallest `n_bits`
// that keeps `peak_error_abs ≤ tolerance` is the design point.
//
// @req SR-DSN-WL-001, SR-DSN-WL-002, SR-DSN-WL-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <stdexcept>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class WordLengthError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Quantise a single scalar to `n_bits` fixed-point in [-range, +range].
// Round-to-nearest-even (banker's rounding) — matches IEEE-754 default.
//
//   LSB    = range / (2^(n_bits-1) - 1)     (signed magnitude)
//   x_q    = round(x / LSB) * LSB
//
// Saturating: |x| > range → x_q = ±range.
// ---------------------------------------------------------------------------
Scalar quantize_to_bits(Scalar x, int n_bits, Scalar range);

// ---------------------------------------------------------------------------
// Vector quantisation (in-place return).
// ---------------------------------------------------------------------------
Eigen::VectorXd quantize_vector(const Eigen::VectorXd& v, int n_bits,
                                  Scalar range);

// ---------------------------------------------------------------------------
// Analysis result.
// ---------------------------------------------------------------------------
struct WordLengthVerdict {
    int n_bits = 0;
    Scalar range = 0;
    Scalar lsb = 0;                  // quantisation step
    Scalar peak_error_abs = 0;
    Scalar rms_error = 0;
    int saturation_count = 0;
    int sample_count = 0;
};

// ---------------------------------------------------------------------------
// Analyse a reference vs. a quantised sequence of the same length.
//
//   ref       — float64 reference samples
//   quantised — quantised samples to compare against
//   n_bits, range — for diagnostic echo only
//
// Throws WordLengthError on size mismatch or empty inputs.
// ---------------------------------------------------------------------------
WordLengthVerdict analyze_quantization(
    const Eigen::VectorXd& reference, const Eigen::VectorXd& quantized,
    int n_bits, Scalar range);

// ---------------------------------------------------------------------------
// Quantize a sequence and analyse it directly against itself in
// float64 — convenience for testing the quantizer in isolation.
// ---------------------------------------------------------------------------
WordLengthVerdict analyze_self_quantization(
    const Eigen::VectorXd& reference, int n_bits, Scalar range);

// ---------------------------------------------------------------------------
// Recommend the smallest `n_bits` (≤ max_bits) such that the peak
// error of self-quantization ≤ tolerance.
//
//   reference — the data sequence
//   range     — full-scale magnitude
//   tolerance — max acceptable peak error (same units as `reference`)
//   max_bits  — upper search bound (default 32)
//
// Returns the recommended n_bits, or -1 if no value in [2, max_bits]
// satisfies the tolerance.
// ---------------------------------------------------------------------------
int recommend_word_length(const Eigen::VectorXd& reference, Scalar range,
                            Scalar tolerance, int max_bits = 32);

}  // namespace jihad::design
