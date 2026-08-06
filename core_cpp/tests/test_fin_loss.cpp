// SPDX-License-Identifier: Apache-2.0
// @req SR-DYN-FIN-LOSS-001
// CATEGORY: flight_essential
//
// core_cpp/tests/test_fin_loss.cpp
//
// J-FAULT.2.3 (Phase 2 sub-session B.5, 2026-06-06) — permanent
// fin-loss physics tests.
//
// UNLIKE the B.1-B.4 actuator fault tests (test_actuator_fault_
// injection.cpp), fin loss is NOT injected through ActuatorFault
// Manager — it lives as a standalone `FinLossModel` in
// `jihad::dynamics`. The model is queried per tick by
// AerodynamicsModel + MassPropertiesModel (via non-owning const
// pointer setters).
//
// Test coverage:
//   1. InertBeforeTLoss — `update()` does NOT flip the bit before
//      t_now_s reaches t_loss_s.
//   2. LosesAtScheduledTimeAndStaysLost — at t_now_s >= t_loss_s the
//      lost_mask flips; subsequent `update()` calls are idempotent.
//   3. NumActiveFinsDecreasesCorrectly — losing a fin reduces
//      num_active_fins by exactly one.
//   4. CgOffsetIsNonZeroAfterLoss — losing a fin produces a non-zero
//      body-frame CG offset (sign + magnitude depend on the lost
//      fin's geometry).
//   5. AeroMultipliersReduceAfterLoss — cn_alpha / cm_q / cn_r
//      multipliers drop to 0.75 after 1-of-4 loss (linear approx).
//   6. ResetClearsForMonteCarloIndependence — reset() restores the
//      model to its fresh-construction state.
//   7. AeroModelHonoursFinLossMultiplier — wire the model into a
//      real AerodynamicsModel + observe the reduction in CN_control
//      (integration smoke).
//   8. NoFault_BitExactWithoutEvent — null model leaves the
//      AerodynamicsModel byte-identical to the pre-J-FAULT.2.3
//      baseline (Rule #20).
//
// Plus 2 adversarial fixtures (Rule #12):
//   9. UpdateFiltersNonFinite — NaN / Inf t_now_s does NOT flip the bit.
//  10. ScheduleFiltersNegativeAndNonFinite — invalid t_loss_s
//      clears the scheduled event (Rule #12 reject-not-accept).

#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/aero_interp.hpp"
#include "jihad/dynamics/fin_loss.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <memory>
#include <vector>

namespace {

using Scalar = jihad::Scalar;
using jihad::dynamics::AerodynamicsConfig;
using jihad::dynamics::AerodynamicsModel;
using jihad::dynamics::AeroTables;
using jihad::dynamics::BoundedGridInterpolator;
using jihad::dynamics::FinLossEvent;
using jihad::dynamics::FinLossGeometryConfig;
using jihad::dynamics::FinLossModel;
using jihad::dynamics::kFinLossMaxFins;
using jihad::Vector3;
using jihad::Vector4;

// Trivially-flat 2-D table — used for the AerodynamicsModel integration
// tests. The actual values are not important; we only care that
// CN_control scales with the FinLossModel multiplier.
BoundedGridInterpolator make_flat_2d(double value = 1.0) {
    std::vector<double> mach{0.0, 2.0};
    std::vector<double> alpha{-10.0, 10.0};
    std::vector<std::vector<double>> axes{mach, alpha};
    std::vector<double> values{value, value, value, value};
    return BoundedGridInterpolator(axes, values);
}

// Build a minimal AerodynamicsModel with flat CN/CM and a flat
// cn_delta / cm_delta so the control-channel contribution is purely
// a function of the FinLossModel multiplier.
std::unique_ptr<AerodynamicsModel> make_aero_with_flat_tables() {
    AerodynamicsConfig cfg;
    cfg.S_ref = 0.01;
    cfg.L_ref = 1.0;
    cfg.D_body = 0.13;
    cfg.fin_config = jihad::dynamics::FinConfig::X;
    cfg.fin_location = jihad::dynamics::FinLocation::Tail;
    cfg.n_fins = 4;
    cfg.compute_fin_drag = false;  // simplify: no fin drag in the test
    AeroTables tables;
    tables.ca = make_flat_2d(0.5);
    tables.cn = make_flat_2d(0.0);  // base CN / CM = 0 so CN_total = CN_control
    tables.cm = make_flat_2d(0.0);
    tables.cn_delta = make_flat_2d(1.0);  // unit fin effectiveness
    tables.cm_delta = make_flat_2d(1.0);
    return std::make_unique<AerodynamicsModel>(cfg, std::move(tables));
}

}  // namespace

