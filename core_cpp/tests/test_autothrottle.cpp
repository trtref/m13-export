/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_autothrottle.cpp — J-ATH.2.1 speed-hold PI law.
//
// @req SR-CTL-AUTOTHROTTLE-001 SR-CTL-AUTOTHROTTLE-002 SR-CTL-AUTOTHROTTLE-003

#include "jihad/gnc/autothrottle.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

using jihad::gnc::Autothrottle;
using jihad::gnc::AutothrottleConfig;

namespace {
AutothrottleConfig cfg(double target = 0.8) {
    AutothrottleConfig c;
    c.target_mach = target;
    c.kp = 2.0;
    c.ki = 0.5;
    c.throttle_min = 0.0;
    c.throttle_max = 1.0;
    return c;
}
}  // namespace

// --- Below target ⇒ commands more throttle; above ⇒ less (SR-...-001) --------
TEST(Autothrottle, SignOfResponse) {
    Autothrottle at(cfg(0.8));
    const double slow = at.compute(/*mach=*/0.5, 0.01);  // below target
    Autothrottle at2(cfg(0.8));
    const double fast = at2.compute(/*mach=*/1.1, 0.01); // above target
    EXPECT_GT(slow, fast);            // slower ⇒ more throttle
    EXPECT_GT(slow, 0.0);
}

// --- Output always saturated to [min, max] (SR-...-001) ----------------------
TEST(Autothrottle, OutputSaturated) {
    Autothrottle at(cfg(0.8));
    for (int i = 0; i < 100; ++i) {
        const double u = at.compute(0.1, 0.1);  // huge error → wants > 1
        EXPECT_GE(u, 0.0);
        EXPECT_LE(u, 1.0);
    }
}

// --- Baseline anchor (Rule #19): closed-loop on a first-order Mach plant
//     converges to the setpoint (the PI holds cruise speed). ---------------
TEST(Autothrottle, ConvergesOnFirstOrderPlant) {
    // Plant: mach_dot = (k_plant * throttle - mach) / tau. At throttle=1 the
    // plant tops out at k_plant Mach; the PI must find the trim throttle that
    // holds target_mach = 0.8 (which needs throttle ≈ 0.8 / k_plant).
    const double k_plant = 1.2;  // full-throttle ceiling Mach
    const double tau = 1.0;
    const double dt = 0.02;
    Autothrottle at(cfg(0.8));
    double mach = 0.0;
    for (int i = 0; i < 5000; ++i) {
        const double u = at.compute(mach, dt);
        mach += dt * (k_plant * u - mach) / tau;
    }
    EXPECT_NEAR(mach, 0.8, 0.01);                  // held the commanded Mach
    // Trim throttle ≈ target/k_plant = 0.8/1.2 ≈ 0.667.
    EXPECT_NEAR(at.last_throttle(), 0.8 / k_plant, 0.02);
}

// --- Steady state: at the setpoint the integral holds the trim (no collapse) --
TEST(Autothrottle, IntegralHoldsTrimAtSetpoint) {
    Autothrottle at(cfg(0.8));
    // Drive it to steady state on the plant, then feed exactly target Mach.
    const double k_plant = 1.0, tau = 1.0, dt = 0.02;
    double mach = 0.0;
    for (int i = 0; i < 4000; ++i) {
        const double u = at.compute(mach, dt);
        mach += dt * (k_plant * u - mach) / tau;
    }
    // At exactly target, the P term is 0 but the integral keeps thrust on.
    const double u_at_target = at.compute(0.8, dt);
    EXPECT_GT(u_at_target, 0.5);  // trim ≈ 0.8, NOT zero (engine stays lit)
}

