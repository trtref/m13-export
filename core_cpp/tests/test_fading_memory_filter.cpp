// SPDX-License-Identifier: Apache-2.0
//
// test_fading_memory_filter.cpp — Zarchan Ch.7 two-state fading-memory filter
// contract (J-R7.CH7.1 — "Digital Fading Memory Noise Filters" fix).
//
// Coverage map (Rule #29 essential tests for DAL >= B):
//   #1 Adversarial       — NaN/Inf/zero/subnormal injection (Rule #12)
//   #2 Industry baseline — Zarchan Ch.7 Table 7.1 frozen ramp response
//   #6 Fault-injection   — every rejection path (NaN, dt envelope)
//   #9 Reproducibility   — same inputs -> bit-identical outputs (Rule #20)
//
// The Chapter-7-specific properties (the reason this filter exists, vs a
// first-order IIR on a finite difference):
//   * beta = 0 reduces EXACTLY to a finite difference.
//   * a constant-rate ramp is tracked with ZERO steady-state lag.
//   * higher beta -> lower rate noise AND more lag (Zarchan Figs 7.2-7.3).
//
// @req SR-GUI-LOS-FILTER-005
// @req SR-GUI-LOS-FILTER-006
// @req SR-GUI-LOS-FILTER-007
// @req SR-GUI-LOS-FILTER-008
// @req SR-GUI-LOS-FILTER-009
// @req SR-GUI-LOS-FILTER-010
// @req SR-GUI-LOS-FILTER-011
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/gnc/fading_memory_filter.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::FadingMemoryFilter2;
using jihad::gnc::FadingMemoryFilter3;

namespace {

constexpr Scalar kDt = 0.1;  // Zarchan Ch.7 nominal sample time Ts

Scalar variance(const std::vector<Scalar>& v) {
    if (v.size() < 2) return 0.0;
    Scalar mean = 0.0;
    for (Scalar x : v) mean += x;
    mean /= static_cast<Scalar>(v.size());
    Scalar acc = 0.0;
    for (Scalar x : v) acc += (x - mean) * (x - mean);
    return acc / static_cast<Scalar>(v.size() - 1);
}

}  // namespace

// =====================================================================
// #2 Industry baseline — Zarchan Ch.7 Table 7.1 frozen ramp response.
//    Mirror of core_cpp/tests/baselines/fading_memory_filter_2state/
//    two_state_ramp_beta80.csv (beta = 0.8, ramp z_n = n*0.1).
// =====================================================================
TEST(FadingMemoryFilter2, Ch7Table71_RampResponse_Beta80_FrozenValues) {
    // (value_n, rate_n) for n = 0..20 — frozen baseline.
    struct Row { Scalar value; Scalar rate; };
    constexpr Row kFrozen[21] = {
        {0.0, 0.0},
        {0.03599999999999999, 0.03999999999999998},
        {0.09759999999999998, 0.10399999999999995},
        {0.17711999999999997, 0.18079999999999993},
        {0.26892799999999994, 0.2627199999999999},
        {0.3689279999999999, 0.3446399999999999},
        {0.47417087999999996, 0.4232831999999999},
        {0.582559488, 0.49668351999999993},
        {0.6926258176, 0.5637923839999999},
        {0.80336323584, 0.6241903615999999},
        {0.91410065408, 0.6778774527999998},
        {1.0244085755904, 0.7251220930559998},
        {1.13402930233344, 0.7663537790975998},
        {1.242825395355648, 0.8020879070003198},
        {1.3507418790756351, 0.8328742325780478},
        {1.4577787534934015, 0.8592625116446718},
        {1.563971202981036, 0.8817805097815243},
        {1.6693755225338807, 0.900920808197849},
        {1.774059266146346, 0.9171337668563828},
        {1.87809449141247, 0.9308247097235891},
        {1.9815532559262905, 0.9423539247696575},
    };

    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.8);
    EXPECT_NEAR(filter.gain_position(), 0.36, 1e-12);   // G = 1 - 0.8^2
    EXPECT_NEAR(filter.gain_velocity(), 0.04, 1e-12);   // H = (1 - 0.8)^2

    for (int n = 0; n <= 20; ++n) {
        const Scalar z = 1.0 * static_cast<Scalar>(n) * kDt;  // ramp
        const Scalar rate = filter.update(z, kDt);
        EXPECT_NEAR(filter.value(), kFrozen[n].value, 1e-12)
            << "Zarchan Ch.7 Table 7.1 value drift at n=" << n;
        EXPECT_NEAR(rate, kFrozen[n].rate, 1e-12)
            << "Zarchan Ch.7 Table 7.1 rate drift at n=" << n
            << " — see baselines/fading_memory_filter_2state/"
               "two_state_ramp_beta80.csv";
    }
}

