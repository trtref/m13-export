// SPDX-License-Identifier: Apache-2.0
// test_binomial_homing_adjoint.cpp — fifth-order binomial PN homing-loop miss
// design curves (method of adjoints) + optimal evasive-maneuver miss.
//
// Anchored to the published preliminary-design numbers (Rule #19 external
// anchor — the reference's own figures, cited in the .hpp header, NOT a
// self-generated fixture):
//
//   * Step miss-sensitivity peak ≈ 41.4 at normalized flight time t_F/T ≈ 2.5
//     (N'=3); decays toward 0 at large t_F/T (a higher nav ratio drives the
//     step miss to zero for long flight times).
//   * Optimal target evasive (bang-bang) induced miss coefficient:
//       N'=3 → 82.8 · T²·n_T,  N'=4 → 97.8,  N'=5 → 124.6
//     (the maxima count — hence the optimal miss — grows with N').
//   * Maneuver-class thresholds: a ramp needs N' > 3, a parabola needs N' ≥ 5
//     for the miss to vanish at long flight times.
//
// @req SR-DSN-BINOMIAL-ADJOINT-001 SR-DSN-BINOMIAL-ADJOINT-002 Rule #19 Rule #20

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <vector>

#include "jihad/design/binomial_homing_adjoint.hpp"

using namespace jihad;
using namespace jihad::design;

namespace {

// Step miss-sensitivity peak + its normalized flight time over a sweep.
struct Peak {
    Scalar value = 0.0;
    Scalar at_norm_time = 0.0;
};

Peak step_peak(const std::vector<BinomialAdjointSample>& s) {
    Peak p;
    for (const auto& smp : s) {
        if (smp.step_miss > p.value) {
            p.value = smp.step_miss;
            p.at_norm_time = smp.normalized_flight_time;
        }
    }
    return p;
}

Scalar step_at(const std::vector<BinomialAdjointSample>& s, Scalar norm_time) {
    Scalar best = 0.0, best_err = 1e9;
    for (const auto& smp : s) {
        const Scalar e = std::abs(smp.normalized_flight_time - norm_time);
        if (e < best_err) {
            best_err = e;
            best = smp.step_miss;
        }
    }
    return best;
}

// The whole sample nearest a normalized flight time (so the ramp / parabolic
// columns can be read at the worked-example point t_F/T = 5).
BinomialAdjointSample sample_at(const std::vector<BinomialAdjointSample>& s,
                               Scalar norm_time) {
    BinomialAdjointSample best = s.front();
    Scalar best_err = 1e9;
    for (const auto& smp : s) {
        const Scalar e = std::abs(smp.normalized_flight_time - norm_time);
        if (e < best_err) {
            best_err = e;
            best = smp;
        }
    }
    return best;
}

// Ascending-sorted |lobe extrema| of the step miss-sensitivity curve (turning
// points above the lobe floor) — the decomposition whose doubled sum is the
// optimal-evasive coefficient (Figs 6.9/6.10/6.11). Mirrors the extraction in
// optimal_evasive_miss so the individual lobes can be checked, not just the sum.
std::vector<Scalar> step_lobes_abs_sorted(
    const std::vector<BinomialAdjointSample>& s) {
    std::vector<Scalar> lobes;
    for (std::size_t i = 1; i + 1 < s.size(); ++i) {
        const Scalar left = s[i].step_miss - s[i - 1].step_miss;
        const Scalar right = s[i + 1].step_miss - s[i].step_miss;
        const Scalar v = s[i].step_miss;
        if (left * right < Scalar{0} && std::abs(v) > Scalar{1.0}) {
            lobes.push_back(std::abs(v));
        }
    }
    std::sort(lobes.begin(), lobes.end());
    return lobes;
}

}  // namespace

// ── Step miss-sensitivity curve (N'=3): peak ≈ 41.4 at t_F/T ≈ 2.5 ──────────
TEST(BinomialHomingAdjoint, StepMissPeakMatchesPublishedCurve) {
    BinomialAdjointConfig c;
    c.nav_ratio = 3;
    const auto s = run_binomial_adjoint(c);
    ASSERT_FALSE(s.empty());
    const Peak p = step_peak(s);
    // Published peak 41.4 @ t_F/T = 2.5 (±5% magnitude, ±0.3 in normalized time).
    EXPECT_NEAR(p.value, 41.4, 0.05 * 41.4);
    EXPECT_NEAR(p.at_norm_time, 2.5, 0.3);
}

// At t_F/T = 5, N'=3 the step miss is ≈ 12 (the worked design example).
TEST(BinomialHomingAdjoint, StepMissAtFlightTimeFiveMatchesExample) {
    BinomialAdjointConfig c;
    c.nav_ratio = 3;
    const auto s = run_binomial_adjoint(c);
    ASSERT_FALSE(s.empty());
    EXPECT_NEAR(step_at(s, 5.0), 12.0, 0.15 * 12.0);  // ±15% (figure read)
}

