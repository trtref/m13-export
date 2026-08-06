/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/tests/test_mag_soft_iron.cpp — J-R-SENSOR-2.
//
// CATEGORY: design_only (test fixture)
//
// Coverage:
//   1. Identity soft-iron + zero hard-iron + zero noise → passthrough
//      (legacy bit-exact for callers that only use corrupt_field).
//   2. Diagonal soft-iron scales each axis independently.
//   3. Off-diagonal soft-iron cross-couples axes (Renaudin §2 — local
//      ferromagnetic distortion).
//   4. Hard-iron adds a constant body-frame DC offset BEFORE the
//      soft-iron matrix maps to sensor frame.
//   5. Rule #12 NaN-safe: a finite truth field never produces NaN
//      output (even with the most aggressive coefficients).
//   6. Field-noise sigma = 0 → zero RNG draws (gauss() skips σ≤0)
//      → bit-exact passthrough for legacy callers (Rule #20).
//   7. corrupt_quat (legacy) is UNAFFECTED by the new fields.
//
// References:
//   - Renaudin, V., Afzal, M.H., Lachapelle, G., "Complete Triaxis
//     Magnetometer Calibration in the Magnetic Domain", Journal of
//     Sensors, 2010, eq. (1) — measurement model
//     m_meas = A · (m_truth + b_hard) + n.
//
// @req SR-SIM-SENSOR-MAG-001

#include <gtest/gtest.h>

#include <cmath>
#include <random>

#include "jihad/common/types.hpp"
#include "jihad/sim/sensor_models/mag_model.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;
namespace sm = jihad::sim::sensor_models;

TEST(MagSoftIron, IdentityZeroDefaultsArePassthrough) {
    // Default config: soft_iron = I, hard_iron = 0, sig_field_noise = 0.
    // corrupt_field MUST return the truth field bit-exactly and consume
    // zero RNG calls.
    std::mt19937_64 rng_in(2026);
    std::mt19937_64 rng_check(2026);

    sm::MagConfig cfg;  // all defaults
    sm::MagModel m(cfg);

    const Vector3 truth(20000.0, 5000.0, 45000.0);  // typical earth field nT
    Vector3 out = m.corrupt_field(truth, rng_in);

    EXPECT_DOUBLE_EQ(out(0), 20000.0);
    EXPECT_DOUBLE_EQ(out(1),  5000.0);
    EXPECT_DOUBLE_EQ(out(2), 45000.0);
    // RNG must be untouched (gauss_vec3 → 3× gauss → all skipped at σ=0).
    EXPECT_EQ(rng_in(), rng_check());
}

TEST(MagSoftIron, DiagonalSoftIronScalesPerAxis) {
    // Renaudin §2: a diagonal soft-iron matrix represents per-axis
    // sensitivity calibration (e.g. one axis under-reads by 5%, another
    // over-reads by 10%). No cross-coupling.
    std::mt19937_64 rng(0);
    sm::MagConfig cfg;
    cfg.soft_iron = (Matrix3() <<
                     0.95, 0.0,  0.0,
                     0.0,  1.10, 0.0,
                     0.0,  0.0,  0.98).finished();
    // hard_iron + noise stay default zero

    sm::MagModel m(cfg);
    const Vector3 truth(1000.0, 2000.0, 3000.0);
    Vector3 out = m.corrupt_field(truth, rng);

    EXPECT_NEAR(out(0), 1000.0 * 0.95, 1e-9);   //  950
    EXPECT_NEAR(out(1), 2000.0 * 1.10, 1e-9);   // 2200
    EXPECT_NEAR(out(2), 3000.0 * 0.98, 1e-9);   // 2940
}

TEST(MagSoftIron, OffDiagonalSoftIronCrossCouplesAxes) {
    // Renaudin §2 — local ferromagnetic distortion couples a single
    // axis of the true field into all three sensor axes. Verify a
    // pure-x truth produces a non-zero y or z reading when the matrix
    // has off-diagonal entries.
    std::mt19937_64 rng(0);
    sm::MagConfig cfg;
    cfg.soft_iron = (Matrix3() <<
                     1.0,  0.0, 0.0,
                     0.05, 1.0, 0.0,    // 5% x → y leak
                     0.10, 0.0, 1.0).finished();  // 10% x → z leak

    sm::MagModel m(cfg);
    const Vector3 truth(1000.0, 0.0, 0.0);
    Vector3 out = m.corrupt_field(truth, rng);

    EXPECT_NEAR(out(0), 1000.0, 1e-9);    // 1.0 · 1000
    EXPECT_NEAR(out(1),   50.0, 1e-9);    // 0.05 · 1000
    EXPECT_NEAR(out(2),  100.0, 1e-9);    // 0.10 · 1000
}

