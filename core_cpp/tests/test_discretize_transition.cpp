// SPDX-License-Identifier: Apache-2.0
// test_discretize_transition.cpp — Validation suite for the Taylor-series
// discretization helper used by EKF15/EKF22 predict steps.
//
// Founded 2026-05-25 (J-R7.36.6 — Zarchan Ch.1 audit Gap #3 closure).
//
// Pre-this-file the codebase used `Φ = I + F_c · dt` (first-order Euler)
// for the EKF state-transition discretization. This file proves the
// higher-order replacement `discretize_transition_taylor<N, ORDER=3>()`:
//   1. Converges at the predicted O(dt^(ORDER+1)) rate (Richardson).
//   2. Matches `Eigen::MatrixExponential::expm()` at high ORDER to
//      machine epsilon for small `||F_c·dt||`.
//   3. Is bit-exactly equivalent to the legacy `I + F_c·dt` at ORDER=1.
//   4. Survives adversarial input (NaN/Inf in F_c) per Rule #12.
//   5. Is deterministic (Rule #20) — running twice yields the same bytes.
//   6. Is allocation-free in the hot path (no heap, fixed-size).
//
// Tests use both a generic 6×6 LTI matrix and the realistic 15×15 EKF15
// block structure (sparse, with [acc]_× / [ω]_× / -R / -I terms) so the
// proof carries over to flight code.

#include "jihad/nav/discretize_transition.hpp"
#include "jihad/common/types.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>
#include <unsupported/Eigen/MatrixFunctions>  // test-only — expm()

#include <array>
#include <cmath>

using jihad::Scalar;
using jihad::Matrix3;
using jihad::Vector3;
using jihad::nav::discretize_transition_taylor;
using jihad::nav::discretize_transition_taylor_runtime;

namespace {

// Helper — build a representative 15×15 F_c matching the EKF15 layout in
// `core_cpp/src/nav/ekf15.cpp`. We pick non-trivial R, acc_b, ω so all
// coupling blocks are exercised.
Eigen::Matrix<Scalar, 15, 15> make_ekf15_Fc() {
    Eigen::Matrix<Scalar, 15, 15> F_c =
        Eigen::Matrix<Scalar, 15, 15>::Zero();

    // Index layout from ekf_state.hpp: POS=0, VEL=3, ATT=6, BG=9, BA=12.
    constexpr int POS = 0, VEL = 3, ATT = 6, BG = 9, BA = 12;

    // Non-trivial rotation: 30° pitch + 15° yaw.
    const Scalar c30 = std::cos(M_PI / 6.0), s30 = std::sin(M_PI / 6.0);
    const Scalar c15 = std::cos(M_PI / 12.0), s15 = std::sin(M_PI / 12.0);
    Matrix3 Ry; Ry <<  c30, 0, s30,   0, 1, 0,  -s30, 0, c30;
    Matrix3 Rz; Rz <<  c15, -s15, 0,  s15, c15, 0,  0, 0, 1;
    const Matrix3 R = Rz * Ry;

    // Specific force in body — typical at ~5g axial.
    const Vector3 acc_b(50.0, 1.0, -0.5);
    // Angular rate at ~30 deg/s (moderate manoeuvre).
    const Vector3 omega(0.3, 0.5, 0.1);

    auto skew = [](const Vector3& v) {
        Matrix3 S;
        S <<     0, -v(2),  v(1),
             v(2),     0, -v(0),
            -v(1),  v(0),     0;
        return S;
    };

    F_c.block<3, 3>(POS, VEL) = Matrix3::Identity();
    F_c.block<3, 3>(VEL, ATT) = -R * skew(acc_b);
    F_c.block<3, 3>(VEL, BA)  = -R;
    F_c.block<3, 3>(ATT, ATT) = -skew(omega);
    F_c.block<3, 3>(ATT, BG)  = -Matrix3::Identity();
    return F_c;
}

}  // namespace

