// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-POWER-001
//   SR-FAULT-INJECTOR-POWER-BATTERY-SAG-001
//   SR-FAULT-INJECTOR-POWER-BUS-UNDERVOLTAGE-001
//   SR-FAULT-INJECTOR-POWER-SURGE-001
//   SR-FAULT-INJECTOR-POWER-MANAGER-001
// CATEGORY: design_only
//
// core_cpp/tests/test_power_fault_injection.cpp
//
// J-FAULT.8 (Phase 8, 2026-06-07) — C++ unit tests for the 3 Power
// fault injectors + PowerFaultManager. Mirror of
// `test_fcs_fault_injection.cpp` (Phase 9 reference, J-FAULT.9).
//
// Coverage (~21 tests, 5 per fault + 6 manager dispatch tests, Rule
// #29 essential test #1 adversarial guard + Rule #30 Liskov no-op
// contract):
//
//   * BatterySag × 5      — defaults / window activation / linear
//                           interpolation / cells_failed reduction /
//                           NaN+Inf adversarial guard.
//   * BusUndervoltage × 5 — defaults / window activation / force
//                           overrides multiplicative state /
//                           v_brownout envelope clamp /
//                           NaN+Inf adversarial guard.
//   * PowerSurge × 5      — defaults / spike activation /
//                           additive on top of prior state /
//                           duration window edge / NaN+Inf
//                           adversarial guard.
//   * PowerFaultManager × 6 — empty config / single-arm / all-3
//                           compounded chaining / reset clears
//                           accumulator / nominal bus override /
//                           is_brownout convenience.

#include <gtest/gtest.h>

#include "jihad/sim/fault_injection/power_faults/power_fault_manager.hpp"

#include <cmath>
#include <limits>

namespace pwr = jihad::sim::fault_injection::power_faults;
using jihad::Scalar;

// ── G.1 battery_sag ─────────────────────────────────────────────────

TEST(PowerBatterySag, DefaultsMatchHeader) {
    pwr::BatterySagFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 10.0);
    EXPECT_DOUBLE_EQ(cfg.v_start_V, 12.6);
    EXPECT_DOUBLE_EQ(cfg.v_end_V, 9.6);
    EXPECT_EQ(cfg.cells_failed, 0);
}

TEST(PowerBatterySag, ActivationWindow) {
    pwr::BatterySagFault cfg;
    cfg.t_start_s = 2.0;
    cfg.t_end_s = 5.0;
    pwr::BatterySagFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_active(0.0));
    EXPECT_FALSE(inj.is_active(1.99));
    EXPECT_TRUE(inj.is_active(2.0));   // window start (inclusive)
    EXPECT_TRUE(inj.is_active(3.5));   // mid-window
    EXPECT_TRUE(inj.is_active(5.0));   // window end (inclusive)
    EXPECT_FALSE(inj.is_active(5.01));  // post-window
}

TEST(PowerBatterySag, LinearInterpolationMultiplicative) {
    pwr::BatterySagFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 10.0;
    cfg.v_start_V = 12.0;
    cfg.v_end_V = 9.0;  // ratio 9/12 = 0.75 at the very end.
    pwr::BatterySagFaultInjector inj(cfg);

    // At t = 0 (window start): v_target = v_start = 12 V ⇒ ratio = 1.0
    // ⇒ caller voltage unchanged.
    Scalar v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(0.0, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    // At t = 5 (mid-window): v_target = 10.5 V ⇒ ratio = 10.5/12 =
    // 0.875 ⇒ 12 × 0.875 = 10.5 V.
    v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(5.0, v));
    EXPECT_DOUBLE_EQ(v, 10.5);

    // At t = 10 (window end): v_target = v_end = 9 V ⇒ ratio = 0.75
    // ⇒ 12 × 0.75 = 9 V.
    v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(10.0, v));
    EXPECT_DOUBLE_EQ(v, 9.0);

    // Pre-window: no-op + returns false; voltage unchanged.
    v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(-0.5, v));
    EXPECT_DOUBLE_EQ(v, 12.0);
}

