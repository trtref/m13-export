/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-PER-001, SR-PER-005
// test_guidance_law_contract.cpp
//
// J-R7.18.3 — Liskov contract tests for all GuidanceLaw implementations
// (Rule #30).  TYPED_TEST_SUITE applies invariants from
// `guidance_law_contract.hpp` to 15 derived classes:
//
//   - PassthroughGuidance
//   - BallisticGuidance
//   - PitchProgramGuidance
//   - Waypoint3DGuidance
//   - ProportionalNavigationGuidance
//   - AugmentedPnGuidance
//   - IgcGuidance
//   - ClosGuidance
//   - ImpactAngleGuidance
//   - SlidingModeGuidance
//   - BangBangGuidance
//   - PurePursuitGuidance
//   - OptimalPnGuidance
//   - GlideGuidance (J-AIR.2.1, air-launch equilibrium glide)
//   - CruiseGuidance (J-AIR.3.1, level / altitude-hold cruise)
//   - GuidanceProgramGuidance (authored segment sequencer)
//
//   - PhaseDrivenGuidance (composite: schedule + fallback, J-R7.18.3-FU)

#include <gtest/gtest.h>

#include "jihad/gnc/contracts/guidance_law_contract.hpp"
#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/sim/legacy_raj_mflag1_replay.hpp"

#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

namespace ctr = jihad::gnc::contracts;
using jihad::Scalar;
using jihad::gnc::StoredVec3;
using jihad::gnc::AugmentedPnGuidance;
using jihad::gnc::BallisticGuidance;
using jihad::gnc::BangBangGuidance;
using jihad::gnc::ClosGuidance;
using jihad::gnc::CruiseConfig;
using jihad::gnc::CruiseGuidance;
using jihad::gnc::BoostAltHoldGuidance;
using jihad::gnc::BoostAltHoldConfig;
using jihad::gnc::GlideConfig;
using jihad::gnc::GlideGuidance;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::GuidanceGuard;
using jihad::gnc::GuidanceLaw;
using jihad::gnc::GuidanceProgramGuidance;
using jihad::gnc::IgcGuidance;
using jihad::gnc::ImpactAngleGuidance;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::OptimalPnGuidance;
using jihad::gnc::PassthroughGuidance;
using jihad::gnc::PhaseDrivenGuidance;
using jihad::gnc::PhaseRange;
using jihad::gnc::PitchProgramGuidance;
using jihad::gnc::PnBiasedGuidance;
using jihad::gnc::ProportionalNavigationGuidance;
using jihad::gnc::PurePursuitGuidance;
using jihad::gnc::SlidingModeGuidance;
using jihad::gnc::TargetState;
using jihad::gnc::Waypoint3DGuidance;
using jihad::sim::LegacyRajMFlag1Guidance;

// ---------------------------------------------------------------------------
// MakeGuidance traits
// ---------------------------------------------------------------------------
template <typename T>
struct MakeGuidance;