// =====================================================================
// Ch.7 property: a two-state filter tracks a constant-rate ramp with ZERO
// steady-state lag (the property a first-order IIR on a finite difference
// can NEVER have — it always lags a ramp).
// @req SR-GUI-LOS-FILTER-006
// =====================================================================
TEST(FadingMemoryFilter2, ZeroLagOnConstantRateRamp) {
    for (Scalar beta : {0.3, 0.5, 0.8}) {
        auto filter = FadingMemoryFilter2<Scalar>::from_beta(beta);
        constexpr Scalar slope = 1.0;  // rad/s
        Scalar rate = 0.0;
        for (int n = 0; n < 400; ++n) {
            rate = filter.update(slope * static_cast<Scalar>(n) * kDt, kDt);
        }
        // Steady-state rate equals the true slope with no lag.
        EXPECT_NEAR(rate, slope, 1e-6)
            << "two-state filter must track a ramp with zero lag, beta=" << beta;
        // And the position estimate has caught up to the signal too.
        EXPECT_NEAR(filter.value(), slope * 399.0 * kDt, 1e-3)
            << "value estimate lags the ramp, beta=" << beta;
    }
}

// =====================================================================
// Ch.7 property: beta = 0 reduces the recursion EXACTLY to a finite
// difference  rate_n = (z_n - z_{n-1}) / dt.
// =====================================================================
TEST(FadingMemoryFilter2, BetaZeroReducesToFiniteDifference) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.0);
    EXPECT_NEAR(filter.gain_position(), 1.0, 1e-15);  // G = 1
    EXPECT_NEAR(filter.gain_velocity(), 1.0, 1e-15);  // H = 1

    const std::vector<Scalar> z = {0.0, 0.13, 0.27, 0.40, 0.55, 0.51};
    filter.update(z[0], kDt);  // seed
    for (std::size_t n = 1; n < z.size(); ++n) {
        const Scalar rate = filter.update(z[n], kDt);
        const Scalar finite_diff = (z[n] - z[n - 1]) / kDt;
        EXPECT_NEAR(rate, finite_diff, 1e-12)
            << "beta=0 must equal finite difference at n=" << n;
    }
}

// =====================================================================
// Ch.7 Figs 7.2-7.3: higher beta -> lower rate-noise transmission (more
// smoothing) AND more lag. Lock both halves of the tradeoff.
// =====================================================================
TEST(FadingMemoryFilter2, HigherBetaReducesRateNoise) {
    // White noise on a zero-rate (constant) signal; the true rate is 0, so
    // the rate-estimate variance IS the transmitted noise.
    auto rate_noise = [](Scalar beta, std::uint64_t seed) {
        std::mt19937_64 rng(seed);
        std::normal_distribution<Scalar> noise(0.0, 1.0);
        auto filter = FadingMemoryFilter2<Scalar>::from_beta(beta);
        std::vector<Scalar> rates;
        for (int n = 0; n < 4000; ++n) {
            const Scalar r = filter.update(noise(rng), kDt);
            if (n > 200) rates.push_back(r);  // skip warm-up
        }
        return variance(rates);
    };
    const Scalar v_low = rate_noise(0.3, 7);   // fast filter, more noise
    const Scalar v_high = rate_noise(0.9, 7);  // slow filter, less noise
    EXPECT_LT(v_high, v_low)
        << "higher beta must transmit less rate noise (Zarchan Fig 7.3)";
}