TEST(PowerBatterySag, CellsFailedReducesTarget) {
    pwr::BatterySagFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 10.0;
    cfg.v_start_V = 12.0;
    cfg.v_end_V = 12.0;  // no sag — isolate the cell-failure effect.
    cfg.cells_failed = 1;  // -4.2 V instantaneous drop.
    pwr::BatterySagFaultInjector inj(cfg);

    // At t = 5 with v_target = 12 - 4.2 = 7.8 V ⇒ ratio = 7.8/12 =
    // 0.65 ⇒ 12 × 0.65 = 7.8 V.
    Scalar v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(5.0, v));
    EXPECT_NEAR(v, 7.8, 1e-9);

    // 4 failed cells = -16.8 V → would go negative; injector clamps
    // v_target to 0 ⇒ ratio 0 ⇒ caller voltage forced to 0 V.
    cfg.cells_failed = 4;
    pwr::BatterySagFaultInjector inj_dead(cfg);
    v = 12.0;
    EXPECT_TRUE(inj_dead.apply_voltage_perturbation(5.0, v));
    EXPECT_DOUBLE_EQ(v, 0.0);
}

TEST(PowerBatterySag, NonFiniteInputsAdversarialGuard) {
    pwr::BatterySagFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 10.0;
    pwr::BatterySagFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    // NaN time → no-op + returns false; voltage untouched.
    Scalar v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(nan, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    // Inf time → no-op + returns false (is_active false on !isfinite).
    v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(inf, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    // NaN voltage → no-op + returns false; voltage untouched (the
    // caller-owned NaN survives — the injector refuses to compound).
    v = nan;
    EXPECT_FALSE(inj.apply_voltage_perturbation(5.0, v));
    EXPECT_TRUE(std::isnan(v));

    // is_active properly rejects NaN.
    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_active(inf));
}

// ── G.2 bus_undervoltage ────────────────────────────────────────────

TEST(PowerBusUndervoltage, DefaultsMatchHeader) {
    pwr::BusUndervoltageFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.t_end_s, 1.0);
    EXPECT_DOUBLE_EQ(cfg.v_brownout_V, 8.0);
}

TEST(PowerBusUndervoltage, ActivationWindow) {
    pwr::BusUndervoltageFault cfg;
    cfg.t_start_s = 1.5;
    cfg.t_end_s = 2.0;
    pwr::BusUndervoltageFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_active(0.0));
    EXPECT_FALSE(inj.is_active(1.49));
    EXPECT_TRUE(inj.is_active(1.5));   // window start
    EXPECT_TRUE(inj.is_active(1.75));  // mid-window
    EXPECT_TRUE(inj.is_active(2.0));   // window end (inclusive)
    EXPECT_FALSE(inj.is_active(2.01));
}

TEST(PowerBusUndervoltage, ForceOverridesPriorVoltage) {
    pwr::BusUndervoltageFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 1.0;
    cfg.v_brownout_V = 6.5;  // deeper brownout than the 8.0 default.
    pwr::BusUndervoltageFaultInjector inj(cfg);

    // Caller pre-populates 12 V (nominal) — force overrides to 6.5 V.
    Scalar v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(0.5, v));
    EXPECT_DOUBLE_EQ(v, 6.5);

    // Caller pre-populates 24 V — force still wins (it's a step,
    // not a multiply). This is the chaining semantics: G.2 overrides
    // whatever G.1 left in the accumulator.
    v = 24.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(0.5, v));
    EXPECT_DOUBLE_EQ(v, 6.5);
}