// --- Rule #19 baseline anchor: speed-hold PI on the reference first-order
//     airspeed-lag plant. The two anchored quantities are PUBLISHED analytic
//     truths (external — NOT a re-encoding of the JIHAD trajectory):
//       (1) zero steady-state error      (PI integral action — Astrom-Murray
//                                          "Feedback Systems" Ch.11)
//       (2) trim throttle = target/k_plant (steady-state plant inversion)
//     Speed-hold autothrottle structure: Stevens, Lewis & Johnson "Aircraft
//     Control and Simulation" 3rd ed Ch.4. See BASELINE_REGISTRY.yaml ::
//     autothrottle-first-order-mach-hold. ----------------------------------
TEST(Autothrottle, BaselineAnchorSpeedHold) {
    // Reference speed plant: mach_dot = (k_plant*throttle - mach)/tau.
    const double k_plant = 1.25;  // full-throttle ceiling Mach (analytic)
    const double tau = 1.5;       // airspeed-lag time constant (s)
    const double dt = 0.02;
    const double target = 0.80;
    Autothrottle at(cfg(target));
    double mach = 0.0;
    // ~120 s >> tau: drive the closed loop to steady state.
    for (int i = 0; i < 6000; ++i) {
        const double u = at.compute(mach, dt);
        mach += dt * (k_plant * u - mach) / tau;
    }
    // (1) zero steady-state error — registry tolerance <= 0.01.
    EXPECT_NEAR(mach, target, 0.01);
    // (2) trim throttle = target / k_plant — registry tolerance <= 0.02.
    EXPECT_NEAR(at.last_throttle(), target / k_plant, 0.02);
}

// --- Adversarial: NaN/Inf mach or dt ⇒ HOLD last throttle (Rule #12) ---------
TEST(Autothrottle, AdversarialHoldsLast) {
    Autothrottle at(cfg(0.8));
    const double good = at.compute(0.6, 0.01);
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    EXPECT_EQ(at.compute(nan, 0.01), good);   // bad mach ⇒ hold
    EXPECT_EQ(at.compute(0.6, nan), good);    // bad dt ⇒ hold
    EXPECT_EQ(at.compute(0.6, -0.01), good);  // non-positive dt ⇒ hold
    EXPECT_EQ(at.compute(0.6, 0.0), good);
    const double after = at.compute(inf, 0.01);
    EXPECT_TRUE(std::isfinite(after));
}

// --- Determinism (Rule #20): identical inputs ⇒ bit-identical outputs --------
TEST(Autothrottle, Deterministic) {
    Autothrottle a(cfg(0.85));
    Autothrottle b(cfg(0.85));
    double ma = 0.3, mb = 0.3;
    for (int i = 0; i < 200; ++i) {
        const double ua = a.compute(ma, 0.02);
        const double ub = b.compute(mb, 0.02);
        EXPECT_EQ(ua, ub);
        ma += 0.02 * (1.0 * ua - ma);
        mb += 0.02 * (1.0 * ub - mb);
        EXPECT_EQ(ma, mb);
    }
}

// --- reset() clears integral + last throttle --------------------------------
TEST(Autothrottle, Reset) {
    Autothrottle at(cfg(0.8));
    for (int i = 0; i < 50; ++i) at.compute(0.4, 0.05);
    EXPECT_GT(at.integral(), 0.0);
    at.reset();
    EXPECT_EQ(at.integral(), 0.0);
    EXPECT_EQ(at.last_throttle(), 0.0);
}

// --- ctor rejects an inverted throttle band (Rule #13 fail-loud) ------------
TEST(Autothrottle, RejectsBadConfig) {
    AutothrottleConfig bad = cfg();
    bad.throttle_min = 1.0;
    bad.throttle_max = 0.0;  // inverted
    EXPECT_THROW(Autothrottle{bad}, std::invalid_argument);
}

// ---------------------------------------------------------------------------
// J-SIM-AUTOTHROTTLE-DEADBAND (2026-06-03) — Mach deadband closure.
// ---------------------------------------------------------------------------

// --- deadband_mach = 0 (DEFAULT) ⇒ bit-exact pre-J-SIM-AUTOTHROTTLE-DEADBAND
TEST(AutothrottleDeadband, DefaultZeroIsBitExactLegacy) {
    // Two controllers with identical config except `deadband_mach` (default 0
    // vs explicit 0). Both must produce bit-identical commands across a long
    // trajectory — the strict-positivity guard in compute() short-circuits the
    // deadband branch for `deadband_mach == 0` (Rule #20).
    AutothrottleConfig c_default = cfg(0.8);  // deadband_mach = 0.0 by default
    AutothrottleConfig c_explicit_zero = cfg(0.8);
    c_explicit_zero.deadband_mach = 0.0;

    Autothrottle a(c_default);
    Autothrottle b(c_explicit_zero);

    double m = 0.3;
    for (int i = 0; i < 500; ++i) {
        const double u_a = a.compute(m, 0.02);
        const double u_b = b.compute(m, 0.02);
        EXPECT_EQ(u_a, u_b)
            << "tick " << i << ": deadband=0 must equal legacy behaviour bit-exact";
        // simple plant step
        m += 0.02 * (1.0 * u_a - m);
    }
}

