// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENGINE-001
// CATEGORY: design_only
//
// test_engine_fault_injection.cpp — J-FAULT.3.0 + J-FAULT.3.1 + J-FAULT.3.5
// (Phase 3 founding, 2026-06-06).
//
// Covers the Phase 3 engine fault foundation:
//   * IEngineFaultInjector base + EngineFaultManager bridge (J-FAULT.3.0)
//   * FlameoutFaultInjector (C.1, Pattern A — direct engine mutation via
//     IPropulsionSource::set_burn_terminator_s — J-FAULT.3.1)
//   * CombustionInstabilityFaultInjector (C.7, Pattern B — scalar
//     multiplier accumulator + deterministic RNG seeded from t_start_s
//     — J-FAULT.3.5)
//
// Mirror of test_actuator_fault_injection.cpp (Phase 2 sibling). Each
// test exercises one essential invariant from the founding session
// (Rule #29 essentials #1 adversarial + #2 baseline + #6 fault-injection).

#include <gtest/gtest.h>

#include "jihad/dynamics/propulsion.hpp"
#include "jihad/sim/fault_injection/engine_faults/engine_fault_manager.hpp"

#include <cmath>
#include <vector>

namespace {

using jihad::dynamics::FlameoutFault;
using jihad::dynamics::NozzleBurnThroughFault;  // J-FAULT.3.3 (C.5)
using jihad::dynamics::PropulsionConfig;
using jihad::dynamics::PropulsionInputs;
using jihad::dynamics::PropulsionModel;
using jihad::dynamics::ThrustAsymmetryFault;  // J-FAULT.3.2 (C.4)
using jihad::dynamics::ThrustScaleFault;       // J-FAULT.3.2 (C.2/C.3)
using jihad::propulsion::CombustionInstabilityFault;
using jihad::sim::fault_injection::engine_faults::CombustionInstabilityFaultInjector;
using jihad::sim::fault_injection::engine_faults::EngineFaultConfig;
using jihad::sim::fault_injection::engine_faults::EngineFaultManager;
using jihad::sim::fault_injection::engine_faults::FlameoutFaultInjector;
using jihad::sim::fault_injection::engine_faults::NozzleBurnThroughFaultInjector;  // J-FAULT.3.3
using jihad::sim::fault_injection::engine_faults::ThrustAsymmetryFaultInjector;  // J-FAULT.3.2
using jihad::sim::fault_injection::engine_faults::ThrustScaleFaultInjector;      // J-FAULT.3.2

// Build a static-curve PropulsionModel for testing. The exact thrust
// values don't matter — we test the injector activation + the engine
// hook, not the thrust curve.
PropulsionModel make_test_engine() {
    PropulsionConfig cfg{};
    // 4-point thrust curve: hold 100 N for 0..4 s, then 0.
    std::vector<jihad::Scalar> time_data = {0.0, 0.5, 4.0, 4.5};
    std::vector<jihad::Scalar> thrust_data = {100.0, 100.0, 100.0, 0.0};
    // 4th ctor arg: optional mass_flow_data. nullopt ⇒ derived from
    // total_impulse / Isp (or zero when no Isp configured) — fine for
    // our tests which only inspect thrust + the burn-terminator hook.
    return PropulsionModel(time_data, thrust_data, std::nullopt, cfg);
}

PropulsionInputs make_inputs(jihad::Scalar t_s) {
    PropulsionInputs in{};
    in.t_s = t_s;
    return in;
}

// =====================================================================
// J-FAULT.3.1 — FlameoutFault (C.1, Pattern A)
// =====================================================================

TEST(EngineFaultFlameout, InertBeforeTStart) {
    // Rule #30 Liskov contract: !is_active(t_now_s) ⇒ apply is a no-op.
    auto engine = make_test_engine();
    FlameoutFault cfg{};
    cfg.t_start_s = 3.0;
    FlameoutFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(0.0));
    EXPECT_FALSE(injector.is_active(1.0));
    EXPECT_FALSE(injector.is_active(2.99));

    // Calling apply BEFORE t_start_s leaves the engine unchanged.
    injector.apply(engine, 1.0);
    EXPECT_FALSE(engine.burn_terminator_s().has_value());

    // The engine still produces thrust at t=2.0 (pre-flameout).
    auto thrust = engine.evaluate(make_inputs(2.0));
    EXPECT_GT(thrust.thrust, 0.0);
    EXPECT_TRUE(thrust.motor_on);
}

TEST(EngineFaultFlameout, ArmsAtTStartAndCutsThrust) {
    // Rule #29 essential #6 (fault-injection): the injector activates
    // exactly at t_start_s and forces zero thrust via the engine hook.
    auto engine = make_test_engine();
    FlameoutFault cfg{};
    cfg.t_start_s = 2.0;
    FlameoutFaultInjector injector(cfg);

    // First tick at exactly t_start_s — arms the terminator.
    injector.apply(engine, 2.0);
    EXPECT_TRUE(injector.armed());
    EXPECT_TRUE(engine.burn_terminator_s().has_value());
    EXPECT_DOUBLE_EQ(*engine.burn_terminator_s(), 2.0);

    // The engine returns zero thrust + motor_on=false from this tick on.
    auto thrust_at_start = engine.evaluate(make_inputs(2.0));
    EXPECT_DOUBLE_EQ(thrust_at_start.thrust, 0.0);
    EXPECT_FALSE(thrust_at_start.motor_on);

    auto thrust_after = engine.evaluate(make_inputs(3.0));
    EXPECT_DOUBLE_EQ(thrust_after.thrust, 0.0);
    EXPECT_FALSE(thrust_after.motor_on);
}

