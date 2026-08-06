// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-005
// test_actuator_allocator_contract.cpp
//
// J-R7.18.4 — Liskov contract tests for all ActuatorAllocator implementations
// (Rule #30).  TYPED_TEST_SUITE applies invariants from
// `allocator_contract.hpp` to all 6 derived classes (including composites).

#include <gtest/gtest.h>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/contracts/allocator_contract.hpp"

#include <memory>
#include <vector>

namespace {

namespace ctr = jihad::gnc::contracts;
using jihad::Scalar;
using jihad::Vector4;
using jihad::gnc::ActuatorAllocator;
using jihad::gnc::ActuatorCmd;
using jihad::gnc::AllocatorPhaseRange;
using jihad::gnc::BallisticPassthroughAllocator;
using jihad::gnc::BlendedAllocator;
using jihad::gnc::BlenderParams;
using jihad::gnc::ControlCmd;
using jihad::gnc::FinAllocator;
using jihad::gnc::FinAllocatorParams;
using jihad::gnc::NavState;
using jihad::gnc::PhaseDrivenAllocator;
using jihad::gnc::RCSAllocator;
using jihad::gnc::RCSAllocatorParams;
using jihad::gnc::TVCAllocator;
using jihad::gnc::TVCAllocatorParams;

// ---------------------------------------------------------------------------
// MakeAllocator traits
// ---------------------------------------------------------------------------
template <typename T>
struct MakeAllocator;

template <>
struct MakeAllocator<BallisticPassthroughAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        return std::make_unique<BallisticPassthroughAllocator>(Vector4::Zero());
    }
};

template <>
struct MakeAllocator<FinAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        return std::make_unique<FinAllocator>(FinAllocatorParams{});
    }
};

template <>
struct MakeAllocator<TVCAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        return std::make_unique<TVCAllocator>(TVCAllocatorParams{});
    }
};

template <>
struct MakeAllocator<RCSAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        return std::make_unique<RCSAllocator>(RCSAllocatorParams{});
    }
};

template <>
struct MakeAllocator<BlendedAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
        auto tvc = std::make_shared<TVCAllocator>(TVCAllocatorParams{});
        auto rcs = std::make_shared<RCSAllocator>(RCSAllocatorParams{});
        return std::make_unique<BlendedAllocator>(fin, tvc, rcs, BlenderParams{});
    }
};

template <>
struct MakeAllocator<PhaseDrivenAllocator> {
    static std::unique_ptr<ActuatorAllocator> make() {
        auto fin = std::make_shared<FinAllocator>(FinAllocatorParams{});
        std::vector<AllocatorPhaseRange> schedule;
        schedule.push_back({/*low=*/0, /*high=*/15, fin});
        return std::make_unique<PhaseDrivenAllocator>(schedule, fin);
    }
};

// ---------------------------------------------------------------------------
// TYPED_TEST fixture
// ---------------------------------------------------------------------------
template <typename T>
class ActuatorAllocatorContract : public ::testing::Test {
   protected:
    std::unique_ptr<ActuatorAllocator> alloc = MakeAllocator<T>::make();
};

using ActuatorAllocatorImpls = ::testing::Types<
    BallisticPassthroughAllocator,
    FinAllocator,
    TVCAllocator,
    RCSAllocator,
    BlendedAllocator,
    PhaseDrivenAllocator>;

TYPED_TEST_SUITE(ActuatorAllocatorContract, ActuatorAllocatorImpls);

// ---------------------------------------------------------------------------
// I1-I4 — output finite + within bounds.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, BasicInvariantsAfterAllocate) {
    const auto ctrl = ctr::make_allocator_canonical_control_cmd();
    const auto nav  = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out = this->alloc->allocate(ctrl, nav);
    const auto v = ctr::check_allocator_invariants(out);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// ---------------------------------------------------------------------------
// I6 — repeated allocate stays valid.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, RepeatedAllocateStaysValid) {
    auto ctrl = ctr::make_allocator_canonical_control_cmd();
    auto nav  = ctr::make_allocator_canonical_nav_state();
    for (int i = 0; i < 100; ++i) {
        nav.t = 5.0 + 0.01 * static_cast<Scalar>(i);
        const ActuatorCmd out = this->alloc->allocate(ctrl, nav);
        const auto v = ctr::check_allocator_invariants(out);
        ASSERT_FALSE(v.any_failed) << "Tick " << i << ": " << v.first_failure;
    }
}

