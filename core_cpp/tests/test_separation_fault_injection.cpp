// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only (tests)
//
// J-FAULT.5 (Phase 5 — taxonomy D.4-D.7, 2026-06-07) — unit tests for
// the 4 separation fault injectors + their manager dispatch.
//
// Coverage matches Rule #29 essential 9 (adversarial + fault-injection
// + reproducibility + baseline):
//   * Rule #12 adversarial: NaN/Inf rejection on every is_active gate.
//   * Rule #20 baseline:    NoFault baseline → manager.any() == false,
//                           hook (a) returns false, hook (b) no-ops.
//   * Rule #30 Liskov:      pre-onset (t_now < t_start) returns false
//                           on both hooks for every injector.
//   * Lifecycle:            reset() clears armed/suppress counters so
//                           the next Monte Carlo trial starts pre-fault.
//   * Integration:          manager dispatches the right injector to
//                           the right scope (D.5 misses Fairing, D.6
//                           misses Cold, D.7 misses Cold, etc.).

#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/sim/fault_injection/separation_faults/separation_fault_manager.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

namespace jihad::sim::fault_injection::separation_faults {

namespace {

constexpr double kInf = std::numeric_limits<double>::infinity();
constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();
using jihad::dynamics::SeparationMode;

SeparationStateVector zero_state() {
    SeparationStateVector s;
    s.setZero();
    return s;
}

}  // namespace

// ── D.4 AsymmetricSeparationFault ─────────────────────────────────

TEST(SeparationFault_D4_Asymmetric, IsInertBeforeTStart) {
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 5.0;
    cfg.delta_omega_body_x_rad_s = 0.1;
    AsymmetricSeparationFaultInjector inj(cfg);
    EXPECT_FALSE(inj.is_active(4.999));
    EXPECT_FALSE(inj.armed());
    auto s = zero_state();
    inj.apply_post_separation_kick(4.999, s, 100.0);
    EXPECT_EQ(s(10), 0.0);  // no kick before t_start
    EXPECT_FALSE(inj.armed());
}

TEST(SeparationFault_D4_Asymmetric, ActivatesAtOrAfterTStart) {
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 5.0;
    cfg.delta_omega_body_x_rad_s = 0.2;
    cfg.delta_omega_body_y_rad_s = -0.05;
    cfg.delta_omega_body_z_rad_s = 0.10;
    AsymmetricSeparationFaultInjector inj(cfg);
    auto s = zero_state();
    inj.apply_post_separation_kick(5.0, s, 100.0);
    EXPECT_DOUBLE_EQ(s(10),  0.20);
    EXPECT_DOUBLE_EQ(s(11), -0.05);
    EXPECT_DOUBLE_EQ(s(12),  0.10);
    EXPECT_TRUE(inj.armed());
}

TEST(SeparationFault_D4_Asymmetric, IdempotentOnRepeatedApply) {
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.delta_omega_body_x_rad_s = 0.3;
    AsymmetricSeparationFaultInjector inj(cfg);
    auto s = zero_state();
    inj.apply_post_separation_kick(1.0, s, 100.0);
    inj.apply_post_separation_kick(1.0, s, 100.0);  // re-apply
    inj.apply_post_separation_kick(2.0, s, 100.0);  // re-apply
    EXPECT_DOUBLE_EQ(s(10), 0.30);  // only applied once
    EXPECT_TRUE(inj.armed());
}

TEST(SeparationFault_D4_Asymmetric, ResetClearsArmedFlag) {
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 1.0;
    cfg.delta_omega_body_x_rad_s = 0.1;
    AsymmetricSeparationFaultInjector inj(cfg);
    auto s = zero_state();
    inj.apply_post_separation_kick(1.0, s, 100.0);
    EXPECT_TRUE(inj.armed());
    inj.reset();
    EXPECT_FALSE(inj.armed());
    // After reset, applies again
    auto s2 = zero_state();
    inj.apply_post_separation_kick(1.0, s2, 100.0);
    EXPECT_DOUBLE_EQ(s2(10), 0.1);
}

TEST(SeparationFault_D4_Asymmetric, RejectsNanInfTimestamp) {
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.delta_omega_body_x_rad_s = 1.0;
    AsymmetricSeparationFaultInjector inj(cfg);
    EXPECT_FALSE(inj.is_active(kNaN));
    EXPECT_FALSE(inj.is_active(-kInf));
    auto s = zero_state();
    inj.apply_post_separation_kick(kNaN, s, 100.0);
    EXPECT_EQ(s(10), 0.0);  // NaN time → no kick (Rule #12)
    EXPECT_FALSE(inj.armed());
}

TEST(SeparationFault_D4_Asymmetric, DoesNotSuppressSeparation) {
    // D.4 only implements hook (b); never returns true from hook (a).
    jihad::dynamics::AsymmetricSeparationFault cfg{};
    cfg.t_start_s = 0.0;
    AsymmetricSeparationFaultInjector inj(cfg);
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Cold));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Fairing));
}