TEST(EngineFaultFlameout, IdempotentReArming) {
    // Pattern A's armed_ guard prevents re-issuing the override every tick.
    auto engine = make_test_engine();
    FlameoutFault cfg{};
    cfg.t_start_s = 1.0;
    FlameoutFaultInjector injector(cfg);

    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());

    // Calling apply again does NOT change the terminator (already set).
    injector.apply(engine, 1.5);
    injector.apply(engine, 2.0);
    EXPECT_TRUE(injector.armed());
    EXPECT_DOUBLE_EQ(*engine.burn_terminator_s(), 1.0);  // first armed value
}

TEST(EngineFaultFlameout, ResetClearsArmedForMonteCarloIndependence) {
    // Rule #20 determinism: between Monte Carlo trials, the injector's
    // local armed flag must clear so the next trial starts un-fired.
    // (The engine's burn_terminator_s override is released by the
    // EngineFaultManager::reset orchestrator, not by the injector itself.)
    auto engine = make_test_engine();
    FlameoutFault cfg{};
    cfg.t_start_s = 0.5;
    FlameoutFaultInjector injector(cfg);

    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());

    injector.reset();
    EXPECT_FALSE(injector.armed());

    // After the engine's terminator is also cleared, apply re-arms cleanly.
    engine.clear_burn_terminator();
    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());
}

TEST(EngineFaultFlameout, NaNTimestampIsInactive) {
    // Rule #12 adversarial: a NaN/Inf t_now_s must NOT satisfy `>= t_start`.
    auto engine = make_test_engine();
    FlameoutFault cfg{};
    cfg.t_start_s = 1.0;
    FlameoutFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::quiet_NaN()));
    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::infinity()));

    injector.apply(engine, std::numeric_limits<double>::quiet_NaN());
    EXPECT_FALSE(injector.armed());
    EXPECT_FALSE(engine.burn_terminator_s().has_value());
}

// =====================================================================
// J-FAULT.3.5 — CombustionInstabilityFault (C.7, Pattern B)
// =====================================================================

TEST(EngineFaultCombustionInstability, InertBeforeTStart) {
    // Rule #30 Liskov: !is_active ⇒ no contribution AND no RNG draw.
    CombustionInstabilityFault cfg{};
    cfg.t_start_s = 2.0;
    cfg.frequency_hz = 500.0;
    cfg.amplitude_pct = 0.10;
    cfg.noise_sigma_pct = 0.02;
    CombustionInstabilityFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(0.0));
    EXPECT_FALSE(injector.is_active(1.99));

    std::mt19937_64 rng(42);
    jihad::Scalar multiplier = 0.0;

    injector.apply_modulation(0.5, multiplier, rng);
    EXPECT_DOUBLE_EQ(multiplier, 0.0);

    injector.apply_modulation(1.5, multiplier, rng);
    EXPECT_DOUBLE_EQ(multiplier, 0.0);
}

TEST(EngineFaultCombustionInstability, ProducesSinusoidalAfterTStart) {
    // Rule #29 essential #6: verify the amplitude envelope.
    // With noise_sigma = 0 the multiplier is pure amplitude·sin(2π·f·dt).
    CombustionInstabilityFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 0.0;  // persistent
    cfg.frequency_hz = 100.0;
    cfg.amplitude_pct = 0.05;
    cfg.noise_sigma_pct = 0.0;  // disable noise to test sinusoid in isolation
    CombustionInstabilityFaultInjector injector(cfg);

    std::mt19937_64 rng(42);

    // At t = t_start + 1/(4f) ⇒ sin(2π·f·dt) = sin(π/2) = 1
    // ⇒ multiplier = amplitude_pct = 0.05
    jihad::Scalar mult_at_quarter = 0.0;
    injector.apply_modulation(1.0 + 1.0 / (4 * 100.0), mult_at_quarter, rng);
    EXPECT_NEAR(mult_at_quarter, 0.05, 1e-6);

    // At t = t_start + 1/(2f) ⇒ sin(π) = 0 ⇒ multiplier = 0
    jihad::Scalar mult_at_half = 0.0;
    injector.apply_modulation(1.0 + 1.0 / (2 * 100.0), mult_at_half, rng);
    EXPECT_NEAR(mult_at_half, 0.0, 1e-6);
}

TEST(EngineFaultCombustionInstability, EndsAtTEndSWhenSpecified) {
    // is_active returns false once t_now > t_end_s (when > 0).
    CombustionInstabilityFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 3.0;
    cfg.frequency_hz = 100.0;
    cfg.amplitude_pct = 0.10;
    cfg.noise_sigma_pct = 0.0;
    CombustionInstabilityFaultInjector injector(cfg);

    EXPECT_TRUE(injector.is_active(1.5));
    EXPECT_TRUE(injector.is_active(3.0));
    EXPECT_FALSE(injector.is_active(3.0001));
    EXPECT_FALSE(injector.is_active(4.0));

    std::mt19937_64 rng(42);
    jihad::Scalar mult = 0.0;
    injector.apply_modulation(4.0, mult, rng);
    EXPECT_DOUBLE_EQ(mult, 0.0);
}

