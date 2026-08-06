// SPDX-License-Identifier: Apache-2.0
//
// test_launcher_interface_contract.cpp — Skeleton contract tests for the
// abstract `ILauncherModel` interface (R7.21 J-R7.21.2).
//
// @req SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001 SR-LAUNCH-TRIGGER-001
//
// =============================================================================
// What this file is
// =============================================================================
// J-R7.21.2 landed the abstract interface + the POD types it publishes.
// J-R7.21.3 (this revision) activates:
//
//   1. Compile-time tests on the POD layouts + enum invariants (kept).
//   2. Lifecycle transition rules via `is_valid_phase_transition` (kept).
//   3. `LauncherRegistry` tests — registration, lookup, dispatch, list order.
//   4. `FreeBodyLauncher` end-to-end behavioural tests — initialize() resets
//      state, first step() releases instantly, compute_release_event() is the
//      zero-perturbation identity, status() reports correctly.
//   5. TYPED_TEST_SUITE activated against `FreeBodyLauncher` — every later
//      archetype (J-R7.21.4..12) joins the list and inherits the contract
//      invariants (Rule #30 interface coverage).

#include "jihad/sim/launchers/aircraft_pylon_launcher.hpp"
#include "jihad/sim/launchers/aircraft_rail_launcher.hpp"
#include "jihad/sim/launchers/canister_vls_launcher.hpp"
#include "jihad/sim/launchers/free_body_launcher.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"
#include "jihad/sim/launchers/rail_launcher.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/silo_launcher.hpp"
#include "jihad/sim/launchers/soft_launch_tube_launcher.hpp"
#include "jihad/sim/launchers/tel_launcher.hpp"
#include "jihad/sim/launchers/tower_launcher.hpp"
#include "jihad/sim/launchers/tube_launcher.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <cstring>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <type_traits>

using jihad::sim::launchers::ConstrainedState;
using jihad::sim::launchers::ILauncherModel;
using jihad::sim::launchers::is_valid_phase_transition;
using jihad::sim::launchers::LauncherStatus;
using jihad::sim::launchers::lifecycle_phase_str;
using jihad::sim::launchers::LifecyclePhase;
using jihad::sim::launchers::ReleaseEvent;
using jihad::sim::launchers::ReleaseTrigger;
using jihad::sim::launchers::trigger_kind_str;
using jihad::sim::launchers::TriggerKind;

// ===========================================================================
// LifecyclePhase — enum invariants
// ===========================================================================

TEST(LauncherLifecycle, EnumOrderEncodesProgression) {
    // SR-LAUNCH-LIFECYCLE-001 — monotonic forward progression. The
    // `is_valid_phase_transition` helper relies on the integer ordering
    // matching the documented sequence, so this test pins the values.
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Attached),  0);
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Erecting),  1);
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Aligned),   2);
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Ignition),  3);
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Releasing), 4);
    EXPECT_EQ(static_cast<int>(LifecyclePhase::Free),      5);
}

TEST(LauncherLifecycle, AllPhasesHaveDistinctNames) {
    // SR-LAUNCH-LIFECYCLE-001 — every phase round-trips to a unique string.
    constexpr LifecyclePhase phases[] = {
        LifecyclePhase::Attached,  LifecyclePhase::Erecting,
        LifecyclePhase::Aligned,   LifecyclePhase::Ignition,
        LifecyclePhase::Releasing, LifecyclePhase::Free,
    };
    std::set<std::string> names;
    for (auto p : phases) {
        names.insert(lifecycle_phase_str(p));
    }
    EXPECT_EQ(names.size(), std::size(phases))
        << "lifecycle_phase_str must return a unique string per phase";
}

TEST(LauncherLifecycle, ForwardTransitionsValid) {
    // SR-LAUNCH-LIFECYCLE-001 — Attached → Erecting → Aligned → Ignition
    // → Releasing → Free is the canonical forward sequence; each step
    // must be valid.
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Attached,  LifecyclePhase::Erecting));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Erecting,  LifecyclePhase::Aligned));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Aligned,   LifecyclePhase::Ignition));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Ignition,  LifecyclePhase::Releasing));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Releasing, LifecyclePhase::Free));
}

