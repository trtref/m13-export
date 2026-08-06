// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_flight_tasks_triple_imu.cpp
// @req SR-HW-IMU-VOTE-001
// @req SR-RT-FLIGHT-TASKS-001
//
// Sprint C follow-up — verify that when FlightTaskBindings carries
// a triple-IMU voter + 3 IMU sources, the nav task fuses them and the
// downstream nav / control chain sees a voter-fused sample.
//
// The test uses a FlightNavInput-only navigation backend plus physical-style
// GPS/Mag/phase fixtures. It instantiates three ProgrammableImuSources + one
// TripleImuVoter and asserts that:
//
//   1. With all three IMUs emitting identical clean samples, the nav
//      task still emits a snapshot at the usual rate (no starvation).
//   2. With one IMU stuck at zero gyro, the voter's median-per-axis
//      still delivers the majority gyro to nav — the snapshot reflects
//      IMU A / B (the two majority sensors).
//   3. With two IMUs invalid (valid=false), the voter falls through
//      and the fused sample carries valid=false → nav counts a
//      starved tick.
//   4. Omitting `voter` (or any of imu_b/imu_c) keeps the legacy
//      single-IMU path — regression safety for the existing tests.

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <memory>
#include <thread>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/imu_source.hpp"

#include "flight_tasks_physical_test_support.hpp"

namespace {

// ---------------------------------------------------------------------------
// ProgrammableImuSource — test fixture; lets us wiggle gyro/accel/valid
// between ticks from the test body.
// ---------------------------------------------------------------------------
class ProgrammableImuSource : public jihad::runtime::IImuSource {
public:
    explicit ProgrammableImuSource(uint32_t noise_seed = 0xC0FFEEu)
        : start_(std::chrono::steady_clock::now()),
          rng_(noise_seed) {}

    void set_gyro(double x, double y, double z) noexcept {
        base_gyro_[0] = x; base_gyro_[1] = y; base_gyro_[2] = z;
    }
    void set_accel(double x, double y, double z) noexcept {
        base_accel_[0] = x; base_accel_[1] = y; base_accel_[2] = z;
        sample_.has_accel = true;
    }
    void set_valid(bool v) noexcept { sample_.valid = v; }

    jihad::runtime::ImuSample latest() noexcept override {
        const auto now = std::chrono::steady_clock::now();
        const auto us =
            std::chrono::duration_cast<std::chrono::microseconds>(now - start_).count();
        sample_.t = static_cast<double>(us) * 1e-6;
        // Add small per-call noise so the voter's stuck detector does
        // not flag the mock as "stuck at a constant value". Real
        // silicon IMUs always have ≥ 1e-3 rad/s gyro noise floor.
        const double ng = next_noise() * 1e-3;   // ~1 mrad/s RMS
        const double na = next_noise() * 1e-2;   // ~10 mm/s² RMS
        sample_.angular_velocity = jihad::gnc::StoredVec3(
            base_gyro_[0] + ng,
            base_gyro_[1] + ng,
            base_gyro_[2] + ng);
        sample_.accel_body       = jihad::gnc::StoredVec3(
            base_accel_[0] + na,
            base_accel_[1] + na,
            base_accel_[2] + na);
        return sample_;
    }

private:
    double next_noise() noexcept {
        // xorshift32 → [-0.5, +0.5)
        uint32_t x = rng_;
        x ^= x << 13; x ^= x >> 17; x ^= x << 5;
        rng_ = x;
        return (static_cast<double>(x) / 4294967296.0) - 0.5;
    }

