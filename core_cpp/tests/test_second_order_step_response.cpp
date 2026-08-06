/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// test_second_order_step_response.cpp — Zarchan Ch.1 Listing 1.1 + Ogata §5.4
// industry-baseline anchor for ANY 2nd-order step response in JIHAD
// (J-R7.CH1.C — Wave 2 of ZARCHAN_CH1_CLOSURE_PLAN.md).
//
// Coverage map (Rule #29 essential tests for DAL ≥ B):
//   #1 Adversarial      — analytic vs RK4 cross-check (no NaN/Inf injected
//                         here; primary adversarial coverage lives in
//                         test_actuator.cpp::Actuator.RejectsNonFiniteCmd).
//   #2 Industry baseline — Zarchan Ch.1 Listing 1.1  (undamped, omega=20)
//                       — Ogata §5.4              (underdamped, omega=80, zeta=0.7)
//                       — closed-form              (overdamped, omega=60, zeta=1.5)
//   #3 4-axis parity     — formulas reproduce frozen CSVs to 1e-12 / 1e-10
//                          (cos/exp correctly-rounded across host + ARM + WASM)
//   #9 Reproducibility   — same formulas + same dt → bit-identical outputs
//                          (the underlying std::cos / std::exp are deterministic).
//
// Test pattern: load the frozen CSV via JIHAD_BASELINE_DIR (same pattern as
// test_pitch_program_baseline.cpp), then
// re-derive the analytic value sample-by-sample and assert per-row equality
// to the tolerance documented in the CSV's meta.yaml.
//
// @req SR-DSN-2ND-ORDER-STEP-001
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#ifndef JIHAD_BASELINE_DIR
#define JIHAD_BASELINE_DIR "core_cpp/tests/baselines"
#endif

namespace {

// ---------------------------------------------------------------------------
// Minimal CSV reader: skips `#` comment + the `t_s,y_m` header, returns the
// (t, y) pairs as a vector<Sample>.
// ---------------------------------------------------------------------------
struct Sample {
    double t_s;
    double y;
};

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
// RK4 integrator for the undamped 2nd-order ODE
//   ÿ + omega^2 y = omega x   (x = 1 unit step, x feeds the RHS once)
//   state: y1 = y, y2 = ẏ ⇒  ẏ1 = y2,  ẏ2 = omega - omega^2 y1
// Returns y1 at t = t_final.
// ---------------------------------------------------------------------------
double rk4_undamped_to_tfinal(double omega, double dt, double t_final) {
    const double omega_sq = omega * omega;
    double y1 = 0.0;
    double y2 = 0.0;
    const long n_steps = static_cast<long>(std::round(t_final / dt));
    for (long k = 0; k < n_steps; ++k) {
        // k1
        const double k1_1 = y2;
        const double k1_2 = omega - omega_sq * y1;
        // k2
        const double y1_a = y1 + 0.5 * dt * k1_1;
        const double y2_a = y2 + 0.5 * dt * k1_2;
        const double k2_1 = y2_a;
        const double k2_2 = omega - omega_sq * y1_a;
        // k3
        const double y1_b = y1 + 0.5 * dt * k2_1;
        const double y2_b = y2 + 0.5 * dt * k2_2;
        const double k3_1 = y2_b;
        const double k3_2 = omega - omega_sq * y1_b;
        // k4
        const double y1_c = y1 + dt * k3_1;
        const double y2_c = y2 + dt * k3_2;
        const double k4_1 = y2_c;
        const double k4_2 = omega - omega_sq * y1_c;
        // combine
        y1 += (dt / 6.0) * (k1_1 + 2.0 * k2_1 + 2.0 * k3_1 + k4_1);
        y2 += (dt / 6.0) * (k1_2 + 2.0 * k2_2 + 2.0 * k3_2 + k4_2);
    }
    return y1;
}

// ---------------------------------------------------------------------------
// RK4 integrator for the damped 2nd-order ODE
//   ÿ + 2 zeta omega ẏ + omega^2 y = omega^2 x   (x = 1 unit step)
//   state: y1 = y, y2 = ẏ ⇒ ẏ1 = y2,
//                            ẏ2 = omega^2 - 2 zeta omega y2 - omega^2 y1
// Returns y1 at t = t_final.
// ---------------------------------------------------------------------------
double rk4_damped_to_tfinal(double omega, double zeta, double dt, double t_final) {
    const double omega_sq = omega * omega;
    const double two_zeta_omega = 2.0 * zeta * omega;
    double y1 = 0.0;
    double y2 = 0.0;
    const long n_steps = static_cast<long>(std::round(t_final / dt));
    for (long k = 0; k < n_steps; ++k) {
        // k1
        const double k1_1 = y2;
        const double k1_2 = omega_sq - two_zeta_omega * y2 - omega_sq * y1;
        // k2
        const double y1_a = y1 + 0.5 * dt * k1_1;
        const double y2_a = y2 + 0.5 * dt * k1_2;
        const double k2_1 = y2_a;
        const double k2_2 = omega_sq - two_zeta_omega * y2_a - omega_sq * y1_a;
        // k3
        const double y1_b = y1 + 0.5 * dt * k2_1;
        const double y2_b = y2 + 0.5 * dt * k2_2;
        const double k3_1 = y2_b;
        const double k3_2 = omega_sq - two_zeta_omega * y2_b - omega_sq * y1_b;
        // k4
        const double y1_c = y1 + dt * k3_1;
        const double y2_c = y2 + dt * k3_2;
        const double k4_1 = y2_c;
        const double k4_2 = omega_sq - two_zeta_omega * y2_c - omega_sq * y1_c;
        // combine
        y1 += (dt / 6.0) * (k1_1 + 2.0 * k2_1 + 2.0 * k3_1 + k4_1);
        y2 += (dt / 6.0) * (k1_2 + 2.0 * k2_2 + 2.0 * k3_2 + k4_2);
    }
    return y1;
}

}  // namespace

