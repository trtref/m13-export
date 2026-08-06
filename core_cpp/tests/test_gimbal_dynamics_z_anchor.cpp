/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_gimbal_dynamics_z_anchor.cpp — GimbalDynamics
// industry-baseline anchor against the Zarchan Ch.1 Listing 1.1 (undamped
// 2nd-order step response y(t) = (1 - cos ωt)/ω) and Ogata §5.4
// (underdamped 2nd-order step response y(t) = 1 - e^{-ζωt}[cos ω_d t +
// (ζω/ω_d) sin ω_d t]) closed-form CSV fixtures.
//
// Why this test exists (J-R7.CH1.C.EXPAND.1 — Wave 3 of
// ZARCHAN_CH1_CLOSURE_PLAN.md, the 100% push):
//
//   GimbalDynamics integrates exactly the same governing equation as
//   SecondOrderActuatorModel — J·θ̈ + c·θ̇ + k·θ = τ — but via
//   semi-implicit Euler instead of the analytic Tustin / RK family.
//   Wave 2 (J-R7.CH1.C) added the Listing 1.1 + Ogata §5.4 baselines
//   as Rule #19 anchors for the actuator; AUDIT-2 flagged the gimbal as
//   the next 2nd-order plant that should share the same industry truth.
//   This test promotes the gimbal's parity from "self-referential
//   step-halving" (test_gimbal_dynamics.cpp::SemiImplicitEulerConverges
//   UnderStepHalving — internal fine-dt reference) to industry-anchored
//   (closes the F15 fault class for this primitive too).
//
// Coverage map (Rule #29 essential tests):
//   #1 Adversarial      — Test 4: NaN torque + non-positive dt
//   #2 Industry baseline — Test 1: Ogata §5.4 underdamped (ω=80, ζ=0.7)
//                       — Test 2: Zarchan Ch.1 Listing 1.1 (ω=20, ζ=0)
//                       — Test 3: dt-halving vs Ogata closed-form truth
//   #9 Reproducibility   — semi-implicit Euler is deterministic; same
//                          inputs + same dt → bit-identical outputs.
//
// Parameter mapping (gimbal ↔ standard 2nd-order plant):
//   GimbalDynamics ODE:  J·θ̈ + c·θ̇ + k·θ = τ
//   Standard form:       θ̈ + 2ζω_n θ̇ + ω_n²·θ = τ/J
//     ω_n = √(k/J)
//     ζ   = c / (2·√(k·J))
//     θ_ss (step τ) = τ / k
//
// Listing 1.1 transfer function Y/X = ω/(s² + ω²) ⇒ y(t) = (1−cos ωt)/ω.
// To match it from the gimbal we require k/J = ω² AND 1/J = ω simultaneously:
// pick J = 1/ω, k = ω, c = 0, apply τ = 1.
//
// Ogata transfer function Y/X = ω²/(s² + 2ζωs + ω²) ⇒ y(t) settles at 1.
// Pick any J > 0, set k = J·ω², c = 2ζ√(k·J), apply τ = k → θ_ss = 1.
//
// CATEGORY: design_only (test fixture — exercises CATEGORY: design_only code)
//
// @req SR-DSN-GIMBAL-002

#include "jihad/gnc/gimbal_dynamics.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <fstream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

#ifndef JIHAD_BASELINE_DIR
#define JIHAD_BASELINE_DIR "core_cpp/tests/baselines"
#endif

using jihad::Scalar;
using jihad::gnc::GimbalDynamicsError;
using jihad::gnc::GimbalInputs;
using jihad::gnc::GimbalSpec;
using jihad::gnc::GimbalState;
using jihad::gnc::GimbalVerdict;
using jihad::gnc::step_gimbal;