template <>
struct MakeGuidance<PassthroughGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<PassthroughGuidance>();
    }
};
template <>
struct MakeGuidance<BallisticGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<BallisticGuidance>();
    }
};
template <>
struct MakeGuidance<PitchProgramGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        jihad::gnc::PitchProgramConfig cfg;
        cfg.launch_flight_path_angle_deg = 80.0;  // gravity-turn seed (Zarchan Ch.12)
        return std::make_unique<PitchProgramGuidance>(cfg);
    }
};
template <>
struct MakeGuidance<Waypoint3DGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<Waypoint3DGuidance>();
    }
};
template <>
struct MakeGuidance<ProportionalNavigationGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<ProportionalNavigationGuidance>();
    }
};
template <>
struct MakeGuidance<AugmentedPnGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<AugmentedPnGuidance>();
    }
};
template <>
struct MakeGuidance<IgcGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<IgcGuidance>();
    }
};
template <>
struct MakeGuidance<ClosGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<ClosGuidance>();
    }
};
template <>
struct MakeGuidance<ImpactAngleGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<ImpactAngleGuidance>();
    }
};
template <>
struct MakeGuidance<SlidingModeGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<SlidingModeGuidance>();
    }
};
template <>
struct MakeGuidance<BangBangGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<BangBangGuidance>();
    }
};
template <>
struct MakeGuidance<PurePursuitGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<PurePursuitGuidance>();
    }
};
template <>
struct MakeGuidance<OptimalPnGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<OptimalPnGuidance>();
    }
};
template <>
struct MakeGuidance<GlideGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        // Default GlideConfig: L/D=3.0 (tactical HGV envelope), α_trim=4°,
        // matches J-AIR.2.1 factory defaults so the contract probe exercises
        // the same code path the run pipeline takes (Rule #14).
        return std::make_unique<GlideGuidance>(GlideConfig{});
    }
};
template <>
struct MakeGuidance<CruiseGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        // Default CruiseConfig: capture-on-first-call altitude hold,
        // α_trim=3°. Mirrors the J-AIR.3.1 factory defaults so the contract
        // exercises the production code path (Rule #14).
        return std::make_unique<CruiseGuidance>(CruiseConfig{});
    }
};
template <>
struct MakeGuidance<BoostAltHoldGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        // Default BoostAltHoldConfig: capture-on-first-call hold altitude,
        // M130 reference coefficients (J-M130-FIX2 factory defaults).
        return std::make_unique<BoostAltHoldGuidance>(BoostAltHoldConfig{});
    }
};
template <>
struct MakeGuidance<PnBiasedGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        return std::make_unique<PnBiasedGuidance>();
    }
};
template <>
struct MakeGuidance<PhaseDrivenGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        // Composite: BallisticGuidance for boost phases (1-3), PN for
        // intercept phases (4-11), with Passthrough as fallback for the
        // remaining phases (standby / coast / recovery).
        auto ballistic = std::make_shared<BallisticGuidance>();
        auto pn        = std::make_shared<ProportionalNavigationGuidance>();
        auto pass      = std::make_shared<PassthroughGuidance>();
        std::vector<PhaseRange> schedule;
        schedule.push_back({/*low=*/1, /*high=*/3,  ballistic});
        schedule.push_back({/*low=*/4, /*high=*/11, pn});
        return std::make_unique<PhaseDrivenGuidance>(schedule, pass);
    }
};

template <>
struct MakeGuidance<GuidanceProgramGuidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        auto program = std::make_unique<GuidanceProgramGuidance>();
        const bool added = program->add_segment(
            GuidanceGuard::TimeSinceStart, /*guard_value=*/60.0,
            std::make_shared<BallisticGuidance>());
        if (!added) {
            throw std::logic_error(
                "contract fixture could not build GuidanceProgramGuidance");
        }
        return program;
    }
};

template <>
struct MakeGuidance<LegacyRajMFlag1Guidance> {
    static std::unique_ptr<GuidanceLaw> make() {
        jihad::sim::LegacyRajMFlag1GuidanceConfig config;
        config.replay.launch_pitch_deg = 60.0;
        config.replay.pitch_schedule = {
            {1.0, 0.0},
            {10.0, -9.0},
            {45.0, -20.0},
        };
        return std::make_unique<LegacyRajMFlag1Guidance>(std::move(config));
    }
};

// ---------------------------------------------------------------------------
// TYPED_TEST fixture
// ---------------------------------------------------------------------------
template <typename T>
class GuidanceLawContract : public ::testing::Test {
   protected:
    std::unique_ptr<GuidanceLaw> law = MakeGuidance<T>::make();
};

using GuidanceLawImpls = ::testing::Types<
    PassthroughGuidance,
    BallisticGuidance,
    PitchProgramGuidance,
    Waypoint3DGuidance,
    ProportionalNavigationGuidance,
    AugmentedPnGuidance,
    PhaseDrivenGuidance,
    IgcGuidance,
    ClosGuidance,
    ImpactAngleGuidance,
    SlidingModeGuidance,
    BangBangGuidance,
    PurePursuitGuidance,
    OptimalPnGuidance,
    GlideGuidance,
    CruiseGuidance,
    BoostAltHoldGuidance,
    PnBiasedGuidance,
    GuidanceProgramGuidance,
    LegacyRajMFlag1Guidance>;

TYPED_TEST_SUITE(GuidanceLawContract, GuidanceLawImpls);

// ---------------------------------------------------------------------------
// I1-I6 — output finite + within bounds + mode valid.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, BasicInvariantsAfterCompute) {
    const auto nav    = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_canonical_target());
    const GuidanceCmd out = this->law->compute(nav, target, nav.flight_phase);
    const auto v = ctr::check_guidance_invariants(out);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// The declared output contract is executable truth, not UI-only metadata.