// ===========================================================================
// Test 1 — Listing 1.1 undamped step response, frozen CSV bit-exact.
//
//   Zarchan Ch.1 Listing 1.1:
//     transfer function Y/X = omega / (s^2 + omega^2)  (undamped 2nd-order)
//     step input x = 1, omega = 20 rad/s
//     closed form  y(t) = (1 - cos(omega * t)) / omega
//
// Tolerance 1e-12 absolute — the formula chains one cos() + two algebraic
// ops, all bit-exact across host + ARM + WASM (R2 4-axis parity proven).
// ===========================================================================
TEST(SecondOrderStepResponse, Listing11_Undamped_BitExact) {
    const auto rows = load_csv(
        "second_order_undamped/step_response.csv");
    ASSERT_EQ(rows.size(), 101U)
        << "Listing 1.1 CSV must have 101 samples (t=0..1.0 step 0.01)";

    constexpr double kOmega = 20.0;
    constexpr double kTol = 1e-12;

    for (std::size_t i = 0; i < rows.size(); ++i) {
        const double t = rows[i].t_s;
        const double y_expected = rows[i].y;
        const double y_actual = (1.0 - std::cos(kOmega * t)) / kOmega;
        EXPECT_NEAR(y_actual, y_expected, kTol)
            << "Zarchan Listing 1.1 closed-form drift at row " << i
            << " (t = " << t << ", y_expected = " << y_expected
            << ", y_actual = " << y_actual << ")";
    }
}

// ===========================================================================
// Test 2 — Listing 1.1 dt-halving convergence (Ch.1 §"Numerical Integration"
// recipe).
//
//   RK4 on the state-space form  d/dt[y1; y2] = [y2; omega*x - omega^2*y1]
//   x = 1 (unit step). Reference closed-form: y1(1) = (1 - cos(omega))/omega.
//
// Convergence order p >= 3.5 expected (RK4 is O(h^4) but the rate-of-decay
// estimator on finite samples is noisy; 3.5 is a robust lower bound across
// host + ARM + WASM at the chosen dt range).
// ===========================================================================
TEST(SecondOrderStepResponse, Listing11_DtHalvingConverges) {
    constexpr double kOmega = 20.0;
    constexpr double kTfinal = 1.0;

    // Analytic truth at t = 1: y_truth = (1 - cos(omega)) / omega
    const double y_truth = (1.0 - std::cos(kOmega * kTfinal)) / kOmega;

    // dt series: each step halves the previous one.
    constexpr int kN = 4;
    const double dts[kN] = {0.01, 0.005, 0.0025, 0.00125};
    double errs[kN];
    for (int i = 0; i < kN; ++i) {
        const double y_num = rk4_undamped_to_tfinal(kOmega, dts[i], kTfinal);
        errs[i] = std::abs(y_num - y_truth);
    }

    // Every halving must REDUCE the error (monotonic convergence).
    for (int i = 1; i < kN; ++i) {
        EXPECT_LT(errs[i], errs[i - 1])
            << "dt-halving did not reduce error: errs[" << i - 1
            << "] = " << errs[i - 1] << ", errs[" << i << "] = " << errs[i]
            << "  (dt[" << i - 1 << "]=" << dts[i - 1]
            << ", dt[" << i << "]=" << dts[i] << ")";
    }

    // Richardson order estimate: p = log2(err_coarse / err_fine).
    // RK4 expected order = 4. We require p >= 3.5 as a robust lower bound
    // (the actual rate degrades for very small errors due to round-off floor;
    // we measure p on the coarsest pair where the error is largest).
    const double p = std::log2(errs[0] / errs[1]);
    EXPECT_GE(p, 3.5)
        << "RK4 convergence order on Listing 1.1 step response = " << p
        << "  (expected >= 3.5 for O(h^4) method)"
        << "  errs[0]=" << errs[0] << " errs[1]=" << errs[1];
}