TEST(EngineFaultCombustionInstability, DeterministicAcrossRunsWithSameSeed) {
    // Rule #20 determinism: identical seed + identical timeline ⇒
    // bit-identical noise sequence.
    CombustionInstabilityFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 0.0;
    cfg.frequency_hz = 200.0;
    cfg.amplitude_pct = 0.10;
    cfg.noise_sigma_pct = 0.05;  // noise active
    CombustionInstabilityFaultInjector inj1(cfg);
    CombustionInstabilityFaultInjector inj2(cfg);

    std::mt19937_64 rng1(12345);
    std::mt19937_64 rng2(12345);

    std::vector<jihad::Scalar> mults1, mults2;
    for (int i = 0; i < 50; ++i) {
        jihad::Scalar t = 0.0 + i * 0.001;
        jihad::Scalar m1 = 0.0, m2 = 0.0;
        inj1.apply_modulation(t, m1, rng1);
        inj2.apply_modulation(t, m2, rng2);
        mults1.push_back(m1);
        mults2.push_back(m2);
    }

    for (size_t i = 0; i < mults1.size(); ++i) {
        EXPECT_DOUBLE_EQ(mults1[i], mults2[i])
            << "Tick " << i << " diverged.";
    }
}

// =====================================================================
// J-FAULT.3.0 — EngineFaultManager (bridge)
// =====================================================================

TEST(EngineFaultManager, NoFaultConfigBitExactBaseline) {
    // Rule #29 essential #2 (baseline): without any armed fault, the
    // manager's thrust_multiplier stays 0.0 and the engine remains
    // unchanged (bit-exact with pre-J-FAULT.3.0 behaviour).
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    EXPECT_FALSE(cfg.any());

    EngineFaultManager manager(engine, cfg);
    EXPECT_EQ(manager.flameout(), nullptr);
    EXPECT_EQ(manager.combustion_instability(), nullptr);

    for (jihad::Scalar t = 0.0; t < 5.0; t += 0.1) {
        manager.step(t);
        EXPECT_DOUBLE_EQ(manager.thrust_modulation_multiplier(), 0.0);
    }
    EXPECT_FALSE(engine.burn_terminator_s().has_value());
}

TEST(EngineFaultManager, FlameoutPatternADispatch) {
    // Pattern A: manager calls apply(engine_, t) — flameout flips the
    // burn terminator + the engine returns zero thrust afterward.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    FlameoutFault f{};
    f.t_start_s = 1.5;
    cfg.flameout = f;
    EXPECT_TRUE(cfg.any());

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.flameout(), nullptr);

    // Before flameout time.
    manager.step(1.0);
    EXPECT_FALSE(engine.burn_terminator_s().has_value());

    // At flameout time — terminator is set.
    manager.step(1.5);
    EXPECT_TRUE(engine.burn_terminator_s().has_value());
    EXPECT_DOUBLE_EQ(*engine.burn_terminator_s(), 1.5);

    // Engine produces zero thrust now.
    auto thrust = engine.evaluate(make_inputs(2.0));
    EXPECT_DOUBLE_EQ(thrust.thrust, 0.0);
}

TEST(EngineFaultManager, CombustionInstabilityPatternBDispatch) {
    // Pattern B: manager calls apply_modulation(t, multiplier, rng_) —
    // combustion_instability accumulates into the multiplier each tick.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    CombustionInstabilityFault ci{};
    ci.t_start_s = 0.0;
    ci.t_end_s = 0.0;
    ci.frequency_hz = 100.0;
    ci.amplitude_pct = 0.05;
    ci.noise_sigma_pct = 0.0;  // sinusoid only — predictable
    cfg.combustion_instability = ci;

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.combustion_instability(), nullptr);

    // At t = 1/(4f) ⇒ multiplier should be the peak amplitude (0.05).
    manager.step(1.0 / (4 * 100.0));
    EXPECT_NEAR(manager.thrust_modulation_multiplier(), 0.05, 1e-6);

    // At t = 1/(2f) ⇒ multiplier returns to 0.
    manager.step(1.0 / (2 * 100.0));
    EXPECT_NEAR(manager.thrust_modulation_multiplier(), 0.0, 1e-6);
}

TEST(EngineFaultManager, ResetClearsBothPatterns) {
    // Rule #20 Monte Carlo independence: after reset, both engine state
    // (burn terminator) AND multiplier are cleared, and the RNG re-seeds.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    FlameoutFault f{};
    f.t_start_s = 0.5;
    cfg.flameout = f;

    CombustionInstabilityFault ci{};
    ci.t_start_s = 0.0;
    ci.frequency_hz = 100.0;
    ci.amplitude_pct = 0.1;
    ci.noise_sigma_pct = 0.01;
    cfg.combustion_instability = ci;

    EngineFaultManager manager(engine, cfg);
    const std::uint64_t original_seed = manager.seed();

    // Activate both faults.
    manager.step(1.0);
    EXPECT_TRUE(engine.burn_terminator_s().has_value());
    // Multiplier was computed in the same step.
    const jihad::Scalar mult_first = manager.thrust_modulation_multiplier();

    // Reset releases everything.
    manager.reset();
    EXPECT_FALSE(engine.burn_terminator_s().has_value());
    EXPECT_DOUBLE_EQ(manager.thrust_modulation_multiplier(), 0.0);
    EXPECT_EQ(manager.seed(), original_seed);  // seed itself unchanged

    // After reset, the deterministic RNG replay produces the same
    // first-step multiplier (Rule #20 — without RNG re-seed, trial-N
    // would depend on trial-N-1).
    manager.step(1.0);
    EXPECT_DOUBLE_EQ(manager.thrust_modulation_multiplier(), mult_first);
}