// Every concrete law must expose a valid contract and every populated command
// channel must survive canonicalization only when that contract authorizes it.
TYPED_TEST(GuidanceLawContract, OutputContractCanonicalizesRuntimeCommand) {
    const auto static_contract = this->law->execution_contract();
    EXPECT_TRUE(jihad::gnc::guidance_output_contract_is_valid(
        static_contract.output_domain, static_contract.output_composition,
        static_contract.preferred_output_domain));

    const auto nav = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_canonical_target());
    const GuidanceCmd raw =
        this->law->compute(nav, target, nav.flight_phase);
    const auto active_domains = this->law->active_output_domain();
    const auto active_composition = this->law->active_output_composition();
    const auto active_preferred = this->law->active_preferred_output_domain();
    EXPECT_TRUE(jihad::gnc::guidance_output_contract_is_valid(
        active_domains, active_composition, active_preferred));
    // Pass composition explicitly: a multi-domain mask alone cannot distinguish
    // equivalent alternatives from a compound command whose channels are all
    // mandatory.
    EXPECT_NO_THROW((void)jihad::gnc::canonicalize_guidance_command(
        raw, active_domains, active_composition));
}

// ---------------------------------------------------------------------------
// I6 — repeated compute() does not drift.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, RepeatedComputeStaysValid) {
    auto nav    = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_canonical_target());
    for (int i = 0; i < 100; ++i) {
        nav.t = 5.0 + 0.01 * static_cast<Scalar>(i);
        const GuidanceCmd out = this->law->compute(nav, target, nav.flight_phase);
        const auto v = ctr::check_guidance_invariants(out);
        ASSERT_FALSE(v.any_failed) << "Tick " << i << ": " << v.first_failure;
    }
}

// ---------------------------------------------------------------------------
// I9 — no target + needed → returns Standby/Coast OR valid mode (still
//      satisfies invariants).
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, MissingTargetDoesNotPoison) {
    const auto nav = ctr::make_guidance_canonical_nav_state();
    const std::optional<TargetState> no_target = std::nullopt;
    const GuidanceCmd out = this->law->compute(nav, no_target, nav.flight_phase);
    const auto v = ctr::check_guidance_invariants(out);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// ---------------------------------------------------------------------------
// I10 — adversarial input (NaN in nav) → output still satisfies I1-I6.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, AdversarialInputDoesNotProduceNaN) {
    const auto adv_nav = ctr::make_guidance_adversarial_nav_state();
    const auto target  = std::make_optional(ctr::make_guidance_canonical_target());
    const GuidanceCmd out = this->law->compute(adv_nav, target, adv_nav.flight_phase);
    // Invariants on populated fields must still hold (Rule #12).
    EXPECT_TRUE(ctr::guidance_cmd_all_valid(out))
        << "I10: adversarial nav produced invalid GuidanceCmd field";
    EXPECT_TRUE(ctr::mode_is_valid(out)) << "I10: invalid MissionMode under adversarial input";
}

// ---------------------------------------------------------------------------
// I11 — name() non-empty.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, NameIsNonEmpty) {
    EXPECT_TRUE(ctr::has_valid_name(*this->law))
        << "I11: law.name() returned nullptr or empty";
}

// ---------------------------------------------------------------------------
// I12 — Determinism: same input → same output across two fresh instances.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, DeterminismOverIdenticalInputs) {
    auto a = MakeGuidance<TypeParam>::make();
    auto b = MakeGuidance<TypeParam>::make();
    const auto nav    = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_canonical_target());
    const GuidanceCmd out_a = a->compute(nav, target, nav.flight_phase);
    const GuidanceCmd out_b = b->compute(nav, target, nav.flight_phase);
    EXPECT_EQ(out_a.mode, out_b.mode) << "I12: mode mismatch between identical instances";
    if (out_a.has_accel_cmd && out_b.has_accel_cmd) {
        EXPECT_NEAR((out_a.accel_cmd_ned - out_b.accel_cmd_ned).norm(), 0.0, 1.0e-9);
    }
    if (out_a.has_quat_cmd && out_b.has_quat_cmd) {
        EXPECT_NEAR((out_a.quat_cmd - out_b.quat_cmd).norm(), 0.0, 1.0e-9);
    }
}

// ---------------------------------------------------------------------------
// I7 — reset() does not crash.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, ResetDoesNotCrash) {
    const auto nav    = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_canonical_target());
    (void)this->law->compute(nav, target, nav.flight_phase);
    EXPECT_NO_THROW(this->law->reset());
    // After reset, the next compute() must still satisfy invariants.
    const GuidanceCmd out = this->law->compute(nav, target, nav.flight_phase);
    const auto v = ctr::check_guidance_invariants(out);
    EXPECT_FALSE(v.any_failed) << "Post-reset: " << v.first_failure;
}