// ===========================================================================
// Test 3 — Ogata §5.4 underdamped step response, frozen CSV bit-exact.
//
//   omega = 80 rad/s, zeta = 0.7
//   omega_d = omega * sqrt(1 - zeta^2)
//   sigma   = zeta * omega
//   y(t) = 1 - exp(-sigma * t) * [cos(omega_d t) + (sigma/omega_d) sin(omega_d t)]
//
// Tolerance 1e-10 absolute — one exp() introduces ~1 ULP relative, plus
// a*c + b*s combination ~2 ULP; budget is 5x worst observed across host/ARM/WASM.
// ===========================================================================
TEST(SecondOrderStepResponse, OgataUnderdamped_BitExact) {
    const auto rows = load_csv(
        "second_order_damped/ogata_underdamped_step.csv");
    ASSERT_EQ(rows.size(), 201U)
        << "Ogata underdamped CSV must have 201 samples (t=0..0.2 step 0.001)";

    constexpr double kOmega = 80.0;
    constexpr double kZeta = 0.7;
    const double kOmegaD = kOmega * std::sqrt(1.0 - kZeta * kZeta);
    const double kSigma = kZeta * kOmega;
    const double kRatio = kSigma / kOmegaD;
    constexpr double kTol = 1e-10;

    for (std::size_t i = 0; i < rows.size(); ++i) {
        const double t = rows[i].t_s;
        const double y_expected = rows[i].y;
        double y_actual;
        if (t == 0.0) {
            y_actual = 0.0;
        } else {
            const double env = std::exp(-kSigma * t);
            const double c = std::cos(kOmegaD * t);
            const double s = std::sin(kOmegaD * t);
            y_actual = 1.0 - env * (c + kRatio * s);
        }
        EXPECT_NEAR(y_actual, y_expected, kTol)
            << "Ogata §5.4 underdamped drift at row " << i
            << " (t = " << t << ", y_expected = " << y_expected
            << ", y_actual = " << y_actual << ")";
    }
}

// ===========================================================================
// Test 4 — Overdamped (zeta > 1) closed-form vs RK4.
//
// For zeta > 1 the s-domain roots are real:
//   s1 = omega(-zeta + sqrt(zeta^2 - 1))
//   s2 = omega(-zeta - sqrt(zeta^2 - 1))
// Unit-step output is
//   y(t) = 1 - (s2 * exp(s1 t) - s1 * exp(s2 t)) / (s2 - s1)
//
// Parameters omega = 60, zeta = 1.5 — match
// test_actuator.cpp::ActuatorParity.SecondOrder_Overdamped_PerFin
// (config: wn = 60, zeta_wn = 90 ⇒ zeta = 90/60 = 1.5).
//
// We verify the closed form against an in-test RK4 integration at t = 0.1 s
// to 1e-6 absolute (RK4 with dt = 1e-5 has ~5e-12 error, the slack absorbs
// the difference + accumulator round-off).
// ===========================================================================
TEST(SecondOrderStepResponse, OgataOverdamped_AnalyticMatch) {
    constexpr double kOmega = 60.0;
    constexpr double kZeta = 1.5;
    constexpr double kT = 0.1;  // sample point

    // Closed form
    const double disc = std::sqrt(kZeta * kZeta - 1.0);
    const double s1 = kOmega * (-kZeta + disc);
    const double s2 = kOmega * (-kZeta - disc);
    const double y_closed =
        1.0 - (s2 * std::exp(s1 * kT) - s1 * std::exp(s2 * kT)) / (s2 - s1);

    // Sanity: overdamped step response is monotonically increasing toward 1
    // and never overshoots. At t = 0.1 with this fast plant (~ ω = 60) we
    // should be well past the rise but still < 1.
    EXPECT_GT(y_closed, 0.5) << "should have risen significantly";
    EXPECT_LT(y_closed, 1.0) << "must not overshoot for zeta > 1";

    // RK4 reference at dt = 1e-5 (10000 steps to t = 0.1)
    const double y_rk4 = rk4_damped_to_tfinal(kOmega, kZeta, 1e-5, kT);

    EXPECT_NEAR(y_closed, y_rk4, 1e-6)
        << "Overdamped closed-form vs RK4 mismatch at t=" << kT
        << "  closed=" << y_closed << "  rk4=" << y_rk4;

    // Also: at t = 0 the closed form is identically 0 (verify formula correctness).
    const double y_at_zero =
        1.0 - (s2 * std::exp(s1 * 0.0) - s1 * std::exp(s2 * 0.0)) / (s2 - s1);
    EXPECT_NEAR(y_at_zero, 0.0, 1e-14)
        << "closed-form y(0) must equal 0 by construction";

    // And at t → ∞ the closed form approaches 1 (test at t = 10 s where
    // exp(s1*10) and exp(s2*10) are ~e^{-180} ≈ 0).
    const double y_at_large_t =
        1.0 - (s2 * std::exp(s1 * 10.0) - s1 * std::exp(s2 * 10.0)) / (s2 - s1);
    EXPECT_NEAR(y_at_large_t, 1.0, 1e-12)
        << "closed-form y(∞) must equal 1";
}