TEST(MagSoftIron, HardIronAddsDcOffsetBeforeSoftIron) {
    // The model is: m_meas = A · (m_truth + b_hard) + noise.
    // So a hard-iron of (100, -200, 0) is FIRST added to truth,
    // THEN the soft-iron matrix maps the sum. Verify the order
    // matters by combining both a non-identity soft-iron and a
    // non-zero hard-iron.
    std::mt19937_64 rng(0);
    sm::MagConfig cfg;
    cfg.soft_iron = (Matrix3() <<
                     2.0, 0.0, 0.0,
                     0.0, 2.0, 0.0,
                     0.0, 0.0, 2.0).finished();
    cfg.hard_iron_body_nt = Vector3(100.0, -200.0, 0.0);

    sm::MagModel m(cfg);
    const Vector3 truth(50.0, 50.0, 50.0);
    Vector3 out = m.corrupt_field(truth, rng);

    // Expected: 2 · (truth + hard_iron)
    //   x: 2 · (50 +  100) =  300
    //   y: 2 · (50 - 200)  = -300
    //   z: 2 · (50 +   0)  =  100
    EXPECT_NEAR(out(0),  300.0, 1e-9);
    EXPECT_NEAR(out(1), -300.0, 1e-9);
    EXPECT_NEAR(out(2),  100.0, 1e-9);
}

TEST(MagSoftIron, FiniteTruthNeverProducesNaN) {
    // Rule #12: even with aggressive coefficients (large soft-iron,
    // large hard-iron, large noise σ), a finite truth must yield a
    // finite output.
    std::mt19937_64 rng(0);
    sm::MagConfig cfg;
    cfg.soft_iron = (Matrix3() <<
                     1e3,  1e3, 1e3,
                     1e3,  1e3, 1e3,
                     1e3,  1e3, 1e3).finished();
    cfg.hard_iron_body_nt = Vector3(1e6, -1e6, 5e5);
    cfg.sig_field_noise = 1e4;

    sm::MagModel m(cfg);
    Vector3 out = m.corrupt_field(Vector3(20000.0, 5000.0, 45000.0), rng);

    EXPECT_TRUE(std::isfinite(out(0)));
    EXPECT_TRUE(std::isfinite(out(1)));
    EXPECT_TRUE(std::isfinite(out(2)));
}

TEST(MagSoftIron, ZeroFieldNoiseSkipsRng) {
    // Rule #20: sig_field_noise = 0 → gauss_vec3 issues 3× gauss(σ=0)
    // → 0 draws. The RNG state must be untouched.
    std::mt19937_64 rng_in(99);
    std::mt19937_64 rng_check(99);

    sm::MagConfig cfg;
    cfg.soft_iron = (Matrix3() <<
                     1.2, 0.1, 0.0,
                     0.1, 0.9, 0.0,
                     0.0, 0.0, 1.0).finished();
    cfg.hard_iron_body_nt = Vector3(50.0, 0.0, -30.0);
    cfg.sig_field_noise = 0.0;

    sm::MagModel m(cfg);
    (void)m.corrupt_field(Vector3(1000.0, 2000.0, 3000.0), rng_in);

    EXPECT_EQ(rng_in(), rng_check());
}

TEST(MagSoftIron, LegacyCorruptQuatUnaffectedByNewFields) {
    // Adding non-trivial soft-iron / hard-iron / field-noise must NOT
    // change corrupt_quat (legacy path used by NoisyTruthNavigation).
    // We assert two parallel MagModel instances — one with default
    // mag fields, one with non-default — produce byte-identical
    // quaternion output given the same RNG seed.
    std::mt19937_64 rng_a(11);
    std::mt19937_64 rng_b(11);

    sm::MagConfig cfg_default;
    sm::MagConfig cfg_with_extras = cfg_default;
    cfg_with_extras.soft_iron = (Matrix3() <<
                                 1.5, 0.2, 0.1,
                                 0.0, 0.8, 0.3,
                                 0.0, 0.0, 1.2).finished();
    cfg_with_extras.hard_iron_body_nt = Vector3(100.0, -50.0, 200.0);
    cfg_with_extras.sig_field_noise = 50.0;

    sm::MagModel m_def(cfg_default);
    sm::MagModel m_new(cfg_with_extras);

    const Vector4 q_truth(0.9, 0.1, 0.2, 0.3);  // not unit, intentionally
    Vector4 q_def = m_def.corrupt_quat(q_truth, rng_a);
    Vector4 q_new = m_new.corrupt_quat(q_truth, rng_b);

    EXPECT_DOUBLE_EQ(q_def(0), q_new(0));
    EXPECT_DOUBLE_EQ(q_def(1), q_new(1));
    EXPECT_DOUBLE_EQ(q_def(2), q_new(2));
    EXPECT_DOUBLE_EQ(q_def(3), q_new(3));
}
