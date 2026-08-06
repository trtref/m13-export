// SPDX-License-Identifier: Apache-2.0
// test_altitude_hold.cpp — vertical-plane altitude-hold PD+trim law.
//
// @req SR-CTL-ALTHOLD-001 SR-CTL-ALTHOLD-002 SR-CTL-ALTHOLD-003

#include "jihad/gnc/altitude_hold.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <limits>

using jihad::gnc::AltitudeHold;
using jihad::gnc::AltitudeHoldConfig;

namespace {
AltitudeHoldConfig cfg(double target_m = 1000.0, double k_i = 0.0) {
    AltitudeHoldConfig c;
    c.target_altitude_m = target_m;
    c.k_alt = 0.002;
    c.k_vz = 0.02;
    c.k_i = k_i;
    c.alpha_trim_rad = 0.05236;     // ~3 deg
    c.max_alpha_rad = 0.2618;       // ~15 deg
    c.integral_clamp_rad = 0.2618;
    return c;
}

double clamp(double x, double lo, double hi) {
    return std::max(lo, std::min(hi, x));
}
}  // namespace

// --- Below the hold ⇒ commands more α; above ⇒ less (SR-...-001) -------------
TEST(AltitudeHold, SignOfResponse) {
    AltitudeHold ah(cfg(1000.0));
    const double below = ah.compute(/*alt=*/900.0, /*vz=*/0.0, 0.01);  // below hold
    AltitudeHold ah2(cfg(1000.0));
    const double above = ah2.compute(/*alt=*/1100.0, /*vz=*/0.0, 0.01);  // above hold
    EXPECT_GT(below, above);                 // below ⇒ pull nose up (more α)
    EXPECT_GT(below, ah.config().alpha_trim_rad);  // above trim when below hold
}

// --- Output always saturated to [-max, +max] (SR-...-001, Rule #32) ----------
TEST(AltitudeHold, OutputSaturated) {
    AltitudeHold ah(cfg(10000.0));
    for (int i = 0; i < 100; ++i) {
        const double a = ah.compute(/*alt=*/0.0, /*vz=*/0.0, 0.1);  // huge error
        EXPECT_GE(a, -0.2618);
        EXPECT_LE(a, 0.2618);
    }
}

// --- Baseline anchor (Rule #19): closed loop on a first-order vertical plant
//     converges to the hold altitude AND the integral finds the steady trim α.
//     Plant: altitude integrates −vz; vz lags (first order) toward a commanded
//     climb rate set by (α − alpha_for_level) — a stable first-order altitude
//     regulator. At steady state err→0, vz→0, so α → alpha_for_level and the
//     integral holds (alpha_for_level − alpha_trim). ----------------------
TEST(AltitudeHold, ConvergesAndIntegralFindsTrim) {
    const double k_climb = 15.0;        // m/s steady climb rate per rad of α excess
    const double alpha_for_level = 0.10;  // α the plant needs for level flight (rad)
    const double tau_vz = 0.8;          // vertical-rate lag (s)
    const double dt = 0.02;
    const double target = 1000.0;
    AltitudeHoldConfig c = cfg(target, /*k_i=*/0.001);
    AltitudeHold ah(c);

    double alt = 950.0;        // start 50 m below the hold
    double vz_down = 0.0;      // +descending
    const double initial_err = std::abs(target - alt);
    for (int i = 0; i < 50000; ++i) {  // ~1000 s ≫ all loop time constants
        const double alpha = ah.compute(alt, vz_down, dt);
        const double vz_cmd = -k_climb * (alpha - alpha_for_level);  // climb ⇒ −vz
        vz_down += dt * (vz_cmd - vz_down) / tau_vz;
        alt += dt * (-vz_down);
    }
    const double final_err = std::abs(target - alt);
    EXPECT_LT(final_err, 2.0);                       // held the commanded altitude
    EXPECT_LT(final_err, 0.05 * initial_err);        // error shrank ≫ 20×
    // Integral converged to the steady trim α offset (alpha_for_level − trim).
    EXPECT_NEAR(ah.integral(), alpha_for_level - c.alpha_trim_rad, 0.003);
}

// --- Anti-windup: sustained large error ⇒ integral clamped (SR-...-002) ------
TEST(AltitudeHold, AntiWindupClamp) {
    AltitudeHoldConfig c = cfg(/*target=*/100000.0, /*k_i=*/0.001);
    AltitudeHold ah(c);
    // Altitude pinned far below the hold ⇒ a relentless positive error winds the
    // integral up; it must saturate at +integral_clamp_rad, never beyond.
    for (int i = 0; i < 500; ++i) ah.compute(/*alt=*/0.0, /*vz=*/0.0, 0.02);
    EXPECT_EQ(ah.integral(), c.integral_clamp_rad);  // clamped exactly
}