TEST(EngineFaultManager, DeterministicSeedFromConfig) {
    // Rule #20: two managers built from identical configs produce the
    // same deterministic seed (and therefore the same RNG sequence).
    auto e1 = make_test_engine();
    auto e2 = make_test_engine();

    EngineFaultConfig cfg{};
    CombustionInstabilityFault ci{};
    ci.t_start_s = 1.5;
    ci.frequency_hz = 250.0;
    ci.amplitude_pct = 0.07;
    ci.noise_sigma_pct = 0.03;
    cfg.combustion_instability = ci;

    EngineFaultManager m1(e1, cfg);
    EngineFaultManager m2(e2, cfg);
    EXPECT_EQ(m1.seed(), m2.seed());
}

// =====================================================================
// J-FAULT.3.2 — ThrustScaleFault (C.2 under + C.3 over, combined,
// Pattern A — direct engine mutation via
// IPropulsionSource::set_thrust_scale_override)
// =====================================================================

TEST(EngineFaultThrustScale, InertBeforeTStart) {
    // Rule #30 Liskov: !is_active ⇒ no-op (no engine mutation).
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 0.0;
    cfg.scale = 0.5;
    ThrustScaleFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(0.0));
    EXPECT_FALSE(injector.is_active(1.99));

    // Calling apply BEFORE t_start_s leaves the engine unchanged.
    injector.apply(engine, 1.0);
    EXPECT_FALSE(engine.thrust_scale_override().has_value());
    EXPECT_FALSE(injector.armed());

    // The engine still produces full nominal thrust at t=1.5 (pre-fault).
    auto thrust = engine.evaluate(make_inputs(1.5));
    EXPECT_DOUBLE_EQ(thrust.thrust, 100.0);  // full curve value
}

TEST(EngineFaultThrustScale, HalvesThrustAndMassFlowWhenScaleIs05) {
    // Rule #29 essential #6 (fault-injection): the injector activates
    // at t_start_s and scales BOTH thrust AND mass_flow by `scale`
    // (Isp preserved because both numerator + denominator scale by the
    // same factor — see PropulsionModel::evaluate J-FAULT.3.2 branch).
    // The curve is constant 100 N for 0..4 s; with mass_flow_data =
    // nullopt the model auto-generates a thrust-proportional curve so
    // both fields scale linearly with the override.
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 3.0;
    cfg.scale = 0.5;  // C.2 under-performance — 50% drop
    ThrustScaleFaultInjector injector(cfg);

    // Pre-fault: full thrust + nominal mass_flow.
    auto pre = engine.evaluate(make_inputs(0.5));
    EXPECT_DOUBLE_EQ(pre.thrust, 100.0);
    const jihad::Scalar pre_mass_flow = pre.mass_flow;
    EXPECT_GT(pre_mass_flow, 0.0);  // auto-derived from total_impulse

    // Activate the fault.
    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());
    ASSERT_TRUE(engine.thrust_scale_override().has_value());
    EXPECT_DOUBLE_EQ(std::get<0>(*engine.thrust_scale_override()), 1.0);
    EXPECT_DOUBLE_EQ(std::get<1>(*engine.thrust_scale_override()), 3.0);
    EXPECT_DOUBLE_EQ(std::get<2>(*engine.thrust_scale_override()), 0.5);

    // Inside the window: both thrust + mass_flow scale by 0.5.
    auto in_window = engine.evaluate(make_inputs(2.0));
    EXPECT_DOUBLE_EQ(in_window.thrust, 50.0);  // 100 N × 0.5
    EXPECT_DOUBLE_EQ(in_window.mass_flow, pre_mass_flow * 0.5);
    // Isp = F / (m_dot × g0) preserved (we don't assert exact equality
    // because pre.isp might be 0 when there's no mass flow data, but
    // we can assert the ratio invariant when both are positive).
}

TEST(EngineFaultThrustScale, OverPerformanceScaleAbove1) {
    // C.3 over-performance: scale > 1.0 ⇒ thrust + mass_flow boosted.
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 0.0;  // persistent
    cfg.scale = 1.3;     // C.3 over-performance — +30%
    ThrustScaleFaultInjector injector(cfg);

    injector.apply(engine, 0.0);
    auto boosted = engine.evaluate(make_inputs(1.0));
    EXPECT_DOUBLE_EQ(boosted.thrust, 130.0);  // 100 N × 1.3
}

TEST(EngineFaultThrustScale, EndsAtTEndSWhenSpecified) {
    // is_active returns false once t_now > t_end_s (when > 0).
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 3.0;
    cfg.scale = 0.7;
    ThrustScaleFaultInjector injector(cfg);

    EXPECT_TRUE(injector.is_active(1.0));
    EXPECT_TRUE(injector.is_active(3.0));
    EXPECT_FALSE(injector.is_active(3.0001));
    EXPECT_FALSE(injector.is_active(4.0));

    // Activate the override.
    injector.apply(engine, 1.5);
    EXPECT_TRUE(injector.armed());

    // Inside window — scaled.
    auto in_window = engine.evaluate(make_inputs(2.0));
    EXPECT_DOUBLE_EQ(in_window.thrust, 70.0);

    // After t_end_s — back to nominal (the PropulsionModel branch
    // gates on `in.t_s <= t_end` so a query at t=3.5 returns full
    // thrust — the override is "armed" on the engine but only
    // applies in-window).
    auto after_window = engine.evaluate(make_inputs(3.5));
    EXPECT_DOUBLE_EQ(after_window.thrust, 100.0);
}