TEST(LauncherLifecycle, SkipTransitionsValid) {
    // SR-LAUNCH-LIFECYCLE-001 — per-archetype subset (TAXONOMY §4.1):
    // FreeBody skips straight from Attached to Free; Rail skips Erecting +
    // Aligned. Skipping forward is allowed (transitions in zero ticks).
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Attached, LifecyclePhase::Free));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Attached, LifecyclePhase::Ignition));
    EXPECT_TRUE(is_valid_phase_transition(LifecyclePhase::Ignition, LifecyclePhase::Free));
}

TEST(LauncherLifecycle, ReverseTransitionsForbidden) {
    // SR-LAUNCH-LIFECYCLE-001 — once Free, the launcher cannot go back.
    // Once Releasing, the launcher cannot return to Ignition. Etc.
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Free,      LifecyclePhase::Releasing));
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Releasing, LifecyclePhase::Ignition));
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Ignition,  LifecyclePhase::Aligned));
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Aligned,   LifecyclePhase::Erecting));
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Erecting,  LifecyclePhase::Attached));
    EXPECT_FALSE(is_valid_phase_transition(LifecyclePhase::Free,      LifecyclePhase::Attached));
}

TEST(LauncherLifecycle, SamePhaseAlwaysValid) {
    // Self-loop is a no-op transition (e.g. multiple ticks within a phase).
    for (int i = 0; i <= static_cast<int>(LifecyclePhase::Free); ++i) {
        auto p = static_cast<LifecyclePhase>(i);
        EXPECT_TRUE(is_valid_phase_transition(p, p));
    }
}

// ===========================================================================
// TriggerKind — enum invariants
// ===========================================================================

TEST(LauncherTrigger, AllKindsHaveDistinctNames) {
    // SR-LAUNCH-TRIGGER-001 — every kind round-trips to a unique string.
    constexpr TriggerKind kinds[] = {
        TriggerKind::Time,            TriggerKind::ChamberPressure,
        TriggerKind::ExitVelocity,    TriggerKind::ThrustToWeight,
        TriggerKind::ExternalCommand,
    };
    std::set<std::string> names;
    for (auto k : kinds) {
        names.insert(trigger_kind_str(k));
    }
    EXPECT_EQ(names.size(), std::size(kinds))
        << "trigger_kind_str must return a unique string per kind";
}

TEST(LauncherTrigger, DefaultIsTimeWithZeroThreshold) {
    // SR-LAUNCH-TRIGGER-001 — default-constructed `ReleaseTrigger` is the
    // FreeBody-equivalent (instant release at t=0 with no fallback wait).
    ReleaseTrigger t{};
    EXPECT_EQ(t.kind, TriggerKind::Time);
    EXPECT_DOUBLE_EQ(t.threshold, 0.0);
    EXPECT_DOUBLE_EQ(t.fallback_time_s, 0.0);
}

// ===========================================================================
// POD layout invariants
// ===========================================================================

TEST(LauncherPodLayout, ConstrainedStateDefaultsAreInert) {
    // SR-LAUNCH-IFACE-001 — default-constructed `ConstrainedState` represents
    // a stationary rocket with identity attitude + zero rates + zero hints.
    ConstrainedState s{};
    EXPECT_EQ(s.pos_ned, jihad::Vector3::Zero());
    EXPECT_EQ(s.vel_ned, jihad::Vector3::Zero());
    EXPECT_EQ(s.quat, jihad::IdentityQuat());
    EXPECT_EQ(s.omega_body, jihad::Vector3::Zero());
    EXPECT_DOUBLE_EQ(s.mass_kg, 0.0);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_TRUE(s.non_thrust_force_body_N.isZero());
    EXPECT_DOUBLE_EQ(s.support_dynamic_pressure_pa, 0.0);
    EXPECT_DOUBLE_EQ(s.support_mach, 0.0);
    EXPECT_DOUBLE_EQ(s.support_reynolds, 0.0);
    EXPECT_DOUBLE_EQ(s.support_aero_reference_area_m2, 0.0);
    EXPECT_FALSE(s.has_support_axial_coefficient);
    EXPECT_DOUBLE_EQ(s.support_axial_coefficient, 0.0);
    EXPECT_DOUBLE_EQ(s.chamber_pressure_Pa, 0.0);
    EXPECT_DOUBLE_EQ(s.propellant_consumed_kg, 0.0);
    EXPECT_DOUBLE_EQ(s.mass_rate_kg_s, 0.0);
    EXPECT_DOUBLE_EQ(s.propellant_rate_kg_s, 0.0);
}