// --- Adversarial: NaN/Inf altitude/vz or dt ≤ 0 ⇒ HOLD last α (Rule #12) -----
TEST(AltitudeHold, AdversarialHoldsLast) {
    AltitudeHold ah(cfg(1000.0));
    const double good = ah.compute(/*alt=*/900.0, /*vz=*/1.0, 0.01);
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    EXPECT_EQ(ah.compute(nan, 1.0, 0.01), good);   // bad altitude ⇒ hold
    EXPECT_EQ(ah.compute(900.0, inf, 0.01), good); // bad vz ⇒ hold
    EXPECT_EQ(ah.compute(900.0, 1.0, nan), good);  // bad dt ⇒ hold
    EXPECT_EQ(ah.compute(900.0, 1.0, 0.0), good);  // dt = 0 ⇒ hold
    EXPECT_EQ(ah.compute(900.0, 1.0, -0.01), good);  // dt < 0 ⇒ hold
    const double after = ah.compute(inf, nan, 0.01);
    EXPECT_TRUE(std::isfinite(after));             // never returns NaN
    EXPECT_EQ(after, good);
}

// --- Determinism (Rule #20): identical inputs ⇒ bit-identical outputs --------
TEST(AltitudeHold, Deterministic) {
    AltitudeHold a(cfg(1000.0, /*k_i=*/0.001));
    AltitudeHold b(cfg(1000.0, /*k_i=*/0.001));
    double alt_a = 900.0, vz_a = 0.0;
    double alt_b = 900.0, vz_b = 0.0;
    for (int i = 0; i < 300; ++i) {
        const double ua = a.compute(alt_a, vz_a, 0.02);
        const double ub = b.compute(alt_b, vz_b, 0.02);
        EXPECT_EQ(ua, ub);
        // Identical first-order plant on both → states must stay bit-identical.
        const double vc_a = -15.0 * (ua - 0.10);
        const double vc_b = -15.0 * (ub - 0.10);
        vz_a += 0.02 * (vc_a - vz_a) / 0.8;
        vz_b += 0.02 * (vc_b - vz_b) / 0.8;
        alt_a += 0.02 * (-vz_a);
        alt_b += 0.02 * (-vz_b);
        EXPECT_EQ(vz_a, vz_b);
        EXPECT_EQ(alt_a, alt_b);
    }
}

// --- Bit-exact PD: with k_i = 0 the output is pure PD + trim (SR-...-003) -----
TEST(AltitudeHold, BitExactPurePd) {
    AltitudeHoldConfig c = cfg(/*target=*/1000.0, /*k_i=*/0.0);
    AltitudeHold ah(c);
    const double alt = 950.0;  // err = +50
    const double vz = 1.0;     // descending
    const double err = c.target_altitude_m - alt;
    const double expected = clamp(c.alpha_trim_rad + c.k_alt * err - c.k_vz * vz,
                                  -c.max_alpha_rad, c.max_alpha_rad);
    EXPECT_EQ(ah.compute(alt, vz, 0.01), expected);  // pure PD, integral stays 0
    EXPECT_EQ(ah.integral(), 0.0);
}

// --- reset() clears integral + restores the baseline trim α ------------------
TEST(AltitudeHold, Reset) {
    AltitudeHoldConfig c = cfg(1000.0, /*k_i=*/0.001);
    AltitudeHold ah(c);
    for (int i = 0; i < 50; ++i) ah.compute(/*alt=*/800.0, /*vz=*/0.0, 0.05);
    EXPECT_GT(ah.integral(), 0.0);
    ah.reset();
    EXPECT_EQ(ah.integral(), 0.0);
    EXPECT_EQ(ah.last_alpha(), c.alpha_trim_rad);  // back to baseline trim
}

// --- ctor rejects a non-positive stall guard (Rule #13 fail-loud) -----------
TEST(AltitudeHold, RejectsBadConfig) {
    AltitudeHoldConfig bad = cfg();
    bad.max_alpha_rad = 0.0;  // no stall guard
    EXPECT_THROW(AltitudeHold{bad}, std::invalid_argument);
    AltitudeHoldConfig bad2 = cfg();
    bad2.integral_clamp_rad = -1.0;  // negative anti-windup bound
    EXPECT_THROW(AltitudeHold{bad2}, std::invalid_argument);
}