TEST(PowerBusUndervoltage, BrownoutEnvelopeClamp) {
    // Above 12 V → clamped to 12 V (defensive — above isn't really
    // undervoltage, that's G.3's territory).
    pwr::BusUndervoltageFault cfg_high;
    cfg_high.t_start_s = 0.0;
    cfg_high.t_end_s = 1.0;
    cfg_high.v_brownout_V = 50.0;  // pathological — Pydantic rejects;
                                    // C++ defensively clamps.
    pwr::BusUndervoltageFaultInjector inj_high(cfg_high);
    Scalar v = 12.0;
    EXPECT_TRUE(inj_high.apply_voltage_perturbation(0.5, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    // Negative → clamped to 0 V (total bus collapse — catastrophic
    // but well-defined).
    pwr::BusUndervoltageFault cfg_neg;
    cfg_neg.t_start_s = 0.0;
    cfg_neg.t_end_s = 1.0;
    cfg_neg.v_brownout_V = -5.0;
    pwr::BusUndervoltageFaultInjector inj_neg(cfg_neg);
    v = 12.0;
    EXPECT_TRUE(inj_neg.apply_voltage_perturbation(0.5, v));
    EXPECT_DOUBLE_EQ(v, 0.0);
}

TEST(PowerBusUndervoltage, NonFiniteInputsAdversarialGuard) {
    pwr::BusUndervoltageFault cfg;
    cfg.t_start_s = 0.0;
    cfg.t_end_s = 1.0;
    pwr::BusUndervoltageFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    Scalar v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(nan, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(inf, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    // NaN-carrying caller reference is left untouched.
    v = nan;
    EXPECT_FALSE(inj.apply_voltage_perturbation(0.5, v));
    EXPECT_TRUE(std::isnan(v));

    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_active(inf));
}

// ── G.3 power_surge ─────────────────────────────────────────────────

TEST(PowerSurge, DefaultsMatchHeader) {
    pwr::PowerSurgeFault cfg;
    EXPECT_DOUBLE_EQ(cfg.t_start_s, 0.0);
    EXPECT_DOUBLE_EQ(cfg.duration_s, 0.01);
    EXPECT_DOUBLE_EQ(cfg.surge_magnitude_V, 4.0);
}

TEST(PowerSurge, SpikeActivationWindow) {
    pwr::PowerSurgeFault cfg;
    cfg.t_start_s = 1.0;
    cfg.duration_s = 0.02;  // 20 ms spike.
    pwr::PowerSurgeFaultInjector inj(cfg);

    EXPECT_FALSE(inj.is_active(0.99));   // pre-trigger
    EXPECT_TRUE(inj.is_active(1.0));     // trigger tick (inclusive)
    EXPECT_TRUE(inj.is_active(1.01));    // mid-spike
    EXPECT_FALSE(inj.is_active(1.02));   // spike end (exclusive — [start, start+duration))
    EXPECT_FALSE(inj.is_active(1.5));    // long after
}

TEST(PowerSurge, AdditiveOnTopOfPriorState) {
    pwr::PowerSurgeFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 0.01;
    cfg.surge_magnitude_V = 4.0;
    pwr::PowerSurgeFaultInjector inj(cfg);

    // 12 V bus + 4 V spike ⇒ 16 V.
    Scalar v = 12.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(0.005, v));
    EXPECT_DOUBLE_EQ(v, 16.0);

    // 9 V sagging bus + 4 V spike ⇒ 13 V (the spike rides on whatever
    // the bus happens to be — captures the chaining-with-G.1 scenario).
    v = 9.0;
    EXPECT_TRUE(inj.apply_voltage_perturbation(0.005, v));
    EXPECT_DOUBLE_EQ(v, 13.0);

    // Post-window: no-op + returns false; voltage unchanged.
    v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(0.02, v));
    EXPECT_DOUBLE_EQ(v, 12.0);
}

TEST(PowerSurge, MagnitudeEnvelopeClamp) {
    // Above 20 V → clamped to 20 V (catastrophic but well-defined).
    pwr::PowerSurgeFault cfg_high;
    cfg_high.t_start_s = 0.0;
    cfg_high.duration_s = 0.01;
    cfg_high.surge_magnitude_V = 100.0;  // pathological.
    pwr::PowerSurgeFaultInjector inj_high(cfg_high);
    Scalar v = 12.0;
    EXPECT_TRUE(inj_high.apply_voltage_perturbation(0.005, v));
    EXPECT_DOUBLE_EQ(v, 32.0);  // 12 + 20 (clamped)

    // Negative magnitude → clamped to 0 (negative spike is the sag
    // injector's territory). The injector is active but adds 0.
    pwr::PowerSurgeFault cfg_neg;
    cfg_neg.t_start_s = 0.0;
    cfg_neg.duration_s = 0.01;
    cfg_neg.surge_magnitude_V = -5.0;
    pwr::PowerSurgeFaultInjector inj_neg(cfg_neg);
    v = 12.0;
    EXPECT_TRUE(inj_neg.apply_voltage_perturbation(0.005, v));
    EXPECT_DOUBLE_EQ(v, 12.0);  // 12 + 0 (clamped)
}

TEST(PowerSurge, NonFiniteInputsAdversarialGuard) {
    pwr::PowerSurgeFault cfg;
    cfg.t_start_s = 0.0;
    cfg.duration_s = 0.01;
    pwr::PowerSurgeFaultInjector inj(cfg);

    const Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar inf = std::numeric_limits<Scalar>::infinity();

    Scalar v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(nan, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    v = 12.0;
    EXPECT_FALSE(inj.apply_voltage_perturbation(inf, v));
    EXPECT_DOUBLE_EQ(v, 12.0);

    v = nan;
    EXPECT_FALSE(inj.apply_voltage_perturbation(0.005, v));
    EXPECT_TRUE(std::isnan(v));

    EXPECT_FALSE(inj.is_active(nan));
    EXPECT_FALSE(inj.is_active(inf));
}

// ── PowerFaultManager — dispatcher integration ─────────────────────

TEST(PowerFaultManager, EmptyConfigAnyFalse) {
    pwr::PowerFaultConfig cfg;
    EXPECT_FALSE(cfg.any());
    pwr::PowerFaultManager mgr(cfg);

    // No injectors armed ⇒ stepping leaves the accumulator at
    // nominal (bit-exact baseline — Rule #20).
    mgr.step(0.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), pwr::kDefaultNominalBusVoltageV);
    mgr.step(5.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), pwr::kDefaultNominalBusVoltageV);

    // seed() is zero by contract — power injectors use no RNG.
    EXPECT_EQ(mgr.seed(), 0u);
}