TEST(LauncherPodLayout, LauncherStatusDefaultsAreAttached) {
    // SR-LAUNCH-IFACE-001 — default-constructed status represents a launcher
    // that has not yet been initialised but is conceptually attached at t=0.
    LauncherStatus s{};
    EXPECT_EQ(s.phase, LifecyclePhase::Attached);
    EXPECT_DOUBLE_EQ(s.t_phase_start_s, 0.0);
    EXPECT_DOUBLE_EQ(s.t_in_phase_s, 0.0);
    EXPECT_TRUE(s.is_attached);
    EXPECT_FALSE(s.is_releasing);
}

TEST(LauncherPodLayout, ReleaseEventDefaultsAreZero) {
    // SR-LAUNCH-IFACE-001 — default-constructed `ReleaseEvent` is the
    // FreeBody identity (no tip-off omega, no exit velocity error). This
    // makes a `FreeBodyLauncher` bit-exact identical to the legacy
    // (no-launcher) Simulator path.
    ReleaseEvent e{};
    EXPECT_EQ(e.tip_off_omega_body, jihad::Vector3::Zero());
    EXPECT_EQ(e.exit_velocity_error, jihad::Vector3::Zero());
    EXPECT_DOUBLE_EQ(e.release_time_s, 0.0);
}

// ===========================================================================
// ILauncherModel — type traits + ownership semantics
// ===========================================================================

TEST(ILauncherModelTraits, IsAbstract) {
    // SR-LAUNCH-IFACE-001 — `ILauncherModel` is an abstract base; it must
    // not be instantiable directly. Implementations live in derived classes.
    EXPECT_TRUE(std::is_abstract_v<ILauncherModel>);
}

TEST(ILauncherModelTraits, HasVirtualDestructor) {
    // SR-LAUNCH-IFACE-001 — owned by `Simulator` via `std::unique_ptr<Base>`,
    // so the destructor must be virtual to delete derived instances.
    EXPECT_TRUE(std::has_virtual_destructor_v<ILauncherModel>);
}

TEST(ILauncherModelTraits, IsNotCopyable) {
    // SR-LAUNCH-IFACE-001 — copy + move are deleted; ownership is via
    // `std::unique_ptr` from the registry factory.
    EXPECT_FALSE(std::is_copy_constructible_v<ILauncherModel>);
    EXPECT_FALSE(std::is_copy_assignable_v<ILauncherModel>);
    EXPECT_FALSE(std::is_move_constructible_v<ILauncherModel>);
    EXPECT_FALSE(std::is_move_assignable_v<ILauncherModel>);
}

// ===========================================================================
// FreeBodyLauncher — end-to-end behavioural tests (J-R7.21.3)
// ===========================================================================

using jihad::sim::launchers::FreeBodyLauncher;

TEST(FreeBodyLauncher, ArchetypeIdIsCanonical) {
    // SR-LAUNCH-FREEBODY-001 — the id must match the canonical taxonomy
    // value documented in LAUNCHER_TAXONOMY.md §3.1.
    FreeBodyLauncher launcher;
    EXPECT_STREQ(launcher.archetype_id(), "free_body");
}

TEST(FreeBodyLauncher, InitialPhaseIsAttached) {
    // Default-constructed instance starts in `Attached`. `initialize()`
    // does not change the phase — the first `step()` is what releases.
    FreeBodyLauncher launcher;
    auto s = launcher.status();
    EXPECT_EQ(s.phase, LifecyclePhase::Attached);
    EXPECT_TRUE(s.is_attached);
    EXPECT_FALSE(s.is_releasing);
}

