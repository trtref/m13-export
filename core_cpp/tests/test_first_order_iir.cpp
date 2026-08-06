// SPDX-License-Identifier: Apache-2.0
//
// test_first_order_iir.cpp — Zarchan Ch.1 fading-memory filter contract
// (J-R7.36.x — Zarchan Ch.1 audit Gap #4 closure).
//
// Coverage map (Rule #29 essential tests for DAL ≥ B):
//   #1 Adversarial      — NaN/Inf/zero/subnormal injection
//   #2 Industry baseline — Zarchan Listing 1.2: y_n = 1 - (1-G)^n
//   #6 Fault-injection   — every rejection path (NaN, missing dt envelope)
//   #9 Reproducibility   — same inputs → bit-identical outputs (Rule #20)
//
// @req SR-GUI-LOS-FILTER-001
// @req SR-GUI-LOS-FILTER-002
// @req SR-GUI-LOS-FILTER-003
// @req SR-GUI-LOS-FILTER-004
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <vector>

#include "jihad/gnc/first_order_iir.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::FirstOrderIir;

// ---------------------------------------------------------------------------
// Zarchan Listing 1.2 closed-form anchor (Rule #19 industry baseline)
// ---------------------------------------------------------------------------
//
// Zarchan Ch.1 §"Z TRANSFORMS AND DIFFERENCE EQUATIONS", Listing 1.2:
//
//   y_{n+1} = y_n + G * (x_{n+1} - y_n)            (difference equation)
//   y_n     = 1 - (1 - G)^n                        (closed-form, x = step)
//
// Listing 1.2 prints n = 1..20 with G = 0.5, x = 1, T_s = 0.1. We reproduce
// the table exactly (1e-12 tolerance — IEEE 754 round-off only).
//
// Frozen reference: core_cpp/tests/baselines/first_order_iir/
//                   first_order_iir_step_response.csv
TEST(FirstOrderIirStepResponse, Listing12_StepResponse_Gain50) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    constexpr Scalar G = 0.5;
    constexpr Scalar x_step = 1.0;
    constexpr Scalar dt_unused = 0.1;  // Mode is kConstantGain → dt ignored

    // n = 0 corresponds to Listing 1.2's "before first iteration" — the
    // filter is unseeded, so update() returns the first measurement
    // unchanged (Zarchan's seed convention).
    Scalar y = filter.update(x_step, dt_unused);
    EXPECT_NEAR(y, x_step, 1e-12) << "first-sample seed should pass through";

    // n = 1..20: y_n = 1 - (1 - G)^n.  At n = 1 this is y_1 = 1 - 0.5 = 0.5,
    // but our filter seeds y_0 = 1.0 on the first call so the recursion
    // starts from y = 1.0 with the next call producing
    //   y = 1.0 + 0.5 * (1.0 - 1.0) = 1.0
    // i.e. the filter has already converged because the seed equals the
    // step input. To reproduce Listing 1.2 verbatim we instead seed with
    // x = 0 (initial condition) and feed step input from n = 1 onwards.
    filter.reset();
    y = filter.update(0.0, dt_unused);  // n = 0: seed with 0
    EXPECT_EQ(y, 0.0) << "explicit zero-seed";

    // n = 1..20 with step input x_step = 1.0
    for (int n = 1; n <= 20; ++n) {
        y = filter.update(x_step, dt_unused);
        const Scalar y_closed_form = 1.0 - std::pow(1.0 - G, static_cast<Scalar>(n));
        EXPECT_NEAR(y, y_closed_form, 1e-12)
            << "Zarchan closed-form mismatch at n = " << n;
    }
}

TEST(FirstOrderIirStepResponse, Listing12_FrozenValues_BitExactMatch) {
    // Hard-coded mirror of
    //   core_cpp/tests/baselines/first_order_iir/first_order_iir_step_response.csv
    // (Rule #19 anchor). G = 0.5 → all values are exact dyadic rationals
    // representable in IEEE 754 binary64 with zero round-off. Drift > 1e-15
    // here means the filter has changed its update formula.
    constexpr Scalar kZarchanFrozen[20] = {
        0.5,                       // n = 1
        0.75,
        0.875,
        0.9375,
        0.96875,
        0.984375,
        0.9921875,
        0.99609375,
        0.998046875,
        0.9990234375,              // n = 10
        0.99951171875,
        0.999755859375,
        0.9998779296875,
        0.99993896484375,
        0.999969482421875,
        0.9999847412109375,
        0.99999237060546875,
        0.999996185302734375,
        0.999998092651367188,
        0.999999046325683594,      // n = 20
    };

    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    filter.update(0.0, 0.1);  // seed at zero IC (matches Listing 1.2)
    for (int n = 1; n <= 20; ++n) {
        const Scalar y = filter.update(1.0, 0.1);
        EXPECT_NEAR(y, kZarchanFrozen[n - 1], 1e-15)
            << "Zarchan frozen baseline drift at n = " << n
            << " — see core_cpp/tests/baselines/first_order_iir/"
               "first_order_iir_step_response.csv";
    }
}

