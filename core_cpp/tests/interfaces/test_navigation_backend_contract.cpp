// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003, SR-PER-005, SR-FDI-002
// test_navigation_backend_contract.cpp
//
// J-R7.18.1 — Liskov contract tests for all 6 NavigationBackend implementations
// (Rule #30 — Interface Contract Testing). Uses TYPED_TEST_SUITE to run every
// invariant from `navigation_backend_contract.hpp` against:
//
//   - TruthNavigation
//   - NoisyTruthNavigation
//   - EKF15Navigation
//   - UKF15Navigation
//   - CKF15Navigation
//   - EKF22Navigation
//   - EstimatorChainNavigation
//
// Adding a new NavigationBackend derived class requires:
//   1. Add a specialization of MakeBackend<T> below.
//   2. Add the type to NavigationBackendImpls.
//   3. CI gate `tools/check_interface_test_coverage.py` (J-R7.18.6) catches
//      any new derived that skips step 2.

#include <gtest/gtest.h>

#include "jihad/gnc/contracts/navigation_backend_contract.hpp"
#include "jihad/gnc/navigation.hpp"

#include <memory>
#include <limits>
#include <type_traits>
#include <utility>
#include <vector>

namespace {

namespace ctr = jihad::gnc::contracts;
using jihad::gnc::CKF15NavConfig;
using jihad::gnc::CKF15Navigation;
using jihad::gnc::ChainStageConfig;
using jihad::gnc::EKF15NavConfig;
using jihad::gnc::EKF15Navigation;
using jihad::gnc::EKF22NavConfig;
using jihad::gnc::EKF22Navigation;
using jihad::gnc::EstimatorChainNavigation;
using jihad::gnc::NavigationBackend;
using jihad::gnc::NavState;
using jihad::gnc::NoisyTruthConfig;
using jihad::gnc::NoisyTruthNavigation;
using jihad::gnc::SimSnapshot;
using jihad::gnc::TruthNavigation;
using jihad::gnc::UKF15NavConfig;
using jihad::gnc::UKF15Navigation;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// MakeBackend traits — type-specific factories with pinned seeds for the
// noisy variants (Rule #20 — deterministic tests).
// ---------------------------------------------------------------------------
template <typename T>
struct MakeBackend;

template <>
struct MakeBackend<TruthNavigation> {
    static std::unique_ptr<NavigationBackend> make() {
        return std::make_unique<TruthNavigation>(/*long_range_mode=*/false);
    }
};

template <>
struct MakeBackend<NoisyTruthNavigation> {
    static std::unique_ptr<NavigationBackend> make() {
        NoisyTruthConfig cfg;
        cfg.seed = uint64_t{42};
        return std::make_unique<NoisyTruthNavigation>(/*long_range_mode=*/false, cfg);
    }
};

template <>
struct MakeBackend<EKF15Navigation> {
    static std::unique_ptr<NavigationBackend> make() {
        EKF15NavConfig cfg;
        cfg.seed = uint64_t{42};
        return std::make_unique<EKF15Navigation>(/*long_range_mode=*/false, cfg);
    }
};

template <>
struct MakeBackend<UKF15Navigation> {
    static std::unique_ptr<NavigationBackend> make() {
        UKF15NavConfig cfg;
        cfg.seed = uint64_t{42};
        return std::make_unique<UKF15Navigation>(/*long_range_mode=*/false, cfg);
    }
};

template <>
struct MakeBackend<CKF15Navigation> {
    static std::unique_ptr<NavigationBackend> make() {
        CKF15NavConfig cfg;
        cfg.seed = uint64_t{42};
        return std::make_unique<CKF15Navigation>(/*long_range_mode=*/false, cfg);
    }
};

template <>
struct MakeBackend<EKF22Navigation> {
    static std::unique_ptr<NavigationBackend> make() {
        EKF22NavConfig cfg;
        cfg.seed = uint64_t{42};
        return std::make_unique<EKF22Navigation>(/*long_range_mode=*/false, cfg);
    }
};

template <>
struct MakeBackend<EstimatorChainNavigation> {
    static std::unique_ptr<NavigationBackend> make() {
        std::vector<ChainStageConfig> stages{
            ChainStageConfig{"ekf15", /*flight_phase=*/-1, /*enabled=*/true},
        };
        return std::make_unique<EstimatorChainNavigation>(
            /*long_range_mode=*/false, std::move(stages), uint64_t{42});
    }
};

// ---------------------------------------------------------------------------
// TYPED_TEST fixture
// ---------------------------------------------------------------------------
template <typename T>
class NavigationBackendContract : public ::testing::Test {
   protected:
    std::unique_ptr<NavigationBackend> backend = MakeBackend<T>::make();
};

using NavigationBackendImpls = ::testing::Types<
    TruthNavigation,
    NoisyTruthNavigation,
    EKF15Navigation,
    UKF15Navigation,
    CKF15Navigation,
    EKF22Navigation,
    EstimatorChainNavigation>;

TYPED_TEST_SUITE(NavigationBackendContract, NavigationBackendImpls);

template <typename T>
class FlightNavigationContract : public ::testing::Test {
   protected:
    std::unique_ptr<NavigationBackend> backend = MakeBackend<T>::make();
};

using FlightNavigationImpls = ::testing::Types<
    EKF15Navigation, UKF15Navigation, CKF15Navigation, EKF22Navigation>;
TYPED_TEST_SUITE(FlightNavigationContract, FlightNavigationImpls);

jihad::gnc::FlightNavInput make_valid_flight_input(Scalar sample_time_s = 0.0) {
    jihad::gnc::FlightNavInput input;
    input.angular_velocity_rad_s = jihad::gnc::StoredVec3::Zero();
    input.accel_body_m_s2 = jihad::gnc::StoredVec3(0.0, 0.0, -9.80665);
    input.imu_sample_time_s = sample_time_s;
    input.imu_valid = true;
    input.gps_position_ned_m = jihad::gnc::StoredVec3(12.0, -3.0, -5.0);
    input.gps_velocity_ned_m_s = jihad::gnc::StoredVec3(2.0, 0.5, -0.1);
    input.gps_sample_time_s = sample_time_s;
    input.gps_valid = true;
    input.baro_altitude_above_launch_m = 5.0;
    input.baro_sample_time_s = sample_time_s;
    input.baro_valid = true;
    input.mag_body_nt = jihad::gnc::StoredVec3(20000.0, 1000.0, 42000.0);
    input.mag_sample_time_s = sample_time_s;
    input.mag_valid = true;
    input.initial_quaternion_body_to_ned =
        jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    input.alignment_sample_time_s = sample_time_s;
    input.alignment_valid = true;
    input.flight_phase = 3;
    return input;
}

TEST(SimulationOracleIsolation,
     FlightInputRejectsSimulationSnapshotConversion) {
    static_assert(!std::is_constructible_v<jihad::gnc::FlightNavInput,
                                            SimSnapshot>);
    static_assert(!std::is_assignable_v<jihad::gnc::FlightNavInput&,
                                        SimSnapshot>);
    SUCCEED();
}

TYPED_TEST(FlightNavigationContract, RequiresPhysicalInitialization) {
    auto input = make_valid_flight_input();
    input.gps_valid = false;
    input.alignment_valid = false;
    const NavState absent = this->backend->update_flight(0.0, input);
    EXPECT_FALSE(this->backend->diagnostics_snapshot().state_valid);
    EXPECT_TRUE(absent.pos_ned.isZero());

    input = make_valid_flight_input(0.01);
    const NavState initialized = this->backend->update_flight(0.01, input);
    const auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_TRUE(diagnostics.state_valid);
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Healthy);
    EXPECT_TRUE(initialized.pos_ned.isApprox(input.gps_position_ned_m));
    EXPECT_TRUE(initialized.vel_ned.isApprox(input.gps_velocity_ned_m_s));
    EXPECT_EQ(initialized.flight_phase, input.flight_phase);
}