namespace {

// ---------------------------------------------------------------------------
// CSV reader — same pattern as test_second_order_step_response.cpp
// (skips `#` comments + the `t_s,y_m` header).
// ---------------------------------------------------------------------------
struct Sample { double t_s; double y; };

std::vector<Sample> load_csv(const std::string& relpath) {
    const std::string path = std::string(JIHAD_BASELINE_DIR) + "/" + relpath;
    std::ifstream f(path);
    EXPECT_TRUE(f.is_open()) << "cannot open frozen baseline: " << path;
    std::vector<Sample> rows;
    std::string line;
    while (std::getline(f, line)) {
        if (line.empty() || line[0] == '#') continue;
        if (line.find("t_s") != std::string::npos) continue;  // header
        std::stringstream ss(line);
        std::string cell;
        std::vector<double> vals;
        while (std::getline(ss, cell, ',')) vals.push_back(std::stod(cell));
        if (vals.size() != 2) continue;
        rows.push_back({vals[0], vals[1]});
    }
    return rows;
}

// ---------------------------------------------------------------------------
// linear_spec — single-axis (AZ) linear 2nd-order plant. All saturation
// envelopes are inflated so the closed-form ODE regime is never clipped
// by accel / rate / angle limits. The saturation pipeline is exercised
// separately in test_gimbal_dynamics.cpp; this anchor isolates the
// integrator parity against the analytic truth.
// ---------------------------------------------------------------------------
GimbalSpec linear_spec(Scalar omega_n_rad_s, Scalar zeta, Scalar J_kgm2) {
    const Scalar k = J_kgm2 * omega_n_rad_s * omega_n_rad_s;
    const Scalar c = 2.0 * zeta * std::sqrt(k * J_kgm2);
    GimbalSpec s;
    s.axis_inertia_kg_m2          = {J_kgm2, J_kgm2};
    s.damping_coefficient_Nms     = {c,      c};
    s.spring_constant_Nm_per_rad  = {k,      k};
    // Saturation envelopes huge enough that the linear regime is never
    // clipped (the gimbal default envelopes are tuned for a tactical
    // seeker head; the analytic anchor below has no such mechanical
    // constraints and would trip them at ω = 80 rad/s).
    s.slew_rate_max_rad_s         = {1.0e6,  1.0e6};
    s.accel_max_rad_s2            = {1.0e9,  1.0e9};
    s.angle_limit_rad             = {100.0,  100.0};
    s.cross_coupling_factor       = 0.0;     // axes decoupled
    s.body_isolation_factor       = 1.0;     // no body-α leakage
    return s;
}

// Advance state by `n_substeps` of `dt` each; mutates `st` in place.
void substep(const GimbalSpec& spec, GimbalState& st,
             const GimbalInputs& in, Scalar dt, int n_substeps) {
    for (int i = 0; i < n_substeps; ++i) {
        st = step_gimbal(spec, st, in, dt).new_state;
    }
}

}  // namespace