// Step miss → 0 at long flight times for N' ≥ 3.
TEST(BinomialHomingAdjoint, StepMissDecaysToZeroAtLongFlightTime) {
    for (int np : {3, 4, 5}) {
        BinomialAdjointConfig c;
        c.nav_ratio = np;
        const auto s = run_binomial_adjoint(c);
        ASSERT_FALSE(s.empty());
        EXPECT_LT(std::abs(s.back().step_miss), 3.0)
            << "step miss should approach 0 at t_F/T = 10 for N'=" << np;
    }
}

// ── Optimal evasive-maneuver induced miss: 82.8 / 97.8 / 124.6 ──────────────
TEST(BinomialHomingAdjoint, OptimalEvasiveMissMatchesPublishedCoefficients) {
    EXPECT_NEAR(optimal_evasive_miss(3), 82.8, 0.03 * 82.8);
    EXPECT_NEAR(optimal_evasive_miss(4), 97.8, 0.03 * 97.8);
    EXPECT_NEAR(optimal_evasive_miss(5), 124.6, 0.03 * 124.6);
}

// The optimal miss grows with the navigation ratio (more sensitivity lobes).
TEST(BinomialHomingAdjoint, OptimalEvasiveMissGrowsWithNavRatio) {
    const Scalar m3 = optimal_evasive_miss(3);
    const Scalar m4 = optimal_evasive_miss(4);
    const Scalar m5 = optimal_evasive_miss(5);
    EXPECT_GT(m4, m3);
    EXPECT_GT(m5, m4);
}

// ── Maneuver-class thresholds (ramp needs N'>3; parabola needs N'≥5) ────────
TEST(BinomialHomingAdjoint, RampMissNeedsNavRatioAboveThree) {
    BinomialAdjointConfig c3;
    c3.nav_ratio = 3;
    BinomialAdjointConfig c4;
    c4.nav_ratio = 4;
    const auto s3 = run_binomial_adjoint(c3);
    const auto s4 = run_binomial_adjoint(c4);
    ASSERT_FALSE(s3.empty());
    ASSERT_FALSE(s4.empty());
    // N'=3 ramp miss does NOT vanish; N'=4 does (→ ~0 at long flight time).
    EXPECT_GT(std::abs(s3.back().ramp_miss), 20.0);
    EXPECT_LT(std::abs(s4.back().ramp_miss), 5.0);
}

TEST(BinomialHomingAdjoint, ParabolicMissNeedsNavRatioFive) {
    BinomialAdjointConfig c4;
    c4.nav_ratio = 4;
    BinomialAdjointConfig c5;
    c5.nav_ratio = 5;
    const auto s4 = run_binomial_adjoint(c4);
    const auto s5 = run_binomial_adjoint(c5);
    ASSERT_FALSE(s4.empty());
    ASSERT_FALSE(s5.empty());
    // N'=4 parabolic miss is still large; N'=5 vanishes at long flight time.
    EXPECT_GT(std::abs(s4.back().parabolic_miss), 50.0);
    EXPECT_LT(std::abs(s5.back().parabolic_miss), 10.0);
}

// ── Determinism (Rule #20) + adversarial config (Rule #12) ──────────────────
TEST(BinomialHomingAdjoint, DeterministicAcrossRuns) {
    BinomialAdjointConfig c;
    c.nav_ratio = 4;
    const auto a = run_binomial_adjoint(c);
    const auto b = run_binomial_adjoint(c);
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i].step_miss, b[i].step_miss);
        EXPECT_EQ(a[i].ramp_miss, b[i].ramp_miss);
        EXPECT_EQ(a[i].parabolic_miss, b[i].parabolic_miss);
    }
}

TEST(BinomialHomingAdjoint, RejectsNonPositiveConfig) {
    BinomialAdjointConfig c;
    c.tau_s = 0.0;  // invalid
    EXPECT_TRUE(run_binomial_adjoint(c).empty());
    c.tau_s = 1.0;
    c.nav_ratio = 0;  // invalid
    EXPECT_TRUE(run_binomial_adjoint(c).empty());
    EXPECT_TRUE(std::isnan(optimal_evasive_miss(0)));
}

// ── Ramp / parabolic worked examples at t_F/T = 5 (Figs 6.7/6.8) ─────────────
// GAP #4 closure: these were previously only qualitative threshold tests.
TEST(BinomialHomingAdjoint, RampMissWorkedExampleMatches) {
    BinomialAdjointConfig c3;
    c3.nav_ratio = 3;
    BinomialAdjointConfig c4;
    c4.nav_ratio = 4;
    // Ch.6 Fig 6.7: ramp normalized miss Miss/(T³·r_T) at t_F/T=5 ≈ 120 (N'=3),
    // ≈ 40 (N'=4). Figure-read tolerance (±15% = the declared error budget).
    EXPECT_NEAR(std::abs(sample_at(run_binomial_adjoint(c3), 5.0).ramp_miss),
                120.0, 0.15 * 120.0);
    EXPECT_NEAR(std::abs(sample_at(run_binomial_adjoint(c4), 5.0).ramp_miss),
                40.0, 0.15 * 40.0);
}