TEST(EngineFaultThrustScale, IdempotentReArming) {
    // Pattern A's armed_ guard prevents re-issuing the override every tick.
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.scale = 0.6;
    ThrustScaleFaultInjector injector(cfg);

    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());

    // Calling apply again does NOT change the override (already set).
    injector.apply(engine, 1.5);
    injector.apply(engine, 2.0);
    EXPECT_TRUE(injector.armed());
    ASSERT_TRUE(engine.thrust_scale_override().has_value());
    EXPECT_DOUBLE_EQ(std::get<2>(*engine.thrust_scale_override()), 0.6);
}

TEST(EngineFaultThrustScale, NaNTimestampIsInactive) {
    // Rule #12 adversarial: a NaN/Inf t_now_s must NOT satisfy `>= t_start`.
    auto engine = make_test_engine();
    ThrustScaleFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.scale = 0.5;
    ThrustScaleFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::quiet_NaN()));
    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::infinity()));

    injector.apply(engine, std::numeric_limits<double>::quiet_NaN());
    EXPECT_FALSE(injector.armed());
    EXPECT_FALSE(engine.thrust_scale_override().has_value());
}

TEST(EngineFaultThrustScale, PropulsionModelRejectsInvalidScale) {
    // Rule #12 defensive: PropulsionModel::set_thrust_scale_override
    // rejects NaN/Inf and non-positive scale (treats them as "clear").
    auto engine = make_test_engine();
    engine.set_thrust_scale_override(
        0.0, 0.0, std::numeric_limits<double>::quiet_NaN());
    EXPECT_FALSE(engine.thrust_scale_override().has_value());

    engine.set_thrust_scale_override(0.0, 0.0, -1.0);
    EXPECT_FALSE(engine.thrust_scale_override().has_value());

    engine.set_thrust_scale_override(0.0, 0.0, 0.0);
    EXPECT_FALSE(engine.thrust_scale_override().has_value());

    // Valid scale is accepted.
    engine.set_thrust_scale_override(0.0, 0.0, 0.5);
    EXPECT_TRUE(engine.thrust_scale_override().has_value());
}

// =====================================================================
// J-FAULT.3.2 — ThrustAsymmetryFault (C.4, Pattern C — body-frame
// side-force accumulator via apply_side_force on IEngineFaultInjector)
// =====================================================================

TEST(EngineFaultThrustAsymmetry, InertBeforeTStart) {
    // Rule #30 Liskov: !is_active ⇒ no contribution to accumulator.
    ThrustAsymmetryFault cfg{};
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 0.0;
    cfg.side_force_body_y_N = 100.0;
    cfg.side_force_body_z_N = -50.0;
    ThrustAsymmetryFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(0.0));
    EXPECT_FALSE(injector.is_active(1.99));

    std::mt19937_64 rng(42);
    jihad::Vector3 acc = jihad::Vector3::Zero();

    injector.apply_side_force(0.5, acc, rng);
    EXPECT_DOUBLE_EQ(acc.x(), 0.0);
    EXPECT_DOUBLE_EQ(acc.y(), 0.0);
    EXPECT_DOUBLE_EQ(acc.z(), 0.0);
}

TEST(EngineFaultThrustAsymmetry, AccumulatesLateralForceAfterTStart) {
    // Rule #29 essential #6: verify the body-frame side force is added.
    ThrustAsymmetryFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 0.0;  // persistent
    cfg.side_force_body_y_N = 250.0;
    cfg.side_force_body_z_N = -75.0;
    ThrustAsymmetryFaultInjector injector(cfg);

    std::mt19937_64 rng(42);
    jihad::Vector3 acc = jihad::Vector3::Zero();

    injector.apply_side_force(1.5, acc, rng);
    // X is never touched (body-X is primary thrust, scaled by C.2/C.3).
    EXPECT_DOUBLE_EQ(acc.x(), 0.0);
    EXPECT_DOUBLE_EQ(acc.y(), 250.0);
    EXPECT_DOUBLE_EQ(acc.z(), -75.0);

    // Calling again ADDS to the accumulator (the manager zeroes it each
    // tick — the injector's contract is "additive contribution").
    injector.apply_side_force(2.0, acc, rng);
    EXPECT_DOUBLE_EQ(acc.y(), 500.0);
    EXPECT_DOUBLE_EQ(acc.z(), -150.0);
}

TEST(EngineFaultThrustAsymmetry, EndsAtTEndSWhenSpecified) {
    ThrustAsymmetryFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.t_end_s = 3.0;
    cfg.side_force_body_y_N = 100.0;
    cfg.side_force_body_z_N = 0.0;
    ThrustAsymmetryFaultInjector injector(cfg);

    EXPECT_TRUE(injector.is_active(1.5));
    EXPECT_TRUE(injector.is_active(3.0));
    EXPECT_FALSE(injector.is_active(3.0001));

    std::mt19937_64 rng(42);
    jihad::Vector3 acc = jihad::Vector3::Zero();
    injector.apply_side_force(4.0, acc, rng);
    EXPECT_DOUBLE_EQ(acc.y(), 0.0);
}

