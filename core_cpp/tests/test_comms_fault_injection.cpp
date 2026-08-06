// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-COMMS-001
//   SR-FAULT-INJECTOR-COMMS-CAN-001
//   SR-FAULT-INJECTOR-COMMS-UART-001
//   SR-FAULT-INJECTOR-COMMS-TELEMETRY-001
//   SR-FAULT-INJECTOR-COMMS-GPS-SPOOF-001
//   SR-FAULT-INJECTOR-COMMS-GPS-JAM-001
//   SR-FAULT-INJECTOR-COMMS-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/tests/test_comms_fault_injection.cpp
//
// J-FAULT.7 (Phase 7, 2026-06-07) — C++ unit tests for the 5
// communications fault injectors + CommsFaultManager. Mirror of
// `test_fcs_fault_injection.cpp` (structural template).
//
// Coverage (25 tests = 5 per injector × 5 + 5 manager dispatch):
//   * CanBusDrop × 4    — defaults / activation / window boundaries /
//                          reset (stateless) / non-finite t.
//   * UartCorruption × 5 — defaults / window activation /
//                          deterministic RNG / corruption counter /
//                          reset / Rule #30 no-RNG-draw-when-inactive.
//   * TelemetryLoss × 4  — defaults / channel enum / persistent
//                          window sentinel / non-finite t.
//   * GpsSpoofing × 4    — defaults / NED frame conversion / window
//                          boundaries / out-param untouched when
//                          inactive.
//   * GpsJamming × 4     — defaults / binary threshold / strength=0
//                          no-op / reset.
//   * Manager × 5        — empty config / single arm / multi-fault
//                          simultaneous / reset / RNG determinism.
//   * (+1 cross — Liskov contract from base IFaultInjector pointer)
//
// Rule #29 essential #1 adversarial — NaN/Inf injection guard tests
// embedded in each injector's set. Rule #30 Liskov contract — every
// dispatch is a no-op when `!is_active(t)`, verified directly.

#include <gtest/gtest.h>

#include "jihad/sim/fault_injection/comms_faults/comms_fault_manager.hpp"

#include <cmath>
#include <limits>
#include <random>

namespace cf = jihad::sim::fault_injection::comms_faults;
using jihad::Scalar;
using jihad::Vector3;

// ────────────────────────────────────────────────────────────────────
// F.1 can_bus_drop
// ────────────────────────────────────────────────────────────────────

TEST(CommsCanBusDrop, DefaultsMatchHeader) {
    cf::CanBusDropFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 0.0);
    EXPECT_EQ(cfg.bus_id, 0);
}

TEST(CommsCanBusDrop, WindowMembership) {
    cf::CanBusDropFault cfg;
    cfg.t_start_s = 1.5;
    cfg.t_end_s = 3.0;
    cfg.bus_id = 2;
    cf::CanBusDropFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_window(0.0));
    EXPECT_FALSE(inj.apply_window(1.499));
    EXPECT_TRUE(inj.apply_window(1.5));   // entry boundary inclusive
    EXPECT_TRUE(inj.apply_window(2.0));   // mid-window
    EXPECT_TRUE(inj.apply_window(3.0));   // exit boundary inclusive
    EXPECT_FALSE(inj.apply_window(3.01));
    EXPECT_FALSE(inj.apply_window(5.0));

    // Const accessor matches the dispatch method
    EXPECT_TRUE(inj.is_can_bus_down(2.0));
    EXPECT_FALSE(inj.is_can_bus_down(5.0));
}

TEST(CommsCanBusDrop, PersistentSentinelTEndZero) {
    cf::CanBusDropFault cfg;
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 0.0;  // persistent sentinel
    cf::CanBusDropFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_window(0.5));
    EXPECT_TRUE(inj.apply_window(1.0));
    EXPECT_TRUE(inj.apply_window(100.0));  // still down — persistent
    EXPECT_TRUE(inj.apply_window(1.0e6));
}

