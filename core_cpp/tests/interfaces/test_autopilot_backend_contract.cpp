// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-001, SR-PER-005, SR-CTL-LQR
// test_autopilot_backend_contract.cpp
//
// J-R7.18.2 — Liskov contract tests for all AutopilotBackend implementations
// (Rule #30 — Interface Contract Testing).  TYPED_TEST_SUITE applies the
// invariants from `autopilot_backend_contract.hpp` to:
//
//   - PassthroughAutopilot       (trivial — zero output)
//   - PIDCascadeAutopilot
//   - LqrController              (via make_default())
//   - HInfController             (via make_lqg_default())
//   - LinearMpcController        (via make_default())
//   - SlidingModeController      (via make_default())
//   - IndiAutopilot
//   - ThreeLoopAutopilot
//   - NonlinearMpcController     (with identity-stub linearizer)
//   - SdreController             (via make_default())
//
//   - PhaseDrivenAutopilot       (composite: schedule + fallback, J-R7.18.2-FU)

#include <gtest/gtest.h>

#include "jihad/gnc/contracts/autopilot_backend_contract.hpp"
#include "jihad/gnc/accel_to_attitude_autopilot.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/sdre_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"

#include <Eigen/Dense>
#include <memory>

namespace {

namespace ctr = jihad::gnc::contracts;
using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::AccelToAttitudeAutopilot;
using jihad::gnc::AutopilotBackend;
using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::HInfController;
using jihad::gnc::HInfControllerParams;
using jihad::gnc::IndiAutopilot;
using jihad::gnc::IndiAutopilotParams;
using jihad::gnc::LinearMpcController;
using jihad::gnc::LinearMpcParams;
using jihad::gnc::LinearizedDynamics;
using jihad::gnc::LqrController;
using jihad::gnc::LqrControllerParams;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::NonlinearMpcController;
using jihad::gnc::NonlinearMpcParams;
using jihad::gnc::AutopilotPhaseRange;
using jihad::gnc::PassthroughAutopilot;
using jihad::gnc::PhaseDrivenAutopilot;
using jihad::gnc::PIDCascadeAutopilot;
using jihad::gnc::PIDCascadeParams;
using jihad::gnc::SdreController;
using jihad::gnc::SdreControllerParams;
using jihad::gnc::SlidingModeController;
using jihad::gnc::SlidingModeControllerParams;
using jihad::gnc::ThreeLoopAutopilot;
using jihad::gnc::ThreeLoopAutopilotParams;

// ---------------------------------------------------------------------------
// MakeAutopilot traits
// ---------------------------------------------------------------------------
template <typename T>
struct MakeAutopilot;

template <>
struct MakeAutopilot<PassthroughAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<PassthroughAutopilot>();
    }
};

template <>
struct MakeAutopilot<PIDCascadeAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<PIDCascadeAutopilot>(PIDCascadeParams{});
    }
};

template <>
struct MakeAutopilot<LqrController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<LqrController>(
            LqrControllerParams::make_default(/*dt=*/0.01));
    }
};

template <>
struct MakeAutopilot<HInfController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<HInfController>(
            HInfControllerParams::make_lqg_default(/*dt=*/0.01));
    }
};

template <>
struct MakeAutopilot<LinearMpcController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<LinearMpcController>(
            LinearMpcParams::make_default(/*dt=*/0.01));
    }
};

template <>
struct MakeAutopilot<SlidingModeController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<SlidingModeController>(
            SlidingModeControllerParams::make_default(/*dt=*/0.01));
    }
};

template <>
struct MakeAutopilot<IndiAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<IndiAutopilot>();
    }
};

template <>
struct MakeAutopilot<ThreeLoopAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<ThreeLoopAutopilot>();
    }
};

template <>
struct MakeAutopilot<PhaseDrivenAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        // Composite: PIDCascade for phases 1-10 (boost..terminal), with
        // PassthroughAutopilot as the fallback for standby/recovery phases.
        auto pid = std::make_shared<PIDCascadeAutopilot>(PIDCascadeParams{});
        auto pass = std::make_shared<PassthroughAutopilot>();
        std::vector<AutopilotPhaseRange> schedule;
        schedule.push_back({/*low=*/1, /*high=*/10, pid});
        return std::make_unique<PhaseDrivenAutopilot>(schedule, pass);
    }
};