TEST(EngineFaultThrustAsymmetry, NaNTimestampIsInactive) {
    // Rule #12 adversarial.
    ThrustAsymmetryFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.side_force_body_y_N = 100.0;
    ThrustAsymmetryFaultInjector injector(cfg);

    std::mt19937_64 rng(42);
    jihad::Vector3 acc = jihad::Vector3::Zero();
    injector.apply_side_force(std::numeric_limits<double>::quiet_NaN(), acc, rng);
    EXPECT_DOUBLE_EQ(acc.y(), 0.0);
    injector.apply_side_force(std::numeric_limits<double>::infinity(), acc, rng);
    EXPECT_DOUBLE_EQ(acc.y(), 0.0);
}

// =====================================================================
// J-FAULT.3.2 — EngineFaultManager bridge (3 patterns concurrently)
// =====================================================================

TEST(EngineFaultManager, NoFaultThrustScaleBitExactBaseline) {
    // Rule #29 essential #2 (baseline) + Rule #20 — without any armed
    // thrust_scale or thrust_asymmetry, the engine + accumulators stay
    // byte-exact with pre-J-FAULT.3.2 behaviour.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    EXPECT_FALSE(cfg.any());
    EXPECT_EQ(cfg.thrust_scale, std::nullopt);
    EXPECT_EQ(cfg.thrust_asymmetry, std::nullopt);

    EngineFaultManager manager(engine, cfg);
    EXPECT_EQ(manager.thrust_scale(), nullptr);
    EXPECT_EQ(manager.thrust_asymmetry(), nullptr);

    // Side-force accumulator stays zero across many ticks.
    for (jihad::Scalar t = 0.0; t < 5.0; t += 0.1) {
        manager.step(t);
        EXPECT_DOUBLE_EQ(manager.side_force_body_N().x(), 0.0);
        EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 0.0);
        EXPECT_DOUBLE_EQ(manager.side_force_body_N().z(), 0.0);
    }
    EXPECT_FALSE(engine.thrust_scale_override().has_value());
}

TEST(EngineFaultManager, ThrustScalePatternADispatch) {
    // Pattern A: manager calls apply(engine_, t) — thrust_scale flips
    // the engine's override; PropulsionModel honours it on evaluate().
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    ThrustScaleFault ts{};
    ts.t_start_s = 1.0;
    ts.t_end_s = 0.0;
    ts.scale = 0.4;
    cfg.thrust_scale = ts;
    EXPECT_TRUE(cfg.any());

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.thrust_scale(), nullptr);

    // Before window.
    manager.step(0.5);
    EXPECT_FALSE(engine.thrust_scale_override().has_value());

    // At window start — override armed.
    manager.step(1.0);
    ASSERT_TRUE(engine.thrust_scale_override().has_value());
    auto thrust = engine.evaluate(make_inputs(2.0));
    EXPECT_DOUBLE_EQ(thrust.thrust, 40.0);  // 100 N × 0.4
}

TEST(EngineFaultManager, ThrustAsymmetryPatternCDispatch) {
    // Pattern C: manager calls apply_side_force(t, side_force_, rng_)
    // — thrust_asymmetry accumulates into the side-force vector.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    ThrustAsymmetryFault ta{};
    ta.t_start_s = 0.5;
    ta.t_end_s = 0.0;
    ta.side_force_body_y_N = 200.0;
    ta.side_force_body_z_N = -50.0;
    cfg.thrust_asymmetry = ta;

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.thrust_asymmetry(), nullptr);

    // Before activation: zero.
    manager.step(0.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 0.0);

    // After activation: accumulator carries the configured force.
    manager.step(1.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().x(), 0.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 200.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().z(), -50.0);

    // Each step ZEROES the accumulator first, so the value is constant
    // across consecutive ticks (not cumulative across ticks — the
    // manager's contract per Rule #30 is "per-tick additive").
    manager.step(2.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 200.0);  // not 400
}

TEST(EngineFaultManager, AllFourFaultsConcurrently) {
    // Operator arms all 4 faults at once — manager handles independently.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};

    FlameoutFault fl{};
    fl.t_start_s = 4.0;  // far in the future for this test window
    cfg.flameout = fl;

    CombustionInstabilityFault ci{};
    ci.t_start_s = 0.0;
    ci.frequency_hz = 100.0;
    ci.amplitude_pct = 0.05;
    ci.noise_sigma_pct = 0.0;  // deterministic
    cfg.combustion_instability = ci;

    ThrustScaleFault ts{};
    ts.t_start_s = 1.0;
    ts.scale = 0.8;
    cfg.thrust_scale = ts;

    ThrustAsymmetryFault ta{};
    ta.t_start_s = 1.0;
    ta.side_force_body_y_N = 75.0;
    cfg.thrust_asymmetry = ta;

    EXPECT_TRUE(cfg.any());

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.flameout(), nullptr);
    ASSERT_NE(manager.combustion_instability(), nullptr);
    ASSERT_NE(manager.thrust_scale(), nullptr);
    ASSERT_NE(manager.thrust_asymmetry(), nullptr);

    // At t = 1.5: thrust_scale armed, thrust_asymmetry contributes,
    // combustion_instability adds sinusoid, flameout still inert.
    manager.step(1.5);
    EXPECT_TRUE(engine.thrust_scale_override().has_value());
    EXPECT_FALSE(engine.burn_terminator_s().has_value());  // flameout at 4.0
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 75.0);
    // The sinusoidal contribution to thrust_multiplier is some
    // bounded value; just assert it's finite + non-NaN.
    EXPECT_TRUE(std::isfinite(manager.thrust_modulation_multiplier()));
}