TYPED_TEST(FlightNavigationContract, InvalidSensorFailsClosedAndLatches) {
    auto input = make_valid_flight_input();
    input.flight_phase = 7;
    input.accel_body_m_s2(1) = std::numeric_limits<Scalar>::quiet_NaN();
    const NavState failed = this->backend->update_flight(4.25, input);

    auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(diagnostics.failure_reason,
              jihad::gnc::NavigationFailureReason::InvalidImuMeasurement);
    EXPECT_FALSE(diagnostics.state_valid);
    EXPECT_DOUBLE_EQ(failed.t, 4.25);
    EXPECT_EQ(failed.flight_phase, 7);

    auto after_input = make_valid_flight_input(4.26);
    after_input.flight_phase = 8;
    const NavState after = this->backend->update_flight(4.26, after_input);
    diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_TRUE(after.pos_ned.isZero());
    EXPECT_DOUBLE_EQ(after.t, 4.26);
    EXPECT_EQ(after.flight_phase, 8);
}

TYPED_TEST(FlightNavigationContract, DuplicateImuTimestampFailsClosed) {
    (void)this->backend->update_flight(0.0, make_valid_flight_input(0.0));
    auto duplicate = make_valid_flight_input(0.01);
    duplicate.imu_sample_time_s = 0.0;
    (void)this->backend->update_flight(0.01, duplicate);

    const auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(diagnostics.failure_reason,
              jihad::gnc::NavigationFailureReason::InvalidImuMeasurement);
    EXPECT_FALSE(diagnostics.state_valid);
}