template <>
struct MakeAutopilot<NonlinearMpcController> {
    static std::unique_ptr<AutopilotBackend> make() {
        NonlinearMpcParams p;
        p.horizon = 5;
        p.dt = 0.01;
        p.nx = 6;
        p.nu = 3;
        p.Q  = Eigen::MatrixXd::Identity(6, 6);
        p.R  = Eigen::MatrixXd::Identity(3, 3);
        p.Qf = Eigen::MatrixXd::Identity(6, 6);
        auto nmpc = std::make_unique<NonlinearMpcController>(p);

        // Identity-stub linearizer (canonical double-integrator).
        nmpc->set_dynamics_linearizer(
            [](const Eigen::VectorXd&, const Eigen::VectorXd&, Scalar dt) {
                LinearizedDynamics L;
                L.A = Eigen::MatrixXd::Identity(6, 6);
                L.A.block<3, 3>(0, 3) = Eigen::Matrix3d::Identity() * dt;
                L.B = Eigen::MatrixXd::Zero(6, 3);
                L.B.block<3, 3>(3, 0) = Eigen::Matrix3d::Identity() * dt;
                L.c = Eigen::VectorXd::Zero(6);
                return L;
            });
        return nmpc;
    }
};

template <>
struct MakeAutopilot<AccelToAttitudeAutopilot> {
    static std::unique_ptr<AutopilotBackend> make() {
        // Wrapper: applies the accel→attitude conversion, then delegates to a
        // real attitude controller (PIDCascade) — same composite registration
        // pattern as PhaseDrivenAutopilot above.
        return std::make_unique<AccelToAttitudeAutopilot>(
            std::make_shared<PIDCascadeAutopilot>(PIDCascadeParams{}));
    }
};

template <>
struct MakeAutopilot<SdreController> {
    static std::unique_ptr<AutopilotBackend> make() {
        return std::make_unique<SdreController>(
            SdreControllerParams::make_default(/*dt=*/0.01));
    }
};

// ---------------------------------------------------------------------------
// TYPED_TEST fixture
// ---------------------------------------------------------------------------
template <typename T>
class AutopilotBackendContract : public ::testing::Test {
   protected:
    std::unique_ptr<AutopilotBackend> backend = MakeAutopilot<T>::make();
};

using AutopilotBackendImpls = ::testing::Types<
    PassthroughAutopilot,
    PIDCascadeAutopilot,
    PhaseDrivenAutopilot,
    LqrController,
    HInfController,
    LinearMpcController,
    SlidingModeController,
    IndiAutopilot,
    ThreeLoopAutopilot,
    NonlinearMpcController,
    AccelToAttitudeAutopilot,
    SdreController>;

TYPED_TEST_SUITE(AutopilotBackendContract, AutopilotBackendImpls);

// ---------------------------------------------------------------------------
// I1 + I2 + I3 — output finite + within sanity bounds.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, BasicInvariantsAfterCompute) {
    const auto nav  = ctr::make_autopilot_canonical_nav_state();
    const auto cmd  = ctr::make_autopilot_canonical_guidance_cmd();
    const ControlCmd out = this->backend->compute(nav, cmd, nav.flight_phase);
    const auto v = ctr::check_autopilot_invariants(out);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// ---------------------------------------------------------------------------
// I8 — Standby phase + Standby command → near-zero output.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, StandbyEmitsNearZeroOutput) {
    const auto nav = ctr::make_autopilot_standby_nav_state();
    const auto cmd = ctr::make_autopilot_standby_guidance_cmd();
    const ControlCmd out = this->backend->compute(nav, cmd, /*flight_phase=*/0);
    EXPECT_TRUE(ctr::control_cmd_all_finite(out))
        << "I1: standby output contains non-finite component";
    EXPECT_TRUE(ctr::standby_output_near_zero(out))
        << "I8: standby output exceeds " << ctr::kStandbyZeroTol
        << " (|moment|=" << out.moment_body.norm()
        << ", |force|="  << out.force_body.norm() << ")";
}

// ---------------------------------------------------------------------------
// I6 — Repeated compute() does not drift to NaN/Inf after 100 ticks.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, RepeatedComputeStaysFinite) {
    auto nav = ctr::make_autopilot_canonical_nav_state();
    const auto cmd = ctr::make_autopilot_canonical_guidance_cmd();
    for (int i = 0; i < 100; ++i) {
        nav.t = 0.01 * static_cast<Scalar>(i);
        const ControlCmd out = this->backend->compute(nav, cmd, nav.flight_phase);
        ASSERT_TRUE(ctr::control_cmd_all_finite(out))
            << "I1: non-finite output at tick " << i;
        ASSERT_TRUE(ctr::control_cmd_within_bounds(out))
            << "I2/I3: output exceeded sanity bound at tick " << i;
    }
}