TEST(EngineFaultManager, ResetClearsAllPatternsIncludingSideForce) {
    // Rule #20: reset releases overrides + clears accumulator + reseeds.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    ThrustScaleFault ts{};
    ts.t_start_s = 0.5;
    ts.scale = 0.6;
    cfg.thrust_scale = ts;

    ThrustAsymmetryFault ta{};
    ta.t_start_s = 0.5;
    ta.side_force_body_y_N = 150.0;
    cfg.thrust_asymmetry = ta;

    EngineFaultManager manager(engine, cfg);

    // Activate both faults.
    manager.step(1.0);
    EXPECT_TRUE(engine.thrust_scale_override().has_value());
    EXPECT_GT(std::abs(manager.side_force_body_N().y()), 0.0);

    // Reset releases everything.
    manager.reset();
    EXPECT_FALSE(engine.thrust_scale_override().has_value());
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().x(), 0.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().y(), 0.0);
    EXPECT_DOUBLE_EQ(manager.side_force_body_N().z(), 0.0);
}

TEST(EngineFaultManager, ThrustScaleDifferentTStartProducesDifferentSeed) {
    // Rule #20: t_start_s contributes to the seed mixer (SplitMix64 +
    // fault-id constant). Two configs differing only in t_start_s
    // produce different seeds.
    auto e1 = make_test_engine();
    auto e2 = make_test_engine();

    EngineFaultConfig cfg1{};
    ThrustScaleFault ts1{};
    ts1.t_start_s = 1.0;
    ts1.scale = 0.5;
    cfg1.thrust_scale = ts1;

    EngineFaultConfig cfg2{};
    ThrustScaleFault ts2{};
    ts2.t_start_s = 2.0;
    ts2.scale = 0.5;
    cfg2.thrust_scale = ts2;

    EngineFaultManager m1(e1, cfg1);
    EngineFaultManager m2(e2, cfg2);
    EXPECT_NE(m1.seed(), m2.seed());
}

// =====================================================================
// J-FAULT.3.3 — NozzleBurnThroughFault (C.5, Pattern A — Isp
// degradation via IPropulsionSource::set_isp_degradation_rate)
// =====================================================================

TEST(EngineFaultNozzleBurnThrough, InertBeforeTStart) {
    // Rule #30 Liskov: !is_active ⇒ apply is a no-op AND the engine
    // is unchanged. Mirror of the FlameoutFault inert-before-t-start
    // contract.
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 2.0;
    cfg.rate_per_s = 0.10;  // 10% per second after onset
    NozzleBurnThroughFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(0.0));
    EXPECT_FALSE(injector.is_active(1.99));

    // Calling apply BEFORE t_start_s leaves the engine unchanged.
    injector.apply(engine, 1.0);
    EXPECT_FALSE(engine.isp_degradation().has_value());
    EXPECT_FALSE(injector.armed());

    // The engine still produces full nominal thrust at t=1.5 (pre-fault).
    auto thrust = engine.evaluate(make_inputs(1.5));
    EXPECT_DOUBLE_EQ(thrust.thrust, 100.0);  // full curve value
}

TEST(EngineFaultNozzleBurnThrough, ArmsAtTStartAndAppliesDegradation) {
    // Rule #29 essential #6 (fault-injection): the injector activates
    // at t_start_s and installs the schedule on the engine; the
    // PropulsionModel re-computes the cumulative drop on every
    // evaluate() based on (t - t_start) · rate, clamped at 99%.
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.rate_per_s = 0.05;  // 5% per second
    NozzleBurnThroughFaultInjector injector(cfg);

    // Pre-fault: full thrust.
    auto pre = engine.evaluate(make_inputs(0.5));
    EXPECT_DOUBLE_EQ(pre.thrust, 100.0);
    const jihad::Scalar pre_mass_flow = pre.mass_flow;

    // Activate the fault at t = t_start_s exactly.
    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());
    ASSERT_TRUE(engine.isp_degradation().has_value());
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->first, 1.0);
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->second, 0.05);

    // At t = t_start ⇒ elapsed = 0 ⇒ cumulative drop = 0 ⇒ full thrust.
    auto at_start = engine.evaluate(make_inputs(1.0));
    EXPECT_DOUBLE_EQ(at_start.thrust, 100.0);
    EXPECT_DOUBLE_EQ(at_start.mass_flow, pre_mass_flow);

    // At t = t_start + 2s ⇒ cumulative drop = 0.05 · 2 = 0.10 ⇒
    // thrust = 100 · (1 - 0.10) = 90 N.
    auto at_two = engine.evaluate(make_inputs(3.0));
    EXPECT_NEAR(at_two.thrust, 90.0, 1e-9);
    EXPECT_NEAR(at_two.mass_flow, pre_mass_flow * 0.90, 1e-12);

    // At t = t_start + 10s ⇒ cumulative drop = 0.05 · 10 = 0.50 ⇒
    // thrust = 50 N. But the curve goes to zero at t=4s (motor depletion),
    // so the test must use a t that's still within the burn window. Let's
    // test at t_start + 0.5s within burn: drop = 0.025, thrust = 97.5.
    auto at_half = engine.evaluate(make_inputs(1.5));
    EXPECT_NEAR(at_half.thrust, 97.5, 1e-9);
}

