// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005, SR-TIM-001
// test_actuator_model_contract.cpp
//
// J-R7.18.5 — Liskov contract tests for all ActuatorModel implementations
// (Rule #30).  TYPED_TEST_SUITE applies invariants from
// `actuator_model_contract.hpp` to:
//
//   - ActuatorModel             (first-order base — instantiable directly)
//   - ActuatorWithBacklash      (first-order + mechanical backlash)
//
// Note: SecondOrderActuatorModel (header `second_order_actuator.hpp`) lives
// in a separate file and is added if/when present in the include tree.

#include <gtest/gtest.h>

#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/contracts/actuator_model_contract.hpp"

#include <memory>
#include <vector>

namespace {

namespace ctr = jihad::dynamics::contracts;
using jihad::Scalar;
using jihad::dynamics::ActuatorConfig;
using jihad::dynamics::ActuatorModel;
using jihad::dynamics::ActuatorWithBacklash;
using jihad::dynamics::BacklashConfig;

// ---------------------------------------------------------------------------
// MakeActuator traits
// ---------------------------------------------------------------------------
template <typename T>
struct MakeActuator;

template <>
struct MakeActuator<ActuatorModel> {
    static std::unique_ptr<ActuatorModel> make() {
        return std::make_unique<ActuatorModel>(ctr::make_canonical_config());
    }
};

template <>
struct MakeActuator<ActuatorWithBacklash> {
    static std::unique_ptr<ActuatorModel> make() {
        BacklashConfig cfg;
        // Inherit the canonical first-order params then add a small backlash.
        const auto base = ctr::make_canonical_config();
        cfg.tau_servo = base.tau_servo;
        cfg.n_actuators = base.n_actuators;
        cfg.delta_max = base.delta_max;
        cfg.delta_min = base.delta_min;
        cfg.rate_max  = base.rate_max;
        cfg.encoder_resolution_rad = base.encoder_resolution_rad;
        cfg.backlash = std::vector<Scalar>(static_cast<size_t>(base.n_actuators),
                                            /*0.1°=*/0.001745);
        cfg.backlash_in_degrees = false;
        return std::make_unique<ActuatorWithBacklash>(cfg);
    }
};

// ---------------------------------------------------------------------------
// TYPED_TEST fixture
// ---------------------------------------------------------------------------
template <typename T>
class ActuatorModelContract : public ::testing::Test {
   protected:
    std::unique_ptr<ActuatorModel> model = MakeActuator<T>::make();
};

using ActuatorModelImpls =
    ::testing::Types<ActuatorModel, ActuatorWithBacklash>;
TYPED_TEST_SUITE(ActuatorModelContract, ActuatorModelImpls);

// ---------------------------------------------------------------------------
// I1 + I2 + I3 — output size, saturation, finite.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, BasicInvariantsAfterUpdate) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> cmd(static_cast<size_t>(n), /*5°=*/0.0872665);
    const std::vector<Scalar> out = this->model->update(cmd, /*dt=*/0.01);
    const auto v = ctr::check_actuator_invariants(*this->model, out);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// ---------------------------------------------------------------------------
// I3 — repeated update stays finite.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, RepeatedUpdateStaysFinite) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> cmd(static_cast<size_t>(n), 0.0872665);
    for (int i = 0; i < 100; ++i) {
        const std::vector<Scalar> out = this->model->update(cmd, /*dt=*/0.01);
        ASSERT_TRUE(ctr::output_all_finite(out)) << "Tick " << i << ": non-finite output";
        ASSERT_TRUE(ctr::output_within_saturation(out,
                                                  this->model->delta_min(),
                                                  this->model->delta_max()))
            << "Tick " << i << ": output outside saturation";
    }
}

// ---------------------------------------------------------------------------
// I2 — saturation: large command clamped to delta_max.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, OutputClampedToSaturation) {
    const int n = this->model->n_actuators();
    // Command 10× the max — model must saturate.
    const std::vector<Scalar> huge_cmd(static_cast<size_t>(n),
                                       this->model->delta_max() * 10.0);
    // Step many times to allow lag to converge.
    for (int i = 0; i < 200; ++i) {
        (void)this->model->update(huge_cmd, /*dt=*/0.01);
    }
    const auto& current = this->model->delta_current();
    for (auto v : current) {
        EXPECT_LE(v, this->model->delta_max() * 1.001)  // 0.1% slack
            << "I2: post-convergence output exceeds delta_max";
    }
}

