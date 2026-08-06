// SPDX-License-Identifier: Apache-2.0
// test_covariance_homing.cpp — Zarchan Ch.5 covariance-analysis baseline.
//
// Rule #19 anchor: the single-lag homing-loop covariance propagation must
// reproduce Zarchan Ch.5 Listing 5.2 + Fig. 5.6/5.8 published numbers:
//   * σ_miss = 13.3 ft at t_F          (Fig. 5.5)
//   * σ_nL ≈ 6.1 / 9 / 12 g at t_go = 2 / 1 / 0.5 s   (Fig. 5.6/5.8)
//   * peak σ_nL ≈ 15 g = 5× the 3-g target (the saturation insight)
// for N'=3, τ=1 s, V_c=4000 ft/s, t_F=10 s, n_T=96.6 ft/s² (3 g), g0=32.2.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/design/covariance_homing.hpp"

namespace jd = jihad::design;
using jihad::Scalar;

namespace {

// σ_nL (in g) at a given t_go by scanning the recorded profile for t = t_F−t_go.
Scalar sigma_nl_g_at_tgo(const jd::CovarianceHomingResult& r, Scalar tF,
                         Scalar tgo, Scalar g0) {
    const Scalar t_target = tF - tgo;
    Scalar best = 0.0, best_dt = 1e18;
    for (std::size_t i = 0; i < r.time_s.size(); ++i) {
        const Scalar d = std::abs(r.time_s[i] - t_target);
        if (d < best_dt) {
            best_dt = d;
            best = r.sigma_nl[i] / g0;
        }
    }
    return best;
}

}  // namespace

TEST(CovarianceHoming, ReproducesZarchanMissBaseline) {
    jd::HomingLoopParams p{};  // Ch.5 Listing 5.2 defaults
    auto r = jd::analyze_covariance_homing(p);
    // Fig. 5.5: σ_miss = 13.3 ft (matches the Ch.4 adjoint result).
    EXPECT_NEAR(r.sigma_miss, 13.3, 1.33) << "σ_miss (ft)";  // ±10%
}

TEST(CovarianceHoming, ReproducesZarchanAccelProfile) {
    jd::HomingLoopParams p{};
    auto r = jd::analyze_covariance_homing(p);
    // Fig. 5.6/5.8 acceleration-σ at t_go = 2 / 1 / 0.5 s → 6.1 / 9 / 12 g.
    EXPECT_NEAR(sigma_nl_g_at_tgo(r, p.flight_time_s, 2.0, p.g0), 6.1, 1.5);
    EXPECT_NEAR(sigma_nl_g_at_tgo(r, p.flight_time_s, 1.0, p.g0), 9.0, 1.8);
    EXPECT_NEAR(sigma_nl_g_at_tgo(r, p.flight_time_s, 0.5, p.g0), 12.0, 2.4);
    // Peak σ_nL ≈ 15 g = 5× the 3-g target (the saturation insight).
    EXPECT_GT(r.peak_sigma_nl_g, 12.0);
    EXPECT_LT(r.peak_sigma_nl_g, 22.0);
}

TEST(CovarianceHoming, SaturationProbabilityGaussianTail) {
    // n_available = σ_nL (1-σ) ⇒ P(|n_L| > n) = erfc(1/√2) ≈ 0.3173
    // (Ch.5 "32 % probability of acceleration saturation").
    EXPECT_NEAR(jd::prob_acceleration_saturation(15.0, 15.0), 0.3173, 1e-3);
    // 2-σ capability (n = 2σ) ⇒ ≈ 4.55 %.
    EXPECT_NEAR(jd::prob_acceleration_saturation(15.0, 30.0), 0.0455, 1e-3);
    // 3-σ capability ⇒ ≈ 0.27 %.
    EXPECT_NEAR(jd::prob_acceleration_saturation(10.0, 30.0), 0.0027, 5e-4);
}

TEST(CovarianceHoming, SaturationProbabilityEdgeCases) {
    EXPECT_EQ(jd::prob_acceleration_saturation(0.0, 15.0), 0.0);   // no demand
    EXPECT_EQ(jd::prob_acceleration_saturation(15.0, 0.0), 1.0);   // no capability
    EXPECT_EQ(jd::prob_acceleration_saturation(-1.0, 15.0), 0.0);  // bad σ → no risk
    const Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_EQ(jd::prob_acceleration_saturation(kNaN, 15.0), 0.0);
    EXPECT_EQ(jd::prob_acceleration_saturation(15.0, kNaN), 1.0);
}

TEST(CovarianceHoming, RejectsBadParams) {
    jd::HomingLoopParams p{};
    p.tau_s = 0.0;
    EXPECT_THROW(jd::analyze_covariance_homing(p), jd::CovarianceHomingError);
    p = jd::HomingLoopParams{};
    p.flight_time_s = -1.0;
    EXPECT_THROW(jd::analyze_covariance_homing(p), jd::CovarianceHomingError);
}

TEST(CovarianceHoming, Deterministic) {
    jd::HomingLoopParams p{};
    auto a = jd::analyze_covariance_homing(p);
    auto b = jd::analyze_covariance_homing(p);
    EXPECT_EQ(a.sigma_miss, b.sigma_miss);
    EXPECT_EQ(a.peak_sigma_nl, b.peak_sigma_nl);
}
