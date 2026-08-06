// SPDX-License-Identifier: Apache-2.0
// test_seeker_los_model.cpp — SeekerLosModel (Zarchan Ch.7 two-state filter).
//
// Locks the seeker LOS-rate measurement chain that turns the closed-loop
// homing loop from geometry-centric (ideal LOS from truth) into sensor-chain-
// centric (noisy LOS direction → two-state fading-memory filter → measured
// rate ω = û_est × û̇_est):
//
//   1. Determinism (Rule #20) — same config + seed ⇒ bit-identical sequence.
//   2. Noise-free reduction (SR-SIM-SEEKER-LOS-002) — zero noise/bias + β=0
//      (finite-difference corner) ⇒ measured rate ≈ analytic R×V_rel/|R|².
//   3. Noise raises the LOS-rate variance; raising β lowers it again
//      (Zarchan Ch.7 Figs 7.2-7.3 — the noise/lag tradeoff).
//   4. The boresight bias is sampled once (constant across the engagement) and
//      contributes no LOS rate (a constant offset has zero rate).
//   5. Adversarial (Rule #12) — NaN / Inf / zero-range geometry returns a
//      finite value and never crashes / never desyncs the noise sequence.
//   6. Config envelope rejection (Rule #13 / Rule #32).
//   7. Higher β reduces the measured LOS-rate noise (seeker-level Fig 7.3).
//
// @req SR-SIM-SEEKER-LOS-001
// @req SR-SIM-SEEKER-LOS-002
// @req SR-SIM-SEEKER-LOS-003
//      Rule #12 Rule #13 Rule #20

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/gnc/seeker_gimbal.hpp"  // J-R7.CH8.4 — gimbal envelope
#include "jihad/gnc/seeker_model.hpp"  // J-R7.CH8.2 — SNR primitive parity
#include "jihad/gnc/seeker_snr.hpp"
#include "jihad/gnc/seeker_spectral.hpp"  // J-R7.CH8.3 — spectral gate
#include "jihad/gnc/smoke_obscuration.hpp"  // J-R7.CH8.5 — smoke gate
#include "jihad/sim/sensor_models/seeker_los_model.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::sim::sensor_models::SeekerLosConfig;
using jihad::sim::sensor_models::SeekerLosModel;

namespace {

constexpr Scalar kDt = 0.001;  // 1 kHz seeker sampling

// Analytic perpendicular LOS rate — the ground truth the model approximates.
Vector3 analytic_los_rate(const Vector3& R, const Vector3& Vrel) {
    const Scalar r = R.norm();
    if (!(r > 1e-9)) return Vector3::Zero();
    return R.cross(Vrel) / (r * r);
}

// A simple closing crossing engagement: the missile flies East while a
// stationary target sits to the North, so the LOS sweeps smoothly (a non-zero,
// slowly-varying LOS rate) — exactly the regime the seeker measures.
struct Geom {
    Vector3 missile_pos;
    Vector3 missile_vel;
    Vector3 target_pos;
    Vector3 R() const { return target_pos - missile_pos; }
    Vector3 Vrel() const { return Vector3::Zero() - missile_vel; }
    void advance(Scalar dt) { missile_pos += missile_vel * dt; }
};

Geom make_geom() {
    Geom g;
    g.missile_pos = Vector3(0.0, 0.0, 0.0);
    g.missile_vel = Vector3(0.0, 300.0, 0.0);   // 300 m/s East
    g.target_pos = Vector3(2000.0, 0.0, 0.0);   // 2 km North, stationary
    return g;
}

Scalar stddev(const std::vector<Scalar>& v) {
    if (v.size() < 2) return 0.0;
    Scalar mean = 0.0;
    for (Scalar x : v) mean += x;
    mean /= static_cast<Scalar>(v.size());
    Scalar acc = 0.0;
    for (Scalar x : v) acc += (x - mean) * (x - mean);
    return std::sqrt(acc / static_cast<Scalar>(v.size() - 1));
}

}  // namespace

