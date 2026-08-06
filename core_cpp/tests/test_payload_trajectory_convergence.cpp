/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_payload_trajectory_convergence.cpp — Rule #34 dt-halving + energy-
// conservation + adversarial fixture for `core_cpp/src/sim/payload_trajectory.cpp`.
//
// Founded 2026-06-02 (J-R7.CH1.A.2 — Zarchan Ch.1 closure plan Wave 2). The
// approximation registry historically declared this entry as
// `payload_trajectory_euler` / `integrator: Forward Euler (O(h))`, but the
// runtime physics in `payload_trajectory.cpp:34-82` already uses classical
// RK4 (the `#include "jihad/dynamics/rk4_integrator.hpp"` and the literal
// `rk4_step(...)` call confirm this). The session's Rule #15 root-cause check
// reconciled the drift: the registry entry is renamed `_euler → _rk4`, the
// integrator label updated, and the error budget tightened from ±10% to ±2%.
// This file is the machine-checked fidelity contract the Ch.1 §"Numerical
// Integration of Differential Equations" page-5 «halve h and compare» recipe
// demands for any non-trivial integrator (Rule #34).
//
// CATEGORY: design_only (the file under test is `flight_optional` per
// payload_trajectory.hpp:6, but this convergence fixture itself is pure
// numerical analysis with no flight consumer — it runs at host-test time only).
//
// @req SR-DSN-MULTISTAGE-MIRV-001
//
// Pairing:
//   - test_payload_trajectory.cpp (functional / behaviour tests — already
//     includes one quick `Rk4ConvergesUnderStepHalving` smoke check at
//     5-second / 3-dt resolution; this file is the comprehensive 5-dt
//     convergence proof + energy conservation invariant + adversarial gate).
//   - test_design_ballistic_convergence.cpp (the sibling pattern this file
//     follows — Ch.1 dt-halving applied to the design-time estimator).
//   - test_rk4_convergence.cpp (Richardson order p∈[3.5, 4.5] proof for the
//     underlying `rk4_step` template on analytical ODEs).
//
// IEEE 754 audit (Rule #12, test-side):
//   - All scalar comparisons that follow potentially-divergent integration
//     check `std::isfinite` on the result first; NaN would fail the
//     subsequent `EXPECT_LT` by IEEE-754 false-on-NaN semantics, but the
//     explicit `ASSERT(allFinite())` makes the failure mode loud.
//   - The energy ratio uses `m * g * h_initial` as the denominator, which
//     is a strictly-positive named constant (no zero-divisor risk).
//   - The adversarial test (AdversarialNegativeDtRejected) is the explicit
//     Rule #12 fixture — confirms the documented `if (dt <= 0.0) return;`
//     guard in `payload_trajectory.cpp:36`.

#include "jihad/sim/payload_trajectory.hpp"
#include "jihad/common/types.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cmath>

using jihad::Scalar;
using jihad::Vector3;
using jihad::sim::PayloadTrajectory;