// ---------------------------------------------------------------------------
// I4 — Rate limit honored.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, RateLimitHonoredOnStepInput) {
    const int n = this->model->n_actuators();
    // Settle at zero first.
    const std::vector<Scalar> zero_cmd(static_cast<size_t>(n), 0.0);
    for (int i = 0; i < 10; ++i) (void)this->model->update(zero_cmd, /*dt=*/0.01);
    const std::vector<Scalar> prev = this->model->delta_current();

    // Now command a step.
    const std::vector<Scalar> step_cmd(static_cast<size_t>(n),
                                       this->model->delta_max() * 0.8);
    const std::vector<Scalar> curr = this->model->update(step_cmd, /*dt=*/0.01);

    EXPECT_TRUE(ctr::rate_limit_honored(prev, curr, /*dt=*/0.01, this->model->rate_max()))
        << "I4: rate-limit exceeded on first step";
}

// ---------------------------------------------------------------------------
// I5 — feedback matches state (within encoder resolution).
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, FeedbackMatchesState) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> cmd(static_cast<size_t>(n), 0.05);
    (void)this->model->update(cmd, /*dt=*/0.01);
    const auto feedback = this->model->get_feedback();
    const auto& state   = this->model->delta_current();
    EXPECT_TRUE(ctr::feedback_matches_state(feedback, state,
                                            this->model->encoder_resolution_rad()))
        << "I5: feedback != state within encoder resolution";
}

// ---------------------------------------------------------------------------
// I6 — Adversarial NaN command. ActuatorModel::validate_cmd() rejects this
//      via exception; we wrap to verify the model does NOT silently
//      propagate NaN. (Rule #13 — fail-loud, AGENTS.md.)
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, AdversarialInputRejectedOrSaturated) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> adv_cmd = ctr::make_adversarial_command(n);
    bool threw_or_saturated = false;
    std::vector<Scalar> out;
    try {
        out = this->model->update(adv_cmd, /*dt=*/0.01);
        // If no throw, output must be finite (saturated).
        threw_or_saturated = ctr::output_all_finite(out);
    } catch (const std::exception&) {
        threw_or_saturated = true;  // Rule #13 — fail-loud is acceptable.
    }
    EXPECT_TRUE(threw_or_saturated)
        << "I6: model silently propagated NaN from command to state";
}

// ---------------------------------------------------------------------------
// I7 — Determinism: two fresh models with same command sequence → same state.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, DeterminismOverIdenticalSequences) {
    auto a = MakeActuator<TypeParam>::make();
    auto b = MakeActuator<TypeParam>::make();
    const int n = a->n_actuators();
    const std::vector<Scalar> cmd(static_cast<size_t>(n), 0.05);
    for (int i = 0; i < 50; ++i) {
        (void)a->update(cmd, /*dt=*/0.01);
        (void)b->update(cmd, /*dt=*/0.01);
    }
    const auto& sa = a->delta_current();
    const auto& sb = b->delta_current();
    ASSERT_EQ(sa.size(), sb.size());
    for (size_t i = 0; i < sa.size(); ++i) {
        EXPECT_DOUBLE_EQ(sa[i], sb[i]) << "I7: divergence at fin " << i;
    }
}

// ---------------------------------------------------------------------------
// I8 — Many ticks with zero command → state remains near zero.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, ZeroCommandConvergesNearZero) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> zero_cmd(static_cast<size_t>(n), 0.0);
    for (int i = 0; i < 1000; ++i) {
        (void)this->model->update(zero_cmd, /*dt=*/0.01);
    }
    const auto& state = this->model->delta_current();
    for (auto v : state) {
        // Backlash variant allows small play-zone residual.
        EXPECT_NEAR(v, 0.0, /*≈ 5°=*/0.1)
            << "I8: state drifted under zero command";
    }
}

// ---------------------------------------------------------------------------
// Output size invariant.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorModelContract, OutputSizeMatchesNActuators) {
    const int n = this->model->n_actuators();
    const std::vector<Scalar> cmd(static_cast<size_t>(n), 0.05);
    const std::vector<Scalar> out = this->model->update(cmd, /*dt=*/0.01);
    EXPECT_EQ(static_cast<int>(out.size()), n);
}

}  // namespace