// =====================================================================
// 1. Determinism (Rule #20)
// =====================================================================
TEST(SeekerLosModel, DeterministicForSameSeed) {
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.angle_bias_sigma_rad = 5e-4;
    cfg.los_rate_filter_beta = 0.8;  // Zarchan nominal memory factor

    std::mt19937_64 rng_a(12345);
    std::mt19937_64 rng_b(12345);
    SeekerLosModel a(cfg, rng_a);
    SeekerLosModel b(cfg, rng_b);

    EXPECT_EQ(a.bias().x(), b.bias().x());  // bias sampled identically
    EXPECT_EQ(a.bias().y(), b.bias().y());
    EXPECT_EQ(a.bias().z(), b.bias().z());

    Geom ga = make_geom();
    Geom gb = make_geom();
    for (int k = 0; k < 200; ++k) {
        const Vector3 ra = a.measure(ga.R(), ga.Vrel(), kDt, rng_a);
        const Vector3 rb = b.measure(gb.R(), gb.Vrel(), kDt, rng_b);
        EXPECT_EQ(ra.x(), rb.x());  // bit-identical, not approximate
        EXPECT_EQ(ra.y(), rb.y());
        EXPECT_EQ(ra.z(), rb.z());
        ga.advance(kDt);
        gb.advance(kDt);
    }
}

// =====================================================================
// 2. Noise-free reduction to geometry (SR-SIM-SEEKER-LOS-002)
//    All-zero config ⇒ β = 0 (finite-difference corner) ⇒ the two-state
//    filter reduces to a clean finite difference ≈ analytic geometry.
// =====================================================================
TEST(SeekerLosModel, ZeroNoiseReducesToAnalyticGeometry) {
    SeekerLosConfig cfg;  // all zero ⇒ perfect seeker, β = 0
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);

    Geom g = make_geom();
    // Warm up the filter (first sample seeds with the analytic rate).
    model.measure(g.R(), g.Vrel(), kDt, rng);
    g.advance(kDt);

    for (int k = 0; k < 50; ++k) {
        const Vector3 truth = analytic_los_rate(g.R(), g.Vrel());
        const Vector3 meas = model.measure(g.R(), g.Vrel(), kDt, rng);
        const Scalar truth_mag = truth.norm();
        ASSERT_GT(truth_mag, 1e-9);  // engagement actually sweeps the LOS
        // Finite-difference truncation only (no noise): well under 1% at 1 kHz.
        EXPECT_LT((meas - truth).norm(), 0.01 * truth_mag);
        g.advance(kDt);
    }
}

// =====================================================================
// 3. Noise raises variance; raising β lowers it (Zarchan Ch.7 Figs 7.2-7.3)
// =====================================================================
TEST(SeekerLosModel, NoiseRaisesVarianceHigherBetaLowersIt) {
    constexpr int kN = 400;

    auto run = [](SeekerLosConfig cfg, std::uint64_t seed) {
        std::mt19937_64 rng(seed);
        SeekerLosModel model(cfg, rng);
        Geom g = make_geom();
        std::vector<Scalar> err;  // measured-minus-analytic, vertical (z) axis
        for (int k = 0; k < kN; ++k) {
            const Vector3 truth = analytic_los_rate(g.R(), g.Vrel());
            const Vector3 meas = model.measure(g.R(), g.Vrel(), kDt, rng);
            if (k > 5) err.push_back(meas.z() - truth.z());  // skip warm-up
            g.advance(kDt);
        }
        return stddev(err);
    };

    SeekerLosConfig clean;  // no noise, β = 0
    SeekerLosConfig noisy;  // noise, β = 0 (finite-difference corner)
    noisy.angle_noise_sigma_rad = 2e-3;
    SeekerLosConfig noisy_filtered = noisy;
    noisy_filtered.los_rate_filter_beta = 0.9;  // strong fading memory

    const Scalar s_clean = run(clean, 1);
    const Scalar s_noisy = run(noisy, 1);
    const Scalar s_filtered = run(noisy_filtered, 1);

    EXPECT_GT(s_noisy, s_clean * 5.0);   // β=0 differentiated noise dominates
    EXPECT_LT(s_filtered, s_noisy);      // the fading-memory factor helps
}