// ── 1. InertBeforeTLoss ────────────────────────────────────────────

TEST(FinLossModel, InertBeforeTLoss) {
    FinLossModel model;
    model.schedule(FinLossEvent{/*t_loss_s=*/3.0, /*fin_idx=*/2});

    EXPECT_FALSE(model.any_fin_lost());
    model.update(0.0);
    EXPECT_FALSE(model.is_fin_lost(2));
    model.update(2.9);  // still before t_loss_s
    EXPECT_FALSE(model.is_fin_lost(2));
    EXPECT_EQ(model.num_active_fins(), static_cast<int>(kFinLossMaxFins));
}

// ── 2. LosesAtScheduledTimeAndStaysLost ────────────────────────────

TEST(FinLossModel, LosesAtScheduledTimeAndStaysLost) {
    FinLossModel model;
    model.schedule(FinLossEvent{/*t_loss_s=*/1.0, /*fin_idx=*/0});

    model.update(1.0);  // exactly t_loss_s — bit fires
    EXPECT_TRUE(model.is_fin_lost(0));
    EXPECT_TRUE(model.any_fin_lost());

    // Subsequent updates are idempotent.
    model.update(1.5);
    model.update(10.0);
    EXPECT_TRUE(model.is_fin_lost(0));
    EXPECT_FALSE(model.is_fin_lost(1));
    EXPECT_FALSE(model.is_fin_lost(2));
    EXPECT_FALSE(model.is_fin_lost(3));
}

// ── 3. NumActiveFinsDecreasesCorrectly ─────────────────────────────

TEST(FinLossModel, NumActiveFinsDecreasesCorrectly) {
    FinLossModel model;
    EXPECT_EQ(model.num_active_fins(), 4);
    model.schedule(FinLossEvent{0.0, 1});
    model.update(0.0);
    EXPECT_EQ(model.num_active_fins(), 3);

    // Schedule a second event on a different fin + update again.
    model.schedule(FinLossEvent{0.0, 3});
    model.update(0.0);
    EXPECT_EQ(model.num_active_fins(), 2);
    EXPECT_TRUE(model.is_fin_lost(1));
    EXPECT_TRUE(model.is_fin_lost(3));
}

// ── 4. CgOffsetIsNonZeroAfterLoss ──────────────────────────────────

TEST(FinLossModel, CgOffsetIsNonZeroAfterLoss) {
    FinLossModel model;
    // Pre-loss: no offset.
    EXPECT_EQ(model.cg_offset_m(/*total_mass_kg=*/10.0), Vector3::Zero());

    model.schedule(FinLossEvent{0.0, /*fin_idx=*/0});  // +Y fin
    model.update(0.0);

    // Losing the +Y fin shifts the CG towards -Y (the remaining
    // masses dominate the opposite side). The magnitude is
    // -per_fin_radial_offset_m * per_fin_mass_kg / total_mass_kg.
    const Vector3 cg = model.cg_offset_m(10.0);
    EXPECT_NE(cg, Vector3::Zero());
    EXPECT_LT(cg.y(), 0.0);  // shift in -Y as predicted
    EXPECT_DOUBLE_EQ(cg.z(), 0.0);  // no Z component for +Y fin loss
    // Magnitude check: -0.3 * 0.05 / 10 = -0.0015 m
    EXPECT_NEAR(cg.y(), -0.3 * 0.05 / 10.0, 1e-12);
}

// ── 5. AeroMultipliersReduceAfterLoss ──────────────────────────────