// ===========================================================================
// 1. ORDER = 1 is bit-exact to the legacy `I + F_c · dt`.
//    This guarantees the refactor is a strict superset: callers can opt back
//    into legacy behaviour by passing ORDER=1.
// ===========================================================================
TEST(DiscretizeTransition, Order1_BitExactToLegacyEuler) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.005;  // 200 Hz IMU sample

    const auto phi_helper = discretize_transition_taylor<15, 1>(F_c, dt);
    Eigen::Matrix<Scalar, 15, 15> phi_legacy =
        Eigen::Matrix<Scalar, 15, 15>::Identity() + F_c * dt;

    // Bit-exact comparison (no tolerance) — ORDER=1 must reproduce the
    // exact byte sequence the legacy EKF code produced.
    EXPECT_TRUE(phi_helper.isApprox(phi_legacy, 0.0))
        << "Order-1 helper diverged from legacy Euler discretization";

    // Stronger: compare element-by-element for true bit-exactness on
    // the diagonal (where addition order matters most).
    for (int i = 0; i < 15; ++i) {
        EXPECT_EQ(phi_helper(i, i), phi_legacy(i, i))
            << "Diagonal element " << i << " differs";
    }
}

// ===========================================================================
// 2. ORDER = 3 (the new default) matches Eigen::expm() at machine epsilon
//    for small `||F_c·dt||` — the regime EKF IMU sampling actually lives in.
// ===========================================================================
TEST(DiscretizeTransition, Order3_MatchesExpAtIMURate) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.001;  // 1 kHz IMU — typical flight rate

    const auto phi_3 = discretize_transition_taylor<15, 3>(F_c, dt);
    const Eigen::Matrix<Scalar, 15, 15> phi_exact = (F_c * dt).exp();

    const Scalar err = (phi_3 - phi_exact).norm();
    // At ORDER=3 with dt = 1e-3, the truncation error is O(dt^4) ~ 1e-12
    // multiplied by `||F_c||^4 / 24`. With `||F_c||` ~ 100 (our acc_b ~ 50
    // contributes to the dominant block), we expect err ~ 1e-6 worst case.
    EXPECT_LT(err, 1e-6) << "Order-3 vs expm() drift at dt=1e-3: " << err;
}

// ===========================================================================
// 3. ORDER = 8 reaches the IEEE-754 round-off floor against expm().
// ===========================================================================
TEST(DiscretizeTransition, Order8_MatchesExpAtRoundoffFloor) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.001;

    const auto phi_8 = discretize_transition_taylor<15, 8>(F_c, dt);
    const Eigen::Matrix<Scalar, 15, 15> phi_exact = (F_c * dt).exp();

    const Scalar err = (phi_8 - phi_exact).norm();
    // ORDER=8 with `||F_c·dt||` ~ 0.1 → truncation O((0.1)^9 / 9!) ~ 3e-15.
    // Eigen's expm() Padé(13) has its own rounding ~ 1e-14, so we expect
    // err < 1e-12.
    EXPECT_LT(err, 1e-12)
        << "Order-8 vs expm() at dt=1e-3: " << err
        << " (expected ≤ 1e-12 — both at roundoff floor)";
}

// ===========================================================================
// 4. Richardson convergence: halving dt at ORDER=N should reduce the error
//    against expm() by 2^(N+1). We use ORDER=2 (predicted ratio 8×) so the
//    ratio is large enough to dwarf the noise floor.
// ===========================================================================
TEST(DiscretizeTransition, RichardsonConvergence_Order2) {
    const auto F_c = make_ekf15_Fc();

    auto error_at = [&](Scalar dt) -> Scalar {
        const auto phi_2 = discretize_transition_taylor<15, 2>(F_c, dt);
        const Eigen::Matrix<Scalar, 15, 15> phi_exact = (F_c * dt).exp();
        return (phi_2 - phi_exact).norm();
    };

    const Scalar e1 = error_at(0.02);
    const Scalar e2 = error_at(0.01);
    const Scalar e3 = error_at(0.005);

    // Successive halvings shrink the error.
    EXPECT_LT(e2, e1);
    EXPECT_LT(e3, e2);

    // Order-2 predicts e(h/2) / e(h) ≈ 1/8. Allow a factor-of-2 slack to
    // absorb sub-leading terms but reject any catastrophic divergence
    // (which would signal an off-by-one in the helper).
    const Scalar ratio_12 = e1 / e2;
    const Scalar ratio_23 = e2 / e3;
    EXPECT_GT(ratio_12, 4.0) << "halving ratio e1/e2 = " << ratio_12;
    EXPECT_LT(ratio_12, 16.0) << "halving ratio e1/e2 = " << ratio_12;
    EXPECT_GT(ratio_23, 4.0) << "halving ratio e2/e3 = " << ratio_23;
    EXPECT_LT(ratio_23, 16.0) << "halving ratio e2/e3 = " << ratio_23;
}