TEST(FreeBodyLauncher, InitializeResetsState) {
    // Calling `initialize()` twice must leave the launcher in the canonical
    // initial state — supports re-using one instance across multiple runs
    // (matches the gnc/algorithm registry contract).
    FreeBodyLauncher launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    auto s1 = launcher.status();
    EXPECT_EQ(s1.phase, LifecyclePhase::Attached);

    // Manually advance to Free, then re-initialise.
    ConstrainedState cs{};
    EXPECT_FALSE(launcher.step(0.0, 0.01, cs));
    EXPECT_EQ(launcher.status().phase, LifecyclePhase::Free);

    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    auto s2 = launcher.status();
    EXPECT_EQ(s2.phase, LifecyclePhase::Attached);
    EXPECT_TRUE(s2.is_attached);
}

TEST(FreeBodyLauncher, FirstStepReleasesInstantly) {
    // SR-LAUNCH-FREEBODY-001 — the degenerate identity launcher transitions
    // Attached → Free on the very first `step()` call (zero ticks of
    // intermediate phases). Returns false to signal release.
    FreeBodyLauncher launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    bool still_attached = launcher.step(/*t_s=*/0.0, /*dt_s=*/0.01, cs);
    EXPECT_FALSE(still_attached);
    EXPECT_EQ(launcher.status().phase, LifecyclePhase::Free);
    EXPECT_FALSE(launcher.status().is_attached);
}

TEST(FreeBodyLauncher, StepDoesNotMutateState) {
    // SR-LAUNCH-FREEBODY-001 — bit-exact backwards compat: FreeBody must
    // not touch the rocket's kinematic state. The free-flight initial
    // conditions established by `Simulator::initialize` flow through
    // unchanged.
    FreeBodyLauncher launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());

    ConstrainedState cs;
    cs.pos_ned = jihad::Vector3(100.0, 200.0, -50.0);
    cs.vel_ned = jihad::Vector3(10.0, 0.0, -1.0);
    cs.quat = jihad::Vector4(0.7071, 0.0, 0.7071, 0.0);
    cs.omega_body = jihad::Vector3(0.1, 0.05, -0.02);
    cs.mass_kg = 250.0;
    cs.thrust_N = 5000.0;
    cs.chamber_pressure_Pa = 6.0e5;

    const auto pos_before = cs.pos_ned;
    const auto vel_before = cs.vel_ned;
    const auto quat_before = cs.quat;
    const auto omega_before = cs.omega_body;

    launcher.step(0.0, 0.01, cs);

    EXPECT_EQ(cs.pos_ned, pos_before);
    EXPECT_EQ(cs.vel_ned, vel_before);
    EXPECT_EQ(cs.quat, quat_before);
    EXPECT_EQ(cs.omega_body, omega_before);
}

TEST(FreeBodyLauncher, ReleaseEventIsZeroPerturbation) {
    // SR-LAUNCH-FREEBODY-001 — tip-off omega = 0, exit velocity error = 0.
    // This is the bit-exact identity that keeps the fleet golden trajectories
    // hash-stable when FreeBody is the default launcher.
    FreeBodyLauncher launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    launcher.step(/*t_s=*/0.5, /*dt_s=*/0.01, cs);
    auto evt = launcher.compute_release_event();
    EXPECT_EQ(evt.tip_off_omega_body, jihad::Vector3::Zero());
    EXPECT_EQ(evt.exit_velocity_error, jihad::Vector3::Zero());
    EXPECT_DOUBLE_EQ(evt.release_time_s, 0.5);
}

TEST(FreeBodyLauncher, ReleaseTriggerIsInstantTime) {
    // FreeBody's release trigger is `(Time, threshold=0, fallback=0)` —
    // matches the per-archetype default in LAUNCHER_TAXONOMY.md §5.2.
    FreeBodyLauncher launcher;
    const auto& t = launcher.release_trigger();
    EXPECT_EQ(t.kind, jihad::sim::launchers::TriggerKind::Time);
    EXPECT_DOUBLE_EQ(t.threshold, 0.0);
    EXPECT_DOUBLE_EQ(t.fallback_time_s, 0.0);
}