TEST(FinLossModel, AeroMultipliersReduceAfterLoss) {
    FinLossModel model;
    EXPECT_DOUBLE_EQ(model.cn_alpha_multiplier(), 1.0);
    EXPECT_DOUBLE_EQ(model.cm_q_multiplier(), 1.0);
    EXPECT_DOUBLE_EQ(model.cn_r_multiplier(), 1.0);

    model.schedule(FinLossEvent{0.0, 1});
    model.update(0.0);

    EXPECT_NEAR(model.cn_alpha_multiplier(), 0.75, 1e-12);
    EXPECT_NEAR(model.cm_q_multiplier(), 0.75, 1e-12);
    EXPECT_NEAR(model.cn_r_multiplier(), 0.75, 1e-12);

    // Lose another fin — multipliers drop further.
    model.schedule(FinLossEvent{0.0, 2});
    model.update(0.0);
    EXPECT_NEAR(model.cn_alpha_multiplier(), 0.5, 1e-12);
}

// ── 6. ResetClearsForMonteCarloIndependence ────────────────────────

TEST(FinLossModel, ResetClearsForMonteCarloIndependence) {
    FinLossModel model;
    model.schedule(FinLossEvent{0.0, 2});
    model.update(0.0);
    EXPECT_TRUE(model.is_fin_lost(2));
    EXPECT_TRUE(model.scheduled().has_value());

    model.reset();
    EXPECT_FALSE(model.is_fin_lost(2));
    EXPECT_FALSE(model.any_fin_lost());
    EXPECT_FALSE(model.scheduled().has_value());
    EXPECT_EQ(model.num_active_fins(), 4);
    EXPECT_DOUBLE_EQ(model.cn_alpha_multiplier(), 1.0);

    // Re-arm and verify it works again (no latched state from prior trial).
    model.schedule(FinLossEvent{1.0, 3});
    model.update(0.5);
    EXPECT_FALSE(model.is_fin_lost(3));
    model.update(1.0);
    EXPECT_TRUE(model.is_fin_lost(3));
}

// ── 7. AeroModelHonoursFinLossMultiplier ───────────────────────────

TEST(FinLossModelIntegration, AeroModelHonoursFinLossMultiplier) {
    // Build a fresh AeroModel + FinLossModel. Compute the control-
    // contribution baseline (no fin lost), then attach + lose 1 fin
    // and verify CN_control drops by 25 % (the linear approximation).
    auto aero = make_aero_with_flat_tables();
    FinLossModel model;

    const Vector3 vel(50.0, 0.0, 0.0);  // 50 m/s along body-X
    const Vector3 omega(0.0, 0.0, 0.0);  // no rates ⇒ damping = 0 ⇒ CN = CN_control
    const Vector4 quat(1.0, 0.0, 0.0, 0.0);  // body aligned with NED
    const Scalar q_dyn = 0.5 * 1.225 * 50.0 * 50.0;
    const std::array<Scalar, 4> fin_cmd{0.1, 0.1, 0.1, 0.1};  // uniform deflection

    // Baseline — fin_loss not attached ⇒ multiplier defaults to 1.0.
    auto baseline = aero->compute_state(
        vel, omega, quat, q_dyn, 1.225, fin_cmd, /*motor_on=*/false);
    const Scalar baseline_cn = baseline.CN_control;
    ASSERT_NE(baseline_cn, 0.0);  // sanity: control did produce a force

    // Attach + lose 1 fin ⇒ CN_control should drop by 25 % (0.75x).
    aero->set_fin_loss_model(&model);
    model.schedule(FinLossEvent{0.0, 0});
    model.update(0.0);

    auto with_loss = aero->compute_state(
        vel, omega, quat, q_dyn, 1.225, fin_cmd, /*motor_on=*/false);

    EXPECT_NEAR(with_loss.CN_control, baseline_cn * 0.75, 1e-9);
}

// ── 8. NoFault_BitExactWithoutEvent ────────────────────────────────