TEST(EngineFaultNozzleBurnThrough, CumulativeDropClampedAt99Pct) {
    // Rule #34 approximation contract: the cumulative drop is clamped
    // at 99% — the engine never produces less than 1% nominal thrust
    // (beyond that the structural-collapse regime starts).
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.rate_per_s = 1.0;  // 100% per second ⇒ clamps to 99% by t = 0.99s
    NozzleBurnThroughFaultInjector injector(cfg);

    injector.apply(engine, 0.0);
    ASSERT_TRUE(engine.isp_degradation().has_value());

    // At t = 2.0s ⇒ raw drop = 2.0, clamped to 0.99 ⇒ thrust = 1 N (1%).
    // (The curve is still active at t=2.0 since burn extends to t=4.)
    auto at_two = engine.evaluate(make_inputs(2.0));
    EXPECT_NEAR(at_two.thrust, 1.0, 1e-9);  // 100 N × 0.01
}

TEST(EngineFaultNozzleBurnThrough, IdempotentReArming) {
    // Pattern A's armed_ guard prevents re-issuing the schedule every
    // tick — same contract as FlameoutFault. The engine's schedule is
    // set once at the first apply() crossing t_start_s.
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.rate_per_s = 0.10;
    NozzleBurnThroughFaultInjector injector(cfg);

    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());
    ASSERT_TRUE(engine.isp_degradation().has_value());
    const double t_start_first = engine.isp_degradation()->first;
    const double rate_first = engine.isp_degradation()->second;

    // Calling apply again — schedule is unchanged.
    injector.apply(engine, 1.5);
    injector.apply(engine, 2.0);
    EXPECT_TRUE(injector.armed());
    ASSERT_TRUE(engine.isp_degradation().has_value());
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->first, t_start_first);
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->second, rate_first);
}

TEST(EngineFaultNozzleBurnThrough, ResetClearsArmedForMonteCarloIndependence) {
    // Rule #20 determinism: between Monte Carlo trials, the injector's
    // local armed flag must clear so the next trial starts un-fired.
    // (The engine's isp_degradation_ override is released by the
    // EngineFaultManager::reset orchestrator, not by the injector
    // itself — mirror of FlameoutFault contract.)
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 0.5;
    cfg.rate_per_s = 0.05;
    NozzleBurnThroughFaultInjector injector(cfg);

    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());

    injector.reset();
    EXPECT_FALSE(injector.armed());

    // After the engine's override is also cleared, apply re-arms cleanly.
    engine.clear_isp_degradation();
    injector.apply(engine, 1.0);
    EXPECT_TRUE(injector.armed());
}

TEST(EngineFaultNozzleBurnThrough, NaNTimestampIsInactive) {
    // Rule #12 adversarial: a NaN/Inf t_now_s must NOT satisfy `>= t_start`.
    auto engine = make_test_engine();
    NozzleBurnThroughFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.rate_per_s = 0.05;
    NozzleBurnThroughFaultInjector injector(cfg);

    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::quiet_NaN()));
    EXPECT_FALSE(injector.is_active(std::numeric_limits<double>::infinity()));

    injector.apply(engine, std::numeric_limits<double>::quiet_NaN());
    EXPECT_FALSE(injector.armed());
    EXPECT_FALSE(engine.isp_degradation().has_value());
}

TEST(EngineFaultManager, NozzleBurnThroughPatternADispatch) {
    // Pattern A: manager calls apply(engine_, t) — nozzle_burn_through
    // installs the schedule + the engine returns degraded thrust afterward.
    // Mirror of the flameout Pattern A dispatch test.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};
    NozzleBurnThroughFault nb{};
    nb.t_start_s = 1.0;
    nb.rate_per_s = 0.20;  // 20% per second ⇒ 40% drop by t=3s
    cfg.nozzle_burn_through = nb;
    EXPECT_TRUE(cfg.any());

    EngineFaultManager manager(engine, cfg);
    ASSERT_NE(manager.nozzle_burn_through(), nullptr);

    // Before nozzle fault time.
    manager.step(0.5);
    EXPECT_FALSE(engine.isp_degradation().has_value());

    // At nozzle fault time — schedule is installed.
    manager.step(1.0);
    EXPECT_TRUE(engine.isp_degradation().has_value());
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->first, 1.0);
    EXPECT_DOUBLE_EQ(engine.isp_degradation()->second, 0.20);

    // Engine produces degraded thrust at t=3s: drop = 0.20 · 2 = 0.40 ⇒
    // thrust = 100 · 0.60 = 60 N. (Curve still active to t=4s.)
    auto thrust = engine.evaluate(make_inputs(3.0));
    EXPECT_NEAR(thrust.thrust, 60.0, 1e-9);

    // After manager.reset, the schedule is cleared (Monte Carlo
    // independence — Rule #20).
    manager.reset();
    EXPECT_FALSE(engine.isp_degradation().has_value());
}

TEST(EngineFaultManager, NozzleBurnThroughBitExactBaselineWhenAbsent) {
    // Rule #20 essential #2 (baseline): without nozzle_burn_through
    // armed, the engine's isp_degradation_ stays nullopt and the
    // thrust path is bit-exact with pre-J-FAULT.3.3 behaviour.
    auto engine = make_test_engine();
    EngineFaultConfig cfg{};  // no fields set
    EngineFaultManager manager(engine, cfg);
    EXPECT_EQ(manager.nozzle_burn_through(), nullptr);
    EXPECT_FALSE(engine.isp_degradation().has_value());

    // Step through the entire burn — engine state unchanged.
    for (jihad::Scalar t = 0.0; t < 5.0; t += 0.1) {
        manager.step(t);
        EXPECT_FALSE(engine.isp_degradation().has_value());
    }
}

}  // namespace