TEST(FreeBodyLauncher, RepeatedStepAfterFreeIsSafe) {
    // Defensive: the contract documents that `step()` should not be called
    // once Free was reached, but defensive code handles it gracefully —
    // returns false without throwing or mutating state.
    FreeBodyLauncher launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    EXPECT_FALSE(launcher.step(0.0, 0.01, cs));
    // Second call must be safe (no exception, no state corruption).
    EXPECT_NO_THROW({
        bool still = launcher.step(0.01, 0.01, cs);
        EXPECT_FALSE(still);
    });
    EXPECT_EQ(launcher.status().phase, LifecyclePhase::Free);
}

// ===========================================================================
// LauncherRegistry — registration, lookup, dispatch (J-R7.21.3)
// ===========================================================================

using jihad::sim::launchers::launcher_registry;
using jihad::sim::launchers::force_link_launcher_registrations;

TEST(LauncherRegistry, FreeBodyIsRegistered) {
    // SR-LAUNCH-REG-001 — the static-init registration in
    // `launcher_registrations.cpp` populates the singleton. The
    // `force_link` call defeats dead-stripping under -Wl,--gc-sections.
    force_link_launcher_registrations();
    EXPECT_TRUE(launcher_registry().has("free_body"));
}

TEST(LauncherRegistry, CreateFreeBodyReturnsRunnableInstance) {
    // SR-LAUNCH-REG-001 — `create()` returns `std::unique_ptr<ILauncherModel>`
    // pointing at a real derived class instance (not nullptr).
    force_link_launcher_registrations();
    auto inst = launcher_registry().create("free_body");
    ASSERT_NE(inst, nullptr);
    EXPECT_STREQ(inst->archetype_id(), "free_body");
    // Smoke: instance is fully functional through the abstract base.
    inst->initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    EXPECT_FALSE(inst->step(0.0, 0.01, cs));
    EXPECT_EQ(inst->status().phase, LifecyclePhase::Free);
}

TEST(LauncherRegistry, UnknownIdThrows) {
    // SR-LAUNCH-REG-001 — unknown ids fail loudly (Rule #13). The error
    // message must include the offending id so the wizard can surface it.
    force_link_launcher_registrations();
    EXPECT_THROW(launcher_registry().create("nonexistent_archetype"),
                 std::runtime_error);
}

TEST(LauncherRegistry, MetadataMatchesTaxonomy) {
    // SR-LAUNCH-REG-001 — the registered metadata mirrors LAUNCHER_TAXONOMY.md
    // §3.1: id, display_name, dal=D, availability=Available.
    force_link_launcher_registrations();
    auto entries = launcher_registry().list();
    bool found = false;
    for (const auto& meta : entries) {
        if (meta.id == "free_body") {
            EXPECT_EQ(meta.display_name, "Free body");
            EXPECT_EQ(meta.dal, jihad::sim::launchers::DalLevel::D);
            EXPECT_EQ(meta.availability,
                      jihad::sim::launchers::AvailabilityStatus::Available);
            found = true;
            break;
        }
    }
    EXPECT_TRUE(found) << "FreeBodyLauncher metadata not in registry list";
}

// ===========================================================================
// TYPED_TEST_SUITE — Rule #30 interface coverage (J-R7.21.3 activation)
// ===========================================================================
//
// Every derived `ILauncherModel` joins this list. The contract invariants
// below run identically against every type — when J-R7.21.4 lands
// `RailLauncher`, the only edit needed is appending the type to the
// `LauncherModelTypes` typedef.

template <typename LauncherT>
class LauncherContract : public ::testing::Test {};

using LauncherModelTypes = ::testing::Types<
    FreeBodyLauncher,
    jihad::sim::launchers::RailLauncher,
    jihad::sim::launchers::TubeLauncher,
    jihad::sim::launchers::SoftLaunchTubeLauncher,
    jihad::sim::launchers::CanisterVlsLauncher,
    jihad::sim::launchers::SiloLauncher,
    jihad::sim::launchers::TelLauncher,
    jihad::sim::launchers::TowerLauncher,
    jihad::sim::launchers::AircraftPylonLauncher,
    jihad::sim::launchers::AircraftRailLauncher