TYPED_TEST(FlightNavigationContract,
           DuplicateImuTimestampWhileWaitingForInitializationFailsClosed) {
    auto waiting = make_valid_flight_input(0.0);
    waiting.gps_valid = false;
    waiting.alignment_valid = false;
    (void)this->backend->update_flight(0.0, waiting);
    (void)this->backend->update_flight(0.01, waiting);

    const auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(diagnostics.failure_reason,
              jihad::gnc::NavigationFailureReason::InvalidImuMeasurement);
    EXPECT_FALSE(diagnostics.state_valid);
}

TYPED_TEST(FlightNavigationContract, DuplicateAidingTimestampIsConsumedOnce) {
    (void)this->backend->update_flight(0.0, make_valid_flight_input(0.0));
    (void)this->backend->update_flight(0.11, make_valid_flight_input(0.11));
    const auto before = this->backend->diagnostics_snapshot();

    auto cached = make_valid_flight_input(0.21);
    cached.gps_sample_time_s = 0.11;
    cached.baro_sample_time_s = 0.11;
    cached.mag_sample_time_s = 0.11;
    (void)this->backend->update_flight(0.21, cached);
    const auto after = this->backend->diagnostics_snapshot();

    EXPECT_EQ(after.gps.attempts, before.gps.attempts);
    EXPECT_EQ(after.baro.attempts, before.baro.attempts);
    EXPECT_NE(after.health, jihad::gnc::NavigationHealth::Failed);
}

TYPED_TEST(FlightNavigationContract, RegressedGpsTimestampFailsClosed) {
    (void)this->backend->update_flight(0.0, make_valid_flight_input(0.0));
    (void)this->backend->update_flight(0.10, make_valid_flight_input(0.10));
    auto regressed = make_valid_flight_input(0.20);
    regressed.gps_sample_time_s = 0.05;
    (void)this->backend->update_flight(0.20, regressed);

    const auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(diagnostics.failure_reason,
              jihad::gnc::NavigationFailureReason::InvalidGpsMeasurement);
    EXPECT_FALSE(diagnostics.state_valid);
}

TYPED_TEST(FlightNavigationContract, FutureBarometerTimestampFailsClosed) {
    auto future = make_valid_flight_input(0.0);
    future.baro_sample_time_s = 1.0;
    (void)this->backend->update_flight(0.0, future);

    const auto diagnostics = this->backend->diagnostics_snapshot();
    EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
    EXPECT_EQ(diagnostics.failure_reason,
              jihad::gnc::NavigationFailureReason::InvalidBarometerMeasurement);
}

// ---------------------------------------------------------------------------
// I1 — update() returns NavState with the input t.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, UpdateReturnsInputTime) {
    const Scalar t = 1.0;
    const NavState s = this->backend->update(t, ctr::make_canonical_sim_snapshot());
    EXPECT_DOUBLE_EQ(s.t, t) << "I1: NavState.t does not equal input t";
}

// ---------------------------------------------------------------------------
// I2 — quaternion normalized.
// I3 — position bounded.
// I4 — velocity bounded.
// I5 — mass non-negative.
// I6 — all components finite.
// (Combined under check_nav_invariants.)
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, BasicInvariantsAfterUpdate) {
    const NavState s = this->backend->update(1.0, ctr::make_canonical_sim_snapshot());
    const auto v = ctr::check_nav_invariants(s);
    EXPECT_FALSE(v.any_failed) << v.first_failure;
}

// ---------------------------------------------------------------------------
// I6 — repeated updates do not drift to NaN/Inf after 100 ticks.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, RepeatedUpdatesStayFinite) {
    auto snap = ctr::make_canonical_sim_snapshot();
    for (int i = 0; i < 100; ++i) {
        const Scalar t = 0.01 * static_cast<Scalar>(i);
        // Slowly advance position to exercise the filters.
        snap.position(0) = static_cast<Scalar>(i) * 0.1;
        const NavState s = this->backend->update(t, snap);
        ASSERT_TRUE(ctr::nav_state_all_finite(s))
            << "I6: non-finite at tick " << i;
    }
}