namespace {

// ─────────────────────────────────────────────────────────────────────────────
// Helper: integrate a single ballistic trajectory at the given dt until the
// payload impacts or a hard step ceiling is reached (the ceiling protects the
// test runtime against a hypothetical regression that breaks impact detection).
// ─────────────────────────────────────────────────────────────────────────────
constexpr int kStepCeiling = 600'000;  // dt=1e-3 × 600s upper bound

PayloadTrajectory integrate_to_impact(Scalar dt,
                                       const Vector3& parent_pos,
                                       const Vector3& parent_vel,
                                       Scalar mass,
                                       Scalar rho,
                                       Scalar cd_a) {
    auto p = PayloadTrajectory::spawn(
        "convergence", parent_pos, parent_vel, Vector3::Zero(), mass);
    int steps = 0;
    while (p.active && steps < kStepCeiling) {
        p.step(dt, rho, cd_a);
        ++steps;
    }
    return p;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────────────
// Test 1 — Ballistic impact point converges under dt-halving.
//
// Zarchan Ch.1 page-5 «halve h and compare» recipe formalised as CI gate. We
// drop a 10 kg payload from 30 km AGL with initial velocity (200 m/s N, 100 m/s
// E, -50 m/s D) through a moderate atmosphere (rho=0.5, cd_a=0.01). The impact
// position is the integration's natural terminal observable. Halving dt should
// shrink the relative error vs the dt=1e-3 reference monotonically (within a
// small slack for discrete impact-detection sampling) and the coarsest dt must
// stay within the registry's declared ±2% budget.
// ─────────────────────────────────────────────────────────────────────────────
TEST(PayloadTrajectoryConvergence, BallisticImpactPointConvergesUnderHalving) {
    const Vector3 parent_pos(0.0, 0.0, -30000.0);  // 30 km AGL (NED z=-30000)
    const Vector3 parent_vel(200.0, 100.0, -50.0);  // N + E horizontal + slight up
    const Scalar mass = 10.0;                       // 10 kg payload
    const Scalar rho  = 0.5;                        // moderate density
    const Scalar cd_a = 0.01;                       // 0.01 m² Cd·A

    const std::array<Scalar, 5> dts = {0.1, 0.05, 0.025, 0.0125, 0.001};
    std::array<Vector3, 5> impacts{};
    for (size_t i = 0; i < dts.size(); ++i) {
        const auto traj = integrate_to_impact(
            dts[i], parent_pos, parent_vel, mass, rho, cd_a);
        ASSERT_TRUE(traj.impacted)
            << "payload did not impact at dt=" << dts[i]
            << " (active=" << traj.active << ")";
        ASSERT_TRUE(traj.impact_pos_ned.allFinite())
            << "impact_pos_ned non-finite at dt=" << dts[i];
        impacts[i] = traj.impact_pos_ned;
    }

    const Vector3& ref = impacts[4];  // dt=0.001 converged-truth reference
    const Scalar ref_norm = ref.norm();
    ASSERT_GT(ref_norm, 1.0) << "reference impact position degenerate";

    // Relative impact-position error vs the converged reference.
    std::array<Scalar, 4> err{};
    for (size_t i = 0; i < 4; ++i) {
        err[i] = (impacts[i] - ref).norm() / ref_norm;
    }

    // Each dt halving shrinks the error vs the converged reference (within a
    // small slack — the one-tick impact-detection overshoot is O(dt) and can
    // perturb the sampled crossing instant slightly).
    constexpr Scalar kSampleSlack = 5e-4;
    EXPECT_LT(err[1], err[0] + kSampleSlack)
        << "dt halving 0.1 → 0.05 did not shrink err: " << err[1]
        << " not < " << err[0];
    EXPECT_LT(err[2], err[1] + kSampleSlack)
        << "dt halving 0.05 → 0.025 did not shrink err: " << err[2]
        << " not < " << err[1];
    EXPECT_LT(err[3], err[2] + kSampleSlack)
        << "dt halving 0.025 → 0.0125 did not shrink err: " << err[3]
        << " not < " << err[2];

    // Operator-facing absolute budget: even the coarsest dt stays well inside
    // the registry's declared ±2% (Rule #34 post-RK4 budget).
    EXPECT_LT(err[0], 0.02)
        << "coarsest (dt=0.1) impact drift vs converged = " << err[0]
        << " — exceeds Rule #34 ±2% budget";
}

// ─────────────────────────────────────────────────────────────────────────────
// Test 2 — Energy conservation is bounded under dt-halving in vacuum.
//
// Vacuum free-fall under constant gravity is a strictly quadratic-in-time
// trajectory; classical RK4 integrates polynomials of degree ≤4 EXACTLY, so
// total mechanical energy (½ m v² + m g h) should be conserved to machine
// precision regardless of dt. This is the algorithmic fingerprint that
// distinguishes RK4 from Forward Euler: Forward Euler bleeds energy on every
// step (the converted RK4 form does not).
//
// We drop a payload from 5 km AGL with zero initial velocity, no drag (rho=0
// short-circuits the drag branch in payload_trajectory.cpp:52), integrate for
// 10 seconds at dts {0.01, 0.001, 0.0001} (always staying ≥ 4 km above
// ground), and assert |ΔE/E| ≤ 1e-9 at every dt. If a future refactor
// silently regresses the integrator to first-order Euler, this assertion
// blows up immediately — Euler's energy drift on the same scenario is
// O(dt²·g²·t / (g·h)) ≈ 1e-5 at dt=0.01.
// ─────────────────────────────────────────────────────────────────────────────
TEST(PayloadTrajectoryConvergence, EnergyConservationBoundedUnderHalving) {
    constexpr Scalar mass = 10.0;
    constexpr Scalar h_initial_m = 5000.0;          // 5 km AGL
    constexpr Scalar g = jihad::constants::G0;      // 9.80665 m/s²
    constexpr Scalar t_final_s = 10.0;              // well clear of impact
    const Vector3 parent_pos(0.0, 0.0, -h_initial_m);
    const Vector3 parent_vel(0.0, 0.0, 0.0);

    // Drop / 10 s = 0.5 · 9.81 · 100 ≈ 490 m  → still ~4.5 km above ground
    ASSERT_GT(h_initial_m - 0.5 * g * t_final_s * t_final_s, 1000.0)
        << "test scenario must remain well above ground for 10 s";

    auto energy = [&](const PayloadTrajectory& p) {
        // NED convention: positive z = down, so AGL = -p.pos_ned.z()
        const Scalar h = -p.pos_ned.z();
        const Scalar v2 = p.vel_ned.squaredNorm();
        return 0.5 * mass * v2 + mass * g * h;
    };

    const Scalar e_initial = mass * g * h_initial_m;  // KE=0 at spawn

    const std::array<Scalar, 3> dts = {0.01, 0.001, 0.0001};
    for (Scalar dt : dts) {
        auto p = PayloadTrajectory::spawn(
            "energy", parent_pos, parent_vel, Vector3::Zero(), mass);
        const int n_steps = static_cast<int>(std::llround(t_final_s / dt));
        for (int k = 0; k < n_steps; ++k) {
            p.step(dt, /*rho=*/0.0, /*cd_a=*/0.0);  // vacuum
        }
        ASSERT_TRUE(p.active)
            << "payload impacted prematurely at dt=" << dt
            << " (z=" << p.pos_ned.z() << ", expected to stay airborne)";
        ASSERT_TRUE(p.pos_ned.allFinite())
            << "pos_ned non-finite at dt=" << dt;
        ASSERT_TRUE(p.vel_ned.allFinite())
            << "vel_ned non-finite at dt=" << dt;

        const Scalar e_final = energy(p);
        const Scalar rel_drift = std::abs(e_final - e_initial) / e_initial;

        // RK4 is exact for vacuum quadratic free-fall: drift should sit at
        // double-precision arithmetic accumulation (~1e-12 for ≤1e5 steps).
        // The 1e-9 bound is a generous Rule #34 gate that catches any
        // accidental regression to first-order Euler (drift ≫ 1e-9) while
        // tolerating numerical accumulation across the dt=0.0001 / 100 000
        // step run.
        EXPECT_LT(rel_drift, 1e-9)
            << "energy drift at dt=" << dt << ": |ΔE/E|=" << rel_drift
            << " (E_i=" << e_initial << ", E_f=" << e_final
            << ") — RK4 should conserve to ≪ 1e-9; if this fires, the"
            << " integrator may have regressed below 4th order.";
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Test 3 — Adversarial: dt ≤ 0 is rejected as a no-op (Rule #12).
//
// payload_trajectory.cpp:36 documents `if (dt <= 0.0) return;` as the early-
// exit guard for ill-formed inputs (negative dt is physically meaningless;
// dt=0 is an integration no-op by definition). This fixture pins both
// behaviours so a future refactor cannot silently start trying to integrate
// backwards in time or do a zero-cost-zero-effect step that nevertheless
// accidentally mutates state.
// ─────────────────────────────────────────────────────────────────────────────
TEST(PayloadTrajectoryConvergence, AdversarialNegativeDtRejected) {
    const Vector3 parent_pos(123.0, 456.0, -7890.0);
    const Vector3 parent_vel(50.0, -20.0, -10.0);
    auto p = PayloadTrajectory::spawn(
        "adv", parent_pos, parent_vel, Vector3::Zero(), /*mass=*/10.0);
    ASSERT_TRUE(p.active);
    ASSERT_FALSE(p.impacted);

    const Vector3 pos_before = p.pos_ned;
    const Vector3 vel_before = p.vel_ned;

    // Negative dt → no-op.
    p.step(/*dt=*/-1.0, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_EQ(p.pos_ned, pos_before)
        << "negative dt mutated pos_ned: " << p.pos_ned.transpose();
    EXPECT_EQ(p.vel_ned, vel_before)
        << "negative dt mutated vel_ned: " << p.vel_ned.transpose();
    EXPECT_TRUE(p.active);
    EXPECT_FALSE(p.impacted);

    // dt=0 → no-op.
    p.step(/*dt=*/0.0, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_EQ(p.pos_ned, pos_before);
    EXPECT_EQ(p.vel_ned, vel_before);
    EXPECT_TRUE(p.active);
    EXPECT_FALSE(p.impacted);

    // Sanity: a positive dt does mutate state (guards against the test
    // accidentally passing because step() is broken end-to-end).
    p.step(/*dt=*/0.01, /*rho=*/1.225, /*cd_a=*/0.5);
    EXPECT_NE(p.pos_ned, pos_before)
        << "positive dt failed to mutate state — step() may be broken,"
        << " not just the adversarial guard";
}