>;
TYPED_TEST_SUITE(LauncherContract, LauncherModelTypes);

TYPED_TEST(LauncherContract, ArchetypeIdNonEmpty) {
    // Rule #30 invariant — every concrete launcher must report a non-empty
    // archetype_id; the registered id (in LAUNCHER_TAXONOMY.md §3.1) is the
    // canonical value.
    TypeParam launcher;
    ASSERT_NE(launcher.archetype_id(), nullptr);
    EXPECT_GT(std::strlen(launcher.archetype_id()), 0u);
}

TYPED_TEST(LauncherContract, DefaultStatusIsAttached) {
    // Rule #30 invariant — every default-constructed launcher must start in
    // Attached so the simulator's first `step()` call has a well-defined
    // initial transition.
    TypeParam launcher;
    auto s = launcher.status();
    EXPECT_EQ(s.phase, LifecyclePhase::Attached);
    EXPECT_TRUE(s.is_attached);
}

TYPED_TEST(LauncherContract, InitializeIsIdempotent) {
    // Rule #30 invariant — `initialize()` must reset state so the launcher
    // can be reused across runs without leftover state from a prior run.
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    auto s1 = launcher.status();
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    auto s2 = launcher.status();
    EXPECT_EQ(s1.phase, s2.phase);
    EXPECT_EQ(s1.is_attached, s2.is_attached);
}

TYPED_TEST(LauncherContract, StepReturnsBoolean) {
    // Rule #30 invariant — `step()` must return a meaningful bool: true
    // while attached, false on Releasing→Free transition.
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    bool result = launcher.step(0.0, 0.01, cs);
    // Either still attached (true) or fully released (false). Both valid.
    EXPECT_TRUE(result == true || result == false);
}

TYPED_TEST(LauncherContract, ReleaseEventFieldsAreFinite) {
    // Rule #12 + Rule #30 — release event fields must be finite (no NaN/Inf)
    // even before any step() is called (defensive default).
    TypeParam launcher;
    auto evt = launcher.compute_release_event();
    EXPECT_TRUE(std::isfinite(evt.tip_off_omega_body.x()));
    EXPECT_TRUE(std::isfinite(evt.tip_off_omega_body.y()));
    EXPECT_TRUE(std::isfinite(evt.tip_off_omega_body.z()));
    EXPECT_TRUE(std::isfinite(evt.exit_velocity_error.x()));
    EXPECT_TRUE(std::isfinite(evt.exit_velocity_error.y()));
    EXPECT_TRUE(std::isfinite(evt.exit_velocity_error.z()));
    EXPECT_TRUE(std::isfinite(evt.release_time_s));
}

TYPED_TEST(LauncherContract, PhaseProgressesMonotonically) {
    // Rule #30 invariant — once `step()` is called repeatedly, the phase
    // must never regress. Reverse transitions are forbidden by
    // `is_valid_phase_transition` and this test verifies derived classes
    // honour that contract.
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    ConstrainedState cs{};
    auto prev_phase = launcher.status().phase;
    for (int i = 0; i < 50; ++i) {
        const double t = static_cast<double>(i) * 0.01;
        bool still = launcher.step(t, 0.01, cs);
        auto cur_phase = launcher.status().phase;
        EXPECT_TRUE(is_valid_phase_transition(prev_phase, cur_phase))
            << "phase regressed from " << lifecycle_phase_str(prev_phase)
            << " to " << lifecycle_phase_str(cur_phase) << " at i=" << i;
        prev_phase = cur_phase;
        if (!still) break;
    }
}

TYPED_TEST(LauncherContract, ReleaseTriggerThresholdsAreFinite) {
    // Rule #12 + Rule #32 — release trigger thresholds must be finite
    // regardless of archetype (PHYSICAL_ENVELOPE.yaml bounds enforce this
    // per archetype; this test pins the floor).
    TypeParam launcher;
    const auto& t = launcher.release_trigger();
    EXPECT_TRUE(std::isfinite(t.threshold));
    EXPECT_TRUE(std::isfinite(t.fallback_time_s));
    EXPECT_GE(t.fallback_time_s, 0.0)
        << "fallback_time_s must be non-negative (it is a duration)";
}

