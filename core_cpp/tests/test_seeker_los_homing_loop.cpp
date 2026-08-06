// SPDX-License-Identifier: Apache-2.0
//
// test_seeker_los_homing_loop.cpp — Zarchan Ch.7 system-level homing-loop
// noise/bandwidth coverage (J-R7.CH7.3).
//
// WHY THIS FILE EXISTS (the gap it closes):
//   The component tests (test_seeker_los_model / test_fading_memory_filter)
//   lock the seeker + two-state filter in ISOLATION. The PRODUCTION closed-loop
//   default is the IDEAL noise-free LOS rate (seeker opt-in, Rule #20
//   determinism + bit-exact baselines), and through build_default_simulator the
//   FlightPhaseManager gates proportional navigation OFF (T/W < 2·G0 → every
//   "PN" 6-DOF run is silently ballistic — see test_closed_loop_guided_
//   intercept.cpp HONESTY NOTE). So Chapter 7's SYSTEM-level phenomena — the
//   effect of seeker NOISE and filter/sample BANDWIDTH on the MISS DISTANCE —
//   were not exercised by any default (CI) test.
//
//   Zarchan Ch.7 itself does NOT use a 6-DOF model: Listings 7.1/7.2 are a
//   2-D point-mass homing loop — continuous plant integrated at a small step H,
//   the seeker measurement + digital filter + PN command updated at the slower
//   sample time Ts (with a zero-order hold), Ts/H a large integer. This file
//   reproduces THAT loop, driving the REAL SeekerLosModel (the Ch.7 seeker) +
//   FadingMemoryFilter2 (the Ch.7 two-state estimator) so the noise/bandwidth
//   effects ARE locked in CI, deterministically (Rule #20 — fixed seeds).
//
// The PN command in the planar reduction is the Zarchan Listing 7.1 scalar
// n_c = N'·V_c·λ̇ (the full vector PN law a = N·V_c·(ω×R̂) collapses to this in
// the plane; the full law is anchored separately in test_engagement_2d.cpp,
// Rule #23 — no duplicated PN here beyond the trivial scalar form). The unit
// under test is the SEEKER CHAIN's effect on the loop, not PN.
//
// Coverage (Rule #29 essential — adversarial/determinism + Rule #19 trend
// anchor to the chapter's figures):
//   A. Determinism (Rule #20) — fixed seed ⇒ bit-identical miss.
//   B. The seeker imperfection is REAL — noisy miss ≠ ideal (noise-free) miss.
//   C. Noise → miss dispersion (Fig 7.4) — Monte-Carlo: σ↑ ⇒ miss-std↑.
//   D. Filter bandwidth (Fig 7.18) — a faster filter (lower β) ⇒ less
//      maneuver-induced lag/miss than a sluggish one (higher β).
//   (The sampling-rate effect, Figs 7.20-7.22, is locked at the filter level in
//    test_fading_memory_filter.cpp — see the NOTE before test D below.)
//
// CATEGORY: design_only (verification harness — never flies; Rule #6)

#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <optional>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/seeker_los_model.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::sim::sensor_models::SeekerLosConfig;
using jihad::sim::sensor_models::SeekerLosModel;