TEST(BinomialHomingAdjoint, ParabolicMissWorkedExampleMatches) {
    BinomialAdjointConfig c3;
    c3.nav_ratio = 3;
    BinomialAdjointConfig c4;
    c4.nav_ratio = 4;
    BinomialAdjointConfig c5;
    c5.nav_ratio = 5;
    // Ch.6 Fig 6.8: parabolic normalized miss Miss/(T⁴·p_T) at t_F/T=5 ≈
    // 300 (N'=3), 150 (N'=4), 75 (N'=5). Figure-read tolerance (±15%).
    EXPECT_NEAR(std::abs(sample_at(run_binomial_adjoint(c3), 5.0).parabolic_miss),
                300.0, 0.15 * 300.0);
    EXPECT_NEAR(std::abs(sample_at(run_binomial_adjoint(c4), 5.0).parabolic_miss),
                150.0, 0.15 * 150.0);
    EXPECT_NEAR(std::abs(sample_at(run_binomial_adjoint(c5), 5.0).parabolic_miss),
                75.0, 0.15 * 75.0);
}

// Ch.6 step worked example (p.114): doubling the guidance time constant
// (T: 0.5→1 s) moves the engagement from t_F/T=5 to t_F/T=2.5, ballooning the
// normalized step miss from ≈12 onto the curve PEAK. Ch.6 Fig 6.6 figure-reads
// that peak as "~42"; the SAME point is the Fig 6.9 lobe peak 41.4 (2·41.4=82.8
// is the optimal-evasive coefficient). 41.4 is the CSV-canonical anchor
// (step_peak_norm) — we assert against it (not a standalone off-CSV 42) and
// verify the chapter's actual teaching point: the jump is a >3× balloon vs
// t_F/T=5 (and, with T² also doubling, >10× in absolute feet).
TEST(BinomialHomingAdjoint, StepMissDoublingTimeConstantExample) {
    BinomialAdjointConfig c;
    c.nav_ratio = 3;
    const auto s = run_binomial_adjoint(c);
    const Scalar miss_tf2p5 = step_at(s, 2.5);
    const Scalar miss_tf5 = step_at(s, 5.0);
    // Canonical Fig 6.9 peak 41.4 (Ch.6 Fig 6.6 reads it as ~42 — same point).
    EXPECT_NEAR(miss_tf2p5, 41.4, 0.10 * 41.4);
    // The chapter's lesson: halving t_F/T (doubling T) balloons the miss.
    EXPECT_GT(miss_tf2p5 / miss_tf5, 3.0);
}

// ── Optimal-evasive LOBE decomposition (Figs 6.9/6.10/6.11) ──────────────────
// GAP #4 closure: previously only the doubled SUM (82.8/97.8/124.6) was checked.
TEST(BinomialHomingAdjoint, OptimalEvasiveLobesMatchPublished) {
    BinomialAdjointConfig c3;
    c3.nav_ratio = 3;
    const auto l3 = step_lobes_abs_sorted(run_binomial_adjoint(c3));
    ASSERT_EQ(l3.size(), 1u);  // one maxima (Fig 6.9)
    EXPECT_NEAR(l3[0], 41.4, 0.08 * 41.4);

    BinomialAdjointConfig c4;
    c4.nav_ratio = 4;
    const auto l4 = step_lobes_abs_sorted(run_binomial_adjoint(c4));
    ASSERT_EQ(l4.size(), 2u);  // two maxima (Fig 6.10): 19.1 + 29.8
    EXPECT_NEAR(l4[0], 19.1, 0.08 * 19.1);
    EXPECT_NEAR(l4[1], 29.8, 0.08 * 29.8);

    BinomialAdjointConfig c5;
    c5.nav_ratio = 5;
    const auto l5 = step_lobes_abs_sorted(run_binomial_adjoint(c5));
    ASSERT_EQ(l5.size(), 3u);  // three maxima (Fig 6.11): 8.4 + 24.0 + 29.9
    EXPECT_NEAR(l5[0], 8.4, 0.08 * 8.4);
    EXPECT_NEAR(l5[1], 24.0, 0.08 * 24.0);
    EXPECT_NEAR(l5[2], 29.9, 0.08 * 29.9);
}

// ── dt-halving convergence (Rule #34 convergence_test) ───────────────────────
TEST(BinomialHomingAdjoint, OptimalEvasiveConvergesWithStepHalving) {
    // RK2 (Heun) is O(h²): halving the step must SHRINK the change in the result
    // (and it must converge to the published 82.8).
    const Scalar c_coarse = optimal_evasive_miss(3, 4000.0, 10.0, 0.02);
    const Scalar c_mid = optimal_evasive_miss(3, 4000.0, 10.0, 0.01);
    const Scalar c_fine = optimal_evasive_miss(3, 4000.0, 10.0, 0.005);
    const Scalar d1 = std::abs(c_mid - c_coarse);
    const Scalar d2 = std::abs(c_fine - c_mid);
    EXPECT_LT(d2, d1);  // successive halvings shrink the change (converging)
    EXPECT_NEAR(c_fine, 82.8, 0.03 * 82.8);  // converges to the published value
}