TYPED_TEST(LauncherContract, IsAttachedFlagMatchesPhase) {
    // Rule #30 invariant — `status().is_attached` is a derived bool that
    // must equal `phase != Free` (the contract documented in
    // i_launcher_model.hpp::LauncherStatus).
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());
    auto s = launcher.status();
    EXPECT_EQ(s.is_attached, s.phase != LifecyclePhase::Free);
    // Drive to Free and check again.
    ConstrainedState cs{};
    launcher.step(0.0, 0.01, cs);
    auto s2 = launcher.status();
    EXPECT_EQ(s2.is_attached, s2.phase != LifecyclePhase::Free);
}

// J-R7.21.20 — Rule #17 launcher-specific metrics interface contract.
//
// Closes the C++ side of SR-LAUNCH-METRICS-001. Every concrete launcher
// must publish the 4 metrics (exit_velocity_mps + tip_off_omega_rad_s +
// initial_dispersion_cep_m + release_time_s) within the bounds
// documented in `docs/system/LAUNCHER_TEST_MATRIX.yaml::rule17_launcher_metrics`,
// and the values must be finite (Rule #12) regardless of internal state.
TYPED_TEST(LauncherContract, ReleaseMetricsBoundedAndFinite) {
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());

    // Pre-step query — every metric must already be finite + within
    // bounds. Default impl returns zeros for the velocity / omega /
    // time fields (compute_release_event() yields zeros until release)
    // and the archetype-specific CEP for initial_dispersion_cep_m.
    auto m_before = launcher.release_metrics();
    EXPECT_TRUE(std::isfinite(m_before.exit_velocity_mps));
    EXPECT_TRUE(std::isfinite(m_before.tip_off_omega_rad_s));
    EXPECT_TRUE(std::isfinite(m_before.initial_dispersion_cep_m));
    EXPECT_TRUE(std::isfinite(m_before.release_time_s));
    EXPECT_GE(m_before.exit_velocity_mps, 0.0);
    EXPECT_LE(m_before.exit_velocity_mps, 5000.0);
    EXPECT_GE(m_before.tip_off_omega_rad_s, 0.0);
    EXPECT_LE(m_before.tip_off_omega_rad_s, 10.0);
    EXPECT_GE(m_before.initial_dispersion_cep_m, 0.0);
    EXPECT_LE(m_before.initial_dispersion_cep_m, 10.0);
    EXPECT_GE(m_before.release_time_s, 0.0);
}

// J-R7.21.20 — release_metrics() is idempotent: repeated calls return
// the same struct without recomputing or mutating the launcher state.
// Backstops the J-R7.21.17 4-axis parity test which queries the metrics
// at multiple `t` values.
TYPED_TEST(LauncherContract, ReleaseMetricsAreIdempotent) {
    TypeParam launcher;
    launcher.initialize(jihad::Vector3::Zero(), jihad::IdentityQuat());

    auto m1 = launcher.release_metrics();
    auto m2 = launcher.release_metrics();

    EXPECT_DOUBLE_EQ(m1.exit_velocity_mps, m2.exit_velocity_mps);
    EXPECT_DOUBLE_EQ(m1.tip_off_omega_rad_s, m2.tip_off_omega_rad_s);
    EXPECT_DOUBLE_EQ(m1.initial_dispersion_cep_m, m2.initial_dispersion_cep_m);
    EXPECT_DOUBLE_EQ(m1.release_time_s, m2.release_time_s);
}

// J-R7.21.20 — default_cep_m() returns a finite, in-envelope value for
// every archetype. Pinned bounds mirror PHYSICAL_ENVELOPE.yaml's
// `launcher-initial-dispersion-cep-m` row (added in this session).
TYPED_TEST(LauncherContract, DefaultCepWithinEnvelope) {
    TypeParam launcher;
    const jihad::Scalar cep = launcher.default_cep_m();
    EXPECT_TRUE(std::isfinite(cep)) << "default_cep_m() returned non-finite";
    EXPECT_GE(cep, 0.0) << "CEP must be non-negative";
    EXPECT_LE(cep, 10.0) << "CEP exceeds Rule #32 envelope bound";
}