// =====================================================================
// 4. Boresight bias is sampled once (constant) and contributes no rate.
// =====================================================================
TEST(SeekerLosModel, BiasIsConstantNotRedrawn) {
    SeekerLosConfig cfg;
    cfg.angle_bias_sigma_rad = 2e-3;  // bias on, white noise OFF, β = 0
    std::mt19937_64 rng(99);
    SeekerLosModel model(cfg, rng);
    EXPECT_GT(model.bias().norm(), 0.0);  // a non-trivial bias was drawn

    // Stationary geometry: LOS is constant, so a CONSTANT bias yields a
    // constant LOS direction ⇒ the two-state filter's rate channel sees zero
    // residual ⇒ measured rate ≈ 0. A re-drawn (per-tick) bias would inject a
    // non-zero spurious rate every tick.
    const Vector3 R(2000.0, 0.0, 0.0);
    const Vector3 Vrel = Vector3::Zero();
    model.measure(R, Vrel, kDt, rng);  // warm up
    for (int k = 0; k < 50; ++k) {
        const Vector3 meas = model.measure(R, Vrel, kDt, rng);
        EXPECT_LT(meas.norm(), 1e-9);  // constant bias ⇒ zero measured rate
    }
}

// =====================================================================
// 5. Adversarial (Rule #12)
// =====================================================================
TEST(SeekerLosModel, AdversarialGeometryStaysFinite) {
    SeekerLosConfig cfg;
    cfg.angle_noise_sigma_rad = 1e-3;
    cfg.los_rate_filter_beta = 0.8;
    std::mt19937_64 rng(3);
    SeekerLosModel model(cfg, rng);

    Geom g = make_geom();
    for (int k = 0; k < 20; ++k) {  // establish a good filter state
        model.measure(g.R(), g.Vrel(), kDt, rng);
        g.advance(kDt);
    }

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    const Vector3 r_nan = model.measure(Vector3(nan, nan, nan), g.Vrel(), kDt, rng);
    EXPECT_TRUE(std::isfinite(r_nan.x()) && std::isfinite(r_nan.y()) &&
                std::isfinite(r_nan.z()));

    const Vector3 r_inf = model.measure(Vector3(inf, 0.0, 0.0), g.Vrel(), kDt, rng);
    EXPECT_TRUE(std::isfinite(r_inf.x()) && std::isfinite(r_inf.y()) &&
                std::isfinite(r_inf.z()));

    const Vector3 r_zero = model.measure(Vector3::Zero(), g.Vrel(), kDt, rng);
    EXPECT_TRUE(std::isfinite(r_zero.x()) && std::isfinite(r_zero.y()) &&
                std::isfinite(r_zero.z()));

    // Recovery: a clean sample after the adversarial ones is still finite.
    const Vector3 r_ok = model.measure(g.R(), g.Vrel(), kDt, rng);
    EXPECT_TRUE(std::isfinite(r_ok.x()) && std::isfinite(r_ok.y()) &&
                std::isfinite(r_ok.z()));
}

// =====================================================================
// 6. Config envelope rejection (Rule #13 / Rule #32)
// =====================================================================
TEST(SeekerLosModel, RejectsOutOfEnvelopeConfig) {
    std::mt19937_64 rng(1);

    SeekerLosConfig neg_beta;
    neg_beta.los_rate_filter_beta = -1.0;  // β < 0
    EXPECT_THROW(SeekerLosModel(neg_beta, rng), std::invalid_argument);

    SeekerLosConfig beta_one;
    beta_one.los_rate_filter_beta = 1.0;  // β = 1 freezes the filter (exclusive)
    EXPECT_THROW(SeekerLosModel(beta_one, rng), std::invalid_argument);

    SeekerLosConfig huge_noise;
    huge_noise.angle_noise_sigma_rad = 10.0;  // > 0.1 rad envelope
    EXPECT_THROW(SeekerLosModel(huge_noise, rng), std::invalid_argument);

    SeekerLosConfig huge_bias;
    huge_bias.angle_bias_sigma_rad = 1.0;  // > 0.1 rad envelope
    EXPECT_THROW(SeekerLosModel(huge_bias, rng), std::invalid_argument);

    // β = 0 is LEGAL (finite-difference corner), not a sentinel.
    SeekerLosConfig beta_zero;
    EXPECT_NO_THROW(SeekerLosModel(beta_zero, rng));
}