TEST(FadingMemoryFilter2, HigherBetaIncreasesLag) {
    // Step in rate (a ramp that starts at n=50): a sluggish (high-beta)
    // filter takes longer to reach the new slope -> more lag.
    auto rate_after = [](Scalar beta, int n_after_step) {
        auto filter = FadingMemoryFilter2<Scalar>::from_beta(beta);
        Scalar z = 0.0;
        Scalar rate = 0.0;
        for (int n = 0; n < 50 + n_after_step; ++n) {
            const Scalar slope = (n < 50) ? 0.0 : 1.0;
            z += slope * kDt;
            rate = filter.update(z, kDt);
        }
        return rate;
    };
    const int k = 15;  // samples after the slope step
    const Scalar fast = rate_after(0.3, k);  // catches up quickly
    const Scalar slow = rate_after(0.9, k);  // lags
    EXPECT_GT(fast, slow)
        << "lower beta (faster) must approach the new rate sooner (Fig 7.2)";
    EXPECT_LT(slow, 1.0);  // the sluggish filter has not converged yet
}

// =====================================================================
// Sampling bandwidth (Zarchan Ch.7 Fig 7.20 — "increasing the sampling rate
// makes the fading memory filter faster"). The gains G,H are dt-AGNOSTIC (set
// by β alone), so the number of SAMPLES to converge is ~constant and the
// ABSOLUTE settling time = samples·dt scales with dt: a finer sample interval
// makes the SAME β filter faster in real time. Drive a constant-rate ramp and
// measure the absolute time for the rate estimate to first reach 90% of the
// true slope. Deterministic (no RNG).
// @req SR-GUI-LOS-FILTER-006
// =====================================================================
TEST(FadingMemoryFilter2, FinerDtIsFasterInAbsoluteTime) {
    constexpr Scalar kBeta = 0.8;
    constexpr Scalar kSlope = 1.0;  // rad/s
    auto settle_time = [](Scalar dt) {
        auto f = FadingMemoryFilter2<Scalar>::from_beta(kBeta);
        for (int n = 0; n < 100000; ++n) {
            const Scalar rate = f.update(kSlope * static_cast<Scalar>(n) * dt, dt);
            if (rate >= 0.9 * kSlope) return static_cast<Scalar>(n) * dt;
        }
        return std::numeric_limits<Scalar>::infinity();
    };
    const Scalar t_coarse = settle_time(0.1);
    const Scalar t_fine = settle_time(0.02);
    ASSERT_TRUE(std::isfinite(t_coarse) && std::isfinite(t_fine));
    EXPECT_LT(t_fine, t_coarse)
        << "finer dt must reach the rate sooner in absolute time (Fig 7.20): "
        << "t_fine=" << t_fine << " t_coarse=" << t_coarse;
}

// =====================================================================
// Vectorised (Vector3) path — the seeker filters the LOS unit vector.
// =====================================================================
TEST(FadingMemoryFilter2, Vector3_TracksPerComponent) {
    auto filter = FadingMemoryFilter2<Vector3>::from_beta(0.5);
    // Three independent ramps with different slopes.
    const Vector3 slope(1.0, -2.0, 0.5);
    Vector3 rate = Vector3::Zero();
    for (int n = 0; n < 400; ++n) {
        rate = filter.update(slope * static_cast<Scalar>(n) * kDt, kDt);
    }
    EXPECT_NEAR(rate.x(), slope.x(), 1e-6);
    EXPECT_NEAR(rate.y(), slope.y(), 1e-6);
    EXPECT_NEAR(rate.z(), slope.z(), 1e-6);
}

TEST(FadingMemoryFilter2, SeedRatePrimesWarmUp) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.8);
    filter.seed_rate(5.0);          // a-priori rate before any measurement
    const Scalar r0 = filter.update(0.0, kDt);  // first sample seeds value=0
    EXPECT_EQ(r0, 5.0) << "seed_rate must prime the warm-up rate";
    // After state exists, seed_rate is a no-op (Rule #13 explicit).
    filter.seed_rate(99.0);
    EXPECT_EQ(filter.rate(), 5.0);
}