// ── D.5 BoltFailureFault ──────────────────────────────────────────

TEST(SeparationFault_D5_BoltFailure, SuppressesColdHotMirvParallel) {
    jihad::dynamics::BoltFailureFault cfg{};
    cfg.t_start_s = 1.0;
    BoltFailureFaultInjector inj(cfg);
    EXPECT_TRUE(inj.should_suppress_next_separation(2.0, SeparationMode::Cold));
    EXPECT_TRUE(inj.should_suppress_next_separation(2.0, SeparationMode::Hot));
    EXPECT_TRUE(inj.should_suppress_next_separation(2.0, SeparationMode::MIRV));
    EXPECT_TRUE(inj.should_suppress_next_separation(2.0, SeparationMode::Parallel));
    EXPECT_FALSE(inj.should_suppress_next_separation(2.0, SeparationMode::Fairing));
    EXPECT_FALSE(inj.should_suppress_next_separation(2.0, SeparationMode::DropTank));
}

TEST(SeparationFault_D5_BoltFailure, InertBeforeTStart) {
    jihad::dynamics::BoltFailureFault cfg{};
    cfg.t_start_s = 5.0;
    BoltFailureFaultInjector inj(cfg);
    EXPECT_FALSE(inj.should_suppress_next_separation(4.999, SeparationMode::Cold));
    EXPECT_TRUE(inj.should_suppress_next_separation(5.0, SeparationMode::Cold));
}

TEST(SeparationFault_D5_BoltFailure, NoteSuppressionIncrements) {
    jihad::dynamics::BoltFailureFault cfg{};
    cfg.t_start_s = 0.0;
    BoltFailureFaultInjector inj(cfg);
    EXPECT_EQ(inj.suppress_count(), 0);
    inj.note_suppression();
    inj.note_suppression();
    EXPECT_EQ(inj.suppress_count(), 2);
    inj.reset();
    EXPECT_EQ(inj.suppress_count(), 0);
}

TEST(SeparationFault_D5_BoltFailure, RejectsNanInfTimestamp) {
    jihad::dynamics::BoltFailureFault cfg{};
    cfg.t_start_s = 0.0;
    BoltFailureFaultInjector inj(cfg);
    EXPECT_FALSE(inj.is_active(kNaN));
    EXPECT_FALSE(inj.is_active(-kInf));
    EXPECT_FALSE(inj.should_suppress_next_separation(kNaN, SeparationMode::Cold));
}

// ── D.6 FairingFailureFault ───────────────────────────────────────

TEST(SeparationFault_D6_FairingFailure, SuppressesOnlyFairing) {
    jihad::dynamics::FairingFailureFault cfg{};
    cfg.t_start_s = 0.0;
    FairingFailureFaultInjector inj(cfg);
    EXPECT_TRUE(inj.should_suppress_next_separation(10.0, SeparationMode::Fairing));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Cold));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Hot));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::DropTank));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::MIRV));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Parallel));
}

TEST(SeparationFault_D6_FairingFailure, ResetClearsSuppressCount) {
    jihad::dynamics::FairingFailureFault cfg{};
    cfg.t_start_s = 0.0;
    FairingFailureFaultInjector inj(cfg);
    inj.note_suppression();
    EXPECT_EQ(inj.suppress_count(), 1);
    inj.reset();
    EXPECT_EQ(inj.suppress_count(), 0);
}