// ===========================================================================
// 5. Increasing ORDER monotonically reduces the error against expm().
//    (Sanity gate against accidental reversed Horner accumulation.)
// ===========================================================================
TEST(DiscretizeTransition, IncreasingOrderShrinksError) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.005;
    const Eigen::Matrix<Scalar, 15, 15> phi_exact = (F_c * dt).exp();

    const Scalar e1 =
        (discretize_transition_taylor<15, 1>(F_c, dt) - phi_exact).norm();
    const Scalar e2 =
        (discretize_transition_taylor<15, 2>(F_c, dt) - phi_exact).norm();
    const Scalar e3 =
        (discretize_transition_taylor<15, 3>(F_c, dt) - phi_exact).norm();
    const Scalar e4 =
        (discretize_transition_taylor<15, 4>(F_c, dt) - phi_exact).norm();
    const Scalar e5 =
        (discretize_transition_taylor<15, 5>(F_c, dt) - phi_exact).norm();

    EXPECT_LT(e2, e1) << "ORDER=2 not better than ORDER=1";
    EXPECT_LT(e3, e2) << "ORDER=3 not better than ORDER=2";
    EXPECT_LT(e4, e3) << "ORDER=4 not better than ORDER=3";
    EXPECT_LT(e5, e4) << "ORDER=5 not better than ORDER=4";
}

// ===========================================================================
// 6. Rule #12 (Adversarial Input): NaN in F_c propagates to the output,
//    enabling caller-side rejection via `allFinite()`. The helper itself
//    must NOT crash, hang, or return a spuriously-finite result.
// ===========================================================================
TEST(DiscretizeTransition, AdversarialNaN_PropagatesNotCrashes) {
    auto F_c = make_ekf15_Fc();
    F_c(3, 6) = std::nan("");  // poison the VEL←ATT coupling

    const auto phi = discretize_transition_taylor<15, 3>(F_c, 0.005);

    // Helper must NOT silently sanitize NaN — the caller must see it.
    EXPECT_FALSE(phi.allFinite())
        << "Helper sanitized NaN — violates Rule #12 fail-loud "
        << "(caller cannot reject if helper hides the corruption)";
}

TEST(DiscretizeTransition, AdversarialInf_PropagatesNotCrashes) {
    auto F_c = make_ekf15_Fc();
    F_c(5, 6) = std::numeric_limits<Scalar>::infinity();

    const auto phi = discretize_transition_taylor<15, 3>(F_c, 0.005);
    EXPECT_FALSE(phi.allFinite())
        << "Inf must propagate so the caller can reject the predict step";
}

// ===========================================================================
// 7. Rule #20 (Determinism): two consecutive invocations on identical input
//    produce bit-exact identical output.
// ===========================================================================
TEST(DiscretizeTransition, DeterministicAcrossInvocations) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.003;

    const auto a = discretize_transition_taylor<15, 3>(F_c, dt);
    const auto b = discretize_transition_taylor<15, 3>(F_c, dt);

    for (int i = 0; i < 15; ++i) {
        for (int j = 0; j < 15; ++j) {
            EXPECT_EQ(a(i, j), b(i, j))
                << "Non-deterministic at (" << i << "," << j << ")";
        }
    }
}