// ---------------------------------------------------------------------------
// I7 — After reset(), update with identical input matches the first call's
//      output (deterministic backends only — exclude NoisyTruth which has
//      caller-owned RNG, see Rule #20 commentary).
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, ResetReproducesFirstUpdate) {
    // Skip noisy backends — their reset() does not re-seed the RNG by design
    // (matches Python parity contract; the seed is captured at construction).
    if (std::string(this->backend->name()) == "noisy_truth") {
        GTEST_SKIP() << "NoisyTruthNavigation reset() does not re-seed RNG (by design)";
    }

    const auto snap = ctr::make_canonical_sim_snapshot();
    const NavState first  = this->backend->update(1.0, snap);
    this->backend->reset();
    const NavState second = this->backend->update(1.0, snap);

    // Position/velocity/quat should match within 1e-6 (deterministic).
    EXPECT_NEAR((first.pos_ned - second.pos_ned).norm(), 0.0, 1.0e-6);
    EXPECT_NEAR((first.vel_ned - second.vel_ned).norm(), 0.0, 1.0e-6);
}

// Explicit reset is a navigation-generation boundary, not merely a memory
// clear. Persistent flight estimators expose that boundary so downstream
// guidance/control hand-offs cannot reuse a pre-reset command.
TYPED_TEST(NavigationBackendContract, ExplicitResetAdvancesGeneration) {
    if constexpr (std::is_same_v<TypeParam, EKF15Navigation> ||
                  std::is_same_v<TypeParam, UKF15Navigation> ||
                  std::is_same_v<TypeParam, CKF15Navigation> ||
                  std::is_same_v<TypeParam, EKF22Navigation>) {
        const auto before = this->backend->diagnostics_snapshot().reset_count;
        this->backend->reset();
        const auto first = this->backend->diagnostics_snapshot();
        EXPECT_EQ(first.reset_count, before + 1U);
        EXPECT_FALSE(first.state_valid);
        EXPECT_EQ(first.health, jihad::gnc::NavigationHealth::Uninitialized);

        this->backend->reset();
        EXPECT_EQ(this->backend->diagnostics_snapshot().reset_count,
                  before + 2U);
    } else {
        GTEST_SKIP()
            << "generation counter applies to persistent flight estimators";
    }
}

// ---------------------------------------------------------------------------
// I8 — Adversarial input (NaN in SimSnapshot) → output finite after reset()
//      (Rule #12).  Kalman filters in DAL B are NOT expected to self-heal
//      from a NaN-poisoned covariance mid-flight — the FDIR layer must call
//      reset() when innovation gates reject too many measurements. So the
//      contract is: "reset() + valid update → guaranteed finite output".
//
//      Self-healing (recovery without reset) is a Rule #12 strength that
//      passthrough backends (Truth/NoisyTruth) have but Kalman filters lack —
//      tracked separately in MOCK_DEBT::kalman_self_heal_pending.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, AdversarialInputRecoverableViaReset) {
    const auto adv_snap = ctr::make_adversarial_sim_snapshot();
    (void)this->backend->update(1.0, adv_snap);

    // Recovery mechanism: reset() clears persistent state. This is the
    // documented Rule #12 contract for filters that integrate state.
    this->backend->reset();

    auto good_snap = ctr::make_canonical_sim_snapshot();
    good_snap.flight_phase = 6;
    const NavState recovered = this->backend->update(2.0, good_snap);

    EXPECT_TRUE(ctr::nav_state_all_finite(recovered))
        << "I8: reset() + valid update failed to produce finite NavState";
}

// ---------------------------------------------------------------------------
// I8b — Persistent filters must fail closed after state corruption. A reset
// may clear memory, but it must not silently reconstruct the estimate from
// simulator truth. Stateless truth adapters remain recoverable on the next
// finite sample because they retain no poisoned estimator state.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, AdversarialInputFailsClosedWithoutReset) {
    const auto adv_snap = ctr::make_adversarial_sim_snapshot();
    (void)this->backend->update(1.0, adv_snap);

    // NO external reset/re-initialization.
    auto good_snap = ctr::make_canonical_sim_snapshot();
    good_snap.flight_phase = 6;
    const NavState recovered = this->backend->update(2.0, good_snap);

    if constexpr (std::is_same_v<TypeParam, EKF15Navigation> ||
                  std::is_same_v<TypeParam, UKF15Navigation> ||
                  std::is_same_v<TypeParam, CKF15Navigation> ||
                  std::is_same_v<TypeParam, EKF22Navigation>) {
        const auto diagnostics = this->backend->diagnostics_snapshot();
        EXPECT_EQ(diagnostics.health, jihad::gnc::NavigationHealth::Failed);
        EXPECT_EQ(diagnostics.failure_reason,
                  jihad::gnc::NavigationFailureReason::NonFiniteStateOrCovariance);
        EXPECT_FALSE(diagnostics.state_valid);
        EXPECT_EQ(diagnostics.reset_count, 1u);
        EXPECT_DOUBLE_EQ(recovered.t, 2.0);
        EXPECT_EQ(recovered.flight_phase, good_snap.flight_phase);
        const NavState latched = this->backend->update(3.0, good_snap);
        EXPECT_FALSE(latched.pos_ned.isApprox(good_snap.position));
        EXPECT_DOUBLE_EQ(latched.t, 3.0);
        EXPECT_EQ(latched.flight_phase, good_snap.flight_phase);
    } else {
        EXPECT_TRUE(ctr::nav_state_all_finite(recovered));
    }
}