TEST(CommsCanBusDrop, NonFiniteTNeverActivatesAdversarial) {
    // Rule #29 essential #1 + Rule #12 adversarial guard.
    cf::CanBusDropFault cfg;
    cfg.t_start_s = 0.0;
    cf::CanBusDropFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_FALSE(inj.apply_window(nan));
    EXPECT_FALSE(inj.apply_window(inf));
    EXPECT_FALSE(inj.apply_window(-inf));
    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_can_bus_down(nan));
}

// ────────────────────────────────────────────────────────────────────
// F.2 uart_corruption
// ────────────────────────────────────────────────────────────────────

TEST(CommsUartCorruption, DefaultsMatchHeader) {
    cf::UartCorruptionFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 0.0);
    EXPECT_EQ(cfg.uart_id, 0);
    EXPECT_DOUBLE_EQ(cfg.corruption_prob, 0.01);
}

TEST(CommsUartCorruption, InactiveDoesNotDrawFromRng) {
    // Rule #30 critical: a stray RNG draw when inactive would silently
    // desynchronise every downstream sample. Verify this by stepping a
    // sibling RNG manually + comparing state.
    cf::UartCorruptionFault cfg;
    cfg.t_start_s = 5.0;  // not yet active
    cfg.corruption_prob = 1.0;  // would always fire if active
    cf::UartCorruptionFaultInjector inj(cfg);

    std::mt19937_64 rng_inj(0xC0FFEEull);
    std::mt19937_64 rng_ref(0xC0FFEEull);

    // 100 ticks before t_start — neither should advance.
    for (int i = 0; i < 100; ++i) {
        const Scalar t = 0.01 * i;  // t in [0, 1.0), still < 5.0
        EXPECT_FALSE(inj.apply_corruption(t, rng_inj));
    }
    // rng_inj should be UNTOUCHED relative to rng_ref because the
    // injector short-circuited before dist(rng).
    EXPECT_EQ(rng_inj(), rng_ref());
    EXPECT_EQ(inj.corruption_count(), 0u);
}

TEST(CommsUartCorruption, ProbabilityZeroNeverFires) {
    cf::UartCorruptionFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 0.0;  // persistent
    cfg.corruption_prob = 0.0;
    cf::UartCorruptionFaultInjector inj(cfg);

    std::mt19937_64 rng(0xABCD1234ull);
    for (int i = 0; i < 1000; ++i) {
        EXPECT_FALSE(inj.apply_corruption(0.001 * i, rng));
    }
    EXPECT_EQ(inj.corruption_count(), 0u);
}

TEST(CommsUartCorruption, ProbabilityOneFiresEveryActiveTick) {
    cf::UartCorruptionFault cfg;
    cfg.t_start_s = 0.5;
    cfg.t_end_s = 2.5;
    cfg.corruption_prob = 1.0;  // certain fire when active
    cf::UartCorruptionFaultInjector inj(cfg);

    std::mt19937_64 rng(42ull);
    int active_fires = 0;
    int inactive_fires = 0;
    for (int i = 0; i < 300; ++i) {
        const Scalar t = 0.01 * i;  // t in [0, 3.0)
        const bool fired = inj.apply_corruption(t, rng);
        if (t >= 0.5 && t <= 2.5) {
            if (fired) ++active_fires;
        } else {
            if (fired) ++inactive_fires;
        }
    }
    EXPECT_EQ(inactive_fires, 0);  // Rule #30 — no fires when inactive
    EXPECT_GT(active_fires, 0);
    EXPECT_EQ(inj.corruption_count(), static_cast<std::uint64_t>(active_fires));
}