TEST(FinLossModelBaseline, NoFaultBitExactWithoutEvent) {
    // Build two AeroModels. One leaves fin_loss unattached, the other
    // attaches a FinLossModel that has no scheduled event (and update()
    // has never fired a bit). Both must produce IDENTICAL output —
    // Rule #20 bit-exact baseline.
    auto aero1 = make_aero_with_flat_tables();
    auto aero2 = make_aero_with_flat_tables();
    FinLossModel idle_model;  // no schedule, no update fired
    aero2->set_fin_loss_model(&idle_model);

    const Vector3 vel(50.0, 0.0, 0.0);
    const Vector3 omega(0.0, 0.0, 0.0);
    const Vector4 quat(1.0, 0.0, 0.0, 0.0);
    const Scalar q_dyn = 0.5 * 1.225 * 50.0 * 50.0;
    const std::array<Scalar, 4> fin_cmd{0.1, 0.1, 0.1, 0.1};

    auto s1 = aero1->compute_state(vel, omega, quat, q_dyn, 1.225, fin_cmd);
    auto s2 = aero2->compute_state(vel, omega, quat, q_dyn, 1.225, fin_cmd);

    EXPECT_DOUBLE_EQ(s1.CN_control, s2.CN_control);
    EXPECT_DOUBLE_EQ(s1.CM_control, s2.CM_control);
    EXPECT_DOUBLE_EQ(s1.CY_control, s2.CY_control);
    EXPECT_DOUBLE_EQ(s1.Cn_control, s2.Cn_control);
}

// ── 9. UpdateFiltersNonFinite (Rule #12 adversarial) ───────────────

TEST(FinLossModelAdversarial, UpdateFiltersNonFinite) {
    FinLossModel model;
    model.schedule(FinLossEvent{1.0, 0});

    // NaN / Inf t_now_s should NOT flip the bit (Rule #12 — adversarial
    // inputs cannot poison the deterministic baseline).
    model.update(std::numeric_limits<Scalar>::quiet_NaN());
    EXPECT_FALSE(model.is_fin_lost(0));
    model.update(std::numeric_limits<Scalar>::infinity());
    EXPECT_FALSE(model.is_fin_lost(0));
    model.update(-std::numeric_limits<Scalar>::infinity());
    EXPECT_FALSE(model.is_fin_lost(0));

    // A clean tick at t_now_s = t_loss_s fires normally.
    model.update(1.0);
    EXPECT_TRUE(model.is_fin_lost(0));
}

// ── 10. ScheduleFiltersNegativeAndNonFinite (Rule #12 / #13) ──────

TEST(FinLossModelAdversarial, ScheduleFiltersNegativeAndNonFinite) {
    FinLossModel model;

    // Negative t_loss_s — model clears the scheduled event (Rule #12
    // refuses to accept obviously-bogus inputs).
    model.schedule(FinLossEvent{-1.0, 0});
    EXPECT_FALSE(model.scheduled().has_value());
    model.update(5.0);  // would have fired if accepted
    EXPECT_FALSE(model.is_fin_lost(0));

    // NaN t_loss_s also rejected.
    model.schedule(FinLossEvent{std::numeric_limits<Scalar>::quiet_NaN(), 1});
    EXPECT_FALSE(model.scheduled().has_value());

    // Out-of-range fin_idx is clamped (the Pydantic boundary is the
    // loud refusal — fin_loss.cpp clamps defensively for safety).
    model.schedule(FinLossEvent{0.5, /*fin_idx=*/99});
    EXPECT_TRUE(model.scheduled().has_value());
    // The clamped value lives inside scheduled_ — fin_idx is now
    // kFinLossMaxFins - 1 = 3.
    EXPECT_EQ(model.scheduled()->fin_idx,
              static_cast<int>(kFinLossMaxFins) - 1);

    // Cg offset for the body Y/Z arm of fin 3 (the -Z fin).
    model.update(1.0);
    EXPECT_TRUE(model.is_fin_lost(3));
    const Vector3 cg = model.cg_offset_m(10.0);
    // Losing the -Z fin shifts the CG towards +Z (sign flip on
    // fin_position_body(3) = -Z).
    EXPECT_GT(cg.z(), 0.0);
}