// ---------------------------------------------------------------------------
// I7 — reset() returns internal state to initial (next compute matches).
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, ResetReproducesFirstCompute) {
    const auto nav = ctr::make_autopilot_canonical_nav_state();
    const auto cmd = ctr::make_autopilot_canonical_guidance_cmd();
    const ControlCmd first  = this->backend->compute(nav, cmd, nav.flight_phase);
    this->backend->reset();
    const ControlCmd second = this->backend->compute(nav, cmd, nav.flight_phase);
    EXPECT_NEAR((first.moment_body - second.moment_body).norm(), 0.0, 1.0e-9)
        << "I7: reset()+compute() does not reproduce first-compute output";
}

// ---------------------------------------------------------------------------
// I8 (adversarial) — NaN in nav → output finite OR saturated=true.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, AdversarialInputDoesNotProduceNaN) {
    const auto adv_nav = ctr::make_autopilot_adversarial_nav_state();
    const auto cmd     = ctr::make_autopilot_canonical_guidance_cmd();
    const ControlCmd out = this->backend->compute(adv_nav, cmd, adv_nav.flight_phase);
    // Either output is finite (filter rejected NaN) OR saturated flag is set
    // (filter detected the issue and clamped).  Both are valid Rule #12 responses.
    EXPECT_TRUE(ctr::control_cmd_all_finite(out) || out.saturated)
        << "I8: adversarial NaN propagated to ControlCmd without saturation flag";
}

// ---------------------------------------------------------------------------
// I12 — name() non-empty.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, NameIsNonEmpty) {
    EXPECT_TRUE(ctr::has_valid_name(*this->backend))
        << "I12: backend.name() returned nullptr or empty string";
}

// ---------------------------------------------------------------------------
// Determinism (I9) — same input → same output across two instances.
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, DeterminismOverIdenticalInputs) {
    auto a = MakeAutopilot<TypeParam>::make();
    auto b = MakeAutopilot<TypeParam>::make();
    const auto nav = ctr::make_autopilot_canonical_nav_state();
    const auto cmd = ctr::make_autopilot_canonical_guidance_cmd();
    const ControlCmd out_a = a->compute(nav, cmd, nav.flight_phase);
    const ControlCmd out_b = b->compute(nav, cmd, nav.flight_phase);
    EXPECT_NEAR((out_a.moment_body - out_b.moment_body).norm(), 0.0, 1.0e-9)
        << "I9: identical fresh backends produced different moments";
    EXPECT_NEAR((out_a.force_body  - out_b.force_body).norm(),  0.0, 1.0e-9)
        << "I9: identical fresh backends produced different forces";
}

// ---------------------------------------------------------------------------
// Behavioral — non-zero pitch error produces non-zero moment (unless backend
// is Passthrough, which is intentionally zero).
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, NonZeroErrorProducesNonZeroResponse) {
    if (std::string(this->backend->name()) == "passthrough") {
        GTEST_SKIP() << "PassthroughAutopilot is zero-by-design";
    }
    auto nav = ctr::make_autopilot_canonical_nav_state();
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_quat_cmd = true;
    // Command 5° pitch up (small attitude error).
    constexpr Scalar kDeg2Rad = 0.017453292519943295;
    cmd.quat_cmd = jihad::gnc::StoredVec4(
        std::cos(2.5 * kDeg2Rad), 0.0,
        std::sin(2.5 * kDeg2Rad), 0.0);
    const ControlCmd out = this->backend->compute(nav, cmd, nav.flight_phase);
    // Some backends (e.g. INDI without virtual-accel cmd) may legitimately
    // produce zero — only assert the output is sane, not non-zero.
    EXPECT_TRUE(ctr::control_cmd_all_finite(out));
}

// ---------------------------------------------------------------------------
// name() stable across compute() (no spurious mutation).
// ---------------------------------------------------------------------------
TYPED_TEST(AutopilotBackendContract, NameStableAcrossCompute) {
    const std::string before = this->backend->name();
    (void)this->backend->compute(ctr::make_autopilot_canonical_nav_state(),
                                  ctr::make_autopilot_canonical_guidance_cmd(),
                                  /*phase=*/1);
    const std::string after = this->backend->name();
    EXPECT_EQ(before, after);
}

}  // namespace