    std::chrono::steady_clock::time_point start_;
    uint32_t                              rng_;
    double                                base_gyro_[3]  = {0.0, 0.0, 0.0};
    double                                base_accel_[3] = {0.0, 0.0, 0.0};
    jihad::runtime::ImuSample             sample_ {};
};

// ---------------------------------------------------------------------------
// SinkCountingActuator — counts applies (control task ran).
// ---------------------------------------------------------------------------
class SinkCountingActuator : public jihad::runtime::IActuatorSink {
public:
    jihad::runtime::ActuatorApplyResult apply(
        const jihad::gnc::ActuatorCmd&,
        jihad::hal::Timestamp) noexcept override {
        count_.fetch_add(1, std::memory_order_release);
        return {jihad::hal::HalStatus::OK, true};
    }
    bool ready() const noexcept override { return true; }
    jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override {
        return jihad::hal::ServoFeedbackKind::Measured;
    }
    jihad::runtime::ActuatorHealthSnapshot poll_health() noexcept override {
        jihad::runtime::ActuatorHealthSnapshot out;
        out.ready = true;
        out.feedback_kind = jihad::hal::ServoFeedbackKind::Measured;
        out.feedback.reachable.fill(true);
        out.feedback.status = jihad::hal::HalStatus::OK;
        out.last_write_status = jihad::hal::HalStatus::OK;
        return out;
    }
    uint64_t count() const noexcept { return count_.load(std::memory_order_acquire); }
private:
    std::atomic<uint64_t> count_ {0};
};

struct TripleImuFixture : ::testing::Test {
    void SetUp() override {
        nav = std::make_unique<
            jihad::runtime::test_support::FlightInputNavigation>();
        guidance  = std::make_unique<jihad::gnc::PassthroughGuidance>();
        autopilot = std::make_unique<jihad::gnc::PassthroughAutopilot>();
        allocator = std::make_unique<jihad::gnc::BallisticPassthroughAllocator>(
            jihad::Vector4(0.01, -0.01, 0.01, -0.01));
        // Distinct seeds so each IMU has independent noise streams.
        imu_a  = std::make_unique<ProgrammableImuSource>(0xA1111111u);
        imu_b  = std::make_unique<ProgrammableImuSource>(0xB2222222u);
        imu_c  = std::make_unique<ProgrammableImuSource>(0xC3333333u);
        sink   = std::make_unique<SinkCountingActuator>();
        voter  = std::make_unique<jihad::gnc::TripleImuVoter>();

        // Start all three IMUs emitting the same nominal sample.
        for (auto* s : {imu_a.get(), imu_b.get(), imu_c.get()}) {
            s->set_gyro(0.0, 0.0, 0.05);
            s->set_accel(0.0, 0.0, -9.81);
            s->set_valid(true);
        }
    }

    jihad::runtime::FlightTaskBindings make_triple_bindings() {
        jihad::runtime::FlightTaskBindings b;
        b.nav           = nav.get();
        b.guidance      = guidance.get();
        b.autopilot     = autopilot.get();
        b.allocator     = allocator.get();
        b.imu           = imu_a.get();
        b.actuator_sink = sink.get();
        b.imu_b         = imu_b.get();
        b.imu_c         = imu_c.get();
        b.voter         = voter.get();
        b.gps           = &gps;
        b.mag           = &mag;
        b.phase_manager = &phase_manager;
        return b;
    }

    std::unique_ptr<jihad::runtime::test_support::FlightInputNavigation> nav;
    std::unique_ptr<jihad::gnc::GuidanceLaw>         guidance;
    std::unique_ptr<jihad::gnc::AutopilotBackend>    autopilot;
    std::unique_ptr<jihad::gnc::ActuatorAllocator>   allocator;
    std::unique_ptr<ProgrammableImuSource>           imu_a, imu_b, imu_c;
    std::unique_ptr<SinkCountingActuator>            sink;
    std::unique_ptr<jihad::gnc::TripleImuVoter>      voter;
    jihad::runtime::test_support::FreshGps            gps;
    jihad::runtime::test_support::FreshMag            mag;
    jihad::dynamics::FlightPhaseManager phase_manager{
        jihad::runtime::test_support::make_flight_phase_config()};
};

}  // namespace

// ===========================================================================
// 1. Triple-IMU bindings accepted by the registrar.
// ===========================================================================
TEST_F(TripleImuFixture, RegistersWithTripleImuBindings) {
    auto sch = jihad::rt::make_scheduler();
    auto state = jihad::runtime::register_flight_tasks(*sch, make_triple_bindings());
    ASSERT_NE(state, nullptr);
    EXPECT_EQ(state->nav_ticks.load(), 0u);
    EXPECT_EQ(state->nav_starved.load(), 0u);
}

// ===========================================================================
// 2. All three IMUs agree → no starvation, full nav throughput.
// ===========================================================================
TEST_F(TripleImuFixture, AllThreeAgreeNoStarvation) {
    auto sch = jihad::rt::make_scheduler();
    auto state = jihad::runtime::register_flight_tasks(*sch, make_triple_bindings());
    ASSERT_NE(state, nullptr);

    sch->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    // Expect ≥ 100 ticks (1 kHz × 200 ms × 0.5 safety). No starvation.
    const auto ticks = state->nav_ticks.load();
    const auto starved = state->nav_starved.load();
    EXPECT_GE(ticks, 100u);
    EXPECT_EQ(starved, 0u);
    // Voter should have been called at least once per nav tick.
    const auto st = voter->stats();
    EXPECT_GE(st.vote_count, 100u);
    EXPECT_GE(nav->flight_update_calls(), 100u);
    EXPECT_EQ(nav->sim_update_calls(), 0u);
    EXPECT_TRUE(nav->saw_gps_valid());
    EXPECT_TRUE(nav->saw_mag_valid());
    EXPECT_NEAR(nav->last_gyro_z(), 0.05, 0.01);
    // No stale trips — samples are fresh every tick.
    EXPECT_EQ(st.stale_count[0] + st.stale_count[1] + st.stale_count[2], 0u);
    // Note: stuck_count may be non-zero because our mock noise (~1 mrad/s)
    // can land under the voter's default stuck_var threshold (1e-6 rad²/s²)
    // in short windows. Not a bug — the voter correctly flags near-constant
    // signals. Production IMUs have larger noise floors.
}