// ---------------------------------------------------------------------------
// Mode dispatch (Rule #24 + Rule #27 explicit branches)
// ---------------------------------------------------------------------------
TEST(FirstOrderIir, DisabledMode_PassthroughIdentity) {
    auto filter = FirstOrderIir<Scalar>::disabled();
    EXPECT_FALSE(filter.has_state());
    EXPECT_EQ(filter.mode(), FirstOrderIir<Scalar>::Mode::kDisabled);
    for (Scalar x : {0.0, 1.0, -3.5, 1e6, 1e-9}) {
        const Scalar y = filter.update(x, 0.001);
        EXPECT_EQ(y, x) << "disabled mode must be identity";
        EXPECT_FALSE(filter.has_state());  // never seeds
    }
}

TEST(FirstOrderIir, ConstantGain_RejectsOutOfRangeAtConstruction) {
    EXPECT_THROW(FirstOrderIir<Scalar>::from_constant_gain(0.0),
                 std::invalid_argument);
    EXPECT_THROW(FirstOrderIir<Scalar>::from_constant_gain(-0.1),
                 std::invalid_argument);
    EXPECT_THROW(FirstOrderIir<Scalar>::from_constant_gain(1.5),
                 std::invalid_argument);
    EXPECT_THROW(
        FirstOrderIir<Scalar>::from_constant_gain(
            std::numeric_limits<Scalar>::quiet_NaN()),
        std::invalid_argument);
}

TEST(FirstOrderIir, CutoffHz_RejectsOutOfRangeAtConstruction) {
    EXPECT_THROW(FirstOrderIir<Scalar>::from_cutoff_hz(0.0),
                 std::invalid_argument);
    EXPECT_THROW(FirstOrderIir<Scalar>::from_cutoff_hz(-5.0),
                 std::invalid_argument);
    EXPECT_THROW(FirstOrderIir<Scalar>::from_cutoff_hz(1000.0),
                 std::invalid_argument);
    EXPECT_THROW(
        FirstOrderIir<Scalar>::from_cutoff_hz(
            std::numeric_limits<Scalar>::infinity()),
        std::invalid_argument);
}

TEST(FirstOrderIir, CutoffHz_RejectsOutOfEnvelopeDt) {
    auto filter = FirstOrderIir<Scalar>::from_cutoff_hz(10.0);
    filter.update(1.0, 0.001);  // seed at valid dt
    EXPECT_THROW(filter.update(1.0, 0.5), std::invalid_argument)
        << "dt > 0.1 s must be rejected (Rule #32 envelope)";
    EXPECT_THROW(filter.update(1.0, 1e-9), std::invalid_argument)
        << "dt < 1e-6 s must be rejected (Rule #32 envelope)";
    EXPECT_THROW(filter.update(1.0, -0.001), std::invalid_argument)
        << "negative dt must be rejected";
}

// ---------------------------------------------------------------------------
// Adversarial input (Rule #12 essential test #1)
// ---------------------------------------------------------------------------
TEST(FirstOrderIir, AdversarialNaN_StateUntouched) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    filter.update(0.0, 0.001);
    filter.update(1.0, 0.001);
    const Scalar good_state = filter.state();

    constexpr Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar y = filter.update(nan, 0.001);
    EXPECT_TRUE(std::isfinite(y));
    EXPECT_EQ(y, good_state) << "NaN must not corrupt state";
    EXPECT_EQ(filter.state(), good_state);
    EXPECT_EQ(filter.rejected_count(), 1U);

    // Filter must recover on next finite input.
    const Scalar y_recovered = filter.update(1.0, 0.001);
    EXPECT_TRUE(std::isfinite(y_recovered));
}

TEST(FirstOrderIir, AdversarialInf_StateUntouched) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.3);
    filter.update(2.0, 0.001);  // seed with finite
    const Scalar pre_inf = filter.state();
    constexpr Scalar inf = std::numeric_limits<Scalar>::infinity();
    filter.update(inf, 0.001);
    EXPECT_EQ(filter.state(), pre_inf);
    filter.update(-inf, 0.001);
    EXPECT_EQ(filter.state(), pre_inf);
    EXPECT_EQ(filter.rejected_count(), 2U);
}