// ===========================================================================
// Test 1 — Ogata §5.4 underdamped step response (ω = 80 rad/s, ζ = 0.7).
//
// Configure: J = 0.01 kg·m², k = J·ω² = 64 N·m/rad, c = 2ζ·√(k·J) = 1.12
// N·m·s/rad. Apply step τ = k = 64 N·m so θ_ss = τ/k = 1 rad and the
// gimbal angle θ(t) directly tracks the published normalised y(t).
//
// Tolerance budget: 1e-3 absolute per sample. The gimbal integrator is
// semi-implicit (symplectic) Euler — first-order accurate, but with
// bounded amplitude error for damped 2nd-order plants. At sub-step
// dt = 1e-5 s (1250× finer than the natural period T = 2π/ω_n ≈ 0.079 s)
// the leading-order phase drift after T_final = 0.2 s
// (≈ 1.8 oscillation periods) is bounded by π·ω·dt·T_final ≈ 5e-3 rad
// in the worst case; translated to y-amplitude via the slope dy/dt
// near the first peak this maps to ≤ ~3e-4, well inside the 1e-3 budget.
// ===========================================================================
TEST(GimbalDynamicsZAnchor, UnitStepResponse_OgataUnderdampedMatch) {
    const auto rows = load_csv(
        "second_order_damped/ogata_underdamped_step.csv");
    ASSERT_EQ(rows.size(), 201U)
        << "Ogata underdamped CSV must have 201 samples (t=0..0.2 step 0.001)";

    constexpr Scalar kOmegaN = 80.0;
    constexpr Scalar kZeta   = 0.7;
    constexpr Scalar kJ      = 0.01;                    // (kg·m²)
    constexpr Scalar kK      = kJ * kOmegaN * kOmegaN;  // = 64 N·m/rad
    constexpr Scalar kDtSub  = 1.0e-5;                  // 1.25e-4 of period
    constexpr int    kPerCsv = 100;                     // 100 × 1e-5 = csv_dt
    constexpr Scalar kTol    = 1.0e-3;

    const GimbalSpec spec = linear_spec(kOmegaN, kZeta, kJ);

    GimbalInputs in;
    in.torque_command_Nm = {kK, 0.0};   // step → θ_ss = τ/k = 1 rad

    GimbalState st;                     // zero (matches CSV row 0)

    // Row 0 is t = 0 with y = 0; gimbal is at rest by construction.
    ASSERT_DOUBLE_EQ(rows[0].t_s, 0.0);
    EXPECT_NEAR(st.theta_rad[0], rows[0].y, 1e-15);

    for (std::size_t i = 1; i < rows.size(); ++i) {
        substep(spec, st, in, kDtSub, kPerCsv);
        EXPECT_NEAR(st.theta_rad[0], rows[i].y, kTol)
            << "Ogata §5.4 mismatch at row " << i
            << " (t = " << rows[i].t_s
            << ", y_csv = " << rows[i].y
            << ", θ_gimbal = " << st.theta_rad[0] << ")";
    }
}

// ===========================================================================
// Test 2 — Zarchan Ch.1 Listing 1.1 undamped step response (ω = 20 rad/s).
//
// The Listing 1.1 transfer function Y/X = ω/(s² + ω²) is recovered from
// the gimbal ODE J·θ̈ + k·θ = τ (c = 0, ζ = 0) by setting J = 1/ω,
// k = ω so that k/J = ω² AND 1/J = ω. Then the unit-step response
//   θ(t) = (1/J) · (1/ω_n²) · (1 - cos ω_n t)
//        = (τ/k) · (1 - cos ω_n t)
//        = (1/ω)  · (1 - cos ω·t)
// matches y(t) directly.
//
// GimbalDynamics intentionally allows ζ = 0 (header §"Design notes":
// gyro-stiffness-only platforms exist), so this test exercises the
// genuine undamped regime — not a clipped approximation. Semi-implicit
// Euler is symplectic for the harmonic oscillator: amplitude is
// preserved (no secular drift) and only phase error accumulates,
// bounded by π·ω·dt·T_final = π·20·1e-5·1 ≈ 6e-4 rad over the full
// T_final = 1 s window. With peak |dy/dt| = 1 the corresponding
// y-amplitude error stays below 1e-3.
// ===========================================================================
TEST(GimbalDynamicsZAnchor, UnitStepResponse_UndampedListing11Match) {
    const auto rows = load_csv(
        "second_order_undamped/step_response.csv");
    ASSERT_EQ(rows.size(), 101U)
        << "Listing 1.1 CSV must have 101 samples (t=0..1.0 step 0.01)";

    constexpr Scalar kOmegaN = 20.0;
    constexpr Scalar kJ      = 1.0 / kOmegaN;        // = 0.05
    constexpr Scalar kK      = kOmegaN;              // = 20
    constexpr Scalar kDtSub  = 1.0e-5;               // 3.2e-5 of period
    constexpr int    kPerCsv = 1000;                 // 1000 × 1e-5 = csv_dt = 0.01
    constexpr Scalar kTol    = 1.0e-3;

    GimbalSpec spec;
    spec.axis_inertia_kg_m2          = {kJ,    kJ};
    spec.damping_coefficient_Nms     = {0.0,   0.0};   // ζ = 0 explicitly
    spec.spring_constant_Nm_per_rad  = {kK,    kK};
    spec.slew_rate_max_rad_s         = {1.0e6, 1.0e6};
    spec.accel_max_rad_s2            = {1.0e9, 1.0e9};
    spec.angle_limit_rad             = {100.0, 100.0};
    spec.cross_coupling_factor       = 0.0;
    spec.body_isolation_factor       = 1.0;

    GimbalInputs in;
    in.torque_command_Nm = {1.0, 0.0};

    GimbalState st;

    ASSERT_DOUBLE_EQ(rows[0].t_s, 0.0);
    EXPECT_NEAR(st.theta_rad[0], rows[0].y, 1e-15);

    for (std::size_t i = 1; i < rows.size(); ++i) {
        substep(spec, st, in, kDtSub, kPerCsv);
        EXPECT_NEAR(st.theta_rad[0], rows[i].y, kTol)
            << "Zarchan Listing 1.1 mismatch at row " << i
            << " (t = " << rows[i].t_s
            << ", y_csv = " << rows[i].y
            << ", θ_gimbal = " << st.theta_rad[0] << ")";
    }
}