// ---------------------------------------------------------------------------
// I9 — name() returns non-null, non-empty cstring.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, NameIsNonEmpty) {
    EXPECT_TRUE(ctr::has_valid_name(*this->backend))
        << "I9: backend.name() returned nullptr or empty string";
}

// ---------------------------------------------------------------------------
// I10 — Determinism: noiseless backends produce bit-identical output for
//       the same input sequence.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, DeterminismOverIdenticalSequences) {
    // Skip noisy backend — caller-owned RNG state diverges by design after
    // first call (the seed is consumed monotonically, not reset on each call).
    if (std::string(this->backend->name()) == "noisy_truth") {
        GTEST_SKIP() << "NoisyTruthNavigation diverges between sequence runs (RNG consumed)";
    }

    auto backend_a = MakeBackend<TypeParam>::make();
    auto backend_b = MakeBackend<TypeParam>::make();

    const auto snap = ctr::make_canonical_sim_snapshot();
    const NavState a = backend_a->update(1.0, snap);
    const NavState b = backend_b->update(1.0, snap);

    EXPECT_DOUBLE_EQ(a.pos_ned(0), b.pos_ned(0)) << "I10: pos_ned(0) mismatch";
    EXPECT_DOUBLE_EQ(a.pos_ned(1), b.pos_ned(1)) << "I10: pos_ned(1) mismatch";
    EXPECT_DOUBLE_EQ(a.pos_ned(2), b.pos_ned(2)) << "I10: pos_ned(2) mismatch";
    EXPECT_DOUBLE_EQ(a.vel_ned(0), b.vel_ned(0)) << "I10: vel_ned(0) mismatch";
    EXPECT_DOUBLE_EQ(a.vel_ned(1), b.vel_ned(1)) << "I10: vel_ned(1) mismatch";
    EXPECT_DOUBLE_EQ(a.vel_ned(2), b.vel_ned(2)) << "I10: vel_ned(2) mismatch";
    EXPECT_DOUBLE_EQ(a.quat(0),    b.quat(0))    << "I10: quat(0) mismatch";
}

// ---------------------------------------------------------------------------
// Additional behavioral check — quaternion normalization after many ticks
// (specific to filters that integrate angular velocity).
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, QuaternionStaysNormalizedOverTime) {
    auto snap = ctr::make_canonical_sim_snapshot();
    snap.angular_velocity = jihad::gnc::StoredVec3(0.1, 0.05, 0.02);  // gentle rotation

    for (int i = 0; i < 50; ++i) {
        const Scalar t = 0.01 * static_cast<Scalar>(i);
        const NavState s = this->backend->update(t, snap);
        ASSERT_TRUE(ctr::quaternion_is_normalized(s))
            << "I2: quaternion not normalized at tick " << i
            << " (|q| = " << s.quat.norm() << ")";
    }
}

// ---------------------------------------------------------------------------
// I11 — type() consistency across calls (name() invariant under update).
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, NameStableAcrossUpdates) {
    const std::string name_before = this->backend->name();
    (void)this->backend->update(1.0, ctr::make_canonical_sim_snapshot());
    const std::string name_after = this->backend->name();
    EXPECT_EQ(name_before, name_after);
}

// ---------------------------------------------------------------------------
// Sanity: mass and thrust make their way through.
// ---------------------------------------------------------------------------
TYPED_TEST(NavigationBackendContract, MassAndThrustPropagate) {
    auto snap = ctr::make_canonical_sim_snapshot();
    snap.mass = 42.0;
    snap.thrust = 555.5;
    const NavState s = this->backend->update(1.0, snap);
    EXPECT_DOUBLE_EQ(s.mass,   42.0);
    EXPECT_DOUBLE_EQ(s.thrust, 555.5);
}

}  // namespace