// =====================================================================
// #1 Adversarial (Rule #12)
// =====================================================================
TEST(FadingMemoryFilter2, AdversarialNaN_StateUntouched) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.5);
    filter.update(0.0, kDt);
    filter.update(0.1, kDt);
    const Scalar good_rate = filter.rate();
    const Scalar good_value = filter.value();

    constexpr Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar r = filter.update(nan, kDt);
    EXPECT_TRUE(std::isfinite(r));
    EXPECT_EQ(r, good_rate) << "NaN must not corrupt rate";
    EXPECT_EQ(filter.value(), good_value) << "NaN must not corrupt value";
    EXPECT_EQ(filter.rejected_count(), 1U);

    // Recovery on the next finite sample.
    const Scalar r2 = filter.update(0.2, kDt);
    EXPECT_TRUE(std::isfinite(r2));
}

TEST(FadingMemoryFilter2, AdversarialInf_Vector3_StateUntouched) {
    auto filter = FadingMemoryFilter2<Vector3>::from_beta(0.5);
    filter.update(Vector3(1.0, 2.0, 3.0), kDt);
    filter.update(Vector3(1.1, 2.1, 3.1), kDt);
    const Vector3 good = filter.rate();
    Vector3 bad(std::numeric_limits<Scalar>::infinity(), 0.0, 0.0);
    filter.update(bad, kDt);
    EXPECT_TRUE((filter.rate() - good).norm() < 1e-12)
        << "Inf component must not corrupt any axis";
    EXPECT_EQ(filter.rejected_count(), 1U);
}

TEST(FadingMemoryFilter2, AdversarialSubnormal_StaysFinite) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.5);
    filter.update(0.0, kDt);
    constexpr Scalar sub = std::numeric_limits<Scalar>::denorm_min();
    const Scalar r = filter.update(sub, kDt);
    EXPECT_TRUE(std::isfinite(r));
}

// =====================================================================
// #6 Fault-injection — construction + dt envelope (Rule #13 / Rule #32)
// =====================================================================
TEST(FadingMemoryFilter2, RejectsOutOfRangeBeta) {
    EXPECT_THROW(FadingMemoryFilter2<Scalar>::from_beta(-0.1),
                 std::invalid_argument);
    EXPECT_THROW(FadingMemoryFilter2<Scalar>::from_beta(1.0),
                 std::invalid_argument);  // 1.0 is exclusive (freezes filter)
    EXPECT_THROW(FadingMemoryFilter2<Scalar>::from_beta(1.5),
                 std::invalid_argument);
    EXPECT_THROW(FadingMemoryFilter2<Scalar>::from_beta(
                     std::numeric_limits<Scalar>::quiet_NaN()),
                 std::invalid_argument);
    // beta = 0 is LEGAL (finite-difference corner), not a sentinel.
    EXPECT_NO_THROW(FadingMemoryFilter2<Scalar>::from_beta(0.0));
}

TEST(FadingMemoryFilter2, RejectsOutOfEnvelopeDt) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.5);
    filter.update(1.0, 0.001);  // seed at a valid dt
    EXPECT_THROW(filter.update(1.0, 0.5), std::invalid_argument)
        << "dt > 0.1 s must be rejected (Rule #32 envelope)";
    EXPECT_THROW(filter.update(1.0, 1e-9), std::invalid_argument)
        << "dt < 1e-6 s must be rejected";
    EXPECT_THROW(filter.update(1.0, -0.01), std::invalid_argument)
        << "negative dt must be rejected";
}

// =====================================================================
// #9 Determinism (Rule #20)
// =====================================================================
TEST(FadingMemoryFilter2, Deterministic_SameInputsSameOutputs) {
    std::vector<Scalar> inputs;
    std::mt19937_64 rng(42);  // explicit caller-owned seed
    std::uniform_real_distribution<Scalar> dist(-10.0, 10.0);
    for (int i = 0; i < 1000; ++i) inputs.push_back(dist(rng));

    auto run = [&]() {
        auto f = FadingMemoryFilter2<Scalar>::from_beta(0.7);
        std::vector<Scalar> out;
        out.reserve(inputs.size());
        for (Scalar x : inputs) out.push_back(f.update(x, kDt));
        return out;
    };
    const auto a = run();
    const auto b = run();
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i], b[i]) << "non-bit-identical at i=" << i;
    }
}

