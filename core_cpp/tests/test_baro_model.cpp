/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// CATEGORY: design_only
//
// test_baro_model.cpp — J-ATM-UNIFY.5.2a: the baro noise + rate-gating
// pipeline (closing the J-R7.9.6 deferral). Proves:
//   * Rule #20 bit-exact passthrough with the default config (no RNG draw).
//   * ONE physical pressure-noise draw propagated self-consistently to the
//     altitude channel via the named sea-level hydrostatic slope
//     (altitude perturbation == -k * pressure perturbation).
//   * update_hz rate-gating (held reading between updates; fresh at cadence).
//   * determinism for a fixed seed.
//
// The drift-fault composition is covered by test_sensor_fault_injection.cpp;
// here we exercise the noise + rate-gating that landed in J-ATM-UNIFY.5.2a.

#include "jihad/sim/sensor_models/baro_model.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <random>
#include <vector>

namespace {

namespace sm = jihad::sim::sensor_models;
using jihad::Scalar;

// Mirror of the .cpp's named constant (kept local so a drift in the model's
// slope is caught here, Rule #59 test-the-tester spirit).
constexpr Scalar kBaroAltPerPa_m = Scalar{1.0} / (Scalar{1.225} * Scalar{9.80665});

TEST(BaroNoise, BitExactPassthroughWithDefaultConfig) {
    // Default config: noise_rms_pa == 0, update_hz == 0, no fault ⇒ the model
    // must be byte-identical to the J-R7.9.5 passthrough AND must not advance
    // the caller-owned RNG (Rule #20).
    sm::BaroConfig cfg;
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(42);
    const std::mt19937_64 rng_before = rng;

    auto s = m.sample(0.5, 101325.0, 500.0, rng);
    EXPECT_EQ(s.pressure_pa, 101325.0);
    EXPECT_EQ(s.altitude_m, 500.0);
    EXPECT_TRUE(s.is_new);
    EXPECT_TRUE(rng == rng_before) << "default config must not draw from the RNG";
}

TEST(BaroNoise, AltitudePerturbationConsistentWithPressureDraw) {
    // ONE noise source: the altitude perturbation is EXACTLY -k * dp for the
    // same draw (higher pressure reads as lower altitude). This pins the
    // self-consistent propagation (not two independent draws).
    sm::BaroConfig cfg;
    cfg.noise_rms_pa = 5.0;
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(123);
    const Scalar p_truth = 90000.0;
    const Scalar h_truth = 1000.0;

    for (int i = 0; i < 20; ++i) {
        auto s = m.sample(0.01 * i, p_truth, h_truth, rng);
        const Scalar dp = s.pressure_pa - p_truth;
        EXPECT_NEAR(s.altitude_m - h_truth, -kBaroAltPerPa_m * dp, 1e-9);
        EXPECT_TRUE(s.is_new);
    }
}

TEST(BaroNoise, NoiseActuallyPerturbsBothChannels) {
    sm::BaroConfig cfg;
    cfg.noise_rms_pa = 10.0;
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(55);
    bool saw_pressure_change = false;
    bool saw_altitude_change = false;
    for (int i = 0; i < 50; ++i) {
        auto s = m.sample(0.01 * i, 90000.0, 1000.0, rng);
        if (std::abs(s.pressure_pa - 90000.0) > 1e-6) saw_pressure_change = true;
        if (std::abs(s.altitude_m - 1000.0) > 1e-9) saw_altitude_change = true;
    }
    EXPECT_TRUE(saw_pressure_change);
    EXPECT_TRUE(saw_altitude_change);
}

TEST(BaroNoise, RateGatingHoldsBetweenUpdatesAndRefreshesAtCadence) {
    sm::BaroConfig cfg;
    cfg.noise_rms_pa = 3.0;
    cfg.update_hz = 10.0;  // period = 0.1 s
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(7);

    // First call: has_emitted_ is false ⇒ fresh sample + cache.
    auto s0 = m.sample(0.0, 90000.0, 1000.0, rng);
    EXPECT_TRUE(s0.is_new);

    // t=0.05 < period ⇒ held reading (is_new=false), identical to s0.
    auto s1 = m.sample(0.05, 90000.0, 1000.0, rng);
    EXPECT_FALSE(s1.is_new);
    EXPECT_EQ(s1.pressure_pa, s0.pressure_pa);
    EXPECT_EQ(s1.altitude_m, s0.altitude_m);

    // t=0.10 >= period ⇒ fresh draw again.
    auto s2 = m.sample(0.10, 90000.0, 1000.0, rng);
    EXPECT_TRUE(s2.is_new);
}

TEST(BaroNoise, EmitsEveryTickWhenUpdateHzZero) {
    sm::BaroConfig cfg;
    cfg.noise_rms_pa = 2.0;  // update_hz stays 0 (default)
    sm::BaroModel m(cfg);
    std::mt19937_64 rng(9);
    for (int i = 0; i < 5; ++i) {
        auto s = m.sample(0.01 * i, 90000.0, 1000.0, rng);
        EXPECT_TRUE(s.is_new);
    }
}

TEST(BaroNoise, DeterministicForSameSeed) {
    auto run = []() {
        sm::BaroConfig cfg;
        cfg.noise_rms_pa = 4.0;
        sm::BaroModel m(cfg);
        std::mt19937_64 rng(2026);
        std::vector<Scalar> out;
        for (int i = 0; i < 10; ++i) {
            auto s = m.sample(0.01 * i, 90000.0, 1000.0, rng);
            out.push_back(s.pressure_pa);
            out.push_back(s.altitude_m);
        }
        return out;
    };
    EXPECT_EQ(run(), run());
}

}  // namespace