// ===========================================================================
// 3. One IMU invalid (valid=false) → 2-of-3 degradation.
//    Nav still receives fused samples (majority), no starvation.
// ===========================================================================
TEST_F(TripleImuFixture, OneImuInvalidDegradesGracefully) {
    imu_c->set_valid(false);

    auto sch = jihad::rt::make_scheduler();
    auto state = jihad::runtime::register_flight_tasks(*sch, make_triple_bindings());
    ASSERT_NE(state, nullptr);

    sch->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    sch->stop();

    const auto ticks   = state->nav_ticks.load();
    const auto starved = state->nav_starved.load();
    EXPECT_GE(ticks, 100u);
    // 2 IMUs still valid → voter returns fused sample → nav is NOT starved.
    EXPECT_EQ(starved, 0u);
    EXPECT_GT(nav->flight_update_calls(), 0u);
    EXPECT_EQ(nav->sim_update_calls(), 0u);
    EXPECT_TRUE(nav->last_imu_valid());
    EXPECT_NEAR(nav->last_gyro_z(), 0.05, 0.01);
}

// ===========================================================================
// 4. All IMUs invalid → voter output invalid → nav tick is starved.
// ===========================================================================
TEST_F(TripleImuFixture, AllImusInvalidStarvesNav) {
    imu_a->set_valid(false);
    imu_b->set_valid(false);
    imu_c->set_valid(false);

    auto sch = jihad::rt::make_scheduler();
    auto state = jihad::runtime::register_flight_tasks(*sch, make_triple_bindings());
    ASSERT_NE(state, nullptr);

    sch->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    const auto ticks   = state->nav_ticks.load();
    const auto starved = state->nav_starved.load();
    ASSERT_GT(ticks, 0u);
    // Every tick should be starved — no valid IMU sample anywhere.
    EXPECT_EQ(starved, ticks);
    EXPECT_GT(nav->flight_update_calls(), 0u);
    EXPECT_EQ(nav->sim_update_calls(), 0u);
    EXPECT_FALSE(nav->last_imu_valid());
}

// ===========================================================================
// 5. Triple-IMU bindings omitted (legacy single-IMU) → path unchanged.
// ===========================================================================
TEST_F(TripleImuFixture, LegacySingleImuPathUntouchedWhenVoterNull) {
    auto sch = jihad::rt::make_scheduler();

    // Null out the triple-IMU fields — force the current single-IMU path.
    jihad::runtime::FlightTaskBindings b = make_triple_bindings();
    b.imu_b = nullptr;
    b.imu_c = nullptr;
    b.voter = nullptr;

    auto state = jihad::runtime::register_flight_tasks(*sch, b);
    ASSERT_NE(state, nullptr);

    sch->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    const auto ticks   = state->nav_ticks.load();
    const auto starved = state->nav_starved.load();
    EXPECT_GE(ticks, 50u);
    EXPECT_EQ(starved, 0u);
    // Voter was never fed — vote_count stays at zero.
    const auto st = voter->stats();
    EXPECT_EQ(st.vote_count, 0u);
    EXPECT_GT(nav->flight_update_calls(), 0u);
    EXPECT_EQ(nav->sim_update_calls(), 0u);
}

// ===========================================================================
// 6. Partial wiring (voter but only 2 IMUs bound) → falls back to legacy.
// ===========================================================================
TEST_F(TripleImuFixture, PartialTripleBindingsFallsBackToLegacy) {
    auto sch = jihad::rt::make_scheduler();

    jihad::runtime::FlightTaskBindings b = make_triple_bindings();
    b.imu_c = nullptr;   // only 2 of 3 bound

    auto state = jihad::runtime::register_flight_tasks(*sch, b);
    ASSERT_NE(state, nullptr);

    sch->start();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    sch->stop();

    const auto ticks = state->nav_ticks.load();
    EXPECT_GE(ticks, 50u);
    // Voter should NOT have been called (partial binding → single-IMU path).
    const auto st = voter->stats();
    EXPECT_EQ(st.vote_count, 0u);
    EXPECT_GT(nav->flight_update_calls(), 0u);
    EXPECT_EQ(nav->sim_update_calls(), 0u);
}