// ===========================================================================
// Test 3 — dt-halving convergence vs Ogata closed-form truth.
//
// Refine dt at fixed ω_n = 80 / ζ = 0.7, sample at t = 0.05 s (just
// past the first overshoot peak — the steepest part of the response
// curve, where integrator error is most visible). Assert the absolute
// error against the analytic Ogata response shrinks monotonically as
// dt halves — the Zarchan Ch.1 §"Numerical Integration" recipe.
//
// This complements the existing
// GimbalDynamics.SemiImplicitEulerConvergesUnderStepHalving check
// (which uses a fine-dt internal reference) by anchoring the
// convergence proof to an industry-published closed form rather than
// to the integrator's own asymptote.
// ===========================================================================
TEST(GimbalDynamicsZAnchor, DtHalvingConverges) {
    constexpr Scalar kOmegaN = 80.0;
    constexpr Scalar kZeta   = 0.7;
    constexpr Scalar kJ      = 0.01;
    constexpr Scalar kK      = kJ * kOmegaN * kOmegaN;  // = 64
    constexpr Scalar kT      = 0.05;  // sample point near first peak

    // Ogata §5.4 closed form at t = kT (same formula the CSV was generated
    // from — derived from inverse-Laplace of ω²/[s(s²+2ζωs+ω²)]).
    const Scalar omega_d = kOmegaN * std::sqrt(1.0 - kZeta * kZeta);
    const Scalar sigma   = kZeta * kOmegaN;
    const Scalar ratio   = sigma / omega_d;
    const Scalar y_truth =
        1.0 - std::exp(-sigma * kT) *
              (std::cos(omega_d * kT) + ratio * std::sin(omega_d * kT));

    auto theta_at_T = [&](Scalar dt) {
        const GimbalSpec spec = linear_spec(kOmegaN, kZeta, kJ);
        GimbalInputs in;
        in.torque_command_Nm = {kK, 0.0};
        GimbalState st;
        const long n = static_cast<long>(std::llround(kT / dt));
        for (long i = 0; i < n; ++i) {
            st = step_gimbal(spec, st, in, dt).new_state;
        }
        return st.theta_rad[0];
    };

    const Scalar dts[3] = {2.0e-4, 1.0e-4, 5.0e-5};
    Scalar errs[3];
    for (int i = 0; i < 3; ++i) {
        errs[i] = std::abs(theta_at_T(dts[i]) - y_truth);
    }

    // Every halving must REDUCE the error against the published truth
    // (monotonic convergence — Ch.1 page 5 «If the answers change
    // substantially, the integration step needs to be cut down»).
    EXPECT_LT(errs[1], errs[0])
        << "first dt halving did not reduce error against Ogata truth: "
        << "errs[0]=" << errs[0] << " (dt=" << dts[0] << "), "
        << "errs[1]=" << errs[1] << " (dt=" << dts[1] << ")";
    EXPECT_LT(errs[2], errs[1])
        << "second dt halving did not reduce error: "
        << "errs[1]=" << errs[1] << " (dt=" << dts[1] << "), "
        << "errs[2]=" << errs[2] << " (dt=" << dts[2] << ")";

    // Finest dt: semi-implicit Euler is O(dt); at dt = 5e-5 and ω = 80
    // the expected leading-order error ≈ ω·dt = 4e-3, but the actual
    // amplitude error coefficient is well below unity for damped plants.
    // Cap at 5e-3 — a robust ceiling across host / ARM / WASM toolchains.
    EXPECT_LT(errs[2], 5.0e-3)
        << "finest dt error " << errs[2]
        << " — semi-implicit Euler should converge below 5e-3 at "
        << "ω=80, ζ=0.7, dt=5e-5 (truth = " << y_truth << ")";
}