// =====================================================================
// 7. Higher β reduces the measured LOS-rate noise (seeker-level Fig 7.3).
//    This is the Chapter-7 property the previous (finite-diff + IIR) chain
//    only approximated: the single memory factor β trades noise for lag.
//    @req SR-SIM-SEEKER-LOS-001 Rule #20
// =====================================================================
TEST(SeekerLosModel, HigherBetaReducesMeasuredLosRateNoise) {
    auto noise_stddev = [](Scalar beta) {
        SeekerLosConfig cfg;
        cfg.angle_noise_sigma_rad = 2e-3;
        cfg.los_rate_filter_beta = beta;
        std::mt19937_64 rng(4242);
        SeekerLosModel model(cfg, rng);
        Geom g = make_geom();
        std::vector<Scalar> err;
        for (int k = 0; k < 600; ++k) {
            const Vector3 truth = analytic_los_rate(g.R(), g.Vrel());
            const Vector3 meas = model.measure(g.R(), g.Vrel(), kDt, rng);
            if (k > 50) err.push_back(meas.z() - truth.z());  // skip warm-up
            g.advance(kDt);
        }
        return stddev(err);
    };

    const Scalar s_fast = noise_stddev(0.3);  // low β: fast, noisy
    const Scalar s_slow = noise_stddev(0.95);  // high β: sluggish, smooth
    ASSERT_GT(s_fast, 0.0);
    EXPECT_LT(s_slow, s_fast)
        << "higher β must transmit less LOS-rate noise (Zarchan Fig 7.3)";
}

// ===========================================================================
// J-R7.CH8.1 — acquisition gates (FOV cone + range lock bracket).
// ===========================================================================

// No gate configured ⇒ always acquires (legacy bit-exact always-measures path).
TEST(SeekerLosAcquire, NoGateAlwaysAcquires) {
    SeekerLosConfig cfg;  // all gates 0 (off)
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_FALSE(cfg.gates_active());
    const Vector3 boresight = Vector3::UnitX();
    // Target wildly off-boresight + very far: still acquires (no gate).
    EXPECT_TRUE(model.acquires(Vector3(10.0, 9999.0, -50.0), boresight));
}

// max_range gate: target beyond detection range ⇒ no acquisition.
TEST(SeekerLosAcquire, MaxRangeGateRejectsFarTarget) {
    SeekerLosConfig cfg;
    cfg.max_range_m = 100.0;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(cfg.gates_active());
    const Vector3 boresight = Vector3::UnitX();
    EXPECT_TRUE(model.acquires(Vector3(50.0, 0.0, 0.0), boresight));   // in range
    EXPECT_FALSE(model.acquires(Vector3(500.0, 0.0, 0.0), boresight));  // too far
}

// min_range gate: target inside the near-blanking floor ⇒ no acquisition.
TEST(SeekerLosAcquire, MinRangeGateRejectsTooClose) {
    SeekerLosConfig cfg;
    cfg.min_range_m = 20.0;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    const Vector3 boresight = Vector3::UnitX();
    EXPECT_FALSE(model.acquires(Vector3(5.0, 0.0, 0.0), boresight));   // too close
    EXPECT_TRUE(model.acquires(Vector3(50.0, 0.0, 0.0), boresight));   // ok
}

// FOV gate: target outside the boresight cone ⇒ no acquisition.
TEST(SeekerLosAcquire, FovGateRejectsOffBoresight) {
    SeekerLosConfig cfg;
    cfg.fov_half_angle_rad = 0.1745;  // ~10°
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    const Vector3 boresight = Vector3::UnitX();  // nose along +N
    // On-boresight (target dead ahead) ⇒ acquires.
    EXPECT_TRUE(model.acquires(Vector3(1000.0, 0.0, 0.0), boresight));
    // ~5° off (within 10° FOV) ⇒ acquires.
    EXPECT_TRUE(model.acquires(Vector3(1000.0, 87.5, 0.0), boresight));
    // ~45° off (outside 10° FOV) ⇒ rejects.
    EXPECT_FALSE(model.acquires(Vector3(1000.0, 1000.0, 0.0), boresight));
    // Directly behind (180°) ⇒ rejects.
    EXPECT_FALSE(model.acquires(Vector3(-1000.0, 0.0, 0.0), boresight));
}

// Rule #12 adversarial: NaN/Inf range or boresight ⇒ rejects (never acquires).
TEST(SeekerLosAcquire, AdversarialGeometryRejects) {
    SeekerLosConfig cfg;
    cfg.fov_half_angle_rad = 0.5;
    cfg.max_range_m = 1000.0;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    const Vector3 boresight = Vector3::UnitX();
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_FALSE(model.acquires(Vector3(nan, 0.0, 0.0), boresight));
    EXPECT_FALSE(model.acquires(Vector3(inf, 0.0, 0.0), boresight));
    EXPECT_FALSE(model.acquires(Vector3(100.0, 0.0, 0.0), Vector3(nan, 0.0, 0.0)));
}