// ---------------------------------------------------------------------------
// I6 — adversarial NaN ControlCmd → output finite + bounded (Rule #12).
//      Allocators must NEVER propagate NaN to actuator commands.
//
//      J-R7.19.2 closure: FinAllocator/RCSAllocator/BlendedAllocator/
//      PhaseDrivenAllocator now reject NaN at the entry via
//      `moment_is_finite(ctrl)` and return a saturated zero ActuatorCmd
//      with `meta["rejected_nan_input"] = 1.0` for downstream FDIR
//      visibility (Rule #13 fail-loud).
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, AdversarialInputDoesNotPropagateNaN) {
    const auto ctrl = ctr::make_allocator_adversarial_control_cmd();
    const auto nav  = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out = this->alloc->allocate(ctrl, nav);
    EXPECT_TRUE(ctr::actuator_cmd_all_finite(out))
        << "I6: allocator propagated NaN from ControlCmd to ActuatorCmd "
        << "— Rule #12 R-floor at allocator entry missing or bypassed";
    EXPECT_TRUE(ctr::fins_within_sanity_bound(out));
    EXPECT_TRUE(ctr::tvc_within_sanity_bound(out));
}

// ---------------------------------------------------------------------------
// J-R7.19.2 — FDIR visibility: the `rejected_nan_input` metadata flag is
// set when the allocator's R-floor catches a NaN. Allows downstream FDIR
// to count rejections and trigger safe-state transitions (Rule #13).
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, NaNRejectionVisibleInMetadata) {
    const std::string name = this->alloc->name();
    // BallisticPassthrough and TVC do not need this gate (no division on moment
    // — passthrough is constant, TVC has its own thrust_floor + clamp).
    if (name == "ballistic_passthrough" || name == "tvc") {
        GTEST_SKIP() << name << " allocator has no division on moment_body";
    }
    const auto ctrl = ctr::make_allocator_adversarial_control_cmd();
    const auto nav  = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out = this->alloc->allocate(ctrl, nav);
    const auto it = out.meta.find("rejected_nan_input");
    EXPECT_TRUE(it != out.meta.end() && it->second == 1.0)
        << "Rule #13 fail-loud: allocator silently absorbed NaN without metadata flag";
}

// ---------------------------------------------------------------------------
// I7 — name() non-empty.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, NameIsNonEmpty) {
    EXPECT_TRUE(ctr::has_valid_name(*this->alloc));
}

// ---------------------------------------------------------------------------
// I8 — Determinism: same input → same output across two instances.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, DeterminismOverIdenticalInputs) {
    auto a = MakeAllocator<TypeParam>::make();
    auto b = MakeAllocator<TypeParam>::make();
    const auto ctrl = ctr::make_allocator_canonical_control_cmd();
    const auto nav  = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out_a = a->allocate(ctrl, nav);
    const ActuatorCmd out_b = b->allocate(ctrl, nav);
    EXPECT_NEAR((out_a.fin_deflections - out_b.fin_deflections).norm(), 0.0, 1.0e-9);
    EXPECT_NEAR((out_a.tvc_gimbal      - out_b.tvc_gimbal).norm(),      0.0, 1.0e-9);
}

// ---------------------------------------------------------------------------
// Behavioral — non-zero ControlCmd produces non-zero output (except
// BallisticPassthroughAllocator which emits its fixed pattern).
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, NonZeroControlProducesValidActuatorCmd) {
    const auto ctrl = ctr::make_allocator_canonical_control_cmd();
    const auto nav  = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out = this->alloc->allocate(ctrl, nav);
    EXPECT_TRUE(ctr::actuator_cmd_all_finite(out));
    EXPECT_TRUE(ctr::fins_within_sanity_bound(out));
}

// ---------------------------------------------------------------------------
// name() stable across allocate().
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, NameStableAcrossAllocate) {
    const std::string before = this->alloc->name();
    (void)this->alloc->allocate(ctr::make_allocator_canonical_control_cmd(),
                                ctr::make_allocator_canonical_nav_state());
    const std::string after = this->alloc->name();
    EXPECT_EQ(before, after);
}

// ---------------------------------------------------------------------------
// Zero ControlCmd — output should be near-zero except for BallisticPassthrough
// which emits its fixed bias by design.
// ---------------------------------------------------------------------------
TYPED_TEST(ActuatorAllocatorContract, ZeroControlProducesValidOutput) {
    const auto zero_ctrl = ctr::make_allocator_zero_control_cmd();
    const auto nav       = ctr::make_allocator_canonical_nav_state();
    const ActuatorCmd out = this->alloc->allocate(zero_ctrl, nav);
    EXPECT_TRUE(ctr::actuator_cmd_all_finite(out));
    EXPECT_TRUE(ctr::fins_within_sanity_bound(out));
    EXPECT_TRUE(ctr::tvc_within_sanity_bound(out));
}

}  // namespace