// ── D.7 DropTankFailureFault ──────────────────────────────────────

TEST(SeparationFault_D7_DropTankFailure, SuppressesOnlyDropTank) {
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    DropTankFailureFaultInjector inj(cfg);
    EXPECT_TRUE(inj.should_suppress_next_separation(10.0, SeparationMode::DropTank));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Fairing));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Cold));
    EXPECT_FALSE(inj.should_suppress_next_separation(10.0, SeparationMode::Hot));
}

TEST(SeparationFault_D7_DropTankFailure, InertBeforeTStart) {
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 3.0;
    DropTankFailureFaultInjector inj(cfg);
    EXPECT_FALSE(inj.should_suppress_next_separation(2.999, SeparationMode::DropTank));
    EXPECT_TRUE(inj.should_suppress_next_separation(3.0, SeparationMode::DropTank));
}

// ── D.7 hook (c) lateral CG asymmetry (J-FAULT.5.WIDER-SWEEP) ─────
//
// Tiny single-stage MassPropertiesModel factory — only constructed
// here so we can probe its `cg_shift()` accumulator after the
// injector mutates it. Bit-exact zero-offset baseline asserts the
// Rule #20 guarantee for every existing test that constructs
// `DropTankFailureFault{t_start_s}` without the new fields.

namespace {

jihad::dynamics::MassPropertiesModel make_single_stage_mass_model() {
    jihad::dynamics::StagePropertiesConfig s{};
    s.stage_id = 1;
    s.name = "Test";
    s.mass_dry = 10.0;
    s.mass_propellant = 5.0;
    s.Ixx_full = 1.0;  s.Ixx_empty = 0.8;
    s.Iyy_full = 5.0;  s.Iyy_empty = 4.0;
    s.Izz_full = 5.0;  s.Izz_empty = 4.0;
    s.xcg_full = 0.5;
    s.xcg_empty = 0.4;
    s.burn_time = 2.0;
    s.has_motor = true;
    s.has_fins = true;
    s.inertia_gamma = 1.0;
    auto curve = std::make_shared<jihad::dynamics::MassThrustCurve>(
        std::vector<jihad::Scalar>{0.0, 2.0},
        std::vector<jihad::Scalar>{50.0, 50.0},
        std::nullopt,
        /*propellant_mass=*/5.0);
    s.thrust_curve = std::move(curve);
    jihad::dynamics::MassPropertiesConfig cfg;
    cfg.stages = {s};
    return jihad::dynamics::MassPropertiesModel(cfg);
}

}  // namespace

TEST(SeparationFault_D7_DropTankFailure_HookC, ZeroOffsetIsBitExactNoOp) {
    // Rule #20 baseline: defaults (cg_offset_y_m=0, cg_offset_z_m=0)
    // ⇒ apply_post_suppression_mass_offset is a no-op. Every existing
    // test that armed D.7 with `DropTankFailureFault{t_start_s}` (no
    // CG override) gets bit-exact pre-WIDER-SWEEP behaviour.
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    // cg_offset_y_m and cg_offset_z_m intentionally left at default 0.
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    const auto shift_before = mass.cg_shift();
    inj.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_EQ(mass.cg_shift(), shift_before);
    EXPECT_FALSE(inj.cg_offset_applied());
}

TEST(SeparationFault_D7_DropTankFailure_HookC, NonZeroOffsetAppliesOnce) {
    // Armed with a realistic tactical-class offset (right side, 0.3 m).
    // First call ⇒ mass_model.cg_shift() == (0, 0.3, 0) and the
    // injector's one-shot guard flips true.
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.cg_offset_y_m = 0.3;
    cfg.cg_offset_z_m = 0.0;
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_TRUE(inj.cg_offset_applied());
    const auto shift = mass.cg_shift();
    EXPECT_DOUBLE_EQ(shift.x(), 0.0);
    EXPECT_DOUBLE_EQ(shift.y(), 0.3);
    EXPECT_DOUBLE_EQ(shift.z(), 0.0);
}