namespace {

// ── Zarchan Ch.7 Listing 7.1 planar homing loop ───────────────────────────
//
// Crossrange separation Y and rate YD (the only integrated states — downrange
// is decoupled, the range closes at a constant V_c so RTM = V_c·tgo). The
// target flies a constant crossrange maneuver XNT; the missile counters with
// the PN command XNC. The seeker measures the (noisy) line-of-sight and the
// two-state filter derives the LOS rate the command consumes.
//
//   geometry embedded in NED z=0:  R = (RTM, Y, 0), V_rel = (−V_c, YD, 0)
//   ⇒ ω_LOS,z = (RTM·YD + Y·V_c)/|R|²  ≈  λ̇   (the seeker measures this)
//   command:  XNC = N'·V_c·λ̇_meas        (Listing 7.1 scalar PN)
//   plant:    Ÿ = XNT − XNC              (continuous, step H)
struct HomingResult {
    Scalar miss = 0.0;       // |Y| near intercept (m)
    Scalar peak_cmd = 0.0;   // max |XNC| over the flight (m/s²)
};

constexpr Scalar kVc = 1000.0;   // closing velocity (m/s)
constexpr Scalar kTf = 5.0;      // flight time (s) ⇒ RTM(0) = 5000 m
constexpr Scalar kNavRatio = 4.0;
constexpr Scalar kTgoStop = 0.1;  // stop before the terminal 1/RTM singularity

// Fly one engagement. `seeker_cfg == nullopt` ⇒ the IDEAL loop (the true
// analytic λ̇, no noise, no filter — the production default). Otherwise the
// REAL SeekerLosModel drives the loop (noisy angle → two-state filter → λ̇).
HomingResult fly(const std::optional<SeekerLosConfig>& seeker_cfg,
                 std::uint64_t seed, Scalar Ts, Scalar target_accel) {
    std::mt19937_64 rng(seed);
    std::optional<SeekerLosModel> seeker;
    if (seeker_cfg.has_value()) seeker.emplace(*seeker_cfg, rng);

    const Scalar H = Ts / 50.0;  // Ts/H = 50 (Zarchan large-integer ratio)
    Scalar Y = 0.0;
    Scalar YD = 0.0;
    Scalar XNC = 0.0;  // PN command, zero-order-held between samples
    HomingResult out;
    Scalar t = 0.0;
    Scalar s = Ts;  // force a guidance sample on the first tick

    while (t < kTf - kTgoStop) {
        const Scalar tgo = kTf - t;
        const Scalar RTM = kVc * tgo;
        if (s >= Ts - 1e-12) {  // discrete seeker + guidance sample (ZOH)
            s = 0.0;
            Scalar omega_z;
            if (seeker.has_value()) {
                const Vector3 R_ned(RTM, Y, 0.0);
                const Vector3 V_rel(-kVc, YD, 0.0);
                omega_z = seeker->measure(R_ned, V_rel, Ts, rng).z();
            } else {
                omega_z = (YD * RTM + Y * kVc) / (RTM * RTM);  // true λ̇
            }
            XNC = kNavRatio * kVc * omega_z;
            if (std::abs(XNC) > out.peak_cmd) out.peak_cmd = std::abs(XNC);
        }
        const Scalar YDD = target_accel - XNC;  // continuous plant, step H
        YD += YDD * H;
        Y += YD * H;
        t += H;
        s += H;
    }
    out.miss = std::abs(Y);
    return out;
}

Scalar mean(const std::vector<Scalar>& v) {
    Scalar m = 0.0;
    for (Scalar x : v) m += x;
    return m / static_cast<Scalar>(v.size());
}

Scalar stddev(const std::vector<Scalar>& v) {
    if (v.size() < 2) return 0.0;
    const Scalar m = mean(v);
    Scalar acc = 0.0;
    for (Scalar x : v) acc += (x - m) * (x - m);
    return std::sqrt(acc / static_cast<Scalar>(v.size() - 1));
}

SeekerLosConfig seeker_cfg(Scalar sigma_rad, Scalar beta) {
    SeekerLosConfig c;
    c.angle_noise_sigma_rad = sigma_rad;
    c.los_rate_filter_beta = beta;
    return c;
}

}  // namespace

// =====================================================================
// A. Determinism (Rule #20) — fixed seed ⇒ bit-identical miss.
// =====================================================================
TEST(SeekerLosHomingLoop, DeterministicForSameSeed) {
    const auto cfg = seeker_cfg(1e-3, 0.8);
    const HomingResult a = fly(cfg, /*seed=*/4242, /*Ts=*/0.1, /*XNT=*/30.0);
    const HomingResult b = fly(cfg, /*seed=*/4242, /*Ts=*/0.1, /*XNT=*/30.0);
    EXPECT_EQ(a.miss, b.miss);  // bit-identical, not approximate
    EXPECT_TRUE(std::isfinite(a.miss));
    EXPECT_GT(a.peak_cmd, 0.0);  // the loop actually commanded
}