// =====================================================================
// Reset
// =====================================================================
TEST(FadingMemoryFilter2, ResetClearsStatePreservesRejectedCount) {
    auto filter = FadingMemoryFilter2<Scalar>::from_beta(0.5);
    filter.update(1.0, kDt);
    filter.update(std::numeric_limits<Scalar>::quiet_NaN(), kDt);
    EXPECT_TRUE(filter.has_state());
    EXPECT_EQ(filter.rejected_count(), 1U);
    filter.reset();
    EXPECT_FALSE(filter.has_state());
    EXPECT_EQ(filter.rejected_count(), 1U)
        << "rejected_count is a diagnostic counter, not engagement state";
    const Scalar r = filter.update(5.0, kDt);
    EXPECT_EQ(r, 0.0) << "post-reset first sample re-seeds value, rate=0";
}

// =====================================================================
// THREE-STATE filter (Zarchan Ch.7 Table 7.1 third-order row) — J-R7.CH7.5.
// =====================================================================

// #2 Industry baseline — Zarchan Ch.7 Table 7.1 frozen parabola response.
// Mirror of core_cpp/tests/baselines/fading_memory_filter_3state/
// three_state_parabola_beta80.csv (beta = 0.8, parabola z_n = 0.5*1.0*(n*Ts)²).
TEST(FadingMemoryFilter3, Ch7Table71_ParabolaResponse_Beta80_FrozenValues) {
    struct Row { Scalar value; Scalar rate; Scalar accel; };
    constexpr Row kFrozen[21] = {
        {0.0, 0.0, 0.0},
        {0.0024399999999999995, 0.005399999999999997, 0.003999999999999997},
        {0.011295999999999997, 0.024159999999999987, 0.017599999999999987},
        {0.02902559999999999, 0.059615999999999975, 0.04255999999999997},
        {0.057062399999999985, 0.11225599999999997, 0.07839999999999996},
        {0.09616415999999998, 0.18092159999999993, 0.12345599999999993},
        {0.1466552832, 0.2636037119999999, 0.1755571199999999},
        {0.20859344127999999, 0.3579545087999999, 0.2324423679999999},
        {0.28188216524799997, 0.46160355327999986, 0.2920014847999999},
        {0.36634529433599994, 0.5723409715199997, 0.35239946239999986},
        {0.46177479106559993, 0.6882122178559998, 0.41212635135999987},
        {0.567960202039296, 0.8075556768153597, 0.4700010356735998},
        {0.6847056767483903, 0.9290047434915836, 0.5251484157542398},
        {0.8118387293062758, 1.051469140436582, 0.5769629012131837},
        {0.949213674422272, 1.1741053360734204, 0.6250665349283838},
        {1.096711764840579, 1.2962824856056625, 0.6692669023649791},
        {1.2542394101314407, 1.4175479200961527, 0.7095178240346028},
        {1.4217253971257493, 1.5375945679374858, 0.7458843910256198},
        {1.5991177092478084, 1.6562315890954515, 0.7785129703259189},
        {1.7863803177005995, 1.7733587784783416, 0.8076062239187323},
        {1.98349016405403, 1.8889448360687455, 0.8334028425843104},
    };

    auto filter = FadingMemoryFilter3<Scalar>::from_beta(0.8);
    EXPECT_NEAR(filter.gain_position(), 0.488, 1e-12);  // G = 1 - 0.8³
    EXPECT_NEAR(filter.gain_velocity(), 0.108, 1e-12);  // H = 1.5(0.2)²(1.8)
    EXPECT_NEAR(filter.gain_accel(), 0.004, 1e-12);     // K = 0.5(0.2)³

    for (int n = 0; n <= 20; ++n) {
        const Scalar z = 0.5 * 1.0 * (static_cast<Scalar>(n) * kDt) *
                         (static_cast<Scalar>(n) * kDt);  // parabola
        const Scalar accel = filter.update(z, kDt);
        EXPECT_NEAR(filter.value(), kFrozen[n].value, 1e-12)
            << "Ch.7 Table 7.1 (3-state) value drift at n=" << n;
        EXPECT_NEAR(filter.rate(), kFrozen[n].rate, 1e-12)
            << "Ch.7 Table 7.1 (3-state) rate drift at n=" << n;
        EXPECT_NEAR(accel, kFrozen[n].accel, 1e-12)
            << "Ch.7 Table 7.1 (3-state) accel drift at n=" << n
            << " — see baselines/fading_memory_filter_3state/"
               "three_state_parabola_beta80.csv";
    }
}