TEST(SeparationFault_D7_DropTankFailure_HookC, ZAxisOffsetSupported) {
    // Rare but allowed: vertical CG offset (e.g. belly-mounted drop
    // tank). +Z = down (body-fixed convention).
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.cg_offset_y_m = -0.15;  // left side
    cfg.cg_offset_z_m =  0.10;  // slight belly bias
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(5.0, mass);
    const auto shift = mass.cg_shift();
    EXPECT_DOUBLE_EQ(shift.y(), -0.15);
    EXPECT_DOUBLE_EQ(shift.z(),  0.10);
}

TEST(SeparationFault_D7_DropTankFailure_HookC, IdempotentOnRepeatedApply) {
    // Suppression fires every tick that DropTank separation is
    // pending, so the Simulator will call hook (c) many times. The
    // injector's one-shot guard MUST prevent shift accumulation.
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.cg_offset_y_m = 0.4;
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(5.0, mass);
    inj.apply_post_suppression_mass_offset(5.1, mass);
    inj.apply_post_suppression_mass_offset(5.2, mass);
    inj.apply_post_suppression_mass_offset(10.0, mass);
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.4);  // NOT 1.6 (would be 4×)
    EXPECT_TRUE(inj.cg_offset_applied());
}

TEST(SeparationFault_D7_DropTankFailure_HookC, InertBeforeTStart) {
    // Pre-onset: the injector is not active, so the hook is a no-op
    // even with a non-zero offset configured. This guards against
    // accidentally shifting the CG before the failure event time
    // (which would corrupt every pre-fault tick of the trajectory).
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 10.0;
    cfg.cg_offset_y_m = 0.5;
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(9.999, mass);
    EXPECT_FALSE(inj.cg_offset_applied());
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.0);
    inj.apply_post_suppression_mass_offset(10.0, mass);
    EXPECT_TRUE(inj.cg_offset_applied());
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.5);
}

TEST(SeparationFault_D7_DropTankFailure_HookC, ResetClearsOneShotGuard) {
    // Next Monte Carlo trial needs the guard cleared so the shift
    // fires again. The mass_model's cg_shift_ is owned by the model
    // itself (R4.4.2 semantics — persistent across reset()); the
    // injector only owns its own one-shot guard.
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.cg_offset_y_m = 0.2;
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_TRUE(inj.cg_offset_applied());
    inj.reset();
    EXPECT_FALSE(inj.cg_offset_applied());
    // Fresh MassPropertiesModel for the next trial (the previous
    // shift is owned by the old instance; the Simulator constructs a
    // new one per Monte Carlo trial).
    auto mass2 = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(5.0, mass2);
    EXPECT_TRUE(inj.cg_offset_applied());
    EXPECT_DOUBLE_EQ(mass2.cg_shift().y(), 0.2);
}

TEST(SeparationFault_D7_DropTankFailure_HookC, RejectsNanInfTimestamp) {
    // Rule #12 adversarial: NaN/Inf timestamps must NOT trigger the
    // shift even when offsets are configured (the is_active() guard
    // gates the hook the same way it gates is_active()).
    jihad::dynamics::DropTankFailureFault cfg{};
    cfg.t_start_s = 0.0;
    cfg.cg_offset_y_m = 0.3;
    DropTankFailureFaultInjector inj(cfg);
    auto mass = make_single_stage_mass_model();
    inj.apply_post_suppression_mass_offset(kNaN, mass);
    inj.apply_post_suppression_mass_offset(kInf, mass);
    inj.apply_post_suppression_mass_offset(-kInf, mass);
    EXPECT_FALSE(inj.cg_offset_applied());
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.0);
}

// ── SeparationFaultManager ────────────────────────────────────────

TEST(SeparationFaultManager, EmptyConfigAnyIsFalse) {
    SeparationFaultConfig cfg{};
    EXPECT_FALSE(cfg.any());
    SeparationFaultManager mgr(cfg);
    // No injectors → hook (a) returns false on every mode.
    EXPECT_FALSE(mgr.should_suppress_next_separation(10.0, SeparationMode::Cold));
    EXPECT_FALSE(mgr.should_suppress_next_separation(10.0, SeparationMode::Fairing));
    // Hook (b) is a no-op.
    auto s = zero_state();
    mgr.apply_post_separation_kick(10.0, s, 100.0);
    EXPECT_EQ(s.norm(), 0.0);
}