// ===========================================================================
// J-R7.CH8.2 — SNR detection gate (= the lock gate; lock is SNR-driven, the
// live analogue of the report's FailReason::SnrTooLow). Skolnik radar range
// equation via the shared jihad/gnc/seeker_snr.hpp primitive.
// @req SR-SEE-003 SR-SIM-SEEKER-LOS-005 Rule #12 Rule #19 Rule #23 Rule #32
// ===========================================================================

// reference_range_m == 0 ⇒ SNR gate OFF (bit-exact pre-J-R7.CH8.2 path).
TEST(SeekerLosSnr, GateOffWhenNoReferenceRange) {
    SeekerLosConfig cfg;  // reference_range_m defaults to 0 (off-sentinel)
    EXPECT_FALSE(cfg.gates_active());
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    // Even a wildly distant target acquires (no SNR / FOV / range gate).
    EXPECT_TRUE(model.acquires(Vector3(1.0e6, 0.0, 0.0), Vector3::UnitX()));
}

// SNR gate alone (FOV/range off): a low-SNR (far) target rejects, a high-SNR
// (near) target acquires. RF radar R^-4: SNR(R) = nominal + 40·log10(R_ref/R).
TEST(SeekerLosSnr, GateRejectsLowSnrTarget) {
    SeekerLosConfig cfg;
    cfg.nominal_snr_db = 20.0;       // 20 dB at the reference range
    cfg.reference_range_m = 1000.0;  // calibration point (gate ON)
    cfg.range_snr_exponent = 4.0;    // RF radar R^-4
    cfg.snr_threshold_db = 20.0;     // locks only at/inside the reference range
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(cfg.gates_active());
    const Vector3 boresight = Vector3::UnitX();
    // At 1000 m: SNR == 20 dB == threshold ⇒ locks (>=).
    EXPECT_TRUE(model.acquires(Vector3(1000.0, 0.0, 0.0), boresight));
    // At 2000 m: SNR = 20 + 40·log10(0.5) = 7.96 dB < 20 ⇒ no lock.
    EXPECT_FALSE(model.acquires(Vector3(2000.0, 0.0, 0.0), boresight));
    // At 500 m:  SNR = 20 + 40·log10(2) = 32.0 dB ⇒ locks.
    EXPECT_TRUE(model.acquires(Vector3(500.0, 0.0, 0.0), boresight));
}

// Rule #23 parity: the shared SNR primitive is bit-identical to the value the
// post-run SeekerModel reports, so report and live intercept never drift.
TEST(SeekerLosSnr, SharedPrimitiveMatchesSeekerModel) {
    using jihad::gnc::snr_db_at_range;
    for (const Scalar R : {100.0, 500.0, 1000.0, 2000.0, 5000.0}) {
        const Scalar shared = snr_db_at_range(25.0, 1000.0, R, 4.0);
        const Scalar report =
            jihad::gnc::SeekerModel::snr_db_at_range(25.0, 1000.0, R, 4.0);
        EXPECT_EQ(shared, report)
            << "shared primitive must equal SeekerModel at R=" << R;
    }
}

// Rule #12 adversarial: a NaN range with the SNR gate active rejects (snr_locks
// ends on std::isfinite, so a non-finite SNR never spuriously acquires).
TEST(SeekerLosSnr, AdversarialNanRangeRejects) {
    SeekerLosConfig cfg;
    cfg.nominal_snr_db = 30.0;
    cfg.reference_range_m = 1000.0;
    cfg.range_snr_exponent = 2.0;
    cfg.snr_threshold_db = 5.0;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_FALSE(model.acquires(Vector3(nan, 0.0, 0.0), Vector3::UnitX()));
}