// Ch.7 property: a three-state filter tracks a constant-ACCELERATION parabola
// with ZERO steady-state lag in ALL THREE states (the property a two-state
// filter can NEVER have — it has no acceleration state).
// @req SR-GUI-LOS-FILTER-010
TEST(FadingMemoryFilter3, ZeroLagOnConstantAccelParabola) {
    for (Scalar beta : {0.3, 0.5, 0.8}) {
        auto filter = FadingMemoryFilter3<Scalar>::from_beta(beta);
        constexpr Scalar accel_true = 2.0;  // m/s²
        Scalar accel_est = 0.0;
        for (int n = 0; n < 500; ++n) {
            const Scalar t = static_cast<Scalar>(n) * kDt;
            accel_est = filter.update(0.5 * accel_true * t * t, kDt);
        }
        EXPECT_NEAR(accel_est, accel_true, 1e-4)
            << "three-state filter must track a parabola's accel, beta=" << beta;
        const Scalar t_final = 499.0 * kDt;
        EXPECT_NEAR(filter.rate(), accel_true * t_final, 1e-2)
            << "rate estimate lags the parabola, beta=" << beta;
    }
}

// The structural reason the three-state exists: a two-state filter LAGS a
// parabola (no accel state) while the three-state tracks it.
TEST(FadingMemoryFilter3, TwoStateLagsParabolaThreeStateTracks) {
    auto f2 = FadingMemoryFilter2<Scalar>::from_beta(0.7);
    auto f3 = FadingMemoryFilter3<Scalar>::from_beta(0.7);
    constexpr Scalar a = 1.0;
    Scalar last_z = 0.0;
    for (int n = 0; n < 500; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        last_z = 0.5 * a * t * t;
        f2.update(last_z, kDt);
        f3.update(last_z, kDt);
    }
    // The three-state value tracks the parabola tightly...
    EXPECT_NEAR(f3.value(), last_z, 1e-2);
    // ...while the two-state value lags it by a clear, fixed offset.
    EXPECT_GT(last_z - f2.value(), 0.05)
        << "two-state must lag a parabola (it has no acceleration state)";
}

// Ch.7: beta = 0 is the WIDEST-bandwidth corner (G=1, H=1.5, K=0.5), NOT a
// finite difference (contrast FadingMemoryFilter2 where beta=0 IS finite diff).
TEST(FadingMemoryFilter3, BetaZeroIsWidestBandwidthNotFiniteDifference) {
    auto filter = FadingMemoryFilter3<Scalar>::from_beta(0.0);
    EXPECT_NEAR(filter.gain_position(), 1.0, 1e-15);
    EXPECT_NEAR(filter.gain_velocity(), 1.5, 1e-15);
    EXPECT_NEAR(filter.gain_accel(), 0.5, 1e-15);
}

// Vectorised (Vector3) path — independent per-component parabolas.
TEST(FadingMemoryFilter3, Vector3_TracksPerComponentAccel) {
    auto filter = FadingMemoryFilter3<Vector3>::from_beta(0.5);
    const Vector3 a(1.0, -2.0, 0.5);
    Vector3 accel = Vector3::Zero();
    for (int n = 0; n < 500; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        accel = filter.update(0.5 * a * t * t, kDt);
    }
    EXPECT_NEAR(accel.x(), a.x(), 1e-3);
    EXPECT_NEAR(accel.y(), a.y(), 1e-3);
    EXPECT_NEAR(accel.z(), a.z(), 1e-3);
}

TEST(FadingMemoryFilter3, SeedRateAndAccelPrimeWarmUp) {
    auto filter = FadingMemoryFilter3<Scalar>::from_beta(0.8);
    filter.seed_rate(3.0);
    filter.seed_accel(7.0);
    const Scalar a0 = filter.update(0.0, kDt);  // first sample seeds value=0
    EXPECT_EQ(a0, 7.0) << "seed_accel must prime the warm-up accel";
    EXPECT_EQ(filter.rate(), 3.0) << "seed_rate must prime the warm-up rate";
    // After state exists, seeds are no-ops (Rule #13 explicit).
    filter.seed_accel(99.0);
    EXPECT_EQ(filter.accel(), 7.0);
}