// =====================================================================
// B. The seeker imperfection is REAL — a noisy seeker produces a different
//    miss than the ideal noise-free loop (Ch.7's central premise: the LOS
//    measurement is corrupted, so the ideal-loop miss is optimistic).
// =====================================================================
TEST(SeekerLosHomingLoop, NoisySeekerDivergesFromIdealLoop) {
    const HomingResult ideal = fly(std::nullopt, 0, 0.1, 30.0);
    const HomingResult noisy = fly(seeker_cfg(2e-3, 0.8), 7, 0.1, 30.0);
    ASSERT_TRUE(std::isfinite(ideal.miss) && std::isfinite(noisy.miss));
    // The seeker imperfection moves the miss by a meaningful amount.
    EXPECT_GT(std::abs(noisy.miss - ideal.miss), 0.5)
        << "noisy=" << noisy.miss << " ideal=" << ideal.miss;
}

// =====================================================================
// C. Noise → miss DISPERSION (Zarchan Fig 7.4 — Monte-Carlo miss std). More
//    seeker angle noise ⇒ a larger spread of miss across noise streams.
// =====================================================================
TEST(SeekerLosHomingLoop, MoreNoiseRaisesMonteCarloMissDispersion) {
    constexpr int kRuns = 30;  // Zarchan uses 50; 30 is enough for the trend
    auto dispersion = [](Scalar sigma_rad) {
        std::vector<Scalar> miss;
        miss.reserve(kRuns);
        for (int i = 0; i < kRuns; ++i) {
            // Distinct seed per flight (different noise stream — Fig 7.4).
            miss.push_back(
                fly(seeker_cfg(sigma_rad, 0.8), 1000 + i, 0.1, 30.0).miss);
        }
        return stddev(miss);
    };
    const Scalar s_quiet = dispersion(1e-3);  // 1 mrad
    const Scalar s_loud = dispersion(4e-3);   // 4 mrad
    EXPECT_GT(s_quiet, 0.0);  // noise induces a real dispersion (Fig 7.4)
    EXPECT_GT(s_loud, s_quiet)
        << "louder seeker must disperse the miss more (s_loud=" << s_loud
        << " s_quiet=" << s_quiet << ")";
}

// NOTE on the sampling-rate effect (Zarchan Figs 7.20-7.22): "increasing the
// sampling rate makes the fading memory filter faster" is a property of the
// dt-agnostic two-state filter (its absolute time constant ≈ Ts·β/(1−β) shrinks
// with Ts). The SYSTEM-level Ts→miss trend Zarchan plots requires the fuller
// homing-loop dynamics (flight-control lag) his Fig 7.1 carries; in this
// minimal linearized loop the constant-maneuver miss is governed by N' and a
// faster filter can push the loop toward oscillation, so a Ts→miss assertion is
// NOT robust here (Rule #15 — not forced). The robust, faithful home for the
// sampling-bandwidth effect is the filter property itself, locked in
// test_fading_memory_filter.cpp::FinerDtIsFasterInAbsoluteTime (Fig 7.20).

// =====================================================================
// E. Filter BANDWIDTH (Zarchan Fig 7.18) — a faster filter (lower β) tracks
//    the target maneuver with less lag than a sluggish one (higher β), so it
//    yields a smaller maneuver-induced miss. Noise OFF ⇒ deterministic,
//    isolates the β-lag effect (the system-level converse of the component
//    "higher β = less noise" of Fig 7.3).
// =====================================================================
TEST(SeekerLosHomingLoop, FasterFilterReducesManeuverMissThanSluggish) {
    const HomingResult fast = fly(seeker_cfg(0.0, 0.3), 0, 0.1, 30.0);
    const HomingResult slow = fly(seeker_cfg(0.0, 0.9), 0, 0.1, 30.0);
    ASSERT_TRUE(std::isfinite(fast.miss) && std::isfinite(slow.miss));
    EXPECT_LT(fast.miss, slow.miss)
        << "a faster (lower-β) filter must lag the maneuver less (fast="
        << fast.miss << " slow=" << slow.miss << ")";
}