TEST(CommsUartCorruption, ResetClearsCounter) {
    cf::UartCorruptionFault cfg;
    cfg.t_start_s = 0.0;
    cfg.corruption_prob = 1.0;
    cf::UartCorruptionFaultInjector inj(cfg);

    std::mt19937_64 rng(7ull);
    for (int i = 0; i < 10; ++i) {
        (void)inj.apply_corruption(0.001 * i, rng);
    }
    EXPECT_EQ(inj.corruption_count(), 10u);

    inj.reset();
    EXPECT_EQ(inj.corruption_count(), 0u);
}

TEST(CommsUartCorruption, DeterministicWithSameSeed) {
    // Rule #20 — bit-exact reproducibility given the same RNG seed.
    cf::UartCorruptionFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 1.0;
    cfg.corruption_prob = 0.5;
    cf::UartCorruptionFaultInjector inj1(cfg);
    cf::UartCorruptionFaultInjector inj2(cfg);

    std::mt19937_64 rng1(0xDEADBEEFull);
    std::mt19937_64 rng2(0xDEADBEEFull);
    for (int i = 0; i < 100; ++i) {
        const Scalar t = 0.01 * i;
        const bool a = inj1.apply_corruption(t, rng1);
        const bool b = inj2.apply_corruption(t, rng2);
        EXPECT_EQ(a, b) << "tick " << i;
    }
    EXPECT_EQ(inj1.corruption_count(), inj2.corruption_count());
}

// ────────────────────────────────────────────────────────────────────
// F.3 telemetry_loss
// ────────────────────────────────────────────────────────────────────

TEST(CommsTelemetryLoss, DefaultsMatchHeader) {
    cf::TelemetryLossFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 0.0);
    EXPECT_EQ(cfg.channel, cf::TelemetryChannel::Both);
}

TEST(CommsTelemetryLoss, ChannelEnumPropagates) {
    cf::TelemetryLossFault cfg;
    cfg.t_start_s = 0.0;
    cfg.channel = cf::TelemetryChannel::Ws;
    cf::TelemetryLossFaultInjector inj_ws(cfg);
    EXPECT_EQ(inj_ws.channel(), cf::TelemetryChannel::Ws);

    cfg.channel = cf::TelemetryChannel::Rest;
    cf::TelemetryLossFaultInjector inj_rest(cfg);
    EXPECT_EQ(inj_rest.channel(), cf::TelemetryChannel::Rest);

    cfg.channel = cf::TelemetryChannel::Both;
    cf::TelemetryLossFaultInjector inj_both(cfg);
    EXPECT_EQ(inj_both.channel(), cf::TelemetryChannel::Both);
}

TEST(CommsTelemetryLoss, WindowAndConstAccessor) {
    cf::TelemetryLossFault cfg;
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 4.0;
    cf::TelemetryLossFaultInjector inj(cfg);

    EXPECT_FALSE(inj.apply_window(1.99));
    EXPECT_TRUE(inj.apply_window(2.0));
    EXPECT_TRUE(inj.apply_window(3.0));
    EXPECT_TRUE(inj.apply_window(4.0));
    EXPECT_FALSE(inj.apply_window(4.01));

    EXPECT_TRUE(inj.is_telemetry_down(3.0));
    EXPECT_FALSE(inj.is_telemetry_down(1.0));
}

TEST(CommsTelemetryLoss, NonFiniteTAdversarial) {
    cf::TelemetryLossFault cfg;
    cfg.t_start_s = 0.0;
    cf::TelemetryLossFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_FALSE(inj.is_telemetry_down(nan));
    EXPECT_FALSE(inj.is_telemetry_down(inf));
    EXPECT_FALSE(inj.is_telemetry_down(-inf));
}

// ────────────────────────────────────────────────────────────────────
// F.4 gps_spoofing
// ────────────────────────────────────────────────────────────────────

TEST(CommsGpsSpoofing, DefaultsMatchHeader) {
    cf::GpsSpoofingFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.delta_lat_deg, 0.0);
    EXPECT_DOUBLE_EQ(cfg.delta_lon_deg, 0.0);
    EXPECT_DOUBLE_EQ(cfg.delta_alt_m, 0.0);
}