// #1 Adversarial (Rule #12) — NaN/Inf must not corrupt any of the 3 states.
TEST(FadingMemoryFilter3, AdversarialNaNInf_StateUntouched) {
    auto filter = FadingMemoryFilter3<Scalar>::from_beta(0.5);
    filter.update(0.0, kDt);
    filter.update(0.05, kDt);
    filter.update(0.2, kDt);
    const Scalar good_accel = filter.accel();
    const Scalar good_value = filter.value();

    const Scalar r = filter.update(std::numeric_limits<Scalar>::quiet_NaN(), kDt);
    EXPECT_TRUE(std::isfinite(r));
    EXPECT_EQ(r, good_accel) << "NaN must not corrupt accel";
    EXPECT_EQ(filter.value(), good_value) << "NaN must not corrupt value";
    EXPECT_EQ(filter.rejected_count(), 1U);

    filter.update(std::numeric_limits<Scalar>::infinity(), kDt);
    EXPECT_EQ(filter.accel(), good_accel) << "Inf must not corrupt accel";
    EXPECT_EQ(filter.rejected_count(), 2U);

    const Scalar r2 = filter.update(0.45, kDt);  // recovery
    EXPECT_TRUE(std::isfinite(r2));
}

TEST(FadingMemoryFilter3, AdversarialInf_Vector3_StateUntouched) {
    auto filter = FadingMemoryFilter3<Vector3>::from_beta(0.5);
    filter.update(Vector3(0.0, 0.0, 0.0), kDt);
    filter.update(Vector3(0.05, -0.1, 0.02), kDt);
    filter.update(Vector3(0.2, -0.4, 0.08), kDt);
    const Vector3 good = filter.accel();
    Vector3 bad(std::numeric_limits<Scalar>::infinity(), 0.0, 0.0);
    filter.update(bad, kDt);
    EXPECT_TRUE((filter.accel() - good).norm() < 1e-12)
        << "Inf component must not corrupt any axis";
    EXPECT_EQ(filter.rejected_count(), 1U);
}

// #6 Fault-injection — construction + dt envelope (Rule #13 / Rule #32).
TEST(FadingMemoryFilter3, RejectsOutOfRangeBeta) {
    EXPECT_THROW(FadingMemoryFilter3<Scalar>::from_beta(-0.1),
                 std::invalid_argument);
    EXPECT_THROW(FadingMemoryFilter3<Scalar>::from_beta(1.0),
                 std::invalid_argument);
    EXPECT_THROW(FadingMemoryFilter3<Scalar>::from_beta(
                     std::numeric_limits<Scalar>::quiet_NaN()),
                 std::invalid_argument);
    EXPECT_NO_THROW(FadingMemoryFilter3<Scalar>::from_beta(0.0));
}

TEST(FadingMemoryFilter3, RejectsOutOfEnvelopeDt) {
    auto filter = FadingMemoryFilter3<Scalar>::from_beta(0.5);
    filter.update(1.0, 0.001);  // seed at a valid dt
    EXPECT_THROW(filter.update(1.0, 0.5), std::invalid_argument);
    EXPECT_THROW(filter.update(1.0, 1e-9), std::invalid_argument);
    EXPECT_THROW(filter.update(1.0, -0.01), std::invalid_argument);
}

// #9 Determinism (Rule #20).
TEST(FadingMemoryFilter3, Deterministic_SameInputsSameOutputs) {
    std::vector<Scalar> inputs;
    std::mt19937_64 rng(1337);
    std::uniform_real_distribution<Scalar> dist(-10.0, 10.0);
    for (int i = 0; i < 1000; ++i) inputs.push_back(dist(rng));

    auto run = [&]() {
        auto f = FadingMemoryFilter3<Scalar>::from_beta(0.6);
        std::vector<Scalar> out;
        out.reserve(inputs.size());
        for (Scalar x : inputs) out.push_back(f.update(x, kDt));
        return out;
    };
    const auto a = run();
    const auto b = run();
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i], b[i]) << "non-bit-identical at i=" << i;
    }
}