// Rule #13 / Rule #32: out-of-envelope SNR config rejects at the ctor gate.
TEST(SeekerLosSnr, ConfigEnvelopeRejected) {
    std::mt19937_64 rng(7);
    {
        SeekerLosConfig cfg;
        cfg.reference_range_m = 1000.0;
        cfg.nominal_snr_db = 999.0;  // > 80 dB envelope
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
    {
        SeekerLosConfig cfg;
        cfg.reference_range_m = 1000.0;
        cfg.range_snr_exponent = 0.0;  // < 1 envelope
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
    {
        SeekerLosConfig cfg;
        cfg.reference_range_m = -5.0;  // negative calibration range
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
}

// Rule #19 baseline anchor (Skolnik, "Introduction to Radar Systems", §1.2 the
// radar range equation): SNR(R) = nominal + 10·n·log10(R_ref/R). Checked at
// hand-derived decade reference points — EXTERNAL truth (log10 of a decade =
// ±n·10 dB), NOT self-referential. csv_fixture: null in BASELINE_REGISTRY
// (exact closed-form, theoretical bound — no integrator, Rule #34 N/A).
TEST(SeekerLosSnr, RangeEquationMatchesSkolnik) {
    using jihad::gnc::snr_db_at_range;
    constexpr Scalar tol = 1.0e-9;
    // n = 4 (RF radar, two-way R^-4 return): ±40 dB per decade of range.
    EXPECT_NEAR(snr_db_at_range(20.0, 1000.0, 1000.0, 4.0), 20.0, tol);   // R = R_ref
    EXPECT_NEAR(snr_db_at_range(20.0, 1000.0, 100.0, 4.0), 60.0, tol);    // 10× closer
    EXPECT_NEAR(snr_db_at_range(20.0, 1000.0, 10000.0, 4.0), -20.0, tol); // 10× farther
    // n = 2 (IR / radiometric, one-way R^-2 source): ±20 dB per decade.
    EXPECT_NEAR(snr_db_at_range(20.0, 1000.0, 100.0, 2.0), 40.0, tol);
    EXPECT_NEAR(snr_db_at_range(20.0, 1000.0, 10000.0, 2.0), 0.0, tol);
    // Contact floor / non-finite range ⇒ the calibrated operating point
    // (no log10(0) → −inf); the live gate rejects non-finite separately.
    EXPECT_EQ(snr_db_at_range(20.0, 1000.0, 0.0, 4.0), 20.0);
}

// ===========================================================================
// J-R7.CH8.3 — spectral / environment gate (per-engagement constant; the live
// analogue of the report's IlluminatorOff / Jammed / DaylightFailure). Shared
// jihad/gnc/seeker_spectral.hpp.
// @req SR-SEE-002 SR-SIM-SEEKER-LOS-006 Rule #12 Rule #23
// ===========================================================================

// seeker_kind < 0 ⇒ spectral gate OFF (bit-exact pre-J-R7.CH8.3 path).
TEST(SeekerLosSpectral, GateOffWhenKindUnset) {
    SeekerLosConfig cfg;  // seeker_kind defaults to kSeekerKindSpectralGateOff
    EXPECT_FALSE(cfg.gates_active());
    EXPECT_TRUE(cfg.spectral_available());
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(model.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
}

// RFSemiActive without its illuminator ⇒ spectrally blind ⇒ never acquires.
TEST(SeekerLosSpectral, SemiActiveBlindWithoutIlluminator) {
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindRFSemiActive;
    cfg.illuminator_on = false;
    std::mt19937_64 rng(7);
    SeekerLosModel blind(cfg, rng);
    EXPECT_TRUE(cfg.gates_active());          // spectral gate counts as active
    EXPECT_FALSE(cfg.spectral_available());
    EXPECT_FALSE(blind.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
    // Illuminator ON ⇒ available (geometry permitting).
    cfg.illuminator_on = true;
    SeekerLosModel lit(cfg, rng);
    EXPECT_TRUE(lit.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
}

// RF (active) under jamming ⇒ Jammed ⇒ never acquires.
TEST(SeekerLosSpectral, RfJammedNeverAcquires) {
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindRFActive;
    cfg.countermeasure = true;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_FALSE(model.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
}

// Optical at night (sun below the daylight horizon) ⇒ DaylightFailure.
TEST(SeekerLosSpectral, OpticalNightBlind) {
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindOptical;
    cfg.daylight_zenith_max_rad = 1.5707963267948966;  // π/2 (horizon)
    cfg.sun_zenith_rad = 2.5;                           // sun well below → night
    std::mt19937_64 rng(7);
    SeekerLosModel night(cfg, rng);
    EXPECT_FALSE(night.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
    // Daytime (sun above horizon) ⇒ available.
    cfg.sun_zenith_rad = 0.5;
    SeekerLosModel day(cfg, rng);
    EXPECT_TRUE(day.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
}

// Passive IR is immune to illuminator / jam / daylight (no spectral denial).
TEST(SeekerLosSpectral, IrImmuneToSpectralDenials) {
    SeekerLosConfig cfg;
    cfg.seeker_kind = jihad::gnc::kSeekerKindIR;
    cfg.countermeasure = true;    // RF jamming does not deny passive IR
    cfg.illuminator_on = false;   // IR needs no illuminator
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(cfg.spectral_available());
    EXPECT_TRUE(model.acquires(Vector3(1000.0, 0.0, 0.0), Vector3::UnitX()));
}

// Rule #23 parity: the shared spectral check yields the fail reasons that
// SeekerModel::measure maps to its FailReason cascade (same order).
TEST(SeekerLosSpectral, SharedCheckMatchesSeekerModelReasons) {
    using jihad::gnc::seeker_spectral_check;
    using SF = jihad::gnc::SeekerSpectralFail;
    EXPECT_EQ(seeker_spectral_check(jihad::gnc::kSeekerKindRFSemiActive, false,
                                    false, 0.0, 1.5),
              SF::IlluminatorOff);
    EXPECT_EQ(seeker_spectral_check(jihad::gnc::kSeekerKindRFActive, true, true,
                                    0.0, 1.5),
              SF::Jammed);
    EXPECT_EQ(seeker_spectral_check(jihad::gnc::kSeekerKindOptical, true, false,
                                    2.5, 1.5),
              SF::DaylightFailure);
    EXPECT_EQ(seeker_spectral_check(jihad::gnc::kSeekerKindIR, false, true, 2.5,
                                    1.5),
              SF::None);
    // Illuminator checked BEFORE jam (a SARH with illuminator off + jammer
    // reports IlluminatorOff first — matches SeekerModel order).
    EXPECT_EQ(seeker_spectral_check(jihad::gnc::kSeekerKindRFSemiActive, false,
                                    true, 0.0, 1.5),
              SF::IlluminatorOff);
}

// ===========================================================================
// J-R7.CH8.4 — gimbal stabilisation envelope gate (shared seeker_gimbal.hpp).
// az = atan2(y, x), el = atan2(-z, sqrt(x²+y²)).
// @req SR-SEE-GIMBAL-001 SR-SIM-SEEKER-LOS-007 Rule #12 Rule #23
// ===========================================================================

// A strap-down seeker's gimbal_acquires is always true (the FOV cone in
// acquires() governs direction instead).
TEST(SeekerLosGimbal, NotGimballedDefersToFov) {
    SeekerLosConfig cfg;  // is_gimballed defaults false
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(model.gimbal_acquires(Vector3(0.0, 1.0, 0.0)));  // 90° off, ok
}

// A gimballed seeker tracks anywhere inside its az/el travel envelope.
TEST(SeekerLosGimbal, WithinEnvelopeAcquires) {
    SeekerLosConfig cfg;
    cfg.is_gimballed = true;
    cfg.gimbal_az_limit_rad = 0.524;  // ~30°
    cfg.gimbal_el_limit_rad = 0.524;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(model.gimbal_acquires(Vector3(1.0, 0.0, 0.0)));  // on-boresight
    // az = 20° (within 30°): los = (cos20, sin20, 0).
    EXPECT_TRUE(model.gimbal_acquires(Vector3(0.9396926, 0.3420201, 0.0)));
    // el = 20° (within 30°): los = (cos20, 0, -sin20).
    EXPECT_TRUE(model.gimbal_acquires(Vector3(0.9396926, 0.0, -0.3420201)));
}

// Beyond the travel envelope the gimbal cannot mechanically reach → reject.
TEST(SeekerLosGimbal, OutsideEnvelopeRejects) {
    SeekerLosConfig cfg;
    cfg.is_gimballed = true;
    cfg.gimbal_az_limit_rad = 0.349;  // ~20°
    cfg.gimbal_el_limit_rad = 0.349;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    // az = 45° (outside 20°): los = (cos45, sin45, 0).
    EXPECT_FALSE(model.gimbal_acquires(Vector3(0.7071068, 0.7071068, 0.0)));
}

// Rule #12 adversarial: a non-finite body LOS rejects (never spuriously locks).
TEST(SeekerLosGimbal, AdversarialNanRejects) {
    SeekerLosConfig cfg;
    cfg.is_gimballed = true;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    EXPECT_FALSE(model.gimbal_acquires(Vector3(nan, 0.0, 0.0)));
}

// Rule #13 / Rule #32: out-of-envelope gimbal limits reject at the ctor gate.
TEST(SeekerLosGimbal, ConfigEnvelopeRejected) {
    std::mt19937_64 rng(7);
    {
        SeekerLosConfig cfg;
        cfg.is_gimballed = true;
        cfg.gimbal_az_limit_rad = 0.0;  // must be > 0
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
    {
        SeekerLosConfig cfg;
        cfg.is_gimballed = true;
        cfg.gimbal_el_limit_rad = 3.0;  // > pi/2
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
}

// ===========================================================================
// J-R7.CH8.5 — smoke / countermeasure obscuration gate (smoke_obscuration.hpp).
// @req SR-DSN-SMOKE-003 SR-SIM-SEEKER-LOS-008 Rule #12 Rule #23
// ===========================================================================

// No smoke deployed ⇒ always transmits (bit-exact pre-J-R7.CH8.5 path).
TEST(SeekerLosSmoke, NoSmokeTransmits) {
    SeekerLosConfig cfg;  // empty smoke_screens
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(model.transmits(Vector3(0.0, 0.0, 0.0),
                                Vector3(1000.0, 0.0, 0.0), 0.0));
}

// A dense screen straddling the LOS collapses the transmittance below the
// threshold → no lock (the live ObscuredByCountermeasure).
TEST(SeekerLosSmoke, DenseScreenOnPathBlocks) {
    SeekerLosConfig cfg;
    jihad::gnc::SmokeInstance inst;
    inst.deploy_time_s = 0.0;
    inst.deploy_position_m = Eigen::Vector3d(500.0, 0.0, 0.0);  // midway on LOS
    inst.spec.kind = jihad::gnc::SmokeKind::WhitePhosphorus;
    inst.spec.initial_density_kg_m3 = 10.0;
    inst.spec.expansion_rate_m_s = 5.0;
    inst.spec.max_radius_m = 50.0;
    inst.spec.drift_velocity_x_m_s = 0.0;
    inst.spec.drift_velocity_y_m_s = 0.0;
    inst.spec.drift_velocity_z_m_s = 0.0;
    cfg.smoke_screens.push_back(inst);
    cfg.low_transmittance_threshold = 0.05;
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_FALSE(model.transmits(Vector3(0.0, 0.0, 0.0),
                                 Vector3(1000.0, 0.0, 0.0), 5.0));
}

// A screen far off the LOS does not obscure → transmits.
TEST(SeekerLosSmoke, OffPathScreenTransmits) {
    SeekerLosConfig cfg;
    jihad::gnc::SmokeInstance inst;
    inst.deploy_time_s = 0.0;
    inst.deploy_position_m = Eigen::Vector3d(500.0, 5000.0, 0.0);  // 5 km off
    inst.spec.kind = jihad::gnc::SmokeKind::WhitePhosphorus;
    inst.spec.initial_density_kg_m3 = 10.0;
    inst.spec.max_radius_m = 30.0;
    cfg.smoke_screens.push_back(inst);
    std::mt19937_64 rng(7);
    SeekerLosModel model(cfg, rng);
    EXPECT_TRUE(model.transmits(Vector3(0.0, 0.0, 0.0),
                                Vector3(1000.0, 0.0, 0.0), 5.0));
}

// Rule #13 / Rule #32: out-of-envelope smoke config rejects at the ctor gate.
TEST(SeekerLosSmoke, ConfigEnvelopeRejected) {
    std::mt19937_64 rng(7);
    jihad::gnc::SmokeInstance inst;
    inst.deploy_position_m = Eigen::Vector3d(500.0, 0.0, 0.0);
    {
        SeekerLosConfig cfg;
        cfg.smoke_screens.push_back(inst);
        cfg.low_transmittance_threshold = 2.0;  // > 1
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
    {
        SeekerLosConfig cfg;
        cfg.smoke_screens.push_back(inst);
        cfg.smoke_integration_step_m = 0.0;  // must be > 0
        EXPECT_THROW(SeekerLosModel(cfg, rng), std::invalid_argument);
    }
}