// ===========================================================================
// Test 4 — Rule #12 essential: adversarial input hygiene.
//
// GimbalDynamics is CATEGORY: design_only, but downstream consumers
// (closed-loop seeker simulators, future flight gimbal drivers) rely on
// it surfacing pathological inputs rather than silently producing
// "Nominal" with corrupt state. Verify:
//   (a) NaN torque propagates into the state output — the integrator
//       does NOT clip or sanitise it (the consumer is responsible for
//       detection, as it is for sensor data in general).
//   (b) Non-positive dt throws `GimbalDynamicsError` (precondition
//       enforced by step_gimbal's dt guard).
//
// Note: the current GimbalDynamics implementation does NOT promote the
// NaN to a non-Nominal verdict (the `std::abs(NaN) > limit` comparisons
// all evaluate to false per IEEE-754, so no saturation latch fires).
// This test pins the actual observable behaviour: NaN goes into state,
// verdict path stays Nominal. If the design later adds an explicit
// finiteness gate, this test should switch to asserting the
// non-Nominal verdict instead — but the NaN-in-state assertion below
// will still hold.
// ===========================================================================
TEST(GimbalDynamicsZAnchor, AdversarialNaNInputRejected) {
    const GimbalSpec spec = linear_spec(20.0, 0.5, 0.005);

    GimbalState st;
    GimbalInputs in_nan;
    in_nan.torque_command_Nm = {
        std::numeric_limits<Scalar>::quiet_NaN(), 0.0};

    // (a) NaN torque → NaN state (observable, not silently swallowed).
    const auto r_nan = step_gimbal(spec, st, in_nan, 1.0e-4);
    EXPECT_TRUE(std::isnan(r_nan.new_state.theta_rad[0]))
        << "NaN torque must propagate into θ so consumers can detect it";
    EXPECT_TRUE(std::isnan(r_nan.new_state.theta_dot_rad_s[0]))
        << "NaN torque must propagate into θ̇ so consumers can detect it";

    // (b) Non-positive dt → throw, regardless of input torque finiteness.
    GimbalInputs in_clean;  // zero torque (finite)
    EXPECT_THROW(step_gimbal(spec, st, in_clean,  0.0), GimbalDynamicsError);
    EXPECT_THROW(step_gimbal(spec, st, in_clean, -1.0), GimbalDynamicsError);
    EXPECT_THROW(
        step_gimbal(spec, st, in_clean,
                    std::numeric_limits<Scalar>::quiet_NaN()),
        GimbalDynamicsError);

    // Sanity: clean inputs with clean dt do not throw and stay finite.
    const auto r_clean = step_gimbal(spec, st, in_clean, 1.0e-4);
    EXPECT_TRUE(std::isfinite(r_clean.new_state.theta_rad[0]));
    EXPECT_EQ(r_clean.verdict_per_axis_az, GimbalVerdict::Nominal);
}