TEST(PowerFaultManager, SingleArmBatterySagPropagates) {
    pwr::PowerFaultConfig cfg;
    pwr::BatterySagFault bs;
    bs.t_start_s = 0.0;
    bs.t_end_s = 10.0;
    bs.v_start_V = 12.0;
    bs.v_end_V = 9.0;
    cfg.battery_sag = bs;
    EXPECT_TRUE(cfg.any());

    pwr::PowerFaultManager mgr(cfg);
    // Manager nominal defaults to 12 V; G.1 mid-window ⇒ 10.5 V.
    mgr.step(5.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 10.5);

    // Post-window: still inside [0, 10] s, edge ⇒ 9 V exactly.
    mgr.step(10.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 9.0);

    // Beyond window: G.1 is_active false ⇒ accumulator reverts to
    // nominal each tick (no perturbation applied).
    mgr.step(11.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), pwr::kDefaultNominalBusVoltageV);
}

TEST(PowerFaultManager, AllThreeArmedCompoundedChaining) {
    pwr::PowerFaultConfig cfg;

    // G.1 — full window covers the whole test.
    pwr::BatterySagFault bs;
    bs.t_start_s = 0.0;
    bs.t_end_s = 10.0;
    bs.v_start_V = 12.0;
    bs.v_end_V = 9.0;
    cfg.battery_sag = bs;

    // G.2 — brownout window WITHIN the sag window. When it fires
    // it overrides the sag's multiplicative output with the force.
    pwr::BusUndervoltageFault bu;
    bu.t_start_s = 4.0;
    bu.t_end_s = 6.0;
    bu.v_brownout_V = 7.5;
    cfg.bus_undervoltage = bu;

    // G.3 — short spike that overlaps the brownout window. The
    // additive spike rides on top of whatever G.2 forced.
    pwr::PowerSurgeFault ps;
    ps.t_start_s = 5.0;
    ps.duration_s = 0.1;
    ps.surge_magnitude_V = 3.0;
    cfg.power_surge = ps;

    pwr::PowerFaultManager mgr(cfg);

    // At t = 3 (G.1 active, G.2/G.3 idle): sag-only ⇒ ratio at frac
    // 0.3 = 0.925 ⇒ 12 × 0.925 = 11.1 V.
    mgr.step(3.0);
    EXPECT_NEAR(mgr.bus_voltage_V(), 11.1, 1e-9);

    // At t = 4.5 (G.1 + G.2 active, G.3 idle): G.1 writes a sagged
    // voltage, then G.2 forces to 7.5 V regardless. The brownout
    // floor dominates the battery's intent.
    mgr.step(4.5);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 7.5);

    // At t = 5.0 (all 3 active): G.1 writes a sagged voltage, G.2
    // forces to 7.5 V, G.3 spikes +3 V ⇒ 10.5 V. The order matters!
    mgr.step(5.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 10.5);

    // At t = 7 (G.1 only): sag-only ⇒ frac 0.7 ⇒ ratio 0.825
    // ⇒ 12 × 0.825 = 9.9 V.
    mgr.step(7.0);
    EXPECT_NEAR(mgr.bus_voltage_V(), 9.9, 1e-9);
}