TEST(SeparationFaultManager, ArmedConfigAnyIsTrue) {
    SeparationFaultConfig cfg{};
    jihad::dynamics::BoltFailureFault bolt{};
    bolt.t_start_s = 0.0;
    cfg.bolt_failure = bolt;
    EXPECT_TRUE(cfg.any());
}

TEST(SeparationFaultManager, DispatchesPostSeparationKickForD4Only) {
    SeparationFaultConfig cfg{};
    jihad::dynamics::AsymmetricSeparationFault asym{};
    asym.t_start_s = 0.0;
    asym.delta_omega_body_x_rad_s = 0.4;
    cfg.asymmetric = asym;
    jihad::dynamics::FairingFailureFault fair{};
    fair.t_start_s = 0.0;
    cfg.fairing_failure = fair;  // D.6 — does NOT implement hook (b)
    SeparationFaultManager mgr(cfg);
    auto s = zero_state();
    mgr.apply_post_separation_kick(5.0, s, 100.0);
    EXPECT_DOUBLE_EQ(s(10), 0.4);  // D.4 kick applied
    // D.6 did not write anything else
    EXPECT_DOUBLE_EQ(s(11), 0.0);
    EXPECT_DOUBLE_EQ(s(12), 0.0);
}

TEST(SeparationFaultManager, FairingInjectorIncrementsSuppressCount) {
    SeparationFaultConfig cfg{};
    jihad::dynamics::FairingFailureFault fair{};
    fair.t_start_s = 0.0;
    cfg.fairing_failure = fair;
    SeparationFaultManager mgr(cfg);
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 0);
    EXPECT_TRUE(mgr.should_suppress_next_separation(10.0, SeparationMode::Fairing));
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 1);
    EXPECT_TRUE(mgr.should_suppress_next_separation(11.0, SeparationMode::Fairing));
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 2);
    // Non-fairing mode does NOT increment counter
    EXPECT_FALSE(mgr.should_suppress_next_separation(12.0, SeparationMode::Cold));
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 2);
}

TEST(SeparationFaultManager, ResetClearsAllInjectorState) {
    SeparationFaultConfig cfg{};
    jihad::dynamics::AsymmetricSeparationFault asym{};
    asym.t_start_s = 0.0;
    asym.delta_omega_body_x_rad_s = 1.0;
    cfg.asymmetric = asym;
    jihad::dynamics::BoltFailureFault bolt{};
    bolt.t_start_s = 0.0;
    cfg.bolt_failure = bolt;
    SeparationFaultManager mgr(cfg);
    auto s = zero_state();
    mgr.apply_post_separation_kick(1.0, s, 100.0);
    mgr.should_suppress_next_separation(1.0, SeparationMode::Cold);
    EXPECT_TRUE(mgr.asymmetric()->armed());
    EXPECT_EQ(mgr.bolt_failure()->suppress_count(), 1);
    mgr.reset();
    EXPECT_FALSE(mgr.asymmetric()->armed());
    EXPECT_EQ(mgr.bolt_failure()->suppress_count(), 0);
}

TEST(SeparationFaultManager, MultipleInjectorsArmedSimultaneously) {
    // Arm all 4 — verifies independent dispatch.
    SeparationFaultConfig cfg{};
    cfg.asymmetric =
        jihad::dynamics::AsymmetricSeparationFault{0.0, 0.05, 0.0, 0.0};
    cfg.bolt_failure = jihad::dynamics::BoltFailureFault{0.0};
    cfg.fairing_failure = jihad::dynamics::FairingFailureFault{0.0};
    cfg.drop_tank_failure = jihad::dynamics::DropTankFailureFault{0.0};
    EXPECT_TRUE(cfg.any());
    SeparationFaultManager mgr(cfg);
    // hook (a): exactly one injector should match each mode (no overlap).
    EXPECT_TRUE(mgr.should_suppress_next_separation(1.0, SeparationMode::Cold));
    EXPECT_EQ(mgr.bolt_failure()->suppress_count(), 1);
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 0);
    EXPECT_EQ(mgr.drop_tank_failure()->suppress_count(), 0);
    EXPECT_TRUE(mgr.should_suppress_next_separation(2.0, SeparationMode::Fairing));
    EXPECT_EQ(mgr.bolt_failure()->suppress_count(), 1);
    EXPECT_EQ(mgr.fairing_failure()->suppress_count(), 1);
    EXPECT_TRUE(mgr.should_suppress_next_separation(3.0, SeparationMode::DropTank));
    EXPECT_EQ(mgr.drop_tank_failure()->suppress_count(), 1);
}