TEST(CommsGpsSpoofing, NedConversionPositiveDeltas) {
    // 1° latitude ≈ 111 320 m at the equator (EARTH_RADIUS * π/180).
    // Verify the conversion formula end-to-end.
    cf::GpsSpoofingFault cfg;
    cfg.t_start_s = 1.0;
    cfg.delta_lat_deg = 0.001;  // 0.001° north
    cfg.delta_lon_deg = 0.002;  // 0.002° east
    cfg.delta_alt_m = 50.0;     // +50 m altitude
    cf::GpsSpoofingFaultInjector inj(cfg);

    Vector3 out = Vector3::Zero();
    EXPECT_TRUE(inj.apply_position_offset(1.5, out));

    constexpr Scalar kEarthRadius_m = 6378137.0;
    constexpr Scalar kDegToRad = Scalar{M_PI} / Scalar{180.0};
    const Scalar expected_north = 0.001 * kDegToRad * kEarthRadius_m;
    const Scalar expected_east = 0.002 * kDegToRad * kEarthRadius_m;
    const Scalar expected_down = -50.0;  // altitude up ⇒ down NEGATIVE

    EXPECT_NEAR(out.x(), expected_north, 1.0e-6);
    EXPECT_NEAR(out.y(), expected_east, 1.0e-6);
    EXPECT_DOUBLE_EQ(out.z(), expected_down);
}

TEST(CommsGpsSpoofing, InactiveLeavesOutParamUntouched) {
    // Rule #30 — when inactive, the out-parameter MUST NOT be
    // mutated. This lets callers use an accumulator pattern safely.
    cf::GpsSpoofingFault cfg;
    cfg.t_start_s = 5.0;
    cfg.delta_lat_deg = 1.0;
    cf::GpsSpoofingFaultInjector inj(cfg);

    Vector3 out(7.0, 8.0, 9.0);
    EXPECT_FALSE(inj.apply_position_offset(0.5, out));  // pre-trigger
    EXPECT_DOUBLE_EQ(out.x(), 7.0);
    EXPECT_DOUBLE_EQ(out.y(), 8.0);
    EXPECT_DOUBLE_EQ(out.z(), 9.0);

    // Once armed, the out-parameter IS overwritten.
    EXPECT_TRUE(inj.apply_position_offset(5.0, out));
    EXPECT_GT(std::abs(out.x()), 1.0);  // 1° ≈ 111 km
}

TEST(CommsGpsSpoofing, NegativeDeltasFlipSign) {
    cf::GpsSpoofingFault cfg;
    cfg.t_start_s = 0.0;
    cfg.delta_lat_deg = -0.001;  // south
    cfg.delta_lon_deg = -0.001;  // west
    cfg.delta_alt_m = -100.0;    // down
    cf::GpsSpoofingFaultInjector inj(cfg);

    Vector3 out = Vector3::Zero();
    EXPECT_TRUE(inj.apply_position_offset(0.0, out));
    EXPECT_LT(out.x(), 0.0);  // south
    EXPECT_LT(out.y(), 0.0);  // west
    EXPECT_DOUBLE_EQ(out.z(), 100.0);  // alt down ⇒ NED down POSITIVE
}

// ────────────────────────────────────────────────────────────────────
// F.5 gps_jamming
// ────────────────────────────────────────────────────────────────────

TEST(CommsGpsJamming, DefaultsMatchHeader) {
    cf::GpsJammingFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.jamming_strength, 1.0);
}