TEST(PowerFaultManager, ResetClearsAccumulatorToNominal) {
    pwr::PowerFaultConfig cfg;
    pwr::BatterySagFault bs;
    bs.t_start_s = 0.0;
    bs.t_end_s = 10.0;
    bs.v_start_V = 12.0;
    bs.v_end_V = 6.0;  // deep sag.
    cfg.battery_sag = bs;

    pwr::PowerFaultManager mgr(cfg);
    mgr.step(10.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 6.0);  // sagged to v_end.

    mgr.reset();
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(),
                     pwr::kDefaultNominalBusVoltageV);  // back to nominal.

    // Trial 2 — same trajectory; deterministic (no RNG state to
    // re-seed). Same step time ⇒ same output.
    mgr.step(10.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 6.0);
}

TEST(PowerFaultManager, NominalBusOverrideAffectsBaselineAndScale) {
    // 24 V ground-station bus — the operator overrides default.
    pwr::PowerFaultConfig cfg;
    pwr::BatterySagFault bs;
    bs.t_start_s = 0.0;
    bs.t_end_s = 10.0;
    bs.v_start_V = 12.0;
    bs.v_end_V = 6.0;  // ratio 0.5 at the end.
    cfg.battery_sag = bs;

    pwr::PowerFaultManager mgr(cfg);
    mgr.set_nominal_bus_voltage_V(24.0);
    EXPECT_DOUBLE_EQ(mgr.nominal_bus_voltage_V(), 24.0);

    // At t = 10: ratio 0.5 ⇒ 24 × 0.5 = 12 V. The multiplicative
    // sag preserves the operator's nominal scale (12 V → 6 V is
    // a 50% sag whether on a 12 V or 24 V bus).
    mgr.step(10.0);
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 12.0);

    // Reset returns accumulator to the NEW nominal (24 V), not
    // the default (12 V).
    mgr.reset();
    EXPECT_DOUBLE_EQ(mgr.bus_voltage_V(), 24.0);
}

TEST(PowerFaultManager, IsBrownoutConvenienceAccessor) {
    pwr::PowerFaultConfig cfg;
    pwr::BusUndervoltageFault bu;
    bu.t_start_s = 0.0;
    bu.t_end_s = 1.0;
    bu.v_brownout_V = 7.5;  // below the 9.6 V default brownout threshold.
    cfg.bus_undervoltage = bu;

    pwr::PowerFaultManager mgr(cfg);

    // Pre-fault: nominal 12 V > 9.6 V threshold ⇒ NOT brownout.
    EXPECT_FALSE(mgr.is_brownout());

    // Inside the fault window: forced to 7.5 V ≤ 9.6 V ⇒ brownout.
    mgr.step(0.5);
    EXPECT_TRUE(mgr.is_brownout());

    // Custom threshold override — 5 V threshold ⇒ 7.5 V > 5 V ⇒
    // not at the deeper brownout level.
    EXPECT_FALSE(mgr.is_brownout(5.0));

    // After window + step at post-window time: G.2 is_active false
    // ⇒ accumulator back to nominal 12 V ⇒ not brownout.
    mgr.step(1.5);
    EXPECT_FALSE(mgr.is_brownout());
}