// ── J-FAULT.5.WIDER-SWEEP — manager dispatch for hook (c) ─────────

TEST(SeparationFaultManager, HookCNoOpWhenNoInjectorsArmed) {
    // Rule #20 bit-exact: empty config ⇒ manager has no drop_tank
    // injector ⇒ hook (c) dispatch is a single null-check no-op.
    SeparationFaultConfig cfg{};
    SeparationFaultManager mgr(cfg);
    auto mass = make_single_stage_mass_model();
    const auto shift_before = mass.cg_shift();
    mgr.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_EQ(mass.cg_shift(), shift_before);
}

TEST(SeparationFaultManager, HookCNoOpWhenOnlyD5D6Armed) {
    // D.5 bolt_failure + D.6 fairing_failure inherit the default
    // no-op for hook (c) (symmetric mass-only pathology). The
    // manager's apply_post_suppression_mass_offset only dispatches
    // to the drop_tank_failure injector; D.5/D.6 never receive it.
    SeparationFaultConfig cfg{};
    cfg.bolt_failure = jihad::dynamics::BoltFailureFault{0.0};
    cfg.fairing_failure = jihad::dynamics::FairingFailureFault{0.0};
    SeparationFaultManager mgr(cfg);
    auto mass = make_single_stage_mass_model();
    mgr.apply_post_suppression_mass_offset(10.0, mass);
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.0);
    EXPECT_DOUBLE_EQ(mass.cg_shift().z(), 0.0);
}

TEST(SeparationFaultManager, HookCDispatchesD7ToMassModel) {
    // D.7 armed + non-zero offset ⇒ manager dispatch reaches the
    // injector, which shifts the mass model's CG once.
    SeparationFaultConfig cfg{};
    jihad::dynamics::DropTankFailureFault dt{};
    dt.t_start_s = 0.0;
    dt.cg_offset_y_m = 0.5;
    dt.cg_offset_z_m = 0.0;
    cfg.drop_tank_failure = dt;
    SeparationFaultManager mgr(cfg);
    auto mass = make_single_stage_mass_model();
    mgr.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.5);
    EXPECT_TRUE(mgr.drop_tank_failure()->cg_offset_applied());
}

TEST(SeparationFaultManager, HookCZeroOffsetD7IsBitExact) {
    // D.7 armed but CG offset left at zero (default) ⇒ dispatch is
    // bit-exact pre-WIDER-SWEEP. The manager calls the injector's
    // hook, but the injector's internal guard short-circuits before
    // mutating the mass model.
    SeparationFaultConfig cfg{};
    cfg.drop_tank_failure = jihad::dynamics::DropTankFailureFault{0.0};
    SeparationFaultManager mgr(cfg);
    auto mass = make_single_stage_mass_model();
    mgr.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_DOUBLE_EQ(mass.cg_shift().y(), 0.0);
    EXPECT_FALSE(mgr.drop_tank_failure()->cg_offset_applied());
}

TEST(SeparationFaultManager, HookCResetClearsD7Guard) {
    // Reset propagates to D.7's one-shot guard so the next Monte
    // Carlo trial fires the shift again.
    SeparationFaultConfig cfg{};
    jihad::dynamics::DropTankFailureFault dt{};
    dt.t_start_s = 0.0;
    dt.cg_offset_y_m = 0.3;
    cfg.drop_tank_failure = dt;
    SeparationFaultManager mgr(cfg);
    auto mass = make_single_stage_mass_model();
    mgr.apply_post_suppression_mass_offset(5.0, mass);
    EXPECT_TRUE(mgr.drop_tank_failure()->cg_offset_applied());
    mgr.reset();
    EXPECT_FALSE(mgr.drop_tank_failure()->cg_offset_applied());
}

}  // namespace jihad::sim::fault_injection::separation_faults