// --- deadband_mach > 0 + |err| ≤ deadband ⇒ HOLD last throttle, no integral update
TEST(AutothrottleDeadband, HoldsThrottleInsideDeadband) {
    AutothrottleConfig c = cfg(/*target=*/0.8);
    c.deadband_mach = 0.05;  // 5% Mach deadband
    Autothrottle at(c);

    // 1. Drive the controller with a large error to build up integral + last_throttle_.
    for (int i = 0; i < 50; ++i) at.compute(/*mach=*/0.4, 0.02);
    const double trim_throttle = at.last_throttle();
    const double trim_integral = at.integral();
    EXPECT_GT(trim_throttle, 0.0);
    EXPECT_GT(trim_integral, 0.0);

    // 2. Now sit inside the deadband at err = 0.02 (|err| < 0.05).
    //    The controller MUST hold the last throttle + NOT touch the integral.
    for (int i = 0; i < 100; ++i) {
        const double u = at.compute(/*mach=*/0.78, 0.02);  // err = +0.02 inside deadband
        EXPECT_EQ(u, trim_throttle)
            << "tick " << i << ": inside deadband must return last_throttle_ verbatim";
    }
    EXPECT_EQ(at.integral(), trim_integral)
        << "integral must NOT be updated inside the deadband";
    EXPECT_EQ(at.last_throttle(), trim_throttle);
}

// --- deadband_mach > 0 + |err| > deadband ⇒ normal PI response (no freeze)
TEST(AutothrottleDeadband, OutsideDeadbandActsNormally) {
    AutothrottleConfig c = cfg(/*target=*/0.8);
    c.deadband_mach = 0.05;
    Autothrottle at_db(c);

    AutothrottleConfig c_no_db = cfg(/*target=*/0.8);
    Autothrottle at_no_db(c_no_db);

    // err = 0.4 ≫ deadband=0.05 ⇒ both controllers must produce identical
    // outputs (the deadband branch is never taken).
    for (int i = 0; i < 50; ++i) {
        const double u_db = at_db.compute(/*mach=*/0.4, 0.02);
        const double u_no_db = at_no_db.compute(/*mach=*/0.4, 0.02);
        EXPECT_EQ(u_db, u_no_db)
            << "tick " << i << ": outside deadband must equal no-deadband bit-exact";
    }
}

// --- ctor rejects negative or NaN deadband_mach (Rule #13 fail-loud)
TEST(AutothrottleDeadband, CtorRejectsBadDeadband) {
    AutothrottleConfig c = cfg();
    c.deadband_mach = -0.01;
    EXPECT_THROW(Autothrottle{c}, std::invalid_argument);

    AutothrottleConfig c2 = cfg();
    c2.deadband_mach = std::numeric_limits<double>::quiet_NaN();
    EXPECT_THROW(Autothrottle{c2}, std::invalid_argument);
}

// --- Deadband-aware convergence: PI still drives Mach to within ±deadband
TEST(AutothrottleDeadband, ConvergesWithinDeadbandOnFirstOrderPlant) {
    const double k_plant = 1.0;
    const double tau = 1.5;
    const double dt = 0.02;
    const double target = 0.80;
    AutothrottleConfig c = cfg(target);
    c.deadband_mach = 0.02;  // tight deadband
    Autothrottle at(c);
    double mach = 0.0;
    for (int i = 0; i < 6000; ++i) {
        const double u = at.compute(mach, dt);
        mach += dt * (k_plant * u - mach) / tau;
    }
    // The PI must converge to within the deadband (it can't do better than the
    // deadband by design — once inside, the integrator freezes).
    EXPECT_LE(std::abs(mach - target), 0.02 + 1e-6);
}