// ---------------------------------------------------------------------------
// Moving target handling (Rule #18 — physics-architecture coupling).
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, MovingTargetDoesNotBreakInvariants) {
    const auto nav    = ctr::make_guidance_canonical_nav_state();
    const auto target = std::make_optional(ctr::make_guidance_moving_target());
    const GuidanceCmd out = this->law->compute(nav, target, nav.flight_phase);
    EXPECT_TRUE(ctr::guidance_cmd_all_valid(out));
    EXPECT_TRUE(ctr::mode_is_valid(out));
}

// ---------------------------------------------------------------------------
// I13 (Rule #16 + Zarchan Ch.2): moving-target time-consistency.
//
// A law that consumes the target must use its position ADVANCED to the current
// sim time, not the launch snapshot — otherwise the relative range R and
// relative velocity V_rel describe different instants, corrupting the LOS rate,
// closing velocity, and ZEM for a moving target.
//
// Verified by time-translation invariance: the command for a moving target at
// launch position P0 evaluated at sim-time T must equal the command for a
// stationary target placed at the advanced position P0 + V·T, evaluated at the
// SAME sim-time T (both resolve to the same current (pos, vel)). Laws whose
// command is target-independent (Passthrough / Ballistic / PitchProgram at
// terminal phase) are detected and skipped.
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, MovingTargetTimeConsistency) {
    constexpr Scalar T = 3.0;
    const Scalar vx = 40.0, vy = -15.0, vz = 0.0;  // constant velocity (a = 0)

    auto nav = ctr::make_guidance_canonical_nav_state();
    nav.t = T;
    nav.flight_phase = 11;  // terminal — engage every homing law

    // Skip target-agnostic laws: command identical with vs without a target.
    {
        auto probe = MakeGuidance<TypeParam>::make();
        const auto with = probe->compute(
            nav, std::make_optional(ctr::make_guidance_canonical_target()),
            nav.flight_phase);
        probe->reset();
        const auto without =
            probe->compute(nav, std::optional<TargetState>{}, nav.flight_phase);
        const bool same_accel =
            with.has_accel_cmd == without.has_accel_cmd &&
            (!with.has_accel_cmd ||
             (with.accel_cmd_ned - without.accel_cmd_ned).norm() < 1e-12);
        const bool same_quat =
            with.has_quat_cmd == without.has_quat_cmd &&
            (!with.has_quat_cmd ||
             (with.quat_cmd - without.quat_cmd).norm() < 1e-12);
        if (same_accel && same_quat) {
            GTEST_SKIP() << "target-agnostic law — advancement not applicable";
        }
    }

    // Moving target at the launch position — advances internally to time T.
    TargetState launch;
    launch.pos_ned_launch = StoredVec3(8000.0, 500.0, -1000.0);
    launch.has_pos_ned_launch = true;
    launch.vel_ned = StoredVec3(vx, vy, vz);
    launch.moving = true;

    // Equivalent stationary target pre-advanced to T (resolver gate off → the
    // law receives exactly the same current (pos, vel) as the moving case).
    TargetState advanced = launch;
    advanced.pos_ned_launch =
        StoredVec3(8000.0 + vx * T, 500.0 + vy * T, -1000.0 + vz * T);
    advanced.moving = false;

    auto a = MakeGuidance<TypeParam>::make();
    const GuidanceCmd cmd_a =
        a->compute(nav, std::make_optional(launch), nav.flight_phase);
    auto b = MakeGuidance<TypeParam>::make();
    const GuidanceCmd cmd_b =
        b->compute(nav, std::make_optional(advanced), nav.flight_phase);

    EXPECT_EQ(cmd_a.has_accel_cmd, cmd_b.has_accel_cmd)
        << "I13: law ignores target time-advancement (Rule #16 moving-target gap)";
    if (cmd_a.has_accel_cmd && cmd_b.has_accel_cmd) {
        EXPECT_NEAR((cmd_a.accel_cmd_ned - cmd_b.accel_cmd_ned).norm(), 0.0, 1e-9)
            << "I13: command differs between an advanced moving target and a "
               "pre-advanced stationary target — target not resolved to sim time";
    }
}

// ---------------------------------------------------------------------------
// name() stable across compute().
// ---------------------------------------------------------------------------
TYPED_TEST(GuidanceLawContract, NameStableAcrossCompute) {
    const std::string before = this->law->name();
    (void)this->law->compute(ctr::make_guidance_canonical_nav_state(),
                              std::make_optional(ctr::make_guidance_canonical_target()),
                              /*phase=*/4);
    const std::string after = this->law->name();
    EXPECT_EQ(before, after);
}

}  // namespace