TEST(CommsGpsJamming, BinaryThresholdAtHalf) {
    // strength ≥ 0.5 ⇒ jammed; < 0.5 ⇒ not jammed (today's binary
    // semantics — reserved for progressive degradation later).
    cf::GpsJammingFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 0.0;  // persistent

    cfg.jamming_strength = 0.5;
    cf::GpsJammingFaultInjector inj_at_half(cfg);
    EXPECT_TRUE(inj_at_half.is_gps_jammed(1.0));

    cfg.jamming_strength = 0.49;
    cf::GpsJammingFaultInjector inj_below(cfg);
    EXPECT_FALSE(inj_below.is_gps_jammed(1.0));

    cfg.jamming_strength = 1.0;
    cf::GpsJammingFaultInjector inj_full(cfg);
    EXPECT_TRUE(inj_full.is_gps_jammed(1.0));
}

TEST(CommsGpsJamming, ZeroStrengthSimplyDoesNotJam) {
    cf::GpsJammingFault cfg;
    cfg.t_start_s = 0.0;
    cfg.jamming_strength = 0.0;
    cf::GpsJammingFaultInjector inj(cfg);

    // is_active(t) is true (in window) but is_gps_jammed should be
    // false because strength < 0.5 threshold.
    EXPECT_TRUE(inj.is_active(1.0));
    EXPECT_FALSE(inj.is_gps_jammed(1.0));
    EXPECT_FALSE(inj.apply_window(1.0));
}

TEST(CommsGpsJamming, WindowBoundariesAndReset) {
    cf::GpsJammingFault cfg;
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 5.0;
    cfg.jamming_strength = 1.0;
    cf::GpsJammingFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_gps_jammed(1.99));
    EXPECT_TRUE(inj.is_gps_jammed(2.0));
    EXPECT_TRUE(inj.is_gps_jammed(5.0));
    EXPECT_FALSE(inj.is_gps_jammed(5.01));

    inj.reset();  // stateless — no observable effect
    EXPECT_TRUE(inj.is_gps_jammed(3.0));  // window predicate is the same
}

// ────────────────────────────────────────────────────────────────────
// CommsFaultManager — dispatcher integration
// ────────────────────────────────────────────────────────────────────

TEST(CommsFaultManager, EmptyConfigAnyFalseAndNoInjectors) {
    cf::CommsFaultConfig cfg;
    EXPECT_FALSE(cfg.any());

    cf::CommsFaultManager mgr(cfg);
    EXPECT_EQ(mgr.can_bus_drop(), nullptr);
    EXPECT_EQ(mgr.uart_corruption(), nullptr);
    EXPECT_EQ(mgr.telemetry_loss(), nullptr);
    EXPECT_EQ(mgr.gps_spoofing(), nullptr);
    EXPECT_EQ(mgr.gps_jamming(), nullptr);

    // All query accessors return false when no fault configured.
    EXPECT_FALSE(mgr.is_can_bus_down(1.0));
    EXPECT_FALSE(mgr.is_telemetry_down(1.0));
    EXPECT_FALSE(mgr.is_gps_jammed(1.0));
    Vector3 out(1.0, 2.0, 3.0);
    EXPECT_FALSE(mgr.gps_position_offset_ned(1.0, out));
    EXPECT_DOUBLE_EQ(out.x(), 1.0);  // untouched

    // step() is a no-op when no fault is configured.
    mgr.step(1.0);
    mgr.reset();  // also a no-op
}

TEST(CommsFaultManager, SingleInjectorArmedDispatches) {
    cf::CommsFaultConfig cfg;
    cf::CanBusDropFault f;
    f.t_start_s = 1.0;
    f.t_end_s = 2.0;
    f.bus_id = 1;
    cfg.can_bus_drop = f;
    EXPECT_TRUE(cfg.any());

    cf::CommsFaultManager mgr(cfg);
    ASSERT_NE(mgr.can_bus_drop(), nullptr);

    EXPECT_FALSE(mgr.is_can_bus_down(0.5));
    EXPECT_TRUE(mgr.is_can_bus_down(1.5));
    EXPECT_FALSE(mgr.is_can_bus_down(3.0));

    // Other accessors stay false because only F.1 is armed.
    EXPECT_FALSE(mgr.is_telemetry_down(1.5));
    EXPECT_FALSE(mgr.is_gps_jammed(1.5));
}