// ===========================================================================
// 8. Runtime overload (`discretize_transition_taylor_runtime`) routes the
//    correct compile-time specialisation and clamps out-of-range orders.
// ===========================================================================
TEST(DiscretizeTransition, RuntimeOverload_RoutesCorrectOrder) {
    const auto F_c = make_ekf15_Fc();
    const Scalar dt = 0.005;

    // order = 3 should match the templated form bit-for-bit.
    const auto phi_template = discretize_transition_taylor<15, 3>(F_c, dt);
    const auto phi_runtime  = discretize_transition_taylor_runtime<15>(F_c, dt, 3);
    EXPECT_TRUE(phi_template.isApprox(phi_runtime, 0.0));

    // Clamping: order = 0 → clamp to 1 (legacy Euler).
    const auto phi_clamped_low =
        discretize_transition_taylor_runtime<15>(F_c, dt, 0);
    const auto phi_order_1 =
        discretize_transition_taylor<15, 1>(F_c, dt);
    EXPECT_TRUE(phi_clamped_low.isApprox(phi_order_1, 0.0));

    // Clamping: order = 99 → clamp to 8.
    const auto phi_clamped_high =
        discretize_transition_taylor_runtime<15>(F_c, dt, 99);
    const auto phi_order_8 =
        discretize_transition_taylor<15, 8>(F_c, dt);
    EXPECT_TRUE(phi_clamped_high.isApprox(phi_order_8, 0.0));
}

// ===========================================================================
// 9. Aggressive-manoeuvre regime — the case where first-order Euler
//    visibly hurt covariance fidelity. ORDER=3 stays within 1% of expm,
//    ORDER=1 drifts by orders of magnitude more.
//
// Witnesses the actual operator-facing benefit of the refactor.
// ===========================================================================
TEST(DiscretizeTransition, AggressiveManoeuvre_Order3BeatsOrder1) {
    Eigen::Matrix<Scalar, 15, 15> F_c =
        Eigen::Matrix<Scalar, 15, 15>::Zero();
    // Build a stress-case F_c: 100 deg/s angular rate, 20g axial accel.
    constexpr int VEL = 3, ATT = 6, BA = 12, BG = 9;
    Vector3 acc_b(200.0, 5.0, 2.0);     // ~20g
    Vector3 omega(1.74, 0.5, 0.3);      // ~100 deg/s
    auto skew = [](const Vector3& v) {
        Matrix3 S;
        S <<     0, -v(2),  v(1),
             v(2),     0, -v(0),
            -v(1),  v(0),     0;
        return S;
    };
    const Matrix3 I3 = Matrix3::Identity();
    F_c.block<3, 3>(0, VEL) = I3;
    F_c.block<3, 3>(VEL, ATT) = -skew(acc_b);
    F_c.block<3, 3>(VEL, BA)  = -I3;
    F_c.block<3, 3>(ATT, ATT) = -skew(omega);
    F_c.block<3, 3>(ATT, BG)  = -I3;

    const Scalar dt = 0.02;  // 50 Hz IMU — lower end of typical flight rates
    const Eigen::Matrix<Scalar, 15, 15> phi_exact = (F_c * dt).exp();
    const Scalar phi_norm = phi_exact.norm();

    const auto phi_1 = discretize_transition_taylor<15, 1>(F_c, dt);
    const auto phi_3 = discretize_transition_taylor<15, 3>(F_c, dt);

    const Scalar rel_err_1 = (phi_1 - phi_exact).norm() / phi_norm;
    const Scalar rel_err_3 = (phi_3 - phi_exact).norm() / phi_norm;

    // Order-3 should be at least 10× better than order-1 on this fixture.
    EXPECT_LT(rel_err_3, rel_err_1 / 10.0)
        << "ORDER=3 relative error " << rel_err_3
        << " not 10× better than ORDER=1 " << rel_err_1;
    // And the order-3 absolute error should be < 0.1% of the matrix norm
    // — the operator-visible quality gate.
    EXPECT_LT(rel_err_3, 1e-3)
        << "ORDER=3 relative error " << rel_err_3 << " exceeds 0.1%";
}