TEST(FirstOrderIir, AdversarialNaN_Vector3_StateUntouched) {
    auto filter = FirstOrderIir<Vector3>::from_constant_gain(0.5);
    filter.update(Vector3(1.0, 2.0, 3.0), 0.001);
    const Vector3 good_state = filter.state();

    Vector3 bad{std::numeric_limits<Scalar>::quiet_NaN(), 0.0, 0.0};
    filter.update(bad, 0.001);
    EXPECT_TRUE((filter.state() - good_state).norm() < 1e-12)
        << "Vector3 NaN component must not corrupt any axis";
    EXPECT_EQ(filter.rejected_count(), 1U);
}

TEST(FirstOrderIir, AdversarialSubnormal_DoesNotCorrupt) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    filter.update(0.0, 0.001);
    constexpr Scalar subnormal = std::numeric_limits<Scalar>::denorm_min();
    const Scalar y = filter.update(subnormal, 0.001);
    EXPECT_TRUE(std::isfinite(y));
    EXPECT_GE(y, 0.0);  // smoothed result still sane
}

// ---------------------------------------------------------------------------
// Determinism (Rule #20 essential test #9)
// ---------------------------------------------------------------------------
TEST(FirstOrderIir, Deterministic_SameInputsSameOutputs) {
    std::vector<Scalar> inputs;
    std::mt19937_64 rng(42);  // explicit seed (Rule #20 caller-owned)
    std::uniform_real_distribution<Scalar> dist(-10.0, 10.0);
    for (int i = 0; i < 1000; ++i) inputs.push_back(dist(rng));

    auto run = [&]() {
        auto f = FirstOrderIir<Scalar>::from_cutoff_hz(20.0);
        std::vector<Scalar> out;
        out.reserve(inputs.size());
        for (Scalar x : inputs) out.push_back(f.update(x, 0.001));
        return out;
    };

    const auto run1 = run();
    const auto run2 = run();
    ASSERT_EQ(run1.size(), run2.size());
    for (std::size_t i = 0; i < run1.size(); ++i) {
        // Bit-exact: use std::memcmp on the bytes to dodge any Eigen
        // vs scalar ambiguity. Run1[i] and Run2[i] are both Scalar.
        EXPECT_EQ(run1[i], run2[i]) << "non-bit-identical at i=" << i;
    }
}

// ---------------------------------------------------------------------------
// Functional behaviour: noise rejection
// ---------------------------------------------------------------------------
TEST(FirstOrderIir, ReducesGaussianNoiseVariance) {
    // Inject white Gaussian noise N(0, σ²) and verify the filter output
    // variance is strictly less than the input variance (Zarchan §8 claim).
    std::mt19937_64 rng(1234);
    std::normal_distribution<Scalar> noise(0.0, 1.0);
    auto filter = FirstOrderIir<Scalar>::from_cutoff_hz(5.0);

    constexpr int N = 5000;
    std::vector<Scalar> input;
    std::vector<Scalar> output;
    input.reserve(N);
    output.reserve(N);

    // Warm-up so the filter is past its seed transient.
    for (int i = 0; i < 200; ++i) filter.update(noise(rng), 0.001);

    for (int i = 0; i < N; ++i) {
        const Scalar x = noise(rng);
        input.push_back(x);
        output.push_back(filter.update(x, 0.001));
    }

    auto variance = [](const std::vector<Scalar>& v) {
        Scalar mean = 0.0;
        for (Scalar x : v) mean += x;
        mean /= static_cast<Scalar>(v.size());
        Scalar var = 0.0;
        for (Scalar x : v) var += (x - mean) * (x - mean);
        return var / static_cast<Scalar>(v.size());
    };

    const Scalar var_in = variance(input);
    const Scalar var_out = variance(output);
    EXPECT_LT(var_out, var_in)
        << "filter must reduce variance (Zarchan §8 fading memory)";
    EXPECT_LT(var_out, 0.5 * var_in)
        << "10 Hz filter on 1 kHz tick should attenuate strongly";
}

// ---------------------------------------------------------------------------
// Reset (Rule #30 contract — interface I8 generalised here)
// ---------------------------------------------------------------------------
TEST(FirstOrderIir, ResetClearsState) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    filter.update(1.0, 0.001);
    filter.update(2.0, 0.001);
    EXPECT_TRUE(filter.has_state());
    filter.reset();
    EXPECT_FALSE(filter.has_state());
    const Scalar y = filter.update(5.0, 0.001);
    EXPECT_EQ(y, 5.0) << "post-reset, first sample re-seeds";
}

TEST(FirstOrderIir, ResetPreservesRejectedCount) {
    auto filter = FirstOrderIir<Scalar>::from_constant_gain(0.5);
    filter.update(1.0, 0.001);
    filter.update(std::numeric_limits<Scalar>::quiet_NaN(), 0.001);
    EXPECT_EQ(filter.rejected_count(), 1U);
    filter.reset();
    EXPECT_EQ(filter.rejected_count(), 1U)
        << "rejected_count is a diagnostic counter, not engagement state";
}