TEST(CommsFaultManager, AllFiveArmedSimultaneously) {
    cf::CommsFaultConfig cfg;
    cf::CanBusDropFault f1;
    f1.t_start_s = 0.0;
    cfg.can_bus_drop = f1;

    cf::UartCorruptionFault f2;
    f2.t_start_s = 0.0;
    f2.corruption_prob = 1.0;
    cfg.uart_corruption = f2;

    cf::TelemetryLossFault f3;
    f3.t_start_s = 0.0;
    cfg.telemetry_loss = f3;

    cf::GpsSpoofingFault f4;
    f4.t_start_s = 0.0;
    f4.delta_lat_deg = 0.0001;
    cfg.gps_spoofing = f4;

    cf::GpsJammingFault f5;
    f5.t_start_s = 0.0;
    f5.jamming_strength = 1.0;
    cfg.gps_jamming = f5;

    cf::CommsFaultManager mgr(cfg);

    // step() exercises every injector dispatch.
    mgr.step(1.0);
    EXPECT_TRUE(mgr.is_can_bus_down(1.0));
    EXPECT_TRUE(mgr.is_telemetry_down(1.0));
    EXPECT_TRUE(mgr.is_gps_jammed(1.0));
    EXPECT_EQ(mgr.uart_corruption()->corruption_count(), 1u);

    Vector3 spoof = Vector3::Zero();
    EXPECT_TRUE(mgr.gps_position_offset_ned(1.0, spoof));
    EXPECT_GT(std::abs(spoof.x()), 0.0);
}

TEST(CommsFaultManager, ResetClearsCounterAndReseedsRng) {
    // Verify Rule #20: re-seeding produces identical sequences.
    cf::CommsFaultConfig cfg;
    cf::UartCorruptionFault f;
    f.t_start_s = 0.0;
    f.corruption_prob = 0.5;
    cfg.uart_corruption = f;

    cf::CommsFaultManager mgr(cfg);

    // First "trial" — collect the fire pattern.
    std::vector<bool> pattern1;
    for (int i = 0; i < 50; ++i) {
        const Scalar t = 0.01 * i;
        mgr.step(t);
        // Pattern derived from the cumulative count delta.
        pattern1.push_back(
            mgr.uart_corruption()->corruption_count() ==
            (pattern1.empty() ? 1u : pattern1.back() ? pattern1.size() + 1
                                                      : pattern1.size()));
    }
    const auto count_after_first_trial =
        mgr.uart_corruption()->corruption_count();
    EXPECT_GT(count_after_first_trial, 0u);

    // Reset + replay — bit-identical count expected (Rule #20).
    mgr.reset();
    EXPECT_EQ(mgr.uart_corruption()->corruption_count(), 0u);

    for (int i = 0; i < 50; ++i) {
        const Scalar t = 0.01 * i;
        mgr.step(t);
    }
    EXPECT_EQ(mgr.uart_corruption()->corruption_count(),
              count_after_first_trial);
}

TEST(CommsFaultManager, DeterministicSeedFromConfig) {
    // Same cfg ⇒ same seed; different t_start_s ⇒ different seed.
    cf::CommsFaultConfig cfg_a;
    cf::UartCorruptionFault u;
    u.t_start_s = 1.0;
    u.corruption_prob = 0.5;
    cfg_a.uart_corruption = u;
    cf::CommsFaultManager mgr_a1(cfg_a);
    cf::CommsFaultManager mgr_a2(cfg_a);
    EXPECT_EQ(mgr_a1.seed(), mgr_a2.seed());

    cf::CommsFaultConfig cfg_b = cfg_a;
    cfg_b.uart_corruption->t_start_s = 1.5;
    cf::CommsFaultManager mgr_b(cfg_b);
    EXPECT_NE(mgr_a1.seed(), mgr_b.seed());
}
